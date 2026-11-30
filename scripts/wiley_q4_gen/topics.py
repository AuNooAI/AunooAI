"""What differs between the six report topics. Everything else in work/q4_gen is the same for all of them.

Topic numbers are the pin numbers in work/q4_report/pins (t1 to t6), which is the order of the delivered deck.

For each topic:
  october      the source list the October work admitted for 4 Aug to 17 Oct, with stored article text
  context      the October context file whose prior_manifest lists the delivered Q3 items (None for Open Science,
               which was built by a different route; its Q3 items are read from the Q3 run in the database)
  q3_run       the Q3 run in future_horizons_runs, used only when there is no context file
  collections  the site collections to look in for newer articles (18 Oct to 9 Nov), most relevant first
  scope        one sentence for the sorting model: what counts as a development on this topic
"""
import json, os

ROOT = "/home/orochford/tenants/wileytest.aunoo.ai"
Q4T = os.path.join(ROOT, "work/q4_topics")
NEW_WINDOW = ("2026-10-18", "2026-11-09")
QUARTER = ("2026-08-04", "2026-11-09")        # the day after the Q3 report to the Q4 cut-off
EARLIER = ("2025-11-10", "2026-08-03")        # the nine months before, used only as background counts

TOPICS = {
    1: {"slug": "attacks_on_expertise",
        "october": f"{Q4T}/attacks_on_expertise/inputs/input_review.json",
        "context": f"{Q4T}/attacks_on_expertise/inputs/context.json",
        "collections": ["Attacks on Expertise & Peer Review"],
        "scope": "political, legal or public attacks on scientists, expert bodies, peer review or scientific advice; "
                 "government interference in journals, agencies or advisory panels; court cases, laws and funding "
                 "conditions aimed at research or researchers; and how publishers, societies and universities respond"},
    2: {"slug": "open_science",
        "october": f"{ROOT}/work/open_science_q4_section_20261027/inputs/sources.json",
        "context": None, "q3_run": "68fd69b3-1b7d-4912-b5ea-b1dcda2ea715",
        "collections": ["Open Science Transition Uncertainty"],
        "scope": "open access mandates and agreements, funder and government open science policy, preprints, open "
                 "data and open peer review, article charges and who pays them, open or closed AI models and data in "
                 "research, and publishers' or libraries' moves in response"},
    3: {"slug": "patent_cliffs",
        "october": f"{Q4T}/patent_cliffs/inputs/input_review.json",
        "context": f"{Q4T}/patent_cliffs/inputs/context.json",
        "collections": ["Patent Cliffs"],
        "scope": "loss of exclusivity on major drugs, generic and biosimilar entry, patent litigation and extensions, "
                 "pharma deals, licensing and R&D or pricing decisions made because of expiring patents, and what "
                 "these mean for research spending and for publishers serving pharma and life sciences"},
    4: {"slug": "quantum",
        "october": f"{Q4T}/quantum/inputs/input_review.json",
        "context": f"{Q4T}/quantum/inputs/context.json",
        "collections": ["Quantum Computing"],
        "scope": "quantum computing hardware and error-correction results, claims of quantum advantage and their "
                 "replication or rebuttal, funding, national programmes, company deals and roadmaps, post-quantum "
                 "cryptography, and quantum uses in chemistry, materials or drug research"},
    5: {"slug": "scientific_publishing",
        "october": f"{Q4T}/scientific_publishing/inputs/input_review.json",
        "context": f"{Q4T}/scientific_publishing/inputs/context.json",
        "collections": ["Scientific Publishers - General Monitoring", "Publishing & Integrity Organizations Watch List",
                        "Brand Monitoring Wiley", "Brand Monitoring Elsevier", "Brand Monitoring SAGE Publishing"],
        "scope": "a publisher's deal, product, licence, acquisition, results or policy; AI tools and AI companies "
                 "using, licensing or replacing scholarly content; retractions, paper mills, indexing or delisting "
                 "decisions, peer review and research integrity cases; open access agreements and library contracts; "
                 "funder or government rules that bear on publishing"},
    6: {"slug": "us_federal_rd",
        "october": f"{Q4T}/us_federal_rd/inputs/input_review.json",
        "context": f"{Q4T}/us_federal_rd/inputs/context.json",
        "collections": ["U.S. Federal R&D Pullback", "University Grants & Science Infrastructure Impact"],
        "scope": "US federal research budgets, grant cancellations, freezes and terminations, agency staffing and "
                 "reorganisation, indirect-cost rules, court rulings on research funding, effects on universities, "
                 "labs and researchers, and moves by states, philanthropies or other countries to fill the gap"},
}

Q3_REPORT_DATE = "2026-08-03"


def cfg(n):
    if n not in TOPICS:
        raise SystemExit(f"no topic {n}; topics are 1 to 6")
    return TOPICS[n]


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
