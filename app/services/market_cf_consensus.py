"""The consensus page in the Cyber Futurists design (aisocnews.com). Tailwind scans this file for class names.

A port of the designer's ``src/pages/consensus/[...run].astro`` and ``ConsensusCategory.astro``, drawn from the
stored run (``consensus_analysis_runs.raw_output``), never from the old report's HTML. The content rules are the
old renderer's (``consensus_html.build_consensus_html``): ``[n]`` citations link to the run's numbered articles,
and a public page leaves out the advice written for the run's organisation (strategic implications, decision
windows, timeframes and milestones, and each key insight's relevance line).

Every class name is a whole literal string here, because the CSS build only keeps classes it can read.
"""
from __future__ import annotations

import os
import re
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from app.services.html_report_common import esc
from app.services.market_cf import (
    _attr, chip, document, empty, footer, hero, lite_ctx, navbar, panel, rebase_links, tab_links,
)

_CITE_RE = re.compile(r"\[(\d{1,3})\]")
_NEW_TAB = ' target="_blank" rel="noopener noreferrer"'
_SR_NEW_TAB = '<span class="sr-only"> (opens in a new tab)</span>'
_PATH = '<path d="M2.5 4.5 6 8l3.5-3.5" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"></path>'
#: One chevron per <details> group: Tailwind needs the group name spelled out.
_CHEVRON_C = ('<svg aria-hidden="true" viewBox="0 0 12 12" class="size-3 shrink-0 transition-transform duration-250 '
              f'ease-out group-open/c:rotate-180">{_PATH}</svg>')
_CHEVRON_A = ('<svg aria-hidden="true" viewBox="0 0 12 12" class="size-3 transition-transform duration-250 '
              f'ease-out group-open/a:rotate-180">{_PATH}</svg>')
_CHEVRON_D = ('<svg aria-hidden="true" viewBox="0 0 12 12" class="size-3 transition-transform duration-250 '
              f'ease-out group-open/d:rotate-180">{_PATH}</svg>')

_EYEBROW = "text-eyebrow-wide text-primary/70"
_SUB = "text-h4 text-heading"
_TILE = "flex flex-col gap-2 rounded-md bg-surface-card-alt p-5"
_DIVIDED = "flex flex-col [&>*+*]:border-t [&>*+*]:border-dashed [&>*+*]:border-button-fill"

#: Category accents in order (content/consensus.ts categoryTones): (chip tone, the colour square).
_TONES = (("plum", "bg-chip-plum"), ("orange", "bg-chip-orange"), ("blue", "bg-chip-blue"),
          ("green", "bg-chip-green"), ("yellow", "bg-chip-yellow"), ("cyan", "bg-chip-cyan"))
#: Sentiment shares and chips: (chip tone, fill).
_SENT = {"positive": ("green", "bg-chip-green"), "neutral": ("mauve", "bg-chip-mauve"),
         "critical": ("ruby", "bg-chip-ruby"), "negative": ("ruby", "bg-chip-ruby")}
_URGENCY = {"critical": "ruby", "high": "orange", "medium": "blue", "low": "mauve"}
_SHOW_REFS = 10

#: "Expand all categories" and back: opens or closes every category card and follows cards opened one by one.
#: ``toggle`` does not bubble, so the document listens in the capture phase.
_JS = r"""
(function(){
  function cards(){ return [].slice.call(document.querySelectorAll('details[data-cat]')); }
  function allOpen(){ var c=cards(); return c.length>0 && c.every(function(d){ return d.open; }); }
  function sync(){
    var btn=document.querySelector('[data-cat-all]'); if(!btn) return;
    var label=btn.querySelector('[data-label]'), open=allOpen();
    if(label) label.textContent=(open?btn.getAttribute('data-collapse'):btn.getAttribute('data-expand'))||'';
    btn.setAttribute('aria-expanded', String(open));
  }
  document.addEventListener('click', function(e){
    var btn=e.target.closest && e.target.closest('[data-cat-all]'); if(!btn) return;
    var open=!allOpen(); cards().forEach(function(d){ d.open=open; }); sync();
  });
  document.addEventListener('toggle', function(e){
    if(e.target && e.target.matches && e.target.matches('details[data-cat]')) sync();
  }, true);
  // A citation or anchor to a category inside a closed card opens it.
  function openTarget(){
    var id=location.hash.slice(1); if(!id) return;
    var el=document.getElementById(id); if(el && el.matches('details[data-cat]')) el.open=true;
  }
  window.addEventListener('hashchange', openTarget); openTarget();
})();
"""


def _cite(text: Any, refs: Dict[int, Dict[str, Any]]) -> str:
    """RichText.astro: escaped text whose ``[n]`` markers link to the numbered article (new tab, the article's
    title as the tooltip). Unknown numbers stay plain text."""
    escaped = esc(str(text or ""))
    if not refs:
        return escaped

    def sub(m: "re.Match[str]") -> str:
        ref = refs.get(int(m.group(1)))
        if not (isinstance(ref, dict) and ref.get("url")):
            return m.group(0)
        title = f' title="{esc(ref.get("title") or "")}"' if ref.get("title") else ""
        return (f'<a href="{_attr(ref["url"])}"{title}{_NEW_TAB} class="rounded-button underline-offset-4 '
                f'focus-visible:focus-ring font-medium tabular-nums hover:underline">{m.group(0)}{_SR_NEW_TAB}</a>')

    return _CITE_RE.sub(sub, escaped)


def _distribution(dist: Any) -> Dict[str, float]:
    """Fractions, raw counts or percentages, as percentages (the old renderer's rule)."""
    dist = dist if isinstance(dist, dict) else {}

    def num(key: str) -> float:
        try:
            return float(dist.get(key) or 0)
        except (TypeError, ValueError):
            return 0.0
    p, n, c = num("positive"), num("neutral"), num("critical")
    total = p + n + c
    if total <= 0:
        return {}
    if 0.9 <= total <= 1.1:
        p, n, c = p * 100, n * 100, c * 100
    elif total < 10:
        p, n, c = p / total * 100, n / total * 100, c / total * 100
    return {"Positive": p, "Neutral": n, "Critical": c}


def _int(value: Any) -> Optional[int]:
    return int(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def _dicts(value: Any) -> List[Dict[str, Any]]:
    return [x for x in (value or []) if isinstance(x, dict)] if isinstance(value, list) else []


def _sentence(label: str) -> str:
    label = str(label or "").strip()
    return label[:1].upper() + label[1:].lower() if label else ""


def _category(cat: Dict[str, Any], idx: int, refs: Dict[int, Dict[str, Any]], public: bool) -> str:
    """ConsensusCategory.astro: a light card that opens as <details>."""
    tone, square = _TONES[idx % len(_TONES)]
    name = cat.get("category_name") or f"Category {idx + 1}"
    desc = cat.get("category_description") or ""
    n_articles = _int(cat.get("articles_analyzed"))
    ctype = cat.get("1_consensus_type") if isinstance(cat.get("1_consensus_type"), dict) else {}
    conf = cat.get("3_confidence_level") if isinstance(cat.get("3_confidence_level"), dict) else {}
    implications = cat.get("7_strategic_implications") or ""
    decisions = _dicts(cat.get("8_key_decision_windows"))
    timeframe = cat.get("9_timeframe_analysis") if isinstance(cat.get("9_timeframe_analysis"), dict) else {}
    if public:
        # Sections 7-9 are advice to the organisation the run was made for; readers get sections 1-6.
        implications, decisions, timeframe = "", [], {}
    kind = str(ctype.get("summary") or "").strip()
    strength = str(conf.get("consensus_strength") or "").strip()
    quality = str(conf.get("evidence_quality") or "").strip()
    pct = _int(conf.get("majority_agreement"))

    eyebrow = (kind + (f" · {strength} consensus" if strength else "")) if kind else f"Category {idx + 1}"
    badge = chip(f"{pct}% Consensus", tone) if pct is not None else ""
    count = f"{n_articles} articles" if n_articles is not None else ""
    head = (
        '<summary class="flex cursor-pointer list-none items-start gap-4 rounded-md p-6 focus-visible:focus-ring '
        'md:gap-6 md:p-8 [&::-webkit-details-marker]:hidden">'
        '<span class="flex min-w-0 flex-1 flex-col gap-2">'
        '<span class="flex items-center gap-2 text-caption text-primary/70">'
        f'<span aria-hidden="true" class="size-2.5 shrink-0 rounded-xs {square}"></span>{esc(eyebrow)}</span>'
        f'<h3 class="text-h3 text-heading">{esc(name)}</h3>'
        '<span class="flex flex-wrap items-center gap-x-3 gap-y-2 text-caption text-primary/70">'
        + (f'<span class="md:hidden">{badge}</span>' if badge else "") + esc(count) + "</span></span>"
        '<span class="flex shrink-0 items-center gap-3 max-md:pt-1">'
        + (f'<span class="max-md:hidden">{badge}</span>' if badge else "") + _CHEVRON_C + "</span></summary>")

    # The summary beside the numbers.
    metrics = []
    if kind:
        metrics.append(("Consensus Type", kind))
    if pct is not None:
        metrics.append(("Agreement", f"{pct}%"))
    if strength:
        metrics.append(("Strength", strength))
    if quality:
        metrics.append(("Evidence Quality", quality))
    if n_articles is not None:
        metrics.append(("Articles", str(n_articles)))
    metrics_html = ('<dl class="grid grid-cols-2 gap-2 md:grid-cols-3">' + "".join(
        '<div class="flex flex-col gap-1 rounded-md bg-surface-card-alt p-4">'
        f'<dt class="text-caption text-primary/70">{esc(label)}</dt>'
        f'<dd class="text-label font-medium">{esc(value)}</dd></div>' for label, value in metrics) + "</dl>"
    ) if metrics else ""
    dist = _distribution(ctype.get("distribution"))
    sentiment = ""
    if dist:
        sentiment = (
            '<div class="flex flex-col gap-3"><p class="sr-only">Sentiment</p>'
            '<div aria-hidden="true" class="flex h-2 gap-0.5 overflow-hidden rounded-full">'
            + "".join(f'<span class="h-full w-(--w) {_SENT[k.lower()][1]}" style="--w:{v:.1f}%"></span>'
                      for k, v in dist.items() if v > 0)
            + '</div><ul class="flex flex-wrap gap-x-5 gap-y-1 text-caption">'
            + "".join('<li class="flex items-center gap-2">'
                      f'<span aria-hidden="true" class="size-2.5 rounded-xs {_SENT[k.lower()][1]}"></span>'
                      f"{k} {v:.0f}%</li>" for k, v in dist.items())
            + "</ul></div>")
    parts = [
        '<div class="grid grid-cols-1 gap-8 lg:grid-cols-2">'
        + (f'<p class="max-w-measure text-body">{_cite(desc, refs)}</p>' if desc else "<div></div>")
        + f'<div class="flex flex-col gap-5">{metrics_html}{sentiment}</div></div>']

    if implications:
        parts.append('<section class="flex flex-col gap-3 border-l-2 border-chip-plum pl-5">'
                     f'<h4 class="{_SUB}">Strategic Implications</h4>'
                     f'<p class="max-w-measure text-body">{_cite(implications, refs)}</p></section>')

    optimistic, pessimistic = _dicts(cat.get("4_optimistic_outliers")), _dicts(cat.get("5_pessimistic_outliers"))
    if optimistic or pessimistic:
        cols = []
        for title, group, dot in (("Optimistic Outliers", optimistic, "bg-chip-green"),
                                  ("Pessimistic Outliers", pessimistic, "bg-chip-ruby")):
            items = []
            for o in group[:5]:
                year = _int(o.get("year"))
                scenario = (o.get("scenario") or "—") + (f" ({year})" if year is not None else "")
                bits = []
                if _int(o.get("source_percentage")) is not None:
                    bits.append(f'{_int(o.get("source_percentage"))}% of sources')
                if o.get("reference"):
                    bits.append(str(o["reference"]))
                items.append(
                    f'<div class="{_TILE}"><p class="text-label font-medium">{esc(scenario)}</p>'
                    + (f'<p class="text-body">{_cite(o.get("details"), refs)}</p>' if o.get("details") else "")
                    + (f'<p class="text-caption text-primary/70">{esc(" • ".join(bits))}</p>' if bits else "")
                    + "</div>")
            if not items:
                items.append(f'<p class="text-body text-primary/70">No {title.lower()} captured.</p>')
            cols.append('<div class="flex flex-col gap-3"><h5 class="flex items-center gap-2 text-label font-medium">'
                        f'<span aria-hidden="true" class="size-2.5 rounded-xs {dot}"></span>{title}</h5>'
                        + "".join(items) + "</div>")
        parts.append(f'<section class="flex flex-col gap-4"><h4 class="{_SUB}">Outlier Perspectives</h4>'
                     f'<div class="grid grid-cols-1 gap-grid md:grid-cols-2">{"".join(cols)}</div></section>')

    frames = [(label, str(timeframe.get(key) or "").strip())
              for label, key in (("Immediate (0-6 months)", "immediate"), ("Short-term (6-18 months)", "short_term"),
                                 ("Mid-term (18-36 months)", "mid_term"))]
    frames = [(label, text_) for label, text_ in frames if text_]
    if frames:
        parts.append(
            f'<section class="flex flex-col gap-4"><h4 class="{_SUB}">Timeframe Analysis</h4>'
            '<ol class="grid grid-cols-1 gap-grid md:grid-cols-3">'
            + "".join(f'<li class="{_TILE}"><p class="text-caption text-primary/70">{esc(label)}</p>'
                      f'<p class="text-body">{_cite(text_, refs)}</p></li>' for label, text_ in frames)
            + "</ol></section>")
        milestones = _dicts(timeframe.get("key_milestones"))
        if milestones:
            parts.append(
                f'<section class="flex flex-col gap-4"><h4 class="{_SUB}">Key Milestones</h4>'
                f'<ol class="{_DIVIDED}">'
                + "".join(
                    '<li class="grid grid-cols-[--spacing(16)_minmax(0,1fr)] gap-4 py-4 first:pt-0 last:pb-0">'
                    f'<p class="text-h4 tabular-nums">{esc(str(m.get("year") or ""))}</p>'
                    '<div class="flex max-w-measure flex-col gap-1">'
                    + (f'<p class="text-label font-medium">{esc(m["milestone"])}</p>' if m.get("milestone") else "")
                    + (f'<p class="text-caption text-primary/70">{_cite(m["significance"], refs)}</p>'
                       if m.get("significance") else "")
                    + "</div></li>" for m in milestones)
                + "</ol></section>")

    if decisions:
        cards = []
        for d in decisions[:5]:
            urgency = str(d.get("urgency") or "medium").strip().lower()
            meta = [str(d["window"])] if d.get("window") else []
            if d.get("owner"):
                meta.append(f'Owner: {d["owner"]}')
            cards.append(
                f'<li class="{_TILE}"><span class="self-start">{chip(_sentence(urgency), _URGENCY.get(urgency, "mauve"))}</span>'
                f'<p class="text-label font-medium">{esc(d.get("action") or "")}</p>'
                + (f'<p class="text-caption text-primary/70">{esc(" · ".join(meta))}</p>' if meta else "")
                + (f'<p class="text-body">{_cite(d["rationale"], refs)}</p>' if d.get("rationale") else "")
                + "</li>")
        parts.append(f'<section class="flex flex-col gap-4"><h4 class="{_SUB}">Key Decision Windows</h4>'
                     f'<ul class="grid grid-cols-1 gap-grid md:grid-cols-2 lg:grid-cols-3">{"".join(cards)}</ul></section>')

    articles = [a for a in _dicts(cat.get("6_key_articles")) if str(a.get("title") or "").strip()]
    if articles:
        rows = []
        for art in articles:
            sent = str(art.get("sentiment") or "neutral").lower().split("/")[0].strip() or "neutral"
            url = str(art.get("url") or "")
            meta = []
            rel = art.get("relevance_score")
            if isinstance(rel, (int, float)) and not isinstance(rel, bool):
                meta.append(f"Relevance {int(rel)}" if float(rel) > 1.0 else f"Relevance {float(rel):.2f}")
            host = url.split("//", 1)[-1].split("/", 1)[0] if url else ""
            if host:
                meta.append(host)
            title = esc(art["title"])
            title_html = (
                f'<a href="{_attr(url)}"{_NEW_TAB} class="self-start rounded-button text-label font-medium '
                f'underline-offset-4 hover:underline focus-visible:focus-ring">{title}{_SR_NEW_TAB}</a>'
                if url else f'<p class="text-label font-medium">{title}</p>')
            summary = str(art.get("summary") or "").strip()
            rows.append(
                '<li class="flex flex-col gap-2 py-4 last:pb-0">'
                f'<span class="self-start">{chip(_sentence(sent), _SENT.get(sent, _SENT["neutral"])[0])}</span>'
                + title_html
                + (f'<p class="text-caption text-primary/70">{esc(" · ".join(meta))}</p>' if meta else "")
                + (f'<p class="max-w-measure text-body">{esc(summary)}</p>' if summary else "") + "</li>")
        n = len(rows)
        parts.append(
            f'<section class="flex flex-col gap-2"><h4 class="{_SUB}">Supporting articles ({n})</h4>'
            '<details class="group/a"><summary class="tap-target flex cursor-pointer list-none items-center gap-1.5 '
            'self-start rounded-button text-button focus-visible:focus-ring [&::-webkit-details-marker]:hidden">'
            f'<span class="group-open/a:hidden">Show {n} key articles</span>'
            f'<span class="hidden group-open/a:inline">Hide {n} key articles</span>{_CHEVRON_A}</summary>'
            f'<ul class="flex flex-col pt-2 [&>*+*]:border-t [&>*+*]:border-dashed [&>*+*]:border-button-fill">'
            f'{"".join(rows)}</ul></details></section>')

    return (f'<details id="category-{idx + 1}" data-cat data-reveal class="group/c scroll-mt-24 rounded-md '
            f'bg-surface-card text-primary">{head}'
            '<div class="flex flex-col gap-10 border-t border-dashed border-button-fill px-6 pt-6 pb-8 md:px-8 md:pt-8">'
            + "".join(parts) + "</div></details>")


def _categories(categories: List[Dict[str, Any]], refs: Dict[int, Dict[str, Any]], public: bool) -> str:
    controls = " ".join(f"category-{i + 1}" for i in range(len(categories)))
    # Button.astro, outline on the light page, size xs, as a <button>.
    expand = ('<button type="button" data-cat-all data-expand="Expand all categories" '
              f'data-collapse="Collapse all categories" aria-expanded="false" aria-controls="{controls}" '
              'class="relative isolate overflow-hidden inline-flex max-w-full items-center md:shrink-0 justify-center '
              'gap-2 text-center rounded-button md:whitespace-nowrap focus-visible:focus-ring group/btn '
              'transition-[scale,background-color,border-color,color,filter] duration-150 ease-out '
              'motion-safe:active:scale-98 bg-button-fill text-primary hover:brightness-95 px-4 py-2.5 text-button">'
              '<span data-label>Expand all categories</span></button>')
    return ('<section id="categories" aria-labelledby="categories-title" class="flex scroll-mt-24 flex-col gap-6">'
            '<div data-reveal class="flex flex-col gap-4 md:flex-row md:items-end md:justify-between">'
            f'<div class="flex flex-col gap-3"><p class="{_EYEBROW}">Cross-source themes</p>'
            '<h2 id="categories-title" class="text-heading-m-strong text-heading md:text-h2">Consensus by Category</h2></div>'
            f'<div class="self-start md:self-auto">{expand}</div></div>'
            '<div class="flex flex-col gap-grid">'
            + "".join(_category(c, i, refs, public) for i, c in enumerate(categories)) + "</div></section>")


def _insights(insights: List[Dict[str, Any]], refs: Dict[int, Dict[str, Any]], public: bool) -> str:
    cards = []
    for ins in insights:
        quote = ins.get("quote") or ""
        if not quote:
            continue
        # "relevance" is why the insight matters to the run's organisation; the public page keeps the quote
        # and its source.
        bits = [str(b) for b in (ins.get("source") or "", "" if public else (ins.get("relevance") or "")) if b]
        cards.append(
            '<li data-reveal class="flex flex-col gap-4 rounded-md bg-surface-card p-6 md:p-8">'
            f'<blockquote class="text-body-l">{_cite(quote, refs)}</blockquote>'
            + (f'<p class="mt-auto border-t border-dashed border-button-fill pt-4 text-caption text-primary/70">'
               f'{esc(" · ".join(bits))}</p>' if bits else "") + "</li>")
    if not cards:
        return ""
    return ('<section id="insights" aria-labelledby="insights-title" class="flex scroll-mt-24 flex-col gap-6">'
            f'<div data-reveal class="flex flex-col gap-3"><p class="{_EYEBROW}">Cross-category quotes</p>'
            '<h2 id="insights-title" class="text-heading-m-strong text-heading md:text-h2">Key Insights</h2></div>'
            f'<ul class="grid grid-cols-1 gap-grid md:grid-cols-2">{"".join(cards)}</ul></section>')


def _references(refs: Dict[int, Dict[str, Any]], rendered: str) -> str:
    def item(num: int, first: bool = False) -> str:
        art = refs[num]
        title = esc(art.get("title") or "Untitled")
        url = art.get("url") or ""
        meta = " · ".join(b for b in (str(art.get("source") or ""), str(art.get("publication_date") or "")[:10]) if b)
        body = (f'<a href="{_attr(url)}"{_NEW_TAB} class="self-start rounded-button text-body break-words '
                f'underline-offset-4 hover:underline focus-visible:focus-ring">{title}{_SR_NEW_TAB}</a>'
                if url else f'<span class="text-body">{title}</span>')
        return (f'<li id="ref-{num}" class="grid grid-cols-[--spacing(8)_minmax(0,1fr)] gap-3 py-4{" pt-0" if first else ""}">'
                f'<span class="text-caption text-primary/70 tabular-nums">{num}.</span>'
                f'<span class="flex min-w-0 flex-col gap-1">{body}'
                + (f'<span class="text-caption text-primary/70">{esc(meta)}</span>' if meta else "")
                + "</span></li>")

    nums = sorted(refs)
    shown, rest = nums[:_SHOW_REFS], nums[_SHOW_REFS:]
    body = f'<ol class="{_DIVIDED}">' + "".join(item(n, i == 0) for i, n in enumerate(shown)) + "</ol>"
    if rest:
        body += (
            '<details class="group/d"><summary class="tap-target flex cursor-pointer list-none items-center gap-1.5 '
            'self-start rounded-button pt-5 text-button focus-visible:focus-ring [&::-webkit-details-marker]:hidden">'
            f'<span class="group-open/d:hidden">Show {len(rest)} more</span>'
            f'<span class="hidden group-open/d:inline">Show fewer</span>{_CHEVRON_D}</summary>'
            f'<ol start="{_SHOW_REFS + 1}" class="{_DIVIDED} pt-4">' + "".join(item(n) for n in rest) + "</ol></details>")
    return ('<div class="flex flex-col gap-6">'
            f'<p data-reveal class="{_EYEBROW}">Numbered sources</p>'
            + panel("References", body, id_="references", size="lg")
            + f'<div data-reveal class="flex flex-col gap-1 text-caption text-primary/70"><p>{esc(rendered)}</p></div></div>')


def consensus_page(market: Dict[str, Any], raw: Dict[str, Any], *, run: Dict[str, Any],
                   history: List[Dict[str, Any]], front_href: str, generated_at: Optional[str] = None,
                   model_used: Optional[str] = None, public: bool = False) -> str:
    """The Consensus analysis page as a full HTML document.

    ``raw`` is the stored run (``consensus_analysis_runs.raw_output``); ``run`` and ``history`` name the run on
    show and the runs listed as tabs; ``front_href`` is the front page's link (``/?days=30&view=v2``), from which
    every other link on the page is built. ``public`` leaves out the advice written for the run's organisation.
    """
    from urllib.parse import parse_qsl

    from app.services.market_foresight import _BRAND_SWAPS

    raw = raw if isinstance(raw, dict) else {}
    label = "Consensus analysis"
    q = dict(parse_qsl(front_href.lstrip("?/")))
    days = int(q.pop("days", 30) or 30)
    q.pop("view", None)
    ctx = lite_ctx(market, days=days, link_params=q, feed_params={} if market.get("is_public") else None,
                   period_txt=label)

    categories = _dicts(raw.get("categories"))
    refs: Dict[int, Dict[str, Any]] = {}
    for pos, art in enumerate(raw.get("article_list") or []):
        if isinstance(art, dict):
            try:
                refs[int(art.get("id") or pos + 1)] = art
            except (TypeError, ValueError):
                continue

    # The runs as tabs; two runs on one day are told apart by their time.
    tabs = []
    if len(history) > 1:
        dates = [str(r["created_at"])[:10] for r in history]
        for r in history:
            d = r["created_at"]
            same = dates.count(str(d)[:10]) > 1
            lbl = (d.strftime("%d %b %Y %H:%M" if same else "%d %b %Y") if hasattr(d, "strftime")
                   else str(d)[:16 if same else 10])
            tabs.append((lbl, f"{front_href}&page=consensus&run={r['id']}", r["id"] == run["id"]))
    runs_label = f"{label} runs"

    gen = str(generated_at or raw.get("generated_at") or "")
    model = model_used or raw.get("model_used") or ""
    n_articles = _int(raw.get("articles_analyzed") or raw.get("total_articles_found"))
    meta = []
    if gen:
        meta.append(gen[:19].replace("T", " "))
    if model:
        meta.append(f"model: {model}")
    if n_articles:
        meta.append(f"{n_articles} articles")
    if categories:
        meta.append(f"{len(categories)} categories")
    brand = os.getenv("REPORT_BRAND_EYEBROW", "WILEY HORIZONS").title()
    sub = "Cross-source convergence · Produced by AunooAI"

    top = hero(ctx, eyebrow=f"{brand} · {label}", title=market["name"], sub=sub, note=" · ".join(meta),
               filters=[(runs_label, tab_links(tabs, runs_label) if tabs else "")], titled=(runs_label,))
    # Her hero sets the subtitle and the meta line 8px apart in one block; hero() writes two paragraphs.
    note_ = " · ".join(meta)
    top = top.replace(
        f'<p data-reveal data-view-text="sub" class="max-w-measure text-body-l">{esc(sub)}</p>'
        f'<p data-reveal class="max-w-measure text-body text-on-dark/70">{esc(note_)}</p>',
        f'<div data-reveal class="flex flex-col gap-2"><p class="max-w-measure text-body-l">{esc(sub)}</p>'
        f'<p class="text-body text-on-dark/70">{esc(note_)}</p></div>')
    rendered = (f'Consensus Analysis rendered {datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")}'
                f" · AunooAI {brand} Foresight")
    sections = [s for s in (
        _categories(categories, refs, public) if categories else "",
        _insights(_dicts(raw.get("key_insights")), refs, public),
        _references(refs, rendered) if refs else "",
    ) if s]
    if not sections:
        sections = [empty("This run has no consensus categories.")]
    content = (top + '<div aria-hidden="true" class="h-12"></div>'
               '<section class="relative"><div data-reveal-group class="mx-auto box-content flex max-w-content '
               'flex-col px-6 pb-section-y gap-12"><div class="flex flex-col gap-section-y">'
               + "".join(sections) + f'</div>{ctx.get("shared_note") or ""}</div></section>')
    # The names as the site writes them (the old page applied the same swaps to its whole document).
    for old, new in _BRAND_SWAPS:
        content = content.replace(old, new)

    body = ('<header class="absolute inset-x-0 top-0 z-20">' + navbar(ctx, active="consensus") + "</header>"
            f'<main id="main">{content}</main>' + footer(ctx))
    body = rebase_links(body, ctx.get("base") or "")
    description = "Where the coverage of this market agrees, where it splits, and what it leaves out."
    page = document(f'{market["name"]} — {label}', description, body)
    return page.replace("</body>", f"<script>{_JS}</script></body>", 1)
