"""Review fixes, group D (19 Oct 2026): the bundle supervisor, the delivery
service and the deliverable routes.

Fakes stand in for the database and the models; the code under test runs
for real. Nothing is written outside memory.
"""
import asyncio
import json

import pytest

import app.services.forecast_narrative as fn
import app.services.wiley_bundle_supervisor as wbs
import app.services.wiley_delivery_service as wds
import app.services.wiley_evidence_gates as gates
import app.services.wiley_publication as pub


@pytest.fixture(autouse=True)
def _no_db(monkeypatch):
    """Any database access fails the test."""
    def _boom(*a, **k):
        raise AssertionError("the database was touched")
    monkeypatch.setattr(gates, "_source_topic", lambda name: None)
    import app.database
    monkeypatch.setattr(app.database, "get_database_instance", _boom)


def _verdict(name, idx):
    return {"scenario_idx": idx, "scenario_title": f"raw {name}", "verdict_label": "Inconclusive",
            "top_articles": {"deck_info": {"deck_scenario_name": name}}}


def _assessment(summary=None, locked=None, topic="Quantum"):
    return {"id": "a1", "topic": topic, "summary": summary or {}, "summary_locked_keys": locked or [],
            "scenario_verdicts": [_verdict("S1", 0), _verdict("S2", 1)]}


def _record(version, written_at, state="ready"):
    return {"assessment_version": version, "terminal_state": state, "evidence_hash": "h",
            "written_at": written_at, "argument": None, "counts": {}}


# ── Regenerate: a failed writer call writes nothing ──────────────────

def _regen_setup(monkeypatch, reply):
    """The editor's Regenerate on one saved topic, with the writer returning ``reply``."""
    saved = {"summary": [], "synthesis": [], "bundle": []}
    synthesis = {"key_signals": ["k"], "strategic_imperative": "I", "assessment_version": "old"}
    a = _assessment(summary={"topic_briefing": {"lede": "Saved lede."},
                             "strategic_recommendations": [{"headline": "Saved rec"}],
                             "next_steps": [{"action": "Saved step"}],
                             "assessment_versions": {}})
    for v in a["scenario_verdicts"]:
        v["synthesis"] = dict(synthesis)
    items = [(a, None, None)]
    payload = {"strategic_overview": "Saved overview.", "cross_cutting_themes": [{"title": "T"}],
               "executive_decision_framework": {"rows": []}, "exec_summary": {"letter": "Saved letter."},
               "expert_commentary": "Saved commentary."}

    class F:
        def get_forecast_bundle_synthesis(self, c, p):
            return {"payload": dict(payload), "locked_keys": [], "topics": ["Quantum"]}

    class D:
        facade = F()

    async def _items(c, p):
        return items

    async def _ctx(db, c, p, its):
        return {"assessments": {}, "stale": {}, "freshness_checked": True,
                "topic_versions": {"Quantum": "v-new"}, "bundle_version": "b-new"}

    async def _agent(name, p, **kw):
        return reply

    async def _none(*a, **k):
        return {}
    import app.database
    monkeypatch.setattr(app.database, "get_database_instance", lambda: D())
    monkeypatch.setattr(wbs, "_load_items_for_period", _items)
    monkeypatch.setattr(wbs, "_assessment_context", _ctx)
    monkeypatch.setattr(wbs, "_call_agent", _agent)
    monkeypatch.setattr(wbs, "_events_by_topic", lambda db, c, p: {"Quantum": []})
    monkeypatch.setattr(wbs, "_coverage_payload", lambda db, c, p: {})
    monkeypatch.setattr(wbs, "ensure_tension_displays", _none)
    monkeypatch.setattr(wds, "_ensure_eos_for_bundle", _none)
    monkeypatch.setattr(fn, "_persist_summary_key", lambda db, aid, k, v: saved["summary"].append((k, v)))
    monkeypatch.setattr(fn, "_persist_scenario_synthesis", lambda db, aid, idx, v: saved["synthesis"].append(v))
    monkeypatch.setattr(wbs, "_save_synthesis", lambda db, c, p, pl, t: saved["bundle"].append(pl))
    return saved, a


@pytest.mark.parametrize("stage", ["briefing", "recommendations", "next_steps", "cross_topic",
                                   "exec_summary", "expert_commentary"])
def test_regenerate_with_a_failed_writer_call_keeps_the_saved_text(monkeypatch, stage):
    """_call_agent returns {} on a failed call. Until 19 Oct 2026 Regenerate
    saved it: the briefing became {}, and for recommendations every
    scenario's key signals and imperative were emptied."""
    saved, a = _regen_setup(monkeypatch, {})
    with pytest.raises(RuntimeError, match="returned nothing"):
        asyncio.run(wbs._regenerate_stage_body(cadence="quarterly", period_label="Q4 2026", stage=stage))
    assert saved == {"summary": [], "synthesis": [], "bundle": []}
    assert a["summary"]["topic_briefing"] == {"lede": "Saved lede."}
    assert all(v["synthesis"]["strategic_imperative"] == "I" for v in a["scenario_verdicts"])


def test_regenerate_cross_topic_stamps_only_a_complete_reply(monkeypatch):
    """A reply missing a key keeps the older text for it, so the stage keeps
    its old stamp and the freeze names it."""
    saved, _a = _regen_setup(monkeypatch, {"strategic_overview": "New overview."})
    asyncio.run(wbs._regenerate_stage_body(cadence="quarterly", period_label="Q4 2026", stage="cross_topic"))
    merged = saved["bundle"][-1]
    assert merged["strategic_overview"] == "New overview."
    assert merged["executive_decision_framework"] == {"rows": []}          # older text kept
    assert "cross_topic" not in (merged.get("assessment_versions") or {})
    full = {"strategic_overview": "N", "cross_cutting_themes": [{"title": "N"}],
            "executive_decision_framework": {"rows": [1]}}
    saved, _a = _regen_setup(monkeypatch, full)
    asyncio.run(wbs._regenerate_stage_body(cadence="quarterly", period_label="Q4 2026", stage="cross_topic"))
    assert saved["bundle"][-1]["assessment_versions"]["cross_topic"] == "b-new"


def test_regenerate_puts_a_locked_sentence_back_and_names_it(monkeypatch):
    saved, a = _regen_setup(monkeypatch, {"lede": "New lede.", "tensions": [{"display": "Model text."}]})
    a["summary"]["topic_briefing"] = {"lede": "Saved lede.", "tensions": [{"display": "Analyst text."}]}
    a["summary_locked_keys"] = ["topic_briefing.tensions[0].display"]
    asyncio.run(wbs._regenerate_stage_body(cadence="quarterly", period_label="Q4 2026", stage="briefing"))
    written = dict(saved["summary"])
    assert written["topic_briefing"] == {"lede": "New lede.", "tensions": [{"display": "Analyst text."}]}
    assert written["assessment_versions"] == {"topic_briefing": "v-new",
                                              wbs.CARRIED_KEY: {"topic_briefing": ["topic_briefing.tensions[0].display"]},
                                              wbs.CARRIED_VERSIONS_KEY: {"topic_briefing.tensions[0].display": "none"}}


def test_regenerate_on_a_report_with_no_assessment_context_clears_the_stamp(monkeypatch):
    saved, a = _regen_setup(monkeypatch, {"lede": "Report lede."})
    a["summary"]["assessment_versions"] = {"topic_briefing": "quarterly-version", "next_steps": "q"}
    asyncio.run(wbs._regenerate_stage_body(cadence="topic_report", period_label="x", stage="briefing"))
    assert dict(saved["summary"])["assessment_versions"] == {"next_steps": "q"}


def test_a_report_regenerate_keeps_the_stamp_on_a_whole_locked_section(monkeypatch):
    """A key locked as a whole is put back unchanged, so a report with no
    assessment context must not drop the quarterly stamp on it."""
    saved, a = _regen_setup(monkeypatch, {"lede": "Report lede."})
    a["summary"]["assessment_versions"] = {"topic_briefing": "quarterly-version"}
    a["summary_locked_keys"] = ["topic_briefing"]
    asyncio.run(wbs._regenerate_stage_body(cadence="topic_report", period_label="x", stage="briefing"))
    written = dict(saved["summary"])
    assert written["topic_briefing"] == {"lede": "Saved lede."}
    assert "assessment_versions" not in written
    assert a["summary"]["assessment_versions"] == {"topic_briefing": "quarterly-version"}


def test_only_q_period_bundles_are_releasable():
    assert wbs.review_only_note("quarterly") == wbs.review_only_note("monthly") == ""
    assert "review-only" in wbs.review_only_note("all")


# ── Assessments: freshness and the two topic names ───────────────────

def test_an_assessment_whose_run_is_not_on_file_is_stale_not_fresh():
    class _Reader:
        def run(self, run_id):
            return None

        def events(self, topic):
            return []

        def capture_text(self, cap):
            return None
    a = {"Quantum": {"S1": _record("run-gone", "2026-10-19T10:00:00")}}
    out, checked = asyncio.run(wbs._stale_map("quarterly", "Q4 2026", [(_assessment(), None, None)], a,
                                              reader=_Reader()))
    assert checked and set(out) == {("Quantum", "S1")}
    assert "run-gone" in out[("Quantum", "S1")] and "not found" in out[("Quantum", "S1")]
    view = pub.scenario_view(a["Quantum"]["S1"], stale_reason=out[("Quantum", "S1")])
    assert view["state"] == "stale"


def test_the_supervisor_and_the_controller_rebuild_the_same_hash():
    """One selection rule: rows linked to the scenario, rows from the run's
    research runs, and the survivors of merged rows."""
    from app.services import wiley_assessment_controller as c

    def row(eid, scenario="S1", **kw):
        return {"id": eid, "actor": f"A{eid}", "action": "announced", "subject": f"s{eid}",
                "event_date": "2026-10-01", "source_urls": [f"https://example.org/{eid}"],
                "scenario_relevance": [{"scenario": scenario, "direction": "confirms",
                                        "decided_by": "link judge"}] if scenario else [], **kw}
    rows = [row(1), row(2, merged_into=5), row(3, None, retrieval={"run_id": "rr1"}), row(4, "S2"),
            row(5, None)]
    inputs = {"controller_version": c.CONTROLLER_VERSION, "topic": "Quantum", "scenario_key": "S1",
              "scenario_name": "S1", "protocol": {"claim": "S1"}, "window": {}, "research_run_ids": ["rr1"],
              "ledger": [], "main_ledger_n": 0, "captures": {}, "coverage": {}, "limits": [], "integrity": [],
              "events": []}
    run = {"config": {"recorded_inputs": inputs}, "evidence_hash": "x"}

    theirs = c.pack_hash_now(inputs, rows, lambda cap: None, "S1")
    ours = wbs.current_evidence_hash({"scenario_name": "S1"}, run, rows, lambda cap: None)
    assert ours == theirs
    # Rows 1, 2, 3 and 5 (the survivor of 2) are read; row 4 is another scenario's.
    picked = [e["id"] for e in c.select_events(rows, "S1", ["rr1"])]
    assert picked == [1, 2, 3, 5]


def test_the_newer_record_wins_whatever_the_key_order():
    """A source-named block and a display-named block hold the same scenario."""
    from app.services.wiley_evidence_gates import _source_topic  # noqa: F401 (patched above)
    items = [(_assessment(topic="AI in the SOC"), None, None)]
    import app.services.wiley_evidence_gates as g
    old = _record("run-old", "2026-10-10T00:00:00+00:00")
    new = _record("run-new", "2026-10-19T00:00:00+00:00")
    for blocks in ({"Market Monitoring SOC Automation": {"S1": old}, "AI in the SOC": {"S1": new}},
                   {"AI in the SOC": {"S1": new}, "Market Monitoring SOC Automation": {"S1": old}}):
        orig = g._source_topic
        try:
            g._source_topic = lambda name: "Market Monitoring SOC Automation"
            out = wbs._display_keyed(blocks, items)
        finally:
            g._source_topic = orig
        assert out["AI in the SOC"]["S1"]["assessment_version"] == "run-new", list(blocks)


# ── The publication freeze ───────────────────────────────────────────

def _freeze_setup(monkeypatch, items, payload):
    written = {}

    class F:
        def update_bundle_payload_section(self, c, p, key, value, edited_by=None):
            written[key] = value

    class D:
        facade = F()
    monkeypatch.setattr(gates, "_load_inputs", lambda c, p, **kw: {
        "synth": {"payload": payload, "locked_keys": []}, "payload": payload, "items": items,
        "events_by_topic": {"Quantum": []}})
    monkeypatch.setattr(wbs, "_publication_data_note", lambda: None)
    monkeypatch.setattr(wbs, "_writer_versions", lambda: {})
    return D(), written


def test_the_freeze_records_the_bundle_state_inside_the_hash(monkeypatch):
    items = [(_assessment(), None, None)]
    db, written = _freeze_setup(monkeypatch, items, {})
    actx = {"assessments": {}, "stale": {}, "freshness_checked": True}
    snap = wbs.freeze_publication(db, "quarterly", "Q4 2026", actx=actx)
    assert snap["bundle_state"]["state"] == "blocked"
    assert snap["bundle_state"]["not_assessed"] == ["Quantum / S1: missing", "Quantum / S2: missing"]
    assert pub.snapshot_problems(snap) == [] and written[pub.PUBLICATION_KEY] == snap


def test_the_export_freeze_refuses_a_brief_edited_after_the_claim_checks(monkeypatch):
    items = [(_assessment(), None, None)]
    payload = {"strategic_overview": "Checked text."}
    db, written = _freeze_setup(monkeypatch, items, payload)
    actx = {"assessments": {}, "stale": {}, "freshness_checked": True}
    # The one brief key (wiley_publication.brief_key), as the claim checks record it.
    checked_key = pub.brief_key({"payload": payload, "locked_keys": []}, items, None)
    wbs.freeze_publication(db, "quarterly", "Q4 2026", actx=actx, brief_key=checked_key)
    payload["strategic_overview"] = "Edited after the checks."
    written.clear()
    with pytest.raises(pub.PublicationError) as e:
        wbs.freeze_publication(db, "quarterly", "Q4 2026", actx=actx, brief_key=checked_key)
    assert "changed after the claim checks" in e.value.problems[0] and not written


def test_the_render_path_passes_the_checked_brief_key_to_the_freeze(monkeypatch):
    seen = {}
    payload = {"x": 1}
    monkeypatch.setattr(gates, "_load_inputs", lambda c, p, **kw: {
        "synth": {"payload": payload, "locked_keys": []}, "payload": payload, "items": []})

    async def _ctx(db, c, p, items):
        return {"assessments": {}, "stale": {}, "freshness_checked": True}

    def _freeze(db, c, p, **kw):
        seen.update(kw)
        return {"hash": "h"}
    import app.database
    monkeypatch.setattr(app.database, "get_database_instance", lambda: None)
    monkeypatch.setattr(wbs, "_assessment_context", _ctx)
    monkeypatch.setattr(wbs, "freeze_publication", _freeze)
    monkeypatch.setattr(wds, "_saved_runs", lambda c, items: {})
    monkeypatch.setattr(wds, "_saved_eos", lambda db, items, prior=None: {})
    snap, refrozen = asyncio.run(wds._publication_for_render("quarterly", "Q4 2026",
                                                             {"hash": "e", "brief_key": "K"}))
    assert refrozen and seen["brief_key"] == "K"


# ── One snapshot serves both decks, so it always carries the priors ──

def test_saved_runs_and_builds_carry_the_prior_assessments(monkeypatch):
    calls = []
    prior = {"topic": "Quantum", "id": "p0"}

    def _resolve(cadence, *, updates_only):
        calls.append(updates_only)
        return [(_assessment(), {"id": "run1"}, prior if updates_only else None)]
    monkeypatch.setattr(wds, "_resolve_items", _resolve)
    monkeypatch.setattr(wds, "_apply_overlay_display_names", lambda items: items)
    assert wds._saved_runs("quarterly", [(_assessment(), None, None)]) == {"Quantum": ({"id": "run1"}, prior)}

    seen = {}

    async def _pipeline(items, *, cadence, period_label, eos_per_topic, runs_by_topic=None):
        seen["items"], seen["runs"] = items, runs_by_topic
        yield {"stage": "complete", "status": "approved", "payload": {}}

    async def _eos(items):
        return {}
    monkeypatch.setattr(wbs, "run_pipeline", _pipeline)
    monkeypatch.setattr(wds, "_ensure_eos_for_bundle", _eos)
    monkeypatch.setattr(wds, "clear_release_approval", lambda *a, **k: None)
    import app.database
    monkeypatch.setattr(app.database, "get_database_instance", lambda: None)
    asyncio.run(wds._run_synthesis_pipeline("quarterly", updates_only=False, when=None, progress_callback=None))
    # A full build: the writers get the prior too (review 3, 19 Oct 2026),
    # because the one snapshot also serves the updates deck the schedule sends.
    assert seen["items"][0][2] == prior
    assert seen["runs"] == {"Quantum": ({"id": "run1"}, prior)}
    assert set(calls) == {True}


# ── Downloads name their publication; approvals must send it back ────

def test_every_download_names_the_publication_it_was_rendered_from(monkeypatch):
    snap = {"hash": "pub-abc"}
    monkeypatch.setattr(pub, "render_format", lambda s, fmt, updates_only=False: b"BYTES-" + fmt.encode())
    blob = wds._render_download("quarterly", "Q4 2026", snap, "html", False)
    assert blob == b"BYTES-html" and blob.publication_hash == "pub-abc"

    import app.routes.forecast_assessment_routes as far

    seen = {}

    async def _gen(cadence, updates_only=False, **kw):
        seen.update(kw)
        return blob, "Q4 2026", ["Quantum"], "awaiting_approval", []
    for name, route in (("generate_bundle", far.export_bundle_pptx), ("generate_bundle_markdown",
                        far.export_bundle_markdown), ("generate_bundle_html", far.export_bundle_html),
                        ("generate_bundle_docx", far.export_bundle_docx)):
        monkeypatch.setattr(wds, name, _gen)
        resp = asyncio.run(route(cadence="quarterly", updates_only=False))
        assert resp.status_code == 200 and resp.headers["X-Publication-Hash"] == "pub-abc", name
    # The PPTX download renders the saved brief; only the build job writes.
    assert seen.get("from_saved") is True


def test_the_bundle_job_result_names_the_publication(monkeypatch):
    import app.routes.forecast_assessment_routes as far
    import app.services.background_task_manager as btm
    blob = wds._blob(b"DECK", {"hash": "pub-xyz"})
    jobs = {}

    class _TM:
        def create_task(self, **kw):
            return "t1"

        async def run_task(self, task_id, job):
            jobs["result"] = await job()

    async def _gen(cadence, updates_only=False, progress_callback=None):
        return blob, "Q4 2026", ["Quantum"], "awaiting_approval", []
    monkeypatch.setattr(btm, "get_task_manager", lambda: _TM())
    monkeypatch.setattr(wds, "generate_bundle", _gen)

    async def _run():
        await far.start_bundle_generation(cadence="quarterly", updates_only=False)
        await asyncio.sleep(0)
        await asyncio.sleep(0)
    asyncio.run(_run())
    assert jobs["result"]["publication_hash"] == "pub-xyz"


# ── The single-topic deck refusal fails closed ───────────────────────

def test_single_topic_deck_is_refused_when_the_delivery_configs_cannot_be_read(monkeypatch):
    """A failed read of the delivery configs is unknown, and refuses. An
    empty table means the topic is in no bundle (review 3, 19 Oct 2026: on
    bugfixing an overlay topic with no delivery rows was refused every
    single-topic export, pointing at a bundle that does not exist)."""
    import app.routes.forecast_assessment_routes as far
    import app.services.forecast_assessment_service as fas

    class F:
        configs = []
        fail = True

        def _fetchall_with_rollback(self, stmt, params=None, operation_name="query", mappings=False):
            assert "FROM forecast_topic_delivery" in str(stmt) and mappings
            if self.fail:
                raise RuntimeError("connection reset")
            return list(self.configs)

    class D:
        facade = F()
    import app.database
    monkeypatch.setattr(app.database, "get_database_instance", lambda: D())
    monkeypatch.setattr(fas, "_load_deck_overlay", lambda t: {"deck_scenarios": {"s1": {}}})
    assert far._wiley_topic_deck_refusal("Quantum").status_code == 409
    F.fail = False
    assert far._wiley_topic_deck_refusal("Quantum") is None
    F.configs = [{"topic": "Other", "cadence": "quarterly"}]
    assert far._wiley_topic_deck_refusal("Quantum") is None
    F.configs = [{"topic": "Quantum", "cadence": "quarterly"}]
    assert far._wiley_topic_deck_refusal("Quantum").status_code == 409
    monkeypatch.setattr(fas, "_load_deck_overlay", lambda t: None)
    F.configs, F.fail = [], True
    # No overlay: no read at all, and no refusal.
    assert far._wiley_topic_deck_refusal("Quantum") is None


# ── The deck names its lists for what they are ───────────────────────

def test_the_scenario_slide_names_linked_events_beside_the_pack_counts():
    from pptx import Presentation
    from pptx.util import Inches
    from app.services.forecast_pptx_export import _add_scenario_slide
    ev = {"actor": "IBM", "action": "announced", "subject": "a chip", "event_date": "2026-10-01"}
    entry = {"state": "ready", "counts": {"supporting": 6, "challenging": 0, "held": 0},
             "counts_basis": "evidence_pack", "coverage_status": "executed_with_limits", "line": "L",
             "argument": None, "reasons": [], "limits": []}
    prs = Presentation()
    prs.slide_width, prs.slide_height = Inches(10), Inches(5.625)
    _add_scenario_slide(prs, {"scenario_title": "S1", "top_articles": {"deck_info": {"deck_scenario_name": "S1"}}},
                        None, confirming_events=[ev, ev, ev], countering_events=[], topic="Quantum",
                        assessment_entry=entry)
    slide = prs.slides[0]
    text = " ".join(sh.text_frame.text for sh in slide.shapes if getattr(sh, "has_text_frame", False))
    assert "SUPPORTING LINKED EVENTS SINCE FORECAST (3)" in text
    assert "Evidence pack: 6 supporting" in text
    assert "Linked supporting events (3):" in slide.notes_slide.notes_text_frame.text


# ── Second round (19 Oct 2026): checker findings ─────────────────────

def _stamped_topic(monkeypatch):
    """A topic whose recommendations and next steps were written against run-7."""
    writes = []
    monkeypatch.setattr(fn, "_persist_summary_key", lambda db, aid, k, v: writes.append((k, v)))
    monkeypatch.setattr(fn, "_persist_scenario_synthesis", lambda db, aid, idx, v: writes.append(("syn", v)))
    a = _assessment(summary={"strategic_recommendations": [{"headline": "old rec for run-7"}],
                             "next_steps": [{"action": "old step for run-7"}],
                             "assessment_versions": {"strategic_recommendations": "run-7", "next_steps": "run-7"}})
    for v in a["scenario_verdicts"]:
        v["synthesis"] = {"key_signals": ["k"], "strategic_imperative": "old", "assessment_version": "run-7"}
    return [(a, None, None)], a, writes


def test_a_reply_that_saves_no_text_does_not_stamp_the_old_text(monkeypatch):
    """run_pipeline's stage loops call _save_topic_stage. A recs reply holding
    only scenario imperatives, and next steps of [], used to leave the run-7
    text in place stamped run-8, so the version check passed it."""
    items, a, _w = _stamped_topic(monkeypatch)
    actx = {"topic_versions": {"Quantum": "run-8"}}
    reply = {"scenario_imperatives": [{"scenario": "S1", "key_signals": ["n"], "imperative": "new"}]}
    assert wbs._save_topic_stage(None, items, "Quantum", "recommendations", reply, actx) is False
    assert wbs._save_topic_stage(None, items, "Quantum", "next_steps", {"next_steps": []}, actx) is False
    assert a["summary"]["assessment_versions"] == {"strategic_recommendations": "run-7", "next_steps": "run-7"}
    assert a["summary"]["strategic_recommendations"] == [{"headline": "old rec for run-7"}]
    problems = pub.prose_version_problems(items, {}, [], {"Quantum": "run-8"})
    assert any("strategic_recommendations" in p for p in problems)
    assert any("next_steps" in p for p in problems)
    # A reply that saves its text is stamped.
    assert wbs._save_topic_stage(None, items, "Quantum", "next_steps", {"next_steps": [{"action": "N"}]}, actx)
    assert a["summary"]["assessment_versions"]["next_steps"] == "run-8"


def test_a_failed_save_is_not_stamped(monkeypatch):
    items, a, _w = _stamped_topic(monkeypatch)

    def _fail(db, aid, k, v):
        if k == "next_steps":
            raise RuntimeError("db down")
    monkeypatch.setattr(fn, "_persist_summary_key", _fail)
    actx = {"topic_versions": {"Quantum": "run-8"}}
    assert wbs._save_topic_stage(None, items, "Quantum", "next_steps", {"next_steps": [{"action": "N"}]},
                                 actx) is False
    assert a["summary"]["next_steps"] == [{"action": "old step for run-7"}]
    assert a["summary"]["assessment_versions"]["next_steps"] == "run-7"


def test_regenerate_recommendations_with_no_list_keeps_the_old_stamp(monkeypatch):
    saved, a = _regen_setup(monkeypatch, {"scenario_imperatives": [
        {"scenario": "S1", "key_signals": ["n"], "imperative": "New"}]})
    a["summary"]["assessment_versions"] = {"strategic_recommendations": "v-old"}
    with pytest.raises(RuntimeError, match="returned no strategic_recommendations") as e:
        asyncio.run(wbs._regenerate_stage_body(cadence="quarterly", period_label="Q4 2026",
                                               stage="recommendations"))
    # The message says the imperatives were saved, since they were.
    assert "scenario imperatives were saved" in str(e.value)
    assert a["scenario_verdicts"][0]["synthesis"]["strategic_imperative"] == "New"
    assert a["summary"]["strategic_recommendations"] == [{"headline": "Saved rec"}]
    assert a["summary"]["assessment_versions"] == {"strategic_recommendations": "v-old"}
    assert "assessment_versions" not in dict(saved["summary"])


def test_writer_inputs_carry_no_bare_baseline_percentage():
    from app.services.wiley_evidence_state import MEASURED
    a = _assessment()
    a["scenario_verdicts"][0]["top_articles"]["deck_info"].update(
        {"consensus_pct": 40, "basis_kind": MEASURED, "basis_numerator": 8, "basis_denominator": 20})
    topic = wbs._topic_data_payload(a, named_events=[], coverage={})
    exec_p = wbs._exec_summary_payload([(a, None, None)], "Q4 2026", {}, {},
                                       calibration=[{"topic": "Quantum", "scenario": "S1", "basis_pct": 40,
                                                     "n_confirm": 0, "n_counter": 0}])
    for p in (topic, exec_p):
        text = json.dumps(p, default=str)
        assert "original_consensus_pct" not in text and "authored_pct" not in text
        assert '"basis_pct"' not in text
    assert "40% of sources" in topic["scenarios"][0]["basis_text"]


# ── The snapshot covers the topic list and the overlays ──────────────

def test_an_overlay_change_marks_the_snapshot_stale(monkeypatch):
    import app.services.forecast_assessment_service as fas
    items = [(_assessment(), None, None)]
    db, written = _freeze_setup(monkeypatch, items, {})
    overlay = {"deck_scenarios": {"s1": {"name": "S1"}}}
    monkeypatch.setattr(fas, "_load_deck_overlay", lambda t: overlay)
    actx = {"assessments": {}, "stale": {}, "freshness_checked": True}
    snap = wbs.freeze_publication(db, "quarterly", "Q4 2026", actx=actx)
    inp = gates._load_inputs("quarterly", "Q4 2026")
    inp["payload"] = {pub.PUBLICATION_KEY: snap}
    fp = {"hash": snap["evidence_hash"]}
    assert wds._build_snapshot_or_raise("quarterly", "Q4 2026", inp, fp) == snap
    overlay["deck_scenarios"]["s1"]["name"] = "S1 renamed"
    with pytest.raises(wbs.BundleRequiresReviewError, match="not the brief this build saved"):
        wds._build_snapshot_or_raise("quarterly", "Q4 2026", inp, fp)


# ── The controller runs only for the Q-period bundles ────────────────

def test_an_all_bundle_never_starts_the_controller(monkeypatch):
    calls = []

    class _C:
        def assess_scenario(self, *a, **k):
            calls.append(a)

    async def _ctx(db, c, p, its):
        return {"assessments": {}, "stale": {}, "freshness_checked": True, "topic_versions": {}}
    monkeypatch.setattr(wbs, "_assessment_context", _ctx)
    # The pre-controller link audit and extraction check read the database.
    monkeypatch.setattr(wbs, "_pre_controller_findings", lambda db, c, p, items: [])
    monkeypatch.setattr(wbs, "_controller", lambda: _C())
    items = [(_assessment(), None, None)]
    out = asyncio.run(wbs._prepare_assessments(None, "all", "All topics · 2026-10-19", items))
    assert out["controller"] == "not_q_period" and calls == []
    out = asyncio.run(wbs._prepare_assessments(None, "quarterly", "Q4 2026", items))
    assert out["controller"] == "ran" and len(calls) == 2


# ── Rendered bytes do not depend on the calendar ─────────────────────

def test_a_snapshot_render_pins_the_horizons_axis_to_the_freeze_year(monkeypatch):
    import app.services.forecast_bundle_pptx as fbp
    import app.services.wiley_three_horizons_viz as viz
    seen = []
    monkeypatch.setattr(fbp, "_build_bundle_pptx", lambda items, **kw: seen.append(
        (viz._axis_base_year(), viz._timeline()[0][0])) or b"")
    fbp.build_bundle_pptx([], publication={"frozen_at": "2025-12-31T23:59:00+00:00"}, period_label="Q4 2025",
                          cadence="quarterly")
    assert seen == [(2025, "2025")]
    # Outside a snapshot render the axis follows the calendar again.
    from datetime import date
    assert viz._axis_base_year() == date.today().year


# ── Headline figures: one count, from the frozen tallies when present ──

def test_headline_figures_come_from_the_register_and_match_the_markdown():
    from pptx import Presentation
    from pptx.util import Inches
    import app.services.forecast_bundle_pptx as fbp
    from app.services.forecast_bundle_markdown import build_bundle_markdown
    a = _assessment(summary={"articles_analysed": 120, "full_window": True, "articles_in_window": 300})
    a["surprises"] = [{"label": "Chip export rules", "size": 3}, {"label": "a, b, c", "size": 9}]
    a["scenario_verdicts"].append({**_verdict("Gone", 2), "verdict_label": "Done"})
    items = [(a, None, None)]
    publication = {"scenarios": [], "tallies": {"all": {"scenarios": 2, "assessed": 0, "not_assessed": 2}}}
    prs = Presentation()
    prs.slide_width, prs.slide_height = Inches(10), Inches(5.625)
    fbp._add_cross_topic_exec_summary(prs, items, "Q4 2026", "quarterly", updates_only=False,
                                      publication=publication)
    texts = [sh.text_frame.text for sh in prs.slides[0].shapes if getattr(sh, "has_text_frame", False)]
    i = texts.index("SCENARIOS")
    assert texts[i + 1] == "2"
    i = texts.index("ARTICLES ANALYSED")
    assert texts[i + 1] == "120" and "of 300 in the window" in texts[i + 2]
    # A snapshot that froze the headline figures is read as is.
    frozen = {**publication, "tallies": {**publication["tallies"],
                                         "headline": {"topics": 1, "scenarios": 9, "articles": 7,
                                                      "articles_in_window": 7, "emerging_themes": 4,
                                                      "by_topic": {"Quantum": {"articles": 7,
                                                                               "articles_in_window": None}}}}}
    from app.services.wiley_evidence_state import publication_headline
    assert publication_headline(frozen, items)["articles"] == 7
    assert publication_headline(frozen, items)["scenarios"] == 2          # the register's count wins
    md = build_bundle_markdown(items, period_label="Q4 2026", cadence="quarterly", publication=frozen)
    md = md.decode("utf-8") if isinstance(md, bytes) else md
    assert "7 articles analysed" in md
    # The emerging-theme fallback skips keyword salad and is order-independent.
    assert fbp.emerging_fallback(items) == ["Quantum: Chip export rules"]


def test_the_topics_slide_reads_the_register_counts():
    """The "Topics in this bundle" slide used to count verdicts not marked
    Done; it now prints the register's per-topic count, as the headline does."""
    from pptx import Presentation
    from pptx.util import Inches
    import app.services.forecast_bundle_pptx as fbp
    a = _assessment(summary={"articles_analysed": 40})
    a["surprises"] = [{"label": "x"}]
    items = [(a, None, None)]
    publication = {"scenarios": [], "tallies": {"all": {"scenarios": 5},
                                                "topics": {"Quantum": {"scenarios": 5, "assessed": 3,
                                                                       "not_assessed": 2}}}}
    prs = Presentation()
    prs.slide_width, prs.slide_height = Inches(10), Inches(5.625)
    fbp._add_bundle_toc(prs, items, updates_only=False, publication=publication)
    texts = [sh.text_frame.text for sh in prs.slides[0].shapes if getattr(sh, "has_text_frame", False)]
    assert "5 scenarios  ·  1 emerging themes  ·  40 articles" in texts
    # With no snapshot it counts the items, as before.
    prs = Presentation()
    fbp._add_bundle_toc(prs, items, updates_only=False)
    texts = [sh.text_frame.text for sh in prs.slides[0].shapes if getattr(sh, "has_text_frame", False)]
    assert "2 scenarios  ·  1 emerging themes  ·  40 articles" in texts


# ── Each send is on record before the email goes out ─────────────────

def _deliver_setup(monkeypatch, *, fail_write_at=None, email_ok=True):
    writes, mails = [], []
    record = {"publication_hash": "P", "snapshot": {"hash": "P"}, "sends": [], "manifests": {}}
    review = {"status": "approved", "approved_by": "ana", "approved_at": "t"}

    class F:
        def get_forecast_bundle_review(self, c, p):
            return dict(review)

        def get_forecast_topic_delivery_configs(self):
            return [{"topic": "Quantum", "recipient_email": "a@example.org"}]

        def set_bundle_payload_path(self, c, p, section, key, value):
            if fail_write_at is not None and len(writes) == fail_write_at:
                writes.append(None)
                raise RuntimeError("db down")
            writes.append([dict(x) for x in value])

        def upsert_forecast_bundle_review(self, *a, **k):
            return {}

        def set_forecast_topic_last_delivered(self, *a):
            pass

    class D:
        facade = F()

    class E:
        def send_email(self, **kw):
            mails.append([dict(x) for x in (writes[-1] or [])] if writes else None)
            return email_ok

    async def _approved(c, p):
        return review, {}, [(_assessment(), None, None)], {}, {"hash": "P"}, record
    import app.database
    import app.services.email_service as es
    monkeypatch.setattr(app.database, "get_database_instance", lambda: D())
    monkeypatch.setattr(es, "get_email_service", lambda: E())
    monkeypatch.setattr(wds, "_approved_release", _approved)
    monkeypatch.setattr(wds, "release_files", lambda snap, updates_only: (
        {"pptx": b"D"}, {"publication_hash": "P", "manifest_hash": "M"}, []))
    monkeypatch.setattr(pub, "manifest_problems", lambda want, got: [])
    return writes, mails, record


def test_a_send_is_recorded_before_the_email_and_survives_a_failed_final_write(monkeypatch):
    writes, mails, record = _deliver_setup(monkeypatch, fail_write_at=1)
    asyncio.run(wds.deliver_bundle("quarterly", updates_only=True))
    # The email went out with a "sending" entry already stored.
    assert [s["status"] for s in mails[0]] == ["sending"]
    # The final write failed; the stored record still holds the send, so a
    # later re-approval keeps the snapshot of what was sent.
    stored = {**record, "sends": writes[0]}
    assert pub.history_entry(stored)["snapshot"] == {"hash": "P"}


def test_a_send_that_cannot_be_recorded_is_not_sent(monkeypatch):
    from app.services.wiley_bundle_supervisor import ReleaseNotApprovedError
    writes, mails, _record = _deliver_setup(monkeypatch, fail_write_at=0)
    with pytest.raises(ReleaseNotApprovedError, match="nothing was sent"):
        asyncio.run(wds.deliver_bundle("quarterly", updates_only=True))
    assert mails == []


def test_a_completed_send_replaces_its_sending_entry(monkeypatch):
    writes, mails, _record = _deliver_setup(monkeypatch)
    asyncio.run(wds.deliver_bundle("quarterly", updates_only=True))
    assert [s["status"] for s in writes[-1]] == ["sent"]
    writes, mails, _record = _deliver_setup(monkeypatch, email_ok=False)
    asyncio.run(wds.deliver_bundle("quarterly", updates_only=True))
    assert [s["status"] for s in writes[-1]] == ["failed"]


# ── Every scenario table says what its counts count ──────────────────

def test_md_and_docx_scenario_tables_name_the_count_basis():
    from app.services.forecast_bundle_markdown import _render_scenario_table
    from app.services.forecast_bundle_docx import _render_scenario_appendix
    from docx import Document
    import io
    row = {"topic": "Quantum", "scenario": "S1", "horizon": "H1", "label": "Assessment ready",
           "short": "Assessment ready", "assessment_state": "ready", "n_support": 2, "n_challenge": 1,
           "counts_label": "Evidence pack", "coverage_short": "Searched, with limits", "text": "t"}
    md = _render_scenario_table([row])
    head = next(ln for ln in md.splitlines() if ln.startswith("| Scenario"))
    cells = [c.strip() for c in head.strip("|").split("|")]
    body = next(ln for ln in md.splitlines() if ln.startswith("| S1"))
    assert [c.strip() for c in body.strip("|").split("|")][cells.index("Counted from")] == "Evidence pack"
    doc = Document()
    _render_scenario_appendix(doc, [row])
    buf = io.BytesIO()
    doc.save(buf)
    t = Document(io.BytesIO(buf.getvalue())).tables[0]
    head = [c.text for c in t.rows[0].cells]
    assert t.rows[1].cells[head.index("Counted from")].text == "Evidence pack"


# ── Second review, 19 Oct 2026 ───────────────────────────────────────

class _Facade2:
    def __init__(self, assessments):
        self.assessments = assessments

    def get_forecast_bundle_synthesis(self, c, p):
        return {"payload": {pub.ASSESSMENTS_KEY: self.assessments}}


class _Reader2:
    """The freshness reader: records the topic it reads events under."""
    seen: list = []

    def __init__(self, db, cadence, period_label):
        pass

    def run(self, run_id):
        return {"config": {}}  # ended before a pack: nothing to compare

    def events(self, topic):
        _Reader2.seen.append(topic)
        return []

    def capture_text(self, cap):
        return None


def _prepare(monkeypatch, assessments, returns=None, source=None):
    """Run the real _prepare_assessments, _assessment_context, _display_keyed
    and _stale_map; only the controller and the database are fakes."""
    calls = []

    class _C:
        @staticmethod
        async def assess_scenario(cadence, period_label, topic, scenario):
            calls.append((topic, scenario))
            return (returns or {}).get(scenario, {"terminal_state": "qualified", "reasons": []})

    class D:
        facade = _Facade2(assessments)
    monkeypatch.setattr(wbs, "_controller", lambda: _C)
    monkeypatch.setattr(wbs, "_EvidenceReader", _Reader2)

    async def _no_refresh(db, c, p, topics):
        # The post-controller coverage and extraction refresh is database
        # work; tests/test_wiley_review3_group_d.py covers it.
        return []
    monkeypatch.setattr(wbs, "_refresh_after_controller", _no_refresh)
    # The pre-controller link audit and extraction check read the database too.
    monkeypatch.setattr(wbs, "_pre_controller_findings", lambda db, c, p, items: [])
    if source:
        monkeypatch.setattr(gates, "_source_topic", lambda name: source.get(name))
    _Reader2.seen = []
    monkeypatch.delenv("WILEY_ASSESS_IN_BUILD", raising=False)
    return calls, D()


def test_the_build_runs_the_controller_under_the_bundles_display_name(monkeypatch):
    """Protocols, events, admissions and earlier runs are keyed by the
    display name ("Scientific Publishing"). The build handed the controller
    the source name, so it built a second protocol set and read no events."""
    src = "Scientific Publishers - General Monitoring"
    old = {**_record("run-old", "2026-10-10T00:00:00+00:00", state="blocked"), "topic": src,
           "reasons": ["missing passages for 2 material premises"]}
    calls, db = _prepare(monkeypatch, {src: {"S1": old}}, source={"Scientific Publishing": src})
    items = [(_assessment(topic="Scientific Publishing"), None, None)]
    out = asyncio.run(wbs._prepare_assessments(db, "quarterly", "Q4 2026", items))
    # S1's old record (under the source name) is found; S2 has none and runs
    # under the display name.
    assert calls == [("Scientific Publishing", "S2")]
    assert out["controller"] == "ran"
    assert out["assessments"]["Scientific Publishing"]["S1"]["assessment_version"] == "run-old"
    # The old record's freshness is read under the topic it ran under.
    assert _Reader2.seen and set(_Reader2.seen) == {src}


def test_a_scenario_blocked_by_a_transient_failure_is_retried_once_per_build(monkeypatch):
    lane = {**_record("r1", "2026-10-19T00:00:00+00:00", state="blocked"), "topic": "Quantum",
            "reasons": ["the support lane was not run: every query ended provider_error"]}
    integrity = {**_record("r2", "2026-10-19T00:00:00+00:00", state="blocked"), "topic": "Quantum",
                 "reasons": ["missing passages for 2 material premises"]}
    calls, db = _prepare(monkeypatch, {"Quantum": {"S1": lane, "S2": integrity}},
                         returns={"S1": {"terminal_state": "blocked",
                                         "reasons": ["the support lane was not run: every query ended timeout"]}})
    out = asyncio.run(wbs._prepare_assessments(db, "quarterly", "Q4 2026", [(_assessment(), None, None)]))
    # Once each build: the integrity block waits for new evidence.
    assert calls == [("Quantum", "S1")]
    assert out["controller_notes"] == ["Quantum / S1: blocked: the support lane was not run: every query "
                                       "ended timeout"]


def test_a_held_period_lock_is_reported_not_called_a_run(monkeypatch):
    lock = "not run: another runner holds the quarterly Q4 2026 period lock"
    calls, db = _prepare(monkeypatch, {}, returns={n: {"terminal_state": None, "run_id": None, "reasons": [lock]}
                                                    for n in ("S1", "S2")})
    out = asyncio.run(wbs._prepare_assessments(db, "quarterly", "Q4 2026", [(_assessment(), None, None)]))
    assert out["controller"] == "locked_out"
    assert out["controller_notes"] == [f"Quantum / S1: {lock}", f"Quantum / S2: {lock}"]
    f = wbs.blocked_bundle_finding("quarterly", {"not_assessed": ["Quantum / S1: missing"]}, out)
    assert "The assessment controller locked_out" in f["finding"] and "period lock" in f["finding"]


def _export_freeze(monkeypatch, *, resolve, eos, prior_snap=None, items=None):
    items = items or [(_assessment(), None, None)]
    monkeypatch.setattr(wds, "_resolve_items", resolve)
    monkeypatch.setattr(wds, "_apply_overlay_display_names", lambda its: its)

    class F:
        def get_latest_saved_eos_for_topic(self, topic, max_age_days=90):
            return eos(topic)

    class D:
        facade = F()
    return items, D()


def test_the_export_refreeze_refuses_when_the_runs_cannot_load(monkeypatch):
    """Review 19 Oct 2026: a failed load froze a snapshot with no forecast
    runs or priors, and that snapshot was approvable."""
    def _down(cadence, *, updates_only):
        raise RuntimeError("connection reset")
    items, _db = _export_freeze(monkeypatch, resolve=_down, eos=lambda t: {})
    with pytest.raises(pub.PublicationError, match="could not be loaded"):
        wds._saved_runs("quarterly", items)
    # A topic of the brief with no run is refused too.
    items, _db = _export_freeze(monkeypatch, resolve=lambda c, *, updates_only: [], eos=lambda t: {})
    with pytest.raises(pub.PublicationError, match="no forecast run was found for Quantum"):
        wds._saved_runs("quarterly", items)


def test_the_export_refreeze_keeps_the_periods_black_swans_or_refuses(monkeypatch):
    frozen = {"eos_per_topic": {"Quantum": [{"title": "frozen swan"}]}}
    items, db = _export_freeze(monkeypatch, resolve=None, eos=lambda t: {})
    # No scan within 90 days: the scenarios the current snapshot froze.
    assert wds._saved_eos(db, items, frozen) == {"Quantum": [{"title": "frozen swan"}]}
    # A newer saved scan does not replace what the letter and the reviewer
    # saw (review 3, 19 Oct 2026); it is used only when the snapshot has none.
    items, db = _export_freeze(monkeypatch, resolve=None, eos=lambda t: {"scenarios": [{"title": "new"}]})
    assert wds._saved_eos(db, items, frozen) == {"Quantum": [{"title": "frozen swan"}]}
    assert wds._saved_eos(db, items, {}) == {"Quantum": [{"title": "new"}]}
    # Neither: refused, never an empty Black Swans slide.
    items, db = _export_freeze(monkeypatch, resolve=None, eos=lambda t: {})
    with pytest.raises(pub.PublicationError, match="no Black Swan scenarios"):
        wds._saved_eos(db, items, {})


def test_the_pptx_download_renders_the_saved_snapshot_on_a_cold_cache(tmp_path, monkeypatch):
    """Review 19 Oct 2026: after an editor save emptied the render cache, a
    download ran the whole pipeline, which cleared the approval and paid for
    every writer. It now renders the stored snapshot and caches it."""
    snap = {"hash": "pub-1"}

    class F:
        def get_forecast_bundle_synthesis(self, c, p):
            return {"payload": {"exec_summary": {"letter": "x"}}, "topics": ["Quantum"]}

        def get_forecast_bundle_review(self, c, p):
            return {"status": "approved"}

    class D:
        facade = F()
    import app.database
    monkeypatch.setattr(app.database, "get_database_instance", lambda: D())
    monkeypatch.setattr(wds, "_render_cache_dir", lambda: str(tmp_path))

    async def _gates(c, p):
        return {"render_hash": "r1", "hash": "e"}, {}
    monkeypatch.setattr(wds, "require_all_gates", _gates)
    monkeypatch.setattr(wds, "_checked_brief_items", lambda db, c, p, fp: ({}, [(_assessment(), None, None)]))

    async def _snap(c, p, fp, **kw):
        return snap, False
    monkeypatch.setattr(wds, "_publication_for_render", _snap)
    monkeypatch.setattr(wds, "_render_kwargs", lambda s: {"items": [(_assessment(), None, None)]})
    monkeypatch.setattr(pub, "render_format", lambda s, fmt, updates_only=False: b"DECK-" + fmt.encode())

    async def _no_pipeline(*a, **kw):
        raise AssertionError("a download must not run the writers")
    monkeypatch.setattr(wds, "_run_synthesis_pipeline", _no_pipeline)
    monkeypatch.setattr(wds, "clear_release_approval", lambda *a, **k: pytest.fail("approval must stay"))
    from datetime import datetime, timezone
    when = datetime(2026, 10, 19, tzinfo=timezone.utc)
    blob, period, topics, verdict, _f = asyncio.run(wds.generate_bundle("quarterly", when=when, from_saved=True))
    assert blob == b"DECK-pptx" and blob.publication_hash == "pub-1" and period == "Q4 2026"
    assert topics == ["Quantum"] and verdict == "approved"
    # Cached under the publication hash for the next download.
    assert len(__import__("os").listdir(tmp_path)) == 1
    # The build job (no from_saved) still runs the pipeline on a cold cache.
    import shutil
    shutil.rmtree(tmp_path)
    tmp_path.mkdir()
    with pytest.raises(AssertionError, match="must not run the writers"):
        asyncio.run(wds.generate_bundle("quarterly", when=when))


def test_the_brief_key_covers_verdicts_and_overlays(monkeypatch):
    """Review 19 Oct 2026: the claim checks' key left out the scenario
    verdicts and the overlays, so a basis re-tag between the checks and the
    freeze passed. The one key (wiley_publication.brief_key) covers both."""
    brief = {"topics": ["Quantum"], "payload": {"exec_summary": {"letter": "x"}}}
    a = _assessment()
    retagged = json.loads(json.dumps(a))
    retagged["scenario_verdicts"][0]["top_articles"]["deck_info"]["basis_kind"] = "measured_share"
    key = wds._brief_key(brief, [(a, None, None)], {})
    assert key == pub.brief_key(brief, [(a, None, None)], {})
    assert key != wds._brief_key(brief, [(retagged, None, None)], {})
    assert key != wds._brief_key(brief, [(a, None, None)], {"Quantum": {"deck_scenarios": [{"n": 1}]}})
    # Without overlays given, it reads them (fail-closed).
    monkeypatch.setattr(gates, "deck_overlays", lambda items: {"Quantum": {"deck_scenarios": [{"n": 1}]}})
    assert wds._brief_key(brief, [(a, None, None)]) == \
        pub.brief_key(brief, [(a, None, None)], {"Quantum": {"deck_scenarios": [{"n": 1}]}})


def _deliver_named(monkeypatch, topics_display, configs):
    stamped, mails = [], []
    review = {"status": "approved", "approved_by": "ana", "approved_at": "t"}

    class F:
        def get_forecast_bundle_review(self, c, p):
            return dict(review)

        def get_forecast_topic_delivery_configs(self):
            return configs

        def set_bundle_payload_path(self, *a):
            pass

        def upsert_forecast_bundle_review(self, *a, **k):
            return {}

        def set_forecast_topic_last_delivered(self, topic, when):
            stamped.append(topic)

    class D:
        facade = F()

    class E:
        def send_email(self, **kw):
            mails.append(kw["to_addresses"])
            return True

    async def _approved(c, p):
        mails.append(("period", p))
        return review, {}, [(_assessment(topic=t), None, None) for t in topics_display], {}, {"hash": "P"}, {}
    import app.database
    import app.services.email_service as es
    monkeypatch.setattr(app.database, "get_database_instance", lambda: D())
    monkeypatch.setattr(es, "get_email_service", lambda: E())
    monkeypatch.setattr(wds, "_approved_release", _approved)
    monkeypatch.setattr(wds, "release_files", lambda snap, updates_only: (
        {"pptx": b"D"}, {"publication_hash": "P", "manifest_hash": "M"}, []))
    monkeypatch.setattr(pub, "manifest_problems", lambda want, got: [])
    return stamped, mails


def test_a_send_uses_the_delivery_configs_topic_names(monkeypatch):
    """Review 19 Oct 2026: the send looked recipients up, and stamped
    last_delivered_at, under the display name, which matched no config row,
    so the scheduler kept finding those topics due."""
    import app.services.forecast_assessment_service as fas
    src = "Scientific Publishers - General Monitoring"
    monkeypatch.setattr(fas, "source_topic_for_display_name",
                        lambda name: src if name == "Scientific Publishing" else None)
    stamped, mails = _deliver_named(monkeypatch, ["Scientific Publishing", "Quantum"], [
        {"topic": src, "recipient_email": "pub@example.org"},
        {"topic": "Quantum", "recipient_email": "q@example.org"}])
    out = asyncio.run(wds.deliver_bundle("quarterly", period_label="Q4 2026"))
    assert out["recipients"] == ["pub@example.org", "q@example.org"]
    assert stamped == [src, "Quantum"]
    # The email still names the topics as the deck does.
    assert out["topics"] == ["Scientific Publishing", "Quantum"]


def test_the_scheduled_send_picks_the_latest_approved_unsent_period(monkeypatch):
    """Review 19 Oct 2026: on the 1st the scheduler named the quarter just
    begun, which can have no approval, so every scheduled send refused."""
    stamped, mails = _deliver_named(monkeypatch, ["Quantum"], [{"topic": "Quantum", "recipient_email": "q@x.org"}])
    monkeypatch.setattr(wds, "latest_unsent_approved_period", lambda c: "Q4 2026")
    from datetime import datetime, timezone
    out = asyncio.run(wds.deliver_bundle("quarterly", when=datetime(2027, 1, 1, tzinfo=timezone.utc),
                                         scheduled=True))
    assert out["ok"] and out["period_label"] == "Q4 2026" and ("period", "Q4 2026") in mails
    monkeypatch.setattr(wds, "latest_unsent_approved_period", lambda c: None)
    out = asyncio.run(wds.deliver_bundle("quarterly", scheduled=True))
    assert not out["ok"] and "no approved, unsent quarterly bundle" in out["skipped"]


def test_latest_unsent_approved_period_reads_only_approved_unsent_rows(monkeypatch):
    seen = {}

    class F:
        def _fetchall_with_rollback(self, stmt, params=None, operation_name="", mappings=False):
            seen["sql"], seen["params"] = str(stmt), params
            return [{"period_label": "Q4 2026"}]

    class D:
        facade = F()
    import app.database
    monkeypatch.setattr(app.database, "get_database_instance", lambda: D())
    assert wds.latest_unsent_approved_period("quarterly") == "Q4 2026"
    for part in ("status = 'approved'", "shipped_at IS NULL", "approved_by IS NOT NULL",
                 "ORDER BY r.approved_at DESC", "IN ('sent', 'sending')"):
        assert part in seen["sql"], part
    assert seen["params"] == {"c": "quarterly"}
    # This exact SQL ran read-only on wiley_pilot (19 Oct 2026): with the
    # status filter dropped it returns Q4 2026; as written, no row, because
    # no pilot quarter is status 'approved'.


def test_already_sent_reads_the_current_approvals_send_log():
    assert not wds.already_sent({"sends": []}) and not wds.already_sent(None)
    assert not wds.already_sent({"sends": [{"status": "failed"}]})
    assert wds.already_sent({"sends": [{"status": "failed"}, {"status": "sent"}]})
    assert wds.already_sent({"sends": [{"status": "sending"}]})


def test_the_scheduled_send_never_sends_twice_when_shipped_at_was_lost(monkeypatch):
    """Review 19 Oct 2026: shipped_at failing to save after the email left
    the period "unsent", so the next 6-hourly tick would send it again."""
    writes, mails, record = _deliver_setup(monkeypatch)
    record["sends"] = [{"status": "sent"}]
    monkeypatch.setattr(wds, "latest_unsent_approved_period", lambda c: "Q4 2026")
    out = asyncio.run(wds.deliver_bundle("quarterly", scheduled=True))
    assert not out["ok"] and "already sent" in out["skipped"]
    assert mails == [] and writes == []
    # A person sending by hand still can.
    out = asyncio.run(wds.deliver_bundle("quarterly", period_label="Q4 2026"))
    assert out["ok"] and len(mails) == 1


def test_the_overlay_prompt_claims_no_analyst_agreement():
    from pathlib import Path
    text = (Path(__file__).resolve().parents[1] / "data/auspex/agents/wiley_overlay_agent.md").read_text()
    example = next(line for line in text.splitlines() if line.strip().startswith('"primary_signal"'))
    assert "AGREES" not in text and "agree" not in example.lower()
    assert "version: 2.2.0" in text


# ── Checker round, 19 Oct 2026 ───────────────────────────────────────

class _BrokenFacade:
    def get_forecast_bundle_synthesis(self, c, p):
        raise RuntimeError("connection reset")


def test_an_unreadable_assessments_section_runs_no_controller(monkeypatch):
    """One failed read made every scenario look unassessed, and the build
    started a paid controller run for each of them."""
    calls, _db = _prepare(monkeypatch, {})

    class D:
        facade = _BrokenFacade()
    out = asyncio.run(wbs._prepare_assessments(D(), "quarterly", "Q4 2026", [(_assessment(), None, None)]))
    assert calls == []
    assert out["controller"] == "failed" and "connection reset" in out["read_error"]
    assert "could not be read" in out["controller_notes"][0]
    f = wbs.blocked_bundle_finding("quarterly", {"not_assessed": ["Quantum / S1: missing"]}, out)
    assert "could not be read" in f["finding"]


def test_an_absent_assessments_section_still_reads_as_nothing_assessed(monkeypatch):
    calls, db = _prepare(monkeypatch, {})
    out = asyncio.run(wbs._prepare_assessments(db, "quarterly", "Q4 2026", [(_assessment(), None, None)]))
    assert calls == [("Quantum", "S1"), ("Quantum", "S2")] and "read_error" not in out


def test_the_freeze_refuses_an_assessment_context_that_could_not_be_read(monkeypatch):
    items = [(_assessment(), None, None)]
    db, written = _freeze_setup(monkeypatch, items, {})
    actx = {"assessments": {}, "stale": {}, "freshness_checked": True, "read_error": "RuntimeError: x"}
    with pytest.raises(pub.PublicationError) as e:
        wbs.freeze_publication(db, "quarterly", "Q4 2026", actx=actx)
    assert "could not be read" in e.value.problems[0] and not written


def test_the_build_freeze_refuses_a_topic_with_no_black_swans(monkeypatch):
    """_ensure_eos_for_bundle returns [] when generation fails; the build
    froze that empty slide while the export refreeze refused it."""
    items = [(_assessment(), None, None)]
    db, written = _freeze_setup(monkeypatch, items, {})
    actx = {"assessments": {}, "stale": {}, "freshness_checked": True}
    for eos in ({"Quantum": []}, {}):
        with pytest.raises(pub.PublicationError) as e:
            wbs.freeze_publication(db, "quarterly", "Q4 2026", actx=actx, eos_per_topic=eos)
        assert e.value.problems[0].startswith("Quantum: no Black Swan scenarios") and not written
    snap = wbs.freeze_publication(db, "quarterly", "Q4 2026", actx=actx,
                                  eos_per_topic={"Quantum": [{"title": "Grid collapse"}]})
    assert written[pub.PUBLICATION_KEY] == snap


def _stale_cache_setup(tmp_path, monkeypatch):
    from tests.test_wiley_evidence_gates import _cached_setup
    monkeypatch.setitem(wbs._ORG_CONTEXT_CACHE, "v", {})

    async def _nf(c, p):
        return []
    monkeypatch.setattr(wbs, "narrative_gate_findings", _nf)
    when = _cached_setup(tmp_path, monkeypatch, [])
    return when


def _with_a_ready_scenario(monkeypatch):
    """Give the cached snapshot a ready scenario (its hash, and so the cache
    key, stays as frozen) and the saved brief one topic."""
    snap = asyncio.run(wds._publication_for_render("quarterly", "Q4 2026", {}))[0]
    snap["scenarios"] = [{"topic": "Quantum", "scenario": "S1", "state": "ready"}]
    items = [({"topic": "Quantum"}, {}, {})]
    monkeypatch.setattr(wds, "_checked_brief_items", lambda db, c, p, fp: ({"payload": {"x": 1}}, items))
    return items


def test_the_build_skips_a_cached_deck_whose_frozen_assessment_is_stale(tmp_path, monkeypatch):
    """Approval refuses a stale frozen assessment and says build again. The
    build must then run the pipeline, not serve the cached deck: the render
    key does not cover non-deck events or source captures."""
    when = _stale_cache_setup(tmp_path, monkeypatch)
    items = _with_a_ready_scenario(monkeypatch)
    asked = []

    async def _stale(c, p, snap, its):
        asked.append((c, p))
        assert its is items and snap["scenarios"][0]["state"] == "ready"
        return ["Quantum / S1: the assessment is older than its evidence now (event 7 changed); build again"]
    monkeypatch.setattr(wds, "frozen_stale_problems", _stale)
    ran = []

    async def _pipeline(cadence, **kw):
        ran.append(cadence)
        raise wbs.BundleRequiresReviewError(cadence, "Q4 2026", [{"severity": "error", "finding": "pipeline ran"}])
    monkeypatch.setattr(wds, "_run_synthesis_pipeline", _pipeline)
    with pytest.raises(wbs.BundleRequiresReviewError) as ei:
        asyncio.run(wds.generate_bundle("quarterly", when=when))
    assert asked == [("quarterly", "Q4 2026")]
    assert ran == ["quarterly"] and ei.value.findings[0]["finding"] == "pipeline ran"


def test_the_build_runs_the_pipeline_for_a_cached_deck_with_no_ready_scenario(tmp_path, monkeypatch):
    """A snapshot with no ready or qualified scenario is blocked: the build
    runs the pipeline (and so the controller) instead of serving the cached
    deck, and it decides that without reading the brief for the stale check.
    Until 19 Oct 2026 the blocked deck came back on every Build press."""
    when = _stale_cache_setup(tmp_path, monkeypatch)

    def _no_read(*a):
        raise AssertionError("the brief was read for a snapshot with nothing to re-check")
    monkeypatch.setattr(wds, "_checked_brief_items", _no_read)
    ran = []

    async def _pipeline(cadence, **kw):
        ran.append(cadence)
        raise wbs.BundleRequiresReviewError(cadence, "Q4 2026", [{"severity": "error", "finding": "pipeline ran"}])
    monkeypatch.setattr(wds, "_run_synthesis_pipeline", _pipeline)
    with pytest.raises(wbs.BundleRequiresReviewError) as ei:
        asyncio.run(wds.generate_bundle("quarterly", when=when))
    assert ran == ["quarterly"] and ei.value.findings[0]["finding"] == "pipeline ran"


def test_the_download_does_not_ask_about_staleness(tmp_path, monkeypatch):
    """The download (from_saved) serves the frozen files as they are;
    approval and send refuse a stale one."""
    when = _stale_cache_setup(tmp_path, monkeypatch)

    async def _stale(*a):
        raise AssertionError("the download path must not re-check staleness")
    monkeypatch.setattr(wds, "frozen_stale_problems", _stale)
    blob, *_ = asyncio.run(wds.generate_bundle("quarterly", when=when, from_saved=True))
    assert blob == b"DECK"


def test_the_build_serves_a_cached_deck_when_its_ready_assessments_are_current(tmp_path, monkeypatch):
    when = _stale_cache_setup(tmp_path, monkeypatch)
    _with_a_ready_scenario(monkeypatch)
    asked = []

    async def _fresh(c, p, snap, its):
        asked.append(1)
        return []
    monkeypatch.setattr(wds, "frozen_stale_problems", _fresh)
    blob, *_ = asyncio.run(wds.generate_bundle("quarterly", when=when))
    assert blob == b"DECK" and asked == [1]
