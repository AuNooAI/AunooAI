#!/usr/bin/env python3
"""Validate a saved Wiley candidate before it can be used for delivery.

This check is offline: it makes no model, database or email call.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path


def snapshot_problems(snap: dict, *, expected_scenarios=29, expected_topics=6) -> list:
    rows = snap.get("scenarios") or []
    problems = []
    keys = [(r.get("topic"), r.get("scenario")) for r in rows]
    if len(keys) != expected_scenarios or len(set(keys)) != len(keys):
        problems.append(f"expected {expected_scenarios} unique scenarios, found {len(keys)}")
    topics = {t for t, _ in keys if t}
    if len(topics) != expected_topics:
        problems.append(f"expected {expected_topics} topics, found {len(topics)}")
    for row in rows:
        if row.get("state") not in ("ready", "qualified"):
            problems.append(f"{row.get('topic')} / {row.get('scenario')}: "
                            f"assessment is {row.get('state') or 'missing'}")
    return problems


def report_problems(report: dict, root: Path) -> list:
    root = Path(root).resolve()
    problems = snapshot_problems(report)
    if not report.get("publication_hash"):
        problems.append("no publication hash")
    for flag in ("full", "updates"):
        release = (report.get("releases") or {}).get(flag) or {}
        if not release.get("manifest_hash"):
            problems.append(f"{flag}: no release manifest hash")
        problems.extend(f"{flag}: {x}" for x in release.get("problems") or [])
        for fmt in ("pptx", "html", "docx", "md", "audit"):
            item = (release.get("files") or {}).get(fmt) or {}
            path = root / str(item.get("path") or "")
            try:
                resolved = path.resolve()
                if not resolved.is_relative_to(root):
                    raise ValueError("file is outside the release directory")
                data = resolved.read_bytes()
            except (OSError, ValueError) as exc:
                problems.append(f"{flag}/{fmt}: cannot read candidate ({exc})")
                continue
            if not data or len(data) != item.get("bytes"):
                problems.append(f"{flag}/{fmt}: byte count differs from manifest")
            if hashlib.sha256(data).hexdigest() != item.get("sha256"):
                problems.append(f"{flag}/{fmt}: content hash differs from manifest")
    return problems


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path)
    parser.add_argument("--root", type=Path, default=Path.cwd())
    args = parser.parse_args()
    problems = report_problems(json.loads(args.report.read_text()), args.root)
    for problem in problems:
        print("STOP:", problem)
    if not problems:
        print("RELEASE VALIDATED: both candidates match their recorded file hashes")
    return bool(problems)


if __name__ == "__main__":
    raise SystemExit(main())
