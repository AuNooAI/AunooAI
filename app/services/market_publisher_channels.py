"""Collect dated official articles from configured listing pages."""
from __future__ import annotations

import asyncio
from datetime import date, datetime, timedelta, timezone
import hashlib
import json
import re
from urllib.parse import urljoin, urlsplit, urlunsplit

import httpx
from lxml import etree, html
from sqlalchemy import text

from app.collectors.vendor_web_collector import USER_AGENT
from app.services import market_admission, market_collect as collect, market_corpus as corpus
from app.sourcecheck import extract
from app.sourcecheck.fetchers import fetch_allowed


SOURCE = "vendor_publisher_articles"
HISTORY_DAYS = 30
LINKS_PER_CHANNEL = 12


def host_key(url):
    return (urlsplit(url).hostname or "").lower().removeprefix("www.")


def origin_url(url):
    parsed = urlsplit(url)
    return urlunsplit((parsed.scheme,parsed.netloc,parsed.path,"",""))


def publisher_url(url, host):
    try:
        p = urlsplit(url)
        return p.scheme == "https" and not p.username and p.port in (None,443) and host_key(url)==host
    except ValueError:
        return False


def story_links(markup, listing, prefix):
    """Follow links in the configured article path on the publisher's host."""
    try:
        doc = html.fromstring(markup)
    except (ValueError,etree.ParserError):
        return []
    host = host_key(listing)
    result = {}
    path_prefix = prefix.rstrip("/") + "/"
    if path_prefix == "/":
        return []
    for node in doc.xpath("//main//a[@href] | //article//a[@href] | //a[@href]"):
        absolute = urljoin(listing,node.get("href"))
        if not publisher_url(absolute,host):
            continue
        url = origin_url(absolute)
        path = urlsplit(url).path
        tail = path.removeprefix(path_prefix).strip("/")
        if not path.startswith(path_prefix) or not tail or (
                re.search(r"(?:^|/)(?:tags?|category|page|author|archive|feed)(?:/|$)",tail,re.I)):
            continue
        if re.search(r"\.(?:pdf|jpg|png|webp|ico|xml|zip)$",path,re.I):
            continue
        result.setdefault(url.rstrip("/"),url)
    return list(result.values())


def sitemap_story_links(markup, listing, prefix):
    """Read one verified publisher URL set without following other sitemaps."""
    try:
        root = etree.fromstring(markup.encode(), parser=etree.XMLParser(
            resolve_entities=False, no_network=True))
    except etree.XMLSyntaxError:
        return []
    if etree.QName(root).localname != "urlset":
        return []
    host = host_key(listing)
    path_prefix = prefix.rstrip("/") + "/"
    if path_prefix == "/":
        return []
    urls = {}
    for article in root.findall("{*}url"):
        url = (article.findtext("{*}loc") or "").strip()
        if not publisher_url(url, host):
            continue
        path = urlsplit(url).path
        if not path.startswith(path_prefix) or not path[len(path_prefix):].strip("/"):
            continue
        urls[origin_url(url)] = article.findtext("{*}lastmod") or ""
    return sorted(urls, key=lambda url: (urls[url], url), reverse=True)


def publication_day(doc):
    values = doc.xpath("//meta[@property='article:published_time']/@content | "
                       "//meta[@property='og:article:published_time']/@content | "
                       "//meta[@name='datePublished' or @name='date' or @name='pubdate' or @name='publication_date']/@content | "
                       "//*[@itemprop='datePublished']/@content | "
                       "//*[@itemprop='datePublished']/@datetime")
    for block in doc.xpath("//script[@type='application/ld+json']/text()"):
        values.extend(re.findall(r'"datePublished"\s*:\s*"([^"]+)"',block))
    for value in values:
        try:
            return date.fromisoformat(value[:10])
        except ValueError:
            continue
    # Some official portals render the original publication day only in the
    # visible byline. Scope an unlabeled date to an article heading, and do
    # not use the "Updated on" label as a substitute for publication.
    month_day = r"(?:January|February|March|April|May|June|July|August|September|October|November|December|Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\s+\d{1,2},\s+20\d{2}"
    title = doc.xpath("(//main//h1 | //article//h1 | //h1)[1]")
    if not title:
        return None
    current = title[0].getparent()
    for _ in range(3):
        if current is None:
            break
        byline = " ".join(" ".join(current.itertext()).split())[:650]
        published = re.search(r"\bPublished on (" + month_day + r")\b", byline, re.I)
        if published:
            dates = [published.group(1)]
        else:
            dates = []
            if not re.search(r"updated|modified", byline, re.I):
                for line in current.xpath(".//text()"):
                    text_value = " ".join(line.split())
                    date_line = re.fullmatch(r"(?:[·|] )?(" + month_day + r")", text_value, re.I)
                    if date_line and date_line.group(1) not in dates:
                        dates.append(date_line.group(1))
            if len(dates) != 1:
                dates = []
        for visible_day in dates:
            for fmt in ("%B %d, %Y", "%b %d, %Y"):
                try:
                    return datetime.strptime(visible_day, fmt).date()
                except ValueError:
                    continue
        current = current.getparent()
    return None


async def read_page(client,url,host):
    for _ in range(4):
        if not publisher_url(url,host) or not fetch_allowed(url)[0]:
            raise ValueError("Rejected publisher URL or redirect")
        async with client.stream("GET",url) as response:
            if response.is_redirect and response.headers.get("location"):
                url = urljoin(url,response.headers["location"])
                continue
            response.raise_for_status()
            body = bytearray()
            async for part in response.aiter_bytes():
                body.extend(part)
                if len(body)>1_500_000:
                    raise ValueError("Publisher page exceeds fetch limit")
            return str(response.url),body.decode(response.encoding or "utf-8",errors="replace")
    raise ValueError("Publisher redirect limit exceeded")


async def article(client,url,cutoff,today):
    final,markup = await read_page(client,url,host_key(url))
    doc = html.fromstring(markup)
    day = publication_day(doc)
    if not day or not cutoff<=day<=today:
        return None
    content = await asyncio.to_thread(extract.extract_html,markup)
    title,body = content.get("title"),content.get("body")
    if not title or not body or len(body)<400:
        return None
    summary = " ".join(body.split())[:700]
    heading = doc.xpath("string((//main//h1 | //article//h1 | //h1)[1])").strip()
    if heading and heading not in body[:len(heading) + 50]:
        body = f"# {heading}\n\n{body}"
    return {"uri":origin_url(final),"title":title,"body":body,
            "summary":summary,"day":day.isoformat()}


def store(conn,market,brand_id,item,door):
    uri,title,summary = item["uri"],item["title"],item["summary"]
    publisher = host_key(uri)
    bias = f"owned:{publisher}"
    collect.land_article(conn,uri=uri,title=title,summary=summary,news_source=publisher,
                         published_at=item["day"],topic=door.topic,
                         category="Product & Innovation",bias_source=bias)
    conn.execute(text("UPDATE articles SET bias_source=:bias WHERE uri=:uri AND bias_source IS NULL"),
                 {"bias":bias,"uri":uri})
    collect.keep_full_text(conn,uri,item["body"],door.topic)
    collect.attribute(conn,brand_id=brand_id,uri=uri,title=title,summary=summary,
                      source="vendor_web",method=corpus.OWNED_DOMAIN_METHOD)
    corpus._link_entity(conn,uri,brand_id,publisher,method="domain")
    source = {"uri":uri,"title":title,"summary":summary,"topic":door.topic,
              "bias_source":bias,"decided":True,"alignment":1}
    if not door.admits(source,"owned_page",vendor=brand_id):
        return False
    created = conn.execute(text("""
        INSERT INTO bw_market_articles
           (market_id,article_uri,matched_terms,title_terms,body_terms,score,method,origin)
        VALUES (:market,:uri,'{}',0,0,:score,:method,'collected')
        ON CONFLICT (market_id,article_uri) DO NOTHING RETURNING true
    """),{"market":market["id"],"uri":uri,"score":corpus.TITLE_WEIGHT,
          "method":corpus.OWNED_DOMAIN_METHOD}).scalar()
    door.stamp(uri)
    return bool(created)


async def poll(conn,market,now):
    """Return receipts for a scoped, free collection run."""
    from app.tasks import market_monitor

    market_id = market["id"]
    if not market_monitor.source_enabled(conn, market_id, SOURCE):
        return 0
    rows = conn.execute(text("""
        SELECT brand_id,baseline->'publisher_channels'
          FROM bw_market_brands
         WHERE market_id=:market AND collection_enabled AND role<>'excluded'
           AND jsonb_typeof(baseline->'publisher_channels')='array'
    """),{"market":market["id"]}).fetchall()
    configs = [(b,c) for b,channels in rows for c in channels
               if isinstance(c,dict) and c.get("url") and c.get("prefix")]
    if not configs:
        return 0
    manifest = sorted((brand, channel["url"], channel["prefix"],
                       channel.get("path_contains", ""), channel.get("format", "html"))
                      for brand, channel in configs)
    revision = hashlib.sha256(json.dumps(manifest).encode()).hexdigest()
    if market_monitor._in_flight(conn, market_id, SOURCE):
        return 0
    if market_monitor._is_due(conn, market_id, SOURCE, now) is None:
        last_revision = conn.execute(text("""
            SELECT metrics->>'publisher_config_revision'
              FROM bw_collection_runs
             WHERE market_id=:market AND source=:source AND brand_id IS NULL
               AND status IN ('succeeded', 'partial')
               AND metrics ? 'publisher_channels'
             ORDER BY started_at DESC LIMIT 1
        """), {"market":market_id,"source":SOURCE}).scalar()
        if last_revision == revision:
            return 0
    run = collect.open_run(conn,market_id=market_id,source=SOURCE,provider="internal")
    conn.commit()
    fetched = added = skipped = errors = 0
    gate = asyncio.Semaphore(6)
    try:
        async with httpx.AsyncClient(timeout=9,follow_redirects=False,
                                     headers={"User-Agent":USER_AGENT}) as client:
            async def index(brand,channel):
                async with gate:
                    url = channel["url"]
                    try:
                        final,markup = await read_page(client,url,host_key(url))
                        if channel.get("format") == "sitemap":
                            links = sitemap_story_links(markup, final, channel["prefix"])
                        else:
                            links = story_links(markup, final, channel["prefix"])
                        path_contains = channel.get("path_contains")
                        if path_contains:
                            links = [link for link in links if path_contains in urlsplit(link).path]
                        return brand, channel, links[:LINKS_PER_CHANNEL], not links
                    except (httpx.HTTPError,ValueError):
                        return brand, channel, [], True

            plans = await asyncio.gather(*(index(b,c) for b,c in configs))
            errors = sum(failed for _,_,_,failed in plans)
            pairs = {url:brand for brand,_,links,_ in plans for url in links}
            listing_receipts = [{"brand_id":brand,"url":channel["url"],"prefix":channel["prefix"],
                                 "links":len(links),"readable":not failed}
                                for brand,channel,links,failed in plans]
            seen = set(conn.execute(text("""
                SELECT article_uri FROM bw_market_articles WHERE market_id=:m AND article_uri=ANY(:uris)
                UNION ALL
                SELECT article_uri FROM bw_market_refusals WHERE market_id=:m AND article_uri=ANY(:uris)
            """),{"m":market["id"],"uris":list(pairs)}).scalars())
            conn.commit()
            today = datetime.now(timezone.utc).date()
            cutoff = today-timedelta(days=HISTORY_DAYS)

            async def read(url):
                async with gate:
                    try:
                        return await article(client,url,cutoff,today),False
                    except (httpx.HTTPError,ValueError,etree.ParserError):
                        return None,True

            remaining = [url for url in pairs if url not in seen]
            skipped = len(seen)
            door = market_admission.Door(conn,market["id"],corpus.market_topic_name(market))
            conn.commit()
            for start in range(0,len(remaining),12):
                batch = remaining[start:start+12]
                answers = await asyncio.gather(*(read(url) for url in batch))
                for url,(item,failed) in zip(batch,answers):
                    fetched += 1
                    errors += int(failed)
                    if item is not None:
                        added += int(store(conn,market,pairs[url],item,door))
                        conn.commit()
                    else:
                        skipped += int(not failed)
        status = "succeeded"
        if errors:
            status = "failed" if errors == len(configs)+fetched else "partial"
        conn.execute(text("""
            UPDATE bw_collection_runs
               SET metrics=COALESCE(metrics,'{}'::jsonb)
                 || jsonb_build_object('publisher_channels',CAST(:channels AS integer),
                                       'publisher_request_errors',CAST(:errors AS integer),
                                       'publisher_config_revision',CAST(:revision AS text),
                                       'publisher_listing_receipts',CAST(:listings AS jsonb))
             WHERE id=:run
        """),{"run":run,"channels":len(configs),"errors":errors,
              "revision":revision,"listings":json.dumps(listing_receipts)})
        collect.close_run(conn,run,status=status,
                          received=fetched,new=added,skipped=skipped,
                          error=f"{errors} publisher requests failed" if errors else None)
        conn.commit()
        return 1
    except Exception as e:
        conn.rollback()
        collect.close_run(conn,run,status="partial" if added else "failed",
                          received=fetched,new=added,skipped=skipped,error=str(e)[:400])
        conn.commit()
        raise

