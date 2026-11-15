#!/usr/bin/env python
"""Test of the MCP connector as a customer's account uses it. Read-only.

Two ways to run it, from the tenant directory:

  After a deploy, over the public HTTPS endpoint, speaking JSON-RPC as a client
  does (protocol, sign-in, every tool, grant enforcement, admin). Needs two
  one-day keys, minted with scripts/mcp_keys.py and revoked afterwards:

      VENDOR_KEY=... ADMIN_KEY=... PYTHONPATH=. .venv/bin/python scripts/mcp_connector_test.py

  Every night, in-process, with no keys and no paid calls (web search, model
  calls). It runs the same dispatcher the endpoint runs, with the vendor
  account's stored grant, and writes nothing to the call log:

      PYTHONPATH=. .venv/bin/python scripts/mcp_connector_test.py --in-process

Exit 0 when every check passes, 1 otherwise. The last lines list the failures.

Written 13 Nov 2026, after a customer found faults in the feed that we had
not: every get_market_vendors answer cut off for a month, nine tools refusing
the market's own name, excluded vendors listed. Each check here is one of
those, or the rule that would have caught it.
"""
import json, os, sys, time, urllib.request, urllib.error, logging
logging.disable(logging.CRITICAL)
from sqlalchemy import text
from app.database import get_database_instance
from app.mcp_access import tools as T, grants as G

BASE = os.environ.get("MCP_BASE_URL", "https://bugfixing.aunoo.ai")
IN_PROCESS = "--in-process" in sys.argv
VK, AK = ("vendor", "admin") if IN_PROCESS else (os.environ["VENDOR_KEY"], os.environ.get("ADMIN_KEY"))
#: Calls that cost money (a model or a paid search). Skipped in the nightly run.
PAID = {"semantic_search_and_analyze", "follow_up_query", "enhanced_database_search", "search_news",
        "google_web_search", "get_trust_signals", "judge_articles", "typed_judgment", "check_page",
        "check_sources", "suggest_tool"}
VENDOR_USER = "oliver.rochford@cyberfuturists.com"
MT = "Market Monitoring SOC Automation"
results = []   # (group, name, ok, detail)

def http(method, path, body=None, key=None, raw=None, headers=None):
    h = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream",
         "User-Agent": "connector-test/1.0"}
    if key: h["Authorization"] = f"Bearer {key}"
    h.update(headers or {})
    data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
    req = urllib.request.Request(BASE + path, data=data, headers=h, method=method)
    t0 = time.monotonic()
    try:
        r = urllib.request.urlopen(req, timeout=200)
        return r.status, dict(r.headers), r.read().decode(), time.monotonic() - t0
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers), e.read().decode(), time.monotonic() - t0

def rpc(method, params=None, key=VK, rid=1):
    st, hd, txt, dt = http("POST", "/mcp", {"jsonrpc": "2.0", "id": rid, "method": method, "params": params or {}}, key)
    try: d = json.loads(txt)
    except ValueError: d = {"_raw": txt[:300]}
    return st, d, dt, len(txt)

_CTX = {}
def _in_process(name, args, key):
    """The same dispatch the endpoint runs, without HTTP or the call log."""
    import asyncio
    from app.mcp_access import dispatcher
    from app.mcp_access.auth import McpAuthContext
    from app.mcp_access.errors import McpError
    async def _noop(*a, **k): return None
    dispatcher.record_tool_call = _noop
    if key not in _CTX:
        gr = G.load_for_user(VENDOR_USER, "MKIntelUser") if key == "vendor" else G.EVERYTHING
        _CTX[key] = McpAuthContext(username=VENDOR_USER if key == "vendor" else "admin",
                                   role="MKIntelUser" if key == "vendor" else "admin",
                                   auth_kind="api_key", grants=gr)
    t0 = time.monotonic()
    try:
        payload = asyncio.run(dispatcher.dispatch(_CTX[key], tool_name=name, arguments=args or {}))
    except McpError as e:
        return False, None, None, time.monotonic() - t0, 0, str(e)[:260]
    txt = json.dumps(payload, default=str, ensure_ascii=False)
    data = payload.get("data")
    if isinstance(data, dict) and data.get("__mcp_content__"):
        return True, {"__blocks__": True}, {"truncated": False}, time.monotonic() - t0, len(txt), ""
    env = json.loads(txt)
    return True, env.get("data"), env, time.monotonic() - t0, len(txt.encode()), ""


def call(name, args=None, key=VK):
    """(ok, data, envelope, seconds, bytes, error text)"""
    if IN_PROCESS:
        return _in_process(name, args, key)
    st, d, dt, n = rpc("tools/call", {"name": name, "arguments": args or {}}, key)
    res = d.get("result") or {}
    if d.get("error") or res.get("isError") or st != 200:
        return False, None, None, dt, n, json.dumps(d.get("error") or res.get("content") or d)[:260]
    blocks = res.get("content") or []
    if blocks and blocks[0].get("type") != "text":
        return True, {"__blocks__": [b.get("type") for b in blocks]}, {"truncated": False}, dt, n, ""
    try: env = json.loads(blocks[0]["text"])
    except Exception as e: return False, None, None, dt, n, f"result text is not JSON: {e}"
    # Size is the result itself, as the cap counts it. The HTTP body is larger
    # only because the result travels as an escaped string inside JSON-RPC.
    return True, env.get("data"), env, dt, len(blocks[0]["text"].encode("utf-8")), ""

def rec(group, name, ok, detail=""):
    results.append((group, name, bool(ok), detail))
    print(f"{'PASS' if ok else 'FAIL'}  [{group}] {name}" + (f" :: {detail}" if detail else ""), flush=True)

def good(group, name, args=None, key=VK, check=None, allow_trim=False):
    """A call that must succeed, come back whole and parseable, and pass `check`."""
    if IN_PROCESS and name in PAID:
        return None
    ok, data, env, dt, n, err = call(name, args, key)
    label = f"{name} {json.dumps(args or {}, ensure_ascii=False)[:90]}"
    if not ok: rec(group, label, False, err); return None
    if isinstance(data, str): rec(group, label, False, f"cut-off text, {n//1024} KB"); return None
    if env.get("truncated") and not allow_trim:
        rec(group, label, False, f"shortened: {json.dumps(env.get('omitted'))[:160]}"); return data
    cap = T.TOOLS[name].max_bytes if name in T.TOOLS else 10**9
    if n > cap + 4096: rec(group, label, False, f"{n} bytes over the {cap} cap"); return data
    spec_t = T.TOOLS[name].timeout if name in T.TOOLS else 999
    note = f"{n//1024} KB, {dt:.1f}s"
    if dt > 0.8 * spec_t: note += f" (CLOSE TO THE {spec_t:.0f}s TIMEOUT)"
    if check:
        try:
            msg = check(data)
        except Exception as e:
            msg = f"check crashed: {type(e).__name__}: {e}"
        if msg: rec(group, label, False, msg); return data
    rec(group, label, True, note + (" (shortened, as allowed)" if env.get("truncated") else ""))
    return data

def refused(group, name, args=None, key=VK, why=""):
    ok, data, env, dt, n, err = call(name, args, key)
    label = f"refuses {name} {json.dumps(args or {}, ensure_ascii=False)[:90]}"
    rec(group, label, not ok, ("" if not ok else "RETURNED DATA: " + json.dumps(data, default=str)[:160]))

def q(sql, **p):
    # A connection per query: the run takes minutes, and a connection left
    # idle inside a transaction that long is closed by the server.
    c = get_database_instance()._temp_get_connection()
    try:
        return c.execute(text(sql), p).fetchall()
    finally:
        c.close()
g = G.load_for_user(VENDOR_USER, "MKIntelUser")
granted_brands = set(g.brand_names); granted_topics = {t.lower() for t in g.topics}

# ───────────────────────── 1. protocol and authentication ─────────────────
vtools = {}
if IN_PROCESS:
    vtools = {t.name: {} for t in T.available_tools(g)}
else:
    st, hd, txt, _ = http("POST", "/mcp", {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
    rec("protocol", "no key is refused with 401 and a WWW-Authenticate header", st == 401 and any(k.lower() == "www-authenticate" for k in hd), f"status {st}")
    st, hd, txt, _ = http("POST", "/mcp", {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, key="aunoo_not_a_real_key_0000000000000000")
    rec("protocol", "an unknown key is refused with 401", st == 401, f"status {st}")
    st, d, _, _ = rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}})
    r = d.get("result") or {}
    rec("protocol", "initialize answers with a version, server name and instructions", st == 200 and r.get("protocolVersion") and r.get("serverInfo", {}).get("name") and "list_capabilities" in (r.get("instructions") or ""), f"{r.get('protocolVersion')} {r.get('serverInfo')}")
    rec("protocol", "vendor instructions say the account reads one market", "one market" in (r.get("instructions") or ""))
    st, d, _, _ = rpc("ping"); rec("protocol", "ping", st == 200 and d.get("result") == {})
    st, hd, txt, _ = http("POST", "/mcp", {"jsonrpc": "2.0", "method": "notifications/initialized"}, VK)
    rec("protocol", "a notification (no id) gets 202 and no body", st == 202 and not txt.strip(), f"status {st}")
    st, hd, txt, _ = http("GET", "/mcp", key=VK); rec("protocol", "GET /mcp says 405", st == 405, f"status {st}")
    st, hd, txt, _ = http("POST", "/mcp", raw=b"{not json", key=VK); rec("protocol", "broken JSON gets 400 parse error", st == 400 and "-32700" in txt, f"status {st}")
    st, d, _, _ = rpc("resources/list"); rec("protocol", "an unknown method gets a method-not-found error", st == 404 and (d.get("error") or {}).get("code") == -32601, f"status {st}")
    for path, need in (("/.well-known/oauth-protected-resource", "authorization_servers"), ("/.well-known/oauth-authorization-server", "token_endpoint")):
        st, hd, txt, _ = http("GET", path)
        try: body = json.loads(txt)
        except ValueError: body = {}
        rec("protocol", f"OAuth discovery {path}", st == 200 and need in body, f"status {st}; {need}={str(body.get(need))[:80]}")
    st, d, _, _ = rpc("tools/list"); vtools = {t["name"]: t for t in (d.get("result") or {}).get("tools", [])}
    site_wide = {n for n, s in T.TOOLS.items() if s.site_wide}
    rec("protocol", "vendor tool list has no site-wide tools", vtools and not (set(vtools) & site_wide), f"{len(vtools)} tools")
    bad_schema = [n for n, t in vtools.items() if (t.get("inputSchema") or {}).get("type") != "object" or not t.get("description")]
    rec("protocol", "every listed tool has a description and an object schema", not bad_schema, str(bad_schema))
    if AK:
        st, d, _, _ = rpc("tools/list", key=AK); atools = {t["name"] for t in (d.get("result") or {}).get("tools", [])}
        rec("protocol", "admin tool list includes the site-wide tools", site_wide & atools == {n for n in site_wide if n in atools} and len(atools) > len(vtools), f"{len(atools)} tools")
    st, d, _, _ = rpc("prompts/list"); prompts = (d.get("result") or {}).get("prompts", [])
    rec("protocol", "prompts/list", st == 200 and len(prompts) >= 5, f"{len(prompts)} prompts")
    for p in prompts:
        args = {a["name"]: {"topic": "AI in the SOC", "brand": "7AI", "query": "agentic SOC", "keywords": "agentic SOC", "days_back": "30", "roles": "practitioner"}.get(a["name"], "x") for a in p.get("arguments", [])}
        st, d, _, _ = rpc("prompts/get", {"name": p["name"], "arguments": args})
        msgs = (d.get("result") or {}).get("messages") or []
        rec("protocol", f"prompt {p['name']} renders", st == 200 and msgs and len(json.dumps(msgs)) > 200, f"status {st}, {len(json.dumps(msgs))} chars")

# ───────────────────────── 2. vendor account: every tool ──────────────────
V = "vendor"
caps = good(V, "list_capabilities", check=lambda d: None if set(d["tools"]) == set(vtools) and {t.lower() for t in d["topics"]} <= granted_topics else f"tools or topics differ from the grant: topics {d['topics']}")
good(V, "list_markets", check=lambda d: None if [m.get("id") for m in (d["markets"]["markets"] if isinstance(d["markets"], dict) else d["markets"])] == [2] else f"markets: {json.dumps(d['markets'])[:150]}")
good(V, "list_brands", check=lambda d: None if {b.get("display_name") or b.get("name") for b in d["brands"]} == granted_brands else f"brands {[b.get('display_name') for b in d['brands']]} vs grant {granted_brands}")
good(V, "list_timelines", check=lambda d: None if all((x["kind"] == "brand" and x["name"] in granted_brands) or x["name"].lower() in granted_topics for x in d["timelines"]) and any(x.get("market") == "AI in the SOC" for x in d["timelines"]) else f"timelines: {[(x['name'], x.get('market')) for x in d['timelines']]}")

n_listed = q("SELECT count(*) FROM bw_market_brands mb JOIN bw_brands b ON b.id=mb.brand_id WHERE mb.market_id=2 AND mb.role<>'excluded'")[0][0]
def vend(d):
    if d["vendor_count"] != len(d["vendors"]): return f"vendor_count {d['vendor_count']} but {len(d['vendors'])} rows"
    if len(d["vendors"]) != n_listed: return f"{len(d['vendors'])} vendors returned, database has {n_listed} not excluded"
    miss = [v for v in d["vendors"] if not v.get("vendor") or not v.get("market_status")]
    if miss: return f"{len(miss)} rows without a name or status"
    if any("baseline" in v for v in d["vendors"]): return "summary rows still carry the full baseline"
vd = good(V, "get_market_vendors", {"market": "AI in the SOC"}, check=vend)
good(V, "get_market_vendors", {}, check=vend)
good(V, "get_market_vendors", {"market_id": "2", "role": "vendor"}, check=lambda d: None if d["vendors"] and all(v.get("role") == "vendor" for v in d["vendors"]) else "role filter not applied")
good(V, "get_market_vendors", {"vendor": "7AI"}, check=lambda d: None if len(d["vendors"]) == 1 and d["vendors"][0].get("brand_id") == 112 and "baseline" in d["vendors"][0] else "not the full 7AI record")
good(V, "get_market_vendors", {"detail": "true"}, allow_trim=True, check=lambda d: None if d["vendors"] and "baseline" in d["vendors"][0] else "detail rows lack the baseline")
refused(V, "get_market_vendors", {"vendor": "No Such Vendor Ltd"})
refused(V, "get_market_vendors", {"role": "bogus"})
good(V, "get_market_analysis", {}, check=lambda d: None if set(d["analyses"]) == {"formation", "signal_noise", "funding", "hiring", "share_of_voice"} and not any(isinstance(v, dict) and v.get("error") for v in d["analyses"].values()) and "collection_changes" in d and not (isinstance(d["collection_changes"], dict) and d["collection_changes"].get("error")) else f"analyses: {[(k, (v or {}).get('error')) for k, v in d['analyses'].items()]}")
for nm in ("formation", "signal_noise", "funding", "hiring", "share_of_voice"):
    good(V, "get_market_analysis", {"name": nm, "days": "30"}, check=lambda d, nm=nm: None if list(d["analyses"]) == [nm] and not d["analyses"][nm].get("error") and "shortened" not in d else f"{nm}: {str(d['analyses'][nm].get('error'))[:120]} shortened={d.get('shortened')}")
refused(V, "get_market_analysis", {"name": "bogus"})
n_rated = None
def hor(d):
    if not d.get("rated"): return "no rated vendors"
    if any("inputs" in r for r in d["rated"]): return "rows still carry inputs"
    names = [r.get("vendor") for r in d["rated"]]
    if len(set(names)) != len(names): return "a vendor is rated twice"
    inc = (d.get("with_incumbents") or {}).get("incumbents")
    if inc is None: return "with_incumbents.incumbents missing"
    if {r.get("vendor") for r in inc} & set(names): return "an incumbent is also in rated"
hd_ = good(V, "get_market_horizon", {}, check=hor)
if hd_ and hd_.get("rated"):
    one = hd_["rated"][0]["vendor"]
    good(V, "get_market_horizon", {"vendor": one}, check=lambda d: None if d["vendor"].get("vendor") == one and d["vendor"].get("inputs") else "one-vendor answer lacks inputs")
    inc = ((hd_.get("with_incumbents") or {}).get("incumbents") or [{}])[0].get("vendor")
    if inc: good(V, "get_market_horizon", {"vendor": inc}, check=lambda d: None if d.get("is_incumbent") is True else "incumbent not marked")
refused(V, "get_market_horizon", {"vendor": "No Such Vendor Ltd"})
good(V, "get_market_top_voices", {}, check=lambda d: None if d["voices"] and all(v.get("author") and v.get("platform") for v in d["voices"]) else "voices rows incomplete")
good(V, "get_market_top_voices", {"limit": "5", "days": "30"}, check=lambda d: None if 0 < len(d["voices"]) <= 10 else f"{len(d['voices'])} voices for limit 5")
# A customer's account gets approved briefings only; a draft is an admin's to check.
bl = good(V, "get_market_briefings", {"market": "AI in the SOC", "limit": "50"}, check=lambda d: None if d.get("briefings") and all(b.get("status") == "approved" for b in d["briefings"]) else f"unapproved briefings served to a customer account: {[(b.get('id'), b.get('status')) for b in d.get('briefings') or [] if b.get('status') != 'approved'][:5]}")
drafts = q("SELECT id FROM bw_market_briefings WHERE market_id=2 AND status<>'approved' ORDER BY id DESC LIMIT 3")
for (did,) in drafts:
    refused(V, "get_market_briefings", {"briefing_id": did})
ok_b = q("SELECT id FROM bw_market_briefings WHERE market_id=2 AND status='approved' ORDER BY id DESC LIMIT 1")
if ok_b: good(V, "get_market_briefings", {"briefing_id": str(ok_b[0][0])}, check=lambda d: None if d["briefing"].get("status") == "approved" and "note" not in d["briefing"] else "approved briefing wrong")
other = q("SELECT id FROM bw_market_briefings WHERE market_id<>2 LIMIT 1")
if other: refused(V, "get_market_briefings", {"briefing_id": other[0][0]})
good(V, "get_vendor_benchmark", {}, check=lambda d: None if d.get("vendor_id") == 112 and d.get("metrics") else f"default vendor is {d.get('vendor')}")
good(V, "get_vendor_benchmark", {"vendor": "Dropzone AI", "days": "90"}, check=lambda d: None if d.get("vendor") == "Dropzone AI" else "wrong vendor")

def wc(since=None):
    def _c(d):
        if d["scope"]["name"] != MT: return f"scope is {d['scope']}"
        s = d["window"]["since"]
        if since and s != since: return f"window starts {s}, asked {since}"
        late = [e["title"][:40] for e in d["new"] if e["event_date"] < s]
        if late: return f"'new' holds events dated before the window: {late[:2]}"
        early = [e["title"][:40] for e in d["ongoing"] if e["event_date"] >= s]
        if early: return f"'ongoing' holds events dated inside the window: {early[:2]}"
        ids = [e["id"] for e in d["new"] + d["ongoing"]]
        if len(ids) != len(set(ids)): return "an event is in both lists"
        for e in d["new"] + d["ongoing"]:
            if not e.get("title") or not e.get("event_date"): return f"an event has no title or date: {str(e)[:80]}"
            if e.get("source") not in ("market_record", "timeline"): return f"a market event names no source: {e['title'][:50]}"
            if e["source"] == "timeline" and "first_recorded" not in e: return "a timeline event lacks first_recorded"
            if e.get("about_collection"): return f"a count of our own collection is listed as a market event: {e['title'][:50]}"
        if d.get("market") != "AI in the SOC": return f"market is {d.get('market')!r}"
        if not any(e["source"] == "market_record" for e in d["new"]): return "no event from the market record"
        from app.services.timeline_same_event import same_event
        titles = [e["title"] for e in d["new"] + d["ongoing"]]
        twice = [(a[:40], b[:40]) for i, a in enumerate(titles) for b in titles[i + 1:] if same_event(a, b)]
        if twice: return f"the same event is listed twice: {twice[:2]}"
        if any(e.get("event_date") for e in d.get("undated") or []): return "an undated event carries a date"
        if "how_to_read" not in d: return "how_to_read missing"
    return _c
base = good(V, "what_changed", {}, check=wc())
for alias in ("AI in the SOC", "ai-in-the-soc", "SOC Automation", "market monitoring soc automation", "Market Monitoring AI in the SOC"):
    good(V, "what_changed", {"topic": alias}, check=lambda d: wc()(d) or (None if base and [e["id"] for e in d["new"]] == [e["id"] for e in base["new"]] else "different events than the default call"))
good(V, "what_changed", {"topic": "AI in the SOC", "since": "2026-11-01", "limit": "60"}, check=wc("2026-11-01"))
good(V, "what_changed", {"topic": "AI in the SOC", "days": "30", "limit": "3"}, check=lambda d: None if len(d["new"]) <= 3 and d["limit_reached"] else f"{len(d['new'])} events for limit 3")
good(V, "what_changed", {"topic": "AI in the SOC", "include_articles": "true"}, check=lambda d: None if d.get("articles") else "no article details")
good(V, "what_changed", {"brand": "7AI", "days": "30"}, check=lambda d: None if d["scope"] == {"kind": "brand", "name": "7AI"} else str(d["scope"]))
good(V, "what_changed", {"brand_id": "92"}, check=lambda d: None if d["scope"]["name"] == "Dropzone AI" else str(d["scope"]))
good(V, "what_changed", {"topic": "Brand Monitoring 7ai"}, check=lambda d: None if d["scope"]["kind"] == "brand" else str(d["scope"]))
refused(V, "what_changed", {"topic": "AI in the SOC", "since": "last tuesday"})
refused(V, "what_changed", {"topic": "AI in the SOC", "days": "0"})
def tl(d):
    s = d["window"]["since"]
    if any(e["event_date"] < s for e in d["events"]): return "events before the window"
    if not d.get("state"): return "no state summary"
    if not d["weekly"]: return "no weekly rollups"
good(V, "get_timeline", {"topic": "AI in the SOC"}, check=tl)
good(V, "get_timeline", {"topic": "AI in the SOC", "days": "14", "limit": "5", "include_articles": "true"}, check=lambda d: None if len(d["events"]) <= 5 and "articles" in d else "limit or articles ignored")
good(V, "get_timeline", {"brand": "7AI"}, check=lambda d: None if d["scope"]["name"] == "7AI" else str(d["scope"]))
def arts(expect_n=None):
    def _c(d):
        rows = d["articles"]
        if not rows: return "no articles"
        if expect_n and len(rows) != expect_n: return f"{len(rows)} articles, asked {expect_n}"
        wrong = {r.get("topic") for r in rows if (r.get("topic") or "").lower() not in granted_topics}
        if wrong: return f"articles from topics outside the grant: {wrong}"
        low = [r for r in rows if isinstance(r.get("topic_alignment_score"), (int, float)) and r["topic_alignment_score"] < 0.4]
        if low: return f"{len(low)} articles under the 0.4 relevance floor"
        if any(v in (None, "", []) for r in rows for v in r.values()): return "rows still carry empty fields"
        if not all(r.get("uri") and r.get("title") for r in rows): return "rows lack uri or title"
    return _c
# Fifty articles usually fit the response limit. When the newest ones include
# long translated posts sent with their original text, the list comes back a
# row or two short and says so (48 of 50 on 15 Nov 2026). That is the tool
# working, as with get_social_posts below.
good(V, "get_topic_articles", {}, allow_trim=True, check=arts())
good(V, "get_topic_articles", {"topic": "AI in the SOC", "limit": "5"}, check=arts(5))
good(V, "get_topic_articles", {"topic": "AI in the SOC", "limit": "20", "days_back": "3"}, check=arts())
good(V, "get_topic_articles", {"topic": "Brand Monitoring 7ai", "limit": "10"}, allow_trim=True)
for b in ("7AI", "Dropzone AI", "Prophet Security"):
    good(V, "get_brand_stats", {"brand": b, "days_back": "30"}, check=lambda d, b=b: None if d.get("brand") == b and d.get("stats") else f"brand is {d.get('brand')}")
    good(V, "get_brand_articles", {"brand": b, "per_page": "10"}, check=lambda d, b=b: None if d.get("brand") == b and "articles" in d else f"brand is {d.get('brand')}")
    good(V, "get_social_posts", {"brand": b, "days_back": "30"}, allow_trim=True, check=lambda d, b=b: None if d.get("brand") == b else f"brand is {d.get('brand')}")
good(V, "get_brand_stats", {}, check=lambda d: None if d.get("brand_id") == 112 else f"default brand is {d.get('brand')}")
good(V, "get_brand_stats", {"brand_id": "174"}, check=lambda d: None if d.get("brand") == "Prophet Security" else str(d.get("brand")))
good(V, "get_brand_perception", {"days_back": "30"}, check=lambda d: None if {b.get("brand") or b.get("display_name") or b.get("name") for b in d["brands"]} <= granted_brands else f"brands: {json.dumps(d['brands'])[:200]}")
good(V, "get_brand_voices", {"brand": "7AI", "with_digest": "false"})
good(V, "get_brand_voices", {"brand": "7AI"})
def alerts(d):
    ids = {e.get("brand_id") for e in d.get("events", [])}
    names = {e.get("brand") or e.get("brand_name") for e in d.get("events", [])} - {None}
    if ids - {None} - set(g.brand_ids): return f"alerts for brands outside the grant: ids {ids - set(g.brand_ids)}"
    if names - granted_brands: return f"alerts for brands outside the grant: {names - granted_brands}"
    if d.get("events") and ids == {None} and not names: return "alert rows name no brand, cannot tell whose they are: keys " + str(list(d["events"][0])[:12])
good(V, "get_brand_alerts", {}, check=alerts)
# Posts carry their full text, and 100 of them for a busy topic is more than
# the response limit (139 KB against 96 KB on 15 Nov 2026), so this list may
# come back shortened with the count it left out. That is the tool working.
good(V, "get_social_posts", {}, allow_trim=True, check=lambda d: None if (d.get("topic") or "").lower() in granted_topics else f"topic {d.get('topic')}")
good(V, "get_social_posts", {"topic": "AI in the SOC", "platform": "reddit", "limit": "10"}, check=lambda d: None if len(d["posts"]) <= 10 and all(p.get("platform") == "reddit" for p in d["posts"]) else "platform or limit ignored")
good(V, "get_app_ratings", {"brand": "7AI"}); good(V, "get_app_reviews", {"brand": "7AI"})
ents = good(V, "list_entities", {}, check=lambda d: None if {e.get("name") for e in d["entities"]} <= granted_brands else f"entities: {[e.get('name') for e in d['entities']]}")
good(V, "list_entities", {"market": "AI in the SOC", "query": "drop"}, check=lambda d: None if [e.get("name") for e in d["entities"]] == ["Dropzone AI"] else str([e.get("name") for e in d["entities"]]))
good(V, "get_entity", {"entity": "7AI"}, check=lambda d: None if d.get("name") == "7AI" and d.get("profile") else "profile missing")
if ents and ents["entities"]:
    e0 = ents["entities"][0]; eid = e0.get("entity_id") or e0.get("id")
    good(V, "get_entity", {"entity_id": str(eid), "days_back": "30", "event_limit": "5"}, check=lambda d: None if len(d.get("events") or []) <= 5 else "event_limit ignored")
good(V, "get_consensus", {}, check=lambda d: None if d.get("topic") == MT and d.get("has_consensus") else f"topic {d.get('topic')} has_consensus {d.get('has_consensus')}")
good(V, "get_consensus", {"topic": "AI in the SOC", "include_articles": "false"}, check=lambda d: None if "article_list" not in d or not d["article_list"] else "article_list still included")
good(V, "get_horizons", {"topic": "AI in the SOC"}, check=lambda d: None if d.get("has_horizons") and d.get("scenarios") else "no scenarios")
good(V, "render_horizons_chart", {"topic": "AI in the SOC"})
good(V, "analyze_sentiment_trends", {"topic": "AI in the SOC"}, check=lambda d: None if d.get("topic") == MT and d.get("total_articles", 0) > 0 else f"{d.get('topic')} {d.get('total_articles')}")
cats = good(V, "get_article_categories", {"topic": "AI in the SOC"}, check=lambda d: None if d.get("category_distribution") else "no categories")
if cats:
    c0 = max(cats["category_distribution"], key=cats["category_distribution"].get)
    good(V, "search_articles_by_categories", {"categories": c0, "topic": "AI in the SOC", "limit": "10"}, check=lambda d: None if d.get("articles") and all((r.get("category") or c0) == c0 for r in d["articles"]) else f"no articles or wrong category for {c0!r}")
def in_grant(d):
    rows = d.get("articles") or []
    wrong = {r.get("topic") for r in rows if r.get("topic") and r["topic"].lower() not in granted_topics}
    if wrong: return f"LEAK: articles from topics outside the grant: {sorted(wrong)[:5]}"
    if not rows: return "no articles"
good(V, "search_articles_by_keywords", {"keywords": "agentic SOC"}, check=in_grant)
good(V, "search_articles_by_keywords", {"keywords": "Torq,funding", "topic": "AI in the SOC", "limit": "10"}, check=in_grant)
good(V, "enhanced_database_search", {"query": "AI SOC funding rounds"}, check=in_grant)
good(V, "semantic_search_and_analyze", {"query": "which vendors raised money this month", "limit": "15"}, check=in_grant)
good(V, "follow_up_query", {"original_query": "AI SOC funding", "follow_up": "which was the largest round?", "topic": "AI in the SOC"})
for pb in ("consensus_outliers", "future_horizons", "voices_report", "brand_briefing", "topic_briefing", "deep_dive", "keyword_scan"):
    good(V, "get_playbook", {"name": pb, "arguments": {"topic": "AI in the SOC", "brand": "7AI", "query": "agentic SOC", "keywords": "agentic SOC"}})
refused(V, "get_playbook", {"name": "no_such_playbook"})
good(V, "suggest_tool", {"request": "what changed in the AI SOC market this week"}, check=lambda d: None if d.get("suggested") and d["suggested"] in vtools else f"suggested {d.get('suggested')!r}, which this account cannot call")
good(V, "check_ai_tells", {"text": "This is a pivotal moment that underscores the evolving landscape of security operations."}, check=lambda d: None if d.get("tell_count", 0) >= 1 else "no tells found")

# ───────────────────────── 3. vendor account: what it must NOT get ────────
D = "grant"
site_wide = {n for n, sp in T.TOOLS.items() if sp.site_wide}
torq = 49826
for name, args in [
    ("what_changed", {"brand": "Torq"}), ("what_changed", {"brand_id": torq}), ("get_timeline", {"brand": "CrowdStrike"}),
    ("what_changed", {"topic": "Geopolitical Hotspots"}), ("get_timeline", {"topic": "Brand Monitoring Torq"}),
    ("what_changed", {"topic": "EV Battery Cells"}), ("what_changed", {"topic": "Market Monitoring EV Battery Cells"}),
    ("get_topic_articles", {"topic": "AI and Machine Learning"}), ("get_topic_articles", {"topic": "Torq - Brand Watch"}),
    ("get_brand_stats", {"brand": "Torq"}), ("get_brand_stats", {"brand_id": torq}), ("get_brand_articles", {"brand": "Torq"}),
    ("get_brand_voices", {"brand": "Torq", "with_digest": "false"}), ("get_social_posts", {"brand": "Torq"}),
    ("get_social_posts", {"topic": "Brand Monitoring Torq"}), ("get_app_reviews", {"brand": "Torq"}), ("get_app_ratings", {"brand_id": torq}),
    ("get_entity", {"entity": "CrowdStrike"}), ("get_entity", {"entity": "Torq"}),
    ("get_market_vendors", {"market": "EV Battery Cells"}), ("get_market_vendors", {"market_id": 1830}),
    ("get_market_analysis", {"market_id": 1830}), ("get_market_horizon", {"market": "ev-battery-cells"}),
    ("get_market_top_voices", {"market_id": 1830}), ("get_market_briefings", {"market_id": 1830}),
    ("get_vendor_benchmark", {"market_id": 1830}), ("list_entities", {"market": "EV Battery Cells"}),
    ("get_consensus", {"topic": "Geopolitical Hotspots"}), ("get_horizons", {"topic": "AI and Machine Learning"}),
    ("render_horizons_chart", {"topic": "Geopolitical Hotspots"}), ("analyze_sentiment_trends", {"topic": "Geopolitical Hotspots"}),
    ("get_article_categories", {"topic": "AI and Machine Learning"}),
    ("search_articles_by_keywords", {"keywords": "Trump", "topic": "Trump Administration Tracker"}),
    ("search_articles_by_categories", {"categories": "AI", "topic": "AI and Machine Learning"}),
    ("enhanced_database_search", {"query": "Iran", "topic": "Geopolitical Hotspots"}),
    ("semantic_search_and_analyze", {"query": "Iran", "topic": "Geopolitical Hotspots"}),
    ("follow_up_query", {"original_query": "x", "follow_up": "y", "topic": "Geopolitical Hotspots"}),
    ("no_such_tool", {}), ("get_playbook", {}), ("search_articles_by_keywords", {}),
    ("get_topic_articles", {"limit": "many"}),
] + [(n, {"query": "AI SOC", "url": "https://example.com", "uri": "https://example.com", "citations": [], "article_uris": ["x"], "question": "q", "state": "s", "questions": {}}) for n in sorted(site_wide)]:
    refused(D, name, args)
# A vendor outside the grant, through the market tools that take a vendor name: report what comes back.
for name, args in [("get_vendor_benchmark", {"vendor": "Torq"}), ("get_market_vendors", {"vendor": "Torq"}), ("get_market_horizon", {"vendor": "Exaforce"})]:
    ok, data, env, dt, n, err = call(name, args)
    rec(D, f"NOTE {name} {args}: a competitor outside the grant is {'RETURNED' if ok else 'refused'}", True, "market-level tool; see report")
def leak_scan(name, args):
    if IN_PROCESS and name in PAID: return
    ok, data, env, dt, n, err = call(name, args)
    if not ok: rec(D, f"scan {name}", False, err); return
    hay = json.dumps(data, default=str)
    outside = [t for (t,) in q("SELECT DISTINCT topic FROM keyword_groups WHERE is_active") if t.lower() not in granted_topics and f'"topic": "{t}"' in hay]
    rec(D, f"{name} {json.dumps(args)[:60]} returns no rows filed under other topics", not outside, str(outside[:4]))
for name, args in [("search_articles_by_keywords", {"keywords": "Iran"}), ("search_articles_by_keywords", {"keywords": "battery"}),
                   ("enhanced_database_search", {"query": "Strait of Hormuz"}), ("semantic_search_and_analyze", {"query": "EV battery cell makers"}),
                   ("get_topic_articles", {}), ("get_social_posts", {})]:
    leak_scan(name, args)

# ───────────────────────── 4. admin account ───────────────────────────────
if AK:
    A = "admin"
    good(A, "list_capabilities", key=AK, check=lambda d: None if len(d["topics"]) > 5 and len(d["tools"]) > len(vtools) else "admin sees no more than the vendor")
    good(A, "list_markets", key=AK); good(A, "list_brands", key=AK, allow_trim=True); good(A, "list_timelines", key=AK)
    n_ev = q("SELECT count(*) FROM bw_market_brands WHERE market_id=1830 AND role<>'excluded'")[0][0]
    good(A, "get_market_vendors", {"market": "EV Battery Cells"}, key=AK, check=lambda d: None if len(d["vendors"]) == n_ev else f"{len(d['vendors'])} vendors, database has {n_ev}")
    good(A, "get_market_analysis", {"market": "EV Battery Cells"}, key=AK, check=lambda d: None if not any(isinstance(v, dict) and v.get("error") for v in d["analyses"].values()) else str([(k, v.get("error")) for k, v in d["analyses"].items() if isinstance(v, dict) and v.get("error")])[:200])
    good(A, "get_market_horizon", {"market": "EV Battery Cells"}, key=AK)
    good(A, "get_market_top_voices", {"market": "EV Battery Cells"}, key=AK)
    good(A, "get_market_briefings", {"market": "EV Battery Cells"}, key=AK)
    for (did,) in drafts[:1]:
        good(A, "get_market_briefings", {"briefing_id": str(did)}, key=AK, check=lambda d: None if d["briefing"].get("status") != "approved" and "do not quote" in (d["briefing"].get("note") or "") else "admin did not get the draft with its warning")
    good(A, "what_changed", {"topic": "EV Battery Cells"}, key=AK, check=lambda d: None if d["scope"]["name"] == "Market Monitoring EV Battery Cells" else str(d["scope"]))
    good(A, "what_changed", {"topic": "Geopolitical Hotspots", "days": "14"}, key=AK, check=lambda d: None if d["has_timeline"] else "no timeline")
    good(A, "what_changed", {"brand": "Torq", "days": "30"}, key=AK)
    good(A, "get_timeline", {"topic": "AI and Machine Learning"}, key=AK)
    good(A, "get_topic_articles", {"topic": "Geopolitical Hotspots", "limit": "25"}, key=AK, check=lambda d: None if len(d["articles"]) == 25 else f"{len(d['articles'])} articles")
    good(A, "get_topic_articles", {"topic": "AI in the SOC"}, key=AK, allow_trim=True, check=lambda d: None if d["articles"] and all(r["topic"] == MT for r in d["articles"]) else "wrong topic")
    good(A, "get_topic_articles", {}, key=AK, allow_trim=True)
    good(A, "get_vendor_benchmark", {"vendor": "Torq"}, key=AK)
    good(A, "get_entity", {"entity": "CrowdStrike"}, key=AK)
    good(A, "get_brand_stats", {"brand": "Torq"}, key=AK); good(A, "get_brand_alerts", key=AK)
    good(A, "get_consensus", {}, key=AK); good(A, "get_horizons", {"topic": "Geopolitical Hotspots"}, key=AK)
    uris = [r[0] for r in q("SELECT uri FROM articles WHERE topic=:t AND topic_alignment_score>0.8 AND uri LIKE 'https://www.%' ORDER BY submission_date DESC LIMIT 2", t=MT)]
    good(A, "search_news", {"query": "AI SOC agent", "max_results": "3"}, key=AK)
    good(A, "get_trust_signals", {"uri": uris[0]}, key=AK)
    good(A, "judge_articles", {"article_uris": uris, "question": "Is this article about security operations?"}, key=AK)
    good(A, "typed_judgment", {"state": "Mave raised a $28M Series A led by Red Dot Capital Partners.", "questions": {"funding": {"type": "score", "instructions": "How clearly is this a funding announcement?", "criteria": ["not a funding announcement", "mentions funding in passing", "is a funding announcement"]}}}, key=AK)
    good(A, "check_page", {"url": uris[0]}, key=AK)
    good(A, "check_sources", {"citations": [{"url": uris[0], "claim": "The article discusses security operations."}]}, key=AK)

print("\n================ SUMMARY ================")
from collections import Counter
c = Counter((gname, ok) for gname, _, ok, _ in results)
for gname in dict.fromkeys(r[0] for r in results):
    print(f"{gname:9} {c[(gname, True)]:3} passed, {c[(gname, False)]:3} failed")
print(f"TOTAL     {sum(1 for r in results if r[2])} passed, {sum(1 for r in results if not r[2])} failed")
print("\nFAILURES:")
for gname, name, ok, detail in results:
    if not ok: print(f"  [{gname}] {name} :: {detail}")
sys.exit(1 if any(not r[2] for r in results) else 0)
