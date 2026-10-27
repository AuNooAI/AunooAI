#!/usr/bin/env python3
"""Measure the two Xpoz routes for collecting Reddit by theme (spec 6.14).

Route A: search_posts(query=<phrase>, subreddit=<name>), one call per phrase
per subreddit. Route B: get_subreddit_with_posts(<name>), one call per
subreddit, filtered locally. For r/cybersecurity, r/AskNetsec and
r/AI_Agents this runs B once and A with three phrases, and prints posts
returned, the time span they cover, posts passing the theme filter, and the
credits charged (read from the account balance before and after each call).
At most 12 calls, so at most about 24 credits.

    .venv/bin/python scripts/reddit_theme_route_probe.py

Spec: docs/SPEC_reddit_seeding_detection.md, step 11.
"""
import os
import sys
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.getcwd())

from dotenv import load_dotenv  # noqa: E402

load_dotenv(".env")

from app.collectors.xpoz_collector import XpozCollector, _FIELDS  # noqa: E402
from app.services import market_seeding as ms  # noqa: E402
from app.services import paid_call_guard, xpoz_budget  # noqa: E402

SUBREDDITS = ["cybersecurity", "AskNetsec", "AI_Agents"]
SECURITY_SUBS = ["AskNetsec", "cybersecurity", "Information_Security", "Infosec", "netsec",
                 "ciso", "sysadmin", "SecOpsDaily", "blueteamsec", "dfir", "opsec",
                 "ComputerSecurity", "cybersecurity_help"]
PHRASES = {  # three per subreddit for route A, from the theme lists in 6.13
    "cybersecurity": ["AI SOC", "prompt injection", "agentic security"],
    "AskNetsec": ["AI SOC", "prompt injection", "agentic security"],
    "AI_Agents": ["agent security", "prompt injection", "MCP security"],
}
ALL_PHRASES = ["AI SOC", "agentic SOC", "autonomous SOC", "AI SOC analyst", "SOC automation",
               "AI triage", "alert triage", "SOAR", "AI security operations",
               "AI for security operations", "AI SecOps", "agentic security operations",
               "AI detection engineering", "AI threat hunting", "AI security", "LLM security",
               "prompt injection", "AI red team", "AI firewall", "AI guardrails",
               "model security", "shadow AI", "AI governance", "AI-SPM", "agentic security",
               "agent security", "AI agent security", "MCP security", "MCP server",
               "tool poisoning", "agent identity", "non-human identity"]


def balance(client) -> int:
    d = client.account.get_account_details().model_dump()
    u = d.get("usage") or d
    return int(u.get("subscription_credits_remaining") or 0) + int(u.get("extra_credits_remaining") or 0)


def summarise(label, rows, sub):
    times = sorted(r["published_date"] for r in rows if r.get("published_date"))
    posts = [ms.Post(uri=r["url"], author="", subreddit=(r.get("social_meta") or {}).get("subreddit") or sub,
                     time=None, title=r.get("title") or "", body=r.get("summary") or "") for r in rows]
    subs = SECURITY_SUBS + ["AI_Agents", "mcp", "LocalLLaMA"]
    passing = sum(1 for p in posts if ms.theme_filter(p, subs, ALL_PHRASES, []))
    span = ""
    if times:
        t0 = datetime.fromisoformat(times[0].replace("Z", "+00:00"))
        t1 = datetime.fromisoformat(times[-1].replace("Z", "+00:00"))
        span = f"{times[0][:16]} to {times[-1][:16]} ({(t1 - t0).total_seconds() / 3600:.0f} h)"
    return f"{label}: {len(rows)} posts, {passing} pass the theme filter, {span}"


def main() -> None:
    from xpoz import XpozClient
    col = XpozCollector(platforms=["reddit"])
    if paid_call_guard.refuse("xpoz", col.api_key):
        sys.exit("Xpoz is paused by the shared guard; not probing.")
    client = XpozClient(col.api_key, check_update=False)
    end = datetime.now(timezone.utc)
    start = end - timedelta(days=1)
    total = 0
    try:
        for sub in SUBREDDITS:
            b0 = balance(client)
            res = client.reddit.get_subreddit_with_posts(sub, post_fields=_FIELDS["reddit"])
            b1 = balance(client)
            xpoz_budget.record("reddit", max(b0 - b1, 0))
            rows = [r for r in (col._map_reddit(p, "probe") for p in (res.posts or [])) if r]
            total += b0 - b1
            print(summarise(f"r/{sub} route B", rows, sub), f"| {b0 - b1} credits")
            pag = res.posts_pagination
            if pag is not None:
                print(f"    pagination: {pag.model_dump() if hasattr(pag, 'model_dump') else pag}")
            for phrase in PHRASES[sub]:
                b0 = balance(client)
                r = client.reddit.search_posts(phrase, subreddit=sub, fields=_FIELDS["reddit"],
                                               start_date=start.strftime("%Y-%m-%d"),
                                               end_date=end.strftime("%Y-%m-%d"), limit=100)
                b1 = balance(client)
                xpoz_budget.record("reddit", max(b0 - b1, 0))
                rows = [x for x in (col._map_reddit(p, "probe") for p in (r.data or [])) if x]
                total += b0 - b1
                print("   ", summarise(f"route A '{phrase}'", rows, sub), f"| {b0 - b1} credits")
    finally:
        client.close()
    print(f"Total credits: {total}")


if __name__ == "__main__":
    main()
