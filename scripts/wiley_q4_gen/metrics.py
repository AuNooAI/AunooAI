"""The numbers that say how a topic run went, so a prompt or model change can be compared with the run before it. Free.

    metrics.py snapshot <n>     write out/t<n>/metrics.json from the run's own check files and the spend ledger
    metrics.py baseline <n>     save the current snapshot as the reference for topic n (reference/t<n>.json)
    metrics.py diff <n>         compare the current run with the reference; exit 1 if a number got worse past its limit
    metrics.py table            all topics side by side, with a mark where one topic is far from the others

The reference topic is topic 5 (Scientific Publishing): its source list is frozen in out/t5/corpus.json and its hash is
recorded, so a rerun reads the same articles. After changing a prompt, a check or a model: delete the topic's output
files except corpus.json, run run_topic.py 5, then `metrics.py diff 5`.
"""
import hashlib, json, os, sys

import paths  # noqa: E402
HERE = paths.HERE
OUT = paths.DATA
REF = os.path.join(HERE, "reference")
# (metric, direction that is worse, how much change is allowed before diff fails)
LIMITS = {"share_of_extracted_developments_kept": ("down", 0.10), "share_of_sources_quoted": ("down", 0.10),
          "chapter_items_failed": ("up", 0), "cards_failed": ("up", 1), "speculative_failed": ("up", 1),
          "lookback_rows_not_stated": ("up", 2), "reasoning_items_held": ("up", 1), "replay_findings_per_1000_words": ("up", 2.0),
          "sources_not_read": ("up", 0), "cost_usd": ("up", 1.00)}


def snapshot(n):
    d = os.path.join(OUT, f"t{n}")
    load = lambda f: json.load(open(os.path.join(d, f), encoding="utf8")) if os.path.exists(os.path.join(d, f)) else None
    corpus, checks = load("corpus.json") or [], load("checks.json")
    if not checks:
        raise SystemExit(f"topic {n} has no checks.json yet")
    s = checks["summary"]
    m = {"topic": n, "corpus_sha256": hashlib.sha256(json.dumps([x["uri"] for x in corpus]).encode()).hexdigest()[:16],
         "sources": len(corpus), "developments": s["developments_passed"], "articles_quoted": s["articles_quoted"],
         "share_of_sources_quoted": round(s["articles_quoted"] / max(len(corpus), 1), 2),
         "scenarios": s["scenarios"], "chapter_items": s["items"], "chapter_items_failed": s["items_failed"],
         "structure_problems": len(s["structure_problems"])}
    returned = kept = 0
    for f in sorted(os.listdir(d)):      # what the reading step returned, before the passage check
        if f.startswith("extract_reply_"):
            returned += open(os.path.join(d, f), encoding="utf8").read().count('"not_shown"')
    m["share_of_extracted_developments_kept"] = round(s["developments_passed"] / returned, 2) if returned else None
    c = load("cards_checks.json");   m["cards"], m["cards_failed"] = (c["summary"]["cards"], c["summary"]["failed"]) if c else (None, None)
    o = load("outliers_checks.json"); m["speculative"], m["speculative_failed"] = (o["summary"]["scenarios"], o["summary"]["failed"]) if o else (None, None)
    lb = load("lookback.json")
    if lb:
        m["lookback"] = lb["counts"]; m["lookback_rows_not_stated"] = lb["counts"].get("not_stated")
    p = load("extract_progress.json")
    m["sources_not_read"] = (len(corpus) - len(set(p["read"]) | set(p["skipped"]))) if p else None
    r = load("reasoning.json"); m["reasoning_items_held"] = r["summary"]["hold"] if r else None
    rp = load("replay.json"); m["replay_findings_per_1000_words"] = rp["summary"]["per_1000_words"] if rp else None
    ledger = os.path.join(OUT, "spend.jsonl")
    m["cost_usd"] = round(sum(json.loads(l)["cost_usd"] for l in open(ledger) if l.strip() and json.loads(l).get("topic") == n), 2) if os.path.exists(ledger) else None
    json.dump(m, open(os.path.join(d, "metrics.json"), "w"), indent=1)
    return m


def main():
    paths.enter_site()
    cmd = sys.argv[1]
    if cmd == "table":
        rows = [snapshot(n) for n in range(1, 7) if os.path.exists(os.path.join(OUT, f"t{n}", "checks.json"))]
        keys = ["sources", "developments", "share_of_sources_quoted", "share_of_extracted_developments_kept", "scenarios",
                "chapter_items_failed", "cards_failed", "speculative_failed", "lookback_rows_not_stated", "reasoning_items_held",
                "replay_findings_per_1000_words", "sources_not_read", "cost_usd"]
        print(f"{'':42}" + "".join(f"t{r['topic']:<8}" for r in rows))
        for k in keys:
            vals = [r.get(k) for r in rows]; nums = [v for v in vals if isinstance(v, (int, float))]
            mid = sorted(nums)[len(nums) // 2] if nums else None
            far = lambda v: len(nums) >= 3 and isinstance(v, (int, float)) and mid and abs(v - mid) > 0.5 * abs(mid)
            print(f"{k:42}" + "".join(f"{(str(v) + ('*' if far(v) else '')):<9}" for v in vals))
        print("* more than half away from the middle topic")
        return
    n = int(sys.argv[2]); m = snapshot(n)
    if cmd == "snapshot":
        print(json.dumps(m, indent=1)); return
    os.makedirs(REF, exist_ok=True)
    ref_path = os.path.join(REF, f"t{n}.json")
    if cmd == "baseline":
        json.dump(m, open(ref_path, "w"), indent=1); print("reference saved:", ref_path); return
    ref = json.load(open(ref_path)); worse = []
    if ref["corpus_sha256"] != m["corpus_sha256"]:
        print("NOTE: the source list differs from the reference, so the numbers are not like for like")
    for k, (direction, slack) in LIMITS.items():
        a, b = ref.get(k), m.get(k)
        if not isinstance(a, (int, float)) or not isinstance(b, (int, float)): continue
        bad = (b - a > slack) if direction == "up" else (a - b > slack)
        print(f"{'WORSE' if bad else 'ok   '} {k:42} reference {a:<8} now {b}")
        if bad: worse.append(k)
    sys.exit(1 if worse else 0)


if __name__ == "__main__":
    main()
