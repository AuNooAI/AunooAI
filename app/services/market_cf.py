"""The market front page in the Cyber Futurists design (aisocnews.com, from 10 Nov 2026).

Mariam's AI in the SOC rebuild (Astro + Tailwind, /home/orochford/sites/aisocnews) is the reference for the
look: each function here renders one of her components with the same Tailwind classes, from the data the
page builder in ``market_report_html`` already computes. Nothing here decides what is shown; it lays out
what ``build_market_report_v2`` hands over.

The CSS is her design tokens compiled by Tailwind, which scans THIS file for class names
(deploy/aisocnews-design, ``./build.sh``). So class names must appear whole in the source: write
``"bg-chip-orange"``, never ``f"bg-chip-{tone}"``. After adding or changing classes, run the build and commit
``market_cf_assets/site.css`` with the code.

A market turns the design on with ``config.design = "cf"``. Every other market keeps the v2 look.

What the old markup carried for other code is kept: ``n-story`` / ``n-social`` classes with ``data-src``
(the provenance lint in scripts/market_quality_daily.py), ``dev-N`` anchors (the Highlights evidence
links), the ``mm-tip`` / ``mm-data`` / ``mm-trial`` targets, the teaser markers, and both EU AI Act
Article 50 markers (the meta tag and the visible notice).
"""
from __future__ import annotations

import base64
import json
import os
import re
from datetime import datetime, timezone
from functools import lru_cache
from typing import Any, Dict, Iterable, List, Optional, Tuple
from urllib.parse import quote

from app.services.html_report_common import esc

_ASSETS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "market_cf_assets")


def enabled(market: Dict[str, Any]) -> bool:
    """Whether this market's pages use this design (``config.design == "cf"``)."""
    cfg = market.get("config") or {}
    if isinstance(cfg, str):
        try:
            cfg = json.loads(cfg)
        except ValueError:
            return False
    return (cfg or {}).get("design") == "cf"


@lru_cache(maxsize=1)
def site_css() -> str:
    with open(os.path.join(_ASSETS, "site.css"), encoding="utf-8") as fh:
        return fh.read()


@lru_cache(maxsize=32)
def _asset(name: str) -> str:
    with open(os.path.join(_ASSETS, name), encoding="utf-8") as fh:
        return fh.read()


@lru_cache(maxsize=32)
def _svg_uri(name: str) -> str:
    return "data:image/svg+xml;base64," + base64.b64encode(_asset(name).encode("utf-8")).decode("ascii")


# ---------------------------------------------------------------------------
# Small pieces
# ---------------------------------------------------------------------------

_EXTERNAL = re.compile(r"^(?:https?:)?//", re.I)
#: The public market sites. A link to one of them is a link on the same site even when it is written out in
#: full (the RFP framework at https://aisocnews.com/framework), so it stays in the same tab. MARKET_SITE_HOSTS
#: (comma-separated) replaces the list.
SITE_HOSTS = frozenset(h.strip().lower().removeprefix("www.") for h in (
    os.environ.get("MARKET_SITE_HOSTS") or "aisocnews.com,securingainews.com,exposuremanagementnews.com"
).split(",") if h.strip())
CHEVRON = ('<svg aria-hidden="true" viewBox="0 0 12 12" class="size-3 shrink-0 transition-transform duration-250 '
           'ease-out group-open/d:rotate-180"><path d="M2.5 4.5 6 8l3.5-3.5" fill="none" stroke="currentColor" '
           'stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"></path></svg>')
LINK = "tap-target rounded-button underline-offset-4 hover:underline focus-visible:focus-ring"
LINK_UNDERLINED = ("tap-target rounded-button text-primary underline underline-offset-4 decoration-primary/70 "
                   "hover:decoration-primary focus-visible:focus-ring")


def new_tab(html_text: str) -> str:
    """Links to another website open in a new tab (Mariam's middleware rule, 7 Nov 2026): every absolute
    http(s) link without a target gets target=_blank and rel=noopener noreferrer. Same-site links (?…, /…,
    #…), mailto: and tel: are left alone."""
    def fix(m: re.Match) -> str:
        tag = m.group(0)
        href = re.search(r'\shref="([^"]*)"', tag)
        if not href or not _EXTERNAL.match(href.group(1).strip()) or " target=" in tag:
            return tag
        host = re.sub(r"^(?:https?:)?//(?:www\.)?([^/:?#]+).*$", r"\1", href.group(1).strip(), flags=re.I).lower()
        if host in SITE_HOSTS:
            return tag
        tag = re.sub(r'\srel="[^"]*"', "", tag)
        return tag.replace("<a", '<a target="_blank" rel="noopener noreferrer"', 1)
    return re.sub(r"<a\b[^>]*>", fix, html_text)


def a(href: Optional[str], inner: str, cls: str = LINK, *, title: Optional[str] = None,
      extra: str = "") -> str:
    """A link, or the bare text when there is no href."""
    if not href:
        return inner
    t = f' title="{esc(title)}"' if title else ""
    return f'<a href="{_attr(href)}" class="{cls}"{t}{extra}>{inner}</a>'


#: Chip fills, the Figma "Chips" palette (Radix step 8). Never two of one family side by side.
CHIP_FILL = {
    "other": "bg-chip-other", "orange": "bg-chip-orange", "bronze": "bg-chip-bronze", "blue": "bg-chip-blue",
    "green": "bg-chip-green", "plum": "bg-chip-plum", "ruby": "bg-chip-ruby", "cyan": "bg-chip-cyan",
    "yellow": "bg-chip-yellow", "indigo": "bg-chip-indigo", "mauve": "bg-chip-mauve", "soc": "bg-chip-soc",
}
#: Each section's chip colour (Mariam's ``sectionTone``).
SECTION_TONE = {"analysis": "other", "moves": "orange", "wider": "bronze", "launches": "blue",
                "hiring": "green", "cases": "plum", "voices": "ruby", "social": "cyan", "research": "yellow",
                "featured": "plum", "sponsored": "other"}
#: The section marker's colour when its section is in view (Radix step 11 of the chip family).
SECTION_ACTIVE = {"orange": "#cc4e00", "bronze": "#7d5e54", "blue": "#0d74ce", "green": "#218358",
                  "plum": "#953ea3", "ruby": "#ca244d", "cyan": "#107d98", "yellow": "#9e6c00"}
SECTION_ICONS = ("analysis", "moves", "wider", "launches", "hiring", "cases", "voices", "social", "research")
#: Icons for the cells added to the live nine (Mariam, 24 Nov 2026): Phosphor Icons, fill weight (MIT), saved
#: beside the Figma ones under the card's id. They have no chip colour, so they stay dark when current.
SECTION_ICONS_ADDED = ("movers", "sponsored", "highlights", "investors", "market-map", "topics", "who-moved",
                       "attention", "influencers", "briefing")
#: The market's own colour (Mariam's "Markets we track" chips): the bars, the sparkline gradient and the map
#: dots. ``config.design_tone`` on the market picks it; AI SOC indigo is the default. Class names are whole
#: strings here because Tailwind scans this file for them.
MARKET_TONES = {"soc": ("bg-chip-soc", "var(--color-chip-soc)"),
                "aisec": ("bg-chip-aisec", "var(--color-chip-aisec)"),
                "ctem": ("bg-chip-ctem", "var(--color-chip-ctem)")}


def market_tone(market: Dict[str, Any]) -> str:
    cfg = market.get("config") or {}
    if isinstance(cfg, str):
        try:
            cfg = json.loads(cfg)
        except ValueError:
            cfg = {}
    tone = str((cfg or {}).get("design_tone") or "soc")
    return tone if tone in MARKET_TONES else "soc"


def chip(text_: str, tone: str = "other") -> str:
    fill = CHIP_FILL.get(tone, "bg-chip-other")
    return (f'<span class="inline-flex items-center gap-1 rounded-nav px-3 py-1.5 text-body text-primary '
            f'md:whitespace-nowrap {fill}">{esc(text_)}</span>')


def vendor_name(name: str, logos: Optional[Dict[str, str]] = None, *, strong: bool = False,
                href: Optional[str] = None) -> str:
    """A vendor's mark (or its brand-colour dot) and name, inline."""
    from app.services.market_report_html import _colour

    uri = (logos or {}).get(name or "")
    if uri:
        mark = (f'<img src="{uri}" alt="" width="18" height="18" loading="lazy" '
                'class="size-4.5 shrink-0 rounded-xs object-contain">')
    else:
        c = _colour(logos, name)
        mark = (f'<span aria-hidden="true" class="size-2 shrink-0 rounded-full bg-(--dot)" '
                f'style="--dot:{c}"></span>') if c else ""
    cls = "inline-flex items-center gap-1.5 align-middle" + (" font-medium" if strong else "")
    inner = f"{mark}<span>{esc(name)}</span>"
    if href:
        return (f'<a href="{_attr(href)}" class="{cls} tap-target rounded-button underline-offset-4 '
                f'hover:underline focus-visible:focus-ring">{inner}</a>')
    return f'<span class="{cls}">{inner}</span>'


def dev_vendors(dev: Dict[str, Any], logos: Optional[Dict[str, str]]) -> str:
    names = [v.get("vendor") or "" for v in dev.get("vendors") or []]
    return ", ".join(vendor_name(n, logos) for n in names if n)


def trend_delta(direction: Optional[str], value: str = "", title: Optional[str] = None,
                text_: str = "") -> str:
    """The arrow and figure for a change (the Analytics Bento's Delta): no colour, the live wording in
    the tooltip and for screen readers. ``direction`` is up, down, same, or None for a plain tag."""
    arrow = direction in ("up", "down")
    spoken = title or (f"up {value}" if direction == "up" else f"down {value}" if direction == "down"
                       else "same place as last week" if direction == "same" else text_)
    svg = ('<svg viewBox="0 0 12 12" aria-hidden="true" class="size-2.75 shrink-0'
           + (' rotate-180' if direction == "down" else '') + '"><path d="M6 10.5V1.5M2 5.5l4-4 4 4" '
           'fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" '
           'stroke-linejoin="round"></path></svg>') if arrow else ""
    shown = value if arrow else (text_ or ("=" if direction == "same" else ""))
    t = f' title="{esc(title)}"' if title else ""
    return (f'<span{t} class="relative inline-flex items-center gap-0.75 font-medium whitespace-nowrap '
            f'tabular-nums">{svg}<span aria-hidden="true">{esc(shown)}</span>'
            f'<span class="sr-only">{esc(spoken)}</span></span>')


def button(label: str, href: str, *, variant: str = "primary", size: str = "lg",
           arrow: Optional[str] = None, external: bool = False) -> str:
    """Button.astro: a link styled as a button. Variants used here: primary (pink), dark, outline-dark."""
    v = {"primary": "bg-button-primary text-surface-hero hover:brightness-105",
         "dark": "bg-surface-dark text-on-dark hover:bg-heading",
         "outline-dark": "bg-on-dark/8 text-on-dark hover:bg-on-dark/12",
         "secondary": "bg-button-fill text-primary hover:brightness-95"}[variant]
    s = {"lg": "px-panel py-3.5 text-button-snug", "md": "px-panel py-3.5 text-button",
         "xs": "px-4 py-2.5 text-button"}[size]
    arr = (f'<span aria-hidden="true" class="transition-[translate] duration-150 ease-out '
           f'motion-safe:group-hover/btn:translate-x-0.5">{arrow}</span>') if arrow else ""
    ext = ' target="_blank" rel="noopener noreferrer"' if external else ""
    return (f'<a href="{_attr(href)}"{ext} class="group/btn relative isolate inline-flex max-w-full items-center '
            'justify-center gap-2 overflow-hidden rounded-button text-center transition-[scale,background-color,'
            'color,filter] duration-150 ease-out focus-visible:focus-ring motion-safe:active:scale-98 '
            f'md:shrink-0 md:whitespace-nowrap {v} {s}">{esc(label)}{arr}</a>')


def soft_button(inner: str, href: str, *, dark: bool = False, size: str = "lg", title: Optional[str] = None) -> str:
    """Button.astro's "outline" variant: no stroke, a soft fill tinted for its surface. ``inner`` is html."""
    v = "bg-on-dark/8 text-on-dark hover:bg-on-dark/12" if dark else "bg-button-fill text-primary hover:brightness-95"
    sz = {"lg": "px-panel py-3.5 text-button-snug", "sm": "px-5 py-3 text-button"}[size]
    t = f' title="{esc(title)}"' if title else ""
    return (f'<a href="{_attr(href)}"{t} class="group/btn relative isolate inline-flex max-w-full items-center '
            'justify-center gap-2 overflow-hidden rounded-button text-center transition-[scale,background-color,'
            'color,filter] duration-150 ease-out focus-visible:focus-ring motion-safe:active:scale-98 '
            f'md:shrink-0 md:whitespace-nowrap {v} {sz}">{inner}</a>')


def back_button(href: str, *, dark: bool = False) -> str:
    return soft_button('<span class="inline-flex items-center gap-2"><span aria-hidden="true">←</span>Back</span>',
                       href, dark=dark, size="sm" if dark else "lg")


def tab_links(items: List[Tuple[str, str, bool]], aria_label: str, *, tone: str = "dark") -> str:
    """Tabs that switch pages (the period and vendor filters): one bar, the current option filled.
    ``items`` = (label, href, current) or (label, href, current, icon html)."""
    bar = "bg-surface-card-dark" if tone == "dark" else "bg-surface-page"
    item = ("text-on-dark/70 hover:text-nav-hover aria-[current=page]:bg-surface-page "
            "aria-[current=page]:text-primary") if tone == "dark" else (
            "text-primary/70 hover:text-primary aria-[current=page]:bg-surface-dark "
            "aria-[current=page]:text-on-dark")
    links = "".join(
        f'<a href="{_attr(it[1])}"' + (' aria-current="page"' if it[2] else "")
        + f' class="inline-flex h-9 pointer-coarse:h-11 items-center gap-1.5 rounded-button px-4 text-caption font-medium '
        f'whitespace-nowrap transition-colors duration-150 ease-out focus-visible:focus-ring {item}">'
        f'{it[3] if len(it) > 3 else ""}{esc(it[0])}</a>'
        for it in items)
    return (f'<div class="max-w-full overflow-x-auto"><nav aria-label="{esc(aria_label)}" '
            f'class="inline-flex items-center gap-0.5 rounded-button p-1 {bar}">{links}</nav></div>')


def tab_switch(group: str, labels: List[str], aria_label: str, *, tone: str = "light",
               surface: str = "page") -> str:
    """Tabs that switch between views on the page (``data-switch-panel="<group>:<i>"``, the first shown).
    Without script the first view stays, which is the default."""
    bar = ("bg-surface-card-dark" if tone == "dark" else
           "bg-surface-card" if surface == "card" else "bg-surface-page")
    item = ("text-on-dark/70 hover:text-nav-hover aria-pressed:bg-surface-page aria-pressed:text-primary"
            if tone == "dark" else
            "text-primary/70 hover:text-primary aria-pressed:bg-surface-dark aria-pressed:text-on-dark")
    buttons = "".join(
        f'<button type="button" data-switch="{esc(group)}" data-index="{i}" '
        f'aria-pressed="{"true" if i == 0 else "false"}" class="inline-flex h-9 pointer-coarse:h-11 items-center '
        'rounded-button px-4 text-caption font-medium whitespace-nowrap transition-colors duration-150 ease-out '
        f'focus-visible:focus-ring {item}">{esc(lbl)}</button>'
        for i, lbl in enumerate(labels))
    return (f'<div class="max-w-full overflow-x-auto"><div role="group" aria-label="{esc(aria_label)}" '
            f'class="inline-flex items-center gap-0.5 rounded-button p-1 {bar}">{buttons}</div></div>')


def switch(group: str, label: str, *, cls: str = "") -> str:
    """Switch.astro (Mariam, 24 Nov 2026): an on/off control. Tabs stay for choosing between views; a yes/no
    choice is a switch. A 44x24 track with a thumb that slides; the label is part of the button. It shows one
    of two views of a card: ``data-switch-panel="<group>:0"`` (off, the default) and ``"<group>:1"`` (on,
    hidden). Several switches may share a group (a card and its overlay): they stay in step. Without script
    the off view stays."""
    return (f'<button type="button" role="switch" aria-checked="false" data-switch="{esc(group)}" '
            'class="group/sw inline-flex min-h-11 items-center gap-3 rounded-button text-left text-caption text-primary '
            f'focus-visible:focus-ring {cls}"><span aria-hidden="true" class="relative h-6 w-11 shrink-0 rounded-full '
            'bg-line-dashed transition-colors duration-150 ease-out group-aria-checked/sw:bg-surface-dark">'
            '<span class="absolute top-0.5 left-0.5 size-5 rounded-full bg-surface-card-alt transition-[translate] '
            'duration-250 ease-out group-aria-checked/sw:translate-x-5 motion-reduce:transition-none"></span></span>'
            f'{esc(label)}</button>')


def incumbents_label(n: Optional[int]) -> str:
    """The label of the incumbents switch: "Include incumbents (19)" (Mariam's wording, 24 Nov 2026)."""
    return f"Include incumbents ({n})" if n else "Include incumbents"


#: The period tabs read as words (Mariam, 24 Nov 2026), so the filters need no visible title. The periods are
#: rolling days, not calendar periods; the wording is hers and Oliver's choice.
PERIOD_LABELS = {7: "This week", 30: "This month", 90: "This quarter"}


def period_label(days: int) -> str:
    return PERIOD_LABELS.get(int(days), f"{days} days")


def disclosure(closed: str, opened: str, inner: str, *, cls: str = "", summary_cls: str = "pt-5",
               body_cls: str = "") -> str:
    """"Show N more" / "All N": a <details> whose label flips when open."""
    return (f'<details class="group/d {cls}"><summary class="tap-target flex cursor-pointer list-none items-center '
            f'gap-1.5 self-start rounded-button text-button focus-visible:focus-ring '
            f'[&::-webkit-details-marker]:hidden {summary_cls}"><span class="group-open/d:hidden">{closed}</span>'
            f'<span class="hidden group-open/d:inline">{opened}</span>{CHEVRON}</summary>'
            f'<div class="{body_cls}">{inner}</div></details>')


DIVIDED = "[&>*+*]:border-t [&>*+*]:border-dashed [&>*+*]:border-button-fill"


def panel(title: str, body: str, *, id_: Optional[str] = None, more: Optional[Tuple[str, str]] = None,
          intro: Optional[str] = None, strip: Optional[str] = None, size: str = "md",
          divided: bool = False, cls: str = "", heading_html: Optional[str] = None, fill: bool = False) -> str:
    """Panel.astro: a light card with an h2, an optional "All N →" link, the intro, a strip line and the
    content. ``size`` lg = 40px titles and 32px padding; md = data cards (h2 at H3 size, 24px padding)."""
    lg = size == "lg"
    ident = (f' id="{esc(id_)}" tabindex="-1" aria-labelledby="{esc(id_)}-title"' if id_ else "")
    title_id = f' id="{esc(id_)}-title"' if id_ else ""
    more_html = ""
    if more:
        label, href = more
        more_html = (f'<a href="{_attr(href)}" class="group tap-target inline-flex shrink-0 items-center gap-1.5 '
                     f'rounded-button text-button whitespace-nowrap focus-visible:focus-ring">{esc(label)}'
                     f'<span class="sr-only">: {esc(title)}</span><span aria-hidden="true" class="transition-'
                     '[translate] duration-250 ease-out motion-safe:group-hover:translate-x-0.5">→</span></a>')
    head_cls = "text-heading-m-strong md:text-h2" if lg else "text-h3"
    return (f'<section{ident} data-reveal class="flex scroll-mt-24 flex-col rounded-md bg-surface-card text-primary '
            f'outline-none {"gap-6 p-6 md:p-8" if lg else "gap-5 p-6"} {cls}">'
            '<div class="flex flex-col gap-3"><div class="flex items-baseline justify-between gap-4">'
            + (heading_html or f'<h2{title_id} class="{head_cls} text-heading">{esc(title)}</h2>')
            + more_html + "</div>"
            + (f'<p class="{"" if fill else "max-w-measure "}text-body text-primary/70">{esc(intro)}</p>' if intro else "")
            + (f'<p class="text-body">{strip}</p>' if strip else "")
            + f'</div><div class="flex flex-col {DIVIDED if divided else ""}">{body}</div></section>')


def empty(text_: str) -> str:
    return f'<p class="text-body text-primary/70">{esc(text_)}</p>'


# ---------------------------------------------------------------------------
# Stories and posts
# ---------------------------------------------------------------------------

def _support_parts(dev: Dict[str, Any]) -> List[Tuple[str, str]]:
    """The records behind a development as (label, links html) pairs ("More", "Social"), with the same
    labelling rules as the v2 page (``_evidence_label``)."""
    from app.services.market_report_html import _evidence_label

    rows = [r for r in (dev.get("evidence") or []) if r.get("uri")]
    if not rows:
        measured = [r for r in (dev.get("evidence") or []) if r.get("voice") == "measured"]
        if measured:
            return [("Source", esc(measured[0].get("title") or "platform data"))]
        held = int(dev.get("evidence_count") or 0)
        return [("Source", f'{held} record{"" if held == 1 else "s"} held, none with a public link')] if held else []
    seen: set = set()
    records = [r for r in rows if r.get("voice") == "owned" or not r.get("social")]
    talk = [r for r in rows if r not in records]

    def links(items: List[Dict[str, Any]]) -> str:
        return ", ".join(a(r["uri"], esc(_evidence_label(r, seen)), LINK_UNDERLINED) for r in items)
    out = []
    if records:
        out.append(("Source" if len(records) == 1 and not talk else "More", links(records)))
    if talk:
        out.append(("Social", links(talk)))
    return out


def _support_lines(dev: Dict[str, Any]) -> str:
    """The same records as light caption lines, one per label."""
    return "".join(f'<p class="text-caption text-primary/70"><span>{label}:</span> {html_}</p>'
                   for label, html_ in _support_parts(dev))


#: Left out of a story's meta line as the usual case (Mariam, 23 Nov 2026); two or more sources and
#: independent reporting stay, since those are worth knowing.
_META_USUAL = ("1 source", "Vendor sources only")


def _byline(parts: Iterable[str]) -> str:
    bits = [p for p in parts if p]
    return f'<p class="text-caption text-primary/70">{" · ".join(bits)}</p>' if bits else ""


def photo(image: str, cls: str = "") -> str:
    """A card photo that is never cropped or stretched: the whole image sits in the frame over a blurred copy
    of itself. Publishers send 1.9:1 link cards, square and 4:5 LinkedIn images; a plain crop to the frame cut
    the logo or the headline off the square and tall ones. The page script switches an image whose shape is
    within 12% of its frame back to filling it, so near-fits lose no thin bars."""
    src = esc(image)
    return (f'<div class="cf-photo {cls}">'
            f'<img src="{src}" alt="" aria-hidden="true" loading="lazy" referrerpolicy="no-referrer" '
            'class="cf-photo-bg">'
            f'<img src="{src}" alt="" loading="lazy" referrerpolicy="no-referrer" class="cf-photo-fg"></div>')


def story(dev: Dict[str, Any], tone: str, *, images: Optional[Dict[str, str]] = None,
          logos: Optional[Dict[str, str]] = None, tag: Optional[str] = None, cls: str = "",
          side: bool = False, fill: bool = False) -> str:
    """StoryItem: photo on top (16:9), tag chip, title, summary and one meta line: vendor, date and the
    sources as links (Mariam, 23 Nov 2026; it was a byline and a separate sources line). ``side``: from md
    the photo is a 192px thumbnail right of the text (the front page's news rows, 24 Nov 2026)."""
    from app.services.market_report_html import (_clip, _dev_anchor, _dev_date, _dev_image, _dev_sources,
                                                 _development_summary_for_display, _summary_unless_duplicate, _v2_tag)

    image = _dev_image(dev, images)
    summary = _summary_unless_duplicate(dev)
    top = next((e for e in (dev.get("evidence") or []) if e.get("uri")), None)
    title = esc(dev.get("headline") or "")
    if top:
        title = a(top["uri"], title, "rounded-button underline-offset-4 hover:underline focus-visible:focus-ring")
    support = _support_parts(dev)
    meta = [dev_vendors(dev, logos), esc(_dev_date(dev))]
    meta += [esc(x) for x in (_dev_sources(dev), dev.get("provenance_label") or "") if x and x not in _META_USUAL]
    if support:
        meta.append(f"<span>{support[0][0]}:</span> {support[0][1]}")
    later = "".join(f'<p class="text-caption text-primary/70"><span>{label}:</span> {html_}</p>'
                    for label, html_ in support[1:])
    return (f'<article id="{_dev_anchor(dev)}" class="n-story flex scroll-mt-24 flex-col gap-4 py-6 first:pt-0 '
            f'last:pb-0 {"md:flex-row md:items-start md:gap-6 " if side else ""}{cls}" '
            f'data-src="{esc(dev.get("headline_source") or "")}"'
            f'{_publication_attrs(dev)}>'
            + (photo(image, "aspect-video w-full rounded-nav bg-surface-card-alt"
                     + (" md:order-last md:w-48 md:shrink-0" if side else "")) if image else "")
            + '<div class="flex min-w-0 flex-1 flex-col items-start gap-3">'
            + chip(tag or _v2_tag(dev), tone)
            + f'<h3 class="text-h4 text-heading text-balance">{title}</h3>'
            + (f'<p class="{"" if fill else "max-w-measure "}text-body">'
               f'{esc(_development_summary_for_display(dev, summary, 320))}</p>' if summary else "")
            + _byline(meta) + later + "</div></article>")


def _publication_attrs(dev):
    version = dev.get("approved_claim_version")
    if not version:
        return ""
    return f' data-claim="{esc(version)}" data-event-id="{esc(dev["event_id"])}"'


def featured_story(dev: Dict[str, Any], *, images: Optional[Dict[str, str]] = None,
                   logos: Optional[Dict[str, str]] = None) -> str:
    """FeaturedStory: the lead development, a wide card with the photo on the right (on top below lg)."""
    from app.services.market_report_html import (_clip, _dev_anchor, _dev_date, _dev_image, _dev_sources,
                                                 _norm_words, _development_summary_for_display, _summary_unless_duplicate, _v2_tag)

    image = _dev_image(dev, images, previews=False)
    summary = _summary_unless_duplicate(dev)
    why = dev.get("why_it_matters") or ""
    if why and summary and _norm_words(why.rstrip("…."))[:80] in _norm_words(summary):
        why = ""
    return (f'<article id="{_dev_anchor(dev)}" data-reveal data-src="{esc(dev.get("headline_source") or "")}" '
            'class="n-story grid scroll-mt-24 grid-cols-1 overflow-hidden rounded-md bg-surface-card text-primary'
            + (' lg:grid-cols-2' if image else '') + '"' + _publication_attrs(dev) + '>'
            + (photo(image, "aspect-video bg-surface-dark lg:order-2 lg:aspect-auto") if image else "")
            + '<div class="flex flex-col items-start gap-4 p-6 md:p-8 lg:p-10">'
            + chip(f"Featured development · {_v2_tag(dev)}", "plum")
            + f'<h2 class="text-title text-heading text-balance">{esc(dev.get("headline") or "")}</h2>'
            + (f'<p class="max-w-measure text-body">{esc(_development_summary_for_display(dev, summary, 480))}</p>' if summary else "")
            + (f'<p class="max-w-measure text-body">{esc(why)}</p>' if why else "")
            + _byline([dev_vendors(dev, logos), esc(_dev_date(dev)), esc(_dev_sources(dev)),
                       esc(dev.get("provenance_label") or "")])
            + _support_lines(dev) + "</div></article>")


def piece_story(piece_row: Dict[str, Any], link_params: Dict[str, Any], *, lead: bool = False,
                cls: str = "") -> str:
    """One of our own pieces (Analysis): our bylined writing, data-src="analysis"."""
    from app.services import market_briefing as mbr
    from app.services.market_report_html import _clip, _piece_href, _piece_tag, _piece_when, _plain

    opening = _plain(mbr.feed_summary(piece_row.get("report_content") or ""))
    href = _piece_href(link_params, piece_row)
    title = a(href, esc(piece_row.get("title") or ""),
              "rounded-button underline-offset-4 hover:underline focus-visible:focus-ring")
    byline = (f'{esc(mbr.provenance_line(piece_row))} · {esc(_piece_when(piece_row))} · '
              + a(href, "Read →", "tap-target rounded-button font-medium text-primary underline-offset-4 "
                  "hover:underline focus-visible:focus-ring"))
    if lead:
        return ('<article data-reveal data-src="analysis" class="n-story flex flex-col items-start gap-4 rounded-md '
                'bg-surface-card p-6 text-primary md:p-8 lg:p-10">' + chip(_piece_tag(piece_row), "plum")
                + f'<h2 class="text-title text-heading text-balance">{title}</h2>'
                + (f'<p class="max-w-measure text-body">{esc(_clip(opening, 480))}</p>' if opening else "")
                + f'<p class="text-caption text-primary/70">{byline}</p></article>')
    return (f'<article data-src="analysis" class="n-story flex flex-col gap-4 py-6 first:pt-0 last:pb-0 {cls}">'
            '<div class="flex min-w-0 flex-1 flex-col items-start gap-3">' + chip(_piece_tag(piece_row), "other")
            + f'<h3 class="text-h4 text-heading text-balance">{title}</h3>'
            + (f'<p class="max-w-measure text-body">{esc(_clip(opening, 260))}</p>' if opening else "")
            + f'<p class="text-caption text-primary/70">{byline}</p></div></article>')


def _row_list(rows: List[Tuple[str, str, str, bool]]) -> str:
    """Vendor rows inside a story (hiring, headcount): name, label line, value; blurred when withheld."""
    return ('<ul class="flex w-full flex-col">' + "".join(
        '<li class="flex items-start justify-between gap-4 border-b border-dashed border-button-fill py-3 '
        f'last:border-b-0"><div class="flex flex-col gap-0.5">{who}'
        + (f'<span class="text-caption text-primary/70{" n-blur blur-xs" if blur else ""}"'
           f'{" aria-hidden=\"true\"" if blur else ""}>{esc(label)}</span>' if label else "")
        + f'</div><span class="text-caption whitespace-nowrap tabular-nums{" n-blur blur-xs" if blur else ""}" '
        f'aria-hidden="true">{esc(value)}</span></li>'
        for who, label, value, blur in rows) + "</ul>")


def hiring_story(devs: List[Dict[str, Any]], *, total: Optional[int] = None,
                 logos: Optional[Dict[str, str]] = None, cls: str = "") -> str:
    """The vendors above the hiring floor as one story: vendor, role mix, open roles (data-src="data")."""
    from app.services.market_report_html import _dev_anchor, massess_min_openings

    if not devs:
        return ""
    rows = []
    for d in devs:
        attrs = d.get("attributes") or {}
        mix = ", ".join(f"{k} {v}" for k, v in sorted((attrs.get("by_function") or {}).items(),
                                                       key=lambda kv: -kv[1])[:3])
        openings = str(attrs.get("openings", ""))
        blur = bool(d.get("withheld"))
        if blur:
            mix, openings = re.sub(r"\d", "8", mix), re.sub(r"\d", "8", openings)
        rows.append((dev_vendors(d, logos) or "", mix, f"{openings} open roles", blur))
    title = (f"Top {len(devs)} by open roles" if total and total > len(devs) else
             f'{len(devs)} vendor{"" if len(devs) == 1 else "s"} with {massess_min_openings()} or more open roles')
    return (f'<article id="{_dev_anchor(devs[0])}" data-src="data" class="n-story flex scroll-mt-24 flex-col gap-4 '
            f'py-6 first:pt-0 last:pb-0 {cls}"><div class="flex min-w-0 flex-1 flex-col items-start gap-3">'
            + chip("Hiring", "green") + f'<h3 class="text-h4 text-heading text-balance">{esc(title)}</h3>'
            + '<p class="text-caption text-primary/70">Job listings · open now</p>' + _row_list(rows)
            + "</div></article>")


def headcount_story(heads: List[Dict[str, Any]], *, logos: Optional[Dict[str, str]] = None,
                    cls: str = "") -> str:
    """LinkedIn headcount moves of 10% or more, one row per vendor (same arithmetic as ``_v2_hiring``)."""
    from app.services.market_report_html import _dev_date, _signed

    if not heads:
        return ""
    rows = []
    for d in heads:
        attrs = d.get("attributes") or {}
        prev, latest = attrs.get("previous", attrs.get("from")), attrs.get("latest", attrs.get("to"))
        detail = (f"{prev} to {latest} on LinkedIn" if prev is not None and latest is not None
                  else "LinkedIn headcount")
        pct_value = attrs.get("pct")
        if (pct_value is None and isinstance(prev, (int, float)) and isinstance(latest, (int, float)) and prev):
            pct_value = round((float(latest) - float(prev)) / float(prev) * 100, 1)
        pct = f"{_signed(pct_value)}%"
        blur = bool(d.get("withheld"))
        if blur:
            detail, pct = re.sub(r"\d", "8", detail), re.sub(r"\d", "8", pct)
        rows.append((dev_vendors(d, logos) or "", f"{detail} · {_dev_date(d)}", pct, blur))
    n = len(heads)
    return (f'<article data-src="data" class="n-story flex flex-col gap-4 py-6 first:pt-0 last:pb-0 {cls}">'
            '<div class="flex min-w-0 flex-1 flex-col items-start gap-3">' + chip("Headcount", "green")
            + f'<h3 class="text-h4 text-heading text-balance">{n} vendor{"" if n == 1 else "s"} whose LinkedIn '
            'headcount moved 10% or more</h3>' + _row_list(rows) + "</div></article>")


def post(meta: str, quote_: str, href: str, *, cited: str = "", src: str = "quote", cls: str = "") -> str:
    """PostItem: the meta line over the quote, which links to the post; long posts clamp to five lines."""
    return (f'<article data-src="{esc(src)}" class="n-social flex flex-col gap-2 py-6 first:pt-0 last:pb-0 {cls}">'
            f'<p class="text-caption text-primary/70">{esc(meta)}</p>'
            '<p class="text-body-l">' + a(href, esc(quote_), "relative line-clamp-5 rounded-button "
                                          "underline-offset-4 hover:underline focus-visible:focus-ring") + "</p>"
            + (f'<p class="flex flex-wrap items-center gap-1.5 text-caption text-primary/70">{cited}</p>'
               if cited else "") + "</article>")


def voice_posts(rows: List[Dict[str, Any]]) -> List[str]:
    from app.services.market_report_html import _day, _opening_quote, _river_source

    out = []
    for r in rows:
        when = _day(r.get("published")) if r.get("published") else ""
        out.append(post(_river_source(r) + (f" · {when}" if when else ""), _opening_quote(r) or r["uri"], r["uri"]))
    return out


def highlight_posts(highlights: List[Dict[str, Any]]) -> List[str]:
    """The most shared posts, after the Social panel's newest ones."""
    from app.services import market_assessment as massess
    from app.services.market_report_html import _PLATFORM_NAMES, _clip

    out = []
    for h in highlights:
        plat = _PLATFORM_NAMES.get(str(h.get("platform") or "").lower(), h.get("platform") or "")
        who = f'@{h["author"]} on {plat}' if h.get("author") else str(h.get("platform") or "")
        out.append(post(f'{who} · {int(h.get("engagement") or 0)} reactions · most shared',
                        _clip(massess.plain_letters(h.get("quote") or ""), 200), h["uri"]))
    return out


def research_items(items: List[Dict[str, Any]], logos: Optional[Dict[str, str]] = None) -> List[str]:
    """Reports vendors cite (with the vendors named), then the analyst firms' own posts (data-src="publisher")."""
    from app.services.market_report_html import _clip, _day

    groups = [i for i in items if i.get("item") == "group" and i.get("tracked", True) and i.get("named", True)]
    posts = [i for i in items if i.get("item") == "post"]
    out = []
    for g in groups:
        cited = f'cited {_day(g["latest"])}' if g.get("latest") else ""
        meta = " · ".join(x for x in (g.get("firm"), g.get("family"), cited) if x)
        citers = [v for v in g["vendors"] if v.get("tracked", True)]
        named = [v for v in citers if v.get("position")]
        word = "Named" if named and len(named) == len(citers) else "Cited by"
        vendors = ", ".join(
            '<span class="text-primary">' + vendor_name(v["vendor"] + (f' ({v["position"]})' if v.get("position") else ""),
                                                        None, href=v["uri"]) + "</span>"
            for v in citers)
        out.append(post(meta, _clip(g["label"], 160), g["uri"], cited=f"{word} {vendors}", src="publisher"))
    for r in posts:
        when = _day(r.get("published")) if r.get("published") else ""
        meta = " · ".join(x for x in (r.get("firm"), r.get("research_kind"), when) if x)
        out.append(post(meta, _clip(r.get("title") or r["uri"], 220), r["uri"], src="publisher"))
    return out


def highlights(findings: List[Dict[str, Any]], devs_by_id: Dict[str, Dict[str, Any]], *,
               opened: bool = False, fill: bool = False) -> str:
    """Highlights: numbered findings that open to the statement and the evidence (links jump to the story)."""
    from app.services.market_report_html import _clip, _dev_anchor

    items = []
    for i, f in enumerate(findings):
        linked = [devs_by_id[x] for x in (f.get("developments") or []) if x in devs_by_id]
        ev = []
        for e in f.get("evidence") or []:
            dev = next((d for d in linked if e.startswith(d["headline"])), None)
            if dev:
                ev.append(f'<li>{a("#" + _dev_anchor(dev), esc(dev["headline"]), LINK_UNDERLINED)}'
                          f'<span class="text-primary/70">{esc(e[len(dev["headline"]):])}</span></li>')
            else:
                ev.append(f'<li class="text-primary/70">{esc(e)}</li>')
        named = " ".join(f.get("evidence") or [])
        if linked and len(linked) <= 5 and not all(d["headline"] in named for d in linked):
            ev.append('<li class="text-primary/70">Developments: ' + ", ".join(
                a("#" + _dev_anchor(d), esc(_clip(d["headline"], 48)), LINK_UNDERLINED) for d in linked[:5]) + "</li>")
        if f.get("coverage"):
            ev.append(f'<li class="text-primary/70">{esc(f["coverage"])}</li>')
        items.append(
            f'<li class="{"border-t border-dashed border-button-fill" if i else ""}">'
            f'<details class="group/d"{" open" if opened else ""}><summary class="flex cursor-pointer list-none '
            'items-start gap-4 rounded-button py-4 focus-visible:focus-ring [&::-webkit-details-marker]:hidden">'
            f'<span aria-hidden="true" class="w-6 shrink-0 text-body text-primary/70 tabular-nums">{i + 1}</span>'
            f'<span class="flex-1 text-body-l">{esc(f["headline"])}</span><span class="mt-2">{CHEVRON}</span>'
            '</summary><div class="flex flex-col gap-3 pb-4 pl-10">'
            f'<p class="{"" if fill else "max-w-measure "}text-body">{esc(f.get("body") or "")}</p>'
            + (f'<ul class="flex flex-col gap-2 text-caption">{"".join(ev)}</ul>' if ev else "")
            + "</div></details></li>")
    return f'<ol class="flex flex-col">{"".join(items)}</ol>'


# ---------------------------------------------------------------------------
# Data cards
# ---------------------------------------------------------------------------

def _smooth(pts: List[Tuple[float, float]]) -> str:
    """The Analytics Bento's curve (Catmull-Rom, k = 0.18) through the points."""
    n = len(pts)
    if n < 2:
        return ""
    g = lambda i: pts[max(0, min(n - 1, i))]  # noqa: E731
    d = f"M{pts[0][0]:.1f},{pts[0][1]:.1f}"
    for i in range(n - 1):
        p0, p1, p2, p3, k = g(i - 1), g(i), g(i + 1), g(i + 2), 0.18
        d += (f"C{p1[0] + (p2[0] - p0[0]) * k:.1f},{p1[1] + (p2[1] - p0[1]) * k:.1f} "
              f"{p2[0] - (p3[0] - p1[0]) * k:.1f},{p2[1] - (p3[1] - p1[1]) * k:.1f} {p2[0]:.1f},{p2[1]:.1f}")
    return d


_SPARK_ID = [0]


def trend_spark(points: List[Optional[float]], *, w: int = 96, h: int = 36, tone: str = "soc") -> str:
    """TrendSpark, drawn on the server: the smooth line in a gradient (AI SOC indigo into the pink) that
    draws in, a fading area under it and the end dot. A week the vendor was not rated is left out."""
    vals = [(i, float(v)) for i, v in enumerate(points) if v is not None]
    if not vals:
        return ""
    lo, hi = min(v for _, v in vals), max(v for _, v in vals)
    span = (hi - lo) or 1.0
    pad = 4
    X = lambda i: pad + (i / max(1, len(points) - 1)) * (w - 2 * pad)  # noqa: E731
    Y = lambda v: pad + (1 - (v - (lo - span * 0.15)) / (span * 1.3)) * (h - 2 * pad)  # noqa: E731
    P = [(X(i), Y(v)) for i, v in vals]
    first, last = vals[0][1], vals[-1][1]
    label = (f"Momentum {last:.0f} this week" if len(points) == 1
             else f"Momentum {first:.0f} to {last:.0f} over {len(points)} weeks")
    _SPARK_ID[0] += 1
    sid = f"sp{_SPARK_ID[0]}"
    d = _smooth(P)
    lx, ly = P[-1]
    body = ""
    if d:
        body = (f'<path d="{d}L{lx:.1f},{h}L{P[0][0]:.1f},{h}Z" fill="url(#{sid}a)"></path>'
                f'<path d="{d}" pathLength="1" fill="none" stroke="url(#{sid}l)" stroke-width="2" '
                'stroke-linecap="round" class="cf-spark-line"></path>')
    return (f'<svg width="{w}" height="{h}" viewBox="0 0 {w} {h}" class="block overflow-visible" role="img" '
            f'aria-label="{esc(label)}"><title>{esc(label)}</title><defs>'
            f'<linearGradient id="{sid}l" x1="0" x2="1" y1="0" y2="0"><stop offset="0" '
            f'style="stop-color:{MARKET_TONES[tone][1]}"></stop><stop offset="1" style="stop-color:'
            'var(--color-accent-highlight)"></stop></linearGradient>'
            f'<linearGradient id="{sid}a" x1="0" x2="0" y1="0" y2="1"><stop offset="0" style="stop-color:'
            'var(--color-accent-highlight);stop-opacity:.22"></stop><stop offset="1" style="stop-color:'
            'var(--color-accent-highlight);stop-opacity:0"></stop></linearGradient></defs>'
            f'{body}<circle cx="{lx:.1f}" cy="{ly:.1f}" r="3.5" style="fill:var(--color-accent-highlight)" '
            'stroke="var(--color-surface-card)" stroke-width="1.5"></circle></svg>')


_CHART_COLS = ("grid grid-cols-[--spacing(10)_1fr_auto] items-center gap-x-4 "
               "md:grid-cols-[--spacing(10)_--spacing(12)_1fr_--spacing(14)_--spacing(14)_--spacing(24)_--spacing(22)]")


def movers_chart(chart: Dict[str, Any], logos: Optional[Dict[str, str]], *, map_href: Optional[str],
                 title: str, vendor_href=None, heading: str = "h2", tone: str = "soc") -> str:
    """MoversChart: the weekly Top 40 as a table from md (rank, move, vendor, last week, peak, trend,
    momentum), folded to one caption line on phones. The top 10 show; the rest open below."""
    from datetime import timedelta

    from app.services.market_report_html import _cap
    from app.services.market_chart import _ordinal

    rows = chart.get("rows") or []
    week = chart.get("week_start")
    if not rows or week is None:
        return ""
    end = week + timedelta(days=6)
    span = (f"{week.day} {week.strftime('%b')} – {end.day} {end.strftime('%b')}"
            if week.month != end.month else f"{week.day}–{end.day} {end.strftime('%b')}")
    first_week = chart.get("weeks_stored") == 1
    trend_n = len(next((r["trend"] for r in rows if r.get("trend")), [])) or 1

    def move(r: Dict[str, Any]) -> str:
        s = r["status"]
        if s == "up":
            return trend_delta("up", str(r["move"]), f'Up from {r["last_week"]}')
        if s == "down":
            return trend_delta("down", str(-r["move"]), f'Down from {r["last_week"]}')
        if s == "same":
            return trend_delta("same", title="Same place as last week")
        if s == "reentry":
            return trend_delta(None, text_="Re-entry")
        return "" if first_week else trend_delta(None, text_="New")

    def row(r: Dict[str, Any]) -> str:
        meta = [m for m in (r.get("stage"), r.get("band_label")) if m]
        if r.get("incumbent"):
            meta.insert(0, "Large incumbent")
        if r["rank"] == 1 and r["weeks_at_1"] > 1:
            meta.insert(0, f"{_ordinal(r['weeks_at_1'])} week at #1")
        drivers = list(r.get("drivers") or [])
        if r.get("funded"):
            drivers.append(f"raised {r['funded']}")
        if 2 <= r["weeks_on"] <= 4:
            meta.append(f"{_ordinal(r['weeks_on'])} week on chart")
        lw = "–" if r["last_week"] is None else str(r["last_week"])
        score = f"{float(r.get('momentum') or 0):.0f}"
        href = vendor_href(r["brand_id"]) if vendor_href and r.get("brand_id") else None
        mv = move(r)
        spark = trend_spark(r.get("trend") or [], tone=tone)
        spark_phone = trend_spark(r.get("trend") or [], w=128, h=28, tone=tone)
        return (f'<li class="{_CHART_COLS} border-b border-dashed border-button-fill py-4 last:border-b-0">'
                f'<span class="text-h3-tight tabular-nums text-heading"><span class="sr-only">Rank </span>{r["rank"]}</span>'
                f'<span class="hidden text-caption md:block">{mv}</span>'
                '<div class="flex min-w-0 flex-col gap-0.5">' + vendor_name(r["vendor"], logos, strong=True, href=href)
                + (f'<span class="text-caption text-primary/70">{esc(" · ".join(meta))}</span>' if meta else "")
                + (f'<span class="text-caption">{esc(_cap(", ".join(drivers)))}</span>' if drivers else "")
                + f'<span class="text-caption text-primary/70 md:hidden">{mv}{" · " if mv else ""}Last week {lw} · Peak {r["peak"]}</span>'
                + (f'<div class="mt-1 md:hidden">{spark_phone}</div>' if spark_phone else "")
                + "</div>"
                f'<span class="hidden text-right text-body tabular-nums md:block"><span class="sr-only">Last week </span>{lw}</span>'
                f'<span class="hidden text-right text-body tabular-nums md:block"><span class="sr-only">Peak </span>{r["peak"]}</span>'
                f'<div class="hidden md:block">{spark}</div>'
                f'<span class="text-right text-h4 tabular-nums text-heading"><span class="sr-only">Momentum </span>{score}</span>'
                "</li>")

    shown, rest = rows[:10], rows[10:]
    how = a(map_href, "momentum on the Market Maturity Map", LINK_UNDERLINED) if map_href else \
        "momentum on the Market Maturity Map"
    head = (f'<div aria-hidden="true" class="{_CHART_COLS} hidden border-b border-dashed border-button-fill pb-2 '
            'text-caption text-primary/70 md:grid"><span></span><span></span><span>Vendor</span>'
            '<span class="text-right">Last wk</span><span class="text-right">Peak</span>'
            f'<span>Trend, {trend_n} {"wk" if trend_n == 1 else "wks"}</span><span class="text-right">Momentum</span></div>')
    body = head + '<ol class="flex flex-col" start="1">' + "".join(row(r) for r in shown) + "</ol>"
    if rest:
        body += disclosure(f"All {len(rows)}", "Top 10",
                           f'<ol class="flex flex-col" start="11">{"".join(row(r) for r in rest)}</ol>',
                           cls="border-t border-dashed border-button-fill", summary_cls="pt-4", body_cls="pt-2")
    # The subline in two parts (Mariam, 23 Nov 2026): a short line under the title, and what counts towards the
    # rank behind "How it's ranked". From md the summary sits in the card's top right corner, level with the
    # incumbents switch, and the text opens under it as a small card (the chart card is the positioned parent).
    ranked = ('<details class="group/r" data-ranked><summary class="tap-target inline-flex cursor-pointer list-none '
              'items-center gap-1.5 rounded-button text-button focus-visible:focus-ring md:absolute md:top-11 md:right-8 '
              '[&::-webkit-details-marker]:hidden">How it&#x27;s ranked<svg aria-hidden="true" viewBox="0 0 12 12" '
              'class="size-3 transition-transform duration-250 ease-out group-open/r:rotate-180"><path d="M2.5 4.5 6 8l3.5-3.5" '
              'fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"></path></svg>'
              '</summary><p class="max-w-measure pt-2 text-body text-primary/70 md:absolute md:top-18 md:right-8 md:z-10 '
              'md:w-80 md:rounded-nav md:bg-surface-card-alt md:p-4 md:text-caption md:text-primary md:shadow-raised">'
              "Headcount change, hiring, launches and partnerships, earned mentions and the vendor's own posts over "
              "90 days.</p></details>")
    return ('<div class="flex flex-col gap-4"><div class="flex flex-col gap-3">'
            f'<{heading} class="text-heading-m-strong text-heading md:text-h2">{esc(title)}</{heading}>'
            f'<p class="text-body text-primary/70">Week of {esc(span)} · ranked by {how}</p>{ranked}'
            f"</div><div>{body}</div></div>")


def sponsored_list(rows: List[Dict[str, Any]], logos: Optional[Dict[str, str]]) -> str:
    """SponsoredList: our featured links (``market_featured``), photo, meta, title, three lines, byline.
    A paid or vendor-published link says Sponsored (Oliver, 18 Sep 2026)."""
    from app.services import market_featured as mfe
    from app.services.market_report_html import _opening

    out = []
    for r in rows:
        url = r["url"]
        meta = ("Sponsored · " if r.get("sponsored") else "") + mfe.kind_label(r.get("kind")) \
            + (f' · {r["publisher"]}' if r.get("publisher") else "")
        pub = r.get("publisher") or ""
        who = vendor_name(pub, logos) if pub else ""
        if who and r.get("sponsored"):
            who = "Sponsored by " + who
        action = a(url, f'{esc(mfe.kind_action(r.get("kind")))} {esc(mfe.kind_label(r.get("kind")).lower())} →',
                   "tap-target rounded-button font-medium text-primary underline-offset-4 hover:underline "
                   "focus-visible:focus-ring")
        img = r.get("image_url") or ""
        out.append('<li class="flex flex-col gap-3 border-b border-dashed border-button-fill py-5 first:pt-0 '
                   'last:border-b-0 last:pb-0">'
                   + (f'<a href="{_attr(url)}" tabindex="-1" aria-hidden="true" class="block overflow-hidden '
                      f'rounded-nav bg-surface-dark">{photo(img, "aspect-video w-full")}</a>'
                      if img else "")
                   + f'<p class="text-caption text-primary/70">{esc(meta)}</p>'
                   '<h3 class="text-h4 text-heading">' + a(url, esc(r.get("title") or ""),
                                                         "rounded-button underline-offset-4 hover:underline "
                                                         "focus-visible:focus-ring") + "</h3>"
                   + (f'<p class="line-clamp-3 text-body">{esc(_opening(r["blurb"], 260))}</p>' if r.get("blurb") else "")
                   + _byline([esc(r.get("byline") or ""), who, action]) + "</li>")
    return f'<ul class="flex flex-col">{"".join(out)}</ul>'


def maturity_map(horizon: Dict[str, Any], full_href: str, title: str = "Market Maturity Map") -> str:
    """The Market Maturity Map card body: the v2 arc without names, restyled by ``.cf-map`` in the design CSS,
    with the incumbents Switch (Mariam, 24 Nov 2026; it was Tabs). The map is small in the 384px sidebar, so
    an Expand button in its top corner opens it large in an overlay (a native dialog: Esc, Close or a click
    outside closes it), with vendor names from md and the same switch (one shared state)."""
    try:   # her own map component, drawn from the same data (market_cf_map); the restyled old drawing is the fallback
        from app.services import market_cf_map
        return market_cf_map.map_card(horizon, full_href, title)
    except ImportError:
        pass
    from app.services.market_report_html import (_HORIZON_TOP, _horizon_svg, _segment_key, _segment_map)

    cfg = horizon.get("config") or {}

    def draw(h: Dict[str, Any], big: bool) -> str:
        svg = _horizon_svg(h.get("rated") or [], None, cfg.get("tiers") or {}, tiers=h.get("tiers") or {},
                           bands=h.get("bands") or {}, with_inputs=False, segments=_segment_map(h),
                           **({} if big else {"labels": False, "label_scale": 2.0}))
        top = len(h.get("rated") or []) > _HORIZON_TOP
        return (f'<div class="mm-hz cf-map{" cf-map-big" if big else ""}{" mm-top" if top else ""}">{svg}'
                f'<div class="mm-hz-tip" hidden></div></div><div class="cf-map-key">{_segment_key(h)}</div>'
                # The three signals, in the map's own wording (her MaturityMap legend).
                '<ul class="flex flex-col gap-1.5 pt-4 text-caption text-primary/70">' + "".join(
                    '<li class="flex items-center gap-2"><svg aria-hidden="true" viewBox="0 0 16 16" class="size-4 '
                    'shrink-0 text-primary"><circle cx="8" cy="8" r="6" fill="none" stroke="currentColor" '
                    f'stroke-width="{w}"{dash}></circle></svg>{esc(text_)}</li>' for _, text_, w, dash in _SIGNALS)
                + "</ul>")

    def block(h: Dict[str, Any], big: bool = False) -> str:
        rated, counts = h.get("rated") or [], h.get("counts") or {}
        top = len(rated) > _HORIZON_TOP
        return (draw(h, big)
                + f'<p class="pt-3 text-caption text-primary/70">{counts.get("rated", len(rated))} of '
                f'{counts.get("eligible", "")} vendors mapped by scale and momentum'
                + (f"; the {_HORIZON_TOP} largest and fastest shown here" if top else "") + ". "
                + a(full_href, "Full map with names", LINK_UNDERLINED) + ".</p>")

    expand = ('<button type="button" data-map-expand aria-haspopup="dialog" aria-label="Expand map" class="absolute top-5 '
              'right-0 z-10 grid size-11 place-items-center rounded-button bg-surface-page text-primary transition-colors '
              'duration-150 ease-out hover:bg-button-fill focus-visible:focus-ring"><svg aria-hidden="true" '
              'viewBox="0 0 16 16" class="size-4"><path d="M9.5 2.5h4v4M13.5 2.5 9 7M6.5 13.5h-4v-4M2.5 13.5 7 9" fill="none" '
              'stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"></path></svg></button>')

    def dialog(sw: str, maps: str) -> str:
        return ('<dialog data-map-dialog aria-labelledby="map-big-title" class="size-full max-h-none max-w-none '
                'place-items-center bg-transparent p-4 text-primary backdrop:bg-surface-dark/90 open:grid md:p-8 '
                'motion-safe:transition-opacity motion-safe:duration-250 motion-safe:ease-out '
                'motion-safe:starting:open:opacity-0"><div class="flex max-h-full w-full max-w-220 flex-col gap-5 '
                'overflow-y-auto rounded-md bg-surface-card p-6 md:p-8"><div class="flex items-center justify-between gap-4">'
                f'<h2 id="map-big-title" class="text-h3 text-heading">{esc(title)}</h2><button type="button" data-map-close '
                'aria-label="Close" class="grid size-11 shrink-0 place-items-center rounded-button bg-surface-page '
                'text-primary transition-colors duration-150 ease-out hover:bg-button-fill focus-visible:focus-ring">'
                '<svg aria-hidden="true" viewBox="0 0 16 16" class="size-4"><path d="m3.5 3.5 9 9M12.5 3.5l-9 9" fill="none" '
                'stroke="currentColor" stroke-width="1.5" stroke-linecap="round"></path></svg></button></div>'
                f'{sw}{maps}</div></dialog>')

    alt = horizon.get("with_incumbents")
    if not alt:
        return (f'<div class="relative"><div class="pt-5">{block(horizon)}</div>{expand}</div>'
                + dialog("", f'<div data-map-big>{block(horizon, True)}</div>'))
    with_inc = {**horizon, **alt}
    n = sum(1 for r in alt.get("rated") or [] if r.get("segment") == "incumbent")
    sw = switch("map", incumbents_label(n), cls="self-start")
    return (sw + f'<div class="relative"><div data-switch-panel="map:0" class="pt-5">{block(horizon)}</div>'
            f'<div data-switch-panel="map:1" hidden class="pt-5">{block(with_inc)}</div>{expand}</div>'
            # The same switch group as the card, so the overlay and the card always show the same view.
            + dialog(sw, f'<div data-switch-panel="map:0" data-map-big>{block(horizon, True)}</div>'
                         f'<div data-switch-panel="map:1" data-map-big hidden>{block(with_inc, True)}</div>'))


def bar_list(groups: List[Dict[str, Any]], tone: str = "soc") -> str:
    """BarList: ranked bars in the AI SOC colour on a card-alt track; name, count and change. Each group is
    {title, intro, bars: [{name_html, value, delta}]} or {note}."""
    out = []
    for g in groups:
        if g.get("note"):
            out.append(f'<p class="text-caption text-primary/70">{esc(g["note"])}</p>')
            continue
        bars = "".join(
            '<li class="grid grid-cols-[minmax(0,1fr)_auto_auto] items-center gap-x-3 gap-y-1.5">'
            f'<span class="relative min-w-0 truncate text-caption">{b["name_html"]}</span>'
            f'<span class="text-caption font-medium tabular-nums">{esc(b["value"])}</span>'
            f'<span class="w-14 text-right text-caption">{b.get("delta") or ""}</span>'
            '<span aria-hidden="true" class="col-span-3 h-1.5 overflow-hidden rounded-full bg-surface-card-alt">'
            f'<span class="block h-full w-(--w) rounded-full {MARKET_TONES[tone][0]}" style="--w:{b["width"]:.0f}%"></span></span></li>'
            for b in g.get("bars") or [])
        out.append('<div class="flex flex-col gap-3"><div class="flex flex-col gap-1">'
                   f'<h3 class="text-label font-medium">{esc(g["title"])}</h3>'
                   + (f'<p class="text-caption text-primary/70">{g["intro"]}</p>' if g.get("intro") else "")
                   + f'</div><ul class="flex flex-col gap-3">{bars}</ul></div>')
    return f'<div class="flex flex-col gap-6">{"".join(out)}</div>'


def topic_groups(topics: Optional[Dict[str, Any]], link_params: Dict[str, Any], days: int) -> List[Dict[str, Any]]:
    """What the market is talking about: Being discussed and Emerging (same rules as ``_v2_topics``)."""
    from app.services import market_topics as mt
    from app.services.market_report_html import _relink

    lists = mt.listed(topics)
    discussed, emerging = lists["being_discussed"], lists["emerging"]
    if not discussed and not emerging:
        return []

    def bars(rows: List[Dict[str, Any]], rise: bool) -> List[Dict[str, Any]]:
        top = max(int(r.get("n_recent") or 0) for r in rows) or 1
        out = []
        for r in rows:
            n = int(r.get("n_recent") or 0)
            href = _q(link_params, days=days, view="v2", topic=r["id"])
            show = rise or float(r.get("rise") or 0) >= mt.MIN_RISE
            out.append({"name_html": a(href, esc(r.get("name") or ""), "rounded-button underline-offset-4 "
                                       "hover:underline focus-visible:focus-ring", title=r.get("summary") or None),
                        "value": str(n), "width": 100 * n / top,
                        "delta": trend_delta("up", f'{float(r.get("rise") or 0):.1f}×',
                                             f'{n} of {int(r.get("n_total") or 0)} in the last 7 days') if show else ""})
        return out
    groups = []
    if discussed:
        groups.append({"title": "Being discussed", "intro": "Articles in the last 7 days, by subject. The arrow marks "
                       "a subject running above its 30-day pace.", "bars": bars(discussed, False)})
    if emerging:
        groups.append({"title": "Emerging", "intro": "Smaller subjects whose coverage is concentrated in the last "
                       "7 days, against the last 30.", "bars": bars(emerging, True)})
    stamp = str((topics or {}).get("computed_at") or "")
    try:
        when = datetime.fromisoformat(stamp).strftime("%-d %B")
    except ValueError:
        when = stamp[:10]
    groups.append({"note": f'From {int((topics or {}).get("n") or 0)} articles over the last '
                           f'{int((topics or {}).get("window_days") or 30)} days, grouped {when}.'})
    return groups


def attention_groups(rows: List[Dict[str, Any]], logos: Optional[Dict[str, str]],
                     prev: Optional[List[Dict[str, Any]]]) -> List[Dict[str, Any]]:
    """Who got attention: by engagement on the vendor's own posts, and most discussed by others."""
    from app.services.market_report_html import _V2_TOP_VENDORS

    def delta(vendor: str, key: str, now: int) -> str:
        if prev is None:
            return ""
        before = next((int(p.get(key) or 0) for p in prev if p.get("vendor") == vendor), 0)
        if now > before:
            return trend_delta("up", f"{now - before:,}", f"{before:,} in the period before")
        if now < before:
            return trend_delta("down", f"{before - now:,}", f"{before:,} in the period before")
        return trend_delta("same", title="the same in the period before")

    groups = []
    for key, title, intro in (("reactions", "By engagement", "Reactions on the vendor's own posts in the period."),
                              ("earned", "Most discussed", "Articles and posts by others that name the vendor.")):
        top_rows = sorted((r for r in rows if int(r.get(key) or 0) > 0), key=lambda r: -int(r.get(key) or 0))[:_V2_TOP_VENDORS]
        if not top_rows:
            continue
        top = max(int(r[key]) for r in top_rows) or 1
        groups.append({"title": title, "intro": esc(intro), "bars": [
            {"name_html": vendor_name(r["vendor"], logos), "value": f'{int(r[key]):,}',
             "width": 100 * int(r[key]) / top, "delta": delta(r["vendor"], key, int(r[key]))} for r in top_rows]})
    return groups


def who_moved(devs: List[Dict[str, Any]], logos: Optional[Dict[str, str]], limit: int = 8) -> str:
    """Who moved: vendor, kind and date; the headline, summary and sources open on click."""
    from app.services.market_report_html import _clip, _dev_date, _development_summary_for_display, _summary_unless_duplicate, _v2_tag

    if not devs:
        return empty("No vendor had a development in the period.")
    items = []
    for d in devs[:limit]:
        top = next((e for e in (d.get("evidence") or []) if e.get("uri")), None)
        summary = _summary_unless_duplicate(d)
        head = esc(d.get("headline") or "")
        items.append(
            '<li class="border-b border-dashed border-button-fill last:border-b-0"><details class="group/d">'
            '<summary class="flex cursor-pointer list-none items-start justify-between gap-3 rounded-button py-3 '
            'focus-visible:focus-ring [&::-webkit-details-marker]:hidden"><span class="flex flex-col gap-0.5">'
            f'<span class="font-medium">{dev_vendors(d, logos)}</span>'
            f'<span class="text-caption text-primary/70">{esc(_v2_tag(d))} · {esc(_dev_date(d))}</span></span>'
            f'<span class="mt-1.5">{CHEVRON}</span></summary><div class="flex flex-col gap-2 pb-4">'
            + (a(top["uri"], head, "text-label font-medium underline-offset-4 hover:underline focus-visible:focus-ring")
               if top else f'<span class="text-label font-medium">{head}</span>')
            + (f'<p class="text-caption">{esc(_development_summary_for_display(d, summary, 220))}</p>' if summary else "")
            + _support_lines(d) + "</div></details></li>")
    return f'<ul class="flex flex-col">{"".join(items)}</ul>'


def influencers(rows: List[Dict[str, Any]], tv: Optional[Dict[str, Any]], *, teaser: bool) -> str:
    """InfluencerList: the voices we track, those who posted this period first (same order and places as
    ``_v2_voices_card``). Eight show from md, four on phones; the rest fold into "All N"."""
    from app.services.market_report_html import (_PLATFORM_NAMES, _TEASER_END, _V2_VOICES_MORE, _V2_VOICES_SHOWN,
                                                 _VOICE_ROLES, _keep_platform_places, _teaser_open)

    if not rows:
        return ""
    period: Dict[tuple, Dict[str, Any]] = {}
    for v in (tv or {}).get("voices") or []:
        period[(str(v.get("platform") or "").lower(), str(v.get("author") or "").lower())] = v

    def stat(r: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        return period.get((str(r.get("platform") or "").lower(), str(r.get("handle") or "").lower()))
    rows = sorted(rows, key=lambda r: int((stat(r) or {}).get("posts") or 0) == 0)
    rows = _keep_platform_places(rows, _V2_VOICES_SHOWN)
    rows = rows[:_V2_VOICES_SHOWN + _V2_VOICES_MORE]

    def li(r: Dict[str, Any], extra: str = "") -> str:
        handle = "@" + str(r["handle"])
        handle_html = a(r.get("profile_url"), esc(handle))
        plat = _PLATFORM_NAMES.get(str(r.get("platform") or "").lower(), r.get("platform") or "")
        tag = "Following" if r.get("watchlisted") else _VOICE_ROLES.get(r.get("role") or "", "")
        followers = int(r.get("followers_count") or 0)
        v = stat(r) or {}
        posts = int(v.get("posts") or 0)
        latest = (v.get("latest_post") or {}).get("url")
        label = " · ".join(x for x in (esc(tag), f"{followers:,} followers" if followers else "") if x)
        if latest:
            label += (" · " if label else "") + a(latest, "latest post", LINK + " text-primary underline")
        value = (f'<span class="shrink-0 text-caption whitespace-nowrap font-medium">{posts} post{"" if posts == 1 else "s"}</span>'
                 if posts else '<span class="shrink-0 text-caption whitespace-nowrap text-primary/70">quiet this period</span>')
        return (f'<li class="flex items-start justify-between gap-4 border-b border-dashed border-button-fill py-3 '
                f'last:border-b-0 {extra}"><div class="flex min-w-0 flex-col gap-0.5">'
                f'<span class="text-label font-medium">{esc(r.get("display_name") or handle)}</span>'
                f'<span class="text-caption text-primary/70">{handle_html} · {esc(plat)}</span>'
                + (f'<span class="text-caption text-primary/70">{label}</span>' if label else "")
                + f"</div>{value}</li>")
    first = "".join(li(r, "max-md:hidden" if i >= 4 else "") for i, r in enumerate(rows[:8]))
    phone_only = "".join(li(r, "md:hidden") for r in rows[4:8])
    rest = "".join(li(r) for r in rows[8:])
    out = f'<ul class="flex flex-col">{first}</ul>'
    if phone_only or rest:
        inner = f'<ul class="flex flex-col pt-2">{phone_only}{rest}</ul>'
        if teaser and rest:
            inner = _teaser_open("The rest of the voices we track") + inner + _TEASER_END
        out += disclosure(f"All {len(rows)}", '<span class="md:hidden">Top 4</span><span class="max-md:hidden">Top 8</span>',
                          inner, cls="border-t border-dashed border-button-fill" + ("" if rest else " md:hidden"),
                          summary_cls="pt-4")
    return out


def briefing(conn, market: Dict[str, Any], *, restricted: bool, link_params: Dict[str, Any]) -> str:
    """Weekly briefing: when, title, the summary, and the link (a trial request in the shared view)."""
    from app.services import market_briefing as mbr
    from app.services.market_report_html import _relink

    b = mbr.latest_approved(conn, market["id"])
    if not b:
        return ""
    summary = mbr.safe_sentences(mbr.feed_summary(b.get("report_content") or ""), [])
    approved = b.get("updated_at")
    when = approved.strftime("%-d %B %Y") if hasattr(approved, "strftime") else str(approved or "")[:10]
    cta = (button("Request a trial", "#mm-trial", variant="dark", size="md") if restricted else
           button("Read the briefing", f'?{_relink(link_params, view="briefing", id=b["id"])}', variant="dark", size="md"))
    return panel("Weekly briefing", '<div id="mm-briefing" class="flex flex-col items-start gap-3">'
                 f'<p class="text-caption text-primary/70">{esc(b.get("period_label", ""))} · approved {esc(when)}</p>'
                 f'<h3 class="text-h4">{esc(b.get("title", ""))}</h3>'
                 + (f'<p class="text-body">{esc(summary)}</p>' if summary else "")
                 + (f'<p class="text-body">The briefing itself is part of the trial.</p>' if restricted else "")
                 + cta + "</div>", id_="briefing")


def investors(market: Dict[str, Any], *, europe: bool = False) -> str:
    """Who's Funding Who?: the Cyberfuturists investor graph for this market, embedded, on a dark card."""
    from app.services.market_report_html import CF_SITE, _cf_network_market

    name = _cf_network_market(market.get("id"))
    if not name:
        return ""
    q = quote(name)
    return ('<section id="investors" tabindex="-1" data-reveal class="flex scroll-mt-24 flex-col gap-5 rounded-md '
            'bg-surface-dark p-6 text-on-dark outline-none md:p-8"><div class="flex flex-col gap-3 md:flex-row '
            'md:items-end md:justify-between md:gap-6"><div class="flex flex-col gap-2">'
            '<h2 class="text-h3 text-nav-hover">Who&#x27;s Funding Who?</h2><p class="max-w-measure text-body">See which '
            'investors are backing the vendors in this market. Data from the Cyberfuturists investor database.</p></div>'
            + button("Check out the full network", f"{CF_SITE}/investors?market={q}#network", variant="outline-dark",
                     size="md", arrow="↗", external=True)
            + '</div><div class="overflow-hidden rounded-md bg-surface-page">'
            f'<iframe id="cf-investor-frame" src="{CF_SITE}/embed/investor-network?market={q}{"&amp;europe=1" if europe else ""}" '
            f'title="Investor network: {esc(name)}" loading="lazy" class="block h-318 w-full border-0 max-md:h-160"></iframe>'
            '</div><script>addEventListener("message",function(e){'
            f'if(e.origin!=="{CF_SITE}"||!e.data||e.data.type!=="cf-investor-network-height")return;'
            'var f=document.getElementById("cf-investor-frame");if(f)f.style.height=Math.ceil(e.data.height)+"px";});'
            "</script></section>")


# ---------------------------------------------------------------------------
# Page script: Mariam's islands and scripts as plain JS (glide sheet, nav menus, section scroll-spy,
# view switches, clock, reveal, button ripple). Everything works without it; it adds motion and state.
# ---------------------------------------------------------------------------

_PAGE_JS = r"""
(function(){
document.documentElement.classList.add('js');
function fitPhoto(i){var b=i.parentNode,w=b.clientWidth,h=b.clientHeight;if(!i.naturalWidth||!i.naturalHeight||!w||!h)return;
var r=(i.naturalWidth/i.naturalHeight)/(w/h);i.classList.toggle('cf-photo-fill',r>0.88&&r<1.136);}
function fitPhotos(){[].forEach.call(document.querySelectorAll('.cf-photo-fg'),function(i){
if(i.complete)fitPhoto(i);else i.addEventListener('load',function(){fitPhoto(i);},{once:true});});}
fitPhotos();addEventListener('resize',fitPhotos);
var reduce=matchMedia('(prefers-reduced-motion: reduce)').matches;
var EASE='cubic-bezier(0.23, 1, 0.32, 1)';
function glide(c){var g=c.getAttribute('data-glide'),sheet=c.querySelector(':scope > [data-glide-sheet]');
var items=[].slice.call(c.querySelectorAll('[data-glide-item="'+g+'"]'));if(!sheet||!items.length)return;
var moving=reduce?'opacity 150ms '+EASE:'transform 250ms '+EASE+', width 250ms '+EASE+', height 250ms '+EASE+', opacity 150ms '+EASE;
sheet.style.transition=moving;var shown=false,hovered=null;
function rest(){return items.filter(function(i){return i.getAttribute('aria-expanded')==='true';})[0]||items.filter(function(i){return i.hasAttribute('data-glide-rest');})[0]||null;}
function place(el){if(!el||!el.offsetWidth){sheet.style.opacity='0';shown=false;return;}
var cr=c.getBoundingClientRect(),r=el.getBoundingClientRect();if(!shown)sheet.style.transition='none';
sheet.style.transform='translate('+(r.left-cr.left+c.scrollLeft)+'px,'+(r.top-cr.top+c.scrollTop)+'px)';
sheet.style.width=r.width+'px';sheet.style.height=r.height+'px';if(!shown){void sheet.offsetWidth;sheet.style.transition=moving;}
sheet.style.opacity='1';shown=true;}
function update(){place(hovered||rest());}
items.forEach(function(el){el.addEventListener('pointerenter',function(e){if(e.pointerType==='touch')return;hovered=el;update();});
el.addEventListener('focus',function(){if(!el.matches(':focus-visible'))return;hovered=el;update();});
el.addEventListener('blur',function(){if(hovered!==el||el.matches(':hover'))return;hovered=null;update();});});
c.addEventListener('pointerleave',function(){hovered=null;update();});
if(window.ResizeObserver)new ResizeObserver(function(){shown=false;update();}).observe(c);
new MutationObserver(update).observe(c,{subtree:true,attributes:true,attributeFilter:['aria-expanded','data-glide-rest']});
c.setAttribute('data-glide-ready',g);update();}
function glideAll(){[].forEach.call(document.querySelectorAll('[data-glide]:not([data-glide-ready])'),glide);}
glideAll();

function animate(p,open,ms){clearTimeout(+p.getAttribute('data-timer'));
if(open){p.hidden=false;requestAnimationFrame(function(){requestAnimationFrame(function(){p.setAttribute('data-open','');});});}
else{p.removeAttribute('data-open');p.setAttribute('data-timer',setTimeout(function(){p.hidden=true;},reduce?0:ms));}}
var canHover=matchMedia('(hover: hover)');
[].forEach.call(document.querySelectorAll('[data-navbar]'),function(nav){
var menus=[].slice.call(nav.querySelectorAll('[data-nav-menu]'));
function setMenu(m,open){var b=m.querySelector('[data-nav-menu-button]');if((b.getAttribute('aria-expanded')==='true')===open)return;
b.setAttribute('aria-expanded',String(open));animate(m.querySelector('[data-nav-menu-panel]'),open,150);}
function closeAll(ex){menus.forEach(function(m){if(m!==ex)setMenu(m,false);});}
menus.forEach(function(m){var b=m.querySelector('[data-nav-menu-button]'),t=0,at=0;
b.addEventListener('click',function(){if(Date.now()-at<500)return;var o=b.getAttribute('aria-expanded')!=='true';closeAll(m);setMenu(m,o);});
m.addEventListener('pointerenter',function(e){if(e.pointerType!=='mouse'||!canHover.matches)return;clearTimeout(t);closeAll(m);
if(b.getAttribute('aria-expanded')!=='true')at=Date.now();setMenu(m,true);});
m.addEventListener('pointerleave',function(e){if(e.pointerType!=='mouse'||!canHover.matches)return;t=setTimeout(function(){setMenu(m,false);},150);});
m.addEventListener('focusout',function(e){if(!m.contains(e.relatedTarget))setMenu(m,false);});
m.addEventListener('keydown',function(e){if(e.key==='Escape'&&b.getAttribute('aria-expanded')==='true'){setMenu(m,false);b.focus();}});});
document.addEventListener('click',function(e){if(!menus.some(function(m){return m.contains(e.target);}))closeAll();});
var tg=nav.querySelector('[data-menu-toggle]'),pn=nav.querySelector('[data-menu-panel]');if(!tg||!pn)return;
function setOpen(o){tg.setAttribute('aria-expanded',String(o));animate(pn,o,200);}
tg.addEventListener('click',function(){setOpen(tg.getAttribute('aria-expanded')!=='true');});
pn.addEventListener('click',function(e){if(e.target.closest('a'))setOpen(false);});
document.addEventListener('keydown',function(e){if(e.key==='Escape'&&tg.getAttribute('aria-expanded')==='true'){setOpen(false);tg.focus();}});});

// Section row: scroll-spy, the row follows the page (keeps the current cell centred when the cells do not fit),
// arrow buttons on a side with more cells. Runs again after a swap; the earlier run's window listeners are dropped.
var navLive=null;
function sectionNavs(){if(navLive)navLive.abort();navLive=window.AbortController?new AbortController():null;
var sig=navLive?navLive.signal:undefined;function how(){return reduce?'auto':'smooth';}
[].forEach.call(document.querySelectorAll('[data-section-nav]'),function(root){
var links=[].slice.call(root.querySelectorAll('[data-section-link]'));
var targets=links.map(function(a){return document.querySelector(a.hash);}).filter(Boolean);
var row=root.querySelector('ul'),current=null,pinned=null;
var prev=root.querySelector('[data-section-prev]'),next=root.querySelector('[data-section-next]');
function arrows(){var max=row.scrollWidth-row.clientWidth;if(prev)prev.hidden=row.scrollLeft<=1;if(next)next.hidden=row.scrollLeft>=max-1;}
row.addEventListener('scroll',arrows,{passive:true,signal:sig});
// The cells change width when the web font arrives; the row's own box does not, so watch the cells too.
if(window.ResizeObserver){var ro=new ResizeObserver(arrows);ro.observe(row);links.forEach(function(a){ro.observe(a);});}
if(document.fonts&&document.fonts.ready)document.fonts.ready.then(arrows);
function page(dir){row.scrollBy({left:dir*Math.max(120,row.clientWidth*0.6),behavior:how()});}
if(prev)prev.addEventListener('click',function(){page(-1);},{signal:sig});
if(next)next.addEventListener('click',function(){page(1);},{signal:sig});arrows();
['wheel','touchmove','keydown'].forEach(function(ev){addEventListener(ev,function(){pinned=null;},{passive:true,signal:sig});});
function set(a){if(a===current)return;if(current){current.removeAttribute('aria-current');current.removeAttribute('data-glide-rest');}
current=a;if(row.scrollWidth>row.clientWidth+1){var cell=a&&a.parentElement;
row.scrollTo({left:cell?cell.offsetLeft-(row.clientWidth-cell.offsetWidth)/2:0,behavior:how()});}
if(!a)return;a.setAttribute('aria-current','true');a.setAttribute('data-glide-rest','');}
function update(){var line=Math.max(root.getBoundingClientRect().bottom+24,innerHeight/3),best=null;
var spanning=targets.filter(function(t){var r=t.getBoundingClientRect();return r.top<=line&&r.bottom>=line;});
if(pinned&&spanning.indexOf(pinned)>=0)best=pinned;
else if(spanning.length)best=spanning.sort(function(x,y){return x.getBoundingClientRect().left-y.getBoundingClientRect().left;})[0];
else{var bt=-Infinity;targets.forEach(function(t){var top=t.getBoundingClientRect().top;if(top<=line&&top>bt+1){best=t;bt=top;}});}
if(best&&best.getBoundingClientRect().bottom<line)best=null;
set(best&&links.filter(function(a){return a.hash==='#'+best.id;})[0]);}
var raf=0;addEventListener('scroll',function(){cancelAnimationFrame(raf);raf=requestAnimationFrame(update);},{passive:true,signal:sig});update();
links.forEach(function(a){a.addEventListener('click',function(e){var t=document.querySelector(a.hash);if(!t)return;e.preventDefault();pinned=t;
t.scrollIntoView({behavior:how(),block:'start'});history.replaceState(null,'',a.hash);t.focus({preventScroll:true});});});});}
sectionNavs();

// Tabs that switch a view on the page (data-index), and on/off switches (role=switch: every switch of one group
// stays in step, e.g. the map card and its overlay). Delegated, so content that arrives after a swap works too.
document.addEventListener('click',function(e){var b=e.target.closest&&e.target.closest('[data-switch]');if(!b)return;
var g=b.getAttribute('data-switch'),i=b.getAttribute('data-index'),all=document.querySelectorAll('[data-switch="'+g+'"]');
if(b.getAttribute('role')==='switch'){i=b.getAttribute('aria-checked')==='true'?'0':'1';
[].forEach.call(all,function(o){o.setAttribute('aria-checked',i==='1'?'true':'false');});}
else [].forEach.call(all,function(o){o.setAttribute('aria-pressed',o===b?'true':'false');});
[].forEach.call(document.querySelectorAll('[data-switch-panel^="'+g+':"]'),function(p){p.hidden=p.getAttribute('data-switch-panel')!==g+':'+i;});
document.dispatchEvent(new CustomEvent('cf:switch',{detail:{group:g,index:+i}}));});

// "How it's ranked" opens as a small card over the title row from md: a click anywhere else or Escape closes it.
function closeRanked(keep){[].forEach.call(document.querySelectorAll('details[data-ranked][open]'),function(d){if(!keep||!d.contains(keep))d.open=false;});}
document.addEventListener('click',function(e){closeRanked(e.target);});
document.addEventListener('keydown',function(e){if(e.key==='Escape')closeRanked(null);});

// Market Maturity Map overlay (a native dialog). Delegated, so it keeps working after the filters swap the content.
document.addEventListener('click',function(e){var t=e.target,dlg=document.querySelector('[data-map-dialog]');
if(!dlg||!dlg.showModal||!t.closest)return;
if(t.closest('[data-map-expand]')){document.documentElement.style.overflow='hidden';
dlg.addEventListener('close',function(){document.documentElement.style.overflow='';},{once:true});dlg.showModal();}
else if(t.closest('[data-map-close]')||t===dlg)dlg.close();});

// Analyst View map (Mariam, 24 Nov 2026): Arc / Grid is the only tab group; Show and Highlight are buttons under
// the map. The two maps (start-ups, with incumbents) take the same state, so the incumbents switch changes nothing else.
document.addEventListener('cf:switch',function(e){if(e.detail.group!=='rmap')return;
[].forEach.call(document.querySelectorAll('[data-rmap-layout]'),function(p){p.hidden=p.getAttribute('data-rmap-layout')!==String(e.detail.index);});});
document.addEventListener('click',function(e){var t=e.target.closest&&e.target.closest('[data-rmap-show],[data-report-map] button[data-hl]');if(!t)return;
var maps=[].slice.call(document.querySelectorAll('[data-report-map]'));
if(t.hasAttribute('data-rmap-show')){var all=t.getAttribute('aria-pressed')!=='true';
maps.forEach(function(m){var b=m.querySelector('[data-rmap-show]'),hz=m.querySelector('.mm-hz');if(!b||!hz)return;
hz.classList.toggle('mm-top',!all);b.setAttribute('aria-pressed',String(all));
b.querySelector('[data-rmap-show-text]').textContent=b.getAttribute(all?'data-less':'data-more');});return;}
var k=t.getAttribute('aria-pressed')==='true'?null:t.getAttribute('data-hl');
maps.forEach(function(m){var hz=m.querySelector('.mm-hz');
[].forEach.call(m.querySelectorAll('button[data-hl]'),function(o){var on=o.getAttribute('data-hl')===k;o.setAttribute('aria-pressed',on?'true':'false');
if(on&&hz)hz.style.setProperty('--mm-hl',o.style.getPropertyValue('--mm-hl'));});
[].forEach.call(m.querySelectorAll('.mm-hz-pt'),function(g){var on=k&&(' '+g.getAttribute('data-m')+' ').indexOf(' '+k+' ')>=0;
g.classList.toggle('mm-on',!!on);g.classList.toggle('mm-dim',!!k&&!on);});});});

[].forEach.call(document.querySelectorAll('[data-clock]'),function(el){
function pad(n){return String(n).padStart(2,'0');}
function tick(){var d=new Date(),zone='';try{zone=Intl.DateTimeFormat().resolvedOptions().timeZone.split('/').pop().replace(/_/g,' ');}catch(e){}
var m=-d.getTimezoneOffset(),am=Math.abs(m),gmt='GMT'+(m>=0?'+':'-')+Math.floor(am/60)+(am%60?':'+pad(am%60):'');
var hm=pad(d.getHours())+':'+pad(d.getMinutes());
el.querySelector('[data-clock-text]').textContent='Your time '+hm+' · '+(zone?zone+' · ':'')+gmt;
el.querySelector('[data-clock-sr]').textContent='Your local time: '+hm+', '+d.toLocaleDateString('en-GB',{weekday:'short',day:'numeric',month:'short',year:'numeric'});
el.setAttribute('datetime',d.toISOString());}
tick();el.hidden=false;setInterval(tick,5000);});

[].forEach.call(document.querySelectorAll('canvas[data-dots]'),function(c){
var box=c.parentNode,ctx=c.getContext&&c.getContext('2d');if(!ctx)return;
var ac=(getComputedStyle(c).color.match(/[\d.]+/g)||[197,198,209]).slice(0,3).join(','),cols=['rgba('+ac+',.2)','rgba('+ac+',.35)','rgba('+ac+',.55)'],G=25,S=3.5,sp=reduce?0:.049,px=[],W=0,H=0,raf=0,last=0;
function rnd(a,b){return Math.random()*(b-a)+a;}
function init(){var r=box.getBoundingClientRect(),w=Math.floor(r.width),h=Math.floor(r.height);if(!w||!h||(w===W&&h===H))return;W=w;H=h;
var d=window.devicePixelRatio||1,diag=Math.sqrt(w*w+h*h);c.width=w*d;c.height=h*d;ctx.setTransform(d,0,0,d,0,0);px=[];
for(var x=0;x<w;x+=G)for(var y=0;y<h;y+=G){var m=rnd(.5,S);px.push({x:x,y:y,c:cols[Math.floor(Math.random()*cols.length)],v:rnd(.1,.9)*sp,s:reduce?m:0,st:Math.random()*.4,m:m,d:Math.random()*diag*.5,n:0,ns:Math.random()*4+(w+h)*.01,rev:false,sh:false});}
if(reduce)paint();}
function paint(){ctx.clearRect(0,0,W,H);for(var i=0;i<px.length;i++){var p=px[i];
if(!reduce){if(p.n<=p.d){p.n+=p.ns;continue;}if(p.s>=p.m)p.sh=true;
if(p.sh){if(p.s>=p.m)p.rev=true;else if(p.s<=.5)p.rev=false;p.s+=p.rev?-p.v:p.v;}else p.s+=p.st;}
var o=S*.5-p.s*.5;ctx.fillStyle=p.c;ctx.fillRect(p.x+o,p.y+o,p.s,p.s);}}
function frame(){raf=requestAnimationFrame(frame);var now=performance.now(),dt=now-last,iv=1000/60;if(dt<iv)return;last=now-(dt%iv);paint();}
function run(go){cancelAnimationFrame(raf);raf=0;if(go&&!reduce){last=performance.now();raf=requestAnimationFrame(frame);}}
init();if('ResizeObserver' in window)new ResizeObserver(init).observe(box);else addEventListener('resize',init);
if('IntersectionObserver' in window)new IntersectionObserver(function(es){run(es[0].isIntersecting);}).observe(box);else run(true);});

function reveal(g){var it=[].slice.call(g.querySelectorAll('[data-reveal]')).filter(function(el){return el.closest('[data-reveal-group]')===g;});
it.forEach(function(el,i){el.style.setProperty('--i',String(Math.min(i,10)));});
requestAnimationFrame(function(){g.setAttribute('data-revealed','');it.forEach(function(el,i){setTimeout(function(){el.setAttribute('data-settled','');},1150+Math.min(i,10)*60);});});}
var io=(reduce||!('IntersectionObserver' in window))?null:new IntersectionObserver(function(es){es.forEach(function(e){if(!e.isIntersecting)return;io.unobserve(e.target);reveal(e.target);});},{rootMargin:'0px 0px -12% 0px',threshold:0});
function watch(){var groups=document.querySelectorAll('[data-reveal-group]:not([data-revealed])');
[].forEach.call(groups,function(g){if(io)io.observe(g);else g.setAttribute('data-revealed','');});}
watch();

// Front page filters without a page load (Mariam, 12 Nov 2026). A filter marked data-view-filter links to another
// view of this page. A click fetches that view and replaces only [data-view-body] (section row, cards, sidebar);
// the hero stays and takes the new view's date line, title, subtitle and tabs; the bar and footer links take the
// new view's addresses. The address and the back button work as before. Without script, or if the request
// fails, the link loads the page as usual.
(function(){if(!document.querySelector('[data-view-body]')||!window.fetch||!window.DOMParser||!history.pushState)return;
var pages={},latest=0;function key(l){return l.pathname+l.search;}var shown=key(location);
function load(u){if(!pages[u]){pages[u]=fetch(u,{headers:{accept:'text/html'},credentials:'same-origin'}).then(function(r){
if(!r.ok||r.redirected)throw new Error(String(r.status));return r.text();}).then(function(t){return new DOMParser().parseFromString(t,'text/html');});
pages[u].catch(function(){delete pages[u];});}return pages[u];}
function byName(doc,n){return [].filter.call(doc.querySelectorAll('[data-view-filter]'),function(el){return el.getAttribute('data-view-filter')===n;})[0];}
function show(u,push){var body=document.querySelector('[data-view-body]');if(!body){location.assign(u);return;}
var turn=++latest;body.setAttribute('aria-busy','true');
load(u).then(function(doc){if(turn!==latest)return;var next=doc.querySelector('[data-view-body]');if(!next)throw new Error('no view body');
body.replaceWith(document.importNode(next,true));
[].forEach.call(document.querySelectorAll('[data-view-text]'),function(el){var o=doc.querySelector('[data-view-text="'+el.getAttribute('data-view-text')+'"]');if(o)el.textContent=o.textContent;});
[].forEach.call(document.querySelectorAll('[data-view-filter]'),function(el){var o=byName(doc,el.getAttribute('data-view-filter'));if(!o)return;
var had=el.contains(document.activeElement);el.innerHTML=o.innerHTML;if(had){var c=el.querySelector('[aria-current="page"]');if(c)c.focus({preventScroll:true});}});
['body > header','body > footer'].forEach(function(sel){var A=document.querySelectorAll(sel+' a[href]'),B=doc.querySelectorAll(sel+' a[href]');
if(A.length!==B.length)return;for(var i=0;i<A.length;i++)A[i].setAttribute('href',B[i].getAttribute('href'));});
document.title=doc.title;var d=doc.querySelector('meta[name="description"]'),m=document.querySelector('meta[name="description"]');
if(d&&m)m.setAttribute('content',d.getAttribute('content'));
if(push)history.pushState(null,'',u);shown=u;
fitPhotos();glideAll();sectionNavs();watch();document.dispatchEvent(new CustomEvent('view:swap'));
}).catch(function(){location.assign(u);});}
function filterLink(e){var a=e.target&&e.target.closest&&e.target.closest('[data-view-filter] a[href]');
return a&&a.origin===location.origin&&a.pathname===location.pathname?a:null;}
document.addEventListener('click',function(e){if(e.defaultPrevented||e.button!==0||e.metaKey||e.ctrlKey||e.shiftKey||e.altKey)return;
var a=filterLink(e);if(!a)return;e.preventDefault();if(key(a)===shown)return;
[].forEach.call(a.parentNode.querySelectorAll('a[aria-current]'),function(o){o.removeAttribute('aria-current');});a.setAttribute('aria-current','page');
show(key(a),true);});
addEventListener('popstate',function(){if(key(location)!==shown)show(key(location),false);});
['pointerenter','focusin'].forEach(function(ev){document.addEventListener(ev,function(e){var a=filterLink(e);if(a&&key(a)!==shown)load(key(a)).catch(function(){});},true);});
})();

// A link that targets something inside a closed drawer (#mm-method, #mm-changed): open the drawers around it,
// then go there. On arrival and whenever the address's hash changes.
function openFor(h){if(!h||h.length<2)return;var t=null;try{t=document.getElementById(decodeURIComponent(h.slice(1)));}catch(e){}
if(!t)return;var x=t,hit=false;while(x){if(x.tagName==='DETAILS'&&!x.open){x.open=true;hit=true;}x=x.parentElement;}
if(hit)t.scrollIntoView();}
openFor(location.hash);addEventListener('hashchange',function(){openFor(location.hash);});

function ripple(b,x,y){if(reduce)return;var r=b.getBoundingClientRect(),s=2*Math.hypot(Math.max(x,r.width-x),Math.max(y,r.height-y));
var d=document.createElement('span');d.className='btn-ripple';d.setAttribute('aria-hidden','true');
d.style.cssText='width:'+s+'px;height:'+s+'px;left:'+(x-s/2)+'px;top:'+(y-s/2)+'px';b.appendChild(d);d.addEventListener('animationend',function(){d.remove();});}
document.addEventListener('pointerdown',function(e){var b=e.target.closest&&e.target.closest('[data-ripple]');if(!b||e.button!==0)return;
var r=b.getBoundingClientRect();ripple(b,e.clientX-r.left,e.clientY-r.top);});
})();
"""


# ---------------------------------------------------------------------------
# Chrome: navbar, hero, section nav, footer, document
# ---------------------------------------------------------------------------

#: A small pill after a bar label (the RFP Builder is in beta; Oliver, 10 Nov 2026).
_BADGE = '<span class="ml-1.5 rounded-nav bg-chip-orange px-1 py-px text-micro font-medium text-primary">{}</span>'


def _nav_link(label: str, href: str, *, active: bool = False, block: bool = False, badge: str = "") -> str:
    pill = _BADGE.format(esc(badge)) if badge else ""
    if block:
        cls = ("flex items-center gap-2.5 rounded-button px-3 py-2 text-nav whitespace-nowrap transition-colors "
               "duration-150 ease-out hover:bg-nav-hover/6 focus-visible:focus-ring "
               + ("bg-nav-hover/6 text-nav-hover" if active else "text-on-dark hover:text-nav-hover"))
        return f'<a href="{_attr(href)}" class="{cls}"' + (' aria-current="page"' if active else "") + f'>{esc(label)}{pill}</a>'
    cls = ("group/nav relative inline-flex h-9 items-center rounded-button px-4 text-nav whitespace-nowrap "
           "transition-colors duration-150 ease-out focus-visible:focus-ring "
           + ("bg-surface-hover-dark text-nav-hover" if active else "text-on-dark hover:text-nav-hover"))
    return (f'<a href="{_attr(href)}" data-glide-item="nav"' + (' data-glide-rest aria-current="page"' if active else "")
            + f' class="{cls}"><span class="inline-flex transition-transform duration-250 ease-[cubic-bezier(0.23,1,0.32,1)] '
            f'group-hover/nav:-translate-y-px group-hover/nav:scale-105 motion-reduce:transform-none">{esc(label)}</span>{pill}</a>')


def _nav_menu(key: str, label: str, items: List[Dict[str, str]], *, active: Optional[str] = None) -> str:
    """NavMenu: a dropdown in a card-dark panel; one open at a time (script)."""
    is_active = any(i.get("key") == active for i in items)
    rows = "".join(
        f'<li><a href="{_attr(i["href"])}" data-glide-item="menu"'
        + (' data-glide-rest aria-current="page"' if i.get("key") == active else "")
        + ' class="group/item relative flex items-start gap-3 rounded-button px-3.5 py-3 transition-colors duration-150 '
        'ease-out hover:bg-surface-hover-dark focus-visible:focus-ring' + (" bg-surface-hover-dark" if i.get("key") == active else "")
        + '"><span class="flex flex-1 flex-col gap-1.5">'
        f'<span class="text-menu-title {"text-nav-hover" if i.get("key") == active else "text-on-dark"}">{esc(i["label"])}</span>'
        + (f'<span class="text-menu-description text-on-dark/70">{esc(i["description"])}</span>' if i.get("description") else "")
        + '</span><span class="shrink-0 pt-1.5" aria-hidden="true"><span class="block size-2 transition-[translate,'
        'opacity,background-color] duration-250 ease-[cubic-bezier(0.23,1,0.32,1)] motion-reduce:translate-x-0 '
        + ("bg-marker-active" if i.get("key") == active else
           "translate-x-1.5 bg-marker-idle opacity-50 group-hover/item:translate-x-0 group-hover/item:bg-marker-active "
           "group-hover/item:opacity-100 group-focus-visible/item:translate-x-0 group-focus-visible/item:opacity-100")
        + '"></span></span></a></li>' for i in items)
    btn_state = "bg-surface-hover-dark text-nav-hover" if is_active else "text-on-dark hover:text-nav-hover aria-expanded:text-nav-hover"
    return (f'<div data-nav-menu class="relative"><button type="button" data-nav-menu-button aria-expanded="false" '
            f'data-glide-item="nav"{" data-glide-rest" if is_active else ""} aria-controls="nav-menu-{key}" '
            'class="group relative inline-flex h-9 items-center gap-1 rounded-button px-4 text-nav whitespace-nowrap '
            f'transition-colors duration-150 ease-out aria-expanded:bg-surface-hover-dark focus-visible:focus-ring {btn_state}">'
            '<span class="inline-flex items-center gap-1 transition-transform duration-250 ease-[cubic-bezier(0.23,1,0.32,1)] '
            f'motion-reduce:transform-none group-hover:-translate-y-px group-hover:scale-105">{esc(label)}'
            '<svg aria-hidden="true" viewBox="0 0 12 12" class="size-3 transition-transform duration-150 ease-out '
            'group-aria-expanded:rotate-180"><path d="M2.5 4.5 6 8l3.5-3.5" fill="none" stroke="currentColor" '
            'stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"></path></svg></span></button>'
            f'<div id="nav-menu-{key}" data-nav-menu-panel hidden class="absolute top-full left-0 z-40 -translate-y-1 '
            'pt-1.5 opacity-0 transition-[opacity,translate] duration-150 ease-out data-open:translate-y-0 '
            'data-open:opacity-100 motion-reduce:transition-none"><div class="flex w-80 flex-col overflow-hidden rounded-md '
            'border border-line-divider-dark bg-surface-card-dark shadow-[0_16px_40px_-8px_rgb(0_0_0/0.45)]">'
            f'<p class="border-b border-dashed border-line-divider-dark px-6 py-3 text-menu-header text-on-dark/70">{esc(label)}</p>'
            '<ul data-glide="menu" class="relative flex flex-col gap-0.5 p-2"><li role="none" aria-hidden="true" '
            'data-glide-sheet class="pointer-events-none absolute top-0 left-0 rounded-button bg-surface-hover-dark '
            f'opacity-0"></li>{rows}</ul></div></div></div>')


def nav_entries(ctx: Dict[str, Any], *, on_front: bool = False) -> List[Dict[str, Any]]:
    """What the bar links to: the views of this market, the feeds, the guides, pricing and the RFP Builder.
    Every commercial link of the v2 bar is here (Pricing, the European market map, the RFP framework and
    Builder, Advisory, Submit news). Off the front page the first item is a plain "Front page" link
    (Oliver, 10 Nov 2026: from Advisory there was no simple way back; the site name did not read as one)."""
    from app.services import market_subscription as msub
    from app.services.market_report_html import _feed_query, _relink, guide_urls, rfp_url

    market, lp, days = ctx["market"], ctx["link_params"], ctx["days"]
    public = bool(market.get("is_public"))
    front = _q(lp, days=days, view="v2")
    views = [{"key": "report", "label": "Analyst View", "href": _q(lp, days=days, view="report"),
              "description": "The market assessment: findings, the map and the vendor table"},
             {"key": "news", "label": "News river", "href": _q(lp, days=days, view="news"),
              "description": "Every record in the period, newest first"}]
    if public:
        views += [{"key": "consensus", "label": "Consensus", "href": _q(lp, days=days, view="v2", page="consensus"),
                   "description": "Where the coverage agrees, and where it does not"},
                  {"key": "horizons", "label": "Three horizons", "href": _q(lp, days=days, view="v2", page="horizons"),
                   "description": "What the coverage says about the next three to five years"}]
    out: List[Dict[str, Any]] = []
    if not on_front:
        out.append({"kind": "link", "key": "front", "label": "Front page", "href": front})
    out.append({"kind": "menu", "key": "views", "label": "Views", "items": views})
    fp = ctx.get("feed_params")
    if fp is not None:
        q = _feed_query(days, fp)
        out.append({"kind": "menu", "key": "feeds", "label": "Feeds", "items": [
            {"key": "rss", "label": "RSS", "href": f"feed.xml?{q}", "description": "Subscribe in a feed reader"},
            {"key": "ai", "label": "AI feed", "href": f"feed.json?{q}", "description": "JSON feed for AI assistants (JSON Feed 1.1)"}]})
    guides = guide_urls(market)
    if guides:
        out.append({"kind": "menu", "key": "research", "label": "Research",
                    "items": [{"key": f"g{i}", "label": lbl, "href": url} for i, (url, lbl) in enumerate(guides)]})
    if public:
        out.append({"kind": "link", "key": "pricing", "label": "Pricing", "href": msub.subscribe_href(market["id"])})
    rfp = rfp_url(market)
    if rfp:
        out.append({"kind": "link", "key": "rfp", "label": "RFP Builder", "href": rfp, "badge": "Beta"})
    return out


def navbar(ctx: Dict[str, Any], *, active: Optional[str] = None) -> str:
    """Navbar: the site name, "by" and the Cyberfuturists logo, the menus, and the Advisory + Submit news pair.
    Below lg the menu folds into a panel."""
    from app.services import market_brand
    from app.services import market_inquiry as inq
    from app.services.market_report_html import _relink

    market, lp, days = ctx["market"], ctx["link_params"], ctx["days"]
    entries = nav_entries(ctx, on_front=active == "front")
    home = _q(lp, days=days, view="v2")
    brand = (f'<a href="{home}" class="tap-target shrink-0 rounded-button text-nav font-medium whitespace-nowrap '
             f'text-nav-hover underline-offset-4 hover:underline focus-visible:focus-ring">{esc(market["name"])}</a>')
    if market_brand.is_cyberfuturists():
        brand += ('<span class="mr-2 ml-2.5 text-nav text-on-dark/70">by</span><a href="https://cyberfuturists.com/" '
                  'class="tap-target shrink-0 rounded-button focus-visible:focus-ring">'
                  f'<img src="{_svg_uri("logo-nav.svg")}" alt="Cyber Futurists" width="152" height="24" '
                  'class="h-auto w-24 md:w-32"></a>')
    desktop = "".join(
        "<li>" + (_nav_menu(e["key"], e["label"], e["items"], active=active) if e["kind"] == "menu"
                  else _nav_link(e["label"], e["href"], active=e["key"] == active, badge=e.get("badge", ""))) + "</li>" for e in entries)
    public = bool(market.get("is_public"))
    advisory = inq.inquiry_href(market["id"]) if public else None
    pair = ('<div class="hidden gap-px rounded-button bg-surface-dark p-1 lg:flex">'
            + (f'<a href="{advisory}" class="flex w-24 justify-center rounded-button py-2.5 text-button leading-5 '
               'font-semibold text-on-dark transition-colors duration-150 ease-out hover:text-nav-hover '
               'focus-visible:focus-ring pointer-coarse:py-3">Advisory</a>' if advisory else "")
            + '<a href="#mm-tip" data-ripple class="relative isolate flex min-w-40 justify-center overflow-hidden '
            'rounded-button bg-button-primary px-4 py-2.5 text-button leading-5 font-semibold whitespace-nowrap '
            'text-surface-hero transition-[filter] duration-150 ease-out hover:brightness-105 focus-visible:focus-ring '
            'pointer-coarse:py-3">Submit news</a></div>')
    mobile = []
    for e in entries:
        if e["kind"] == "link":
            mobile.append(_nav_link(e["label"], e["href"], active=e["key"] == active, block=True, badge=e.get("badge", "")))
        else:
            mobile.append(f'<div class="flex flex-col gap-0.5"><p class="px-3 pb-1 text-caption text-on-dark/70">{esc(e["label"])}</p>'
                          '<ul class="flex flex-col gap-0.5">' + "".join(
                              f'<li>{_nav_link(i["label"], i["href"], active=i["key"] == active, block=True)}</li>'
                              for i in e["items"]) + "</ul></div>")
    return ('<nav aria-label="Main" data-navbar class="relative"><div class="mx-auto box-content max-w-content px-6 pt-3">'
            '<div class="flex h-16 items-center rounded-md bg-surface-card-dark pr-3 pl-5 lg:pr-2">' + brand
            + '<ul data-glide="nav" class="relative ml-6 hidden items-center gap-0.5 lg:flex"><li role="none" '
            'aria-hidden="true" data-glide-sheet class="pointer-events-none absolute top-0 left-0 rounded-button '
            f'bg-surface-hover-dark opacity-0"></li>{desktop}</ul><span class="flex-1"></span>{pair}'
            '<button type="button" data-menu-toggle aria-expanded="false" aria-controls="site-menu" class="group flex '
            'size-11 items-center justify-center rounded-button text-on-dark transition-colors duration-150 ease-out '
            'hover:bg-nav-hover/6 hover:text-nav-hover focus-visible:focus-ring lg:hidden"><span class="sr-only">Menu</span>'
            '<span aria-hidden="true" class="relative block h-3 w-5"><span class="absolute inset-x-0 top-0 h-0.5 bg-current '
            'transition-transform duration-150 group-aria-expanded:top-1.25 group-aria-expanded:rotate-45"></span>'
            '<span class="absolute inset-x-0 bottom-0 h-0.5 bg-current transition-transform duration-150 '
            'group-aria-expanded:bottom-1.25 group-aria-expanded:-rotate-45"></span></span></button></div></div>'
            '<div id="site-menu" data-menu-panel hidden class="absolute inset-x-0 top-full z-30 -translate-y-2 border-y '
            'border-line-divider-dark bg-surface-dark opacity-0 transition-[opacity,translate] duration-150 ease-out '
            'data-open:translate-y-0 data-open:opacity-100 motion-reduce:transition-none lg:hidden">'
            '<div class="mx-auto box-content flex max-w-content flex-col gap-4 px-6 py-4">' + "".join(mobile)
            + '<div class="flex flex-wrap items-center gap-4 border-t border-line-divider-dark pt-4">'
            + button("Submit news", "#mm-tip", size="xs", arrow="→")
            + (f'<a href="{advisory}" class="rounded-button px-3 py-2 text-nav text-on-dark hover:text-nav-hover '
               'focus-visible:focus-ring">Advisory</a>' if advisory else "")
            + "</div></div></div></nav>")


def feed_card(market: Dict[str, Any]) -> str:
    """The house ad for the intelligence feed (user, 27 Oct 2026: visible, not obtrusive) as a small dark card
    in the sidebar above Sponsored (Oliver, 10 Nov 2026: the header strip was too big and crowded the top of
    the page). Public markets only, front page only, as the v2 strip was."""
    from app.services import market_subscription as msub

    if not market.get("is_public"):
        return ""
    return ('<aside aria-label="Intelligence feed" data-reveal class="flex flex-col items-start gap-3 rounded-md '
            'bg-surface-card-dark p-5 text-on-dark">'
            '<p class="text-caption"><span class="font-medium text-nav-hover">All the data we collect and curate, '
            'in your AI tools.</span> Updated daily, checked weekly by our analysts, from $279 a month.</p>'
            + button("See plans and pricing", msub.subscribe_href(market["id"]), size="xs", arrow="→") + "</aside>")


def _live_dot() -> str:
    """LiveDot: the green "live" dot. Its swelling ring was removed (Mariam, 24 Nov 2026), so the dot is still."""
    return '<span aria-hidden="true" class="size-2 shrink-0 rounded-full bg-chip-green"></span>'


def _hero_art(when: Optional[datetime]) -> str:
    """The hero illustration (Mariam, 24 Nov 2026: a robot with a magnifying glass beside a calendar tile),
    inline so its date can be the page's own. Her file draws "10 November 2026" as fixed shapes; on a page
    that is rebuilt every day that date would be wrong, so those three shapes are replaced by text in the
    same place, size and colour, set from the page's generated date. Without a date the file is used as drawn."""
    svg = _asset("hero-news.svg")
    if when is not None:
        marks = (("M181.039 76.9159", f'<text x="191.4" y="76.6" text-anchor="middle" font-size="10.3" fill="#94959E">{when.year}</text>'),
                 ("M87.7146 165.56", f'<text x="72" y="165.6" font-size="90" letter-spacing="-2.5" fill="#899FE5">{when.day}</text>'),
                 ("M74.1686 201.489", f'<text x="72.6" y="201.5" font-size="27" letter-spacing="-0.3" fill="#94959E">{when.strftime("%B")}</text>'))
        for start, text_ in marks:
            svg, hits = re.subn(r'<path d="' + re.escape(start) + r'[^"]*"[^>]*/>', text_, svg, count=1)
            if hits != 1:   # the artwork changed: draw it as it is rather than half-replaced
                svg = _asset("hero-news.svg")
                break
    return svg.replace("<svg ", '<svg aria-hidden="true" focusable="false" class="block h-auto w-full" '
                       'style="font-family:var(--font-sans)" ', 1)


def _eu_badge() -> str:
    """The small EU badge (eu-blue disc, the 12 stars) before the European option of the vendor filter."""
    return ('<span aria-hidden="true" class="flex size-4 shrink-0 items-center justify-center rounded-full bg-eu-blue">'
            f'<img src="{_svg_uri("eu-stars.svg")}" alt="" width="12" height="12" class="size-3"></span>')


def overline(kicker: str, period_txt: str, generated: Optional[datetime] = None) -> str:
    """The line over the Analyst View's title (Mariam, 24 Nov 2026): the kicker and the period with no repeated
    date and no clock time, "Cyberfuturists · 3–10 November 2026" (the month is said once when both days share
    it). The generated date is added only when it is not the last day of the period."""
    short = re.sub(r"(\d{1,2}) ([^\W\d]+)–(\d{1,2}) \2 (\d{4})", r"\1–\3 \2 \4", f"{kicker} · {period_txt}")
    made = generated.strftime("%-d %B %Y") if generated else ""
    end = re.search(r"–(\d{1,2} [^\W\d]+ \d{4})", f"{kicker} · {period_txt}")
    return f"{short} · Generated {made}" if made and (not end or end.group(1) != made) else short


def _powered_by() -> str:
    logo = (_asset("aunoo.svg").replace('fill="#212225"', 'fill="currentColor"')
            .replace('style="display: block;"', ""))
    logo = re.sub(r'width="[^"]+" height="[^"]+"', 'width="81" height="15" aria-hidden="true" focusable="false"', logo, count=1)
    return ('<p class="flex shrink-0 items-center gap-2 text-body text-on-dark/70"><span>Powered by</span>'
            f'<span class="sr-only">aunoo</span><span class="inline-flex">{logo}</span></p>')


def hero(ctx: Dict[str, Any], *, eyebrow: str, title: str, sub: str, filters: List[Tuple[str, str]],
         clock: bool = True, note: str = "", corner: str = "", swap: Iterable[str] = (),
         art: bool = False, titled: Iterable[str] = (), lead: bool = False, back: Optional[str] = None,
         extra: str = "") -> str:
    """The hero as a title over a control strip (Mariam, 24 Nov 2026) on a plain dark surface (her
    ``HeroSection plain``: no dot grid on AI in the SOC): 160px top, the text down the left edge, then one strip
    along the bottom edge under a 1px rule with the page's controls on the left and Powered by aunoo at the
    right end. The strip is a wrapping row: Powered by drops under the controls only when they would overlap.
    The strip sits right above the section row, so the two read as one toolbar.

    ``art`` (the front page): the hero illustration sits right of the title, bottom-aligned with it (above
    it on phones), and the "Generated …" line stays for screen readers only. Other pages show ``eyebrow``
    over the title.

    ``filters`` = (label, tabs html). The label is the tabs' accessible name and is not drawn (the tab labels
    say what they filter), except for a filter named in ``titled`` (Runs, Feeds). A filter named in ``swap``
    replaces the page's content in place (``data-view-filter``; see the view swap in the page script).
    ``lead`` (the Analyst View): the title at display size, the question in white under it, then the scope.
    ``back``: a Back button over the eyebrow (section pages). ``extra``: html after the filters in the strip.
    ``clock`` is accepted for older callers; the visitor's clock is no longer on the page."""
    swap, titled = set(swap), set(titled)

    def group(lbl: str, html_: str) -> str:
        mark = f' data-view-filter="{esc(lbl)}"' if lbl in swap else ""
        if lbl in titled:
            return (f'<div class="flex min-w-0 max-w-full flex-col gap-3"{mark}>'
                    f'<p class="text-caption text-on-dark/70">{esc(lbl)}</p>{html_}</div>')
        return f'<div class="min-w-0 max-w-full"{mark}>{html_}</div>'
    shown = [(lbl, html_) for lbl, html_ in filters if html_]
    tabs = "".join(group(lbl, html_) for lbl, html_ in shown)
    labelled = any(lbl in titled for lbl, _ in shown) or bool(extra)
    big = lead or len(title) <= 28
    text_ = (f'<h1 data-reveal="blur" data-view-text="title" class="text-heading-m-strong text-nav-hover '
             f'{"md:text-display" if big else "md:text-h1"}">{esc(title)}</h1>'
             + (f'<p data-reveal data-view-text="sub" class="max-w-measure text-body-l{" text-nav-hover" if lead else ""}">'
                f'{esc(sub)}</p>' if sub else "")
             + (f'<p data-reveal class="max-w-measure text-body{"" if lead else " text-on-dark/70"}">{esc(note)}</p>'
                if note else ""))
    if art:
        # Decorative; the date on its calendar tile is the page's generated date (see _hero_art).
        top = ('<div class="flex flex-col gap-6 md:flex-row md:items-end md:justify-between">'
               f'<div data-reveal class="w-full max-w-100 shrink-0 md:order-last">{_hero_art(ctx.get("generated"))}'
               f'<p class="sr-only" data-view-text="generated">{esc(eyebrow)}</p></div>'
               f'<div class="flex min-w-0 flex-col gap-4">{text_}</div></div>')
    else:
        top = ('<div class="flex max-w-200 flex-col gap-4">'
               + (f'<span data-reveal class="self-start">{back_button(back, dark=True)}</span>' if back else "")
               + (f'<p data-reveal class="text-eyebrow-wide text-on-dark/70">{esc(eyebrow)}</p>' if eyebrow else "")
               + text_ + "</div>")
    right = (f'<div class="flex flex-col gap-2 md:items-end"><p class="text-caption text-on-dark/70">{esc(corner)}</p>'
             f"{_powered_by()}</div>") if corner else _powered_by()
    return ('<section class="relative overflow-hidden bg-surface-dark">'
            '<div data-reveal-group class="relative mx-auto box-content max-w-content px-6 pt-40">'
            f'<div class="flex flex-col gap-12 text-on-dark md:gap-14">{top}'
            f'<div data-reveal class="flex flex-wrap {"items-end" if labelled or corner else "items-center"} justify-between '
            'gap-6 border-t border-line-divider-dark pt-5 pb-10">'
            f'<div class="flex min-w-0 max-w-full flex-wrap {"items-end gap-x-10 gap-y-5" if labelled else "gap-x-6 gap-y-4"}">'
            f"{tabs}{extra}</div>{right}</div></div></div></section>")


def _section_row(cells: str) -> str:
    """The sticky section row as plain tabs (Mariam, 12 Nov 2026): labels on a page-coloured band over a 1px
    baseline, so cards pass under a clean strip; hover and the current section share one 2px underline that
    glides between cells (the glide sheet, drawn as a bottom border). A 16px blur fades out under the band.
    When the cells do not fit, the row scrolls sideways to keep the current cell centred, and an arrow
    button shows on each side that has more cells (page script)."""
    arrow = ('<button type="button" data-section-{0} hidden aria-label="{1}" class="absolute inset-y-0 {2} z-10 grid w-11 '
             'place-items-center bg-surface-page text-primary transition-colors duration-150 ease-out hover:bg-button-fill '
             'focus-visible:focus-ring focus-visible:-outline-offset-2"><svg aria-hidden="true" viewBox="0 0 12 12" '
             'class="size-3"><path d="{3}" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" '
             'stroke-linejoin="round"></path></svg></button>')
    return ('<div data-section-nav class="sticky top-0 z-30 bg-surface-page pt-3">'
            '<div aria-hidden="true" class="pointer-events-none absolute inset-x-0 top-full h-4 mask-b-from-0% '
            'backdrop-blur-xs"></div>'
            '<nav aria-label="Sections" class="mx-auto box-content max-w-content px-6">'
            '<div class="relative overflow-hidden border-b border-button-fill"><ul data-glide="sections" '
            'class="relative flex overflow-x-auto [scrollbar-width:none]">'
            '<li role="none" aria-hidden="true" data-glide-sheet class="pointer-events-none absolute top-0 left-0 '
            f'border-b-2 border-primary opacity-0"></li>{cells}</ul>'
            + arrow.format("prev", "Earlier sections", "left-0", "M7.5 2.5 4 6l3.5 3.5")
            + arrow.format("next", "More sections", "right-0", "M4.5 2.5 8 6 4.5 9.5")
            + "</div></nav></div>")


#: One cell's link in the section row: 70% at rest, full on hover and while its section is in view.
_SECTION_LINK = ('group/s relative flex h-12 w-full items-center justify-center gap-1.5 px-4 text-nav whitespace-nowrap '
                 'text-primary/70 transition-colors duration-150 ease-out hover:text-primary focus-visible:focus-ring '
                 'focus-visible:-outline-offset-2 aria-[current=true]:text-primary lg:px-2.5')


def section_nav(cells_: List[Any]) -> str:
    """SectionNav: the sticky row of the page's cards, each with its marker icon (grey at rest, its section's
    colour while in view; a cell without a chip colour, Analysis included, stays dark). Hover and the current
    cell share one gliding underline. A cell is a section key (its label is the section's heading) or
    (anchor id, label) for another card on the page."""
    from app.services.market_report_html import V2_SECTIONS

    cells = []
    for c in cells_:
        k, label = (c, V2_SECTIONS[c]["heading"]) if isinstance(c, str) else c
        tone = SECTION_TONE.get(k, "other") if k in SECTION_ICONS else "other"
        active = SECTION_ACTIVE.get(tone, "var(--color-primary)")
        icon = ""
        if k in SECTION_ICONS or k in SECTION_ICONS_ADDED:
            uri = _svg_uri(f"sections/{k}.svg")
            icon = ('<span aria-hidden="true" class="size-5 shrink-0 bg-current text-primary/70 transition-[scale] '
                    'duration-250 ease-[cubic-bezier(0.34,1.56,0.64,1)] group-hover/s:text-primary '
                    'group-aria-[current=true]/s:text-(--mk)! motion-safe:group-aria-[current=true]/s:scale-110 lg:size-4" '
                    f'style="--mk:{active};mask:url({uri}) center / contain no-repeat;-webkit-mask:url({uri}) center / contain no-repeat"></span>')
        cells.append(f'<li class="relative shrink-0 lg:flex-1"><a href="#{esc(k)}" data-section-link '
                     f'data-glide-item="sections" class="{_SECTION_LINK}">{icon}{esc(label)}</a></li>')
    return _section_row("".join(cells))


_CONTACT_JS = r"""
(function(){var f=document.getElementById('mm-contact-form');if(!f)return;var t0=Date.now();
var radios=[].slice.call(f.querySelectorAll('[data-kind-input]')),m=document.getElementById('mm-contact-msg'),base=f.getAttribute('data-base');
var btn=f.querySelector('button[type=submit]'),lbl=btn.querySelector('[data-submit-label]');
var labels={news:'Send',missing:'Tell us',trial:'Request trial',data:'Ask about access'};
var kinds=radios.map(function(r){return r.value;});
function show(k){radios.forEach(function(r){r.checked=r.value===k;});[].forEach.call(f.querySelectorAll('[data-kinds]'),function(g){var on=g.getAttribute('data-kinds').split(' ').indexOf(k)>=0;
g.hidden=!on;var i=g.querySelector('input');if(i)i.required=on&&g.hasAttribute('data-required');});lbl.textContent=labels[k]||'Send';m.textContent='';}
radios.forEach(function(r){r.addEventListener('change',function(){if(r.checked)show(r.value);});});
function pick(){var k={'#mm-data':'data','#mm-missing':'missing','#mm-tip':'news','#mm-trial':'trial'}[location.hash];
if(!k||kinds.indexOf(k)<0)return;show(k);}
pick();addEventListener('hashchange',pick);
[].forEach.call(f.querySelectorAll('input[type=url],input[name=website]'),function(u){u.addEventListener('blur',function(){var v=u.value.trim();
if(v&&!/^https?:[/][/]/i.test(v))u.value='https://'+v.replace(/^[a-z]*:?[/]+/i,'');});});
f.addEventListener('submit',function(e){e.preventDefault();if(!f.reportValidity())return;var k=(radios.filter(function(r){return r.checked;})[0]||radios[0]).value,el=f.elements,d,ep,ok;
if(k==='news'){ep='news-tip';d={url:el['url'].value,note:el['note'].value,email:el['email2'].value};ok='Thanks. We will read it.';}
else if(k==='missing'){ep='vendor-request';d={company:el['company'].value,website:el['website'].value,email:el['email'].value,note:el['note'].value};ok='Thanks. We will look at '+d.company+' and reply at '+d.email+'.';}
else if(k==='data'){ep='contact-request';d={kind:'data',name:el['name'].value,company:el['org'].value,email:el['email'].value,note:el['need'].value};ok='Thanks. We will reply at '+d.email+'.';}
else{ep='trial-request';d={name:el['name'].value,email:el['email'].value,title:el['title'].value};ok='Thanks. We will be in touch at '+d.email+'.';}
d.nickname=el['nickname'].value;d.elapsed_ms=Date.now()-t0;btn.disabled=true;m.textContent='Sending…';
fetch(base+ep,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(d)})
.then(function(r){return r.json().then(function(j){return {ok:r.ok,j:j};},function(){return {ok:r.ok,j:null};});})
.then(function(x){btn.disabled=false;if(x.ok){f.reset();show(k);m.textContent=ok;}
else{m.textContent=(x.j&&typeof x.j.detail==='string')?x.j.detail:'Could not send it.';}})
.catch(function(){btn.disabled=false;m.textContent='Could not send it from this copy of the page.';});});})();
"""


def contact(market: Dict[str, Any], *, trial: bool) -> str:
    """NewsContact on the dark footer: copy on the left (with the intelligence feed and Advisory links), the
    form on the right. The choice is radio cards (Mariam, 24 Nov 2026; it was Tabs: a form question with
    sentence-length answers); each kind posts to its own endpoint, as on the v2 page."""
    from app.services import market_inquiry as inq
    from app.services import market_subscription as msub

    mid, name, public = int(market["id"]), market["name"], bool(market.get("is_public"))
    kinds = [("news", "Submit news"), ("missing", "My company is missing"), ("data", "Data or MCP access")]
    if trial:
        kinds.append(("trial", "Full report and data"))
    field_cls = ("h-12 w-full rounded-button bg-surface-dark px-4 text-label text-nav-hover placeholder:text-on-dark/70 "
                 "focus-visible:focus-ring")

    def field(kinds_: str, name_: str, label: str, req: bool = False, extra: str = "") -> str:
        on = "news" in kinds_.split()
        return (f'<label data-kinds="{kinds_}"{" data-required" if req else ""}{"" if on else " hidden"} '
                'class="flex flex-col gap-2 text-caption text-on-dark">'
                f'<span>{esc(label)}{"<span aria-hidden=\"true\"> *</span>" if req else ""}</span>'
                f'<input class="{field_cls}" name="{name_}" maxlength="500" {extra}{" required" if req and on else ""}></label>')
    link = "tap-target rounded-button text-nav-hover underline underline-offset-4 focus-visible:focus-ring"
    paras = [f'Send us a story about {esc(name)} that is not here, tell us your company belongs on the list'
             + (", or ask for the full report and data" if trial else "") + ". We read everything; what goes on the page is our call.",
             f'Everything here is open to read. If you want the data in your own tools, the '
             f'<a href="{msub.subscribe_href(mid)}" class="{link}">intelligence feed</a> starts at $279 a month, or '
             f'<a href="#mm-data" class="{link}">ask about data access</a> below.']
    if public:
        paras.append(f'Choosing a product in this market? <a href="{inq.inquiry_href(mid)}" class="{link}">Advisory</a> helps '
                     'buyers build a shortlist, test vendor claims and plan a proof of concept.')
    # Native radios, so arrow keys and screen readers get a radio group; each answer is a card with a radio
    # mark, side by side (they wrap when the form is narrow), in the fields' own style.
    cards = "".join(
        '<label class="group/k flex min-h-12 cursor-pointer items-center gap-3 rounded-button bg-surface-dark px-4 py-3 '
        'text-label text-on-dark transition-colors duration-150 ease-out hover:bg-surface-hover-dark '
        'has-checked:text-nav-hover has-focus-visible:focus-ring">'
        f'<input type="radio" name="kind" value="{k}"{" checked" if i == 0 else ""} data-kind-input class="sr-only">'
        '<span aria-hidden="true" class="grid size-5 shrink-0 place-items-center rounded-full border-2 border-on-dark/50 '
        'transition-colors duration-150 ease-out group-has-checked/k:border-nav-hover"><span class="size-2.5 scale-0 '
        'rounded-full bg-nav-hover transition-transform duration-250 ease-[cubic-bezier(0.23,1,0.32,1)] '
        f'group-has-checked/k:scale-100 motion-reduce:transition-none"></span></span>{esc(lbl)}</label>'
        for i, (k, lbl) in enumerate(kinds))
    from app.services.market_report_html import _HP_FIELD
    return ('<div id="mm-contact" tabindex="-1" class="grid scroll-mt-24 grid-cols-1 gap-grid outline-none '
            'lg:grid-cols-[1fr_--spacing(150)]"><div data-reveal class="flex flex-col gap-5 py-2 text-on-dark lg:pr-10">'
            '<span id="mm-tip"></span><span id="mm-data"></span><span id="mm-missing"></span>'
            + ('<span id="mm-trial"></span>' if trial else "")
            + '<h2 class="text-heading-m-strong text-nav-hover md:text-h2">Get in touch</h2>'
            + "".join(f'<p class="max-w-measure text-body-l">{p}</p>' for p in paras) + "</div>"
            f'<form id="mm-contact-form" data-reveal data-base="/api/market-monitor/markets/{mid}/" novalidate '
            'class="flex flex-col gap-5 rounded-md bg-surface-card-dark p-6 text-on-dark md:p-10">'
            '<fieldset class="flex flex-wrap gap-2"><legend class="pb-2 text-caption">What is it about?</legend>'
            + cards + '</fieldset>'
            + _HP_FIELD.replace('class="mm-hp"', 'class="mm-hp absolute -left-[9999px] size-px overflow-hidden"')
            + '<p class="text-caption">Fields marked <span aria-hidden="true">*</span><span class="sr-only">with an '
            'asterisk</span> are required.</p>'
            + field("news", "url", "Link", True, 'type="url" autocomplete="url" placeholder="https://"')
            + field("missing", "company", "Company", True, 'autocomplete="organization"')
            + field("missing", "website", "Website", False, 'autocomplete="url" placeholder="https://"')
            + field("trial data", "name", "Name", True, 'autocomplete="name"')
            + field("data", "org", "Company", True, 'autocomplete="organization"')
            + field("trial", "title", "Title", False, 'autocomplete="organization-title"')
            + field("missing trial data", "email", "Your email", True, 'type="email" autocomplete="email"')
            + field("data", "need", "What do you need?", False,
                    'placeholder="MCP access for our agents, a data export, a team licence"')
            + field("news", "email2", "Your email (optional)", False, 'type="email" autocomplete="email"')
            + field("news missing", "note", "Anything else (optional)")
            + '<span class="self-start"><button type="submit" data-ripple class="group/btn relative isolate inline-flex '
            'items-center justify-center gap-2 overflow-hidden rounded-button bg-button-primary px-panel py-3.5 '
            'text-button-snug text-surface-hero transition-[scale,filter] duration-150 ease-out hover:brightness-105 '
            'focus-visible:focus-ring motion-safe:active:scale-98 disabled:opacity-60"><span data-submit-label>Send</span>'
            '</button></span><p id="mm-contact-msg" class="text-caption" role="status" aria-live="polite"></p></form></div>'
            f"<script>{_CONTACT_JS}</script>")


def footer(ctx: Dict[str, Any]) -> str:
    """The dark footer: Get in touch, the site line (period, About, Privacy, Consensus, Three horizons), the
    legal line and the AI notice (EU AI Act Art. 50, visible)."""
    from app.compliance.ai_disclosure import disclosure_text
    from app.services import market_brand
    from app.services.market_report_html import _relink

    market, lp, days = ctx["market"], ctx["link_params"], ctx["days"]
    links = []
    if market_brand.about_page():
        about = _q(lp, days=days, view="v2", page="about")
        links += [("About", about), ("Privacy", about + "#privacy"), ("AI disclosure", about + "#ai")]
    if market.get("is_public"):
        links += [("Consensus", _q(lp, days=days, view="v2", page="consensus")),
                  ("Three horizons", _q(lp, days=days, view="v2", page="horizons"))]
    line = "".join(f'<span aria-hidden="true">·</span><a href="{h}" class="tap-target rounded-button underline-offset-4 '
                   f'hover:text-nav-hover hover:underline focus-visible:focus-ring">{esc(t)}</a>' for t, h in links)
    year = datetime.now(timezone.utc).year
    legal = (f'<span>© {year} Cyber Futurists. All rights reserved.</span>'
             '<span>Cyberfuturists is owned by Aunoo AI Ltd (Company no. 16402069)</span>'
             if market_brand.is_cyberfuturists() else f"<span>© {year} Aunoo AI Ltd.</span>")
    return ('<footer class="bg-surface-dark text-on-dark"><div data-reveal-group class="mx-auto box-content flex '
            'max-w-content flex-col gap-16 px-6 pt-section-y pb-12">'
            + contact(market, trial=bool(ctx.get("teaser")))
            + '<div data-reveal class="flex flex-col gap-4 border-t border-line-divider-dark pt-8 text-caption text-on-dark/70">'
            '<div class="flex flex-col gap-4 lg:flex-row lg:items-end lg:justify-between">'
            f'<p class="flex flex-wrap items-center gap-x-2 gap-y-1"><span>{esc(market["name"])} · {esc(ctx.get("period_txt") or "")}'
            f'</span>{line}</p><p class="flex flex-wrap gap-x-4 gap-y-1">{legal}</p></div>'
            f'<p class="ai-disclosure" role="note">{esc(disclosure_text(long=True))}</p></div></div></footer>')


_FONT = ('<link rel="preconnect" href="https://fonts.googleapis.com"><link rel="preconnect" href="https://fonts.gstatic.com" '
         'crossorigin><link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Geist:wght@400..700&display=swap">')


def document(title: str, description: str, body: str) -> str:
    """The page: Geist, the compiled design CSS, the machine-readable AI marker, skip link, the script."""
    from app.compliance.ai_disclosure import html_meta_tags as _ai_meta

    return new_tab(
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        f'<meta name="description" content="{esc(description)}">' + _ai_meta()
        + f"<title>{esc(title)}</title>{_FONT}<style>{site_css()}</style>"
        "<script>document.documentElement.classList.add('js')</script></head>"
        '<body class="bg-surface-page text-primary"><a href="#main" class="sr-only rounded-button bg-button-primary px-4 '
        'py-2 text-button text-surface-hero focus:not-sr-only focus:absolute focus:top-4 focus:left-4 focus:z-50">'
        "Skip to content</a>" + body + f"<script>{_PAGE_JS}</script></body></html>")


# ---------------------------------------------------------------------------
# Pages
# ---------------------------------------------------------------------------

#: News panels in the live order, one per row at the full main column (Mariam, 24 Nov 2026: the live pairs left
#: each card about 390px wide beside the sidebar, too narrow to read).
_PAIRS = ("moves", "wider", "launches", "hiring", "cases", "voices", "social", "research")
_SHOW = 3


def _period_tabs(ctx: Dict[str, Any], *, section: Optional[str] = None, topic: Optional[int] = None) -> str:
    from app.services.market_report_html import _relink

    lp, days = ctx["link_params"], ctx["days"]
    return tab_links([(period_label(d), _q(lp, days=d, view="v2", section=section, topic=topic), d == days)
                      for d in (7, 30, 90)], "Reporting period")


def _region_tabs(ctx: Dict[str, Any], *, section: Optional[str] = None) -> str:
    from app.services.market_report_html import _relink

    if not ctx.get("region_filter"):
        return ""
    base = {k: v for k, v in ctx["link_params"].items() if k != "region"}
    # The European option carries the small EU badge (Mariam, 23 Nov 2026).
    return tab_links([(lbl, _q(base, days=ctx["days"], view="v2", region=r, section=section), r == ctx.get("region"),
                       _eu_badge() if r else "")
                      for lbl, r in (("All vendors", None), ("European vendors", "europe"))], "Vendors shown")


def _scope_tabs(ctx: Dict[str, Any]) -> str:
    links = ctx.get("market_switch") or []
    if len(links) < 2:
        return ""
    return tab_links([(l["label"], l["href"], bool(l.get("current"))) for l in links], "Market scope")


def _generated(ctx: Dict[str, Any]) -> str:
    return "Generated " + ctx["generated"].strftime("%-d %B %Y, %H:%M UTC")


def _section_items(key: str, items: List[Any], ctx: Dict[str, Any], *, total: Optional[int] = None,
                   side: bool = False) -> List[str]:
    """One section's entries as separate articles, so a panel can show a few and fold the rest. ``side``:
    stories are rows, text left and a small photo right (the front page)."""
    lp, images, logos = ctx["link_params"], ctx.get("images"), ctx.get("logos")
    tone = SECTION_TONE.get(key, "other")
    if key == "analysis":
        return [piece_story(p, lp) for p in items]
    if key == "hiring":
        sig = [d for d in items if d.get("event_type") == "significant_hiring"]
        heads = [d for d in items if d.get("event_type") == "headcount_change"]
        return [x for x in (hiring_story(sig, total=total, logos=logos), headcount_story(heads, logos=logos)) if x]
    if key == "research":
        return research_items(items, logos)
    if key == "voices":
        return voice_posts(items)
    if key == "social":
        return voice_posts(items) + highlight_posts(ctx["parts"].get("highlights") or [])
    out = [story(d, tone, images=images, logos=logos, side=side) for d in items
           if d.get("event_type") != "significant_hiring"]
    hire = [d for d in items if d.get("event_type") == "significant_hiring"]
    if hire:
        out.append(hiring_story(hire, logos=logos))
    return out


def _empty_line(key: str, days: int) -> str:
    from app.services.market_report_html import V2_SECTIONS

    sec = V2_SECTIONS[key]
    return empty(sec["empty"]) if sec.get("empty") else empty(f'No {sec["thing"]} in the last {days} days.')


def _strip(key: str, ctx: Dict[str, Any]) -> Optional[str]:
    """The note that leads a section (hiring: open roles and how many vendors list jobs)."""
    if key != "hiring":
        return None
    h = ctx.get("hiring") or {}
    if not int(h.get("openings") or 0):
        return None
    return (f'<strong class="font-medium">{int(h["openings"])}</strong> open roles; '
            f'{esc((h.get("coverage") or {}).get("label") or "coverage unknown")}.')


def _wide(ctx: Dict[str, Any], hero_html: str, content: str, *, doc_title: str, description: str,
          active: Optional[str] = None) -> str:
    """A page whose content runs the full content width under the hero (section pages, the news river)."""
    body = ('<header class="absolute inset-x-0 top-0 z-20">' + navbar(ctx, active=active) + "</header>"
            '<main id="main">' + hero_html + '<div aria-hidden="true" class="h-12"></div>'
            '<section class="relative"><div data-reveal-group class="mx-auto box-content flex max-w-content flex-col '
            f'px-6 pb-section-y">{content}{ctx.get("shared_note") or ""}</div></section></main>' + footer(ctx))
    return document(doc_title, description, body)


def _news_panel(key: str, entries: List[str], ctx: Dict[str, Any], *, count: int) -> str:
    """A front-page news panel: 3 entries from md (2 on phones), the rest in "Show N more", "All N →"."""
    from app.services.market_report_html import V2_SECTIONS, _relink

    sec = V2_SECTIONS[key]
    more = (f"All {count}", _q(ctx["link_params"], days=ctx["days"], view="v2", section=key)) if count > 1 else None
    strip = _strip(key, ctx)
    if not entries:
        return panel(sec["heading"], _empty_line(key, ctx["days"]), id_=key, more=more, intro=sec["subline"], strip=strip)

    def mark(html_: str, cls: str) -> str:
        return re.sub(r'(<article\b[^>]*class=")', r"\g<1>" + cls + " ", html_, count=1) if cls else html_
    first = [mark(e, "max-md:hidden" if i == _SHOW - 1 else "") for i, e in enumerate(entries[:_SHOW])]
    body = "".join(first)
    rest = entries[_SHOW:]
    if len(entries) > _SHOW - 1:
        n = len(rest)
        inner = ((mark(entries[_SHOW - 1], "md:hidden") if len(entries) >= _SHOW else "")
                 + "".join(mark(e, "md:border-t-0" if i == 0 else "") for i, e in enumerate(rest)))
        body += disclosure(f'<span class="md:hidden">Show {n + 1} more</span><span class="max-md:hidden">Show {n} more</span>',
                           "Show fewer", inner, cls="" if n > 0 else "md:hidden",
                           body_cls=f"flex flex-col pt-6 {DIVIDED}")
    return panel(sec["heading"], body, id_=key, more=more, intro=sec["subline"], strip=strip, divided=True)


def front_page(ctx: Dict[str, Any]) -> str:
    """Mariam's front page: hero, sticky section nav, then the live layout (a main column and a 384px
    sidebar). Main: movers chart, the lead, Highlights, Analysis, the news panels in pairs, Who's Funding Who?
    Sidebar: Sponsored beside the chart, the map, topics, Who moved, attention, influencers, the briefing."""
    from app.services.market_report_html import (V2_SECTIONS, _V2_CAPS, _recent_movers, _relink, _spread_voices,
                                                 _v2_bucket_of)
    try:
        from app.services.market_report_html import _devs_of_vendors
    except ImportError:  # a site whose renderer predates the Europe filter never has eu_ids
        _devs_of_vendors = lambda devs, ids: devs  # noqa: E731

    market, lp, days = ctx["market"], ctx["link_params"], ctx["days"]
    logos, images = ctx.get("logos"), ctx.get("images")
    tone = market_tone(market)
    buckets, parts = ctx["buckets"], ctx["parts"]
    lead, lead_piece = parts.get("lead"), ctx.get("lead_piece")
    findings = list(ctx["assessment"].get("findings") or [])

    # The lead: our piece when fresh, else the lead development, else the first finding.
    if lead_piece is not None:
        lead_html = piece_story(lead_piece, lp, lead=True)
    elif lead is not None:
        lead_html = featured_story(lead, images=images, logos=logos)
    elif findings:
        lead_html = panel("Highlight", highlights(findings[:1], ctx["devs_by_id"], opened=True))
        findings = findings[1:]
    else:
        lead_html = panel("This period", empty(f"No development met the evidence bar in the last {days} days."))

    panels: Dict[str, str] = {}
    present: List[str] = []
    for key in V2_SECTIONS:
        items = list(buckets.get(key) or [])
        if lead is not None and lead_piece is None and key == _v2_bucket_of(lead):
            items = sorted([lead] + items, key=lambda d: str(d.get("date") or ""), reverse=True)
        if key in ("analysis", "wider") and not items:
            continue
        shown = _spread_voices(items, _V2_CAPS[key]) if key == "social" else (
            items[:_V2_CAPS[key]] if key in _V2_CAPS else items)
        count = len(items) + (len(parts.get("highlights") or []) if key == "social" else 0)
        total = sum(1 for d in items if isinstance(d, dict) and d.get("event_type") == "significant_hiring")
        entries = _section_items(key, shown, ctx, total=total, side=key != "analysis")
        if key == "analysis":
            sec = V2_SECTIONS[key]
            more = (f"All {count}", _q(lp, days=days, view="v2", section=key)) if count > 1 else None
            panels[key] = panel(sec["heading"], "".join(entries), id_=key, more=more, intro=sec["subline"], divided=True)
        else:
            panels[key] = _news_panel(key, entries, ctx, count=count)
        present.append(key)

    chart_card = ""
    if ctx.get("chart_html") and ctx.get("chart_inc_html"):
        chart_card = (switch("movers", incumbents_label(ctx.get("chart_inc_count")), cls="self-start")
                      + f'<div data-switch-panel="movers:0">{ctx["chart_html"]}</div>'
                      f'<div data-switch-panel="movers:1" hidden>{ctx["chart_inc_html"]}</div>')
    elif ctx.get("chart_html"):
        chart_card = ctx["chart_html"]

    # The section row follows the cards on the page (Mariam, 24 Nov 2026: with no cell for a card, the row
    # lost its place there): one cell per card, in the page's reading order (the phone order: main column, then
    # the sidebar). Added labels are the card titles where short; Top movers, Funding, Market map, Topics,
    # Attention and Influencers are hers.
    cells: List[Any] = [("movers", "Top movers")] if chart_card else []
    featured = ctx.get("featured") or []
    sponsored = ""
    if featured:
        heading = "Sponsored" if all(r.get("sponsored") for r in featured) else "Featured"
        sponsored = panel(heading, sponsored_list(featured, logos), id_="sponsored")
        cells.append(("sponsored", heading))
    if findings:
        cells.append(("highlights", "Highlights"))
    cells += present
    funding = investors(market, europe=bool(ctx.get("region")))
    if funding:
        cells.append(("investors", "Funding"))
    # Beside the chart: the small feed card, then Sponsored. One column-2 block spanning the chart's rows.
    side_top = feed_card(market) + sponsored

    side: List[str] = []
    if ctx.get("horizon"):
        side.append(panel("Market Maturity Map", maturity_map(ctx["horizon"], _q(lp, days=days, view="report") + "#mm-horizon"),
                          id_="market-map"))
        cells.append(("market-map", "Market map"))
    groups = topic_groups(ctx.get("topics"), lp, days)
    if groups:
        side.append(panel("What the market is talking about", bar_list(groups, tone), id_="topics"))
        cells.append(("topics", "Topics"))
    eu_ids = ctx.get("eu_ids")
    devs = ctx["assessment"].get("developments") or []
    side.append(panel("Who moved", who_moved(_recent_movers(_devs_of_vendors(devs, eu_ids) if eu_ids is not None else devs), logos),
                      id_="who-moved"))
    cells.append(("who-moved", "Who moved"))
    att = attention_groups(ctx.get("sov_rows") or [], logos, ctx.get("sov_prev"))
    if att:
        side.append(panel("Who got attention", bar_list(att, tone), id_="attention"))
        cells.append(("attention", "Attention"))
    infl = influencers(ctx.get("tracked") or [], ctx.get("top_voices"), teaser=bool(ctx.get("teaser")))
    if infl:
        side.append(panel("Influence and Influencers", infl, id_="influencers",
                          intro="Voices who posted this period first, then the rest we follow and track, by reach, "
                                "with places kept for each platform."))
        cells.append(("influencers", "Influencers"))
    if ctx.get("briefing_html"):
        side.append(ctx["briefing_html"])
        cells.append(("briefing", "Weekly briefing"))

    region_note = ""
    if ctx.get("region"):
        region_note = (f'<p class="rounded-md bg-surface-card px-6 py-4 text-body text-primary/70">Vendor charts and lists show the '
                       f'{len(eu_ids or [])} vendors headquartered in Europe. Market totals, news and analysis still cover the '
                       "whole market.</p>")
    pairs = "".join(panels[k] for k in _PAIRS if k in panels)
    main_rest = (region_note + lead_html
                 + (panel("Highlights", highlights(findings, ctx["devs_by_id"]), id_="highlights") if findings else "")
                 + panels.get("analysis", "")
                 + f'<div class="flex flex-col gap-grid">{pairs}</div>'
                 + funding)
    grid = ('<div class="grid grid-cols-1 items-start gap-grid lg:grid-cols-[minmax(0,1fr)_--spacing(96)] '
            'lg:grid-rows-[auto_auto_1fr]">'
            # #v2-chart is the old name of this card; the vendor pages still link to it.
            + ('<div id="movers" tabindex="-1" data-reveal class="relative flex scroll-mt-24 flex-col gap-6 rounded-md '
               'bg-surface-card p-6 outline-none md:p-8 lg:col-start-1 lg:row-start-1">'
               f'<span id="v2-chart" aria-hidden="true" class="absolute -top-24"></span>{chart_card}</div>' if chart_card else "")
            + (f'<div class="flex min-w-0 flex-col gap-grid lg:col-start-2 lg:row-span-2 lg:row-start-1">{side_top}</div>'
               if side_top else "")
            + f'<div class="flex min-w-0 flex-col gap-grid lg:col-start-1 lg:row-span-2 {"lg:row-start-2" if chart_card else "lg:row-start-1"}">{main_rest}</div>'
            f'<div class="flex min-w-0 flex-col gap-grid lg:col-start-2 {"lg:row-start-3" if side_top else "lg:row-start-1"}">{"".join(side)}</div></div>')
    filters = [("Market scope", _scope_tabs(ctx)), ("Vendors shown", _region_tabs(ctx)), ("Reporting period", _period_tabs(ctx))]
    body = ('<header class="absolute inset-x-0 top-0 z-20">' + navbar(ctx, active="front") + "</header>"
            '<main id="main">' + hero(ctx, eyebrow=_generated(ctx), title=market["name"],
                                      sub=f'Market News and Trends for {market["name"]}', filters=filters,
                                      swap=("Vendors shown", "Reporting period"), art=True)
            # Everything under the hero is one block, so the two filters can replace it without a page load.
            + '<div data-view-body>' + section_nav(cells) + '<div aria-hidden="true" class="h-9"></div>'
            '<section class="relative"><div data-reveal-group class="mx-auto box-content flex max-w-content flex-col px-6 '
            f'pb-section-y">{grid}{ctx.get("shared_note") or ""}</div></section></div></main>' + footer(ctx))
    return document(f'{market["name"]} front page', f'Market News and Trends for {market["name"]}.', body)


def _single(ctx: Dict[str, Any], *, title: str, eyebrow: str, sub: str, filters: List[Tuple[str, str]],
            content: str, doc_title: str, active: Optional[str] = None, titled: Iterable[str] = ()) -> str:
    """A page of the site that is not the front page: the same chrome, one column of content."""
    body = ('<header class="absolute inset-x-0 top-0 z-20">' + navbar(ctx, active=active) + "</header>"
            '<main id="main">' + hero(ctx, eyebrow=eyebrow, title=title, sub=sub, filters=filters, titled=titled)
            + '<section class="relative"><div data-reveal-group class="mx-auto box-content flex max-w-content flex-col '
            f'gap-grid px-6 pt-12 pb-section-y"><div class="mx-auto flex w-full max-w-200 flex-col gap-grid">{content}'
            f'{ctx.get("shared_note") or ""}</div></div></section></main>' + footer(ctx))
    return document(doc_title, sub or title, body)


def section_page(ctx: Dict[str, Any]) -> str:
    """One section as its own page (Mariam's sections page): every entry as its own card, in order, reading
    left to right: three across on desktop (two for a two-entry section, full width for one), one on phones.
    The hero has a Back button to this section on the front page and the front page's filters re-pointed at
    this section; Newest first / Ranked is ours. The hiring note leads, as on the card."""
    from app.services.market_report_html import (V2_SECTIONS, _V2_CAPS, _TEASER_END, _relink, _teaser_open)

    key, sort, market = ctx["section"], ctx.get("sort"), ctx["market"]
    sec = V2_SECTIONS[key]
    items = ctx["section_items"]
    count = ctx["section_count"]
    cap = _V2_CAPS.get(key)
    if key == "hiring" and ctx.get("teaser") and cap and len(items) > cap:
        sig = [d for d in items if d.get("event_type") == "significant_hiring"]
        entries = _section_items(key, items[:cap], ctx, total=len(sig))
        entries.append(_teaser_open("The remaining hiring entries")
                       + hiring_story([d for d in items[cap:] if d.get("event_type") == "significant_hiring"],
                                      logos=ctx.get("logos")) + _TEASER_END)
    else:
        entries = _section_items(key, items, ctx)
    lp, days = ctx["link_params"], ctx["days"]
    order = tab_links([("Newest first", _q(lp, days=days, view="v2", section=key), sort != "rank"),
                       ("Ranked", _q(lp, days=days, view="v2", section=key, sort="rank"), sort == "rank")], "Order")
    back = _q(lp, days=days, view="v2") + f"#{key}"
    cols = ("grid grid-cols-1 items-start gap-grid md:grid-cols-2 lg:grid-cols-3" if len(entries) >= 3 else
            "grid grid-cols-1 items-start gap-grid md:grid-cols-2" if len(entries) == 2 else
            "grid grid-cols-1 items-start gap-grid")
    cards = "".join(f'<div data-reveal class="flex min-w-0 flex-col rounded-md bg-surface-card p-6 text-primary">{e}</div>'
                    for e in entries)
    if not cards:
        cards = ('<div data-reveal class="flex flex-col rounded-md bg-surface-card p-6 text-primary">'
                 + _empty_line(key, days) + "</div>")
    strip = _strip(key, ctx)
    content = ('<div class="flex flex-col gap-8">' + f'<h2 class="sr-only">{esc(sec["heading"])}</h2>'
               + (f'<p data-reveal class="max-w-measure text-body-l text-primary">{strip}</p>' if strip else "")
               + f'<div id="{key}" class="{cols}">{cards}</div>'
               + f'<span data-reveal class="self-start">{back_button(back)}</span></div>')
    sub_ = f'{sec["subline"]} {count} in the period.'
    head = hero(ctx, eyebrow=f'{market["name"]} · {ctx.get("period_txt") or ""}', title=sec["heading"], sub=sub_,
                filters=[("Vendors shown", _region_tabs(ctx, section=key)),
                         ("Reporting period", _period_tabs(ctx, section=key)), ("Order", order)], back=back)
    return _wide(ctx, head, content, doc_title=f'{market["name"]} — {sec["heading"]}', description=sub_)


_RIVER_SHOW = 10


def river(rows: List[Dict[str, Any]], logos: Optional[Dict[str, str]] = None) -> str:
    """The news river (Mariam's RiverItem): one panel per day, newest first; ten lines per day, then "Show N
    more". A line is the time, the source (a tracked vendor with its mark, else the plain label), the type
    tag for a vendor's own page or post, the linked headline, and the other records of one story as "More:"
    links (same rules as ``render_news_river``)."""
    from app.services import market_assessment as massess
    from app.services.market_report_html import _clip, _river_day, _river_source, _river_time

    if not rows:
        return empty("Nothing collected in the period.")
    out: List[str] = []
    day: Optional[str] = None
    cur: List[str] = []

    def flush() -> None:
        if not cur:
            return
        body = "".join(cur[:_RIVER_SHOW])
        more = len(cur) - _RIVER_SHOW
        if more > 0:
            body += disclosure(f"Show {more} more", "Show fewer", "".join(cur[_RIVER_SHOW:]),
                               body_cls=f"flex flex-col pt-4 {DIVIDED}")
        slug = re.sub(r"[^a-z0-9]+", "-", str(day).lower()).strip("-")
        out.append(panel(str(day), body, id_=slug, divided=True))
    for row in rows:
        d = _river_day(row.get("published"))
        if d != day:
            flush()
            day, cur = d, []
        headline = massess.headline_of(row) if row.get("title") else row["uri"]
        author = (row.get("social_meta") or {}).get("author")
        if author and headline.lower().startswith(f"@{author}:".lower()):
            headline = headline[len(author) + 2:].strip() or headline
        kind = row.get("article_class") or ""
        source = _river_source(row)
        m = re.match(r"^(.*?)( on (?:LinkedIn|X|Bluesky|Reddit))?$", source)
        name = m.group(1) if m else source
        tracked = {re.sub(r"\s*\([^)]*\)\s*$", "", v.get("vendor") or "") for v in (row.get("vendors") or [])}
        if kind in ("vendor", "social") and name in tracked:
            who = f'<span class="text-primary">{vendor_name(name, logos)}</span>{esc(m.group(2) or "")}'
        else:
            who = esc(source)
        others = ((row.get("cluster") or {}).get("others")) or []
        more_line = ""
        if others:
            seen: set = set()
            links = []
            for o in others:
                label = _river_source({**o, "vendors": row.get("vendors"), "social_meta": {"author": o.get("author")}})
                if label.lower() in seen and o.get("title"):
                    label = _clip(o["title"], 60)
                seen.add(label.lower())
                links.append(a(o["uri"], esc(label), LINK_UNDERLINED))
            more_line = ('<p class="col-span-2 text-caption text-primary/70 md:col-span-1 md:col-start-2">More: '
                         + ", ".join(links) + "</p>")
        tag = (f'<span class="inline-flex items-center gap-1 rounded-nav bg-chip-other px-3 py-1.5 text-body text-primary '
               f'md:whitespace-nowrap">{esc(kind)}</span>') if kind in ("vendor", "social", "research") else ""
        cur.append('<article class="grid grid-cols-[auto_minmax(0,1fr)] gap-x-3 gap-y-2 py-4 first:pt-0 last:pb-0 md:gap-x-4">'
                   f'<time class="self-center text-caption text-primary/70 tabular-nums">{esc(_river_time(row.get("published")))}</time>'
                   f'<div class="flex min-w-0 flex-wrap items-center gap-x-3 gap-y-1 text-caption text-primary/70"><span>{who}</span>{tag}</div>'
                   '<h3 class="col-span-2 min-w-0 text-label font-medium text-heading md:col-span-1 md:col-start-2">'
                   + a(row["uri"], esc(_clip(headline, 180)), "rounded-button underline-offset-4 hover:underline "
                       "focus-visible:focus-ring") + "</h3>" + more_line + "</article>")
    flush()
    return f'<div class="flex flex-col gap-grid">{"".join(out)}</div>'


def topic_page(ctx: Dict[str, Any]) -> str:
    market, cluster, topics = ctx["market"], ctx["cluster"], ctx["topics"] or {}
    trows = ctx["topic_rows"]
    n_recent, n_total = int(cluster.get("n_recent") or 0), int(cluster.get("n_total") or 0)
    sub = (f'{cluster.get("summary") or ""} {len(trows)} shown of {n_total}. {n_recent} of the {n_total} are from the last '
           f'7 days. Grouped over the last {int(topics.get("window_days") or 30)} days.').strip()
    content = river(trows) if trows else panel("Articles", empty("Nothing in this subject is readable in this view."))
    return _single(ctx, title=cluster.get("name") or "", eyebrow=f'{market["name"]} · {ctx["topic_kind"]}', sub=sub,
                   filters=[("Reporting period", _period_tabs(ctx, topic=ctx["topic"]))], content=content,
                   doc_title=f'{cluster.get("name") or ""} — {market["name"]}')


def piece_page(ctx: Dict[str, Any]) -> str:
    """One of our pieces in full, the AI note, and the other pieces."""
    from app.compliance.ai_disclosure import disclosure_text
    from app.services import market_briefing as mbr
    from app.services.market_report_html import _piece_href, _piece_tag, _piece_when, _relink

    p, lp, market = ctx["piece_row"], ctx["link_params"], ctx["market"]
    others = [o for o in ctx.get("pieces") or [] if o["id"] != p["id"]][:6]
    about = _q(lp, view="v2", page="about")
    text_ = mbr.render_body(p)
    # The body opens with the piece's own title; the hero already carries it.
    first = re.match(r"\s*<h[12][^>]*>(.*?)</h[12]>", text_, re.S)
    if first and re.sub(r"<[^>]+>|\s+", "", first.group(1)) == re.sub(r"\s+", "", esc(p.get("title") or "")):
        text_ = text_[first.end():]
    body = (f'<article data-src="analysis" data-reveal class="n-story cf-prose flex flex-col gap-4 rounded-md bg-surface-card p-6 '
            f'text-primary md:p-10">{text_}'
            f'<p class="ai-disclosure text-caption text-primary/70" role="note">{esc(disclosure_text(long=True))} '
            + a(about + "#ai", "AI disclosure", LINK_UNDERLINED) + "</p></article>")
    if others:
        body += panel("More of our pieces", "".join(
            '<div class="flex flex-col gap-1 py-4 first:pt-0 last:pb-0">'
            + a(_piece_href(lp, o), esc(o.get("title") or ""), "text-label font-medium underline-offset-4 hover:underline "
                "focus-visible:focus-ring") + f'<p class="text-caption text-primary/70">{esc(mbr.provenance_line(o))} · '
            f'{esc(_piece_when(o))}</p></div>' for o in others), divided=True)
    return _single(ctx, title=p.get("title") or "", eyebrow=_piece_tag(p),
                   sub=f'{mbr.provenance_line(p)} · {_piece_when(p)}', filters=[], content=body,
                   doc_title=f'{p.get("title") or ""} — {market["name"]}')


def about_page(ctx: Dict[str, Any]) -> str:
    """About, how it is made, the AI disclosure, privacy, disclaimer and imprint: the v2 page's text."""
    from app.services.market_report_html import _v2_about_page

    raw = _v2_about_page(ctx["market"], ctx["link_params"], ctx["days"])
    raw = re.sub(r'<header class="v2-mast">.*?</header>', "", raw, count=1, flags=re.S)
    raw = raw.replace('<article class="v2-about" id="v2-about">', "").replace("</article>", "")
    content = f'<article id="v2-about" data-reveal class="cf-prose flex flex-col gap-4 rounded-md bg-surface-card p-6 text-primary md:p-10">{raw}</article>'
    return _single(ctx, title=ctx["market"]["name"], eyebrow="About this site",
                   sub="A market news page made by the Cyberfuturists with Aunoo: who makes it, how, and what happens to "
                       "your data.", filters=[], content=content, doc_title=f'About — {ctx["market"]["name"]}')


# ---------------------------------------------------------------------------
# The other views (Analyst View, News river, briefing, Consensus, Three horizons, a vendor's page, Pricing,
# Advisory): their builders keep drawing the content and leave out their own chrome; this wraps it in the
# site's navbar, hero and footer, and the old styles run on the system's tokens (``.cf-legacy`` in the design
# CSS remaps the v2 variables and gives tables, drawers and cards the system's look).
# ---------------------------------------------------------------------------

@lru_cache(maxsize=1)
def legacy_css() -> str:
    """The v2 stylesheets the old content needs, without their page-wide rules: BASE_CSS's element rules are
    scoped to ``.cf-legacy``; the v2 page ground, container, theme and dark rules are dropped."""
    from app.services.html_report_common import BASE_CSS
    from app.services.market_report_html import EXTRA_CSS, NEWS_CSS, V2_CSS

    out = []
    for rule in re.findall(r"[^{}]*\{[^{}]*\}", BASE_CSS):
        sel, body = rule.split("{", 1)
        sel = re.sub(r"/\*.*?\*/", "", sel, flags=re.S).strip()
        if sel in ("*", "html, body"):
            continue
        sel = ", ".join(f".cf-legacy {x.strip()}" for x in sel.split(","))
        out.append(sel + "{" + body)
    v2 = V2_CSS
    v2 = re.sub(r"html\[data-theme=\"dark\"\][^{]*\{[^{}]*\}", "", v2)
    v2 = re.sub(r"(?m)^html, body \{[^}]*\}", "", v2)
    v2 = re.sub(r"(?m)^body \{[^}]*\}", "", v2)
    v2 = re.sub(r"(?m)^\.container[^{]*\{[^}]*\}", "", v2)
    v2 = re.sub(r"(?m)^html \{", ".cf-legacy {", v2, count=1)
    return "".join(out) + EXTRA_CSS + NEWS_CSS + v2


def legacy_page(ctx: Dict[str, Any], content: str, *, title: str, eyebrow: str = "", sub: str = "", note: str = "",
                filters: Optional[List[Tuple[str, str]]] = None, corner: str = "", active: Optional[str] = None,
                doc_title: Optional[str] = None, description: Optional[str] = None, contact_form: bool = True,
                nav_html: str = "", extra_css: str = "", titled: Iterable[str] = (), fill: bool = False,
                lead: bool = False, lead_html: str = "") -> str:
    """One of the other views in the site's chrome. ``content`` is the builder's markup without its bar,
    masthead and footer; it is set inside ``.mm-news.mm-v2.cf-legacy`` so the old rules still apply.
    ``fill``: text inside the cards runs the full card width, not the 34rem measure (the Analyst View;
    Mariam, 24 Nov 2026)."""
    body = ('<header class="absolute inset-x-0 top-0 z-20">' + navbar(ctx, active=active) + "</header>"
            '<main id="main">' + hero(ctx, eyebrow=eyebrow, title=title, sub=sub, note=note, filters=filters or [],
                                      corner=corner, titled=titled, lead=lead)
            + nav_html + ('<div aria-hidden="true" class="h-12"></div>' if nav_html else "")
            + '<section class="relative"><div data-reveal-group class="mx-auto box-content flex max-w-content flex-col '
            f'px-6 {"pt-0" if nav_html else "pt-12"} pb-section-y">{lead_html}<div class="mm-news mm-v2 cf-legacy{" cf-fill" if fill else ""}'
            f'{" pt-(--spacing-grid)" if lead_html else ""}">{content}</div>'
            f'{ctx.get("shared_note") or ""}</div></section></main>'
            + (footer(ctx) if contact_form else footer_line_only(ctx)))
    head_css = f"<style>{legacy_css()}{scope_css(extra_css) if extra_css else ''}</style>"
    body = rebase_links(body, ctx.get("base") or "")
    return document(doc_title or title, description or sub or title, body).replace(
        "<style>", head_css + "<style>", 1)


#: The map's signal legend lines, in the highlight order; each is a Highlight toggle. Ring styles as on the map.
_SIGNALS = (("innovating", "innovating — top third by product work", "1.2", ' stroke-dasharray="2 2"'),
            ("hiring", "hiring — top third by open roles per head", "1.6", ' stroke-dasharray="1 2.2"'),
            ("funded", "raised in the last year", "1", ""))


def report_map(horizon: Dict[str, Any], names_allowed: Optional[set], cfg: Dict[str, Any], full_view: bool) -> str:
    """ReportMap: the Analyst View's Market Maturity Map in fewer tab groups (Mariam, 24 Nov 2026, "too many
    tabs"). One control row for both maps: layout (Arc / Grid) is the only Tabs, and the incumbents Switch
    sits at its right end. Under each map: the segment key, "Show all N" / "Show top 40" as one text button
    that says what a click will show, and the signal legend, each line a Highlight toggle (one at a time; the
    other dots fade). The two maps (start-ups, with incumbents) keep the same layout, Show and Highlight
    state (page script). Without script: Arc, top 40, nothing highlighted."""
    try:   # her ReportMap, MaturityMap and MaturityGrid, drawn from the same data (market_cf_map)
        from app.services import market_cf_map
        return market_cf_map.report_map(horizon, names_allowed, cfg, full_view)
    except ImportError:
        pass
    from app.services.market_report_html import (_HORIZON_TOP, _MARKER_COLOURS, _horizon_grid_svg, _horizon_svg,
                                                 _segment_key, _segment_map)

    colours = dict(_MARKER_COLOURS)
    chevron = ('<svg aria-hidden="true" viewBox="0 0 12 12" class="size-3 transition-transform duration-250 ease-out '
               'group-aria-pressed/m:rotate-180"><path d="M2.5 4.5 6 8l3.5-3.5" fill="none" stroke="currentColor" '
               'stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"></path></svg>')

    def one(h: Dict[str, Any]) -> str:
        rated = h.get("rated") or []
        draw = dict(tiers=h.get("tiers") or {}, bands=h.get("bands") or {}, with_inputs=full_view,
                    segments=_segment_map(h))
        crowd = len(rated) > _HORIZON_TOP
        show = (f'<button type="button" data-cf data-rmap-show aria-pressed="false" data-more="Show all {len(rated)}" '
                f'data-less="Show top {_HORIZON_TOP}" class="group/m tap-target inline-flex items-center gap-1.5 '
                f'rounded-button text-button focus-visible:focus-ring"><span data-rmap-show-text>Show all {len(rated)}'
                f'</span>{chevron}</button>') if crowd else ""
        toggles = "".join(
            f'<button type="button" data-cf aria-pressed="false" data-hl="{k}" style="--mm-hl:{colours.get(k, "#0f172a")}" '
            'class="inline-flex min-h-9 items-center gap-2 rounded-button bg-surface-page px-3 py-1.5 text-left text-caption '
            'text-primary transition-colors duration-150 ease-out hover:bg-button-fill focus-visible:focus-ring '
            'aria-pressed:bg-surface-dark aria-pressed:text-on-dark pointer-coarse:min-h-11">'
            '<svg aria-hidden="true" viewBox="0 0 16 16" class="size-4 shrink-0"><circle cx="8" cy="8" r="6" fill="none" '
            f'stroke="currentColor" stroke-width="{w}"{dash}></circle></svg><span>{esc(text_)}</span>'
            f'<span class="font-medium tabular-nums">{sum(1 for r in rated if r.get(k))}</span></button>'
            for k, text_, w, dash in _SIGNALS)
        return ('<div data-report-map class="flex flex-col gap-5">'
                f'<div class="mm-hz cf-rmap{" mm-top" if crowd else ""}">'
                '<div class="mm-hz-view mx-auto w-full max-w-225" data-rmap-layout="0">'
                + _horizon_svg(rated, names_allowed, cfg.get("tiers") or {}, **draw)
                + '</div><div class="mm-hz-view" data-rmap-layout="1" hidden>'
                + _horizon_grid_svg(rated, names_allowed, cfg.get("tiers") or {}, **draw)
                + '</div><div class="mm-hz-tip" hidden></div></div>'
                '<div class="flex flex-col gap-4 border-t border-dashed border-button-fill pt-5">'
                f'<div class="flex flex-wrap items-center justify-between gap-x-6 gap-y-2">{_segment_key(h)}{show}</div>'
                '<div role="group" aria-label="Highlight" class="flex flex-wrap items-center gap-2">'
                f'<span class="pr-1 text-caption text-primary/70">Highlight</span>{toggles}</div></div></div>')

    layout = tab_switch("rmap", ["Arc", "Grid"], "Map layout")
    alt = horizon.get("with_incumbents")
    if not alt:
        return f'<div class="flex flex-col gap-6 pt-3"><div class="flex flex-wrap items-center gap-x-6 gap-y-3">{layout}</div>{one(horizon)}</div>'
    with_inc = {**horizon, **alt}
    n = sum(1 for r in alt.get("rated") or [] if r.get("segment") == "incumbent")
    return ('<div class="flex flex-col gap-6 pt-3"><div class="flex flex-wrap items-center justify-between gap-x-6 gap-y-3">'
            f'{layout}{switch("report-map", incumbents_label(n))}</div>'
            f'<div data-switch-panel="report-map:0">{one(horizon)}</div>'
            f'<div data-switch-panel="report-map:1" hidden>{one(with_inc)}</div></div>')


#: Development tags and their chip colours on the Analyst View (her ``TAG_TONE``: the same families as the
#: front page's sections).
TAG_TONE = {"Product launch": "blue", "Product expansion": "cyan", "Partnership": "bronze",
            "Customer evidence": "plum", "Acquisition": "orange", "Funding": "yellow",
            "Executive appointment": "ruby", "Headcount change": "other", "Hiring": "green"}
_REPORT_SHOW = 10
_FOLD = ("tap-target flex cursor-pointer list-none items-center gap-1.5 self-start rounded-button pt-5 text-button "
         "focus-visible:focus-ring [&::-webkit-details-marker]:hidden")


def _development_table(devs: List[Dict[str, Any]], logos: Optional[Dict[str, str]], *, brief: bool = False) -> str:
    """DevelopmentTable: vendor, the development (a link to its entry below) with kind and date, the record to
    open first with the source count and provenance, and why it matters. Below lg each row is a stack."""
    from app.services.market_report_html import _clip, _dev_anchor, _dev_date, _dev_sources, _evidence_label

    link = "tap-target rounded-button underline-offset-4 hover:underline focus-visible:focus-ring"
    rows = []
    for d in devs:
        ev = [e for e in (d.get("evidence") or []) if e.get("uri")]
        ev.sort(key=lambda e: {"independent": 0, "primary": 1}.get(e.get("voice"), 2))
        top = (a(ev[0]["uri"], esc(_evidence_label(ev[0], set())), link + " font-medium underline") + " ") if ev else ""
        rows.append(
            '<tr class="border-b border-dashed border-button-fill last:border-b-0 max-lg:flex max-lg:flex-col max-lg:gap-2 max-lg:py-4">'
            f'<td class="py-3 pr-4 align-top max-lg:p-0 lg:w-44">{dev_vendors_strong(d, logos)}</td>'
            '<td class="py-3 pr-4 align-top max-lg:p-0">'
            + a("#" + _dev_anchor(d), esc(_clip(d["headline"], 110)), link + " font-medium")
            + f'<span class="block text-primary/70">{esc(d["event_type_label"])} · {esc(_dev_date(d))}</span></td>'
            '<td class="py-3 pr-4 align-top max-lg:p-0 lg:w-60"><span class="sr-only lg:hidden">Evidence: </span>'
            f'{top}<span class="text-primary/70">· {esc(_dev_sources(d))}</span>'
            f'<span class="block text-primary/70">{esc(d["provenance_label"])}</span></td>'
            '<td class="py-3 align-top max-lg:p-0 lg:w-72">'
            + ("" if brief or not d.get("why_it_matters") else
               f'<span class="sr-only lg:hidden">Why it matters: </span>{esc(d["why_it_matters"])}') + "</td></tr>")
    head = "".join(f'<th scope="col" class="py-2 pr-4 font-normal text-primary/70 last:pr-0">{c}</th>'
                   for c in ("Vendor", "Development", "Evidence", "Why it matters"))
    return ('<table class="w-full border-collapse text-left text-caption max-lg:block"><thead class="max-lg:sr-only">'
            f'<tr class="border-b border-button-fill">{head}</tr></thead><tbody class="max-lg:block">'
            + "".join(rows) + "</tbody></table>")


def dev_vendors_strong(dev: Dict[str, Any], logos: Optional[Dict[str, str]]) -> str:
    names = [v.get("vendor") or "" for v in dev.get("vendors") or []]
    return ", ".join(vendor_name(n, logos, strong=True) for n in names if n)


def report_lead(conn, market: Dict[str, Any], *, horizon_slot: str, horizon_intro: str, assessment: Dict[str, Any],
                devs_by_id: Dict[str, Dict[str, Any]], developments: List[Dict[str, Any]],
                observation: Dict[str, Any], period_txt: str, rss_href: Optional[str], clustered: List[Dict[str, Any]],
                shown: int, logos: Optional[Dict[str, str]], teaser: bool, link_params: Dict[str, Any],
                withheld: Optional[List[str]] = None) -> str:
    """The Analyst View above its drawers, in Mariam's cards: the Market Maturity Map, the executive assessment
    (findings open), the weekly briefing, vendors with a development (the table), what this says about the
    market, then the developments beside vendor activity. Text runs the full card width. The anchors are the
    report's own (``mm-…``), so the jump row and old links keep working."""
    from app.services import market_briefing as mbr
    from app.services.market_briefing import source_label

    out: List[str] = []
    if horizon_slot:
        # The map section is drawn by the report builder (method line, the map with its controls, the folds);
        # its old markup needs the old stylesheet, so it sits in its own scope inside the card.
        # The comment marks bound the one part of the page that names every rated vendor by decision; the
        # entitlement test cuts between them before it checks the rest of the page for withheld names.
        out.append("<!--mm-horizon-->"
                   + panel("Market Maturity Map", f'<div class="mm-news mm-v2 cf-legacy cf-fill">{horizon_slot}</div>',
                           id_="mm-horizon", intro=horizon_intro, size="lg", fill=True) + "<!--/mm-horizon-->")
    findings = assessment.get("findings") or []
    n = len(findings)
    out.append(panel("Executive assessment", highlights(findings, devs_by_id, opened=True, fill=True) if findings
                     else empty("No finding met the evidence bar in the period."),
                     id_="mm-assessment", intro=f'{n} finding{"" if n == 1 else "s"}', size="lg", fill=True))
    b = mbr.latest_approved(conn, market["id"])
    if b:
        # Only the sentences this reader may see: a sentence naming a withheld vendor is left out.
        summary = mbr.safe_sentences(mbr.feed_summary(b.get("report_content") or ""), withheld or [])
        approved = b.get("updated_at")
        when = approved.strftime("%-d %B %Y") if hasattr(approved, "strftime") else str(approved or "")[:10]
        cta = (button("Request a trial", "#mm-trial", variant="dark", size="md") if teaser else
               button("Read the briefing", _q(link_params, view="briefing", id=b["id"]), variant="dark", size="md"))
        out.append(panel("Weekly briefing", '<div class="flex flex-col items-start gap-3">'
                         f'<h3 class="text-h4">{esc(b.get("title", ""))}</h3>'
                         + (f'<p class="text-body">{esc(summary)}</p>' if summary else "")
                         + ('<p class="text-body">The briefing itself is part of the trial.</p>' if teaser else "")
                         + cta + "</div>", id_="mm-briefing", size="lg", fill=True,
                         intro=f'{b.get("period_label", "")} · approved {when}'))
    main_devs, other_devs = assessment.get("main_developments") or [], assessment.get("other_developments") or []
    moved = (_development_table(main_devs, logos) if main_devs else
             empty("No vendor had a development in the period, on the sources we collect."))
    if other_devs:
        moved += (f'<details class="group/d border-t border-dashed border-button-fill"><summary class="{_FOLD}">'
                  f'Other developments ({len(other_devs)}){CHEVRON}</summary><div class="pt-4">'
                  + _development_table(other_devs, logos, brief=True) + "</div></details>")
    vendors_n = (observation.get("counts") or {}).get("material_change", 0)
    out.append(panel("Vendors with a development", moved, id_="mm-moved", size="lg", fill=True,
                     intro=f"{len(developments)} developments · {vendors_n} vendors"))
    synth = assessment.get("synthesis") or []
    out.append(panel("What this says about the market", (
        '<ul class="grid grid-cols-1 gap-3 md:grid-cols-3">' + "".join(
            '<li class="flex flex-col gap-3 rounded-md bg-surface-card-alt p-5">'
            f'<h3 class="text-h4">{esc(x["heading"])}</h3><p class="text-body">{esc(x["text"])}</p>'
            + (f'<p class="mt-auto text-caption text-primary/70">{esc(x["coverage"])}</p>' if x.get("coverage") else "")
            + "</li>" for x in synth) + "</ul>") if synth else
        empty("Too few developments in the period to say what the distribution means."),
        id_="mm-synthesis", size="lg", fill=True))

    # Developments beside Vendor activity (a main column and a 384px sidebar).
    stories = [story(d, TAG_TONE.get(d.get("event_type_label") or "", "other"), logos=logos,
                     tag=d.get("event_type_label"), fill=True)
               for d in developments if d.get("event_type") != "significant_hiring"]
    hire = [d for d in developments if d.get("event_type") == "significant_hiring"]
    if hire:
        stories.append(hiring_story(hire, logos=logos))
    body = "".join(stories[:_REPORT_SHOW]) or empty("No material development in the period.")
    if len(stories) > _REPORT_SHOW:
        body += disclosure(f"Show {len(stories) - _REPORT_SHOW} more", "Show fewer", "".join(stories[_REPORT_SHOW:]),
                           body_cls=f"flex flex-col pt-6 {DIVIDED}")
    if clustered:
        collected = int(assessment.get("collected_records") or 0)
        head = (f"Everything we collected: the {shown} most recent of {collected} records" if collected > shown
                else f"Everything we collected: all {shown} records")
        items = "".join(
            '<li class="flex flex-col gap-0.5 border-b border-dashed border-button-fill py-3 last:border-b-0">'
            + a(r["uri"], esc(r.get("title") or r["uri"]), "tap-target rounded-button underline-offset-4 hover:underline "
                "focus-visible:focus-ring")
            + f'<span class="text-primary/70">{esc(source_label(r.get("news_source")))} · {esc((r.get("published") or "")[:10])}'
            + (f' · +{r["cluster"]["size"] - 1} more like this' if (r.get("cluster") or {}).get("size", 1) > 1 else "")
            + "</span></li>" for r in clustered)
        body += (f'<details class="group/d"><summary class="{_FOLD}">{esc(head)}{CHEVRON}</summary>'
                 '<div class="flex flex-col gap-4 pt-4"><p class="text-caption text-primary/70">Everything matched to this '
                 "market in the period, including general discussion and anything that did not become a development.</p>"
                 f'<ul class="flex flex-col text-caption">{items}</ul></div></details>')
    collected = int(assessment.get("collected_records") or 0)
    n_dev = len(developments)
    devs_panel = panel("Developments", body, id_="mm-developments", size="lg", fill=True, divided=True,
                       more=("RSS", rss_href) if rss_href else None, intro=period_txt,
                       strip=f'{collected:,} records collected &rarr; {n_dev} development{"" if n_dev == 1 else "s"}')
    dots = ("bg-chip-soc", "bg-chip-green", "bg-chip-orange")
    states = [x for x in observation.get("states") or [] if x.get("n")]
    names = {"linkedin_company_post": "LinkedIn page", "vendor_web": "website", "linkedin_jobs": "job listings",
             "crunchbase_company": "Crunchbase page"}
    required = [names.get(x, x.replace("_", " ")) for x in observation.get("required_sources") or []]
    activity = panel("Vendor activity", '<ul class="flex flex-col">' + "".join(
        '<li class="flex items-center gap-3 border-b border-dashed border-button-fill py-3 last:border-b-0">'
        f'<span aria-hidden="true" class="size-2 shrink-0 rounded-full {dots[min(i, 2)]}"></span>'
        f'<span class="w-10 text-label font-medium tabular-nums">{x["n"]}</span>'
        f'<span class="text-caption">{esc(x["label"])}</span></li>' for i, x in enumerate(states)) + "</ul>"
        '<p class="pt-4 text-caption text-primary/70">A vendor counts as having no development only when its '
        + (esc(" and ".join(required)) if required else "expected sources")
        + " were read during the period. Otherwise it is listed as partly collected.</p>",
        id_="mm-observation", intro=f'{observation.get("total", 0)} vendors', fill=True, cls="lg:sticky lg:top-20")
    out.append('<div class="grid grid-cols-1 items-start gap-grid lg:grid-cols-[minmax(0,1fr)_--spacing(96)]">'
               f"{devs_panel}{activity}</div>")
    return f'<div class="flex flex-col gap-grid">{"".join(out)}</div>'


def footer_line_only(ctx: Dict[str, Any]) -> str:
    """The footer without the contact form, for pages that carry their own form (Pricing, Advisory)."""
    full = footer(ctx)
    return re.sub(r'<div id="mm-contact".*?</script>', "", full, count=1, flags=re.S)


def jump_nav(links: List[Tuple[str, str]]) -> str:
    """A sticky row of in-page links (the report's jump row) in the SectionNav style, without icons."""
    cells = "".join(
        f'<li class="relative shrink-0 lg:flex-1"><a href="{_attr(h)}" data-section-link data-glide-item="sections" '
        f'class="{_SECTION_LINK}">{esc(t)}</a></li>' for t, h in links)
    return _section_row(cells)


def lite_ctx(market: Dict[str, Any], *, days: int, link_params: Optional[Dict[str, Any]],
             feed_params: Optional[Dict[str, Any]], period_txt: str = "", teaser: bool = False) -> Dict[str, Any]:
    """What the chrome needs, for builders that do not compute the front page's state."""
    return {"market": market, "days": days, "link_params": dict(link_params or {}), "feed_params": feed_params,
            "period_txt": period_txt, "teaser": teaser}


def news_page(ctx: Dict[str, Any], clustered: List[Dict[str, Any]], *, n_rows: int) -> str:
    """The News river (``view=news``, Mariam's news-river page): the period tabs and the feeds in the hero's
    strip, then every record in the period, newest first, one panel per day at the full content width."""
    from app.services.market_report_html import _feed_query, _relink

    market, lp, days = ctx["market"], ctx["link_params"], ctx["days"]
    periods = tab_links([(period_label(d), _q(lp, days=d, view="news"), d == days) for d in (7, 30, 90)],
                        "Reporting period")
    feeds = ""
    if ctx.get("feed_params") is not None:
        q = _feed_query(days, ctx["feed_params"])
        feeds = ('<nav aria-labelledby="feeds-label" class="flex flex-col gap-3"><p id="feeds-label" '
                 'class="text-caption text-on-dark/70">Feeds</p><div class="flex flex-wrap gap-2">'
                 + soft_button("RSS", f"feed.xml?{q}", dark=True, size="sm", title="Subscribe in a feed reader")
                 + soft_button("AI feed", f"feed.json?{q}", dark=True, size="sm",
                               title="JSON feed for AI assistants (JSON Feed 1.1)") + "</div></nav>")
    sub_ = f"{n_rows} articles and posts matched in the period, {len(clustered)} stories, newest first."
    head = hero(ctx, eyebrow=f'Market monitor · {ctx.get("period_txt") or ""}', title=f'{market["name"]}: news river',
                sub=sub_, filters=[("Reporting period", periods)], extra=feeds)
    return _wide(ctx, head, river(clustered, ctx.get("logos")), doc_title=f'{market["name"]} — news river',
                 description=sub_, active="news")


def briefing_page(ctx: Dict[str, Any], briefing_row: Optional[Dict[str, Any]], *, restricted: bool,
                  others: List[Dict[str, Any]], card_html: str = "") -> str:
    """``view=briefing``: one approved briefing in full, or the card only in the shared view."""
    from app.services import market_briefing as mbr
    from app.services.market_report_html import _relink

    market, lp, days = ctx["market"], ctx["link_params"], ctx["days"]
    if not briefing_row:
        return _single(ctx, title="Weekly briefing", eyebrow=market["name"], sub="No approved briefing yet.",
                       filters=[], content="", doc_title=f'{market["name"]} — briefing')
    if restricted:
        content = card_html + panel("The full briefing", '<p class="text-body">The briefing itself is part of the trial. '
                                    + a(_q(lp, days=days, view="report") + "#mm-trial",
                                        "Request a trial on the assessment page", LINK_UNDERLINED) + ".</p>")
    else:
        content = (f'<article data-reveal class="cf-prose flex flex-col gap-4 rounded-md bg-surface-card p-6 text-primary '
                   f'md:p-10">{mbr.render_body(briefing_row)}</article>')
        if others:
            content += panel("Earlier briefings", "".join(
                '<div class="py-3 first:pt-0 last:pb-0">'
                + a(_q(lp, view="briefing", id=b["id"]), esc(b.get("title") or b.get("period_label", "")),
                    "text-label font-medium underline-offset-4 hover:underline focus-visible:focus-ring") + "</div>"
                for b in others), divided=True)
    return _single(ctx, title=briefing_row.get("title", ""), eyebrow=f'Weekly briefing · {briefing_row.get("period_label", "")}',
                   sub="", filters=[], content=content, doc_title=f'{market["name"]} — briefing')


def scope_css(css: str, scope: str = ".cf-legacy") -> str:
    """Every rule of a stylesheet confined to ``scope``: selectors get the prefix, ``html``/``body``/``:root``
    become the scope itself, ``@media``/``@supports`` are scoped inside, ``@keyframes``/``@font-face`` stay."""
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    out, i, n = [], 0, len(css)
    while i < n:
        j = css.find("{", i)
        if j < 0:
            break
        head = css[i:j].strip()
        depth, k = 1, j + 1
        while k < n and depth:
            depth += {"{": 1, "}": -1}.get(css[k], 0)
            k += 1
        inner = css[j + 1:k - 1]
        if head.startswith("@media") or head.startswith("@supports"):
            out.append(f"{head}{{{scope_css(inner, scope)}}}")
        elif head.startswith("@"):
            out.append(f"{head}{{{inner}}}")
        elif head:
            sels = []
            for sel in head.split(","):
                sel = sel.strip()
                if not sel or sel == "*":
                    continue
                # A dark-theme rule (html[data-theme="dark"] …) has no theme to follow here: dropped, not
                # scoped, or it would restyle the light page.
                if re.match(r"^(html|body|:root)\[data-theme", sel):
                    continue
                sel = re.sub(r"^(html|body|:root)\b", scope, sel)
                # The wrapper itself carries .mm-news.mm-v2, so a rule written for it starts at the scope.
                sel = re.sub(r"^(\.mm-news)?\.mm-v2(\.mm-news)?(?=[\s>:.\[]|$)", scope, sel)
                sel = re.sub(r"^\.mm-news(?=[\s>:.\[]|$)", scope, sel)
                sels.append(sel if sel.startswith(scope) else f"{scope} {sel}")
            if sels:
                out.append(f'{", ".join(sels)}{{{inner}}}')
        i = k
    return "".join(out)


def foresight_page(market: Dict[str, Any], kind: str, label: str, html_doc: str, *, run: Dict[str, Any],
                   history: List[Dict[str, Any]], front_href: str) -> str:
    """Consensus or Three horizons in the site's chrome: the report document's body, its styles confined to the
    content, the runs as Tabs."""
    from urllib.parse import parse_qsl

    q = dict(parse_qsl(front_href.lstrip("?/")))
    days = int(q.pop("days", 30) or 30)
    q.pop("view", None)
    ctx = lite_ctx(market, days=days, link_params=q, feed_params={} if market.get("is_public") else None)
    styles = "".join(re.findall(r"<style[^>]*>(.*?)</style>", html_doc, flags=re.S))
    m = re.search(r"<body[^>]*>(.*)</body>", html_doc, flags=re.S)
    content = m.group(1) if m else html_doc
    content = re.sub(r"<style[^>]*>.*?</style>", "", content, flags=re.S)
    content = re.sub(r'<div class="ai-disclosure".*?</div>', "", content, count=0, flags=re.S)
    runs = []
    if len(history) > 1:
        dates = [str(r["created_at"])[:10] for r in history]
        for r in history:
            d = r["created_at"]
            same = dates.count(str(d)[:10]) > 1
            lbl = d.strftime("%-d %b %Y %H:%M" if same else "%-d %b %Y") if hasattr(d, "strftime") else str(d)[:16 if same else 10]
            runs.append((lbl, f"{front_href}&page={kind}&run={r['id']}", r["id"] == run["id"]))
    when = run.get("created_at")
    when_txt = when.strftime("%-d %B %Y") if hasattr(when, "strftime") else str(when or "")[:10]
    page = legacy_page(ctx, content, title=label, eyebrow=f'{market["name"]} · {label}',
                       sub=("Where the coverage of this market agrees, where it splits, and what it leaves out."
                            if kind == "consensus" else
                            "What the coverage of this market says about the next three to five years."),
                       corner=f"Run of {when_txt}" if when_txt else "",
                       filters=[("Runs", tab_links(runs, "Runs") if runs else "")], titled=("Runs",), active=kind,
                       doc_title=f'{market["name"]} — {label}')
    return page.replace("<style>", f"<style>{scope_css(styles)}</style><style>", 1)


_SECTION = ('<section{id} class="relative"><div data-reveal-group class="mx-auto box-content flex max-w-content '
            'flex-col gap-12 px-6 pb-section-y">{inner}</div></section>')
_BULLETS = "flex flex-col [&>li+li]:border-t [&>li+li]:border-dashed [&>li+li]:border-button-fill"
_FIELD = ("h-12 w-full rounded-button bg-surface-card-alt px-4 text-label text-primary placeholder:text-primary/70 "
          "focus-visible:focus-ring")


def _bullets(items: List[str]) -> str:
    return (f'<ul class="{_BULLETS}">' + "".join(
        '<li class="flex gap-3 py-3 text-body first:pt-0 last:pb-0"><span aria-hidden="true" class="mt-2.5 size-1.5 '
        f'shrink-0 rounded-full bg-primary/70"></span><span>{esc(t)}</span></li>' for t in items) + "</ul>")


def _section_heading(title: str, body: str = "") -> str:
    return ('<div class="flex flex-col gap-5 text-primary">'
            f'<h2 data-reveal="blur" class="max-w-180 text-heading-m-strong md:text-h2">{esc(title)}</h2>'
            + (f'<p data-reveal class="max-w-155 text-body">{esc(body)}</p>' if body else "") + "</div>")


def plan_card(plan: Dict[str, Any]) -> str:
    """PlanCard: the plan name, each price as a stat over its period line, what the plan includes, and (ours)
    the button that opens the checkout or the booking page, with its small print."""
    prices = "".join('<div class="flex flex-col gap-1">'
                     f'<dt class="order-2 text-caption text-primary/70">{esc(per)}</dt>'
                     f'<dd class="order-1 text-stat text-primary">{esc(amount)}</dd></div>'
                     for amount, per in plan["prices"])
    cta = plan.get("cta")
    return ('<article data-reveal class="flex h-full flex-col gap-6 rounded-md bg-surface-card p-6 text-primary md:p-8">'
            f'<h3 class="text-h3 text-heading">{esc(plan["name"])}</h3>'
            f'<dl class="flex flex-wrap gap-x-10 gap-y-5">{prices}</dl>' + _bullets(plan["items"])
            + '<div class="mt-auto flex flex-col items-start gap-3 border-t border-dashed border-button-fill pt-5">'
            + (button(cta[0], cta[1], size="md") if cta else "")
            + (f'<p class="text-caption text-primary/70">{esc(plan["fine"])}</p>' if plan.get("fine") else "")
            + "</div></article>")


def pricing_page(market: Dict[str, Any], d: Dict[str, Any], *, front_href: str) -> str:
    """The pricing page (Mariam's pricing page): the hero with a button that jumps to the form, the intro, the
    reference blocks as cards two across, the plans and the single calls as PlanCards, the invoice / licence
    form beside its copy (plan as radio cards), and on the dark footer the card for our other market sites.
    ``d`` is the page's content from ``market_subscription.pricing_content``; nothing is decided here."""
    ctx = ctx_from_front(market, front_href)
    req = d["request"]
    jump = ('<span class="self-start">' + button(req["title"], "#request") + "</span>")
    head = hero(ctx, eyebrow=d["kicker"], title=d["title"], sub=d["sub"], filters=[], extra=jump)
    blocks = "".join(
        panel(b["title"], "".join(f'<p class="max-w-measure text-body">{esc(t)}</p>' for t in b.get("paras") or [])
              + (_bullets(b["list"]) if b.get("list") else ""))
        for b in d["blocks"])
    first = _SECTION.format(id="", inner="".join(
        f'<p data-reveal class="max-w-200 text-body-l text-primary">{esc(t)}</p>' for t in d["intro"])
        + f'<div class="grid grid-cols-1 gap-grid md:grid-cols-2">{blocks}</div>')
    groups = "".join(
        _SECTION.format(id=f' id="{g["id"]}"', inner=_section_heading(g["title"], g.get("body") or "")
                        + '<div class="grid grid-cols-1 gap-grid md:grid-cols-2">'
                        + "".join(plan_card(pl) for pl in g["plans"]) + "</div>")
        for g in d["groups"])
    options = "".join(
        '<label class="group/o relative flex cursor-pointer flex-col gap-1 rounded-md bg-surface-card-alt p-4 pr-12 '
        'transition-colors duration-150 ease-out hover:bg-[color-mix(in_srgb,var(--color-surface-card-alt)_94%,var(--color-primary))] '
        'has-focus-visible:focus-ring">'
        f'<input type="radio" name="plan" value="{esc(o["value"])}"{" checked" if o.get("checked") else ""} class="peer sr-only">'
        f'<span class="text-label font-medium">{esc(o["label"])}</span>'
        f'<span class="text-caption text-primary/70">{esc(o["price"])}</span>'
        '<span aria-hidden="true" class="absolute top-4 right-4 grid size-5 place-items-center rounded-full border-2 '
        'border-primary/40 transition-colors duration-150 ease-out peer-checked:border-surface-dark '
        'peer-checked:[&>span]:scale-100"><span class="size-2.5 scale-0 rounded-full bg-surface-dark transition-transform '
        'duration-250 ease-[cubic-bezier(0.23,1,0.32,1)] motion-reduce:transition-none"></span></span></label>'
        for o in req["options"])

    def field(f: Dict[str, Any]) -> str:
        attrs = (f' name="{esc(f["name"])}" maxlength="{2000 if f.get("area") else 200}"'
                 + (" required" if f.get("required") else "")
                 + (f' autocomplete="{esc(f["auto"])}"' if f.get("auto") else "")
                 + (f' placeholder="{esc(f["placeholder"])}"' if f.get("placeholder") else ""))
        control = (f'<textarea class="{_FIELD} h-auto min-h-30 resize-y py-3"{attrs}>{esc(f.get("value") or "")}</textarea>'
                   if f.get("area") else
                   f'<input class="{_FIELD}" type="{esc(f.get("kind") or "text")}"{attrs} value="{esc(f.get("value") or "")}">')
        return (f'<label class="flex flex-col gap-2 text-caption{" md:col-span-2" if f.get("area") else ""}">'
                f'<span>{esc(f["label"])}{"<span aria-hidden=\"true\"> *</span>" if f.get("required") else ""}</span>'
                f"{control}</label>")
    form = (f'<form method="post" action="{_attr(req["action"])}" class="flex flex-col gap-6 rounded-md bg-surface-card p-6 '
            'text-primary md:p-10"><fieldset class="flex min-w-0 flex-col gap-3">'
            f'<legend class="mb-3 text-caption">{esc(req["options_label"])}</legend>'
            f'<div class="grid gap-3 md:grid-cols-2">{options}</div></fieldset>'
            + (f'<p class="text-caption font-medium" role="alert">{esc(req["error"])}</p>' if req.get("error") else "")
            + '<p class="text-caption">Fields marked <span aria-hidden="true">*</span><span class="sr-only">with an '
            'asterisk</span> are required.</p>'
            f'<div class="grid gap-5 md:grid-cols-2">{"".join(field(f) for f in req["fields"])}</div>'
            '<div aria-hidden="true" class="sr-only"><label>Website<input type="text" name="website" tabindex="-1" '
            'autocomplete="off"></label></div><div class="flex flex-col gap-4"><span class="self-start">'
            '<button type="submit" class="group/btn relative isolate inline-flex max-w-full items-center justify-center gap-2 '
            'overflow-hidden rounded-button bg-surface-dark px-panel py-3.5 text-center text-button-snug text-on-dark '
            'transition-[scale,background-color,color,filter] duration-150 ease-out hover:bg-heading focus-visible:focus-ring '
            f'motion-safe:active:scale-98 md:shrink-0 md:whitespace-nowrap">{esc(req["submit"])}</button></span>'
            f'<p class="text-caption text-primary/70">{esc(req["fine"])}</p></div></form>')
    request = _SECTION.format(id=' id="request"', inner=(
        '<div class="grid grid-cols-1 gap-grid lg:grid-cols-[1fr_--spacing(170)]"><div data-reveal class="flex flex-col '
        f'gap-5 py-2 text-primary lg:pr-10"><h2 class="text-heading-m-strong text-heading md:text-h2">{esc(req["title"])}</h2>'
        f'<p class="max-w-measure text-body-l">{esc(req["body"])}</p></div><div data-reveal>{form}</div></div>'))
    more = d.get("more")
    aside = ""
    if more:
        aside = ('<aside data-reveal class="flex flex-col gap-10 rounded-md bg-surface-card-dark p-6 md:p-10 lg:flex-row '
                 'lg:items-center"><div class="flex flex-1 flex-col gap-3">'
                 f'<h2 class="text-heading-m-strong text-nav-hover md:text-h2">{esc(more["title"])}</h2>'
                 f'<p class="max-w-measure text-body-l">{more["body_html"]}</p></div>'
                 '<span class="flex flex-wrap gap-3 self-start lg:self-center">'
                 + "".join(button(t, h, external=True) for t, h in more["links"]) + "</span></aside>")
    foot = footer_line_only(ctx).replace('pt-section-y pb-12">', 'pt-section-y pb-12">' + aside, 1)
    body = ('<header class="absolute inset-x-0 top-0 z-20">' + navbar(ctx, active="pricing") + "</header>"
            '<main id="main">' + head + '<div aria-hidden="true" class="h-12"></div>' + first + groups + request
            + "</main>" + foot)
    return document(d["doc_title"], d["sub"], rebase_links(body, ctx.get("base") or ""))


def ctx_from_front(market: Dict[str, Any], front_href: str, *, teaser: bool = False) -> Dict[str, Any]:
    """The chrome's context for pages that only know the front page's link (``?days=…&view=v2…``)."""
    from urllib.parse import parse_qsl

    q = dict(parse_qsl((front_href or "").split("?", 1)[-1]))
    days = int(q.pop("days", 30) or 30)
    q.pop("view", None)
    ctx = lite_ctx(market, days=days, link_params=q, feed_params={} if market.get("is_public") else None,
                   teaser=teaser)
    # The bar's links are query strings relative to the front page's path ("?days=30&view=v2"). A page served
    # under another path (Pricing and Advisory live at /api/market-monitor/markets/N/…) must prefix them, or
    # "Front page" and every view just reload the page (Oliver, 10 Nov 2026: "front page link doesnt work").
    ctx["base"] = (front_href or "").split("?", 1)[0]
    return ctx


def _attr(href: Any) -> str:
    """An href for an attribute, escaped exactly once. Links built by market_report_html's helpers
    (``_relink``, ``_piece_href``, the vendor link) arrive already escaped; escaping them again gave
    ``&amp;amp;`` and the browser then sent ``?days=30&amp;vendor=12``, losing every parameter after the first.
    Only ``&amp;`` is collapsed first, never ``html.unescape``: that reads ``&section=`` as ``§ion=``
    (``&sect`` is a legacy entity), which broke every section link for ten minutes on 10 Nov 2026."""
    return esc(str(href or "").replace("&amp;", "&"))


def _q(params: Dict[str, Any], **overrides: Any) -> str:
    """A link to the front page with some query values changed. ``_relink`` returns HTML-escaped text and the
    design escapes every href once more when it renders it; the double ``&amp;amp;`` made the browser send
    ``?days=30&amp;section=moves``, which lost every parameter after the first (every section, view and
    period link since go-live; Oliver, 10 Nov 2026: "front page link doesnt work")."""
    from app.services.market_report_html import _relink

    return "?" + _relink(params, **overrides).replace("&amp;", "&")


def rebase_links(html: str, base: str) -> str:
    """Point the chrome's relative links at the front page's path: ``href="?…"`` becomes ``href="<base>?…"``
    and the feed links sit beside it. No-op when the page is served at the front page's own path."""
    if not base:
        return html
    folder = base.rsplit("/", 1)[0] + "/"
    html = html.replace('href="?', f'href="{base}?')
    return re.sub(r'href="feed\.(xml|json)\?', lambda m: f'href="{folder}feed.{m.group(1)}?', html)
