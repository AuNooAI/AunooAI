"""Build the source list for one topic (1 to 6; see topics.py for what differs between them).

Usage: corpus.py <n> [--max-old 80] [--max-new 45] [--dry-run]

The 9 November run picked 47 articles by a coarse relevance score from one collection, and the list included a rocket
launch and a storage-company acquisition. This builds the list in two parts:

  (Since 26 Nov, "wider read": every article of the quarter in the topic's collections is sorted, not only the newer
  ones, and the chapter reads the top --read of them. The October-admitted sources count as major without sorting.)
  A. the sources the October work admitted for 4 Aug to 17 Oct, each with its stored text, taken unchanged from the
     topic's October input file. A topic with more than --max-old of them is trimmed by code, one source per event
     first (topics.october_sources);
  B. newer articles, 18 Oct to 9 Nov, from the topic's collections: stored text of 1,500 characters or more, the
     site's own publisher and duplicate filter, then a cheap model marks which ones report a development on the topic. That model only sorts the pile; the reading and the writing check everything again.

Writes out/t<n>/corpus.json: [{n, title, uri, source, date, text, part}]. Reads the database, writes nothing to it.
"""
import argparse, json, os, re, sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
_argv, sys.argv = sys.argv, [sys.argv[0]]
import steps as S  # noqa: E402
import chapter as C  # noqa: E402
sys.argv = _argv

import topics as T  # noqa: E402


def triage_prompt(rows, offset, topic, scope):
    lines = []
    for i, r in enumerate(rows, offset + 1):
        lead = re.sub(r"\s+", " ", (r["text"] or "")[:450])
        lines.append(f"{i}. {r['title'][:160]} | {r['source'][:40]} | {r['date']}\n   {lead}")
    return (f"You are sorting news items for the \"{topic}\" chapter of a quarterly report to a scholarly publisher's "
            "strategy lead.\n\n"
            "Give each item a mark:\n"
            "2 = reports a concrete development on this topic that the reader needs to know about. In scope: "
            f"{scope}.\n"
            "1 = on the topic but minor: a small or local case, a follow-up that adds little, a general explainer.\n"
            "0 = everything else: social media posts, job adverts, share-price commentary, marketing with no news, a "
            "single research paper's findings with no wider consequence, another subject, the topic named only in passing.\n\n"
            "One line per item, in order, exactly `<number>:<mark>`. No other text.\n\n" + "\n".join(lines))


def _tokens(title):
    return {w for w in re.findall(r"[a-z0-9]{3,}", (title or "").lower())}


def one_per_story(rows):
    """Drop articles whose headline shares 60% or more of its words with one already kept (the same story from
    another outlet). The longer text is kept."""
    kept = []
    for r in sorted(rows, key=lambda r: -len(r["text"])):
        t = _tokens(r["title"])
        if t and any(len(t & k) / max(len(t | k), 1) >= 0.6 for k in (x["_tok"] for x in kept)):
            continue
        r["_tok"] = t; kept.append(r)
    for r in kept:
        r.pop("_tok", None)
    return kept


def spread(pool, k):      # evenly across the window, so the list is not just the last few days
    pool = sorted(pool, key=lambda r: (r["date"], r["uri"]))
    if len(pool) <= k:
        return pool
    step = len(pool) / k
    return [pool[int(i * step)] for i in range(k)]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("n", type=int)
    ap.add_argument("--read", type=int, default=240, help="how many sources the chapter reads in full")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--force", action="store_true", help="rebuild even if corpus.json exists (renumbers the sources)")
    a = ap.parse_args()
    cfg = T.cfg(a.n)
    TOPICS = cfg["collections"]
    out_dir = os.path.join(HERE, "out", f"t{a.n}")
    os.makedirs(out_dir, exist_ok=True)
    if os.path.exists(os.path.join(out_dir, "corpus.json")) and not (a.force or a.dry_run):
        raise SystemExit("corpus.json exists; developments and the chapter cite its numbering. Use --force to rebuild.")
    topic = C.topic_name(a.n)

    # The sources the October work admitted count as major without being sorted again.
    october, october_total = T.october_sources(a.n)
    admitted = {r["uri"]: r for r in october}

    from sqlalchemy import text
    from app.database import get_database_instance
    from app.services.report_corpus import filter_report_corpus
    db = get_database_instance()
    rows = db.facade._execute_with_rollback(text("""
        select a.uri, a.title, a.news_source, a.publication_date, a.topic, r.raw_markdown
        from articles a join raw_articles r on r.uri = a.uri
        where a.analyzed and a.topic = any(:t) and a.publication_date ~ '^20[0-9][0-9]-[0-9][0-9]-[0-9][0-9]'
          and a.publication_date::date between :d0 and :d1 and length(coalesce(r.raw_markdown, '')) >= 1500
        order by a.publication_date desc, a.uri"""), {"t": TOPICS, "d0": T.QUARTER[0], "d1": T.QUARTER[1]}).fetchall()
    cand = [{"uri": u, "title": t or "", "news_source": s or "", "source": s or "", "date": str(d or "")[:10], "topic": tp, "text": m or ""}
            for u, t, s, d, tp, m in rows if u not in admitted]
    in_db = len(rows)
    cand = filter_report_corpus(cand, topic="")          # blocked publishers, aggregators, press wires, repeated headlines
    cand.sort(key=lambda r: (r["date"], r["uri"]), reverse=True)
    print(json.dumps({"topic": topic, "quarter": T.QUARTER, "articles_with_text": in_db, "october_admitted": october_total,
                      "to_sort": len(cand), "read": a.read, "by_collection": {t: sum(1 for r in cand if r["topic"] == t) for t in TOPICS}}))
    if a.dry_run:
        print("triage prompt chars:", sum(len(triage_prompt(cand[i:i + 60], i, topic, cfg["scope"])) for i in range(0, len(cand), 60)))
        return

    # Marks are saved after every call, by article address, so a stopped run resumes without paying twice.
    marks_path = os.path.join(out_dir, "triage.json")
    marks = json.load(open(marks_path)) if os.path.exists(marks_path) else {}
    todo = [r for r in cand if r["uri"] not in marks]
    for i in range(0, len(todo), 60):
        part = todo[i:i + 60]
        reply, row = S.call(triage_prompt(part, 0, topic, cfg["scope"]), model="claude-sonnet-5-5", step=f"triage {i // 60 + 1}", n=a.n, max_output=2500)
        got = {int(m.group(1)): int(m.group(2)) for m in re.finditer(r"(?m)^\s*(\d{1,4})\s*:\s*([012])\b", reply)}
        for k, r in enumerate(part, 1):
            if k in got:
                marks[r["uri"]] = got[k]
        json.dump(marks, open(marks_path, "w"))
    unanswered = sum(1 for r in cand if r["uri"] not in marks)

    major = one_per_story(list(october) + [r for r in cand if marks.get(r["uri"]) == 2])
    minor = one_per_story([r for r in cand if marks.get(r["uri"]) == 1])
    chosen = spread(major, a.read)                    # the developments the reader needs come first ...
    if len(chosen) < a.read:
        chosen += spread(minor, a.read - len(chosen))         # ... minor items only fill what is left
    print(json.dumps({"sorted": len(cand) - unanswered, "unanswered_left_out": unanswered,
                      "marked_major": sum(1 for r in cand if marks.get(r["uri"]) == 2), "marked_minor": sum(1 for r in cand if marks.get(r["uri"]) == 1),
                      "major_after_one_per_story": len(major), "kept": len(chosen),
                      "kept_from_october_list": sum(1 for r in chosen if r["uri"] in admitted)}))
    corpus = [{"title": r["title"], "uri": r["uri"], "source": r.get("source") or "", "date": r["date"], "text": r["text"],
               "part": "october_admitted" if r["uri"] in admitted else "sorted_from_the_quarter", "collection": r.get("topic") or ""} for r in chosen]
    corpus.sort(key=lambda r: (r["date"], r["uri"]), reverse=True)
    for k, r in enumerate(corpus, 1):
        r["n"] = k
    json.dump(corpus, open(os.path.join(out_dir, "corpus.json"), "w", encoding="utf8"), indent=1, ensure_ascii=False)
    took = {r["uri"] for r in corpus}
    json.dump([{"title": r["title"], "date": r["date"], "mark": marks.get(r["uri"]), "why": "marked off-topic" if marks.get(r["uri"]) == 0 else
                ("not sorted" if r["uri"] not in marks else "same story as a kept source, or no place left")}
               for r in list(october) + cand if r["uri"] not in took],
              open(os.path.join(out_dir, "corpus_left_out.json"), "w", encoding="utf8"), indent=1, ensure_ascii=False)
    print(json.dumps({"corpus": len(corpus), "chars_at_10000_cap": sum(min(len(r["text"]), 10000) for r in corpus),
                      "dates": [corpus[-1]["date"], corpus[0]["date"]]}))


if __name__ == "__main__":
    main()
