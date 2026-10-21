"""Forecast Assessment service.

Given a stored Three Horizons forecast (a row in ``future_horizons_runs``),
score each scenario against articles that arrived AFTER the forecast was
generated, then output per-scenario verdicts (On-track / Accelerating /
Stalled / Off-track / Inconclusive) plus an "unanticipated developments"
panel of evidence clusters no scenario explains.

Pipeline stages (see /root/.claude/plans/see-wiley-horizons-final-eager-boole.md):
  A. pgvector recall per scenario probe (top ~150)
  B. cross-encoder rerank to topical relevance (sigmoid ≥ STAGE_B_MIN_SCORE)
  C. exclusive assignment across all scenarios (margin gate)
  D. per-(scenario, article) LLM classification using the prompt at
     data/prompts/forecast_assessment/current.json
  E. aggregate per-scenario classifications to a verdict label
  F. surprise clustering on the residual (ambiguous + unrelated)
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import time
import uuid
from datetime import datetime, date
from pathlib import Path
from typing import Any, Callable, Optional

logger = logging.getLogger(__name__)

# ── Tuning constants ───────────────────────────────────────────────────────
STAGE_A_TOP_K: int = 150          # per scenario, from pgvector
STAGE_B_MIN_SCORE: float = 0.5    # sigmoid'd reranker score gate
# Margin gate. 0.10 was too tight even for deck-level (5 well-separated
# scenarios): 97% of articles ended up ambiguous because the reranker
# returned tightly bunched scores for in-topic articles. 0.04 lets through
# articles whose top scenario beats the runner-up by ~4 percentage points
# — still requires clear directional signal but doesn't penalise honest
# overlap between, e.g., Public Trust and Peer Review Strain.
STAGE_C_MARGIN: float = 0.04
STAGE_D_CONCURRENCY: int = 8      # parallel LLM calls
DEFAULT_MAX_ARTICLES: int = 2000
DEFAULT_CLASSIFY_MODEL: str = "bedrock-kimi-k2-5"

# Confidence floor below which a verdict counts as inconclusive evidence
MIN_CONF_FOR_VERDICT_PROMOTION: float = 0.5

# Decision-tree thresholds (see plan §5)
DIRECTIONAL_RATE_ONTRACK: float = 0.2
DIRECTIONAL_RATE_OFFTRACK: float = -0.2
# Was 15 — too high for ~3-month assessment windows on small-topic corpora.
# 6 is the smallest sample where a directional rate is interpretable; below
# that we still emit Inconclusive regardless of rate.
INCONCLUSIVE_MIN_ARTICLES: int = 6

# A verdict other than Inconclusive needs this many distinct stories that
# move the scenario one way or the other, and this long since the forecast.
# Measured 6 Oct 2026: with 2 supporting articles 15 days in, one flipped
# judgment turned "Off-track" into "Accelerating" between two runs on the
# same articles.
MIN_DIRECTIONAL_STORIES: int = 5
MIN_ELAPSED_DAYS: int = 28

# Which judge labels each (scenario, article) pair: "jev" (TypeSafe, falls
# back to the LLM when the call fails or no key is set) or "llm". Measured
# 6 Oct 2026 on 56 pairs asked three times: Kimi gave the same answer on
# 66-77% of pairs, Jev on 93%, at under a cent per assessment.
FORECAST_JUDGE: str = os.getenv("FORECAST_JUDGE", "jev").strip().lower()

# Resolved against the tree root, so a script run from another directory
# still finds the overlays (a relative path silently found none).
# WILEY_HORIZONS_DIR overrides it: a site that runs a shared code tree
# through symlinks (the Q4 pilot, 20 Oct 2026) otherwise resolves to the
# code tree's overlays, not its own, and two topics' display names were
# missed there.
DECK_OVERLAY_DIR = Path(os.getenv("WILEY_HORIZONS_DIR") or
                        (Path(__file__).resolve().parents[2] / "data" / "wiley_horizons"))


def build_original_scenarios(run_id, db_scenarios, deck_overlay, *,
                             granularity="auto", topic=None):
    """The run's ORIGINAL scenario list, exactly as an assessment sees it.

    A run has two possible scenario lists. The raw list is what the forecast
    stored; the deck list collapses overlapping raw scenarios into the named
    ones the customer's deck shows, and is what actually gets assessed whenever
    the topic has an overlay (``granularity='auto'`` is the default). Their
    titles, order and length all differ.

    Everything that needs to identify a scenario must build the list the same
    way, or the keys do not match. When ``patch_scenario_status`` derived keys
    from the raw list while ``assess_run`` stamped them from the deck list, the
    two key sets had **zero** overlap, so marking a scenario done returned 409
    for every topic with an overlay — which is all five Wiley Horizons topics.

    Returns ``(scenarios, level)`` where level is ``'deck'`` or ``'db'``, with
    ``scenario_key`` stamped on each entry. Callers must not re-derive keys.
    """
    from app.services.scenario_identity import scenario_key_for

    use_deck = deck_overlay and granularity in ("deck", "auto")
    scenario_level = "db"
    scenarios = list(db_scenarios)

    if use_deck:
        built = _build_deck_scenarios(db_scenarios, deck_overlay)
        if built:
            scenarios = built
            scenario_level = "deck"
        else:
            # The overlay's scenario_title_to_deck_key matched NONE of this
            # run's titles — a stale overlay written against a different run.
            # This used to flow straight through: assign_exclusive([]) → 0
            # assigned → a "completed" assessment with zero verdicts in 0.2s,
            # which the quarterly bundle then read as the topic's status.
            # Fall back to the raw scenarios and say so loudly.
            logger.error(
                "Deck overlay for %r maps 0 of this run's %d scenario titles "
                "(stale overlay — check for a .proposed replacement in the "
                "overlay dir). Falling back to db-level scenarios.",
                topic, len(db_scenarios),
            )

    for i, sc in enumerate(scenarios):
        if isinstance(sc, dict):
            sc["scenario_key"] = scenario_key_for(run_id, sc, i)
    return scenarios, scenario_level


def load_original_scenarios_for_run(db, run_id):
    """``build_original_scenarios`` for a stored run, loading its own inputs.

    For callers outside the assessment pipeline (the status route) that have a
    run id and nothing else.
    """
    forecast = db.facade.get_future_horizons_analysis(run_id)
    if not forecast:
        return [], "db"
    raw = forecast.get("raw_output") or {}
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except Exception:
            raw = {}
    topic = forecast.get("topic") or (raw or {}).get("topic")
    return build_original_scenarios(
        run_id, (raw or {}).get("scenarios") or [],
        _load_deck_overlay(topic, (raw or {}).get("scenarios") or []),
        topic=topic,
    )


# ── Public entry point ─────────────────────────────────────────────────────

async def assess_run(
    run_id: str,
    *,
    mode: str = "live",
    max_articles: int = DEFAULT_MAX_ARTICLES,
    classify_model: str = DEFAULT_CLASSIFY_MODEL,
    margin: float = STAGE_C_MARGIN,
    granularity: str = "auto",
    window_weeks: Optional[int] = None,
    progress_callback: Optional[Callable[[int, str], None]] = None,
    full_window: bool = False,
    window: Any = None,
    protocols: Optional[dict] = None,
    expected_deck_names: Optional[dict] = None,
    carry_over: Optional[dict] = None,
    pool_size_target: Optional[int] = None,
    cadence: Optional[str] = None,
    period_label: Optional[str] = None,
    require_protocols: bool = False,
    summary_extra: Optional[dict] = None,
) -> dict:
    """Run a forecast assessment for the given horizons run_id.

    Full-window mode (``full_window=True``, used for the Wiley bundle since
    17 Oct 2026) reads every approved article published in ``window``
    (start, as_of) through the shared window predicate, with no newest-2,000
    cut and no sampling. The reranker scores all of them in chunks; above
    FULL_SCORE_MAX_PAIRS an embedding prefilter picks which probes each
    article is scored on (``prefilter_pairs``), recorded under ``scoring``
    and disclosed in the limits. Each
    article is judged against every scenario it scores high enough on, and
    each scenario is probed from both sides: its own text, plus the
    conditions that would challenge it (from the evidence protocol, else the
    overlay's minority view and adverse fork). Placebo mode uses a window of
    the same length just before the forecast and, given
    ``pool_size_target``, is cut evenly to the live pool's size.
    ``expected_deck_names`` ({scenario_key: name}) stops the run before any
    scoring if the deck scenario names changed. ``carry_over`` (from
    ``carry_over_from``) puts the previous live row's narrative, locks and
    scenario synthesis on the new row. ``cadence`` and ``period_label`` let
    full-window mode add the period's recovered articles (an explicit accept
    in ``wiley_article_admissions``) even when their alignment score is under
    the window rule's floor. ``require_protocols`` stops a full-window run
    before scoring when a scenario has no protocol challenge condition;
    without it the overlay fallback is used and listed in the summary.
    ``summary_extra`` goes into the summary in the same insert (the Wiley
    pair passes ``gate_measure`` and ``placebo_skipped`` this way).

    Every live run re-reads the newest live row of the same forecast run just
    before saving and carries its narrative, locks and synthesis over, so
    neither a sampled run nor a long full-window run drops a hand decision.
    A row of another forecast run is never carried over. The row, its verdicts
    and its locks are written in one transaction. A sampled run on a topic
    whose newest live row (any run) is full-window raises FullWindowAssessed; an empty
    live window raises EmptyAssessmentWindow instead of writing an empty
    row over one that has hand state. Rejected articles are left out in
    both modes.

    Parameters
    ----------
    run_id : str
        future_horizons_runs.id of the forecast to assess.
    mode : str
        "live" — assess against post-forecast articles (normal case).
        "placebo" — assess against PRE-forecast articles. The temporal placebo
        canary from plan §7.1; verdicts should be Inconclusive.
        "shuffle" — keep article window live but swap scenario titles with
        scenarios from another topic (caller arranges; we just label it).
    max_articles : int
        Cap on the post-forecast article pool. Default 2000.
    classify_model : str
        Model passed to ai_models.get_ai_model() for stage D.
    margin : float
        Stage C margin gate. Below this gap, article goes to ambiguous bucket.
    progress_callback : callable
        Optional (pct, message) callback for background-task progress.
    """
    from app.database import get_database_instance
    db = get_database_instance()

    started = time.time()
    forecast = db.facade.get_future_horizons_analysis(run_id)
    if not forecast:
        raise ValueError(f"No horizons run found: {run_id}")

    raw = forecast.get("raw_output") or {}
    if isinstance(raw, str):
        raw = json.loads(raw)
    topic = forecast.get("topic") or raw.get("topic")
    generated_at = forecast.get("created_at") or raw.get("generated_at")
    db_scenarios = raw.get("scenarios") or []
    if not db_scenarios:
        raise ValueError(f"Forecast {run_id} has no scenarios")

    forecast_iso = _to_iso(generated_at)
    forecast_date = _parse_date(forecast_iso)
    deck_overlay = _load_deck_overlay(topic, db_scenarios)

    # Resolve which article topics back this (possibly decoupled) tracked topic.
    # The Add-Topic wizard persists source_topics when the deck name differs from
    # the corpus tag (e.g. "Quantum Advantage" → ["Quantum Computing"]); the
    # post-forecast article window is pulled from those. Falls back to the deck
    # name so topics whose name matches the article tag are unaffected.
    _meta = db.facade.get_forecast_topic_metadata(topic) or {}
    _src = _meta.get("source_topics")
    eval_topics = list(_src) if (isinstance(_src, list) and _src) else [topic]
    own_topics = list(eval_topics)
    if full_window:
        # The protocols' sister topics, as event extraction reads them, so
        # "Articles analysed" and extraction's approved count cover the same
        # topics.
        for t in protocol_source_topics(protocols):
            if t not in eval_topics:
                eval_topics.append(t)
    if eval_topics != [topic]:
        _emit(progress_callback, 1,
              f"Evaluating against source topics: {', '.join(eval_topics)}")
    # Which scenarios may claim a sister-topic article: only those whose own
    # protocol named that topic (scenario_topic_scope, after the scenarios
    # are built below).
    scenario_scopes: Optional[list] = None

    # Granularity decision: deck-level scenarios collapse overlapping DB
    # scenarios (e.g. five separate H1 peer-review-breakdown scenarios in the
    # raw run all describe the same underlying system) into the 5 named
    # scenarios Wiley sees in the deck. The reranker margin gate then works
    # because the deck scenarios are well-separated.
    scenarios, scenario_level = build_original_scenarios(
        run_id, db_scenarios, deck_overlay, granularity=granularity, topic=topic,
    )

    # Addendum scenarios promoted by the user from prior "unanticipated
    # development" clusters. Appended after the original scenarios so they
    # take higher scenario_idx values and the original ordering is stable.
    user_scenarios = db.facade.get_forecast_user_scenarios(run_id)
    addendum_count = 0
    for us in user_scenarios:
        scenarios.append({
            "title": us.get("title"),
            "description": us.get("description"),
            "type": us.get("horizon_type"),
            "timeframe": us.get("timeframe"),
            "origin": "user_promoted",
            "user_scenario_id": us.get("id"),
            "source_surprise_label": us.get("source_surprise_label"),
            "created_at": us.get("created_at"),
        })
        addendum_count += 1

    # Scenario-status overlay (mark-as-done). We don't drop "done" scenarios
    # from the list — scenario_idx is positional and dropping would shift
    # later scenarios and break historical comparisons. Instead we tag each
    # scenario with _status so the reranker/LLM stages can skip it and Stage
    # E can emit a placeholder verdict row at the same index.
    statuses = db.facade.get_forecast_scenario_statuses(run_id)
    done_count = 0
    for i, sc in enumerate(scenarios):
        if sc.get("origin") == "user_promoted":
            st = statuses["addendums"].get(sc.get("user_scenario_id"))
        else:
            # Key first; fall back to the positional row only when this scenario
            # has no keyed row yet (rows written before fa_012).
            st = (statuses.get("by_key") or {}).get(sc.get("scenario_key"))
            if st is None:
                st = statuses["originals"].get(i)
        if st and st.get("status") == "done":
            sc["_status"] = "done"
            sc["_status_marked_at"] = st.get("marked_done_at")
            sc["_status_note"] = st.get("note")
            done_count += 1

    sibling_digest = _build_sibling_digest(scenarios)

    if expected_deck_names is not None:
        check_deck_names(expected_deck_names, deck_names_from_scenarios(scenarios))

    challenge_from_overlay: list = []
    if full_window:
        challenge_from_overlay = scenarios_without_challenge_protocol(scenarios, protocols)
        if challenge_from_overlay and require_protocols:
            raise MissingEvidenceProtocol(
                f"no protocol challenge condition for {challenge_from_overlay} ({topic!r}); "
                "the overlay fallback ranks challenging evidence poorly. Build the protocols "
                "or pass allow_overlay_fallback.")
        if challenge_from_overlay:
            logger.warning("full-window assessment of %s: challenge probes for %s come from the "
                           "overlay, not a protocol", topic, challenge_from_overlay)
        challenge_probe_missing = scenarios_without_challenge_probe(scenarios, protocols)
        if challenge_probe_missing:
            logger.warning("full-window assessment of %s: no challenge probe at all for %s",
                           topic, challenge_probe_missing)

    _emit(progress_callback, 2,
          f"Loaded forecast: {len(scenarios)} {scenario_level}-level scenarios "
          f"(from {len(db_scenarios)} raw, {addendum_count} user-promoted, "
          f"{done_count} marked done) for '{topic}'")

    fw_stats: dict = {}
    if full_window:
        admissions = None
        if cadence and period_label:
            # Only this Wiley topic's own recoveries: a sister topic is another
            # Wiley topic with its own recoveries (review 4, 19 Oct 2026).
            admit_topics = [topic, (deck_overlay or {}).get("display_name")]
            admissions = {"cadence": cadence, "period_label": period_label,
                          "topics": list(dict.fromkeys(t for t in admit_topics if t))}
        scenario_scopes = scenario_topic_scope(scenarios, protocols, own_topics, eval_topics)
        fw = await _full_window_stages_abc(
            topic=topic, mode=mode, window=window, eval_topics=eval_topics,
            scenarios=scenarios, protocols=protocols,
            pool_size_target=pool_size_target, progress_callback=progress_callback,
            admissions=admissions, own_topics=own_topics, scenario_scopes=scenario_scopes,
        )
        pool, scenario_buckets, ambiguous, fw_stats = fw
        fw_stats["own_topics"] = own_topics
        fw_stats["challenge_from_overlay"] = challenge_from_overlay
        fw_stats["challenge_probe_missing"] = challenge_probe_missing
        if not pool and mode == "live":
            raise EmptyAssessmentWindow(
                f"no approved articles for {topic!r} published "
                f"{fw_stats['window']['start']} to {fw_stats['window']['as_of']} "
                f"in {eval_topics}; nothing written")
        if not pool:
            return await _persist_empty(
                db, run_id, topic, len(scenarios), mode, classify_model,
                started, 0, margin,
                note=f"No approved articles published in the window "
                     f"{fw_stats['window']['start']} to {fw_stats['window']['as_of']}",
            )
        pool_before_sampling = fw_stats["articles_in_window"]
    else:
        if mode in ("live", "placebo"):
            _refuse_sampled_over_full_window(db, topic, run_id)
        pool, pool_before_sampling, scenario_buckets, ambiguous = await _sampled_stages_abc(
            eval_topics=eval_topics, forecast_iso=forecast_iso, mode=mode,
            max_articles=max_articles, window_weeks=window_weeks, scenarios=scenarios,
            margin=margin, progress_callback=progress_callback,
        )
        if pool is None:
            return await _persist_empty(
                db, run_id, topic, len(scenarios), mode, classify_model,
                started, max_articles, margin, note="No candidate articles found",
            )

    # Syndicated copies of one story arrive as separate rows under the same
    # headline. Judge each story once per scenario, or one borderline story
    # counts three times (seen on Sunstar, 6 Oct 2026).
    duplicates_collapsed = 0
    for s_idx, bucket in scenario_buckets.items():
        seen_keys: set = set()
        kept = []
        for art, assign in bucket:
            key = _story_key(art.get("title") or "")
            if key and key in seen_keys:
                duplicates_collapsed += 1
                continue
            if key:
                seen_keys.add(key)
            kept.append((art, assign))
        scenario_buckets[s_idx] = kept

    assigned_total = sum(len(b) for b in scenario_buckets.values())
    _emit(progress_callback, 35,
          f"Bucketing: {assigned_total} assigned ({duplicates_collapsed} "
          f"syndicated copies merged), {len(ambiguous)} ambiguous")

    # ── Stage D: judge each (scenario, article) ───────────────────────────
    if full_window and assigned_total > JUDGE_MAX_PAIRS:
        # Refused before any call, never cut: the claims rule needs fixing.
        raise JudgeBudgetExceeded(
            f"{assigned_total:,} (article, scenario) pairs claimed for {topic!r}, over the "
            f"judge ceiling of {JUDGE_MAX_PAIRS:,} (WILEY_JUDGE_MAX_PAIRS); nothing judged or written")
    # A full-window run may send at most this many pairs to the LLM after Jev
    # returned nothing; past it a Jev outage fails the run instead of paying
    # for every pair on the LLM.
    fallback_cap = max(JUDGE_FALLBACK_FLOOR, int(JUDGE_MAX_FALLBACK_SHARE * assigned_total))
    # Once this many judgments failed the run cannot pass the error-rate rule.
    doomed_at = JUDGE_MAX_ERROR_RATE * max(assigned_total, 1)
    sem = asyncio.Semaphore(STAGE_D_CONCURRENCY)
    processed = {"n": 0}
    judged_by = {"jev": 0, "llm": 0}
    # A failed judgment is not neutral evidence. It is counted here, kept out
    # of the verdicts and out of "articles judged".
    judge_failures = {"errors": 0, "fallbacks": 0, "examples": []}
    # The same per scenario, so each scenario's figures say how many of its
    # judgments are missing.
    per_scenario_judging: dict = {}
    # Pairs whose judgment failed, retried once below (full-window only).
    failed_pairs: list = []

    async def _classify_one(art, assign, s_idx):
        async with sem:
            scenario = scenarios[s_idx]
            verdict = None
            # What this attempt counted, undone if the pair is retried.
            used = {"fallback": False, "by": None}
            try:
                if full_window and judge_failures["errors"] > doomed_at:
                    # The run already failed; spend nothing more on it.
                    raise RuntimeError("not judged: the run had already passed the failure limit")
                if FORECAST_JUDGE == "jev":
                    verdict = await _classify_with_jev(
                        forecast_iso=forecast_iso, scenario=scenario, article=art,
                    )
                    if verdict is None:
                        if full_window and judge_failures["fallbacks"] >= fallback_cap:
                            raise RuntimeError(
                                f"Jev returned nothing and the LLM fallback budget "
                                f"({fallback_cap:,} pairs) was spent")
                        judge_failures["fallbacks"] += 1
                        used["fallback"] = True
                if verdict is not None:
                    judged_by["jev"] += 1
                    used["by"] = "jev"
                else:
                    judged_by["llm"] += 1
                    used["by"] = "llm"
                    verdict = await _classify_with_llm(
                        model_name=classify_model,
                        topic=topic,
                        forecast_iso=forecast_iso,
                        scenario=scenario,
                        sibling_digest=sibling_digest,
                        article=art,
                    )
            except Exception as exc:  # noqa: BLE001 - counted, not fatal per pair
                verdict = _failed_verdict(f"{type(exc).__name__}: {exc}")
            processed["n"] += 1
            sj = per_scenario_judging.setdefault(s_idx, {"pairs_attempted": 0, "judge_errors": 0})
            sj["pairs_attempted"] += 1
            if verdict.get("judge_error"):
                judge_failures["errors"] += 1
                sj["judge_errors"] += 1
                failed_pairs.append((art, assign, s_idx, used))
                if len(judge_failures["examples"]) < 5:
                    judge_failures["examples"].append(
                        {"article_uri": art.get("uri"), "scenario_idx": s_idx,
                         "error": str(verdict["judge_error"])[:200]})
                return None
            if processed["n"] % 5 == 0:
                pct = 35 + int(45 * processed["n"] / max(assigned_total, 1))
                _emit(progress_callback, min(pct, 80),
                      f"Stage D: classified {processed['n']}/{assigned_total}")
            row = {
                "article_uri": art.get("uri") or art.get("id"),
                "scenario_idx": s_idx,
                "verdict": verdict.get("verdict", "neutral_context"),
                "evidence_type": verdict.get("evidence_type"),
                "confidence": float(verdict.get("confidence") or 0.0),
                "rerank_score": float(assign.get("score") or 0.0),
                "margin": float(assign.get("margin") or 0.0),
                "best_alt_scenario_idx": (
                    verdict.get("best_alt_scenario_idx")
                    if verdict.get("best_alt_scenario_idx") is not None
                    else assign.get("best_alt_scenario_idx")
                ),
                "rationale": verdict.get("rationale"),
                "article_date": _article_day(art),
                "_article_title": art.get("title"),
            }
            if assign.get("probe"):
                row["_probe"] = assign["probe"]
                row["_selected_by"] = assign.get("selected_by")
            if art.get("recovered_below_rule"):
                row["_below_rule"] = True
            return row

    tasks = []
    for s_idx, bucket in scenario_buckets.items():
        for art, assign in bucket:
            tasks.append(_classify_one(art, assign, s_idx))
    results = await asyncio.gather(*tasks) if tasks else []
    classified: list[dict] = [r for r in results if r is not None]
    pairs_attempted = len(results)
    retry = {"retried": 0, "recovered": 0}
    retry_max = max(JUDGE_FALLBACK_FLOOR, int(doomed_at))
    if full_window and failed_pairs and len(failed_pairs) <= retry_max:
        # One retry for each failed pair, so a transient error on a few pairs
        # does not discard hours of scoring. Many failures are not transient
        # and are not retried. A retried pair is counted once.
        again = list(failed_pairs)
        failed_pairs.clear()
        # Every failed pair is retried; the examples are rebuilt from the retries.
        judge_failures["examples"] = []
        for _art, _assign, s_idx, used in again:
            judge_failures["errors"] -= 1
            judge_failures["fallbacks"] -= int(used["fallback"])
            if used["by"]:
                judged_by[used["by"]] -= 1
            sj = per_scenario_judging[s_idx]
            sj["pairs_attempted"] -= 1
            sj["judge_errors"] -= 1
            sj["retried"] = int(sj.get("retried") or 0) + 1
        retry["retried"] = len(again)
        redo = await asyncio.gather(*[_classify_one(a, g, i) for a, g, i, _u in again])
        ok = [r for r in redo if r is not None]
        retry["recovered"] = len(ok)
        classified.extend(ok)
    if full_window and pairs_attempted:
        rate = judge_failures["errors"] / pairs_attempted
        if rate > JUDGE_MAX_ERROR_RATE:
            raise JudgeFailures(
                f"{judge_failures['errors']} of {pairs_attempted} judgments failed ({rate:.1%}, "
                f"limit {JUDGE_MAX_ERROR_RATE:.0%}) for {topic!r}; nothing written. "
                f"Examples: {judge_failures['examples']}")
        # The run-wide rate can hide one scenario losing most of its
        # judgments; its row would then read as no evidence.
        bad = scenario_judge_failures(per_scenario_judging)
        if bad:
            names = "; ".join(f"{_scenario_name(scenarios[i])}: {e} of {n} failed" for i, e, n in bad)
            raise JudgeFailures(
                f"judgments failed for single scenarios of {topic!r} over the "
                f"{JUDGE_MAX_ERROR_RATE:.0%} limit ({names}); nothing written. "
                f"Examples: {judge_failures['examples']}")
    fw_stats_judge = {"judge_errors": judge_failures["errors"],
                      "judge_fallbacks": judge_failures["fallbacks"],
                      "judge_error_examples": judge_failures["examples"],
                      "pairs_attempted": pairs_attempted,
                      "judge_retried": retry["retried"],
                      "judge_recovered_on_retry": retry["recovered"],
                      "by_scenario": per_scenario_judging}
    if full_window:
        fw_stats_judge["judge_ceilings"] = {"max_pairs": JUDGE_MAX_PAIRS,
                                            "llm_fallback_cap": fallback_cap}
    if judge_failures["errors"]:
        logger.warning("assessment of %s: %d of %d judgments failed and were left out",
                       topic, judge_failures["errors"], pairs_attempted)

    _emit(progress_callback, 82, "Stage D complete")
    return await _finish_assessment(
        db=db, run_id=run_id, topic=topic, mode=mode, scenarios=scenarios,
        classified=classified, pool=pool, pool_before_sampling=pool_before_sampling,
        ambiguous=ambiguous, assigned_total=assigned_total,
        duplicates_collapsed=duplicates_collapsed, judged_by=judged_by,
        forecast_iso=forecast_iso, forecast_date=forecast_date, deck_overlay=deck_overlay,
        scenario_level=scenario_level, db_scenarios=db_scenarios, window_weeks=window_weeks,
        classify_model=classify_model, started=started, max_articles=max_articles,
        margin=margin, granularity=granularity, fw_stats=fw_stats,
        carry_over=carry_over, progress_callback=progress_callback,
        judge_stats=fw_stats_judge, summary_extra=summary_extra,
    )


async def _sampled_stages_abc(*, eval_topics, forecast_iso, mode, max_articles,
                              window_weeks, scenarios, margin, progress_callback):
    """Stages A-C as before 17 Oct 2026: newest ``max_articles``, an even
    sample under the reranker's pair ceiling, exclusive assignment. Still
    used by the assessment routes; the Wiley bundle uses full-window mode.
    Returns (pool, pool_before_sampling, buckets, ambiguous); pool is None
    when the window is empty."""
    # ── Stage A: fetch the post-forecast (or pre-forecast, in placebo mode)
    # article window. We use one query bounded by ``max_articles`` rather than
    # per-scenario ANN — when scenarios overlap (e.g., 13 peer-review
    # scenarios about the same system), per-scenario top-k dedupes to a
    # tiny pool. Letting the reranker do exclusive assignment on the full
    # window is both simpler and gives strictly better recall.
    pool = await _fetch_window_articles(
        eval_topics=eval_topics, forecast_iso=forecast_iso, mode=mode,
        limit=max_articles, window_weeks=window_weeks,
    )
    _emit(progress_callback, 18,
          f"Stage A: pulled {len(pool)} articles from "
          f"{'±' + str(window_weeks) + 'wk' if window_weeks else 'full'} window")
    if not pool:
        return None, 0, {}, []

    # Two caps on the pool before the reranker sees it. First, the reranker
    # scores articles x scenarios and refuses anything over RERANK_MAX_PAIRS,
    # leaving every article unassigned (on CPU that is 1,500 pairs, so 2,000
    # articles x 5 scenarios matched nothing). Second, the placebo is only a
    # fair baseline at the same size as the live pool. Both caps take an even
    # spread across the window rather than the newest rows, so a sample still
    # covers the whole period.
    from app.retrieval.reranker import RERANK_MAX_PAIRS
    pool_before_sampling = len(pool)
    target = RERANK_MAX_PAIRS // max(len(scenarios), 1)
    if mode == "placebo":
        live_pool = await _fetch_window_articles(
            eval_topics=eval_topics, forecast_iso=forecast_iso, mode="live",
            limit=max_articles, window_weeks=window_weeks,
        )
        if live_pool:
            target = min(target, len(live_pool))
    if len(pool) > target:
        pool = _even_sample(pool, target)
        _emit(progress_callback, 20,
              f"Sampled {len(pool)} of {pool_before_sampling} articles "
              f"across the window")

    # ── Stage B + C: exclusive assignment via cross-encoder ───────────────
    from app.retrieval.reranker import assign_exclusive, is_enabled
    if not is_enabled():
        logger.warning(
            "Reranker disabled; forecast assessment quality will degrade. "
            "Set RERANK_ENABLED=true in this tenant's .env."
        )

    assignments = await assign_exclusive(
        scenarios=scenarios,
        articles=pool,
        margin=margin,
        scenario_text_fn=lambda s: _scenario_probe(s),
        article_text_fn=lambda a: _article_text(a),
    )
    _emit(progress_callback, 32, "Stage C: exclusive assignment complete")

    scenario_buckets: dict[int, list] = {i: [] for i in range(len(scenarios))}
    ambiguous: list = []
    for art, assign in zip(pool, assignments):
        assigned_idx = assign.get("scenario_idx")
        # If the reranker picked a "done" scenario, route the article to the
        # ambiguous bucket instead so it has a chance to surface as a
        # surprise cluster. Done scenarios get no Stage D classify spend.
        if (
            assigned_idx is not None
            and 0 <= assigned_idx < len(scenarios)
            and scenarios[assigned_idx].get("_status") == "done"
        ):
            ambiguous.append((art, assign))
            continue
        if (
            assigned_idx is not None
            and assign.get("score") is not None
            and assign["score"] >= STAGE_B_MIN_SCORE
        ):
            scenario_buckets[assigned_idx].append((art, assign))
        else:
            ambiguous.append((art, assign))
    return pool, pool_before_sampling, scenario_buckets, ambiguous


async def _finish_assessment(
    *, db, run_id, topic, mode, scenarios, classified, pool, pool_before_sampling,
    ambiguous, assigned_total, duplicates_collapsed, judged_by, forecast_iso,
    forecast_date, deck_overlay, scenario_level, db_scenarios, window_weeks,
    classify_model, started, max_articles, margin, granularity, fw_stats,
    carry_over, progress_callback, judge_stats=None, summary_extra=None,
) -> dict:
    """Stages E and F and the save, shared by both modes."""
    # ── Stage E: aggregate per-scenario verdicts ──────────────────────────
    # Full-window mode measures elapsed time over its frozen window, so a
    # re-run next week does not change what this window means.
    elapsed_days = fw_stats.get("window_days") if fw_stats else _elapsed_days(forecast_date)
    scenario_verdict_rows = []
    for s_idx, scenario in enumerate(scenarios):
        if scenario.get("_status") == "done":
            # Preserve scenario_idx density: emit a placeholder row so later
            # scenarios keep their stable positional index across runs.
            marked_at = scenario.get("_status_marked_at") or ""
            note = scenario.get("_status_note") or ""
            scenario_verdict_rows.append({
                "scenario_idx": s_idx,
                "horizon_type": scenario.get("type", "h1"),
                "scenario_title": scenario.get("title", ""),
                "deck_info": None,
                "verdict_label": "Done",
                "directional_rate": 0.0,
                "velocity": 0.0,
                "milestone_density": 0.0,
                "coverage": 0.0,
                "supports": 0,
                "contradicts": 0,
                "neutral": 0,
                "summary_md": (
                    f"Scenario marked done"
                    + (f" on {marked_at[:10]}" if marked_at else "")
                    + (f" — {note}" if note else "")
                ).strip(),
                "top_articles": {"supports": [], "contradicts": []},
                "user_scenario_id": scenario.get("user_scenario_id"),
                "scenario_key": scenario.get("scenario_key"),
            })
            continue
        verdicts = [c for c in classified if c["scenario_idx"] == s_idx]
        row = _aggregate_scenario(
            scenario=scenario,
            s_idx=s_idx,
            verdicts=verdicts,
            elapsed_days=elapsed_days,
            deck_overlay=deck_overlay,
            full_window=bool(fw_stats),
        )
        # Record WHICH scenario this verdict is for. scenario_idx alone is just
        # a position in the originals+addendums list, so it shifts when a
        # promoted scenario is added or skipped, and the UI used to infer the
        # pairing by arithmetic. Exactly one of these is set.
        row["user_scenario_id"] = scenario.get("user_scenario_id")
        row["scenario_key"] = (
            None if scenario.get("origin") == "user_promoted"
            else scenario.get("scenario_key")
        )
        if fw_stats:
            _describe_without_verdict(row, scenario, deck_overlay,
                                      ((judge_stats or {}).get("by_scenario") or {}).get(s_idx))
        scenario_verdict_rows.append(row)
    _emit(progress_callback, 88, "Aggregated scenario verdicts")

    # ── Stage F: surprises ────────────────────────────────────────────────
    # _find_surprises runs HDBSCAN's clusterer.fit_predict synchronously —
    # CPU-bound on hundreds of embeddings and easily takes tens of seconds.
    # Pushing it to a worker thread keeps the event loop responsive while
    # the scheduled monitor / API caller waits.
    unrelated = [c for c in classified if c.get("verdict") == "unrelated"]
    surprises = await asyncio.to_thread(
        lambda: _find_surprises(
            pool=pool,
            ambiguous_pairs=ambiguous,
            unrelated_verdicts=unrelated,
            scenarios=scenarios,
        )
    )
    # Replace keyword-salad labels with LLM-generated names AND drop
    # clusters the labeler judges off-topic (e.g. "Ukraine robot force"
    # leaking into a Patent Cliffs assessment). Best-effort: on any
    # failure we keep the original keyword labels rather than blocking.
    surprises = await _label_clusters_with_llm(topic, surprises)
    _emit(progress_callback, 94, f"Found {len(surprises)} surprise clusters")

    # ── Persist ───────────────────────────────────────────────────────────
    assessment_id = str(uuid.uuid4())
    summary = {
        "topic": topic,
        "forecast_generated_at": forecast_iso,
        "assessed_at": datetime.utcnow().isoformat(),
        "elapsed_days": elapsed_days,
        "evidence_pool": len(pool),
        "evidence_pool_before_sampling": pool_before_sampling,
        "assigned": assigned_total,
        "duplicates_collapsed": duplicates_collapsed,
        "judged_by": judged_by,
        "classified": len(classified),
        "ambiguous": len(ambiguous),
        "unrelated": len(unrelated),
        "scenario_level": scenario_level,
        "db_scenarios_count": len(db_scenarios),
        "window_weeks": window_weeks,
        "verdict_distribution": _count_labels(
            [r["verdict_label"] for r in scenario_verdict_rows]
        ),
        "deck_overlay_loaded": bool(deck_overlay),
    }
    if judge_stats:
        summary.update({k: v for k, v in judge_stats.items() if k != "by_scenario"})
        summary["judge_fallbacks_to"] = classify_model if judge_stats.get("judge_fallbacks") else None
    if fw_stats:
        summary.update(_full_window_summary(fw_stats, classified))
        summary["per_scenario_judging"] = per_scenario_judging_summary(
            scenarios, classified, (judge_stats or {}).get("by_scenario") or {},
            claimed_by_scenario=fw_stats.get("claimed_by_scenario"),
            articles_scored=fw_stats.get("articles_scored"),
            in_scope_by_scenario=fw_stats.get("in_scope_by_scenario"))
    for key, value in (summary_extra or {}).items():
        summary[key] = value
    if isinstance(summary.get("gate_measure"), dict):
        summary["gate_measure"] = dict(summary["gate_measure"],
                                       articles_recovered=summary.get("articles_recovered"))
    if fw_stats:
        # The limits a reader must see, as sentences, for the publication
        # snapshot and the controller's evidence pack to copy.
        summary["assessment_limits"] = assessment_limits(summary)
    if mode == "live":
        # Every live run, sampled or full-window, keeps the hand state
        # (narrative, locks, synthesis) of the newest live row of the SAME
        # forecast run. Read here, just before the save, so edits made
        # during the run survive. A row of another run is never copied: its
        # briefing is about a different forecast.
        carry_over = _fresh_carry_over(db, topic, carry_over, run_id=run_id)
    if carry_over:
        # The previous live row's narrative goes onto the new row, so the
        # bundle (which reads the newest live row) keeps it and its locks.
        for key, value in (carry_over.get("summary") or {}).items():
            summary[key] = value
        summary["carried_over_from"] = carry_over.get("from_assessment_id")
        _apply_synthesis_carry_over(scenario_verdict_rows, carry_over)

    # Strip helper fields before persisting article verdicts
    article_rows = [
        {k: v for k, v in c.items() if not k.startswith("_")}
        for c in classified
    ]

    assessment_row = dict(
        id=assessment_id,
        run_id=run_id,
        topic=topic,
        evidence_count=len(pool),
        scenarios_count=len(scenarios),
        ambiguous_count=len(ambiguous),
        unrelated_count=len(unrelated),
        surprises=surprises,
        summary=summary,
        mode=mode,
        model_used=_judge_label(judged_by, classify_model),
        runtime_seconds=time.time() - started,
        config={
            "max_articles": max_articles,
            "stage_c_margin": margin,
            "stage_b_min_score": STAGE_B_MIN_SCORE,
            "stage_a_top_k": STAGE_A_TOP_K,
            "granularity_requested": granularity,
            "scenario_level_used": scenario_level,
            "window_weeks": window_weeks,
            **({"full_window": True, "window": fw_stats["window"],
                "probes": fw_stats.get("probe_kinds"),
                "condition_top_k": fw_stats.get("condition_top_k"),
                "scenario_top_k": fw_stats.get("scenario_top_k")} if fw_stats else {}),
        },
    )
    # One transaction: the row, its verdicts and its locks, or nothing.
    _save_assessment(db, assessment=assessment_row, scenario_rows=scenario_verdict_rows,
                     article_rows=article_rows,
                     summary_locked_keys=(carry_over or {}).get("summary_locked_keys"))

    _emit(progress_callback, 100, f"Assessment {assessment_id} complete")
    # Return the assessment we just created, not "the latest for the run".
    # get_latest_forecast_assessment prefers mode='live' so in paired mode it
    # would always return the live row even when the placebo just finished —
    # which would set live_id == placebo_id and break baseline correction.
    return _hydrate_assessment_by_id(db, assessment_id)


def _hydrate_assessment_by_id(db, assessment_id: str) -> dict:
    """Same shape as ``get_latest_forecast_assessment`` but keyed by the
    assessment's own id, so the caller never gets a stale 'latest' instead."""
    try:
        from app.database_models import (
            t_forecast_assessments,
            t_forecast_scenario_verdicts,
        )
        from sqlalchemy import select

        a_stmt = (
            select(t_forecast_assessments)
            .where(t_forecast_assessments.c.id == assessment_id)
        )
        row = db.facade._execute_with_rollback(a_stmt).fetchone()
        if not row:
            return {}
        assessment = dict(row._mapping) if hasattr(row, "_mapping") else dict(row)
        for key in ("surprises", "summary", "config"):
            v = assessment.get(key)
            if isinstance(v, str):
                try:
                    assessment[key] = json.loads(v)
                except Exception:
                    pass
        v_stmt = (
            select(t_forecast_scenario_verdicts)
            .where(t_forecast_scenario_verdicts.c.assessment_id == assessment_id)
            .order_by(t_forecast_scenario_verdicts.c.scenario_idx.asc())
        )
        verdicts = []
        for vr in db.facade._execute_with_rollback(v_stmt).fetchall():
            vd = dict(vr._mapping) if hasattr(vr, "_mapping") else dict(vr)
            ta = vd.get("top_articles")
            if isinstance(ta, str):
                try:
                    vd["top_articles"] = json.loads(ta)
                except Exception:
                    pass
            verdicts.append(vd)
        assessment["scenario_verdicts"] = verdicts
        return assessment
    except Exception as e:
        logger.error(f"Error hydrating assessment {assessment_id}: {e}")
        return {}


# ── Stage A: window fetch ──────────────────────────────────────────────────

async def _fetch_window_articles(
    *,
    eval_topics: list,
    forecast_iso: str,
    mode: str,
    limit: int,
    window_weeks: Optional[int] = None,
) -> list[dict]:
    """Pull embedded articles for the topic in the live or placebo window.

    ``eval_topics`` is the list of article ``topic`` tags to draw from — the
    tracked topic's persisted ``source_topics`` when its deck name is
    decoupled from the corpus, else just ``[deck_name]``.

    When ``window_weeks`` is set, the window is bounded symmetrically:
        live    → [forecast_date, forecast_date + window_weeks weeks]
        placebo → [forecast_date - window_weeks weeks, forecast_date]
    so the two modes cover the same number of weeks. This is what makes the
    placebo a fair baseline — eliminates pool-size asymmetries from
    collection gaps or different elapsed durations.

    Bounded by ``limit`` — most recent first.
    """
    from app.database import get_database_instance
    from sqlalchemy import text
    from datetime import timedelta as _td

    db = get_database_instance()
    params: dict = {"topics": list(eval_topics), "cutoff": forecast_iso, "lim": limit}
    forecast_dt = _parse_date(forecast_iso)

    if mode == "placebo":
        # Pre-forecast: anchor at cutoff, optional lower bound.
        clauses = ["AND submission_date::timestamp < :cutoff"]
        if window_weeks and forecast_dt is not None:
            params["lower"] = (forecast_dt - _td(weeks=window_weeks)).isoformat()
            clauses.append("AND submission_date::timestamp >= :lower")
    else:
        # Live: anchor at cutoff, optional upper bound.
        clauses = ["AND submission_date::timestamp > :cutoff"]
        if window_weeks and forecast_dt is not None:
            params["upper"] = (forecast_dt + _td(weeks=window_weeks)).isoformat()
            clauses.append("AND submission_date::timestamp <= :upper")

    date_clause = "\n          ".join(clauses)
    # Rejected articles stay out, by the same reject states event extraction uses.
    params["rejects"] = list(window_article_rule()["reject_states"])
    sql = text(f"""
        SELECT uri, title, summary, submission_date, publication_date,
               news_source, sentiment, future_signal, time_to_impact
        FROM articles
        WHERE topic = ANY(:topics)
          AND embedding IS NOT NULL
          AND (ingest_status IS NULL OR ingest_status <> ALL(:rejects))
          {date_clause}
        ORDER BY submission_date::timestamp DESC
        LIMIT :lim
    """)
    conn = db._temp_get_connection()
    try:
        rows = conn.execute(sql, params).mappings().all()
    finally:
        try:
            conn.close()
        except Exception:
            pass
    return [dict(r) for r in rows]


def _even_sample(rows: list, k: int) -> list:
    """Pick ``k`` rows spread evenly through ``rows``, keeping their order.

    The window query returns newest first, so this keeps the sample spread
    across the whole period instead of only its last few days.
    """
    if k <= 0:
        return []
    if len(rows) <= k:
        return rows
    step = len(rows) / k
    return [rows[int(i * step)] for i in range(k)]


async def _ann_search(
    probe: str,
    *,
    topic: str,
    forecast_iso: str,
    top_k: int,
    mode: str,
    max_articles: int,
) -> list[dict]:
    """Per-scenario ANN over articles in the post-forecast window (live mode)
    or pre-forecast window (placebo mode). Returns enriched article dicts."""
    from app.database import get_database_instance
    from app.vector_store_pgvector import _embed_texts
    from sqlalchemy import text

    db = get_database_instance()
    emb = _embed_texts([probe])[0]
    emb_str = "[" + ",".join(str(x) for x in emb) + "]"

    if mode == "placebo":
        date_clause = "AND submission_date::timestamp < :cutoff"
    else:
        date_clause = "AND submission_date::timestamp > :cutoff"

    sql = text(f"""
        SELECT uri, title, summary, submission_date, publication_date,
               news_source, sentiment, future_signal, time_to_impact,
               (embedding <=> CAST(:qv AS vector)) AS score
        FROM articles
        WHERE topic = :topic
          AND embedding IS NOT NULL
          {date_clause}
        ORDER BY embedding <=> CAST(:qv AS vector)
        LIMIT :lim
    """)

    conn = db._temp_get_connection()
    try:
        rows = conn.execute(
            sql,
            {"qv": emb_str, "topic": topic, "cutoff": forecast_iso, "lim": top_k},
        ).mappings().all()
    finally:
        try:
            conn.close()
        except Exception:
            pass

    out = []
    for r in rows:
        out.append({
            "uri": r["uri"],
            "title": r.get("title"),
            "summary": r.get("summary"),
            "submission_date": r.get("submission_date"),
            "publication_date": r.get("publication_date"),
            "news_source": r.get("news_source"),
            "sentiment": r.get("sentiment"),
            "future_signal": r.get("future_signal"),
            "time_to_impact": r.get("time_to_impact"),
            "cosine_distance": float(r.get("score") or 0.0),
        })
    return out


# ── Stage D: LLM classifier ────────────────────────────────────────────────

_PROMPT_CACHE: dict = {}


def _get_prompt() -> dict:
    if "p" not in _PROMPT_CACHE:
        from app.services.prompt_loader import PromptLoader
        _PROMPT_CACHE["p"] = PromptLoader.load_prompt("forecast_assessment", "current")
    return _PROMPT_CACHE["p"]


async def _classify_with_llm(
    *,
    model_name: str,
    topic: str,
    forecast_iso: str,
    scenario: dict,
    sibling_digest: str,
    article: dict,
) -> dict:
    from app.ai_models import get_ai_model
    from app.services.prompt_loader import PromptLoader

    prompt = _get_prompt()
    vars_ = {
        "topic": topic,
        "forecast_generated_at": forecast_iso[:10],
        "scenario_type": scenario.get("type", "h1"),
        "scenario_title": scenario.get("title", ""),
        "scenario_description": scenario.get("description", ""),
        "scenario_timeframe": scenario.get("timeframe", ""),
        "scenario_sentiment": scenario.get("sentiment", ""),
        "sibling_scenarios_digest": sibling_digest,
        "article_title": (article.get("title") or "")[:300],
        "article_date": _article_day(article) or "",
        "article_summary": (article.get("summary") or "")[:1500],
    }
    sys_prompt, user_prompt = PromptLoader.get_prompt_template(prompt, vars_)

    model = get_ai_model(model_name)
    if model is None:
        raise RuntimeError(f"AI model {model_name} not available")

    def _call_sync():
        return model.generate_response([
            {"role": "system", "content": sys_prompt},
            {"role": "user", "content": user_prompt},
        ])

    text_out = await asyncio.to_thread(_call_sync)
    return _parse_classifier_json(text_out)


_JEV_RULES = (
    "- Judge the scenario's central claim (its title), not every detail of its description.\n"
    "- If the scenario says something stays as it is (a status quo persists), evidence that it "
    "is changing makes the scenario LESS likely; evidence that change is stalling or being "
    "blocked makes it MORE likely.\n"
    "- Opinion, advice, explainers, marketing, and restatements of things already known count "
    "as no bearing, however on-topic.\n"
    "- Being on the same topic is not evidence. Something must have happened."
)

_JEV_QUESTIONS = {
    "effect": {
        "type": "choice",
        "instructions": (
            "Does `article` report something that has actually happened (an event, decision, "
            "study result, launch, policy, deal or published figure) that makes `scenario` more "
            "likely to come true, less likely, or that has no bearing on it?\n" + _JEV_RULES
        ),
        "criteria": {
            "more_likely": "The article reports a concrete development that moves things toward the scenario's central claim",
            "less_likely": "The article reports a concrete development that moves things away from the scenario's central claim",
            "no_bearing": "Commentary, advice, background, marketing or mere topical overlap; nothing has happened that changes the scenario's odds",
        },
    },
    "evidence_type": {
        "type": "choice",
        "instructions": "What kind of evidence does `article` offer about `scenario`?",
        "criteria": {
            "milestone": "A specific, dated, named event: a policy passed, a study published, a product launched, an organisation collapsed",
            "leading_indicator": "An early measurable signal: a statistic moving, a new entrant, a budget shift",
            "commentary": "Opinion or analysis without new facts",
            "anecdote": "A single example or case, suggestive but not general",
        },
    },
}

_JEV_TO_VERDICT = {
    "more_likely": "supports_trajectory",
    "less_likely": "contradicts",
    "no_bearing": "neutral_context",
}


async def _classify_with_jev(*, forecast_iso: str, scenario: dict, article: dict) -> Optional[dict]:
    """Judge one (scenario, article) pair with Jev. Returns the same shape as
    the LLM classifier, or None when Jev is unavailable so the caller can
    fall back to the LLM."""
    from app.services import typesafe_client
    if not typesafe_client.is_configured():
        return None
    state = {
        "forecast_written": (forecast_iso or "")[:10],
        "scenario": {
            "horizon": scenario.get("type", "h1"),
            "title": scenario.get("title", ""),
            "description": (scenario.get("description") or "")[:1500],
            "timeframe": scenario.get("timeframe", ""),
        },
        "article": {
            "title": (article.get("title") or "")[:300],
            "date": _article_day(article) or "",
            "summary": (article.get("summary") or "")[:1500],
        },
    }
    out = await asyncio.to_thread(
        typesafe_client.system_one, state, _JEV_QUESTIONS,
        use_case="services.forecast_assessment_service:_classify_with_jev",
        timeout_s=20,
    )
    try:
        effect = out["answers"]["effect"]
        choice = effect["choice"]
        probs = effect.get("probabilities") or {}
        ev = out["answers"].get("evidence_type") or {}
    except (TypeError, KeyError):
        return None
    if choice not in _JEV_TO_VERDICT:
        return None
    return {
        "verdict": _JEV_TO_VERDICT[choice],
        "evidence_type": ev.get("choice"),
        "confidence": float(probs.get(choice, 0.0)),
        "best_alt_scenario_idx": None,
        "rationale": (
            "Jev: more likely {:.2f}, less likely {:.2f}, no bearing {:.2f}".format(
                float(probs.get("more_likely", 0.0)),
                float(probs.get("less_likely", 0.0)),
                float(probs.get("no_bearing", 0.0)),
            )
        ),
    }


def _judge_label(judged_by: dict, classify_model: str) -> str:
    """What to record as the assessment's model: Jev, the LLM, or both."""
    from app.services import typesafe_client
    jev, llm = judged_by.get("jev", 0), judged_by.get("llm", 0)
    if jev and not llm:
        return typesafe_client.model_name()
    if jev and llm:
        return f"{typesafe_client.model_name()}+{classify_model}"
    if not llm and FORECAST_JUDGE == "jev" and typesafe_client.is_configured():
        return typesafe_client.model_name()   # nothing to judge; Jev was the judge on duty
    return classify_model


def _parse_classifier_json(text_out: str) -> dict:
    """Tolerant JSON extraction. The classifier sometimes wraps JSON in ```.
    An empty, unparseable or verdict-less reply comes back as a failed
    judgment (``judge_error`` set), which Stage D counts and leaves out; it
    used to count as neutral evidence."""
    if not text_out:
        return _failed_verdict("Empty model response")
    s = text_out.strip()
    # Strip code fences
    fence = re.match(r"^```(?:json)?\s*(.*?)\s*```\s*$", s, re.DOTALL)
    if fence:
        s = fence.group(1)
    parsed = None
    # Try direct
    try:
        parsed = json.loads(s)
    except json.JSONDecodeError:
        # Try first {...} blob
        m = re.search(r"\{.*\}", s, re.DOTALL)
        if m:
            try:
                parsed = json.loads(m.group(0))
            except Exception:
                parsed = None
    if not isinstance(parsed, dict):
        return _failed_verdict(f"Unparseable model response: {s[:120]}")
    if not parsed.get("verdict"):
        return _failed_verdict(f"Model reply has no verdict: {s[:120]}")
    return parsed


def _failed_verdict(error: str) -> dict:
    """A judgment that did not happen. Stage D counts it and drops it."""
    return dict(_neutral_verdict(error), judge_error=error)


def _neutral_verdict(rationale: str) -> dict:
    return {
        "verdict": "neutral_context",
        "best_alt_scenario_idx": None,
        "evidence_type": "commentary",
        "confidence": 0.0,
        "rationale": rationale,
    }


# ── Stage E: aggregation ───────────────────────────────────────────────────

def _aggregate_scenario(
    *,
    scenario: dict,
    s_idx: int,
    verdicts: list[dict],
    elapsed_days: int,
    deck_overlay: dict,
    full_window: bool = False,
) -> dict:
    """Produce a single forecast_scenario_verdicts row for one scenario.

    ``full_window`` ranks the top articles by the judge's confidence alone.
    There the rerank score is the claiming probe's, and a challenge article
    claimed only by rank can score 0.1, so confidence x score dropped the
    decisive counter-article from the two slots."""
    confident = [
        v for v in verdicts
        if (v.get("confidence") or 0.0) >= MIN_CONF_FOR_VERDICT_PROMOTION
    ]
    n_total = len(confident)

    supports = sum(1 for v in confident if v["verdict"] == "supports_trajectory")
    state_only = sum(1 for v in confident if v["verdict"] == "supports_state_contradicts_trajectory")
    contradicts = sum(1 for v in confident if v["verdict"] == "contradicts")
    better_other = sum(1 for v in confident if v["verdict"] == "better_fits_other_scenario")
    neutral = sum(1 for v in confident if v["verdict"] == "neutral_context")
    unrelated = sum(1 for v in confident if v["verdict"] == "unrelated")

    # Effective contradiction includes "supports_state_contradicts_trajectory"
    eff_contra = contradicts + state_only
    denom = supports + eff_contra
    directional_rate = ((supports - eff_contra) / denom) if denom > 0 else 0.0

    # Milestone density
    milestone_hits = sum(
        1 for v in confident
        if v.get("evidence_type") in ("milestone", "leading_indicator")
        and v["verdict"] in ("supports_trajectory", "contradicts")
    )
    milestone_density = (milestone_hits / n_total) if n_total > 0 else 0.0

    # Velocity: net supports per month over elapsed window
    months_elapsed = max(elapsed_days / 30.0, 0.5)
    velocity = (supports - eff_contra) / months_elapsed

    # Expected-elapsed coverage (rough): we don't have per-scenario priors yet,
    # so anchor to: a healthy on-track scenario should produce ≥ ~3 supporting
    # events per month. coverage = observed_supports / expected_supports.
    expected_supports = 3.0 * months_elapsed
    coverage = (supports / expected_supports) if expected_supports > 0 else 0.0

    # Verdict label
    label = _decide_verdict_label(
        n_confident=n_total,
        directional_rate=directional_rate,
        velocity=velocity,
        milestone_density=milestone_density,
        coverage=coverage,
        state_only=state_only,
        supports=supports,
        directional_stories=supports + eff_contra,
        elapsed_days=elapsed_days,
    )

    # Top supporting + top contradicting article snippets (for UI)
    def _rank_key(v):
        if full_window:
            return ((v.get("confidence") or 0), (v.get("rerank_score") or 0))
        return ((v.get("confidence") or 0) * (v.get("rerank_score") or 0))

    top_supports = sorted(
        [v for v in confident if v["verdict"] == "supports_trajectory"],
        key=_rank_key, reverse=True,
    )[:3]
    top_contras = sorted(
        [v for v in confident if v["verdict"] in ("contradicts", "supports_state_contradicts_trajectory")],
        key=_rank_key, reverse=True,
    )[:2]

    def _snippet(v):
        return {
            "article_uri": v.get("article_uri"),
            "title": v.get("_article_title"),
            "verdict": v.get("verdict"),
            "evidence_type": v.get("evidence_type"),
            "confidence": v.get("confidence"),
            "rationale": v.get("rationale"),
            "article_date": v.get("article_date"),
        }

    top_articles = {
        "supports": [_snippet(v) for v in top_supports],
        "contradicts": [_snippet(v) for v in top_contras],
    }

    # Optional deck-overlay enrichment.
    # In deck-granularity mode the scenario already carries _deck_meta/_deck_key
    # directly. In DB-granularity mode we resolve through the overlay's
    # scenario_title_to_deck_key mapping.
    deck_key = scenario.get("_deck_key") or (
        (deck_overlay or {}).get("scenario_title_to_deck_key", {})
                            .get(scenario.get("title"))
    )
    deck_meta = scenario.get("_deck_meta") or (
        (deck_overlay or {}).get("deck_scenarios", {}).get(deck_key)
        if deck_key else None
    )

    summary_md = _summary_md(
        scenario=scenario,
        label=label,
        n_confident=n_total,
        supports=supports,
        eff_contra=eff_contra,
        milestone_hits=milestone_hits,
        deck_meta=deck_meta,
    )

    # Surface deck info to the UI; include the original DB titles when grouped
    deck_info = None
    if deck_meta:
        deck_info = {
            "deck_key": deck_key,
            "deck_scenario_name": deck_meta.get("deck_scenario_name"),
            "consensus_pct": deck_meta.get("consensus_pct"),
            "primary_signal": deck_meta.get("primary_signal"),
            "minority_view": deck_meta.get("minority_view"),
            "decision_fork": deck_meta.get("decision_fork"),
            "action_windows": deck_meta.get("action_windows"),
            "constituent_db_titles": scenario.get("_db_scenario_titles") or [],
        }

    # Current consensus % among confident verdicts (recomputed each
    # assessment). The Wiley bundle shows this next to the original deck
    # consensus_pct so the reader can see quarter-over-quarter drift.
    current_consensus_pct = (
        round(100.0 * supports / n_total, 1) if n_total > 0 else None
    )

    return {
        "scenario_idx": s_idx,
        "horizon_type": scenario.get("type", "h1"),
        "scenario_title": scenario.get("title", ""),
        "deck_info": deck_info,
        "verdict_label": label,
        "directional_rate": round(directional_rate, 3),
        "velocity": round(velocity, 3),
        "milestone_density": round(milestone_density, 3),
        "coverage": round(coverage, 3),
        "supports": supports,
        "contradicts": contradicts,
        # Not a column: the full-window description adds it to "challenging".
        "state_only": state_only,
        "neutral": neutral + unrelated + better_other,
        "summary_md": summary_md,
        "top_articles": top_articles,
        "current_consensus_pct": current_consensus_pct,
    }


def _decide_verdict_label(
    *,
    n_confident: int,
    directional_rate: float,
    velocity: float,
    milestone_density: float,
    coverage: float,
    state_only: int,
    supports: int,
    directional_stories: Optional[int] = None,
    elapsed_days: Optional[int] = None,
) -> str:
    if n_confident < INCONCLUSIVE_MIN_ARTICLES:
        return "Inconclusive"
    # Too little evidence, or too soon, for a judgment to mean anything: a
    # handful of articles a fortnight in can swing between opposite labels.
    if directional_stories is not None and directional_stories < MIN_DIRECTIONAL_STORIES:
        return "Inconclusive"
    if elapsed_days is not None and elapsed_days < MIN_ELAPSED_DAYS:
        return "Inconclusive"

    # Off-track first — strong evidence against the trajectory wins
    if directional_rate < DIRECTIONAL_RATE_OFFTRACK:
        return "Off-track"
    if state_only >= 3 and state_only > supports:
        return "Off-track"

    # Accelerating requires milestones — guards against generic-commentary inflation
    if velocity > 0 and milestone_density > 0.15 and coverage > 1.0:
        return "Accelerating"

    if directional_rate > DIRECTIONAL_RATE_ONTRACK and velocity >= 0:
        return "On-track"

    if abs(directional_rate) <= 0.1 and abs(velocity) <= 1.0:
        return "Stalled"

    return "Inconclusive"


#: Full-window rows carry this marker in place of a label. The Stage E rule
#: turns counts into On-track, Off-track or Accelerating; the Wiley bundle
#: must describe the evidence instead. Until 19 Oct 2026 the marker was
#: "Inconclusive", which readers took as a finding about every scenario.
FULL_WINDOW_VERDICT_LABEL = "not_labelled"


def _describe_without_verdict(row: dict, scenario: dict, deck_overlay: dict,
                              judging: Optional[dict] = None) -> None:
    """Replace the count-derived label and its summary line with counts.
    ``judging`` (Stage D's counts for this scenario) adds how many of its
    judgments failed, so a failed judging does not read as no evidence."""
    row["verdict_label"] = FULL_WINDOW_VERDICT_LABEL
    deck_name = (row.get("deck_info") or {}).get("deck_scenario_name")
    # "Challenging" includes judgments that back the current state but go
    # against the trajectory (the LLM fallback can return them), so every
    # confident judgment is in one of the three counts.
    state_only = int(row.get("state_only") or 0)
    challenging = int(row.get("contradicts") or 0) + state_only
    detail = (f" ({state_only} of them back the current state but not the trajectory)"
              if state_only else "")
    lines = [
        f"_{scenario.get('title', '')}_"
        + (f" (deck scenario **{deck_name}**)" if deck_name else ""),
        f"Confident article judgments: {row.get('supports', 0)} supporting, "
        f"{challenging} challenging{detail}, {row.get('neutral', 0)} with no bearing. "
        "Counts describe what was read; they are not a verdict on the forecast.",
    ]
    failed = scenario_judge_error_line(judging or {})
    if failed:
        lines.append(failed)
    row["summary_md"] = "\n\n".join(lines)
    # The supporting share of confident judgments is a count-derived figure;
    # route writers print it as "Current consensus". The counts stay on the row.
    row["current_consensus_pct"] = None


def _summary_md(*, scenario, label, n_confident, supports, eff_contra, milestone_hits, deck_meta) -> str:
    title = scenario.get("title", "")
    h = scenario.get("type", "h1").upper()
    lines = [
        f"**Verdict: {label}** — H{h[-1]}: _{title}_",
        f"Based on {n_confident} confident article verdicts: "
        f"{supports} supporting, {eff_contra} contradicting trajectory, "
        f"{milestone_hits} concrete milestones / leading indicators.",
    ]
    if deck_meta:
        lines.append(
            f"Maps to deck scenario **{deck_meta.get('deck_scenario_name')}** "
            f"({deck_meta.get('consensus_pct')}% original consensus)."
        )
    return "\n\n".join(lines)


# ── Stage F: surprises ─────────────────────────────────────────────────────

def _find_surprises(
    *,
    pool: list[dict],
    ambiguous_pairs: list,
    unrelated_verdicts: list,
    scenarios: list,
) -> list[dict]:
    """Identify clusters of articles that no scenario explains.

    We attempt HDBSCAN clustering on article embeddings if scikit-learn /
    hdbscan are available; otherwise fall back to a simpler "top N most
    ambiguous" grouping with a TF-IDF top-terms label. This keeps the feature
    working in dev environments that don't have the optional deps.
    """
    unrelated_uris = {v["article_uri"] for v in unrelated_verdicts}
    ambiguous_uris = {(a.get("uri") or a.get("id")) for a, _ in ambiguous_pairs}
    residual_uris = unrelated_uris | ambiguous_uris
    if not residual_uris:
        return []

    residual_articles = [a for a in pool if (a.get("uri") or a.get("id")) in residual_uris]
    if len(residual_articles) < 8:
        return []

    # Try HDBSCAN + light keyword labelling
    try:
        return _cluster_with_hdbscan(residual_articles)
    except Exception as e:
        logger.info(f"HDBSCAN not available, using keyword fallback: {e}")
        return _cluster_keyword_fallback(residual_articles)


def _cluster_with_hdbscan(articles: list[dict]) -> list[dict]:
    import numpy as np
    from sqlalchemy import text
    from app.database import get_database_instance

    db = get_database_instance()
    uris = [a.get("uri") or a.get("id") for a in articles]
    placeholders = ",".join([f":u{i}" for i in range(len(uris))])
    params = {f"u{i}": u for i, u in enumerate(uris)}
    sql = text(f"SELECT uri, embedding FROM articles WHERE uri IN ({placeholders}) AND embedding IS NOT NULL")
    conn = db._temp_get_connection()
    try:
        rows = conn.execute(sql, params).mappings().all()
    finally:
        try:
            conn.close()
        except Exception:
            pass

    if not rows:
        return _cluster_keyword_fallback(articles)

    by_uri = {a.get("uri") or a.get("id"): a for a in articles}
    vectors, kept_uris = [], []
    for r in rows:
        emb = r.get("embedding")
        if emb is None:
            continue
        if isinstance(emb, str):
            # pgvector text format: "[0.1,0.2,...]"
            try:
                emb = [float(x) for x in emb.strip("[]").split(",")]
            except Exception:
                continue
        vectors.append(emb)
        kept_uris.append(r["uri"])

    if len(vectors) < 8:
        return _cluster_keyword_fallback(articles)

    X = np.array(vectors)
    try:
        import hdbscan  # type: ignore
        clusterer = hdbscan.HDBSCAN(min_cluster_size=5, metric="euclidean")
        labels = clusterer.fit_predict(X)
    except ImportError:
        from sklearn.cluster import DBSCAN  # type: ignore
        clusterer = DBSCAN(eps=0.35, min_samples=5, metric="cosine")
        labels = clusterer.fit_predict(X)

    clusters: dict[int, list] = {}
    for uri, lab in zip(kept_uris, labels):
        if lab == -1:
            continue
        clusters.setdefault(int(lab), []).append(uri)

    out = []
    for lab, uri_list in sorted(clusters.items(), key=lambda kv: -len(kv[1])):
        if len(uri_list) < 5:
            continue
        cluster_articles = [by_uri[u] for u in uri_list if u in by_uri]
        out.append({
            "size": len(cluster_articles),
            # Rows minus syndicated repeats. A theme whose rows are one story
            # republished by 13 local papers is not a 14-article theme.
            "distinct_stories": _distinct_stories(cluster_articles),
            "label": _keyword_label([a.get("title", "") for a in cluster_articles]),
            "sample_articles": _dedupe_samples(cluster_articles),
        })
    # Rank by distinct stories so a single wire story cannot outrank a theme
    # that genuinely has several independent ones.
    out.sort(key=lambda c: (-(c.get("distinct_stories") or 0), -(c.get("size") or 0)))
    return out


async def _label_clusters_with_llm(topic: str, clusters: list[dict]) -> list[dict]:
    """Replace keyword-salad cluster labels with LLM-named ones and drop
    clusters the labeler judges off-topic.

    Mutates each cluster in-place to set ``label`` to the LLM's name and
    record the original keyword label as ``keyword_label`` for audit.
    Drops clusters where ``topic_relevance`` is false.

    Best-effort: any per-cluster failure leaves that cluster's original
    keyword label intact rather than blocking the assessment.
    """
    if not clusters:
        return clusters

    try:
        from app.services.wiley_bundle_supervisor import _call_agent  # async LLM caller
    except Exception as e:
        logger.warning("Cluster labeler unavailable (%s); keeping keyword labels", e)
        return clusters

    out: list[dict] = []
    for c in clusters:
        original = c.get("label") or ""
        titles = [s.get("title") for s in (c.get("sample_articles") or []) if s.get("title")]
        if not titles:
            out.append(c)
            continue
        try:
            resp = await _call_agent("forecast_cluster_label_agent", {
                "topic": topic,
                "fallback_label": original,
                "article_titles": titles,
            })
        except Exception as e:
            logger.warning("Cluster labeler call failed for '%s': %s — keeping keyword label", original, e)
            out.append(c)
            continue

        if not resp or not resp.get("name"):
            out.append(c)
            continue

        if resp.get("topic_relevance") is False:
            logger.info(
                "Dropping off-topic cluster '%s' (LLM name='%s', size=%d): %s",
                original, resp.get("name"), c.get("size", 0), resp.get("rationale") or "",
            )
            continue

        # Keep the keyword label as audit trail
        c["keyword_label"] = original
        c["label"] = resp["name"]
        if resp.get("rationale"):
            c["label_rationale"] = resp["rationale"]

        # Prune individual off-topic sample articles the LLM flagged inside
        # a kept cluster (e.g. the Ukraine robot-war article in an otherwise
        # pharma cluster). Indices are into the article_titles list we sent.
        off_topic = resp.get("off_topic_article_indices") or []
        if isinstance(off_topic, list) and off_topic:
            try:
                drop = {int(i) for i in off_topic if isinstance(i, (int, float))}
                samples = c.get("sample_articles") or []
                kept_samples = [s for i, s in enumerate(samples) if i not in drop]
                if kept_samples:
                    c["pruned_article_count"] = len(samples) - len(kept_samples)
                    c["sample_articles"] = kept_samples
                    # Reflect the prune in the cluster size so the UI doesn't
                    # claim "N articles" while showing fewer.
                    if isinstance(c.get("size"), int):
                        c["size"] = max(0, c["size"] - c["pruned_article_count"])
            except Exception as e:
                logger.warning("Failed to apply off-topic prune for cluster '%s': %s", original, e)
        out.append(c)
    return out


def _story_key(title: str) -> str:
    """Normalised headline, for collapsing syndicated copies of one story.

    Wire and Conversation pieces get republished verbatim by dozens of local
    outlets under the same headline and different URLs, so they are distinct
    rows but a single story. Counting the rows made a one-article theme look
    like a fourteen-article one and filled the sample list with the same
    headline five times.
    """
    import re as _re
    t = (title or "").strip().lower()
    t = _re.sub(r"[‘’“”'\"]", "", t)
    t = _re.sub(r"[^a-z0-9]+", " ", t)
    return " ".join(t.split())[:120]


def _dedupe_samples(articles: list[dict], limit: int = 5) -> list[dict]:
    """Up to ``limit`` sample articles, one per distinct story."""
    seen: set = set()
    out: list[dict] = []
    for a in articles:
        key = _story_key(a.get("title") or "")
        if key and key in seen:
            continue
        if key:
            seen.add(key)
        out.append({"uri": a.get("uri") or a.get("id"),
                    "title": a.get("title"),
                    "date": a.get("submission_date") or a.get("publication_date")})
        if len(out) >= limit:
            break
    return out


def _distinct_stories(articles: list[dict]) -> int:
    """Distinct headlines in a cluster, ignoring syndicated repeats."""
    return len({_story_key(a.get("title") or "") for a in articles if a.get("title")})


def _cluster_keyword_fallback(articles: list[dict]) -> list[dict]:
    """No-cluster fallback: just label the residual as one bucket."""
    return [{
        "size": len(articles),
        "distinct_stories": _distinct_stories(articles),
        "label": _keyword_label([a.get("title", "") for a in articles]),
        "sample_articles": _dedupe_samples(articles),
        "note": "Unclustered residual — install hdbscan or scikit-learn for clustering",
    }]


def _keyword_label(titles: list[str]) -> str:
    """Cheap top-3 token labelling, stopword-filtered."""
    stop = {
        "the", "and", "for", "with", "from", "into", "amid", "over", "this",
        "that", "after", "before", "about", "their", "what", "have", "been",
        "could", "would", "should", "more", "than", "they", "them", "will",
        "are", "was", "but", "his", "her", "its", "out", "new", "how", "why",
        "who", "you", "your", "our", "all", "any", "can", "not", "one",
        "two", "three", "now", "still", "yet", "say", "says", "said", "may",
        "must", "make", "made", "year", "years", "amid", "without",
    }
    counts: dict[str, int] = {}
    for t in titles:
        if not t:
            continue
        for w in re.findall(r"[A-Za-z][A-Za-z\-]+", t.lower()):
            if len(w) < 4 or w in stop:
                continue
            counts[w] = counts.get(w, 0) + 1
    top = sorted(counts.items(), key=lambda kv: -kv[1])[:3]
    if not top:
        return "Unlabelled cluster"
    return ", ".join(w for w, _ in top)


# ── Helpers ────────────────────────────────────────────────────────────────

def _scenario_probe(scenario: dict) -> str:
    return (
        f"{scenario.get('title','')}. "
        f"{scenario.get('description','')} "
        f"Timeframe: {scenario.get('timeframe','')}."
    )


def _article_text(article: dict) -> str:
    parts = [article.get("title") or "", article.get("summary") or ""]
    return ". ".join(p for p in parts if p).strip()[:4000]


def _build_sibling_digest(scenarios: list[dict]) -> str:
    lines = []
    for i, s in enumerate(scenarios):
        lines.append(f"{i}: [{s.get('type','?')}] {s.get('title','')}")
    return "\n".join(lines)


def _load_deck_overlay(topic: str, scenarios: Optional[list] = None) -> dict:
    """Find the deck overlay for ``topic``.

    Each overlay file declares its own ``topic`` field; we don't rely on
    filenames so adding a new topic only needs dropping the file in place.

    Several files can claim one topic: a regenerated overlay sits beside the
    hand-written one it replaced. This used to return the first by filename,
    so on wileytest a May overlay for an old run shadowed the current one for
    Open Science, mapped 0 of 13 scenario titles, and every assessment fell
    back to the raw scenarios (6 Oct 2026). Now, given the run's
    ``scenarios``, the overlay that maps the most of their titles wins; ties,
    and callers without scenarios, get the newest file.
    """
    if not DECK_OVERLAY_DIR.exists():
        return {}
    candidates = []
    for path in DECK_OVERLAY_DIR.glob("*_deck_overlay.json"):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            mtime = path.stat().st_mtime
        except Exception:
            continue
        if data.get("topic") == topic:
            candidates.append((path, data, mtime))
    if not candidates:
        return {}

    titles = {s.get("title") for s in (scenarios or []) if isinstance(s, dict) and s.get("title")}

    def _rank(c):
        mapped = len(titles & set((c[1].get("scenario_title_to_deck_key") or {}).keys()))
        return (mapped, c[2])

    best = max(candidates, key=_rank)
    if len(candidates) > 1:
        logger.warning(
            "%d deck overlays claim topic %r; using %s (maps %d of %d scenario "
            "titles), ignoring %s. Retire the stale ones.",
            len(candidates), topic, best[0].name, _rank(best)[0], len(titles),
            ", ".join(c[0].name for c in candidates if c is not best),
        )
    return best[1]


def source_topic_for_display_name(display_name: str) -> Optional[str]:
    """Reverse of the deck overlay's ``display_name`` — the real DB topic.

    Exports that stored a post-overlay name ("Scientific Publishing") cannot
    look it up in ``articles`` / ``future_horizons_runs`` / ``forecast_assessments``,
    which hold the source name ("Scientific Publishers - General Monitoring").
    Returns None when the string is not a display name, so callers can tell
    "no mapping" from "maps to itself".
    """
    if not display_name or not DECK_OVERLAY_DIR.exists():
        return None
    for path in sorted(DECK_OVERLAY_DIR.glob("*_deck_overlay.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            continue
        if data.get("display_name") == display_name and data.get("topic"):
            return data["topic"]
    return None


def _build_deck_scenarios(db_scenarios: list[dict], overlay: dict) -> list[dict]:
    """Collapse the N raw DB scenarios into the M named deck scenarios via
    the overlay's ``scenario_title_to_deck_key`` mapping. Each deck scenario
    gets a synthesized description that fuses its primary_signal with the
    descriptions of all DB scenarios mapped to it — so the reranker has the
    full evidence to score against."""
    title_to_key = overlay.get("scenario_title_to_deck_key") or {}
    deck_scenarios = overlay.get("deck_scenarios") or {}

    # Group DB scenarios by their deck key, preserving overlay's order.
    grouped: dict[str, list[dict]] = {k: [] for k in deck_scenarios.keys()}
    for s in db_scenarios:
        key = title_to_key.get(s.get("title"))
        if key and key in grouped:
            grouped[key].append(s)

    result: list[dict] = []
    for key, meta in deck_scenarios.items():
        members = grouped.get(key, [])
        if not members:
            continue

        # Horizon: take the first member's type if overlay's horizon is
        # combined (e.g. "h1_h3"); the overlay's horizon is for display only.
        horizon = members[0].get("type", "h1")
        # Timeframe: widest range across members.
        timeframes = [m.get("timeframe") for m in members if m.get("timeframe")]
        timeframe = timeframes[0] if timeframes else "2025-2040"

        primary_signal = meta.get("primary_signal", "")
        merged_desc_parts = [primary_signal] if primary_signal else []
        for m in members:
            if m.get("description"):
                merged_desc_parts.append(m["description"])

        result.append({
            "type": horizon,
            "title": meta.get("deck_scenario_name", key),
            "description": " ".join(merged_desc_parts)[:4000],
            "timeframe": timeframe,
            "sentiment": members[0].get("sentiment", ""),
            # Provenance — preserved for downstream display + debugging
            "_deck_key": key,
            "_deck_meta": meta,
            "_db_scenario_titles": [m.get("title") for m in members],
        })
    return result


def _to_iso(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, date):
        return value.isoformat()
    return str(value)


def _parse_date(iso_str: str) -> Optional[datetime]:
    if not iso_str:
        return None
    try:
        return datetime.fromisoformat(iso_str.replace("Z", "+00:00"))
    except ValueError:
        try:
            return datetime.strptime(iso_str[:10], "%Y-%m-%d")
        except ValueError:
            return None


def _elapsed_days(forecast_date: Optional[datetime]) -> int:
    if forecast_date is None:
        return 90
    today = datetime.utcnow().date()
    fd = forecast_date.date() if hasattr(forecast_date, "date") else forecast_date
    return max((today - fd).days, 1)


def _count_labels(labels: list[str]) -> dict:
    out: dict[str, int] = {}
    for l in labels:
        out[l] = out.get(l, 0) + 1
    return out


def _emit(cb, pct, msg):
    if cb is not None:
        try:
            cb(pct, msg)
        except Exception:
            logger.debug("progress_callback raised", exc_info=True)


def apply_baseline_correction(
    *,
    live_assessment_id: str,
    placebo_assessment_id: str,
    pair: Optional[dict] = None,
) -> dict:
    """Compute per-scenario baseline-corrected support rates and patch the
    live assessment's summary with the result.

    For each scenario:
        live_rate    = supports / pool_size  (post-forecast)
        placebo_rate = supports / pool_size  (pre-forecast, same N weeks)
        net_rate     = live_rate − placebo_rate

    Positive net_rate ⇒ the forecast trajectory accelerated after the
    forecast was made (beyond the baseline rate observed before it).
    Near-zero or negative net_rate ⇒ the article-level signal is no stronger
    than it was before the forecast existed — either the forecast was a
    pure trend extrapolation, or the classifier is responding to topical
    overlap rather than incremental evidence.

    With ``pair`` (the Wiley full-window pair) no label is written. The
    "Above/At/Below baseline" label was a verdict from counts: a fixed
    half-point cut with no interval, so about ten extra supporting articles
    on a 1,958-article window flipped it. Instead each scenario gets the two
    counts, the two pool sizes, the difference in percentage points with a
    95% interval, and a sentence that says only that. When the placebo pool
    is empty, or under PLACEBO_MIN_SIZE_RATIO of the live pool, the
    comparison is marked unavailable and only the counts are kept.

    Without ``pair`` (the sampled Forecast Tracker routes) the old label is
    still written, unless the live row is full-window: then the figures-only
    description is written whatever the caller passed.

    Returns the correction block written to the live summary.
    """
    from app.database import get_database_instance

    db = get_database_instance()
    facade = db.facade

    live = facade.get_latest_forecast_assessment_by_id(live_assessment_id) \
        if hasattr(facade, "get_latest_forecast_assessment_by_id") \
        else _load_assessment_by_id(live_assessment_id)
    placebo = _load_assessment_by_id(placebo_assessment_id)
    if not live or not placebo:
        return {}

    placebo_by_idx = {v["scenario_idx"]: v for v in placebo.get("scenario_verdicts", [])}
    # A full-window live row never gets the old label, whoever calls this.
    if pair is not None or _summary_of(live).get("full_window"):
        correction = describe_baseline(live, placebo, placebo_by_idx)
        correction.update({"live_assessment_id": live_assessment_id,
                           "placebo_assessment_id": placebo_assessment_id, "pair": pair})
        _write_correction(db, live_assessment_id, correction)
        return correction

    live_pool = max(int(live.get("evidence_count") or 0), 1)
    placebo_pool = max(int(placebo.get("evidence_count") or 0), 1)

    per_scenario: dict = {}
    for lv in live.get("scenario_verdicts", []):
        idx = lv["scenario_idx"]
        pv = placebo_by_idx.get(idx) or {}
        live_rate = (lv.get("supports") or 0) / live_pool
        placebo_rate = (pv.get("supports") or 0) / placebo_pool
        net_rate = live_rate - placebo_rate
        if net_rate > 0.005:
            label = "Above baseline"
        elif net_rate < -0.005:
            label = "Below baseline"
        else:
            label = "At baseline"
        per_scenario[idx] = {
            "live_supports": lv.get("supports") or 0,
            "placebo_supports": pv.get("supports") or 0,
            "live_pool": live_pool,
            "placebo_pool": placebo_pool,
            "live_rate": round(live_rate, 5),
            "placebo_rate": round(placebo_rate, 5),
            "net_rate": round(net_rate, 5),
            "label": label,
        }

    # Patch live assessment summary with the correction block + cross-link.
    correction = {
        "method": "live_rate − placebo_rate (pool-normalised supports)",
        "live_assessment_id": live_assessment_id,
        "placebo_assessment_id": placebo_assessment_id,
        "live_pool": live_pool,
        "placebo_pool": placebo_pool,
        "per_scenario": per_scenario,
    }
    _write_correction(db, live_assessment_id, correction)
    return correction


def _wilson(k: int, n: int, z: float = 1.96) -> tuple:
    import math
    if n <= 0:
        return 0.0, 1.0
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return max(0.0, c - h), min(1.0, c + h)


def rate_difference_interval(k1: int, n1: int, k2: int, n2: int, z: float = 1.96) -> tuple:
    """95% interval for k1/n1 - k2/n2 (Newcombe's hybrid score method)."""
    import math
    p1, p2 = k1 / n1, k2 / n2
    l1, u1 = _wilson(k1, n1, z)
    l2, u2 = _wilson(k2, n2, z)
    d = p1 - p2
    lo = d - math.sqrt((p1 - l1) ** 2 + (u2 - p2) ** 2)
    hi = d + math.sqrt((u1 - p1) ** 2 + (p2 - l2) ** 2)
    return lo, hi


def _pct(x: float) -> str:
    return f"{100 * x:.2f}%"


def _pts(x: float) -> str:
    return f"{100 * x:+.2f}"


def _summary_of(assessment: dict) -> dict:
    v = _loads_deep((assessment or {}).get("summary")) or {}
    return v if isinstance(v, dict) else {}


def describe_baseline(live: dict, placebo: dict, placebo_by_idx: dict) -> dict:
    """The live-vs-placebo support rates as figures, with no label.

    The comparison leaves out recovered articles that only an explicit
    accept let in (``articles_recovered_below_rule``): recoveries come from
    the live window's rejects, so the placebo pool has none and the two
    pools would be drawn differently. Those articles and their supporting
    judgments are reported next to it. Each row also says how many articles
    were judged against the scenario and how many judgments failed.
    No ``net_rate`` and no label: readers turned both into "above baseline".
    """
    ls_sum, ps_sum = _summary_of(live), _summary_of(placebo)
    live_all = int(live.get("evidence_count") or 0)
    placebo_all = int(placebo.get("evidence_count") or 0)
    live_below = int(ls_sum.get("articles_recovered_below_rule") or 0)
    placebo_below = int(ps_sum.get("articles_recovered_below_rule") or 0)
    live_n, placebo_n = live_all - live_below, placebo_all - placebo_below
    live_judging = ls_sum.get("per_scenario_judging") or {}
    placebo_judging = ps_sum.get("per_scenario_judging") or {}
    reason = None
    if live_n <= 0:
        reason = "the live window holds no articles"
    elif placebo_n <= 0:
        reason = "the placebo window before the forecast holds no articles"
    elif placebo_n < PLACEBO_MIN_SIZE_RATIO * live_n:
        reason = (f"the placebo window holds {placebo_n:,} articles against {live_n:,} in the live "
                  f"window, under {PLACEBO_MIN_SIZE_RATIO:.0%} of its size")
    per_scenario: dict = {}
    for lv in live.get("scenario_verdicts", []):
        idx = lv["scenario_idx"]
        pv = placebo_by_idx.get(idx) or {}
        lj = live_judging.get(str(idx)) or {}
        pj = placebo_judging.get(str(idx)) or {}
        ls_all, ps_all = int(lv.get("supports") or 0), int(pv.get("supports") or 0)
        ls = ls_all - int(lj.get("supports_below_rule") or 0)
        ps = ps_all - int(pj.get("supports_below_rule") or 0)
        row = {"live_supports": ls, "live_pool": live_n, "placebo_supports": ps,
               "placebo_pool": placebo_n, "available": reason is None,
               "live_recovered_below_rule": live_below,
               "live_supports_recovered_below_rule": ls_all - ls,
               "live_supports_all": ls_all, "live_pool_all": live_all,
               "live_pairs_judged": lj.get("pairs_judged"),
               "live_pairs_attempted": lj.get("pairs_attempted"),
               "live_judge_errors": lj.get("judge_errors"),
               "placebo_pairs_attempted": pj.get("pairs_attempted"),
               "placebo_judge_errors": pj.get("judge_errors"),
               "difference_points": None, "difference_interval_95_points": None}
        if lj.get("pairs_judged") is not None:
            head = (f"Of {live_all:,} articles read since the forecast, {lj['pairs_judged']:,} were "
                    f"judged against this scenario and {ls_all:,} were judged supporting.")
        else:
            head = f"Of {live_all:,} articles read since the forecast, {ls_all:,} were judged supporting."
        parts = [head]
        if reason is None:
            lr, pr = ls / live_n, ps / placebo_n
            lo, hi = rate_difference_interval(ls, live_n, ps, placebo_n)
            row.update({
                "live_rate": round(lr, 5), "placebo_rate": round(pr, 5),
                "difference_points": round(100 * (lr - pr), 3),
                "difference_interval_95_points": [round(100 * lo, 3), round(100 * hi, 3)],
            })
            parts.append(
                f"Supporting share: {ls:,} of {live_n:,} ({_pct(lr)}) since the forecast, against "
                f"{ps:,} of {placebo_n:,} ({_pct(pr)}) in the window before it, a difference of "
                f"{_pts(lr - pr)} points (95% interval {_pts(lo)} to {_pts(hi)}).")
            if live_below:
                parts.append(
                    f"That comparison leaves out {live_below:,} recovered articles that only an "
                    f"explicit accept let in ({ls_all - ls:,} of them judged supporting), because "
                    f"the window before the forecast has no such recoveries.")
        else:
            parts.append(f"No pre-forecast comparison: {reason}.")
        errs = [(lj, "since the forecast"), (pj, "in the window before it")]
        missing = [f"{int(j['judge_errors']):,} of {int(j.get('pairs_attempted') or 0):,} {where}"
                   for j, where in errs if int(j.get("judge_errors") or 0) > 0]
        if missing:
            parts.append(f"Judgments that failed and are not counted: {'; '.join(missing)}.")
        row["description"] = " ".join(parts)
        per_scenario[idx] = row
    out = {"method": ("support rate since the forecast vs the same rate in an equal-sized window "
                      "before it, both without recovered articles only an accept let in; "
                      "difference in percentage points with a 95% interval (Newcombe hybrid "
                      "score); descriptive only, no label"),
           "status": "available" if reason is None else "unavailable",
           # live_pool is every article read, the same number as
           # evidence_count, because the single-topic deck prints it as
           # "Articles analysed". The comparison's own pool is
           # comparison_live_pool (without accept-only recoveries).
           "live_pool": live_all, "comparison_live_pool": live_n, "placebo_pool": placebo_n,
           "live_pool_all": live_all, "live_recovered_below_rule": live_below,
           "per_scenario": per_scenario}
    if reason:
        out["unavailable_reason"] = reason
    return out


def _write_correction(db, live_assessment_id: str, correction: dict) -> None:
    """Read-modify-write the live row's summary with the correction block."""
    from sqlalchemy import select, update
    from app.database_models import t_forecast_assessments
    import json as _json
    conn = db._temp_get_connection()
    try:
        row = conn.execute(
            select(t_forecast_assessments.c.summary).where(
                t_forecast_assessments.c.id == live_assessment_id
            )
        ).fetchone()
        summary = {}
        if row and row[0]:
            v = row[0]
            summary = _json.loads(v) if isinstance(v, str) else dict(v)
        summary["baseline_correction"] = correction
        # The measured false-reject rate, when the pair carried one.
        gm = (correction.get("pair") or {}).get("gate_measure") if isinstance(correction, dict) else None
        if gm:
            summary["gate_measure"] = gm
        conn.execute(
            update(t_forecast_assessments)
            .where(t_forecast_assessments.c.id == live_assessment_id)
            .values(summary=_json.dumps(summary))
        )
        conn.commit()
    finally:
        try:
            conn.close()
        except Exception:
            pass


def _load_assessment_by_id(assessment_id: str) -> dict:
    """Direct loader by primary key (the facade's get_latest is keyed on run_id)."""
    import json as _json
    from sqlalchemy import select
    from app.database import get_database_instance
    from app.database_models import (
        t_forecast_assessments,
        t_forecast_scenario_verdicts,
    )

    db = get_database_instance()
    conn = db._temp_get_connection()
    try:
        row = conn.execute(
            select(t_forecast_assessments).where(
                t_forecast_assessments.c.id == assessment_id
            )
        ).mappings().fetchone()
        if not row:
            return {}
        out = dict(row)
        for k in ("surprises", "summary", "config"):
            if isinstance(out.get(k), str):
                try:
                    out[k] = _json.loads(out[k])
                except Exception:
                    pass
        v_rows = conn.execute(
            select(t_forecast_scenario_verdicts).where(
                t_forecast_scenario_verdicts.c.assessment_id == assessment_id
            ).order_by(t_forecast_scenario_verdicts.c.scenario_idx.asc())
        ).mappings().all()
        out["scenario_verdicts"] = [dict(r) for r in v_rows]
        return out
    finally:
        try:
            conn.close()
        except Exception:
            pass


async def _persist_empty(
    db, run_id, topic, n_scenarios, mode, classify_model, started,
    max_articles, margin, note,
) -> dict:
    if mode == "live" and _has_hand_state(_fresh_carry_over(db, topic, None) or {}):
        # An empty live row would become the newest live row, the one the
        # bundle reads, and it has no narrative, locks or verdicts.
        raise EmptyAssessmentWindow(
            f"{note} for {topic!r}; the newest live row has hand-set narrative, locks "
            "or synthesis, so no empty live row is written over it")
    aid = str(uuid.uuid4())
    db.facade.save_forecast_assessment(
        assessment_id=aid,
        run_id=run_id,
        topic=topic,
        evidence_count=0,
        scenarios_count=n_scenarios,
        ambiguous_count=0,
        unrelated_count=0,
        surprises=[],
        summary={"note": note, "topic": topic},
        mode=mode,
        model_used=classify_model,
        runtime_seconds=time.time() - started,
        config={"max_articles": max_articles, "stage_c_margin": margin},
    )
    # This row, not "the latest live row for the run": an empty placebo used
    # to come back as the live row.
    return _hydrate_assessment_by_id(db, aid) or db.facade.get_latest_forecast_assessment(run_id)


# ── Full-window mode (Wiley bundle, plan Step 6, 17 Oct 2026) ──────────────
#
# Before this the assessment took the newest 2,000 articles, sampled them
# down to the reranker's 1,500-pair ceiling (300 articles at 5 scenarios) and
# gave each article to one scenario at most: about 75 of 2,105 Quantum
# articles were ever judged, and the deck called the 300 "Articles analysed".
# Full-window mode reads every approved article in the frozen window and
# says how many it read.

#: Fallbacks for the window article rule, used only when the modules that
#: own it cannot be imported. The rule itself is event extraction's
#: (``facade.list_window_articles``): analysed, topic alignment above
#: ``_MIN_ALIGNMENT``, not in a reject state. "Articles analysed" also counts
#: recovered articles that only their accept let in, so it can exceed
#: ``extraction_coverage.approved_in_window``; ``articles_analysed_by_rule``
#: leaves those out and is the number to compare with it.
_FALLBACK_REJECT_STATES = ("filtered_relevance", "enrichment_failed")
_FALLBACK_MIN_ALIGNMENT = 0.3

#: Any probe claims an article when it scores at least this. Re-measured
#: query-first on 19 Oct 2026 (wiley_pilot, 400 Quantum Computing articles
#: from the Q4 2026 window, the 5 Quantum Advantage scenarios and their 61
#: protocol conditions): the scenario texts claim 3, 3, 17, 23 and 23
#: articles at 0.5; the conditions claim 0 to 3 each. At 0.1 the scenario
#: texts would claim 128 to 283 of the 400, most of the window, so the
#: floor stays at 0.5 and the rank claims (CONDITION_TOP_K, SCENARIO_TOP_K)
#: do the main work.
FULL_WINDOW_MIN_SCORE: float = STAGE_B_MIN_SCORE

#: A condition probe (support or challenge) also claims its top-ranked
#: articles, whatever their score. Cross-encoder scores on short news text
#: are sharp and poorly calibrated across queries; the rank within the
#: window is the usable signal. Stage D's judge then decides the direction.
#: Re-measured query-first on 19 Oct 2026 with bge-reranker-base on the
#: Federal R&D window (wiley_pilot, 104-105 articles). No Federal R&D
#: protocol exists, so these are hand-written conditions: "NASA
#: administrator downplays proposed cuts" ranks 1st on two close
#: paraphrases of it, but 33rd, 34th and 73rd on three looser ones (scores
#: 0.001 to 0.19). The top 20 catches it only when the condition is
#: written close to the event, so the protocol conditions matter.
#: (The 18 Oct figures, 0.12 and 14th of 106, were document-first.)
#: A fixed number, not a share of the window: 10% of the 8,957-article
#: Quantum Advantage window was 896 articles per condition, mostly off-topic.
CONDITION_TOP_K: int = 20

#: A scenario-text probe also claims its top-ranked articles, like a
#: condition, among the articles whose closest scenario text is its own.
#: Query-first, two of five Quantum Advantage scenarios claimed only 3
#: articles each at the 0.5 floor (see FULL_WINDOW_MIN_SCORE), so without
#: this a scenario with no protocol conditions had almost no candidates.
#: It adds at most this many judge calls per scenario. None means the same
#: as CONDITION_TOP_K, read when the run starts.
SCENARIO_TOP_K: Optional[int] = None


def default_scenario_top_k() -> int:
    """How many top-ranked articles each scenario-text probe claims."""
    return CONDITION_TOP_K if SCENARIO_TOP_K is None else int(SCENARIO_TOP_K)

#: Which probes score each scenario. "scenario" is its own text; "support"
#: and "challenge" are the evidence protocol's conditions, one probe each.
FULL_WINDOW_PROBES = ("scenario", "support", "challenge")

#: Up to this many article-probe pairs, every pair is cross-encoded (about
#: 45 minutes on CPU at 0.13 s a pair).
FULL_SCORE_MAX_PAIRS: int = 20_000

#: Above that, an embedding prefilter picks which pairs the cross-encoder
#: reads. Every article is still scored; none is dropped. Each article is
#: scored against its PREFILTER_SCENARIOS_PER_ARTICLE closest scenarios
#: (by its closest probe of each), on each one's own text and its
#: PREFILTER_CONDITIONS_PER_SCENARIO closest conditions. Each probe is also
#: scored against its PREFILTER_ARTICLES_PER_PROBE closest articles, so
#: every condition has candidates for its top CONDITION_TOP_K. An article
#: without an embedding is scored against every probe. Measured 19 Oct 2026
#: on wiley_pilot, Quantum Advantage Q4 2026: 8,957 articles x 66 probes is
#: 591k pairs (about 22 hours on CPU); the prefilter scores at most 56k.
PREFILTER_SCENARIOS_PER_ARTICLE: int = 2
PREFILTER_CONDITIONS_PER_SCENARIO: int = 2
PREFILTER_ARTICLES_PER_PROBE: int = 2 * CONDITION_TOP_K

#: The Wiley pair runs the placebo half only when this is on. No Wiley
#: writer, renderer or the assessment controller reads the comparison, and
#: the placebo judges a second pool the size of the live window, so it is off
#: until something reads it (19 Oct 2026). "1" turns it on.
WILEY_ASSESS_PLACEBO: bool = (os.getenv("WILEY_ASSESS_PLACEBO", "0") or "0").strip().lower() in (
    "1", "true", "yes", "on")

#: Written to a live row's summary when its placebo half was not run, so the
#: monitor counts the row as complete without a placebo partner.
PLACEBO_SKIPPED_REASON = ("placebo comparison off for the Wiley pair (WILEY_ASSESS_PLACEBO): "
                          "no report reads it")

#: The placebo window may reach back this far to match the live pool's size.
PLACEBO_MAX_LOOKBACK_DAYS: int = 180

#: What the assessment leaves out. ``assessment_coverage`` says what it
#: reads (the topics); the summary's ``limitation`` joins the two.
ASSESSMENT_LIMITATION = (
    "Hits from the directed evidence search that are filed under other topics "
    "are not part of the assessment; they reach the report through the events instead. "
    "Articles the relevance gate "
    "rejected are left out too, including wrongly rejected ones, unless an "
    "explicit recovery accept brought them back; the gate measurement only "
    "re-judged a sample of the rejects, so most wrong rejects stay out."
)


def assessment_coverage(own_topics: list, eval_topics: list) -> str:
    """The sentence that says which article topics the assessment read: the
    topic's own source topics, then the protocols' sister topics."""
    own = [t for t in (own_topics or []) if t]
    sisters = [t for t in (eval_topics or []) if t and t not in own]
    line = f"The assessment reads approved articles filed under {', '.join(own) or 'the topic'}"
    if own:
        line += " (the topic's own source topics)"
    if sisters:
        line += (f" and under {', '.join(sisters)} (sister topics named in the "
                 "evidence protocols)")
    return line + "."


def gate_measure_for_topic(measure: Optional[dict], topic: str,
                           window: Optional[tuple] = None) -> Optional[dict]:
    """The measured false-reject rate for one topic, from
    ``gate_measure_summary.json`` (scripts/wiley_gate_measure.py), cut to
    what the assessment summary needs. None when the topic was not measured.
    ``window_matches`` says whether the measurement read the same window."""
    by_topic = (measure or {}).get("topics") or {}
    t = by_topic.get(topic)
    if not isinstance(t, dict) and topic:
        # Measurements since 19 Oct 2026 are keyed by the bundle name (the
        # overlay's display_name); older ones by the source topic.
        for alt in ((_load_deck_overlay(topic) or {}).get("display_name"),
                    source_topic_for_display_name(topic)):
            if alt and isinstance(by_topic.get(alt), dict):
                t = by_topic[alt]
                break
    if not isinstance(t, dict):
        return None
    rnd = t.get("random") or {}
    mw = (measure or {}).get("window") or {}
    sampled, judged = rnd.get("sampled"), rnd.get("judged")
    unjudged = rnd.get("unjudged")
    if unjudged is None and isinstance(sampled, int) and isinstance(judged, int):
        unjudged = max(0, sampled - judged)      # a summary written before the field existed
    out = {"window_rejects": t.get("window_rejects"),
           "random_sampled": judged,
           "random_sample_size": sampled,
           # Sampled rows that got no verdict (budget cut or judge errors).
           "random_unjudged": unjudged,
           "random_wrongly_rejected": rnd.get("wrongly_rejected"),
           "false_reject_rate": rnd.get("rate"),
           "false_reject_interval_95": rnd.get("interval_95"),
           "estimated_wrong_rejects_in_window": t.get("estimated_wrong_rejects_in_window"),
           # Part of the random sample was never judged. The rate is withheld
           # (withheld_reason says why) or, for a small loss, kept and the
           # limits say how many rows are missing.
           "random_partial": bool(rnd.get("partial")),
           "random_withheld_reason": rnd.get("withheld_reason"),
           "measured_window": mw or None, "model": (measure or {}).get("model"),
           "dry_run": bool((measure or {}).get("dry_run"))}
    if window is not None:
        out["window_matches"] = (str(mw.get("start")) == str(window[0])
                                 and str(mw.get("as_of")) == str(window[1]))
    return out


#: A full-window run fails, writing nothing, when more than this share of
#: its (article, scenario) judgments failed.
JUDGE_MAX_ERROR_RATE: float = 0.05

#: The placebo comparison is reported only when the placebo pool holds at
#: least this share of the live pool's articles.
PLACEBO_MIN_SIZE_RATIO: float = 0.5

#: Admissions that count as an explicit recovery accept.
RECOVERY_STATUSES = ("recovered", "already_approved")


#: Stage D ceilings for a full-window run (the scheduled monitor has no
#: spend cap of its own). More claimed pairs than JUDGE_MAX_PAIRS is refused
#: before any call. After Jev returns nothing, at most
#: JUDGE_MAX_FALLBACK_SHARE of the pairs (and at least JUDGE_FALLBACK_FLOOR)
#: go to the LLM; later ones count as failed, so a Jev outage fails the run
#: by the error-rate rule instead of paying for every pair.
JUDGE_MAX_PAIRS: int = int(os.getenv("WILEY_JUDGE_MAX_PAIRS", "10000") or 10000)
JUDGE_MAX_FALLBACK_SHARE: float = 0.25
JUDGE_FALLBACK_FLOOR: int = 50

#: A scenario fails the run when more than JUDGE_MAX_ERROR_RATE of its own
#: judgments failed and at least this many did (one failure out of three
#: pairs is disclosed, not fatal).
JUDGE_SCENARIO_MIN_ERRORS: int = 2


class JudgeFailures(RuntimeError):
    """Too many Stage D judgments failed for the counts to mean anything."""


class JudgeBudgetExceeded(JudgeFailures):
    """More (article, scenario) pairs were claimed than Stage D may judge."""


def scenario_judge_failures(per_scenario: dict) -> list:
    """[(scenario_idx, errors, attempted)] for scenarios over the error limit."""
    out = []
    for idx, row in sorted((per_scenario or {}).items(), key=lambda kv: str(kv[0])):
        errs, tried = int(row.get("judge_errors") or 0), int(row.get("pairs_attempted") or 0)
        if tried and errs >= JUDGE_SCENARIO_MIN_ERRORS and errs / tried > JUDGE_MAX_ERROR_RATE:
            out.append((idx, errs, tried))
    return out


class MissingEvidenceProtocol(ValueError):
    """A scenario has no protocol challenge condition and the caller asked
    for protocols to be required."""


class DeckScenarioMismatch(ValueError):
    """The deck scenario names changed between assessments. The bundle's
    narrative, locks and synthesis are keyed to those names, so the run stops."""


class EmptyAssessmentWindow(ValueError):
    """No window articles for a full-window live run. An empty live row would
    become the row the bundle reads, without its narrative, locks or verdicts,
    so nothing is written."""


class FullWindowAssessed(RuntimeError):
    """The run's newest live assessment is a full-window one (the Wiley
    bundle's). A sampled run would become the newest live row and replace its
    verdicts and its "Articles analysed" count, so it is refused."""


def resolve_window(window) -> tuple:
    """(start, as_of) dates from a tuple/list, a protocol or a payload dict."""
    from app.services.wiley_evidence_window import parse_day, window_bounds
    if isinstance(window, dict):
        return window_bounds(window)
    if isinstance(window, (tuple, list)) and len(window) == 2:
        start, as_of = parse_day(window[0]), parse_day(window[1])
        if start and as_of and start <= as_of:
            return start, as_of
    raise ValueError(f"full-window assessment needs a window (start, as_of); got {window!r}")


def placebo_window(start, as_of) -> tuple:
    """The same number of days, ending the day before the forecast."""
    from datetime import timedelta as _td
    length = (as_of - start).days + 1
    end = start - _td(days=1)
    return end - _td(days=length - 1), end


def _article_day(article: dict) -> str:
    """The article's date as the window sees it: publication first."""
    return str(article.get("publication_date") or article.get("submission_date") or "")[:10] or None


def window_article_rule() -> dict:
    """Event extraction's rule for an approved window article, from the
    modules that own it: {reject_states, min_alignment}."""
    try:
        from app.database_query_facade import EXTRACTION_REJECT_STATES as rejects
    except Exception:  # noqa: BLE001
        rejects = _FALLBACK_REJECT_STATES
    try:
        from app.services.wiley_event_extraction import _MIN_ALIGNMENT as min_al
    except Exception:  # noqa: BLE001
        min_al = _FALLBACK_MIN_ALIGNMENT
    return {"reject_states": tuple(rejects), "min_alignment": float(min_al)}


def _recovered_sql() -> str:
    """True for an article with an explicit recovery accept for the period
    and one of the admission topics (``wiley_article_recovery``)."""
    return """EXISTS (
            SELECT 1 FROM wiley_article_admissions ad
             WHERE ad.article_uri = articles.uri
               AND ad.cadence = :adm_c AND ad.period_label = :adm_p
               AND ad.wiley_topic = ANY(:adm_topics)
               AND ad.retrieval -> 'recovery' ->> 'status' = ANY(:adm_statuses))"""


def _admissions_table_exists(conn) -> bool:
    from sqlalchemy import text
    try:
        row = conn.execute(text(
            "SELECT to_regclass('public.wiley_article_admissions') IS NOT NULL")).fetchone()
    except Exception:  # noqa: BLE001
        return False
    return bool(row and row[0])


async def _fetch_full_window_articles(*, eval_topics: list, start, as_of,
                                      admissions: Optional[dict] = None) -> list[dict]:
    """Every approved article in ``eval_topics`` published in [start, as_of].

    Approved means what event extraction means by it (``window_article_rule``).
    No LIMIT and no embedding requirement: the reranker reads text, and an
    article without a vector is still an article in the window. Newest first.

    ``admissions`` ({cadence, period_label, topics}) also brings in every
    window article with an explicit recovery accept for that period, whatever
    its alignment score or article topic: the accept is a recorded decision
    and beats the score floor. Such rows come back with ``recovered`` True.
    """
    from sqlalchemy import text
    from app.database import get_database_instance
    from app.services.wiley_evidence_window import pub_date_sql, window_clause

    rule = window_article_rule()
    db = get_database_instance()
    params = {"topics": list(eval_topics), "rejects": list(rule["reject_states"]),
              "min_al": rule["min_alignment"], "win_start": start, "win_end": as_of}
    conn = db._temp_get_connection()
    try:
        recovered = "FALSE"
        if admissions and _admissions_table_exists(conn):
            recovered = _recovered_sql()
            params.update({"adm_c": admissions["cadence"], "adm_p": admissions["period_label"],
                           "adm_topics": list(admissions.get("topics") or []),
                           "adm_statuses": list(RECOVERY_STATUSES)})
        sql = text(f"""
        SELECT uri, title, summary, submission_date, publication_date,
               news_source, sentiment, future_signal, time_to_impact, topic,
               topic_alignment_score,
               (embedding IS NOT NULL) AS has_embedding,
               {recovered} AS recovered
        FROM articles
        WHERE analyzed = true
          AND (ingest_status IS NULL OR ingest_status <> ALL(:rejects))
          AND {window_clause('publication_date')}
          AND ((topic = ANY(:topics)
                AND topic_alignment_score IS NOT NULL AND topic_alignment_score > :min_al)
               OR {recovered})
        ORDER BY {pub_date_sql('publication_date')} DESC, uri
    """)
        rows = conn.execute(sql, params).mappings().all()
    finally:
        try:
            conn.close()
        except Exception:
            pass
    return [dict(r) for r in rows]


async def _placebo_pool(*, eval_topics: list, start, as_of, target: Optional[int],
                        admissions: Optional[dict] = None) -> tuple:
    """The placebo pool and how it was drawn.

    Rule: a window of the live window's length, ending the day before the
    forecast. When that window holds more articles than the live pool, it is
    cut evenly to the live size. When it holds fewer, the window is extended
    backwards (up to PLACEBO_MAX_LOOKBACK_DAYS) and the newest ``target``
    articles before the forecast are taken. Returns (pool, info) where info
    records the rule used and the window actually read.
    """
    from datetime import timedelta as _td
    p_start, p_end = placebo_window(start, as_of)
    pool = await _fetch_full_window_articles(eval_topics=eval_topics, start=p_start, as_of=p_end,
                                             admissions=admissions)
    info = {"rule": "equal_length", "base_window": {"start": p_start.isoformat(), "as_of": p_end.isoformat()},
            "base_count": len(pool), "target": target, "window": {"start": p_start.isoformat(),
                                                                  "as_of": p_end.isoformat()}}
    if target is None or len(pool) == target:
        return pool, info
    if len(pool) > target:
        info["rule"] = "equal_length_cut_evenly"
        return _even_sample(pool, int(target)), info
    far = p_end - _td(days=max(PLACEBO_MAX_LOOKBACK_DAYS, (p_end - p_start).days + 1) - 1)
    wide = await _fetch_full_window_articles(eval_topics=eval_topics, start=far, as_of=p_end,
                                             admissions=admissions)
    if len(wide) >= target:
        pool = wide[:int(target)]
        first = _article_day(pool[-1]) or far.isoformat()
        info.update({"rule": "extended_back", "window": {"start": first, "as_of": p_end.isoformat()}})
    else:
        pool = wide
        info.update({"rule": "extended_back_short", "window": {"start": far.isoformat(),
                                                               "as_of": p_end.isoformat()}})
    return pool, info


def _protocol_for(scenario: dict, protocols: Optional[dict]) -> Optional[dict]:
    if not protocols:
        return None
    names = [scenario.get("title"), (scenario.get("_deck_meta") or {}).get("deck_scenario_name")]
    for n in names:
        if n and n in protocols:
            return protocols[n]
    lowered = {str(k).strip().lower(): v for k, v in protocols.items()}
    for n in names:
        if n and n.strip().lower() in lowered:
            return lowered[n.strip().lower()]
    return None


def protocol_source_topics(protocols: Optional[dict]) -> list:
    """Sister topics the protocols propose, in order. Same rule as event
    extraction (``wiley_event_extraction._protocol_source_topics``)."""
    out: list = []
    for p in (protocols or {}).values():
        for s in ((p or {}).get("source_topics") or []):
            name = s.get("topic") if isinstance(s, dict) else s
            if isinstance(name, str) and name.strip() and name.strip() not in out:
                out.append(name.strip())
    return out


def scenarios_without_challenge_protocol(scenarios: list, protocols: Optional[dict]) -> list:
    """Names of the non-done scenarios whose protocol has no challenge
    condition with text (or that have no protocol at all)."""
    out = []
    for sc in scenarios:
        if sc.get("_status") == "done" or sc.get("origin") == "user_promoted":
            continue
        proto = _protocol_for(sc, protocols) or {}
        ok = any(isinstance(c, dict) and (c.get("intent") or "").lower() == "challenge"
                 and (c.get("text") or c.get("observable") or "").strip()
                 for c in (proto.get("conditions") or []))
        if not ok:
            out.append((sc.get("_deck_meta") or {}).get("deck_scenario_name") or sc.get("title"))
    return out


def scenarios_without_challenge_probe(scenarios: list, protocols: Optional[dict],
                                      kinds: tuple = FULL_WINDOW_PROBES) -> list:
    """Names of the non-done scenarios that get no challenge probe at all:
    no protocol challenge condition and no overlay text to fall back on.
    User-promoted scenarios land here (they have neither); counter-evidence
    for them is found only when it reads like the scenario itself."""
    out = []
    for sc, probes in zip(scenarios, scenario_probes(scenarios, protocols, kinds)):
        if sc.get("_status") == "done":
            continue
        if not any(p.get("kind") == "challenge" for p in probes):
            out.append((sc.get("_deck_meta") or {}).get("deck_scenario_name") or sc.get("title"))
    return out


def _fmt_pct(x) -> Optional[str]:
    try:
        return f"{100 * float(x):.1f}%"
    except (TypeError, ValueError):
        return None


#: Stage D judges each article from its title and stored summary (cut to
#: 1,500 characters), which the ingest model wrote; never the source text.
JUDGE_READ_LIMIT = ("Each article was judged from its title and stored summary, not its source "
                    "text; these counts describe what was read and are not source-verified.")


def scenario_judge_error_line(row: dict) -> Optional[str]:
    """"N of M judgments for this scenario failed" for one per-scenario row."""
    if not isinstance(row, dict):
        return None
    errs, tried = int(row.get("judge_errors") or 0), int(row.get("pairs_attempted") or 0)
    if errs <= 0:
        return None
    return f"{errs:,} of {tried:,} judgments for this scenario failed and are not counted."


def _scenario_judge_error_limits(s: dict) -> list:
    """One line per scenario that lost judgments, so a failed judging does
    not read as no evidence for that scenario."""
    per = s.get("per_scenario_judging")
    out = []
    for row in (per or {}).values() if isinstance(per, dict) else []:
        if not isinstance(row, dict) or not row.get("scenario"):
            continue
        errs, tried = int(row.get("judge_errors") or 0), int(row.get("pairs_attempted") or 0)
        if errs > 0:
            out.append(f"{row['scenario']}: {errs:,} of {tried:,} article judgments failed "
                       "and are not counted.")
    return out


def assessment_limits(summary: dict) -> list:
    """The limits of a full-window assessment, as plain sentences.

    Built from the summary's own fields, so any reader (the publication
    snapshot, the controller's evidence pack) can disclose them without
    knowing the field names: what the assessment does not read, scenarios
    whose challenge probe is weak or missing, failed and fallback
    judgments, and the measured false-reject rate of the relevance gate.
    """
    s = summary if isinstance(summary, dict) else {}
    out: list = []
    if s.get("limitation"):
        out.append(str(s["limitation"]))
    missing = [str(n) for n in (s.get("challenge_probe_missing") or []) if n]
    # A scenario with no overlay text either is reported once, as missing.
    overlay = [str(n) for n in (s.get("challenge_from_overlay") or []) if n and str(n) not in missing]
    if overlay:
        out.append(f"Evidence against {', '.join(overlay)} was searched with the overlay's minority "
                   "view, not an evidence protocol condition, which ranks challenging articles poorly.")
    if missing:
        out.append(f"{', '.join(missing)} had no search for challenging evidence; articles against "
                   "it were judged only when they read like the scenario itself.")
    # What the judge read, which no count shows (Stage D sends the title and
    # the stored summary, never the source text). Only when judging ran.
    if s.get("full_window") or s.get("pairs_attempted"):
        out.append(JUDGE_READ_LIMIT)
    errs, tried = int(s.get("judge_errors") or 0), int(s.get("pairs_attempted") or 0)
    if errs:
        out.append(f"{errs:,} of {tried:,} article judgments failed and are not counted.")
    out.extend(_scenario_judge_error_limits(s))
    retried = int(s.get("judge_retried") or 0)
    if retried:
        out.append(f"{retried:,} article judgments failed once and were retried; "
                   f"{int(s.get('judge_recovered_on_retry') or 0):,} succeeded on the retry.")
    falls = int(s.get("judge_fallbacks") or 0)
    if falls:
        out.append(f"{falls:,} judgments fell back from Jev to {s.get('judge_fallbacks_to') or 'the LLM judge'}.")
    sc = s.get("scoring")
    if isinstance(sc, dict) and sc.get("method") == "embedding_prefilter":
        line = (f"Every article in the window was scored, but not against every search: the "
                f"cross-encoder read {int(sc.get('pairs_scored') or 0):,} of "
                f"{int(sc.get('pairs_possible') or 0):,} article-search pairs. An embedding "
                f"prefilter picked them: each article against its {sc.get('scenarios_per_article')} "
                f"closest scenarios (their own text and {sc.get('conditions_per_scenario')} closest "
                f"conditions each), and each search against its {sc.get('articles_per_probe')} "
                "closest articles")
        every = int(sc.get("articles_scored_on_every_probe") or 0)
        if every:
            line += f"; {every:,} articles without an embedding were scored against every search"
        out.append(line + ".")
    if s.get("full_window") and not (isinstance(sc, dict) and sc.get("pair_order")):
        # Runs before 19 Oct 2026 sent (article, search) pairs, which scored
        # about three times higher; their scores and claims are not
        # comparable with later runs.
        out.append("This run was scored document-first (before 19 Oct 2026); its scores and "
                   "which articles the score floor claimed are not comparable with later runs.")
    out.extend(_topic_scope_limits(s))
    out.extend(_unjudged_limits(s))
    gm = s.get("gate_measure")
    if isinstance(gm, dict):
        rate, ci = _fmt_pct(gm.get("false_reject_rate")), gm.get("false_reject_interval_95") or []
        if rate is not None:
            # One model's reading against the gate's, not a verified count.
            judge = gm.get("model") or "A model"
            line = (f"{judge} re-read a random sample of {gm.get('random_sampled')} articles the "
                    f"relevance gate rejected and judged {gm.get('random_wrongly_rejected')} of them "
                    f"relevant ({rate}")
            if isinstance(ci, (list, tuple)) and len(ci) == 2 and None not in ci:
                line += f", 95% interval {_fmt_pct(ci[0])} to {_fmt_pct(ci[1])}"
            line += "). That is one model disagreeing with the gate, not a checked count"
            est = gm.get("estimated_wrong_rejects_in_window")
            if isinstance(est, dict) and est.get("articles") is not None:
                n = lambda v: f"{v:,}" if isinstance(v, int) else str(v)  # noqa: E731
                line += (f". At that rate the model would judge about {n(est['articles'])} of the "
                         f"window's rejects relevant ({n(est.get('low'))} to {n(est.get('high'))})")
                rec = gm.get("articles_recovered")
                if rec is not None:
                    line += f"; {int(rec):,} recovered articles are back in the assessment"
            out.append(line + ".")
            missing = gm.get("random_unjudged")
            if gm.get("random_partial") and isinstance(missing, int) and missing > 0:
                # The rate above is on the judged rows only.
                size = gm.get("random_sample_size")
                size_txt = f"the {int(size):,} sampled" if isinstance(size, int) else "the sampled"
                out.append(f"{missing:,} of {size_txt} articles were never judged (judge errors), "
                           f"so that rate is measured on the {gm.get('random_sampled')} that were, "
                           "not on the whole random sample.")
        elif gm.get("random_partial"):
            missing, size = gm.get("random_unjudged"), gm.get("random_sample_size")
            if gm.get("random_withheld_reason") == "judge_errors" and isinstance(missing, int):
                # An older summary may lack the sample size.
                size_txt = f"the {size:,}" if isinstance(size, int) else "the"
                out.append("The relevance gate's false-reject rate was not measured: "
                           f"{missing:,} of {size_txt} sampled articles were never judged "
                           "(judge errors), too many for the rest to stand as a random draw.")
            else:
                out.append("The relevance gate's false-reject rate was not measured: the judging budget "
                           "ran out before the random sample was complete.")
        if gm.get("window_matches") is False:
            out.append("The gate measurement read a different window from this assessment.")
        if gm.get("dry_run"):
            out.append("The gate measurement was a dry run; its figures are not real judgments.")
    return out


def _scenario_name(sc: dict) -> str:
    return (sc.get("_deck_meta") or {}).get("deck_scenario_name") or sc.get("title") or ""


def _unjudged_limits(s: dict) -> list:
    """The articles that were scored but no scenario search claimed, so no
    judge read them, in total and per scenario. A scenario's figure counts
    only the articles it could claim (its topic scope)."""
    if not s.get("full_window"):
        return []
    unclaimed, scored = s.get("articles_not_claimed"), s.get("articles_scored")
    if not isinstance(unclaimed, int) or not isinstance(scored, int) or scored <= 0:
        return []
    per = s.get("per_scenario_judging")
    parts = []
    for row in (per or {}).values() if isinstance(per, dict) else []:
        n = row.get("articles_not_claimed") if isinstance(row, dict) else None
        if isinstance(n, int) and n > 0 and row.get("scenario"):
            parts.append(f"{row['scenario']} {n:,}")
    if unclaimed <= 0 and not parts:
        return []
    floor = s.get("min_score")
    floor_txt = f"under {floor}" if floor is not None else "under the floor"
    top_k = s.get("condition_top_k")
    top_txt = f"outside each condition's top {top_k}" if top_k else "outside each condition's top ranks"
    sk = s.get("scenario_top_k")
    if sk:
        top_txt += f" and each scenario's top {sk}"
    line = (f"{unclaimed:,} of {scored:,} articles were scored but no scenario search claimed them "
            f"(score {floor_txt} on every search and {top_txt}), so they were not judged")
    if parts:
        line += (". Articles a scenario could claim but did not, so were not judged for it: "
                 + "; ".join(parts))
    return [line + "."]


def _topic_scope_limits(s: dict) -> list:
    """Which articles are the topic's own and which come from sister topics,
    and that a sister-topic article is searched only for the scenarios
    whose protocol named its topic."""
    if not s.get("full_window"):
        return []
    own, sister = s.get("articles_analysed_own_topics"), s.get("articles_analysed_sister_topics")
    if not isinstance(own, int) or not isinstance(sister, int) or sister <= 0:
        return []
    by_topic = s.get("articles_by_topic") if isinstance(s.get("articles_by_topic"), dict) else {}
    own_set = set(s.get("own_topics") or [])
    sisters = [f"{t} {int(n):,}" for t, n in by_topic.items() if t not in own_set and int(n or 0) > 0]
    line = (f"Of the {int(s.get('articles_analysed') or own + sister):,} articles analysed, {own:,} are "
            f"filed under the topic's own source topics and {sister:,} under sister topics")
    if sisters:
        line += f" ({', '.join(sisters)})"
    line += ("; a sister-topic article is searched only for the scenarios whose evidence "
             "protocol named its topic")
    scope = s.get("scenario_topic_scope")
    if isinstance(scope, dict) and scope:
        line += ": " + "; ".join(f"{name} reads {', '.join(ts)}" for name, ts in scope.items() if ts)
    return [line + "."]


def scenario_topic_scope(scenarios: list, protocols: Optional[dict], own_topics: list,
                         eval_topics: list) -> Optional[list]:
    """Per scenario, the article topics its probes may claim: the topic's own
    source topics plus the sister topics its own protocol names. None when
    the pool holds no sister topics (every scenario may claim every article).
    A done scenario gets an empty set."""
    own = [t for t in (own_topics or []) if t]
    if set(t for t in (eval_topics or []) if t) <= set(own):
        return None
    out: list = []
    for sc in scenarios:
        if sc.get("_status") == "done":
            out.append(set())
            continue
        proto = _protocol_for(sc, protocols) or {}
        out.append(set(own) | set(protocol_source_topics({"_": proto})))
    return out


def allowed_scenarios(pool: list, scopes: Optional[list], own_topics: list,
                      eval_topics: list) -> list:
    """Per article, the scenario indices whose probes may claim it, or None
    for any. An article filed under the topic's own source topics, one with a
    recovery accept, or one from a topic outside the pool's list is open to
    every scenario; a sister-topic article only to the scenarios in whose
    scope its topic is."""
    if not scopes:
        return [None] * len(pool)
    own = set(t for t in (own_topics or []) if t)
    ev = set(t for t in (eval_topics or []) if t)
    out: list = []
    for a in pool:
        t = a.get("topic")
        # A recovered article filed under a sister topic keeps that topic's
        # scope; one from outside the pool's topics is open to every scenario.
        if t in own or t not in ev:
            out.append(None)
        else:
            out.append({i for i, s in enumerate(scopes) if t in s})
    return out


def _overlay_challenge_text(scenario: dict) -> str:
    """Without a protocol: the overlay's minority view and adverse fork."""
    meta = scenario.get("_deck_meta") or {}
    parts = [meta.get("minority_view") or ""]
    fork = meta.get("decision_fork")
    if isinstance(fork, str):
        try:
            import ast
            fork = ast.literal_eval(fork)
        except Exception:
            fork = {}
    if isinstance(fork, dict):
        parts.append(fork.get("adverse") or "")
    return " ".join(p.strip() for p in parts if p and p.strip())


def scenario_probes(scenarios: list, protocols: Optional[dict] = None,
                    kinds: tuple = FULL_WINDOW_PROBES) -> list[list[dict]]:
    """Per scenario, the probes the reranker scores it with:
    [{kind, text, condition_id}].

    A scenario's own text finds articles that read like it. Evidence against
    it often shares few words with it ("NASA administrator downplays
    proposed cuts" against "Political Centralization of Research Funding"),
    so each protocol condition is its own probe, as the plain sentence the
    protocol states, with no prefix and no joining: one query per condition
    keeps the cross-encoder's match on that condition sharp, and no
    condition is cut off. Without a protocol the challenge probe comes from
    the overlay (minority view, adverse fork), which is weak: on the real
    Federal R&D window it ranked the NASA article last. Done scenarios get
    no probes.
    """
    out: list[list[dict]] = []
    for sc in scenarios:
        if sc.get("_status") == "done":
            out.append([])
            continue
        probes: list[dict] = []
        if "scenario" in kinds:
            probes.append({"kind": "scenario", "text": _scenario_probe(sc), "condition_id": None})
        proto = _protocol_for(sc, protocols)
        conds = [c for c in ((proto or {}).get("conditions") or []) if isinstance(c, dict)]
        have = {"support": False, "challenge": False}
        for i, c in enumerate(conds):
            intent = (c.get("intent") or "").lower()
            text_ = (c.get("text") or c.get("observable") or "").strip()
            if intent in have and intent in kinds and text_:
                probes.append({"kind": intent, "text": text_, "condition_id": c.get("id") or f"cond{i}"})
                have[intent] = True
        if "challenge" in kinds and not have["challenge"]:
            ch = _overlay_challenge_text(sc)
            if ch:
                probes.append({"kind": "challenge", "text": ch, "condition_id": "overlay"})
        out.append(probes)
    return out


def condition_top_k(pool_size: int) -> int:
    """How many top-ranked articles each condition probe claims: a fixed
    CONDITION_TOP_K, whatever the window's size."""
    return CONDITION_TOP_K


def full_window_buckets(scenarios: list, pool: list, probes: list, matrix: list,
                        min_score: float = FULL_WINDOW_MIN_SCORE,
                        top_k: Optional[int] = None, allowed: Optional[list] = None,
                        scenario_top_k: Optional[int] = None) -> tuple:
    """Turn the article x probe score matrix into per-scenario buckets.

    Every probe claims an article scoring at least ``min_score``. A
    condition probe also claims its ``top_k`` best-ranked articles (default
    ``condition_top_k(len(pool))``) whatever their score, and a
    scenario-text probe its ``scenario_top_k`` best (default ``default_scenario_top_k()``;
    none when only ``top_k`` is given) among the articles whose closest
    scenario text is its own, so a scenario without protocol conditions
    still gets candidates when no score reaches the floor.
    A None cell is a pair the prefilter did not send to the cross-encoder:
    it claims nothing and takes no rank.
    ``allowed`` (one entry per article: a set of scenario indices, or None
    for any) keeps a sister-topic article to the scenarios whose protocol
    named its topic (``allowed_scenarios``); a cell outside it is treated
    as unscored.
    Not exclusive: an article goes to every scenario one of whose probes
    claims it, so an article bearing on two scenarios is judged against both.
    An article no scenario claims goes to the residual (ambiguous) list for
    the surprise clusters. Returns (buckets, ambiguous, by_probe_kind).
    """
    flat = [(s_idx, p) for s_idx, ps in enumerate(probes) for p in ps]
    k = condition_top_k(len(pool)) if top_k is None else int(top_k)
    # A caller that sets only top_k (the older call) gets no scenario rank
    # claims; assess_run passes scenario_top_k.
    if scenario_top_k is not None:
        k_s = int(scenario_top_k)
    else:
        k_s = default_scenario_top_k() if top_k is None else 0
    allowed = list(allowed) if allowed else [None] * len(pool)

    def _ok(a_i: int, s_idx: int) -> bool:
        al = allowed[a_i]
        return al is None or s_idx in al

    # Each article's closest scenario text. A scenario-text probe ranks only
    # the articles whose closest scenario text is its own, so a scenario
    # with nothing in the window does not take another scenario's articles.
    s_cols = [c for c, (_s, p) in enumerate(flat) if p["kind"] == "scenario"]
    nearest: list = []
    for i in range(len(pool)):
        cand = [(matrix[i][c], -c) for c in s_cols
                if matrix[i][c] is not None and _ok(i, flat[c][0])]
        nearest.append(-max(cand)[1] if cand else None)
    # The top-ranked articles of each probe column.
    top_rank: dict[int, set] = {}
    for col, (s_col, p) in enumerate(flat):
        n_top = k_s if p["kind"] == "scenario" else k
        if n_top <= 0:
            continue
        scored = [i for i in range(len(pool)) if matrix[i][col] is not None and _ok(i, s_col)
                  and (p["kind"] != "scenario" or nearest[i] == col)]
        order = sorted(scored, key=lambda i: (-matrix[i][col], i))
        top_rank[col] = set(order[:n_top])
    buckets: dict[int, list] = {i: [] for i in range(len(scenarios))}
    ambiguous: list = []
    by_kind: dict[str, int] = {}
    for a_i, (art, row) in enumerate(zip(pool, matrix)):
        best: dict[int, tuple] = {}       # s_idx -> (score, probe) over all probes
        claim: dict[int, tuple] = {}      # s_idx -> (score, probe, how) over claiming probes
        for col, ((s_idx, p), score) in enumerate(zip(flat, row)):
            if score is None or not _ok(a_i, s_idx):
                continue
            if s_idx not in best or score > best[s_idx][0]:
                best[s_idx] = (score, p)
            how = "score" if score >= min_score else (
                "rank" if col in top_rank and a_i in top_rank[col] else None)
            if how and (s_idx not in claim or (how, score) > (claim[s_idx][2], claim[s_idx][0])):
                # Prefer a claim by score over one by rank, then the higher score.
                claim[s_idx] = (score, p, how)
        per_scenario = [best.get(i, (0.0, None))[0] for i in range(len(scenarios))]
        for s_idx, (score, p, how) in claim.items():
            others = [(v[0], j) for j, v in best.items() if j != s_idx]
            alt_score, alt_idx = max(others) if others else (0.0, None)
            buckets[s_idx].append((art, {
                "scenario_idx": s_idx, "score": score, "margin": score - alt_score,
                "best_alt_scenario_idx": alt_idx, "probe": p["kind"],
                "condition_id": p.get("condition_id"), "selected_by": how,
                "all_scores": per_scenario,
            }))
            by_kind[p["kind"]] = by_kind.get(p["kind"], 0) + 1
        if not claim:
            top = max(best.items(), key=lambda kv: kv[1][0]) if best else (None, (0.0, None))
            ambiguous.append((art, {"scenario_idx": None, "score": top[1][0], "margin": None,
                                    "best_alt_scenario_idx": top[0], "all_scores": per_scenario}))
    return buckets, ambiguous, by_kind


class PrefilterUnavailable(RuntimeError):
    """The window is too big to cross-encode every pair and the embedding
    prefilter could not run. Nothing is scored rather than a silent cut."""


def prefilter_pairs(sim: list, flat: list,
                    scenarios_per_article: int = PREFILTER_SCENARIOS_PER_ARTICLE,
                    conditions_per_scenario: int = PREFILTER_CONDITIONS_PER_SCENARIO,
                    articles_per_probe: int = PREFILTER_ARTICLES_PER_PROBE,
                    allowed: Optional[list] = None) -> list:
    """Which probe columns the cross-encoder reads for each article.

    ``sim`` has one row per article: an embedding similarity per probe
    column, or None for an article with no embedding (it gets every column).
    ``flat`` is [(scenario_idx, probe)] per column. For each article the
    scenarios are ranked by its closest probe of each; for the top
    ``scenarios_per_article`` it gets the scenario's own text and its
    ``conditions_per_scenario`` closest conditions. Each column also gets
    its ``articles_per_probe`` closest articles. ``allowed`` (per article, a
    set of scenario indices or None for any) keeps a sister-topic article to
    its scenarios' columns. Returns a set of columns per article; no article
    with a scenario open to it is left with none.
    """
    n = len(flat)
    by_scenario: dict = {}
    for col, (s_idx, _p) in enumerate(flat):
        by_scenario.setdefault(s_idx, []).append(col)
    allowed = list(allowed) if allowed else [None] * len(sim)

    def _ok(i: int, s_idx: int) -> bool:
        al = allowed[i]
        return al is None or s_idx in al

    only: list = []
    for i, row in enumerate(sim):
        if row is None:
            only.append({c for c, (s, _p) in enumerate(flat) if _ok(i, s)})
            continue
        best = {s: max(row[c] for c in cols) for s, cols in by_scenario.items() if _ok(i, s)}
        picked = sorted(best, key=lambda s: (-best[s], s))[:max(1, scenarios_per_article)]
        cols: set = set()
        for s in picked:
            own = [c for c in by_scenario[s] if flat[c][1].get("kind") == "scenario"]
            conds = sorted((c for c in by_scenario[s] if flat[c][1].get("kind") != "scenario"),
                           key=lambda c: (-row[c], c))
            cols.update(own)
            cols.update(conds[:conditions_per_scenario])
            if not own and not conds[:conditions_per_scenario]:
                cols.update(by_scenario[s])
        only.append(cols)
    have = [i for i, row in enumerate(sim) if row is not None]
    for col in range(n):
        s_col = flat[col][0]
        cands = [i for i in have if _ok(i, s_col)]
        for i in sorted(cands, key=lambda i: (-sim[i][col], i))[:articles_per_probe]:
            only[i].add(col)
    return only


#: Cosine similarity of each window article to each probe vector (idx from 1).
PROBE_SIMILARITY_SQL = """
    SELECT a.uri, p.idx, 1 - (a.embedding <=> CAST(p.v AS vector)) AS sim
      FROM articles a
      CROSS JOIN unnest(CAST(:vecs AS text[])) WITH ORDINALITY AS p(v, idx)
     WHERE a.uri = ANY(:uris) AND a.embedding IS NOT NULL
"""


async def _probe_similarity(pool: list, queries: list) -> list:
    """Cosine similarity of each pool article to each probe text, from the
    article's stored embedding; None for an article without one. The probes
    are embedded the way the directed search embeds a query. Raises
    PrefilterUnavailable when the encoder or the database read fails."""
    from sqlalchemy import text
    from app.database import get_database_instance
    try:
        from app.vector_store_pgvector import embed_query
        vecs = await asyncio.to_thread(lambda: [embed_query(q) for q in queries])
    except Exception as exc:  # noqa: BLE001
        raise PrefilterUnavailable(f"probe embedding failed: {exc}") from exc
    vec_txt = ["[" + ",".join(str(float(x)) for x in v) + "]" for v in vecs]
    uris = [a.get("uri") for a in pool]
    db = get_database_instance()

    def _read():
        conn = db._temp_get_connection()
        try:
            return conn.execute(text(PROBE_SIMILARITY_SQL),
                                {"vecs": vec_txt, "uris": uris}).fetchall()
        finally:
            try:
                conn.close()
            except Exception:
                pass
    try:
        rows = await asyncio.to_thread(_read)
    except Exception as exc:  # noqa: BLE001
        raise PrefilterUnavailable(f"article embeddings unreadable: {exc}") from exc
    pos = {u: i for i, u in enumerate(uris)}
    sim: list = [None] * len(pool)
    for uri, idx, value in rows:
        i = pos.get(uri)
        if i is None:
            continue
        if sim[i] is None:
            sim[i] = [0.0] * len(queries)
        sim[i][int(idx) - 1] = float(value)
    return sim


async def _full_window_stages_abc(*, topic, mode, window, eval_topics, scenarios,
                                  protocols, pool_size_target, progress_callback,
                                  admissions: Optional[dict] = None,
                                  own_topics: Optional[list] = None,
                                  scenario_scopes: Optional[list] = None):
    """Stages A-C in full-window mode. Returns (pool, buckets, ambiguous, stats).

    ``scenario_scopes`` (``scenario_topic_scope``) keeps each sister-topic
    article to the scenarios whose protocol named its topic, in the
    prefilter, the scoring and the claims."""
    from app.retrieval.reranker import RERANK_MAX_TEXT_LEN, SCORE_MATRIX_PAIR_ORDER, score_matrix

    start, as_of = resolve_window(window)
    stats: dict = {"live_window": {"start": start.isoformat(), "as_of": as_of.isoformat()},
                   "eval_topics": list(eval_topics), "pool_size_target": pool_size_target,
                   "window_rule": dict(window_article_rule(), recovered_admissions=admissions)}
    if mode == "placebo":
        pool, info = await _placebo_pool(eval_topics=eval_topics, start=start, as_of=as_of,
                                         target=pool_size_target, admissions=admissions)
        stats["placebo"] = info
        stats["window"] = info["window"]
        stats["articles_in_window"] = info["base_count"]
    else:
        # The live pool is never cut.
        pool = await _fetch_full_window_articles(eval_topics=eval_topics, start=start, as_of=as_of,
                                                 admissions=admissions)
        stats["window"] = {"start": start.isoformat(), "as_of": as_of.isoformat()}
        stats["articles_in_window"] = len(pool)
    w_start, w_end = resolve_window((stats["window"]["start"], stats["window"]["as_of"]))
    stats["window_days"] = (w_end - w_start).days
    stats["articles_without_embedding"] = sum(1 for a in pool if not a.get("has_embedding"))
    stats["articles_scored"] = len(pool)
    # Recovered articles, and how many of them only the accept let in.
    min_al = stats["window_rule"]["min_alignment"]
    rec = [a for a in pool if a.get("recovered")]
    stats["articles_recovered"] = len(rec)
    for a in rec:
        if (a.get("topic") not in eval_topics or a.get("topic_alignment_score") is None
                or float(a["topic_alignment_score"]) <= min_al):
            a["recovered_below_rule"] = True
    stats["articles_recovered_below_rule"] = sum(1 for a in rec if a.get("recovered_below_rule"))
    # The topic's own articles against the sister topics' (finding: the
    # headline count pooled both without saying so).
    own_set = set(t for t in (own_topics or []) if t)
    ev_set = set(t for t in (eval_topics or []) if t)
    by_topic: dict = {}
    for a in pool:
        key = a.get("topic") or "(no topic)"
        by_topic[key] = by_topic.get(key, 0) + 1
    stats["articles_by_topic"] = by_topic
    stats["articles_analysed_own_topics"] = sum(1 for a in pool if a.get("topic") in own_set)
    stats["articles_analysed_sister_topics"] = sum(
        1 for a in pool if a.get("topic") in ev_set and a.get("topic") not in own_set)
    if scenario_scopes:
        stats["scenario_topic_scope"] = {
            _scenario_name(sc): sorted(t for t in scope if t not in own_set)
            for sc, scope in zip(scenarios, scenario_scopes)
            if sc.get("_status") != "done" and any(t not in own_set for t in scope)}
    _emit(progress_callback, 18,
          f"Stage A: {len(pool)} approved articles published {w_start} to {w_end}")
    if not pool:
        stats.update({"pairs_scored": 0, "probe_kinds": {}, "assigned_by_probe": {}, "probes": []})
        return [], {i: [] for i in range(len(scenarios))}, [], stats

    probes = scenario_probes(scenarios, protocols)
    flat = [(s_idx, p) for s_idx, ps in enumerate(probes) for p in ps]
    queries = [p["text"] for _, p in flat]
    kinds: dict[str, int] = {}
    for _, p in flat:
        kinds[p["kind"]] = kinds.get(p["kind"], 0) + 1
    allowed = allowed_scenarios(pool, scenario_scopes, own_topics or [], eval_topics)
    scoped = any(al is not None for al in allowed)

    def _progress(done, total):
        _emit(progress_callback, 18 + int(14 * done / max(total, 1)),
              f"Stage B: scored {done:,} of {total:,} article-probe pairs")

    possible = len(pool) * len(queries)
    # The pair order is recorded: runs scored document-first (before 19 Oct
    # 2026) have scores about three times higher and are not comparable.
    scoring = {"method": "all_pairs", "pairs_possible": possible,
               "pair_order": SCORE_MATRIX_PAIR_ORDER}
    only = None
    if possible > FULL_SCORE_MAX_PAIRS:
        # Bounded, not sampled: every article is scored, on the probes its
        # embedding puts closest (prefilter_pairs). The counts are recorded
        # and the limits say so.
        _emit(progress_callback, 19, f"Stage B: {possible:,} pairs; embedding prefilter")
        sim = await _probe_similarity(pool, queries)
        only = prefilter_pairs(sim, flat, PREFILTER_SCENARIOS_PER_ARTICLE,
                               PREFILTER_CONDITIONS_PER_SCENARIO, PREFILTER_ARTICLES_PER_PROBE,
                               allowed=allowed)
        scoring.update({
            "method": "embedding_prefilter",
            "scenarios_per_article": PREFILTER_SCENARIOS_PER_ARTICLE,
            "conditions_per_scenario": PREFILTER_CONDITIONS_PER_SCENARIO,
            "articles_per_probe": PREFILTER_ARTICLES_PER_PROBE,
            "articles_scored_on_every_probe": sum(1 for r in sim if r is None),
        })
    elif scoped:
        # Every pair inside each scenario's topic scope; a sister-topic
        # article is not scored for a scenario whose protocol never asked
        # for its topic.
        only = [{c for c, (s, _p) in enumerate(flat) if al is None or s in al} for al in allowed]
    if scoped:
        scoring["pairs_outside_scenario_scope"] = possible - sum(len(o) for o in only)
    # Raises RerankerUnavailable rather than returning nothing scored.
    if only is None:
        matrix = await score_matrix([_article_text(a) for a in pool], queries, progress=_progress)
    else:
        matrix = await score_matrix([_article_text(a) for a in pool], queries, progress=_progress,
                                    only=[sorted(o) for o in only])
    scoring["pairs_scored"] = possible if only is None else sum(len(o) for o in only)
    k = condition_top_k(len(pool))
    k_scen = default_scenario_top_k()
    buckets, ambiguous, by_kind = full_window_buckets(scenarios, pool, probes, matrix, top_k=k,
                                                      allowed=allowed,
                                                      scenario_top_k=k_scen)
    stats.update({
        "scoring": scoring,
        "pairs_scored": scoring["pairs_scored"],
        "probe_kinds": kinds,
        "assigned_by_probe": by_kind,
        "condition_top_k": k,
        "scenario_top_k": k_scen,
        "min_score": FULL_WINDOW_MIN_SCORE,
        # Articles no scenario search claimed: scored, never judged.
        "articles_not_claimed": len(ambiguous),
        "claimed_by_scenario": {str(s): len(b) for s, b in buckets.items()},
        # Articles each scenario may claim: a sister-topic article outside
        # its scope is not counted as unclaimed for it.
        "in_scope_by_scenario": {str(s): sum(1 for al in allowed if al is None or s in al)
                                 for s in buckets},
        "selected_by": {how: sum(1 for b in buckets.values() for _, s in b if s.get("selected_by") == how)
                        for how in ("score", "rank")},
        # Every probe that ran, so a reader can see which conditions were
        # searched for and whether any text was cut.
        "probes": [{"scenario": (scenarios[s].get("_deck_meta") or {}).get("deck_scenario_name")
                    or scenarios[s].get("title"), "kind": p["kind"], "condition_id": p["condition_id"],
                    "chars": len(p["text"]), "cut": len(p["text"]) > RERANK_MAX_TEXT_LEN}
                   for s, p in flat],
        "protocols_used": sorted({
            sc.get("title") for sc in scenarios if _protocol_for(sc, protocols)}),
    })
    _emit(progress_callback, 32,
          f"Stage C: {sum(len(b) for b in buckets.values())} article-scenario pairs to judge, "
          f"{len(ambiguous)} articles no scenario claimed")
    return pool, buckets, ambiguous, stats


def per_scenario_judging_summary(scenarios: list, classified: list, by_scenario: dict,
                                 claimed_by_scenario: Optional[dict] = None,
                                 articles_scored: Optional[int] = None,
                                 in_scope_by_scenario: Optional[dict] = None) -> dict:
    """{scenario_idx (str): counts} for each scenario that was judged.

    pairs_attempted and judge_errors come from Stage D; pairs_judged is the
    number of articles judged against the scenario; supports_below_rule is
    how many of its confident supporting judgments are on recovered articles
    that only their accept let in (kept out of the placebo comparison).
    With ``claimed_by_scenario`` (Stage C bucket sizes) and
    ``articles_scored``, ``articles_not_claimed`` says how many scored
    articles the scenario's searches never claimed, so were not judged for it.
    ``in_scope_by_scenario`` narrows "scored" to the articles the scenario
    could claim (its own topics plus the sister topics its protocol names).
    """
    out: dict = {}
    for s_idx, scen in enumerate(scenarios):
        if scen.get("_status") == "done":
            continue
        mine = [c for c in classified if c.get("scenario_idx") == s_idx]
        att = by_scenario.get(s_idx) or {}
        row = {
            "scenario": _scenario_name(scen),
            "pairs_attempted": int(att.get("pairs_attempted", len(mine))),
            "judge_errors": int(att.get("judge_errors", 0)),
            # Failed once and retried (counted once in pairs_attempted).
            "judge_retried": int(att.get("retried", 0)),
            "pairs_judged": len(mine),
            "supports_below_rule": sum(
                1 for c in mine if c.get("_below_rule") and c.get("verdict") == "supports_trajectory"
                and (c.get("confidence") or 0.0) >= MIN_CONF_FOR_VERDICT_PROMOTION),
        }
        if isinstance(claimed_by_scenario, dict) and isinstance(articles_scored, int):
            claimed = claimed_by_scenario.get(str(s_idx), claimed_by_scenario.get(s_idx))
            if isinstance(claimed, int):
                scope = (in_scope_by_scenario or {}).get(str(s_idx))
                base = scope if isinstance(scope, int) else articles_scored
                row["articles_claimed"] = claimed
                row["articles_not_claimed"] = max(0, base - claimed)
                if isinstance(scope, int) and scope != articles_scored:
                    row["articles_in_scope"] = scope
        out[str(s_idx)] = row
    return out


def _full_window_summary(stats: dict, classified: list) -> dict:
    """Summary fields that say exactly what was read and judged."""
    return {
        "full_window": True,
        "window": stats["window"],
        "live_window": stats.get("live_window"),
        "articles_in_window": stats["articles_in_window"],
        "articles_scored": stats["articles_scored"],
        # The deck's "Articles analysed" reads baseline_correction.live_pool,
        # evidence_pool or evidence_count; all three are this number, the
        # articles the reranker actually read.
        "articles_analysed": stats["articles_scored"],
        # The same without recovered articles only their accept let in: the
        # rule extraction uses, so comparable with approved_in_window.
        "articles_analysed_by_rule": stats["articles_scored"] - stats.get("articles_recovered_below_rule", 0),
        "articles_without_embedding": stats.get("articles_without_embedding", 0),
        # Of the articles analysed: those with an explicit recovery accept,
        # and those only the accept brought in (below the alignment floor or
        # filed under another topic).
        "articles_recovered": stats.get("articles_recovered", 0),
        "articles_recovered_below_rule": stats.get("articles_recovered_below_rule", 0),
        # The split behind articles_analysed: the topic's own articles, the
        # sister topics' (named in the protocols), and the count per topic.
        "articles_analysed_own_topics": stats.get("articles_analysed_own_topics"),
        "articles_analysed_sister_topics": stats.get("articles_analysed_sister_topics"),
        "articles_by_topic": stats.get("articles_by_topic"),
        "own_topics": stats.get("own_topics", []),
        # {scenario: [sister topics its protocol named]}; a sister-topic
        # article is claimed only by those scenarios.
        "scenario_topic_scope": stats.get("scenario_topic_scope"),
        # Failed judgments are not in classified, so not counted here.
        "articles_judged": len({c.get("article_uri") for c in classified}),
        # Scored but claimed by no scenario search, so never judged.
        "articles_not_claimed": stats.get("articles_not_claimed"),
        "min_score": stats.get("min_score"),
        "claimed_by_scenario": stats.get("claimed_by_scenario"),
        "pairs_scored": stats.get("pairs_scored", 0),
        # How the cross-encoder's pairs were chosen: all, or the embedding
        # prefilter, with its settings and the possible pair count.
        "scoring": stats.get("scoring"),
        "pairs_judged": len(classified),
        "probe_kinds": stats.get("probe_kinds", {}),
        "probes": stats.get("probes", []),
        "assigned_by_probe": stats.get("assigned_by_probe", {}),
        "selected_by": stats.get("selected_by", {}),
        "condition_top_k": stats.get("condition_top_k"),
        "scenario_top_k": stats.get("scenario_top_k"),
        "protocols_used": stats.get("protocols_used", []),
        # Scenarios whose challenge probe came from the overlay, not a protocol.
        "challenge_from_overlay": stats.get("challenge_from_overlay", []),
        # Scenarios with no challenge probe at all (user-promoted ones).
        "challenge_probe_missing": stats.get("challenge_probe_missing", []),
        "eval_topics": stats.get("eval_topics", []),
        "window_rule": stats.get("window_rule"),
        "placebo": stats.get("placebo"),
        "limitation": (assessment_coverage(stats.get("own_topics") or [], stats.get("eval_topics") or [])
                       + " " + ASSESSMENT_LIMITATION),
    }


# ── Saving, carry-over and the sampled-run guard ──────────────────────────

def _scenario_verdict_payload(assessment_id: str, r: dict) -> dict:
    """One forecast_scenario_verdicts row; the same mapping as
    ``facade.save_forecast_scenario_verdicts``."""
    top_articles = r.get("top_articles") or {}
    if r.get("deck_info"):
        top_articles = {**top_articles, "deck_info": r["deck_info"]}
    return {
        "assessment_id": assessment_id,
        "scenario_idx": r["scenario_idx"],
        "horizon_type": r["horizon_type"],
        "scenario_title": r["scenario_title"],
        "verdict_label": r["verdict_label"],
        "directional_rate": r.get("directional_rate"),
        "velocity": r.get("velocity"),
        "milestone_density": r.get("milestone_density"),
        "coverage": r.get("coverage"),
        "supports": r.get("supports", 0),
        "contradicts": r.get("contradicts", 0),
        "neutral": r.get("neutral", 0),
        "summary_md": r.get("summary_md"),
        "top_articles": json.dumps(top_articles) if top_articles else None,
        "current_consensus_pct": r.get("current_consensus_pct"),
        "synthesis": json.dumps(r["synthesis"]) if r.get("synthesis") else None,
        "user_scenario_id": r.get("user_scenario_id"),
        "scenario_key": r.get("scenario_key"),
    }


def _article_verdict_payload(assessment_id: str, r: dict) -> dict:
    """One forecast_article_verdicts row; the same mapping as
    ``facade.save_forecast_article_verdicts``."""
    return {
        "assessment_id": assessment_id,
        "article_uri": r["article_uri"],
        "scenario_idx": r.get("scenario_idx"),
        "verdict": r["verdict"],
        "evidence_type": r.get("evidence_type"),
        "confidence": r.get("confidence"),
        "rerank_score": r.get("rerank_score"),
        "margin": r.get("margin"),
        "best_alt_scenario_idx": r.get("best_alt_scenario_idx"),
        "rationale": r.get("rationale"),
        "article_date": r.get("article_date"),
    }


def _save_assessment(db, *, assessment: dict, scenario_rows: list, article_rows: list,
                     summary_locked_keys: Optional[list] = None) -> None:
    """Write the assessment, its scenario verdicts and article verdicts in
    one transaction, with its lock list in the same insert.

    Before 18 Oct 2026 the row went in as 'completed' first, then the
    verdicts, then the locks in a separate update; a failure part-way left
    the bundle reading a row with narrative but no verdicts or locks.
    Now either everything is written or nothing is, and the error is raised.
    """
    from sqlalchemy import insert
    from app.database_models import (
        t_forecast_article_verdicts,
        t_forecast_assessments,
        t_forecast_scenario_verdicts,
    )
    aid = assessment["id"]
    values = dict(assessment)
    for k in ("surprises", "summary", "config"):
        if values.get(k) is not None:
            values[k] = json.dumps(values[k])
    values["summary_locked_keys"] = list(summary_locked_keys or [])
    values["status"] = "completed"
    conn = db._temp_get_connection()
    try:
        conn.execute(insert(t_forecast_assessments).values(**values))
        if scenario_rows:
            conn.execute(insert(t_forecast_scenario_verdicts),
                         [_scenario_verdict_payload(aid, r) for r in scenario_rows])
        if article_rows:
            conn.execute(insert(t_forecast_article_verdicts),
                         [_article_verdict_payload(aid, r) for r in article_rows])
        conn.commit()
    except Exception:
        try:
            conn.rollback()
        except Exception:  # noqa: BLE001
            pass
        raise
    finally:
        try:
            conn.close()
        except Exception:
            pass


def _latest_live_row(db, topic: str, run_id: Optional[str] = None) -> dict:
    """The topic's newest completed live assessment that has verdicts, read
    fresh by id, or {}.

    Without ``run_id`` it is keyed by topic, across all of its horizons runs,
    because the bundle picks its row the same way
    (``facade.get_latest_forecast_assessment_by_topic``); the guards against
    overwriting that row use this. With ``run_id`` only that forecast run's
    rows count: carry-over uses it, so one forecast's prose never lands on
    another's row."""
    from sqlalchemy import text
    run_clause = " AND a.run_id = :r" if run_id else ""
    params = {"t": topic, **({"r": run_id} if run_id else {})}
    conn = db._temp_get_connection()
    try:
        row = conn.execute(text(f"""
            SELECT a.id FROM forecast_assessments a
             WHERE a.topic = :t AND a.mode = 'live' AND a.status = 'completed'{run_clause}
               AND EXISTS (SELECT 1 FROM forecast_scenario_verdicts v WHERE v.assessment_id = a.id)
             ORDER BY a.assessed_at DESC LIMIT 1
        """), params).fetchone()
    finally:
        try:
            conn.close()
        except Exception:
            pass
    if not row:
        return {}
    aid = row[0] if isinstance(row, (tuple, list)) else (
        row._mapping["id"] if hasattr(row, "_mapping") else row["id"])
    return _hydrate_assessment_by_id(db, aid) or {}


def _day_text(v) -> Optional[str]:
    """'YYYY-MM-DD' from a date, datetime or ISO string; None when empty."""
    if v is None or v == "":
        return None
    return (v.isoformat() if hasattr(v, "isoformat") else str(v))[:10]


def summary_window_matches(summary: dict, window) -> bool:
    """True when the summary's assessed window is ``window`` (start, as_of).
    ``live_window`` is the asked-for window; a placebo row's ``window`` is
    its own extended one."""
    s = summary if isinstance(summary, dict) else {}
    w = s.get("live_window") or s.get("window")
    if not isinstance(w, dict) or not window or len(window) != 2:
        return False
    return (_day_text(w.get("start")) == _day_text(window[0])
            and _day_text(w.get("as_of")) == _day_text(window[1]))


def latest_assessment_limits(db, topic: str, run_id: Optional[str] = None,
                             window: Optional[tuple] = None) -> Optional[list]:
    """The plain-sentence limits saved on the topic's newest live row
    (summary.assessment_limits), for the deck snapshot and the controller
    pack to print. [] when that row has none, such as a sampled row or one
    saved before limits were recorded.

    With ``window`` (start, as_of), a row assessed over another window gives
    None, unknown: after the weekly job moves as_of, the old row's limits
    are not this window's."""
    row = _latest_live_row(db, topic, run_id)
    summary = row.get("summary") if isinstance(row, dict) else None
    if isinstance(summary, str):
        try:
            summary = json.loads(summary)
        except (TypeError, ValueError):
            summary = None
    if not isinstance(summary, dict) or "assessment_limits" not in summary:
        # No full-window record for this topic: the limits are unknown, which
        # is not the same as none (review 5, 19 Oct 2026).
        return None
    if window is not None and not summary_window_matches(summary, window):
        logger.info("assessment limits for %s: newest row assessed %s, not %s; unknown",
                    topic, summary.get("window"), window)
        return None
    limits = summary.get("assessment_limits")
    return [str(x) for x in limits if x] if isinstance(limits, list) else []


def _has_hand_state(carry: dict) -> bool:
    return bool((carry or {}).get("summary") or (carry or {}).get("summary_locked_keys")
                or (carry or {}).get("synthesis_by_key") or (carry or {}).get("synthesis_by_name"))


def _refuse_sampled_over_full_window(db, topic: str, run_id: Optional[str] = None) -> None:
    """Raise FullWindowAssessed when the topic's newest live row is
    full-window, whichever run it belongs to."""
    prev = _latest_live_row(db, topic)
    summary = _loads_deep((prev or {}).get("summary")) or {}
    if isinstance(summary, dict) and summary.get("full_window"):
        raise FullWindowAssessed(
            f"topic {topic!r} is assessed in full-window mode (assessment {prev.get('id')}, "
            f"run {prev.get('run_id')}); a sampled run of {run_id} would replace its verdicts. "
            "Use assess_pair_for_wiley.")


# ── Deck names and carry-over ─────────────────────────────────────────────

#: Must match TOPIC_NARRATIVE_KEYS in app/services/wiley_bundle_supervisor.py.
NARRATIVE_SUMMARY_KEYS = ("topic_briefing", "strategic_recommendations", "next_steps")


def _loads_deep(v):
    """JSON that may be double-encoded (string inside jsonb)."""
    for _ in range(3):
        if not isinstance(v, str):
            break
        try:
            v = json.loads(v)
        except Exception:
            break
    return v


def deck_names_from_scenarios(scenarios: list) -> dict:
    """{scenario_key: deck name} for the original (not user-promoted) scenarios."""
    out = {}
    for i, sc in enumerate(scenarios):
        if sc.get("origin") == "user_promoted":
            continue
        name = (sc.get("_deck_meta") or {}).get("deck_scenario_name") or sc.get("title")
        out[sc.get("scenario_key") or f"idx:{i}"] = name
    return out


def deck_names_from_assessment(assessment: dict) -> dict:
    """{scenario_key: deck name} from a stored assessment's verdict rows."""
    out = {}
    for v in (assessment or {}).get("scenario_verdicts") or []:
        if v.get("user_scenario_id"):
            continue
        ta = _loads_deep(v.get("top_articles")) or {}
        di = (ta.get("deck_info") if isinstance(ta, dict) else None) or {}
        name = di.get("deck_scenario_name") or v.get("scenario_title")
        out[v.get("scenario_key") or f"idx:{v.get('scenario_idx')}"] = name
    return out


def check_deck_names(expected: dict, actual: dict) -> None:
    """Raise DeckScenarioMismatch unless the deck scenario names are unchanged.

    Compared by scenario key where both sides have keys, else as name lists.
    """
    exp_keyed = {k: v for k, v in (expected or {}).items() if not str(k).startswith("idx:")}
    act_keyed = {k: v for k, v in (actual or {}).items() if not str(k).startswith("idx:")}
    if exp_keyed and len(exp_keyed) == len(expected):
        if exp_keyed != act_keyed:
            changed = sorted(set(exp_keyed.items()) ^ set(act_keyed.items()))
            raise DeckScenarioMismatch(f"deck scenario names changed: {changed}")
        return
    if sorted(map(str, (expected or {}).values())) != sorted(map(str, (actual or {}).values())):
        raise DeckScenarioMismatch(
            f"deck scenario names changed: expected {sorted((expected or {}).values())}, "
            f"got {sorted((actual or {}).values())}")


def carry_over_from(prev: dict) -> dict:
    """What the new live row inherits from the previous one: the topic
    narrative (plus any other locked summary key), the lock list and each
    scenario's synthesis."""
    summary = _loads_deep((prev or {}).get("summary")) or {}
    locked = _loads_deep((prev or {}).get("summary_locked_keys")) or []
    if not isinstance(locked, list):
        locked = []
    # assessment_versions is the stamp that says which verified assessment
    # the prose was written from; without it the next build reads the prose
    # as stale and rewrites it.
    keys = (list(NARRATIVE_SUMMARY_KEYS) + ["assessment_versions"]
            + [k for k in locked if k not in NARRATIVE_SUMMARY_KEYS])
    carried = {}
    for k in keys:
        top = str(k).split(".")[0]
        if isinstance(summary, dict) and top in summary:
            carried[top] = summary[top]
    by_key, by_name = {}, {}
    for v in (prev or {}).get("scenario_verdicts") or []:
        syn = _loads_deep(v.get("synthesis"))
        if not syn:
            continue
        if v.get("scenario_key"):
            by_key[v["scenario_key"]] = syn
        ta = _loads_deep(v.get("top_articles")) or {}
        di = (ta.get("deck_info") if isinstance(ta, dict) else None) or {}
        name = di.get("deck_scenario_name") or v.get("scenario_title")
        if name:
            by_name[name] = syn
    return {"from_assessment_id": (prev or {}).get("id"),
            "from_run_id": (prev or {}).get("run_id"), "summary": carried,
            "summary_locked_keys": list(locked), "synthesis_by_key": by_key,
            "synthesis_by_name": by_name}


def carried_gate_measure(prev: dict, window: tuple) -> Optional[dict]:
    """The previous live row's gate measurement, when it read ``window``
    (start, as_of). Only the manual script passes a measurement; without
    this the scheduled run that follows drops the measured rate from the
    newest row and from its limits. None for any other window."""
    summary = _loads_deep((prev or {}).get("summary")) or {}
    gm = summary.get("gate_measure") if isinstance(summary, dict) else None
    if not isinstance(gm, dict):
        return None
    mw = gm.get("measured_window") or {}
    if str(mw.get("start")) != str(window[0]) or str(mw.get("as_of")) != str(window[1]):
        return None
    out = {k: v for k, v in gm.items() if k != "articles_recovered"}
    out["window_matches"] = True
    out["carried_from_assessment"] = (prev or {}).get("id")
    return out


def _same_run(carry: Optional[dict], run_id: Optional[str]) -> bool:
    """True when ``carry`` may go onto a row of ``run_id``: it came from a
    row of the same forecast run (or no run was named)."""
    if not carry:
        return False
    if not run_id:
        return True
    return carry.get("from_run_id") == run_id


def _fresh_carry_over(db, topic: str, passed: Optional[dict],
                      run_id: Optional[str] = None) -> Optional[dict]:
    """The carry-over to apply at save time.

    A full-window run takes an hour or more, and an editor may edit or lock the
    old row meanwhile, so the newest live row is read again here, just before
    the save, and its state wins over what was read at the start. With
    ``run_id`` only rows of that forecast run count, and a ``passed``
    carry-over from another run is dropped: a new forecast starts with no
    narrative, locks or synthesis. When the re-read finds a row, that row's
    state wins even when it is empty: an editor who cleared the narrative or
    the locks during the run meant it. Only when the re-read fails or finds
    no row does ``passed`` stand (if it is from the same run).
    """
    if passed and not _same_run(passed, run_id):
        logger.warning("carry-over from assessment %s (run %s) dropped: the row being saved is "
                       "for run %s", passed.get("from_assessment_id"), passed.get("from_run_id"), run_id)
        passed = None
    try:
        fresh = carry_over_from(_latest_live_row(db, topic, run_id=run_id))
    except Exception as e:  # noqa: BLE001
        logger.warning("carry-over re-read failed for topic %s (%s); using the start-of-run read", topic, e)
        return passed
    if run_id and fresh.get("from_run_id") not in (None, run_id):
        return passed       # belt and braces: the read is already run-keyed
    if fresh.get("from_assessment_id"):
        if passed and passed.get("from_assessment_id") not in (None, fresh["from_assessment_id"]):
            logger.warning("newest live row changed during the run (%s -> %s); carrying over from the newest",
                           passed.get("from_assessment_id"), fresh["from_assessment_id"])
        return fresh
    return passed


def _apply_synthesis_carry_over(rows: list, carry_over: dict) -> None:
    by_key = carry_over.get("synthesis_by_key") or {}
    by_name = carry_over.get("synthesis_by_name") or {}
    for r in rows:
        if r.get("synthesis"):
            continue
        syn = by_key.get(r.get("scenario_key"))
        if syn is None:
            name = (r.get("deck_info") or {}).get("deck_scenario_name") or r.get("scenario_title")
            syn = by_name.get(name)
        if syn is not None:
            r["synthesis"] = syn


def _wiley_protocols_for(topic_names: list, cadence: Optional[str], period_label: Optional[str]) -> Optional[dict]:
    """{scenario_name: protocol} from the evidence search's stored protocols."""
    if not (cadence and period_label):
        return None
    try:
        from app.services.wiley_evidence_search import latest_protocols
    except Exception as e:  # module written by another stage of the repair
        logger.warning("evidence protocols unavailable (%s); challenge probes use the overlay", e)
        return None
    try:
        allp = latest_protocols(cadence, period_label) or {}
    except Exception as e:
        logger.warning("latest_protocols failed (%s); challenge probes use the overlay", e)
        return None
    for name in topic_names:
        if name and name in allp:
            return allp[name]
    return None


class WindowMismatch(ValueError):
    """The assessment window differs from the frozen window in the period's
    evidence protocols, which extraction and the directed search use."""


def protocol_window(protocols: Optional[dict]) -> Optional[tuple]:
    """The one frozen (start, as_of) of a {scenario: protocol} map.

    None when there are no protocols. Raises when a protocol has no window
    or two protocols disagree: a stage must not pick between them.
    """
    from app.services.wiley_evidence_window import window_bounds
    found: dict = {}
    for name, p in (protocols or {}).items():
        if isinstance(p, dict):
            found.setdefault(window_bounds(p), []).append(name)
    if not found:
        return None
    if len(found) > 1:
        detail = "; ".join(f"{s} to {a}: {', '.join(map(str, n))}" for (s, a), n in found.items())
        raise WindowMismatch(f"the period's protocols store different windows ({detail})")
    return next(iter(found))


async def assess_pair_for_wiley(
    topic: str,
    window=None,
    *,
    cadence: str,
    period_label: str,
    run_id: Optional[str] = None,
    protocols: Optional[dict] = None,
    allow_overlay_fallback: bool = False,
    classify_model: str = DEFAULT_CLASSIFY_MODEL,
    progress_callback: Optional[Callable[[int, str], None]] = None,
    gate_measure: Optional[dict] = None,
    with_placebo: Optional[bool] = None,
) -> dict:
    """The live full-window assessment for the bundle, and optionally its
    placebo partner at equal size.

    ``with_placebo`` (default ``WILEY_ASSESS_PLACEBO``, off) runs the
    placebo half and the baseline comparison. Off, the live row records
    ``placebo_skipped`` and steps 3 and 4 below do not run.

    ``gate_measure`` is the parsed ``gate_measure_summary.json``; when it
    covers the topic, its measured false-reject rate goes into the live
    summary under ``gate_measure`` (see ASSESSMENT_LIMITATION), and into
    ``assessment_limits`` as a sentence.

    A ``run_id`` other than the previous row's run is refused before any
    work (``NewForecastNeedsDecision`` in the monitor says why): the deck
    scenario keys are derived from the run id, so a new run's names never
    match the previous row's and the run could not complete anyway.

    Without ``gate_measure``, a measurement saved on the previous live row
    of the same run is kept when it read this same window; one from another
    window is dropped, since it describes different articles.

    1. The previous live row (the one the bundle reads now) gives the run,
       the deck scenario names, the narrative, the locks and the synthesis.
       It is read again just before the live row is saved.
    2. The live run reads every approved article in ``window``.
    3. The placebo reads a window of the same length before the forecast. If
       that holds more articles than the live pool it is cut evenly to the
       live size; if fewer, the window reaches further back until it holds
       the live size (``_placebo_pool``). The rule used and the window read
       are recorded in the pair.
    4. The baseline correction, with the pair block, is written to the live
       row as figures only (``describe_baseline``), never as a label.
    The deck scenario names are checked before scoring and again on the
    saved row; a change stops the run.

    ``cadence`` and ``period_label`` are required: they pick the period's
    evidence protocols and its recovered articles. Every non-done scenario
    must have a protocol challenge condition, or the run stops before
    scoring (``MissingEvidenceProtocol``). ``allow_overlay_fallback`` lets it
    run on the overlay's minority view instead, which ranked the NASA
    article last on the real Federal R&D window; the summary then lists the
    scenarios in ``challenge_from_overlay``.

    The window comes from the protocols (``window_bounds``), the same frozen
    window extraction and the directed search read. A ``window`` passed in
    must equal it, or the run stops before scoring (``WindowMismatch``).
    Only with ``allow_overlay_fallback`` and no protocols at all is a
    passed window used unchecked; the pair records that.
    """
    if not (cadence or "").strip() or not (period_label or "").strip():
        raise ValueError("cadence and period_label are required: they pick the protocols "
                         "and the recovered articles")
    from app.database import get_database_instance
    db = get_database_instance()
    prev = db.facade.get_latest_forecast_assessment_by_topic(topic) or {}
    if not prev.get("run_id"):
        raise ValueError(f"no previous live assessment for {topic!r}; nothing to carry over")
    if run_id and run_id != prev["run_id"]:
        raise ValueError(
            f"run {run_id} is not the run of the previous live row ({prev['run_id']}) for "
            f"{topic!r}: its deck scenario keys cannot match that row's. Adopting a new "
            "forecast needs new protocols and no carry-over; the Wiley pair does not do that")
    run_id = prev["run_id"]
    expected = deck_names_from_assessment(prev)
    if not expected:
        raise ValueError(f"previous assessment for {topic!r} has no scenario verdicts")
    carry = carry_over_from(prev)
    if protocols is None:
        source_topic = prev.get("topic") or topic
        display = None
        try:
            display = (_load_deck_overlay(source_topic) or {}).get("display_name")
        except Exception:
            pass
        protocols = _wiley_protocols_for([topic, source_topic, display], cadence, period_label)
    frozen = protocol_window(protocols)
    if frozen is None:
        if window is None or not allow_overlay_fallback:
            raise WindowMismatch(
                f"no evidence protocol window for {topic!r} {cadence} {period_label}: the "
                "assessment window must come from the protocols (pass allow_overlay_fallback "
                "and a window only to run without protocols)")
        start, as_of = resolve_window(window)
        window_source = "passed in; no protocol window to check it against"
    else:
        start, as_of = frozen
        if window is not None and resolve_window(window) != frozen:
            got = resolve_window(window)
            raise WindowMismatch(
                f"assessment window {got[0]} to {got[1]} differs from the protocol window "
                f"{start} to {as_of} for {topic!r}; nothing scored")
        window_source = "evidence protocols"

    if with_placebo is None:
        with_placebo = WILEY_ASSESS_PLACEBO
    gm = None
    if gate_measure:
        for name in (topic, prev.get("topic")):
            gm = gate_measure_for_topic(gate_measure, name, (start.isoformat(), as_of.isoformat()))
            if gm:
                break
    else:
        gm = carried_gate_measure(prev, (start, as_of))
    extra: dict = {}
    if gm:
        extra["gate_measure"] = gm
    if not with_placebo:
        extra["placebo_skipped"] = PLACEBO_SKIPPED_REASON
    common = dict(classify_model=classify_model, full_window=True, window=(start, as_of),
                  protocols=protocols, expected_deck_names=expected, cadence=cadence,
                  period_label=period_label, require_protocols=not allow_overlay_fallback,
                  progress_callback=progress_callback)
    live = await assess_run(run_id, mode="live", carry_over=carry, summary_extra=extra or None,
                            **common)
    live_all = int(live.get("evidence_count") or 0)
    # The placebo matches the live pool drawn by the rule: recovered
    # articles only an accept let in have no counterpart before the forecast.
    live_below = int(_summary_of(live).get("articles_recovered_below_rule") or 0)
    live_n = live_all - live_below
    l_summary = _summary_of(live)
    if not with_placebo:
        check_deck_names(expected, deck_names_from_assessment(live))
        if gm:
            gm = dict(gm, articles_recovered=l_summary.get("articles_recovered"))
        return {"topic": topic, "run_id": run_id, "live_id": live.get("id"), "placebo_id": None,
                "carried_over_from": carry.get("from_assessment_id"), "deck_names": expected,
                "live_n": live_n, "placebo_n": None, "equal_size": None,
                "live_n_all": live_all, "live_recovered_below_rule": live_below,
                "window": {"start": start.isoformat(), "as_of": as_of.isoformat()},
                "window_source": window_source, "placebo_skipped": PLACEBO_SKIPPED_REASON,
                **({"gate_measure": gm} if gm else {}),
                "baseline_correction": None,
                "articles_recovered": l_summary.get("articles_recovered"),
                "challenge_from_overlay": l_summary.get("challenge_from_overlay"),
                "judge_errors": l_summary.get("judge_errors"),
                "assessment_limits": l_summary.get("assessment_limits")}
    placebo = await assess_run(run_id, mode="placebo", pool_size_target=live_n, **common)
    placebo_n = int(placebo.get("evidence_count") or 0)
    check_deck_names(expected, deck_names_from_assessment(live))
    p_summary = _loads_deep(placebo.get("summary")) or {}
    p_info = (p_summary.get("placebo") if isinstance(p_summary, dict) else None) or {}
    pair = {"live_n": live_n, "placebo_n": placebo_n, "equal_size": live_n == placebo_n,
            "live_n_all": live_all, "live_recovered_below_rule": live_below,
            "window": {"start": start.isoformat(), "as_of": as_of.isoformat()},
            "window_source": window_source,
            "placebo_window": p_info.get("window"), "placebo_rule": p_info.get("rule"),
            "placebo_base_window": p_info.get("base_window"),
            "placebo_base_count": p_info.get("base_count")}
    if not pair["equal_size"]:
        # Only when even PLACEBO_MAX_LOOKBACK_DAYS before the forecast holds
        # fewer approved articles than the live window.
        pair["unequal_reason"] = (
            f"only {placebo_n} approved articles in the {PLACEBO_MAX_LOOKBACK_DAYS} days before "
            f"the forecast against {live_n} in the live window")
        logger.warning("placebo pool (%d) smaller than live pool (%d) for %s: %s",
                       placebo_n, live_n, topic, pair["unequal_reason"])
    if gm:
        gm = dict(gm, articles_recovered=l_summary.get("articles_recovered"))
        pair["gate_measure"] = gm
    correction = apply_baseline_correction(
        live_assessment_id=live["id"], placebo_assessment_id=placebo["id"], pair=pair)
    return {"topic": topic, "run_id": run_id, "live_id": live.get("id"),
            "placebo_id": placebo.get("id"), "carried_over_from": carry.get("from_assessment_id"),
            "deck_names": expected, **pair,
            "baseline_correction": (correction or {}).get("status") if correction else None,
            "articles_recovered": l_summary.get("articles_recovered"),
            "challenge_from_overlay": l_summary.get("challenge_from_overlay"),
            "judge_errors": l_summary.get("judge_errors"),
            "assessment_limits": l_summary.get("assessment_limits")}
