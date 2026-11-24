#!/usr/bin/env python3
"""Run the assessment controller for one Wiley scenario, or replay a run.

A run researches the scenario (support, challenge and discovery lanes),
captures source text, pins an evidence pack, writes and checks the argument,
repairs it at most twice, and ends ready, qualified or blocked. It writes to
the database of the site whose .env is loaded, so run it from that site's
tree. It never stops to ask anything.

--replay rebuilds a stored run's evidence pack from its recorded inputs and
re-runs the checks on its recorded model responses. It makes no network call
and writes nothing; it prints whether the evidence hash, the counts and the
terminal state match.

Usage:
    python scripts/wiley_assess_scenario.py --cadence quarterly --period "Q4 2026" \\
        --topic "Quantum Advantage" --scenario "Logical Qubit Transition Reshapes Roadmaps" \\
        --budget-file budget.json
    python scripts/wiley_assess_scenario.py --replay RUN_ID

budget.json overrides any of the controller's DEFAULT_BUDGET keys, e.g.
    {"model_calls": 8, "fetches": 20, "queries_per_lane": {"newsfirehose": 4, "brightdata": 0}}

Exit codes: 0 the run finished and its record was written to the bundle
payload; 1 the run did not finish (or a replay did not match); 2 the record
was not written (for example, no forecast_bundle_synthesis row); 3 an analyst
lock (locked_keys) covers the record, so it was not written (a lock found
before the run starts means nothing was researched or assessed).
"""
import argparse
import asyncio
import json
import logging
import os
import sys

_TREE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _TREE)
# The deck overlays are read from a relative path (see wiley_evidence_run.py).
os.chdir(_TREE)

from app.services import wiley_assessment_controller as wac  # noqa: E402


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
    ap.add_argument("--period", help='period label, e.g. "Q4 2026"')
    ap.add_argument("--topic", help="Wiley display topic")
    ap.add_argument("--scenario", help="scenario name (or key) as the protocol stores it")
    ap.add_argument("--budget-file", help="JSON file of budget overrides")
    ap.add_argument("--replay", metavar="RUN_ID", help="replay a stored run with no network")
    ap.add_argument("--confirm-budget", type=float, metavar="USD",
                    help="the spend cap this assessment may reach (measured $2.56 to $6.38 per scenario); "
                         "required to start (or WILEY_RUN_BUDGET_USD); the run stops itself when the ledger passes it")
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

    if args.replay:
        out = asyncio.run(wac.replay_run(args.replay))
        print(json.dumps(out, indent=2, default=str))
        return 0 if wac.replay_ok(out) else 1

    if not (args.period and args.topic and args.scenario):
        ap.error("--period, --topic and --scenario are required unless --replay is given")
    budget = None
    if args.budget_file:
        with open(args.budget_file) as fh:
            budget = json.load(fh)
    from app.services import wiley_run_budget as wrb
    cap = wrb.confirmed_cap(args.confirm_budget)
    if cap is None:
        print("not run: no budget confirmed; pass --confirm-budget <USD> (measured $2.56 to $6.38 per scenario) "
              "or set WILEY_RUN_BUDGET_USD", file=sys.stderr)
        return 2
    from app.services.llm_usage_logger import process_spend_reader
    watch = wrb.BudgetWatch(cap, process_spend_reader(), interval_s=30,
                            on_cap=lambda spent: print(f"STOPPED: spend ${spent:,.2f} passed the confirmed budget "
                                                       f"of ${cap:,.2f}", file=sys.stderr)).start()
    try:
        out = asyncio.run(wac.assess_scenario(args.cadence, args.period, args.topic, args.scenario, budget=budget))
    finally:
        watch.stop()
    print(f"spend this run: ${watch.last_spend:,.2f} of the ${cap:,.2f} cap", file=sys.stderr)
    pub = out.pop("publication", None) or {}
    print(json.dumps(out, indent=2, default=str))
    print(f"\npublication: scenario_assessments[{pub.get('topic')!r}][{pub.get('scenario_key')!r}] "
          f"assessment_version={pub.get('assessment_version')} state={pub.get('terminal_state')} "
          f"status={out.get('publication_status')}")
    if out.get("terminal_state") is None and out.get("publication_status") == "locked":
        # An analyst lock covers the record, so the run was not started.
        print(out.get("publication_note") or "not run: the record is locked", file=sys.stderr)
        return 3
    if out.get("terminal_state") not in wac.TERMINAL_STATES:
        return 1
    if out.get("publication_note"):
        # The run finished but its record did not reach the bundle payload.
        print(out["publication_note"], file=sys.stderr)
        return 3 if out.get("publication_status") == "locked" else 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
