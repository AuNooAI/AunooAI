"""A stated budget before a paid Wiley run, and a hard cap during it.

21 Oct 2026: the first six-topic evidence run on wileytest spent $87 before
anyone saw a number, $77 of it reading sister topics a design rule had
attached. Two rules follow, in code rather than in memory:

- ``estimate_run`` turns the run's measured inputs (articles to read, scenarios,
  events to judge) into a dollar figure from measured rates, so the number is
  printed before the run and a run refuses to start without a confirmed cap.
- ``BudgetWatch`` reads the usage ledger during the run and stops the process
  when the spend passes the confirmed cap, marking the running stage failed
  with the reason, so a resume cannot go on silently.

Rates are the pilot's and the first wileytest run's, per unit, and are kept
here so a later measurement replaces them in one place.
"""
from __future__ import annotations

import logging
import math
import os
import signal
import threading
from datetime import datetime, timezone
from typing import Callable, Dict, Optional

logger = logging.getLogger(__name__)

# Measured 19-21 Oct 2026 (Kimi K2.5 reader, Opus 5 judges and verifier,
# Sonnet 5.5 writers, Jev screening). USD per unit.
RATES: Dict[str, float] = {
    "read_article": 77.29 / 58463,        # wileytest, 58,463 articles, $77.29
    "retrieval_scenario": 1.0,            # protocols + screening, about $1 per scenario
    "judge_event": 25.0 / 3000,           # pilot judges, about $25 per 3,000 events
    "assess_scenario": 5.0,               # pilot, $2.56 to $6.38 per scenario
    "build": 10.0,
}


def estimate_run(*, articles: int = 0, scenarios: int = 0, events: int = 0,
                 assessments: int = 0, build: bool = False, rates: Optional[Dict[str, float]] = None) -> dict:
    """Expected USD by part, from the counts the run would process."""
    r = {**RATES, **(rates or {})}
    parts = {
        "reading": round(articles * r["read_article"], 2),
        "retrieval": round(scenarios * r["retrieval_scenario"], 2),
        "judges": round(events * r["judge_event"], 2),
        "assessments": round(assessments * r["assess_scenario"], 2),
        "build": round(r["build"], 2) if build else 0.0,
    }
    return {"parts": parts, "total": round(sum(parts.values()), 2),
            "inputs": {"articles": articles, "scenarios": scenarios, "events": events,
                       "assessments": assessments, "build": build}}


def format_estimate(est: dict) -> str:
    i = est["inputs"]
    lines = [f"articles to read: {i['articles']:,}  scenarios: {i['scenarios']}  events to judge: {i['events']:,}"
             f"  assessments: {i['assessments']}  build: {'yes' if i['build'] else 'no'}"]
    for k, v in est["parts"].items():
        if v:
            lines.append(f"  {k:<12} ${v:,.2f}")
    lines.append(f"  expected total ${est['total']:,.2f} (measured rates, 19-21 Oct 2026)")
    return "\n".join(lines)


def over_cap(spend: float, cap: float) -> bool:
    return cap > 0 and float(spend) > float(cap)


def confirmed_cap(cli_value: Optional[float]) -> Optional[float]:
    """The cap a run may start with: the --confirm-budget value, else
    WILEY_RUN_BUDGET_USD, else None (the run must not start)."""
    try:
        value = cli_value if cli_value is not None else os.getenv("WILEY_RUN_BUDGET_USD")
        cap = float(value) if value is not None else None
        return cap if cap is not None and math.isfinite(cap) and cap > 0 else None
    except (TypeError, ValueError):
        return None


class BudgetWatch:
    """Reads the ledger every ``interval_s`` seconds from ``since`` and, when
    the spend passes ``cap``, calls ``on_cap(spend)`` and sends the process
    SIGTERM. ``spend_fn(since)`` is the ledger read (llm_usage_logger.spend_since)."""

    def __init__(self, cap: float, spend_fn: Callable[[datetime], float], *, since: Optional[datetime] = None,
                 interval_s: int = 60, on_cap: Optional[Callable[[float], None]] = None, kill: bool = True):
        self.cap, self.spend_fn, self.interval_s, self.on_cap, self.kill = float(cap), spend_fn, interval_s, on_cap, kill
        self.since = since or datetime.now(timezone.utc)
        self.last_spend = 0.0
        self.tripped = False
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def check(self) -> bool:
        """One read; True when the cap was passed (and acted on)."""
        try:
            self.last_spend = float(self.spend_fn(self.since))
        except Exception as e:  # noqa: BLE001
            logger.warning("budget watch: ledger not read: %s", e)
            return False
        if over_cap(self.last_spend, self.cap) and not self.tripped:
            self.tripped = True
            logger.error("budget watch: spend $%.2f passed the confirmed cap of $%.2f; stopping the run",
                         self.last_spend, self.cap)
            if self.on_cap:
                try:
                    self.on_cap(self.last_spend)
                except Exception as e:  # noqa: BLE001
                    logger.warning("budget watch: on_cap failed: %s", e)
            if self.kill:
                os.kill(os.getpid(), signal.SIGTERM)
            return True
        return False

    def _run(self):
        while not self._stop.wait(self.interval_s):
            if self.check():
                return

    def start(self):
        self._thread = threading.Thread(target=self._run, name="wiley-budget-watch", daemon=True)
        self._thread.start()
        return self

    def stop(self):
        self._stop.set()
