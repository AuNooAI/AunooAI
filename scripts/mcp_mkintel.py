"""Vendor MCP-only accounts (MKIntelUser) from the shell.

The normal way to make one is cyberfuturists.com/admin, Subscriptions, Grant
access, plan "Vendor intelligence". This script is for the operator on the
site itself: the same account and grant, with the one-time password printed.
A scope change made here reaches the running site within seconds (its grant
cache); changes from the admin page apply at once.

Usage (from the tenant root, with its venv):
    scripts/mcp_mkintel.py create --email cto@vendor.example --market "AI in the SOC" \\
        --vendor "7AI" --competitor "Dropzone AI" --competitor "Prophet Security" [--max-competitors 5]
    scripts/mcp_mkintel.py scope  --email ... [--market M] --competitor A --competitor B [--max-competitors N]
    scripts/mcp_mkintel.py scope  --email ... --no-competitors
    scripts/mcp_mkintel.py show   [--email ...]
    scripts/mcp_mkintel.py reissue --email ...        # new password; keys and connected apps revoked
    scripts/mcp_mkintel.py revoke  --email ...        # account deactivated
    scripts/mcp_mkintel.py vendors --market "AI in the SOC"
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from dotenv import load_dotenv  # noqa: E402

load_dotenv()


def _print_signin(info: dict, password: str | None) -> None:
    print(f"Account:   {info['username']}")
    if password:
        print(f"Password:  {password}   (shown once; the account can change it at {info['connector_page']})")
    print(f"Sign in:   {info['login_url']}")
    print(f"MCP URL:   {info['mcp_url']}")
    print("Claude: Settings > Connectors > Add custom connector > paste the MCP URL, sign in, Allow.")


def cmd_create(a):
    from app.mcp_access import mkintel
    user, password = mkintel.ensure_account(a.email)
    g = mkintel.set_grant(user["username"], market=a.market, own_brand=a.vendor, competitors=a.competitor or [],
                          max_competitors=a.max_competitors, created_by="cli")
    print(f"Grant: market {g['market_name']}, vendor {g['own_brand_name']}, "
          f"competitors {', '.join(g['competitor_names']) or '-'} (max {g['max_competitors']})")
    _print_signin(mkintel.connect_info(user["username"]), password)
    return 0


def cmd_scope(a):
    from app.mcp_access import mkintel, store
    rows = store.list_grants(a.email)
    if not rows:
        print("no grant for that account", file=sys.stderr)
        return 2
    # The grant being changed: the one for --market when given, else the newest.
    g0 = rows[0]
    if a.market:
        from app.mcp_access import grants as _grants
        conn = _grants._conn()
        try:
            mid, _ = _grants.resolve_market(conn, a.market)
        finally:
            conn.close()
        g0 = next((r for r in rows if int(r["market_id"]) == mid), {"market_id": mid, "own_brand_id": None,
                                                                   "competitor_ids": [], "max_competitors": None})
    competitors = [] if a.no_competitors else (a.competitor if a.competitor is not None else g0["competitor_ids"])
    g = mkintel.set_grant(a.email.lower(), market=a.market or g0["market_id"],
                          own_brand=a.vendor or g0["own_brand_id"],
                          competitors=competitors,
                          max_competitors=a.max_competitors if a.max_competitors is not None else g0["max_competitors"],
                          created_by="cli")
    print(f"Grant: market {g['market_name']}, vendor {g['own_brand_name']}, "
          f"competitors {', '.join(g['competitor_names']) or '-'} (max {g['max_competitors']})")
    return 0


def cmd_show(a):
    from app.mcp_access import mkintel, store
    rows = store.list_grants(a.email)
    use = mkintel.usage([r["username"] for r in rows])
    for r in rows:
        u = use.get(r["username"], {})
        print(f"#{r['id']} {r['username']}  {'active' if u.get('active') else 'inactive'}  "
              f"market={r['market_name']}  vendor={r.get('own_brand_name')}  "
              f"competitors={', '.join(r.get('competitor_names') or []) or '-'} (max {r['max_competitors']})  "
              f"calls30d={u.get('mcp_calls_30d', 0)}  last={u.get('mcp_last_used_at') or '-'}  ref={r.get('cf_ref') or '-'}")
    if not rows:
        print("no vendor accounts")
    return 0


def cmd_reissue(a):
    from app.mcp_access import mkintel
    password = mkintel.reissue(a.email.lower())
    _print_signin(mkintel.connect_info(a.email.lower()), password)
    return 0


def cmd_revoke(a):
    from app.mcp_access import mkintel
    mkintel.set_active(a.email.lower(), False)
    print(f"{a.email.lower()} deactivated; keys and connected apps revoked")
    return 0


def cmd_vendors(a):
    from app.mcp_access import grants
    conn = grants._conn()
    try:
        mid, name = grants.resolve_market(conn, a.market)
        for i, n in sorted(grants.market_vendor_ids(conn, mid).items(), key=lambda kv: kv[1].lower()):
            print(f"{i:5d}  {n}")
    finally:
        conn.close()
    return 0


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("create"); c.add_argument("--email", required=True); c.add_argument("--market", required=True)
    c.add_argument("--vendor", required=True); c.add_argument("--competitor", action="append")
    c.add_argument("--max-competitors", type=int); c.set_defaults(fn=cmd_create)
    c = sub.add_parser("scope"); c.add_argument("--email", required=True); c.add_argument("--market")
    c.add_argument("--vendor"); c.add_argument("--competitor", action="append")
    c.add_argument("--no-competitors", action="store_true", help="drop every competitor")
    c.add_argument("--max-competitors", type=int); c.set_defaults(fn=cmd_scope)
    c = sub.add_parser("show"); c.add_argument("--email"); c.set_defaults(fn=cmd_show)
    c = sub.add_parser("reissue"); c.add_argument("--email", required=True); c.set_defaults(fn=cmd_reissue)
    c = sub.add_parser("revoke"); c.add_argument("--email", required=True); c.set_defaults(fn=cmd_revoke)
    c = sub.add_parser("vendors"); c.add_argument("--market", required=True); c.set_defaults(fn=cmd_vendors)
    a = p.parse_args(argv)
    try:
        return a.fn(a)
    except ValueError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
