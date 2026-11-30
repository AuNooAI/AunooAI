"""The release step refuses each kind of unfinished chapter or brief, finds the chapter's first slide by reading the
deck, and lets only the allowed files through. No LibreOffice, no model."""
import json, os, time
import pytest
import gate, release, send_files
from helpers import topic_folder, brief_folder, deck, chapter


def problems(d, **kw):
    return release.chapter_gate(1, d, **kw)[0]


def test_a_finished_chapter_passes(tmp_path):
    bad, st = release.chapter_gate(1, topic_folder(str(tmp_path / "t1"), gate))
    assert bad == [] and st["chapter_starts_at_slide"] == 9


def test_failed_code_check_refused(tmp_path):
    d = topic_folder(str(tmp_path / "t1"), gate, checks__json={"summary": {"items_failed": 2, "structure_problems": []}, "developments": [], "items": []})
    assert "code checks fail" in problems(d)


def test_text_changed_after_the_check_refused(tmp_path):
    d = topic_folder(str(tmp_path / "t1"), gate)
    ch = chapter(); ch["key_insights"] = ["A licence was signed and it will transform the market [1]."]
    json.dump(ch, open(os.path.join(d, "chapter.json"), "w")); os.utime(os.path.join(d, "chapter.json"), (time.time() - 60,) * 2)
    assert any("changed after the reasoning check" in p for p in problems(d))


def test_reworded_items_waiting_for_recheck_refused(tmp_path):
    d = topic_folder(str(tmp_path / "t1"), gate)
    gf = json.load(open(os.path.join(d, "gate_final.json"))); gf["changed"] = ["insight0"]; json.dump(gf, open(os.path.join(d, "gate_final.json"), "w"))
    assert any("wait for a recheck" in p for p in problems(d))


def test_open_editor_flag_refused_then_passes_once_decided(tmp_path):
    flag = [{"where": "insight0.text", "sentence": "A licence was signed [1].", "why": "x"}]
    d = topic_folder(str(tmp_path / "t1"), gate, sources_round_for_editor__json=flag)
    assert any("no editor decision" in p for p in problems(d))
    json.dump([{"where": "insight0.text", "old": "A licence was signed [1].", "new": "A licence was signed [1].", "decision": "approve"}], open(os.path.join(d, "editor_decisions.json"), "w"))
    assert problems(d) == []


def test_unchecked_rewording_refused_unless_accepted_or_rechecked(tmp_path):
    d = topic_folder(str(tmp_path / "t1"), gate, editor_result__json={"reworded": ["insight0.text"], "approved_as_written": []})
    assert any("never rechecked" in p for p in problems(d))
    assert problems(d, accept_unchecked=True) == []
    gf = json.load(open(os.path.join(d, "gate_final.json"))); gf["rechecked"] = ["insight0"]; json.dump(gf, open(os.path.join(d, "gate_final.json"), "w"))
    assert problems(d) == []


def test_draft_slides_refused(tmp_path):
    d = topic_folder(str(tmp_path / "t1"), gate); deck(os.path.join(d, "render.pptx"), marker="draft, not for delivery")
    assert "the slides are marked as a draft" in problems(d)


def test_slides_older_than_text_refused(tmp_path):
    d = topic_folder(str(tmp_path / "t1"), gate); os.utime(os.path.join(d, "render.pptx"), (time.time() - 3600,) * 2)
    assert "the slides are older than the text" in problems(d)


def test_missing_gate_file_refused(tmp_path):
    d = topic_folder(str(tmp_path / "t1"), gate, gate_final__json=None)
    assert "gate_final.json is missing" in problems(d)


def test_brief_gate(tmp_path):
    assert release.brief_gate(brief_folder(str(tmp_path / "ok")))[0] == []
    assert any("'citations' is FAIL" in p for p in release.brief_gate(brief_folder(str(tmp_path / "a"), citations="FAIL"))[0])
    assert any("not the final brief" in p for p in release.brief_gate(brief_folder(str(tmp_path / "b"), file="brief_DRAFT"))[0])
    assert any("1 flags undecided" in p for p in release.brief_gate(brief_folder(str(tmp_path / "c"), undecided=1))[0])
    assert any("2 items not covered" in p for p in release.brief_gate(brief_folder(str(tmp_path / "d"), uncovered=2))[0])
    os.makedirs(tmp_path / "e"); assert any("is missing" in p for p in release.brief_gate(str(tmp_path / "e"))[0])


def test_chapter_start_is_read_from_the_deck_not_fixed(tmp_path):
    for intro in (3, 7, 9):
        p = str(tmp_path / f"d{intro}.pptx"); deck(p, intro=intro)
        assert release.body_start(release.slide_texts(p)) == intro + 1
    p = str(tmp_path / "none.pptx"); deck(p, cover="ONLY ONCE", intro=2)
    texts = release.slide_texts(p); texts[3] = "something else"
    assert release.body_start(texts) is None


def test_shared_intro_counts_only_identical_slides():
    a = ["cover", "i1", "i2", "about topic A", "cover", "body"]
    b = ["cover", "i1", "i2", "about topic B", "cover", "body"]
    assert release.shared_intro([a, b]) == 2


def test_only_the_allowed_names_and_no_internal_file():
    names = release.deliverables([1, 5], "X_package.pdf")
    assert names[0] == "X_package.pdf" and "chapter_scientific_publishing.pdf" in names and len(names) == 4 + 6
    assert not any("editor" in n or "sources_confirmed" in n or "LOG" in n or "status" in n for n in names)


def test_banned_phrases_are_found():
    assert release.banned_in("Front page. DRAFT, NOT FOR DELIVERY.") and release.banned_in("the page could not be downloaded")
    assert release.banned_in("A quantum computing draft bill was published.") == []


def test_release_refuses_and_builds_nothing(tmp_path, capsys):
    b = brief_folder(str(tmp_path / "brief"), layout="FAIL"); topic_folder(str(tmp_path / "topics" / "t1"), gate)
    out = str(tmp_path / "client")
    assert release.main(["--brief-dir", b, "--topics-dir", str(tmp_path / "topics"), "--topics", "1", "--out-dir", out]) == 1
    assert "NOT RELEASED" in capsys.readouterr().out and not os.path.exists(out)


def test_release_refuses_a_folder_that_is_not_empty(tmp_path):
    b = brief_folder(str(tmp_path / "brief")); topic_folder(str(tmp_path / "topics" / "t1"), gate)
    out = tmp_path / "client"; out.mkdir(); (out / "LOG.md").write_text("internal")
    with pytest.raises(SystemExit, match="not empty"):
        release.main(["--brief-dir", b, "--topics-dir", str(tmp_path / "topics"), "--topics", "1", "--out-dir", str(out)])


def test_mail_sends_only_manifest_files_with_matching_hashes(tmp_path):
    import hashlib
    folder = tmp_path / "client"; folder.mkdir(); (folder / "a.pdf").write_bytes(b"one")
    m = tmp_path / "m.json"
    json.dump({"client_folder": str(folder), "files": [{"name": "a.pdf", "sha256": hashlib.sha256(b"one").hexdigest()}]}, open(m, "w"))
    assert [n for n, _ in send_files.attachments(str(m))[1]] == ["a.pdf"]
    with pytest.raises(SystemExit, match="not in the manifest"):
        send_files.attachments(str(m), only=["chapter_sentences_for_the_editor.html"])
    (folder / "a.pdf").write_bytes(b"changed")
    with pytest.raises(SystemExit, match="has changed since the release"):
        send_files.attachments(str(m))
