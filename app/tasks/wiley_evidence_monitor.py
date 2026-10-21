"""Weekly evidence job for every active Wiley forecast period (plan Step 9.1-9.2).

A forecast is monitored from the day it is made until the next one replaces
it. Each fresh weekly run, for every active period:

1. moves the end of each stored protocol's evidence window to today. It writes
   a new protocol version that changes only ``window.as_of``: the start stays
   the forecast date and the conditions stay as they are. Every stage (search,
   extraction, judges, coverage, the export gates) reads the window from the
   stored protocol, so this is what makes the run see articles published since
   the last one. A search that runs on or before ``window.as_of`` is labelled
   live, so the weekly searches are live monitoring;
2. runs the checkpointed evidence job with as_of = today. Its protocols stage
   writes a protocol for any scenario that has none, so a new quarter starts
   on its own. ``retrospective=None`` lets the job label each search.

Before the job, in the same task and under the same period lock, the condition
keywords (plan Step 9.4, ``wiley_condition_collection``) are swept and then
synced. The sweep screens what they collected and admits it, so this run's
extraction reads it; sweeping first screens a replaced keyword's hits before
the sync deactivates its row. Either one reporting errors fails the period.
A period that leaves the active list has its condition keywords retired once
a newer period of its cadence is active.

An active period is the newest bundle of each forecast cadence (quarterly by
default) that names topics and already has evidence protocols in
``wiley_evidence_protocols``. A site with no such table, or a bundle with no
protocol yet, is not monitored: the protocols come from the bundle build's
assessment controller or a hand run of ``scripts/wiley_evidence_run.py``,
and this task only keeps them current. A row with no topics is skipped, because saving
a payload section for a period with no bundle inserts one (a mistyped hand
run, say), and it must not hide the real bundle. Its topics are the
forecasts of record. A topic archived in
``forecast_topic_metadata`` is left out, and so is a topic with no forecast
assessment (it would fail the protocols stage for every other topic).
Forecasts are never re-run here.

The job keeps its progress in payload ``evidence_run``. After a restart the
monitor resumes the unfinished run under the same run id and the as_of it
started with (``evidence_run.as_of`` if stored, else the newest window end
of the run's protocols, else the run's start day). A run older than
the interval is replaced by a fresh one. Payload ``evidence_runs`` keeps a
short summary of every run, so a fresh run does not erase the last one.

The monitor and ``scripts/wiley_evidence_run.py`` hold a Postgres advisory
lock on (cadence, period) for the whole run (``PeriodLock``), and each skips
a period whose lock someone else holds. The scenario assessment controller
takes the same lock per scenario, and ``wiley_recover_and_assess.py`` takes
it for its whole run, so every hand run shows as a held lock. A stage left
"running" while nobody holds the lock (and no build runs) is an orphan, and
the monitor resumes it.

``period_lock`` is re-entrant within one run (a ContextVar records what the
run holds), so a bundle build can hold it around its whole evidence and
assessment part while the controller takes it again per scenario. The
editor's "Regenerate events" runs inside the lock too. The build holds the
lock only around its assessments, so the monitor also skips a period while
a bundle build of its cadence (task ``wiley_bundle:<cadence>``) or a stage
regeneration of the period (``regen_brief_stage:<cadence>:<period>:...``)
is pending or running in the task manager (``build_tasks_running``). A
build started some other way, with no task-manager task, is not seen.

Each period's job runs as a task-manager task, so ``restart_when_quiet.sh``
sees it as a running job. A failed stage marks that task failed and is logged
at ERROR. A run cut short by shutdown is logged at INFO and resumes later.
A pass that finds bundles but no active period logs a WARNING and sets
``last_error``.

Env:
* ``WILEY_EVIDENCE_MONITOR_ENABLED`` (default on; "0"/"false"/"off" turns it
  off). A site with no quarterly bundle that has evidence protocols finds no
  period, so it makes no calls there.
* ``WILEY_EVIDENCE_MONITOR_INTERVAL_DAYS`` (default 7): gap between fresh runs
* ``WILEY_EVIDENCE_MONITOR_CHECK_INTERVAL_SEC`` (default 21600): how often to look
* ``WILEY_EVIDENCE_MONITOR_MAX_ATTEMPTS`` (default 3): retries of a failed
  stage before waiting for the next fresh run
* ``WILEY_EVIDENCE_MONITOR_CADENCES`` (default "quarterly")
* ``WILEY_CONDITION_KEYWORDS_ENABLED`` (default on where the
  ``wiley_condition_keywords`` table exists; "0" turns the condition
  keywords off and retires the active ones)
* ``WILEY_CONDITION_KEYWORDS_MAX`` (default 120): active condition keywords
  per site
"""
from __future__ import annotations

import asyncio
import inspect
import json
import logging
import contextvars
import os
import threading
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

DEFAULT_STAGES = ("protocols", "embed_rejects", "extraction", "retrieval", "judges", "coverage")
LOCK_NAMESPACE = "wiley_evidence_run"
RUN_HISTORY_KEEP = 200

# One pass at a time in this process, whoever calls run_once.
_RUN_LOCK = threading.Lock()

_status: Dict[str, Any] = {
    "enabled": False,
    "running": False,
    "last_check_time": None,
    "last_error": None,
    "last_results": [],
}


def get_task_status() -> dict:
    return dict(_status)


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, str(default)) or default)
    except ValueError:
        return default


def is_enabled() -> bool:
    """The env switch only. On by default, but a site runs nothing unless it
    has a quarterly bundle with evidence protocols (scan_periods)."""
    raw = (os.getenv("WILEY_EVIDENCE_MONITOR_ENABLED", "") or "").strip().lower()
    return raw not in ("0", "false", "no", "off")


def interval_days() -> int:
    return max(1, _env_int("WILEY_EVIDENCE_MONITOR_INTERVAL_DAYS", 7))


def check_interval_seconds() -> int:
    return max(60, _env_int("WILEY_EVIDENCE_MONITOR_CHECK_INTERVAL_SEC", 21600))


def max_attempts() -> int:
    return max(1, _env_int("WILEY_EVIDENCE_MONITOR_MAX_ATTEMPTS", 3))


def cadences() -> List[str]:
    raw = os.getenv("WILEY_EVIDENCE_MONITOR_CADENCES", "quarterly") or ""
    return [c.strip() for c in raw.split(",") if c.strip()]


def _aware(v) -> Optional[datetime]:
    """Timestamps arrive as aware, naive or ISO strings; return UTC-aware."""
    if v is None:
        return None
    if isinstance(v, str):
        try:
            v = datetime.fromisoformat(v.replace("Z", "+00:00"))
        except ValueError:
            return None
    if isinstance(v, date) and not isinstance(v, datetime):
        v = datetime(v.year, v.month, v.day)
    if not isinstance(v, datetime):
        return None
    return v if v.tzinfo else v.replace(tzinfo=timezone.utc)


def _day(v) -> Optional[date]:
    if isinstance(v, date) and not isinstance(v, datetime):
        return v
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, str) and len(v) >= 10:
        try:
            return date.fromisoformat(v[:10])
        except ValueError:
            return None
    return None


def _json(v, default=None):
    for _ in range(3):
        if isinstance(v, str):
            try:
                v = json.loads(v)
            except ValueError:
                return default
        else:
            break
    return default if v is None else v


def _topic_names(topics) -> List[str]:
    out = []
    for t in topics or []:
        name = t.get("topic") if isinstance(t, dict) else t
        if name and name not in out:
            out.append(name)
    return out


# ---------------------------------------------------------------------------
# Which periods are active
# ---------------------------------------------------------------------------

def active_periods(rows: List[dict], is_archived: Callable[[str], bool],
                   wanted_cadences: Optional[List[str]] = None,
                   problems: Optional[List[str]] = None) -> List[dict]:
    """The newest bundle with topics of each cadence, minus archived topics.

    A topic dropped from the newest bundle of its cadence is no longer a
    forecast of record, so an older bundle is never revived for it. Rows with
    no topics are skipped. A cadence that has bundles but ends with no active
    period is logged at WARNING and added to ``problems``."""
    wanted = wanted_cadences if wanted_cadences is not None else cadences()
    newest: Dict[str, dict] = {}
    empty: Dict[str, List[str]] = {}
    floor = datetime.min.replace(tzinfo=timezone.utc)
    for r in rows:
        cad = r.get("cadence")
        if cad not in wanted:
            continue
        if not _topic_names(_json(r.get("topics"), [])):
            empty.setdefault(cad, []).append(str(r.get("period_label")))
            continue
        cur = newest.get(cad)
        if cur is None or (_aware(r.get("created_at")) or floor) > (_aware(cur.get("created_at")) or floor):
            newest[cad] = r

    def problem(msg: str) -> None:
        logger.warning("wiley evidence monitor: %s", msg)
        if problems is not None:
            problems.append(msg)

    out = []
    for cad in wanted:
        r = newest.get(cad)
        if not r:
            if empty.get(cad):
                problem(f"no {cad} bundle has topics (empty: {', '.join(empty[cad])}); "
                        f"no {cad} period is monitored")
            continue
        names = _topic_names(_json(r.get("topics"), []))
        kept = [t for t in names if not is_archived(t)]
        if not kept:
            problem(f"{cad} {r.get('period_label')}: every topic is archived; not monitored")
            continue
        out.append({"cadence": cad, "period_label": r["period_label"], "topics": kept,
                    "all_topics": kept == names})
    return out


def _archived_check(facade) -> Callable[[str], bool]:
    """A bundle names topics by display name; metadata may be keyed by the
    source topic. Archived under either name counts."""
    try:
        from app.services.forecast_assessment_service import source_topic_for_display_name
    except Exception:  # noqa: BLE001
        source_topic_for_display_name = None

    def check(name: str) -> bool:
        names = [name]
        if source_topic_for_display_name is not None:
            try:
                src = source_topic_for_display_name(name)
                if src and src != name:
                    names.append(src)
            except Exception:  # noqa: BLE001
                pass
        for n in names:
            try:
                if (facade.get_forecast_topic_metadata(n) or {}).get("status") == "archived":
                    return True
            except Exception as e:  # noqa: BLE001
                logger.warning("wiley evidence monitor: metadata lookup failed for %r: %s", n, e)
        return False
    return check


def periods_with_protocols(store) -> Optional[set]:
    """{(cadence, period_label)} that have at least one evidence protocol.
    None when the site has no wiley_evidence_protocols table (migration
    ev_003 not applied): then nothing is monitored."""
    ok = store._all("SELECT to_regclass('wiley_evidence_protocols') IS NOT NULL AS ok")
    if not (ok and ok[0].get("ok")):
        return None
    return {(r["cadence"], r["period_label"]) for r in store._all(
        "SELECT DISTINCT cadence, period_label FROM wiley_evidence_protocols")}


def scan_periods(store) -> Tuple[List[dict], int, List[str]]:
    """(active periods, bundle rows seen for the wanted cadences, problems).

    A period counts only when it already has evidence protocols. The weekly
    run keeps a forecast's evidence current; it does not start the evidence
    work on a site or a bundle nobody set it up for."""
    return _scan(store)[1:]


def _scan(store) -> Tuple[List[dict], List[dict], int, List[str]]:
    """(newest bundle of each cadence, those with protocols, rows, problems).
    The first list decides which periods were replaced: a newer bundle
    replaces the old period whether or not it has protocols yet."""
    rows = store._all(
        "SELECT cadence, period_label, topics, created_at FROM forecast_bundle_synthesis "
        "WHERE cadence = ANY(:c)", {"c": cadences()})
    problems: List[str] = []
    periods = active_periods(rows, _archived_check(store.db.facade), problems=problems)
    have = periods_with_protocols(store) if periods else set()
    kept = []
    for p in periods:
        if have is None or (p["cadence"], p["period_label"]) not in have:
            logger.info("wiley evidence monitor: %s %s has no evidence protocols%s; not monitored",
                        p["cadence"], p["period_label"],
                        " (no wiley_evidence_protocols table on this site)" if have is None else "")
            continue
        kept.append(p)
    return periods, kept, len(rows), problems


def load_active_periods(store) -> List[dict]:
    return scan_periods(store)[0]


# ---------------------------------------------------------------------------
# Who else is working on a period
# ---------------------------------------------------------------------------

class PeriodLock:
    """A Postgres session advisory lock on (cadence, period), held on its own
    connection for the whole run. Postgres frees it when that session ends,
    so a killed runner never leaves it behind. The same key works from any
    process: the hand-run script and the job can take it with this class."""

    def __init__(self, cadence: str, period_label: str, topic: Optional[str] = None):
        # A topic-scoped lock (20 Oct 2026): a shared lock on the period and
        # an exclusive one on the topic, so topics run side by side while a
        # period-wide runner (the build) still excludes them all and waits
        # for them. Five Quantum assessments took three hours one at a time
        # on the pilot; six topics' evidence jobs would take a day.
        self.period_key = f"{cadence}|{period_label}"
        self.topic = (topic or "").strip() or None
        self.key = f"{self.period_key}|{self.topic}" if self.topic else self.period_key
        self._engine = self._conn = None
        self.held = False

    def acquire(self) -> bool:
        """True when this session took the lock, False when another holds it.
        Raises when the database cannot be reached."""
        from sqlalchemy import create_engine, text
        from sqlalchemy.pool import NullPool
        from app.services.wiley_condition_collection import advisory_lock_url
        # The direct Postgres port: a lock taken through pgbouncer does not hold.
        self._engine = create_engine(advisory_lock_url(), poolclass=NullPool)
        self._conn = self._engine.connect()
        try:
            if self.topic:
                shared = bool(self._conn.execute(
                    text("SELECT pg_try_advisory_lock_shared(hashtext(:ns), hashtext(:k))"),
                    {"ns": LOCK_NAMESPACE, "k": self.period_key}).scalar())
                self.held = shared and bool(self._conn.execute(
                    text("SELECT pg_try_advisory_lock(hashtext(:ns), hashtext(:k))"),
                    {"ns": LOCK_NAMESPACE, "k": self.key}).scalar())
                if shared and not self.held:
                    self._conn.execute(text("SELECT pg_advisory_unlock_shared(hashtext(:ns), hashtext(:k))"),
                                       {"ns": LOCK_NAMESPACE, "k": self.period_key})
            else:
                self.held = bool(self._conn.execute(
                    text("SELECT pg_try_advisory_lock(hashtext(:ns), hashtext(:k))"),
                    {"ns": LOCK_NAMESPACE, "k": self.key}).scalar())
            # End the implicit transaction; a session lock outlives it.
            self._conn.commit()
        except Exception:
            self.release()
            raise
        if not self.held:
            self.release()
        return self.held

    def release(self) -> None:
        try:
            if self.held and self._conn is not None:
                from sqlalchemy import text
                self._conn.execute(text("SELECT pg_advisory_unlock(hashtext(:ns), hashtext(:k))"),
                                   {"ns": LOCK_NAMESPACE, "k": self.key})
                if self.topic:
                    self._conn.execute(text("SELECT pg_advisory_unlock_shared(hashtext(:ns), hashtext(:k))"),
                                       {"ns": LOCK_NAMESPACE, "k": self.period_key})
                self._conn.commit()
        except Exception as e:  # noqa: BLE001 — closing the session frees it anyway
            logger.warning("wiley evidence monitor: unlock of %s failed: %s", self.key, e)
        finally:
            self.held = False
            try:
                if self._conn is not None:
                    self._conn.close()
            finally:
                if self._engine is not None:
                    self._engine.dispose()
                self._conn = self._engine = None


# The (cadence, period) locks this logical run holds. A ContextVar, so a
# nested period_lock inside the same run (the bundle build around the
# controller's per-scenario lock) sees it, while a separate task (the
# monitor) does not: asyncio tasks and to_thread copy the context they
# were started from.
_HELD: "contextvars.ContextVar[frozenset]" = contextvars.ContextVar("wiley_period_locks_held",
                                                                   default=frozenset())


def period_lock_held_here(cadence: str, period_label: str) -> bool:
    """True when the calling run already holds this period's lock."""
    return f"{cadence}|{period_label}" in _HELD.get()


@contextmanager
def period_lock(cadence: str, period_label: str, topic: Optional[str] = None):
    """``with period_lock(c, p) as held:`` for any runner that searches or
    extracts on a period; ``period_lock(c, p, topic)`` for one that works
    on one topic only (a scenario assessment, a one-topic evidence job):
    topic runners share the period and exclude each other per topic, and
    a period-wide runner excludes them all. ``held`` is False when another
    runner has it. Re-entrant within one run: a nested call while this run
    holds the lock (or the period-wide lock, for a topic call) yields True
    without a second session (which would refuse itself).
    Raises when the database cannot be reached."""
    pkey = f"{cadence}|{period_label}"
    key = f"{pkey}|{topic.strip()}" if topic and topic.strip() else pkey
    if key in _HELD.get() or (key != pkey and pkey in _HELD.get()):
        yield True
        return
    lock = PeriodLock(cadence, period_label, topic) if key != pkey else PeriodLock(cadence, period_label)
    got = lock.acquire()
    token = _HELD.set(_HELD.get() | {key}) if got else None
    try:
        yield got
    finally:
        if got:
            try:
                _HELD.reset(token)
            except ValueError:
                # Exited in another context; drop the key there instead.
                _HELD.set(_HELD.get() - {key})
            lock.release()


def build_tasks_running(task_manager, cadence: str, period_label: str) -> List[str]:
    """Names of pending or running task-manager tasks that build this
    period's bundle: ``wiley_bundle:<cadence>`` (the build task names no
    period, so any build of the cadence counts) and
    ``regen_brief_stage:<cadence>:<period>:<stage>``. A monitor that moved
    the windows mid-build would make the build's final gates fail after
    every writer call was paid for."""
    if task_manager is None or not hasattr(task_manager, "list_tasks"):
        return []
    try:
        tasks = task_manager.list_tasks() or []
    except Exception as e:  # noqa: BLE001
        logger.warning("wiley evidence monitor: task list not read: %s", e)
        return []
    out = []
    for t in tasks:
        st = t.get("status") if isinstance(t, dict) else None
        st = getattr(st, "value", st)
        if st not in ("pending", "running"):
            continue
        name = str(t.get("name") or "")
        if name == f"wiley_bundle:{cadence}" or name.startswith(f"regen_brief_stage:{cadence}:{period_label}:"):
            out.append(name)
    return out


# ---------------------------------------------------------------------------
# Resume, start fresh, or wait
# ---------------------------------------------------------------------------

def decide(state: Optional[dict], *, now: datetime, interval: timedelta, attempts_cap: int,
           stages: Tuple[str, ...] = DEFAULT_STAGES,
           held_elsewhere: Optional[str] = None) -> Tuple[str, str]:
    """Return ("new" | "resume" | "skip", reason) for one period's job state.

    ``held_elsewhere`` names another live runner of this period, if any. With
    none, a stage still marked running was left by a stopped process and is
    resumed."""
    if held_elsewhere:
        return "skip", f"another runner is working on this period ({held_elsewhere})"
    if not state or not state.get("run_id"):
        return "new", "no evidence run yet"
    created = _aware(state.get("created_at"))
    st = state.get("stages") or {}
    order = tuple(state.get("order") or stages)
    unfinished = [s for s in order if (st.get(s) or {}).get("status") != "done"]
    old = created is None or now - created >= interval
    if not unfinished:
        return ("new", "last run finished and is due again") if old else ("skip", "ran recently")
    if old:
        return "new", f"unfinished run older than {interval.days}d is replaced"
    first = unfinished[0]
    info = st.get(first) or {}
    if info.get("status") == "failed" and int(info.get("attempts") or 0) >= attempts_cap:
        return "skip", f"stage {first} failed {info.get('attempts')} times; waiting for the next fresh run"
    if info.get("status") == "running":
        return "resume", f"resuming at stage {first}, left running by a stopped process"
    return "resume", f"resuming at stage {first}"


# ---------------------------------------------------------------------------
# Window, topics and run history
# ---------------------------------------------------------------------------

def advance_windows(store, cadence: str, period_label: str, topics: Optional[List[str]],
                    as_of: date, *, now: Optional[datetime] = None) -> List[dict]:
    """Move the window end of each protocol that ends before ``as_of``,
    through the evidence search's own advance_window (one rule, one
    created_by label). Done here, before the job, so the condition sweep
    and sync see the new window. ``now`` is unused; kept for callers."""
    ws = _evidence_api()
    out = []
    for r in store.protocols(cadence, period_label) or []:
        if topics and r.get("topic") not in topics:
            continue
        moved = ws.advance_window(store, cadence, period_label, r, as_of)
        if moved:
            out.append({"topic": r.get("topic"), "scenario_name": r.get("scenario_name"), **moved})
    return out


def resume_as_of(store, cadence: str, period_label: str, state: Optional[dict],
                 topics: Optional[List[str]], today: date) -> date:
    """The as_of an unfinished run started with. Stored ``as_of`` first; else
    the newest window end among the run's protocols (a new run moves them all
    to its as_of, a hand run writes new ones with its own); else the run's
    start day."""
    v = _day((state or {}).get("as_of"))
    if v:
        return v
    scope = (state or {}).get("topics") or topics
    ends = []
    try:
        for r in store.protocols(cadence, period_label) or []:
            if scope and r.get("topic") not in scope:
                continue
            w = (_json(r.get("protocol"), {}) or {}).get("window")
            d = _day(w.get("as_of")) if isinstance(w, dict) else None
            if d and d <= today:
                ends.append(d)
    except Exception as e:  # noqa: BLE001
        logger.warning("wiley evidence monitor: protocols of %s %s not read for as_of: %s",
                       cadence, period_label, e)
    if ends:
        return max(ends)
    return _day((state or {}).get("created_at")) or today


def runnable_topics(store, topics: List[str], inputs_fn: Optional[Callable]) -> Tuple[List[str], List[dict]]:
    """Split topics into those with a forecast to monitor and those without.

    A topic with no assessment scenarios or no forecast date fails the job's
    protocols stage, which would stop the search for every topic of the
    period. A lookup that raises keeps the topic, so the job reports it."""
    if inputs_fn is None:
        return list(topics), []
    keep, dropped = [], []
    for t in topics:
        try:
            inp = inputs_fn(store, t) or {}
        except Exception as e:  # noqa: BLE001
            logger.warning("wiley evidence monitor: forecast inputs for %r not read (%s); keeping it", t, e)
            keep.append(t)
            continue
        if not inp.get("scenarios"):
            dropped.append({"topic": t, "reason": "no forecast assessment with scenarios under this name"})
        elif not inp.get("forecast_date"):
            dropped.append({"topic": t, "reason": "the assessment has no forecast date"})
        else:
            keep.append(t)
    return keep, dropped


def run_summary(state: dict) -> dict:
    """A short record of one run for payload ``evidence_runs``."""
    stages = state.get("stages") or {}
    res = lambda n: ((stages.get(n) or {}).get("result") or {}) if isinstance(  # noqa: E731
        (stages.get(n) or {}).get("result"), dict) else {}
    order = list(state.get("order") or DEFAULT_STAGES)
    finished = [s.get("finished_at") for s in stages.values() if isinstance(s, dict) and s.get("finished_at")]
    retrieval = res("retrieval")
    return {
        "run_id": state.get("run_id"), "created_at": state.get("created_at"),
        "last_finished_at": max(finished) if finished else None, "topics": state.get("topics"),
        "finished": all((stages.get(s) or {}).get("status") == "done" for s in order),
        "stages": {n: {k: (stages.get(n) or {}).get(k) for k in ("status", "attempts", "started_at",
                                                               "finished_at", "error")}
                   for n in order if n in stages},
        "coverage": res("coverage").get("scenarios_by_status"),
        "retrieval": {k: retrieval.get(k) for k in ("ledger_rows", "by_state", "admitted_articles")}
        if retrieval else None,
    }


def record_run(store, cadence: str, period_label: str, state: Optional[dict]) -> None:
    """Add or update this run's summary in payload ``evidence_runs``."""
    if not isinstance(state, dict) or not state.get("run_id"):
        return
    runs = list((store.payload(cadence, period_label) or {}).get("evidence_runs") or [])
    summary = run_summary(state)
    runs = [r for r in runs if not (isinstance(r, dict) and r.get("run_id") == summary["run_id"])]
    runs.append(summary)
    store.set_payload_section(cadence, period_label, "evidence_runs", runs[-RUN_HISTORY_KEEP:])


def failed_stages(state: Optional[dict]) -> List[dict]:
    out = []
    for name, s in ((state or {}).get("stages") or {}).items():
        if isinstance(s, dict) and s.get("status") == "failed":
            out.append({"stage": name, "error": s.get("error"), "attempts": int(s.get("attempts") or 0)})
    return out


# ---------------------------------------------------------------------------
# One pass
# ---------------------------------------------------------------------------

def _evidence_api():
    """Builder 3's functions, loaded late so a missing module only stops
    this task, not the app."""
    from app.services import wiley_evidence_search as ws
    return ws


def _safe_api():
    try:
        return _evidence_api()
    except Exception:  # noqa: BLE001
        return None


def _job_kwargs(job: Callable, *, topics, as_of: date, new_run: bool) -> dict:
    kw: Dict[str, Any] = {"topics": topics, "as_of": as_of, "new_run": new_run}
    try:
        params = inspect.signature(job).parameters
    except (TypeError, ValueError):
        params = {}
    # None: the job decides live or retrospective per search.
    if "retrospective" in params:
        kw["retrospective"] = None
    else:
        logger.warning("wiley evidence monitor: job has no retrospective parameter; "
                       "it labels every search itself")
    return kw


class StageFailed(RuntimeError):
    """The job returned with a failed stage; raised so the task is FAILED."""


# -- condition keywords (plan Step 9.4) -------------------------------------

class _Conditions:
    """The condition-keyword calls the monitor makes, built on the evidence
    store's database. Tests pass their own object with the same methods."""

    def __init__(self, db):
        from app.services import wiley_condition_collection as wcc
        self.wcc = wcc
        self.store = wcc.ConditionStore(db)

    async def sweep(self, cadence: str, period_label: str, as_of: date, topics: Optional[List[str]] = None) -> dict:
        return await self.wcc.sweep_condition_hits(cadence, period_label, as_of=as_of, topics=topics,
                                                   store=self.store)

    async def sync(self, cadence: str, period_label: str, topics: Optional[List[str]] = None) -> dict:
        return await self.wcc.sync_condition_keywords(cadence, period_label, topics=topics, store=self.store)

    async def retire_replaced(self, active: List[Tuple[str, str]]) -> List[dict]:
        return await self.wcc.retire_replaced_periods(active, store=self.store)


def _conditions_for(store, conditions):
    """``conditions`` as given; False turns the step off; None builds it on
    ``store.db``. A store with no database (a test fake) gets none."""
    if conditions is False:
        return None
    if conditions is not None:
        return conditions
    db = getattr(store, "db", None)
    if db is None:
        return None
    try:
        ok = store._all("SELECT to_regclass('wiley_condition_keywords') IS NOT NULL AS ok")
    except Exception as e:  # noqa: BLE001
        logger.warning("wiley evidence monitor: condition-keyword table not checked: %s", e)
        ok = None
    if not (ok and ok[0].get("ok")):
        # Migration ev_004 not applied: the step is off, not failing weekly.
        logger.info("wiley evidence monitor: no wiley_condition_keywords table; condition keywords off")
        return None
    conds = _Conditions(db)
    if not conds.wcc.enabled():
        logger.info("wiley evidence monitor: WILEY_CONDITION_KEYWORDS_ENABLED is off; condition keywords off")
        return _ConditionsOff(conds)
    return conds


class _ConditionsOff:
    """Condition keywords turned off by env: nothing is swept or synced, and
    every active keyword is retired so the keyword monitor stops collecting
    for it."""

    def __init__(self, conds: "_Conditions"):
        self.conds = conds

    async def retire_all(self) -> List[dict]:
        wcc, store = self.conds.wcc, self.conds.store
        periods = await asyncio.to_thread(store.active_periods)
        return [await wcc.retire_period(c, p, store=store) for c, p in periods]


#: Statuses of the sweep and the sync that are not a failure. "locked" means
#: another sync of the period is running; it is logged, not failed.
_CONDITION_OK = {"ok", "no_protocols", "locked"}


async def collect_conditions(conds, cadence: str, period_label: str, as_of: date,
                             topics: Optional[List[str]] = None) -> dict:
    """Sweep, then sync, for ``topics`` (the topics this run monitors; the
    keywords of any other topic are deactivated). The sweep's window ends at
    the run's ``as_of``, so a resumed run admits nothing past its own
    window. ``error`` is set when either one did not finish clean."""
    res: Dict[str, Any] = {}
    problems = []
    for name, call in (("sweep", lambda: conds.sweep(cadence, period_label, as_of, topics)),
                       ("sync", lambda: conds.sync(cadence, period_label, topics))):
        try:
            r = await call()
        except Exception as e:  # noqa: BLE001
            r = {"status": "error", "errors": [f"{type(e).__name__}: {e}"[:500]]}
        res[name] = r
        st = (r or {}).get("status")
        if st not in _CONDITION_OK or (r or {}).get("errors"):
            problems.append(f"condition {name} {st}" + (f" ({len(r['errors'])} error(s))" if r.get("errors") else ""))
        elif st == "locked":
            logger.warning("wiley evidence monitor: %s %s condition %s skipped: lock held",
                           cadence, period_label, name)
    res["error"] = "; ".join(problems) or None
    return res


def release_awaiting_send(cadence: str, period_label: str, payload: Optional[dict] = None,
                          review: Optional[dict] = None, reader: Optional[Callable] = None) -> Optional[str]:
    """A reason to leave the period alone, or None. The reason is set while
    the period's release is approved and its approval record holds no
    "sent" or "sending" entry. ``reader(cadence, period_label)`` returns the
    review row (the store's bundle_review); with no reader and no review
    given, no approval is known. When the reader fails the job also waits:
    a week lost is cheaper than an approval voided."""
    try:
        if review is None:
            review = (reader(cadence, period_label) or {}) if reader is not None else {}
    except Exception as e:  # noqa: BLE001
        return f"release approval state could not be read ({type(e).__name__}: {e})"[:300]
    if (review or {}).get("status") != "approved":
        return None
    try:
        from app.services.wiley_delivery_service import already_sent
        from app.services.wiley_evidence_gates import RELEASE_KEY
        record = (payload or {}).get(RELEASE_KEY)
    except Exception:  # noqa: BLE001
        record = (payload or {}).get("release_approval")
        already_sent = lambda r: any(isinstance(e, dict) and e.get("status") in ("sent", "sending")  # noqa: E731
                                     for e in ((r or {}).get("sends") or []))
    if already_sent(record):
        return None
    return "release approved, awaiting send"


async def run_period(period: dict, *, store, job: Callable, task_manager=None,
                     today: Optional[date] = None, now: Optional[datetime] = None,
                     lock_factory: Callable = PeriodLock,
                     hand_run_check: Optional[Callable] = None,
                     inputs_fn: Optional[Callable] = None, conditions=None) -> dict:
    """Lock the period, decide, then move the window, sweep and sync the
    condition keywords, and run the job."""
    cad, label = period["cadence"], period["period_label"]
    now = now or datetime.now(timezone.utc)
    today = today or now.date()
    interval = timedelta(days=interval_days())
    out: Dict[str, Any] = {"cadence": cad, "period_label": label, "at": now.isoformat()}

    lock = lock_factory(cad, label)
    try:
        got = await asyncio.to_thread(lock.acquire)
    except Exception as e:  # noqa: BLE001
        logger.error("wiley evidence monitor: %s %s skipped, period lock not checked: %s", cad, label, e)
        out.update({"action": "skip", "reason": "period lock could not be checked",
                    "error": f"{type(e).__name__}: {e}"[:500]})
        return out
    try:
        held = None if got else "the period lock is held"
        if not held:
            builds = build_tasks_running(task_manager, cad, label)
            if builds:
                held = f"a bundle build is running ({', '.join(builds)})"
        if not held and hand_run_check is not None:
            # Hand runs take the period lock; this hook is an optional extra.
            pids = hand_run_check(cad, label) or []
            if pids:
                held = f"a hand run as pid {', '.join(map(str, pids))}"
        payload = store.payload(cad, label) or {}
        state = payload.get("evidence_run")
        # A release a person has approved but not yet sent must not be voided
        # by a moving window: the job waits until the send has gone out.
        awaiting = release_awaiting_send(cad, label, payload, reader=getattr(store, "bundle_review", None))
        if awaiting:
            out.update({"action": "skip", "reason": awaiting})
            logger.info("wiley evidence monitor: %s %s skipped: %s", cad, label, awaiting)
            return out
        stages = tuple(getattr(_safe_api(), "STAGES", DEFAULT_STAGES) or DEFAULT_STAGES)
        action, reason = decide(state, now=now, interval=interval, attempts_cap=max_attempts(),
                                stages=stages, held_elsewhere=held)
        out.update({"action": action, "reason": reason})
        if action == "skip":
            created = _aware((state or {}).get("created_at"))
            stale = created is not None and now - created >= interval
            if reason.startswith("stage ") and " failed " in reason:
                logger.error("wiley evidence monitor: %s %s: %s", cad, label, reason)
            elif held and stale:
                logger.warning("wiley evidence monitor: %s %s skipped past its %dd interval: %s",
                               cad, label, interval.days, reason)
            else:
                logger.info("wiley evidence monitor: %s %s -> skip (%s)", cad, label, reason)
            return out
        logger.info("wiley evidence monitor: %s %s -> %s (%s)", cad, label, action, reason)

        # Topics: the run's own on a resume, else the period's minus those
        # with no forecast to monitor.
        names = list(period["topics"])
        if inputs_fn is None:
            inputs_fn = getattr(_safe_api(), "forecast_inputs", None)
        keep, dropped = runnable_topics(store, names, inputs_fn)
        if dropped:
            out["topics_left_out"] = dropped
            logger.error("wiley evidence monitor: %s %s: %d topic(s) left out, no forecast to monitor: %s",
                         cad, label, len(dropped), "; ".join(f"{d['topic']} ({d['reason']})" for d in dropped))
        if not keep:
            out.update({"action": "skip", "error": "no topic of this period has a forecast to monitor"})
            return out
        topics = None if (period.get("all_topics") and not dropped) else keep
        if action == "resume":
            # A resume keeps the run's own topic list (None: every topic).
            # The job refuses any other list for a run with open stages.
            recorded = (state or {}).get("topics")
            gone = {d["topic"] for d in dropped}
            if gone and (recorded is None or gone & set(recorded)):
                # The run covers a topic that has no forecast now, so its
                # protocols stage would fail on every resume. Start afresh.
                action, reason = "new", ("the unfinished run covers a topic with no forecast now "
                                         f"({', '.join(sorted(gone))}); a fresh run replaces it")
                out.update({"action": action, "reason": reason})
                logger.info("wiley evidence monitor: %s %s -> new (%s)", cad, label, reason)
            else:
                topics = list(recorded) if recorded is not None else None

        if action == "new":
            # The finished run keeps its record; then the window moves to today.
            record_run(store, cad, label, state)
            as_of = today
            out["windows_advanced"] = await asyncio.to_thread(
                advance_windows, store, cad, label, topics, as_of, now=now)
        else:
            # A resume keeps the window its run started with.
            as_of = await asyncio.to_thread(resume_as_of, store, cad, label, state, topics, today)
        out["as_of"] = as_of.isoformat()

        conds = _conditions_for(store, conditions)
        if isinstance(conds, _ConditionsOff):
            conds = None

        # Admissions made after a run's extraction finished are never read by
        # that run and would block every build until the next fresh run.
        _ext_done = ((state or {}).get("stages") or {}).get("extraction", {}).get("status") == "done"
        sweep = conds is not None and (action == "new" or not _ext_done)

        async def _work(progress_callback=None):
            if sweep:
                if progress_callback:
                    progress_callback(5, "sweeping and syncing condition keywords")
                out["condition_collection"] = await collect_conditions(
                    conds, cad, label, as_of, topics if topics is not None else keep)
            if progress_callback:
                progress_callback(10, "windows moved; evidence job starting")
            res = await job(cad, label, store=store,
                            **_job_kwargs(job, topics=topics, as_of=as_of, new_run=(action == "new")))
            if progress_callback:
                progress_callback(100, "evidence job finished")
            return res

        def _check(res) -> None:
            bad = failed_stages(res)
            msgs = [f"stage {b['stage']} failed (attempt {b['attempts']}): {b['error']}" for b in bad]
            cond_err = (out.get("condition_collection") or {}).get("error")
            if cond_err:
                msgs.append(cond_err)
            if msgs:
                raise StageFailed("; ".join(msgs)[:2000])

        result = None
        if task_manager is None:
            try:
                result = await _work()
                _check(result)
            except StageFailed as e:
                out["error"] = str(e)
        else:
            task_id = task_manager.create_task(
                name=f"wiley_evidence_monitor:{cad}:{label}", total_items=100,
                metadata={"cadence": cad, "period_label": label, "action": action, "scheduled": True})
            out["task_id"] = task_id
            holder: Dict[str, Any] = {}

            async def _wrapped(progress_callback=None):
                holder["state"] = await _work(progress_callback)
                # A failed stage marks the task FAILED, not COMPLETED.
                _check(holder["state"])
                return {"run_id": (holder["state"] or {}).get("run_id")}
            await task_manager.run_task(task_id, _wrapped)
            result = holder.get("state")
            info = task_manager.get_task_status(task_id) or {}
            err = info.get("error")
            cond_err = (out.get("condition_collection") or {}).get("error")
            if result is None and (info.get("status") == "cancelled" or _shutting_down()):
                # The app is stopping; the run resumes after the restart.
                out["interrupted"] = True
                logger.info("wiley evidence monitor: %s %s run interrupted by shutdown; "
                            "it resumes after the restart", cad, label)
            elif result is None or failed_stages(result) or cond_err:
                out["error"] = err or ("job did not return" if result is None else cond_err or "a stage failed")

        if isinstance(result, dict):
            out["run_id"] = result.get("run_id")
            out["stages"] = {k: (v or {}).get("status") for k, v in (result.get("stages") or {}).items()}
            prot = ((result.get("stages") or {}).get("protocols") or {}).get("result") or {}
            counts: Dict[str, int] = {}
            for s in prot.get("scenarios") or [] if isinstance(prot, dict) else []:
                counts[s.get("status")] = counts.get(s.get("status"), 0) + 1
            if counts:
                out["protocols"] = counts
            try:
                await asyncio.to_thread(record_run, store, cad, label, result)
            except Exception as e:  # noqa: BLE001
                logger.warning("wiley evidence monitor: run summary not saved for %s %s: %s", cad, label, e)
        if out.get("error"):
            bad = failed_stages(result)
            capped = [b["stage"] for b in bad if b["attempts"] >= max_attempts()]
            logger.error("wiley evidence monitor: %s %s run %s failed: %s%s", cad, label, out.get("run_id"),
                         out["error"], (f". Stage {', '.join(capped)} reached {max_attempts()} attempts; "
                                        "no retry until the next fresh run") if capped else "")
        return out
    finally:
        if got:
            await asyncio.to_thread(lock.release)


async def run_once(*, store=None, job: Callable = None, task_manager=None,
                   periods: Optional[List[dict]] = None, today: Optional[date] = None,
                   now: Optional[datetime] = None, lock_factory: Callable = PeriodLock,
                   hand_run_check: Optional[Callable] = None,
                   inputs_fn: Optional[Callable] = None, conditions=None) -> List[dict]:
    """One pass over every active period. Returns one result per period, or
    [] when another pass in this process is running."""
    if not _RUN_LOCK.acquire(blocking=False):
        logger.info("wiley evidence monitor: a pass is already running; skipping")
        return []
    try:
        if job is None or store is None:
            ws = _evidence_api()
            job = job or ws.run_evidence_job
            store = store or ws.DbStore()
        newest = periods
        if periods is None:
            newest, periods, n_rows, problems = _scan(store)
            note = None
            if not periods and n_rows and problems:
                note = "bundles found but no active period: " + "; ".join(problems)
                logger.warning("wiley evidence monitor: %s", note)
            elif not periods and n_rows:
                # Bundles, but none with evidence protocols: not set up here.
                logger.info("wiley evidence monitor: no %s bundle with evidence protocols; nothing to monitor",
                            "/".join(cadences()))
            elif not periods:
                logger.info("wiley evidence monitor: no %s bundle on this site; nothing to monitor",
                            "/".join(cadences()))
            _status["last_scan"] = {"bundles": n_rows, "periods": [
                f"{p['cadence']} {p['period_label']}" for p in periods], "problems": problems,
                "no_active_period": note}
        conds = _conditions_for(store, conditions)
        if isinstance(conds, _ConditionsOff):
            try:
                for r in await conds.retire_all():
                    lvl = logging.INFO if r.get("status") == "ok" else logging.ERROR
                    logger.log(lvl, "wiley evidence monitor: condition keywords off; %s %s retired: %s",
                               r.get("cadence"), r.get("period_label"), r)
            except Exception as e:  # noqa: BLE001
                logger.error("wiley evidence monitor: retiring condition keywords (off) failed: %s", e)
            conds = None
        if conds is not None:
            # Stop the keywords of periods a newer forecast replaced. The
            # newest bundle counts even before it has protocols, or the old
            # period's keywords would keep collecting with nobody sweeping.
            try:
                retired = await conds.retire_replaced([(p["cadence"], p["period_label"]) for p in newest or []])
                for r in retired or []:
                    lvl = logging.INFO if r.get("status") == "ok" else logging.ERROR
                    logger.log(lvl, "wiley evidence monitor: condition keywords of %s %s retired: %s",
                               r.get("cadence"), r.get("period_label"), r)
            except Exception as e:  # noqa: BLE001
                logger.error("wiley evidence monitor: retiring condition keywords failed: %s", e)
        results = []
        for p in periods:
            if _shutting_down():
                logger.info("wiley evidence monitor: shutdown requested; stopping the pass")
                break
            try:
                results.append(await run_period(p, store=store, job=job, task_manager=task_manager,
                                                today=today, now=now, lock_factory=lock_factory,
                                                hand_run_check=hand_run_check, inputs_fn=inputs_fn,
                                                conditions=conds if conds is not None else False))
            except Exception as e:  # noqa: BLE001 — one period never stops the others
                logger.exception("wiley evidence monitor: %s %s failed", p.get("cadence"), p.get("period_label"))
                results.append({"cadence": p.get("cadence"), "period_label": p.get("period_label"),
                                "action": "error", "error": f"{type(e).__name__}: {e}"[:500]})
        return results
    finally:
        _RUN_LOCK.release()


def _shutting_down() -> bool:
    try:
        from app.utils.shutdown import is_shutting_down
        return is_shutting_down()
    except Exception:  # noqa: BLE001
        return False


async def run_wiley_evidence_monitor() -> None:
    """Main loop, started from app_factory after a delay."""
    if not is_enabled():
        logger.info("wiley evidence monitor: off (WILEY_EVIDENCE_MONITOR_ENABLED is set to off)")
        return
    _status.update({"enabled": True, "running": True})
    logger.info("wiley evidence monitor started (fresh run every %dd, check every %ds)",
                interval_days(), check_interval_seconds())
    while not _shutting_down():
        try:
            _status["last_check_time"] = datetime.now(timezone.utc).isoformat()
            tm = None
            try:
                from app.services.background_task_manager import get_task_manager
                tm = get_task_manager()
            except Exception as e:  # noqa: BLE001
                logger.warning("wiley evidence monitor: no task manager (%s); running untracked", e)
            _status.pop("last_scan", None)
            res = await run_once(task_manager=tm)
            note = (_status.get("last_scan") or {}).get("no_active_period")
            if note:
                _status["last_error"] = note
            elif res:
                _status["last_results"] = res
                errs = [r for r in res if r.get("error")]
                _status["last_error"] = "; ".join(
                    f"{r.get('cadence')} {r.get('period_label')}: {r['error']}" for r in errs)[:2000] or None
        except Exception as e:  # noqa: BLE001
            logger.error("wiley evidence monitor loop error: %s", e, exc_info=True)
            _status["last_error"] = str(e)
        await asyncio.sleep(check_interval_seconds())
    _status["running"] = False
