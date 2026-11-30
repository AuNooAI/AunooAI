"""What differs between the report topics and between quarters. Everything else in the generator is the same for all.

The values are in quarter_default.json beside this file (Wiley Q4 2026), or in <data folder>/quarter.json when that
exists. Topic numbers are the frame numbers (t1 to t6), which is the order of the delivered deck.

For each topic:
  name         the topic's name as the report prints it and as the prompts state it
  october      the source list admitted before the newer window, with stored article text
  context      the context file whose prior_manifest lists last quarter's delivered items (null for Open Science,
               which was built by a different route; its items are read from last quarter's run in the database)
  q3_run       last quarter's run in future_horizons_runs, used only when there is no context file
  collections  the site collections to look in for newer articles, most relevant first
  scope        one sentence for the sorting model: what counts as a development on this topic
"""
import json, os

import paths

_file = os.path.join(paths.DATA, "quarter.json")
QUARTER_FILE = _file if os.path.exists(_file) else os.path.join(paths.HERE, "quarter_default.json")
_q = json.load(open(QUARTER_FILE, encoding="utf8"))
_abs = lambda p: p if not p or os.path.isabs(p) else os.path.join(paths.ROOT, p)
PERIOD = _q["period"]
NEW_WINDOW = tuple(_q["new_window"])
QUARTER = tuple(_q["quarter"])          # the day after last quarter's report to this quarter's cut-off
EARLIER = tuple(_q["earlier"])          # the months before, used only as background counts
Q3_REPORT_DATE = _q["previous_report_date"]
TOPICS = {int(n): {**t, "october": _abs(t.get("october")), "context": _abs(t.get("context"))} for n, t in _q["topics"].items()}


def cfg(n):
    if n not in TOPICS:
        raise SystemExit(f"no topic {n}; topics are {sorted(TOPICS)} in {QUARTER_FILE}")
    return TOPICS[n]


def name(n):
    return cfg(n)["name"]


def _domain(uri):
    import re
    m = re.match(r"https?://(?:www\.)?([^/]+)", uri or "")
    return m.group(1) if m else ""


def october_sources(n, cap=None):
    """The October-admitted sources with their stored text, without any dated on or before the Q3 report. With
    `cap`, a trimmed list: first one source per event, spread evenly over the window by date, with opinion pieces
    and texts under 1,500 characters taken last; then second sources for events already covered. Source type
    (announcement, journalism, official document) is not ranked: a first version that put company announcements
    first kept 37 of them in 80 for Patent Cliffs. Returns (kept, total admitted)."""
    c = cfg(n)
    j = json.load(open(c["october"], encoding="utf8"))
    rows = []
    for s in j["sources"]:
        date = str(s.get("date") or s.get("publication_date") or "")[:10]
        if date and date <= Q3_REPORT_DATE:
            continue
        rows.append({"title": s.get("title") or "", "uri": s["uri"], "source": s.get("source") or _domain(s["uri"]), "date": date,
                     "text": s.get("evidence_text") or s.get("full_text") or "", "part": "october_admitted",
                     "event": s.get("event_family") or s["uri"], "kind": s.get("source_kind") or "journalism"})
    total = len(j["sources"])
    if not cap or len(rows) <= cap:
        return rows, total
    weak = lambda r: r["kind"] == "commentary" or len(r["text"]) < 1500
    rows.sort(key=lambda r: (r["date"], r["uri"]))
    seen, first, second = set(), [], []
    for r in sorted(rows, key=weak):                 # stable: strong sources claim their event first
        (second if r["event"] in seen else first).append(r)
        seen.add(r["event"])

    def spread(pool, k):
        pool = sorted(pool, key=lambda r: (r["date"], r["uri"]))
        if len(pool) <= k:
            return pool
        step = len(pool) / k
        return [pool[int(i * step)] for i in range(k)]

    strong, rest = [r for r in first if not weak(r)], [r for r in first if weak(r)]
    kept = spread(strong, cap)
    for pool in (rest, second):
        if len(kept) < cap:
            kept += spread(pool, cap - len(kept))
    return kept, total


def q3_items(n):
    """Last quarter's scenarios, recommendations and next steps for the topic, and the date of that report."""
    import re
    c = cfg(n)
    cite = re.compile(r"\[(\d{1,3})\]")
    kinds = {"scenarios": "scenario", "strategic_recommendations": "recommendation", "next_steps": "next step"}
    if c.get("context"):
        ctx = json.load(open(c["context"], encoding="utf8"))
        manifest = [(x["prior_item_id"], x["field"], x["content"]) for x in ctx["prior_manifest"]]
        date = str(ctx.get("baseline_date") or "")[:10]
    else:
        from sqlalchemy import text
        from app.database import get_database_instance
        row = get_database_instance().facade._execute_with_rollback(
            text("select raw_output, created_at from future_horizons_runs where id = :i"), {"i": c["q3_run"]}).fetchone()
        raw = row[0] if isinstance(row[0], dict) else json.loads(row[0])
        manifest = [(f"q3.{f}.{i}", f, x) for f in kinds for i, x in enumerate(raw.get(f) or [], 1) if isinstance(x, dict)]
        date = str(row[1])[:10]
    out = []
    for pid, field, content in manifest:
        if field not in kinds or not isinstance(content, dict):
            continue
        title = content.get("title") or content.get("headline") or content.get("category") or ""
        body = content.get("description") or content.get("rationale") or content.get("action") or ""
        out.append({"id": pid, "kind": kinds[field], "title": title, "text": cite.sub("", body).strip(),
                    "timeframe": content.get("timeframe") or content.get("horizon") or ""})
    return out, date
