#!/usr/bin/env bash
# Compile input.css into app/services/market_cf_assets/site.css. Run after changing market_cf.py classes or tokens.
set -euo pipefail
cd "$(dirname "$0")"
export PATH="${NODE22_BIN:-/home/orochford/sites/cyberfuturists/.tools/node22/bin}:$PATH"
[ -d node_modules ] || npm ci --no-audit --no-fund 2>/dev/null || npm install --no-audit --no-fund
npx tailwindcss -i ./input.css -o ../../app/services/market_cf_assets/site.css --minify
wc -c ../../app/services/market_cf_assets/site.css
