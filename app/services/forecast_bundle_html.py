"""Self-contained interactive HTML renderer for the Wiley quarterly brief.

Produces ONE standalone .html file — all CSS + JS + data inlined, no external
requests — so it's emailable and archivable exactly like the PPTX/DOCX, but
explorable: an evidence grid (baseline band × evidence state) you click into
per-trend evidence ledgers, an events explorer with source links, and the exec
summary.

Same inputs as ``forecast_bundle_pptx.build_bundle_pptx``. Both read the same
rows from ``wiley_evidence_state.scenario_rows``, so the HTML and the deck show
the same counts and coverage states. Consumed by ``wiley_delivery_service.generate_bundle_html``
and ``GET /api/forecast/deliverables/bundle.html``.
"""
from __future__ import annotations

import html
import json
from typing import Optional

from app.compliance.ai_disclosure import (
    disclosure_footer_html as _ai_footer,
    html_meta_tags as _ai_meta,
)


def _esc(s) -> str:
    return html.escape(str(s) if s is not None else "")


def _magnitude(e) -> Optional[str]:
    # A snapshot stores a Decimal as a string; either reads as a number here.
    try:
        v = float(e.get("magnitude_value"))
    except (TypeError, ValueError):
        return None
    return f"{v:g} {e.get('magnitude_unit') or ''}".strip()


def _ev_dict(e):
    from app.services.wiley_evidence_state import evidence_label
    return {
        # The id the assessment's argument cites ("E412").
        "id": evidence_label(e),
        "actor": e.get("actor"), "action": e.get("action"),
        "subject": e.get("subject"),
        "magnitude": _magnitude(e),
        "date": (str(e.get("event_date"))[:10] if e.get("event_date") else None),
        "sources": e.get("source_urls") or [],
        "confidence": e.get("confidence"),
        "state": e.get("event_state"),
        "date_basis": e.get("date_basis"),
        # False for a report whose source text nobody checked; the page
        # labels it so (wiley_event_extraction.source_checked).
        "checked": _checked(e),
    }


def _checked(e) -> Optional[bool]:
    try:
        from app.services.wiley_event_extraction import source_checked
        return bool(source_checked(e))
    except Exception:  # noqa: BLE001
        return None


def safe_json_for_script(data) -> str:
    """JSON that cannot end its <script> element: every '<' becomes \\u003c,
    which JSON.parse reads back as '<'. Event text comes from scraped
    articles, so a '</script>' in it must not close the block."""
    return json.dumps(data, default=str).replace("<", "\\u003c")


def explorer_events(events_by_topic: dict) -> list:
    """The events explorer's list. A row held for review or merged into
    another is left out, the rule the evidence slides and What's Changed
    apply (held_for_review), and repeated rows show once. The publication
    snapshot computes this at freeze time; a render from the snapshot only
    reads it."""
    from app.services.wiley_event_extraction import held_for_review
    all_events = []
    seen = set()
    for topic, evs in (events_by_topic or {}).items():
        for e in evs:
            if held_for_review(e) or e.get("merged_into"):
                continue
            key = (e.get("actor"), e.get("action"), e.get("subject"), str(e.get("event_date")))
            if key in seen:
                continue
            seen.add(key)
            d = _ev_dict(e)
            d["topic"] = topic
            all_events.append(d)
    all_events.sort(key=lambda e: e.get("date") or "", reverse=True)
    return all_events


def _build_report_data(items, *, period_label, cadence, bundle_synthesis,
                       events_by_topic, data_quality_note, coverage=None, publication=None) -> dict:
    """Assemble the JSON the page renders from. One trend = one scenario.

    With ``publication`` (the frozen snapshot) the rows and the explorer
    events are read from it; nothing is counted or de-duplicated here."""
    from app.services.wiley_evidence_state import scenario_rows

    synth = bundle_synthesis or {}
    payload = synth.get("payload") or synth  # tolerate either shape
    events_by_topic = events_by_topic or {}
    if coverage is None:
        coverage = payload.get("coverage") or {}

    if publication is not None:
        from app.services.wiley_publication import frozen_rows
        rows = frozen_rows(publication)
    else:
        rows = scenario_rows(items, events_by_topic, coverage)
    trends = []
    for r in rows:
        trends.append({
            "topic": r["topic"],
            "scenario": r["scenario"],
            "horizon": r["horizon"],
            "basis_pct": r["basis_pct"],
            "basis_kind": r["basis_kind"],
            # Only a measured share says "N% of sources"; see basis_text.
            "basis_text": r["basis_text"],
            "basis_short": r["basis_short"],
            "primary_signal": r["deck_info"].get("primary_signal") or "",
            "n_support": r["n_support"],
            "n_challenge": r["n_challenge"],
            # What the chip's counts count; legacy rows count linked events.
            "counts_basis": r.get("counts_basis") or "linked_events",
            "counts_label": r.get("counts_label") or "Linked events",
            "state": r["state"],
            "label": r["label"],
            "text": r["text"],
            "coverage_status": r["coverage_status"],
            "coverage_short": r["coverage_short"],
            "search_timing": r["search_timing"],
            "coverage_label": r["coverage_label"],
            "coverage_limits": r["coverage_limits"],
            "window_as_of": (((r.get("coverage") or {}).get("window") or {}).get("as_of")
                             if isinstance((r.get("coverage") or {}).get("window"), dict) else None),
            # Every judged record, so a drawer that says "Supporting (10)"
            # lists ten (eleventh review, 17 Oct 2026: six of ten were
            # exported and the drawer counted the six).
            "supporting": [_ev_dict(e) for e in r["supporting"]],
            "challenging": [_ev_dict(e) for e in r["challenging"]],
            # Linked events whose source text nobody checked, listed apart.
            "supporting_unchecked": [_ev_dict(e) for e in r.get("supporting_unchecked") or []],
            "challenging_unchecked": [_ev_dict(e) for e in r.get("challenging_unchecked") or []],
        })

    # All deck-included events for the explorer.
    all_events = (list(publication.get("explorer_events") or []) if publication is not None
                  else explorer_events(events_by_topic))

    per_topic = []
    for assessment, _run, _prior in items:
        summary = assessment.get("summary") or {}
        briefing = summary.get("topic_briefing") or {}
        per_topic.append({
            "topic": assessment.get("topic") or "—",
            "headline": briefing.get("headline") or "",
            "lede": briefing.get("lede") or "",
            "recommendations": summary.get("strategic_recommendations") or [],
            "next_steps": summary.get("next_steps") or [],
        })

    return {
        "period_label": period_label,
        "cadence": cadence,
        "data_quality_note": data_quality_note or "",
        "exec_summary": (payload.get("exec_summary") or {}).get("letter") or "",
        "expert_commentary": payload.get("expert_commentary") or "",
        "strategic_overview": payload.get("strategic_overview") or "",
        "cross_cutting_themes": payload.get("cross_cutting_themes") or [],
        "decision_framework": payload.get("executive_decision_framework") or [],
        "whats_changed": payload.get("whats_changed") or {},
        "trends": trends,
        # With a publication the trend state is the verified assessment's
        # state, and the grid's columns follow it.
        "assessment_states": publication is not None,
        "events": all_events,
        "per_topic": per_topic,
    }


_CSS = """
:root{--navy:#0f172a;--ink:#1f2937;--muted:#64748b;--line:#e2e8f0;
--pink:#d6346c;--pink-d:#b11e57;--amber:#d97706;--green:#059669;--bg:#f8fafc;--card:#fff;}
*{box-sizing:border-box}body{margin:0;font:15px/1.55 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,Helvetica,Arial,sans-serif;color:var(--ink);background:var(--bg)}
a{color:var(--pink-d)}
header.brief{background:var(--navy);color:#fff;padding:28px 40px;border-bottom:4px solid var(--pink)}
header.brief .eyebrow{color:#f9a8c4;font-size:12px;font-weight:700;letter-spacing:.08em;text-transform:uppercase}
header.brief h1{margin:6px 0 2px;font-size:30px}
header.brief .sub{color:#cbd5e1;font-style:italic}
.gap{background:#fffbeb;border-left:4px solid var(--amber);color:#7c4a03;padding:10px 16px;margin:0;font-size:13px}
main{max-width:1100px;margin:0 auto;padding:28px 40px 80px}
section{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:22px 24px;margin:18px 0;box-shadow:0 1px 2px rgba(0,0,0,.03)}
h2{margin:0 0 4px;font-size:20px;color:var(--navy)}
.section-sub{color:var(--muted);font-size:13px;margin:0 0 16px}
/* evidence grid: rows are the baseline band at forecast time, columns the
   evidence state. Built by JS so the grid can't mis-place a trend. */
.matrix{display:grid;grid-template-columns:110px repeat(4,1fr);gap:8px;align-items:stretch}
.m-colhead{align-self:end;text-align:center;font-size:11px;font-weight:700;color:var(--muted);letter-spacing:.05em;text-transform:uppercase}
.rowlabel{font-weight:700;color:var(--muted);font-size:12px;display:flex;align-items:center;justify-content:center;text-align:center}
.cell{border:1px dashed var(--line);border-radius:10px;padding:10px;min-height:90px}
.chip{display:inline-block;margin:3px 4px 3px 0;padding:5px 10px;border-radius:16px;font-size:12.5px;cursor:pointer;border:1px solid var(--line);background:#fff;transition:.12s}
.chip:hover{border-color:var(--pink);box-shadow:0 1px 4px rgba(214,52,108,.2)}
.chip .dot{font-size:11px;margin-right:4px}
.chip.cov-not_run,.chip.cov-not_recorded,.chip.cov-incomplete{border-style:dashed}
/* ledger panel */
#ledger{position:fixed;top:0;right:0;width:min(520px,92vw);height:100vh;background:#fff;border-left:1px solid var(--line);box-shadow:-8px 0 24px rgba(0,0,0,.12);transform:translateX(100%);transition:.22s;overflow-y:auto;z-index:50}
#ledger.open{transform:none}
#ledger .lhead{background:var(--navy);color:#fff;padding:18px 22px;position:sticky;top:0}
#ledger .lhead .x{float:right;cursor:pointer;font-size:22px;line-height:1;opacity:.8}
#ledger .lbody{padding:18px 22px}
.basis{font-weight:700;color:var(--pink-d)}
.read{padding:10px 12px;border-radius:8px;font-weight:600;margin:12px 0;background:#f1f5f9;color:#334155}
.read.none{background:#f8fafc;color:#64748b}
.evgrp{margin:14px 0}.evgrp h5{margin:0 0 6px;font-size:12px;letter-spacing:.04em;text-transform:uppercase}
.evgrp.c h5{color:var(--green)}.evgrp.x h5{color:var(--pink-d)}
.ev{border-left:3px solid var(--line);padding:6px 10px;margin:6px 0;background:#fafafa;border-radius:0 6px 6px 0;font-size:13.5px}
.ev.c{border-color:var(--green)}.ev.x{border-color:var(--pink-d)}
.ev .meta{color:var(--muted);font-size:12px}
.overlay{position:fixed;inset:0;background:rgba(15,23,42,.3);opacity:0;pointer-events:none;transition:.2s;z-index:40}
.overlay.on{opacity:1;pointer-events:auto}
/* events explorer */
.filters{display:flex;gap:8px;flex-wrap:wrap;margin-bottom:12px}
.filters select,.filters input{padding:6px 10px;border:1px solid var(--line);border-radius:6px;font-size:13px}
.evrow{border-bottom:1px solid var(--line);padding:9px 0}
.evrow .t{font-weight:600}
.tag{display:inline-block;font-size:11px;padding:2px 7px;border-radius:10px;margin-left:6px}
.tag.conf{background:#ecfdf5;color:#065f46}.tag.ctr{background:#fef2f2;color:#991b1b}
.letter{white-space:pre-wrap;font-size:15.5px;line-height:1.7}
.theme{margin:12px 0}.theme .lead{font-weight:700;color:var(--navy)}
details.method{margin-top:18px}details.method summary{cursor:pointer;font-weight:600;color:var(--muted)}
.topic-block{border-top:1px solid var(--line);padding-top:14px;margin-top:14px}
.muted{color:var(--muted)} .small{font-size:12.5px}
/* print-only linear evidence list (built by JS, hidden on screen) */
.print-only{display:none}
.pcard{border:1px solid var(--line);border-radius:8px;padding:12px 14px;margin:10px 0}
.phead{font-weight:700;color:var(--navy)}
.pgrouphead{margin:16px 0 4px;font-size:13px;letter-spacing:.04em;text-transform:uppercase;color:var(--muted)}
/* ===== PRINT / PDF ===== An interactive screen layout (CSS-grid matrix +
   fixed click-drawer) shatters across page breaks, so for print we hide the
   interactive bits and show a linear, paginate-safe rendering with every
   ledger expanded inline (you can't click in a PDF). */
@media print{
  body{background:#fff;font-size:12px}
  header.brief{padding:14px 0;border-bottom:3px solid var(--pink)}
  header.brief h1{font-size:24px}
  main{max-width:none;margin:0;padding:0 6px}
  section{break-inside:avoid;box-shadow:none;border:none;border-bottom:1px solid var(--line);border-radius:0;padding:12px 0;margin:8px 0}
  #ledger,.overlay,.filters,.matrix,.screen-only{display:none !important}
  .print-only{display:block !important}
  .pcard,.evrow,.theme,.topic-block,.evgrp{break-inside:avoid}
  .letter{font-size:12.5px;line-height:1.5}
  a{color:#1f2937;text-decoration:none}
}
"""


def build_bundle_html(items, *, period_label, cadence, updates_only=False,
                      bundle_synthesis=None, eos_per_topic=None,
                      events_by_topic=None, data_quality_note=None,
                      review_findings=None, review_verdict=None, coverage=None, publication=None) -> bytes:
    data = _build_report_data(
        items, period_label=period_label, cadence=cadence,
        bundle_synthesis=bundle_synthesis, events_by_topic=events_by_topic,
        data_quality_note=data_quality_note, coverage=coverage, publication=publication,
    )
    # The scenario assessment register, server-rendered (no script), worded
    # exactly as the publication snapshot words it.
    register_html = ""
    if publication is not None:
        from app.services.wiley_publication import register_lines
        lines = register_lines(publication)
        if lines:
            register_html = ('<section id="register">\n    <h2>Scenario assessments</h2>\n'
                             '    <p class="section-sub">The verified assessment of each scenario. Counts describe '
                             'the evidence; they are not verdicts.</p>\n'
                             + "".join(f'    <p class="register">{_esc(ln)}</p>\n' for ln in lines)
                             + '  </section>')
        # Every evidence id the register cites, resolved to its event.
        from app.services.wiley_evidence_state import evidence_index_lines
        index = evidence_index_lines(publication)
        if index:
            register_html += ('\n  <section id="evidence-index">\n    <h2>Evidence index</h2>\n'
                              '    <p class="section-sub">Each evidence id the assessments cite, with its event, '
                              'date, source and passage.</p>\n'
                              + "".join(f'    <p class="evidx">{_esc(ln)}</p>\n' for ln in index)
                              + '  </section>')
    data_json = safe_json_for_script(data)
    # The search sentence follows the coverage records, as on the deck.
    from app.services.wiley_evidence_state import any_search_ran, evidence_window_text, search_method_text
    search_text = search_method_text(data.get("trends") or [])
    # "How thoroughly we searched" needs a search that ran; a "not run"
    # record is not one (19 Oct 2026).
    ran = any_search_ran(data.get("trends") or [])
    searched_text = "how thoroughly we searched" if ran else "whether a search was run"
    sub_text = ("What has been observed for each scenario since the forecast, and how far we searched."
                if ran else "What has been observed for each scenario since the forecast.")
    window_text = evidence_window_text(data.get("trends") or [])

    gap_html = (f'<p class="gap">{_esc(data["data_quality_note"])}</p>'
                if data["data_quality_note"] else "")

    cadence_label = {"monthly": "Monthly", "quarterly": "Quarterly",
                     "all": "Strategic"}.get(cadence, "")

    page = f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
{_ai_meta()}
<title>Wiley {cadence_label} Foresight Update — {_esc(period_label)}</title>
<style>{_CSS}</style></head>
<body>
<header class="brief">
  <div class="eyebrow">Wiley Horizons · Foresight{(" · What's changed" if updates_only else "")}</div>
  <h1>{cadence_label} Foresight Update — {_esc(period_label)}</h1>
  <div class="sub">{sub_text} Produced by AunooAI.</div>
</header>
{gap_html}
<main>
  <section id="exec">
    <h2>Executive summary</h2>
    <div class="letter" id="execLetter"></div>
  </section>

  <section id="expert" style="display:none">
    <h2>Expert view — emerging themes</h2>
    <div class="letter" id="expertCommentary"></div>
  </section>

  <section id="calib">
    <h2>Evidence by scenario</h2>
    <p class="section-sub"><span class="screen-only">Each scenario placed by its baseline at forecast time (rows) and the evidence collected since (columns). Click any scenario for its evidence ledger.</span><span class="print-only">Scenarios grouped by the evidence collected since the forecast. Each ledger is expanded below.</span> Counts describe what was found; they are not verdicts. A dashed chip means the search for that scenario has not run, is incomplete, or has no coverage record.</p>
    <div class="matrix screen-only" id="matrix"></div>
    <p class="section-sub screen-only small">The baseline is an AI estimate made at forecast time unless the ledger marks it as a measured share of sources. Rows group scenarios by that figure (60% or more, 41–59%, 40% or less, none) for reading only; a row is not a finding.</p>
    <div class="print-only" id="printCalib"></div>
  </section>

  {register_html}

  <section id="whatschanged">
    <h2>What's changed</h2>
    <p class="section-sub">Named events this period, plus scenario drift, new themes, and where press attention moved.</p>
    <div id="wcBlocks"></div>
  </section>

  <section id="overview">
    <h2>Strategic overview</h2>
    <div class="letter" id="ovText"></div>
  </section>

  <section id="themes">
    <h2>Cross-cutting themes</h2>
    <div id="themeList"></div>
  </section>

  <section id="decisions">
    <h2>Executive decision framework</h2>
    <div id="decList"></div>
  </section>

  <section id="topics">
    <h2>By topic</h2>
    <div id="topicList"></div>
  </section>

  <section id="events">
    <h2>Events explorer</h2>
    <div class="filters screen-only">
      <select id="fTopic"><option value="">All topics</option></select>
      <input id="fText" placeholder="filter text…" size="20">
      <span class="muted small" id="evCount"></span>
    </div>
    <div id="evList"></div>
  </section>

  <details class="method"><summary>How this brief is made (methodology)</summary>
    <p class="small muted">We describe the evidence; we do not score the forecast. Each tracked scenario is a
    claim. Since the forecast we collect named real-world events that support it or challenge it, and we
    report how many of each, which ones, and {searched_text}. We never net one direction against
    the other, and a count of events is not a verdict or a probability.</p>
    <p class="small muted">{_esc(search_text)} No observations under incomplete coverage says
    nothing either way. {_esc(window_text)}</p>
    <p class="small muted">The baseline percentage is an AI estimate made at forecast time unless it is marked
    as a measured share of sources. Articles pass a coarse machine relevance filter, events are de-duplicated
    and linked to the scenarios they bear on, and AI-slop is stripped from the prose.</p>
  </details>
</main>

<div class="overlay" id="overlay" onclick="closeLedger()"></div>
<aside id="ledger"><div class="lhead"><span class="x" onclick="closeLedger()">&times;</span>
  <div id="ledgerHead"></div></div><div class="lbody" id="ledgerBody"></div></aside>

<script type="application/json" id="data">{data_json}</script>
<script>
const D = JSON.parse(document.getElementById('data').textContent);

function el(tag, cls, html){{const e=document.createElement(tag); if(cls)e.className=cls; if(html!=null)e.innerHTML=html; return e;}}
function esc(s){{return (s==null?'':String(s)).replace(/[&<>"']/g,c=>({{'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}}[c]));}}
// Only http(s) links; anything else (javascript:, data:) is not linked.
function safeUrl(u){{const s=String(u==null?'':u).trim(); return /^https?:\\/\\//i.test(s)?s:'';}}
function srcLink(e,pre){{const u=(e.sources&&e.sources.length)?safeUrl(e.sources[0]):''; return u?pre+'<a href="'+esc(u)+'" target="_blank" rel="noopener">source</a>':'';}}
function uncTag(e){{return e.checked===false?' <span class="muted small">(reported, source text not checked)</span>':'';}}

// exec summary + overview (render **bold** markers)
function md(s){{return esc(s).replace(/\\*\\*(.+?)\\*\\*/g,'<strong>$1</strong>');}}
document.getElementById('execLetter').innerHTML = md(D.exec_summary || '(no summary)');
if((D.expert_commentary||'').trim()){{
  document.getElementById('expert').style.display='';
  document.getElementById('expertCommentary').innerHTML =
    (D.expert_commentary||'').split(/\\n\\s*\\n/).map(p=>'<p>'+md(p)+'</p>').join('');
}}
document.getElementById('ovText').innerHTML = md(D.strategic_overview || '');

// evidence grid: rows are the baseline band at forecast time (60% or more,
// 41-59%, 40% or less, none), columns the evidence state. Placement only;
// the grid makes no claim about whether a scenario is right.
const ROWS=[['hi','Baseline<br>60%+'],['mid','Baseline<br>41–59%'],['lo','Baseline<br>40% or less'],['na','No<br>baseline']];
const COLS=D.assessment_states
  ? [['ready','Assessment ready'],['qualified','Assessment qualified'],['blocked','Assessment blocked'],['stale','Assessment out of date'],['missing','No verified assessment']]
  : [['none','None collected'],['supporting','Supporting only'],['challenging','Challenging only'],['both','Both ways']];
function bandOf(t){{ const b=t.basis_pct; if(b==null||t.basis_text==null) return 'na'; return b>=60?'hi':(b<=40?'lo':'mid'); }}
(function(){{
  const m=document.getElementById('matrix'); if(!m) return;
  m.style.gridTemplateColumns='110px repeat('+COLS.length+',1fr)';
  m.appendChild(el('div',''));
  COLS.forEach(([k,l])=>m.appendChild(el('div','m-colhead',esc(l))));
  ROWS.forEach(([rk,rl])=>{{
    m.appendChild(el('div','rowlabel',rl));
    COLS.forEach(([ck])=>{{ const c=el('div','cell'); c.id='cell-'+rk+'-'+ck; m.appendChild(c); }});
  }});
}})();
function dlab(e){{ return e.date_basis==='article' ? 'reported ' : e.date_basis==='inferred' ? 'inferred ' : e.date_basis==='stated' ? '' : 'date basis unknown · '; }}
D.trends.forEach((t,i)=>{{
  const c=document.getElementById('cell-'+bandOf(t)+'-'+t.state); if(!c)return;
  const chip=el('span','chip st-'+t.state+' cov-'+t.coverage_status,esc(t.scenario)+' <span class="muted small">('+t.n_support+'/'+t.n_challenge+')</span>');
  chip.title=t.topic+' — '+t.text+' ('+t.counts_label+': '+t.n_support+' supporting, '+t.n_challenge+' challenging)'; chip.onclick=()=>openLedger(i);
  c.appendChild(chip);
}});

// ledger drawer
function openLedger(i){{
  const t=D.trends[i];
  document.getElementById('ledgerHead').innerHTML='<div style="font-size:12px;color:#f9a8c4">'+esc(t.topic)+(t.horizon?' · '+t.horizon:'')+'</div><div style="font-size:19px;font-weight:700;margin-top:3px">'+esc(t.scenario)+'</div>';
  let h='';
  if(t.basis_text) h+='<p><span class="basis">Baseline:</span> '+esc(t.basis_text)+'.</p>';
  if(t.primary_signal) h+='<p class="small muted">Outlier watch: '+esc(t.primary_signal)+'</p>';
  h+='<div class="read '+t.state+'">'+esc(t.text)+'</div>';
  h+='<p class="small muted">Search coverage: '+esc(t.coverage_short)+'.'+(t.coverage_label?' '+esc(t.coverage_label)+'.':'')+'</p>';
  h+='<p class="small muted">'+esc(t.counts_label)+': '+t.n_support+' supporting, '+t.n_challenge+' challenging.</p>';
  h+=limitsList(t);
  // The lists are linked events; the chip can count the evidence pack.
  h+=evGroup('Linked supporting events', t.supporting, 'c', (t.supporting_unchecked||[]).length);
  h+=evGroup('Linked challenging events', t.challenging, 'x', (t.challenging_unchecked||[]).length);
  if((t.supporting_unchecked||[]).length) h+=evGroup('Supporting reports, source text not checked', t.supporting_unchecked, 'c');
  if((t.challenging_unchecked||[]).length) h+=evGroup('Challenging reports, source text not checked', t.challenging_unchecked, 'x');
  document.getElementById('ledgerBody').innerHTML=h;
  document.getElementById('ledger').classList.add('open');
  document.getElementById('overlay').classList.add('on');
}}
function limitsList(t){{
  const l=t.coverage_limits||[]; if(!l.length) return '';
  return '<div class="small muted">Search limits:<ul>'+l.map(x=>'<li>'+esc(x)+'</li>').join('')+'</ul></div>';
}}
function evGroup(title, evs, k, nUnchecked){{
  let h='<div class="evgrp '+k+'"><h5>'+title+' ('+evs.length+')</h5>';
  // Never "none" while unchecked reports exist; they are listed below.
  if(!evs.length) h+='<div class="small muted">'+(nUnchecked?'None source-checked; '+nUnchecked+' reported, source text not checked (listed below).':'None this cycle.')+'</div>';
  evs.forEach(e=>{{
    const mag=e.magnitude?' ('+esc(e.magnitude)+')':''; const dt=e.date?' — '+dlab(e)+esc(e.date):' — date basis unknown';
    const src=srcLink(e,' ');
    h+='<div class="ev '+k+'">'+(e.id?'<b>'+esc(e.id)+'</b> ':'')+esc(e.actor)+' '+esc(e.action)+' '+esc(e.subject)+mag+'<div class="meta">'+dt+src+'</div></div>';
  }});
  return h+'</div>';
}}
function closeLedger(){{document.getElementById('ledger').classList.remove('open');document.getElementById('overlay').classList.remove('on');}}
document.addEventListener('keydown',e=>{{if(e.key==='Escape')closeLedger();}});

// print-only linear list: every ledger expanded inline, grouped by evidence
// state. (Interactive grid + drawer are hidden in print.)
(function(){{
  const order=D.assessment_states ? COLS
    : [['challenging','Challenging observations only'],['both','Observations both ways'],
       ['supporting','Supporting observations only'],['none','No observations collected']];
  const byState={{}}; D.trends.forEach(t=>{{(byState[t.state]=byState[t.state]||[]).push(t);}});
  let h='';
  order.forEach(([st,label])=>{{
    const ts=byState[st]; if(!ts||!ts.length)return;
    h+='<div class="pgrouphead">'+esc(label)+' ('+ts.length+' of '+D.trends.length+')</div>';
    ts.forEach(t=>{{
      h+='<div class="pcard"><div class="phead">'+esc(t.scenario)+' <span class="muted small">· '+esc(t.topic)+(t.horizon?' · '+t.horizon:'')+'</span></div>';
      if(t.basis_text) h+='<div class="small"><span class="basis">Baseline:</span> '+esc(t.basis_text)+'.</div>';
      h+='<div class="small" style="margin:4px 0 6px"><em>'+esc(t.text)+'</em></div>';
      if(t.coverage_label) h+='<div class="small muted">'+esc(t.coverage_label)+'.</div>';
      h+=limitsList(t);
      const us=(t.supporting_unchecked||[]), uc=(t.challenging_unchecked||[]);
      if(t.supporting.length||t.challenging.length||us.length||uc.length){{
        h+=evGroup('Linked supporting events', t.supporting, 'c', us.length)+evGroup('Linked challenging events', t.challenging, 'x', uc.length);
        if(us.length) h+=evGroup('Supporting reports, source text not checked', us, 'c');
        if(uc.length) h+=evGroup('Challenging reports, source text not checked', uc, 'x');
      }}
      h+='</div>';
    }});
  }});
  document.getElementById('printCalib').innerHTML=h;
}})();

// what's changed
(function(){{
  const wc=D.whats_changed||{{}}; const map=[['events','Named events this period'],['scenario_drift','Scenarios that moved'],['emerging','New on the watch'],['coverage_shifts','Where press attention shifted']];
  let h=''; map.forEach(([k,lbl])=>{{const arr=wc[k]||[]; if(!arr.length)return;
    // "N of M": events_total is the eligible count; the list keeps the top lines.
    const tot=(k==='events')?Math.max(Number(wc.events_total)||0,arr.length):arr.length;
    const cut=tot>arr.length?' <span class="muted small">(showing '+arr.length+' of '+tot+' named events)</span>':'';
    h+='<div class="evgrp"><h5>'+lbl+cut+'</h5><ul style="margin:4px 0 0;padding-left:20px">'+arr.map(x=>'<li>'+esc(x)+'</li>').join('')+'</ul></div>';}});
  // An empty events list says why: not built (with the reason), or simply not listed.
  if(!(wc.events||[]).length){{
    const why=wc.skipped?'This list was not built: '+esc(String(wc.skipped)):'No events are listed here; each scenario below shows how far the search has run.';
    h='<p class="muted small">'+why+'</p>'+h;
  }}
  document.getElementById('wcBlocks').innerHTML = h;
}})();

// events explorer
const fTopic=document.getElementById('fTopic'),fDir=document.getElementById('fDir'),fText=document.getElementById('fText');
[...new Set(D.events.map(e=>e.topic))].forEach(t=>{{const o=el('option');o.value=t;o.textContent=t;fTopic.appendChild(o);}});
function renderEvents(){{
  const q=(fText.value||'').toLowerCase(), tp=fTopic.value;
  const rows=D.events.filter(e=>(!tp||e.topic===tp)&&(!q||((e.id||'')+' '+e.actor+' '+e.action+' '+e.subject).toLowerCase().includes(q)));
  document.getElementById('evCount').textContent=rows.length+' events';
  document.getElementById('evList').innerHTML=rows.map(e=>{{
    const mag=e.magnitude?' ('+esc(e.magnitude)+')':''; const dt=e.date?'<span class="muted small"> · '+dlab(e)+esc(e.date)+'</span>':'<span class="muted small"> · date basis unknown</span>';
    const src=srcLink(e,' · ');
    return '<div class="evrow"><span class="t">'+(e.id?esc(e.id)+' ':'')+esc(e.actor)+' '+esc(e.action)+' '+esc(e.subject)+'</span>'+mag+dt+uncTag(e)+'<span class="muted small"> · '+esc(e.topic)+src+'</span></div>';
  }}).join('') || '<p class="muted small">No matching events.</p>';
}}
[fTopic,fText].forEach(x=>x.addEventListener('input',renderEvents)); renderEvents();

// themes / decisions / topics
document.getElementById('themeList').innerHTML=(D.cross_cutting_themes||[]).map(t=>'<div class="theme"><span class="lead">'+esc(t.lead||t.name||'')+'</span> '+esc(t.body||'')+'</div>').join('')||'<p class="muted small">—</p>';
document.getElementById('decList').innerHTML=(D.decision_framework||[]).map(t=>'<div class="theme"><span class="lead">'+esc(t.headline||t.name||'')+'</span> '+esc(t.body||'')+'</div>').join('')||'<p class="muted small">—</p>';
document.getElementById('topicList').innerHTML=(D.per_topic||[]).map(t=>{{
  let h='<div class="topic-block"><h3 style="margin:0 0 2px">'+esc(t.topic)+'</h3>';
  if(t.headline)h+='<div class="muted small" style="margin-bottom:6px">'+esc(t.headline)+'</div>';
  if(t.lede)h+='<p>'+esc(t.lede)+'</p>';
  if((t.recommendations||[]).length){{
    h+='<div class="small"><strong>Strategic recommendations:</strong><ul style="margin:4px 0;padding-left:20px">';
    h+=t.recommendations.slice(0,4).map(r=>{{
      if(typeof r==='string') return '<li>'+esc(r)+'</li>';
      const head=esc(r.headline||r.body||r.recommendation||'');
      const hz=r.horizon?' <span class="muted">('+esc(r.horizon)+')</span>':'';
      const why=r.rationale?'<div class="muted" style="margin:2px 0 6px">'+esc(r.rationale)+'</div>':'';
      return '<li><strong>'+head+'</strong>'+hz+why+'</li>';
    }}).join('');
    h+='</ul></div>';
  }}
  if((t.next_steps||[]).length){{
    h+='<div class="small"><strong>Next steps:</strong><ul style="margin:4px 0;padding-left:20px">';
    h+=t.next_steps.slice(0,4).map(s=>{{
      if(typeof s==='string') return '<li>'+esc(s)+'</li>';
      const cat=s.category?'<span class="muted">'+esc(s.category)+': </span>':'';
      return '<li>'+cat+esc(s.action||s.body||'')+'</li>';
    }}).join('');
    h+='</ul></div>';
  }}
  return h+'</div>';
}}).join('');
</script>
{_ai_footer()}
</body></html>"""
    return page.encode("utf-8")
