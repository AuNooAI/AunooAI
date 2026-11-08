#!/usr/bin/env bash
# Refresh the list of Tor exit addresses that the public forms check against.
#
# The market sites (market_contact.is_tor_exit) and the Cyberfuturists API read
# /home/orochford/tenants/_shared/tor_exits.txt, one address per line. Tor's own
# bulk exit list is the source. The file is replaced atomically and only when the
# download looks like a list (a few hundred addresses, nothing else), so a bad
# download leaves the previous list in place. Hourly from orochford's crontab.
set -euo pipefail
OUT="${TOR_EXITS_FILE:-/home/orochford/tenants/_shared/tor_exits.txt}"
TMP="$(mktemp "${OUT}.XXXXXX")"
trap 'rm -f "$TMP"' EXIT
curl -fsS --max-time 30 https://check.torproject.org/torbulkexitlist -o "$TMP"
n=$(grep -cE '^[0-9a-fA-F.:]+$' "$TMP" || true)
if [ "$n" -lt 200 ] || [ "$n" -ne "$(grep -c . "$TMP")" ]; then
  echo "$(date -Is) tor exit list rejected: $n addresses, $(grep -c . "$TMP") lines" >&2
  exit 1
fi
chmod 644 "$TMP"
mv -f "$TMP" "$OUT"
trap - EXIT
echo "$(date -Is) tor exit list: $n addresses"
