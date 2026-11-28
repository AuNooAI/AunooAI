"""The Analyst View drawers' blocks in the Cyber Futurists design (aisocnews.com). Tailwind scans this file for class names.

Mariam's ``DrawerPanel.astro`` and ``ReportBlocks.astro`` (AI in the SOC rebuild, Nov 2026) as Python functions:
the drawer card, and inside it sections, headings, notes, lists, chips, stat tiles, tables, bar lists, column
charts, stacked bars, line charts and folds. Each function takes the report's data (rows, keys, labels) and
returns her markup with her classes. ``market_report_html.build_market_report`` calls them for the Evidence,
Tracked vendors and How this was measured drawers when the market uses this design.

Two kinds of argument: plain text (labels, values, names) is escaped here; arguments named ``inner`` or ``html``
are inline HTML the caller has already escaped (text with links or bold runs).

The drawers sit inside the old ``.mm-v2.cf-legacy`` wrapper, whose rules restyle bare tags. The class ``cfb`` on
the ``<details>`` switches those rules off for everything inside it (see the end of
``deploy/aisocnews-design/input.css``), so only the classes written here apply.

Every class is a whole literal string, never built from pieces: Tailwind reads this file as text.
"""
from __future__ import annotations

from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from app.services.html_report_common import esc

#: ReportBlocks' inline link.
LINK = ("tap-target rounded-button text-primary underline underline-offset-4 decoration-primary/70 "
        "hover:decoration-primary focus-visible:focus-ring")

#: Stacked-bar fills, in series order: the claim, the commentary, the empty remainder (outlined).
_STACK = ("bg-chip-soc", "bg-chip-mauve", "bg-surface-card-alt border border-line-dashed")
#: Line-chart strokes, the legend keys and the single-point dots, in series order.
_LINE = ("stroke-primary", "stroke-chip-soc")
_LINE_KEY = ("bg-primary", "bg-chip-soc")
_LINE_DOT = ("fill-primary", "fill-chip-soc")


def _num(value: float) -> str:
    """A number for an SVG attribute or a CSS value: at most two decimals, no trailing zeros."""
    return f"{value:.2f}".rstrip("0").rstrip(".")


def _plain(value: Any) -> str:
    """A count as a reader writes it: 27, not 27.0."""
    try:
        f = float(value)
    except (TypeError, ValueError):
        return str(value)
    return str(int(f)) if f == int(f) else str(value)


# ---------------------------------------------------------------------------------------------------------------
# DrawerPanel
# ---------------------------------------------------------------------------------------------------------------

def drawer_open(anchor: str, title: str, blurb: str = "", *, opened: bool = False) -> str:
    """DrawerPanel: a card that folds, with the title, a one-line blurb and a plus that becomes a minus.

    On the Analyst View text runs the full card width (Mariam, 24 Nov 2026: "set text to fill"). Her page lifts
    the 34rem measure from a wrapper around all the cards; here each drawer lifts it for itself.

    The id sits on the ``<details>``, not on the card as in her component: the page script opens a drawer by
    walking up from the link's target to the nearest ``<details>``, so the target must be the drawer or inside it.
    """
    ident = f' id="{esc(anchor)}"' if anchor else ""
    labelled = f' aria-labelledby="{esc(anchor)}-title"' if anchor else ""
    h2_id = f' id="{esc(anchor)}-title"' if anchor else ""
    blurb_html = f'<span class="max-w-measure text-body text-primary/70">{esc(blurb)}</span>' if blurb else ""
    return (
        f'<section tabindex="-1"{labelled} data-reveal class="rounded-md bg-surface-card text-primary outline-none '
        '[&_.max-w-measure]:max-w-none">'
        f'<details{ident} class="cfb group/drawer scroll-mt-24"{" open" if opened else ""}>'
        '<summary class="flex cursor-pointer list-none items-start justify-between gap-6 rounded-md p-6 '
        'focus-visible:focus-ring md:p-8 [&::-webkit-details-marker]:hidden">'
        '<span class="flex flex-col gap-3">'
        f'<h2{h2_id} class="text-heading-m-strong text-heading md:text-h2">'
        f'{esc(title)}</h2>{blurb_html}</span>'
        '<span aria-hidden="true" class="tap-target mt-2 flex size-8 shrink-0 items-center justify-center '
        'rounded-button bg-surface-page"><svg viewBox="0 0 12 12" class="size-3">'
        '<path d="M1.5 6h9" stroke="currentColor" stroke-width="1.5" stroke-linecap="round"></path>'
        '<path d="M6 1.5v9" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" class="origin-center '
        'transition-transform duration-250 ease-out group-open/drawer:scale-y-0"></path></svg></span>'
        '</summary><div class="flex flex-col gap-6 px-6 pb-6 md:px-8 md:pb-8">')


def drawer_close() -> str:
    return "</div></details></section>"


# ---------------------------------------------------------------------------------------------------------------
# ReportBlocks: text
# ---------------------------------------------------------------------------------------------------------------

def section_open(title: str, anchor: str = "") -> str:
    """A titled part of a drawer, with a dashed rule above every part but the first. Close with ``</section>``
    (``section_close``). The title is the drawer's first heading level under its own h2."""
    ident = f' id="{esc(anchor)}"' if anchor else ""
    return (f'<section{ident} class="flex scroll-mt-24 flex-col gap-4 border-t border-dashed border-button-fill pt-6 '
            f'first:border-t-0 first:pt-0"><h3 class="text-h4 text-heading">{esc(title)}</h3>')


def section_close() -> str:
    return "</section>"


def heading(inner: str, level: int = 3) -> str:
    """A sub-heading inside a section. ``level`` is the old report's level (3 or 4); here it sits one step lower,
    because the drawer's title is the h2 and the section's title the h3."""
    if level <= 2:
        return f'<h3 class="text-h4 text-heading">{inner}</h3>'
    if level == 3:
        return f'<h4 class="pt-2 text-label font-medium">{inner}</h4>'
    return f'<h5 class="pt-2 text-caption font-medium">{inner}</h5>'


def paragraph(inner: str, *, muted: bool = False) -> str:
    if not inner:
        return ""
    if muted:
        return f'<p class="text-caption text-primary/70">{inner}</p>'
    return f'<p class="text-body">{inner}</p>'


def note(text_: str) -> str:
    """A coverage line: what a chart or figure rests on."""
    return f'<p class="text-caption text-primary/70">{esc(text_)}</p>' if text_ else ""


def bullets(items: Iterable[str], *, muted: bool = False) -> str:
    """A bulleted list; each item is inline HTML."""
    lis = "".join(f"<li>{it}</li>" for it in items)
    if muted:
        return f'<ul class="flex list-disc flex-col gap-2 pl-5 text-caption text-primary/70">{lis}</ul>'
    return f'<ul class="flex list-disc flex-col gap-2 pl-5 text-body">{lis}</ul>'


def kinds(labels: Iterable[str]) -> str:
    """A row of chips (the kinds of announcement, each with its count)."""
    return ('<ul class="flex flex-wrap gap-2">' + "".join(
        '<li class="inline-flex items-center gap-1 rounded-nav bg-chip-other px-3 py-1.5 text-body text-primary '
        f'md:whitespace-nowrap">{esc(k)}</li>' for k in labels) + "</ul>")


def button(label: str, href: str) -> str:
    """Her dark, medium Button on a line of its own."""
    from app.services import market_cf
    return "<div>" + market_cf.button(label, href, variant="dark", size="md") + "</div>"


def link(href: str, inner: str) -> str:
    """An inline link in a paragraph or a table cell. ``href`` is already escaped for an attribute."""
    return f'<a href="{href}" class="{LINK}">{inner}</a>'


def sub(inner: str) -> str:
    """The second, muted line of a table cell (a source and a date under a headline)."""
    return f'<span class="block font-normal text-primary/70">{inner}</span>'


def fold(summary: str, inner: str) -> str:
    """A nested fold inside a drawer: a dashed rule, the label and a chevron that turns when open."""
    return ('<details class="group/d border-t border-dashed border-button-fill">'
            '<summary class="tap-target flex cursor-pointer list-none items-start justify-between gap-3 '
            'rounded-button py-4 text-label font-medium focus-visible:focus-ring [&::-webkit-details-marker]:hidden">'
            f'<span>{esc(summary)}</span>'
            '<svg aria-hidden="true" viewBox="0 0 12 12" class="mt-1.5 size-3 shrink-0 transition-transform '
            'duration-250 ease-out group-open/d:rotate-180"><path d="M2.5 4.5 6 8l3.5-3.5" fill="none" '
            'stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"></path></svg>'
            f'</summary><div class="flex flex-col gap-4 pb-5">{inner}</div></details>')


# ---------------------------------------------------------------------------------------------------------------
# ReportBlocks: stat tiles
# ---------------------------------------------------------------------------------------------------------------

def stats_open() -> str:
    return '<dl class="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">'


def stats_close() -> str:
    return "</dl>"


def stat(label: str, value: str, help_: str = "", *, sub: str = "", note_: str = "", spark_html: str = "") -> str:
    """One tile: the label (with an optional second line), the figure, what it covers and a note.
    ``spark_html`` is an optional small trend drawing placed under the figure."""
    return ('<div class="flex flex-col gap-1 rounded-md bg-surface-card-alt p-4">'
            f'<dt class="text-caption font-medium">{esc(label)}'
            + (f'<span class="block font-normal text-primary/70">{esc(sub)}</span>' if sub else "")
            + f'</dt><dd class="text-h3 tabular-nums">{esc(value)}</dd>'
            + (f"<dd>{spark_html}</dd>" if spark_html else "")
            + (f'<dd class="text-caption text-primary/70">{esc(help_)}</dd>' if help_ else "")
            + (f'<dd class="text-caption">{esc(note_)}</dd>' if note_ else "")
            + "</div>")


def stats(items: Iterable[Dict[str, Any]]) -> str:
    """A row of tiles from ``[{label, value, help, sub, note}]``."""
    return stats_open() + "".join(
        stat(i.get("label") or "", i.get("value") or "", i.get("help") or "", sub=i.get("sub") or "",
             note_=i.get("note") or "") for i in items) + stats_close()


def spark(values: Sequence[float], label: str) -> str:
    """A small trend line for a tile, in the line chart's second colour. Nothing under four points."""
    pts = [float(v) for v in values if isinstance(v, (int, float))]
    if len(pts) < 4:
        return ""
    lo, hi = min(pts), max(pts)
    span = (hi - lo) or 1.0
    step = 180 / (len(pts) - 1)
    d = " ".join(f"{'M' if i == 0 else 'L'}{_num(i * step)} {_num(24 - (v - lo) / span * 20)}"
                 for i, v in enumerate(pts))
    return (f'<svg viewBox="0 0 180 28" class="mt-1 block h-7 w-full max-w-48" role="img" aria-label="{esc(label)}">'
            '<path d="M0 24H180" fill="none" class="stroke-line-dashed"></path>'
            f'<path d="{d}" fill="none" stroke-width="2" stroke-linejoin="round" class="stroke-chip-soc"></path></svg>')


# ---------------------------------------------------------------------------------------------------------------
# ReportBlocks: tables
# ---------------------------------------------------------------------------------------------------------------
# A head cell is (text, is_number). A body cell is (inner_html, kind) or (inner_html, kind, title): kind "num" is a
# right-aligned figure, "src" a muted cell, "" plain. The first cell of a row is the row's name, in medium weight.

def table_open(head: Sequence[Tuple[str, bool]]) -> str:
    out = '<div class="-mx-1 overflow-x-auto px-1"><table class="w-full border-collapse text-left text-caption">'
    if head:
        out += '<thead><tr class="border-b border-button-fill">' + "".join(
            (f'<th scope="col" class="py-2 pr-4 text-right font-normal text-primary/70 last:pr-0">{text_}</th>' if num
             else f'<th scope="col" class="py-2 pr-4 font-normal text-primary/70 last:pr-0">{text_}</th>')
            for text_, num in head) + "</tr></thead>"
    return out + "<tbody>"


def table_row(cells: Sequence[Sequence[str]], *, blurred: bool = False) -> str:
    """One row. ``blurred`` marks a row of the shared view whose figures are withheld (the caller has already
    replaced its digits)."""
    tds = []
    for i, cell in enumerate(cells):
        inner, kind = cell[0], (cell[1] if len(cell) > 1 else "")
        title = f' title="{cell[2]}"' if len(cell) > 2 and cell[2] else ""
        if kind == "num":
            cls = ("py-2.5 pr-4 text-right align-top font-medium whitespace-nowrap tabular-nums last:pr-0" if i == 0
                   else "py-2.5 pr-4 text-right align-top whitespace-nowrap tabular-nums last:pr-0")
        elif kind == "src":
            cls = ("py-2.5 pr-4 align-top font-medium text-primary/70 last:pr-0" if i == 0
                   else "py-2.5 pr-4 align-top text-primary/70 last:pr-0")
        else:
            cls = ("py-2.5 pr-4 align-top font-medium last:pr-0" if i == 0
                   else "py-2.5 pr-4 align-top last:pr-0")
        tds.append(f'<td class="{cls}"{title}>{inner}</td>')
    row_cls = ("mm-teaser-row border-b border-dashed border-button-fill last:border-b-0" if blurred
               else "border-b border-dashed border-button-fill last:border-b-0")
    return f'<tr class="{row_cls}">{"".join(tds)}</tr>'


def table_close() -> str:
    return "</tbody></table></div>"


def table(head: Sequence[Tuple[str, bool]], rows: Iterable[Sequence[Sequence[str]]]) -> str:
    return table_open(head) + "".join(table_row(r) for r in rows) + table_close()


# ---------------------------------------------------------------------------------------------------------------
# ReportBlocks: charts, redrawn from the data
# ---------------------------------------------------------------------------------------------------------------

def bars(items: Sequence[Tuple[str, float, str]], *, label: str = "") -> str:
    """Bars from ``[(label, value, value as written)]``. Up to 16: a list of horizontal bars, the value as text.
    More (founding years, posts per month): a column chart with the first, middle and last labels under it and
    the peak written at the top right. Both carry the figures as text for a screen reader."""
    if not items:
        return note("Nothing to plot.")
    top = max([1.0] + [v for _, v, _ in items])
    if len(items) <= 16:
        aria = f' aria-label="{esc(label)}"' if label else ""
        return (f'<ul class="flex flex-col gap-3"{aria}>' + "".join(
            '<li class="grid grid-cols-[minmax(0,1fr)_auto] items-center gap-x-3 gap-y-1.5">'
            f'<span class="min-w-0 truncate text-caption">{esc(name)}</span>'
            f'<span class="text-caption font-medium tabular-nums">{esc(shown)}</span>'
            '<span aria-hidden="true" class="col-span-2 h-1.5 overflow-hidden rounded-full bg-surface-card-alt">'
            f'<span class="block h-full w-(--w) rounded-full bg-chip-soc" style="--w:{_num(max(0.0, value) / top * 100)}%">'
            '</span></span></li>' for name, value, shown in items) + "</ul>")
    n, width, height = len(items), 720, 140
    step = width / n
    out = [f'<div class="flex flex-col gap-2"><svg viewBox="0 0 {width} {height + 20}" class="block h-auto w-full" '
           f'aria-hidden="true"><line x1="0" y1="{height}" x2="{width}" y2="{height}" class="stroke-line-dashed"></line>']
    for k, (name, value, shown) in enumerate(items):
        h = max(0.0, value) / top * (height - 4)
        out.append(f'<rect x="{_num(k * step + step * 0.15)}" y="{_num(height - h)}" width="{_num(step * 0.7)}" '
                   f'height="{_num(h)}" rx="1.5" class="fill-chip-soc"><title>{esc(name)}: {esc(shown)}</title></rect>')
    for k in sorted({0, n // 2, n - 1}):
        anchor = "start" if k == 0 else "end" if k == n - 1 else "middle"
        out.append(f'<text x="{_num(k * step + step / 2)}" y="{height + 16}" text-anchor="{anchor}" font-size="12" '
                   f'class="fill-primary/70">{esc(items[k][0])}</text>')
    out.append(f'<text x="{width}" y="12" text-anchor="end" font-size="12" class="fill-primary/70">{esc(_plain(top))}</text>'
               '</svg><ul class="sr-only">'
               + "".join(f"<li>{esc(name)}: {esc(shown)}</li>" for name, _, shown in items) + "</ul></div>")
    return "".join(out)


def bar_chart(rows: List[Dict[str, Any]], *, label_key: str, value_key: str, label: str = "") -> str:
    """The old ``_bar_chart``'s data as her bars: one bar per row that has a value."""
    items = [(str(r[label_key]), float(r[value_key]), str(r[value_key]))
             for r in rows if r.get(value_key) is not None]
    return bars(items, label=label)


def stacked_chart(rows: List[Dict[str, Any]], *, label_key: str, series: Sequence[Tuple[str, Any, str]]) -> str:
    """Stacked rows with a legend: one row per vendor, one segment per series ``(key, colour, name)``; the colour
    is the old chart's and is not used. The row's length is its total against the largest total."""
    if not rows:
        return note("Nothing to plot.")
    fills = [_STACK[min(k, len(_STACK) - 1)] for k in range(len(series))]
    totals = [sum(float(r.get(key) or 0) for key, _, _ in series) for r in rows]
    top = max([1.0] + totals)
    legend = "".join(f'<li class="flex items-center gap-2"><span class="size-3 rounded-xs {fills[k]}"></span>{esc(name)}</li>'
                     for k, (_, _, name) in enumerate(series))
    lis = []
    for r, total in zip(rows, totals):
        segs = "".join(
            f'<span class="h-full w-(--w) {fills[k]}" style="--w:{_num(float(r.get(key) or 0) / max(1.0, total) * 100)}%"></span>'
            for k, (key, _, _) in enumerate(series) if float(r.get(key) or 0) > 0)
        spoken = ", ".join(f"{name}: {int(float(r.get(key) or 0))}" for key, _, name in series
                           if float(r.get(key) or 0) > 0)
        lis.append(
            '<li class="grid grid-cols-[--spacing(32)_minmax(0,1fr)_--spacing(8)] items-center gap-3 text-caption">'
            f'<span class="truncate">{esc(str(r[label_key]))}</span>'
            f'<span class="flex h-3 w-(--w) overflow-hidden rounded-xs" style="--w:{_num(total / top * 100)}%" '
            f'aria-hidden="true">{segs}</span>'
            f'<span class="text-right tabular-nums text-primary/70">{int(total)}</span>'
            f'<span class="sr-only">{esc(spoken)}</span></li>')
    return ('<div class="flex flex-col gap-3"><ul class="flex flex-wrap gap-x-5 gap-y-2 text-caption" aria-hidden="true">'
            f'{legend}</ul><ul class="flex flex-col gap-2">{"".join(lis)}</ul></div>')


def line_chart(rows: List[Dict[str, Any]], *, x_key: str, series: Sequence[Tuple[str, Any, str]],
               height: int = 200, label: str = "") -> str:
    """One or two lines over an ordered x-axis, on the old chart's geometry: the scale runs from zero (or the
    lowest value, if negative) to the peak, a missing value breaks the line, a lone point is a dot. The first
    series is drawn in the text colour, the second in the market colour; the legend shows with two series."""
    vals = [float(r[key]) for key, _, _ in series for r in rows if r.get(key) is not None]
    if not rows or not vals:
        return note("Nothing to plot.")
    width, pad_l, pad_r, pad_t, pad_b = 720, 40, 12, 22, 24
    plot_w, plot_h = width - pad_l - pad_r, height - pad_t - pad_b
    n = len(rows)
    step = plot_w / max(1, n - 1)
    lo, hi = min(0.0, min(vals)), max(0.0, max(vals))
    span = (hi - lo) or 1.0

    def _x(i: int) -> float:
        return pad_l + i * step

    def _y(v: float) -> float:
        return pad_t + plot_h - (v - lo) / span * plot_h

    names = [name for _, _, name in series]
    legend = ""
    if len(series) > 1:
        legend = ('<ul class="flex flex-wrap gap-x-5 gap-y-2 text-caption" aria-hidden="true">' + "".join(
            f'<li class="flex items-center gap-2"><span class="h-0.5 w-4 {_LINE_KEY[min(k, 1)]}"></span>{esc(name)}</li>'
            for k, name in enumerate(names)) + "</ul>")
    aria = ", ".join(x for x in [label] + names if x) or "Chart"
    out = [f'<div class="flex flex-col gap-2">{legend}<svg viewBox="0 16 {width} {height - 16}" class="block h-auto w-full" '
           f'role="img" aria-label="{esc(aria)}">'
           f'<line x1="{pad_l}" y1="{_num(_y(0))}" x2="{width - pad_r}" y2="{_num(_y(0))}" class="stroke-line-dashed"></line>'
           f'<text x="34" y="{pad_t + 4}" text-anchor="end" font-size="12" class="fill-primary/70">{hi:.0f}</text>'
           f'<text x="34" y="{pad_t + plot_h}" text-anchor="end" font-size="12" class="fill-primary/70">{lo:.0f}</text>']
    ticks = sorted({0, n // 2, n - 1})
    for i in ticks:
        anchor = "start" if i == ticks[0] else "end" if i == ticks[-1] else "middle"
        if len(ticks) == 1:
            anchor = "start"
        out.append(f'<text x="{_num(_x(i))}" y="{height - 4}" text-anchor="{anchor}" font-size="12" '
                   f'class="fill-primary/70">{esc(str(rows[i][x_key])[:10])}</text>')
    for k, (key, _, _) in enumerate(series):
        run: List[Tuple[float, float]] = []
        runs: List[List[Tuple[float, float]]] = []
        for i, row in enumerate(rows):
            if row.get(key) is None:
                if run:
                    runs.append(run)
                    run = []
                continue
            run.append((_x(i), _y(float(row[key]))))
        if run:
            runs.append(run)
        for seg in runs:
            if len(seg) == 1:
                out.append(f'<circle cx="{seg[0][0]:.1f}" cy="{seg[0][1]:.1f}" r="2.5" class="{_LINE_DOT[min(k, 1)]}"></circle>')
                continue
            d = "M " + " L ".join(f"{x:.1f} {y:.1f}" for x, y in seg)
            out.append(f'<path d="{d}" fill="none" stroke-width="2" stroke-linejoin="round" class="{_LINE[min(k, 1)]}"></path>')
    out.append("</svg></div>")
    return "".join(out)
