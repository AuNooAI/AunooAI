"""Find the primary source behind a reported development, without anyone naming it.

    sources.py [--dry-run]        reads and writes the brief folder in Q4GEN_BRIEF_OUT

A news report says "Wiley's quarterly AI revenue was $14 million". The primary source is Wiley's own results. This step
finds such documents for the developments the brief prints or compares:
  1. a model names, per development, the document that would state it, a search query and the organisation's own site
  2. code accepts the site only if it is the organisation's own (its name is in the domain), a government or regulator
     domain, or listed under "official_domains" in the client settings; code searches that site and fetches the pages
     with the tenant's own web search (Bright Data, counted in its daily allowance)
  3. code keeps a page only if it shares a figure or two named organisations with the development
  4. a model copies the passages that state the fact and the words that date the page; code keeps what is in the saved
     page word for word, and drops a page it cannot date
It writes found/<id>.txt and found_sources.json in the format of <inputs>/background/sources.json. Pages a site refuses
are listed under "blocked" so an editor knows what was looked for and not read.
"""
import asyncio, json, os, re, sys
from urllib.parse import urlparse

import paths  # noqa: E402
HERE = paths.HERE
import brief as B  # noqa: E402
S, C = B.S, B.C
MAX_DEVS, PAGES_EACH, WEB_CALLS = 14, 2, 45
PUBLIC = re.compile(r"(^|\.)(gov|gc\.ca|gov\.uk|europa\.eu|int)$")
REFUSED = re.compile(r"(?i)just a moment|enable javascript|access denied|are you a robot|request rejected")
FIG = re.compile(r"\$?\d[\d,.]*\s?(?:million|billion|%|M\b|B\b)?")


def candidates(devs):
    picked = B.load("picked.json")
    deals = B.deals_verify(devs)[0]
    refs = [r for s in picked["stories"] for r in s["developments"]] + [d["ref"] for d in deals] + B.wiley_own(devs, deals)
    out = []
    for r in dict.fromkeys(refs):
        if devs[r].get("background"):
            continue
        arts = devs[r].get("articles") or []
        out.append({"id": r, "what": devs[r]["dev"]["what"], "when": devs[r]["dev"].get("when"),
                    "reported_by": sorted({B.domain(a.get("uri")) or str(a.get("source") or "") for a in arts})})
    return out[:MAX_DEVS]


def own_site(site, org):
    site = re.sub(r"^www\.", "", str(site or "").lower().strip())
    if not re.fullmatch(r"[a-z0-9.-]+\.[a-z]{2,}", site):
        return ""
    name = re.sub(r"[^a-z0-9]", "", site.rsplit(".", 1)[0].split(".")[-1])
    words = [re.sub(r"[^a-z0-9]", "", w.lower()) for w in re.split(r"\s+", str(org or ""))]
    squashed = "".join(words)
    if (len(name) >= 3 and (name in squashed or any(len(w) >= 4 and w in name for w in words))) or PUBLIC.search(site) or site in (B.CFG.get("official_domains") or []):
        return site
    return ""


def find_prompt(cands):
    return f"""Below are verified developments from news reports of one quarter. For each, say whether the organisation
concerned would itself have published a document that states the same fact: a filing, results or an earnings
presentation, its own press release or announcement page, or an agency's own policy letter. A program will search that
organisation's own website for it.

Return ONE JSON object and nothing else:
{{"documents": [{{"development": "<id, copied>", "organisation": "<whose document it is>", "document": "<what the document is, in a few words>",
  "query": "<4 to 10 search words that would find it: names, the product, the figure>", "site": "<that organisation's own web domain, such as example.com; a securities regulator's domain for a company filing>"}}]}}

Leave a development out when the report listed under "reported_by" is already the organisation's own site, or when no
such document is likely. Do not name a news site.

DEVELOPMENTS
{json.dumps(cands, indent=1, ensure_ascii=False)}

Return ONLY the JSON object."""


def quote_prompt(pages):
    return f"""Each item below is a development from a news report and the text of a page from the website of the
organisation concerned. For each page, copy the passages that state the same fact, and the words on the page that date it.
A program keeps only what is on the page word for word, and drops a page whose date it cannot confirm.

Return ONE JSON object and nothing else:
{{"pages": [{{"k": <the item's k>, "states_the_fact": true | false, "date": "<YYYY-MM-DD the page was published or the document is dated>",
  "date_words": "<the words on the page that give that date, copied exactly>", "title": "<the page's own headline, copied exactly>",
  "passages": ["<one to three sentences copied exactly from the page that state the fact>"],
  "not_shown": "<one sentence: what the page does not establish about the development>"}}]}}

ITEMS
{json.dumps(pages, indent=1, ensure_ascii=False)}

Return ONLY the JSON object."""


def blocked_why(pg):
    """Why a fetched page cannot be used (the fetch failed, it is too short, or the site sent a refusal page), or None."""
    text = str((pg or {}).get("text") or "")
    if (pg or {}).get("error") or len(text) < 400 or REFUSED.search(text[:300]):
        return (pg or {}).get("error") or "the site refused the page"
    return None


def verified(x, page_text, cut):
    """What code keeps of one model answer about a page: the passages that are on the page word for word (five words
    or more) and the date, when the words that give the date are on the page too and the date is not after the
    quarter's cut-off. None when nothing can be kept. `page_text` is the page after C.norm."""
    quotes = [q for q in x.get("passages") or [] if len(C.norm(q).split()) >= 5 and C.norm(q) in page_text]
    date = str(x.get("date") or "")
    if not quotes or not re.fullmatch(r"20\d\d-\d\d-\d\d", date) or not x.get("date_words") or C.norm(x["date_words"]) not in page_text or date > cut:
        return None
    return quotes, date


async def web(tasks):
    from app.services import brightdata_web as W
    out = {"searches": {}, "pages": {}}
    with W.run_budget(WEB_CALLS):
        for t in tasks:
            q = f"{t['query']} site:{t['site']}"
            res = await W.web_search(q, 6)
            hits = [a["url"] for a in res.get("articles") or [] if re.sub(r"^www\.", "", urlparse(a["url"]).netloc.lower()).endswith(t["site"])]
            out["searches"][t["development"]] = {"query": q, "hits": hits[:6], "error": res.get("error")}
            for u in hits[:PAGES_EACH]:
                if u not in out["pages"]:
                    out["pages"][u] = await W.fetch_page(u, max_chars=60000)
    return out


def main():
    paths.enter_site()
    dry = "--dry-run" in sys.argv
    model = "claude-opus-5-5"
    devs = B.all_devs()
    cands = candidates(devs)
    p1 = find_prompt(cands)
    if dry:
        print(json.dumps({"developments_to_look_up": len(cands), "first_call_worst_case_usd": round(S.worst_case(p1, model, 4000), 2), "web_calls_at_most": WEB_CALLS})); return
    os.makedirs(B.path("found"), exist_ok=True)
    if not os.path.exists(B.path("sources_find_reply.txt")):
        reply, row = S.call(p1, model=model, step="brief sources find", n=0, max_output=4000)
        open(B.path("sources_find_reply.txt"), "w", encoding="utf8").write(reply)
    ids = {c["id"] for c in cands}
    tasks, refused_site = [], []
    for x in S.salvage_list(open(B.path("sources_find_reply.txt"), encoding="utf8").read(), "documents"):
        if not isinstance(x, dict) or x.get("development") not in ids:
            continue
        site = own_site(x.get("site"), x.get("organisation"))
        (tasks if site and str(x.get("query") or "").strip() else refused_site).append({**x, "site": site or x.get("site")})
    if not os.path.exists(B.path("sources_web.json")):
        B.save("sources_web.json", asyncio.run(web(tasks)))
    got = B.load("sources_web.json")
    pages, blocked, k = [], [], 0
    for t in tasks:
        d = devs[t["development"]]["dev"]
        names, figs = B.org_names(d["what"]), {f.strip() for f in FIG.findall(d["what"]) if re.search(r"\d\d|million|billion|%", f)}
        for u in got["searches"].get(t["development"], {}).get("hits", [])[:PAGES_EACH]:
            pg = got["pages"].get(u) or {}
            text = str(pg.get("text") or "")
            if blocked_why(pg):
                blocked.append({"development": t["development"], "url": u, "why": blocked_why(pg)}); continue
            if not (len(B.org_names(text) & names) >= 2 or any(f in text for f in figs)):
                continue
            k += 1
            open(B.path(f"found/p{k}.txt"), "w", encoding="utf8").write(text)
            around = "\n".join(B.material_passages(text)) or text[:5000]
            pages.append({"k": k, "development": t["development"], "what": d["what"], "url": u, "page_start": text[:700], "page_passages": around[:6000]})
    kept = []
    if pages:
        if not os.path.exists(B.path("sources_quote_reply.txt")):
            reply, row = S.call(quote_prompt([{x: p[x] for x in ("k", "what", "url", "page_start", "page_passages")} for p in pages]), model=model, step="brief sources quote", n=0, max_output=6000)
            open(B.path("sources_quote_reply.txt"), "w", encoding="utf8").write(reply)
        byk = {p["k"]: p for p in pages}
        cut = B.cutoff()
        for x in S.salvage_list(open(B.path("sources_quote_reply.txt"), encoding="utf8").read(), "pages"):
            p = byk.get(x.get("k")) if isinstance(x, dict) else None
            if not p or not x.get("states_the_fact"):
                continue
            text = C.norm(open(B.path(f"found/p{p['k']}.txt"), encoding="utf8").read())
            ok = verified(x, text, cut)
            if not ok:
                continue
            quotes, date = ok
            org = next((t["organisation"] for t in tasks if t["development"] == p["development"]), "")
            title = str(x.get("title") or "").strip()
            kept.append({"id": f"f{len(kept) + 1}", "org": org, "label": f"{org}, its own page", "date": date, "in_quarter": date >= C.T.QUARTER[0],
                         "title": title if title and C.norm(title) in text else f"{org} page", "source": urlparse(p["url"]).netloc, "uri": p["url"], "file": f"p{p['k']}.txt",
                         "for": p["development"], "attach": re.escape(devs[p["development"]]["dev"]["what"][:60]), "quotes": quotes, "not_shown": str(x.get("not_shown") or "").strip()})
    B.save("found_sources.json", {"sources": kept, "blocked": blocked, "site_not_accepted": refused_site,
                                  "looked_up": len(tasks), "pages_read": len(pages)})
    print(json.dumps({"developments": len(cands), "documents_proposed": len(tasks) + len(refused_site), "site_not_accepted": len(refused_site), "pages_read": len(pages),
                      "blocked": len(blocked), "primary_sources_kept": len(kept)}))
    for s in kept:
        print("  ", s["for"], "|", s["date"], "|", s["uri"][:90], "|", s["quotes"][0][:90])
    for b in blocked:
        print("   blocked:", b["development"], b["url"][:90])


if __name__ == "__main__":
    main()
