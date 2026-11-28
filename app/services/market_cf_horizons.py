"""The horizons page in the Cyber Futurists design (aisocnews.com). Tailwind scans this file for class names.

A port of the designer's ``src/pages/three-horizons/[...run].astro`` with ``HorizonsChart.astro``,
``ForesightCard.astro`` and ``ScenarioCard.astro``, drawn from the run's data (scenarios, executive summary
cards, cited articles), never from the old report's HTML. The rules of the old report
(``horizons_html.build_horizons_html``) still hold and are imported from it, not copied: where a scenario sits
on the chart and on which curve, the year axis, the horizon descriptions. From ``html_report_common`` come the
scrub of invented consensus figures, the split of grouped citations and the clean-up of article references.
``public`` leaves out the "Your window" box, as ``render_executive_summary_cards`` does.
"""
from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple

from app.services import market_brand
from app.services.horizons_html import (
    _AXIS_SPAN_YEARS, _H1_CURVE_PATH, _H1_DESC, _H2_CURVE_PATH, _H2_DESC, _H3_CURVE_PATH, _H3_DESC,
    _axis_base_year, _parse_timeframe, _scenario_position,
)
from app.services.html_report_common import clean_article_ref, scrub_invented_consensus, split_citation_groups
from app.services.market_cf import (
    CHEVRON, chip, document, empty, esc, footer, hero, lite_ctx, navbar, panel, rebase_links, tab_links, _attr,
)

HORIZONS = ("h1", "h2", "h3")
#: Horizon colours from the Figma Chips palette (designer's horizonTone): H1 blue, H2 plum, H3 green.
TONE = {"h1": "blue", "h2": "plum", "h3": "green"}
BG = {"h1": "bg-chip-blue", "h2": "bg-chip-plum", "h3": "bg-chip-green"}
STROKE = {"h1": "stroke-chip-blue", "h2": "stroke-chip-plum", "h3": "stroke-chip-green"}
CURVES = {"h1": _H1_CURVE_PATH, "h2": _H2_CURVE_PATH, "h3": _H3_CURVE_PATH}
#: (legend name, legend description, column label, column subtitle), the old report's words.
NAMES = {"h1": ("Current", _H1_DESC, "Current", "Declining Systems"),
         "h2": ("Transition", _H2_DESC, "Transition", "Emerging Innovations"),
         "h3": ("Future", _H3_DESC, "Future", "Emerging Vision")}
CHART_INTRO = ("Visualising the transition from current systems (H1) through emerging innovations (H2) "
               "to future visions (H3).")
SHOW_REFS = 10
LABEL = "text-caption text-primary/70"
CITE = "rounded-button font-medium underline-offset-4 hover:underline focus-visible:focus-ring"
NEW_TAB = ' target="_blank" rel="noopener noreferrer"'
SR_NEW_TAB = '<span class="sr-only"> (opens in a new tab)</span>'

#: A citation without a web address jumps to its line in the references; if that line is folded away, open the fold.
_JS = r"""
document.addEventListener('click',function(e){var a=e.target.closest&&e.target.closest('a[href^="#ref-"]');if(!a)return;
var t=document.getElementById(a.getAttribute('href').slice(1));if(!t)return;var d=t.closest('details');if(d)d.open=true;});
"""


# ---------------------------------------------------------------------------
# Text
# ---------------------------------------------------------------------------

_CITATION = re.compile(r"\[(\d{1,3})\]")
_WORD = re.compile(r"[A-Za-z][A-Za-z0-9']*")
_WORD_IN_TEXT = re.compile(r"([.!?:·—]\s+|^)?([A-Za-z][A-Za-z0-9']*)")


def _dicts(rows: Any) -> List[Dict[str, Any]]:
    return [r for r in (rows or []) if isinstance(r, dict)]


def _cites(value: Any, articles: List[Dict[str, Any]]) -> str:
    """Escaped text with each ``[N]`` linked to the cited article (new tab), or to its line in the references
    when the article has no web address. The old report's ``esc_cites`` with the designer's link style."""
    text_ = split_citation_groups(esc(value))
    if "[" not in text_:
        return text_

    def link(m: "re.Match[str]") -> str:
        n = int(m.group(1))
        href = ""
        if 1 <= n <= len(articles):
            entry = articles[n - 1] or {}
            href = str(entry.get("uri") or entry.get("url") or "").strip()
        if href.startswith("http"):
            return f'<a href="{_attr(href)}"{NEW_TAB} class="{CITE}">[{n}]{SR_NEW_TAB}</a>'
        return f'<a href="#ref-{n}" class="{CITE}">[{n}]</a>'
    return _CITATION.sub(link, text_)


def _case_form(corpus: str) -> Callable[[str], str]:
    """How each word is written in the page's running text (SOC, SOAR, CrowdStrike…), for turning a title the
    model wrote in capitals into sentence case. The designer's rule (scripts/snapshot-horizons.mjs): words that
    start a sentence are not counted, since their capital says nothing about the word."""
    forms: Dict[str, Dict[str, int]] = {}
    for m in _WORD_IN_TEXT.finditer(corpus):
        if m.group(1) is not None:
            continue
        word = m.group(2)
        seen = forms.setdefault(word.lower(), {})
        seen[word] = seen.get(word, 0) + 1

    def form(word: str) -> str:
        seen = forms.get(word.lower())
        if not seen or word.lower() in seen:
            return word.lower()
        return max(seen.items(), key=lambda kv: kv[1])[0]
    return form


def _sentence(text_: str, form: Callable[[str], str]) -> str:
    """ALL CAPS → sentence case; text that already has a lower-case letter is left as written."""
    if not text_ or re.search(r"[a-z]", text_):
        return text_ or ""
    out = []
    for part in re.split(r"(\s*·\s*)", text_):
        if re.fullmatch(r"\s*·\s*", part):
            out.append(part)
            continue
        first = [True]

        def word(m: "re.Match[str]") -> str:
            w = form(m.group(0))
            if first[0]:
                w = w[:1].upper() + w[1:]
                first[0] = False
            return w
        out.append(_WORD.sub(word, part))
    return "".join(out)


def _horizon(value: Any) -> str:
    return str(value or "h1").lower()


def _chip(text_: str, horizon: str, *, narrow: bool = False) -> str:
    """Chip.astro in a horizon's colour; ``narrow`` is the 8px-sided chip for the H1/H2/H3 tags."""
    if not narrow:
        return chip(text_, TONE.get(horizon, "other"))
    fill = BG.get(horizon, "bg-chip-other")
    return ('<span class="inline-flex items-center gap-1 rounded-nav py-1.5 text-body text-primary '
            f'md:whitespace-nowrap {fill} px-2">{esc(text_)}</span>')


def _heading(eyebrow: str, title: str) -> str:
    """SectionHeading.astro: the eyebrow over a 40px title."""
    return ('<div class="flex flex-col gap-8 lg:flex-row lg:items-end lg:justify-between lg:gap-20">'
            '<div class="flex flex-col gap-5 text-primary"><div data-reveal>'
            f'<p class="flex items-center gap-2.5 lg:whitespace-nowrap text-eyebrow text-primary"><span>{esc(eyebrow)}</span></p>'
            f'</div><h2 data-reveal="blur" class="text-heading-m-strong md:text-h2 max-w-180">{esc(title)}</h2></div></div>')


# ---------------------------------------------------------------------------
# The Three Horizons Model (HorizonsChart.astro)
# ---------------------------------------------------------------------------

def _markers(scenarios: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Every scenario as a numbered dot. Order and position are the old chart's: H1, then H2, then H3, each
    horizon by its first year, placed by ``_scenario_position`` on its horizon's curve. Then the designer's
    rule: a dot that would touch an earlier one moves down one dot height (up when near the bottom)."""
    out: List[Dict[str, Any]] = []
    for h in HORIZONS:
        group = [s for s in scenarios if _horizon(s.get("type")) == h]
        group.sort(key=lambda s: _parse_timeframe(s.get("timeframe") or "")[0])
        for i, s in enumerate(group):
            x, y = _scenario_position(s, i, len(group))
            # The old page printed two decimals. A dot's centre stays inside the chart box (the old chart let
            # labels hang over its edge; here the box clips).
            out.append({"horizon": h, "x": round(x, 2), "y": min(96.0, max(4.0, round(y, 2))),
                        "title": s.get("title") or "—", "timeframe": (s.get("timeframe") or "").strip()})
    for i, m in enumerate(out):
        m["n"] = i + 1
        placed = out[:i]
        for _ in range(6):
            if not any(abs(p["x"] - m["x"]) < 4.5 and abs(p["y"] - m["y"]) < 8 for p in placed):
                break
            m["y"] = m["y"] - 9 if m["y"] + 9 > 95 else m["y"] + 9
    return out


def _pct(v: float) -> str:
    return f"{v:.2f}".rstrip("0").rstrip(".")


def horizons_chart(scenarios: List[Dict[str, Any]], id_: str = "model") -> str:
    markers = _markers(scenarios)
    base = _axis_base_year()
    timeline = [(str(base), "Present"), (str(base + 4), "Short-term"), (str(base + 8), "Mid-term"),
                (str(base + 12), "Long-term"), (str(base + _AXIS_SPAN_YEARS), "Horizon")]
    legend = "".join(
        '<li class="flex items-start gap-3">'
        f'<span aria-hidden="true" class="mt-2 h-1 w-6 shrink-0 rounded-full {BG[h]}"></span>'
        f'<span class="flex flex-col gap-0.5"><span class="text-label font-medium">{esc(NAMES[h][0])}</span>'
        f'<span class="text-caption text-primary/70">{esc(NAMES[h][1])}</span></span></li>' for h in HORIZONS)
    ticks = "".join(
        f'<line x1="{_pct(i / (len(timeline) - 1) * 100)}" y1="0" x2="{_pct(i / (len(timeline) - 1) * 100)}" y2="100" '
        'class="stroke-line-dashed" stroke-width="1" stroke-dasharray="4 4" vector-effect="non-scaling-stroke"></line>'
        for i in range(len(timeline)))
    curves = "".join(
        f'<path d="{CURVES[h]}" fill="none" class="{STROKE[h]}" stroke-width="3" stroke-linecap="round" '
        'vector-effect="non-scaling-stroke"></path>' for h in HORIZONS)
    dots = "".join(
        f'<span aria-hidden="true" title="{esc(m["title"])}" data-horizon-dot="{m["n"]}" class="absolute flex size-7 '
        '-translate-1/2 items-center justify-center rounded-full border border-primary text-caption font-medium '
        f'text-primary {BG[m["horizon"]]}" style="left:{_pct(m["x"])}%;top:{_pct(m["y"])}%">{m["n"]}</span>'
        for m in markers)
    axis = "".join(
        f'<li class="flex flex-col gap-0.5 {"items-start" if i == 0 else "items-end" if i == len(timeline) - 1 else "items-center"}">'
        f'<span class="text-label font-medium">{year}</span><span class="text-caption text-primary/70">{tag}</span></li>'
        for i, (year, tag) in enumerate(timeline))
    key = ""
    for h in HORIZONS:
        rows = [m for m in markers if m["horizon"] == h]
        if not rows:
            continue
        items = "".join(
            f'<li value="{m["n"]}" class="flex items-start gap-3"><span aria-hidden="true" class="flex size-7 shrink-0 '
            f'items-center justify-center rounded-full border border-primary text-caption font-medium {BG[h]}">{m["n"]}</span>'
            f'<span class="flex flex-col gap-0.5 pt-0.5"><span class="text-body">{esc(m["title"])}</span>'
            + (f'<span class="text-caption text-primary/70">{esc(m["timeframe"])}</span>' if m["timeframe"] else "")
            + "</span></li>" for m in rows)
        key += (f'<div class="flex flex-col gap-3"><p class="text-caption text-primary/70">{esc(NAMES[h][0])}</p>'
                f'<ol class="flex flex-col gap-3">{items}</ol></div>')
    return ('<div class="flex flex-col gap-6">'
            f'<ul class="grid grid-cols-1 gap-4 md:grid-cols-3">{legend}</ul>'
            '<div class="-mx-6 overflow-x-auto px-6 md:mx-0 md:px-0">'
            f'<div role="img" aria-labelledby="{id_}-title" aria-describedby="{id_}-key" class="relative min-w-160">'
            '<div class="relative h-90 rounded-md bg-surface-card-alt">'
            '<svg aria-hidden="true" viewBox="0 0 100 100" preserveAspectRatio="none" class="absolute inset-0 size-full '
            f'overflow-visible">{ticks}{curves}</svg>'
            '<span class="absolute flex -translate-x-1/2 -translate-y-1.5 flex-col items-center gap-1" style="left:3%;top:50%">'
            '<span aria-hidden="true" class="size-3 rounded-full bg-primary"></span>'
            '<span class="text-caption font-medium">Now</span></span>'
            f'{dots}</div><ol aria-hidden="true" class="mt-3 flex justify-between">{axis}</ol></div></div>'
            + (f'<div id="{id_}-key" class="grid grid-cols-1 gap-6 border-t border-dashed border-button-fill pt-6 '
               f'md:grid-cols-3 md:gap-grid">{key}</div>' if key else
               f'<div id="{id_}-key">{empty("This run has no scenarios.")}</div>')
            + "</div>")


# ---------------------------------------------------------------------------
# Executive Summary (ForesightCard.astro)
# ---------------------------------------------------------------------------

def foresight_card(card: Dict[str, Any], k: int, total: int, *, articles: List[Dict[str, Any]],
                   public: bool, form: Callable[[str], str]) -> str:
    horizon = _horizon(card.get("primary_horizon"))
    title = _sentence(str(card.get("topic_title") or "—"), form)
    opening = scrub_invented_consensus(card.get("opening_statement") or "")
    minority = scrub_invented_consensus((card.get("minority_view") or {}).get("statement") or "")
    signal = scrub_invented_consensus(card.get("primary_signal") or "")
    fork = card.get("decision_fork") or {}
    # "Your window" is what the profile's organisation should do. On a public market site that is the
    # publisher, so public pages leave it out (the old report's rule).
    window = {} if public else (card.get("action_window") or {})

    left = f'<p class="max-w-measure text-body">{_cites(opening, articles)}</p>' if opening else ""
    if minority:
        left += ('<div class="flex flex-col gap-2 rounded-md bg-surface-card-alt p-4">'
                 f'<p class="{LABEL}">Minority view</p><p class="text-body">{_cites(minority, articles)}</p></div>')
    if signal:
        left += (f'<div class="flex flex-col gap-2"><p class="{LABEL}">Primary signal</p>'
                 f'<p class="text-body font-medium">{_cites(signal, articles)}</p></div>')
    sources = ""
    for s in _dicts(card.get("source_scenarios")):
        text_ = str(s.get("title") or "").strip()
        if not text_:
            continue
        h = str(s.get("horizon") or "")
        sources += ('<li class="flex items-start gap-3">' + (_chip(h.upper(), h.lower(), narrow=True) if h else "")
                    + f'<span class="pt-1.5 text-body">{esc(text_)}</span></li>')
    if sources:
        left += (f'<div class="flex flex-col gap-3"><p class="{LABEL}">Based on scenarios</p>'
                 f'<ul class="flex flex-col gap-2">{sources}</ul></div>')

    rows = ""
    fork_a, fork_b = fork.get("condition_a") or {}, fork.get("condition_b") or {}
    if fork_a.get("condition") or fork_b.get("condition"):
        for marker, row in (("✔", fork_a), ("!", fork_b)):
            if not (row.get("condition") or row.get("outcome")):
                continue
            rows += ('<li class="flex flex-col gap-2"><p class="flex items-start gap-2.5 text-body">'
                     '<span class="flex size-6 shrink-0 items-center justify-center rounded-nav bg-surface-card '
                     f'text-caption font-medium">{marker}</span><span>{_cites(row.get("condition") or "", articles)}</span></p>'
                     + ('<p class="flex items-start gap-2.5 text-body text-primary/70">'
                        '<span aria-hidden="true" class="w-6 shrink-0 text-center">→</span>'
                        f'<span>{_cites(row.get("outcome"), articles)}</span></p>' if row.get("outcome") else "")
                     + "</li>")
    right = ""
    if rows:
        right += (f'<div class="flex flex-col gap-4 rounded-md bg-surface-card-alt p-4"><p class="{LABEL}">Decision fork</p>'
                  '<ul class="flex flex-col [&>*+*]:mt-4 [&>*+*]:border-t [&>*+*]:border-dashed '
                  f'[&>*+*]:border-button-fill [&>*+*]:pt-4">{rows}</ul></div>')
    steps = ""
    assessment, positioning = window.get("assessment") or {}, window.get("positioning") or {}
    if assessment.get("action") or positioning.get("action"):
        for row in (assessment, positioning):
            timeframe, action = row.get("timeframe") or "", row.get("action") or ""
            if not (timeframe or action):
                continue
            steps += ('<div class="flex flex-col gap-1">'
                      + (f'<dt class="text-label font-medium">{esc(timeframe)}</dt>' if timeframe else "")
                      + (f'<dd class="text-body">{_cites(action, articles)}</dd>' if action else "") + "</div>")
    if steps:
        right += (f'<div class="flex flex-col gap-4 rounded-md bg-surface-card-alt p-4"><p class="{LABEL}">Your window</p>'
                  f'<dl class="flex flex-col gap-4">{steps}</dl></div>')

    label = " · ".join(x for x in (horizon.upper(), str(card.get("horizon_label") or "")) if x)
    if right:
        body = ('<div class="grid grid-cols-1 gap-6 md:grid-cols-2 md:gap-8">'
                f'<div class="flex flex-col gap-5">{left}</div><div class="flex flex-col gap-4">{right}</div></div>')
    else:   # nothing to decide on this card: the reading column alone, not half an empty card
        body = f'<div class="flex flex-col gap-5">{left}</div>'
    return ('<article data-reveal class="flex flex-col gap-6 rounded-md bg-surface-card p-6 text-primary md:p-8">'
            f'<header class="flex flex-col gap-3"><p class="{LABEL}">Card {k} of {total}</p>'
            f'<h3 class="text-h3 text-heading">{esc(title)}</h3><p>{_chip(label, horizon)}</p></header>{body}</article>')


# ---------------------------------------------------------------------------
# Detailed Scenarios (ScenarioCard.astro) and Article References
# ---------------------------------------------------------------------------

def scenario_card(s: Dict[str, Any], articles: List[Dict[str, Any]]) -> str:
    timeframe = (s.get("timeframe") or "").strip()
    desc = (s.get("description") or "").strip()
    sentiment = (s.get("sentiment") or "").strip()
    return ('<article data-reveal class="flex flex-col gap-3 rounded-md bg-surface-card p-6 text-primary">'
            + (f'<p class="text-caption text-primary/70">{esc(timeframe)}</p>' if timeframe else "")
            + f'<h4 class="text-h4 text-heading">{esc(s.get("title") or "—")}</h4>'
            + (f'<p class="text-body">{_cites(desc, articles)}</p>' if desc else "")
            + (f"<p>{chip(sentiment)}</p>" if sentiment else "") + "</article>")


def scenario_columns(scenarios: List[Dict[str, Any]], articles: List[Dict[str, Any]]) -> str:
    """The three horizon columns, each scenario in the run's own order (as the old report's columns)."""
    cols = ""
    for h in HORIZONS:
        cards = "".join(scenario_card(s, articles) for s in scenarios if _horizon(s.get("type")) == h)
        cols += ('<div class="flex flex-col gap-grid"><div data-reveal class="flex flex-wrap items-center gap-3 pb-2">'
                 f'<h3 class="text-h3 text-heading">{_chip(NAMES[h][2], h)}</h3>'
                 f'<p class="text-body text-primary/70">{esc(NAMES[h][3])}</p></div>'
                 + (cards or f'<div data-reveal>{empty("No scenarios in this horizon.")}</div>') + "</div>")
    return f'<div class="grid grid-cols-1 items-start gap-10 lg:grid-cols-3 lg:gap-grid">{cols}</div>'


def _reference(n: int, article: Dict[str, Any]) -> str:
    ref = clean_article_ref(article)
    href = str(ref["uri"] or "")
    meta = " · ".join(x for x in (ref["source"], ref["date"]) if x)
    title = ((f'<a href="{_attr(href)}"{NEW_TAB} class="line-clamp-2 rounded-button text-body underline-offset-4 '
              f'hover:underline focus-visible:focus-ring">{esc(ref["title"])}{SR_NEW_TAB}</a>') if href.startswith("http")
             else f'<span class="line-clamp-2 text-body">{esc(ref["title"])}</span>')
    return (f'<li id="ref-{n}" class="flex scroll-mt-24 gap-3 border-b border-dashed border-button-fill py-3">'
            f'<span class="w-7 shrink-0 text-caption text-primary/70">{n}</span>'
            f'<span class="flex min-w-0 flex-col gap-1">{title}'
            + (f'<span class="text-caption text-primary/70">{esc(meta)}</span>' if meta else "") + "</span></li>")


def references(articles: List[Dict[str, Any]], credit: str) -> str:
    """The numbered articles, the first ten shown and the rest folded, then the "rendered" line. An article
    keeps the number the scenarios cite it by, so a citation and its reference always agree."""
    refs = [(n, a) for n, a in enumerate(articles, 1) if isinstance(a, dict) and (a.get("title") or "").strip()]
    shown = "".join(_reference(n, a) for n, a in refs[:SHOW_REFS])
    more = ""
    if len(refs) > SHOW_REFS:
        rest = "".join(_reference(n, a) for n, a in refs[SHOW_REFS:])
        more = ('<details class="group/d"><summary class="tap-target flex cursor-pointer list-none items-center gap-1.5 '
                'self-start rounded-button pt-5 text-button focus-visible:focus-ring [&::-webkit-details-marker]:hidden">'
                f'<span class="group-open/d:hidden">Show {len(refs) - SHOW_REFS} more</span>'
                f'<span class="hidden group-open/d:inline">Show fewer</span>{CHEVRON}</summary>'
                f'<ol start="{SHOW_REFS + 1}" class="grid grid-cols-1 gap-x-8 pt-2 md:grid-cols-2">{rest}</ol></details>')
    note = f'<div class="flex flex-col gap-2 {"pt-6 " if refs else ""}text-caption text-primary/70"><p>{esc(credit)}</p></div>'
    return ('<div data-reveal class="flex flex-col rounded-md bg-surface-card p-6 text-primary md:p-8">'
            + (f'<ol class="grid grid-cols-1 gap-x-8 md:grid-cols-2">{shown}</ol>' if refs else "")
            + more + note + "</div>")


# ---------------------------------------------------------------------------
# The page
# ---------------------------------------------------------------------------

def _run_tabs(run: Dict[str, Any], history: List[Dict[str, Any]], front_href: str) -> List[Tuple[str, str, bool]]:
    """The runs as tabs, labelled and linked as ``market_cf.foresight_page`` does: the day, with the time when
    two runs share a day. One run alone needs no tabs."""
    if len(history) <= 1:
        return []
    days = [str(r["created_at"])[:10] for r in history]
    tabs = []
    for r in history:
        d = r["created_at"]
        same = days.count(str(d)[:10]) > 1
        label = (d.strftime("%d %b %Y %H:%M" if same else "%d %b %Y") if hasattr(d, "strftime")
                 else str(d)[:16 if same else 10])
        tabs.append((label, f"{front_href}&page=horizons&run={r['id']}", str(r["id"]) == str(run["id"])))
    return tabs


def horizons_page(market: Dict[str, Any], scenarios: List[Dict[str, Any]], summaries: Optional[List[Dict[str, Any]]], *,
                  run: Dict[str, Any], history: List[Dict[str, Any]], front_href: str,
                  generated_at: Optional[str] = None, model_used: Optional[str] = None,
                  articles: Optional[List[Dict[str, Any]]] = None, public: bool = False) -> str:
    """Three horizons for one run, as a full HTML document in the site's chrome.

    ``scenarios`` is the run's ``raw_output.scenarios``; ``summaries`` the executive summary cards (may be
    empty: the section is then left out); ``articles`` the numbered corpus the ``[N]`` citations refer to.
    ``public`` leaves out each card's "Your window". ``model_used`` is accepted and not shown: it is internal
    configuration, not provenance for readers (the old report's rule)."""
    from urllib.parse import parse_qsl

    scenarios, cards = _dicts(scenarios), _dicts(summaries)
    articles = list(articles or [])
    q = dict(parse_qsl(front_href.lstrip("?/")))
    days = int(q.pop("days", 30) or 30)
    q.pop("view", None)
    ctx = lite_ctx(market, days=days, link_params=q, feed_params={} if market.get("is_public") else None)

    cyber = market_brand.is_cyberfuturists()
    eyebrow = f"{market_brand.kicker()} · Future horizons"
    sub = "Three Horizons foresight · " + ("By the Cyberfuturists, made using Aunoo" if cyber else "Produced by Aunoo")
    meta = [str(generated_at)[:19].replace("T", " ")] if generated_at else []
    meta.append(f"{len(scenarios)} scenarios")
    if cards:
        meta.append(f"{len(cards)} executive summary cards")
    n_articles = len(_dicts(articles))
    if n_articles:
        meta.append(f"{n_articles} articles")
    runs_label = "Three horizons runs"
    tabs = _run_tabs(run, history, front_href)

    # The page's own running text, to learn how its words are written before un-shouting the card titles.
    corpus = [CHART_INTRO]
    for s in scenarios:
        corpus += [str(s.get("title") or ""), str(s.get("timeframe") or ""), str(s.get("description") or "")]
    for c in cards:
        fork, window = c.get("decision_fork") or {}, c.get("action_window") or {}
        corpus += [str(c.get("opening_statement") or ""), str((c.get("minority_view") or {}).get("statement") or ""),
                   str(c.get("primary_signal") or "")]
        for row in (fork.get("condition_a"), fork.get("condition_b")):
            corpus += [str((row or {}).get("condition") or ""), str((row or {}).get("outcome") or "")]
        for row in (window.get("assessment"), window.get("positioning")):
            corpus.append(str((row or {}).get("action") or ""))
    form = _case_form(". ".join(x for x in corpus if x))

    blocks = [panel("Three Horizons Model", horizons_chart(scenarios, "model"), id_="model", intro=CHART_INTRO, size="lg")]
    if cards:
        blocks.append(
            '<div id="summary" class="flex scroll-mt-24 flex-col gap-8">' + _heading("Horizon-anchored view", "Executive Summary")
            + '<div class="swipe-row -mx-6 scroll-px-6 gap-grid px-6 max-md:pb-2 md:mx-0 md:flex md:flex-col md:px-0">'
            + "".join(foresight_card(c, k, len(cards), articles=articles, public=public, form=form)
                      for k, c in enumerate(cards, 1)) + "</div></div>")
    if scenarios:
        blocks.append('<div id="scenarios" class="flex scroll-mt-24 flex-col gap-8">'
                      + _heading("Three horizons columns", "Detailed Scenarios")
                      + scenario_columns(scenarios, articles) + "</div>")
    rendered = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    if cyber:
        credit = "Aunoo Cyberfuturists Foresight"
    else:
        from app.services.report_branding import brand_footer_credit
        credit = brand_footer_credit().replace("AunooAI", "Aunoo")
    blocks.append('<div id="references" class="flex scroll-mt-24 flex-col gap-8">'
                  + _heading("Source corpus", "Article References")
                  + references(articles, f"Future Horizons rendered {rendered} · {credit}") + "</div>")

    note = " · ".join(meta)
    top = hero(ctx, eyebrow=eyebrow, title=str(market["name"]), sub=sub, note=note,
               filters=[(runs_label, tab_links(tabs, runs_label) if tabs else "")], titled=(runs_label,))
    # hero() sets its note as one paragraph at the 34rem reading measure, which breaks this line after
    # "86". The designer's meta line is a wrapping row of items with no measure. Swap the paragraph we just
    # made for hers; if hero() ever writes the note differently, its own paragraph simply stays.
    top = top.replace(
        f'<p data-reveal class="max-w-measure text-body text-on-dark/70">{esc(note)}</p>',
        '<p data-reveal class="flex flex-wrap gap-x-2 gap-y-1 text-body text-on-dark/70">'
        + '<span aria-hidden="true">·</span>'.join(f"<span>{esc(x)}</span>" for x in meta) + "</p>", 1)
    body = ('<header class="absolute inset-x-0 top-0 z-20">' + navbar(ctx, active="horizons") + "</header>"
            '<main id="main">' + top
            + '<section class="relative"><div data-reveal-group class="mx-auto box-content flex max-w-content flex-col '
            'px-6 pb-section-y pt-section-y gap-16">' + "".join(blocks) + "</div></section></main>"
            + footer(ctx) + f"<script>{_JS}</script>")
    body = rebase_links(body, ctx.get("base") or "")
    return document(f'{market["name"]} — Three horizons',
                    "What the coverage of this market says about the next three to five years.", body)
