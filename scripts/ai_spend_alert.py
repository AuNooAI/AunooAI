#!/usr/bin/env python3
"""Alert when a site's AI spend today runs well above its normal day.

Nothing capped total AI spend per site per day. Every monolith site logs each
model call's cost in ``llm_usage_log.cost_usd``, so this reads them all and
compares today's spend so far (UTC) with the site's usual day: the median of
the previous 14 days. A site is flagged when today passes
``max(AI_SPEND_FLOOR_USD, AI_SPEND_FACTOR x median)``, by default
max($5, 3 x median). In the week to 26 Oct 2026 most sites spent under $2 a
day, bugfixing $4 to $20 and wileytest $7 to $101 (Wiley runs, which have their
own budget), so one fixed number would be too loose for the small sites or
would fire every day on the large ones.

It alerts and never blocks: stopping a site's model calls would stop its
collection and reports. Each site is reported once a UTC day (state in
AI_SPEND_STATE_DIR), by email (Resend) and in the ops Discord channel.

Runs hourly from /etc/cron.d/aunoo-ai-spend as root:
    /usr/bin/python3 scripts/ai_spend_alert.py [--dry-run]
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import re
import statistics
import subprocess
import urllib.request
from datetime import datetime, timezone

TENANTS = "/home/orochford/tenants"
SAAS_ENV = f"{TENANTS}/saas.aunoo.ai/.env"
DISCORD_WEBHOOK_FILE = "/opt/monitoring/secrets/discord_webhook_url"
STATE_DIR = os.getenv("AI_SPEND_STATE_DIR") or "/var/tmp/ai_spend_alert_state"
ALERT_TO = os.getenv("AI_SPEND_ALERT_TO") or "oliver.rochford@gmail.com"
FLOOR = float(os.getenv("AI_SPEND_FLOOR_USD") or 5)
FACTOR = float(os.getenv("AI_SPEND_FACTOR") or 3)

TODAY_SQL = ("SELECT COALESCE(SUM(cost_usd), 0) FROM llm_usage_log "
             "WHERE created_at >= (now() AT TIME ZONE 'UTC')::date::timestamp AT TIME ZONE 'UTC'")
DAYS_SQL = ("SELECT COALESCE(json_agg(c), '[]') FROM (SELECT SUM(cost_usd) AS c FROM llm_usage_log "
            "WHERE created_at >= ((now() AT TIME ZONE 'UTC')::date - 14)::timestamp AT TIME ZONE 'UTC' "
            "AND created_at < (now() AT TIME ZONE 'UTC')::date::timestamp AT TIME ZONE 'UTC' "
            "GROUP BY (created_at AT TIME ZONE 'UTC')::date) d")


def _env_value(path: str, name: str) -> str | None:
    try:
        with open(path, errors="replace") as fh:
            for line in fh:
                m = re.match(rf"\s*{name}\s*=\s*\"?([^\"\n]*)\"?\s*$", line)
                if m:
                    return m.group(1).strip()
    except OSError:
        return None
    return None


def running_sites() -> list[tuple[str, str]]:
    """(site, database) for every monolith site whose service is running."""
    out = []
    for d in sorted(glob.glob(f"{TENANTS}/*.aunoo.ai")):
        site = os.path.basename(d)
        if site == "saas.aunoo.ai" or not os.path.isfile(f"{d}/app/main.py"):
            continue
        active = subprocess.run(["systemctl", "is-active", f"{site}.service"],
                                capture_output=True, text=True).stdout.strip()
        db = _env_value(f"{d}/.env", "DB_NAME")
        if active == "active" and db:
            out.append((site, db))
    return out


def _psql(db: str, sql: str) -> str:
    r = subprocess.run(["sudo", "-u", "postgres", "psql", "-d", db, "-tAc", sql],
                       capture_output=True, text=True, timeout=60)
    if r.returncode != 0:
        raise RuntimeError(r.stderr.strip()[:200])
    return r.stdout.strip()


def spend(db: str) -> tuple[float, list[float]]:
    return float(_psql(db, TODAY_SQL) or 0), [float(x) for x in json.loads(_psql(db, DAYS_SQL) or "[]")]


def _post(url: str, payload: dict, headers: dict | None = None) -> None:
    req = urllib.request.Request(
        url, data=json.dumps(payload).encode(),
        # Cloudflare in front of Resend refuses a request with no User-Agent.
        headers={"Content-Type": "application/json", "User-Agent": "aunoo-ai-spend/1.0", **(headers or {})})
    urllib.request.urlopen(req, timeout=30).close()


def alert(subject: str, body: str, dry_run: bool) -> None:
    print(f"ALERT: {subject}\n{body}")
    if dry_run:
        return
    key = _env_value(SAAS_ENV, "RESEND_API_KEY")
    if key:
        try:
            _post("https://api.resend.com/emails",
                  {"from": _env_value(SAAS_ENV, "RESEND_FROM_EMAIL") or "noreply@aunoo.ai", "to": [ALERT_TO],
                   "subject": subject, "text": body},
                  {"Authorization": f"Bearer {key}"})
        except Exception as exc:  # noqa: BLE001
            print(f"email failed: {exc}")
    try:
        with open(DISCORD_WEBHOOK_FILE) as fh:
            _post(fh.read().strip(), {"content": f"**{subject}**\n{body[:1500]}", "allowed_mentions": {"parse": []}})
    except Exception as exc:  # noqa: BLE001
        print(f"discord failed: {exc}")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true", help="print, send nothing, remember nothing")
    ap.add_argument("--show", action="store_true", help="print every site's numbers")
    args = ap.parse_args()

    now = datetime.now(timezone.utc)
    day = now.date().isoformat()
    os.makedirs(STATE_DIR, exist_ok=True)
    for site, db in running_sites():
        try:
            today, days = spend(db)
        except Exception as exc:  # noqa: BLE001
            if args.show:
                print(f"{site}: skipped ({exc})")
            continue
        usual = statistics.median(days) if days else 0.0
        limit = max(FLOOR, FACTOR * usual)
        if args.show:
            print(f"{site}: today ${today:.2f}, usual ${usual:.2f}, alert above ${limit:.2f}")
        flag = os.path.join(STATE_DIR, f"{site}.{day}")
        if today <= limit or os.path.exists(flag):
            continue
        alert(f"AI spend high on {site}: ${today:.2f} so far today",
              f"{site} has spent ${today:.2f} on AI calls since 00:00 UTC ({now:%H:%M} UTC now). "
              f"Its usual day is ${usual:.2f} (median of the last {len(days)} days), and this alert fires above "
              f"${limit:.2f}.\nNothing was stopped. To see where it went:\n"
              f"  sudo -u postgres psql -d {db} -c \"SELECT model, count(*), round(sum(cost_usd)::numeric, 2) "
              f"FROM llm_usage_log WHERE created_at >= now()::date GROUP BY 1 ORDER BY 3 DESC LIMIT 10\"",
              args.dry_run)
        if not args.dry_run:
            open(flag, "w").close()
    for old in glob.glob(os.path.join(STATE_DIR, "*.*")):
        if not old.endswith(day) and os.path.getmtime(old) < now.timestamp() - 7 * 86400:
            os.remove(old)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
