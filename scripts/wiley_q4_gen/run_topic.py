"""Run one topic end to end, or price it first.

    run_topic.py <n> --estimate     no model call: counts the sources and prints an estimated cost
    run_topic.py <n>                sources, reading, chapter, cards, reasoning check, speculative scenarios, Q3 look back, render
    run_topic.py <n> --model-repair the 27 Nov 2026 route: a model corrects each held sentence once and code deletes what still fails

The reasoning check only flags. If it holds any sentence the run stops before rendering and names the two commands
an editor's decisions go through.

Each step is a separate command (corpus.py, steps.py, render_one.py), so a failed step can be rerun on its own. A step
whose output file exists is skipped; delete the file to redo it. A step that is refused, cut off or crashes writes no
output file, so the next run does it again. Every paid call is checked against the two limits in steps.py before it
is sent. The run stops, without rendering, if the reading is incomplete or anything fails its checks after one repair.
"""
import json, math, os, subprocess, sys

import paths  # noqa: E402
HERE = paths.HERE
ROOT, PY = paths.ROOT, paths.PY


def run(*args):
    print("\n$", " ".join(args), flush=True)
    p = subprocess.run([PY, os.path.join(HERE, args[0]), *args[1:]], cwd=ROOT, capture_output=True, text=True, env=paths.child_env())
    out = "\n".join(l for l in (p.stdout + p.stderr).splitlines() if " - INFO - " not in l and "Warning" not in l)
    print(out[-3000:], flush=True)
    if p.returncode:
        raise SystemExit(f"step failed: {' '.join(args)}")
    return out


def estimate(n):
    out = run("corpus.py", str(n), "--dry-run")
    info = next(json.loads(l) for l in out.splitlines() if l.startswith('{"topic"'))
    triage_chars = int(next(l for l in out.splitlines() if l.startswith("triage prompt chars")).split(":")[1])
    sources = min(info["read"], info["to_sort"] + info["october_admitted"])
    parts = {"sorting the whole quarter (Sonnet 5.5)": triage_chars / 3.0 * 2.20 / 1e6 + info["to_sort"] * 6 * 11 / 1e6,
             "reading the sources (Opus 5.5)": sources * 2.31 / 107,
             "chapter, one repair, cards, speculative scenarios (Opus 5.5)": 1.30,
             "Q3 look back, two calls and a retry (Opus 5.5)": 0.80}
    print(json.dumps({"topic": info["topic"], "articles_sorted": info["to_sort"], "sources_read": sources,
                      "estimate_usd": {k: round(v, 2) for k, v in parts.items()}, "estimate_total_usd": round(sum(parts.values()), 2),
                      "basis": "topic 6 on 26 Nov: $2.31 to read 107 sources. The later steps are priced about 40% above topic 6 because they receive about twice as many developments; that part is a guess"}))


def main():
    paths.enter_site()
    n = int(sys.argv[1])
    if "--estimate" in sys.argv:
        estimate(n); return
    out_dir = paths.topic_dir(n)
    have = lambda f: os.path.exists(os.path.join(out_dir, f))
    load = lambda f: json.load(open(os.path.join(out_dir, f), encoding="utf8"))
    if not have("corpus.json"): run("corpus.py", str(n))

    def unread():
        if not have("extract_progress.json"): return None
        p, total = load("extract_progress.json"), len(load("corpus.json"))
        return total - len(set(p["read"]) | set(p["skipped"]))
    if unread() != 0:
        run("steps.py", str(n), "extract")
        if unread():                                   # a batch was refused or cut off: once more, in small batches
            run("steps.py", str(n), "extract", "--batch", "10")
        left = unread()
        if left and left > 0.1 * len(load("corpus.json")):
            raise SystemExit(f"{left} sources were never read; not writing a chapter from the rest. See extract_progress.json.")

    if not have("background.json"): run("background.py", str(n))      # free: earlier mentions per development
    if not have("chapter.json"): run("steps.py", str(n), "write")
    run("steps.py", str(n), "check")
    bad = lambda: sum(1 for x in load("checks.json")["items"] if not x["ok"])
    if bad() and not have("repair_reply.txt"):
        run("steps.py", str(n), "repair")
    if bad() or load("checks.json")["summary"]["structure_problems"]:
        raise SystemExit(f"{bad()} chapter items still fail their checks; nothing was rendered. See checks.json.")
    if not have("cards.json"): run("steps.py", str(n), "cards")
    # The reasoning check: every model-written sentence of the chapter and its cards, twice. render_one.py refuses a
    # chapter that has not been through it. Since 30 Nov 2026 the check only flags, as in the brief: what it holds is
    # listed for an editor and nothing is rewritten or deleted. --model-repair is the route of 27 Nov 2026: one model
    # correction per held sentence, a confirm pass, and deletion of what still fails.
    final = load("gate_final.json") if have("gate_final.json") else None
    if "--model-repair" in sys.argv:
        if final is None or final.get("changed") or not have("gate_repair.json"):
            for k in ("1", "2"):
                if not have(f"gate_pass{k}.json"): run("gate.py", "run", str(n), "--pass", k)
            if not have("gate_repair.json"): run("prune.py", str(n), "--repair")
            if load("gate_final.json").get("changed") and not have("gate_confirm.json"): run("gate.py", "run", str(n), "--confirm")
            run("prune.py", str(n), "--finish")
    elif final is None:
        for k in ("1", "2"):
            if not have(f"gate_pass{k}.json"): run("gate.py", "run", str(n), "--pass", k)
        run("prune.py", str(n), "--flag")
    if load("gate_final.json").get("below_minimum"):
        raise SystemExit(f"after the reasoning check too little is left: {load('gate_final.json')['below_minimum']}; nothing was rendered.")
    if not have("outliers.json"): run("steps.py", str(n), "outliers")
    if not have("lookback.json"): run("steps.py", str(n), "lookback")
    import textutil
    waiting, flags = load("gate_final.json").get("changed") or [], textutil.open_flags(out_dir)
    if waiting or flags:
        raise SystemExit(f"topic {n} is written and checked but not rendered: {len(flags)} flagged sentences need an editor's decision "
                         f"(sources_round_for_editor.json, then chapter_edit.py {n}) and {len(waiting)} reworded items need a recheck "
                         f"(gate.py run {n} --confirm, then chapter_edit.py {n} --close). `render_one.py {n} --draft` shows it as it stands.")
    run("render_one.py", str(n))
    summary = {f: load(f)["summary"] for f in ("checks.json", "cards_checks.json", "outliers_checks.json", "lookback_checks.json") if have(f)}
    summary["sources_not_read"] = unread()
    print(json.dumps(summary, indent=1))


if __name__ == "__main__":
    main()
