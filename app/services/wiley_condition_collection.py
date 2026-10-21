"""Protocol conditions in regular keyword collection (plan Step 9.4).

The directed search (``wiley_evidence_search``) looks for evidence when the
evidence job runs. Between runs, the only thing collecting news was each
topic's own keywords, and nothing in them looked for the signs that a
forecast scenario was holding or failing. This module puts the evidence
protocol into the regular collection, in both directions:

1. ``sync_condition_keywords`` turns each protocol condition into one
   collection keyword and files it in an evidence-watch keyword group per
   source topic and intent ("support" or "challenge"). Only the Wiley
   topic's own current source topics get groups, never the sister topics
   the checker included, and the site holds at most
   ``WILEY_CONDITION_KEYWORDS_MAX`` (default 120) active keywords. The
   group's topic is the source topic, so the keyword monitor collects for
   it like any other group. ``wiley_condition_keywords`` maps each keyword back to its
   condition. A new protocol version with the same keyword moves the row's
   version in place; a changed keyword gets a new row and the old one is
   deactivated. A keyword no active row uses is removed from its group.
2. ``sweep_condition_hits`` takes the articles those keywords matched in the
   window, whether the topic's relevance gate kept them or not, asks Jev
   whether each one bears on its condition's claim, and admits the ones that
   do into ``wiley_article_admissions`` with the condition as provenance.
   Each decision, kept or not and why, goes to ``wiley_evidence_ledger``:
   one row per (condition, sweep), provider ``condition_keyword``, with
   every hit's URI and decision in ``details``. Nothing is trimmed.

The ingest relevance gate is never changed. An article the gate rejected
stays rejected for the topic; the admission only makes it evidence for the
Wiley scenario.

NewsFirehose limits shape the keyword: at most 8 OR terms, and the words of
a multi-word term are ANDed. A keyword is therefore ``a b c OR d e f``: each
of the condition's queries cut to 2-4 content words, at most 8 of them. Only
NewsFirehose reads that syntax, so the groups collect from NewsFirehose alone.

The sweep runs before the sync, so hits a replaced keyword collected are
screened before its row is deactivated. Hand changes to the groups win: a
group a person paused stays paused, and a keyword a person removed or edited
is not put back. ``wiley_condition_groups`` records which pauses are ours.
An advisory lock per period keeps two syncs from making duplicate groups.

Both entry points are async and run their blocking work in a thread. The
``*_blocking`` versions are for scripts and tests.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
from contextlib import contextmanager
from datetime import date, datetime, timezone
from typing import Any, Dict, Iterable, List, Optional, Tuple

from app.services.wiley_evidence_window import in_window, parse_day

logger = logging.getLogger(__name__)

#: NewsFirehose rejects a query with more than 8 OR terms.
MAX_OR_TERMS = 8
#: Words per term. The words of a term are ANDed, so more words find less.
MAX_WORDS_PER_TERM = 4
#: A single common word collects far too much; a term needs two words
#: unless the word is distinctive (has a digit or is an acronym).
MIN_WORDS_PER_TERM = 2
MAX_KEYWORD_CHARS = 400

GROUP_PREFIX = "Wiley evidence watch"
INTENTS = ("support", "challenge")
ADMITTED_BY = "wiley_condition_collection"
KEPT_LABELS = {"supports", "challenges"}

# Fallback stop words, used when the evidence search module is not there.
_STOP_FALLBACK = {
    "the", "and", "for", "with", "from", "that", "this", "into", "over", "under", "their", "about", "after",
    "before", "more", "less", "than", "amid", "new", "its", "are", "was", "were", "will", "has", "have",
    "been", "not", "but", "can", "could", "would", "should", "may", "how", "why", "what", "when", "which",
    "who", "a", "an", "of", "to", "in", "on", "at", "by", "or", "as", "is"}
# Words the query parser reads as operators; never put them in a term.
_OPERATORS = {"and", "or", "not"}
_TOKEN = re.compile(r"[\w][\w.&'/-]*", re.UNICODE)


def _stop_words() -> set:
    try:
        from app.services.wiley_evidence_search import _STOP
        return set(_STOP)
    except Exception:  # noqa: BLE001
        return set(_STOP_FALLBACK)


def _jsonish(v, default=None):
    if v is None:
        return default
    if isinstance(v, (dict, list)):
        return v
    try:
        return json.loads(v)
    except Exception:  # noqa: BLE001
        return default


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _parse_ts(v) -> Optional[datetime]:
    if v is None:
        return None
    if isinstance(v, datetime):
        return v if v.tzinfo else v.replace(tzinfo=timezone.utc)
    s = str(v).strip().replace("Z", "+00:00")
    # "+02" is valid ISO for Python 3.11+, but not for older parsers.
    if re.search(r"[+-]\d{2}$", s):
        s += ":00"
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


# ---------------------------------------------------------------------------
# Conditions to keywords
# ---------------------------------------------------------------------------

def _distinctive(word: str) -> bool:
    return any(ch.isdigit() for ch in word) or (len(word) >= 2 and word.isupper())


def query_term(query: str, stop: Optional[set] = None) -> Optional[str]:
    """One search query cut to a keyword term: 2-4 content words.

    Quotes, brackets, commas, ``|``, ``+`` and a leading ``-`` mean something
    to the query parser, so they go. So do the words AND, OR and NOT. None
    when nothing usable is left.
    """
    stop = _stop_words() if stop is None else stop
    words: List[str] = []
    for raw in _TOKEN.findall(str(query or "")):
        w = raw.strip(".'/&-")
        if not w or w.lower() in _OPERATORS or w.lower() in stop:
            continue
        if w.lower() in (x.lower() for x in words):
            continue
        words.append(w)
        if len(words) >= MAX_WORDS_PER_TERM:
            break
    if not words:
        return None
    if len(words) < MIN_WORDS_PER_TERM and not _distinctive(words[0]):
        return None
    return " ".join(words)


def condition_keyword(condition: dict, stop: Optional[set] = None) -> Optional[str]:
    """The collection keyword for one condition: its queries as OR terms.

    At most ``MAX_OR_TERMS`` terms. A condition whose queries leave nothing
    usable falls back to its own text and its observable.
    """
    stop = _stop_words() if stop is None else stop

    def terms_of(texts) -> List[str]:
        terms: List[str] = []
        for q in texts:
            t = query_term(q, stop)
            if not t or t.lower() in (x.lower() for x in terms):
                continue
            if len(terms) >= MAX_OR_TERMS or len(" OR ".join(terms + [t])) > MAX_KEYWORD_CHARS:
                break
            terms.append(t)
        return terms

    terms = terms_of(condition.get("queries") or []) or \
        terms_of([condition.get("text"), condition.get("observable")])
    return " OR ".join(terms) if terms else None


def protocol_source_topics(protocol: dict) -> List[str]:
    """The topics whose collection watches this protocol: the Wiley topic's
    current source topics plus the sister topics the checker included."""
    out: List[str] = []
    review = protocol.get("source_topics_review") if isinstance(protocol.get("source_topics_review"), dict) else {}
    st = protocol.get("source_topics")
    if isinstance(st, dict):  # rows written before 18 Oct
        review = st
        st = [p for p in st.get("proposed") or [] if isinstance(p, dict) and p.get("include")]
    for t in review.get("current") or []:
        if isinstance(t, str) and t.strip():
            out.append(t.strip())
    for s in st or []:
        name = s.get("topic") if isinstance(s, dict) else s
        if isinstance(name, str) and name.strip():
            out.append(name.strip())
    if not out:
        fallback = (protocol.get("inputs") or {}).get("assessment_topic") or protocol.get("topic")
        if fallback:
            out.append(str(fallback))
    seen, uniq = set(), []
    for t in out:
        if t not in seen:
            seen.add(t)
            uniq.append(t)
    return uniq


def protocol_watch_topics(protocol: dict) -> List[str]:
    """The topics the condition keywords are filed in: the Wiley topic's own
    current source topics only. Sister topics the checker included are read
    by directed retrieval, but a keyword filed there would put its matches
    in another topic's feed on the customer site, so none is filed there."""
    review = protocol.get("source_topics_review") if isinstance(protocol.get("source_topics_review"), dict) else {}
    st = protocol.get("source_topics")
    if isinstance(st, dict):  # rows written before 18 Oct
        review = st
    out = [t.strip() for t in review.get("current") or [] if isinstance(t, str) and t.strip()]
    if not out:
        fallback = (protocol.get("inputs") or {}).get("assessment_topic") or protocol.get("topic")
        if fallback:
            out.append(str(fallback))
    return list(dict.fromkeys(out))


#: Default cap on active condition keywords (mapping rows) per site. Each
#: match costs the ingest relevance and analysis calls, so the total is
#: bounded. Directed retrieval already searches every condition each week
#: (its NewsFirehose budget is at least the number of conditions), so a
#: condition over the cap is still searched, only not watched between runs.
DEFAULT_SITE_CAP = 120


def site_cap() -> int:
    """WILEY_CONDITION_KEYWORDS_MAX, else DEFAULT_SITE_CAP. 0 files nothing."""
    try:
        return max(0, int(os.getenv("WILEY_CONDITION_KEYWORDS_MAX", str(DEFAULT_SITE_CAP))))
    except ValueError:
        return DEFAULT_SITE_CAP


def enabled() -> bool:
    """WILEY_CONDITION_KEYWORDS_ENABLED=0 (or false/off/no) turns the keywords
    off; the monitor then retires every active one."""
    raw = (os.getenv("WILEY_CONDITION_KEYWORDS_ENABLED", "") or "").strip().lower()
    return raw not in ("0", "false", "no", "off")


def group_name(source_topic: str, intent: str) -> str:
    return f"{GROUP_PREFIX} ({intent}): {source_topic}"


def plan_rows(protocols: Dict[str, Dict[str, dict]], cadence: str, period_label: str,
              known_topics: Optional[set] = None, cap: Optional[int] = None) -> Tuple[List[dict], List[dict]]:
    """The mapping rows the protocols call for, and what was skipped and why.

    One row per (Wiley topic, scenario, condition, own source topic); see
    protocol_watch_topics. ``known_topics`` (when given) drops source topics
    the site has no topic for, since a keyword group needs a real topic to
    collect into. ``cap`` (when given) keeps at most that many rows, taken
    round-robin across scenarios (each scenario's first condition, then
    each one's second, ...), and lists every row left out in ``skipped``.
    """
    stop = _stop_words()
    per_scenario: List[List[dict]] = []
    skipped: List[dict] = []
    for wiley_topic, by_name in (protocols or {}).items():
        for scenario_name, p in (by_name or {}).items():
            rows: List[dict] = []
            per_scenario.append(rows)
            version = p.get("version")
            if version is None:
                skipped.append({"wiley_topic": wiley_topic, "scenario": scenario_name, "reason": "no version"})
                continue
            topics = protocol_watch_topics(p)
            usable = [t for t in topics if not known_topics or t in known_topics]
            for t in topics:
                if t not in usable:
                    skipped.append({"wiley_topic": wiley_topic, "scenario": scenario_name, "source_topic": t,
                                    "reason": "source topic is not a topic on this site"})
            for c in p.get("conditions") or []:
                intent = str(c.get("intent") or "").lower()
                if intent not in INTENTS or not c.get("id"):
                    skipped.append({"wiley_topic": wiley_topic, "scenario": scenario_name,
                                    "condition_id": c.get("id"), "reason": f"bad intent {intent!r}"})
                    continue
                kw = condition_keyword(c, stop)
                if not kw:
                    skipped.append({"wiley_topic": wiley_topic, "scenario": scenario_name,
                                    "condition_id": c["id"], "reason": "no usable keyword terms"})
                    continue
                for st in usable:
                    rows.append({"cadence": cadence, "period_label": period_label, "wiley_topic": wiley_topic,
                                 "source_topic": st, "scenario_key": p.get("scenario_key") or scenario_name,
                                 "condition_id": c["id"], "intent": intent, "keyword": kw,
                                 "protocol_version": int(version)})
    ordered: List[dict] = []
    for i in range(max((len(r) for r in per_scenario), default=0)):
        ordered.extend(r[i] for r in per_scenario if i < len(r))
    if cap is not None and len(ordered) > cap:
        for r in ordered[cap:]:
            skipped.append({"wiley_topic": r["wiley_topic"], "scenario": r["scenario_key"],
                            "condition_id": r["condition_id"], "source_topic": r["source_topic"],
                            "reason": f"over the site cap of {cap} condition keywords "
                                      "(directed retrieval still searches it each run)"})
        ordered = ordered[:cap]
    return ordered, skipped


def _row_key(r: dict) -> tuple:
    return (r["wiley_topic"], r["scenario_key"], r["condition_id"], r["source_topic"], int(r["protocol_version"]))


# ---------------------------------------------------------------------------
# Database
# ---------------------------------------------------------------------------

#: A mapping row whose keyword a person removed or edited. The sync never
#: re-adds or rewrites such a keyword for that condition in that period.
HAND_REMOVED = "keyword removed by hand"
HAND_EDITED = "keyword edited by hand"

#: How far back a deactivated mapping row is still swept, so hits that a
#: replaced keyword collected before its row was deactivated are screened.
RECENTLY_DEACTIVATED_DAYS = 14

LOCK_NAMESPACE = "wiley_condition_keywords"
#: pgbouncer's port. In transaction mode it hands each transaction to any
#: server session, so a session advisory lock taken through it does not hold.
PGBOUNCER_PORTS = {6432}
DIRECT_PG_PORT = 5432


def advisory_lock_url():
    """The database URL for a session advisory lock: the site's URL on the
    direct Postgres port. WILEY_LOCK_DB_PORT sets the port by hand; without
    it a pgbouncer port (6432) is swapped for 5432."""
    import os
    from sqlalchemy.engine import make_url
    from app.config.settings import db_settings
    url = make_url(db_settings.get_sync_database_url())
    port = (os.environ.get("WILEY_LOCK_DB_PORT") or "").strip()
    if port:
        return url.set(port=int(port))
    if url.port in PGBOUNCER_PORTS:
        return url.set(port=DIRECT_PG_PORT)
    return url

#: Decisions that only repeat what the admissions table already says. They
#: are counted per condition, not listed one by one.
REPEAT_DECISIONS = {"already_admitted"}
#: Decisions that leave a hit out for good (until the protocol changes).
REJECT_DECISIONS = {"screened_out", "out_of_window", "no_publication_date", "no_protocol"}
#: Decisions that leave a hit for the next sweep (Jev did not answer).
HELD_DECISIONS = {"held_jev_error", "held_jev_outage"}
#: The ledger's provider name for this channel.
LEDGER_PROVIDER = "condition_keyword"
#: Only NewsFirehose reads "a b OR c d" as OR of AND terms; the groups use it alone.
GROUP_PROVIDERS = ["newsfirehose"]


class ConditionStore:
    """Every read and write this module makes, so the logic can be tested
    against a fake. Groups and keywords go through the facade."""

    def __init__(self, db=None):
        if db is None:
            from app.database import get_database_instance
            db = get_database_instance()
        self.db = db
        self._evidence_store = None

    # -- helpers
    def _all(self, sql: str, params: Optional[dict] = None) -> List[dict]:
        from sqlalchemy import text
        return [dict(r) for r in self.db.facade._fetchall_with_rollback(text(sql), params or {}, mappings=True)]

    def _one(self, sql: str, params: Optional[dict] = None) -> Optional[dict]:
        from sqlalchemy import text
        r = self.db.facade._fetchone_with_rollback(text(sql), params or {}, mappings=True)
        return dict(r) if r else None

    def _exec(self, sql: str, params: Optional[dict] = None):
        from sqlalchemy import text
        return self.db.facade._execute_with_rollback(text(sql), params or {})

    def evidence_store(self):
        """Builder 3's store, for the protocols, admissions and Jev cache."""
        if self._evidence_store is None:
            from app.services.wiley_evidence_search import DbStore
            self._evidence_store = DbStore(self.db)
        return self._evidence_store

    # -- lock
    @contextmanager
    def lock(self, cadence: str, period_label: str):
        """A Postgres session advisory lock on (cadence, period), on its own
        connection. Yields True when taken, False when someone else holds it."""
        from sqlalchemy import create_engine, text
        from sqlalchemy.pool import NullPool
        engine = create_engine(advisory_lock_url(), poolclass=NullPool)
        conn = engine.connect()
        args = {"ns": LOCK_NAMESPACE, "k": f"{cadence}|{period_label}"}
        held = False
        try:
            held = bool(conn.execute(text("SELECT pg_try_advisory_lock(hashtext(:ns), hashtext(:k))"),
                                     args).scalar())
            conn.commit()
            yield held
        finally:
            try:
                if held:
                    conn.execute(text("SELECT pg_advisory_unlock(hashtext(:ns), hashtext(:k))"), args)
                    conn.commit()
            except Exception as e:  # noqa: BLE001 — closing the session frees it anyway
                logger.warning("condition keywords: unlock failed: %s", e)
            finally:
                conn.close()
                engine.dispose()

    # -- protocols and topics
    def protocols(self, cadence: str, period_label: str) -> Dict[str, Dict[str, dict]]:
        from app.services.wiley_evidence_search import latest_protocols
        return latest_protocols(cadence, period_label, store=self.evidence_store())

    def known_topics(self) -> set:
        try:
            from app.config.config import load_config
            return {t["name"] for t in (load_config().get("topics") or []) if t.get("name")}
        except Exception:  # noqa: BLE001
            return set()

    # -- groups and keywords
    def find_group(self, name: str) -> Optional[dict]:
        return self._one("SELECT id, topic, is_active FROM keyword_groups WHERE name = :n ORDER BY id LIMIT 1",
                         {"n": name})

    def create_group(self, name: str, topic: str, intent: str) -> int:
        gid = int(self.db.facade.create_group(name, topic))
        self._exec("UPDATE keyword_groups SET providers = :p, provider = :p1, source = 'news', updated_at = now() "
                   "WHERE id = :g", {"p": json.dumps(GROUP_PROVIDERS), "p1": GROUP_PROVIDERS[0], "g": gid})
        self._exec("INSERT INTO wiley_condition_groups (group_id, name, source_topic, intent) "
                   "VALUES (:g, :n, :t, :i) ON CONFLICT (group_id) DO NOTHING",
                   {"g": gid, "n": name, "t": topic, "i": intent})
        return gid

    def set_group_active(self, group_id: int, active: bool) -> None:
        """Pause or resume a group, and record that this module did it."""
        self._exec("UPDATE keyword_groups SET is_active = :a, updated_at = now() WHERE id = :g",
                   {"a": bool(active), "g": int(group_id)})
        self._exec("INSERT INTO wiley_condition_groups (group_id, name, paused_by_module, paused_at) "
                   "SELECT id, name, :p, CASE WHEN :p THEN now() END FROM keyword_groups WHERE id = :g "
                   "ON CONFLICT (group_id) DO UPDATE SET paused_by_module = EXCLUDED.paused_by_module, "
                   "paused_at = EXCLUDED.paused_at", {"p": not active, "g": int(group_id)})

    def paused_by_module(self, group_id: int) -> bool:
        r = self._one("SELECT paused_by_module FROM wiley_condition_groups WHERE group_id = :g", {"g": int(group_id)})
        return bool(r and r.get("paused_by_module"))

    def keyword_by_id(self, keyword_id: int) -> Optional[dict]:
        return self._one("SELECT id, group_id, keyword FROM monitored_keywords WHERE id = :k", {"k": int(keyword_id)})

    def keyword_id(self, group_id: int, keyword: str) -> Optional[int]:
        r = self._one("SELECT id FROM monitored_keywords WHERE group_id = :g AND keyword = :k ORDER BY id LIMIT 1",
                      {"g": int(group_id), "k": keyword})
        return int(r["id"]) if r else None

    def add_keyword(self, group_id: int, keyword: str) -> int:
        self.db.facade.add_keywords_to_group(group_id, keyword)
        kid = self.keyword_id(group_id, keyword)
        if kid is None:
            raise RuntimeError(f"keyword not found after insert: group {group_id}, {keyword!r}")
        return kid

    def delete_keyword(self, keyword_id: int) -> None:
        self.db.facade.delete_keyword(int(keyword_id))

    def group_keyword_count(self, group_id: int) -> int:
        r = self._one("SELECT count(*) AS n FROM monitored_keywords WHERE group_id = :g", {"g": int(group_id)})
        return int((r or {}).get("n") or 0)

    # -- mapping
    def mapping_rows(self, cadence: Optional[str] = None, period_label: Optional[str] = None,
                     active_only: bool = False) -> List[dict]:
        cond, params = [], {}
        if cadence is not None:
            cond.append("cadence = :c")
            params["c"] = cadence
        if period_label is not None:
            cond.append("period_label = :p")
            params["p"] = period_label
        if active_only:
            cond.append("active")
        where = (" WHERE " + " AND ".join(cond)) if cond else ""
        return self._all(f"SELECT * FROM wiley_condition_keywords{where} ORDER BY id", params)

    def active_periods(self) -> List[Tuple[str, str]]:
        return [(r["cadence"], r["period_label"]) for r in self._all(
            "SELECT DISTINCT cadence, period_label FROM wiley_condition_keywords WHERE active")]

    def upsert_mapping(self, row: dict) -> str:
        """'inserted' or 'updated'."""
        r = self._one(
            "INSERT INTO wiley_condition_keywords (cadence, period_label, wiley_topic, source_topic, scenario_key, "
            "condition_id, intent, group_id, keyword_id, keyword, protocol_version, hand_change, active) VALUES "
            "(:cadence, :period_label, :wiley_topic, :source_topic, :scenario_key, :condition_id, :intent, "
            ":group_id, :keyword_id, :keyword, :protocol_version, :hand_change, true) "
            "ON CONFLICT ON CONSTRAINT uq_wiley_condition_keywords "
            "DO UPDATE SET active = true, deactivated_at = NULL, group_id = EXCLUDED.group_id, "
            "keyword_id = EXCLUDED.keyword_id, keyword = EXCLUDED.keyword, intent = EXCLUDED.intent, "
            "hand_change = EXCLUDED.hand_change RETURNING (xmax = 0) AS inserted, id",
            {"hand_change": None, **row})
        return "inserted" if r and r.get("inserted") else "updated"

    def update_mapping_version(self, mapping_id: int, version: int) -> None:
        """Move a row to a newer protocol version whose keyword is the same."""
        self._exec("UPDATE wiley_condition_keywords SET protocol_version = :v WHERE id = :i",
                   {"v": int(version), "i": int(mapping_id)})

    def record_sweep(self, cadence: str, period_label: str, record: dict) -> int:
        """Write a sweep's intake decisions to ``wiley_evidence_ledger``, one
        row per condition. Returns the number of rows written."""
        es = self.evidence_store()
        rows = sweep_ledger_rows(cadence, period_label, record)
        for row in rows:
            es.insert_ledger(row)
        return len(rows)

    def deactivate_mappings(self, ids: List[int]) -> None:
        if ids:
            self._exec("UPDATE wiley_condition_keywords SET active = false, deactivated_at = now() "
                       "WHERE id = ANY(:i)", {"i": [int(i) for i in ids]})

    def keyword_in_use(self, keyword_id: int) -> bool:
        return bool(self._one("SELECT 1 AS x FROM wiley_condition_keywords WHERE active AND keyword_id = :k LIMIT 1",
                              {"k": int(keyword_id)}))

    # -- sweep
    def matches(self, cadence: str, period_label: str) -> List[dict]:
        """Every article a condition keyword of the period matched, whatever
        the relevance gate decided. Active rows plus rows deactivated in the
        last few days, so a replaced keyword's last hits are still screened.
        No date filter here: the caller counts undated and out-of-window rows."""
        return self._all(
            "SELECT m.id AS mapping_id, m.wiley_topic, m.source_topic, m.scenario_key, m.condition_id, m.intent, "
            "COALESCE(mk.keyword, m.keyword) AS keyword, m.keyword_id, m.group_id, m.protocol_version, "
            "m.active AS mapping_active, kam.article_uri AS uri, kam.detected_at, kam.relevance_status, "
            "a.title, a.summary, a.topic, a.publication_date, a.news_source, a.ingest_status "
            "FROM wiley_condition_keywords m "
            "JOIN keyword_article_matches kam ON kam.group_id = m.group_id "
            "AND CAST(m.keyword_id AS text) = ANY(string_to_array(kam.keyword_ids, ',')) "
            "JOIN articles a ON a.uri = kam.article_uri "
            "LEFT JOIN monitored_keywords mk ON mk.id = m.keyword_id "
            "WHERE m.cadence = :c AND m.period_label = :p AND (m.active OR m.deactivated_at >= now() - "
            f"interval '{int(RECENTLY_DEACTIVATED_DAYS)} days') ORDER BY m.id, kam.article_uri",
            {"c": cadence, "p": period_label})

    def admitted(self, cadence: str, period_label: str) -> set:
        return {(r["wiley_topic"], r["article_uri"]) for r in self._all(
            "SELECT wiley_topic, article_uri FROM wiley_article_admissions WHERE cadence = :c AND period_label = :p",
            {"c": cadence, "p": period_label})}

    def article_texts(self, uris: List[str]) -> Dict[str, str]:
        if not uris:
            return {}
        rows = self._all("SELECT uri, raw_markdown FROM raw_articles WHERE uri = ANY(:u)", {"u": list(uris)})
        from app.services.wiley_evidence_search import original_text
        # A stored scraper error is not the article's text.
        return {r["uri"]: original_text(r.get("raw_markdown")) for r in rows}

    def admit(self, cadence: str, period_label: str, wiley_topic: str, uri: str, *, reason: str,
              retrieval: dict) -> bool:
        return self.evidence_store().admit(cadence, period_label, wiley_topic, uri, admitted_by=ADMITTED_BY,
                                           reason=reason, retrieval=retrieval)

    def jev_cache_get(self, key: str):
        return self.evidence_store().jev_cache_get(key)

    def jev_cache_put(self, key: str, question: str, result) -> None:
        self.evidence_store().jev_cache_put(key, question, result)


def _cond_key(r: dict) -> tuple:
    """One condition watched in one source topic, across protocol versions."""
    return (r["wiley_topic"], r["scenario_key"], r["condition_id"], r["source_topic"])


def _status(out: dict) -> str:
    return "partial" if out.get("errors") else "ok"


# ---------------------------------------------------------------------------
# Sync
# ---------------------------------------------------------------------------

def _only_topics(protocols: Dict[str, Dict[str, dict]], topics: Optional[Iterable[str]]) -> Dict[str, Dict[str, dict]]:
    """The protocols of the monitored topics only. None means every topic."""
    if topics is None:
        return protocols
    keep = set(topics)
    return {t: v for t, v in (protocols or {}).items() if t in keep}


def sync_condition_keywords_blocking(cadence: str, period_label: str, *, store=None,
                                     dry_run: bool = False, topics: Optional[Iterable[str]] = None) -> dict:
    """Make the evidence-watch groups match the period's latest protocols.

    Adds a keyword per condition to the group of each source topic and
    intent, records the mapping, deactivates the mapping rows no current
    protocol calls for (a replaced version, a dropped source topic), and
    removes keywords no active row uses. With ``dry_run`` nothing is written.

    Hand changes win. A group someone paused stays paused. A keyword someone
    removed is not added back, and one someone edited is left as edited and
    still swept; both are reported in ``hand_changes``. Takes an advisory
    lock on the period and returns status ``locked`` when another run has it.

    ``topics`` (the Wiley topics being monitored) limits the plan; the rows
    of any other topic (archived, or with no forecast) are deactivated, so
    their keywords stop collecting. None means every topic with a protocol.

    A new protocol version that keeps a condition's keyword (a weekly
    window move changes only as_of) updates the row's protocol_version in
    place; a new row is made only when the keyword itself changes.
    """
    store = store or ConditionStore()
    if dry_run:
        return _sync(store, cadence, period_label, dry_run=True, topics=topics)
    with store.lock(cadence, period_label) as held:
        if not held:
            return {"cadence": cadence, "period_label": period_label, "status": "locked",
                    "reason": "another sync, sweep or retire of this period holds the lock"}
        return _sync(store, cadence, period_label, dry_run=False, topics=topics)


def _sync(store, cadence: str, period_label: str, *, dry_run: bool, topics: Optional[Iterable[str]] = None) -> dict:
    protocols = _only_topics(store.protocols(cadence, period_label), topics)
    # The cap is per site: active rows of other periods count against it.
    others = [r for r in store.mapping_rows(active_only=True)
              if (r.get("cadence"), r.get("period_label")) != (cadence, period_label)]
    cap = max(0, site_cap() - len(others))
    desired, skipped = plan_rows(protocols, cadence, period_label, store.known_topics() or None, cap=cap)
    out: Dict[str, Any] = {
        "cadence": cadence, "period_label": period_label, "dry_run": dry_run,
        "scenarios": sum(len(v or {}) for v in protocols.values()), "planned": len(desired),
        "cap": {"site": site_cap(), "other_periods": len(others), "this_period": cap,
                "over_cap": sum(1 for x in skipped if str(x.get("reason", "")).startswith("over the site cap"))},
        "skipped": skipped, "hand_changes": [], "groups_created": 0, "groups_resumed": 0, "keywords_added": 0,
        "mappings_inserted": 0, "mappings_updated": 0, "deactivated": 0, "keywords_removed": 0,
        "groups_paused": 0, "errors": []}
    existing = store.mapping_rows(cadence, period_label)
    desired_keys = {_row_key(r) for r in desired}
    if dry_run:
        have = {_row_key(r) for r in existing if r.get("active")}
        same_kw = {(_cond_key(r), r.get("keyword")) for r in existing if r.get("active") and not r.get("hand_change")}
        moved = {_row_key(r) for r in desired if _row_key(r) not in have and (_cond_key(r), r["keyword"]) in same_kw}
        out["mappings_inserted"] = len(desired_keys - have - moved)
        out["mappings_updated"] = len(moved)
        moved_conds = {k[:4] for k in moved}
        out["deactivated"] = len([r for r in existing if r.get("active") and _row_key(r) not in desired_keys
                                  and _cond_key(r) not in moved_conds])
        out["groups"] = sorted({group_name(r["source_topic"], r["intent"]) for r in desired})
        out["status"] = "dry_run"
        return out

    # The newest row of each condition and source topic: active first, else
    # the newest one that carries a hand change.
    prior: Dict[tuple, dict] = {}
    for r in sorted(existing, key=lambda x: (int(x.get("protocol_version") or 0), int(x.get("id") or 0))):
        if r.get("active") or r.get("hand_change"):
            k = _cond_key(r)
            if r.get("active") or not (prior.get(k) or {}).get("active"):
                prior[k] = r

    # Conditions whose old rows must stay as they are this run: the new row
    # failed, or its group was paused by hand.
    held_keys: set = set()
    kept_ids: set = set()
    groups: Dict[Tuple[str, str], Optional[int]] = {}
    for r in desired:
        gkey = (r["source_topic"], r["intent"])
        ckey = _cond_key(r)
        try:
            if gkey not in groups:
                groups[gkey] = _group_for(store, gkey, out)
            gid = groups[gkey]
            if gid is None:  # paused by hand
                held_keys.add(ckey)
                continue
            prev = prior.get(ckey)
            kid, hand = _keyword_for(store, r, gid, prev, out)
            if prev and prev.get("active") and prev.get("id") is not None \
                    and int(prev.get("protocol_version") or 0) != int(r["protocol_version"]) \
                    and prev.get("keyword") == r["keyword"] and prev.get("keyword_id") == kid \
                    and int(prev.get("group_id") or 0) == gid and prev.get("hand_change") == hand:
                # Same keyword under a newer version: move the row, no copy.
                store.update_mapping_version(int(prev["id"]), int(r["protocol_version"]))
                kept_ids.add(prev["id"])
                out["mappings_updated"] += 1
                continue
            res = store.upsert_mapping({**r, "group_id": gid, "keyword_id": kid, "hand_change": hand})
            out["mappings_inserted" if res == "inserted" else "mappings_updated"] += 1
        except Exception as e:  # noqa: BLE001
            held_keys.add(ckey)
            logger.warning("condition keywords: %s / %s failed: %s", r["condition_id"], r["source_topic"], e)
            out["errors"].append({"condition_id": r["condition_id"], "source_topic": r["source_topic"],
                                  "error": f"{type(e).__name__}: {e}"})

    # Deactivate only after the new rows are in, so a keyword the new
    # version keeps is still in use when the old rows let go of it.
    stale = [r for r in existing if r.get("active") and _row_key(r) not in desired_keys
             and r.get("id") not in kept_ids and _cond_key(r) not in held_keys]
    try:
        store.deactivate_mappings([r["id"] for r in stale])
        out["deactivated"] = len(stale)
        _release_keywords(store, stale, out)
    except Exception as e:  # noqa: BLE001
        out["errors"].append({"step": "deactivate", "error": f"{type(e).__name__}: {e}"})
    out["status"] = _status(out)
    return out


def _group_for(store, gkey: Tuple[str, str], out: dict) -> Optional[int]:
    """The group id for (source topic, intent); None when a person paused it."""
    name = group_name(*gkey)
    g = store.find_group(name)
    if not g:
        out["groups_created"] += 1
        return store.create_group(name, gkey[0], gkey[1])
    gid = int(g["id"])
    if g.get("is_active"):
        return gid
    if store.paused_by_module(gid):
        store.set_group_active(gid, True)
        out["groups_resumed"] += 1
        return gid
    out["skipped"].append({"group_id": gid, "group": name, "reason": "paused by hand"})
    return None


def _keyword_for(store, r: dict, gid: int, prev: Optional[dict], out: dict) -> Tuple[Optional[int], Optional[str]]:
    """(keyword id, hand change) for one planned row. The mapped keyword id
    comes first; text lookup only when nothing is mapped yet."""

    def report(kind: str, kid) -> None:
        out["hand_changes"].append({"condition_id": r["condition_id"], "source_topic": r["source_topic"],
                                    "wiley_topic": r["wiley_topic"], "keyword_id": kid, "change": kind,
                                    "planned": r["keyword"]})

    if prev and prev.get("hand_change"):
        report(prev["hand_change"], prev.get("keyword_id"))
        return prev.get("keyword_id"), prev["hand_change"]
    if prev and prev.get("keyword_id"):
        kid = int(prev["keyword_id"])
        kw = store.keyword_by_id(kid)
        if kw is None:
            report(HAND_REMOVED, kid)
            return None, HAND_REMOVED
        if kw.get("keyword") != prev.get("keyword") or int(kw.get("group_id") or 0) != int(prev.get("group_id") or 0):
            report(HAND_EDITED, kid)
            return kid, HAND_EDITED
        if prev.get("keyword") == r["keyword"] and int(prev.get("group_id") or 0) == gid:
            return kid, None
    kid = store.keyword_id(gid, r["keyword"])
    if kid is None:
        kid = store.add_keyword(gid, r["keyword"])
        out["keywords_added"] += 1
    return kid, None


def _release_keywords(store, rows: Iterable[dict], out: dict) -> None:
    """Remove keywords no active row uses; pause groups left empty. A keyword
    a person edited is left in place and reported."""
    touched_groups = set()
    for r in rows:
        if r.get("hand_change") == HAND_EDITED and r.get("keyword_id"):
            out.setdefault("left_by_hand", []).append({"keyword_id": r["keyword_id"], "group_id": r.get("group_id")})
    pairs = {(r.get("keyword_id"), r.get("group_id")) for r in rows
             if r.get("keyword_id") and not r.get("hand_change")}
    for kid, gid in pairs:
        try:
            if not store.keyword_in_use(kid):
                store.delete_keyword(kid)
                out["keywords_removed"] += 1
                if gid:
                    touched_groups.add(gid)
        except Exception as e:  # noqa: BLE001
            out["errors"].append({"keyword_id": kid, "error": f"{type(e).__name__}: {e}"})
    for gid in touched_groups:
        try:
            if store.group_keyword_count(gid) == 0:
                store.set_group_active(gid, False)
                out["groups_paused"] += 1
        except Exception as e:  # noqa: BLE001
            out["errors"].append({"group_id": gid, "error": f"{type(e).__name__}: {e}"})


def retire_period_blocking(cadence: str, period_label: str, *, store=None) -> dict:
    """Stop watching a period that is no longer monitored: deactivate its
    rows and remove keywords no other period uses."""
    store = store or ConditionStore()
    with store.lock(cadence, period_label) as held:
        if not held:
            return {"cadence": cadence, "period_label": period_label, "status": "locked",
                    "reason": "another sync, sweep or retire of this period holds the lock"}
        rows = [r for r in store.mapping_rows(cadence, period_label) if r.get("active")]
        out = {"cadence": cadence, "period_label": period_label, "deactivated": len(rows),
               "keywords_removed": 0, "groups_paused": 0, "errors": []}
        try:
            store.deactivate_mappings([r["id"] for r in rows])
            _release_keywords(store, rows, out)
        except Exception as e:  # noqa: BLE001
            out["errors"].append({"step": "deactivate", "error": f"{type(e).__name__}: {e}"})
        out["status"] = _status(out)
        return out


def retire_replaced_periods_blocking(active: Iterable[Tuple[str, str]], *, store=None) -> List[dict]:
    """Retire every period that still has active keywords but is not in
    ``active``. Only a period whose cadence has an active period is retired:
    a newer forecast replaced it. An empty or failed active list for a
    cadence retires nothing, so a read error cannot stop all collection."""
    store = store or ConditionStore()
    active = {(c, p) for c, p in active}
    cadences = {c for c, _ in active}
    out = []
    for cad, label in store.active_periods():
        if (cad, label) in active or cad not in cadences:
            continue
        out.append(retire_period_blocking(cad, label, store=store))
    return out


# ---------------------------------------------------------------------------
# Sweep
# ---------------------------------------------------------------------------

def _outage_rule():
    try:
        from app.services.wiley_evidence_search import outage_rule
        return outage_rule
    except Exception:  # noqa: BLE001
        return lambda tries, fails, consecutive: consecutive >= 20 or (fails >= 20 and fails >= 0.5 * max(1, tries))


def _protocol_index(protocols: Dict[str, Dict[str, dict]]) -> Dict[Tuple[str, str], dict]:
    idx = {}
    for topic, by_name in (protocols or {}).items():
        for name, p in (by_name or {}).items():
            idx[(topic, p.get("scenario_key") or name)] = p
    return idx


def _retrospective(detected_at, window_as_of: Optional[date]) -> Optional[bool]:
    """The contract's definition: retrospective when the find came after the
    protocol window's as_of. The find time is ``detected_at``, when the
    keyword group first matched the article. None when either is unknown."""
    detected = _parse_ts(detected_at)
    if not detected or not window_as_of:
        return None
    return detected.date() > window_as_of


def sweep_condition_hits_blocking(cadence: str, period_label: str, *, as_of: Optional[date] = None,
                                  store=None, jev=None, screen=None, topics: Optional[Iterable[str]] = None) -> dict:
    """Screen what the condition keywords collected and admit what bears on
    the claim.

    The window runs from each protocol's start to ``as_of`` (default today),
    since monitoring continues past the protocol's frozen as-of date. Jev
    answers are cached by content, so a weekly re-sweep asks nothing twice.
    An article already admitted for the Wiley topic is skipped.

    Only a hit Jev screened in is admitted. When Jev fails the hit is held
    (``held_jev_error``) and tried again at the next sweep, and the status is
    ``jev_errors``. Once the outage rule trips, Jev is not asked again this
    sweep and the rest are held as ``held_jev_outage``.

    ``topics`` limits the sweep to the monitored Wiley topics (None: all).
    One entry per (article, condition) with what happened to it
    (admitted, screened out with Jev's label, held, out of window...) goes
    to ``wiley_evidence_ledger``, one row per condition, so a hit left out
    keeps its reason for good. Hits already admitted are only counted.
    """
    store = store or ConditionStore()
    with store.lock(cadence, period_label) as held:
        if not held:
            return {"cadence": cadence, "period_label": period_label, "status": "locked",
                    "reason": "another sync, sweep or retire of this period holds the lock"}
        out = _sweep(store, cadence, period_label, as_of=as_of, jev=jev, screen=screen, topics=topics)
        _record_sweep(store, cadence, period_label, out)
        # The per-article list lives in the ledger; the caller gets counts.
        out["decisions_n"] = len(out.pop("decisions", None) or [])
        out["watched_n"] = len(out.pop("watched", None) or [])
        return out


def sweep_ledger_rows(cadence: str, period_label: str, record: dict) -> List[dict]:
    """One ``wiley_evidence_ledger`` row per (Wiley topic, scenario,
    condition) the sweep saw, with each hit's URI and decision in
    ``details.decisions``. Admissions the table already holds are counted
    (``already_admitted_n``), not listed again every week."""
    swept_at = record.get("swept_at") or _now().isoformat()
    as_of = parse_day(record.get("as_of"))
    windows = record.get("windows") or {}
    groups: Dict[Tuple[Any, Any, Any], List[dict]] = {}
    for d in record.get("decisions") or []:
        if isinstance(d, dict):
            groups.setdefault((d.get("wiley_topic"), d.get("scenario_key"), d.get("condition_id")), []).append(d)
    # A condition whose only hits were already admitted still gets its row.
    repeats = {tuple(k.split(" | ", 2)): int(v) for k, v in (record.get("repeats_by_condition") or {}).items()}
    for key in repeats:
        groups.setdefault(key, [])
    # Every watched condition gets a row, so an empty sweep reads as
    # zero_results, not as a condition nobody watched.
    watched: Dict[Tuple[Any, Any, Any], dict] = {}
    for w in record.get("watched") or []:
        if isinstance(w, dict):
            key = (w.get("wiley_topic"), w.get("scenario_key"), w.get("condition_id"))
            watched[key] = w
            groups.setdefault(key, [])
    rows = []
    for (topic, skey, cid), ds in groups.items():
        if not topic:
            continue
        reasons: Dict[str, int] = {}
        for d in ds:
            what = d.get("decision") or "unknown"
            if what == "screened_out" and d.get("label"):
                what = f"screened_{d['label']}"
            reasons[what] = reasons.get(what, 0) + 1
        held = [d for d in ds if d.get("decision") in HELD_DECISIONS]
        admitted = [d.get("uri") for d in ds if d.get("admission") == "admitted"]
        n_rep = repeats.get((topic, skey, cid), 0)
        w_end = parse_day(windows.get(f"{topic} | {skey}"))
        w = watched.get((topic, skey, cid)) or {}
        keywords = sorted({d.get("keyword") for d in ds if d.get("keyword")} | set(w.get("keywords") or []))
        first = ds[0] if ds else {"intent": w.get("intent"), "protocol_version": w.get("protocol_version"),
                                   "scenario_name": w.get("scenario_name")}
        rows.append({
            "cadence": cadence, "period_label": period_label, "topic": topic, "scenario_key": skey,
            "scenario_name": first.get("scenario_name"), "component_id": None, "condition_id": cid,
            "protocol_version": first.get("protocol_version"), "intent": first.get("intent"),
            "provider": LEDGER_PROVIDER, "submitted_query": " | ".join(keywords) or None,
            "executed_query": None, "round": None, "started_at": None, "finished_at": swept_at, "limit_n": None,
            # A held hit is asked again at the next sweep: the row says so.
            "state": "failed" if held else ("succeeded" if ds or n_rep else "zero_results"),
            "results_n": len(ds) + n_rep, "unique_sources": 0, "fetched_n": 0, "admitted_n": len(admitted),
            "rejected_n": sum(1 for d in ds if d.get("decision") in REJECT_DECISIONS), "events_n": 0,
            "link_outcomes": None, "fallback_of": None,
            "error": f"{len(held)} hits held: Jev did not answer; the next sweep asks again" if held else None,
            # As the search: retrospective when the sweep ran after the window's end.
            "retrospective": bool(as_of and w_end and as_of > w_end) if w_end else True,
            "details": {"run_id": f"condition_sweep:{swept_at}", "lane": LEDGER_PROVIDER,
                        "sweep_status": record.get("status"), "as_of": record.get("as_of"),
                        "rejected_reasons": reasons, "already_admitted_n": n_rep,
                        "admitted_uris": admitted, "decisions": ds}})
    return rows


def _record_sweep(store, cadence: str, period_label: str, out: dict) -> None:
    """Save the sweep record; a failed save is an error on the sweep."""
    fn = getattr(store, "record_sweep", None)
    if fn is None:
        return
    rec = {k: v for k, v in out.items() if k != "decisions"}
    # Already-admitted hits are counted per condition, not listed every week.
    rec["decisions_n"] = len(out.get("decisions") or [])
    rec["decisions"] = [d for d in out.get("decisions") or [] if d.get("decision") not in REPEAT_DECISIONS]
    rec["repeats"] = {k: out[k] for k in REPEAT_DECISIONS if out.get(k)}
    by_cond: Dict[str, int] = {}
    for d in out.get("decisions") or []:
        if d.get("decision") in REPEAT_DECISIONS:
            k = f"{d.get('wiley_topic')} | {d.get('scenario_key')} | {d.get('condition_id')}"
            by_cond[k] = by_cond.get(k, 0) + 1
    rec["repeats_by_condition"] = by_cond
    try:
        fn(cadence, period_label, rec)
        out["recorded"] = True
    except Exception as e:  # noqa: BLE001
        logger.warning("condition keywords: sweep record not saved: %s", e)
        out.setdefault("errors", []).append({"step": "record_sweep", "error": f"{type(e).__name__}: {e}"})
        if out.get("status") == "ok":
            out["status"] = "partial"


def _watched_conditions(store, cadence: str, period_label: str, keep_topics) -> List[dict]:
    """Every condition the period's active keyword rows watch, so the
    ledger gets a row for a condition that collected nothing."""
    fn = getattr(store, "mapping_rows", None)
    if fn is None:
        return []
    try:
        rows = fn(cadence, period_label, active_only=True) or []
    except Exception as e:  # noqa: BLE001
        logger.warning("condition keywords: watched conditions not read: %s", e)
        return []
    by: Dict[Tuple[Any, Any, Any], dict] = {}
    for r in rows:
        if keep_topics is not None and r.get("wiley_topic") not in keep_topics:
            continue
        k = (r.get("wiley_topic"), r.get("scenario_key"), r.get("condition_id"))
        w = by.setdefault(k, {"wiley_topic": k[0], "scenario_key": k[1], "condition_id": k[2],
                              "intent": r.get("intent"), "protocol_version": r.get("protocol_version"),
                              "keywords": []})
        if r.get("keyword") and r["keyword"] not in w["keywords"]:
            w["keywords"].append(r["keyword"])
    return list(by.values())


def _sweep(store, cadence: str, period_label: str, *, as_of, jev, screen,
           topics: Optional[Iterable[str]] = None) -> dict:
    end = as_of or date.today()
    if screen is None or jev is None:
        from app.services.wiley_evidence_search import JevCache, screen_hit
        jev = jev or JevCache(store)
        screen = screen or screen_hit
    outage = _outage_rule()

    protocols = _protocol_index(_only_topics(store.protocols(cadence, period_label), topics))
    keep_topics = set(topics) if topics is not None else None
    starts, as_ofs = {}, {}
    for key, p in protocols.items():
        s = parse_day((p.get("window") or {}).get("start"))
        if s:
            starts[key] = s
            as_ofs[key] = parse_day((p.get("window") or {}).get("as_of"))
    out: Dict[str, Any] = {
        "cadence": cadence, "period_label": period_label, "as_of": end.isoformat(), "matches": 0,
        "no_publication_date": 0, "out_of_window": 0, "already_admitted": 0, "no_protocol": 0, "pairs": 0,
        "labels": {}, "admitted": 0, "rejected": 0, "held_jev_error": 0, "held_jev_outage": 0,
        "jev_errors": 0, "by_condition": {}, "errors": [], "swept_at": _now().isoformat(),
        "topics": sorted(keep_topics) if keep_topics is not None else None, "decisions": []}
    # Each scenario's window end, so the ledger rows say whether the sweep
    # ran after it (retrospective).
    out["windows"] = {f"{t} | {k}": v.isoformat() for (t, k), v in as_ofs.items() if v}
    if not starts:
        out["status"] = "no_protocols"
        return out
    out["watched"] = _watched_conditions(store, cadence, period_label, keep_topics)
    for w in out["watched"]:
        w["scenario_name"] = (protocols.get((w["wiley_topic"], w["scenario_key"])) or {}).get("scenario_name")
    rows = [m for m in store.matches(cadence, period_label)
            if keep_topics is None or m["wiley_topic"] in keep_topics]
    out["match_rows"] = len(rows)
    admitted = store.admitted(cadence, period_label)

    def decide(m, what: str, **extra) -> dict:
        d = {"uri": m["uri"], "wiley_topic": m["wiley_topic"], "scenario_key": m["scenario_key"],
             "condition_id": m["condition_id"], "publication_date": str(m.get("publication_date") or "") or None,
             "intent": m.get("intent"), "keyword": m.get("keyword"), "protocol_version": m.get("protocol_version"),
             "decision": what, **extra}
        out["decisions"].append(d)
        return d

    # (wiley topic, uri) -> {(scenario_key, condition_id): [match rows]}
    work: Dict[Tuple[str, str], Dict[Tuple[str, str], List[dict]]] = {}
    seen_pairs: set = set()
    for m in rows:
        # A keyword moved to a new row (or a replaced row still swept) sees
        # the same hit twice; count each (condition, article) once.
        pair = (m["wiley_topic"], m["scenario_key"], m["condition_id"], m["uri"])
        if pair in seen_pairs:
            if (m["wiley_topic"], m["uri"]) in work and \
                    (m["scenario_key"], m["condition_id"]) in work[(m["wiley_topic"], m["uri"])]:
                work[(m["wiley_topic"], m["uri"])][(m["scenario_key"], m["condition_id"])].append(m)
            continue
        seen_pairs.add(pair)
        out["matches"] += 1
        pkey = (m["wiley_topic"], m["scenario_key"])
        if pkey not in protocols or pkey not in starts:
            out["no_protocol"] += 1
            decide(m, "no_protocol")
            continue
        if parse_day(m.get("publication_date")) is None:
            out["no_publication_date"] += 1
            decide(m, "no_publication_date")
            continue
        if not in_window(m.get("publication_date"), starts[pkey], end):
            out["out_of_window"] += 1
            decide(m, "out_of_window")
            continue
        if (m["wiley_topic"], m["uri"]) in admitted:
            out["already_admitted"] += 1
            decide(m, "already_admitted")
            continue
        work.setdefault((m["wiley_topic"], m["uri"]), {}).setdefault((m["scenario_key"], m["condition_id"]),
                                                                       []).append(m)

    from app.services.wiley_evidence_search import original_text
    texts = store.article_texts(sorted({uri for _, uri in work}))
    tries = fails = consecutive = 0
    down = False
    for (wiley_topic, uri), by_cond in work.items():
        kept: List[dict] = []
        screened_in: List[dict] = []
        screened_out = held = False
        for (scenario_key, condition_id), ms in by_cond.items():
            p = protocols[(wiley_topic, scenario_key)]
            cond = next((c for c in p.get("conditions") or [] if c.get("id") == condition_id), None)
            # Prefer an active row for the provenance.
            m = sorted(ms, key=lambda x: not x.get("mapping_active", True))[0]
            stat = out["by_condition"].setdefault(f"{wiley_topic} | {scenario_key} | {condition_id}",
                                                  {"pairs": 0, "kept": 0})
            if cond is None:
                out["no_protocol"] += 1
                decide(m, "no_protocol", reason="condition not in the current protocol")
                continue
            if down:
                out["held_jev_outage"] += 1
                held = True
                decide(m, "held_jev_outage")
                continue
            hit = {"uri": uri, "title": m.get("title") or "", "summary": m.get("summary") or "",
                   "content": original_text(texts.get(uri))}
            res = screen(jev, p, cond, hit)
            out["pairs"] += 1
            stat["pairs"] += 1
            label = res.get("label") or "unscreened"
            out["labels"][label] = out["labels"].get(label, 0) + 1
            if not res.get("cached"):
                tries += 1
                if label == "unscreened":
                    fails += 1
                    consecutive += 1
                else:
                    consecutive = 0
            if label == "unscreened":
                # Not admitted: the next sweep tries it again.
                out["jev_errors"] += 1
                out["held_jev_error"] += 1
                held = True
                decide(m, "held_jev_error", error=str(res.get("error") or "")[:200] or None)
                if outage(tries, fails, consecutive):
                    down = True
                continue
            # The same admission rule as the directed search: a challenge
            # probability at the floor keeps a hit the top label would drop.
            from app.services.wiley_evidence_search import admit_reason
            admitted_on = admit_reason(label, res.get("p"), m["intent"])
            d = decide(m, "screened_in" if admitted_on else "screened_out", label=label, p=res.get("p"),
                       admitted_on=admitted_on)
            if admitted_on:
                screened_in.append(d)
                stat["kept"] += 1
                kept.append({"scenario_key": scenario_key, "scenario_name": p.get("scenario_name"),
                             "condition_id": condition_id, "intent": m["intent"],
                             "keywords": sorted({x["keyword"] for x in ms}),
                             "source_topics": sorted({x["source_topic"] for x in ms}),
                             "protocol_version": m.get("protocol_version"),
                             "screen": {"label": label, "p": res.get("p"), "cached": bool(res.get("cached"))},
                             "match": m})
            else:
                screened_out = True
        if not kept:
            if screened_out and not held:
                out["rejected"] += 1
            continue
        head, m = kept[0], kept[0]["match"]
        pkey = (wiley_topic, head["scenario_key"])
        retrieval = {
            "kind": "condition_keyword", "condition_id": head["condition_id"], "intent": head["intent"],
            "keyword": head["keywords"][0], "scenario_key": head["scenario_key"],
            "scenario_name": head["scenario_name"], "source_topic": head["source_topics"][0],
            "protocol_version": head["protocol_version"], "group_id": m.get("group_id"),
            "keyword_id": m.get("keyword_id"), "screen": head["screen"],
            "publication_date": m.get("publication_date"), "detected_at": str(m.get("detected_at") or "") or None,
            "stored_topic": m.get("topic"), "ingest_status": m.get("ingest_status"),
            "relevance_status": m.get("relevance_status"),
            "retrospective": _retrospective(m.get("detected_at"), as_ofs.get(pkey)),
            "retrospective_basis": "detected_at (first match of the article in this keyword group) "
                                   "after the protocol window.as_of",
            "swept_at": out["swept_at"],
            "window": {"start": starts[pkey].isoformat(), "as_of": end.isoformat()},
            "hits": [{k: v for k, v in h.items() if k != "match"} for h in kept],
        }
        reason = f"condition keyword: Jev {head['screen']['label']} for {head['condition_id']}"
        try:
            if store.admit(cadence, period_label, wiley_topic, uri, reason=reason, retrieval=retrieval):
                out["admitted"] += 1
                result = "admitted"
            else:
                out["already_admitted"] += 1
                result = "already_admitted"
        except Exception as e:  # noqa: BLE001
            out["errors"].append({"uri": uri, "error": f"{type(e).__name__}: {e}"})
            result = "admit_failed"
        for d in screened_in:
            d["admission"] = result
    out["jev_outage"] = down
    out["jev"] = {"calls": getattr(jev, "calls", None), "cache_hits": getattr(jev, "hits", None),
                  "failures": getattr(jev, "failures", None)}
    if down:
        out["status"] = "jev_outage"
    elif out["jev_errors"]:
        out["status"] = "jev_errors"
    else:
        out["status"] = _status(out)
    return out


#: Sweep statuses that are not a failure.
OK_STATUSES = {"ok", "no_protocols", "dry_run"}


# ---------------------------------------------------------------------------
# Async entry points
# ---------------------------------------------------------------------------

async def sync_condition_keywords(cadence: str, period_label: str, **kw) -> dict:
    return await asyncio.to_thread(sync_condition_keywords_blocking, cadence, period_label, **kw)


async def sweep_condition_hits(cadence: str, period_label: str, **kw) -> dict:
    return await asyncio.to_thread(sweep_condition_hits_blocking, cadence, period_label, **kw)


async def retire_period(cadence: str, period_label: str, **kw) -> dict:
    return await asyncio.to_thread(retire_period_blocking, cadence, period_label, **kw)


async def retire_replaced_periods(active: Iterable[Tuple[str, str]], **kw) -> List[dict]:
    return await asyncio.to_thread(retire_replaced_periods_blocking, list(active), **kw)
