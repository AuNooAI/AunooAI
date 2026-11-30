"""The executive brief, end to end, in one command.

    run_brief.py --estimate                      no model call: what each paid step would cost at most
    run_brief.py                                 runs every step that has no output yet, in order, and stops at the first failure
    run_brief.py --out DIR --inputs DIR          write the brief to DIR and read the topics' files from a frozen copy
    run_brief.py --freeze DIR                    make that frozen copy (brief.py freeze), then stop
    run_brief.py --replay                        also run the reviewer replay three times at the end (paid)

Order (each is its own command and can be rerun alone; a step whose output exists is skipped):
    brief.py recover <n>        topics 1, 2, 3, 5, 6     a second reading of articles already read, for material commercial facts the first reading dropped
    brief.py stories <n>        topics 1, 2, 3, 5, 6     a model groups developments into stories
    brief.py pick                                        code picks ten and checks Wiley's three gaps
    brief.py deals                                       products, partnerships, licences and pilots: a model points, code keeps what is there word for word
    brief.py write                                       per story: judgment, one dated event, its likelihood with a reason, its impact (one retry on code's reasons)
    brief.py page1                                       one answer to the central question from evidence across the brief, with Wiley's own position (one retry)
    brief.py lookback                                    Q3's own words against what was reported since
    brief.py q3match                                     each match judged: the thing itself, an early signal, or unrelated
    brief.py build                                       code assembles brief.json; stops here if a code check failed
    gate.py run brief --pass 1, 2                        the reasoning check on every judgment sentence, twice. It changes nothing.
    brief.py recheck                                     only when an editor revised a sentence or an input changed
    brief.py flags                                       review.html: what was flagged, the evidence, the reason
    render_brief.py                                      the final brief, when no flag is open; otherwise a draft, and the list of what an editor must decide
    check_export.py                                      free: every printed source number, every quoted passage, slides against web page, page layout

Every paid call goes through steps.call, so the two spend limits apply (Q4GEN_TOTAL_CAP, Q4GEN_TOPIC_CAP).
"""
import json, os, subprocess, sys

import paths  # noqa: E402
HERE = paths.HERE
ROOT, PY = paths.ROOT, paths.PY


def arg(name):
    return sys.argv[sys.argv.index(name) + 1] if name in sys.argv else None


ENV = paths.child_env()
if arg("--out"): ENV["Q4GEN_BRIEF_OUT"] = os.path.abspath(arg("--out"))
if arg("--inputs"): ENV["Q4GEN_INPUTS"] = os.path.abspath(arg("--inputs"))
OUT = ENV.get("Q4GEN_BRIEF_OUT") or os.path.join(paths.DATA, "brief")
_in = ENV.get("Q4GEN_INPUTS") or paths.DATA          # the same settings file brief.py reads
_cfg = os.path.join(_in, "client.json") if os.path.exists(os.path.join(_in, "client.json")) else os.path.join(HERE, "client_default.json")
TOPICS = tuple(json.load(open(_cfg, encoding="utf8"))["topics"])
have = lambda f: os.path.exists(os.path.join(OUT, f))
load = lambda f: json.load(open(os.path.join(OUT, f), encoding="utf8"))


def run(*args, ok_codes=(0,)):
    print("\n$", " ".join(args), flush=True)
    p = subprocess.run([PY, os.path.join(HERE, args[0]), *args[1:]], cwd=ROOT, capture_output=True, text=True, env=ENV)
    out = "\n".join(l for l in (p.stdout + p.stderr).splitlines() if " - INFO - " not in l and "Warning" not in l and "Exception ignored" not in l
                    and "Traceback" not in l and "database.py" not in l and "AttributeError: 'NoneType'" not in l)
    if p.returncode not in ok_codes:       # a failed step shows everything it printed, the traceback included
        print("\n".join(l for l in (p.stdout + p.stderr).splitlines() if " - INFO - " not in l)[-6000:], flush=True)
        raise SystemExit(f"step failed: {' '.join(args)}")
    print(out[-3000:], flush=True)
    return p.returncode, out


def main():
    paths.enter_site()
    if arg("--freeze"):
        run("brief.py", "freeze", os.path.abspath(arg("--freeze"))); return
    if "--estimate" in sys.argv:
        for n in TOPICS:
            run("brief.py", "stories", str(n), "--dry-run")
        run("brief.py", "deals", "--dry-run")
        print("\nwrite, page one, look-back and two reasoning passes can only be priced once the stories exist: about $2.50 more at the 27 Nov sizes")
        return
    os.makedirs(OUT, exist_ok=True)
    for n in TOPICS:                      # a second reading of the articles that name a publisher, AI and a deal: free when its reply is on disk
        run("brief.py", "recover", str(n))
    for n in TOPICS:
        if not have(f"stories_t{n}.json"):
            run("brief.py", "stories", str(n))
    if not have("picked.json"):
        run("brief.py", "pick")
    run("brief.py", "deals")
    run("brief.py", "dealstatus")           # announced or in use: asks only about rows with no answer yet
    run("brief.py", "write")
    run("brief.py", "page1")
    run("brief.py", "lookback")
    run("brief.py", "q3match")
    run("brief.py", "build")
    if load("brief.json").get("failed_code_checks"):
        raise SystemExit("a code check failed; see brief.json 'failed_code_checks'. Nothing further was run.")
    for k in ("1", "2"):
        if not have(f"gate_pass{k}.json"):
            run("gate.py", "run", "brief", "--pass", k)
    run("brief.py", "recheck")
    run("brief.py", "flags")
    review = load("review.json")
    final = not review["undecided"] and not review["uncovered"]
    code, out = run("render_brief.py", *([] if final else ["--draft"]))
    run("check_export.py", *(["--final"] if final else []))      # free: citations, quotations, both formats, layout; a failure stops here
    if "--replay" in sys.argv:
        for k in ("1", "2", "3"):
            run("replay.py", "run", "brief", "new", "--k", k)
    b = load("brief.json")
    print(json.dumps({"exported_as": "final" if final else "draft",
                      "developments": len(b["stories"]), "page_one_rests_on": len((b.get("page_one") or {}).get("developments") or []),
                      "comparison_rows": len(b["deals"]), "q3_rows": len(b["lookback"]), "speculative": len(b["speculative"]), "sources_cited": len(b["references"]),
                      "likelihoods": {x: sum(1 for s in b["stories"] if s["likelihood"] == x) for x in sorted({s["likelihood"] for s in b["stories"]})},
                      "flags": len(review["flags"]), "flags_an_editor_must_decide": len(review["undecided"]),
                      "editor_page": os.path.join(OUT, "review.html"),
                      "files": [os.path.join(OUT, ("brief" if final else "brief_DRAFT") + ext) for ext in (".pptx", ".html")]}, indent=1))


if __name__ == "__main__":
    main()
