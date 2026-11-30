"""Reviewer replay on like-for-like text: the new chapter, the Q4 chapter as delivered on 25 Nov, and the Q3 chapter.

    replay.py text <n>                    free: word counts per version and the sections all three versions have
    replay.py run <n> <version> --k 1     paid: one replay; version is new, delivered or q3; k is the run number (1-3)
    replay.py run brief new --k 1         paid: one replay of out/brief/brief.json as it will be printed
    replay.py summary <n>                 free: median and spread per version, and the "better than Q3" rule
    add --dry-run to `run` to price it without sending; add --model to use another model for one run

The same sections, in the same order, are sent for every version; a section one version lacks is left out of all
three. The look back is never included (Q3 has none). Unit: findings per 1,000 words AND the raw count: the rule
needs both to be lower, because a rate alone favours the longer text.
Rule (spec section 5, criterion B): the highest of the new chapter's runs is below the lowest of Q3's runs.
"""
import argparse, hashlib, json, os, pickle, re, statistics, sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
_argv, sys.argv = sys.argv, [sys.argv[0]]
import steps as S, chapter as C, evals as E, topics as T  # noqa: E402
sys.argv = _argv

ORDER = ["BRIEFING", "SCENARIOS", "SUMMARY CARDS", "RECOMMENDATIONS AND NEXT STEPS", "KEY INSIGHTS", "PRINCIPLES", "OUTLIER SCENARIOS"]
VERSIONS = ("new", "delivered", "q3")
flat = lambda v: v if isinstance(v, str) else " ".join(flat(x) for x in (v.values() if isinstance(v, dict) else v)) if isinstance(v, (dict, list)) else str(v or "")


def from_chapter(ch, cards, outl):
    b = ch.get("topic_briefing") or {}
    sec = {k: [] for k in ORDER}
    sec["BRIEFING"] = [str(b.get("headline") or ""), str(b.get("lede") or ""), str(b.get("intelligence_view") or "")] + \
                      [f"{t.get('name')}: {t.get('body')}" for t in b.get("tensions") or [] if isinstance(t, dict)]
    for s in ch.get("scenarios") or []:
        sec["SCENARIOS"].append(f"[{s.get('type')}, {s.get('timeframe')}] {s.get('title')}. {s.get('description')}" + (f" (Assumes: {s['assumption']})" if s.get("assumption") else ""))
    for c in cards or []:
        if isinstance(c, str):
            sec["SUMMARY CARDS"].append(c); continue
        fork, win = c.get("decision_fork") or {}, c.get("action_window") or {}
        sec["SUMMARY CARDS"].append(f"{c.get('topic_title')}. {c.get('opening_statement')} {(c.get('minority_view') or {}).get('statement') or ''} Signal: {c.get('primary_signal')} "
                                    + " ".join(f"{(fork.get(k) or {}).get('condition')} -> {(fork.get(k) or {}).get('outcome')}." for k in ("condition_a", "condition_b"))
                                    + " " + " ".join(f"{(win.get(k) or {}).get('timeframe')}: {(win.get(k) or {}).get('action')}" for k in ("assessment", "positioning")))
    sec["RECOMMENDATIONS AND NEXT STEPS"] = [f"{r.get('headline')}. {r.get('rationale')}" for r in ch.get("strategic_recommendations") or []] + \
                                            [f"{r.get('category')}: {r.get('action')}" for r in ch.get("next_steps") or []]
    sec["KEY INSIGHTS"] = [str(k) for k in ch.get("key_insights") or []]
    sec["PRINCIPLES"] = [f"{p.get('headline')}. {p.get('body')}" for p in (ch.get("executive_decision_framework") or {}).get("principles") or []]
    for s in outl or []:
        sec["OUTLIER SCENARIOS"].append(s if isinstance(s, str) else f"{s.get('title')}. " + re.sub(r"\*\*", "", str(s.get("description") or "")))
    return {k: [x for x in v if x and x.strip() and x.strip() != "None"] for k, v in sec.items()}


def sections(n, version):
    if version == "new":
        o = os.path.join(HERE, "out", f"t{n}")
        load = lambda f, d: json.load(open(os.path.join(o, f), encoding="utf8")) if os.path.exists(os.path.join(o, f)) else d
        return from_chapter(load("chapter.json", {}), load("cards.json", []), load("outliers_render.json", []))
    if version == "delivered":
        d = pickle.load(open(os.path.join(C.ROOT, "work/q4_report/pins", f"t{n}.pkl"), "rb"))
        a, r, _ = d["item"]
        ch = r["raw_output"] if isinstance(r["raw_output"], dict) else json.loads(r["raw_output"])
        return from_chapter(ch, a.get("_exec_summary_cards") or [], a.get("_eos_scenarios") or [])
    cfg = T.cfg(n)      # q3
    if cfg.get("context"):
        man = json.load(open(cfg["context"], encoding="utf8"))["prior_manifest"]
        ch = {"topic_briefing": {}, "scenarios": [], "strategic_recommendations": [], "next_steps": [], "key_insights": [],
              "executive_decision_framework": {"principles": []}}
        cards, outl = [], []
        for x in man:
            f, c, pid = x["field"], x["content"], str(x.get("prior_item_id") or "")
            if f == "topic_briefing":
                key = pid.split(".")[2] if pid.count(".") >= 2 else "lede"
                if key.startswith("tension") or isinstance(c, (dict, list)):
                    ch["topic_briefing"].setdefault("tensions", []).append(c if isinstance(c, dict) else {"name": key, "body": flat(c)})
                else:
                    ch["topic_briefing"][key if key in ("headline", "lede", "intelligence_view") else "lede"] = \
                        (ch["topic_briefing"].get(key, "") + " " + flat(c)).strip() if key not in ("headline", "lede", "intelligence_view") else flat(c)
            elif f in ("scenarios", "strategic_recommendations", "next_steps", "key_insights"):
                ch[f].append(c)
            elif f == "executive_decision_framework":
                ch[f]["principles"].append(c)
            elif f == "delivered_executive_cards":
                cards.append(flat(c))
            elif f == "delivered_wildcards":
                outl.append(flat(c))
        return from_chapter(ch, cards, outl)
    from sqlalchemy import text
    from app.database import get_database_instance
    row = get_database_instance().facade._execute_with_rollback(text("select raw_output from future_horizons_runs where id = :i"), {"i": cfg["q3_run"]}).fetchone()
    raw = row[0] if isinstance(row[0], dict) else json.loads(row[0])
    return from_chapter(raw, [], [])


def common(n):
    secs = {v: sections(n, v) for v in VERSIONS}
    keep = [k for k in ORDER if all(secs[v][k] for v in VERSIONS)]
    return secs, keep


def text_of(sec, keep):
    return "\n".join(line for k in keep for line in (["# " + k] + sec[k]))


BRIEF_OUT = os.environ.get("Q4GEN_BRIEF_OUT") or os.path.join(HERE, "out", "brief")


def brief_text():
    b = json.load(open(os.path.join(BRIEF_OUT, "brief.json"), encoding="utf8"))
    return b["printed_text"]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("what", choices=["text", "run", "summary"])
    ap.add_argument("n")
    ap.add_argument("version", nargs="?", choices=VERSIONS)
    ap.add_argument("--k", type=int, default=1)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--model", default="claude-opus-5-5")
    a = ap.parse_args()
    brief = a.n == "brief"
    n = 0 if brief else int(a.n)
    out_dir = BRIEF_OUT if brief else os.path.join(HERE, "out", f"t{n}")
    if brief:
        secs, keep = None, None
    else:
        secs, keep = common(n)
    if a.what == "text":
        print(json.dumps({"sections_compared": keep, "left_out": [k for k in ORDER if k not in keep],
                          "words": {v: len(text_of(secs[v], keep).split()) for v in VERSIONS}}, indent=1)); return
    if a.what == "run":
        body = brief_text() if brief else text_of(secs[a.version], keep)
        topic = "the quarter (executive brief)" if brief else C.topic_name(n)
        prompt = E.replay_prompt(topic, body)
        tag = "" if a.model == "claude-opus-5-5" else "_" + re.sub(r"\W", "", a.model)[-10:]
        name = f"replay2_{a.version or 'new'}_{a.k}{tag}"
        if a.dry_run:
            print(json.dumps({"run": name, "words": len(body.split()), "worst_case_usd": round(S.worst_case(prompt, a.model, 16000), 2)})); return
        text_sha = hashlib.sha256(body.encode("utf8")).hexdigest()[:16]
        if os.path.exists(os.path.join(out_dir, name + ".json")):
            was = json.load(open(os.path.join(out_dir, name + ".json"), encoding="utf8"))["summary"].get("text_sha")
            if was == text_sha:
                print(name, "is on disk for exactly this text; not run again"); return
            raise SystemExit(f"{name}.json is on disk but reviewed different text (or has no record of its text). "
                             "Move it aside to run the replay on the current text.")
        reply, row = S.call(prompt, model=a.model, step="replay " + name, n=n, max_output=16000)
        open(os.path.join(out_dir, name + "_reply.txt"), "w", encoding="utf8").write(reply)
        if row["finish_reason"] != "stop":
            raise SystemExit("the reply was cut off; nothing was scored")
        nb = C.norm(body)
        found = [f for f in S.salvage_list(reply, "findings") if isinstance(f, dict)]
        kept = [f for f in found if f.get("category") in E.REVIEW and len(C.norm(f.get("quote")).split()) >= 5 and C.norm(f.get("quote")) in nb]
        res = {"version": a.version or "new", "run": a.k, "model": a.model, "sections": keep, "words": len(body.split()), "text_sha": text_sha, "findings": len(kept),
               "per_1000_words": round(1000 * len(kept) / max(len(body.split()), 1), 1), "by_category": {k: sum(1 for f in kept if f["category"] == k) for k in E.REVIEW}}
        json.dump({"summary": res, "findings": kept, "discarded": [f for f in found if f not in kept]}, open(os.path.join(out_dir, name + ".json"), "w", encoding="utf8"), indent=1, ensure_ascii=False)
        print(json.dumps(res)); return
    runs = {}
    for f in sorted(os.listdir(out_dir)):
        m = re.fullmatch(r"replay2_(new|delivered|q3)_(\d)\w*\.json", f)
        if m:
            runs.setdefault(m.group(1), []).append(json.load(open(os.path.join(out_dir, f), encoding="utf8"))["summary"])
    out = {}
    for v, rs in runs.items():
        rate, cnt = [r["per_1000_words"] for r in rs], [r["findings"] for r in rs]
        out[v] = {"runs": len(rs), "per_1000_words": {"median": statistics.median(rate), "low": min(rate), "high": max(rate)},
                  "findings": {"median": statistics.median(cnt), "low": min(cnt), "high": max(cnt)}}
    if "new" in out and "q3" in out:
        out["better_than_q3"] = bool(out["new"]["per_1000_words"]["high"] < out["q3"]["per_1000_words"]["low"] and out["new"]["findings"]["high"] < out["q3"]["findings"]["low"])
        out["rule"] = "the new version's worst run is below Q3's best run, on both the rate and the count"
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
