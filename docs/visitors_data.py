"""aisocnews.com visitor log → JSON for the dashboard. Reads every nginx log
given on stdin, keeps the two public hosts, classifies each address per day."""
import sys, re, json, collections, datetime as dt
LINE = re.compile(r'^(\S+) \S+ \S+ \[([^\]]+)\] "(\S+) (\S+) [^"]*" (\d{3}) (\d+) "([^"]*)" "([^"]*)" (\S+)$')
BOT = re.compile(r'bot|crawl|spider|curl|wget|python|scan|censys|zgrab|masscan|nmap|go-http|java/|libwww|httpx|nuclei|headless|monitor|uptime|feedfetch|slurp|facebookexternal|preview|semrush|ahrefs|mj12|dataprovider|petalbot|bytespider|gptbot|claudebot|anthropic|openai|perplexity|amazonbot|applebot|yandex|baidu|bing|google|duckduck|archive', re.I)
PROBE = re.compile(r'^/(\.|wp-|admin|cgi-bin|open/|vendor/|phpmyadmin|xmlrpc|config|backup|contacts|imprint|support|contact-us|fckeditor|images/editor|_nuxt|_payload|ads\.txt|\?rest_route|[A-Za-z0-9]{8}$)', re.I)
CLOUD = re.compile(r'^(3\.|13\.|18\.|34\.|35\.|44\.|52\.|54\.|43\.1[35]|47\.|8\.2|9\.169|205\.169|57\.12|51\.75|51\.195|167\.114|54\.37|20\.|101\.3|119\.28|129\.226|162\.62|170\.106|49\.51|49\.234|146\.75|193\.37\.33)')
CRAWL = re.compile(r"^/(robots\.txt|sitemap[^/]*\.xml|ads\.txt|humans\.txt|security\.txt)$", re.I)
IGNORE = re.compile(r"^/(favicon\.ico|apple-touch-icon[^/]*|\.well-known/)", re.I)
SELF = {"138.201.60.247", "127.0.0.1", "5.9.100.178"}
HOSTS = {"aisocnews.com", "www.aisocnews.com", "aisoc.aunoo.ai"}
MON = {m: i for i, m in enumerate("Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split(), 1)}
def ts(s):
    d, mo, rest = s.split("/"); return dt.datetime(int(rest[:4]), MON[mo], int(d), int(rest[5:7]), int(rest[8:10]), int(rest[11:13]))
def dev(ua):
    for k, lab in (("iPhone","iPhone"),("iPad","iPad"),("Android","Android"),("Macintosh","Mac"),("Windows","Windows"),("Linux","Linux")):
        if k in ua: return lab
    return "other"
def refdom(ref):
    if ref in ("-", ""): return ""
    m = re.match(r'^(?:https?://|android-app://)([^/]+)', ref); return (m.group(1) if m else ref)[:60]
def page(path):
    p = path.split("?")[0]; q = path.split("?", 1)[1] if "?" in path else ""
    m = re.search(r'section=(\w+)', q); pg = re.search(r'page=(\w+)', q); vw = re.search(r'view=(\w+)', q)
    if p in ("/feed.xml", "/feed.json"): return "feed"
    if p != "/": return "other path"
    if m: return "section " + m.group(1)
    if pg: return "page " + pg.group(1)
    if vw and vw.group(1) == "report": return "Analyst View"
    if vw and vw.group(1) == "news": return "news river"
    return "front page"
V = {}
hourly = collections.defaultdict(lambda: collections.Counter())
for raw in sys.stdin:
    m = LINE.match(raw.rstrip("\n"))
    if not m: continue
    ip, t, meth, path, st, size, ref, ua, host = m.groups()
    if host not in HOSTS or ip in SELF: continue
    when = ts(t); day = when.strftime("%Y-%m-%d")
    key = (day, ip)
    v = V.get(key)
    if v is None:
        v = V[key] = {"day": day, "ip": ip, "hits": 0, "probes": 0, "first": when, "last": when, "pages": collections.Counter(),
                      "refs": collections.Counter(), "ua": ua, "bot": False, "crawl": False, "err": 0, "forms": 0, "aisoc": host == "aisoc.aunoo.ai"}
    v["hits"] += 1; v["last"] = max(v["last"], when); v["first"] = min(v["first"], when)
    if BOT.search(ua) or ua == "-": v["bot"] = True
    p0 = path.split("?")[0]
    if IGNORE.match(p0): continue
    if CRAWL.match(p0): v["crawl"] = True; continue
    if PROBE.match(p0) or "//" in path: v["probes"] += 1; continue
    if meth == "POST" and re.search(r'(news-tip|vendor-request|trial-request)', path): v["forms"] += 1
    if int(st) >= 500: v["err"] += 1
    v["pages"][page(path)] += 1
    r = refdom(ref)
    if r and "aisoc" not in r: v["refs"][r] += 1
rows = []
for (day, ip), v in V.items():
    loads = v["hits"] - v["probes"]
    if v["bot"] or (v["crawl"] and not v["refs"]): cls = "bot"
    elif v["probes"] > 0 and v["probes"] >= max(1, loads): cls = "scanner"
    elif CLOUD.match(ip) and not v["refs"] and loads <= 3: cls = "preview"
    # A cloud address with no referrer walking four or more distinct pages is
    # a scripted browser (the Google Cloud Android walkers of 30 August).
    elif CLOUD.match(ip) and not v["refs"] and len(v["pages"]) >= 4: cls = "bot"
    else: cls = "person"
    refs = [r for r, _ in v["refs"].most_common(2)]
    src = ("LinkedIn" if any("linkedin" in r or "lnkd.in" in r for r in refs) else
           "search" if any(x in r for r in refs for x in ("google.", "bing.", "duckduckgo", "yandex")) else
           refs[0] if refs else "direct")
    rows.append({"day": day, "ip": ip, "cls": cls, "src": src, "ref": refs[0] if refs else "", "dev": dev(v["ua"]),
                 "first": v["first"].strftime("%H:%M"), "last": v["last"].strftime("%H:%M"), "hits": v["hits"], "probes": v["probes"],
                 "pages": [p for p, _ in v["pages"].most_common(6)], "npages": len(v["pages"]), "err": v["err"], "forms": v["forms"],
                 "ua": v["ua"][:90], "host": "aisoc.aunoo.ai" if v["aisoc"] else "aisocnews.com"})
    hourly[day][(v["first"].hour, cls)] += 1
rows.sort(key=lambda r: (r["day"], r["first"]), reverse=True)
days = sorted({r["day"] for r in rows})
out = {"generated": dt.datetime.now().strftime("%Y-%m-%d %H:%M"), "days": days, "rows": rows,
       "hourly": {d: [[h, {c: hourly[d].get((h, c), 0) for c in ("person","preview","scanner","bot")}] for h in range(24)] for d in days}}
json.dump(out, sys.stdout)
print(f"\n{len(rows)} rows, days {days}", file=sys.stderr)
