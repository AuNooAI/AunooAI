"""Recover a wrongly rejected article by an explicit, recorded accept.

The relevance gate rejects about 90% of collected articles, mostly
correctly, but on-topic items go too ("NASA administrator downplays proposed
cuts" scored 0.4). Re-ingesting such an article does not help:
``process_articles_batch`` runs the same quick and final gates and rejects it
again, and the rejected-candidates ledger keeps the old rejection in force.

``recover_article`` is the other route (plan Step 4.3):

1. It records the decision first, as a row in ``wiley_article_admissions``
   naming who decided and why. Nothing else happens without that row.
2. It runs the full analysis (summary, labels, bias lookup) the ingest
   pipeline runs on an approved article.
3. It scores topic alignment and stores the score, but the score decides
   nothing: neither the quick nor the final gate is consulted. The
   full-window assessment reads the admission row and takes the article
   whatever its score (``forecast_assessment_service._recovered_sql``);
   event extraction reads the admissions too.
4. It sets the row to ``approved``, records the decision on the row where
   the site has the decision columns, embeds it, and drops any ledger entry
   for the URL so a later keyword poll does not trust the stale rejection.

It never writes ``submission_date`` or ``publication_date``. The evidence
window is the publication date (app/services/wiley_evidence_window.py); a
recovered article used to get today's submission date and move into or out
of the window.
"""
from __future__ import annotations

import asyncio
import json
import logging
from datetime import datetime, timezone
from typing import Any, Optional

from sqlalchemy import text

logger = logging.getLogger(__name__)

ROUTE = "wiley_gate_recovery"
DECISION_ENGINE = "wiley_recovery"


class RecoveryError(RuntimeError):
    """The accept could not be recorded, so nothing was changed."""


# ── Small DB helpers (one place each, so tests can replace them) ───────────

def _conn(db):
    return db._temp_get_connection()


def _load_article(db, uri: str) -> Optional[dict]:
    conn = _conn(db)
    try:
        row = conn.execute(text("SELECT * FROM articles WHERE uri = :u"), {"u": uri}).mappings().fetchone()
        return dict(row) if row else None
    finally:
        conn.close()


def _article_columns(db) -> set:
    conn = _conn(db)
    try:
        rows = conn.execute(text(
            "SELECT column_name FROM information_schema.columns WHERE table_name = 'articles'")).fetchall()
        return {r[0] for r in rows}
    finally:
        conn.close()


def _insert_admission(db, *, cadence, period_label, wiley_topic, uri, decided_by, reason,
                      retrieval: dict) -> tuple:
    """Insert the accept record; return (id, created). An existing record for
    the same article and period is kept as it was (first decision stands),
    and ``created`` is then False."""
    conn = _conn(db)
    try:
        row = conn.execute(text("""
            INSERT INTO wiley_article_admissions
                   (cadence, period_label, wiley_topic, article_uri, admitted_by, reason, retrieval)
            VALUES (:c, :p, :t, :u, :by, :why, CAST(:r AS jsonb))
            ON CONFLICT (cadence, period_label, wiley_topic, article_uri) DO NOTHING
            RETURNING id
        """), {"c": cadence, "p": period_label, "t": wiley_topic, "u": uri, "by": decided_by,
               "why": reason, "r": json.dumps(retrieval, default=str)}).fetchone()
        created = row is not None
        if row is None:
            row = conn.execute(text("""
                SELECT id FROM wiley_article_admissions
                 WHERE cadence = :c AND period_label = :p AND wiley_topic = :t AND article_uri = :u
            """), {"c": cadence, "p": period_label, "t": wiley_topic, "u": uri}).fetchone()
        conn.commit()
        if row is None:
            raise RecoveryError("admission row neither inserted nor found")
        return int(row[0]), created
    except Exception:
        try:
            conn.rollback()
        except Exception:  # noqa: BLE001
            pass
        raise
    finally:
        conn.close()


def _update_admission(db, admission_id: int, patch: dict) -> None:
    conn = _conn(db)
    try:
        conn.execute(text("""
            UPDATE wiley_article_admissions
               SET retrieval = COALESCE(retrieval, '{}'::jsonb) || CAST(:p AS jsonb)
             WHERE id = :id
        """), {"p": json.dumps(patch, default=str), "id": admission_id})
        conn.commit()
    finally:
        conn.close()


def _existing_recovery(db, admission_id: int) -> Optional[dict]:
    """The admission's current ``recovery`` block, or None."""
    conn = _conn(db)
    try:
        row = conn.execute(text(
            "SELECT retrieval -> 'recovery' FROM wiley_article_admissions WHERE id = :id"),
            {"id": admission_id}).fetchone()
    finally:
        conn.close()
    block = row[0] if row else None
    if isinstance(block, str):
        try:
            block = json.loads(block)
        except Exception:  # noqa: BLE001
            return None
    return block if isinstance(block, dict) else None


def merge_recovery(existing: Optional[dict], block: dict) -> dict:
    """The recovery block to store when one is there already.

    The first ``previous`` is the gate's state before any recovery and is
    the only copy of it once the article row is approved, so it is kept.
    The new run's own view of the row goes to ``state_at_rerun``, and the
    earlier block (without its previous) is appended to ``earlier_runs``,
    so a re-run after a partial failure loses nothing. The new status,
    steps, decider and reason stand: the latest outcome is the one that
    says whether the article is in.
    """
    if not isinstance(existing, dict) or not isinstance(existing.get("previous"), dict):
        return block
    out = dict(block)
    out["previous"] = existing["previous"]
    out["state_at_rerun"] = block.get("previous")
    earlier = [e for e in (existing.get("earlier_runs") or []) if isinstance(e, dict)]
    earlier.append({k: v for k, v in existing.items()
                    if k not in ("previous", "earlier_runs", "state_at_rerun")})
    out["earlier_runs"] = earlier
    return out


def _write_recovery(db, admission_id: int, patch: dict) -> None:
    """Store the recovery block, keeping an earlier block's ``previous``."""
    block = patch.get("recovery")
    if isinstance(block, dict):
        try:
            existing = _existing_recovery(db, admission_id)
        except Exception as exc:  # noqa: BLE001 - the outcome must still be written
            existing = None
            block = dict(block, previous_merge=f"earlier block unreadable: {exc}"[:200])
            logger.warning("admission %s: earlier recovery block unreadable: %s", admission_id, exc)
        patch = dict(patch, recovery=merge_recovery(existing, block))
    _update_admission(db, admission_id, patch)


def _withdraw_admission(db, admission_id: int) -> None:
    """Delete an admission this recovery created. Event extraction reads
    every admission row as an admitted article, so a recovery that failed
    must not leave one behind."""
    conn = _conn(db)
    try:
        conn.execute(text("DELETE FROM wiley_article_admissions WHERE id = :id"), {"id": admission_id})
        conn.commit()
    finally:
        conn.close()


def _record_decision(db, uri: str, decided_by: str, reason: str, score) -> bool:
    """Write the accept onto the row's decision columns (bugfixing has them;
    wileytest and wiley do not yet, and then this is skipped)."""
    from app.services.article_visibility import POLICY_VERSION
    conn = _conn(db)
    try:
        conn.execute(text("""
            UPDATE articles
               SET relevance_accepted_applied = TRUE,
                   relevance_decision_engine = :eng,
                   relevance_engine_scores = (CASE WHEN jsonb_typeof(relevance_engine_scores) = 'object'
                                                   THEN relevance_engine_scores ELSE '{}'::jsonb END)
                                             || CAST(:scores AS jsonb),
                   relevance_policy_version = :pv
             WHERE uri = :u
        """), {"eng": DECISION_ENGINE, "pv": POLICY_VERSION, "u": uri,
               "scores": json.dumps({"recovery": {"decided_by": decided_by, "reason": reason,
                                                  "alignment_score": score}}, default=str)})
        conn.commit()
        return True
    finally:
        conn.close()


def _forget_ledger(db, uri: str) -> int:
    try:
        from app.services.rejected_candidates import RejectedCandidateLedger
    except Exception:  # noqa: BLE001 - site without the ledger
        return 0
    return RejectedCandidateLedger(db).forget(uri)


def _ingest_service(db):
    from app.services.automated_ingest_service import AutomatedIngestService
    return AutomatedIngestService(db)


def bundle_topic_name(name: str) -> str:
    """The bundle's name for a Wiley topic.

    Event extraction and the evidence gates read admissions under the bundle
    topic name, which is the deck overlay's ``display_name`` when it has one
    ("Open Science Transition"), while a gate CSV or a caller may pass the
    overlay's source ``topic`` ("Open Science Transition Uncertainty"). The
    assessment reads both names, so the bundle name is the one to store."""
    try:
        from app.services.forecast_assessment_service import _load_deck_overlay
        return (_load_deck_overlay(name) or {}).get("display_name") or name
    except Exception as exc:  # noqa: BLE001 - no overlay dir: keep the name given
        logger.warning("bundle topic name for %r not looked up: %s", name, exc)
        return name


#: Where a period's topic names are listed: the bundle's topic list and
#: the evidence protocols' topics. A recovery is filed only under one of them.
_PERIOD_TOPICS_SQL = (
    ("forecast_bundle_synthesis",
     "SELECT topics FROM forecast_bundle_synthesis WHERE cadence = :c AND period_label = :p"),
    ("wiley_evidence_protocols",
     "SELECT DISTINCT topic FROM wiley_evidence_protocols WHERE cadence = :c AND period_label = :p"),
)


def _bundle_topics(db, cadence: str, period_label: str) -> list:
    """Topic names the period knows: the bundle's ``topics`` list plus the
    evidence protocols' topics. Raises RecoveryError when neither table can
    be read, so an unchecked name is never filed."""
    names: list = []
    read_any = False
    errors: list = []
    conn = _conn(db)
    try:
        for table, sql in _PERIOD_TOPICS_SQL:
            try:
                rows = conn.execute(text(sql), {"c": cadence, "p": period_label}).fetchall()
            except Exception as exc:  # noqa: BLE001 - table missing on this site
                errors.append(f"{table}: {exc}")
                try:
                    conn.rollback()
                except Exception:
                    pass
                continue
            read_any = True
            for (val,) in rows:
                if isinstance(val, str) and table == "forecast_bundle_synthesis":
                    try:
                        val = json.loads(val)
                    except ValueError:
                        val = [val]
                for name in (val if isinstance(val, list) else [val]):
                    if isinstance(name, str) and name and name not in names:
                        names.append(name)
    finally:
        try:
            conn.close()
        except Exception:
            pass
    if not read_any:
        raise RecoveryError("could not read the period's topics: " + "; ".join(errors))
    return names


def check_bundle_topic(db, requested: str, mapped: str, cadence: str, period_label: str) -> str:
    """The name to file the admission under, checked against the period.

    ``mapped`` (the overlay's display_name) wins when the period lists it;
    otherwise ``requested`` when the period lists that. A name the period
    does not list raises RecoveryError: event extraction reads admissions
    by the bundle's exact name, so it would never see the article. This
    also catches a stale overlay with no display_name, and an overlay
    directory that could not be read."""
    known = _bundle_topics(db, cadence, period_label)
    for name in (mapped, requested):
        if name in known:
            return name
    raise RecoveryError(
        f"topic {requested!r}"
        + (f" (bundle name {mapped!r})" if mapped != requested else "")
        + f" is not a topic of {cadence} {period_label!r}; its topics are "
        + (", ".join(repr(n) for n in known) if known else "none (no bundle or protocols)")
        + ". Pass the bundle's topic name, or update the deck overlay's display_name.")


# ── The recovery ───────────────────────────────────────────────────────────

# The gate's state before the recovery. The relevance_* decision fields are
# overwritten by _record_decision on sites that have them, so they are kept
# here too (a field the site lacks is simply absent).
_PREVIOUS_FIELDS = ("ingest_status", "topic", "topic_alignment_score", "keyword_relevance_score",
                    "confidence_score", "overall_match_explanation", "relevance_accepted_applied",
                    "relevance_decision_engine", "relevance_engine_scores", "relevance_policy_version",
                    "relevance_decision_group_id", "relevance_threshold_applied", "analyzed")


async def recover_article(db, uri: str, wiley_topic: str, *, cadence: str, period_label: str,
                          decided_by: str, reason: str, svc: Any = None,
                          embed: bool = True, provenance: Optional[dict] = None) -> dict:
    """Accept one rejected article for ``wiley_topic`` by an explicit decision.

    ``provenance`` says where the decision came from beyond who and why (for
    a gate-measure CSV: the judge model, what it read, the CSV path). It is
    stored in the admission's ``recovery`` block with the decider, the reason
    and the article's state before the recovery. That block is written on
    every outcome, also when an earlier admission row already existed, so
    the gate's original score and explanation are never lost: a re-run
    keeps the first block's ``previous`` and files its own under
    ``state_at_rerun`` and ``earlier_runs`` (``merge_recovery``).

    Returns {"status": "recovered" | "already_approved" | "analysis_failed",
    "admission_id", "steps": {...}}. Raises RecoveryError when the topic is
    not one of the period's (``check_bundle_topic``), when the accept
    cannot be recorded (the article is then left exactly as it was) or the
    article save fails. When the analysis or the save fails, the admission
    row this call created is deleted again (``admission_id`` is then None),
    because event extraction treats every admission row as admitted.
    """
    if not (decided_by or "").strip():
        raise ValueError("decided_by is required: the accept must name who decided")
    if not (reason or "").strip():
        raise ValueError("reason is required: the accept must say why")
    requested_topic = wiley_topic
    # Checked against the period's own topic list, so a missing or stale
    # overlay cannot file the accept where extraction never looks.
    wiley_topic = await asyncio.to_thread(check_bundle_topic, db, requested_topic,
                                          bundle_topic_name(wiley_topic), cadence, period_label)
    row = await asyncio.to_thread(_load_article, db, uri)
    if not row:
        raise RecoveryError(f"no article row for {uri}")

    previous = {k: row.get(k) for k in _PREVIOUS_FIELDS if k in row}
    decided_at = datetime.now(timezone.utc).isoformat()
    record = {"route": ROUTE, "decided_at": decided_at, "previous": previous,
              "article_topic": row.get("topic"), "publication_date": row.get("publication_date")}
    if provenance:
        record["provenance"] = provenance
    if requested_topic != wiley_topic:
        record["requested_topic"] = requested_topic
    try:
        admission_id, created = await asyncio.to_thread(
            _insert_admission, db, cadence=cadence, period_label=period_label,
            wiley_topic=wiley_topic, uri=uri, decided_by=decided_by, reason=reason,
            retrieval=record)
    except RecoveryError:
        raise
    except Exception as exc:
        raise RecoveryError(f"could not record the accept for {uri}: {exc}") from exc

    steps: dict = {}

    def _recovery(status: str) -> dict:
        # The same block on every outcome. An INSERT that hit an existing
        # row discarded ``record``, so who decided, why and the state before
        # are written here too.
        block = {"status": status, "steps": steps, "decided_by": decided_by, "reason": reason,
                 "decided_at": decided_at, "previous": previous, "route": ROUTE,
                 "admission_created": created, "wiley_topic": wiley_topic}
        if requested_topic != wiley_topic:
            block["requested_topic"] = requested_topic
        if provenance:
            block["provenance"] = provenance
        return {"recovery": block}

    async def _fail(status: str) -> dict:
        # A failed recovery admits nothing. The row we created goes; an
        # earlier admission (a directed-search hit, say) stays, with the
        # failure appended so a reader can see it.
        if created:
            try:
                await asyncio.to_thread(_withdraw_admission, db, admission_id)
                steps["admission"] = "withdrawn"
            except Exception as exc:  # noqa: BLE001
                steps["admission"] = f"withdraw failed: {exc}"
        if not created or steps.get("admission") != "withdrawn":
            await asyncio.to_thread(_write_recovery, db, admission_id, _recovery(status))
        logger.warning("Recovery of %s for %s failed (%s): %s", uri, wiley_topic, status, steps)
        return {"status": status, "admission_id": None if steps.get("admission") == "withdrawn"
                else admission_id, "steps": steps}
    if row.get("ingest_status") in ("approved", "manual"):
        steps["note"] = "row was already approved; recorded the admission only"
        await asyncio.to_thread(_write_recovery, db, admission_id, _recovery("already_approved"))
        return {"status": "already_approved", "admission_id": admission_id, "steps": steps}

    svc = svc or _ingest_service(db)
    topic = row.get("topic")
    article = {k: v for k, v in row.items() if k != "embedding"}
    # A final-gate reject was analysed once already, so its row says
    # analyzed=True. Clear the old outcome, or a failed re-analysis would
    # pass for a good one.
    for k in ("analyzed", "analysis_error", "_configuration_fault"):
        article.pop(k, None)

    # The ingest no-text guard does the same: a stored page counts as text.
    if not (article.get("summary") or article.get("content")):
        try:
            raw = await svc.async_db.get_raw_article_async(uri)
            page = ((raw or {}).get("raw_markdown") or "").strip()
            from app.services.wiley_source_capture import USABLE_QUALITIES, classify
            cls = classify(page, title=row.get("title"), summary=row.get("summary")) if page else {"quality": "missing"}
            if cls.get("quality") in USABLE_QUALITIES:
                article["content"] = page[:20000]
                steps["text"] = "stored page"
            else:
                # A scraper error message or a stub is not the article.
                steps["text"] = cls.get("quality") or "missing"
        except Exception as exc:  # noqa: BLE001
            steps["text_error"] = str(exc)

    # Full analysis, as for an approved article.
    try:
        article = svc.enrich_article_with_bias(article) or article
        steps["bias"] = "ok"
    except Exception as exc:  # noqa: BLE001 - the MBFC lookup is optional
        steps["bias"] = f"failed: {exc}"
    try:
        article = await svc._analyze_article_content_async(article, topic) or article
    except Exception as exc:  # noqa: BLE001
        article["analysis_error"] = f"{type(exc).__name__}: {exc}"
    fault = article.get("analysis_error") or article.get("_configuration_fault")
    if fault or not article.get("analyzed"):
        steps["analysis"] = str(fault or "analysis produced no result")[:300]
        return await _fail("analysis_failed")
    steps["analysis"] = "ok"

    # Alignment is measured and stored; it decides nothing. The assessment
    # and extraction take the article on the admission, not the score.
    score = None
    try:
        result = await asyncio.to_thread(svc.score_article_relevance, article, topic, [])
        score = result.get("topic_alignment_score", result.get("relevance_score"))
        article["topic_alignment_score"] = score
        article["keyword_relevance_score"] = result.get("keyword_relevance_score", score)
        article["confidence_score"] = result.get("confidence_score", score)
        steps["alignment"] = {"score": score, "explanation": result.get("overall_match_explanation")}
    except Exception as exc:  # noqa: BLE001
        steps["alignment"] = {"error": str(exc)}
        score = row.get("topic_alignment_score")
    article["overall_match_explanation"] = (
        f"Accepted by explicit decision ({decided_by}, {decided_at[:10]}): {reason}. "
        f"Alignment score {score if score is not None else 'unavailable'}; "
        f"the relevance gates were not re-run.")[:1000]
    article["topic"] = topic
    article["ingest_status"] = "approved"
    # Never move the article in or out of the window.
    article.pop("submission_date", None)

    try:
        ok = await svc.async_db.update_article_with_enrichment(article)
    except Exception as exc:  # noqa: BLE001
        steps["save_error"] = str(exc)[:300]
        ok = False
    if not ok:
        steps["save"] = "failed"
        await _fail("save_failed")
        raise RecoveryError(f"article update touched no row for {uri}")
    steps["save"] = "ok"

    # The article is approved from here on, so nothing below may stop the
    # admission getting its "recovered" status, or the assessment would
    # leave it out while extraction takes it in.
    try:
        cols = await asyncio.to_thread(_article_columns, db)
        if "relevance_accepted_applied" in cols:
            steps["decision_columns"] = await asyncio.to_thread(
                _record_decision, db, uri, decided_by, reason, score)
        else:
            steps["decision_columns"] = "site has no decision columns"
    except Exception as exc:  # noqa: BLE001 - recorded; the accept itself stands
        steps["decision_columns"] = f"failed: {exc}"[:300]
        logger.error("Recovery of %s: decision columns not written: %s", uri, exc)

    if embed:
        try:
            indexed = await svc._upsert_to_vector_db_async(article, article.get("content"))
            steps["embedding"] = "ok" if indexed is True else f"not stored ({indexed})"
        except Exception as exc:  # noqa: BLE001 - the repair sweep retries embeddings
            steps["embedding"] = f"failed: {exc}"

    try:
        steps["ledger_entries_dropped"] = await asyncio.to_thread(_forget_ledger, db, uri)
    except Exception as exc:  # noqa: BLE001
        steps["ledger_entries_dropped"] = f"failed: {exc}"

    await asyncio.to_thread(_write_recovery, db, admission_id, _recovery("recovered"))
    logger.info("Recovered %s for %s (decided by %s): %s", uri, wiley_topic, decided_by, steps)
    return {"status": "recovered", "admission_id": admission_id, "steps": steps}
