"""Where runs, captures, checks, model calls and events are kept.

Two implementations of one interface. :class:`MemoryStore` is for tests and
the CLI's dry mode. :class:`SqlStore` writes the six ``source_check``
tables through a SQLAlchemy session the host provides. Both are append
only: the interface has no update or delete, and the migration adds a
trigger that refuses them at the database as well (section 4.10 of the
spec).

Reads are the two caches the layers use: the newest capture of a canonical
URL (by method and age), and the newest page record for a URL within the
liveness TTL. A citation result is reused when the claim hash, capture id
and check versions match.
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Protocol

import sqlalchemy as sa

from app.sourcecheck.types import Capture

metadata = sa.MetaData()

page_captures = sa.Table(
    "page_captures", metadata,
    sa.Column("id", sa.BigInteger, primary_key=True, autoincrement=True),
    sa.Column("url", sa.Text, nullable=False),
    sa.Column("canonical_url", sa.Text, nullable=False, index=True),
    sa.Column("final_url", sa.Text),
    sa.Column("host", sa.Text),
    sa.Column("method", sa.String(20), nullable=False),
    sa.Column("status", sa.Integer),
    sa.Column("fetched_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    sa.Column("page_title", sa.Text),
    sa.Column("body_text", sa.Text),
    sa.Column("full_text", sa.Text),
    sa.Column("body_hash", sa.String(64)),
    sa.Column("html_hash", sa.String(64)),
    sa.Column("chars", sa.Integer, nullable=False, server_default="0"),
    sa.Column("quality", sa.String(24), nullable=False),
    sa.Column("extractor", sa.String(24)),
    sa.Column("extractor_version", sa.String(24)),
    sa.Column("error", sa.Text),
    sa.Column("retryable", sa.Boolean, nullable=False, server_default=sa.false()),
    sa.Column("cost_ms", sa.Integer, nullable=False, server_default="0"),
    sa.Column("regions", sa.JSON),
    sa.Column("run_id", sa.BigInteger),
)

source_check_runs = sa.Table(
    "source_check_runs", metadata,
    sa.Column("id", sa.BigInteger, primary_key=True, autoincrement=True),
    sa.Column("site", sa.Text, nullable=False),
    sa.Column("caller", sa.Text, nullable=False),
    sa.Column("document_ref", sa.Text, nullable=False),
    sa.Column("document_hash", sa.String(64)),
    sa.Column("triggered_by", sa.Text),
    sa.Column("trigger_kind", sa.String(24), nullable=False),
    sa.Column("started_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    sa.Column("finished_at", sa.DateTime(timezone=True)),
    sa.Column("policy", sa.JSON),
    sa.Column("budget", sa.JSON),
    sa.Column("counts", sa.JSON),
    sa.Column("verdict", sa.String(24)),
    sa.Column("versions", sa.JSON),
    sa.Column("skipped", sa.JSON),
    sa.Column("config_hash", sa.String(64)),
    sa.Column("schema_version", sa.String(8)),
)

source_checks = sa.Table(
    "source_checks", metadata,
    sa.Column("id", sa.BigInteger, primary_key=True, autoincrement=True),
    sa.Column("run_id", sa.BigInteger, nullable=False, index=True),
    sa.Column("ref", sa.Text, nullable=False),
    sa.Column("url", sa.Text, nullable=False),
    sa.Column("canonical_url", sa.Text, index=True),
    sa.Column("article_id", sa.Text),
    sa.Column("claim_hash", sa.String(64), index=True),
    sa.Column("claim_text", sa.Text),
    sa.Column("printed_title", sa.Text),
    sa.Column("quote", sa.Text),
    sa.Column("capture_id", sa.BigInteger),
    sa.Column("verdict", sa.String(24), nullable=False),
    sa.Column("findings", sa.JSON),
    sa.Column("versions_hash", sa.String(64)),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
)

# source_check_calls: rows written by the model tier that existed until pipeline 0.2.0.
# Kept so earlier runs stay readable; nothing writes to it now.
source_check_calls = sa.Table(
    "source_check_calls", metadata,
    sa.Column("id", sa.BigInteger, primary_key=True, autoincrement=True),
    sa.Column("run_id", sa.BigInteger, index=True),
    sa.Column("check_id", sa.BigInteger),
    sa.Column("claim_hash", sa.String(64)),
    sa.Column("tier", sa.String(8), nullable=False),            # historical: the removed model tier wrote here
    sa.Column("model_alias", sa.Text),
    sa.Column("prompt_version", sa.String(24)),
    sa.Column("prompt_hash", sa.String(64)),
    sa.Column("input_tokens", sa.Integer),
    sa.Column("output_tokens", sa.Integer),
    sa.Column("cost_usd", sa.Numeric(12, 6)),
    sa.Column("latency_ms", sa.Integer),
    sa.Column("response_hash", sa.String(64)),
    sa.Column("response", sa.JSON),
    sa.Column("quote_in_body", sa.Boolean),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
)

source_check_events = sa.Table(
    "source_check_events", metadata,
    sa.Column("id", sa.BigInteger, primary_key=True, autoincrement=True),
    sa.Column("run_id", sa.BigInteger, nullable=False, index=True),
    sa.Column("check_id", sa.BigInteger),
    sa.Column("kind", sa.String(32), nullable=False),           # held | approved | stripped | overridden | superseded
    sa.Column("actor", sa.Text),
    sa.Column("actor_kind", sa.String(12)),                    # person | service | policy
    sa.Column("at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    sa.Column("note", sa.Text),
    sa.Column("payload", sa.JSON),
)

source_check_policies = sa.Table(
    "source_check_policies", metadata,
    sa.Column("id", sa.BigInteger, primary_key=True, autoincrement=True),
    sa.Column("name", sa.Text, nullable=False, index=True),
    sa.Column("definition", sa.JSON, nullable=False),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    sa.Column("created_by", sa.Text),
)

APPEND_ONLY_TABLES = ("page_captures", "source_check_runs", "source_checks", "source_check_calls", "source_check_events")


class Store(Protocol):
    async def start_run(self, row: Dict[str, Any]) -> int: ...
    async def finish_run(self, run_id: int, row: Dict[str, Any]) -> None: ...   # writes the finish row's fields once (see SqlStore)
    async def add_capture(self, cap: Capture) -> int: ...
    async def latest_capture(self, canonical_url: str, *, max_age: timedelta, usable_only: bool) -> Optional[Capture]: ...
    async def recent_failures(self, canonical_url: str, *, days: int) -> Dict[str, str]: ...
    async def add_check(self, row: Dict[str, Any]) -> int: ...
    async def find_check(self, claim_hash: str, capture_id: Optional[int], versions_hash: str) -> Optional[Dict[str, Any]]: ...
    async def add_call(self, row: Dict[str, Any]) -> int: ...
    async def add_event(self, row: Dict[str, Any]) -> int: ...
    async def policy(self, name: str) -> Optional[Dict[str, Any]]: ...
    async def run_bundle(self, run_id: int) -> Dict[str, Any]: ...


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _parse_ts(s: Any) -> datetime:
    if isinstance(s, datetime):
        return s if s.tzinfo else s.replace(tzinfo=timezone.utc)
    try:
        return datetime.strptime(str(s), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError:
        return _utcnow()


# ── in memory ─────────────────────────────────────────────────────────────

@dataclass
class MemoryStore:
    runs: List[Dict[str, Any]] = field(default_factory=list)
    captures: List[Capture] = field(default_factory=list)
    checks: List[Dict[str, Any]] = field(default_factory=list)
    calls: List[Dict[str, Any]] = field(default_factory=list)
    events: List[Dict[str, Any]] = field(default_factory=list)
    policies: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    _finish: Dict[int, Dict[str, Any]] = field(default_factory=dict)

    async def start_run(self, row):
        row = dict(row, id=len(self.runs) + 1)
        self.runs.append(row)
        return row["id"]

    async def finish_run(self, run_id, row):
        if run_id in self._finish:
            raise RuntimeError("run already finished; runs are written once")
        self._finish[run_id] = dict(row)
        self.runs[run_id - 1].update(row)

    async def add_capture(self, cap):
        cap.id = len(self.captures) + 1
        self.captures.append(cap)
        return cap.id

    async def latest_capture(self, canonical_url, *, max_age, usable_only):
        cutoff = _utcnow() - max_age
        from app.sourcecheck.types import USABLE_QUALITIES
        for cap in reversed(self.captures):
            if cap.canonical_url != canonical_url or _parse_ts(cap.fetched_at) < cutoff:
                continue
            if usable_only and cap.quality not in USABLE_QUALITIES:
                continue
            return cap
        return None

    async def recent_failures(self, canonical_url, *, days):
        cutoff = _utcnow() - timedelta(days=days)
        out: Dict[str, str] = {}
        for cap in self.captures:
            if cap.canonical_url == canonical_url and _parse_ts(cap.fetched_at) >= cutoff and cap.error \
                    and not cap.retryable and cap.method != "stored" and cap.status in (403, 404, 410, 451):
                out[cap.method] = cap.error
        return out

    async def add_check(self, row):
        row = dict(row, id=len(self.checks) + 1)
        self.checks.append(row)
        return row["id"]

    async def find_check(self, claim_hash, capture_id, versions_hash):
        for row in reversed(self.checks):
            if row.get("claim_hash") == claim_hash and row.get("capture_id") == capture_id \
                    and row.get("versions_hash") == versions_hash:
                return row
        return None

    async def add_call(self, row):
        row = dict(row, id=len(self.calls) + 1)
        self.calls.append(row)
        return row["id"]

    async def add_event(self, row):
        row = dict(row, id=len(self.events) + 1)
        self.events.append(row)
        return row["id"]

    async def policy(self, name):
        return self.policies.get(name)

    async def run_bundle(self, run_id):
        return {
            "run": next((r for r in self.runs if r["id"] == run_id), None),
            "checks": [c for c in self.checks if c.get("run_id") == run_id],
            "captures": [c.to_dict() for c in self.captures if c.run_id == run_id],
            "calls": [c for c in self.calls if c.get("run_id") == run_id],
            "events": [e for e in self.events if e.get("run_id") == run_id],
        }


# ── SQL ───────────────────────────────────────────────────────────────────

def _json(v: Any) -> Any:
    return json.loads(json.dumps(v, default=str)) if v is not None else None


@dataclass
class SqlStore:
    """Writes through ``session_factory()``, an async context manager yielding
    an AsyncSession (SQLAlchemy 2). Runs are inserted once, at the end, with
    the start time carried from the caller, so the runs table stays
    append-only: ``start_run`` only reserves the id from the sequence."""
    session_factory: Any
    _started: Dict[int, Dict[str, Any]] = field(default_factory=dict)

    async def _exec(self, stmt, *, scalar=False):
        async with self.session_factory() as s:
            res = await s.execute(stmt)
            out = res.scalar() if scalar else res
            try:
                await s.commit()
            except Exception:  # noqa: BLE001  read-only statements have nothing to commit
                pass
            return out

    async def start_run(self, row):
        async with self.session_factory() as s:
            rid = (await s.execute(sa.text("SELECT nextval('source_check_runs_id_seq')"))).scalar()
            await s.commit()
        self._started[int(rid)] = dict(row)
        return int(rid)

    async def finish_run(self, run_id, row):
        start = self._started.pop(run_id, None)
        if start is None:
            raise RuntimeError("finish_run without start_run, or run already written")
        full = dict(start)
        full.update(row)
        full["id"] = run_id
        for k in ("policy", "budget", "counts", "versions", "skipped"):
            if k in full:
                full[k] = _json(full[k])
        await self._exec(source_check_runs.insert().values(**full))

    async def add_capture(self, cap):
        row = cap.to_dict()
        row.pop("id", None); row.pop("from_cache", None)
        row["host"] = row.get("host") or _host_of(cap.canonical_url)
        row["regions"] = _json(row.get("regions"))
        row["fetched_at"] = _parse_ts(row["fetched_at"])
        cap.id = int(await self._exec(page_captures.insert().values(**row).returning(page_captures.c.id), scalar=True))
        return cap.id

    async def latest_capture(self, canonical_url, *, max_age, usable_only):
        from app.sourcecheck.types import USABLE_QUALITIES
        stmt = (sa.select(page_captures).where(page_captures.c.canonical_url == canonical_url)
                .where(page_captures.c.fetched_at >= _utcnow() - max_age)
                .order_by(page_captures.c.id.desc()).limit(20))
        async with self.session_factory() as s:
            rows = (await s.execute(stmt)).mappings().all()
        for r in rows:
            if usable_only and r["quality"] not in USABLE_QUALITIES:
                continue
            return _capture_from_row(r)
        return None

    async def recent_failures(self, canonical_url, *, days):
        stmt = (sa.select(page_captures.c.method, page_captures.c.error, page_captures.c.status, page_captures.c.retryable)
                .where(page_captures.c.canonical_url == canonical_url)
                .where(page_captures.c.fetched_at >= _utcnow() - timedelta(days=days))
                .where(page_captures.c.error.isnot(None)))
        async with self.session_factory() as s:
            rows = (await s.execute(stmt)).mappings().all()
        return {r["method"]: r["error"] for r in rows
                if not r["retryable"] and r["method"] != "stored" and r["status"] in (403, 404, 410, 451)}

    async def add_check(self, row):
        row = dict(row)
        row["findings"] = _json(row.get("findings"))
        if row.get("article_id") is not None:
            row["article_id"] = str(row["article_id"])
        return int(await self._exec(source_checks.insert().values(**row).returning(source_checks.c.id), scalar=True))

    async def find_check(self, claim_hash, capture_id, versions_hash):
        stmt = (sa.select(source_checks).where(source_checks.c.claim_hash == claim_hash)
                .where(source_checks.c.versions_hash == versions_hash)
                .order_by(source_checks.c.id.desc()).limit(5))
        if capture_id is None:
            stmt = stmt.where(source_checks.c.capture_id.is_(None))
        else:
            stmt = stmt.where(source_checks.c.capture_id == capture_id)
        async with self.session_factory() as s:
            r = (await s.execute(stmt)).mappings().first()
        return dict(r) if r else None

    async def add_call(self, row):
        row = dict(row)
        row["response"] = _json(row.get("response"))
        return int(await self._exec(source_check_calls.insert().values(**row).returning(source_check_calls.c.id), scalar=True))

    async def add_event(self, row):
        row = dict(row)
        row["payload"] = _json(row.get("payload"))
        return int(await self._exec(source_check_events.insert().values(**row).returning(source_check_events.c.id), scalar=True))

    async def policy(self, name):
        stmt = (sa.select(source_check_policies.c.definition).where(source_check_policies.c.name == name)
                .order_by(source_check_policies.c.id.desc()).limit(1))
        async with self.session_factory() as s:
            r = (await s.execute(stmt)).scalar()
        return r

    async def run_bundle(self, run_id):
        async with self.session_factory() as s:
            run = (await s.execute(sa.select(source_check_runs).where(source_check_runs.c.id == run_id))).mappings().first()
            checks = (await s.execute(sa.select(source_checks).where(source_checks.c.run_id == run_id))).mappings().all()
            caps = (await s.execute(sa.select(page_captures).where(page_captures.c.run_id == run_id))).mappings().all()
            cap_ids = {c["capture_id"] for c in checks if c["capture_id"]} - {c["id"] for c in caps}
            if cap_ids:
                caps = list(caps) + list((await s.execute(sa.select(page_captures).where(page_captures.c.id.in_(cap_ids)))).mappings().all())
            calls = (await s.execute(sa.select(source_check_calls).where(source_check_calls.c.run_id == run_id))).mappings().all()
            events = (await s.execute(sa.select(source_check_events).where(source_check_events.c.run_id == run_id))).mappings().all()
        return {"run": dict(run) if run else None, "checks": [dict(c) for c in checks],
                "captures": [dict(c) for c in caps], "calls": [dict(c) for c in calls], "events": [dict(e) for e in events]}


def _host_of(url: str) -> str:
    from app.sourcecheck.urls import host_of
    return host_of(url)


def _capture_from_row(r) -> Capture:
    d = dict(r)
    fetched = d.get("fetched_at")
    if isinstance(fetched, datetime):
        d["fetched_at"] = fetched.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    d.pop("host", None)
    cap = Capture(**{k: v for k, v in d.items() if k in Capture.__dataclass_fields__})
    cap.from_cache = True
    cap.regions = cap.regions or {}
    return cap
