#!/usr/bin/env python3
"""Measure the relevance gate's false rejects for the Wiley topics (plan Step 4.3).

About 90% of collected articles are rejected, mostly correctly, but some
on-topic items go too. This script measures how often, and where. It
changes nothing in the database: it reads, asks a model, and writes a CSV
and a summary.

For each Wiley topic it samples rejected articles published in the window:

- the rejects closest to each evidence-protocol condition (``--near-k`` per
  condition, by embedding distance), so the sample covers the articles that
  matter most to a scenario in both directions;
- ``--random`` rejects drawn at random (seeded), which give the unbiased
  false-reject rate for the topic.

A model (``--model``, default the fast tier, bedrock-kimi-k2-5 on Bedrock)
then re-judges each against the
neutral definition of the article's own topic from config.json, the same
question the gate answered, and for the relevant ones says whether it bears
on a scenario: supports, challenges, mixed or neither.

Each article's rejection path is read from the row and the ledgers:

- ``no_text``: the gate had (almost) nothing but a headline to read;
- ``ledger``: the rejected-candidates ledger has an entry for the URL under
  the current GATE_IMPLEMENTATION_VERSION. Ingest reuses an entry only when
  its group and its hash of terms, threshold and model route still match;
  this script does not recompute that hash, so ``ledger`` is an upper bound
  on the rejections re-ingesting would not reopen (column
  ``ledger_entry_v1``);
- ``final_gate``: the article passed the quick gate, was analysed, and the
  final gate rejected it;
- ``quick_gate``: rejected on title and summary before any analysis.

    .venv/bin/python scripts/wiley_gate_measure.py --start 2026-09-21 --as-of 2026-10-19 \
        --out-dir /tmp/gate [--cadence quarterly --period "Q4 2026"] [--dry-run]

``--dry-run`` samples and classifies but makes no model calls. The period
label is the bundle's ("Q4 2026"); a label with no stored protocols is
reported, and the conditions then come from the overlays.

When ``--max-calls`` runs out before the random sample is judged, the
rest of the sample is unjudged and what was judged is ordered by article
topic, not random, so that topic's random rate is withheld (``partial``).
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import os
import sys
import time
from collections import defaultdict
from datetime import date
from typing import Callable, Optional

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

PATHS = ("no_text", "ledger", "final_gate", "quick_gate")
DIRECTIONS = ("supports", "challenges", "mixed", "neither")
#: The gate's own "too short to judge" length (INGEST_MIN_GATE_TEXT_CHARS).
MIN_GATE_TEXT = 80

CSV_FIELDS = ("wiley_topic", "article_topic", "uri", "title", "publication_date", "sample",
              "condition_id", "condition_scenario", "condition_intent", "distance", "path",
              "engine", "ledger_entry_v1", "gate_score", "relevant", "direction", "scenario",
              "reason", "judge_error", "judge_model", "judge_model_identity", "judge_read")

#: What the judge read for each article, and against what. Written to every
#: CSV row, so a recovery made from the CSV can record it.
JUDGE_READ = ("title and the first 900 characters of the summary, judged against the "
              "definition of the article's own topic (article_topic)")


# ── Rejection path ─────────────────────────────────────────────────────────

def parse_engine(explanation: Optional[str], reading_method: Optional[str] = None,
                 decision_engine: Optional[str] = None) -> str:
    """Which scorer rejected the row, from the most specific record there is."""
    if decision_engine:
        return str(decision_engine)
    if reading_method:
        return str(reading_method)
    e = (explanation or "").strip()
    if e.startswith("Hybrid scoring:"):
        inner = e.split(":", 1)[1].strip()
        return inner.split(" ", 1)[0] or "hybrid"
    if e.startswith("Brand coverage:"):
        return "brand_decision"
    if e.startswith("Retail deal listing"):
        return "deal_listing"
    if e.startswith("Enrichment failed"):
        return "no_text_guard"
    if e.startswith("Relevance check failed"):
        return "check_failed"
    return "other" if e else "unknown"


def classify_rejection_path(row: dict, ledger_held: Optional[bool]) -> str:
    """One path per rejected row, in this order: no_text, ledger, final_gate, quick_gate.

    The ledger only records quick-gate rejections, so ``ledger`` is the part
    of the quick gate that re-ingesting cannot reopen.
    """
    text = (row.get("summary") or "").strip()
    expl = row.get("overall_match_explanation") or ""
    if row.get("ingest_status") == "enrichment_failed" or len(text) < MIN_GATE_TEXT \
            or expl.startswith("Enrichment failed: the source returned no summary"):
        return "no_text"
    if ledger_held:
        return "ledger"
    # Only the final gate runs after the analysis, which sets these.
    if row.get("analyzed") or row.get("category") or row.get("sentiment") or row.get("future_signal"):
        return "final_gate"
    return "quick_gate"


def ledger_status(conn, uris: list) -> dict:
    """{uri: True/False}: the ledger has an entry for the URL under the
    current implementation version (any group, any terms hash). None values
    when the site has no ledger table. An entry under old terms or another
    group is not reused by ingest, so True means "may be held", not "held"."""
    from sqlalchemy import text
    try:
        from app.collectors.url_identity import canonical_url
        from app.services.rejected_candidates import GATE_IMPLEMENTATION_VERSION
    except Exception:
        return {u: None for u in uris}
    exists = conn.execute(text("SELECT to_regclass('public.rejected_candidates') IS NOT NULL")).scalar()
    if not exists:
        return {u: None for u in uris}
    by_canon = {canonical_url(u): u for u in uris if canonical_url(u)}
    rows = conn.execute(text("SELECT canonical_url, gate_version FROM rejected_candidates "
                             "WHERE canonical_url = ANY(:c)"), {"c": list(by_canon)}).fetchall()
    held = {by_canon[r[0]] for r in rows
            if r[0] in by_canon and str(r[1] or "").startswith(GATE_IMPLEMENTATION_VERSION + ":")}
    return {u: (u in held) for u in uris}


def reading_methods(conn, uris: list) -> dict:
    """{uri: method} from relevance_confidence_readings where the site links
    readings to articles (column article_uri, ts_012)."""
    from sqlalchemy import text
    has = conn.execute(text(
        "SELECT 1 FROM information_schema.columns WHERE table_name = 'relevance_confidence_readings' "
        "AND column_name = 'article_uri'")).fetchone()
    if not has or not uris:
        return {}
    rows = conn.execute(text("""
        SELECT DISTINCT ON (article_uri) article_uri, method
          FROM relevance_confidence_readings WHERE article_uri = ANY(:u)
         ORDER BY article_uri, recorded_at DESC
    """), {"u": list(uris)}).fetchall()
    return {r[0]: r[1] for r in rows}


# ── Sampling ───────────────────────────────────────────────────────────────

_ROW_COLS = ("uri, title, summary, topic, publication_date, ingest_status, analyzed, category, "
             "sentiment, future_signal, topic_alignment_score, overall_match_explanation")


def _base_where() -> str:
    from app.services.wiley_evidence_window import window_clause
    # A no-text row is stored as enrichment_failed before any gate; other
    # enrichment failures passed the gates and are not rejects.
    return ("topic = ANY(:topics) AND (ingest_status = 'filtered_relevance' OR "
            "(ingest_status = 'enrichment_failed' AND overall_match_explanation LIKE "
            "'Enrichment failed: the source returned no summary%')) "
            f"AND {window_clause('publication_date')}")


def random_sql() -> str:
    return (f"SELECT {_ROW_COLS} FROM articles WHERE {_base_where()} "
            "ORDER BY md5(uri || :seed) LIMIT :n")


def near_sql() -> str:
    # MATERIALIZED keeps the planner off the HNSW index: an index scan
    # returns its ef_search nearest rows across all topics and then filters,
    # which starves a small topic (see vector_store_pgvector).
    return (f"WITH cand AS MATERIALIZED (SELECT {_ROW_COLS}, embedding FROM articles "
            f"WHERE {_base_where()} AND embedding IS NOT NULL) "
            f"SELECT {_ROW_COLS}, (embedding <=> CAST(:qv AS vector)) AS distance FROM cand "
            "ORDER BY distance LIMIT :k")


def count_sql() -> str:
    return f"SELECT COUNT(*) AS n, COUNT(embedding) AS embedded FROM articles WHERE {_base_where()}"


def conditions_for(wiley_topic: str, protocols: Optional[dict], overlay: Optional[dict]) -> list[dict]:
    """[{id, scenario, intent, text}] from the protocols, else from the overlay."""
    out: list[dict] = []
    for name, proto in (protocols or {}).items():
        for c in (proto or {}).get("conditions") or []:
            if not isinstance(c, dict):
                continue
            t = (c.get("observable") or c.get("text") or "").strip()
            if t:
                out.append({"id": c.get("id") or f"{name}:{len(out)}", "scenario": name,
                            "intent": (c.get("intent") or "").lower() or "unknown", "text": t})
    if out:
        return out
    for key, meta in ((overlay or {}).get("deck_scenarios") or {}).items():
        name = meta.get("deck_scenario_name") or key
        if meta.get("primary_signal"):
            out.append({"id": f"{key}:overlay_support", "scenario": name, "intent": "support",
                        "text": meta["primary_signal"]})
        fork = meta.get("decision_fork")
        if isinstance(fork, str):
            try:
                import ast
                fork = ast.literal_eval(fork)
            except Exception:
                fork = {}
        ch = " ".join(x for x in [meta.get("minority_view") or "",
                                  (fork or {}).get("adverse") or "" if isinstance(fork, dict) else ""] if x)
        if ch.strip():
            out.append({"id": f"{key}:overlay_challenge", "scenario": name, "intent": "challenge",
                        "text": ch.strip()})
    return out


def sample_topic(conn, *, topics: list, start: date, as_of: date, conditions: list,
                 near_k: int, random_n: int, seed: str,
                 embed: Callable[[str], list]) -> list[dict]:
    """Random sample plus the nearest rejects per condition; one row per (article, sample)."""
    from sqlalchemy import text
    base = {"topics": list(topics), "win_start": start, "win_end": as_of}
    out: list[dict] = []
    for r in conn.execute(text(random_sql()), dict(base, seed=seed, n=random_n)).mappings().all():
        out.append(dict(r, sample="random"))
    seen_near: set = set()
    for c in conditions if near_k > 0 else []:
        vec = embed(c["text"])
        qv = "[" + ",".join(str(x) for x in vec) + "]"
        for r in conn.execute(text(near_sql()), dict(base, qv=qv, k=near_k)).mappings().all():
            if (r["uri"], c["id"]) in seen_near:
                continue
            seen_near.add((r["uri"], c["id"]))
            out.append(dict(r, sample="near_condition", condition_id=c["id"],
                            condition_scenario=c["scenario"], condition_intent=c["intent"],
                            distance=float(r["distance"])))
    return out


# ── Judging ────────────────────────────────────────────────────────────────

JUDGE_SYSTEM = (
    "You audit an automatic relevance filter that rejected the news articles below. "
    "For each article decide whether it is relevant to the topic as the definition states it. "
    "Judge only against the definition: an article is relevant if a reader following this topic "
    "would want it, whatever its tone or which way it points. Do not treat agreement or "
    "disagreement with any scenario as relevance.\n"
    "Then, for relevant articles only, say how it bears on the scenarios listed: 'supports' "
    "(something happened that moves toward a scenario), 'challenges' (something happened that "
    "moves away from one), 'mixed', or 'neither'. Name the scenario it bears on most.\n"
    "Reply with JSON only: {\"items\": [{\"id\": <id>, \"relevant\": true|false, "
    "\"direction\": \"supports|challenges|mixed|neither\", \"scenario\": <name or null>, "
    "\"reason\": <one short sentence>}]}"
)


def judge_prompt(topic_name: str, definition: str, scenarios: list, articles: list) -> list:
    lines = [f"Topic: {topic_name}", f"Definition: {definition}", "", "Scenarios:"]
    lines += [f"- {s}" for s in scenarios] or ["- (none)"]
    lines += ["", "Articles:"]
    for i, a in enumerate(articles):
        lines.append(json.dumps({"id": i, "title": (a.get("title") or "")[:300],
                                 "date": str(a.get("publication_date") or "")[:10],
                                 "summary": (a.get("summary") or "")[:900]}, ensure_ascii=False))
    return [{"role": "system", "content": JUDGE_SYSTEM}, {"role": "user", "content": "\n".join(lines)}]


def parse_relevant(value) -> Optional[bool]:
    """The judge's ``relevant`` field as a bool: JSON true/false, or the
    strings "true"/"false" in any case. Anything else (missing, "no",
    "yes", 1) is no verdict: ``bool("false")`` is True, and a string reply
    once admitted an article the judge had rejected."""
    if value is True or value is False:
        return value
    if isinstance(value, str):
        v = value.strip().lower()
        if v == "true":
            return True
        if v == "false":
            return False
    return None


def parse_judgments(reply: str, n: int) -> list[Optional[dict]]:
    """One judgment per article id 0..n-1; None where the reply has none.
    An item whose ``relevant`` field is not a readable bool keeps its place
    with ``relevant`` None and a ``judge_error`` saying what was there."""
    from app.ai_models import extract_json_response
    data = extract_json_response(reply)
    items = data.get("items") if isinstance(data, dict) else data
    out: list[Optional[dict]] = [None] * n
    for it in items or []:
        if not isinstance(it, dict):
            continue
        try:
            i = int(it.get("id"))
        except Exception:
            continue
        if 0 <= i < n:
            d = str(it.get("direction") or "neither").lower()
            rel = parse_relevant(it.get("relevant"))
            row = {"relevant": rel,
                   "direction": d if d in DIRECTIONS else "neither",
                   "scenario": it.get("scenario"), "reason": (it.get("reason") or "")[:300]}
            if rel is None:
                row["judge_error"] = f"relevant field unreadable: {it.get('relevant')!r}"[:200]
            out[i] = row
    return out


# ── Summary ────────────────────────────────────────────────────────────────

def wilson(k: int, n: int, z: float = 1.96) -> Optional[tuple]:
    """95% interval for a proportion k/n (Wilson). None when n is 0."""
    if n <= 0:
        return None
    p = k / n
    den = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / den
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / den
    return (round(max(0.0, centre - half), 4), round(min(1.0, centre + half), 4))


#: The judge_error a row gets when --max-calls ran out before its turn.
BUDGET_ERROR = "max-calls budget reached"


def _rate(rows: list) -> dict:
    judged = [r for r in rows if r.get("relevant") is not None]
    k = sum(1 for r in judged if r["relevant"])
    n = len(judged)
    return {"sampled": len(rows), "judged": n, "wrongly_rejected": k,
            "rate": round(k / n, 4) if n else None, "interval_95": wilson(k, n)}


#: The random rate is withheld when judge errors left more than this share
#: of the sample unjudged. Judging runs topic by topic, so a failure part
#: way through drops whole later topics, and what is left is not a random
#: draw. The same limit the assessment puts on its own judge
#: (forecast_assessment_service.JUDGE_MAX_ERROR_RATE).
RANDOM_MAX_UNJUDGED_SHARE = 0.05


def _random_rate(rows: list) -> dict:
    """The random sample's rate. When the call budget cut the sample short,
    the judged rows are the first article topics' rows, not a random draw,
    so the rate and interval are withheld and ``partial`` is set. Judge
    errors (a failed call, no verdict in the reply) are counted in
    ``unjudged`` and ``judge_failed``; past RANDOM_MAX_UNJUDGED_SHARE they
    withhold the rate too, and below it the rate stands with the loss
    recorded for the limits to state."""
    out = _rate(rows)
    out["unjudged"] = out["sampled"] - out["judged"]
    out["partial"] = out["unjudged"] > 0
    out["budget_cut"] = sum(1 for r in rows if r.get("judge_error") == BUDGET_ERROR)
    out["judge_failed"] = out["unjudged"] - out["budget_cut"]
    out["withheld_reason"] = None
    if out["budget_cut"]:
        out["withheld_reason"] = "budget"
    elif out["sampled"] and out["unjudged"] / out["sampled"] > RANDOM_MAX_UNJUDGED_SHARE:
        out["withheld_reason"] = "judge_errors"
    if out["withheld_reason"] and out["rate"] is not None:
        out["rate_of_judged"] = out["rate"]
        out["rate"], out["interval_95"] = None, None
    return out


def summarise(rows: list, window_rejects: dict) -> dict:
    """Per Wiley topic: the random-sample rate (and what it implies for the
    window), and the rates by rejection path, condition intent and judged
    direction."""
    out: dict = {}
    by_topic = defaultdict(list)
    for r in rows:
        by_topic[r["wiley_topic"]].append(r)
    for topic, trs in by_topic.items():
        rnd = [r for r in trs if r["sample"] == "random"]
        near = [r for r in trs if r["sample"] == "near_condition"]
        rate = _random_rate(rnd)
        n_rej = int(window_rejects.get(topic, 0))
        est = None
        if rate["rate"] is not None:
            lo, hi = rate["interval_95"]
            est = {"articles": round(rate["rate"] * n_rej), "low": round(lo * n_rej), "high": round(hi * n_rej)}
        wrong = [r for r in trs if r.get("relevant")]
        out[topic] = {
            "window_rejects": n_rej,
            "random": rate,
            "estimated_wrong_rejects_in_window": est,
            "near_condition": _rate(near),
            "by_path": {s: {p: _rate([r for r in grp if r["path"] == p]) for p in PATHS}
                        for s, grp in (("random", rnd), ("near_condition", near))},
            "by_condition_intent": {i: _rate([r for r in near if r.get("condition_intent") == i])
                                    for i in sorted({r.get("condition_intent") for r in near if r.get("condition_intent")})},
            "wrong_rejects_by_direction": {d: sum(1 for r in wrong if r.get("direction") == d) for d in DIRECTIONS},
            "judge_errors": sum(1 for r in trs if r.get("judge_error")),
        }
    return out


# ── Run ────────────────────────────────────────────────────────────────────

def _topic_definitions() -> dict:
    from app.config.config import load_config
    defs = {}
    for t in (load_config().get("topics") or []):
        if isinstance(t, dict) and t.get("name"):
            defs[t["name"]] = (t.get("description") or "").strip() + (
                f" Categories: {t['categories']}" if t.get("categories") else "")
    return defs


def bundle_topic(overlay: dict) -> Optional[str]:
    """The name the bundle, event extraction and the evidence gates use for
    an overlay's topic: its ``display_name`` when it has one, else ``topic``.
    Admissions are read under this name, so the CSV must carry it."""
    return (overlay or {}).get("display_name") or (overlay or {}).get("topic") or None


def missing_overlays(topics: list[dict], protocols_all: dict,
                     requested: Optional[list] = None,
                     bundle_topics: Optional[list] = None) -> list[str]:
    """Protocol or bundle topics (or ``requested`` names) that no overlay covers.

    A topic without an overlay has no deck names, so the gate sample and
    assess_run cannot line up with the bundle. Name them instead of
    skipping them quietly. With ``bundle_topics`` (the period's topic list)
    a stale overlay is caught too: one with no display_name keeps the source
    name, which the bundle does not list, so its bundle topic shows as
    missing, and a requested overlay that maps outside the bundle is named."""
    known = set()
    for t in topics:
        known.update({t["wiley_topic"], t.get("overlay_topic")})
    if requested:
        wanted = list(requested)
    else:
        wanted = list((protocols_all or {}).keys())
        wanted += [b for b in (bundle_topics or []) if b not in wanted]
    out = [n for n in wanted if n and n not in known]
    if bundle_topics:
        bundle = set(bundle_topics)
        # Known by a name the bundle does not list: the CSV would carry it.
        out += [n for n in wanted if n and n in known and n not in bundle
                and not any(t["wiley_topic"] in bundle and n in (t["wiley_topic"], t.get("overlay_topic"))
                            for t in topics)
                and n not in out]
    return out


def _wiley_topics(facade, protocols_all: dict) -> list[dict]:
    """[{wiley_topic, overlay_topic, overlay, source_topics}] from the
    overlays, the stored source topics and the protocols' proposed sister
    topics. ``wiley_topic`` is the bundle name (``bundle_topic``);
    ``overlay_topic`` is the overlay's own ``topic`` (the source DB name)."""
    from pathlib import Path
    from app.services.forecast_assessment_service import DECK_OVERLAY_DIR
    # DECK_OVERLAY_DIR is absolute now; a relative one is read from the tree root.
    overlay_dir = DECK_OVERLAY_DIR if DECK_OVERLAY_DIR.is_absolute() else Path(ROOT) / DECK_OVERLAY_DIR
    out = []
    for path in sorted(overlay_dir.glob("*_deck_overlay.json")):
        try:
            ov = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            continue
        t = ov.get("topic")
        if not t:
            continue
        src = (facade.get_forecast_topic_metadata(t) or {}).get("source_topics") or [t]
        src = list(src) if isinstance(src, list) else [t]
        protos = protocols_all.get(t) or protocols_all.get(ov.get("display_name") or "") or {}
        for p in protos.values():
            for s in (p or {}).get("source_topics") or []:
                name = s.get("topic") if isinstance(s, dict) else s
                if name and name not in src:
                    src.append(name)
        out.append({"wiley_topic": bundle_topic(ov), "overlay_topic": t, "overlay": ov,
                    "source_topics": src, "protocols": protos})
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--db", help="database name; overrides DB_NAME from .env")
    ap.add_argument("--start", required=True)
    ap.add_argument("--as-of", required=True)
    ap.add_argument("--cadence")
    ap.add_argument("--period", help="period label, for the stored protocols")
    ap.add_argument("--topics", nargs="*", help="limit to these Wiley topics")
    ap.add_argument("--random", type=int, default=200)
    ap.add_argument("--near-k", type=int, default=15)
    ap.add_argument("--seed", default="wiley-gate-2026q4")
    ap.add_argument("--model", default="bedrock-kimi-k2-5",
                    help="judge model (default: the fast tier on Bedrock)")
    ap.add_argument("--batch", type=int, default=8, help="articles per model call")
    ap.add_argument("--max-calls", type=int, default=600, help="stop judging after this many model calls")
    ap.add_argument("--dry-run", action="store_true", help="sample and classify; no model calls")
    ap.add_argument("--out-dir", required=True)
    args = ap.parse_args(argv)

    from dotenv import load_dotenv
    load_dotenv(os.path.join(ROOT, ".env"))
    if args.db:
        os.environ["DB_NAME"] = args.db
    from sqlalchemy import text
    from app.database import get_database_instance
    from app.services.wiley_evidence_window import parse_day
    from app.vector_store_pgvector import _embed_texts

    start, as_of = parse_day(args.start), parse_day(args.as_of)
    if not start or not as_of or as_of < start:
        ap.error("--start and --as-of must be dates with start <= as-of")
    os.makedirs(args.out_dir, exist_ok=True)
    db = get_database_instance()
    protocols_all: dict = {}
    if args.cadence and args.period:
        try:
            from app.services.wiley_evidence_search import latest_protocols
            protocols_all = latest_protocols(args.cadence, args.period) or {}
        except Exception as e:
            print(f"No stored protocols ({e}); conditions come from the overlays.")
        if not protocols_all:
            print(f"WARNING: no stored protocols for {args.cadence} {args.period!r} (period labels "
                  "look like 'Q4 2026'); conditions come from the overlays.", file=sys.stderr)
    all_topics = _wiley_topics(db.facade, protocols_all)
    # The period's own topic list: recoveries are refused under any other
    # name (wiley_article_recovery.check_bundle_topic), so check it here too.
    bundle_topics = None
    if args.cadence and args.period:
        from app.services.wiley_article_recovery import RecoveryError, _bundle_topics
        try:
            bundle_topics = _bundle_topics(db, args.cadence, args.period) or None
        except RecoveryError as e:
            print(f"WARNING: could not read the period's topics ({e}); overlay names are "
                  "not checked against the bundle.", file=sys.stderr)
    # A requested, protocol or bundle topic with no overlay in this tree is
    # an error, not a silent skip: copy the site's current overlays in first.
    missing = missing_overlays(all_topics, protocols_all, args.topics, bundle_topics)
    if missing:
        print("ERROR: no current deck overlay under data/wiley_horizons for: " + ", ".join(missing)
              + ". Copy the site's current overlays into this tree first (an overlay without "
              "the bundle's display_name counts as missing).", file=sys.stderr)
        return 3
    topics = [t for t in all_topics
              if not args.topics or t["wiley_topic"] in args.topics or t["overlay_topic"] in args.topics]
    if bundle_topics and not args.topics:
        # Overlays for topics outside this period are not measured.
        skipped = [t["wiley_topic"] for t in topics if t["wiley_topic"] not in bundle_topics]
        if skipped:
            print("Not in this period's bundle, not measured: " + ", ".join(skipped))
        topics = [t for t in topics if t["wiley_topic"] in bundle_topics]
    if not topics:
        print("No Wiley topics found (no deck overlays under data/wiley_horizons, "
              "or none matched --topics). Nothing measured.", file=sys.stderr)
        return 2
    defs = _topic_definitions()

    model = None
    model_identity = None
    if not args.dry_run:
        from app.ai_models import get_ai_model, resolve_model_identity
        model = get_ai_model(args.model)
        if model is None:
            ap.error(f"model {args.model} is not available on this site")
        model_identity = resolve_model_identity(args.model)
        print(f"Judge: {args.model} (runs {model_identity})")

    rows: list[dict] = []
    window_rejects: dict = {}
    calls = 0
    t0 = time.time()
    conn = db._temp_get_connection()
    try:
        for wt in topics:
            base = {"topics": wt["source_topics"], "win_start": start, "win_end": as_of}
            cnt = conn.execute(text(count_sql()), base).mappings().fetchone()
            window_rejects[wt["wiley_topic"]] = int(cnt["n"])
            conds = conditions_for(wt["wiley_topic"], wt["protocols"], wt["overlay"])
            sampled = sample_topic(conn, topics=wt["source_topics"], start=start, as_of=as_of,
                                   conditions=conds, near_k=args.near_k, random_n=args.random,
                                   seed=args.seed, embed=lambda s: _embed_texts([s])[0])
            uris = sorted({r["uri"] for r in sampled})
            held = ledger_status(conn, uris)
            methods = reading_methods(conn, uris)
            for r in sampled:
                r["wiley_topic"] = wt["wiley_topic"]
                r["article_topic"] = r.pop("topic", None)
                r["ledger_entry_v1"] = held.get(r["uri"])
                r["path"] = classify_rejection_path(r, r["ledger_entry_v1"])
                r["engine"] = parse_engine(r.get("overall_match_explanation"), methods.get(r["uri"]))
                r["gate_score"] = r.get("topic_alignment_score")
            print(f"{wt['wiley_topic']}: {cnt['n']} window rejects ({cnt['embedded']} embedded), "
                  f"{len(conds)} conditions, {len(sampled)} sampled")
            # Judge each distinct article once; copy the verdict to its sample rows.
            verdicts: dict = {}
            if model is not None:
                scen_names = sorted({c["scenario"] for c in conds})
                by_topic = defaultdict(list)
                for r in sampled:
                    if r["uri"] not in verdicts and r["uri"] not in {x["uri"] for x in by_topic[r["article_topic"]]}:
                        by_topic[r["article_topic"]].append(r)
                for atopic, arts in by_topic.items():
                    for i in range(0, len(arts), args.batch):
                        chunk = arts[i:i + args.batch]
                        if calls >= args.max_calls:
                            for a in chunk:
                                verdicts[a["uri"]] = {"judge_error": BUDGET_ERROR}
                            continue
                        calls += 1
                        try:
                            reply = model.generate_response(judge_prompt(
                                atopic, defs.get(atopic, atopic), scen_names, chunk))
                            for a, j in zip(chunk, parse_judgments(reply, len(chunk))):
                                verdicts[a["uri"]] = j or {"judge_error": "no verdict in reply"}
                        except Exception as e:  # noqa: BLE001 - recorded, not hidden
                            for a in chunk:
                                verdicts[a["uri"]] = {"judge_error": str(e)[:200]}
            for r in sampled:
                v = verdicts.get(r["uri"]) or {}
                r.update({"relevant": v.get("relevant"), "direction": v.get("direction"),
                          "scenario": v.get("scenario"), "reason": v.get("reason"),
                          "judge_error": v.get("judge_error"),
                          "judge_model": None if args.dry_run else args.model,
                          "judge_model_identity": None if model_identity is None else str(model_identity),
                          "judge_read": JUDGE_READ})
            rows.extend(sampled)
    finally:
        conn.close()

    csv_path = os.path.join(args.out_dir, "gate_measure.csv")
    with open(csv_path, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=CSV_FIELDS, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow({k: r.get(k) for k in CSV_FIELDS})
    summary = {"window": {"start": start.isoformat(), "as_of": as_of.isoformat()},
               "model": None if args.dry_run else args.model,
               "model_identity": None if model_identity is None else str(model_identity),
               "model_calls": calls,
               "dry_run": args.dry_run, "seconds": round(time.time() - t0, 1),
               "sample_spec": {"random_per_topic": args.random, "near_k_per_condition": args.near_k,
                               "seed": args.seed},
               "ledger_path_note": ("'ledger' counts URLs with a rejected_candidates entry under the "
                                    "current implementation version; the terms/threshold/route hash "
                                    "is not recomputed, so it is an upper bound."),
               "topics": summarise(rows, window_rejects)}
    with open(os.path.join(args.out_dir, "gate_measure_summary.json"), "w", encoding="utf-8") as fh:
        json.dump(summary, fh, indent=2, default=str)

    print(f"\n{'Wiley topic':45} {'rejects':>8} {'random n':>8} {'wrong':>6} {'rate (95%)':>20} {'near n':>7} {'wrong':>6}")
    for t, s in summary["topics"].items():
        r, nr = s["random"], s["near_condition"]
        rate = (f"{r['rate']:.1%} {tuple(r['interval_95'])}" if r["rate"] is not None
                else ("partial" if r.get("partial") else "-"))
        print(f"{t[:45]:45} {s['window_rejects']:>8} {r['judged']:>8} {r['wrongly_rejected']:>6} "
              f"{rate:>20} {nr['judged']:>7} {nr['wrongly_rejected']:>6}")
    print(f"\nWrote {csv_path} and gate_measure_summary.json ({calls} model calls)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
