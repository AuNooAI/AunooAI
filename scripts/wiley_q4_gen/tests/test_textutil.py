import json, os
import textutil


def test_replace_one_whole_sentence():
    assert textutil.replace_sentence("First point. Second point. Third.", "Second point.", "A new one.") == "First point. A new one. Third."


def test_replace_whole_field():
    assert textutil.replace_sentence("A title", "A title", "Another title") == "Another title"


def test_no_replace_when_the_sentence_is_there_twice():
    assert textutil.replace_sentence("It rose. It fell. It rose.", "It rose.", "It climbed.") is None


def test_no_replace_inside_a_longer_sentence():
    # "Prices rose." also ends the longer sentence "Analysts said prices rose." after a case change; and a short
    # sentence sitting inside a quotation is not a sentence of its own.
    assert textutil.replace_sentence('He wrote "Costs fell." in the note.', "Costs fell.", "Costs rose.") is None
    assert textutil.replace_sentence("Open access grew.", "access grew.", "x") is None


def test_no_replace_when_absent():
    assert textutil.replace_sentence("One. Two.", "Three.", "x") is None


def _folder(tmp_path, decisions=None, printed="Sales doubled. Staff stayed flat."):
    json.dump({"topic_briefing": {"lede": printed}}, open(tmp_path / "chapter.json", "w"))
    json.dump([], open(tmp_path / "cards.json", "w"))
    json.dump([{"where": "briefing.lede", "sentence": "Sales doubled.", "why": "x"}], open(tmp_path / "sources_round_for_editor.json", "w"))
    if decisions is not None:
        json.dump(decisions, open(tmp_path / "editor_decisions.json", "w"))
    return str(tmp_path)


def test_flag_is_open_until_decided(tmp_path):
    assert [f["where"] for f in textutil.open_flags(_folder(tmp_path))] == ["briefing.lede"]


def test_flag_closed_by_an_approval(tmp_path):
    d = _folder(tmp_path, [{"where": "briefing.lede", "old": "Sales doubled.", "new": "Sales doubled.", "decision": "approve"}])
    assert textutil.open_flags(d) == []


def test_flag_closed_when_the_sentence_is_gone(tmp_path):
    assert textutil.open_flags(_folder(tmp_path, printed="Sales rose. Staff stayed flat.")) == []


def test_no_list_means_no_flags(tmp_path):
    json.dump({}, open(tmp_path / "chapter.json", "w"))
    assert textutil.open_flags(str(tmp_path)) == []
