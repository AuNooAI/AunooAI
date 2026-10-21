"""HTTP routes for the Forecast Assessment feature.

Exposes:
    POST /api/forecast/{run_id}/assess         — single-mode assessment job
    POST /api/forecast/{run_id}/assess-paired  — runs live + placebo on the
        same window_weeks and computes baseline-corrected support rates per
        scenario. The placebo functions as a temporal canary: subtracting the
        pre-forecast support rate from the post-forecast rate removes
        baseline-rate inflation (where a "supports_trajectory" article would
        have classified the same way before the forecast existed).
    GET  /api/forecast/{run_id}/assessment      — most recent assessment
    GET  /api/forecast/assessment/job/{task_id} — job progress
    GET  /api/forecast/{run_id}/assessment/{assessment_id}/articles

The assessment itself is long-running (5–15 min), so POST returns a
background task ID and the UI polls /api/forecast/assessment/job/{task_id}.
"""
from __future__ import annotations

import logging
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response, JSONResponse

from app.security.session import require_admin, verify_session_api

logger = logging.getLogger(__name__)

# Every endpoint on this router is private. Authentication is enforced once here
# rather than per-endpoint so a new route cannot be added unprotected by accident.
router = APIRouter(dependencies=[Depends(verify_session_api)])


@router.post("/api/forecast/{run_id}/assess")
async def kick_off_assessment(
    run_id: str,
    mode: str = Query("live", pattern="^(live|placebo)$"),
    max_articles: int = Query(2000, ge=10, le=5000),
    classify_model: str = Query("bedrock-kimi-k2-5"),
    margin: float = Query(0.04, ge=0.0, le=0.5),
    granularity: str = Query("auto", pattern="^(auto|deck|db)$"),
    window_weeks: Optional[int] = Query(None, ge=1, le=104),
):
    """Start a forecast assessment as a background task. Returns task_id for polling."""
    from app.services.background_task_manager import get_task_manager
    from app.services.forecast_assessment_service import assess_run
    from app.database import get_database_instance

    db = get_database_instance()
    run = db.facade.get_future_horizons_analysis(run_id)
    if not run:
        raise HTTPException(status_code=404, detail=f"Forecast run {run_id} not found")

    tm = get_task_manager()
    task_id = tm.create_task(
        name=f"forecast_assessment:{run_id}",
        total_items=100,
        metadata={
            "run_id": run_id,
            "mode": mode,
            "topic": run.get("topic"),
        },
    )

    async def _job(progress_callback=None):
        def _cb(pct: int, msg: str):
            if progress_callback:
                progress_callback(pct, msg)

        result = await assess_run(
            run_id=run_id,
            mode=mode,
            max_articles=max_articles,
            classify_model=classify_model,
            margin=margin,
            granularity=granularity,
            window_weeks=window_weeks,
            progress_callback=_cb,
        )
        return {
            "assessment_id": result.get("id"),
            "topic": result.get("topic"),
            "evidence_count": result.get("evidence_count"),
            "scenarios_count": result.get("scenarios_count"),
        }

    import asyncio
    asyncio.create_task(tm.run_task(task_id, _job))

    return {
        "task_id": task_id,
        "run_id": run_id,
        "mode": mode,
        "status_url": f"/api/forecast/assessment/job/{task_id}",
    }


@router.post("/api/forecast/{run_id}/assess-paired")
async def kick_off_paired_assessment(
    run_id: str,
    window_weeks: int = Query(8, ge=1, le=52),
    max_articles: int = Query(2000, ge=10, le=5000),
    classify_model: str = Query("bedrock-kimi-k2-5"),
    margin: float = Query(0.04, ge=0.0, le=0.5),
    granularity: str = Query("auto", pattern="^(auto|deck|db)$"),
):
    """Run live + placebo assessments on the same N-week window, then patch
    the live assessment with baseline-corrected support rates.

    Both runs see the same number of weeks of articles (live = forecast+N
    weeks, placebo = forecast-N weeks). The placebo's per-pool support rate
    is subtracted from the live's, surfacing only the *incremental* support
    attributable to the post-forecast window."""
    from app.services.background_task_manager import get_task_manager
    from app.services.forecast_assessment_service import assess_run, apply_baseline_correction
    from app.database import get_database_instance

    db = get_database_instance()
    run = db.facade.get_future_horizons_analysis(run_id)
    if not run:
        raise HTTPException(status_code=404, detail=f"Forecast run {run_id} not found")

    tm = get_task_manager()
    task_id = tm.create_task(
        name=f"forecast_paired:{run_id}",
        total_items=100,
        metadata={
            "run_id": run_id,
            "topic": run.get("topic"),
            "window_weeks": window_weeks,
        },
    )

    async def _job(progress_callback=None):
        def _cb_for(phase_start: int, phase_end: int):
            def _emit(pct: int, msg: str):
                # Map child progress (0-100) onto [phase_start, phase_end].
                child_pct = min(max(pct, 0), 100)
                mapped = phase_start + int((phase_end - phase_start) * child_pct / 100)
                if progress_callback:
                    progress_callback(mapped, msg)
            return _emit

        live_result = await assess_run(
            run_id=run_id,
            mode="live",
            max_articles=max_articles,
            classify_model=classify_model,
            margin=margin,
            granularity=granularity,
            window_weeks=window_weeks,
            progress_callback=_cb_for(0, 48),
        )
        live_assessment_id = (live_result or {}).get("id")

        placebo_result = await assess_run(
            run_id=run_id,
            mode="placebo",
            max_articles=max_articles,
            classify_model=classify_model,
            margin=margin,
            granularity=granularity,
            window_weeks=window_weeks,
            progress_callback=_cb_for(48, 96),
        )
        placebo_assessment_id = (placebo_result or {}).get("id")

        if progress_callback:
            progress_callback(97, "Computing baseline correction")

        correction = apply_baseline_correction(
            live_assessment_id=live_assessment_id,
            placebo_assessment_id=placebo_assessment_id,
        )

        if progress_callback:
            progress_callback(100, "Paired assessment complete")

        return {
            "live_assessment_id": live_assessment_id,
            "placebo_assessment_id": placebo_assessment_id,
            "window_weeks": window_weeks,
            "correction": correction,
        }

    import asyncio
    asyncio.create_task(tm.run_task(task_id, _job))

    return {
        "task_id": task_id,
        "run_id": run_id,
        "window_weeks": window_weeks,
        "status_url": f"/api/forecast/assessment/job/{task_id}",
    }


@router.get("/api/forecast/assessment/job/{task_id}")
async def get_assessment_job(task_id: str):
    """Poll job progress."""
    from app.services.background_task_manager import get_task_manager

    tm = get_task_manager()
    status = tm.get_task_status(task_id)
    if not status:
        raise HTTPException(status_code=404, detail=f"Task {task_id} not found")
    return status


@router.get("/api/forecast/topics/{topic}/latest-run")
async def get_latest_run_for_topic(topic: str):
    """Return the most recent ``future_horizons_runs`` row for a topic, or
    404 if none exist. The UI uses this to resolve the correct ``run_id``
    when an analyst opens the Forecast Tracker via the Topics dashboard —
    where the previously-loaded ``analysis_id`` may belong to a different
    topic entirely.
    """
    from app.database import get_database_instance
    from sqlalchemy import text as sa_text
    db = get_database_instance()
    sql = sa_text("""
        SELECT id, topic, model_used, created_at
        FROM future_horizons_runs
        WHERE topic = :topic
        ORDER BY created_at DESC
        LIMIT 1
    """)
    row = db.facade._execute_with_rollback(sql, {"topic": topic}).fetchone()
    if not row:
        raise HTTPException(
            status_code=404,
            detail=f"No future_horizons_runs entry for topic '{topic}'",
        )
    rd = dict(row._mapping) if hasattr(row, "_mapping") else dict(row)
    created = rd.get("created_at")
    if hasattr(created, "isoformat"):
        rd["created_at"] = created.isoformat()
    return {
        "run_id": rd["id"],
        "topic": rd["topic"],
        "model_used": rd.get("model_used"),
        "generated_at": rd.get("created_at"),
    }


@router.get("/api/forecast/{run_id}/assessment")
async def get_latest_assessment(run_id: str):
    """Return the most recent assessment **for this run**, with scenario verdicts.

    ``assessment`` only ever holds an assessment whose ``run_id`` matches the
    URL. When the run has not been assessed yet it is ``null`` and the caller
    gets this run's own scenarios, so the UI can render a real empty state.

    An assessment of an *older* run for the same topic used to be served in
    ``assessment`` as if it belonged to this run. Scenarios came from the
    requested run while verdicts came from the other one, so ``scenario_idx``
    values did not line up and the two could describe different scenarios. Any
    such assessment is now returned separately in ``historical_assessment``,
    carries its own ``run_id``, and is flagged read-only: it is for display
    while the new run is still being assessed, never a mutation target.
    """
    from app.database import get_database_instance
    db = get_database_instance()
    record = db.facade.get_latest_forecast_assessment(run_id)

    # An assessment row that is not for this run must never land in `assessment`.
    if record and record.get("run_id") and record.get("run_id") != run_id:
        logger.error(
            "get_latest_forecast_assessment(%s) returned an assessment for run %s; "
            "dropping it rather than serving cross-run state",
            run_id, record.get("run_id"),
        )
        record = None

    run = db.facade.get_future_horizons_analysis(run_id)
    topic = (run or {}).get("topic")

    historical = None
    if not record and topic:
        candidate = db.facade.get_latest_forecast_assessment_by_topic(topic)
        # Only historical if it really is another run — never re-label this run's own.
        if candidate and candidate.get("run_id") and candidate.get("run_id") != run_id:
            historical = candidate
        elif candidate and candidate.get("run_id") == run_id:
            record = candidate

    raw = run.get("raw_output") if run else None
    if isinstance(raw, str):
        import json
        try:
            raw = json.loads(raw)
        except Exception:
            raw = {}
    scenarios = (raw or {}).get("scenarios", []) if raw else []

    return {
        "run_id": run_id,
        "assessment": record or None,
        "scenarios": scenarios,
        "forecast_generated_at": run.get("created_at") if run else None,
        # Read-only view of an older run's assessment for the same topic. The
        # UI must not offer scenario status or promotion against this.
        "historical_assessment": historical,
        "historical_assessment_run_id": (historical or {}).get("run_id"),
        "historical_read_only": bool(historical),
        # Retained for older UI builds that branch on this flag.
        "topic_fallback": bool(historical),
    }


def _require_assessment_in_run(db, run_id: str, assessment_id: str) -> dict:
    """Load an assessment and refuse it if it belongs to a different run.

    Run-scoped URLs carry both ids. Serving an assessment from another run
    under this URL is what let the Forecast Tracker mix a run's scenarios with
    another run's verdicts, so a mismatch is an error rather than something to
    paper over with the latest row.
    """
    from app.services.forecast_assessment_service import _hydrate_assessment_by_id

    record = _hydrate_assessment_by_id(db, assessment_id)
    if not record:
        raise HTTPException(
            status_code=404, detail=f"Assessment {assessment_id} not found",
        )
    owner = record.get("run_id")
    if owner and owner != run_id:
        raise HTTPException(
            status_code=409,
            detail=(
                f"Assessment {assessment_id} belongs to run {owner}, not {run_id}. "
                "Reload the Forecast Tracker for this run."
            ),
        )
    return record


@router.get("/api/forecast/snapshots/by-topic")
async def get_snapshots_by_topic(
    topic: str = Query(...),
    limit: int = Query(52, ge=1, le=520),
):
    """Chronological list of paired-mode assessments for a topic.

    Each snapshot has the per-scenario ``net_rate`` extracted from its
    baseline_correction block so the UI can plot the trajectory over time.
    Powers the "Snapshot history" panel on the Forecast Tracker tab.
    """
    from app.database import get_database_instance
    db = get_database_instance()
    snapshots = db.facade.get_forecast_assessment_snapshots(topic=topic, limit=limit)
    return {"topic": topic, "snapshots": snapshots, "count": len(snapshots)}


@router.get("/api/forecast/tracker-monitor/status")
async def get_tracker_monitor_status():
    """Inspect the scheduled-reassessment monitor — what it's doing, when it
    last checked, what topics it has kicked off recently."""
    from app.tasks.forecast_tracker_monitor import get_task_status
    return get_task_status()


def wiley_bundle_topic(topic: str | None, overlay: dict | None, configs: list) -> bool:
    """True when ``topic`` has a deck overlay with scenarios and is set up
    for monthly or quarterly bundle delivery (pure)."""
    if not (overlay or {}).get("deck_scenarios"):
        return False
    return any(c.get("topic") == topic and (c.get("cadence") or "").lower() in ("monthly", "quarterly")
               for c in (configs or []))


def _delivery_configs_or_raise() -> list:
    """Every delivery config's topic and cadence. Raises on a failed read.
    The facade's getter returns [] for a read error and for an empty table
    alike; this read tells them apart."""
    from sqlalchemy import text as sa_text
    from app.database import get_database_instance
    rows = get_database_instance().facade._fetchall_with_rollback(
        sa_text("SELECT topic, cadence FROM forecast_topic_delivery"),
        operation_name="delivery configs for the bundle-topic check", mappings=True)
    return [dict(r) for r in rows or []]


def _wiley_topic_deck_refusal(topic: str | None):
    """409 when ``topic`` is in a Wiley bundle, else None. An empty delivery
    table means no bundle; a failed read is unknown, and refuses."""
    from app.services.forecast_assessment_service import _load_deck_overlay
    try:
        overlay = _load_deck_overlay(topic or "") or {}
        configs = _delivery_configs_or_raise() if overlay.get("deck_scenarios") else []
        in_bundle = wiley_bundle_topic(topic, overlay, configs)
    except Exception as e:
        # Unknown whether it is in a bundle: refuse rather than guess.
        logger.warning("bundle-topic lookup failed for %s: %s", topic, e)
        in_bundle = True
    if not in_bundle:
        return None
    return JSONResponse(status_code=409, content={
        "status": "use_bundle", "topic": topic,
        "detail": ("This topic is in the Wiley bundle. Its deck is exported with the bundle "
                   "(Deliverables: .pptx, .html, .docx, .md), which runs the evidence and claim checks; "
                   "the single-topic deck runs none of them.")})


@router.get("/api/forecast/{run_id}/assessment/{assessment_id}/export.pptx")
async def export_assessment_pptx(
    run_id: str,
    assessment_id: str,
    updates_only: bool = Query(False, description="Render only what's changed since the prior live snapshot."),
):
    """Render the assessment as a slide-per-scenario PowerPoint deck mirroring
    the Wiley Horizons brief layout (slides 64-68 of the Feb 2026 deck).

    Renders exactly the ``assessment_id`` in the URL, and only if it belongs
    to ``run_id``. It used to render whatever the latest assessment for the run
    was — including, via a topic fallback, one belonging to a different run —
    which meant a stale link could silently produce a deck of someone else's
    analysis under this run's heading.

    On the first export for an assessment that has no cached narratives,
    LLM synthesis fires and persists the prose to ``summary_md`` /
    ``summary.exec_narrative`` so subsequent exports are instant.

    With ``updates_only=true``, the export diffs against the previous
    ``mode='live'`` assessment for the run and emits a slimmer deck:
    only scenarios with new evidence or verdict flips, plus newly-emerged
    surprise clusters.
    """
    from app.database import get_database_instance
    from app.services.forecast_pptx_export import build_assessment_pptx
    from app.services.forecast_narrative import ensure_narratives_for_assessment

    db = get_database_instance()
    record = _require_assessment_in_run(db, run_id, assessment_id)

    # A Wiley topic's deck goes out only through the bundle, which runs the
    # input, link and claim gates and needs a person's approval. This deck
    # runs none of them and writes new model prose, so it is refused before
    # any model call (19 Oct 2026).
    refusal = _wiley_topic_deck_refusal(record.get("topic"))
    if refusal is not None:
        return refusal

    # Lazily synthesize any missing narratives + persist them so the next
    # export is fast. This can add 5-15s on first export per assessment.
    try:
        enriched = await ensure_narratives_for_assessment(record["id"])
        if enriched:
            record = enriched
    except Exception as e:
        logger.warning("Narrative synthesis failed for %s: %s — exporting without",
                       record.get("id"), e)

    forecast_run = db.facade.get_future_horizons_analysis(record.get("run_id") or run_id)

    prior = None
    if updates_only:
        prior = db.facade.get_prior_live_assessment(
            run_id=record.get("run_id") or run_id,
            before_assessed_at=record.get("assessed_at"),
        )
        # When no prior snapshot exists yet, fall back to a stub "first snapshot"
        # deck rather than 422-ing — the browser would try to save the JSON
        # error response as a .pptx file otherwise.

    blob = build_assessment_pptx(
        record, forecast_run or {},
        updates_only=updates_only,
        prior_assessment=prior,
    )

    topic_slug = (record.get("topic") or "forecast").lower().replace(" ", "_").replace("/", "_")[:60]
    suffix = "_updates" if updates_only else ""
    fname = f"forecast_assessment_{topic_slug}{suffix}_{record.get('id', 'latest')}.pptx"
    return Response(
        content=blob,
        media_type=(
            "application/vnd.openxmlformats-officedocument.presentationml.presentation"
        ),
        headers={"Content-Disposition": f'attachment; filename="{fname}"'},
    )


# ── Promote unanticipated developments to tracked scenarios ──────────────

class _DraftScenarioRequest(__import__("pydantic").BaseModel):  # noqa: N801 — keep BaseModel inline
    assessment_id: str
    surprise_index: int


@router.post("/api/forecast/{run_id}/scenarios/draft-from-surprise")
async def draft_scenario_from_surprise(run_id: str, payload: _DraftScenarioRequest):
    """LLM-draft a tracked scenario from a surprise cluster on a stored assessment.

    Returns ``{title, description, horizon_type, timeframe}`` for the UI to
    present in an editable modal. Nothing is persisted at this step — the UI
    posts the (possibly edited) draft to the create endpoint below.
    """
    from app.database import get_database_instance
    from app.services.forecast_narrative import synthesize_scenario_from_surprise

    db = get_database_instance()

    # The drafted scenario becomes an addendum to THIS run, so the surprise it
    # is drafted from must come from this run's own assessment. Promoting a
    # surprise found in a sibling run's assessment would attach evidence from
    # one forecast to another.
    assessment = _require_assessment_in_run(db, run_id, payload.assessment_id)

    surprises = assessment.get("surprises") or []
    if payload.surprise_index < 0 or payload.surprise_index >= len(surprises):
        raise HTTPException(
            status_code=422,
            detail=f"surprise_index {payload.surprise_index} out of range (0..{len(surprises)-1})",
        )

    cluster = surprises[payload.surprise_index]
    topic = assessment.get("topic") or ""
    try:
        draft = await synthesize_scenario_from_surprise(cluster, topic)
    except Exception as e:
        logger.error("Scenario draft failed for run %s surprise %s: %s",
                     run_id, payload.surprise_index, e)
        raise HTTPException(status_code=502, detail=f"LLM draft failed: {e}")

    sample_uris = [a.get("uri") for a in (cluster.get("sample_articles") or []) if a.get("uri")]
    return {
        **draft,
        "source_assessment_id": payload.assessment_id,
        "source_surprise_label": cluster.get("label"),
        "source_article_uris": sample_uris,
    }


class _CreateScenarioRequest(__import__("pydantic").BaseModel):  # noqa: N801
    title: str
    description: str
    horizon_type: str
    timeframe: str | None = None
    source_assessment_id: str | None = None
    source_surprise_label: str | None = None
    source_article_uris: list[str] | None = None
    window_weeks: int = 8


@router.post("/api/forecast/{run_id}/scenarios")
async def create_user_scenario(run_id: str, payload: _CreateScenarioRequest):
    """Persist a user-promoted scenario and kick off a fresh paired assessment.

    The new scenario is appended to the run's scenario list at assessment
    time (the original forecast's ``raw_output['scenarios']`` is never
    mutated). After saving we immediately trigger an ``assess-paired`` job
    so the user sees how articles classify against the new scenario.
    """
    from app.database import get_database_instance
    from app.services.background_task_manager import get_task_manager
    from app.services.forecast_assessment_service import assess_run, apply_baseline_correction

    db = get_database_instance()
    run = db.facade.get_future_horizons_analysis(run_id)
    if not run:
        raise HTTPException(status_code=404, detail=f"Forecast run {run_id} not found")

    horizon = (payload.horizon_type or "h2").lower()
    if horizon not in ("h1", "h2", "h3"):
        raise HTTPException(status_code=422, detail="horizon_type must be h1, h2, or h3")

    scenario_id = db.facade.save_forecast_user_scenario(
        run_id=run_id,
        title=payload.title.strip(),
        description=payload.description.strip(),
        horizon_type=horizon,
        timeframe=(payload.timeframe or "").strip() or None,
        source_assessment_id=payload.source_assessment_id,
        source_surprise_label=payload.source_surprise_label,
        source_article_uris=payload.source_article_uris or [],
    )

    # Kick off the fresh paired assessment so the new scenario gets classified.
    tm = get_task_manager()
    task_id = tm.create_task(
        name=f"forecast_paired:{run_id}",
        total_items=100,
        metadata={
            "run_id": run_id,
            "topic": run.get("topic"),
            "window_weeks": payload.window_weeks,
            "triggered_by": "scenario_promotion",
            "new_scenario_id": scenario_id,
        },
    )

    async def _job(progress_callback=None):
        def _cb_for(phase_start: int, phase_end: int):
            def _emit(pct: int, msg: str):
                child_pct = min(max(pct, 0), 100)
                mapped = phase_start + int((phase_end - phase_start) * child_pct / 100)
                if progress_callback:
                    progress_callback(mapped, msg)
            return _emit

        live_result = await assess_run(
            run_id=run_id, mode="live",
            window_weeks=payload.window_weeks,
            progress_callback=_cb_for(0, 48),
        )
        placebo_result = await assess_run(
            run_id=run_id, mode="placebo",
            window_weeks=payload.window_weeks,
            progress_callback=_cb_for(48, 96),
        )
        if progress_callback:
            progress_callback(97, "Computing baseline correction")
        correction = apply_baseline_correction(
            live_assessment_id=(live_result or {}).get("id"),
            placebo_assessment_id=(placebo_result or {}).get("id"),
        )
        if progress_callback:
            progress_callback(100, "Reassessment complete")
        return {
            "live_assessment_id": (live_result or {}).get("id"),
            "placebo_assessment_id": (placebo_result or {}).get("id"),
            "correction": correction,
            "new_scenario_id": scenario_id,
        }

    import asyncio
    asyncio.create_task(tm.run_task(task_id, _job))

    return {
        "scenario_id": scenario_id,
        "task_id": task_id,
        "status_url": f"/api/forecast/assessment/job/{task_id}",
    }


@router.get("/api/forecast/{run_id}/scenarios")
async def list_user_scenarios(run_id: str):
    """List addendum scenarios (user-promoted) for a forecast run."""
    from app.database import get_database_instance
    db = get_database_instance()
    statuses = db.facade.get_forecast_scenario_statuses(run_id)
    return {
        "run_id": run_id,
        "addendum_scenarios": db.facade.get_forecast_user_scenarios(run_id),
        "scenario_statuses": statuses,
    }


# ── Mark-as-done overlay ─────────────────────────────────────────────────

class _ScenarioStatusRequest(__import__("pydantic").BaseModel):  # noqa: N801
    scenario_idx: int | None = None
    user_scenario_id: str | None = None
    # Preferred identifier for an original scenario. scenario_idx is accepted
    # for older clients and resolved to a key server-side.
    scenario_key: str | None = None
    status: str  # 'active' | 'done'
    note: str | None = None


@router.patch("/api/forecast/{run_id}/scenarios/status")
async def patch_scenario_status(run_id: str, payload: _ScenarioStatusRequest):
    """Mark a scenario as done (or revert to active).

    Identify the scenario with ``scenario_key`` (originals) or
    ``user_scenario_id`` (promoted). ``scenario_idx`` is still accepted from
    older clients and resolved to the run's key here, because an index is only
    a position and moves between assessments. Done scenarios are skipped from
    reranker/LLM on the next assessment run and rendered in the "Resolved
    scenarios" section in the UI.
    """
    from app.database import get_database_instance

    identifiers = [
        payload.scenario_key is not None,
        payload.user_scenario_id is not None,
        payload.scenario_idx is not None,
    ]
    if sum(identifiers) != 1:
        raise HTTPException(
            status_code=422,
            detail=(
                "Exactly one of scenario_key (originals), user_scenario_id "
                "(promoted) or scenario_idx (legacy originals) must be set"
            ),
        )
    status = (payload.status or "active").lower()
    if status not in ("active", "done"):
        raise HTTPException(status_code=422, detail="status must be 'active' or 'done'")

    db = get_database_instance()
    run = db.facade.get_future_horizons_analysis(run_id)
    if not run:
        raise HTTPException(status_code=404, detail=f"Forecast run {run_id} not found")

    if payload.user_scenario_id is not None:
        owned = {s.get("id") for s in (db.facade.get_forecast_user_scenarios(run_id) or [])}
        if payload.user_scenario_id not in owned:
            raise HTTPException(
                status_code=409,
                detail=(
                    f"Promoted scenario {payload.user_scenario_id} does not belong to run "
                    f"{run_id}. Promoted scenarios stay with the run they were added to."
                ),
            )
        row = db.facade.save_forecast_scenario_status(
            run_id=run_id,
            user_scenario_id=payload.user_scenario_id,
            status=status,
            note=(payload.note or None),
        )
        return {"status_row": row}

    # Original scenario. Resolve against the SAME scenario list the assessment
    # builds — deck-level when the topic has an overlay, raw otherwise. Deriving
    # keys from the raw list here while assess_run stamped them from the deck
    # list gave the two sides zero keys in common, so every mark-as-done on an
    # overlay topic returned 409.
    from app.services.forecast_assessment_service import load_original_scenarios_for_run

    originals, level = load_original_scenarios_for_run(db, run_id)

    resolved_idx = None
    resolved_key = None
    if payload.scenario_idx is not None:
        if payload.scenario_idx < 0 or payload.scenario_idx >= len(originals):
            raise HTTPException(
                status_code=422,
                detail=(
                    f"scenario_idx {payload.scenario_idx} is not an original scenario of "
                    f"run {run_id} (it has {len(originals)} at {level} granularity). "
                    "Promoted scenarios are identified by user_scenario_id."
                ),
            )
        resolved_idx = payload.scenario_idx
        resolved_key = originals[resolved_idx].get("scenario_key")
    else:
        for i, sc in enumerate(originals):
            if isinstance(sc, dict) and sc.get("scenario_key") == payload.scenario_key:
                resolved_idx, resolved_key = i, payload.scenario_key
                break
        if resolved_key is None:
            raise HTTPException(
                status_code=409,
                detail=(
                    f"scenario_key {payload.scenario_key} is not a scenario of run {run_id}. "
                    "Reload the Forecast Tracker for this run."
                ),
            )

    row = db.facade.save_forecast_scenario_status(
        run_id=run_id,
        scenario_key=resolved_key,
        scenario_idx=resolved_idx,   # stored as display ordering, not identity
        status=status,
        note=(payload.note or None),
    )
    return {"status_row": row}


# ── Per-topic delivery config ────────────────────────────────────────────

@router.get("/api/forecast/topics/delivery")
async def list_topic_delivery_configs():
    """Return all topics × cadence × recipient × last_delivered. Used by the
    Wiley Deliverables panel in the UI."""
    from app.database import get_database_instance
    db = get_database_instance()
    return {"configs": db.facade.get_forecast_topic_delivery_configs()}


class _TopicDeliveryRequest(__import__("pydantic").BaseModel):  # noqa: N801
    cadence: str  # 'monthly' | 'quarterly' | 'none'
    recipient_email: str | None = None


@router.patch("/api/forecast/topics/{topic}/delivery",
              dependencies=[Depends(require_admin)])
async def patch_topic_delivery_config(topic: str, payload: _TopicDeliveryRequest):
    """Upsert the delivery cadence + recipient for a topic. Admin only: this
    decides who receives generated reports by email."""
    from app.database import get_database_instance
    db = get_database_instance()
    cadence = (payload.cadence or "none").lower()
    if cadence not in ("monthly", "quarterly", "none"):
        raise HTTPException(status_code=422, detail="cadence must be monthly|quarterly|none")
    return {"config": db.facade.upsert_forecast_topic_delivery_config(
        topic=topic,
        cadence=cadence,
        recipient_email=(payload.recipient_email or None),
    )}


# ── Topic lifecycle: metadata + overlay management ────────────────────────


class _TopicMetadataCreate(__import__("pydantic").BaseModel):  # noqa: N801
    topic: str
    display_name: str | None = None
    description: str | None = None
    owner: str | None = None
    tags: list[str] | None = None
    source_topics: list[str] | None = None


class _TopicMetadataPatch(__import__("pydantic").BaseModel):  # noqa: N801
    display_name: str | None = None
    description: str | None = None
    owner: str | None = None
    status: str | None = None  # 'draft' | 'active' | 'archived'
    tags: list[str] | None = None
    # Which corpus topics back this tracked topic. PATCH is the update path for
    # an existing topic, so it has to be able to change this — without it an
    # analyst could set source topics only at creation, and a wrong choice was
    # uncorrectable through the API.
    source_topics: list[str] | None = None


@router.get("/api/forecast/topics")
async def list_topics_with_lifecycle():
    """Single endpoint for the Topics dashboard: one row per topic merging
    metadata, latest assessment, and delivery config. Health dot is derived
    on the client from these fields."""
    from app.database import get_database_instance
    db = get_database_instance()
    return {"topics": db.facade.list_topics_with_lifecycle()}


@router.get("/api/forecast/topics/available")
async def list_available_source_topics():
    """Every distinct ``articles.topic`` value with its article count.

    Drives the Add-Topic wizard's source-topic multi-select so an analyst
    picks from topics that actually have a corpus rather than typing a name
    that must match exactly."""
    from app.database import get_database_instance
    from sqlalchemy import text as sa_text
    db = get_database_instance()
    rows = db.facade._execute_with_rollback(sa_text("""
        SELECT topic, COUNT(*) AS count
        FROM articles
        WHERE topic IS NOT NULL AND topic <> ''
        GROUP BY topic
        ORDER BY count DESC
    """)).fetchall()
    return {"topics": [
        {"topic": r._mapping["topic"], "count": int(r._mapping["count"])}
        for r in rows
    ]}


@router.get("/api/forecast/topics/suggest")
async def suggest_source_topics(
    q: str = Query(..., min_length=2),
    limit: int = Query(8, ge=1, le=25),
):
    """Freeform → ranked existing topics. Vector-searches the corpus for the
    typed text and aggregates the hits by ``topic`` so a name like "Quantum
    Advantage" surfaces "Quantum Computing" even though the strings differ.

    Returns each candidate topic with how many of the top semantic hits it
    accounts for (``match_count``) and its total corpus size (``total``)."""
    from app.database import get_database_instance
    from app.vector_store_pgvector import search_articles_async
    db = get_database_instance()

    try:
        results = await search_articles_async(q, top_k=150)
    except Exception as e:
        logger.warning("Topic suggest vector search failed for %r: %s", q, e)
        results = []

    agg: dict[str, dict] = {}
    for rank, r in enumerate(results):
        # async results nest fields under "metadata"; sync returns them flat
        t = r.get("topic") or (r.get("metadata") or {}).get("topic")
        if not t:
            continue
        slot = agg.setdefault(t, {"topic": t, "match_count": 0, "best_score": None})
        slot["match_count"] += 1
        # search results are ordered best-first; capture the strongest hit
        if slot["best_score"] is None:
            slot["best_score"] = r.get("score")

    # attach total corpus counts for the matched topics
    if agg:
        from sqlalchemy import text as sa_text
        rows = db.facade._execute_with_rollback(sa_text("""
            SELECT topic, COUNT(*) AS count
            FROM articles
            WHERE topic = ANY(:topics)
            GROUP BY topic
        """), {"topics": list(agg.keys())}).fetchall()
        totals = {r._mapping["topic"]: int(r._mapping["count"]) for r in rows}
        for t, slot in agg.items():
            slot["total"] = totals.get(t, 0)

    ranked = sorted(agg.values(), key=lambda s: s["match_count"], reverse=True)
    return {"query": q, "suggestions": ranked[:limit]}


@router.post("/api/forecast/topics")
async def create_topic_metadata(payload: _TopicMetadataCreate):
    """Register a new topic — wizard step 1. Creates a metadata row in
    'draft' status.

    Re-posting an existing **draft** updates the metadata supplied with it.
    This used to return the stored row untouched and report ``created: false``,
    so an analyst who went back in the wizard and corrected the display name,
    description, owner, tags or source topics had those edits silently
    discarded while the UI reported success. An **active or archived** topic is
    not editable this way and returns 409, because overwriting a live topic's
    metadata from a create call is not something the caller asked for.
    """
    from app.database import get_database_instance
    topic = (payload.topic or "").strip()
    if not topic:
        raise HTTPException(status_code=422, detail="topic is required")
    db = get_database_instance()
    existing = db.facade.get_forecast_topic_metadata(topic)
    if existing:
        status = (existing.get("status") or "draft").lower()
        if status != "draft":
            raise HTTPException(
                status_code=409,
                detail=(
                    f"Topic {topic!r} already exists with status {status!r}. "
                    f"Use PATCH /api/forecast/topics/{topic}/metadata to change it."
                ),
            )
        supplied = {
            k: v for k, v in {
                "display_name": payload.display_name,
                "description": payload.description,
                "owner": payload.owner,
                "tags": payload.tags,
                "source_topics": payload.source_topics,
            }.items() if v is not None
        }
        if not supplied:
            return {"topic": existing, "created": False, "updated": False}
        row = db.facade.upsert_forecast_topic_metadata(topic, **supplied)
        logger.info("Topic %r already existed as a draft; updated %s",
                    topic, sorted(supplied))
        return {"topic": row, "created": False, "updated": True}
    row = db.facade.upsert_forecast_topic_metadata(
        topic,
        display_name=payload.display_name,
        description=payload.description,
        owner=payload.owner,
        tags=payload.tags,
        source_topics=payload.source_topics,
        status="draft",
        overlay_status="missing",
    )
    return {"topic": row, "created": True}


@router.patch("/api/forecast/topics/{topic}/metadata")
async def patch_topic_metadata(topic: str, payload: _TopicMetadataPatch):
    """Edit display name / description / owner / tags / source topics / status.
    Only supplied fields update."""
    from app.database import get_database_instance
    if payload.status is not None and payload.status not in ("draft", "active", "archived"):
        raise HTTPException(status_code=422, detail="status must be draft|active|archived")
    db = get_database_instance()
    return {"topic": db.facade.upsert_forecast_topic_metadata(
        topic,
        display_name=payload.display_name,
        description=payload.description,
        owner=payload.owner,
        status=payload.status,
        tags=payload.tags,
        source_topics=payload.source_topics,
    )}


def _overlay_slug(topic: str) -> str:
    """Filesystem-safe slug for the overlay file. Mirrors the existing
    naming convention (patent_cliffs_deck_overlay.json, etc.)."""
    import re
    s = re.sub(r"[^a-z0-9]+", "_", (topic or "").lower()).strip("_")
    return f"{s}_deck_overlay"


def _overlay_dir():
    from pathlib import Path
    return Path(__file__).resolve().parents[2] / "data" / "wiley_horizons"


# Horizons the deck builder knows how to render. An overlay naming anything
# else produces slides with no horizon styling and no label.
_OVERLAY_HORIZONS = {"h1", "h2", "h3"}


def _is_valid_overlay_horizon(horizon: str) -> bool:
    """h1/h2/h3, or a span across them such as ``h1_h3``.

    Spans are deliberate: three of the shipped overlays use them, and the deck
    builder treats a combined horizon as display-only, taking the real horizon
    from the member scenarios (see forecast_assessment_service, "the overlay's
    horizon is for display only").
    """
    parts = (horizon or "").strip().lower().split("_")
    return bool(parts) and all(p in _OVERLAY_HORIZONS for p in parts)


_BASIS_KINDS = ("measured_source_share", "model_estimate", "unavailable")


def _basis_problems(where: str, sc: dict) -> list:
    """The baseline's provenance (plan Step 1.2). Only a measured share may
    print "N% of sources", so it must say what it measured: a numerator, a
    denominator above zero, the day and the assessment, and a percentage
    that is numerator over denominator."""
    kind = sc.get("basis_kind")
    if kind is None:
        return []
    if kind not in _BASIS_KINDS:
        return [f"{where}: basis_kind {kind!r} must be one of {', '.join(_BASIS_KINDS)}"]
    if kind != "measured_source_share":
        return []
    out = []
    num, den = sc.get("basis_numerator"), sc.get("basis_denominator")
    if not isinstance(num, (int, float)) or isinstance(num, bool) or num < 0:
        out.append(f"{where}: a measured share needs basis_numerator (a count of sources)")
    if not isinstance(den, (int, float)) or isinstance(den, bool) or den <= 0:
        out.append(f"{where}: a measured share needs basis_denominator greater than 0")
    if not str(sc.get("basis_as_of") or "").strip():
        out.append(f"{where}: a measured share needs basis_as_of")
    if not str(sc.get("basis_source_assessment_id") or "").strip():
        out.append(f"{where}: a measured share needs basis_source_assessment_id")
    if out:
        return out
    if num > den:
        return [f"{where}: basis_numerator {num} is more than basis_denominator {den}"]
    pct = sc.get("consensus_pct")
    if not isinstance(pct, (int, float)) or isinstance(pct, bool) or round(100 * num / den) != round(pct):
        out.append(f"{where}: consensus_pct {pct!r} is not basis_numerator / basis_denominator "
                   f"({num} of {den} is {round(100 * num / den)}%)")
    return out


def _validate_overlay(overlay: dict, topic: str) -> list:
    """Structural checks on a deck overlay before it replaces the live file.

    Returns a list of human-readable problems; empty means usable. Deliberately
    structural only — this does not judge the prose, only that the deck builder
    can consume the file. The shape is the one the five shipped overlays use:
    ``deck_scenarios`` keyed by slug, each with a display name and a horizon,
    plus ``scenario_title_to_deck_key`` mapping stored scenario titles onto
    those keys. Every rule here was checked against those files first — an
    earlier version of this validator was written from a guessed schema and
    would have rejected all five.
    """
    problems = []

    if not isinstance(overlay, dict):
        return ["overlay must be a JSON object"]
    if (overlay.get("topic") or "").strip() != (topic or "").strip():
        problems.append(f"'topic' must be {topic!r}")

    deck_scenarios = overlay.get("deck_scenarios")
    if not isinstance(deck_scenarios, dict) or not deck_scenarios:
        problems.append("'deck_scenarios' must be a non-empty object keyed by deck key")
        return problems

    for key, sc in deck_scenarios.items():
        where = f"deck_scenarios[{key!r}]"
        if not isinstance(sc, dict):
            problems.append(f"{where}: must be an object")
            continue
        if not (sc.get("deck_scenario_name") or "").strip():
            problems.append(f"{where}: needs a deck_scenario_name")
        horizon = (sc.get("horizon") or "").strip().lower()
        if not horizon:
            problems.append(f"{where}: needs a horizon")
        elif not _is_valid_overlay_horizon(horizon):
            problems.append(
                f"{where}: horizon {horizon!r} must be h1, h2, h3 or a span of them "
                f"such as h1_h3"
            )
        problems += _basis_problems(where, sc)

    # The title map is what joins a run's stored scenarios onto the deck. An
    # entry pointing at a key that does not exist renders nothing, silently.
    title_map = overlay.get("scenario_title_to_deck_key")
    if title_map is not None:
        if not isinstance(title_map, dict):
            problems.append("'scenario_title_to_deck_key' must be an object")
        else:
            for title, key in title_map.items():
                if key not in deck_scenarios:
                    problems.append(
                        f"scenario_title_to_deck_key[{title!r}] points at {key!r}, "
                        f"which is not in deck_scenarios"
                    )

    return problems


class _WizardBuildRequest(__import__("pydantic").BaseModel):  # noqa: N801
    """Optional body for the wizard build — lets the analyst pin the seed to
    specific existing corpus topics. Omitted/empty falls back to exact-name
    match then corpus-wide semantic search."""
    source_topics: list[str] | None = None


@router.post("/api/forecast/topics/{topic}/wizard/build")
async def wizard_build_topic_pipeline(
    topic: str,
    article_limit: int = Query(60, ge=10, le=200),
    days_back: int = Query(90, ge=14, le=730),
    payload: Optional[_WizardBuildRequest] = None,
):
    """Wizard helper — fires the full horizons → paired assessment →
    overlay pipeline for an analyst-named topic in a single background
    task. Returns a ``task_id`` the wizard polls.

    The optional ``source_topics`` body pins the article seed to one or more
    existing corpus topics the analyst selected; otherwise the seed resolves
    by exact-name match then corpus-wide semantic search. Used by the
    Add-Topic wizard so the analyst doesn't have to bounce between the
    Future Horizons + Forecast Tracker tabs.
    """
    from app.database import get_database_instance
    from app.services.background_task_manager import get_task_manager
    from app.services.wiley_candidate_pipeline import build_topic_pipeline
    import asyncio

    db = get_database_instance()
    if not db.facade.get_forecast_topic_metadata(topic):
        raise HTTPException(status_code=404, detail=f"Topic '{topic}' not found")

    source_topics = payload.source_topics if payload else None
    # Persist the seed provenance so downstream consumers (the assessment's
    # post-forecast article window, re-builds) can find the real corpus even
    # though the deck name tags no articles.
    if source_topics:
        db.facade.upsert_forecast_topic_metadata(topic, source_topics=source_topics)

    tm = get_task_manager()
    task_id = tm.create_task(
        name=f"wizard_build:{topic}",
        total_items=100,
        metadata={"topic": topic, "kind": "wizard_build"},
    )

    async def _job(progress_callback=None):
        return await build_topic_pipeline(
            topic,
            article_limit=article_limit,
            days_back=days_back,
            source_topics=source_topics,
            progress_callback=progress_callback,
        )

    asyncio.create_task(tm.run_task(task_id, _job))
    return {
        "task_id": task_id,
        "topic": topic,
        "status_url": f"/api/forecast/assessment/job/{task_id}",
    }


@router.post("/api/forecast/topics/{topic}/overlay/generate")
async def generate_topic_overlay(topic: str):
    """Kick off LLM overlay generation as a background task. The task
    writes a .proposed file to data/wiley_horizons/ and flips the topic's
    overlay_status to 'auto_generated'. Returns a task_id the wizard polls."""
    from app.database import get_database_instance
    from app.services.background_task_manager import get_task_manager
    from app.services.wiley_overlay_generator import generate_overlay_proposal
    import asyncio

    db = get_database_instance()
    if not db.facade.get_forecast_topic_metadata(topic):
        raise HTTPException(status_code=404, detail=f"Topic '{topic}' not found")

    tm = get_task_manager()
    task_id = tm.create_task(
        name=f"overlay_generation:{topic}",
        total_items=100,
        metadata={"topic": topic, "kind": "overlay_generation"},
    )

    async def _job(progress_callback=None):
        def _cb(pct: int, msg: str):
            if progress_callback:
                progress_callback(pct, msg)
        proposed_path, overlay = await generate_overlay_proposal(
            topic, progress_callback=_cb
        )
        return {
            "topic": topic,
            "proposed_path": str(proposed_path),
            "scenarios_count": len((overlay or {}).get("deck_scenarios") or {}),
        }

    asyncio.create_task(tm.run_task(task_id, _job))
    return {
        "task_id": task_id,
        "topic": topic,
        "status_url": f"/api/forecast/assessment/job/{task_id}",
    }


@router.get("/api/forecast/topics/{topic}/overlay/proposed")
async def get_topic_overlay_proposed(topic: str):
    """Return the proposed (LLM-generated) overlay JSON for review."""
    import json
    slug = _overlay_slug(topic)
    p = _overlay_dir() / f"{slug}.json.proposed"
    if not p.exists():
        raise HTTPException(status_code=404, detail="No proposed overlay on disk")
    try:
        return {"topic": topic, "overlay": json.loads(p.read_text())}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to read proposed overlay: {e}")


class _OverlayApprove(__import__("pydantic").BaseModel):  # noqa: N801
    overlay: dict


@router.post("/api/forecast/topics/{topic}/overlay/approve",
             dependencies=[Depends(require_admin)])
async def approve_topic_overlay(topic: str, payload: _OverlayApprove):
    """Persist the (possibly human-edited) overlay JSON as the production
    file. Marks overlay_status='human_reviewed', metadata.status='active'.
    Admin only: this replaces a production file."""
    import json
    from app.database import get_database_instance

    overlay = payload.overlay or {}
    if not overlay.get("topic"):
        overlay["topic"] = topic
    if overlay.get("topic") != topic:
        raise HTTPException(
            status_code=422,
            detail=f"Overlay's 'topic' field '{overlay.get('topic')}' must match URL topic '{topic}'",
        )

    # Validate BEFORE writing. This file is read by the deck builder and the
    # scheduler's topic enumeration, so a structurally broken overlay written to
    # the production path degrades those silently rather than failing here.
    problems = _validate_overlay(overlay, topic)
    if problems:
        raise HTTPException(
            status_code=422,
            detail="Overlay is not usable: " + "; ".join(problems),
        )

    slug = _overlay_slug(topic)
    final_path = _overlay_dir() / f"{slug}.json"
    # Write to a temporary sibling and replace, so a crash or a concurrent
    # reader never sees a half-written overlay. os.replace is atomic within a
    # filesystem, and the sibling guarantees the same one.
    import os as _os
    import tempfile as _tempfile
    body = json.dumps(overlay, indent=2, ensure_ascii=False)
    fd, tmp_path = _tempfile.mkstemp(
        dir=str(_overlay_dir()), prefix=f".{slug}.", suffix=".tmp",
    )
    try:
        with _os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(body)
            fh.flush()
            _os.fsync(fh.fileno())
        _os.replace(tmp_path, final_path)
    except Exception:
        try:
            _os.unlink(tmp_path)
        except Exception:
            pass
        raise
    # Best-effort clean up the .proposed sibling
    proposed_path = _overlay_dir() / f"{slug}.json.proposed"
    if proposed_path.exists():
        try:
            proposed_path.unlink()
        except Exception:
            pass

    db = get_database_instance()
    row = db.facade.upsert_forecast_topic_metadata(
        topic,
        status="active",
        overlay_status="human_reviewed",
    )
    return {"topic": row, "overlay_path": str(final_path)}


# ── Wiley deliverables: preview + bundle PPTX + scheduled send ───────────

@router.get("/api/forecast/deliverables/preview")
async def preview_deliverable(cadence: str = Query(..., pattern="^(monthly|quarterly|all)$")):
    """Preview what would go in a cadence bundle: topic list, evidence counts,
    surprise counts, recipient summary. Used by the UI to confirm before
    generating or sending."""
    from app.database import get_database_instance
    db = get_database_instance()

    configs = db.facade.get_forecast_topic_delivery_configs()
    configs_by_topic = {c["topic"]: c for c in configs}

    if cadence == "all":
        from app.services.wiley_delivery_service import _all_topics_with_assessments
        topic_names = _all_topics_with_assessments(db)
    else:
        topic_names = [c["topic"] for c in configs
                       if (c.get("cadence") or "").lower() == cadence]

    topics_preview = []
    for topic in topic_names:
        cfg = configs_by_topic.get(topic) or {}
        assessment = db.facade.get_latest_forecast_assessment_by_topic(topic)
        if not assessment:
            topics_preview.append({
                "topic": topic,
                "ready": False,
                "reason": "No assessment yet",
                "recipient_email": cfg.get("recipient_email"),
            })
            continue
        verdicts = [v for v in (assessment.get("scenario_verdicts") or [])
                    if v.get("verdict_label") != "Done"]
        surprises = assessment.get("surprises") or []

        # Baseline-corrected label distribution for the all-topics dashboard
        bc_per = ((assessment.get("summary") or {}).get("baseline_correction") or {}).get("per_scenario") or {}
        baseline_labels = [(bc_per.get(str(v.get("scenario_idx"))) or {}).get("label")
                            or v.get("verdict_label")
                           for v in verdicts]
        label_dist = {}
        for lbl in baseline_labels:
            if not lbl:
                continue
            label_dist[lbl] = label_dist.get(lbl, 0) + 1

        topics_preview.append({
            "topic": topic,
            "ready": True,
            "run_id": assessment.get("run_id"),
            "assessment_id": assessment.get("id"),
            "assessed_at": (
                assessment.get("assessed_at").isoformat()
                if hasattr(assessment.get("assessed_at"), "isoformat")
                else assessment.get("assessed_at")
            ),
            "evidence_count": assessment.get("evidence_count"),
            "scenarios_count": len(verdicts),
            "surprises_count": len(surprises),
            "label_distribution": label_dist,
            "recipient_email": cfg.get("recipient_email"),
            "cadence": (cfg.get("cadence") or "none").lower(),
        })

    return {
        "cadence": cadence,
        "topics": topics_preview,
        "configured_count": len(topic_names),
        "ready_count": sum(1 for t in topics_preview if t.get("ready")),
    }


def _publication_header(headers: dict, blob) -> dict:
    """Name the publication snapshot the file was rendered from. An
    approval must send this hash back (approve_release refuses one that
    names no files)."""
    h = getattr(blob, "publication_hash", None)
    if h:
        headers["X-Publication-Hash"] = str(h)
    return headers


def _gate_refusal(e) -> JSONResponse:
    """A gate stopped the export: 409 with every finding, so the operator
    sees which gate failed instead of a 500, and does not reach for an
    older exported file."""
    return JSONResponse(status_code=409, content={
        "status": "requires_review", "cadence": e.cadence, "period_label": e.period_label,
        "findings": e.findings, "message": "The bundle failed a gate; nothing was rendered."})


@router.get("/api/forecast/deliverables/bundle.pptx")
async def export_bundle_pptx(
    cadence: str = Query(..., pattern="^(monthly|quarterly|all)$"),
    updates_only: bool = Query(False),
):
    """Render the cadence bundle PPTX on demand via the WileyBundleSupervisor pipeline.

    Returns 422 if no topics are configured for that cadence yet.
    Returns 202 + findings if the LLM-as-judge reviewer flagged ``error``
    severity issues — the UI shows the review panel so a human can resolve
    before the deck ships.
    """
    from app.services.wiley_delivery_service import generate_bundle
    from app.services.wiley_bundle_supervisor import BundleRequiresReviewError

    try:
        # A download renders the saved brief's snapshot; only the build job
        # (bundle/start) runs the writers.
        blob, period_label, topics, verdict, findings = await generate_bundle(
            cadence, updates_only=updates_only, from_saved=True
        )
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))
    except BundleRequiresReviewError as e:
        return _gate_refusal(e)

    # The download endpoint always returns a PPTX — even when the reviewer
    # flagged errors. The PPTX has a banner slide explaining the issue when
    # ``verdict == 'revision_requested'``. The /send endpoint is the one
    # that refuses to ship until a human approves.
    suffix = "_updates" if updates_only else ""
    fname = (
        f"forecast_bundle_{cadence}{suffix}_"
        + period_label.replace(" ", "_").lower()
        + ".pptx"
    )
    headers = {
        "Content-Disposition": f'attachment; filename="{fname}"',
        # Same URL + query string can otherwise serve a stale browser-cached
        # PPTX downloaded days earlier (the file we ship is data-dependent and
        # changes whenever a topic/assessment is added).
        "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
        "Pragma": "no-cache",
    }
    if verdict:
        headers["X-Review-Verdict"] = verdict
    if findings:
        headers["X-Review-Error-Count"] = str(
            sum(1 for f in findings if f.get("severity") == "error")
        )
    return Response(
        content=blob,
        media_type=(
            "application/vnd.openxmlformats-officedocument.presentationml.presentation"
        ),
        headers=_publication_header(headers, blob),
    )


@router.get("/api/forecast/deliverables/bundle.md")
async def export_bundle_markdown(
    cadence: str = Query(..., pattern="^(monthly|quarterly|all)$"),
    updates_only: bool = Query(False),
):
    """Markdown export of the saved brief, rendered from its publication
    snapshot after the gates. It runs no writer and leaves the release
    approval alone."""
    from app.services.wiley_delivery_service import generate_bundle_markdown
    from app.services.wiley_bundle_supervisor import BundleRequiresReviewError

    try:
        blob, period_label, topics, verdict, findings = await generate_bundle_markdown(
            cadence, updates_only=updates_only
        )
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))
    except BundleRequiresReviewError as e:
        return _gate_refusal(e)

    suffix = "_updates" if updates_only else ""
    fname = (
        f"forecast_bundle_{cadence}{suffix}_"
        + period_label.replace(" ", "_").lower()
        + ".md"
    )
    headers = {"Content-Disposition": f'attachment; filename="{fname}"'}
    if verdict:
        headers["X-Review-Verdict"] = verdict
    if findings:
        headers["X-Review-Error-Count"] = str(
            sum(1 for f in findings if f.get("severity") == "error")
        )
    return Response(
        content=blob,
        media_type="text/markdown; charset=utf-8",
        headers=_publication_header(headers, blob),
    )


@router.get("/api/forecast/deliverables/bundle.html")
async def export_bundle_html(
    cadence: str = Query(..., pattern="^(monthly|quarterly|all)$"),
    updates_only: bool = Query(False),
):
    """Self-contained interactive HTML bundle — one standalone file with the
    calibration matrix + per-trend evidence ledgers, data inlined. Same
    synthesis pipeline as the PPTX; cached calls return instantly."""
    from app.services.wiley_delivery_service import generate_bundle_html
    from app.services.wiley_bundle_supervisor import BundleRequiresReviewError

    try:
        blob, period_label, topics, verdict, findings = await generate_bundle_html(
            cadence, updates_only=updates_only
        )
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))
    except BundleRequiresReviewError as e:
        return _gate_refusal(e)

    suffix = "_updates" if updates_only else ""
    fname = (
        f"foresight_bundle_{cadence}{suffix}_"
        + period_label.replace(" ", "_").lower()
        + ".html"
    )
    headers = {"Content-Disposition": f'attachment; filename="{fname}"'}
    if verdict:
        headers["X-Review-Verdict"] = verdict
    return Response(content=blob, media_type="text/html; charset=utf-8",
                    headers=_publication_header(headers, blob))


@router.get("/api/forecast/deliverables/bundle.docx")
async def export_bundle_docx(
    cadence: str = Query(..., pattern="^(monthly|quarterly|all)$"),
    updates_only: bool = Query(False),
):
    """Word-document export of the bundle — emailable executive briefing.

    Same supervisor pipeline as the PPTX export. The docx is intentionally
    NOT a slide-by-slide dump: it leads with the rewritten exec-summary
    letter, then cross-cutting themes, then a 1-paragraph-per-topic
    appendix. Modeled on the human reference at
    ``docs/Wiley_Horizons_Executive_Summary_May2026.docx``.
    """
    from app.services.wiley_delivery_service import generate_bundle_docx
    from app.services.wiley_bundle_supervisor import BundleRequiresReviewError

    try:
        blob, period_label, topics, verdict, findings = await generate_bundle_docx(
            cadence, updates_only=updates_only
        )
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))
    except BundleRequiresReviewError as e:
        return _gate_refusal(e)

    suffix = "_updates" if updates_only else ""
    fname = (
        f"forecast_bundle_{cadence}{suffix}_"
        + period_label.replace(" ", "_").lower()
        + ".docx"
    )
    headers = {"Content-Disposition": f'attachment; filename="{fname}"'}
    if verdict:
        headers["X-Review-Verdict"] = verdict
    if findings:
        headers["X-Review-Error-Count"] = str(
            sum(1 for f in findings if f.get("severity") == "error")
        )
    return Response(
        content=blob,
        media_type=(
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        ),
        headers=_publication_header(headers, blob),
    )


@router.post("/api/forecast/deliverables/send",
             dependencies=[Depends(require_admin)])
async def send_bundle(
    cadence: str = Query(..., pattern="^(monthly|quarterly|all)$"),
    updates_only: bool = Query(True),
    period_label: Optional[str] = Query(None, description="the period to send, e.g. Q4 2026; "
                                                          "default: the current period"),
):
    """Generate + email the cadence bundle to each topic's configured recipient.

    Used by the "Send to recipients now" button in the UI and by the
    scheduled monthly/quarterly job on the 1st of the month/quarter.
    """
    from app.services.wiley_delivery_service import deliver_bundle
    from app.services.wiley_bundle_supervisor import BundleRequiresReviewError, ReleaseNotApprovedError

    try:
        return await deliver_bundle(cadence, updates_only=updates_only, period_label=period_label)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))
    except ReleaseNotApprovedError as e:
        # Nothing was sent: only a person's approval of this exact content releases it.
        reasons = "; ".join(str(f.get("finding") or "") for f in e.findings)
        return JSONResponse(status_code=409, content={
            "status": "not_approved", "cadence": e.cadence, "period_label": e.period_label,
            "findings": e.findings, "detail": f"Not sent: {reasons}"})
    except BundleRequiresReviewError as e:
        return JSONResponse(
            status_code=202,
            content={
                "status": "revision_requested",
                "cadence": e.cadence,
                "period_label": e.period_label,
                "findings": e.findings,
                "message": "Review required before deck ships.",
            },
        )


# ── Background bundle generation with progress streaming ─────────────

@router.post("/api/forecast/deliverables/bundle/start")
async def start_bundle_generation(
    cadence: str = Query(..., pattern="^(monthly|quarterly|all)$"),
    updates_only: bool = Query(False),
):
    """Kick off a bundle generation as a background task. Returns task_id
    so the UI can poll ``/api/forecast/assessment/job/{task_id}`` for
    per-stage progress, then GET ``/api/forecast/deliverables/bundle.pptx``
    once the task completes (the cache from this task makes the second
    request instant).
    """
    from app.services.background_task_manager import get_task_manager
    from app.services.wiley_delivery_service import generate_bundle

    tm = get_task_manager()
    task_id = tm.create_task(
        name=f"wiley_bundle:{cadence}",
        total_items=100,
        metadata={"cadence": cadence, "updates_only": updates_only,
                  "kind": "wiley_bundle"},
    )

    async def _job(progress_callback=None):
        def _cb(pct: int, msg: str):
            if progress_callback:
                progress_callback(pct, msg)
        from app.services.wiley_bundle_supervisor import BundleRequiresReviewError
        try:
            blob, period_label, topics, verdict, findings = await generate_bundle(
                cadence, updates_only=updates_only, progress_callback=_cb,
            )
        except BundleRequiresReviewError as e:
            # The job fails with the findings in its error and its result,
            # so the operator sees which gate stopped it.
            raise RuntimeError(
                f"Gate failed for {e.cadence}/{e.period_label} ({len(e.findings)} findings): "
                + "; ".join(str(f.get("finding") or "")[:200] for f in e.findings[:5])) from e
        return {
            "cadence": cadence,
            "period_label": period_label,
            "topics": topics,
            "verdict": verdict,
            "error_count": sum(1 for f in (findings or []) if f.get("severity") == "error"),
            "warning_count": sum(1 for f in (findings or []) if f.get("severity") == "warning"),
            "blob_bytes": len(blob),
            # What an approval of this deck must name.
            "publication_hash": getattr(blob, "publication_hash", None),
        }

    import asyncio
    asyncio.create_task(tm.run_task(task_id, _job))

    return {
        "task_id": task_id,
        "cadence": cadence,
        "updates_only": updates_only,
        "status_url": f"/api/forecast/assessment/job/{task_id}",
        "bundle_url": f"/api/forecast/deliverables/bundle.pptx?cadence={cadence}&updates_only={'true' if updates_only else 'false'}",
    }


# ── Reviewer gate endpoints ──────────────────────────────────────────

@router.get("/api/forecast/deliverables/review-status")
async def get_bundle_review_status(
    cadence: str = Query(..., pattern="^(monthly|quarterly|all)$"),
    period_label: str = Query(None, description="If omitted, returns the current period's review row."),
):
    """Return the current review-gate state for a (cadence, period_label).

    UI polls this when the bundle endpoint returns 202; surfaces the
    reviewer's findings + verdict so a human can act on them.
    """
    from app.database import get_database_instance
    from app.services.wiley_delivery_service import _period_label
    from datetime import datetime, timezone

    if not period_label:
        period_label = _period_label(cadence, datetime.now(timezone.utc))

    db = get_database_instance()
    row = db.facade.get_forecast_bundle_review(cadence, period_label) or {}
    return {"cadence": cadence, "period_label": period_label, "review": row}


def _approver(session, given: str | None) -> str:
    """Who approved: the signed-in admin, else the name the client sent."""
    sess = session if isinstance(session, dict) else {}
    return str(sess.get("user") or sess.get("email") or given or "").strip() or "admin"


def _void_approval(cadence: str | None, period_label: str | None) -> None:
    """An editor change voids any release approval of this period. The
    send path also compares content hashes, so a failed clear here cannot
    release changed content; it is logged."""
    if not cadence or not period_label:
        return
    try:
        from app.services.wiley_delivery_service import clear_release_approval
        clear_release_approval(cadence, period_label, "awaiting_approval", keep_held=True)
    except Exception as e:
        logger.warning("approval not cleared after an edit to %s/%s: %s", cadence, period_label, e)


async def _approve(cadence: str, period_label: str, who: str, *, publication_hash: str | None = None,
                   manifest_hash: str | None = None, override_reviewer: bool = False):
    """``publication_hash`` / ``manifest_hash`` name the files the reviewer
    saw; a different current publication is refused as stale.
    ``override_reviewer`` approves over the LLM reviewer's open errors."""
    from app.services.wiley_bundle_supervisor import BundleRequiresReviewError
    from app.services.wiley_delivery_service import approve_release
    try:
        row = await approve_release(cadence, period_label, who, publication_hash=publication_hash,
                                    manifest_hash=manifest_hash, override_reviewer=bool(override_reviewer))
    except BundleRequiresReviewError as e:
        return _gate_refusal(e)
    except ValueError as e:
        raise HTTPException(422, str(e))
    return {"ok": True, "review": row}


class _BundleReviewApproveRequest(__import__("pydantic").BaseModel):  # noqa: N801
    cadence: str
    period_label: str
    note: str | None = None
    approved_by: str | None = None
    # The publication or release manifest the reviewer saw.
    publication_hash: str | None = None
    manifest_hash: str | None = None
    # True to approve over the LLM reviewer's open errors.
    override_reviewer: bool = False


@router.post("/api/forecast/deliverables/review/approve",
             dependencies=[Depends(require_admin)])
async def approve_bundle_review(payload: _BundleReviewApproveRequest,
                                session: dict = Depends(require_admin)):
    """A person approves the bundle for delivery, over the LLM reviewer's
    verdict if need be. Admin only: this releases content to customers.
    Every gate runs first, and the approval is bound to the content the
    gates checked: any later change voids it."""
    return await _approve(payload.cadence, payload.period_label, _approver(session, payload.approved_by),
                          publication_hash=payload.publication_hash, manifest_hash=payload.manifest_hash,
                          override_reviewer=payload.override_reviewer)


class _BundleReviewRevisionRequest(__import__("pydantic").BaseModel):  # noqa: N801
    cadence: str
    period_label: str
    target_stages: list[str] | None = None


@router.post("/api/forecast/deliverables/review/request-revision")
async def request_bundle_revision(payload: _BundleReviewRevisionRequest):
    """Mark the bundle for revision. Clears the targeted caches so the next
    bundle generation re-fires the affected agents."""
    from app.database import get_database_instance
    db = get_database_instance()

    # Clear the bundle-level synthesis cache so cross-topic agents re-run
    targets = set(payload.target_stages or [])
    if not targets or "cross_topic" in targets or "exec_summary" in targets:
        try:
            from app.database_models import t_forecast_bundle_synthesis
            from sqlalchemy import delete
            stmt = delete(t_forecast_bundle_synthesis).where(
                (t_forecast_bundle_synthesis.c.cadence == payload.cadence) &
                (t_forecast_bundle_synthesis.c.period_label == payload.period_label)
            )
            db.facade._execute_with_rollback(stmt)
            try:
                db.facade.session.commit()
            except Exception:
                pass
        except Exception as e:
            logger.warning("Failed to clear bundle synth cache: %s", e)

    # The brief will be rebuilt, so any approval goes with it.
    from app.services.wiley_delivery_service import clear_release_approval
    clear_release_approval(payload.cadence, payload.period_label, "awaiting_synth")
    row = db.facade.get_forecast_bundle_review(payload.cadence, payload.period_label)

    # Drop the rendered-PPTX cache so the next bundle download re-renders
    # with whatever the revision pass produces. The cache key is just
    # ``(cadence, period_label, updates_only)`` — without this clear, the
    # GET handler would return the pre-revision deck from /tmp.
    try:
        from app.services.wiley_delivery_service import invalidate_render_cache
        invalidate_render_cache(payload.cadence, payload.period_label)
    except Exception as e:
        logger.warning("render-cache invalidation failed: %s", e)

    return {"ok": True, "cleared_targets": list(targets), "review": row}


@router.get("/api/forecast/{run_id}/assessment/{assessment_id}/articles")
async def get_assessment_articles(
    run_id: str,
    assessment_id: str,
    scenario_idx: Optional[int] = Query(None),
    limit: int = Query(200, ge=1, le=2000),
):
    """Paginated per-article verdicts. If scenario_idx supplied, scopes to one scenario.

    Rejects an ``assessment_id`` from a different run with 409 — the URL is
    run-scoped, so returning another run's article verdicts here would attribute
    evidence to the wrong forecast.
    """
    from app.database import get_database_instance
    db = get_database_instance()
    _require_assessment_in_run(db, run_id, assessment_id)
    rows = db.facade.get_forecast_article_verdicts(assessment_id, scenario_idx=scenario_idx)
    if not rows:
        return {"assessment_id": assessment_id, "articles": []}

    # Join in article titles to make the UI render-ready
    uris = [r["article_uri"] for r in rows][:limit]
    if uris:
        from sqlalchemy import text
        conn = db._temp_get_connection()
        try:
            placeholders = ",".join([f":u{i}" for i in range(len(uris))])
            params = {f"u{i}": u for i, u in enumerate(uris)}
            sql = text(
                f"SELECT uri, title, news_source, submission_date, summary "
                f"FROM articles WHERE uri IN ({placeholders})"
            )
            article_rows = conn.execute(sql, params).mappings().all()
        finally:
            try:
                conn.close()
            except Exception:
                pass
        by_uri = {a["uri"]: dict(a) for a in article_rows}
    else:
        by_uri = {}

    out = []
    for r in rows[:limit]:
        meta = by_uri.get(r["article_uri"]) or {}
        out.append({**r, "article": meta})
    return {"assessment_id": assessment_id, "articles": out, "total_in_assessment": len(rows)}


# ======================================================================
# Quarterly Brief Editor endpoints
#
# Back the QuarterlyBriefEditor page (ui/src/pages/QuarterlyBriefEditor.tsx).
# The editor lets the analyst edit/lock/curate the generated bundle
# before sending it to Wiley. Locks survive supervisor re-runs via
# `_apply_locks_after_call` in wiley_bundle_supervisor.py.
# ======================================================================

import os as _os
from pydantic import BaseModel as _BM


def _editor_enabled() -> bool:
    """Feature-flag the editor endpoints. Default ON for non-prod;
    require explicit env opt-in on wiley (prod)."""
    raw = _os.getenv("WILEY_BRIEF_EDITOR", "true").strip().lower()
    return raw not in {"0", "false", "no", "off"}


class _BriefFieldPatch(_BM):
    path: str
    value: object | None = None
    lock: bool | None = None
    edited_by: str | None = None


class _BriefLockPatch(_BM):
    path: str
    locked: bool


class _BriefRegenStage(_BM):
    stage: str  # 'briefing' | 'recommendations' | 'next_steps' | 'cross_topic' | 'exec_summary' | 'events'
    topic: str | None = None  # required for per-topic stages
    actor: str | None = None  # editor username, for audit


class _BriefTopicFieldPatch(_BM):
    topic: str
    assessment_id: str
    path: str
    value: object | None = None
    lock: bool | None = None
    edited_by: str | None = None


class _BriefApprove(_BM):
    approved_by: str | None = None
    note: str | None = None
    # The publication or release manifest the reviewer saw.
    publication_hash: str | None = None
    manifest_hash: str | None = None
    # True to approve over the LLM reviewer's open errors.
    override_reviewer: bool = False


class _EventCreate(_BM):
    topic: str
    cadence: str | None = None
    period_label: str | None = None
    actor: str
    action: str
    subject: str
    magnitude_value: float | None = None
    magnitude_unit: str | None = None
    event_date: str | None = None  # ISO date
    source_urls: list[str] | None = None
    confidence: float | None = None
    requires_review: bool | None = False
    scenario_relevance: list | None = None
    edited_by: str | None = None


class _EventPatch(_BM):
    actor: str | None = None
    action: str | None = None
    subject: str | None = None
    magnitude_value: float | None = None
    magnitude_unit: str | None = None
    event_date: str | None = None
    # stated | inferred | article; a hand-set value is never overwritten
    date_basis: str | None = None
    event_state: str | None = None
    confidence: float | None = None
    requires_review: bool | None = None
    include_in_deck: bool | None = None
    # [{scenario, direction}] (confirms|counters|neutral), as the editor sends
    # and the extractor writes; list[str] rejected every direction change
    scenario_relevance: list | None = None
    source_urls: list[str] | None = None
    edited_by: str | None = None


def _normalize(s: str | None) -> str:
    if not s:
        return ""
    return "-".join((s or "").lower().strip().split())


@router.get("/api/forecast/brief/{cadence}/{period_label}")
async def get_brief(cadence: str, period_label: str):
    """Return the full editable bundle state: synthesis payload, locks,
    edit history, review state, and per-topic summaries."""
    if not _editor_enabled():
        raise HTTPException(403, "Quarterly Brief Editor disabled on this tenant")
    from app.database import get_database_instance
    db = get_database_instance()
    payload = db.facade.get_brief_payload(cadence, period_label)
    if not payload:
        raise HTTPException(404, f"No brief for {cadence}/{period_label}")
    # The brief names topics by display name; find the assessment behind any
    # the facade's direct lookup missed
    from app.services.wiley_bundle_supervisor import latest_assessment_for_bundle_topic
    for t in payload.get("per_topic") or []:
        if t.get("assessment_id"):
            continue
        latest = latest_assessment_for_bundle_topic(db, t["topic"])
        if latest:
            t.update(
                assessment_id=latest.get("id"),
                assessed_at=latest.get("assessed_at"),
                summary=latest.get("summary") or {},
                summary_locked_keys=latest.get("summary_locked_keys") or [],
            )
    return payload


@router.patch("/api/forecast/brief/{cadence}/{period_label}/field")
async def patch_brief_field_endpoint(
    cadence: str, period_label: str, payload: _BriefFieldPatch,
):
    if not _editor_enabled():
        raise HTTPException(403, "disabled")
    from app.database import get_database_instance
    db = get_database_instance()
    try:
        result = db.facade.patch_brief_field(
            cadence, period_label,
            path=payload.path, value=payload.value,
            edited_by=payload.edited_by, lock=payload.lock,
        )
    except Exception as e:
        logger.exception("patch_brief_field failed")
        raise HTTPException(500, f"patch failed: {e}")
    _void_approval(cadence, period_label)
    return result


@router.patch("/api/forecast/brief/{cadence}/{period_label}/lock")
async def patch_brief_lock(
    cadence: str, period_label: str, payload: _BriefLockPatch,
):
    if not _editor_enabled():
        raise HTTPException(403, "disabled")
    from app.database import get_database_instance
    db = get_database_instance()
    try:
        result = db.facade.toggle_brief_lock(
            cadence, period_label, path=payload.path, locked=payload.locked,
        )
    except Exception as e:
        raise HTTPException(500, f"lock toggle failed: {e}")
    _void_approval(cadence, period_label)
    return result


@router.patch("/api/forecast/brief/{cadence}/{period_label}/topic-field")
async def patch_brief_topic_field(
    cadence: str, period_label: str, payload: _BriefTopicFieldPatch,
):
    """Patch a field inside a topic's assessment summary (e.g. briefing
    lede or tension body)."""
    if not _editor_enabled():
        raise HTTPException(403, "disabled")
    from app.database import get_database_instance
    db = get_database_instance()
    try:
        result = db.facade.patch_topic_summary_field(
            topic=payload.topic, assessment_id=payload.assessment_id,
            path=payload.path, value=payload.value,
            edited_by=payload.edited_by, lock=payload.lock,
        )
    except Exception as e:
        logger.exception("patch_brief_topic_field failed")
        raise HTTPException(500, f"patch failed: {e}")
    _void_approval(cadence, period_label)
    return result


@router.post("/api/forecast/brief/{cadence}/{period_label}/regenerate-stage")
async def regenerate_brief_stage(
    cadence: str, period_label: str, payload: _BriefRegenStage,
):
    """Re-run one supervisor stage with locks respected. Returns task_id;
    UI polls /api/forecast/assessment/job/{task_id} for progress.
    """
    if not _editor_enabled():
        raise HTTPException(403, "disabled")

    valid_stages = {
        "briefing", "recommendations", "next_steps",
        "cross_topic", "exec_summary", "expert_commentary", "events",
    }
    if payload.stage not in valid_stages:
        raise HTTPException(400, f"unknown stage '{payload.stage}'; pick one of {valid_stages}")

    from app.services.background_task_manager import get_task_manager
    from app.services.wiley_bundle_supervisor import regenerate_single_stage

    tm = get_task_manager()
    task_id = tm.create_task(
        name=f"regen_brief_stage:{cadence}:{period_label}:{payload.stage}",
        total_items=100,
        metadata={
            "cadence": cadence, "period_label": period_label,
            "stage": payload.stage, "topic": payload.topic,
        },
    )

    async def _job(progress_callback=None):
        async def _emit(pct, msg):
            if progress_callback:
                try:
                    progress_callback(int(pct * 100), msg)
                except Exception:
                    pass
        await regenerate_single_stage(
            cadence=cadence, period_label=period_label,
            stage=payload.stage, topic=payload.topic,
            actor=payload.actor or "ui",
            progress_cb=_emit,
        )
        return {"ok": True, "stage": payload.stage}

    import asyncio as _asyncio
    _asyncio.create_task(tm.run_task(task_id, _job))

    return {
        "ok": True, "task_id": task_id, "stage": payload.stage,
        "status_url": f"/api/forecast/assessment/job/{task_id}",
    }


@router.get("/api/forecast/brief/{cadence}/{period_label}/preview.pptx")
async def preview_brief_pptx(cadence: str, period_label: str):
    """The current brief as a deck, for the editor. It runs every gate and
    renders from the publication snapshot only (frozen again when the brief
    changed), byte for byte the deck a release would carry."""
    if not _editor_enabled():
        raise HTTPException(403, "disabled")

    from app.database import get_database_instance
    db = get_database_instance()
    synth = db.facade.get_forecast_bundle_synthesis(cadence, period_label) or {}
    if not synth.get("payload"):
        raise HTTPException(
            404,
            f"No cached brief for {cadence}/{period_label} — generate the bundle first",
        )

    from app.services.wiley_bundle_supervisor import BundleRequiresReviewError
    from app.services.wiley_delivery_service import (_checked_brief_items, _publication_for_render,
                                                     _render_download, require_all_gates)
    try:
        fp, _events = await require_all_gates(cadence, period_label)
        _synth, items = _checked_brief_items(db, cadence, period_label, fp)
        if not items:
            raise HTTPException(404, "No assessments available for this period")
        snap, _refrozen = await _publication_for_render(cadence, period_label, fp)
        blob = _render_download(cadence, period_label, snap, "pptx", False)
    except BundleRequiresReviewError as e:
        return _gate_refusal(e)
    return Response(
        content=blob,
        media_type="application/vnd.openxmlformats-officedocument.presentationml.presentation",
        headers={
            "Content-Disposition": (
                f'attachment; filename="brief-{cadence}-{period_label}-preview.pptx"'
            ),
            # What an approval of this deck must name.
            "X-Publication-Hash": str(snap.get("hash") or ""),
        },
    )


@router.get("/api/forecast/brief/{cadence}/{period_label}/audit.json")
async def brief_audit_export(cadence: str, period_label: str):
    """The audit export the release manifest hashes: the frozen scenario
    record, versions and limits, as JSON, with the publication hash an
    approval must name. Same gates and snapshot as the preview deck."""
    if not _editor_enabled():
        raise HTTPException(403, "disabled")
    from app.database import get_database_instance
    db = get_database_instance()
    synth = db.facade.get_forecast_bundle_synthesis(cadence, period_label) or {}
    if not synth.get("payload"):
        raise HTTPException(404, f"No cached brief for {cadence}/{period_label} — generate the bundle first")
    from app.services.wiley_bundle_supervisor import BundleRequiresReviewError
    from app.services.wiley_delivery_service import (_checked_brief_items, _publication_for_render,
                                                     require_all_gates)
    from app.services.wiley_publication import render_format
    try:
        fp, _events = await require_all_gates(cadence, period_label)
        _synth, items = _checked_brief_items(db, cadence, period_label, fp)
        if not items:
            raise HTTPException(404, "No assessments available for this period")
        snap, _refrozen = await _publication_for_render(cadence, period_label, fp)
        blob = render_format(snap, "audit")
    except BundleRequiresReviewError as e:
        return _gate_refusal(e)
    return Response(content=blob, media_type="application/json",
                    headers={"Content-Disposition": f'attachment; filename="brief-{cadence}-{period_label}-audit.json"',
                             "X-Publication-Hash": str(snap.get("hash") or "")})


@router.post("/api/forecast/brief/{cadence}/{period_label}/approve")
async def approve_brief(
    cadence: str, period_label: str, payload: _BriefApprove,
    session: dict = Depends(require_admin),
):
    """The editor's approval: the release approval the send path checks.
    Admin only, as it releases content to customers. Every gate runs
    first; the approval is bound to the content they checked.
    """
    if not _editor_enabled():
        raise HTTPException(403, "disabled")
    return await _approve(cadence, period_label, _approver(session, payload.approved_by),
                          publication_hash=payload.publication_hash, manifest_hash=payload.manifest_hash,
                          override_reviewer=payload.override_reviewer)


# ---- Events CRUD ----

# Fields on a stored link that record a decision. The editor's PATCH may
# leave them out (an older client sent only {scenario, direction}); the
# stored values are kept so a direction click never wipes a rejection or
# a lock (19 Oct 2026).
_LINK_DECISION_FIELDS = ("rejected", "rejected_by", "rejected_at", "rejection_reason", "locked",
                         "decided_by", "decided_at", "candidate", "text_hash", "hand")


def _norm_link(x) -> dict | None:
    if isinstance(x, str):
        return {"scenario": x, "direction": "neutral"} if x.strip() else None
    if isinstance(x, dict) and str(x.get("scenario") or "").strip():
        return dict(x)
    return None


# A rejection is recorded by the link judge or by a review, never by a client.
_REJECTION_FIELDS = ("rejected", "rejected_by", "rejected_at", "rejection_reason")


def _hand_stamp(link: dict, who: str, now: str) -> dict:
    """An analyst's link decision: locked, with who and when. Any rejection
    fields the client sent are dropped: a new link sent as rejected and
    credited to the link judge would otherwise be saved as such."""
    out = {k: v for k, v in link.items() if k != "candidate" and k not in _REJECTION_FIELDS}
    out.update({"decided_by": f"hand:{who}", "decided_at": now, "locked": True})
    return out


class LinkRejectedError(ValueError):
    """The editor tried to change the direction of a rejected link."""

    def __init__(self, scenario: str, stored: str, sent: str):
        self.scenario, self.stored, self.sent = scenario, stored, sent
        super().__init__(f'the {stored or "neutral"} link to "{scenario}" is rejected; lift the rejection '
                         f"before changing its direction (sent {sent or 'neutral'})")


def merge_link_patch(stored: list, incoming: list, who: str, now: str) -> list:
    """The links to save when the editor sends ``incoming`` for a row whose
    links are ``stored``.

    - Each incoming link is matched to a stored one: same position and
      scenario first, then same scenario and direction, then same scenario.
      A client that keeps the link fields says whether a link is rejected;
      it is matched to a stored link in the same state first. A rejected
      link at the same position is skipped when the direction differs and
      an active link for the scenario is free: a client that leaves out
      the rejected link is editing the active one.
    - The stored decision fields are kept unless the client sends them. A
      rejection is never lifted here: the editor has no control for that.
    - A rejected link is kept exactly as stored. A new direction for it
      raises LinkRejectedError (the route answers 409). Saving it would
      record a rejection of a direction nobody rejected, lock the scenario
      against the extractor, and never create the link the analyst wanted.
    - A link whose direction the analyst changed, or a new one, is stamped
      as a hand decision and locked.
    - A link sent without a direction keeps the stored one.
    - Stored links the client left out are kept.
    """
    base = [_norm_link(x) for x in (stored or [])]
    base = [b for b in base if b]
    used: set = set()

    def _sc(b) -> str:
        return str(b.get("scenario")).strip().lower()

    def _dir(b) -> str:
        return str(b.get("direction") or "").lower()

    def _find(sc: str, d: str, state=None):
        """Same scenario: same direction first, then any; ``state`` limits
        to rejected (True) or active (False) links."""
        for same_dir in (True, False):
            for j, b in enumerate(base):
                if j in used or _sc(b) != sc or (same_dir and _dir(b) != d):
                    continue
                if state is None or bool(b.get("rejected")) == state:
                    return j
        return None

    def _match(i: int, link: dict):
        sc, d = _sc(link), _dir(link)
        if "rejected" in link:
            # The client kept the fields: match a link in the same state.
            state = bool(link.get("rejected"))
            if i < len(base) and i not in used and _sc(base[i]) == sc and bool(base[i].get("rejected")) == state:
                return i
            j = _find(sc, d, state)
            return j if j is not None else _find(sc, d)
        if i < len(base) and i not in used and _sc(base[i]) == sc:
            positional = base[i]
            if not positional.get("rejected") or not d or _dir(positional) == d:
                return i
            j = _find(sc, d, False)
            if j is not None:
                return j
            return i
        return _find(sc, d)

    out = []
    for i, raw in enumerate(incoming or []):
        link = _norm_link(raw)
        if not link:
            continue
        j = _match(i, link)
        if j is None:
            out.append(_hand_stamp(link, who, now))
            continue
        used.add(j)
        old = base[j]
        if not str(link.get("direction") or "").strip():
            link["direction"] = old.get("direction")
        if old.get("rejected"):
            if str(link.get("direction") or "").lower() != str(old.get("direction") or "").lower():
                raise LinkRejectedError(str(old.get("scenario")), str(old.get("direction") or ""),
                                        str(link.get("direction") or ""))
            out.append(dict(old))
            continue
        merged = {**old, **link}
        for k in _LINK_DECISION_FIELDS:
            if k in old and k not in link:
                merged[k] = old[k]
        # A client cannot reject a link through this route either.
        for k in ("rejected", "rejected_by", "rejected_at", "rejection_reason"):
            merged.pop(k, None)
        if str(merged.get("direction") or "").lower() != str(old.get("direction") or "").lower():
            merged = _hand_stamp(merged, who, now)
        out.append(merged)
    out += [b for j, b in enumerate(base) if j not in used]
    return out

@router.get("/api/forecast/brief/{cadence}/{period_label}/events")
async def list_brief_events(
    cadence: str, period_label: str,
    topic: str | None = Query(None),
    include_excluded: bool = Query(True),
):
    if not _editor_enabled():
        raise HTTPException(403, "disabled")
    from app.database import get_database_instance
    db = get_database_instance()
    return {
        "events": db.facade.list_extracted_events(
            topic=topic, cadence=cadence, period_label=period_label,
            include_excluded=include_excluded,
        ),
    }


@router.post("/api/forecast/brief/{cadence}/{period_label}/events")
async def create_brief_event(
    cadence: str, period_label: str, payload: _EventCreate,
):
    if not _editor_enabled():
        raise HTTPException(403, "disabled")
    from datetime import datetime, timezone
    from app.database import get_database_instance
    db = get_database_instance()
    event = {
        "topic": payload.topic,
        "cadence": payload.cadence or cadence,
        "period_label": payload.period_label or period_label,
        "actor": payload.actor,
        "actor_normalized": _normalize(payload.actor),
        "action": payload.action,
        "subject": payload.subject,
        "subject_normalized": _normalize(payload.subject),
        "magnitude_value": payload.magnitude_value,
        "magnitude_unit": payload.magnitude_unit,
        "event_date": payload.event_date,
        "source_urls": payload.source_urls or [],
        "confidence": payload.confidence,
        "requires_review": bool(payload.requires_review),
        # An analyst's links are decided by hand and locked, so the link
        # judge leaves them alone and the undecided-link gate passes them.
        "scenario_relevance": [_hand_stamp(lk, (payload.edited_by or "editor").strip() or "editor",
                                           datetime.now(timezone.utc).isoformat())
                               for lk in (_norm_link(x) for x in (payload.scenario_relevance or [])) if lk],
        "origin": "manual",
        "edited_by": payload.edited_by or "editor",
    }
    new_id = db.facade.upsert_extracted_event(event)
    _void_approval(event["cadence"], event["period_label"])
    return {"ok": True, "id": new_id, "event": db.facade.get_extracted_event(new_id)}


def _same_value(field: str, old, new) -> bool:
    """True when the editor sent back the value the row already holds."""
    if field == "event_date":
        return str(old or "")[:10] == str(new or "")[:10]
    if isinstance(new, (int, float)) and isinstance(old, (int, float)) and not isinstance(new, bool):
        return float(old) == float(new)
    return old == new


def unchanged_fields_dropped(current: dict, fields: dict) -> dict:
    """The PATCH fields that differ from the stored row. The edit form sends
    every field it shows, and each one sent went into hand_fields, so an
    untouched date became "hand-set" and was never checked again. Links and
    the edit note are handled separately and always kept."""
    keep = ("scenario_relevance", "edited_by")
    return {k: v for k, v in fields.items() if k in keep or not _same_value(k, (current or {}).get(k), v)}


def _merge_links_locked(db, event_id: int, incoming: list, who: str, now: str):
    """Merge the editor's links into the row under a row lock, and record
    scenario_relevance as hand-set. A read-merge-write without the lock lost
    any link-judge write that landed in between. Returns the saved links, or
    None when the row does not exist. Raises LinkRejectedError."""
    import json
    from sqlalchemy import text as sa_text
    conn = db.facade._get_connection()
    try:
        row = conn.execute(sa_text("SELECT scenario_relevance FROM extracted_events WHERE id = :id FOR UPDATE"),
                           {"id": event_id}).fetchone()
        if row is None:
            conn.rollback()
            return None
        stored = row[0]
        if isinstance(stored, str):
            stored = json.loads(stored or "[]")
        merged = merge_link_patch(stored or [], incoming, who, now)
        if merged != [x for x in (_norm_link(y) for y in (stored or [])) if x]:
            conn.execute(sa_text(
                "UPDATE extracted_events SET scenario_relevance = CAST(:links AS jsonb), "
                "hand_fields = (SELECT COALESCE(jsonb_agg(DISTINCT f), '[]'::jsonb) FROM ("
                "SELECT jsonb_array_elements_text(COALESCE(hand_fields, '[]'::jsonb)) AS f "
                "UNION SELECT 'scenario_relevance') hf), updated_at = NOW() WHERE id = :id"),
                {"links": json.dumps(merged), "id": event_id})
        conn.commit()
        return merged
    except Exception:
        try:
            conn.rollback()
        except Exception:
            pass
        raise
    finally:
        try:
            conn.close()
        except Exception:
            pass


@router.patch("/api/forecast/brief/events/{event_id}")
async def patch_brief_event(event_id: int, payload: _EventPatch):
    if not _editor_enabled():
        raise HTTPException(403, "disabled")
    from datetime import datetime, timezone
    from app.database import get_database_instance
    db = get_database_instance()
    fields = {k: v for k, v in payload.model_dump().items() if v is not None}
    current = db.facade.get_extracted_event(event_id)
    if not current:
        raise HTTPException(404, f"event {event_id} not found")
    # Only the fields that changed are a hand edit (they go into hand_fields).
    fields = unchanged_fields_dropped(current, fields)
    # The default note is "editor", not "hand: …": a "hand" note reads as a
    # review round that vouches for the whole row, and hand_fields already
    # says which fields changed.
    if any(k != "edited_by" for k in fields) and not fields.get("edited_by"):
        fields["edited_by"] = "editor"
    links_sent = "scenario_relevance" in fields
    if links_sent:
        who = str(fields.get("edited_by") or "editor").replace("hand:", "").strip() or "editor"
        try:
            links = _merge_links_locked(db, event_id, fields.pop("scenario_relevance"), who,
                                        datetime.now(timezone.utc).isoformat())
        except LinkRejectedError as e:
            raise HTTPException(409, str(e))
        if links is None:
            raise HTTPException(404, f"event {event_id} not found")
    if not links_sent and not any(k != "edited_by" for k in fields):
        # Nothing changed: no hand edit to record.
        return {"ok": True, "event": current}
    _void_approval(current.get("cadence"), current.get("period_label"))
    return {"ok": True, "event": db.facade.patch_extracted_event(event_id, fields, hand=True)}


@router.delete("/api/forecast/brief/events/{event_id}")
async def delete_brief_event(event_id: int, deleted_by: str | None = Query(None),
                             reason: str | None = Query(None)):
    if not _editor_enabled():
        raise HTTPException(403, "disabled")
    from app.database import get_database_instance
    db = get_database_instance()
    current = db.facade.get_extracted_event(event_id) or {}
    # The delete leaves a tombstone so re-extraction cannot bring it back.
    ok = db.facade.delete_extracted_event(event_id, deleted_by=deleted_by or "editor", reason=reason)
    if ok:
        _void_approval(current.get("cadence"), current.get("period_label"))
    return {"ok": ok}
