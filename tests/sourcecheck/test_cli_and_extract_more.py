"""The CLI against the fake host, and extraction edge cases not covered by the fixture tests."""
import json

from app.sourcecheck import cli, extract as ex
from tests.sourcecheck.conftest import ARTICLE_URL, make_host


def _fake_host_everywhere(monkeypatch):
    fake = make_host()
    monkeypatch.setattr(cli, "_host", lambda name: fake)
    return fake


def test_cli_check_page_prints_json(monkeypatch, capsys):
    _fake_host_everywhere(monkeypatch)
    cli.main(["--host", "fake", "check-page", ARTICLE_URL])
    out = json.loads(capsys.readouterr().out)
    assert out["identity"] == "known" and out["liveness"] == "live"
    assert out["capture"]["body_text"].endswith("chars]")        # long text is cut in the printout


def test_cli_check_document_export_replay_and_citation(monkeypatch, capsys, tmp_path):
    _fake_host_everywhere(monkeypatch)
    doc = tmp_path / "doc.json"
    doc.write_text(json.dumps({"document_ref": "t", "citations": [
        {"ref": "a", "url": ARTICLE_URL, "claim_text": "Oviva raised 60 million euros.", "quote": "it had raised 60 million euros to extend"},
        {"ref": "b", "url": ARTICLE_URL, "claim_text": "Oviva raised 90 million euros."}]}))
    cli.main(["--host", "fake", "check-document", str(doc), "--policy", "interactive_advisory"])
    out = json.loads(capsys.readouterr().out)
    assert out["verdict"] == "pass" and {c["verdict"] for c in out["citations"]} == {"verified", "unsupported"}
    run_id = out["run_id"]

    cli.main(["--host", "fake", "export", "--run", str(run_id)])
    bundle = json.loads(capsys.readouterr().out)
    assert bundle["run"]["id"] == run_id and len(bundle["checks"]) == 2
    assert bundle["captures"] and bundle["captures"][0]["run_id"] == run_id       # the page was fetched in this run
    assert {c["capture_id"] for c in bundle["checks"]} <= {c["id"] for c in bundle["captures"]}   # checks point at this run's captures

    cli.main(["--host", "fake", "replay", "--run", str(run_id)])
    rep = json.loads(capsys.readouterr().out)
    assert rep["unchanged"] == 2 and rep["changed"] == []

    cli.main(["--host", "fake", "check-citation", ARTICLE_URL, "--claim", "Oviva raised 60 million euros.",
              "--quote", "it had raised 60 million euros to extend"])
    out = json.loads(capsys.readouterr().out)
    assert out["verdict"] == "verified" and out["page"]["liveness"] == "live"


def test_cli_docs_writes_the_reference(monkeypatch, capsys, tmp_path):
    out = tmp_path / "SOURCE_CHECKS.md"
    cli.main(["--host", "fake", "docs", "--out", str(out)])
    text = out.read_text()
    assert "### `passage`" in text and "`regex_patterns`" in text and "`mbfc_reputation`" in text


def test_classify_edge_cases():
    assert ex.classify("x" * 70_000) == "possibly_truncated"
    prose = "The company said it had raised money and would hire people in several cities. "
    assert ex.classify(prose * 30, cap=2000) == "possibly_truncated"           # the fetcher's byte cap was hit
    assert ex.classify(prose * 30, title="Company raised money in several cities") == "usable"   # title words are in the text as written
    assert ex.classify(prose * 30, title="Parliament votes on fisheries budget") == "title_mismatch"
    assert ex.classify(prose * 30, summary=(prose * 30).strip()) == "missing"   # a body equal to the summary is no body
    assert ex.classify("Please enable JavaScript to view this page. " * 3) == "placeholder"


def test_mark_regions_flags_furniture_and_login_walls():
    text = ("Headline here\n\nReal paragraph of the article that says things.\n\nAdvertisement\n\n"
            "Sponsored: buy this product now for 95 percent off.\n\n- [Other story](https://x/a)\n\n"
            "Agree & Join LinkedIn\nBy clicking Continue to join or sign in, you agree to LinkedIn's User Agreement\n")
    regions = ex.mark_regions(text, "Headline here")
    assert len(regions["title"]) == 1 and len(regions["links"]) == 1
    furniture = [text[s:e] for s, e in regions["furniture"]]
    assert any(f.startswith("Advertisement") for f in furniture)
    assert any(f.startswith("Sponsored") for f in furniture)
    assert any(f.startswith("Agree & Join") for f in furniture) and any(f.startswith("By clicking Continue") for f in furniture)


def test_body_markers_detect_each_wall():
    assert ex.body_markers("Checking your browser before accessing")["bot_wall"]
    assert ex.body_markers("Subscribe to continue reading this story")["paywall"]
    assert ex.body_markers("The page you are looking for cannot be found")["not_found"]
    m = ex.body_markers("A plain article about pricing with nothing special.")
    assert not any(m.values())
