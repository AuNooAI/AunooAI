"""Interpretation layer for the Wiley bundle (plan Step 1.1, 1.3-1.5).

Acceptance items covered here:
 1  one supporting event with no coverage record cannot produce a holding or
    confidence claim (renderers and narrative gates);
 5  (narrative side moved to tests/test_wiley_narrative_gates.py: the
    milestone phrase gate was removed on 19 Oct 2026; the judge and the
    assessment verifier read milestones);
 6  an estimated or unknown baseline cannot render as a measured share of
    sources (PPTX, HTML, narrative gate);
 8  counts and coverage states agree across the PPTX, the HTML and the
    narrative review's ledger (render side).

Pure: no database, no model calls.
"""
import json
import re
import shutil
import subprocess
from io import BytesIO

import pytest

from app.services import wiley_evidence_state as wes
from app.services import wiley_narrative_review as nr

MEASURED_SHARE = re.compile(r"\d+\s*% of sources")
VERDICT_WORDS = re.compile(
    r"holding|bearing|borne out|crowd|outweigh|outlier confirming|likely|confidence|"
    r"in doubt|vindicat|leaning|too early|unconfirmed|wrong|right\b", re.I)


# ── fixtures ───────────────────────────────────────────────────────────

def _verdict(idx, name, pct=None, kind=None, num=None, den=None):
    di = {"deck_scenario_name": name}
    if pct is not None:
        di["consensus_pct"] = pct
    if kind:
        di["basis_kind"] = kind
    if num is not None:
        di["basis_numerator"], di["basis_denominator"] = num, den
    return {"scenario_idx": idx, "horizon_type": "h2", "scenario_title": name,
            "top_articles": {"deck_info": di}}


def _event(actor, scen_dirs, date="2026-10-01"):
    # Evidence lists count only source-checked rows (events_for_scenario),
    # and a passage counts only when stamped with the row's text hash.
    from app.services.wiley_event_extraction import event_text_hash
    row = {"actor": actor, "action": "announced", "subject": "a programme", "event_date": date,
           "scenario_relevance": [{"scenario": s, "direction": d} for s, d in scen_dirs]}
    row["retrieval"] = {"grounding": "passage", "passages": [{"uri": "u", "capture_id": 1, "quote": "x" * 20,
                                                              "start": 0, "end": 20, "check": "supports",
                                                              "event_text_hash": event_text_hash(row)}]}
    return row


def _bundle():
    """Three scenarios with distinct counts and coverage states."""
    items = [({"topic": "Quantum", "id": 1, "summary": {},
               "scenario_verdicts": [_verdict(0, "Quantum Advantage", 65, "model_estimate"),
                                     _verdict(1, "Credibility Crisis", 30),
                                     _verdict(2, "Funding Reset", 55, "measured_source_share", 11, 20)]},
              {"created_at": "2026-09-21"}, None)]
    evs = {"Quantum": [
        _event("IBM", [("Quantum Advantage", "confirms")]),
        _event("Google", [("Credibility Crisis", "confirms")]),
        _event("arXiv", [("Credibility Crisis", "counters")]),
        _event("Nature", [("Credibility Crisis", "confirms")]),
        # A rejected link and a candidate are not evidence.
        {**_event("Rigetti", []), "scenario_relevance": [
            {"scenario": "Funding Reset", "direction": "confirms", "rejected": True},
            {"scenario": "Funding Reset", "direction": "counters", "candidate": True}]},
    ]}
    coverage = {"Quantum": {"Credibility Crisis": {"status": "executed_with_limits"},
                            "Funding Reset": {"status": "not_run"}}}
    return items, evs, coverage


def _slide_texts(prs):
    out = []
    for sl in prs.slides:
        t = []
        for sh in sl.shapes:
            if sh.has_text_frame:
                t.append(sh.text_frame.text)
        notes = sl.notes_slide.notes_text_frame.text if sl.has_notes_slide else ""
        out.append(("\n".join(t), notes))
    return out


def _scenario_slide(verdict, conf, ctr, coverage=None, topic="Quantum"):
    from pptx import Presentation
    from pptx.util import Inches
    from app.services.forecast_pptx_export import _add_scenario_slide
    prs = Presentation()
    prs.slide_width, prs.slide_height = Inches(10), Inches(5.625)
    _add_scenario_slide(prs, verdict, None, confirming_events=conf, countering_events=ctr,
                        topic=topic, coverage=coverage)
    return _slide_texts(prs)[0]


def _seg(text, topic="Quantum"):
    return {"target": f"{topic}.briefing.lede", "topic": topic, "kind": "topic", "text": text}


def _scen(name, n_confirm=0, n_counter=0, basis_kind=None, basis_pct=None, state=None):
    st = wes.evidence_state(n_confirm, n_counter)
    return {"name": name, "n_confirm": n_confirm, "n_counter": n_counter, "state": state or st["state"],
            "status": st["label"], "basis_kind": basis_kind, "basis_pct": basis_pct}


# ── evidence_state: descriptive only ───────────────────────────────────

def test_states_cover_all_four_directions_without_netting():
    assert wes.evidence_state(0, 0)["state"] == "none"
    assert wes.evidence_state(2, 0)["state"] == "supporting"
    assert wes.evidence_state(0, 3)["state"] == "challenging"
    # 5 against 1 is "both", never "leaning" or "outweighs".
    st = wes.evidence_state(5, 1)
    assert st["state"] == "both"
    assert "5 supporting observations and 1 challenging observation" in st["text"]
    assert not VERDICT_WORDS.search(st["text"])


def test_acceptance_1_one_supporting_event_no_coverage_makes_no_verdict():
    st = wes.evidence_state(1, 0, None)
    assert st["coverage_status"] == "not_recorded"
    assert st["state"] == "supporting"
    assert "no search coverage is recorded" in st["text"]
    assert not VERDICT_WORDS.search(st["text"]), st["text"]
    assert not VERDICT_WORDS.search(st["label"])


def test_acceptance_1_slide_for_one_supporting_event_has_no_holding_claim():
    v = _verdict(0, "Quantum Advantage", 65)
    body, notes = _scenario_slide(v, [_event("IBM", [("Quantum Advantage", "confirms")])], [], coverage=None)
    assert not re.search(r"holding|bearing|crowd|outweigh|consensus", body, re.I), body
    assert "no search coverage is recorded" in body
    assert "Search coverage: No coverage record" in notes


def test_empty_state_depends_on_coverage():
    assert "says nothing either way" in wes.evidence_state(0, 0, "not_run")["text"]
    assert "says nothing either way" in wes.evidence_state(0, 0, {"status": "incomplete"})["text"]
    assert "found none" in wes.evidence_state(0, 0, {"status": "executed_with_limits"})["text"]
    assert wes.coverage_status({"status": "bogus"}) == "not_recorded"


def test_old_verdict_rule_is_retired():
    from app.services import forecast_pptx_export as fpe
    assert not hasattr(fpe, "_calibration_read")
    assert not hasattr(fpe, "_READ_COLOR")


# ── baseline provenance (acceptance 6) ─────────────────────────────────

def test_acceptance_6_basis_text_only_measured_says_of_sources():
    est = {"consensus_pct": 65, "basis_kind": "model_estimate"}
    unk = {"consensus_pct": 65}
    meas = {"consensus_pct": 55, "basis_kind": "measured_source_share", "basis_numerator": 11, "basis_denominator": 20}
    na = {"consensus_pct": 65, "basis_kind": "unavailable"}
    assert wes.basis_text(est) == "AI estimate at forecast time: 65%"
    assert not MEASURED_SHARE.search(wes.basis_text(unk))
    assert "not a measured share" in wes.basis_text(unk)
    assert wes.basis_text(meas) == "55% of sources (11 of 20) framed this as likely at forecast time"
    assert wes.basis_text(na) is None
    assert wes.basis_text({}) is None
    assert wes.basis_short(est) == "65% (AI estimate)" and wes.basis_short(unk) == "65% (unverified)"
    # Nested provenance is read too.
    assert wes.is_measured({"consensus_pct": 40, "basis_provenance": {"basis_kind": "measured_source_share"}})


@pytest.mark.parametrize("kind", ["model_estimate", None])
def test_acceptance_6_pptx_slide_never_prints_estimate_as_share(kind):
    body, notes = _scenario_slide(_verdict(0, "Quantum Advantage", 65, kind), [], [])
    assert not MEASURED_SHARE.search(body + notes), body
    assert "65%" in body
    if kind == "model_estimate":
        assert "AI estimate at forecast time: 65%" in body


def test_acceptance_6_pptx_slide_prints_measured_share():
    body, _ = _scenario_slide(_verdict(0, "Funding Reset", 55, "measured_source_share", 11, 20), [], [])
    assert "55% of sources (11 of 20)" in body


def test_acceptance_6_html_never_prints_estimate_as_share():
    from app.services.forecast_bundle_html import build_bundle_html, _build_report_data
    items, evs, cov = _bundle()
    data = _build_report_data(items, period_label="Q4 2026", cadence="quarterly", bundle_synthesis={},
                              events_by_topic=evs, data_quality_note="", coverage=cov)
    by = {t["scenario"]: t for t in data["trends"]}
    assert by["Quantum Advantage"]["basis_text"] == "AI estimate at forecast time: 65%"
    assert not MEASURED_SHARE.search(by["Credibility Crisis"]["basis_text"])
    assert MEASURED_SHARE.search(by["Funding Reset"]["basis_text"])
    page = build_bundle_html(items, period_label="Q4 2026", cadence="quarterly",
                             events_by_topic=evs, bundle_synthesis={"coverage": cov}).decode()
    static = re.sub(r'<script type="application/json" id="data">.*?</script>', "", page, flags=re.S)
    assert not MEASURED_SHARE.search(static)
    assert "framed this as likely at forecast time" not in static  # only the data carries it, for a measured row
    assert "crowd" not in static.lower() and "calibration" not in static.lower()
    assert "retrospective search" in static


def test_acceptance_6_narrative_gate_blocks_estimate_written_as_share():
    scen = [_scen("Quantum Advantage", 1, 0, basis_kind="model_estimate", basis_pct=65)]
    f = nr._measured_share_findings(_seg("At forecast time 65% of sources expected Quantum Advantage."), scen)
    assert f and f[0]["check"] == "measured share"
    f = nr._measured_share_findings(_seg("Quantum Advantage started from a 65% consensus."), scen)
    assert f
    assert nr._measured_share_findings(_seg("Quantum Advantage had an AI estimate of 65% at forecast time."), scen) == []
    meas = [_scen("Funding Reset", 0, 0, basis_kind="measured_source_share", basis_pct=55)]
    assert nr._measured_share_findings(_seg("At forecast time 55% of sources expected the Funding Reset."), meas) == []
    assert nr._measured_share_findings(_seg("At forecast time 60% of sources expected the Funding Reset."), meas)


# ── milestone as validation (acceptance 5, narrative side) ─────────────


# ── event counts: both word orders, numbers above twenty ───────────────

def test_event_count_catches_reversed_word_order_matched_to_named_scenario():
    scen = [_scen("Credibility Crisis", 11, 0), _scen("Quantum Advantage", 10, 0)]
    # Another scenario has ten, but the sentence names the Credibility Crisis.
    f = nr._event_count_findings(_seg("The quarter brought ten events confirming the Credibility Crisis."), scen)
    assert f and "Credibility Crisis: 11" in f[0]["finding"]
    assert nr._event_count_findings(_seg("The quarter brought eleven events confirming the Credibility Crisis."), scen) == []
    f = nr._event_count_findings(_seg("Ten developments that challenge the Credibility Crisis were recorded."), scen)
    assert f and "challenging" in f[0]["finding"]


def test_event_count_reads_numbers_above_twenty():
    scen = [_scen("Credibility Crisis", 23, 4)]
    assert nr._event_count_findings(_seg("The Credibility Crisis drew twenty-three confirming events."), scen) == []
    assert nr._event_count_findings(_seg("The Credibility Crisis drew twenty-two confirming events."), scen)
    assert nr._event_count_findings(_seg("The Credibility Crisis drew 23 supporting and 4 challenging observations."), scen) == []
    f = nr._event_count_findings(_seg("The Credibility Crisis drew 23 supporting and 5 challenging observations."), scen)
    assert f and "challenging" in f[0]["finding"]
    assert nr._num_val("thirty-one") == 31 and nr._num_val("ninety") == 90 and nr._num_val("seventeen") == 17


def test_status_counts_use_evidence_states():
    scen = [_scen("A", 1, 0), _scen("B", 0, 0), _scen("C", 0, 0)]
    assert nr._count_findings(_seg("Two scenarios have no observations collected."), scen) == []
    assert nr._count_findings(_seg("Three scenarios have no observations collected."), scen)
    assert nr._sweep_findings(_seg("All three scenarios have no observations collected."), scen)


# ── agreement across outputs (acceptance 8, render side) ───────────────

def test_scenario_rows_counts_active_links_only_and_attach_coverage():
    items, evs, cov = _bundle()
    rows = {r["scenario"]: r for r in wes.scenario_rows(items, evs, cov)}
    assert (rows["Quantum Advantage"]["n_support"], rows["Quantum Advantage"]["n_challenge"]) == (1, 0)
    assert (rows["Credibility Crisis"]["n_support"], rows["Credibility Crisis"]["n_challenge"]) == (2, 1)
    assert (rows["Funding Reset"]["n_support"], rows["Funding Reset"]["n_challenge"]) == (0, 0)
    assert rows["Quantum Advantage"]["coverage_status"] == "not_recorded"
    assert rows["Credibility Crisis"]["coverage_status"] == "executed_with_limits"
    assert rows["Funding Reset"]["coverage_status"] == "not_run"


def test_acceptance_8_pptx_html_and_review_ledger_agree(monkeypatch):
    from pptx import Presentation
    from app.services.forecast_bundle_pptx import build_bundle_pptx
    from app.services.forecast_bundle_html import _build_report_data
    items, evs, cov = _bundle()
    rows = {r["scenario"]: r for r in wes.scenario_rows(items, evs, cov)}

    # HTML data
    data = _build_report_data(items, period_label="Q4 2026", cadence="quarterly", bundle_synthesis={"coverage": cov},
                              events_by_topic=evs, data_quality_note="")
    html_rows = {t["scenario"]: (t["n_support"], t["n_challenge"], t["coverage_status"], t["state"])
                 for t in data["trends"]}

    # PPTX: the full bundle, coverage read from the payload; each evidence
    # slide's notes open with the state line.
    blob = build_bundle_pptx(items, period_label="Q4 2026", cadence="quarterly",
                             events_by_topic=evs, bundle_synthesis={"coverage": cov})
    pptx_rows = {}
    texts = _slide_texts(Presentation(BytesIO(blob)))
    for body, notes in texts:
        m = re.match(r"Evidence: (.+?) \((\d+) supporting, (\d+) challenging\)\. Search coverage: (.+?)\.", notes)
        if m:
            name = next(n for n in rows if n.upper() in body.upper())
            pptx_rows[name] = (int(m.group(2)), int(m.group(3)), m.group(4), m.group(1))
    all_text = "\n".join(b + "\n" + n for b, n in texts)
    assert not re.search(r"crowd|isn't happening|starting to happen|holding|bearing it out", all_text, re.I)
    assert not MEASURED_SHARE.search(all_text.replace("55% of sources", ""))  # only the measured row
    assert "retrospective search" in all_text

    # Narrative review ledger (supervisor payload stubbed to names only).
    from app.services import wiley_bundle_supervisor as sup
    monkeypatch.setattr(sup, "_topic_data_payload", lambda a, named_events=None, coverage=None: {
        "scenarios": [{"name": wes.scenario_name_of(v), "status": "Holding", "n_confirm": 99, "n_counter": 99}
                      for v in a["scenario_verdicts"]]})
    ledger = nr._ledger(items, evs, {}, coverage=cov)
    led_rows = {sc["name"]: (sc["n_confirm"], sc["n_counter"], sc["coverage_status"], sc["state"])
                for sc in ledger["Quantum"]["scenarios"]}

    for name, r in rows.items():
        want = (r["n_support"], r["n_challenge"], r["coverage_status"], r["state"])
        assert html_rows[name] == want, name
        assert led_rows[name] == want, name
        assert pptx_rows[name] == (r["n_support"], r["n_challenge"], r["coverage_short"], r["label"]), name


@pytest.mark.skipif(not shutil.which("node"), reason="node not installed")
def test_acceptance_8_html_page_script_renders_same_counts(tmp_path):
    """Run the page script under a small DOM stub: every scenario lands in
    the grid cell for its state, and the ledger drawer prints its counts."""
    from app.services.forecast_bundle_html import build_bundle_html
    items, evs, cov = _bundle()
    page = build_bundle_html(items, period_label="Q4 2026", cadence="quarterly",
                             events_by_topic=evs, bundle_synthesis={"coverage": cov}).decode()
    js = re.findall(r"<script>(.*?)</script>", page, re.S)[0]
    data = re.search(r'<script type="application/json" id="data">(.*?)</script>', page, re.S).group(1)
    (tmp_path / "page.js").write_text(js)
    (tmp_path / "data.json").write_text(data)
    (tmp_path / "run.js").write_text(r"""
const fs=require('fs'); const data=fs.readFileSync(process.argv[3],'utf8'); const els={};
function mk(id){return {id,innerHTML:'',textContent:'',style:{},className:'',children:[],value:'',title:'',
  classList:{add(){},remove(){}},appendChild(c){this.children.push(c);if(c.id)els[c.id]=c;},addEventListener(){}};}
global.document={getElementById(id){if(id==='data')return {textContent:data};if(id.startsWith('cell-'))return els[id]||null;
  return els[id]||(els[id]=mk(id));},createElement(){return mk('');},addEventListener(){}};
eval(fs.readFileSync(process.argv[2],'utf8'));
const out={cells:{},ledgers:[]};
Object.keys(els).filter(k=>k.startsWith('cell-')).forEach(k=>{out.cells[k]=els[k].children.map(c=>c.innerHTML);});
JSON.parse(data).trends.forEach((t,i)=>{openLedger(i);out.ledgers.push(els.ledgerBody.innerHTML);});
console.log(JSON.stringify(out));
""")
    res = subprocess.run(["node", str(tmp_path / "run.js"), str(tmp_path / "page.js"), str(tmp_path / "data.json")],
                         capture_output=True, text=True, timeout=60)
    assert res.returncode == 0, res.stderr
    out = json.loads(res.stdout)
    rows = {r["scenario"]: r for r in wes.scenario_rows(items, evs, cov)}
    placed = {}
    for cell, chips in out["cells"].items():
        for c in chips:
            name = next(n for n in rows if n in c)
            placed[name] = cell.split("-")[-1]
    assert placed == {n: r["state"] for n, r in rows.items()}
    for led, (name, r) in zip(out["ledgers"], rows.items()):
        # The drawer lists linked events and says so.
        assert f"Linked supporting events ({r['n_support']})" in led
        assert f"Linked challenging events ({r['n_challenge']})" in led
        assert r["coverage_short"] in led
        assert not MEASURED_SHARE.search(led) or r["basis_kind"] == "measured_source_share"


# ── capped lists and What's Changed ranking ────────────────────────────

def test_n_of_m():
    assert wes.n_of_m(4, 11) == "showing 4 of 11"
    assert wes.n_of_m(4, 4) == ""


def test_capped_evidence_list_says_n_of_m():
    conf = [_event(f"Actor{i}", [("Quantum Advantage", "confirms")]) for i in range(9)]
    body, notes = _scenario_slide(_verdict(0, "Quantum Advantage", 65, "model_estimate"), conf, [])
    assert re.search(r"showing \d of 9", body)
    assert "SUPPORTING LINKED EVENTS SINCE FORECAST (9)" in body
    assert "Linked supporting events (9):" in notes


# ── false positives seen on the Q4 2026 prose (wileytest, read-only) ───


def test_event_count_reads_hyphenated_count():
    scen = [_scen("Credibility Crisis", 11, 0)]
    text = "OpenAI banned the networks, part of a twelve-event sequence confirming the Credibility Crisis."
    f = nr._event_count_findings(_seg(text), scen)
    assert f and "Credibility Crisis: 11" in f[0]["finding"]


def test_review_ledger_with_real_supervisor_payload_matches_rows():
    items, evs, cov = _bundle()
    rows = {r["scenario"]: r for r in wes.scenario_rows(items, evs, cov)}
    ledger = nr._ledger(items, evs, {}, coverage=cov)
    for sc in ledger["Quantum"]["scenarios"]:
        r = rows[sc["name"]]
        assert (sc["status"], sc["n_confirm"], sc["n_counter"], sc["coverage_status"]) == \
            (r["label"], r["n_support"], r["n_challenge"], r["coverage_status"])


# ── verifier round (18 Oct 2026) ───────────────────────────────────────

def _wc_slide_text(wc):
    from pptx import Presentation
    from pptx.util import Inches
    from app.services.forecast_pptx_export import _add_whats_changed_section_slide
    prs = Presentation()
    prs.slide_width, prs.slide_height = Inches(10), Inches(5.625)
    _add_whats_changed_section_slide(prs, wc, period_label="Q4 2026")
    return _slide_texts(prs)[0][0]


def test_whats_changed_slide_says_n_of_m_when_eligible_list_is_longer():
    lines = [f"Actor{i} announced a programme" for i in range(14)]
    body = _wc_slide_text({"events": lines, "events_total": 200})
    m = re.search(r"Showing (\d+) of 200 named events", body)
    assert m and int(m.group(1)) <= 14
    # Nothing cut, no label.
    assert "Showing" not in _wc_slide_text({"events": lines[:3], "events_total": 3})


@pytest.mark.skipif(not shutil.which("node"), reason="node not installed")
def test_whats_changed_html_says_n_of_m(tmp_path):
    from app.services.forecast_bundle_html import build_bundle_html
    items, evs, cov = _bundle()
    lines = [f"Actor{i} announced a programme" for i in range(14)]
    page = build_bundle_html(items, period_label="Q4 2026", cadence="quarterly", events_by_topic=evs,
                             bundle_synthesis={"coverage": cov,
                                               "whats_changed": {"events": lines, "events_total": 200}}).decode()
    js = re.findall(r"<script>(.*?)</script>", page, re.S)[0]
    data = re.search(r'<script type="application/json" id="data">(.*?)</script>', page, re.S).group(1)
    (tmp_path / "page.js").write_text(js)
    (tmp_path / "data.json").write_text(data)
    (tmp_path / "run.js").write_text(r"""
const fs=require('fs'); const data=fs.readFileSync(process.argv[3],'utf8'); const els={};
function mk(id){return {id,innerHTML:'',textContent:'',style:{},className:'',children:[],value:'',title:'',
  classList:{add(){},remove(){}},appendChild(c){this.children.push(c);if(c.id)els[c.id]=c;},addEventListener(){}};}
global.document={getElementById(id){if(id==='data')return {textContent:data};if(id.startsWith('cell-'))return els[id]||null;
  return els[id]||(els[id]=mk(id));},createElement(){return mk('');},addEventListener(){}};
eval(fs.readFileSync(process.argv[2],'utf8'));
console.log(els.wcBlocks.innerHTML);
""")
    res = subprocess.run(["node", str(tmp_path / "run.js"), str(tmp_path / "page.js"), str(tmp_path / "data.json")],
                         capture_output=True, text=True, timeout=60)
    assert res.returncode == 0, res.stderr
    assert "showing 14 of 200 named events" in res.stdout


def test_requires_review_row_appears_in_no_output(monkeypatch):
    from pptx import Presentation
    from app.services.forecast_bundle_html import _build_report_data
    from app.services.forecast_bundle_pptx import build_bundle_pptx
    items, evs, cov = _bundle()
    held = {**_event("Heldco", [("Quantum Advantage", "confirms")]), "requires_review": True}
    evs = {"Quantum": evs["Quantum"] + [held]}
    data = _build_report_data(items, period_label="Q4 2026", cadence="quarterly", bundle_synthesis={},
                              events_by_topic=evs, data_quality_note="", coverage=cov)
    assert all(e.get("actor") != "Heldco" for e in data["events"])
    rows = {r["scenario"]: r for r in wes.scenario_rows(items, evs, cov)}
    assert rows["Quantum Advantage"]["n_support"] == 1
    assert "Heldco" not in json.dumps(data, default=str)
    ledger = nr._ledger(items, evs, {}, coverage=cov)
    qa = next(sc for sc in ledger["Quantum"]["scenarios"] if sc["name"] == "Quantum Advantage")
    assert qa["n_confirm"] == 1
    blob = build_bundle_pptx(items, period_label="Q4 2026", cadence="quarterly",
                             events_by_topic=evs, bundle_synthesis={"coverage": cov})
    all_text = "\n".join(b + "\n" + n for b, n in _slide_texts(Presentation(BytesIO(blob))))
    assert "Heldco" not in all_text


@pytest.mark.parametrize("text", [
    "Sixty-five percent of sources expected the Credibility Crisis.",
    "The Credibility Crisis began with a 65% baseline consensus.",
    "Sources put the Credibility Crisis at 65%.",
    "At forecast time 65% of sources expected it.",
])
def test_measured_share_gate_catches_estimate_written_as_share(text):
    scen = [_scen("Credibility Crisis", 1, 0, basis_kind="model_estimate", basis_pct=65)]
    f = nr._measured_share_findings(_seg(text), scen)
    assert f and f[0]["check"] == "measured share", text
    assert "drop the figure" not in f[0]["suggested_fix"]


@pytest.mark.parametrize("text", [
    "A study found 2% of articles contained fabricated citations.",
    "Elsevier said 30% of its articles are now open access.",
])
def test_measured_share_gate_leaves_event_figures_alone(text):
    scen = [_scen("Credibility Crisis", 1, 0, basis_kind="model_estimate", basis_pct=30)]
    assert nr._measured_share_findings(_seg(text), scen) == [], text


def test_silence_check_reads_observations_and_challenging():
    scen = [_scen("Quantum Advantage", 3, 0), _scen("Credibility Crisis", 11, 1)]
    assert nr._silence_findings(_seg("No observations have been collected for Quantum Advantage."), scen)
    assert nr._silence_findings(_seg("No challenging observations were collected for the Credibility Crisis."), scen)
    assert nr._silence_findings(_seg("No challenging observations were collected for Quantum Advantage."), scen) == []


def test_event_count_binds_to_nearest_scenario_in_clause():
    scen = [_scen("Quantum Advantage", 3, 0), _scen("Credibility Crisis", 11, 0)]
    swapped = "Quantum Advantage drew 11 confirming events, while the Credibility Crisis drew 3."
    f = nr._event_count_findings(_seg(swapped), scen)
    assert f and "Quantum Advantage: 3" in f[0]["finding"]
    right = "Quantum Advantage drew 3 confirming events, while the Credibility Crisis drew 11 confirming events."
    assert nr._event_count_findings(_seg(right), scen) == []


def test_scenario_row_reads_top_articles_stored_as_json_string():
    v = _verdict(0, "Quantum Advantage", 65, "model_estimate")
    v["top_articles"] = json.dumps(v["top_articles"])
    row = wes.scenario_row("Quantum", v, [], {})
    assert row["scenario"] == "Quantum Advantage" and row["basis_kind"] == "model_estimate"


# ── 19 Oct 2026 round: wordings the gates missed ──────────────────────

LIVE_LEANING = ("CERN expanded its OpenSearch deployment to 139 clusters on 15 October, and Internet2 announced on "
                "22 September expansion of the National Research Platform with new AI PODs at University of "
                "Nebraska–Lincoln and Sacramento State, leaning toward the Open Infrastructure Transformation "
                "scenario with three confirming events.")


@pytest.mark.parametrize("text", [
    "At forecast time, 68% expected the Credibility Crisis.",
    "Most sources (65%) expected the Credibility Crisis.",
])
def test_measured_share_gate_catches_bare_and_bracketed_shares(text):
    scen = [_scen("Credibility Crisis", 1, 0, basis_kind="model_estimate", basis_pct=65)]
    f = nr._measured_share_findings(_seg(text), scen)
    assert f and f[0]["check"] == "measured share", text


def test_measured_share_gate_passes_bracketed_event_figure():
    scen = [_scen("Credibility Crisis", 1, 0, basis_kind="model_estimate", basis_pct=65)]
    assert nr._measured_share_findings(_seg("Retractions rose sharply (65%) at Hindawi journals."), scen) == []


@pytest.mark.parametrize("text, ok", [
    ("The Credibility Crisis is backed by ten events.", False),
    ("The Credibility Crisis is backed by eleven events.", True),
    ("The Credibility Crisis has 10 confirming, 2 challenging.", False),
    ("The Credibility Crisis has 11 confirming, 1 challenging.", True),
    ("The Credibility Crisis has 11 confirming, 3 challenging.", False),
    ("The Credibility Crisis has ten pieces of supporting evidence.", False),
    ("The Credibility Crisis has eleven pieces of supporting evidence.", True),
])
def test_event_count_reads_passive_tally_and_pieces(text, ok):
    scen = [_scen("Quantum Advantage", 3, 0), _scen("Credibility Crisis", 11, 1)]
    f = nr._event_count_findings(_seg(text), scen)
    assert (f == []) is ok, (text, f)


# ── locks: the repair never writes or unlocks a locked segment ─────────

class _LockFacade:
    def __init__(self):
        self.writes = []

    def patch_topic_summary_field(self, **kw):
        self.writes.append(("topic", kw))

    def patch_brief_field(self, cadence, period_label, **kw):
        self.writes.append(("brief", kw))


class _LockDB:
    def __init__(self):
        self.facade = _LockFacade()


def _locked_items():
    summary = {"topic_briefing": {"lede": "Quantum Advantage is holding.",
                                  "tensions": [{"body": "With ten confirming events, Quantum Advantage is holding."}]}}
    a = {"topic": "Quantum", "id": "a1", "summary": summary,
         "summary_locked_keys": ["topic_briefing.tensions[0].body"], "scenario_verdicts": []}
    return [(a, None, None)]


def test_segments_mark_locked_paths():
    segs = nr._segments(_locked_items(), {"strategic_overview": "Text.", "exec_summary": {"letter": "Dear reader."}},
                        ["exec_summary"])
    by = {s["path"]: s["locked"] for s in segs}
    assert by["topic_briefing.tensions[0].body"] is True
    assert by["topic_briefing.lede"] is False
    assert by["exec_summary.letter"] is True and by["strategic_overview"] is False


def test_repair_skips_locked_segments_and_never_unlocks(monkeypatch):
    import asyncio
    from app.services import wiley_bundle_supervisor as sup
    segs = nr._segments(_locked_items(), {}, [])
    findings = [{"target": s["target"], "severity": "error", "check": "count verdict", "finding": "verdict",
                 "claim_text": s["text"]} for s in segs]
    sent = {}

    async def fake_agent(name, payload):
        sent["targets"] = [x["target"] for x in payload["segments"]]
        return {"segments": [{"target": x["target"], "text": "Quantum Advantage has ten supporting observations."}
                             for x in payload["segments"]]}
    monkeypatch.setattr(sup, "_call_agent", fake_agent)
    db = _LockDB()
    changed = set()
    n = asyncio.run(nr._repair_with_cadence(db, "quarterly", "Q4 2026", segs, findings, {}, {}, changed=changed))
    assert sent["targets"] == ["Quantum.briefing.lede"]
    assert n == 1 and changed == {"Quantum.briefing.lede"}
    assert all(kw["path"] != "topic_briefing.tensions[0].body" for _k, kw in db.facade.writes)
    assert all(kw.get("lock") is None for _k, kw in db.facade.writes)


def test_blocking_messages_name_locked_paths_and_claim_gates():
    errs = [{"target": "Quantum.briefing.tensions[0]", "check": "figure", "finding": "f", "claim_text": "x"},
            {"target": "Quantum.briefing.lede", "check": "count verdict", "finding": "v", "claim_text": "y",
             "gate": "claim"},
            {"target": "Quantum.briefing.headline", "check": "figure", "finding": "g", "claim_text": "z"}]
    out = nr._blocking_messages(errs, {"Quantum.briefing.tensions[0]": "topic_briefing.tensions[0].body"})
    assert len(out) == 2
    assert out[0].startswith("locked Quantum.briefing.tensions[0] (topic_briefing.tensions[0].body)")
    assert "count verdict" in out[1]


def test_narrative_preflight_blocking_checks_locked_prose(monkeypatch):
    from app.services import wiley_bundle_supervisor as sup
    from app.services import wiley_delivery_service as wds
    import app.database as dbmod

    items = _locked_items()

    class F:
        def get_forecast_bundle_synthesis(self, c, p):
            return {"payload": {}, "topics": ["Quantum"], "locked_keys": []}

        # The review reads the brief through the query that raises.
        def _fetchone_with_rollback(self, sql, params=None, **kw):
            return self.get_forecast_bundle_synthesis(None, None)

        # The gates' fail-closed loader reads through this; the real one
        # re-raises a failed query.
        def _fetchall_with_rollback(self, sql, params=None, **kw):
            return []

    class D:
        facade = F()
    monkeypatch.setattr(dbmod, "get_database_instance", lambda: D())
    monkeypatch.setattr(sup, "latest_assessment_for_bundle_topic", lambda db, name: items[0][0])
    monkeypatch.setattr(wds, "_apply_overlay_display_names", lambda it: it)
    monkeypatch.setattr(nr, "_ledger", lambda it, ev, hist, coverage=None, actx=None: {
        "Quantum": {"scenarios": [_scen("Quantum Advantage", 11, 0)], "events": []}})
    out = nr.narrative_preflight_blocking("quarterly", "Q4 2026")
    assert any(x.startswith("locked Quantum.briefing.tensions[0]") for x in out), out
    assert any("count verdict" in x for x in out)

    def boom(*a, **kw):
        raise RuntimeError("db down")
    monkeypatch.setattr(D.facade, "_fetchall_with_rollback", boom)
    with pytest.raises(RuntimeError):
        nr.narrative_preflight_blocking("quarterly", "Q4 2026")
    # The facade's own list call swallows errors and returns []; the
    # preflight must not depend on it.
    monkeypatch.setattr(D.facade, "list_extracted_events", lambda **kw: [], raising=False)
    with pytest.raises(RuntimeError):
        nr.narrative_preflight_blocking("quarterly", "Q4 2026")


# ── Markdown and Word exports (acceptance 6 and 8) ─────────────────────

def _docx_text(blob):
    from docx import Document
    d = Document(BytesIO(blob))
    parts = [p.text for p in d.paragraphs]
    for t in d.tables:
        for row in t.rows:
            parts.append(" | ".join(c.text for c in row.cells))
    return "\n".join(parts), d


def _items_with_drift():
    """The bundle with the old drift inputs left in, to prove they no longer print."""
    items, evs, cov = _bundle()
    a = items[0][0]
    a["summary"] = {"topic_briefing": {"lede": "Lede.", "headline": "Head"},
                    "baseline_correction": {"per_scenario": {"0": {"recomputed_consensus_pct": 20, "net_rate": 0.4,
                                                                   "label": "Above baseline"}}}}
    for v in a["scenario_verdicts"]:
        v["verdict_label"] = "Below baseline"
    return items, evs, cov


def test_acceptance_8_markdown_rows_match_shared_rows():
    from app.services.forecast_bundle_markdown import build_bundle_markdown
    items, evs, cov = _items_with_drift()
    md = build_bundle_markdown(items, period_label="Q4 2026", cadence="quarterly",
                               bundle_synthesis={"coverage": cov}, events_by_topic=evs).decode()
    for r in wes.scenario_rows(items, evs, cov):
        line = next(l for l in md.splitlines() if l.startswith(f"| {r['scenario']} |"))
        cells = [c.strip() for c in line.strip("|").split("|")]
        # "Counted from" names what the counts count (legacy rows: linked events).
        assert cells[2:7] == [r["label"], str(r["n_support"]), str(r["n_challenge"]), "Linked events",
                              r["coverage_short"]], line
        assert r["text"] in md
    assert not re.search(r"Consensus drift|Strengthening|Cooling|recomputed|Net rate", md), md
    # Acceptance 6: only the measured row says "of sources".
    assert MEASURED_SHARE.findall(md) and all(m.startswith("55%") for m in MEASURED_SHARE.findall(md))
    assert "65% (AI estimate)" in md and "AI estimate at forecast time: 65%" in md


def test_markdown_without_events_prints_no_counts():
    from app.services.forecast_bundle_markdown import build_bundle_markdown
    items, _evs, cov = _items_with_drift()
    md = build_bundle_markdown(items, period_label="Q4 2026", cadence="quarterly",
                               bundle_synthesis={"coverage": cov}).decode()
    assert "Scenario Evidence" not in md and "Consensus drift" not in md


def test_acceptance_8_docx_rows_match_shared_rows():
    from app.services.forecast_bundle_docx import build_bundle_docx
    import app.services.forecast_bundle_docx as fbd
    items, evs, cov = _items_with_drift()
    blob = build_bundle_docx(items, period_label="Q4 2026", cadence="quarterly", updates_only=False,
                             bundle_synthesis={"coverage": cov, "exec_summary": {"letter": "Dear reader."}},
                             events_by_topic=evs)
    text, doc = _docx_text(blob)
    rows = wes.scenario_rows(items, evs, cov)
    table_rows = {r.cells[0].text: [c.text for c in r.cells] for t in doc.tables for r in t.rows}
    for r in rows:
        assert table_rows[r["scenario"]] == [r["scenario"], r["short"], str(r["n_support"]), str(r["n_challenge"]),
                                             "Linked events", r["coverage_short"], r["basis_short"] or "—"]
    assert not re.search(r"Strengthening|Cooling|drift", text)
    assert [m for m in MEASURED_SHARE.findall(text)] == ["55% of sources"]
    assert not hasattr(fbd, "_render_topic_block") and not hasattr(fbd, "CUSTOMER_LABEL")


# ── methodology wording follows the coverage records ───────────────────

def test_search_method_text_claims_two_way_search_only_with_full_coverage():
    full = [{"coverage_status": "executed_with_limits"}, {"coverage_status": "incomplete"}]
    assert "For each scenario we wrote down" in wes.search_method_text(full)
    assert "ran for all 2 scenarios" in wes.search_method_text(full)
    # A "not run" record is not a search (19 Oct 2026 verifier).
    one_not_run = [{"coverage_status": "executed_with_limits"}, {"coverage_status": "not_run"}]
    assert "wrote down" not in wes.search_method_text(one_not_run)
    assert "1 of 2 scenarios" in wes.search_method_text(one_not_run)
    part = [{"coverage_status": "executed_with_limits"}, {"coverage_status": "not_recorded"}]
    assert "wrote down" not in wes.search_method_text(part) and "1 of 2" in wes.search_method_text(part)
    none = [{"coverage_status": "not_recorded"}]
    assert "No directed search" in wes.search_method_text(none)
    assert "wrote down" not in wes.search_method_text([])


def test_methodology_slide_and_html_say_no_search_without_coverage():
    from pptx import Presentation
    from app.services.forecast_bundle_pptx import build_bundle_pptx
    from app.services.forecast_bundle_html import build_bundle_html
    items, evs, _cov = _bundle()
    blob = build_bundle_pptx(items, period_label="Q4 2026", cadence="quarterly", events_by_topic=evs,
                             bundle_synthesis={})
    all_text = "\n".join(b for b, _n in _slide_texts(Presentation(BytesIO(blob))))
    assert "wrote down what would support" not in all_text
    assert "No directed search in both directions has run" in all_text
    page = build_bundle_html(items, period_label="Q4 2026", cadence="quarterly", events_by_topic=evs,
                             bundle_synthesis={}).decode()
    assert "wrote down what would support" not in page
    assert "No directed search in both directions has run" in page


# ── 19 Oct 2026 review round: locked displays, missed claims, exports ──

def _display_items(locked_keys):
    body = ("Ten confirming events for Hybrid Models Gain Traction, including Google providing access to 200 "
            "European researchers on 14 October and Rasayan Labs granting free platform use on 1 October, show "
            "incumbents favoring tiered access over unrestricted release while open-weight releases continue.")
    a = {"id": "a1", "topic": "Open Science", "scenario_verdicts": [], "summary_locked_keys": locked_keys,
         "summary": {"topic_briefing": {"tensions": [
             {"name": "T", "body": body,
              "display": "Twelve confirming events for Hybrid Models Gain Traction show tiered access."}]}}}
    return a


def _run_finish_displays(monkeypatch, locked_keys, fetch=None):
    import asyncio
    import copy
    from app.services import wiley_bundle_supervisor as sup
    import app.services.forecast_narrative as fnar
    a = _display_items(locked_keys)
    calls, persisted = [], []

    async def load(c, p):
        return [(copy.deepcopy(a), None, None)]

    async def agent(name, payload):
        calls.append(name)
        return {"items": [{"id": i["id"], "display": "Ten confirming events for Hybrid Models Gain Traction "
                                                     "show tiered access."} for i in payload.get("items", [])]}

    async def no_judge(*args, **kw):
        return []
    monkeypatch.setattr(sup, "_load_items_for_period", load)
    monkeypatch.setattr(sup, "_call_agent", agent)
    monkeypatch.setattr(nr, "judge", no_judge)
    monkeypatch.setattr(fnar, "_persist_summary_key", lambda db, aid, key, val: persisted.append((aid, key)))

    class F:
        def __init__(self):
            self.writes = []

        # The bundle row as _read_synthesis reads it (a strict query).
        def _fetchone_with_rollback(self, *a, **kw):
            return fetch() if fetch else {"locked_keys": []}

        def patch_topic_summary_field(self, **kw):
            self.writes.append(kw)

    class D:
        facade = F()
    ledger = {"Open Science": {"scenarios": [_scen("Hybrid Models Gain Traction", 10, 0)], "events": []}}
    db = D()
    out = asyncio.run(nr.finish_displays(db, "quarterly", "Q4 2026", {}, ledger, {}, passes=3))
    return out, calls, persisted, db.facade.writes


@pytest.mark.parametrize("locked_keys", [["topic_briefing"], ["topic_briefing.tensions[0].display"]])
def test_locked_display_with_error_is_never_rewritten_and_blocks(monkeypatch, locked_keys):
    out, calls, persisted, writes = _run_finish_displays(monkeypatch, locked_keys)
    assert "wiley_display_agent" not in calls and persisted == [] and writes == []
    errs = [f for f in out if f.get("severity") == "error"]
    assert errs and all(f["target"] == "Open Science.briefing.tensions[0].display" for f in errs)
    segs = nr._segments([(_display_items(locked_keys), None, None)], {}, [])
    blocking = nr._blocking_messages(errs, {s["target"]: s["path"] for s in segs if s.get("locked")})
    assert blocking and blocking[0].startswith("locked Open Science.briefing.tensions[0].display")


@pytest.mark.parametrize("fetch", [lambda: (_ for _ in ()).throw(RuntimeError("db down")), lambda: None])
def test_finish_displays_stops_when_locked_keys_cannot_be_read(monkeypatch, fetch):
    # A failed read must not look like "nothing is locked": no display is
    # rewritten or blanked.
    with pytest.raises(RuntimeError):
        _run_finish_displays(monkeypatch, [], fetch=fetch)


def test_unlocked_display_with_error_is_still_rewritten(monkeypatch):
    out, calls, persisted, _writes = _run_finish_displays(monkeypatch, [])
    assert "wiley_display_agent" in calls and persisted
    assert not [f for f in out if f.get("severity") == "error"]


def test_ensure_tension_displays_skips_a_locked_display(monkeypatch):
    import asyncio
    from app.services import wiley_bundle_supervisor as sup
    calls = []

    async def agent(name, payload):
        calls.append(payload)
        return {"items": []}
    monkeypatch.setattr(sup, "_call_agent", agent)
    a = _display_items(["topic_briefing.tensions[0]"])
    a["summary"]["topic_briefing"]["tensions"][0]["display"] = ""
    assert asyncio.run(sup.ensure_tension_displays(None, [(a, None, None)], problems={"Open Science|0": "x"})) == 0
    assert calls == []


QUANTUM = [_scen("NISQ Limitations Sustain Classical Infrastructure"), _scen("Quantum-Native Models Disrupt Industries"),
           _scen("Error Correction Unlocks Practical Applications"), _scen("Open Ecosystems vs. Proprietary Platforms", 0, 1),
           _scen("Logical Qubit Transition Reshapes Roadmaps", 7, 0)]
LIVE_LOCKED = [
    ("Quantum Advantage", QUANTUM, "Of 5 scenarios: 2 too early, 2 unconfirmed, 1 holding."),
    ("U.S. Federal R&D Pullback", [_scen("Collapse of Traditional Federal Research Infrastructure", 7, 1)],
     "Of 5 scenarios: 4 holding, 1 too early."),
    ("Patent Cliffs", [_scen("Revenue Concentration Risk", 10, 0)], "The patent cliff is materialising on schedule."),
    ("Open Science Transition", [_scen("Hybrid Models Gain Traction", 10, 0)], "The trajectory is on track."),
    ("Scientific Publishing", [_scen("Peer Review Systems Reaching Limits", 1, 0)],
     "The Informa options review, arXiv's submission cap, and the Edison Scientific–Springer Nature partnership "
     "confirm that trajectory is materialising."),
    ("Quantum Advantage", QUANTUM,
     "The DoE roadmap and Infleqtion's 30-logical-qubit demonstration confirm the Logical Qubit Transition "
     "scenario is on track, yet the Edinburgh algorithm counters the Quantum-Native Models scenario."),
    ("Patent Cliffs", [_scen("Ecosystem Business Models"), _scen("Geopolitical Portfolio Resilience")],
     "The two scenarios—Ecosystem Business Models and Geopolitical Portfolio Resilience—remain too early for "
     "direct confirmation."),
]


@pytest.mark.parametrize("topic, scen, text", LIVE_LOCKED)
def test_claim_gates_block_live_locked_q4_sentences(topic, scen, text):
    ledger = {topic: {"scenarios": scen, "events": [], "historical": [], "tail_risks": []}}
    f = [x for x in nr.preflight([_seg(text, topic)], ledger) if x.get("gate") == "claim" and x["severity"] == "error"]
    assert f, text


@pytest.mark.parametrize("text", [
    "Eleven events were judged to confirm the Credibility Crisis.",
    "Eleven of the period's events confirm the Credibility Crisis.",
    "The Credibility Crisis drew 11 confirmations.",
    "The Credibility Crisis now has 11 events in its favour.",
    "One of the events confirming the Credibility Crisis came from Nature.",
    "Attacks on Expertise & Peer Review recorded eleven events confirming the Credibility Crisis scenario.",
])
def test_event_count_clause_rule_passes_true_counts(text):
    scen = [_scen("Peer Review Systems Reaching Limits", 1, 0), _scen("Credibility Crisis", 11, 1)]
    assert nr._event_count_findings(_seg(text), scen) == [], text


def test_ai_estimate_wording_quotes_basis_pct_without_figure_error():
    ledger = {"Quantum": {"scenarios": [_scen("Quantum Advantage", 1, 0, "model_estimate", 65)], "events": []}}
    text = "Quantum Advantage started from an AI estimate of 65% at forecast time."
    checks = {f["check"] for f in nr.preflight([_seg(text)], ledger) if f["severity"] == "error"}
    assert "figure" not in checks and "measured share" not in checks, checks


def test_articles_analysed_says_n_of_m_for_a_sample():
    sampled = {"evidence_count": 300, "summary": {"evidence_pool_before_sampling": 2098}}
    full = {"evidence_count": 2098, "summary": {"full_window": True, "articles_in_window": 2098}}
    assert wes.articles_analysed_text(*wes.articles_analysed(sampled)) == "300 of 2,098 articles analysed"
    assert wes.articles_analysed_text(*wes.articles_analysed(full)) == "2,098 articles analysed"
    assert wes.articles_analysed_text(*wes.articles_analysed({"evidence_count": 146})) == "146 articles analysed"


def _snapshot_for(items, evs, cov):
    """The publication snapshot (M3) frozen from these inputs, with no
    verified assessment: every row prints its linked-event counts."""
    from app.services import wiley_publication as pub
    return pub.build_snapshot(cadence="quarterly", period_label="Q4 2026", items=items,
                              payload={"coverage": cov}, locked_keys=[], rows=wes.scenario_rows(items, evs, cov),
                              events_by_topic=evs, explorer_events=[], coverage=cov, assessments={},
                              evidence_hash="h", frozen_at="2026-10-19T00:00:00+00:00")


def _table_matches_rows(text_rows, items, evs, cov):
    for r in wes.scenario_rows(items, evs, cov):
        assert any(r["scenario"] in line and str(r["n_support"]) in line and str(r["n_challenge"]) in line
                   for line in text_rows), r["scenario"]


def test_word_export_prints_the_gated_events(monkeypatch):
    import asyncio
    import app.database as dbmod
    from app.services import wiley_delivery_service as wds
    items, evs, cov = _items_with_drift()

    class F:
        def get_forecast_bundle_synthesis(self, c, p):
            return {"payload": {"coverage": cov, "exec_summary": {"letter": "Dear reader."}}, "topics": ["Quantum"]}

        def get_forecast_bundle_review(self, c, p):
            return {}

    class D:
        facade = F()

    async def gates(c, p):
        return {"hash": "h"}, evs
    monkeypatch.setattr(dbmod, "get_database_instance", lambda: D())
    monkeypatch.setattr(wds, "require_all_gates", gates)
    monkeypatch.setattr(wds, "_period_label", lambda c, w: "Q4 2026")
    monkeypatch.setattr(wds, "_saved_brief_items", lambda db, synth: items)

    async def _snap(c, p, fp, **kw):
        return _snapshot_for(items, evs, cov), False
    monkeypatch.setattr(wds, "_publication_for_render", _snap)
    blob = asyncio.run(wds.generate_bundle_docx("quarterly"))[0]
    _text, doc = _docx_text(blob)
    rows = [" | ".join(c.text for c in r.cells) for t in doc.tables for r in t.rows]
    _table_matches_rows(rows, items, evs, cov)


def test_markdown_export_prints_the_gated_events(monkeypatch):
    """The Markdown is a view of the saved brief's snapshot, like the Word
    export: it runs no pipeline and clears no approval."""
    import asyncio
    import app.database as dbmod
    from app.services import wiley_delivery_service as wds
    items, evs, cov = _items_with_drift()

    class F:
        def get_forecast_bundle_synthesis(self, c, p):
            return {"payload": {"coverage": cov, "exec_summary": {"letter": "Dear reader."}}, "topics": ["Quantum"]}

        def get_forecast_bundle_review(self, c, p):
            return {}

    class D:
        facade = F()

    async def gates(c, p):
        return {"hash": "h"}, evs

    async def no_pipeline(*a, **kw):
        raise AssertionError("a Markdown download must not run the writers")
    monkeypatch.setattr(dbmod, "get_database_instance", lambda: D())
    monkeypatch.setattr(wds, "require_all_gates", gates)
    monkeypatch.setattr(wds, "_period_label", lambda c, w: "Q4 2026")
    monkeypatch.setattr(wds, "_saved_brief_items", lambda db, synth: items)
    monkeypatch.setattr(wds, "_run_synthesis_pipeline", no_pipeline)
    monkeypatch.setattr(wds, "clear_release_approval", lambda *a, **kw: pytest.fail("approval must stay"))

    async def _snap(c, p, fp, **kw):
        return _snapshot_for(items, evs, cov), False
    monkeypatch.setattr(wds, "_publication_for_render", _snap)
    md = asyncio.run(wds.generate_bundle_markdown("quarterly"))[0].decode()
    _table_matches_rows([l for l in md.splitlines() if l.startswith("| ")], items, evs, cov)


# ── 19 Oct 2026, second probe round: gaps in the claim gates ───────────
#
# On a fully locked or cached build these gates are the only check, so each
# sentence below must block in preflight (claim gate, error).

PROBE_LEDGER_SCEN = [_scen("Credibility Crisis", 11, 0, "model_estimate", 65), _scen("Quantum Advantage", 3, 0),
                     _scen("Peer Review Systems Reaching Limits", 1, 0),
                     _scen("AI-Powered Research Intelligence Emerging", 2, 0)]


def _claim_errors(seg, events=()):
    ledger = {seg["topic"]: {"scenarios": PROBE_LEDGER_SCEN, "events": list(events), "historical": [],
                             "tail_risks": []}}
    return [f for f in nr.preflight([seg], ledger) if f.get("gate") == "claim" and f["severity"] == "error"]


@pytest.mark.parametrize("text", [
    "Of the 14 events this quarter, 11 support the Credibility Crisis.",
    "Eleven events support the Credibility Crisis.",
    "Nine developments this quarter came from publishers.",
])
def test_count_backstop_passes_true_counts_and_totals(text):
    evs = [{"actor": f"A{i}"} for i in range(14)]
    assert [f for f in _claim_errors(_seg(text), evs) if f["check"] == "contradiction"] == [], text


def test_count_finding_text_reads_as_a_sentence():
    f = _claim_errors(_seg("With one confirming event, Quantum Advantage is holding."))
    assert f and all(not x["finding"].startswith("The sentence it ") for x in f), [x["finding"] for x in f]


# Scenario-level segments (key signals, imperative) are about their scenario
# by construction; a verdict word there is a verdict on it.

LIVE_IMPERATIVE = ("Lean into AI content partnerships by piloting commercial integrations with research intelligence "
                   "platforms, as Edison Scientific and Springer Nature's agreed partnership validates the emerging "
                   "business model")


def _verdict_seg(text, name):
    return {"target": f"Quantum.scenario[{name}].imperative", "topic": "Quantum", "kind": "verdict",
            "path": "strategic_imperative", "scenario_name": name, "scenario_idx": 0, "text": text}


@pytest.mark.parametrize("text, name", [
    ("Infleqtion demonstrated 30 entangled logical qubits on 25 September.", "Quantum Advantage"),
    ("Re-price urgency of quantum-native editorial investment given Edinburgh algorithm demonstrates classical "
     "computers running previously quantum-only simulations", "Quantum Advantage"),
    ("Monitor publisher AI licensing deals for pricing signals.", "AI-Powered Research Intelligence Emerging"),
])
def test_scenario_segments_pass_plain_signals(text, name):
    assert _claim_errors(_verdict_seg(text, name)) == [], text


# ── cross-cutting themes notes follow the evidence-slide rule ──────────

def test_cross_cutting_notes_hold_review_rows_and_say_n_of_m():
    from pptx import Presentation
    from pptx.util import Inches
    from app.services.forecast_pptx_export import _add_cross_cutting_themes_slide
    held = {**_event("Heldco", [("Quantum Advantage", "confirms")], "2026-10-30"), "requires_review": True}
    merged = {**_event("Mergedco", [("Quantum Advantage", "confirms")], "2026-10-29"), "merged_into": 7}
    unlinked = _event("Unlinkedco", [], "2026-10-28")
    rejected = {**_event("Rejectco", [], "2026-10-27"),
                "scenario_relevance": [{"scenario": "Quantum Advantage", "direction": "confirms", "rejected": True}]}
    good = [_event(f"Good{i}", [("Quantum Advantage", "confirms")], f"2026-10-{10 + i:02d}") for i in range(8)]
    prs = Presentation()
    prs.slide_width, prs.slide_height = Inches(10), Inches(5.625)
    _add_cross_cutting_themes_slide(prs, [{"lead": "Quantum moves", "body": "Quantum hardware advanced."}],
                                    events_by_topic={"Quantum": [held, merged, unlinked, rejected] + good})
    notes = _slide_texts(prs)[0][1]
    for bad in ("Heldco", "Mergedco", "Unlinkedco", "Rejectco"):
        assert bad not in notes, bad
    assert "Evidence, Quantum (showing 6 of 8 events, newest first)" in notes
    assert "Good7" in notes and "Good0" not in notes


def test_requires_review_row_appears_in_no_output_with_themes():
    from pptx import Presentation
    from app.services.forecast_bundle_pptx import build_bundle_pptx
    items, evs, cov = _bundle()
    held = {**_event("Heldco", [("Quantum Advantage", "confirms")]), "requires_review": True}
    evs = {"Quantum": evs["Quantum"] + [held]}
    themes = [{"lead": "Quantum pressure", "body": "Quantum events cluster around error correction."}]
    blob = build_bundle_pptx(items, period_label="Q4 2026", cadence="quarterly", events_by_topic=evs,
                             bundle_synthesis={"coverage": cov, "cross_cutting_themes": themes})
    slides = _slide_texts(Presentation(BytesIO(blob)))
    assert any("Evidence, Quantum" in n for _b, n in slides), "themes notes did not render"
    assert "Heldco" not in "\n".join(b + "\n" + n for b, n in slides)


# ── Markdown and Word read coverage from a row or a payload ────────────

def test_markdown_and_word_read_coverage_from_a_synthesis_row():
    from app.services.forecast_bundle_docx import build_bundle_docx
    from app.services.forecast_bundle_markdown import build_bundle_markdown
    items, evs, cov = _items_with_drift()
    row = {"cadence": "quarterly", "period_label": "Q4 2026",
           "payload": {"coverage": cov, "exec_summary": {"letter": "Dear reader."}}}
    md = build_bundle_markdown(items, period_label="Q4 2026", cadence="quarterly",
                               bundle_synthesis=row, events_by_topic=evs).decode()
    text, _doc = _docx_text(build_bundle_docx(items, period_label="Q4 2026", cadence="quarterly",
                                              updates_only=False, bundle_synthesis=row, events_by_topic=evs))
    for out in (md, text):
        assert "Searched, with limits" in out and "Search not run" in out


# ── live vs retrospective, and the search limits (acceptance 9) ────────

def test_search_method_text_reads_live_and_retrospective_from_records():
    def row(retro):
        return {"coverage_status": "executed_with_limits",
                "coverage": {"status": "executed_with_limits", "retrospective": retro}}
    assert "after the window closed (a retrospective search)" in wes.search_method_text([row(True), row(True)])
    live = wes.search_method_text([row(False), row(False)])
    assert "while the window was open (a live search)" in live and "retrospective" not in live
    mixed = wes.search_method_text([row(True), row(False)])
    assert "for 1 of 2 (a retrospective search)" in mixed and "the other 1 (a live search)" in mixed
    # An older record without the flag was a look back.
    assert "retrospective" in wes.search_method_text([{"coverage_status": "executed_with_limits"}])


def test_scenario_slide_notes_and_html_print_timing_and_limits(tmp_path):
    from app.services.forecast_bundle_html import _build_report_data
    cov_rec = {"status": "executed_with_limits", "retrospective": False,
               "label": "Live search: run while the window was open over articles published 2026-09-21 to 2026-10-19",
               "limits": ["screening: 2 of 9 admitted hits were not screened (Jev failed) and went to extraction unscreened"]}
    _body, notes = _scenario_slide(_verdict(0, "Quantum Advantage", 65, "model_estimate"),
                                   [_event("IBM", [("Quantum Advantage", "confirms")])], [], coverage=cov_rec)
    assert "Live search: run while the window was open" in notes
    assert "2 of 9 admitted hits were not screened" in notes
    items, evs, _cov = _bundle()
    cov = {"Quantum": {"Quantum Advantage": cov_rec}}
    data = _build_report_data(items, period_label="Q4 2026", cadence="quarterly", bundle_synthesis={},
                              events_by_topic=evs, data_quality_note="", coverage=cov)
    t = next(x for x in data["trends"] if x["scenario"] == "Quantum Advantage")
    assert t["search_timing"] == "live" and t["coverage_limits"] == cov_rec["limits"]
    assert t["coverage_label"].startswith("Live search")


def test_narrative_preflight_blocks_a_saved_topic_with_no_assessment(monkeypatch):
    from app.services import wiley_bundle_supervisor as sup
    from app.services import wiley_delivery_service as wds
    import app.database as dbmod

    class F:
        def get_forecast_bundle_synthesis(self, c, p):
            return {"payload": {}, "topics": ["Open Science Transition"], "locked_keys": []}

        # The review reads the brief through the query that raises.
        def _fetchone_with_rollback(self, sql, params=None, **kw):
            return self.get_forecast_bundle_synthesis(None, None)

        def _fetchall_with_rollback(self, sql, params=None, **kw):
            return []

    class D:
        facade = F()
    monkeypatch.setattr(dbmod, "get_database_instance", lambda: D())
    monkeypatch.setattr(sup, "latest_assessment_for_bundle_topic", lambda db, name: None)
    monkeypatch.setattr(wds, "_apply_overlay_display_names", lambda it: it)
    out = nr.narrative_preflight_blocking("quarterly", "Q4 2026")
    assert out == ["Open Science Transition: saved in the brief, but no assessment could be loaded for it, "
                   "so its prose was not checked"]


# ── 19 Oct 2026, M1: count-against-count verdicts, share and milestone
# wordings, tension names, the repair's event loader, methodology text ──


@pytest.mark.parametrize("text", [
    "Eleven supporting observations were collected for the Credibility Crisis, and none challenging.",
    "The Credibility Crisis has eleven supporting observations; the search for challenging ones ran with limits.",
    "IBM's new chip marks a step toward fault tolerance.",
    # Event-level comparisons and scores that are not a vote between the
    # two directions.
    "For the Credibility Crisis, retractions outnumber corrections.",
    "In the Credibility Crisis, retractions now exceed corrections by a wide margin.",
    "The vote was eleven to two in favour of the merger.",
    "The Credibility Crisis has eleven supporting observations and two challenging ones.",
    "Paper-mill output in 2026 was nearly six times the 2020 level, per the Credibility Crisis sources.",
    "IBM went from 2 to 11 logical qubits, an event for Quantum Advantage.",
    "The Credibility Crisis events ran 2025-2026.",
])
def test_count_against_count_passes_descriptions(text):
    assert _claim_errors(_seg(text)) == [], text


@pytest.mark.parametrize("text", [
    "At forecast time, two-thirds of sources expected the Credibility Crisis.",
    "A majority of sources expected the Credibility Crisis.",
    "Sources were 65% behind the Credibility Crisis.",
    "The Credibility Crisis began the quarter with 65% source support.",
    "The Credibility Crisis started at a 65% share of coverage.",
    "Media consensus put the Credibility Crisis at 65 percent.",
])
def test_measured_share_gate_catches_more_wordings(text):
    scen = [_scen("Credibility Crisis", 11, 0, "model_estimate", 65)]
    f = nr._measured_share_findings(_seg(text), scen)
    assert f and f[0]["check"] == "measured share", text


@pytest.mark.parametrize("text", [
    "Most analysts expected the merger to close in the third quarter.",
    "Retractions at Hindawi rose 65% in October.",
])
def test_measured_share_gate_still_passes_event_figures(text):
    scen = [_scen("Credibility Crisis", 11, 0, "model_estimate", 65)]
    assert nr._measured_share_findings(_seg(text), scen) == [], text


def test_measured_share_words_pass_with_a_measured_share():
    scen = [_scen("Funding Reset", 2, 0, "measured_source_share", 66)]
    assert nr._measured_share_findings(_seg("At forecast time, two-thirds of sources expected the Funding Reset."),
                                       scen) == []


def test_tension_names_are_reviewed_and_inherit_locks():
    summary = {"topic_briefing": {"tensions": [{"name": "Credibility Crisis Holding Firm", "body": "Plain body."},
                                               {"name": "Open questions", "body": "Plain body."}]}}
    a = {"topic": "Quantum", "id": "a1", "summary": summary,
         "summary_locked_keys": ["topic_briefing.tensions[0]"], "scenario_verdicts": []}
    segs = nr._segments([(a, None, None)], {}, [])
    names = {s["path"]: s for s in segs if s["path"].endswith(".name")}
    assert set(names) == {"topic_briefing.tensions[0].name", "topic_briefing.tensions[1].name"}
    assert names["topic_briefing.tensions[0].name"]["locked"] is True
    assert names["topic_briefing.tensions[1].name"]["locked"] is False
    assert _claim_errors(names["topic_briefing.tensions[0].name"])
    assert _claim_errors(names["topic_briefing.tensions[1].name"]) == []


def test_review_and_repair_stops_when_events_cannot_load(monkeypatch):
    import asyncio
    import app.database as dbmod
    from app.services import wiley_bundle_supervisor as sup

    class F:
        writes = []

        def get_forecast_bundle_synthesis(self, c, p):
            return {"payload": {}, "topics": ["Quantum"], "locked_keys": []}

        # The review reads the brief through the query that raises.
        def _fetchone_with_rollback(self, sql, params=None, **kw):
            return self.get_forecast_bundle_synthesis(None, None)

        def _fetchall_with_rollback(self, sql, params=None, **kw):
            raise RuntimeError("db down")

        # The old loader's path: swallows the error and returns nothing.
        def list_extracted_events(self, **kw):
            return []

        def patch_topic_summary_field(self, **kw):
            self.writes.append(kw)

    class D:
        facade = F()

    async def items(c, p):
        return _locked_items()

    async def no_agent(*a, **kw):
        raise AssertionError("no model call when events cannot load")
    monkeypatch.setattr(dbmod, "get_database_instance", lambda: D())
    monkeypatch.setattr(sup, "_load_items_for_period", items)
    from app.services import wiley_delivery_service as wds
    monkeypatch.setattr(sup, "latest_assessment_for_bundle_topic", lambda db, name: _locked_items()[0][0])
    monkeypatch.setattr(wds, "_apply_overlay_display_names", lambda it: it)
    monkeypatch.setattr(sup, "_organisation_context", lambda: {})
    monkeypatch.setattr(sup, "_call_agent", no_agent)
    with pytest.raises(RuntimeError, match="could not be loaded"):
        asyncio.run(nr.review_and_repair("quarterly", "Q4 2026"))
    assert D.facade.writes == []


def test_methodology_window_text_follows_the_protocol_as_of():
    one = [{"coverage_status": "executed_with_limits", "coverage": {"window": {"as_of": "2026-10-19"}}}]
    assert "to 2026-10-19, the as-of date in the search protocol" in wes.evidence_window_text(one)
    two = one + [{"coverage_status": "executed_with_limits", "window_as_of": "2026-10-12"}]
    assert "(2026-10-12 to 2026-10-19)" in wes.evidence_window_text(two)
    none = wes.evidence_window_text([{"coverage_status": "not_recorded"}])
    assert "No search protocol fixed" in none and "export" not in none


def test_methodology_appendix_says_searched_only_with_coverage():
    from pptx import Presentation
    from pptx.util import Inches
    from app.services.forecast_pptx_export import _add_methodology_appendix_slide

    def text(rows):
        prs = Presentation()
        prs.slide_width, prs.slide_height = Inches(10), Inches(5.625)
        _add_methodology_appendix_slide(prs, rows=rows)
        return _slide_texts(prs)[0][0]
    bare = text([])
    assert "how thoroughly we searched" not in bare and "export date" not in bare
    assert "No search protocol fixed" in bare and "No directed search" in bare
    rows = [{"coverage_status": "executed_with_limits",
             "coverage": {"status": "executed_with_limits", "window": {"start": "2026-09-21", "as_of": "2026-10-19"}}}]
    full = text(rows)
    assert "how thoroughly we searched" in full and "to 2026-10-19" in full and "export date" not in full


def test_bundle_methodology_reads_the_coverage_window(tmp_path):
    from pptx import Presentation
    from app.services.forecast_bundle_pptx import build_bundle_pptx
    from app.services.forecast_bundle_html import build_bundle_html
    items, evs, _cov = _bundle()
    cov = {"Quantum": {n: {"status": "executed_with_limits", "window": {"start": "2026-09-21", "as_of": "2026-10-19"}}
                       for n in ("Quantum Advantage", "Credibility Crisis", "Funding Reset")}}
    blob = build_bundle_pptx(items, period_label="Q4 2026", cadence="quarterly", events_by_topic=evs,
                             bundle_synthesis={"coverage": cov})
    deck = "\n".join(b for b, _n in _slide_texts(Presentation(BytesIO(blob))))
    assert "to 2026-10-19, the as-of date in the search protocol" in deck and "export date" not in deck
    page = build_bundle_html(items, period_label="Q4 2026", cadence="quarterly", events_by_topic=evs,
                             bundle_synthesis={"coverage": cov}).decode()
    assert "to 2026-10-19, the as-of date in the search protocol" in page
    assert "how thoroughly we searched" in page
    bare = build_bundle_html(items, period_label="Q4 2026", cadence="quarterly", events_by_topic=evs,
                             bundle_synthesis={}).decode()
    assert "how thoroughly we searched" not in bare and "No search protocol fixed" in bare


def test_whats_changed_empty_state_claims_no_absence():
    body = _wc_slide_text({})
    assert "No events are listed here" in body and "how far the search has run" in body
    assert "confirmed" not in body.lower() and "collected" not in body.lower()


def test_whats_changed_slide_says_why_an_unbuilt_list_is_empty():
    why = "no frozen evidence window for Q4 2026"
    body = _wc_slide_text({"skipped": why})
    assert f"This list was not built: {why}" in body and "No events are listed" not in body
    # Other blocks present, events empty: the card stays and says why.
    body = _wc_slide_text({"skipped": why, "emerging": ["Quantum: error-correction decoders"]})
    assert f"This list was not built: {why}" in body and "NEW ON THE WATCH" in body
    body = _wc_slide_text({"emerging": ["Quantum: error-correction decoders"]})
    assert "No events are listed here" in body


# ── 19 Oct 2026, M1 verifier round: scores, "not run" coverage, the HTML
# empty state, historical rows in the repair ──


NOT_RUN = {"coverage_status": "not_run", "coverage": {"status": "not_run", "retrospective": True}}
RAN = {"coverage_status": "executed_with_limits",
       "coverage": {"status": "executed_with_limits", "retrospective": True,
                    "window": {"start": "2026-09-21", "as_of": "2026-10-19"}}}


def test_search_method_text_does_not_claim_a_search_that_did_not_run():
    text = wes.search_method_text([NOT_RUN] * 3)
    assert "wrote down" not in text and "searched for both" not in text and "after the window closed" not in text
    assert "No directed search" in text and "not run for 3 of 3 scenarios" in text
    assert not wes.any_search_ran([NOT_RUN] * 3)
    mixed = wes.search_method_text([RAN, NOT_RUN, NOT_RUN])
    assert "wrote down" not in mixed and "ran for 1 of 3 scenarios" in mixed
    assert "not run for 2 of 3 scenarios" in mixed and "The other 2 rest on the articles" in mixed
    assert wes.any_search_ran([RAN, NOT_RUN])


def test_window_text_ignores_a_protocol_whose_search_did_not_run():
    not_run = {"coverage_status": "not_run", "coverage": {"status": "not_run", "window": {"as_of": "2026-10-12"}}}
    assert "No search protocol fixed" in wes.evidence_window_text([not_run])
    assert "(2026-" not in wes.evidence_window_text([RAN, not_run])
    assert "to 2026-10-19, the as-of date" in wes.evidence_window_text([RAN, not_run])


def _appendix_text(rows):
    from pptx import Presentation
    from pptx.util import Inches
    from app.services.forecast_pptx_export import _add_methodology_appendix_slide
    prs = Presentation()
    prs.slide_width, prs.slide_height = Inches(10), Inches(5.625)
    _add_methodology_appendix_slide(prs, rows=rows)
    return _slide_texts(prs)[0][0]


def test_methodology_appendix_with_no_search_run_claims_none():
    body = _appendix_text([NOT_RUN] * 3)
    assert "how thoroughly we searched" not in body and "searched for both" not in body
    assert "wrote down" not in body and "not run for 3 of 3 scenarios" in body
    mixed = _appendix_text([RAN, NOT_RUN, NOT_RUN])
    assert "how thoroughly we searched" in mixed and "wrote down" not in mixed
    assert "ran for 1 of 3 scenarios" in mixed and "not run for 2 of 3" in mixed


def _html_with_coverage(statuses):
    from app.services.forecast_bundle_html import build_bundle_html
    items, evs, _cov = _bundle()
    names = ("Quantum Advantage", "Credibility Crisis", "Funding Reset")
    cov = {"Quantum": {n: ({"status": st, "retrospective": True,
                            "window": {"start": "2026-09-21", "as_of": "2026-10-19"}})
                       for n, st in zip(names, statuses)}}
    return build_bundle_html(items, period_label="Q4 2026", cadence="quarterly", events_by_topic=evs,
                             bundle_synthesis={"coverage": cov}).decode()


def test_html_methodology_with_no_search_run_claims_none():
    page = _html_with_coverage(["not_run"] * 3)
    assert "how thoroughly we searched" not in page and "how far we searched" not in page
    assert "searched for both" not in page and "not run for 3 of 3 scenarios" in page
    assert "No search protocol fixed" in page
    mixed = _html_with_coverage(["executed_with_limits", "not_run", "not_run"])
    assert "how thoroughly we searched" in mixed and "how far we searched" in mixed
    assert "searched for both" not in mixed and "ran for 1 of 3 scenarios" in mixed


def test_html_whats_changed_empty_state_claims_no_absence():
    page = _html_with_coverage(["executed_with_limits"] * 3)
    assert "No changes recorded this period" not in page
    assert "No named events collected yet" not in page
    assert "No events are listed here; each scenario below shows how far the search has run." in page


@pytest.mark.skipif(not shutil.which("node"), reason="node not installed")
@pytest.mark.parametrize("wc, want, not_want", [
    ({"skipped": "no frozen evidence window"}, "This list was not built: no frozen evidence window", "No events are listed"),
    ({"skipped": "no frozen evidence window", "emerging": ["Quantum: decoders"]},
     "This list was not built: no frozen evidence window", "No events are listed"),
    ({"emerging": ["Quantum: decoders"]}, "No events are listed here", "not built"),
    ({"events": ["IBM announced Starling"], "events_total": 1}, "IBM announced Starling", "No events are listed"),
])
def test_html_whats_changed_says_why_events_are_missing(tmp_path, wc, want, not_want):
    from app.services.forecast_bundle_html import build_bundle_html
    items, evs, cov = _bundle()
    page = build_bundle_html(items, period_label="Q4 2026", cadence="quarterly", events_by_topic=evs,
                             bundle_synthesis={"coverage": cov, "whats_changed": wc}).decode()
    js = re.findall(r"<script>(.*?)</script>", page, re.S)[0]
    data = re.search(r'<script type="application/json" id="data">(.*?)</script>', page, re.S).group(1)
    (tmp_path / "page.js").write_text(js)
    (tmp_path / "data.json").write_text(data)
    (tmp_path / "run.js").write_text(r"""
const fs=require('fs'); const data=fs.readFileSync(process.argv[3],'utf8'); const els={};
function mk(id){return {id,innerHTML:'',textContent:'',style:{},className:'',children:[],value:'',title:'',
  classList:{add(){},remove(){}},appendChild(c){this.children.push(c);if(c.id)els[c.id]=c;},addEventListener(){}};}
global.document={getElementById(id){if(id==='data')return {textContent:data};if(id.startsWith('cell-'))return els[id]||null;
  return els[id]||(els[id]=mk(id));},createElement(){return mk('');},addEventListener(){}};
eval(fs.readFileSync(process.argv[2],'utf8'));
console.log(els.wcBlocks.innerHTML);
""")
    res = subprocess.run(["node", str(tmp_path / "run.js"), str(tmp_path / "page.js"), str(tmp_path / "data.json")],
                         capture_output=True, text=True, timeout=60)
    assert res.returncode == 0, res.stderr
    assert want in res.stdout and not_want not in res.stdout


def test_review_and_repair_stops_when_historical_rows_cannot_load(monkeypatch):
    import asyncio
    import app.database as dbmod
    from app.services import wiley_bundle_supervisor as sup

    class F:
        writes = []

        def get_forecast_bundle_synthesis(self, c, p):
            return {"payload": {}, "topics": ["Quantum"], "locked_keys": []}

        # The review reads the brief through the query that raises.
        def _fetchone_with_rollback(self, sql, params=None, **kw):
            return self.get_forecast_bundle_synthesis(None, None)

        # The included events load; the historical query fails.
        def _fetchall_with_rollback(self, sql, params=None, **kw):
            if "historical" in str(sql):
                raise RuntimeError("db down")
            return []

        # The old loader's path: swallows the error and returns nothing.
        def list_extracted_events(self, **kw):
            return []

        def patch_topic_summary_field(self, **kw):
            self.writes.append(kw)

    class D:
        facade = F()

    async def items(c, p):
        return _locked_items()

    async def no_agent(*a, **kw):
        raise AssertionError("no model call when historical rows cannot load")
    monkeypatch.setattr(dbmod, "get_database_instance", lambda: D())
    monkeypatch.setattr(sup, "_load_items_for_period", items)
    from app.services import wiley_delivery_service as wds
    monkeypatch.setattr(sup, "latest_assessment_for_bundle_topic", lambda db, name: _locked_items()[0][0])
    monkeypatch.setattr(wds, "_apply_overlay_display_names", lambda it: it)
    monkeypatch.setattr(sup, "_organisation_context", lambda: {})
    monkeypatch.setattr(sup, "_call_agent", no_agent)
    with pytest.raises(RuntimeError, match="could not be loaded"):
        asyncio.run(nr.review_and_repair("quarterly", "Q4 2026"))
    assert D.facade.writes == []
