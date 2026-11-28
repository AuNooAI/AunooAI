"""The Market Maturity Map in the Cyber Futurists design (aisocnews.com). Tailwind scans this file for class names.

Mariam's three components, drawn from our stored map instead of from a snapshot of the old SVG:

* ``MaturityMap.astro``: the arc (stages round the rim, momentum bands as rings, vendors as dots).
* ``MaturityGrid.astro``: the same vendors on plain axes, the Analyst View's "Grid" layout.
* ``ReportMap.astro``: the Analyst View wrapper (both layouts, "Show all N", the Highlight toggles, the legend).

``map_card`` is the front-page card with its overlay; ``report_map`` is the Analyst View block. The geometry,
the dot spreading, the label placement and the tooltip content are the old drawing's own
(``market_report_html``: ``_spread``, ``_label_spots``, ``_horizon_tip``), so a vendor sits where it always did.
Only the markup, colours and type are hers. A vendor the viewer may not see by name (``names_allowed``) gets a
bare dot: no label, no tooltip, no line in the screen-reader list.

Every class name is a whole literal string, because Tailwind finds them by scanning this file.
"""
import html
import json
import math
import re
from html.parser import HTMLParser
from typing import Any, Dict, List, Optional, Tuple

esc = html.escape

#: Her ``segFill``: our segment colours to the Figma chip tokens. Anything else is the neutral chip.
_SEG_FILL = {"#0d9488": "fill-chip-soc", "#7c3aed": "fill-chip-plum", "#64748b": "fill-chip-mauve"}
_SEG_OTHER = "fill-chip-other"


def _seg_paint(colour: Any) -> str:
    """A dot's fill: the segment's own stored colour, so each market segment keeps the colour readers know
    (Oliver, 28 Nov 2026: "we should have left the circles coloured by market"). The designer's map folded
    them into her chip tokens. A segment without a valid colour takes the neutral chip."""
    c = str(colour or "").strip()
    if re.fullmatch(r"#[0-9a-fA-F]{3,8}", c):
        return f'class="stroke-current" style="fill:{c}"'
    return f'class="{_SEG_OTHER} stroke-current"'

#: The three signals: key, legend line, legend ring stroke width, legend ring dash (her ``RING``).
_SIGNALS = (("innovating", "innovating — top third by product work", "1.2", ' stroke-dasharray="2 2"'),
            ("hiring", "hiring — top third by open roles per head", "1.6", ' stroke-dasharray="1 2.2"'),
            ("funded", "raised in the last year", "1", ""))

#: How many names the front page's overlay map carries: True for all of the top 40 (what the site showed before
#: this port), or a number for that many, the largest and fastest first (her snapshot happened to hold ten).
OVERLAY_NAMES: Any = True

#: Names are drawn at 12px; the label placer measures at 11px.
_LABEL_SCALE = 12 / 11

_DASHED = 'class="stroke-line-dashed" stroke-dasharray="4 4"'
_TIP = ('<div data-map-tip hidden class="pointer-events-none absolute z-10 max-w-72 rounded-nav bg-surface-dark px-3 '
        'py-2 text-caption text-on-dark shadow-soft"></div>')

#: What Tailwind cannot say: the tooltip paragraphs are built by the script, so their classes are set here too,
#: and a dimmed dot must not keep its pointer.
_STYLE = ("<style>[data-map-tip]>p:first-child{font-weight:500;color:var(--color-nav-hover)}"
          "[data-map] svg text{user-select:none}</style>")

#: Tooltips (hover with a mouse; a tap or click pins, again or elsewhere closes), "Show all N" and the Highlight
#: toggles. Delegated from the document, so maps that arrive when the front page swaps its content work too, and
#: bound once however many maps the page holds. The Show and Highlight clicks are taken in the capture phase and
#: stopped, so the older handler in the page script (which keys on the same buttons) does not also flip them.
MAP_JS = r"""
(function(){if(window.__cfMapBound)return;window.__cfMapBound=1;
var held=null,cur=null;
function each(l,f){[].forEach.call(l,f);}
function hide(){if(cur)cur.hidden=true;cur=null;}
function drop(){held=null;hide();}
function point(t){return t&&t.closest?t.closest('[data-map-point][data-tip-title]'):null;}
function show(g,e){var box=g.closest('[data-map]'),tip=box&&box.querySelector('[data-map-tip]');if(!tip)return;
if(cur&&cur!==tip)cur.hidden=true;cur=tip;
if(tip.__for!==g){tip.__for=g;tip.textContent='';var lines=[];
try{lines=JSON.parse(g.getAttribute('data-tip-lines')||'[]');}catch(_){}
[g.getAttribute('data-tip-title')||''].concat(lines).forEach(function(s,i){var p=document.createElement('p');
if(!i)p.className='font-medium text-nav-hover';p.textContent=s;tip.appendChild(p);});}
tip.hidden=false;var r=box.getBoundingClientRect(),x=e.clientX-r.left+14,y=e.clientY-r.top+14;
if(x+tip.offsetWidth>r.width)x=Math.max(0,e.clientX-r.left-tip.offsetWidth-14);
if(y+tip.offsetHeight>r.height)y=Math.max(0,y-tip.offsetHeight-28);
tip.style.left=x+'px';tip.style.top=y+'px';}
document.addEventListener('pointermove',function(e){if(e.pointerType!=='mouse'||held)return;
var g=point(e.target);if(g)show(g,e);else hide();});
document.addEventListener('click',function(e){var g=point(e.target);
if(!g||held===g){drop();return;}held=g;show(g,e);});
document.addEventListener('keydown',function(e){if(e.key==='Escape')drop();});
document.addEventListener('cf:switch',drop);
document.addEventListener('click',function(e){
var t=e.target.closest&&e.target.closest('[data-report-group] [data-rmap-show],[data-report-group] button[data-hl]');
if(!t)return;e.stopPropagation();drop();
var own=t.closest('[data-report-group]'),boxes=[];
each(document.querySelectorAll('[data-report-group]'),function(b){
if(b.getAttribute('data-report-group')===own.getAttribute('data-report-group'))boxes.push(b);});
if(t.hasAttribute('data-rmap-show')){var all=own.getAttribute('data-show')!=='all';
boxes.forEach(function(b){b.setAttribute('data-show',all?'all':'top');var s=b.querySelector('[data-rmap-show]');if(!s)return;
s.setAttribute('aria-pressed',String(all));
s.querySelector('[data-rmap-show-text]').textContent=s.getAttribute(all?'data-less':'data-more')||'';});return;}
var key=t.getAttribute('aria-pressed')!=='true'?t.getAttribute('data-hl'):'';
boxes.forEach(function(b){
each(b.querySelectorAll('button[data-hl]'),function(o){o.setAttribute('aria-pressed',String(key!==''&&o.getAttribute('data-hl')===key));});
each(b.querySelectorAll('[data-map-point]'),function(g){
var on=key===''||(' '+(g.getAttribute('data-flags')||'')+' ').indexOf(' '+key+' ')>=0;
if(on)g.removeAttribute('data-dim');else g.setAttribute('data-dim','');});});},true);
})();
"""


def script() -> str:
    """The style and script the maps need. Safe to include more than once: the script binds once per page."""
    return f"{_STYLE}<script>{MAP_JS}</script>"


# ---------------------------------------------------------------------------
# Data: one list of points per drawing
# ---------------------------------------------------------------------------

class _TipText(HTMLParser):
    """``_horizon_tip`` returns HTML for the old hover panel. Her tooltip is plain lines: one per top-level
    element, a table as its rows joined by " · " (her ``decodeTip``)."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.lines: List[str] = []
        self._depth = 0
        self._buf: List[str] = []
        self._rows: List[str] = []
        self._cells: List[str] = []

    def _flush(self) -> None:
        text_ = " ".join("".join(self._buf).split())
        self._buf = []
        if text_:
            self.lines.append(text_)

    def handle_starttag(self, tag, attrs):
        if self._depth == 0:
            self._flush()
            self._rows = []
        if tag == "td":
            self._cells.append("")
        self._depth += 1

    def handle_endtag(self, tag):
        self._depth = max(0, self._depth - 1)
        if tag == "tr":
            self._rows.append(" ".join(c.strip() for c in self._cells if c.strip()))
            self._cells = []
        if self._depth == 0:
            if tag == "table":
                self._buf = [" · ".join(r for r in self._rows if r)]
            self._flush()

    def handle_data(self, data):
        if self._cells:
            self._cells[-1] += data
        else:
            self._buf.append(data)


def _tip(r: Dict[str, Any], tiers: Dict[str, Any], with_inputs: bool,
         segments: Optional[Dict[str, Dict[str, Any]]]) -> Tuple[str, List[str]]:
    """The tooltip of one dot as (title, lines): what ``_horizon_tip`` shows, as text."""
    from app.services.market_report_html import _horizon_tip

    p = _TipText()
    p.feed(_horizon_tip(r, tiers or {}, with_inputs=with_inputs, segments=segments))
    p.close()
    p._flush()
    lines = p.lines
    # The first two top-level nodes are the name (<strong>) and the " · segment" text after it.
    if len(lines) > 1 and lines[1].startswith("·"):
        return f"{lines[0]} {lines[1]}", lines[2:]
    return (lines[0] if lines else ""), lines[1:]


def _points(rated: List[Dict[str, Any]], allowed: Optional[set], place, *, obstacles: List[tuple],
            width: float, max_y: float, tiers: Dict[str, Any], with_inputs: bool, labels: Any,
            segments: Optional[Dict[str, Dict[str, Any]]]) -> List[Dict[str, Any]]:
    """Every rated vendor as a dot, largest and fastest first. The same steps as the old
    ``_horizon_dot_layer``: rank by scale plus momentum, nudge overlapping dots apart, place the names twice on
    a crowded map (among the top 40, and among all), and withhold name and tooltip where ``allowed`` says so.
    ``labels`` is True for every name, False for none, or a number for that many, the largest and fastest first."""
    from app.services.market_report_html import _HORIZON_TOP, _label_spots, _label_width, _spread

    order = sorted(rated, key=lambda r: -(r["scale"] + r["momentum"]))
    spots_xy = _spread([place(r) for r in order])
    shown = [allowed is None or r["vendor"] in allowed for r in order]

    def ring(r: Dict[str, Any]) -> float:
        return 10.5 if r.get("funded") else 9.0 if r.get("hiring") else 7.5 if r.get("innovating") else 6.0

    def place_labels(idx: List[int]) -> Dict[int, Any]:
        if not labels:
            return {}
        limit = len(order) if labels is True else int(labels)
        spots = _label_spots([(spots_xy[i][0], spots_xy[i][1], ring(order[i]),
                               _label_width(order[i]["vendor"]) * 1.1 * _LABEL_SCALE
                               if (shown[i] and i < limit) else 0.0)
                              for i in idx],
                             12.0 * _LABEL_SCALE, width, max_y, obstacles=obstacles)
        return dict(zip(idx, spots))

    crowd = len(order) > _HORIZON_TOP
    spots_all = place_labels(list(range(len(order))))
    spots_top = place_labels(list(range(min(len(order), _HORIZON_TOP)))) if crowd else spots_all

    def label(spot, name: str) -> Optional[Dict[str, Any]]:
        if not spot:
            return None
        return {"text": name, "x": spot["tx"], "y": spot["by"] + 10 * _LABEL_SCALE, "anchor": spot["anchor"],
                "leader": spot.get("leader")}

    out = []
    for i, r in enumerate(order):
        seg = (segments or {}).get(r.get("segment") or "")
        out.append({
            "rank": i + 1, "tail": i + 1 > _HORIZON_TOP,
            "flags": [k for k, *_ in _SIGNALS if r.get(k)],
            "x": spots_xy[i][0], "y": spots_xy[i][1],
            "fill": _seg_paint((seg or {}).get("colour")),
            "tip": _tip(r, tiers, with_inputs, segments) if shown[i] else None,
            "label": label(spots_top.get(i), r["vendor"]) if shown[i] else None,
            "label_all": label(spots_all.get(i), r["vendor"]) if shown[i] else None,
        })
    return out


def _dot(p: Dict[str, Any], *, controls: bool, labels: bool, top_only: bool) -> str:
    """One vendor: a 28px hit area, the signal rings, the dot, and its name. ``controls`` (Analyst View) adds
    the tail and signal hooks and both label sets; ``top_only`` (front page) draws the top-40 label alone."""
    x, y = f'{p["x"]:.1f}', f'{p["y"]:.1f}'
    attrs = " data-map-point"
    if p["tip"]:
        title, lines = p["tip"]
        attrs += f' data-tip-title="{esc(title)}" data-tip-lines="{esc(json.dumps(lines, ensure_ascii=False))}"'
    if controls:
        attrs += (' data-tail=""' if p["tail"] else "") + f' data-flags="{" ".join(p["flags"])}"'
    cls = ("cursor-pointer transition-opacity duration-150 ease-out" if controls and p["tip"] else
           "transition-opacity duration-150 ease-out" if controls else
           "cursor-pointer" if p["tip"] else "")
    parts = [f'<g{attrs}' + (f' class="{cls}"' if cls else "") + ">",
             f'<circle cx="{x}" cy="{y}" r="14" fill="transparent"></circle>']
    if "innovating" in p["flags"]:
        parts.append(f'<circle cx="{x}" cy="{y}" r="7.5" fill="none" class="stroke-current" stroke-width="1.1" '
                     'stroke-dasharray="2 2"></circle>')
    if "hiring" in p["flags"]:
        parts.append(f'<circle cx="{x}" cy="{y}" r="9" fill="none" class="stroke-current" stroke-width="1.6" '
                     'stroke-dasharray="1 2.2"></circle>')
    if "funded" in p["flags"]:
        parts.append(f'<circle cx="{x}" cy="{y}" r="10.5" fill="none" class="stroke-current" stroke-width="1"></circle>')
    parts.append(f'<circle cx="{x}" cy="{y}" r="5" {p["fill"]} stroke-width="1"></circle>')

    def name(l: Dict[str, Any]) -> str:
        lead = ""
        if l.get("leader"):
            (x1, y1), (x2, y2) = l["leader"]
            lead = (f'<line x1="{x1:.1f}" y1="{y1:.1f}" x2="{x2:.1f}" y2="{y2:.1f}" class="stroke-primary/70" '
                    'stroke-width="1"></line>')
        return (lead + f'<text x="{l["x"]:.1f}" y="{l["y"]:.1f}" text-anchor="{l["anchor"]}" font-size="12" '
                'class="fill-current stroke-surface-card-alt" paint-order="stroke" stroke-width="3">'
                f'{esc(l["text"])}</text>')

    if labels and top_only and p["label"]:
        parts.append(f'<g class="max-md:hidden">{name(p["label"])}</g>')
    elif labels and not top_only:
        for key, l in (("top", p["label"]), ("all", p["label_all"] or p["label"])):
            if l:
                parts.append(f'<g data-lbl="{key}" class="max-md:hidden">{name(l)}</g>')
    parts.append("</g>")
    return "".join(parts)


def _sr_list(points: List[Dict[str, Any]]) -> str:
    """The vendors a screen reader hears, top first: only the ones this viewer may see by name."""
    items = "".join(f'<li>{esc(" ".join([p["tip"][0]] + p["tip"][1]))}</li>' for p in points if p["tip"])
    return f'<ol class="sr-only">{items}</ol>' if items else ""


def _names(h: Dict[str, Any], cuts: Dict[str, Any]) -> Tuple[Dict[str, str], Dict[str, str]]:
    from app.services.market_horizon import band_info, tier_info

    stages = {k: v["label"] for k, v in (h.get("tiers") or tier_info(cuts)).items()}
    bands = {k: v["label"] for k, v in (h.get("bands") or band_info(cuts)).items()}
    return stages, bands


# ---------------------------------------------------------------------------
# MaturityMap.astro: the arc
# ---------------------------------------------------------------------------

def _arc(h: Dict[str, Any], cuts: Dict[str, Any], uid: str, *, allowed: Optional[set], with_inputs: bool,
         labels: Any, all_: bool) -> Tuple[str, List[Dict[str, Any]]]:
    """The half-disc in a ``data-map`` box with its tooltip and screen-reader list. ``all_`` (Analyst View)
    also draws the vendors past the top 40, hidden until "Show all N", and tags the dots for Highlight."""
    from app.services.market_horizon import band_cuts, stage_cuts
    from app.services.market_report_html import _STAGE_KEYS, _label_width, _segment_map

    rated = h.get("rated") or []
    cuts = cuts or {}
    w, hgt = 900, 532
    cx, cy, radius = w / 2, hgt - 72, 400

    def angle(scale: float) -> float:
        return math.radians(180 - 1.8 * max(0.0, min(100.0, scale)))

    def place(r: Dict[str, Any]):
        theta = angle(float(r["scale"]))
        d = radius * max(0.0, min(100.0, float(r["momentum"]))) / 100
        return cx + d * math.cos(theta), cy - d * math.sin(theta)

    def arc(frac: float) -> str:
        d = radius * frac
        return f'M {cx - d:g} {cy:g} A {d:g} {d:g} 0 0 1 {cx + d:g} {cy:g}'

    stage_names, band_names = _names(h, cuts)
    b1, b2 = band_cuts(cuts)
    c1, c2, c3 = stage_cuts(cuts)
    rim_id, rim = f"{uid}-rim", radius + 9
    parts = [f'<svg viewBox="0 0 {w} {hgt}" class="block h-auto w-full text-primary" role="img" '
             'aria-label="Market Maturity Map: position and balance">',
             f'<path d="{arc(1.0)} Z" class="fill-surface-card-alt"></path>']
    for frac in (b1 / 100, b2 / 100):
        parts.append(f'<path d="{arc(frac)}" fill="none" {_DASHED}></path>')
    for cut in (c1, c2, c3):
        t = angle(cut)
        parts.append(f'<line x1="{cx:g}" y1="{cy:g}" x2="{cx + radius * math.cos(t):.1f}" '
                     f'y2="{cy - radius * math.sin(t):.1f}" {_DASHED}></line>')
    parts.append(f'<path id="{rim_id}" d="M {cx - rim:g} {cy:g} A {rim:g} {rim:g} 0 0 1 {cx + rim:g} {cy:g}" '
                 'fill="none"></path>')
    edges = [0.0, c1, c2, c3, 100.0]
    rim_marks: List[tuple] = []
    for k, key in enumerate(_STAGE_KEYS):
        # The stage names run along the rim; vendor labels keep off them.
        t = angle((edges[k] + edges[k + 1]) / 2)
        half = _label_width(stage_names.get(key) or key) * 0.75
        hx, hy = half * abs(math.sin(t)) + 9, half * abs(math.cos(t)) + 9
        rim_marks.append((cx + (rim + 5) * math.cos(t) - hx, cy - (rim + 5) * math.sin(t) - hy, 2 * hx, 2 * hy))
        parts.append(f'<text font-size="15" font-weight="500" class="fill-current"><textPath href="#{rim_id}" '
                     f'startOffset="{(edges[k] + edges[k + 1]) / 2:g}%" text-anchor="middle">'
                     f'{esc(stage_names.get(key) or key)}</textPath></text>')
    for cut in (c1, c2, c3):
        parts.append(f'<text font-size="15" class="fill-primary/70"><textPath href="#{rim_id}" '
                     f'startOffset="{cut:g}%" text-anchor="middle">→</textPath></text>')

    # Each band name sits on its arc at the top or, failing a clear spot there, at the nearest angle that is
    # clear of dots (the old drawing's rule). The names are obstacles for the vendor labels.
    from app.services.market_report_html import _spread
    order = sorted(rated, key=lambda r: -(r["scale"] + r["momentum"]))
    placed = _spread([place(r) for r in order])
    band_marks, band_text = [], []
    for key, frac in (("holding", b1 / 100), ("growing", b2 / 100), ("accelerating", 1.0)):
        word = (band_names.get(key) or key).lower()
        bw = _label_width(word) * 1.3
        best, best_gap = None, -1.0
        for deg in (90, 100, 80, 110, 70, 120, 60, 130, 50):
            t = math.radians(deg)
            px, py = cx + (radius * frac - 6) * math.cos(t), cy - (radius * frac - 6) * math.sin(t)
            gap = min([math.hypot(px - x, py - y) for x, y in placed] + [999.0])
            if gap > best_gap:
                best, best_gap = (px, py), gap
            if gap >= 28:
                break
        px, py = best
        band_marks.append((px - bw / 2, py - 7, bw, 14.0))
        band_text.append(f'<text x="{px:.0f}" y="{py + 4:.0f}" text-anchor="middle" font-size="13" '
                         'class="fill-primary/70 stroke-surface-card-alt" paint-order="stroke" stroke-width="4">'
                         f'{esc(word)}</text>')
    parts += band_text
    parts.append('<g font-size="13" class="fill-primary/70">'
                 f'<text x="{cx - radius:g}" y="{cy + 22:g}">← smaller by scale</text>'
                 f'<text x="{cx + radius:g}" y="{cy + 22:g}" text-anchor="end">larger by scale →</text>'
                 f'<text x="{cx:g}" y="{cy + 22:g}" text-anchor="middle" class="max-md:hidden">'
                 'further from the base = more momentum</text></g>')
    # The captions under the base are obstacles too, at her 13px size.
    def cap(text_: str) -> float:
        return _label_width(text_) * 1.3
    left, right, mid = "← smaller by scale", "larger by scale →", "further from the base = more momentum"
    captions = [(cx - radius, cy + 10, cap(left), 14.0),
                (cx + radius - cap(right), cy + 10, cap(right), 14.0),
                (cx - cap(mid) / 2, cy + 10, cap(mid), 14.0)]
    points = _points(rated, allowed, place, obstacles=band_marks + captions + rim_marks, width=w, max_y=cy + 26,
                     tiers=h.get("tiers") or {}, with_inputs=with_inputs, labels=labels,
                     segments=_segment_map(h))
    if not all_:
        points = [p for p in points if not p["tail"]]
    # Biggest ranks first, so the top vendors draw on top.
    for p in reversed(points):
        parts.append(_dot(p, controls=all_, labels=labels, top_only=not all_))
    parts.append("</svg>")
    return "".join(parts), points


def _segment_legend(h: Dict[str, Any]) -> str:
    """Segments with how many vendors of each are on the map. Empty when the market has no segments."""
    segs = h.get("segments") or []
    if not segs:
        return ""
    return ('<ul class="flex flex-wrap gap-x-5 gap-y-2 text-caption">' + "".join(
        '<li class="flex items-center gap-2"><svg aria-hidden="true" viewBox="0 0 12 12" class="size-3 text-primary">'
        f'<circle cx="6" cy="6" r="5" {_seg_paint(s.get("colour"))} '
        f'stroke-width="1"></circle></svg>{esc(s["label"])} <span class="text-primary/70">{int(s.get("count") or 0)}'
        '</span></li>' for s in segs) + "</ul>")


def _signal_legend() -> str:
    return ('<ul class="flex flex-col gap-1.5 text-caption text-primary/70">' + "".join(
        '<li class="flex items-center gap-2"><svg aria-hidden="true" viewBox="0 0 16 16" class="size-4 shrink-0 '
        f'text-primary"><circle cx="8" cy="8" r="6" fill="none" stroke="currentColor" stroke-width="{w}"{dash}>'
        f'</circle></svg>{esc(text_)}</li>' for _, text_, w, dash in _SIGNALS) + "</ul>")


# ---------------------------------------------------------------------------
# The front-page card and its overlay ([...view].astro, #market-map)
# ---------------------------------------------------------------------------

def map_card(horizon: Dict[str, Any], full_href: str, title: str = "Market Maturity Map") -> str:
    """The Market Maturity Map card body: her arc without names (the card is 336px wide; hovering or tapping a
    dot names it), the incumbents Switch when the stored map has that version, an Expand button, and a native
    dialog with the large map (names from md) and the same switch group, so card and overlay stay in step.
    Each map carries its legend (segments with counts, the three signals) and the caption with the link to the
    full map. The front page shows every name, as before."""
    from app.services import market_cf as cf
    from app.services.market_report_html import _HORIZON_TOP

    cuts = (horizon.get("config") or {}).get("tiers") or {}

    def block(h: Dict[str, Any], uid: str, big: bool) -> str:
        rated, counts = h.get("rated") or [], h.get("counts") or {}
        svg, points = _arc(h, cuts, uid, allowed=None, with_inputs=False,
                            labels=OVERLAY_NAMES if big else False, all_=False)
        note = (f'<p class="text-caption text-primary/70">{counts.get("rated", len(rated))} of '
                f'{counts.get("eligible", "")} vendors mapped by scale and momentum'
                + (f"; the {_HORIZON_TOP} largest and fastest shown here" if len(rated) > _HORIZON_TOP else "")
                + ". " + cf.a(full_href, "Full map with names", cf.LINK_UNDERLINED) + ".</p>")
        return (f'<div data-map class="relative flex flex-col gap-4">{svg}{_TIP}{_segment_legend(h)}'
                f'{_signal_legend()}{note}{_sr_list(points)}</div>')

    expand = ('<button type="button" data-map-expand aria-haspopup="dialog" aria-label="Expand map" class="absolute '
              'top-5 right-0 z-10 grid size-11 place-items-center rounded-button bg-surface-page text-primary '
              'transition-colors duration-150 ease-out hover:bg-button-fill focus-visible:focus-ring"><svg '
              'aria-hidden="true" viewBox="0 0 16 16" class="size-4"><path d="M9.5 2.5h4v4M13.5 2.5 9 7M6.5 13.5h-4v-4'
              'M2.5 13.5 7 9" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" '
              'stroke-linejoin="round"></path></svg></button>')

    def dialog(sw: str, maps: str) -> str:
        return ('<dialog data-map-dialog aria-labelledby="map-big-title" class="size-full max-h-none max-w-none '
                'place-items-center bg-transparent p-4 text-primary backdrop:bg-surface-dark/90 open:grid md:p-8 '
                'motion-safe:transition-opacity motion-safe:duration-250 motion-safe:ease-out '
                'motion-safe:starting:open:opacity-0"><div class="flex max-h-full w-full max-w-220 flex-col gap-5 '
                'overflow-y-auto rounded-md bg-surface-card p-6 md:p-8"><div class="flex items-center justify-between '
                f'gap-4"><h2 id="map-big-title" class="text-h3 text-heading">{esc(title)}</h2><button type="button" '
                'data-map-close aria-label="Close" class="grid size-11 shrink-0 place-items-center rounded-button '
                'bg-surface-page text-primary transition-colors duration-150 ease-out hover:bg-button-fill '
                'focus-visible:focus-ring"><svg aria-hidden="true" viewBox="0 0 16 16" class="size-4"><path '
                'd="m3.5 3.5 9 9M12.5 3.5l-9 9" fill="none" stroke="currentColor" stroke-width="1.5" '
                f'stroke-linecap="round"></path></svg></button></div>{sw}{maps}</div></dialog>')

    alt = horizon.get("with_incumbents")
    if not alt:
        return (f'<div class="relative"><div class="pt-5">{block(horizon, "map-off", False)}</div>{expand}</div>'
                + dialog("", f'<div data-map-big>{block(horizon, "map-big-off", True)}</div>') + script())
    with_inc = {**horizon, **alt}
    n = sum(1 for r in alt.get("rated") or [] if r.get("segment") == "incumbent")
    sw = cf.switch("map", cf.incumbents_label(n), cls="self-start")
    return (sw + '<div class="relative">'
            f'<div data-switch-panel="map:0" class="pt-5">{block(horizon, "map-off", False)}</div>'
            f'<div data-switch-panel="map:1" hidden class="pt-5">{block(with_inc, "map-on", False)}</div>{expand}</div>'
            # The same switch group as the card, so the overlay and the card always show the same view.
            + dialog(sw, f'<div data-switch-panel="map:0" data-map-big>{block(horizon, "map-big-off", True)}</div>'
                         f'<div data-switch-panel="map:1" data-map-big hidden>{block(with_inc, "map-big-on", True)}</div>')
            + script())


# ---------------------------------------------------------------------------
# MaturityGrid.astro: scale across, momentum up
# ---------------------------------------------------------------------------

def _grid(h: Dict[str, Any], cuts: Dict[str, Any], *, allowed: Optional[set], with_inputs: bool) -> str:
    """The same vendors on plain axes: the four stages as columns, the momentum bands as shaded rows. The
    frame is the old ``_horizon_grid_svg`` (same floor, cuts, ticks and captions) in her colours and type; the
    signal legend the old grid repeated inside the SVG is left to the block under the map."""
    from app.services.market_horizon import band_cuts, stage_cuts
    from app.services.market_report_html import _STAGE_KEYS, _label_width, _momentum_floor, _segment_map

    rated = h.get("rated") or []
    cuts = cuts or {}
    w, hgt = 900, 560
    x0, x1, y0, y1 = 58.0, 848.0, 40.0, 480.0

    def clamp(n: float) -> float:
        return max(0.0, min(100.0, float(n)))

    def sx(scale: float) -> float:
        return x0 + (x1 - x0) * clamp(scale) / 100

    floor = _momentum_floor(rated)

    def sy(momentum: float) -> float:
        return y1 - (y1 - y0) * (clamp(momentum) - floor) / (100 - floor)

    def place(r: Dict[str, Any]):
        return sx(r["scale"]), sy(r["momentum"])

    stage_names, band_names = _names(h, cuts)
    b1, b2 = band_cuts(cuts)
    c1, c2, c3 = stage_cuts(cuts)
    parts = [f'<svg viewBox="0 0 {w} {hgt}" class="block h-auto w-full text-primary" role="img" '
             'aria-label="Market Maturity Map: scale against momentum">',
             f'<rect x="{x0:g}" y="{y0:g}" width="{x1 - x0:g}" height="{y1 - y0:g}" class="fill-surface-card-alt"></rect>']
    for lo, hi in ((floor, b1), (b2, 100.0)):
        parts.append(f'<rect x="{x0:g}" y="{sy(hi):.1f}" width="{x1 - x0:g}" height="{sy(lo) - sy(hi):.1f}" '
                     'class="fill-surface-card"></rect>')
    parts.append(f'<rect x="{x0:g}" y="{y0:g}" width="{x1 - x0:g}" height="{y1 - y0:g}" '
                 'class="fill-none stroke-line-dashed"></rect>')
    for cut in (b1, b2):
        parts.append(f'<line x1="{x0:g}" y1="{sy(cut):.1f}" x2="{x1:g}" y2="{sy(cut):.1f}" {_DASHED}></line>')
    for cut in (c1, c2, c3):
        parts.append(f'<line x1="{sx(cut):.1f}" y1="{y0:g}" x2="{sx(cut):.1f}" y2="{y1:g}" {_DASHED}></line>')
    soft = 'font-size="13" class="fill-primary/70"'
    edges = [0.0, c1, c2, c3, 100.0]
    for k, key in enumerate(_STAGE_KEYS):
        mx = (sx(edges[k]) + sx(edges[k + 1])) / 2
        parts.append(f'<text x="{mx + 10:.0f}" y="{y0 - 12:g}" text-anchor="middle" font-size="15" font-weight="500" '
                     f'class="fill-current">{esc(stage_names.get(key) or key)}</text>')
    for cut in (c1, c2, c3):
        parts.append(f'<text x="{sx(cut):.0f}" y="{y0 - 12:g}" text-anchor="middle" {soft}>→</text>')
    for v in (0.0, c1, c2, c3, 100.0):
        parts.append(f'<text x="{sx(v):.0f}" y="{y1 + 14:g}" text-anchor="middle" {soft}>{v:g}</text>')
    for v in (floor, b1, b2, 100.0):
        parts.append(f'<text x="{x0 - 8:g}" y="{sy(v) + 3.5:.1f}" text-anchor="end" {soft}>{v:g}</text>')
    mid_y = (y0 + y1) / 2
    parts += [f'<text x="{x0:g}" y="{y1 + 32:g}" {soft}>← smaller by scale</text>',
              f'<text x="{x1:g}" y="{y1 + 32:g}" text-anchor="end" {soft}>larger by scale →</text>',
              f'<text x="16" y="{mid_y:g}" text-anchor="middle" font-size="13" transform="rotate(-90 16 {mid_y:g})" '
              'class="fill-primary/70 max-md:hidden">more momentum →</text>']
    # Band names inside their rows at the right edge; the vendor labels keep off them.
    band_marks = []
    for key, top in (("holding", b1), ("growing", b2), ("accelerating", 100.0)):
        word = (band_names.get(key) or key).lower()
        bw = _label_width(word) * 1.3
        px, py = x1 - 8, sy(top) + 8
        band_marks.append((px - bw, py - 7, bw, 14.0))
        parts.append(f'<text x="{px:.0f}" y="{py + 4:.0f}" text-anchor="end" {soft}>{esc(word)}</text>')
    # Labels stay inside the plot: the gutters around it are obstacles.
    gutters = [(0.0, 0.0, x0 - 2, hgt), (0.0, 0.0, w, y0 - 2), (0.0, y1 + 2, w, hgt - y1)]
    points = _points(rated, allowed, place, obstacles=band_marks + gutters, width=x1 + 2, max_y=y1 + 2,
                     tiers=h.get("tiers") or {}, with_inputs=with_inputs, labels=True, segments=_segment_map(h))
    for p in reversed(points):
        parts.append(_dot(p, controls=True, labels=True, top_only=False))
    parts.append("</svg>")
    return f'<div data-map class="relative">{"".join(parts)}{_TIP}</div>'


# ---------------------------------------------------------------------------
# ReportMap.astro: the Analyst View block
# ---------------------------------------------------------------------------

def report_map(horizon: Dict[str, Any], names_allowed: Optional[set], cfg: Dict[str, Any], full_view: bool) -> str:
    """The Analyst View's map: one control row (Arc / Grid tabs, and the incumbents Switch at its right end when
    the stored map has that version), then each version of the map as a ``data-report-map`` box of one group.
    A box holds the arc and the grid with every vendor (those past the top 40 hidden until "Show all N"), the
    segment legend beside the Show button, and the signal legend whose lines are the Highlight toggles (one at
    a time; the other dots fade to 30%). Both boxes keep the same layout, Show and Highlight state. Without
    script: Arc, top 40, nothing highlighted. ``names_allowed`` limits names and tooltips; ``full_view`` adds
    the readings behind a position to the tooltip."""
    from app.services import market_cf as cf
    from app.services.market_report_html import _HORIZON_TOP

    cuts = (cfg or {}).get("tiers") or {}
    chevron = ('<svg aria-hidden="true" viewBox="0 0 12 12" class="size-3 transition-transform duration-250 ease-out '
               'group-aria-pressed/m:rotate-180"><path d="M2.5 4.5 6 8l3.5-3.5" fill="none" stroke="currentColor" '
               'stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"></path></svg>')

    def one(h: Dict[str, Any], uid: str) -> str:
        rated = h.get("rated") or []
        crowd = len(rated) > _HORIZON_TOP
        arc_svg, points = _arc(h, cuts, f"{uid}-arc", allowed=names_allowed, with_inputs=full_view, labels=True,
                               all_=True)
        show = (f'<button type="button" data-cf data-rmap-show aria-pressed="false" data-more="Show all {len(rated)}" '
                f'data-less="Show top {_HORIZON_TOP}" class="group/m tap-target inline-flex items-center gap-1.5 '
                f'rounded-button text-button focus-visible:focus-ring"><span data-rmap-show-text>Show all {len(rated)}'
                f'</span>{chevron}</button>') if crowd else ""
        toggles = "".join(
            f'<button type="button" data-cf aria-pressed="false" data-hl="{k}" class="inline-flex min-h-9 items-center gap-2 '
            'rounded-button bg-surface-page px-3 py-1.5 text-left text-caption text-primary transition-colors '
            'duration-150 ease-out hover:bg-button-fill focus-visible:focus-ring aria-pressed:bg-surface-dark '
            'aria-pressed:text-on-dark pointer-coarse:min-h-11"><svg aria-hidden="true" viewBox="0 0 16 16" '
            f'class="size-4 shrink-0"><circle cx="8" cy="8" r="6" fill="none" stroke="currentColor" stroke-width="{w}"'
            f'{dash}></circle></svg><span>{esc(text_)}</span><span class="font-medium tabular-nums">'
            f'{sum(1 for r in rated if r.get(k))}</span></button>'
            for k, text_, w, dash in _SIGNALS)
        return (f'<div data-report-map="{uid}" data-report-group="report" data-show="top" class="flex flex-col gap-5 '
                '[&_[data-dim]]:opacity-30 [&[data-show=all]_[data-lbl=top]]:hidden '
                '[&[data-show=top]_[data-lbl=all]]:hidden [&[data-show=top]_[data-tail]]:hidden">'
                '<div data-rmap-layout="0" class="mx-auto w-full max-w-225">'
                f'<div data-map class="relative flex flex-col gap-4">{arc_svg}{_TIP}{_sr_list(points)}</div></div>'
                '<div data-rmap-layout="1" hidden class="mx-auto w-full max-w-225">'
                + _grid(h, cuts, allowed=names_allowed, with_inputs=full_view) + "</div>"
                '<div class="flex flex-col gap-4 border-t border-dashed border-button-fill pt-5">'
                '<div class="flex flex-wrap items-center justify-between gap-x-6 gap-y-2">'
                f'{_segment_legend(h)}{show}</div>'
                '<div role="group" aria-label="Highlight" class="flex flex-wrap items-center gap-2">'
                f'<span class="pr-1 text-caption text-primary/70">Highlight</span>{toggles}</div></div></div>')

    layout = cf.tab_switch("rmap", ["Arc", "Grid"], "Map layout")
    row = '<div class="flex flex-wrap items-center justify-between gap-x-6 gap-y-3">'
    alt = horizon.get("with_incumbents")
    if not alt:
        return f'<div class="flex flex-col gap-6">{row}{layout}</div>{one(horizon, "startups")}{script()}</div>'
    with_inc = {**horizon, **alt}
    n = sum(1 for r in alt.get("rated") or [] if r.get("segment") == "incumbent")
    return (f'<div class="flex flex-col gap-6">{row}{layout}{cf.switch("report-map", cf.incumbents_label(n))}</div>'
            f'<div data-switch-panel="report-map:0">{one(horizon, "startups")}</div>'
            f'<div data-switch-panel="report-map:1" hidden>{one(with_inc, "incumbents")}</div>{script()}</div>')
