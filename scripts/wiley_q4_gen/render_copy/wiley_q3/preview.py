"""Render the Wiley quarterly reader preview from saved report inputs."""
from collections import defaultdict
import hashlib
import re
from threading import Lock

from app.services.topic_report_text import plain_labelled_text, strip_internal_ids
from app.services.wiley_publication import _synthesis, canonical, normalize_zip, snapshot_problems
from . import q4_2026_circulation as circulation
from . import q4_review_scope as review_scope
from . import q4_report_evidence
from . import q4_federal_sources

LAYOUT_VERSION = "wiley-q3-preview-1"
ARTIFACTS = {
    "quarterly-report.html": ("Quarterly_Report", "text/html; charset=utf-8"),
    "quarterly-report.docx": ("Quarterly_Report", "application/vnd.openxmlformats-officedocument.wordprocessingml.document"),
    "quarterly-bundle.pptx": ("Quarterly_Bundle", "application/vnd.openxmlformats-officedocument.presentationml.presentation"),
    "quarterly-letter.docx": ("Quarterly_Letter", "application/vnd.openxmlformats-officedocument.wordprocessingml.document"),
    "topic-report.html": ("Topic_Report", "text/html; charset=utf-8"),
    "topic-report.pptx": ("Topic_Report", "application/vnd.openxmlformats-officedocument.presentationml.presentation"),
}

_PERIOD = re.compile(r"Q[1-4] \d{4}\Z")
_EVENT_IDS = re.compile(r"\s*\(E\d+(?:,\s*E\d+)*\)")
_PATHWAY = re.compile(r"\b(?:amp|sig|evt)_\d+\b")
_LABELLED = re.compile(r"\*\*[A-Z][A-Z /&-]{2,}\*\*\s*:")
_PPTX_LOCK = Lock()


def _clean(value, *, tail_risk=False):
    if isinstance(value, str):
        value = _EVENT_IDS.sub("", value)
        if tail_risk and _LABELLED.search(value):
            return plain_labelled_text(value)
        if tail_risk and _PATHWAY.search(value):
            return strip_internal_ids(value)
        return value
    if isinstance(value, dict):
        return {
            k: _clean(v, tail_risk=tail_risk or k in (
                "_eos_scenarios", "eos_scenarios", "extreme_outlier_scenarios", "eos"))
            for k, v in value.items()
            if not (isinstance(v, list) and str(k).endswith("evidence_ids"))
        }
    if isinstance(value, (list, tuple)):
        return [_clean(v, tail_risk=tail_risk) for v in value]
    return value


def _topic_key(topic: str, scenario: str) -> tuple[str, str]:
    return topic.strip().casefold(), scenario.strip().casefold()


def _quarterly_view(snap: dict) -> tuple[list, dict, dict, dict]:
    """Project editorial sections and the frozen scenario evidence into the Q3 templates."""
    from .q4_2026_copy import LEDE_WORDING, PUBLICATION_HASH

    classified = {_topic_key(s["topic"], s["scenario"]): s for s in snap["scenarios"]}
    editorial = review_scope.matches(snap)
    items, themes = [], {}
    for item in snap["items"]:
        assessment, run, prior = _clean((item["assessment"], item["run"], item.get("prior")))
        topic = assessment["topic"]
        if snap["hash"] == PUBLICATION_HASH and str(assessment["id"]) in LEDE_WORDING:
            old, new = LEDE_WORDING[str(assessment["id"])]
            briefing = assessment["summary"]["topic_briefing"]
            if briefing["lede"].count(old) != 1:
                raise ValueError(f"The preview wording for {topic} does not match the saved copy")
            briefing["lede"] = briefing["lede"].replace(old, new)
        if editorial:
            circulation.update_summary(topic, assessment["summary"])
        if editorial and snap["hash"] != circulation.PUBLICATION_HASH:
            assessment["surprises"] = _clean(review_scope.screened_themes(
                topic, item["assessment"].get("surprises") or []))
        named = [s for s in assessment.get("surprises") or []
                 if (s.get("label") or "").strip() and (s.get("label_rationale") or "").strip()]
        assessment["surprises"] = sorted(named, key=lambda s: -int(s.get("distinct_stories") or s.get("size") or 0))
        themes[topic] = assessment["surprises"]
        for verdict in assessment.get("scenario_verdicts") or []:
            if "synthesis" in verdict and not isinstance(verdict["synthesis"], dict):
                verdict["synthesis"] = _clean(_synthesis(verdict))
            if verdict.get("verdict_label") == "Done":
                continue
            info = (verdict.get("top_articles") or {}).get("deck_info") or {}
            name = info.get("deck_scenario_name") or verdict.get("scenario_title") or "—"
            entry = classified.get(_topic_key(topic, name))
            if entry is None:
                raise ValueError(f"Missing frozen scenario {topic} / {name}")
            verdict["_wiley_read_limited"] = (
                entry.get("state") != "ready" or entry.get("coverage_status") != "executed_with_limits"
            )
            if editorial:
                verdict["_wiley_q3_forecast"], verdict["_wiley_reassessment_signal"] = circulation.SCENARIOS[name]
                circulation.update_verdict(name, verdict)
        items.append((assessment, run, prior))
    events = defaultdict(list)
    for row in snap["scenario_rows"]:
        topic, name = row["topic"], row["scenario"]
        entry = classified[_topic_key(topic, name)]
        cited = set(entry.get("evidence_ids") or [])
        for key, direction in (("supporting", "confirms"), ("challenging", "counters")):
            candidates = sorted(row.get(key) or [], key=lambda event: (
                f"E{event.get('id')}" not in cited, -float(event.get("confidence") or 0)))
            if editorial and name == circulation.FEDERAL_SCENARIO:
                candidates = circulation.merge_nih_reports(candidates, direction)
            for event in candidates:
                if editorial:
                    view = circulation.ledger_event(event, name, direction)
                    if circulation.update_event(view):
                        events[topic].append(_clean(view))
                    continue
                view = {k: event[k] for k in (
                    "id", "actor", "action", "subject", "event_date", "date_basis",
                    "source_urls", "magnitude_value", "magnitude_unit", "show_corroboration") if k in event}
                view["scenario_relevance"] = [{"scenario": name, "direction": direction}]
                events[topic].append(_clean(view))
    if editorial:
        events[q4_federal_sources.TOPIC].extend(q4_federal_sources.events())
        q4_report_evidence.add_events(events)
        # The financing remains available in the ledger as quantum-sector context.
        events["Quantum Advantage"].append({
            "event_key": "editorial-20261016-qnu", "id": "editorial-20261016-qnu",
            "actor": "India’s Technology Development Board", "action": "signed a financing agreement",
            "subject": "for ₹150 crore in optionally convertible debt for QNu Labs’ quantum-secure communications and sensing project",
            "event_date": "2026-10-16", "date_basis": "stated", "source_event_ids": [],
            "source_urls": ["https://www.pib.gov.in/PressReleasePage.aspx?PRID=2324307&lang=1&reg=3",
                            "https://www.hindustantimes.com/ht-insight/international-affairs/india-and-australia-must-turn-quantum-research-into-industry-101794040479810.html"],
            "scenario_relevance": [{"scenario": "Error Correction Unlocks Practical Applications", "direction": "context"}],
            "classification_rationale": "This agreement finances research on secure communications and sensing.",
            "rationale_basis": "Ministry financing announcement checked, 18 November 2026",
        })
        events = {topic: circulation.unique_ledger_events(rows) for topic, rows in events.items()}
        from .q4_premise_review import apply_decisions
        apply_decisions(events)
        for assessment, _run, _prior in items:
            for verdict in assessment.get("scenario_verdicts") or []:
                info = (verdict.get("top_articles") or {}).get("deck_info") or {}
                name = info.get("deck_scenario_name") or verdict.get("scenario_title")
                verdict["_wiley_context_events"] = [
                    event for event in events.get(assessment["topic"], [])
                    if event["scenario_relevance"] == [{"scenario": name, "direction": "context"}]
                ]
    bundle = _clean(snap["bundle"])
    if editorial:
        circulation.update_bundle(bundle, circulation.review_data(snap, items))
    return items, themes, dict(events), bundle


def _chapter_view(chapters: dict, period: str, themes: dict) -> list:
    if chapters.get("period_label") != period:
        raise ValueError("The saved chapter runs belong to a different quarter")
    chapter_items, seen = [], set()
    for a, run, prior in chapters["items"]:
        source = a.get("_source_topic") or a.get("topic")
        saved_run_id = chapters["run_ids"].get(source)
        if source in seen or not saved_run_id or str(saved_run_id) != str(run.get("id")):
            raise ValueError(f"The pinned chapter run for {source} is unavailable")
        if a["topic"] not in themes:
            raise ValueError(f"{a['topic']} is not in the quarterly publication")
        seen.add(source)
        a, run, prior = _clean((a, run, prior))
        a["surprises"] = themes[a["topic"]]
        chapter_items.append((a, run, prior))
    if len(seen) != len(themes) or seen != set(chapters["run_ids"]):
        raise ValueError("The quarterly publication and chapter set have different coverage")
    return chapter_items


def _html_bytes(value: str | bytes) -> bytes:
    return value.encode("utf-8") if isinstance(value, str) else value


def render_preview(snap: dict, artifact: str, *, chapters: dict | None = None) -> bytes:
    """Return the requested reader preview. The saved record remains the source."""
    if artifact not in ARTIFACTS:
        raise ValueError("Unknown Wiley reader preview format")
    problems = snapshot_problems(snap)
    if problems:
        raise ValueError(problems[0])
    period = snap.get("period_label") or ""
    if snap.get("cadence") != "quarterly" or not _PERIOD.fullmatch(period):
        raise ValueError("This preview requires a frozen quarterly publication")
    items, themes, events, bundle = _quarterly_view(snap)
    review = bundle.get("_quarter_review") or {}
    data_quality_note = review.get("data_quality_note", snap.get("data_quality_note"))
    kwargs = {
        "period_label": period, "cadence": "quarterly",
        "bundle_synthesis": bundle, "eos_per_topic": _clean(snap.get("eos_per_topic") or {}, tail_risk=True),
    }
    if artifact.startswith("topic-"):
        if chapters is None:
            raise ValueError("This preview requires the saved chapter runs")
        chapter_items = _chapter_view(chapters, period, themes)
        topic_kwargs = {"period_label": period}
        if bundle.get("_quarter_review"):
            topic_kwargs["evidence_window"] = bundle["_quarter_review"]["window"]
        if artifact.endswith(".html"):
            from .topic_report_html import build_topic_report_html
            return _html_bytes(build_topic_report_html(chapter_items, **topic_kwargs))
        from .topic_report_pptx import build_topic_report_pptx
        with _PPTX_LOCK:
            return normalize_zip(build_topic_report_pptx(chapter_items, **topic_kwargs))
    if artifact == "quarterly-letter.docx":
        from .forecast_bundle_docx import build_bundle_docx
        return normalize_zip(build_bundle_docx(items, updates_only=True,
                                               data_quality_note=data_quality_note, **kwargs))
    kwargs.update(events_by_topic=events, data_quality_note=data_quality_note, updates_only=False)
    if artifact == "quarterly-report.docx":
        from .forecast_bundle_html import _build_report_data
        from .quarterly_report_docx import build_quarterly_report_docx
        data = _build_report_data(items, period_label=period, cadence="quarterly", bundle_synthesis=bundle,
                                  events_by_topic=events, data_quality_note=data_quality_note)
        return normalize_zip(build_quarterly_report_docx(data))
    if artifact.endswith(".html"):
        from .forecast_bundle_html import build_bundle_html
        return _html_bytes(build_bundle_html(items, **kwargs))
    from .forecast_bundle_pptx import build_bundle_pptx
    if review:
        kwargs["eos_per_topic"] = circulation.briefing_wildcards(kwargs["eos_per_topic"])
    with _PPTX_LOCK:
        return normalize_zip(build_bundle_pptx(items, **kwargs))


def preview_headers(snap: dict, artifact: str, chapters: dict | None = None, *, inline: bool = False) -> dict:
    title, _ = ARTIFACTS[artifact]
    suffix = artifact.rsplit(".", 1)[1]
    period = snap["period_label"].replace(" ", "_")
    headers = {
        "Content-Disposition": f'attachment; filename="Wiley_Horizons_{title}_{period}.{suffix}"',
        "Cache-Control": "no-store",
        "X-Publication-Hash": snap["hash"],
        "X-Wiley-Layout": (circulation.LAYOUT_VERSION if review_scope.matches(snap)
                           else LAYOUT_VERSION),
    }
    if chapters is not None:
        headers["X-Wiley-Chapters-Hash"] = hashlib.sha256(canonical(chapters).encode("utf-8")).hexdigest()
    if inline and artifact == "quarterly-report.html" and headers["X-Wiley-Layout"] == circulation.LAYOUT_VERSION:
        headers["Content-Disposition"] = "inline"
        headers["Content-Security-Policy"] = (
            "sandbox allow-scripts allow-downloads allow-popups allow-popups-to-escape-sandbox; "
            "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
            "base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
        )
        headers["X-Content-Type-Options"] = "nosniff"
    return headers

