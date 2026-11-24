"""Regressions found against the real Q4 pilot and waiting launcher."""
import copy
import queue
from concurrent.futures import ThreadPoolExecutor

import pytest

from app.services import llm_usage_logger as usage
from app.services import wiley_publication as pub
from app.services import wiley_run_budget as budget


def test_repeated_audit_checks_are_grouped_without_losing_raw_records():
    limits = ["search coverage is incomplete"] + [
        f"E{i % 100}: a report was kept as data (joined_live) — https://example.com/{i}"
        for i in range(2000)
    ] + ["protocol needs revision"]
    before = copy.deepcopy(limits)
    result = pub.displayed_limits(limits)
    assert limits == before
    assert len(result) == 3
    assert result[0] == "search coverage is incomplete"
    assert "2,000 checks across 100 events" in result[1]
    assert "audit-export limits" in result[1]
    assert result[2] == "protocol needs revision"


def test_small_limits_and_distinct_reasons_keep_their_meaning():
    small = ["E1: source not checked", "missing a control", "E2: source unavailable"]
    assert pub.displayed_limits(small) == small
    large = [f"E{i}: source not checked" for i in range(30)]
    large += [f"E{i}: source unavailable" for i in range(30, 60)]
    result = pub.displayed_limits(large)
    assert len(result) == 2
    assert "source not checked" in result[0]
    assert "source unavailable" in result[1]


def test_summary_keeps_assessment_prose_citations_and_full_audit_limits():
    e = {"topic": "Quantum", "scenario": "Roadmaps", "state": "qualified",
         "argument": {"what_changed": [{"text": "IBM changed its roadmap.",
                                        "kind": "fact", "evidence_ids": ["E42"]}]},
         "limits": [f"E{i}: source not checked" for i in range(100)],
         "reasons": ["search incomplete"], "open_findings": []}
    before = copy.deepcopy(e)
    lines = pub.argument_lines(e)
    assert e == before
    assert any("IBM changed its roadmap." in x and "E42" in x for x in lines)
    assert any("Why qualified: search incomplete" in x for x in lines)
    assert len(lines) == 3
    raw = pub.render_audit_export({"scenarios": [e]})
    import json
    assert json.loads(raw)["scenarios"][0]["limits"] == before["limits"]


def _row(cost):
    return ("test", "test", "test", None, 0, 0, 0, cost, 0, "success", None, None)


def test_process_budget_ignores_tenant_spend_and_counts_even_a_full_queue(monkeypatch):
    monkeypatch.setattr(usage, "_INSTALLED", True)
    monkeypatch.setattr(usage, "_PROCESS_SPEND_USD", 0.0)
    monkeypatch.setattr(usage, "_QUEUE", queue.Queue(maxsize=1))
    monkeypatch.setattr(usage, "_DROPPED", 0)
    monkeypatch.setattr(usage, "spend_since", lambda since: 200.0)
    read = usage.process_spend_reader()
    watch = budget.BudgetWatch(12, read, kill=False)
    usage._enqueue(_row(5.0))
    assert not watch.check() and watch.last_spend == 5.0
    usage._enqueue(_row(8.0))
    assert usage._DROPPED == 1
    assert watch.check() and watch.last_spend == 13.0


def test_process_spend_reader_starts_at_its_own_baseline_and_is_thread_safe(monkeypatch):
    monkeypatch.setattr(usage, "_INSTALLED", True)
    monkeypatch.setattr(usage, "_PROCESS_SPEND_USD", 100.0)
    monkeypatch.setattr(usage, "_QUEUE", queue.Queue())
    read = usage.process_spend_reader()
    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(lambda _: usage._enqueue(_row(0.125)), range(80)))
    assert read(None) == 10.0


def test_paid_runs_refuse_an_uninstalled_usage_callback(monkeypatch):
    monkeypatch.setattr(usage, "_INSTALLED", False)
    with pytest.raises(RuntimeError, match="must be installed"):
        usage.process_spend_reader()


@pytest.mark.parametrize("value", [0, -1, float("nan"), float("inf"), float("-inf")])
def test_invalid_caps_cannot_silently_disable_the_watch(value):
    assert budget.confirmed_cap(value) is None


def test_register_pagination_accounts_for_wrapped_paragraph_height():
    from pptx import Presentation
    from app.services.forecast_pptx_export import _add_assessment_register_slides
    prs = Presentation()
    lines = [("Long finding with source qualification. " * 25) + str(i) for i in range(8)]
    _add_assessment_register_slides(prs, lines)
    printed = [p.text for slide in prs.slides for shape in slide.shapes
               if shape.has_text_frame for p in shape.text_frame.paragraphs if p.text in lines]
    assert printed == lines
    assert len(prs.slides) >= 4


def test_release_check_refuses_stale_missing_and_blocked_assessments():
    from scripts.wiley_validate_release import snapshot_problems
    snap = {"scenarios": [{"topic": "Quantum", "scenario": "Roadmaps", "state": "stale"}]}
    assert any("stale" in x for x in snapshot_problems(snap, expected_scenarios=1, expected_topics=1))
    for state in ("missing", "blocked", None):
        snap["scenarios"][0]["state"] = state
        assert snapshot_problems(snap, expected_scenarios=1, expected_topics=1)
    for state in ("ready", "qualified"):
        snap["scenarios"][0]["state"] = state
        assert not snapshot_problems(snap, expected_scenarios=1, expected_topics=1)


def test_release_check_requires_every_format_and_detects_tampering(tmp_path):
    import hashlib
    from scripts.wiley_validate_release import report_problems
    rows = [{"topic": f"T{i % 6}", "scenario": f"S{i}", "state": "qualified"} for i in range(29)]
    report = {"publication_hash": "publication", "scenarios": rows, "releases": {}}
    for flag in ("full", "updates"):
        files = {}
        for fmt in ("pptx", "html", "docx", "md", "audit"):
            name = f"{flag}.{fmt}"
            data = name.encode()
            (tmp_path / name).write_bytes(data)
            files[fmt] = {"path": name, "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}
        report["releases"][flag] = {"manifest_hash": "manifest", "problems": [], "files": files}
    assert not report_problems(report, tmp_path)
    (tmp_path / "full.pptx").write_bytes(b"tampered")
    assert any("content hash" in x for x in report_problems(report, tmp_path))
    (tmp_path / "updates.audit").unlink()
    assert any("updates/audit" in x for x in report_problems(report, tmp_path))
    report["releases"]["full"]["problems"] = ["counts differ"]
    assert any("counts differ" in x for x in report_problems(report, tmp_path))
