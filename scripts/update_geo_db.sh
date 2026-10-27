#!/usr/bin/env bash
# Fetch this month's DB-IP Lite country and ASN databases into /var/lib/aunoo-geo
# for scripts/visitor_networks.py (Readers tab regions, automated traffic, work
# networks). DB-IP publishes on the 1st; until then last month's file is used.
# Licence CC BY 4.0: reports credit "IP geolocation by DB-IP".
# Root cron: 30 3 2 * *  (the 2nd of each month).
set -euo pipefail
DIR="${AUNOO_GEO_DIR:-/var/lib/aunoo-geo}"
mkdir -p "$DIR"
for kind in country asn; do
  for month in "$(date +%Y-%m)" "$(date -d '-1 month' +%Y-%m)"; do
    tmp="$DIR/.dbip-$kind.mmdb.gz"
    if curl -sfL -A "aunoo-geo/1.0" -o "$tmp" "https://download.db-ip.com/free/dbip-$kind-lite-$month.mmdb.gz"; then
      gunzip -c "$tmp" > "$DIR/.dbip-$kind-lite.mmdb.new"
      mv "$DIR/.dbip-$kind-lite.mmdb.new" "$DIR/dbip-$kind-lite.mmdb"
      rm -f "$tmp"
      echo "$(date -Is) $kind $month ok"
      break
    fi
  done
done
chmod 644 "$DIR"/*.mmdb
