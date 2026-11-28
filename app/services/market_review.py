"""Answering review tasks, rather than clearing them.

The queue raised good questions — a headcount of zero, a growth figure with no
year to grow from — and offered one button, Resolve, which set a status and
changed nothing. So "resolved" meant "somebody looked at this", the underlying
value stayed wrong, and the queue taught the operator to empty it rather than
act on it.

Two things fix that. A task can be **answered** by writing the corrected value
into the registry, with the source recorded next to it. And a task can be
**auto-closed** when collection has since answered it on its own — ten of these
say a headcount is zero, and LinkedIn readings have since been collected.

The distinction between outcomes is deliberate. Fixing a wrong headcount,
accepting that a 2026 company cannot have a year-on-year figure, and dismissing
a flag that was mistaken are three different acts, and they used to be
indistinguishable.
"""

import json
import logging
from typing import Any, Dict, List, Optional

from sqlalchemy import text

logger = logging.getLogger(__name__)

OUTCOMES = ("fixed", "accepted", "dismissed", "superseded")

# Where each answerable field lives inside bw_market_brands.baseline. A field
# absent here can still be accepted or dismissed; it just cannot be written to
# from the queue, which is better than writing it to a guessed path.
FIELD_PATHS: Dict[str, tuple] = {
    "employee_count": ("metrics", "employee_count"),
    "employee_growth_ytd": ("metrics", "employee_growth_ytd"),
    "total_funding_musd": ("funding_baseline", "total_musd"),
    "founded_year": ("founded_year",),
    "hq_country": ("hq_country",),
}

NUMERIC_FIELDS = {"employee_count", "employee_growth_ytd",
                  "total_funding_musd", "founded_year"}


def _coerce(field: str, value: Any) -> Any:
    if value is None or value == "":
        return None
    if field not in NUMERIC_FIELDS:
        return str(value).strip()
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise ValueError(f"{field} must be a number, got {value!r}")
    return int(number) if number.is_integer() else number


def apply_fix(conn, market_id: int, task_id: int, *, value: Any,
              source: str, note: str = "") -> Dict[str, Any]:
    """Write a corrected value into the registry and close the task.

    The source is required, not optional. A corrected figure with no statement
    of where it came from is the same problem the task was raised about, moved
    one step later.
    """
    task = conn.execute(text("""
        SELECT id, brand_id, target_field, message
        FROM bw_review_tasks WHERE id = :i AND market_id = :m
    """), {"i": task_id, "m": market_id}).mappings().first()
    if not task:
        raise ValueError("task not found")
    field = task["target_field"]
    if not field:
        raise ValueError("this task is not about a single field, so it cannot "
                         "be fixed from here — accept or dismiss it instead")
    if field not in FIELD_PATHS:
        raise ValueError(f"no registry path known for {field}")
    if not task["brand_id"]:
        raise ValueError("this task names no vendor")
    if not (source or "").strip():
        raise ValueError("a source is required for a correction")

    coerced = _coerce(field, value)
    path = FIELD_PATHS[field]

    # jsonb_set needs the parent object to exist, and a baseline written by an
    # older import may not have one.
    if len(path) == 2:
        conn.execute(text("""
            UPDATE bw_market_brands
            SET baseline = jsonb_set(baseline, :parent,
                    COALESCE(baseline #> :parent, '{}'::jsonb), true)
            WHERE market_id = :m AND brand_id = :b
        """), {"m": market_id, "b": task["brand_id"],
               "parent": "{" + path[0] + "}"})

    conn.execute(text("""
        UPDATE bw_market_brands
        SET baseline = jsonb_set(baseline, :path, CAST(:val AS JSONB), true),
            updated_at = NOW()
        WHERE market_id = :m AND brand_id = :b
    """), {"m": market_id, "b": task["brand_id"],
           "path": "{" + ",".join(path) + "}",
           "val": json.dumps(coerced)})

    # The correction and its source are appended to the vendor's provenance,
    # so a value fixed by hand is as traceable as one that was imported.
    conn.execute(text("""
        UPDATE bw_market_brands
        SET baseline = jsonb_set(baseline, '{provenance}',
                COALESCE(baseline->'provenance', '[]'::jsonb)
                    || CAST(:entry AS JSONB), true)
        WHERE market_id = :m AND brand_id = :b
    """), {"m": market_id, "b": task["brand_id"],
           "entry": json.dumps([{
               "field": field, "value": coerced, "source": source.strip(),
               "note": note.strip() or None, "via": "review_task",
               "task_id": task_id}])})

    conn.execute(text("""
        UPDATE bw_review_tasks
        SET status = 'resolved', outcome = 'fixed',
            resolution = CAST(:res AS JSONB), resolved_at = NOW(),
            updated_at = NOW()
        WHERE id = :i
    """), {"i": task_id, "res": json.dumps({
        "field": field, "value": coerced, "source": source.strip(),
        "note": note.strip() or None})})
    conn.commit()
    return {"ok": True, "id": task_id, "field": field, "value": coerced,
            "outcome": "fixed"}


def close_task(conn, market_id: int, task_id: int, *, outcome: str,
               note: str = "") -> Dict[str, Any]:
    """Accept or dismiss a task. For every kind but one this changes no data.

    When an Accept admitted an article, the result carries ``admitted`` (its
    uri) so the caller can start ``rebuild_events`` for it.

    ``accepted`` is for a question with no answer — a company founded in 2026
    cannot have a year-on-year growth figure, and no correction will make one
    exist. ``dismissed`` is for a flag that was wrong. Recording which is which
    is the point; both used to write the same row.
    """
    if outcome not in ("accepted", "dismissed"):
        raise ValueError(f"outcome must be accepted or dismissed, got {outcome}")
    # One kind of task does change data: a vendor article the market question
    # refused just under its pass mark. Accepting it is the person overruling
    # the refusal, so the article joins the market.
    from app.services import market_admission
    admitted: Optional[str] = None
    task = conn.execute(text("""SELECT kind, source_ref FROM bw_review_tasks
                                 WHERE id = :i AND market_id = :m"""),
                        {"i": task_id, "m": market_id}).mappings().first()
    if task and task["kind"] == market_admission.NEAR_MISS_KIND and outcome == "accepted":
        ref = task["source_ref"] if isinstance(task["source_ref"], dict) else json.loads(task["source_ref"] or "{}")
        if ref.get("article_uri") and market_admission.admit_by_operator(
                conn, market_id, ref["article_uri"]):
            admitted = ref["article_uri"]
    updated = conn.execute(text("""
        UPDATE bw_review_tasks
        SET status = 'resolved', outcome = :o,
            resolution = CAST(:res AS JSONB), resolved_at = NOW(),
            updated_at = NOW()
        WHERE id = :i AND market_id = :m
    """), {"i": task_id, "m": market_id, "o": outcome,
           "res": json.dumps({"note": note.strip() or None})}).rowcount
    conn.commit()
    if not updated:
        raise ValueError("task not found")
    out: Dict[str, Any] = {"ok": True, "id": task_id, "outcome": outcome}
    if admitted:
        out["admitted"] = admitted
    return out


#: The extractors that turn a read article into an event: the vendor's own
#: page or release first, then press coverage, as the nightly run orders them.
_ARTICLE_EXTRACTORS = ["owned_post", "coverage"]


async def read_article_now(market_id: int, uri: str) -> Dict[str, Any]:
    """Give an article an editor just accepted its events now.

    An admitted article reaches the pages as an event in two steps the nightly
    run makes: the review reads it (what kind of news, about which vendor) and
    the extractors record the event. Both are run here for this one article,
    so the editor does not wait a night to see what the Accept did.

    An event the clean-up withdrew because its only article had been refused
    is brought back when this article is its evidence again. Only those: an
    event rejected for any other reason still had evidence, and stays as it is.

    Returns what happened: how the article was read, its events, and an
    ``error`` when a step failed. The caller records it where the editor
    looks (a review task, a news tip).
    """
    import asyncio

    from app.database import get_database_instance
    from app.services import entity_events, market_post_review as mpr
    from app.services.entity_event_extractors import run_all

    result: Dict[str, Any] = {"article": uri}
    conn = get_database_instance()._temp_get_connection()
    try:
        name = conn.execute(text("SELECT name FROM bw_markets WHERE id = :m"),
                            {"m": market_id}).scalar() or ""
        emptied = [r[0] for r in conn.execute(text("""
            SELECT e.id FROM bw_entity_events e
             WHERE e.status = 'rejected'
               AND NOT EXISTS (SELECT 1 FROM bw_entity_event_evidence x
                                WHERE x.event_id = e.id)""")).fetchall()]
        conn.commit()

        own = await mpr.review(conn, market_id, name, uris=[uri], limit=5)
        press = await mpr.review_earned(conn, market_id, name, uris=[uri], limit=5)
        conn.commit()
        read = conn.execute(text("""
            SELECT review_verdict, review_kind FROM bw_market_articles
             WHERE market_id = :m AND article_uri = :u"""),
            {"m": market_id, "u": uri}).mappings().first()
        result["read_as"] = dict(read) if read else None
        result["failed_batches"] = own["failed_batches"] + press["failed_batches"]

        def _extract() -> None:
            c = get_database_instance()._temp_get_connection()
            try:
                brands = [r[0] for r in c.execute(text("""
                    SELECT DISTINCT brand_id FROM bw_entity_content_links
                     WHERE article_uri = :u"""), {"u": uri}).fetchall()]
                for brand_id in brands:
                    run_all(c, brand_id=int(brand_id), only=_ARTICLE_EXTRACTORS)
                c.commit()
                back = [r[0] for r in c.execute(text("""
                    SELECT DISTINCT e.id FROM bw_entity_events e
                      JOIN bw_entity_event_evidence x ON x.event_id = e.id
                     WHERE x.article_uri = :u AND e.status = 'rejected'
                       AND e.id = ANY(:emptied)"""),
                    {"u": uri, "emptied": emptied}).fetchall()]
                if back:
                    c.execute(text("""UPDATE bw_entity_events
                                         SET status = 'active', updated_at = NOW()
                                       WHERE id = ANY(:i)"""), {"i": back})
                    for event_id in back:
                        entity_events.recompute_corroboration(c, event_id)
                        entity_events.project_to_markets(c, event_id)
                    c.commit()
                result["events"] = [dict(r) for r in c.execute(text("""
                    SELECT DISTINCT e.id, e.title, e.status FROM bw_entity_events e
                      JOIN bw_entity_event_evidence x ON x.event_id = e.id
                     WHERE x.article_uri = :u ORDER BY e.id"""), {"u": uri}).mappings().all()]
                result["brought_back"] = back
            finally:
                c.close()

        await asyncio.to_thread(_extract)
    except Exception as exc:  # noqa: BLE001 — the Accept stands; the nightly run rebuilds
        logger.exception("rebuilding events for %s failed", uri)
        result["error"] = str(exc)[:300]
        try:
            conn.rollback()
        except Exception:  # noqa: BLE001
            pass
    finally:
        conn.close()
    return result


async def rebuild_events(market_id: int, task_id: int, uri: str) -> Dict[str, Any]:
    """Read an article accepted from the review queue now, and write what
    happened on its task (``resolution.events``)."""
    from app.database import get_database_instance

    result = await read_article_now(market_id, uri)
    conn = get_database_instance()._temp_get_connection()
    try:
        conn.execute(text("""
            UPDATE bw_review_tasks
               SET resolution = COALESCE(resolution, '{}'::jsonb)
                                || jsonb_build_object('events', CAST(:r AS JSONB)),
                   updated_at = NOW()
             WHERE id = :i AND market_id = :m"""),
            {"i": task_id, "m": market_id, "r": json.dumps(result, default=str)})
        conn.commit()
    finally:
        conn.close()
    logger.info("review task %s: events rebuilt for %s: %s", task_id, uri, result)
    return result


def auto_close(conn, market_id: int, *, dry_run: bool = False) -> Dict[str, Any]:
    """Close tasks that collection has since answered.

    Only where the answer is unambiguous: the task complains a value is missing
    or zero, and a reading has since arrived for that exact field. A task about
    a *doubtful* value is left alone, because a second source agreeing with a
    figure nobody trusted is not the same as the doubt being resolved.
    """
    candidates = [dict(r) for r in conn.execute(text("""
        SELECT t.id, t.brand_id, t.target_field, t.message, b.display_name
        FROM bw_review_tasks t
        JOIN bw_brands b ON b.id = t.brand_id
        WHERE t.market_id = :m AND t.status = 'open'
          AND t.target_field IN ('employee_count', 'linkedin')
          AND (t.message LIKE 'Headcount recorded as zero%'
               OR t.message LIKE 'Missing field%'
               OR t.message LIKE '%has no LinkedIn company URL%')
    """), {"m": market_id}).mappings().all()]

    closed: List[Dict[str, Any]] = []
    for task in candidates:
        answer = None
        if task["target_field"] == "employee_count":
            answer = conn.execute(text("""
                SELECT (s.data->>'employee_count')::numeric
                FROM bw_vendor_snapshots s
                WHERE s.brand_id = :b AND s.snapshot_type = 'profile'
                  AND s.data->>'employee_count' IS NOT NULL
                  AND (s.data->>'employee_count')::numeric > 0
                ORDER BY s.observed_at DESC LIMIT 1
            """), {"b": task["brand_id"]}).scalar()
        elif task["target_field"] == "linkedin":
            answer = conn.execute(text("""
                SELECT i.normalized_value FROM bw_vendor_identifiers i
                WHERE i.brand_id = :b AND i.kind = 'linkedin_company_url'
                  AND i.valid_to IS NULL LIMIT 1
            """), {"b": task["brand_id"]}).scalar()
        if answer is None:
            continue

        closed.append({"id": task["id"], "vendor": task["display_name"],
                       "field": task["target_field"], "answer": str(answer)})
        if dry_run:
            continue
        conn.execute(text("""
            UPDATE bw_review_tasks
            SET status = 'resolved', outcome = 'superseded',
                resolution = CAST(:res AS JSONB),
                resolved_at = NOW(), auto_closed_at = NOW(), updated_at = NOW()
            WHERE id = :i
        """), {"i": task["id"], "res": json.dumps({
            "reason": "collection answered this",
            "field": task["target_field"], "observed": str(answer)})})

    if not dry_run and closed:
        conn.commit()
    return {"checked": len(candidates), "closed": len(closed),
            "dry_run": dry_run, "tasks": closed}
