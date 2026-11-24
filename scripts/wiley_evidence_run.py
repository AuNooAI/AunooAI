#!/usr/bin/env python3
"""Run the Wiley evidence job: protocols, reject embedding, extraction,
directed retrieval, judges and coverage, in that order.

A run's topics are fixed when it starts. Run again with no --topics to
resume it; a different --topics list needs --new-run.

Each stage is recorded in the bundle payload (section ``evidence_run``)
before and after it runs. Running the command again after a crash or a
restart skips the stages already done and starts at the first one that did
not finish. A failed stage stops the job; fix the cause and run it again.

The job writes to the database of the site whose .env is loaded. Run it from
that site's tree.

The run holds the period's advisory lock (the same one the weekly monitor
takes), so it never runs beside the monitor or another hand run of the same
period. If the lock is held the command prints so and exits with code 2.

Usage:
    python scripts/wiley_evidence_run.py --period "Q4 2026"                 # run or resume
    python scripts/wiley_evidence_run.py --period "Q4 2026" --status        # show progress only
    python scripts/wiley_evidence_run.py --period "Q4 2026" --new-run --topics "Quantum Advantage"
    python scripts/wiley_evidence_run.py --period "Q4 2026" --stages retrieval --force
    python scripts/wiley_evidence_run.py --period "Q4 2026" --new-run       # fresh run id, search again
    python scripts/wiley_evidence_run.py --period "Q4 2026" --budget '{"newsfirehose": 4, "brightdata": 0}'
"""
import argparse
import asyncio
import json
import logging
import os
import sys
from datetime import date

_TREE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _TREE)
# The deck overlays (data/wiley_horizons) map a bundle display name such as
# "Scientific Publishing" to its assessment topic, and they are read from a
# relative path. From any other directory that lookup finds nothing and the
# topic gets no protocol.
os.chdir(_TREE)

from app.services import wiley_evidence_search as wes  # noqa: E402


def _status(state: dict) -> str:
    retro = state.get("retrospective")
    label = "per query, by when it ran" if retro is None else retro
    topics = state.get("topics")
    lines = [f"run_id {state.get('run_id')}  (retrospective: {label})",
             f"  topics: {', '.join(topics) if topics else 'all topics'}"]
    for name in wes.STAGES:
        st = (state.get("stages") or {}).get(name) or {}
        line = f"  {name:<14} {st.get('status', 'pending'):<8} {st.get('finished_at') or st.get('started_at') or ''}"
        if st.get("error"):
            line += f"\n      error: {st['error'][:300]}"
        lines.append(line)
    return "\n".join(lines)


def main() -> int:
    # The usage ledger is installed by the web app's startup only; a script
    # must install it itself or its model spend is never recorded.
    try:
        from app.services.llm_usage_logger import install as _install_llm_ledger
        _install_llm_ledger()
    except Exception:  # noqa: BLE001
        pass
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--cadence", default="quarterly")
    ap.add_argument("--period", required=True, help='period label, e.g. "Q4 2026"')
    ap.add_argument("--topics", nargs="*", help="Wiley display topics (default: the bundle's topics)")
    ap.add_argument("--stages", help=f"comma-separated subset of: {','.join(wes.STAGES)}")
    ap.add_argument("--force", action="store_true", help="re-run the named stages even if done")
    ap.add_argument("--new-run", action="store_true", help="start a fresh run id")
    ap.add_argument("--as-of", help="evidence window end (YYYY-MM-DD); a date later than the stored protocols' moves their "
                    "window forward (new protocol version, no model call); on a resume whose later stages "
                    "are done on the old window it is refused: use --new-run")
    ap.add_argument("--budget", help="JSON of queries per scenario per intent per provider")
    ap.add_argument("--status", action="store_true", help="print the job's progress and exit")
    ap.add_argument("--estimate", action="store_true",
                    help="print what the run would read, search and judge, with the expected cost, and exit")
    ap.add_argument("--confirm-budget", type=float, metavar="USD",
                    help="the spend cap this run may reach; required to start (or WILEY_RUN_BUDGET_USD); "
                         "the run stops itself when the ledger passes it")
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

    store = wes.DbStore()
    if args.status:
        state = (store.payload(args.cadence, args.period) or {}).get("evidence_run") or {}
        print(_status(state) if state else "no evidence run recorded for this period")
        return 0
    stages = [s.strip() for s in args.stages.split(",")] if args.stages else None
    budget = json.loads(args.budget) if args.budget else None
    as_of = date.fromisoformat(args.as_of) if args.as_of else None
    from app.services import wiley_run_budget as wrb
    if args.estimate:
        print(wrb.format_estimate(_estimate(args.cadence, args.period, args.topics or None, stages)))
        return 0
    cap = wrb.confirmed_cap(args.confirm_budget)
    if cap is None:
        print("not run: no budget confirmed. Run with --estimate to see the expected cost, then "
              "--confirm-budget <USD> (or WILEY_RUN_BUDGET_USD); the run stops itself at that figure.",
              file=sys.stderr)
        return 2
    print(f"budget cap ${cap:,.2f}; the run stops itself when the ledger passes it")
    from app.tasks.wiley_evidence_monitor import period_lock
    # period_lock, not a bare PeriodLock: anything inside this run that takes
    # the lock again (the controller, say) nests instead of refusing itself.
    # One topic named: a topic-scoped lock, so other topics' runs go on
    # beside this one (20 Oct 2026); several or none: the period-wide lock.
    one_topic = args.topics[0] if args.topics and len(args.topics) == 1 else None
    with period_lock(args.cadence, args.period, one_topic) as held:
        if not held:
            print(f"not run: a run of {args.cadence} {args.period}{' / ' + one_topic if one_topic else ''} is in "
                  "progress (the weekly monitor or another hand run holds the lock); try again when it ends",
                  file=sys.stderr)
            return 2
        from app.services.llm_usage_logger import process_spend_reader

        def _on_cap(spent):
            # The running stage is marked failed with the reason, so a
            # resume refuses to go on until a new cap is confirmed.
            try:
                st = (store.payload(args.cadence, args.period) or {}).get("evidence_run") or {}
                for name, rec in (st.get("stages") or {}).items():
                    if isinstance(rec, dict) and rec.get("status") == "running":
                        rec.update({"status": "failed", "error": f"stopped: spend ${spent:,.2f} passed the "
                                                                  f"confirmed budget of ${cap:,.2f}"})
                store.set_payload_section(args.cadence, args.period, "evidence_run", st)
            except Exception as e:  # noqa: BLE001
                print(f"budget stop: state not written: {e}", file=sys.stderr)
            print(f"STOPPED: spend ${spent:,.2f} passed the confirmed budget of ${cap:,.2f}", file=sys.stderr)
        watch = wrb.BudgetWatch(cap, process_spend_reader(), on_cap=_on_cap).start()
        try:
            state = asyncio.run(wes.run_evidence_job(args.cadence, args.period, topics=args.topics or None,
                                                     stages=stages, force=args.force, as_of=as_of, budget=budget,
                                                     store=store, new_run=args.new_run))
        except ValueError as e:
            # A topic list other than the run's own, or an unknown stage.
            print(f"not run: {e}", file=sys.stderr)
            return 2
        finally:
            watch.stop()
    print(_status(state))
    print(f"spend this run: ${watch.last_spend:,.2f} of the ${cap:,.2f} cap")
    failed = [n for n, st in (state.get("stages") or {}).items() if st.get("status") == "failed"]
    return 1 if failed else 0


def _estimate(cadence: str, period: str, topics, stages) -> dict:
    """Counts the run would process, read now: own-topic window articles per
    topic, scenarios from the protocols, events in the period."""
    from app.database import get_database_instance
    from app.services import wiley_run_budget as wrb
    from app.services.wiley_event_extraction import _MIN_ALIGNMENT
    from app.services.report_corpus import _source_topics_for
    db = get_database_instance()
    synth = db.facade.get_forecast_bundle_synthesis(cadence, period) or {}
    names = topics or [t.get("topic") if isinstance(t, dict) else t for t in (synth.get("topics") or [])]
    protocols = wes.latest_protocols(cadence, period) or {}
    wanted = [s for s in wes.STAGES if not stages or s in stages]
    articles = scenarios = 0
    win = None
    for t in names:
        tprot = protocols.get(t) or {}
        scenarios += len(tprot)
        for p in tprot.values():
            w = p.get("window") if isinstance(p, dict) else None
            if isinstance(w, dict) and w.get("start") and w.get("as_of"):
                win = (str(w["start"])[:10], str(w["as_of"])[:10])
                break
        if "extraction" in wanted and win:
            try:
                src = _source_topics_for(db, t) or [t]
            except Exception:  # noqa: BLE001
                src = [t]
            articles += len(db.facade.list_window_articles(src, win[0], win[1], min_alignment=_MIN_ALIGNMENT) or [])
    events = len(db.facade.list_extracted_events(cadence=cadence, period_label=period) or []) if "judges" in wanted else 0
    return wrb.estimate_run(articles=articles if "extraction" in wanted else 0,
                            scenarios=scenarios if "retrieval" in wanted else 0, events=events)


if __name__ == "__main__":
    sys.exit(main())
