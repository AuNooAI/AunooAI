#!/usr/bin/env python3
"""Recover wrongly rejected articles, then run the Wiley assessment pair.

Two commands (plan Steps 4.3 and 6). Both print what they would do and
change nothing unless ``--apply`` is given.

recover
    Turns accepts into recorded decisions through
    ``wiley_article_recovery.recover_article``. Takes one article
    (``--uri`` and ``--wiley-topic``) or the gate measurement CSV
    (``--from-csv gate_measure.csv``), where every row the judge marked
    relevant is a candidate. Why is always required. Who decided is
    ``--decided-by`` for one article; for a CSV it is the judge model the
    CSV names (``gate-measure:<model>``), and ``--decided-by`` is refused.
    Each CSV accept also records the judge's identity, what it read (title
    and 900 characters of summary, against the article's own topic), the
    sample, the rejection path, the article topic and the CSV path.

    .venv/bin/python scripts/wiley_recover_and_assess.py recover \\
        --cadence quarterly --period "Q4 2026" \\
        --reason "re-judged on topic against the neutral definition" \\
        --from-csv /path/gate_measure.csv [--topics "Quantum Advantage"] [--apply]

assess
    Runs ``assess_pair_for_wiley`` for each topic under the topic's
    advisory lock (the one the scheduled monitor holds); a topic whose lock
    another process holds is skipped as busy. The live assessment reads
    the whole window, with the narrative and locks of the same forecast run
    carried over (the placebo half runs only with WILEY_ASSESS_PLACEBO=1).
    Cadence and period are required; they pick the protocols and the
    recovered articles. The window is the frozen one stored in the
    protocols. ``--start``/``--as-of`` are optional; when given they must
    equal it, or the topic stops before scoring. A scenario without a
    protocol challenge condition stops the run unless
    ``--allow-overlay-fallback`` is given.

    .venv/bin/python scripts/wiley_recover_and_assess.py assess \\
        --cadence quarterly --period "Q4 2026" \\
        --topics "U.S. Federal R&D Pullback" [--gate-measure summary.json] [--apply]

    ``--gate-measure`` takes gate_measure_summary.json from
    scripts/wiley_gate_measure.py; each topic's measured false-reject rate
    is then written to the live summary.

    ``--adopt-new-forecast`` makes the topic's newest forecast run (or
    ``--run-id``) its forecast of record for the period instead: one
    full-window live row for the new run, no carry-over from the old one,
    with what it superseded recorded in the summary
    (``forecast_tracker_monitor.adopt_new_forecast``). It is refused when the
    period's protocols were built for the old forecast. The next period's
    bundle build does the same on its own; this is for running it by hand.
    The period need not have protocols or a bundle yet, but its label must
    have the cadence's shape ("Q1 2027", "January 2027").

    .venv/bin/python scripts/wiley_recover_and_assess.py assess --adopt-new-forecast \\
        --cadence quarterly --period "Q1 2027" --topics "Quantum Advantage" [--apply]

The period label is the one the bundle and protocols use ("Q4 2026", not
"2026-Q4"). Both commands stop before doing anything when no evidence
protocol or bundle exists for that cadence and period: admissions written
under a wrong label are never read by the assessment.

Exit code 1 when any recovery ends in a status other than recovered,
already_approved or would_recover, or any assess topic fails or is busy.

``--db NAME`` overrides DB_NAME from the tree's .env.
"""
from __future__ import annotations

import argparse
import asyncio
import csv
import json
import os
import sys
from typing import Callable, Iterable, Optional

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)


# ── period check ───────────────────────────────────────────────────────────

class UnknownPeriod(ValueError):
    """No evidence protocol or bundle exists for the cadence and period."""


class PeriodReadError(RuntimeError):
    """A period table exists but could not be read (permissions, say)."""


def _missing_table(exc: Exception) -> bool:
    """True only when the error says the table does not exist (SQLSTATE
    42P01). Any other error, a permission error included, is not that."""
    for e in (exc, getattr(exc, "orig", None), getattr(exc, "__cause__", None)):
        code = getattr(e, "pgcode", None) or getattr(e, "sqlstate", None)
        if code:
            return code == "42P01"
    msg = str(exc).lower()
    return "does not exist" in msg and "relation" in msg and "permission" not in msg


def known_periods(db, errors: Optional[list] = None) -> list[tuple]:
    """(cadence, period_label) pairs that have evidence protocols or a bundle.

    A missing table means the site has none and is skipped. Any other read
    error is appended to ``errors`` as "table: error" when a list is given,
    and raised as PeriodReadError when not."""
    from sqlalchemy import text
    found: set = set()
    failed: list = []
    conn = db._temp_get_connection()
    try:
        for table in ("wiley_evidence_protocols", "forecast_bundle_synthesis"):
            try:
                rows = conn.execute(text(
                    f"SELECT DISTINCT cadence, period_label FROM {table}")).fetchall()
            except Exception as exc:  # noqa: BLE001 - sorted below
                try:
                    conn.rollback()
                except Exception:  # noqa: BLE001
                    pass
                if not _missing_table(exc):
                    first = (str(exc).strip().splitlines() or [type(exc).__name__])[0]
                    failed.append(f"{table}: {first}")
                continue
            found.update((r[0], r[1]) for r in rows)
    finally:
        try:
            conn.close()
        except Exception:  # noqa: BLE001
            pass
    if failed:
        if errors is None:
            raise PeriodReadError("could not read periods: " + "; ".join(failed))
        errors.extend(failed)
    return sorted(found, key=lambda x: (str(x[0]), str(x[1])))


def check_period(db, cadence: str, period_label: str) -> None:
    """Raise UnknownPeriod unless (cadence, period_label) has evidence
    protocols or a bundle. The scheduled pair reads admissions by exact
    label, so a typo like "2026-Q4" for "Q4 2026" would admit articles
    nothing ever assesses."""
    errors: list = []
    known = known_periods(db, errors)
    if (cadence, period_label) in known:
        return
    # A table we could not read may hold the period; say so, not "unknown".
    if errors:
        raise PeriodReadError("could not read periods: " + "; ".join(errors))
    same = [p for c, p in known if c == cadence]
    raise UnknownPeriod(
        f"no evidence protocols or bundle for {cadence} {period_label!r}; "
        f"known {cadence} periods: {same or 'none'}")


# ── recover ────────────────────────────────────────────────────────────────

#: Recovery results that are not failures. Anything else (error,
#: analysis_failed, not_found, ...) makes the run exit 1.
RECOVER_OK_STATUSES = ("recovered", "already_approved", "would_recover")


def recover_failures(report: dict) -> int:
    """How many rows ended in a status that is not a success."""
    return sum(n for st, n in (report.get("by_status") or {}).items() if st not in RECOVER_OK_STATUSES)


def _truthy(v) -> bool:
    return str(v).strip().lower() in ("true", "1", "yes")


class UnknownJudge(ValueError):
    """The gate CSV does not say which model judged it, so an accept made
    from it could not record who decided."""


#: What the gate measurement's judge read, for CSVs written before the
#: script put it on every row.
DEFAULT_JUDGE_READ = ("title and the first 900 characters of the summary, judged against the "
                      "definition of the article's own topic (article_topic)")


def _summary_judge(csv_path: str) -> dict:
    """{model, model_identity} from gate_measure_summary.json beside the CSV."""
    path = os.path.join(os.path.dirname(os.path.abspath(csv_path)), "gate_measure_summary.json")
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return {}
    if data.get("dry_run"):
        return {}
    return {"model": data.get("model"), "model_identity": data.get("model_identity")}


def load_recovery_rows(csv_path: str, topics: Optional[Iterable[str]] = None) -> list[dict]:
    """Rows of the gate measurement CSV the judge marked relevant, one per
    (wiley_topic, uri), in file order, each with its ``provenance``: the
    judge model and identity, what the judge read, the sample, the
    rejection path, the article's own topic and the CSV path. The judge
    comes from the row, else from gate_measure_summary.json beside the CSV;
    without either it raises UnknownJudge."""
    want = set(topics or [])
    out, seen = [], set()
    fallback = None
    with open(csv_path, newline="", encoding="utf-8") as fh:
        for r in csv.DictReader(fh):
            if not _truthy(r.get("relevant")) or (r.get("judge_error") or "").strip():
                continue
            t, u = (r.get("wiley_topic") or "").strip(), (r.get("uri") or "").strip()
            if not t or not u or (want and t not in want) or (t, u) in seen:
                continue
            model = (r.get("judge_model") or "").strip()
            identity = (r.get("judge_model_identity") or "").strip() or None
            if not model:
                if fallback is None:
                    fallback = _summary_judge(csv_path)
                model = (fallback.get("model") or "").strip()
                identity = identity or fallback.get("model_identity")
            if not model:
                raise UnknownJudge(
                    f"{csv_path} names no judge model (no judge_model column and no "
                    "gate_measure_summary.json with a model beside it); nothing recovered")
            seen.add((t, u))
            out.append({"wiley_topic": t, "uri": u, "title": r.get("title"),
                        "sample": r.get("sample"), "path": r.get("path"),
                        "direction": r.get("direction"), "judge_reason": r.get("reason"),
                        "decided_by": f"gate-measure:{model}",
                        "provenance": {
                            "source": "wiley_gate_measure", "csv": os.path.abspath(csv_path),
                            "judge_model": model, "judge_model_identity": identity,
                            "judge_read": (r.get("judge_read") or "").strip() or DEFAULT_JUDGE_READ,
                            "article_topic": r.get("article_topic"), "sample": r.get("sample"),
                            "rejection_path": r.get("path"), "direction": r.get("direction"),
                            "judge_scenario": r.get("scenario"), "gate_score": r.get("gate_score")}})
    return out


async def run_recover(db, rows: list[dict], *, cadence: str, period_label: str,
                      decided_by: Optional[str], reason: str, apply: bool,
                      recover: Optional[Callable] = None, log=print) -> dict:
    """Recover each row, one at a time. A failure is recorded and the run
    goes on to the next row.

    A row from the gate CSV carries its own ``decided_by`` (the judge model)
    and ``provenance``; a typed ``decided_by`` is refused for such rows. A
    hand-picked row (no provenance) needs ``decided_by``."""
    from_csv = any(r.get("provenance") for r in rows)
    if from_csv and (decided_by or "").strip():
        raise ValueError("--decided-by is not accepted with --from-csv: the accept is recorded "
                         "under the judge model the CSV names")
    if any(not r.get("provenance") for r in rows) and not (decided_by or "").strip():
        raise ValueError("decided_by is required for an article recovered by hand")
    if apply and db is not None:
        check_period(db, cadence, period_label)      # before the first write
    if recover is None:
        from app.services.wiley_article_recovery import recover_article as recover
    report = {"apply": bool(apply), "cadence": cadence, "period_label": period_label,
              "decided_by": decided_by or sorted({r.get("decided_by") for r in rows if r.get("decided_by")}),
              "candidates": len(rows), "results": [], "by_status": {}}
    for r in rows:
        why = reason
        if r.get("judge_reason"):
            why = f"{reason} (judge: {r['judge_reason']})"[:1000]
        who = r.get("decided_by") if r.get("provenance") else decided_by
        entry = {"wiley_topic": r["wiley_topic"], "uri": r["uri"], "title": r.get("title"),
                 "decided_by": who}
        if not apply:
            entry["status"] = "would_recover"
        else:
            try:
                extra = {"provenance": r["provenance"]} if r.get("provenance") else {}
                out = await recover(db, r["uri"], r["wiley_topic"], cadence=cadence,
                                    period_label=period_label, decided_by=who, reason=why, **extra)
                entry.update(status=out.get("status"), admission_id=out.get("admission_id"),
                             steps=out.get("steps"))
            except Exception as exc:  # noqa: BLE001 - recorded per row
                entry.update(status="error", error=f"{type(exc).__name__}: {exc}"[:300])
        report["by_status"][entry["status"]] = report["by_status"].get(entry["status"], 0) + 1
        report["results"].append(entry)
        log(f"  {entry['status']:16} {r['wiley_topic'][:30]:30} {(r.get('title') or r['uri'])[:80]}")
    return report


# ── assess ─────────────────────────────────────────────────────────────────

def plan_assessment(db, topic: str, *, cadence: str, period_label: str) -> dict:
    """What an assess run would read and carry over, without running it."""
    from app.services import forecast_assessment_service as fas
    prev = db.facade.get_latest_forecast_assessment_by_topic(topic) or {}
    source = prev.get("topic") or topic
    display = (fas._load_deck_overlay(source) or {}).get("display_name")
    protocols = fas._wiley_protocols_for([topic, source, display], cadence, period_label)
    try:
        frozen = fas.protocol_window(protocols)
        window = [str(frozen[0]), str(frozen[1])] if frozen else None
    except ValueError as exc:
        window = f"error: {exc}"
    names = fas.deck_names_from_assessment(prev)
    scen = [{"title": n, "_deck_meta": {"deck_scenario_name": n}} for n in names.values()]
    return {"topic": topic, "previous_assessment": prev.get("id"), "run_id": prev.get("run_id"),
            "protocol_window": window,
            "deck_names": names, "protocol_scenarios": sorted((protocols or {}).keys()),
            "scenarios_without_challenge_protocol": fas.scenarios_without_challenge_protocol(
                scen, protocols),
            "carry_over_keys": sorted((fas.carry_over_from(prev).get("summary") or {}).keys()),
            "locked_keys": fas.carry_over_from(prev).get("summary_locked_keys")}


def _lock_topics(db, topic: str) -> list[str]:
    """The names the scheduled monitor may lock this topic under: the topic
    as given and the topic its live rows are filed under."""
    names = [topic]
    try:
        prev = db.facade.get_latest_forecast_assessment_by_topic(topic) or {}
        if prev.get("topic") and prev["topic"] not in names:
            names.append(prev["topic"])
    except Exception:  # noqa: BLE001 - the given name is still locked
        pass
    return names


def period_label_ok(cadence: str, period_label: str) -> bool:
    """True when the label has the shape the bundle gives that cadence."""
    import re
    if cadence == "quarterly":
        return bool(re.fullmatch(r"Q[1-4] \d{4}", period_label or ""))
    if cadence == "monthly":
        import calendar
        parts = (period_label or "").split(" ")
        return (len(parts) == 2 and parts[0] in calendar.month_name[1:]
                and parts[1].isdigit() and len(parts[1]) == 4)
    return False


def plan_adoption(db, topic: str, *, cadence: str, period_label: str, run_id: Optional[str] = None) -> dict:
    """What --adopt-new-forecast would do for a topic, without scoring."""
    from app.tasks import forecast_tracker_monitor as mon
    rid = run_id or mon.newer_forecast_run(db, topic)
    if not rid:
        return {"topic": topic, "status": "current",
                "run_of_record": (db.facade.get_latest_forecast_assessment_by_topic(topic) or {}).get("run_id")}
    try:
        plan = mon.adoption_plan(db, topic, rid, cadence=cadence, period_label=period_label)
    except mon.AdoptionRefused as exc:
        return {"topic": topic, "status": "refused", "run_id": rid, "error": str(exc)}
    out = {k: v for k, v in plan.items() if k != "protocols"}
    out["window"] = [str(plan["window"][0]), str(plan["window"][1])]
    out["status"] = "would_adopt"
    return out


def _adopt_callable(run_id: Optional[str] = None) -> Callable:
    """An ``assess`` stand-in for run_assess that adopts the new forecast.
    run_assess already holds the topic lock, so the adoption takes none."""
    async def _adopt(topic, window, *, cadence, period_label, allow_overlay_fallback=False,
                     progress_callback=None, **_extra):
        from app.tasks import forecast_tracker_monitor as mon
        return await mon.adopt_new_forecast(topic, run_id, cadence=cadence, period_label=period_label,
                                            adopted_by="cli:wiley_recover_and_assess",
                                            progress_callback=progress_callback, take_lock=False)
    return _adopt


async def run_assess(db, topics: list[str], *, window: Optional[tuple], cadence: str, period_label: str,
                     apply: bool, allow_overlay_fallback: bool = False,
                     assess: Optional[Callable] = None, log=print,
                     gate_measure: Optional[dict] = None, lock_factory: Optional[Callable] = None,
                     adopt: bool = False, adopt_run_id: Optional[str] = None) -> dict:
    """Plan, or with ``apply`` run, the Wiley pair for each topic. Each run
    holds the topic's advisory lock, the one the scheduled monitor takes
    (``forecast_tracker_monitor._TopicLock``). A topic whose lock is held
    elsewhere is reported ``busy`` and skipped; one whose lock cannot be
    read is an error. Nothing is scored unlocked. With ``adopt`` the topic's
    newer forecast is adopted instead (``_adopt_callable``)."""
    from app.services import forecast_assessment_service as fas
    if adopt and assess is None:
        assess = _adopt_callable(adopt_run_id)
    assess = assess or fas.assess_pair_for_wiley
    if lock_factory is None:
        from app.tasks.forecast_tracker_monitor import _TopicLock as lock_factory
    report = {"apply": bool(apply), "topics": {},
              "window": [str(window[0]), str(window[1])] if window else "from the evidence protocols"}
    for t in topics:
        if not apply:
            report["topics"][t] = (plan_adoption(db, t, cadence=cadence, period_label=period_label,
                                                 run_id=adopt_run_id) if adopt else
                                   plan_assessment(db, t, cadence=cadence, period_label=period_label))
            log(f"  plan {t}: {json.dumps(report['topics'][t], default=str)[:400]}")
            continue
        extra = {"gate_measure": gate_measure} if gate_measure else {}
        held: list = []
        try:
            for name in _lock_topics(db, t):
                lock = lock_factory(name)
                if not lock.acquire():
                    report["topics"][t] = {"status": "busy",
                                           "error": f"another process holds the assessment lock for {name!r}"}
                    break
                held.append(lock)
            else:
                out = await assess(t, window, cadence=cadence, period_label=period_label,
                                   allow_overlay_fallback=allow_overlay_fallback,
                                   progress_callback=lambda pct, msg, _t=t: log(f"  [{_t[:24]}] {pct:3}% {msg}"),
                                   **extra)
                report["topics"][t] = {**out, "status": "done" if not adopt else (out or {}).get("status", "done")}
        except Exception as exc:  # noqa: BLE001 - recorded per topic
            report["topics"][t] = {"status": "error", "error": f"{type(exc).__name__}: {exc}"[:600]}
        finally:
            for lock in reversed(held):
                lock.release()
        log(f"  {t}: {report['topics'][t].get('status')}")
    return report


# ── CLI ────────────────────────────────────────────────────────────────────

def main(argv=None) -> int:
    # The usage ledger is installed by the web app's startup only; a script
    # must install it itself or its model spend is never recorded.
    try:
        from app.services.llm_usage_logger import install as _install_llm_ledger
        _install_llm_ledger()
    except Exception:  # noqa: BLE001
        pass
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--db", help="database name; overrides DB_NAME from .env")
    ap.add_argument("--json", help="write the report here")
    sub = ap.add_subparsers(dest="cmd", required=True)

    r = sub.add_parser("recover", help="record accepts for wrongly rejected articles")
    r.add_argument("--cadence", required=True)
    r.add_argument("--period", required=True, help='period label as the bundle has it, e.g. "Q4 2026"')
    r.add_argument("--decided-by", help="with --uri: who decided, e.g. hand:oliver. Refused with "
                   "--from-csv, where the CSV's judge model is recorded")
    r.add_argument("--reason", required=True, help="why the articles are accepted")
    src = r.add_mutually_exclusive_group(required=True)
    src.add_argument("--from-csv", help="gate_measure.csv from scripts/wiley_gate_measure.py")
    src.add_argument("--uri", help="one article URL (needs --wiley-topic)")
    r.add_argument("--wiley-topic", help="the Wiley topic the article is accepted for")
    r.add_argument("--topics", nargs="*", help="with --from-csv: only these Wiley topics")
    r.add_argument("--apply", action="store_true", help="write (default: list only)")

    a = sub.add_parser("assess", help="run the full-window assessment for the bundle")
    a.add_argument("--cadence", required=True)
    a.add_argument("--period", required=True, help='period label as the bundle has it, e.g. "Q4 2026"')
    a.add_argument("--start", help="window start, YYYY-MM-DD; must equal the protocol window (default: it)")
    a.add_argument("--as-of", help="window end, YYYY-MM-DD; must equal the protocol window (default: it)")
    a.add_argument("--topics", nargs="+", required=True)
    a.add_argument("--allow-overlay-fallback", action="store_true",
                   help="run scenarios with no protocol challenge condition on the overlay text")
    a.add_argument("--gate-measure", help="gate_measure_summary.json from scripts/wiley_gate_measure.py")
    a.add_argument("--adopt-new-forecast", action="store_true",
                   help="make each topic's newer forecast run its forecast of record for this period "
                        "(no carry-over), instead of re-assessing the run of record")
    a.add_argument("--run-id", help="with --adopt-new-forecast: the forecast run to adopt (default: the newest)")
    a.add_argument("--apply", action="store_true", help="run and write (default: plan only)")
    args = ap.parse_args(argv)
    adopting = args.cmd == "assess" and args.adopt_new_forecast

    from dotenv import load_dotenv
    load_dotenv(os.path.join(ROOT, ".env"))
    if args.db:
        os.environ["DB_NAME"] = args.db
    from app.database import get_database_instance
    db = get_database_instance()
    try:
        check_period(db, args.cadence, args.period)
    except UnknownPeriod as exc:
        # A new forecast is adopted for a period that has no protocols or
        # bundle yet; its label must still have the bundle's shape.
        if not (adopting and period_label_ok(args.cadence, args.period)):
            print(f"Stopped before any write: {exc}", file=sys.stderr)
            return 2
    except PeriodReadError as exc:
        print(f"Stopped before any write: {exc}", file=sys.stderr)
        return 2
    # The same period lock the weekly evidence job, a build and the
    # assessment CLI hold: this script writes events and assessments too.
    from app.tasks.wiley_evidence_monitor import period_lock
    with period_lock(args.cadence, args.period) as held:
        if not held:
            print(f"Stopped before any write: another runner holds the {args.cadence} {args.period} "
                  "evidence lock; try again when it is done", file=sys.stderr)
            return 2
        return _run_locked(args, ap, db)


def _run_locked(args, ap, db) -> int:

    if args.cmd == "recover":
        if args.uri:
            if not args.wiley_topic:
                ap.error("--uri needs --wiley-topic")
            if not (args.decided_by or "").strip():
                ap.error("--uri needs --decided-by")
            rows = [{"wiley_topic": args.wiley_topic, "uri": args.uri}]
        else:
            if args.decided_by:
                ap.error("--decided-by is not accepted with --from-csv: the CSV's judge model is recorded")
            try:
                rows = load_recovery_rows(args.from_csv, args.topics)
            except UnknownJudge as exc:
                print(f"Stopped before any write: {exc}", file=sys.stderr)
                return 2
        print(f"{len(rows)} article(s) to recover for {args.cadence} {args.period}")
        report = asyncio.run(run_recover(db, rows, cadence=args.cadence, period_label=args.period,
                                         decided_by=args.decided_by, reason=args.reason,
                                         apply=args.apply))
        bad = recover_failures(report)
    else:
        window = None
        if args.start or args.as_of:
            from app.services.wiley_evidence_window import parse_day
            start, as_of = parse_day(args.start), parse_day(args.as_of)
            if not start or not as_of or as_of < start:
                ap.error("--start and --as-of go together, as dates with start <= as-of")
            window = (start, as_of)
        gate_measure = None
        if args.gate_measure:
            with open(args.gate_measure, encoding="utf-8") as fh:
                gate_measure = json.load(fh)
        report = asyncio.run(run_assess(db, args.topics, window=window, cadence=args.cadence,
                                        period_label=args.period, apply=args.apply,
                                        allow_overlay_fallback=args.allow_overlay_fallback,
                                        gate_measure=gate_measure, adopt=args.adopt_new_forecast,
                                        adopt_run_id=args.run_id))
        bad = sum(1 for v in report["topics"].values() if v.get("status") in ("error", "busy", "refused"))
    if not args.apply:
        print("\nNothing written. Re-run with --apply.")
    print(json.dumps({k: v for k, v in report.items() if k != "results"}, indent=2, default=str)[:4000])
    if args.json:
        with open(args.json, "w", encoding="utf-8") as fh:
            json.dump(report, fh, indent=2, default=str)
        print(f"Wrote {args.json}")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
