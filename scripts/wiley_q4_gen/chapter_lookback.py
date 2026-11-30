"""Relabel a chapter's look back at Q3 with the rule the brief uses, and count the footer from the rows.

    chapter_lookback.py <n> [--dry-run]

The first look back called a Q3 item "in line with Q3" when any development went its way. Two things were missing.
Q3 gave each item a time frame, and an item whose period has not begun cannot be confirmed yet. And a launch, a pilot or
an application is a sign, not the outcome Q3 described. So for each row marked supports, challenges or both: code works
out whether Q3's period has begun (brief.horizon), and one model call per chapter says whether the reported fact is the
thing itself, an early signal or unrelated (the brief's q3match question). Code then sets the label:
  the thing itself, period begun        -> stays as it was
  an early signal, or period not begun  -> "early" (printed as an early signal)
  unrelated                             -> "related" (related news only)
The counts in lookback.json are recomputed from the rows, so the footer cannot disagree with them. The file as it was
is kept as lookback_before_relabel.json.
"""
import json, os, shutil, subprocess, sys

import paths  # noqa: E402
HERE = paths.HERE
import brief as B  # noqa: E402
S = B.S
n = OUT = None                      # set by main()
DRY = False
P = lambda f: os.path.join(OUT, f)


def main(argv=None):
    global n, OUT, DRY
    argv = sys.argv if argv is None else argv
    n, DRY = int(argv[1]), "--dry-run" in argv
    OUT = paths.topic_dir(n)
    paths.enter_site()
    src = P("lookback_before_relabel.json") if os.path.exists(P("lookback_before_relabel.json")) else P("lookback.json")
    lb = json.load(open(src, encoding="utf8"))
    items, q3_date = S.q3_items(n)
    frame = {str(x.get("id")): x.get("timeframe") for x in items}
    cut = B.cutoff()
    rows = [r for r in lb["rows"] if r["relation"] in ("supports", "challenges", "both")]
    pairs = [{"id": r["id"], "q3_claim": f"{r.get('title') or ''}: {r.get('expected') or ''}", "reported_this_quarter": r.get("observed") or ""} for r in rows]
    prompt = B.q3match_prompt(pairs)
    if DRY:
        print(json.dumps({"rows_to_judge": len(pairs), "worst_case_usd": round(S.worst_case(prompt, "claude-opus-5-5", 2500), 2)})); return
    if not os.path.exists(P("lookback_match_reply.txt")):
        reply, row = S.call(prompt, model="claude-opus-5-5", step="lookback relabel", n=n, max_output=2500)
        open(P("lookback_match_reply.txt"), "w", encoding="utf8").write(reply)
    match = {x.get("id"): x.get("relation") for x in S.salvage_list(open(P("lookback_match_reply.txt"), encoding="utf8").read(), "matches") if isinstance(x, dict)}
    if not os.path.exists(P("lookback_before_relabel.json")):
        shutil.copy(P("lookback.json"), P("lookback_before_relabel.json"))
    for r in lb["rows"]:
        r["timing"] = B.horizon(frame.get(r["id"]), q3_date, cut)
        if r["relation"] not in ("supports", "challenges", "both"):
            continue
        m = match.get(r["id"])
        not_begun = "has not begun" in r["timing"] or "has not opened yet" in r["timing"] or "not come yet" in r["timing"]
        r["relation_first"], r["match"] = r["relation"], m or "not judged"
        if m == "unrelated":
            r["relation"] = "related"
        elif m != "direct" or not_begun:
            r["relation"] = "early"
    lb["counts"] = {k: sum(1 for r in lb["rows"] if r["relation"] == k) for k in ("supports", "challenges", "both", "early", "related", "untested")}
    lb["counts"]["not_stated"] = (json.load(open(src, encoding="utf8"))["counts"]).get("not_stated", 0)
    json.dump(lb, open(P("lookback.json"), "w", encoding="utf8"), indent=1, ensure_ascii=False)
    print(json.dumps({"topic": n, "judged": len(pairs), "before": json.load(open(src, encoding="utf8"))["counts"], "after": lb["counts"]}))
    p = subprocess.run([sys.executable, os.path.join(HERE, "render_one.py"), str(n)], capture_output=True, text=True, cwd=paths.ROOT, env=paths.child_env())
    print("rendered" if p.returncode == 0 else "RENDER FAILED: " + (p.stdout + p.stderr)[-500:])


if __name__ == "__main__":
    main()
