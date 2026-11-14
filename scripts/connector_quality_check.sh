#!/bin/bash
# connector_quality_check.sh — nightly check of what feed customers read.
#
# Exists because on 13 Nov 2026 a customer found five faults in the aisocnews
# connector before we did: every get_market_vendors answer cut off for a
# month, the same funding round listed twice with the wrong date, a home
# security drone counted as market coverage. Nothing was watching the output.
#
# Two checks, both rules with a right answer (no rates, no baselines):
#
#   A. scripts/timeline_invariants.py   stored timeline events: none dated
#      after the articles it cites, none recorded twice, none citing an
#      article outside the market's scope.
#   B. scripts/mcp_connector_test.py --in-process   every connector tool, run
#      as the vendor test account and as admin: answers whole and parseable,
#      counts match the database, other brands and topics refused. No keys,
#      no paid calls, nothing written.
#
# A failure sends one email and one Discord message with the counts; the
# details stay in the log. Runs once a day after the timeline job (02:30).
#
# Tracked at scripts/connector_quality_check.sh; deployed to /home/orochford/bin/.
# KEEP THOSE TWO IN SYNC.

TENANT_DIR=/home/orochford/tenants/bugfixing.aunoo.ai
SITES="bugfixing ctem aisecurity"
LOG=/var/log/aunoo-connector-quality.log
ALERT_TO="oliver.rochford@gmail.com"
RESEND_ENV=/home/orochford/tenants/wileytest.aunoo.ai/.env
RESEND_KEY=$(grep '^RESEND_API_KEY=' "$RESEND_ENV" 2>/dev/null | cut -d= -f2-)
RESEND_FROM=$(grep '^RESEND_FROM_EMAIL=' "$RESEND_ENV" 2>/dev/null | cut -d= -f2-)
DRY_RUN=0; [ "$1" = "--dry-run" ] && DRY_RUN=1

ts() { date '+%Y-%m-%d %H:%M:%S'; }
. /home/orochford/bin/discord_notify.sh

send_email() {
    local subject="$1" body="$2"
    if [ "$DRY_RUN" = 1 ]; then
        echo "$(ts) DRY RUN, would send: $subject" >> "$LOG"; printf '%s\n%s\n' "$subject" "$body"; return 0
    fi
    discord_notify "$subject" "$body" "$LOG"
    [ -z "$RESEND_KEY" ] && { echo "$(ts) ERROR: no RESEND_API_KEY in $RESEND_ENV" >> "$LOG"; return 1; }
    local payload
    payload=$(python3 - "$RESEND_FROM" "$ALERT_TO" "$subject" "$body" <<'PYEOF'
import json, sys
print(json.dumps({"from": sys.argv[1], "to": [sys.argv[2]], "subject": sys.argv[3], "text": sys.argv[4]}))
PYEOF
)
    curl -s -m 30 -X POST https://api.resend.com/emails -H "Authorization: Bearer $RESEND_KEY" \
        -H "Content-Type: application/json" -d "$payload" >> "$LOG" 2>&1
    echo >> "$LOG"
}

cd "$TENANT_DIR" || exit 2
echo "$(ts) ---- connector quality check" >> "$LOG"

# Check A runs on every site that has a market; check B is written against
# the AI SOC market's names and runs on bugfixing only.
A_RC=0; A_OUT=""
for site in $SITES; do
    dir=/home/orochford/tenants/$site.aunoo.ai
    out=$(cd "$dir" && PYTHONPATH=. timeout 600 .venv/bin/python scripts/timeline_invariants.py --days 2 2>&1 | grep -E "^(ok|FAIL)|^      ")
    echo "[$site]" >> "$LOG"; echo "$out" >> "$LOG"
    # Judged on the output: a pipeline's exit status inside $(...) is grep's.
    if ! echo "$out" | grep -q "^ok" || echo "$out" | grep -q "^FAIL"; then
        A_RC=1
        fails=$(echo "$out" | grep "^FAIL" | sed 's/^FAIL //' | tr '\n' ';' | sed 's/;$//')
        A_OUT="$A_OUT$site: ${fails:-the check did not run}
"
    fi
done

B_ALL=$(PYTHONPATH=. timeout 1500 .venv/bin/python scripts/mcp_connector_test.py --in-process 2>&1)
B_RC=$?
B_OUT=$(echo "$B_ALL" | sed -n '/=== SUMMARY/,$p')
echo "$B_OUT" >> "$LOG"
[ -z "$B_OUT" ] && echo "$B_ALL" | tail -15 >> "$LOG"

if [ "$A_RC" = 0 ] && [ "$B_RC" = 0 ]; then
    echo "$(ts) all checks passed" >> "$LOG"
    exit 0
fi

# Counts only: the log has the events and the calls by name.
A_LINE=$(echo "$A_OUT" | tr '\n' ' ')
B_LINE=$(echo "$B_OUT" | grep "^TOTAL" | sed 's/  */ /g')
[ "$B_RC" != 0 ] && [ -z "$B_LINE" ] && B_LINE="the test did not finish (exit $B_RC)"
send_email "[aunoo] market data quality check failed" \
"Stored timeline events: ${A_LINE:-all rules hold}
Connector tools: ${B_LINE:-all passed}
Time: $(ts)
Details: $LOG
Run by hand: cd $TENANT_DIR && bash scripts/connector_quality_check.sh --dry-run"
exit 1
