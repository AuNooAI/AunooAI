#!/usr/bin/env python3
"""Create the single-call prices of 10 Nov 2026 ($250 for 30 minutes, $400 for 60) in the Stripe account the
market sites share, once; print the ids to put in each site's .env as STRIPE_PRICE_INQUIRY_30 / _60.

    .venv/bin/python scripts/stripe_inquiry_prices.py          # dry run: what exists, what would be created
    .venv/bin/python scripts/stripe_inquiry_prices.py --apply

Reads STRIPE_SECRET_KEY from this site's .env. Lookup keys mkt-inquiry-30-250 / mkt-inquiry-60-400, so a
re-run finds them. The old $400 / $700 prices are left active for the env files that still name them.
"""
import argparse, os, sys
from pathlib import Path

import stripe
from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parents[1] / ".env")
PRICES = {30: 25000, 60: 40000}


def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--apply", action="store_true"); a = ap.parse_args()
    key = os.getenv("STRIPE_SECRET_KEY")
    if not key:
        sys.exit("STRIPE_SECRET_KEY is not in .env")
    stripe.api_key = key
    for minutes, cents in PRICES.items():
        lookup = f"mkt-inquiry-{minutes}-{cents // 100}"
        found = stripe.Price.list(lookup_keys=[lookup], active=True, limit=1).data
        if found:
            print(f"{minutes} min: {found[0].id} (${cents // 100}) exists -> STRIPE_PRICE_INQUIRY_{minutes}={found[0].id}")
            continue
        if not a.apply:
            print(f"{minutes} min: would create a ${cents // 100} one-off price ({lookup})"); continue
        products = stripe.Product.search(query=f"metadata['app']:'market-inquiry' AND metadata['minutes']:'{minutes}'").data
        product = products[0] if products else stripe.Product.create(
            name=f"Analyst inquiry, {minutes} minutes",
            description=("One question about one vendor." if minutes == 30 else "A question that spans the market."),
            metadata={"app": "market-inquiry", "minutes": str(minutes)})
        p = stripe.Price.create(product=product.id, unit_amount=cents, currency="usd", lookup_key=lookup,
                                nickname=f"Analyst inquiry {minutes} min, ${cents // 100}")
        print(f"{minutes} min: created {p.id} (${cents // 100}) -> STRIPE_PRICE_INQUIRY_{minutes}={p.id}")
    print("applied" if a.apply else "dry run: nothing created")


if __name__ == "__main__":
    main()
