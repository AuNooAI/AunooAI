"""Free. For each verified development, count how often the organisations and programmes it names appeared in the
topic's news in the nine months BEFORE this quarter (topics.EARLIER), by headline. Adds "earlier_mentions" to
developments.json and writes background.json. The writer uses it only to avoid calling something new when it is not;
it is never printed and nothing is checked against it. No model call, database read only.

    background.py <n>
"""
import json, os, re, sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
_argv, sys.argv = sys.argv, [sys.argv[0]]
import chapter as C, topics as T  # noqa: E402
sys.argv = _argv

NAME = re.compile(r"\b(?:[A-Z][A-Za-z&.-]+(?:\s+(?:of|for|and|the|de|&)\s+)?(?:\s*[A-Z][A-Za-z&.-]+){1,4}|[A-Z]{3,6})\b")
GENERIC = {"United States", "The", "US", "USA", "AI", "CEO", "LLM", "LLMs", "STEM", "STM", "APC", "APCs", "PDF"}


def main():
    n = int(sys.argv[1])
    out_dir = os.path.join(HERE, "out", f"t{n}")
    path = os.path.join(out_dir, "developments.json")
    devs = json.load(open(path, encoding="utf8"))
    from sqlalchemy import text
    from app.database import get_database_instance
    rows = get_database_instance().facade._execute_with_rollback(text("""
        select title, publication_date from articles where analyzed and topic = any(:t)
          and publication_date ~ '^20\\d\\d-\\d\\d-\\d\\d' and publication_date::date between :d0 and :d1"""),
        {"t": T.cfg(n)["collections"], "d0": T.EARLIER[0], "d1": T.EARLIER[1]}).fetchall()
    older = [(C.norm(t or ""), str(d)[:10]) for t, d in rows]
    cache, with_any = {}, 0
    for d in devs:
        names = []
        for m in NAME.finditer(C.CITE.sub(" ", d.get("what") or "")):
            x = m.group(0).strip(" .")
            if x not in GENERIC and x not in names and not re.match(r"(?:January|February|March|April|May|June|July|August|September|October|November|December)\b", x):
                names.append(x)
        found = []
        for x in names[:6]:
            if x not in cache:
                key = C.norm(x)
                hits = sorted(dt for t, dt in older if re.search(r"(?<!\w)" + re.escape(key) + r"(?!\w)", t))
                cache[x] = {"name": x, "articles_before_this_quarter": len(hits), "first": hits[0] if hits else None}
            found.append(cache[x])
        d["earlier_mentions"] = found
        with_any += any(f["articles_before_this_quarter"] for f in found)
    json.dump(devs, open(path, "w", encoding="utf8"), indent=1, ensure_ascii=False)
    json.dump({"earlier_window": T.EARLIER, "older_articles": len(older), "developments": len(devs), "developments_with_an_earlier_mention": with_any,
               "names": sorted(cache.values(), key=lambda x: -x["articles_before_this_quarter"])[:40]},
              open(os.path.join(out_dir, "background.json"), "w", encoding="utf8"), indent=1, ensure_ascii=False)
    print(json.dumps({"older_articles": len(older), "developments": len(devs), "with_an_earlier_mention": with_any,
                      "most_mentioned": [(x["name"], x["articles_before_this_quarter"]) for x in sorted(cache.values(), key=lambda x: -x["articles_before_this_quarter"])[:6]]}))


if __name__ == "__main__":
    main()
