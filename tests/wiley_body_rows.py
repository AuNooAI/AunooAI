"""Test helper: read the per-scenario body rows (tables, evidence grid,
evidence slides, headline list) back out of rendered Wiley files.

Until 19 Oct 2026 this lived in wiley_publication and ran at every build.
The review found it circular there: the renderers print those values from
the same fields (publication_row) the check compared them with. It stays as
a test of the renderers, so a renderer that recomputes a count or a state
fails a test instead of a build.
"""
import io
import json
import re
from typing import Optional

import app.services.wiley_publication as pub

_norm, _key, _row_key = pub._norm, pub._key, pub._row_key
_WORD_STATE = {v: k for k, v in pub.STATE_WORDS.items()}
_WORD_COVERAGE = {v: k for k, v in pub.COVERAGE_WORDS.items()}

_STATE_ALT = "|".join(re.escape(w) for w in pub.STATE_WORDS.values())
_BODY_RE = re.compile(
    r"^(?P<state>" + _STATE_ALT + r")\. (?P<label>Evidence pack|Linked events): (?P<s>\d+) supporting, "
    r"(?P<c>\d+) challenging, (?P<h>\d+) held\. Coverage: (?P<cov>[^.]+)\.$")
# A headline-findings list item: "<topic> — <scenario>: <state words>".
_ITEM_RE = re.compile(r"^(?:[•\-*]\s*)?(?P<topic>.+?) — (?P<scenario>.+?): (?P<state>" + _STATE_ALT + r")$")
_BASIS_HEAD = re.compile(r"(?i)\b(?:counted from|counts? from|count basis|basis of (?:the )?counts?)\b")
# A list header over linked or pack items: "SUPPORTING LINKED EVENTS SINCE
# FORECAST (2)". The count in brackets must say what it counts.
_LIST_HEAD_RE = re.compile(r"^(?P<side>supporting|challenging)\b(?P<mid>.*?)\((?P<n>\d+)\)\s*$", re.I)
_BASIS_WORDS = {"evidence_pack": "the evidence pack", "linked_events": "the linked events"}


def _parse_body(text: str) -> Optional[dict]:
    m = _BODY_RE.match(_norm(text))
    if not m:
        return None
    return {"state": _WORD_STATE[m["state"]],
            "counts": {"supporting": int(m["s"]), "challenging": int(m["c"]), "held": int(m["h"])},
            "counts_basis": "evidence_pack" if m["label"] == "Evidence pack" else "linked_events",
            "coverage_status": _WORD_COVERAGE.get(m["cov"], m["cov"])}


def _table_row(scenario, state_words, s, c, cov) -> Optional[dict]:
    st = _WORD_STATE.get(_norm(state_words))
    if st is None:
        return None
    try:
        s_, c_ = int(_norm(s)), int(_norm(c))
    except ValueError:
        return None
    return {"scenario": _norm(scenario), "state": st, "supporting": s_, "challenging": c_,
            "coverage_status": _WORD_COVERAGE.get(_norm(cov), _norm(cov))}


def _basis_of(text) -> Optional[str]:
    low = _norm(text).lower()
    pack, linked = "evidence pack" in low, "linked" in low
    if pack == linked:
        return None
    return "evidence_pack" if pack else "linked_events"


def _table_columns(head: list) -> Optional[dict]:
    low = [_norm(h).lower() for h in head]

    def find(pred):
        return next((i for i, h in enumerate(low) if pred(h)), None)
    cols = {"scenario": find(lambda h: h == "scenario"),
            "supporting": find(lambda h: "supporting" in h), "challenging": find(lambda h: "challenging" in h),
            "coverage": find(lambda h: "coverage" in h),
            "basis": next((i for i, h in enumerate(head) if _BASIS_HEAD.search(_norm(h))), None)}
    if None in (cols["scenario"], cols["supporting"], cols["challenging"], cols["coverage"]):
        return None
    hs, hc = _basis_of(head[cols["supporting"]]), _basis_of(head[cols["challenging"]])
    cols["head_basis"] = hs if hs == hc else None
    return cols


def _table_rows(head: list, rows: list, topic, where: str) -> list:
    cols = _table_columns(head)
    if cols is None:
        return []
    out = []
    for cells in rows:
        if len(cells) != len(head):
            continue
        state = next((c for c in cells if _norm(c) in _WORD_STATE), None)
        if state is None:
            continue
        r = _table_row(cells[cols["scenario"]], state, cells[cols["supporting"]], cells[cols["challenging"]],
                       cells[cols["coverage"]])
        if not r:
            continue
        basis = _basis_of(cells[cols["basis"]]) if cols["basis"] is not None else cols["head_basis"]
        out.append({**r, "topic": topic, "where": where, "basis": basis})
    return out


def extract_body(fmt: str, blob: bytes) -> list:
    """The per-scenario body rows of one rendered file, outside the register."""
    out = []
    if fmt == "md":
        topic, head, body_rows = None, None, []

        def flush():
            if head:
                out.extend(_table_rows(head, body_rows, topic, "scenario table"))
        for ln in blob.decode("utf-8").splitlines():
            st = ln.strip()
            if ln.startswith("## "):
                flush()
                head, body_rows = None, []
                topic = ln[3:].strip()
            if not (st.startswith("|") and st.endswith("|")):
                flush()
                head, body_rows = None, []
                continue
            cells = [x.strip().replace("\\|", "|") for x in re.split(r"(?<!\\)\|", st[1:-1])]
            if all(re.fullmatch(r":?-+:?", c) for c in cells if c):
                continue
            if head is None:
                head = cells
            else:
                body_rows.append(cells)
        flush()
    elif fmt == "docx":
        from docx import Document
        for t in Document(io.BytesIO(blob)).tables:
            if not t.rows:
                continue
            head = [c.text for c in t.rows[0].cells]
            out.extend(_table_rows(head, [[c.text for c in row.cells] for row in t.rows[1:]], None,
                                   "scenario table"))
    elif fmt == "html":
        m = re.search(r'<script type="application/json" id="data">(.*?)</script>', blob.decode("utf-8"), re.S)
        data = json.loads(m.group(1)) if m else {}
        for t in data.get("trends") or []:
            b = t.get("counts_basis")
            out.append({"topic": t.get("topic"), "scenario": _norm(t.get("scenario")), "where": "evidence grid",
                        "state": t.get("state"), "supporting": t.get("n_support"),
                        "challenging": t.get("n_challenge"), "coverage_status": t.get("coverage_status"),
                        "basis": b if b in ("evidence_pack", "linked_events") else None})
    elif fmt == "pptx":
        from pptx import Presentation
        for slide in Presentation(io.BytesIO(blob)).slides:
            paras = []
            for shape in slide.shapes:
                if getattr(shape, "has_text_frame", False) and shape.has_text_frame:
                    paras.extend("".join(r.text for r in p.runs) for p in shape.text_frame.paragraphs)
            notes = ""
            if slide.has_notes_slide:
                notes = slide.notes_slide.notes_text_frame.text or ""
            head = pub.parse_line(notes.splitlines()[0]) if notes.strip() else None
            for p in paras:
                b = _parse_body(p)
                if b and head:
                    out.append({"topic": head["topic"], "scenario": head["scenario"], "where": "evidence slide",
                                "state": b["state"], "supporting": b["counts"]["supporting"],
                                "challenging": b["counts"]["challenging"],
                                "coverage_status": b["coverage_status"], "basis": b["counts_basis"]})
                lm = _LIST_HEAD_RE.match(_norm(p))
                if lm and head:
                    out.append({"topic": head["topic"], "scenario": head["scenario"], "where": "evidence list",
                                "side": lm["side"].lower(), "n": int(lm["n"]), "label": _norm(p),
                                "basis": _basis_of(lm["mid"])})
                m = _ITEM_RE.match(_norm(p))
                if m:
                    out.append({"topic": m["topic"], "scenario": m["scenario"], "where": "headline findings",
                                "state": _WORD_STATE[m["state"]]})
    return out


def body_problems(snap: dict, fmt: str, rows: list) -> list:
    """Body rows that disagree with the register."""
    entries = (snap or {}).get("scenarios") or []
    linked = {_row_key(r.get("topic"), r.get("scenario")): r for r in (snap or {}).get("scenario_rows") or []}
    out = []
    for r in rows:
        cands = [e for e in entries if _key(e.get("scenario")) == _key(r.get("scenario"))
                 and (r.get("topic") is None or _key(e.get("topic")) == _key(r.get("topic")))]
        if not cands:
            out.append(f"{fmt}: {r.get('where')} names {r.get('topic') or '?'} / {r.get('scenario')}, "
                       "which is not in the publication")
            continue

        def basis_diff(e):
            if "basis" not in r:
                return []
            want = e.get("counts_basis")
            if r.get("basis") is None:
                return [f"its counts are not labelled by what they count; the register counts "
                        f"{_BASIS_WORDS.get(want, want)}"]
            if r.get("basis") != want:
                return [f"its counts are labelled as {_BASIS_WORDS.get(r['basis'])}, the register counts "
                        f"{_BASIS_WORDS.get(want, want)}"]
            return []

        def diffs(e):
            if r.get("where") == "evidence list":
                if r.get("basis") is None:
                    return [f"list header {r.get('label')!r} does not say whether it counts the evidence pack "
                            "or the linked events"]
                side = r.get("side")
                if r.get("basis") == "evidence_pack":
                    n = int((e.get("counts") or {}).get(side) or 0)
                else:
                    n = len((linked.get(_row_key(e.get("topic"), e.get("scenario"))) or {}).get(side) or [])
                return [] if r.get("n") == n else [
                    f"list header {r.get('label')!r} gives {r.get('n')}, but {_BASIS_WORDS.get(r.get('basis'))} "
                    f"hold {n} {side} items"]
            d = []
            if r.get("state") != e.get("state"):
                d.append(f"state is {r.get('state')!r}, the register says {e.get('state')!r}")
            c = e.get("counts") or {}
            for k in ("supporting", "challenging"):
                if k in r and r.get(k) != c.get(k):
                    d.append(f"{k} is {r.get(k)!r}, the register says {c.get(k)!r}")
            if "coverage_status" in r and r.get("coverage_status") != e.get("coverage_status"):
                d.append(f"coverage is {r.get('coverage_status')!r}, the register says {e.get('coverage_status')!r}")
            return d + basis_diff(e)
        best = min((diffs(e) for e in cands), key=len)
        out += [f"{fmt}: {r.get('where')} for {r.get('topic') or cands[0].get('topic')} / {r.get('scenario')}: {d}"
                for d in best]
    return out
