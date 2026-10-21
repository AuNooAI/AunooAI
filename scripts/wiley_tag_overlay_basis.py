#!/usr/bin/env python
"""Tag the current Wiley overlay baselines with their provenance.

The 29 ``consensus_pct`` values in the six live deck overlays were written on
21 Sep 2026 at 22:37. The only live assessments then had evidence_count=0,
so the overlay prompt's "estimate when absent" rule applied and every value
is an AI estimate. The deck printed them as "N% of sources framed this as
likely". This script records what they are: ``basis_kind='model_estimate'``
with a provenance note citing the empty assessments. It keeps the values.

Dry run by default: it prints what it would change and writes nothing.
``--apply`` writes each changed overlay in place, after copying the original
to ``<file>.pre-basis-tag-<stamp>`` with the same permissions.

``--db NAME`` looks up, read-only through ``sudo -u postgres psql``, the
latest completed live assessment per topic at or before the overlay's write
time, so the note names its id and evidence count. Without it the note
cites the 21 Sep assessments generally.

A value is tagged ``model_estimate`` only when the lookup finds the topic's
assessment at the write time and its evidence_count is 0: then nothing was
measured and the prompt's estimate rule must have applied. When the lookup
finds no assessment, finds one with evidence, or is not run (no ``--db``),
the origin cannot be traced: the value is tagged ``unavailable`` with
``basis_provenance='unknown'``, so no renderer prints it as a share of
sources. The value itself is always kept, for audit.

A deck scenario that already has a ``basis_kind`` is left alone, as is one
with no ``consensus_pct``.

The overlays' write time comes from ``--written-at`` (default
2026-09-21T22:37:00+02:00, from the plan), not from the file mtime: a later
touch of a file would otherwise cite the wrong date and a later assessment.
The script warns when a file's mtime differs from it by more than an hour.

    .venv/bin/python scripts/wiley_tag_overlay_basis.py --dir data/wiley_horizons --db wileytest
    .venv/bin/python scripts/wiley_tag_overlay_basis.py --dir data/wiley_horizons --db wileytest --apply
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

DEFAULT_DIR = Path(__file__).resolve().parents[1] / "data" / "wiley_horizons"
# When the six live overlays were written (plan, stage 1).
DEFAULT_WRITTEN_AT = "2026-09-21T22:37:00+02:00"


def _psql_assessment(db: str, topic: str, before_iso: str) -> Optional[dict]:
    """Latest completed live assessment for ``topic`` at or before ``before_iso``. SELECT only."""
    sql = ("SELECT id, assessed_at, evidence_count FROM forecast_assessments "
           "WHERE topic = :'t' AND mode = 'live' AND status = 'completed' "
           "AND assessed_at <= :'b'::timestamptz ORDER BY assessed_at DESC LIMIT 1")
    cmd = ["sudo", "-n", "-u", "postgres", "psql", "-d", db, "-At", "-F", "|",
           "-v", f"t={topic}", "-v", f"b={before_iso}"]
    try:
        out = subprocess.run(cmd, input=sql, capture_output=True, text=True, timeout=30)
    except Exception as e:
        print(f"  ! assessment lookup failed for {topic}: {e}", file=sys.stderr)
        return None
    line = (out.stdout or "").strip().splitlines()
    if out.returncode != 0 or not line:
        if out.stderr.strip():
            print(f"  ! assessment lookup for {topic}: {out.stderr.strip()}", file=sys.stderr)
        return None
    aid, at, n = (line[0].split("|") + ["", "", ""])[:3]
    return {"id": aid, "assessed_at": at, "evidence_count": int(n) if n.strip().isdigit() else None}


def traced_estimate(assessment: Optional[dict]) -> bool:
    """True when the lookup found an assessment with evidence_count 0."""
    return bool(assessment) and assessment.get("evidence_count") == 0


def tag_overlay(overlay: dict, *, written_at: str, assessment: Optional[dict],
                looked_up: bool = True) -> list:
    """Tag every untagged baseline in ``overlay`` (mutated). Returns the
    changes as ``(key, name, pct, basis_kind)``."""
    estimate = traced_estimate(assessment)
    if estimate:
        kind = "model_estimate"
        note = (f"AI estimate written into the overlay on {written_at[:10]}, when the latest live "
                f"assessment ({assessment['id']}, {assessment['assessed_at'][:16]}) had evidence_count=0; "
                "the prompt's 'estimate when absent' rule applied. Not a measured share of sources.")
    else:
        kind = "unavailable"
        if not looked_up:
            why = "no database was given to look up the assessment it was based on"
        elif not assessment:
            why = "no live assessment was found at or before that time"
        else:
            why = (f"the latest live assessment ({assessment.get('id')}) had "
                   f"evidence_count={assessment.get('evidence_count')}, so the value may or may not be an estimate")
        note = (f"Value written into the overlay on {written_at[:10]}; its origin could not be traced "
                f"({why}). Kept for audit; not a measured share of sources and not shown as one.")
    changes = []
    for key, s in (overlay.get("deck_scenarios") or {}).items():
        if not isinstance(s, dict) or s.get("basis_kind") or s.get("consensus_pct") is None:
            continue
        s.update({
            "basis_kind": kind,
            "basis_provenance": "model_estimate" if estimate else "unknown",
            "basis_as_of": written_at[:10],
            "basis_source_assessment_id": (assessment or {}).get("id"),
            "basis_numerator": None,
            "basis_denominator": None,
            "basis_note": note,
        })
        changes.append((key, s.get("deck_scenario_name"), s.get("consensus_pct"), kind))
    return changes


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--dir", default=str(DEFAULT_DIR), help="overlay directory")
    ap.add_argument("--db", default=None, help="database to read the assessments from (SELECT only)")
    ap.add_argument("--apply", action="store_true", help="write the changes (default: dry run)")
    ap.add_argument("--written-at", default=DEFAULT_WRITTEN_AT,
                    help=f"when the overlays were written, ISO 8601 with offset (default {DEFAULT_WRITTEN_AT})")
    args = ap.parse_args(argv)

    d = Path(args.dir)
    files = sorted(d.glob("*_deck_overlay.json"))
    if not files:
        print(f"no *_deck_overlay.json in {d}")
        return 1
    try:
        written = datetime.fromisoformat(args.written_at)
    except ValueError:
        print(f"--written-at is not an ISO 8601 time: {args.written_at}", file=sys.stderr)
        return 2
    if written.tzinfo is None:
        print("--written-at needs a UTC offset, e.g. +02:00", file=sys.stderr)
        return 2
    written_at = written.astimezone(timezone.utc).isoformat()
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    total = 0
    for f in files:
        overlay = json.loads(f.read_text(encoding="utf-8"))
        st = f.stat()
        mtime = datetime.fromtimestamp(st.st_mtime, timezone.utc)
        if abs((mtime - written).total_seconds()) > 3600:
            print(f"  ! {f.name}: file modified {mtime.isoformat()}, not at --written-at {written_at}; "
                  "the note uses --written-at", file=sys.stderr)
        assessment = _psql_assessment(args.db, overlay.get("topic") or "", written_at) if args.db else None
        changes = tag_overlay(overlay, written_at=written_at, assessment=assessment,
                              looked_up=bool(args.db))
        total += len(changes)
        print(f"{f.name}: {len(changes)} to tag"
              + (f" (assessment {assessment['id']}, evidence_count={assessment.get('evidence_count')})"
                 if assessment else ""))
        for key, name, pct, kind in changes:
            print(f"  {key}: {name} — {pct}% → {kind}")
        if args.apply and changes:
            backup = f.with_name(f"{f.name}.pre-basis-tag-{stamp}")
            shutil.copy2(f, backup)
            tmp = f.with_name(f".{f.name}.tmp")
            tmp.write_text(json.dumps(overlay, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
            os.chmod(tmp, st.st_mode & 0o777)
            try:
                os.chown(tmp, st.st_uid, st.st_gid)  # keep the tree's owner
            except PermissionError:
                pass
            os.replace(tmp, f)
            print(f"  wrote {f.name} (backup {backup.name})")
    print(f"{'tagged' if args.apply else 'would tag'} {total} baselines in {len(files)} overlays"
          + ("" if args.apply else " (dry run; pass --apply to write)"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
