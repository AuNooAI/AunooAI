"""How many roles a large company has open, read as one number from its
careers site.

The careers reader in ``ats_collector`` stores every listing, which suits a
start-up with a few dozen roles. A large incumbent lists thousands (Google
3,920 and Microsoft 2,412 on 22 Oct 2026), most of them outside security, and
LinkedIn returns at most 20 per company, so the map read every incumbent's
open roles as nearly zero. This module reads the total instead.

A vendor's spec is stored as a ``careers_count`` identifier, ``system:arg``:

    workday:tenant.wdN/site            Workday; "?q=Splunk" narrows by keyword
    greenhouse:token                   Greenhouse job board
    smartrecruiters:company            SmartRecruiters
    oracle:host/siteNumber             Oracle Recruiting Cloud
    eightfold:domain                   Eightfold (Microsoft's careers site)
    google:                            Google careers; "google:Mandiant" searches
    ibm:                               IBM's careers search
    rippling:board                     Rippling ATS
    jobvite:company                    Jobvite, by counting job links
    teamtailor_rss:host                a Teamtailor site's public RSS feed
    breezy:company                     Breezy HR, company.breezy.hr/json
    bamboohr:company                   BambooHR, company.bamboohr.com/careers/list
    jsonlen:URL||key.path              the length of a list in a JSON reply
    comeet:uid/token                   Comeet careers API (uid and public token)
    wp:host/type[?k=v&days=N]          a WordPress post type, by its X-WP-Total;
                                       days=N counts only posts from the last
                                       N days, for a site that never removes
                                       old ads (a proxy, said so in the label)
    page:URL||REGEX                    a careers page on the vendor's own site:
                                       the number in group "n" when the regex
                                       has one ("03 openings"), else how many
                                       distinct matches

The number must cover the same organisation as the vendor's headcount, since
the map divides one by the other: Splunk's roles for Splunk's headcount, not
all of Cisco's.
"""

from __future__ import annotations

import asyncio
import re
from typing import Optional

import httpx

IDENTIFIER_KIND = "careers_count"
SNAPSHOT_TYPE = "job_count"

_UA = "Mozilla/5.0 (compatible; AunooMarketMonitor/1.0)"
#: Workday stops its "total" at this number; past it, the facet counts hold
#: the real figure (Leidos: total 2,000, facets 2,240).
_WORKDAY_CAP = 2000


class CountError(RuntimeError):
    pass


def parse_spec(value: Optional[str]) -> Optional[tuple]:
    if not value or ":" not in value:
        return None
    system, _, arg = value.partition(":")
    system = system.strip().lower()
    return (system, arg.strip()) if system in _COUNTERS else None


async def _workday(c: httpx.AsyncClient, arg: str) -> int:
    board, _, query = arg.partition("?q=")
    m = re.fullmatch(r"([A-Za-z0-9_-]+)\.(wd\d+)/([A-Za-z0-9_-]+)", board)
    if not m:
        raise CountError(f"bad workday spec {arg}")
    t, wd, site = m.groups()
    r = await c.post(f"https://{t}.{wd}.myworkdayjobs.com/wday/cxs/{t}/{site}/jobs",
                     json={"appliedFacets": {}, "limit": 1, "offset": 0,
                           "searchText": query})
    r.raise_for_status()
    data = r.json()
    total = int(data.get("total") or 0)
    if total >= _WORKDAY_CAP:
        # Every listing has exactly one time type, so the facet counts sum to
        # the real total.
        for facet in data.get("facets") or []:
            if facet.get("facetParameter") in ("timeType", "workerSubType"):
                summed = sum(int(v.get("count") or 0) for v in facet.get("values") or [])
                if summed > total:
                    return summed
    return total


async def _greenhouse(c, arg):
    r = await c.get(f"https://boards-api.greenhouse.io/v1/boards/{arg}/jobs")
    r.raise_for_status()
    return len(r.json().get("jobs") or [])


async def _smartrecruiters(c, arg):
    r = await c.get(f"https://api.smartrecruiters.com/v1/companies/{arg}/postings?limit=1")
    r.raise_for_status()
    return int(r.json().get("totalFound") or 0)


async def _oracle(c, arg):
    host, _, site = arg.partition("/")
    r = await c.get(f"https://{host}.oraclecloud.com/hcmRestApi/resources/latest/"
                    "recruitingCEJobRequisitions",
                    params={"onlyData": "true", "expand": "requisitionList",
                            "finder": f"findReqs;siteNumber={site},limit=1"})
    r.raise_for_status()
    items = r.json().get("items") or []
    if not items or items[0].get("TotalJobsCount") is None:
        raise CountError("oracle: no TotalJobsCount")
    return int(items[0]["TotalJobsCount"])


async def _eightfold(c, arg):
    r = await c.get("https://apply.careers.microsoft.com/api/pcsx/search",
                    params={"domain": arg, "query": "", "location": "", "start": 0})
    r.raise_for_status()
    return int(((r.json() or {}).get("data") or {}).get("count") or 0)


async def _google(c, arg):
    r = await c.get("https://www.google.com/about/careers/applications/jobs/results/",
                    params={"q": arg} if arg else None)
    r.raise_for_status()
    m = re.search(r'class="SWhIm">\s*([\d,]+)', r.text)
    if not m:
        raise CountError("google: count not found on the page")
    return int(m.group(1).replace(",", ""))


async def _ibm(c, arg):
    r = await c.post("https://www-api.ibm.com/search/api/v2", json={
        "appId": "careers", "scopes": ["careers2"],
        "query": {"bool": {"must": []}}, "size": 1, "from": 0, "lang": "zz",
        "sm": {"query": arg or "", "lang": "zz"}, "_source": ["_id"]})
    r.raise_for_status()
    return int(((r.json().get("hits") or {}).get("total") or {}).get("value") or 0)


async def _rippling(c, arg):
    r = await c.get(f"https://api.rippling.com/platform/api/ats/v1/board/{arg}/jobs")
    r.raise_for_status()
    data = r.json()
    return len(data if isinstance(data, list) else data.get("items") or [])


async def _jobvite(c, arg):
    r = await c.get(f"https://jobs.jobvite.com/{arg}/jobs")
    r.raise_for_status()
    return len(set(re.findall(rf"/{re.escape(arg)}/job/([A-Za-z0-9]+)", r.text)))


async def _teamtailor_rss(c, arg):
    r = await c.get(f"https://{arg}/jobs.rss")
    r.raise_for_status()
    return r.text.count("<item>")


async def _breezy(c, arg):
    r = await c.get(f"https://{arg}.breezy.hr/json")
    r.raise_for_status()
    return len(r.json() or [])


async def _bamboohr(c, arg):
    r = await c.get(f"https://{arg}.bamboohr.com/careers/list")
    r.raise_for_status()
    return len((r.json() or {}).get("result") or [])


async def _jsonlen(c, arg):
    url, sep, path = arg.partition("||")
    r = await c.get(url)
    r.raise_for_status()
    node = r.json()
    for key in [k for k in path.split(".") if k]:
        node = (node or {}).get(key) if isinstance(node, dict) else None
    if not isinstance(node, list):
        raise CountError(f"jsonlen: {path} is not a list")
    return len(node)


async def _comeet(c, arg):
    uid, _, token = arg.partition("/")
    r = await c.get(f"https://www.comeet.co/careers-api/2.0/company/{uid}/positions",
                    params={"token": token})
    r.raise_for_status()
    return len(r.json() or [])


async def _wp(c, arg):
    path, _, query = arg.partition("?")
    host, _, ptype = path.partition("/")
    params = dict(kv.split("=", 1) for kv in query.split("&") if "=" in kv)
    days = params.pop("days", None)
    params["per_page"] = "1"
    if days:
        from datetime import datetime, timedelta, timezone
        params["after"] = (datetime.now(timezone.utc) - timedelta(days=int(days))
                           ).strftime("%Y-%m-%dT%H:%M:%S")
    r = await c.get(f"https://{host}/wp-json/wp/v2/{ptype}", params=params)
    r.raise_for_status()
    total = r.headers.get("X-WP-Total")
    if total is None:
        raise CountError("wp: no X-WP-Total header")
    return int(total)


async def _page(c, arg):
    url, sep, pattern = arg.partition("||")
    if not sep or not pattern:
        raise CountError("page: spec needs URL||REGEX")
    r = await c.get(url)
    r.raise_for_status()
    rx = re.compile(pattern)
    if "n" in rx.groupindex:
        m = rx.search(r.text)
        if not m:
            raise CountError("page: count not found")
        return int(m.group("n"))
    return len(set(rx.findall(r.text)))


_COUNTERS = {
    "workday": _workday, "greenhouse": _greenhouse,
    "smartrecruiters": _smartrecruiters, "oracle": _oracle,
    "eightfold": _eightfold, "google": _google, "ibm": _ibm,
    "rippling": _rippling, "jobvite": _jobvite, "teamtailor_rss": _teamtailor_rss,
    "wp": _wp, "page": _page, "breezy": _breezy, "comeet": _comeet,
    "bamboohr": _bamboohr, "jsonlen": _jsonlen,
}


async def count_open_roles(spec: str) -> int:
    """The open-role total for one ``system:arg`` spec. Raises on failure, so
    a failed read is never stored as zero."""
    parsed = parse_spec(spec)
    if parsed is None:
        raise CountError(f"unsupported spec {spec}")
    system, arg = parsed
    async with httpx.AsyncClient(timeout=30, follow_redirects=True,
                                 headers={"User-Agent": _UA}) as c:
        for attempt in (1, 2):
            try:
                n = await _COUNTERS[system](c, arg)
                break
            except httpx.HTTPStatusError as exc:
                # One retry after a pause for a rate limit; Microsoft's site
                # answered 429 once on 22 Oct 2026 and 200 a minute later.
                if exc.response.status_code == 429 and attempt == 1:
                    await asyncio.sleep(30)
                    continue
                raise CountError(f"{system}: {exc}") from exc
            except httpx.HTTPError as exc:
                raise CountError(f"{system}: {exc}") from exc
    if n < 0:
        raise CountError(f"{system}: negative count")
    return n
