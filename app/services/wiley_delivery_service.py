"""Recurring Wiley forecast-tracker delivery service.

Two cadences:

* ``monthly``  — per-topic updates for every topic flagged ``cadence='monthly'``
                 in ``forecast_topic_delivery``. Bundles them into one deck.
* ``quarterly`` — bundle of every topic flagged ``cadence='quarterly'`` (the
                  Wiley core topics, defaulting to the deck-overlay set).

Two entry points:

* :func:`generate_bundle` — builds the PPTX and returns ``(bytes, period_label,
  included_topics)``. Used by the on-demand "Download bundle" button + the
  scheduler.
* :func:`deliver_bundle` — generates + emails to each topic's configured
  recipient + bumps ``last_delivered_at``.

The scheduler call lives in :mod:`app.tasks.forecast_tracker_monitor`.
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from typing import Optional, Tuple

logger = logging.getLogger(__name__)


class PublicationBlob(bytes):
    """Rendered bytes that also name the publication snapshot they came
    from, so a download can tell the reviewer what an approval must cite."""
    publication_hash: Optional[str] = None


def _blob(data: bytes, snap: Optional[dict]) -> PublicationBlob:
    b = PublicationBlob(data)
    b.publication_hash = (snap or {}).get("hash")
    return b


def _period_label(cadence: str, when: Optional[datetime] = None) -> str:
    when = when or datetime.now(timezone.utc)
    if cadence == "monthly":
        return when.strftime("%B %Y")
    if cadence == "quarterly":
        q = (when.month - 1) // 3 + 1
        return f"Q{q} {when.year}"
    if cadence == "all":
        return f"All topics · {when.strftime('%Y-%m-%d')}"
    return when.strftime("%Y-%m-%d")


def _resolve_items(cadence: str, *, updates_only: bool) -> list:
    """Return the list of ``(assessment, forecast_run, prior_assessment)`` triples
    for every topic in scope.

    ``cadence`` values:
        * ``monthly`` / ``quarterly`` — topics configured for that cadence in
          ``forecast_topic_delivery``.
        * ``all`` — every distinct topic with at least one stored live
          assessment. Used by the "All topics" view in the UI so the user
          can grab a bundle covering everything without first configuring a
          cadence per topic.
    """
    from app.database import get_database_instance

    db = get_database_instance()

    if cadence == "all":
        # Every distinct topic that has a stored assessment.
        topics = _all_topics_with_assessments(db)
    else:
        configs = db.facade.get_forecast_topic_delivery_configs()
        topics = [c["topic"] for c in configs
                  if (c.get("cadence") or "").lower() == cadence]

    items = []
    for topic in topics:
        assessment = db.facade.get_latest_forecast_assessment_by_topic(topic)
        if not assessment:
            logger.info("Wiley delivery: skipping %s — no assessment yet", topic)
            continue
        forecast_run = db.facade.get_future_horizons_analysis(assessment.get("run_id"))
        prior = None
        if updates_only:
            # Look up the prior by TOPIC, not run_id — every horizons re-run
            # produces a fresh run_id, so a run_id-keyed lookup would treat
            # each new horizons run as a clean slate and surface the "first
            # assessment, nothing to compare" stub for every topic.
            prior = db.facade.get_prior_live_assessment(
                run_id=assessment.get("run_id"),
                before_assessed_at=assessment.get("assessed_at"),
                topic=topic,
            )
        items.append((assessment, forecast_run or {}, prior or None))
    return items


# Baseline provenance fields an overlay may carry per deck scenario.
BASIS_FIELDS = ("basis_kind", "basis_as_of", "basis_source_assessment_id",
                "basis_numerator", "basis_denominator", "basis_note")


def _with_overlay_basis(assessment: dict, overlay: Optional[dict]) -> dict:
    """Copy the overlay's baseline provenance onto each scenario's deck_info.

    Assessments copy deck_info from the overlay when they run, so rows written
    before 17 Oct 2026 carry consensus_pct with no record of where it came
    from. The overlay is the source of truth: when it records a basis_kind,
    its value and provenance replace the copy. Returns a new dict when
    anything changed; the caller's assessment is not mutated.
    """
    ds = (overlay or {}).get("deck_scenarios") or {}
    if not isinstance(ds, dict) or not ds:
        return assessment
    by_name = {str((m or {}).get("deck_scenario_name") or "").strip().lower(): m
               for m in ds.values() if isinstance(m, dict)}
    verdicts = assessment.get("scenario_verdicts")
    if not isinstance(verdicts, list):
        return assessment
    changed = False
    new_verdicts = []
    for v in verdicts:
        di = ((v or {}).get("top_articles") or {}).get("deck_info") if isinstance(v, dict) else None
        meta = None
        if isinstance(di, dict):
            meta = ds.get(di.get("deck_key")) or by_name.get(str(di.get("deck_scenario_name") or "").strip().lower())
        if not isinstance(meta, dict) or not meta.get("basis_kind"):
            new_verdicts.append(v)
            continue
        new_di = {**di, "consensus_pct": meta.get("consensus_pct"),
                  **{k: meta.get(k) for k in BASIS_FIELDS}}
        new_verdicts.append({**v, "top_articles": {**(v.get("top_articles") or {}), "deck_info": new_di}})
        changed = True
    if not changed:
        return assessment
    return {**assessment, "scenario_verdicts": new_verdicts}


def _apply_overlay_display_names(items: list) -> list:
    """For each bundle item, consult the topic's deck overlay JSON and rewrite
    ``assessment['topic']`` in-place to the overlay's ``display_name`` when one
    is set. The DB row is untouched — this is a presentation-layer relabel
    used by every downstream slide builder (which all read ``assessment.topic``).

    It also copies the overlay's baseline provenance (``basis_kind`` and
    friends) onto each scenario's deck_info, so every renderer knows whether
    a baseline is a measured share of sources or an AI estimate.
    """
    from app.services.forecast_assessment_service import _load_deck_overlay

    out = []
    for assessment, run, prior in items:
        original_topic = assessment.get("topic") or ""
        if not original_topic:
            out.append((assessment, run, prior))
            continue
        overlay = _load_deck_overlay(original_topic)
        assessment = _with_overlay_basis(assessment, overlay)
        display_name = (overlay or {}).get("display_name")
        if display_name and display_name != original_topic:
            # Mutate a shallow copy so the cached assessment object in the
            # caller (if any) isn't polluted.
            a = dict(assessment)
            a["topic"] = display_name
            # Mirror on summary so consensus drift line / exec summary etc.
            # also see the friendly name where they pull from there.
            summary = dict(a.get("summary") or {})
            if summary.get("topic") == original_topic:
                summary["topic"] = display_name
            a["summary"] = summary
            # Mirror on prior assessment too for diff calculations
            if prior:
                p = dict(prior)
                if p.get("topic") == original_topic:
                    p["topic"] = display_name
                prior = p
            assessment = a
        out.append((assessment, run, prior))
    return out


def _saved_brief_items(db, synth: dict) -> list:
    """The saved brief's topics as ``(assessment, None, None)``, relabelled.

    Looks each topic up the way the gates and the preview deck do
    (``latest_assessment_for_bundle_topic``), which also finds a topic saved
    under its display name. A direct lookup dropped such a topic from the
    HTML and Word exports while the gates still checked it."""
    from app.services.wiley_bundle_supervisor import latest_assessment_for_bundle_topic
    items = []
    for entry in (synth.get("topics") or []):
        topic = entry.get("topic") if isinstance(entry, dict) else entry
        if not topic:
            continue
        a = latest_assessment_for_bundle_topic(db, topic)
        if a:
            items.append((a, None, None))
    return _apply_overlay_display_names(items)


def _all_topics_with_assessments(db) -> list:
    """Distinct topics that have ever produced a live forecast assessment."""
    from app.database_models import t_forecast_assessments
    from sqlalchemy import select, distinct

    stmt = (
        select(distinct(t_forecast_assessments.c.topic))
        .where(t_forecast_assessments.c.mode == "live")
        .where(t_forecast_assessments.c.status == "completed")
        .order_by(t_forecast_assessments.c.topic.asc())
    )
    try:
        rows = db.facade._execute_with_rollback(stmt).fetchall()
        return [r[0] for r in rows if r and r[0]]
    except Exception as e:
        logger.error("Failed to list all assessment topics: %s", e)
        return []


async def _adopt_new_forecasts(cadence: str, period_label: str, progress_callback=None) -> dict:
    """Adopt each configured topic's newer forecast for this period
    (``forecast_tracker_monitor.adopt_new_forecasts_for_build``). A failed
    adoption stops the build: building on the old forecast would write this
    period's protocols for it. Topics kept on their forecast (a period
    already under way) are logged."""
    from app.tasks.forecast_tracker_monitor import BUNDLE_CADENCES, adopt_new_forecasts_for_build
    if cadence not in BUNDLE_CADENCES:
        return {}
    from app.database import get_database_instance
    db = get_database_instance()
    if db is None:  # no database at all (a unit test's stand-in); nothing to adopt
        return {}
    configs = db.facade.get_forecast_topic_delivery_configs() or []
    topics = [c["topic"] for c in configs if (c.get("cadence") or "").lower() == cadence and c.get("topic")]
    if progress_callback:
        try:
            progress_callback(1, "Checking for new forecasts to adopt")
        except Exception as e:  # noqa: BLE001
            logger.warning("progress_callback failed: %s", e)
    out = await adopt_new_forecasts_for_build(cadence, period_label, topics)
    for res in out.get("adopted") or []:
        logger.info("build %s %s adopted forecast run %s for %s (superseded run %s)", cadence, period_label,
                    res.get("run_id"), res.get("topic"), res.get("superseded_run_id"))
    for note in out.get("kept") or []:
        logger.info("build %s %s kept the forecast of record: %s", cadence, period_label, note)
    if out.get("failed"):
        from app.services.wiley_bundle_supervisor import BundleRequiresReviewError
        raise BundleRequiresReviewError(cadence, period_label, [
            {"severity": "error", "artefact_key": "assessments",
             "finding": f"a newer forecast could not be adopted, so the build stopped before reading it: {f}"}
            for f in out["failed"]])
    return out


async def _run_synthesis_pipeline(
    cadence: str,
    *,
    updates_only: bool,
    when: Optional[datetime],
    progress_callback,
) -> Tuple[list, str, dict, dict, Optional[str], list, Optional[str]]:
    """Resolve items + run the supervisor pipeline once.

    Returns ``(items, period_label, bundle_synth, eos_per_topic, verdict,
    review_findings, gated_hash)``. ``gated_hash`` is the evidence
    fingerprint the pipeline's input gates passed (None for a non-Wiley
    run). Both the PPTX and MD export paths consume this output
    so the heavy LLM work isn't duplicated.
    """
    from app.services.wiley_bundle_supervisor import run_pipeline
    from app.database import get_database_instance

    # A newer forecast on a topic becomes the forecast of record at the start
    # of the next period's build, before the items, the protocols or any
    # writer read the old one.
    await _adopt_new_forecasts(cadence, _period_label(cadence, when), progress_callback)

    # Priors are always loaded, and the writers always get them: one
    # publication snapshot serves the full and the updates-only deck, and
    # the scheduled send ships the updates deck. Until 19 Oct 2026 a full
    # build hid the priors from the writers, so the updates deck's diff
    # slides sat next to an exec letter that said there was no prior.
    all_items = _resolve_items(cadence, updates_only=True)
    items = list(all_items)
    if not items:
        raise ValueError(
            f"No topics configured for cadence='{cadence}'. "
            "Set per-topic cadence in the Forecast Tracker UI first."
        )

    # If a topic's deck overlay supplies a ``display_name``, override the
    # assessment's topic string in-memory so all downstream renderers see
    # the friendly name. The DB row keeps the long name (article collection
    # depends on it) — purely display-layer.
    items = _apply_overlay_display_names(items)
    runs_by_topic = {(a.get("topic") or "—"): (r, p)
                     for a, r, p in _apply_overlay_display_names(all_items)}

    period_label = _period_label(cadence, when)
    db = get_database_instance()

    # A rebuild writes new prose, so any release approval is void. It must
    # clear: a failed clear would leave the old approver on the row.
    clear_release_approval(cadence, period_label, "under_review")

    def _emit(pct, msg):
        if progress_callback:
            try:
                progress_callback(pct, msg)
            except Exception as e:
                logger.warning("progress_callback failed: %s", e)

    _emit(2, "Resolving topics and assessments")
    _emit(5, "Generating Black Swan & Wild Card scenarios per topic")
    eos_per_topic = await _ensure_eos_for_bundle(items)
    _emit(20, f"EOS scans complete for {len(eos_per_topic)} topics")

    SUPERVISOR_START = 20
    SUPERVISOR_END = 95
    final_payload = None
    verdict = None

    STAGE_LABELS = {
        "supervisor": "Supervisor planning",
        "briefing": "Drafting per-topic Briefing Synthesis",
        "recommendations": "Drafting Strategic Recommendations",
        "next_steps": "Drafting Next Steps",
        "cross_topic": "Synthesising cross-topic themes",
        "exec_summary": "Writing Executive Summary letter",
        "expert_commentary": "Drafting expert view on emerging themes",
        "humanize": "Stripping AI-slop tells from the prose",
        "reviewer": "LLM-as-judge reviewing all artefacts",
    }
    async for update in run_pipeline(items, cadence=cadence, period_label=period_label,
                                     eos_per_topic=eos_per_topic, runs_by_topic=runs_by_topic):
        stage = update.get("stage") or ""
        status = update.get("status") or ""
        sub_progress = float(update.get("progress") or 0)
        mapped_pct = SUPERVISOR_START + int((SUPERVISOR_END - SUPERVISOR_START) * sub_progress)
        label = STAGE_LABELS.get(stage, stage)
        if status == "started":
            _emit(mapped_pct, f"{label}…")
        elif status == "completed":
            _emit(mapped_pct, f"{label} — done")
        elif status == "skipped_already_approved":
            _emit(mapped_pct, "Reviewer skipped (period already approved)")
        if update.get("stage") == "complete":
            verdict = update.get("status")
            final_payload = update.get("payload") or {}
            bstate = (final_payload.get("bundle_state") or {}).get("terminal_state")
            _emit(95, f"Pipeline finished — verdict: {verdict}" + (f", {bstate}" if bstate else ""))

    bundle_synth = (final_payload or {}).get("bundle_payload") or {}
    review_findings = (final_payload or {}).get("findings") or []
    gated_hash = (final_payload or {}).get("gated_hash")
    return items, period_label, bundle_synth, eos_per_topic, verdict, review_findings, gated_hash


def _data_quality_note() -> Optional[str]:
    """Read data/wiley_horizons/collection_gap.json (written by
    detect_collection_gap.py) and render the deck's collection-gap caveat.
    Returns None when there's no detected gap."""
    import json
    import os
    path = os.path.join("data", "wiley_horizons", "collection_gap.json")
    try:
        with open(path) as f:
            g = json.load(f)
    except Exception:
        return None
    if not g.get("detected"):
        return None
    outage = ("a collection-pipeline interruption" if g.get("likely_pipeline_outage")
              else "reduced source coverage")
    return (
        f"Data note: {outage} between {g.get('start')} and {g.get('end')} "
        f"({g.get('days')} days) reduced article volume for this period. "
        "API-based sources (ArXiv, Semantic Scholar, news APIs) are backfilled "
        "where the provider window still allows; RSS-only items from that span "
        "are not recoverable. Findings for that window are correspondingly thinner."
    )


def _group_included_events(rows: list) -> dict:
    """``{topic: [event, …]}``, highest confidence first. Shared with the
    input gates, so their counts and the deck's come from the same rows."""
    out: dict = {}
    # Every included row counts. Duplicates are merged in the record
    # (merged_into, links inherited and re-judged), never dropped here:
    # until 17 Oct 2026 this loader collapsed near duplicates silently,
    # losing 13 confirming links and 8 distinct events. The build stops
    # while the duplicate detector has an undecided pair.
    for e in rows or []:
        out.setdefault(e.get("topic"), []).append(e)
    for evs in out.values():
        evs.sort(key=lambda e: (e.get("confidence") or 0), reverse=True)
    return out


def _events_by_topic(cadence: str, period_label: str) -> dict:
    """Group this period's deck-included extracted events by topic, for the
    per-trend evidence ledger. Returns ``{topic: [event, …]}``, or {} when
    the query fails. The Wiley exports never render with this: they use the
    events the gates loaded (``_require_gates``), which fail closed. Other
    callers (topic reports, the narrative review) still use it."""
    from app.database import get_database_instance
    db = get_database_instance()
    try:
        rows = db.facade.list_extracted_events(
            cadence=cadence, period_label=period_label, include_excluded=False,
        )
        return _group_included_events(rows)
    except Exception as e:
        logger.warning("events_by_topic load failed (%s/%s): %s", cadence, period_label, e)
        return {}


def _render_cache_dir() -> str:
    """Where rendered bundle PPTXs are cached so a single user flow doesn't
    render the deck twice. The job-start endpoint kicks off generation in a
    background task, then the UI follows up with ``GET /bundle.pptx`` — both
    paths funnel through :func:`generate_bundle`, so without a cache that's
    two full ~10-second matplotlib + python-pptx render passes per click."""
    import os, tempfile
    # Scoped by DB name — the shared dir was keyed only by period_label, so
    # two tenants with the same period would serve each other's decks.
    tenant = os.getenv("DB_NAME") or "default"
    d = os.path.join(tempfile.gettempdir(), f"wiley_bundle_render_cache_{tenant}")
    os.makedirs(d, exist_ok=True)
    return d


def _render_cache_key(cadence: str, period_label: str, updates_only: bool,
                      fingerprint: Optional[str] = None, publication_hash: Optional[str] = None) -> str:
    """Cache key for the rendered bundle PPTX.

    ``(cadence, period_label, updates_only)`` plus the ``render_hash`` from
    ``evidence_fingerprint(..., with_content=True)``. That hash covers every
    included event's id and last update, the per-scenario counts and
    coverage, the synthesis payload, the locked keys, each topic's summary
    and locked keys, the review status and the overlays. Any of those
    changing gives a new key, so an edit made anywhere misses the cache
    without needing an explicit invalidation. Until 19 Oct 2026 the key held
    evidence only, and a prose edit or lock left the old PPTX being served.
    No timestamps: the pipeline re-saves the row even when nothing changed.

    Since M3 (19 Oct 2026) the key also carries the publication snapshot's
    hash: the deck is rendered from the snapshot, so a new snapshot is a new
    deck."""
    safe_period = (period_label or "").replace(" ", "_").lower()
    suffix = "u" if updates_only else "f"
    fp = (fingerprint or "nofp")[:16]
    pub = f"__{publication_hash[:16]}" if publication_hash else ""
    return f"{cadence}__{safe_period}__{suffix}__{fp}{pub}.pptx"


def invalidate_render_cache(cadence: str, period_label: str) -> None:
    """Drop every cached PPTX for this period: both ``updates_only`` values and
    every fingerprint, plus the pre-fingerprint file names. Call sites:
    ``request-revision`` (analyst rejects the brief), the supervisor's
    ``_save_synthesis`` after every build or stage save, and the Step 8
    rebuild. The key covers the saved content, so this only clears disk;
    a stale file is never served."""
    import os
    d = _render_cache_dir()
    safe_period = (period_label or "").replace(" ", "_").lower()
    names = set()
    try:
        for name in os.listdir(d):
            for u in ("u", "f"):
                if name.startswith(f"{cadence}__{safe_period}__{u}__") or name == f"{cadence}_{safe_period}_{u}.pptx":
                    names.add(name)
    except Exception as e:
        logger.warning("render-cache list failed (%s): %s", d, e)
    for name in names:
        path = os.path.join(d, name)
        try:
            os.remove(path)
        except Exception as e:
            logger.warning("render-cache invalidate failed (%s): %s", path, e)


class _GatedFingerprint(dict):
    """The gates' fingerprint, carrying the one load of the saved brief and
    its events they ran on (``inputs``), so the render after them can use
    that load instead of reading the whole period again. A plain dict (a
    copy, or a test stub) has none, and the reader loads for itself."""
    inputs: Optional[dict] = None


def _gated_inputs(fp) -> Optional[dict]:
    return getattr(fp, "inputs", None)


def _require_gates(cadence: str, period_label: str) -> Tuple[dict, dict]:
    """Run the link audits and the input gates against the saved brief.
    Returns ``(fingerprint, events_by_topic)``; the fingerprint carries
    ``brief_key`` for the saved brief the gates read. Raises
    BundleRequiresReviewError when anything fails.

    Every render that does not run the full pipeline calls this: the cached
    PPTX, the HTML and the Word export. They are views of the saved brief, so
    they are held to the same inputs a fresh build is. The gates, the
    fingerprint and the render share one fail-closed load of the events, so
    a deck can never be rendered from a different (or failed) read than the
    one that passed the gates.
    """
    from app.services.wiley_bundle_supervisor import BundleRequiresReviewError, link_audit_findings
    from app.services.wiley_evidence_gates import _load_inputs, gate_findings, run_input_gates
    findings = link_audit_findings(cadence, period_label)
    try:
        inp = _load_inputs(cadence, period_label)
    except Exception as e:
        findings += gate_findings([f"input gates could not load the bundle inputs: {e}"])
        raise BundleRequiresReviewError(cadence, period_label, findings)
    findings += gate_findings(run_input_gates(cadence, period_label, inputs=inp))
    if findings:
        raise BundleRequiresReviewError(cadence, period_label, findings)
    fp = _fingerprint_or_raise(cadence, period_label, inp)
    try:
        key = _brief_key(inp["synth"], inp["items"])
    except Exception as e:
        raise BundleRequiresReviewError(cadence, period_label, gate_findings(
            [f"the deck overlays could not be read to key the brief: {e}"]))
    out = _GatedFingerprint({**fp, "brief_key": key})
    out.inputs = inp
    return out, inp["events_by_topic"]


def _brief_key(synth: dict, items=(), overlays: Optional[dict] = None) -> str:
    """"Is this still the brief we read?": ``wiley_publication.brief_key``,
    the one key the snapshot's source key is built on too. It covers the
    synthesis prose, the topic list and locks, each topic's prose, locks and
    scenario verdicts (with the overlay baselines in deck_info), and each
    topic's deck overlay. ``overlays`` None reads the overlays (raises on
    error). Until 19 Oct 2026 a second key here left out the verdicts and
    overlays, so an overlay re-tag between the claim checks and the freeze
    passed."""
    from app.services.wiley_publication import brief_key
    if overlays is None:
        from app.services.wiley_evidence_gates import deck_overlays
        overlays = {t: o for t, o in deck_overlays(list(items or [])).items() if o}
    return brief_key(synth or {}, list(items or []), overlays)


def _read_brief(cadence: str, period_label: str) -> tuple:
    """``(synth, items)``: the saved brief and its topics' saved assessments,
    read with the loader the input gates use, so the key compares like for
    like with the one the gates recorded. Raises on a failed read."""
    from app.services.wiley_evidence_gates import _load_inputs
    inp = _load_inputs(cadence, period_label)
    return inp["synth"], inp["items"]


async def require_all_gates(cadence: str, period_label: str) -> Tuple[dict, dict]:
    """``_require_gates`` plus the deterministic claim checks on the saved
    prose. Every render of the saved brief calls this: the cached deck, the
    HTML, the Word export and the editor's preview deck. Both sets of
    problems are reported together, so one pass shows all of them.

    The claim checks read the saved brief again. If an editor save landed
    between the input gates' read and the end of the checks, the brief that
    was checked is not the one on disk, so this fails and the caller asks
    for a retry. The returned fingerprint carries ``brief_key`` for the
    checked brief; the HTML and Word exports re-read the brief after this
    and check it against that key (``_checked_brief_items``)."""
    from app.services import wiley_bundle_supervisor as wbs
    from app.services.wiley_evidence_gates import gate_findings
    findings, result = [], None
    try:
        result = _require_gates(cadence, period_label)
    except wbs.BundleRequiresReviewError as e:
        findings = list(e.findings)
    findings += await wbs.narrative_gate_findings(cadence, period_label)
    if not findings and "brief_key" in (result[0] or {}):
        try:
            now, now_items = _read_brief(cadence, period_label)
            changed = _brief_key(now, now_items) != result[0]["brief_key"]
        except Exception as e:
            findings += gate_findings([f"could not re-read the saved brief after the checks: {e}"])
        else:
            if changed:
                findings += gate_findings(["the saved brief changed while the checks ran; export again"])
    if findings:
        raise wbs.BundleRequiresReviewError(cadence, period_label, findings)
    return result


def _checked_brief_items(db, cadence: str, period_label: str, fp: dict) -> tuple:
    """``(synth, items)``: the saved brief and its topics, read after the
    gates, for an export to render from. Both must be what the gates
    checked: an editor save in between would put unchecked prose in the
    export. The items are read here, with the brief, so a per-topic edit
    cannot slip in after this check either."""
    from app.services.wiley_bundle_supervisor import BundleRequiresReviewError
    from app.services.wiley_evidence_gates import gate_findings
    # Same topic lookup and relabelling as the gates' loader, so the keys match.
    synth = db.facade.get_forecast_bundle_synthesis(cadence, period_label) or {}
    items = _saved_brief_items(db, synth)
    try:
        changed = "brief_key" in (fp or {}) and _brief_key(synth, items) != fp["brief_key"]
    except Exception as e:
        raise BundleRequiresReviewError(cadence, period_label, gate_findings(
            [f"the deck overlays could not be read to check the brief: {e}"]))
    if changed:
        raise BundleRequiresReviewError(cadence, period_label, gate_findings(
            ["the saved brief changed after the checks ran; export again"]))
    return synth, items


def _checked_brief(db, cadence: str, period_label: str, fp: dict) -> dict:
    """The saved brief only; see ``_checked_brief_items``."""
    return _checked_brief_items(db, cadence, period_label, fp)[0]


def _fingerprint_or_raise(cadence: str, period_label: str, inp: dict) -> dict:
    """The render fingerprint (evidence plus saved content) for these inputs."""
    from app.services.wiley_bundle_supervisor import BundleRequiresReviewError
    from app.services.wiley_evidence_gates import evidence_fingerprint, gate_findings
    try:
        return evidence_fingerprint(cadence, period_label, inputs=inp, with_content=True)
    except Exception as e:
        raise BundleRequiresReviewError(cadence, period_label, gate_findings(
            [f"the evidence fingerprint could not be computed: {e}"]))


async def _gated_render_key(cadence: str, period_label: str, updates_only: bool, *, with_hash: bool = False,
                            allow_refreeze: bool = True, stale_check: bool = False):
    """Run every gate, then return the cache key: the render fingerprint and
    the hash of the publication snapshot the deck renders from. With
    ``with_hash``, ``(key, publication hash)``. With ``allow_refreeze``
    False, a snapshot that is not current raises instead of being frozen
    again from the saved prose. With ``stale_check``, a frozen assessment
    that is older than its evidence raises too (see frozen_stale_problems)."""
    fp, _events = await require_all_gates(cadence, period_label)
    snap, refrozen = await _publication_for_render(cadence, period_label, fp, allow_refreeze=allow_refreeze)
    if refrozen:
        fp = _fingerprint_after_freeze(cadence, period_label, fp)
    if stale_check:
        # The build serves a cached deck only when the controller would have
        # nothing to do: no scenario blocked, missing or stale. Otherwise the
        # build runs, so the controller retries a transient block or a
        # scenario a lock-out left unrun. Until 19 Oct 2026 a blocked
        # snapshot's cached deck came back on every Build press.
        from app.services.wiley_bundle_supervisor import BundleRequiresReviewError, bundle_state_from
        bstate = bundle_state_from(snap)
        if bstate.get("state") not in ("ready", "qualified"):
            raise BundleRequiresReviewError(cadence, period_label, _findings(
                [f"the cached publication is {bstate.get('state')}: "
                 + "; ".join(str(x) for x in (bstate.get("not_assessed") or [])[:6])], "assessments"))
    # Only a snapshot with ready or qualified scenarios can hold a stale one;
    # skip the brief read otherwise.
    if stale_check and any(isinstance(e, dict) and e.get("state") in ("ready", "qualified")
                           for e in (snap or {}).get("scenarios") or []):
        from app.services.wiley_bundle_supervisor import BundleRequiresReviewError
        from app.database import get_database_instance
        _synth, items = _checked_brief_items(get_database_instance(), cadence, period_label, fp)
        stale = await frozen_stale_problems(cadence, period_label, snap, items)
        if stale:
            raise BundleRequiresReviewError(cadence, period_label, _findings(stale, "assessments"))
    key = _render_cache_key(cadence, period_label, updates_only, fp.get("render_hash"), snap.get("hash"))
    return (key, snap.get("hash")) if with_hash else key


def _fingerprint_after_freeze(cadence: str, period_label: str, fp: dict) -> dict:
    """The fingerprint of the brief after an export froze a new snapshot
    into it. One load, not every gate again: only the snapshot section
    changed, and the brief key (which leaves the snapshot out) and the
    evidence hash must still be the gated ones, or an edit landed in
    between and the export is refused."""
    from app.services.wiley_bundle_supervisor import BundleRequiresReviewError
    from app.services.wiley_evidence_gates import _load_inputs, gate_findings
    try:
        inp = _load_inputs(cadence, period_label)
        key = _brief_key(inp["synth"], inp["items"])
    except Exception as e:
        raise BundleRequiresReviewError(cadence, period_label, gate_findings(
            [f"could not re-read the saved brief after the publication was frozen: {e}"]))
    new = _fingerprint_or_raise(cadence, period_label, inp)
    if (fp.get("brief_key") is not None and key != fp.get("brief_key")) or new.get("hash") != fp.get("hash"):
        raise BundleRequiresReviewError(cadence, period_label, gate_findings(
            ["the saved brief or its evidence changed while the publication was frozen; export again"]))
    out = _GatedFingerprint({**new, "brief_key": key})
    out.inputs = inp
    return out


def _findings(problems: list, key: str = "publication") -> list:
    return [{"severity": "error", "artefact_key": key, "finding": p} for p in problems]


def _saved_runs(cadence: str, items: list) -> dict:
    """{topic: (run, prior)} for the brief's topics, relabelled, for a
    snapshot frozen outside a build. Fails closed: a failed load, or a brief
    topic with no run, raises PublicationError. Until 19 Oct 2026 a failed
    load returned {}, and the export froze a snapshot with no forecast runs
    and no priors (every updates slide read "first assessment")."""
    from app.services.wiley_publication import PublicationError
    try:
        # With priors: the snapshot serves the updates-only deck too.
        runs = {a.get("topic"): (r, p) for a, r, p in
                _apply_overlay_display_names(_resolve_items(cadence, updates_only=True))}
    except Exception as e:
        raise PublicationError([f"the forecast runs could not be loaded for the publication: {e}; "
                                "export again"])
    # A forecast lookup that failed comes back as an empty run ({}): refuse it,
    # or the snapshot freezes with no horizons for that topic.
    missing = [a.get("topic") for a, _r, _p in items or []
               if a.get("topic") not in runs or not (runs.get(a.get("topic")) or (None,))[0]]
    if missing:
        raise PublicationError([f"no forecast run was found for {', '.join(str(t) for t in missing[:6])}, "
                                "so the publication would have no horizons or prior assessment for it; "
                                "build the bundle again"])
    return runs


def _saved_eos(db, items: list, prior_snap: Optional[dict] = None) -> dict:
    """{topic: [Black Swan scenarios]} for a snapshot frozen outside a build.
    The scenarios the current snapshot froze for that topic come first: the
    exec letter and the reviewer saw those. Only a topic the snapshot holds
    none for takes the latest saved scan within 90 days. Until 19 Oct 2026
    a newer saved scan won, so an editor's typo fix could swap the Black
    Swans slide under an unchanged letter. Fails closed: a failed read, or
    a topic with neither, raises PublicationError instead of freezing an
    empty Black Swans slide."""
    from app.services.wiley_publication import PublicationError
    frozen = ((prior_snap or {}).get("eos_per_topic") or {}) if isinstance(prior_snap, dict) else {}
    out, problems = {}, []
    for a, _r, _p in items or []:
        topic = a.get("topic") or ""
        if not topic:
            continue
        if frozen.get(topic):
            out[topic] = frozen[topic]
            continue
        try:
            saved = db.facade.get_latest_saved_eos_for_topic(topic, max_age_days=90)
        except Exception as e:
            problems.append(f"{topic}: the Black Swan scenarios could not be read: {e}")
            continue
        scenarios = (saved or {}).get("scenarios") or []
        if not scenarios:
            problems.append(f"{topic}: no Black Swan scenarios were saved in the last 90 days and the current "
                            "publication holds none; build the bundle again to generate them")
        out[topic] = scenarios
    if problems:
        raise PublicationError(problems)
    return out


_STALE_FOR_SEND = ("the publication snapshot is older than the saved brief or its evidence; build or approve "
                   "the bundle again")
_STALE_FOR_APPROVAL = ("the saved brief or its evidence changed since the files were last rendered, so the "
                       "publication you reviewed is not the current one; download the bundle again, review it, "
                       "then approve")


async def _publication_for_render(cadence: str, period_label: str, fp: dict, *,
                                  allow_refreeze: bool = True, stale_message: str = _STALE_FOR_SEND) -> tuple:
    """``(snapshot, refrozen)``: the publication snapshot an export renders
    from. Call only after the gates passed (``fp`` is their fingerprint).

    A snapshot that matches the saved brief and the gated evidence is used as
    it is. One that does not (an editor change, a lock, a Regenerate since
    the build) is frozen again from the checked brief when
    ``allow_refreeze``; prose written against another assessment version
    refuses to freeze, so it never reaches an export. The send path passes
    ``allow_refreeze=False``: what was approved is what is sent."""
    from app.services import wiley_publication as pub
    from app.services.wiley_bundle_supervisor import (BundleRequiresReviewError, _assessment_context,
                                                      freeze_publication)
    from app.services.wiley_evidence_gates import _load_inputs, gate_findings, snapshot_source
    from app.database import get_database_instance
    try:
        # The load the gates just ran on, when they passed it on; else one here.
        inp = _gated_inputs(fp) or _load_inputs(cadence, period_label)
        source = snapshot_source(inp)
    except Exception as e:
        raise BundleRequiresReviewError(cadence, period_label, gate_findings(
            [f"the saved brief could not be read for the publication: {e}"]))
    payload = inp.get("payload") or {}
    locked = list((inp.get("synth") or {}).get("locked_keys") or [])
    snap = payload.get(pub.PUBLICATION_KEY)
    if not pub.snapshot_problems(snap) and pub.is_current(snap, payload, inp["items"], locked, fp.get("hash"),
                                                          **source):
        return snap, False
    if not allow_refreeze:
        raise BundleRequiresReviewError(cadence, period_label, _findings(
            pub.snapshot_problems(snap) or [stale_message]))
    db = get_database_instance()
    try:
        actx = await _assessment_context(db, cadence, period_label, inp["items"])
        snap = freeze_publication(db, cadence, period_label, runs_by_topic=_saved_runs(cadence, inp["items"]),
                                  # The old snapshot's scans only when it is intact.
                                  eos_per_topic=_saved_eos(db, inp["items"],
                                                           None if pub.snapshot_problems(snap) else snap),
                                  evidence_hash=fp.get("hash"),
                                  actx=actx, frozen_by="export", brief_key=fp.get("brief_key"),
                                  inputs=_gated_inputs(fp))
    except pub.PublicationError as e:
        raise BundleRequiresReviewError(cadence, period_label, _findings(e.problems))
    return snap, True


def _build_snapshot_or_raise(cadence: str, period_label: str, inp: dict, fp: dict) -> dict:
    """The snapshot this build froze, from the saved brief just read. It
    must match that brief and the gated evidence."""
    from app.services import wiley_publication as pub
    from app.services.wiley_bundle_supervisor import BundleRequiresReviewError
    from app.services.wiley_evidence_gates import snapshot_source
    payload = inp.get("payload") or {}
    snap = payload.get(pub.PUBLICATION_KEY)
    problems = pub.snapshot_problems(snap)
    if not problems:
        try:
            source = snapshot_source(inp)
        except Exception as e:
            source, problems = None, [f"the deck overlays could not be read to check the publication: {e}"]
        if source is not None and not pub.is_current(snap, payload, inp["items"],
                                                     list((inp.get("synth") or {}).get("locked_keys") or []),
                                                     fp.get("hash"), **source):
            problems = ["the publication snapshot is not the brief this build saved; build again"]
    if problems:
        raise BundleRequiresReviewError(cadence, period_label, _findings(problems))
    return snap


def _render_kwargs(snap: dict) -> dict:
    """Renderer arguments from the snapshot alone."""
    from app.services.wiley_publication import render_inputs
    ri = render_inputs(snap)
    return {"items": ri["items"], "bundle_synthesis": ri["bundle_synthesis"],
            "eos_per_topic": ri["eos_per_topic"], "events_by_topic": ri["events_by_topic"],
            "publication": snap}


def _render_download(cadence: str, period_label: str, snap: dict, fmt: str, updates_only: bool) -> bytes:
    """One download, rendered exactly as the release manifest renders it, so
    the file a reviewer opens is byte for byte the file an approval covers.
    The review verdict is shown in the editor, not printed in the file."""
    from app.services import wiley_publication as pub
    from app.services.wiley_bundle_supervisor import BundleRequiresReviewError
    try:
        return _blob(pub.render_format(snap, fmt, updates_only=updates_only), snap)
    except pub.PublicationError as e:
        raise BundleRequiresReviewError(cadence, period_label, _findings(e.problems))


def _read_any_render_cache(cadence: str, period_label: str, updates_only: bool) -> bool:
    """True when some deck is cached for this period. Skips the gate queries
    on a cold cache, where the full build runs them anyway."""
    import os
    safe_period = (period_label or "").replace(" ", "_").lower()
    prefix = f"{cadence}__{safe_period}__{'u' if updates_only else 'f'}__"
    try:
        return any(n.startswith(prefix) for n in os.listdir(_render_cache_dir()))
    except Exception:
        return False


def _read_render_cache(key: str) -> Optional[bytes]:
    import os
    path = os.path.join(_render_cache_dir(), key)
    if os.path.exists(path):
        try:
            with open(path, "rb") as f:
                return f.read()
        except Exception as e:
            logger.warning("render-cache read failed (%s): %s", key, e)
    return None


def _write_render_cache(key: str, blob: bytes) -> None:
    import os
    path = os.path.join(_render_cache_dir(), key)
    try:
        with open(path, "wb") as f:
            f.write(blob)
    except Exception as e:
        logger.warning("render-cache write failed (%s): %s", key, e)


async def _saved_render_inputs(cadence: str, period_label: str, gated_hash: Optional[str],
                               items: list, bundle_synth: dict) -> tuple:
    """What a fresh build renders: ``(inputs, fingerprint, items, payload)``.

    One fail-closed load of the saved brief. The old loader returned {} on a
    query error, which rendered every scenario as 0/0 and then cached it.
    The gates ran before the writers, minutes ago; a link judge, a directed
    search or an editor change since then would put counts on the output
    that were never gated (acceptance 8), so the evidence hash must match.

    The prose comes from the saved row, not the pipeline's in-memory copy,
    so every export shows the same text: the narrative review repairs the
    saved row, and the events stage re-syncs What's Changed into it. Each
    topic's assessment is swapped for the saved one too; the run and prior
    assessment stay.

    The claim checks run again here on the saved prose. The pipeline ran them
    before the reviewer, which takes minutes; an editor save, a lock or a
    Regenerate in that window would otherwise reach the deck unchecked. The
    brief is then read once more and must match the one rendered.
    """
    from app.services import wiley_bundle_supervisor as wbs
    from app.services.wiley_bundle_supervisor import BundleRequiresReviewError
    from app.services.wiley_evidence_gates import _load_inputs, gate_findings
    try:
        inp = _load_inputs(cadence, period_label)
    except Exception as e:
        raise BundleRequiresReviewError(cadence, period_label, gate_findings(
            [f"the events could not be loaded for the render: {e}"]))
    fp = _fingerprint_or_raise(cadence, period_label, inp)
    if gated_hash is None or fp.get("hash") != gated_hash:
        raise BundleRequiresReviewError(cadence, period_label, gate_findings([
            "the evidence changed while the bundle was being written, so the output would show counts "
            "that were never gated; build again" if gated_hash else
            "the build did not record the evidence its gates passed, so the render cannot be checked "
            "against it"]))
    findings = await wbs.narrative_gate_findings(cadence, period_label)
    if findings:
        raise BundleRequiresReviewError(cadence, period_label, findings)
    try:
        again = _load_inputs(cadence, period_label)
    except Exception as e:
        raise BundleRequiresReviewError(cadence, period_label, gate_findings(
            [f"could not re-read the saved brief after the claim checks: {e}"]))
    try:
        changed = _brief_key(again["synth"], again["items"]) != _brief_key(inp["synth"], inp["items"])
    except Exception as e:
        raise BundleRequiresReviewError(cadence, period_label, gate_findings(
            [f"the deck overlays could not be read to check the brief: {e}"]))
    if changed:
        raise BundleRequiresReviewError(cadence, period_label, gate_findings(
            ["the saved brief changed while the claim checks ran; build again"]))
    saved = {a.get("topic"): a for a, _r, _p in inp["items"]}
    items = [(saved.get(a.get("topic"), a), r, p) for a, r, p in items]
    return inp, fp, items, (inp["payload"] or bundle_synth)


async def _awaited(value):
    """Await a coroutine; pass a plain value through (a test stub may return
    the tuple directly)."""
    import inspect
    return await value if inspect.isawaitable(value) else value


async def _render_saved_brief(cadence: str, period_label: str, fmt: str, updates_only: bool) -> tuple:
    """``(blob, included_topics, verdict, findings, fingerprint, snapshot)``:
    one download of the saved brief, rendered from its publication snapshot
    after every gate. No writer, reviewer or freeze of new prose runs, and
    the release approval is left alone (a stale snapshot is frozen again
    from the checked brief, which makes an approval of the old one stale)."""
    from app.database import get_database_instance
    db = get_database_instance()
    fp, _gated_events = await require_all_gates(cadence, period_label)
    _checked_brief_items(db, cadence, period_label, fp)
    snap, refrozen = await _publication_for_render(cadence, period_label, fp)
    if refrozen:
        # The freeze wrote the snapshot into the brief: key the cache by the
        # fingerprint of the brief as it is now.
        fp = _fingerprint_after_freeze(cadence, period_label, fp)
    kw = _render_kwargs(snap)
    review = db.facade.get_forecast_bundle_review(cadence, period_label) or {}
    blob = _render_download(cadence, period_label, snap, fmt, updates_only)
    included_topics = [(a.get("topic") or "—") for (a, _r, _p) in kw["items"]]
    return blob, included_topics, review.get("status"), review.get("reviewer_findings") or [], fp, snap


def _has_saved_brief(cadence: str, period_label: str) -> bool:
    from app.database import get_database_instance
    synth = get_database_instance().facade.get_forecast_bundle_synthesis(cadence, period_label) or {}
    return bool(synth.get("payload"))


async def generate_bundle(
    cadence: str,
    *,
    updates_only: bool = False,
    when: Optional[datetime] = None,
    progress_callback=None,
    from_saved: bool = False,
) -> Tuple[bytes, str, list, str, list]:
    """Build the bundle PPTX via the WileyBundleSupervisor multi-agent pipeline.

    ``from_saved`` (the download route): when the period has a saved brief,
    render it from its publication snapshot after the gates, and never run
    the writers. A download used to fall through to the full pipeline on a
    cold render cache (any editor save empties it), which cleared the
    release approval and paid for every writer again. With no saved brief
    yet, the pipeline runs as before.

    Wraps :func:`_run_synthesis_pipeline` and renders to PPTX. Even when the
    reviewer flags errors, still renders the PPTX (with a banner slide) — the
    user wants to look at the draft. The send path blocks separately.

    Render output is cached by synthesis-content hash so the "background job
    builds blob → GET downloads blob" round-trip doesn't render twice.
    """

    def _emit(pct, msg):
        if progress_callback:
            try:
                progress_callback(pct, msg)
            except Exception as e:
                logger.warning("progress_callback failed: %s", e)

    # Fast path: if the rendered blob is already cached for this period,
    # skip the entire pipeline. The cache is invalidated by analyst
    # actions (``request-revision``) and manual edits, so hitting it means
    # nothing has changed since the last render.
    # The input gates run first, here too: until 17 Oct 2026 this path
    # returned the cached deck before any gate ran.
    # The build job (from_saved False) uses a cached deck only when the saved
    # brief passes every gate as it stands and its snapshot is current. Any
    # gate or freeze refusal there is about the OLD prose, which this build
    # is about to rewrite, so the build runs the pipeline instead. Until
    # 19 Oct 2026 the refusal stopped the build, and only request-revision
    # (which empties the cache) let a rebuild start.
    period_label = _period_label(cadence, when)
    cached = None
    if _read_any_render_cache(cadence, period_label, updates_only):
        from app.services.wiley_bundle_supervisor import BundleRequiresReviewError
        try:
            # The build also refuses the cache when a frozen assessment is
            # stale: the render key does not cover non-deck events or source
            # captures, so only a rebuild re-assesses it. Until 19 Oct 2026
            # the build served the cached deck and approval refused it again.
            cache_key, cached_pub = await _gated_render_key(cadence, period_label, updates_only, with_hash=True,
                                                            allow_refreeze=from_saved,
                                                            stale_check=not from_saved)
        except BundleRequiresReviewError as e:
            if from_saved:
                raise
            logger.info("cached deck for %s/%s not reusable (%d findings); running the build",
                        cadence, period_label, len(e.findings or []))
        else:
            cached = _read_render_cache(cache_key)
            if cached is not None:
                # The key holds the publication hash, so the bytes are that publication's.
                cached = _blob(cached, {"hash": cached_pub})
    if cached is None and from_saved and _has_saved_brief(cadence, period_label):
        _emit(50, "Rendering the saved brief")
        blob, included_topics, verdict, review_findings, fp, snap = await _render_saved_brief(
            cadence, period_label, "pptx", updates_only)
        _write_render_cache(_render_cache_key(cadence, period_label, updates_only, fp.get("render_hash"),
                                              snap.get("hash")), blob)
        _emit(100, "Rendered PPTX from the saved brief")
        return blob, period_label, included_topics, verdict, review_findings
    if cached is not None:
        _emit(100, "Returning cached PPTX")
        from app.database import get_database_instance
        db = get_database_instance()
        review = db.facade.get_forecast_bundle_review(cadence, period_label) or {}
        verdict = review.get("status")
        findings = review.get("reviewer_findings") or []
        # Topic list is needed by callers; synth.topics may be a list of
        # strings OR a list of dicts depending on cadence — handle both.
        synth = db.facade.get_forecast_bundle_synthesis(cadence, period_label) or {}
        topics: list = []
        for t in (synth.get("topics") or []):
            if isinstance(t, str):
                topics.append(t)
            elif isinstance(t, dict) and t.get("topic"):
                topics.append(t["topic"])
        return cached, period_label, topics, verdict, findings

    res = await _run_synthesis_pipeline(
        cadence, updates_only=updates_only, when=when,
        progress_callback=progress_callback,
    )
    items, period_label, bundle_synth, eos_per_topic, verdict, review_findings = res[:6]
    gated_hash = res[6] if len(res) > 6 else None

    included_topics = [(a.get("topic") or "—") for (a, _r, _p) in items]
    inp, fp, items, bundle_synth = await _awaited(
        _saved_render_inputs(cadence, period_label, gated_hash, items, bundle_synth))
    # The deck renders from the publication snapshot the build froze, only.
    snap = _build_snapshot_or_raise(cadence, period_label, inp, fp)
    kw = _render_kwargs(snap)
    included_topics = [(a.get("topic") or "—") for (a, _r, _p) in kw["items"]]

    _emit(96, "Rendering PPTX")
    # The same bytes the release manifest hashes (wiley_publication.render_format).
    blob = _render_download(cadence, period_label, snap, "pptx", updates_only)
    # The pipeline ran the gates; key the blob by the inputs it rendered.
    _write_render_cache(_render_cache_key(cadence, period_label, updates_only, fp.get("render_hash"),
                                          snap.get("hash")), blob)
    return blob, period_label, included_topics, verdict, review_findings


async def generate_bundle_docx(
    cadence: str,
    *,
    updates_only: bool = False,
    when: Optional[datetime] = None,
    progress_callback=None,
) -> Tuple[bytes, str, list, str, list]:
    """Build a focused .docx executive briefing.

    Not a slide-by-slide dump — the docx is positioned as the emailable
    standalone briefing. It includes the rewritten exec-summary letter,
    the cross-cutting themes, the executive decision framework, and a
    one-paragraph-per-topic appendix. Source data is identical to the
    PPTX/Markdown paths; only the renderer differs.
    """

    def _emit(pct, msg):
        if progress_callback:
            try:
                progress_callback(pct, msg)
            except Exception as e:
                logger.warning("progress_callback failed: %s", e)

    # Render from the ALREADY-GENERATED synthesis (cached in
    # forecast_bundle_synthesis), exactly like the HTML path — NOT by
    # re-running the multi-agent pipeline. Re-running made every Word export
    # fire the whole LLM chain (minutes; looked like it never finished) and
    # could clobber analyst edits. The .docx is a *view* of the curated brief.
    from app.database import get_database_instance
    db = get_database_instance()
    period_label = _period_label(cadence, when)
    synth = db.facade.get_forecast_bundle_synthesis(cadence, period_label) or {}
    if not synth.get("payload"):
        raise ValueError(
            f"No generated brief for {cadence}/{period_label} yet — "
            "generate the bundle first, then export Word."
        )
    # A view of the saved brief, so the same gates as the cached deck.
    # It renders the events those gates passed: without them the scenario
    # table is left out of the Word export.
    fp, gated_events = await require_all_gates(cadence, period_label)
    synth, items = _checked_brief_items(db, cadence, period_label, fp)
    _emit(40, "Loading generated brief")
    # Rendered from the publication snapshot only (M3).
    snap, _refrozen = await _publication_for_render(cadence, period_label, fp)
    kw = _render_kwargs(snap)
    review = db.facade.get_forecast_bundle_review(cadence, period_label) or {}
    verdict = review.get("status")
    review_findings = review.get("reviewer_findings")

    _emit(96, "Rendering Word document")
    blob = _render_download(cadence, period_label, snap, "docx", updates_only)
    included_topics = [(a.get("topic") or "—") for (a, _r, _p) in kw["items"]]
    return blob, period_label, included_topics, verdict, review_findings


async def generate_bundle_markdown(
    cadence: str,
    *,
    updates_only: bool = False,
    when: Optional[datetime] = None,
    progress_callback=None,
) -> Tuple[bytes, str, list, str, list]:
    """Markdown export of the saved brief, for review.

    A view, like the HTML and Word exports: every gate, then the publication
    snapshot, then the Markdown renderer. It never re-runs the writers. Until
    19 Oct 2026 it ran the whole pipeline, which cleared the release
    approval and paid for every writer and the reviewer on each download."""
    period_label = _period_label(cadence, when)
    if not _has_saved_brief(cadence, period_label):
        raise ValueError(
            f"No generated brief for {cadence}/{period_label} yet — "
            "generate the bundle first, then export Markdown."
        )
    if progress_callback:
        try:
            progress_callback(50, "Rendering Markdown from the saved brief")
        except Exception as e:
            logger.warning("progress_callback failed: %s", e)
    blob, included_topics, verdict, review_findings, _fp, _snap = await _render_saved_brief(
        cadence, period_label, "md", updates_only)
    return blob, period_label, included_topics, verdict, review_findings


async def generate_bundle_html(
    cadence: str,
    *,
    updates_only: bool = False,
    when: Optional[datetime] = None,
    progress_callback=None,
) -> Tuple[bytes, str, list, str, list]:
    """Build the self-contained interactive HTML bundle.

    Unlike the PPTX/DOCX/MD paths, this renders from the ALREADY-GENERATED
    synthesis + events (cached in forecast_bundle_synthesis + extracted_events)
    rather than re-running the multi-agent pipeline. The HTML is a *view* of
    the brief, not a regeneration — so it's fast (no LLM calls) and doesn't
    re-trigger the agent chain. Generate the bundle (PPTX) first to produce
    the synthesis; this then renders it.
    """
    from app.database import get_database_instance

    db = get_database_instance()
    period_label = _period_label(cadence, when)
    synth = db.facade.get_forecast_bundle_synthesis(cadence, period_label) or {}
    if not synth.get("payload"):
        raise ValueError(
            f"No generated brief for {cadence}/{period_label} yet — "
            "generate the bundle (PPTX) first, then export HTML."
        )

    # A view of the saved brief, so the same gates as the cached deck, and
    # it renders the events those gates passed.
    fp, gated_events = await require_all_gates(cadence, period_label)
    # The same items the deck used, from the cached topic list, relabelled
    # with the overlay display names (16 Oct 2026, P1-02), read with the
    # checked brief.
    synth, items = _checked_brief_items(db, cadence, period_label, fp)
    # Rendered from the publication snapshot only (M3).
    snap, _refrozen = await _publication_for_render(cadence, period_label, fp)
    kw = _render_kwargs(snap)

    review = db.facade.get_forecast_bundle_review(cadence, period_label) or {}
    blob = _render_download(cadence, period_label, snap, "html", updates_only)
    included_topics = [(a.get("topic") or "—") for (a, _r, _p) in kw["items"]]
    return blob, period_label, included_topics, review.get("status"), review.get("reviewer_findings")


async def _ensure_eos_for_bundle(items: list) -> dict:
    """For every topic in the bundle, return its most recent EOS scenarios.

    If a topic has no scan ≤90d old, trigger a fresh generation via
    :class:`ExtremeOutlierService.run_generation` and persist into
    ``saved_eos``. Returns ``{topic: [scenarios]}``.
    """
    from app.database import get_database_instance
    from app.services.extreme_outlier_service import ExtremeOutlierService

    db = get_database_instance()
    out = {}
    for assessment, _run, _prior in items:
        topic = assessment.get("topic") or ""
        if not topic:
            continue
        cached = db.facade.get_latest_saved_eos_for_topic(topic, max_age_days=90)
        if cached and cached.get("scenarios"):
            out[topic] = cached.get("scenarios") or []
            continue

        logger.info("EOS scan stale or absent for '%s' — triggering fresh generation", topic)
        try:
            service = ExtremeOutlierService()
            scenarios = []
            final = None
            async for update in service.run_generation(
                topic=topic,
                source_analysis={
                    "topic": topic,
                    "scenarios": [
                        {
                            "title": v.get("scenario_title"),
                            "horizon": v.get("horizon_type"),
                        }
                        for v in (assessment.get("scenario_verdicts") or [])
                        if v.get("verdict_label") != "Done"
                    ],
                    "summary": assessment.get("summary") or {},
                },
            ):
                if update.get("stage") == "complete" and update.get("status") == "success":
                    final = update
                    scenarios = update.get("scenarios") or []
            if scenarios:
                try:
                    # saved_eos.username is FK-bound to users.username, so we
                    # need to attribute system-generated scans to a real user.
                    # 'admin' is the canonical system account across all
                    # tenants. If it's missing the EOS cache silently won't
                    # persist; the bundle will still render but next quarter
                    # has to re-run all the scans.
                    db.facade.create_saved_eos(
                        topic=topic,
                        username="admin",
                        name=f"Bundle EOS · {topic} · {datetime.now(timezone.utc).strftime('%Y-%m-%d')}",
                        scenarios=scenarios,
                        config=(final or {}).get("metadata", {}).get("config") or {},
                        metadata={"source": "wiley_bundle"},
                        articles_used=0,
                        article_uris=[],
                        model_used="eos",
                        time_horizon="5-15 years",
                        scenario_count=len(scenarios),
                        description="Auto-generated for quarterly Wiley bundle",
                    )
                except Exception as e:
                    logger.warning("Failed to persist fresh EOS for %s: %s", topic, e)
            out[topic] = scenarios
        except Exception as e:
            logger.warning("EOS generation failed for '%s': %s — skipping", topic, e)
            out[topic] = []
    return out


# Statuses an editor change leaves alone: the reviewer's errors still
# stand, or a build is running or has not run.
_HELD_STATUSES = ("revision_requested", "under_review", "awaiting_synth")


def clear_release_approval(cadence: str, period_label: str, status: str, *,
                           keep_held: bool = False) -> None:
    """Void any release approval and set the review status.

    The facade's upsert keeps a field it is not given (COALESCE), so it can
    never clear approved_by. Every rebuild, Regenerate and prose edit calls
    this. ``keep_held`` (editor changes) keeps a status in _HELD_STATUSES,
    so an edit does not hide the reviewer's errors. Raises when the write
    fails."""
    from sqlalchemy import text as sa_text
    from app.database import get_database_instance
    new_status = (":s" if not keep_held else
                  "CASE WHEN forecast_bundle_review.status = ANY(CAST(:held AS text[])) "
                  "THEN forecast_bundle_review.status ELSE :s END")
    params = {"c": cadence, "p": period_label, "s": status}
    if keep_held:
        params["held"] = list(_HELD_STATUSES)
    get_database_instance().facade._execute_with_rollback(sa_text(
        "INSERT INTO forecast_bundle_review (cadence, period_label, status) VALUES (:c, :p, :s) "
        f"ON CONFLICT (cadence, period_label) DO UPDATE SET status = {new_status}, approved_by = NULL, "
        "approved_at = NULL, updated_at = NOW()"), params, operation_name="clear release approval")


def release_problems(review: dict, record, fp: dict) -> list:
    """Why the content in ``fp`` may not be sent (pure). Empty when a person
    approved exactly this evidence and content.

    ``review`` is the review row; ``record`` is the approval record saved in
    the payload when the person approved; ``fp`` is the fingerprint the
    gates just computed. The record's ``release_hash`` covers the evidence,
    the saved prose, the locks and the overlays, so any change after the
    approval voids it, even one that did not clear the row."""
    from app.services.wiley_evidence_gates import _ts
    review = review or {}
    out = _row_problems(review)
    if not isinstance(record, dict) or not record.get("release_hash"):
        out.append("there is no record of what was approved; approve the bundle again")
        return out
    if record.get("release_hash") != (fp or {}).get("release_hash"):
        out.append("the evidence, prose, locks or overlays changed after the approval; "
                   "review the bundle and approve it again")
    if review.get("approved_by") and (record.get("approved_by") != review.get("approved_by")
                                      or _ts(record.get("approved_at")) != _ts(review.get("approved_at"))):
        out.append("the approval on the review row is not the recorded approval; approve the bundle again")
    return out


async def frozen_stale_problems(cadence: str, period_label: str, snap: dict, items: list) -> list:
    """Scenarios the snapshot froze as ready or qualified whose assessment is
    older than its evidence now. The evidence fingerprint the snapshot is
    keyed on leaves out event text, passages and candidate links, so a
    revised event does not make the snapshot stale; this re-check does.
    Approval and send both refuse on any problem."""
    from app.services.wiley_bundle_supervisor import _assessment_context
    from app.services.wiley_publication import _key
    from app.database import get_database_instance
    usable = {(_key(e.get("topic")), _key(e.get("scenario"))) for e in (snap or {}).get("scenarios") or []
              if isinstance(e, dict) and e.get("state") in ("ready", "qualified")}
    if not usable:
        return []
    try:
        actx = await _assessment_context(get_database_instance(), cadence, period_label, items)
    except Exception as e:
        return [f"the scenario assessments could not be re-checked against their evidence: {e}"]
    if actx.get("read_error"):
        return [f"the saved scenario assessments could not be read ({actx['read_error']}), so they could not be "
                "re-checked against their evidence"]
    if not actx.get("freshness_checked", True):
        return ["the evidence behind the scenario assessments could not be re-read, so an assessment older than "
                "its evidence would not be caught; try again when the evidence can be read"]
    return [f"{t} / {n}: the assessment is older than its evidence now ({why}); build the bundle again so it is "
            "re-assessed, then review and approve" for (t, n), why in sorted((actx.get("stale") or {}).items())
            if (_key(t), _key(n)) in usable]


def _row_problems(review: dict) -> list:
    """What the review row alone says against a release."""
    review = review or {}
    out = []
    if review.get("status") != "approved":
        out.append(f"the bundle is not approved for release (status {review.get('status') or 'missing'}); "
                   "a person must approve it")
    if not review.get("approved_by"):
        out.append("no approver is recorded on the review row")
    if not review.get("approved_at"):
        out.append("no approval time is recorded on the review row")
    return out


def release_files(snap: dict, *, updates_only: bool) -> tuple:
    """``(files, manifest, problems)``: every format rendered from the
    snapshot, its release manifest, and the cross-format problems (empty
    when every file agrees with the snapshot)."""
    from app.services import wiley_publication as pub
    files = pub.render_all(snap, updates_only=updates_only)
    return files, pub.build_manifest(snap, files), pub.cross_format_problems(snap, files)


def _flag(updates_only: bool) -> str:
    return "updates" if updates_only else "full"


async def approve_release(cadence: str, period_label: str, approved_by: str, *,
                          publication_hash: Optional[str] = None, manifest_hash: Optional[str] = None,
                          override_reviewer: bool = False) -> dict:
    """A person approves the saved bundle for release.

    Every gate runs first: a bundle that fails one cannot be approved. The
    approval binds to the stored publication snapshot, the one the review
    downloads were rendered from. It never freezes a new one: a snapshot
    older than the saved brief is refused as stale, and the reviewer
    downloads the current files first. ``publication_hash`` (every download
    returns it in X-Publication-Hash) or ``manifest_hash`` is what the
    reviewer saw. One of them is required, and a different one is refused:
    an approval that names no files would bind whatever is current.
    A blocked bundle (any scenario blocked, missing or stale) is refused.

    Every format is rendered from the snapshot and checked against it (the
    cross-format check); any mismatch blocks. The record keeps the full
    snapshot, the manifests (publication hash, sha256 of each rendered
    file, renderer version) for the full and the updates-only release, and
    the earlier approvals, then the review row is set. The send path
    compares all of them.

    While the row is revision_requested, or the LLM reviewer's findings hold
    an error, the approval is refused unless ``override_reviewer`` is set:
    the person approves over those errors knowingly, and the record names
    them."""
    from app.services import wiley_publication as pub
    from app.services.wiley_bundle_supervisor import BundleRequiresReviewError
    from app.services.wiley_evidence_gates import RELEASE_KEY, gate_findings
    from app.database import get_database_instance
    who = (approved_by or "").strip()
    if not who:
        raise ValueError("an approver is required")
    if not (publication_hash or manifest_hash):
        raise BundleRequiresReviewError(cadence, period_label, _findings(
            ["the approval does not name the files you reviewed; download the bundle (the download returns "
             "its publication hash in X-Publication-Hash), review it, then approve with that hash"]))
    fp, _events = await require_all_gates(cadence, period_label)
    snap, _refrozen = await _publication_for_render(cadence, period_label, fp, allow_refreeze=False,
                                                    stale_message=_STALE_FOR_APPROVAL)
    if publication_hash and publication_hash != snap.get("hash"):
        raise BundleRequiresReviewError(cadence, period_label, _findings(
            [f"the files you reviewed are publication {str(publication_hash)[:12]}, and the current "
             f"publication is {str(snap.get('hash'))[:12]}; download the bundle again, review it, then approve"]))
    # Worked out from the frozen scenarios, not read from a stored field.
    from app.services.wiley_bundle_supervisor import bundle_state_from, review_only_note
    bstate = bundle_state_from(snap)
    if bstate["state"] == "blocked":
        raise BundleRequiresReviewError(cadence, period_label, _findings(
            ["the bundle is blocked (blocked_final_report) and cannot be approved for release: "
             + review_only_note(cadence) + "; ".join(bstate["not_assessed"][:12]) + (" ..." if len(bstate["not_assessed"]) > 12 else "")],
            "assessments"))
    db = get_database_instance()
    synth, items = _checked_brief_items(db, cadence, period_label, fp)
    if not (synth or {}).get("payload") or not items or not fp.get("release_hash"):
        raise BundleRequiresReviewError(cadence, period_label, gate_findings(
            ["there is no saved bundle with topics to approve; build it first"]))
    payload = synth.get("payload") or {}
    if (payload.get(pub.PUBLICATION_KEY) or {}).get("hash") != snap.get("hash"):
        raise BundleRequiresReviewError(cadence, period_label, _findings(
            ["the publication snapshot changed while the approval was being prepared; approve again"]))
    stale = await frozen_stale_problems(cadence, period_label, snap, items)
    if stale:
        raise BundleRequiresReviewError(cadence, period_label, _findings(stale, "assessments"))
    manifests, problems = {}, []
    for updates_only in (False, True):
        _files, manifest, cross = release_files(snap, updates_only=updates_only)
        manifests[_flag(updates_only)] = manifest
        problems += [f"{_flag(updates_only)} release: {p}" for p in cross]
    if problems:
        raise BundleRequiresReviewError(cadence, period_label, _findings(problems, "cross_format"))
    if manifest_hash and manifest_hash not in {m.get("manifest_hash") for m in manifests.values()}:
        raise BundleRequiresReviewError(cadence, period_label, _findings(
            ["the files you reviewed do not match the release files rendered now; download the bundle "
             "again, review it, then approve"]))
    # The LLM reviewer's open errors. A person may approve over them (the
    # one human step), but only by saying so, and the record names them.
    review = db.facade.get_forecast_bundle_review(cadence, period_label) or {}
    open_errors = [str(f.get("finding") or "")[:300] for f in (review.get("reviewer_findings") or [])
                   if isinstance(f, dict) and f.get("severity") == "error"]
    if (review.get("status") == "revision_requested" or open_errors) and not override_reviewer:
        held = (f"the reviewer's verdict is {review.get('status')}" if review.get("status") == "revision_requested"
                else "the reviewer's findings hold errors")
        raise BundleRequiresReviewError(cadence, period_label, _findings(
            [f"{held} ({len(open_errors)} open): " + "; ".join(open_errors[:6])
             + (" ..." if len(open_errors) > 6 else "")
             + ". Regenerate the flagged stages, or approve over the reviewer (override_reviewer)"],
            "reviewer"))
    now = datetime.now(timezone.utc)
    db.facade.update_bundle_payload_section(cadence, period_label, RELEASE_KEY, {
        "review_status_at_approval": review.get("status"),
        "approved_over_reviewer_errors": open_errors,
        "override_reviewer": bool(override_reviewer),
        "release_hash": fp["release_hash"], "render_hash": fp.get("render_hash"),
        "publication_hash": snap.get("hash"), "manifests": manifests,
        "reviewed_hash": publication_hash or manifest_hash,
        "bundle_state": bstate["state"], "terminal_state": bstate["terminal_state"],
        "approved_by": who, "approved_at": now.isoformat(),
        # Kept so a later refreeze cannot lose what was approved.
        "snapshot": snap, "sends": [],
        "history": pub.carried_history(payload.get(RELEASE_KEY))}, edited_by=f"approval:{who}")
    return db.facade.upsert_forecast_bundle_review(cadence, period_label, status="approved",
                                                   approved_by=who, approved_at=now)


def _record_send(cadence: str, period_label: str, record: dict, manifest: dict, recipients: list,
                 updates_only: bool, *, status: str = "sent", replace_last: bool = False) -> list:
    """Add a send to the approval record (payload ``release_approval``):
    when, to whom, the manifest of the files that went out, and ``status``
    ("sending" before the email, then "sent" or "failed"). With
    ``replace_last`` the entry replaces the "sending" one written before
    the email. Returns the saved list. The record already holds the full
    approved snapshot, and a record with any send keeps it in history."""
    from app.database import get_database_instance
    from app.services import wiley_publication as pub
    from app.services.wiley_evidence_gates import RELEASE_KEY
    sends = list((record or {}).get("sends") or [])
    if replace_last and sends and sends[-1].get("status") == "sending":
        sends.pop()
    entry = pub.send_entry(manifest, sent_at=datetime.now(timezone.utc).isoformat(),
                           recipients=recipients, flag=_flag(updates_only))
    entry["status"] = status
    sends.append(entry)
    get_database_instance().facade.set_bundle_payload_path(cadence, period_label, RELEASE_KEY, "sends", sends)
    if isinstance(record, dict):
        record["sends"] = sends
    return sends


async def _approved_release(cadence: str, period_label: str) -> tuple:
    """``(review, synth, items, events_by_topic, snapshot, record)`` for a
    release a person approved and nothing has changed since. Raises
    ReleaseNotApprovedError otherwise, or BundleRequiresReviewError when a
    gate fails. A missing manifest or snapshot refuses: what is sent must be
    exactly what was approved."""
    from app.services.wiley_bundle_supervisor import ReleaseNotApprovedError
    from app.services.wiley_evidence_gates import RELEASE_KEY, gate_findings
    from app.database import get_database_instance
    db = get_database_instance()
    review = db.facade.get_forecast_bundle_review(cadence, period_label) or {}
    # The row alone already fails: no need to run the gates.
    early = _row_problems(review)
    if early:
        raise ReleaseNotApprovedError(cadence, period_label, gate_findings(early))
    fp, events_by_topic = await require_all_gates(cadence, period_label)
    synth, items = _checked_brief_items(db, cadence, period_label, fp)
    record = ((synth or {}).get("payload") or {}).get(RELEASE_KEY)
    problems = release_problems(review, record, fp)
    if not problems and not (record or {}).get("manifests"):
        problems.append("the approval names no release manifest; approve the bundle again")
    if problems:
        raise ReleaseNotApprovedError(cadence, period_label, gate_findings(problems))
    try:
        snap, _r = await _publication_for_render(cadence, period_label, fp, allow_refreeze=False)
    except Exception as e:
        raise ReleaseNotApprovedError(cadence, period_label, gate_findings(
            [f"the approved publication cannot be used: {e}"]))
    if snap.get("hash") != record.get("publication_hash"):
        raise ReleaseNotApprovedError(cadence, period_label, gate_findings(
            ["the publication changed after the approval; review it and approve it again"]))
    stale = await frozen_stale_problems(cadence, period_label, snap, items)
    if stale:
        raise ReleaseNotApprovedError(cadence, period_label, gate_findings(stale))
    return review, synth, items, events_by_topic, snap, record


def latest_unsent_approved_period(cadence: str) -> Optional[str]:
    """The most recently approved period of ``cadence`` that has not been
    sent, or None. The scheduled send uses it: on the 1st of a quarter the
    period that has just begun has no approval yet, so sending "the current
    period" always refused. A period whose approval record already holds a
    "sent" or "sending" entry counts as sent even when shipped_at was not
    written, so a failed shipped_at write cannot cause a second email.
    Raises when the read fails."""
    from sqlalchemy import text as sa_text
    from app.database import get_database_instance
    rows = get_database_instance().facade._fetchall_with_rollback(sa_text(
        "SELECT r.period_label FROM forecast_bundle_review r "
        "LEFT JOIN forecast_bundle_synthesis s ON s.cadence = r.cadence AND s.period_label = r.period_label "
        "WHERE r.cadence = :c AND r.status = 'approved' "
        "AND r.approved_by IS NOT NULL AND r.approved_at IS NOT NULL AND r.shipped_at IS NULL "
        "AND NOT EXISTS (SELECT 1 FROM jsonb_array_elements(CASE WHEN jsonb_typeof("
        "s.payload->'release_approval'->'sends') = 'array' THEN s.payload->'release_approval'->'sends' "
        "ELSE '[]'::jsonb END) e WHERE e->>'status' IN ('sent', 'sending')) "
        "ORDER BY r.approved_at DESC LIMIT 1"), {"c": cadence},
        operation_name="latest unsent approved period", mappings=True)
    rows = list(rows or [])
    return dict(rows[0]).get("period_label") if rows else None


def already_sent(record) -> bool:
    """True when the approval record's send log holds a "sent" or
    "sending" entry (pure). Approval resets the log, so any such entry
    belongs to the current approval."""
    sends = (record or {}).get("sends") if isinstance(record, dict) else None
    return any(isinstance(e, dict) and e.get("status") in ("sent", "sending") for e in (sends or []))


def _delivery_topic(topic: str, configured: dict) -> str:
    """The delivery config's topic for a bundle topic. The bundle names a
    topic by its overlay display name ("Scientific Publishing"); the
    delivery config holds the source name ("Scientific Publishers - General
    Monitoring")."""
    if topic in configured:
        return topic
    try:
        from app.services.forecast_assessment_service import source_topic_for_display_name
        src = source_topic_for_display_name(topic)
    except Exception:
        src = None
    return src if src and src in configured else topic


async def deliver_bundle(
    cadence: str,
    *,
    updates_only: bool = True,
    when: Optional[datetime] = None,
    period_label: Optional[str] = None,
    scheduled: bool = False,
) -> dict:
    """Email the approved cadence bundle to each topic's configured recipient.

    Sends only what a person approved: the review row must say approved,
    with an approver and a time, and the content must be exactly what was
    approved (``release_problems``). Until 19 Oct 2026 this refused only a
    revision_requested verdict, so the LLM reviewer's own "approved", or a
    bundle edited after approval, went out; and a cache miss rebuilt the
    deck with new prose before sending it.

    Aggregates unique recipient addresses across all topics in the bundle
    so each address gets exactly one email with the full PPTX attached.
    Bumps ``last_delivered_at`` on every topic in the bundle on success,
    under the delivery config's topic name.

    ``scheduled`` (the 1st-of-period job) sends the most recent approved,
    unsent period of the cadence; with none, nothing is sent and the result
    says so. ``period_label`` names a period directly; otherwise ``when``
    picks it (the current period by default).
    """
    from app.database import get_database_instance
    from app.services.email_service import get_email_service
    from app.services.wiley_bundle_supervisor import ReleaseNotApprovedError
    from app.services.wiley_evidence_gates import gate_findings

    from app.services.wiley_publication import manifest_problems

    db = get_database_instance()
    if scheduled and not period_label:
        period_label = latest_unsent_approved_period(cadence)
        if not period_label:
            return {"ok": False, "cadence": cadence, "period_label": None, "topics": [], "recipients": [],
                    "skipped": f"no approved, unsent {cadence} bundle to send"}
    period_label = period_label or _period_label(cadence, when)
    review, synth, items, events_by_topic, snap, record = await _approved_release(cadence, period_label)
    if scheduled and already_sent(record):
        # The approval's send log says it went out (or may have): the job
        # never sends it twice. A person can still send it by hand.
        return {"ok": False, "cadence": cadence, "period_label": period_label, "topics": [], "recipients": [],
                "skipped": f"{cadence} {period_label} was already sent under this approval"}
    # Render every format from the approved snapshot, check them against it
    # and against each other, and send only when the files are byte for byte
    # the ones the person approved (the release manifest).
    files, manifest, cross = release_files(snap, updates_only=updates_only)
    problems = [f"cross-format: {p}" for p in cross]
    problems += manifest_problems(((record or {}).get("manifests") or {}).get(_flag(updates_only)), manifest)
    if problems:
        raise ReleaseNotApprovedError(cadence, period_label, gate_findings(problems))
    blob = files["pptx"]
    topics = [(a.get("topic") or "—") for a, _r, _p in items]

    # The approval must still stand at send time: a rebuild or an edit
    # during the render clears it.
    now_review = db.facade.get_forecast_bundle_review(cadence, period_label) or {}
    if any(now_review.get(k) != review.get(k) for k in ("status", "approved_by", "approved_at")):
        raise ReleaseNotApprovedError(cadence, period_label, gate_findings(
            ["the approval changed while the deck was being rendered; nothing was sent"]))

    # Collect every distinct recipient across the bundle's topics
    configs = db.facade.get_forecast_topic_delivery_configs()
    by_topic = {c["topic"]: c for c in configs}
    recipients: set = set()
    delivery_topics = {t: _delivery_topic(t, by_topic) for t in topics}
    for t in topics:
        addr = (by_topic.get(delivery_topics[t]) or {}).get("recipient_email") or ""
        for piece in addr.split(","):
            p = piece.strip()
            if p:
                recipients.add(p)

    if not recipients:
        raise ValueError(
            f"No recipient_email configured for any of the {len(topics)} "
            f"topics in the {cadence} bundle. Set one in the UI first."
        )

    email = get_email_service()
    cadence_label = "Monthly" if cadence == "monthly" else "Quarterly"
    subject = f"[Wiley Forecast Tracker] {cadence_label} update — {period_label}"
    intro = (
        f"Attached is the {cadence_label.lower()} Forecast Tracker bundle for "
        f"{period_label}, covering {len(topics)} {'topic' if len(topics) == 1 else 'topics'}."
    )
    body_html = (
        f"<p>{intro}</p>"
        f"<p>Topics in this bundle:</p><ul>"
        + "".join(f"<li>{_html_escape(t)}</li>" for t in topics)
        + "</ul>"
        "<p>— AunooAI</p>"
    )
    body_text = (
        intro
        + "\n\nTopics in this bundle:\n  - "
        + "\n  - ".join(topics)
        + "\n\n— AunooAI\n"
    )

    fname = (
        f"forecast_bundle_{cadence}_{period_label.replace(' ', '_').lower()}.pptx"
    )
    # Record the send before the email goes out. If the record cannot be
    # written, nothing is sent; if the email goes out and the final update
    # fails, the "sending" entry still keeps the approved snapshot in the
    # history of a later re-approval.
    try:
        _record_send(cadence, period_label, record, manifest, sorted(recipients), updates_only,
                     status="sending")
    except Exception as e:
        raise ReleaseNotApprovedError(cadence, period_label, gate_findings(
            [f"the send could not be recorded before sending, so nothing was sent: {e}"]))
    ok = email.send_email(
        to_addresses=sorted(recipients),
        subject=subject,
        body_html=body_html,
        body_text=body_text,
        ai_generated=True,
        attachments=[{
            "filename": fname,
            "content": blob,
            "mime_type": (
                "application/vnd.openxmlformats-officedocument.presentationml.presentation"
            ),
        }],
    )

    try:
        _record_send(cadence, period_label, record, manifest, sorted(recipients), updates_only,
                     status="sent" if ok else "failed", replace_last=True)
    except Exception as e:
        logger.warning("send result (%s) not written to the release record for %s/%s; the record "
                       "keeps a 'sending' entry: %s", "sent" if ok else "failed", cadence, period_label, e)
    if ok:
        try:
            db.facade.upsert_forecast_bundle_review(cadence, period_label,
                                                    shipped_at=datetime.now(timezone.utc))
        except Exception as e:
            logger.warning("sent, but shipped_at not recorded for %s/%s: %s", cadence, period_label, e)

    if ok and cadence in ("monthly", "quarterly"):
        # Only bump last_delivered for the scheduled cadences — ad-hoc
        # "all" exports shouldn't reset the recurring schedule guard.
        now = when or datetime.now(timezone.utc)
        for t in topics:
            db.facade.set_forecast_topic_last_delivered(delivery_topics[t], now)

    return {
        "ok": ok,
        "cadence": cadence,
        "period_label": period_label,
        "topics": topics,
        "recipients": sorted(recipients),
        "attachment_filename": fname,
        "attachment_bytes": len(blob),
    }


def _html_escape(s: str) -> str:
    return (
        (s or "")
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )
