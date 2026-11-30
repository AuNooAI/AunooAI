"""The chapter follows the brief's rule: the check flags, an editor decides, a rewording is rechecked before the
chapter is final. Also the export check's quotation rule, the spend limits, and import without side effects."""
import json, os, subprocess, sys
import pytest
import paths, gate, prune, chapter_edit, check_export, steps
from helpers import chapter

GEN = paths.HERE


def _topic(n, ch=None, cards=None):
    d = paths.topic_dir(n); os.makedirs(d, exist_ok=True)
    for f in os.listdir(d):
        os.remove(os.path.join(d, f))
    json.dump(ch or chapter(), open(os.path.join(d, "chapter.json"), "w")); json.dump(cards or [], open(os.path.join(d, "cards.json"), "w"))
    return d


def _pass(n, held):
    """A saved pass file for the current text in which the sentence numbers in `held` ({item id: [s]}) got a hard objection."""
    hard = sorted(gate.E.HARD)[0]
    items = []
    for it in gate.chapter_items(n)[0]:
        counted = [{"s": s, "type": hard, "needs": "say less", "item_phrase": it["sentences"][s - 1]["text"][:12], "evidence_phrase": "signed"} for s in held.get(it["id"], [])]
        items.append({**it, "counted": counted, "held": held.get(it["id"], [])})
    return {"items": items}


def test_flag_route_changes_no_text_and_lists_for_the_editor(capsys):
    d = _topic(1); before = open(os.path.join(d, "chapter.json")).read()
    for k in (1, 2):
        json.dump(_pass(1, {"insight0": [1], "scenario0": [1]}), open(os.path.join(d, f"gate_pass{k}.json"), "w"))
    prune.flag(1)
    assert open(os.path.join(d, "chapter.json")).read() == before                       # nothing rewritten or deleted
    todo = json.load(open(os.path.join(d, "sources_round_for_editor.json")))
    assert [t["where"] for t in todo] == ["insight0.text"]                               # a scenario title is noted, never listed
    gf = json.load(open(os.path.join(d, "gate_final.json")))
    assert gf["changed"] == [] and gf["final"] == {it["id"]: it["sha"] for it in gate.chapter_items(1)[0]}
    import textutil
    assert len(textutil.open_flags(d)) == 1                                              # so render_one.py and release.py refuse


def test_reworded_item_waits_then_closes_on_a_clean_confirm_pass(capsys):
    d = _topic(2)
    old = {it["id"]: it["sha"] for it in gate.chapter_items(2)[0]}
    ch = chapter(); ch["key_insights"] = ["One licence was signed [1]."]                 # the editor's rewording, already applied
    json.dump(ch, open(os.path.join(d, "chapter.json"), "w"))
    json.dump({"final": {it["id"]: it["sha"] for it in gate.chapter_items(2)[0]}, "changed": ["insight0"], "below_minimum": {}}, open(os.path.join(d, "gate_final.json"), "w"))
    chapter_edit.n, chapter_edit.OUT = 2, d
    chapter_edit.render(["insight0"])
    assert "have not been rechecked" in capsys.readouterr().out
    with pytest.raises(SystemExit, match="--confirm first"):
        chapter_edit.close()
    stale = _pass(2, {}); stale["items"] = [dict(it, sha=old[it["id"]]) for it in stale["items"]]
    json.dump(stale, open(os.path.join(d, "gate_confirm.json"), "w"))
    with pytest.raises(SystemExit, match="does not cover the text as it now reads"):
        chapter_edit.close()
    json.dump(_pass(2, {"insight0": [1]}), open(os.path.join(d, "gate_confirm.json"), "w"))
    chapter_edit.render = lambda waiting: None                                            # no slides in this test
    chapter_edit.close()
    gf = json.load(open(os.path.join(d, "gate_final.json")))
    assert gf["changed"] == [] and gf["rechecked"] == ["insight0"]
    todo = json.load(open(os.path.join(d, "sources_round_for_editor.json")))
    assert todo[0]["sentence"] == "One licence was signed [1]." and "after an editor's rewording" in todo[0]["why"]


def test_export_check_tests_a_passage_whose_source_has_no_printed_number():
    devs = {"t5:d1": {"topic": 5, "dev": {"evidence": [{"n": 1, "quote": "signed a licence"}, {"n": 2, "quote": "worth ten million"}, {"n": 3, "quote": "never said this"}]}}}
    text = {1: "They signed a licence today.", 2: "It is worth ten million dollars.", 3: "Something else entirely."}
    back = {(5, 1): 7, (5, 2): 8}                                                         # article 3 has no printed number
    cmap = {7: {"passages": []}, 8: {"passages": []}}
    bad = check_export.quotation_problems(["t5:d1"], devs, back, lambda t, n: text[n], str.lower, cmap)
    assert len(bad) == 1 and bad[0].startswith("[no printed number] t5:d1") and len(cmap[7]["passages"]) == 1
    devs["t5:d1"]["dev"]["evidence"][2]["quote"] = "something else"
    assert check_export.quotation_problems(["t5:d1"], devs, back, lambda t, n: text[n], str.lower) == []


def test_spend_limits_apply_to_every_topic_and_need_a_total(monkeypatch):
    monkeypatch.setattr(steps, "spent", lambda n=None: 12.0 if n == 5 else 20.0)
    monkeypatch.setattr(steps, "TOTAL_CAP", None)
    assert "Q4GEN_TOTAL_CAP is not set" in steps.limit_problem(1, 0.5)
    with pytest.raises(SystemExit, match="Q4GEN_TOTAL_CAP is not set"):
        steps.call("a prompt", model="claude-opus-5-5", step="x", n=1, max_output=100)       # stops before anything is loaded or sent
    monkeypatch.setattr(steps, "TOTAL_CAP", 100.0); monkeypatch.setattr(steps, "TOPIC_CAP", 10.0)
    assert "topic 5" in steps.limit_problem(5, 0.5)                                          # topic 5 is no longer exempt
    monkeypatch.setattr(steps, "spent", lambda n=None: 1.0)
    assert steps.limit_problem(5, 0.5) is None
    monkeypatch.setattr(steps, "TOTAL_CAP", 1.2)
    assert "over the approved" in steps.limit_problem(1, 0.5)


MODULES = ["paths", "topics", "textutil", "chapter", "steps", "evals", "gate", "prune", "brief", "corpus", "background", "replay", "metrics", "sources",
           "check_export", "render_brief", "render_one", "chapter_edit", "chapter_sources", "chapter_lookback", "run_topic", "run_brief"]


def test_importing_any_script_does_nothing(tmp_path):
    """No script reads its arguments, moves the working folder, opens a data file or renders when it is imported."""
    code = ("import os, sys; sys.argv = ['x']; before = os.getcwd(); sys.path.insert(0, %r)\n" % GEN +
            "\n".join(f"import {m}" for m in MODULES) +
            "\nassert os.getcwd() == before, 'the working folder moved'\nassert sys.argv == ['x']\nprint('imported', %d)" % len(MODULES))
    env = {**os.environ, "Q4GEN_DATA": str(tmp_path / "empty")}
    p = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, cwd=str(tmp_path), env=env)
    assert p.returncode == 0 and f"imported {len(MODULES)}" in p.stdout, (p.stdout + p.stderr)[-1500:]
    assert not os.path.exists(tmp_path / "empty") and os.listdir(tmp_path) == []


def test_folders_come_from_the_environment(tmp_path):
    code = "import sys; sys.path.insert(0, %r); import paths, topics; print(paths.ROOT); print(paths.DATA); print(paths.topic_dir(3)); print(topics.QUARTER_FILE)" % GEN
    env = {**os.environ, "AUNOO_ROOT": "/srv/site", "Q4GEN_DATA": str(tmp_path)}
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=env).stdout.split()
    assert out == ["/srv/site", str(tmp_path), str(tmp_path / "t3"), os.path.join(GEN, "quarter_default.json")]
    json.dump({**json.load(open(os.path.join(GEN, "quarter_default.json"))), "period": "Q1 2027"}, open(tmp_path / "quarter.json", "w"))
    code2 = "import sys; sys.path.insert(0, %r); import topics; print(topics.PERIOD); print(topics.TOPICS[1]['october'])" % GEN
    out = subprocess.run([sys.executable, "-c", code2], capture_output=True, text=True, env=env).stdout.strip().split("\n")
    assert out == ["Q1 2027", "/srv/site/work/q4_topics/attacks_on_expertise/inputs/input_review.json"]
