"""Reddit accounts flagged for seeding, shared between the sites on this host.

Each site has its own database, so an account excluded on bugfixing is
unknown to the AI Security site, although the two sites' themes overlap.
This file holds one row per flagged account per site. A site reads the other
sites' open rows and marks posts by those accounts as evidence; a flag from
another site never counts towards a grade and never excludes a post, because
the other site's group is not in this site's data to check.

Only handles, site names and group keys are stored, never post text.

Location, permissions and locking follow shared_ledger.py: SQLite in WAL mode
under /home/orochford/tenants/_shared (mode 0777, file 0666), because the
monolith sites run as orochford and saas as root.
Spec: docs/SPEC_reddit_seeding_detection.md, section 6.15.
"""
from __future__ import annotations

import logging
import os
import sqlite3
import threading
from datetime import datetime, timezone
from typing import Dict, Iterable, List, Optional

logger = logging.getLogger(__name__)

DEFAULT_PATH = "/home/orochford/tenants/_shared/seeding_accounts.sqlite"
_lock = threading.Lock()
_ready: Dict[str, bool] = {}


def path() -> str:
    return os.getenv("AUNOO_SHARED_SEEDING_PATH") or DEFAULT_PATH


def site_name() -> str:
    """This site's name: the tenant directory the process runs from."""
    return os.getenv("AUNOO_SITE_NAME") or os.path.basename(os.getcwd().rstrip("/"))


def _connect() -> sqlite3.Connection:
    p = path()
    if not _ready.get(p):
        directory = os.path.dirname(p)
        os.makedirs(directory, exist_ok=True)
        try:
            os.chmod(directory, 0o777)
        except OSError:
            pass
    conn = sqlite3.connect(p, timeout=10.0, isolation_level=None)
    if not _ready.get(p):
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("""
            CREATE TABLE IF NOT EXISTS seeding_accounts (
                platform          TEXT NOT NULL,
                handle_canonical  TEXT NOT NULL,
                site              TEXT NOT NULL,
                market_id         INTEGER NOT NULL,
                group_key         TEXT NOT NULL,
                grade             TEXT NOT NULL,
                flagged_at        TEXT NOT NULL,
                cleared_at        TEXT,
                PRIMARY KEY (platform, handle_canonical, site, group_key)
            )""")
        conn.execute("CREATE INDEX IF NOT EXISTS ix_seeding_accounts_handle "
                     "ON seeding_accounts (platform, handle_canonical)")
        for f in (p, p + "-wal", p + "-shm"):
            try:
                os.chmod(f, 0o666)
            except OSError:
                pass
        _ready[p] = True
    return conn


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def flag_accounts(site: str, market_id: int, group_key: str, grade: str,
                  handles: Iterable[str], platform: str = "reddit") -> int:
    """Record a group's authors as flagged on ``site``. Re-flagging an
    account that was cleared opens it again."""
    rows = [(platform, h.lower(), site, int(market_id), group_key, grade, _now())
            for h in set(handles) if h]
    if not rows:
        return 0
    try:
        with _lock, _connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.executemany("""
                INSERT INTO seeding_accounts
                  (platform, handle_canonical, site, market_id, group_key, grade, flagged_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (platform, handle_canonical, site, group_key) DO UPDATE SET
                  grade = excluded.grade, cleared_at = NULL
            """, rows)
            conn.execute("COMMIT")
        return len(rows)
    except sqlite3.Error as exc:
        logger.warning("seeding_shared: flag failed: %s", exc)
        return 0


def clear_accounts(site: str, group_key: Optional[str] = None, *,
                   keep_groups: Optional[Iterable[str]] = None,
                   market_id: Optional[int] = None) -> int:
    """Close a site's flags: one group's, or (with ``keep_groups``) every
    open flag for ``market_id`` whose group is no longer excluded."""
    try:
        with _lock, _connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            if group_key is not None:
                cur = conn.execute("""
                    UPDATE seeding_accounts SET cleared_at = ?
                     WHERE site = ? AND group_key = ? AND cleared_at IS NULL
                """, (_now(), site, group_key))
            else:
                keep = list(keep_groups or [])
                marks = ",".join("?" * len(keep)) or "''"
                cur = conn.execute(f"""
                    UPDATE seeding_accounts SET cleared_at = ?
                     WHERE site = ? AND market_id = ? AND cleared_at IS NULL
                       AND group_key NOT IN ({marks})
                """, (_now(), site, int(market_id or 0), *keep))
            conn.execute("COMMIT")
            return cur.rowcount
    except sqlite3.Error as exc:
        logger.warning("seeding_shared: clear failed: %s", exc)
        return 0


def flagged_elsewhere(site: str, handles: Iterable[str],
                      platform: str = "reddit") -> Dict[str, List[Dict[str, str]]]:
    """Open flags on other sites for these handles, by handle."""
    hs = sorted({h.lower() for h in handles if h})
    if not hs:
        return {}
    out: Dict[str, List[Dict[str, str]]] = {}
    try:
        with _lock, _connect() as conn:
            for k in range(0, len(hs), 500):
                chunk = hs[k:k + 500]
                marks = ",".join("?" * len(chunk))
                for h, s, gk, fa in conn.execute(f"""
                        SELECT handle_canonical, site, group_key, flagged_at
                          FROM seeding_accounts
                         WHERE platform = ? AND site <> ? AND cleared_at IS NULL
                           AND handle_canonical IN ({marks})
                         ORDER BY flagged_at""", (platform, site, *chunk)):
                    out.setdefault(h, []).append(
                        {"site": s, "group_key": gk, "flagged_at": fa})
    except sqlite3.Error as exc:
        logger.warning("seeding_shared: read failed: %s", exc)
    return out
