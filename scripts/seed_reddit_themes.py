#!/usr/bin/env python3
"""Create this site's Reddit theme groups (spec 6.13), switched off.

A theme is a keyword group whose ``subreddits`` lists the subreddits to read
and whose ``theme_market_id`` names the market the seeding detector checks it
against. Each theme gets its own topic, "Reddit Watch: <theme>", added to
app/config/config.json (copied from the market topic) when missing.

    .venv/bin/python scripts/seed_reddit_themes.py            # create, inactive
    .venv/bin/python scripts/seed_reddit_themes.py --activate # switch them on

The site is the tenant directory the script runs from. Needs mm_044.
Spec: docs/SPEC_reddit_seeding_detection.md, step 12.
"""
import argparse
import json
import os
import shutil
import sys
from datetime import datetime, timezone

sys.path.insert(0, os.getcwd())

from dotenv import load_dotenv  # noqa: E402

load_dotenv(".env")

from sqlalchemy import text  # noqa: E402

from app.database import get_database_instance  # noqa: E402

SECURITY = ["AskNetsec", "cybersecurity", "Information_Security", "Infosec", "netsec", "ciso",
            "sysadmin", "SecOpsDaily", "blueteamsec", "dfir", "opsec", "ComputerSecurity",
            "cybersecurity_help"]
AI = ["AI_Agents", "mcp", "LocalLLaMA"]

THEMES = {
    "bugfixing.aunoo.ai": {
        "market_id": 2,
        "themes": [
            ("AI SOC", SECURITY, ["AI SOC", "agentic SOC", "autonomous SOC", "AI SOC analyst",
                                  "SOC automation", "AI triage", "alert triage", "SOAR"]),
            ("AI security operations", SECURITY,
             ["AI security operations", "AI for security operations", "AI SecOps",
              "agentic security operations", "AI detection engineering", "AI threat hunting"]),
        ],
    },
    "aisecurity.aunoo.ai": {
        "market_id": 1,
        "themes": [
            ("AI security", SECURITY + AI,
             ["AI security", "LLM security", "prompt injection", "AI red team", "AI firewall",
              "AI guardrails", "model security", "shadow AI", "AI governance", "AI-SPM"]),
            ("Agentic security", SECURITY + AI,
             ["agentic security", "agent security", "AI agent security", "MCP security",
              "MCP server", "tool poisoning", "agent identity", "non-human identity"]),
        ],
    },
}


def _ensure_topic(name: str, like: str) -> bool:
    """Add a topic to config.json, copied from ``like``. Backs the file up
    first. Returns True when it was added."""
    path = os.path.join("app", "config", "config.json")
    with open(path) as fh:
        cfg = json.load(fh)
    topics = cfg.get("topics") or []
    if any(t.get("name") == name for t in topics):
        return False
    base = next((t for t in topics if t.get("name") == like), None)
    entry = dict(base) if base else {"sentiment": ["Positive", "Negative", "Neutral"]}
    entry["name"] = name
    entry["description"] = (f"Reddit posts about {name.split(': ', 1)[-1]} from named subreddits, "
                            "collected for the seeding detector and the market's social view.")
    topics.append(entry)
    cfg["topics"] = topics
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
    shutil.copy2(path, f"{path}.bak-reddit-themes-{stamp}")
    tmp = path + ".tmp"
    with open(tmp, "w") as fh:
        json.dump(cfg, fh, indent=2, ensure_ascii=False)
    os.replace(tmp, path)
    return True


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--activate", action="store_true")
    ap.add_argument("--site", default=os.path.basename(os.getcwd().rstrip("/")))
    args = ap.parse_args()
    spec = THEMES.get(args.site)
    if not spec:
        sys.exit(f"No themes defined for site {args.site}")

    conn = get_database_instance()._temp_get_connection()
    market = conn.execute(text("SELECT id, name, config FROM bw_markets WHERE id = :m"),
                          {"m": spec["market_id"]}).mappings().first()
    if not market:
        sys.exit(f"market {spec['market_id']} not found on {args.site}")
    from app.services.market_corpus import market_topic_name
    market_topic = market_topic_name(dict(market))

    for theme, subs, phrases in spec["themes"]:
        topic = f"Reddit Watch: {theme}"
        added = _ensure_topic(topic, market_topic)
        row = conn.execute(text("SELECT id, is_active FROM keyword_groups WHERE topic = :t "
                                "AND theme_market_id IS NOT NULL"), {"t": topic}).first()
        if row:
            gid = row[0]
            conn.execute(text("UPDATE keyword_groups SET subreddits = CAST(:s AS jsonb), "
                              "theme_market_id = :m WHERE id = :g"),
                         {"s": json.dumps(subs), "m": spec["market_id"], "g": gid})
        else:
            gid = conn.execute(text("""
                INSERT INTO keyword_groups
                    (name, topic, created_at, source, is_active, check_interval, interval_unit,
                     search_date_range, providers, social_platforms, auto_ingest_enabled,
                     subreddits, theme_market_id)
                VALUES (:n, :t, :now, 'social', false, 24, 3600, 7, '["xpoz"]', '["reddit"]',
                        true, CAST(:s AS jsonb), :m)
                RETURNING id
            """), {"n": f"Reddit Watch - {theme}", "t": topic,
                   "now": datetime.now(timezone.utc).isoformat(), "s": json.dumps(subs),
                   "m": spec["market_id"]}).scalar()
        have = {r[0].lower() for r in conn.execute(
            text("SELECT keyword FROM monitored_keywords WHERE group_id = :g"), {"g": gid})}
        for ph in phrases:
            if ph.lower() not in have:
                conn.execute(text("INSERT INTO monitored_keywords (group_id, keyword, created_at) "
                                  "VALUES (:g, :k, :now)"),
                             {"g": gid, "k": ph, "now": datetime.now(timezone.utc).isoformat()})
        if args.activate:
            conn.execute(text("UPDATE keyword_groups SET is_active = true, next_check_at = now() "
                              "WHERE id = :g"), {"g": gid})
        conn.commit()
        print(f"{args.site}: group {gid} '{topic}', {len(subs)} subreddits, {len(phrases)} phrases, "
              f"{'active' if args.activate else 'inactive'}{', topic added to config.json' if added else ''}")


if __name__ == "__main__":
    main()
