#!/usr/bin/env python3
"""Copy vendors into the Cyberfuturists registry (docs/CYBERFUTURISTS_REGISTRY_SPEC.md, 10).

    python scripts/registry_sync.py --market 2779                      # dry run
    python scripts/registry_sync.py --market 2779 --apply
    python scripts/registry_sync.py --market 2779 --old-site /home/orochford/tenants/db_cluster-09-07-2026@03-47-07.backup.gz --apply
    python scripts/registry_sync.py --market 2779 --load-tags-only --apply

Sources: aisocnews.com (market 2 on bugfixing's database), aisecwire.com and CTEM
Europe (market 1 on the aisecurity and ctem databases), each read through a
read-only REGISTRY_*_DSN, and once, the old cyberfuturists.com backup. The
registry runs on its own site, cyberfuturists.aunoo.ai. Each run is one transaction: a failure
changes nothing. Only empty fields of an existing listing are filled.
"""
import argparse
import gzip
import json
import os
import re
import sys
from collections import OrderedDict
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))
os.chdir(ROOT)


def _load_env():
    for line in (ROOT / ".env").read_text().splitlines():
        m = re.match(r"^([A-Za-z_][A-Za-z0-9_.]*)=(.*)$", line.strip())
        if m and m.group(1) not in os.environ:
            os.environ[m.group(1)] = m.group(2).strip().strip('"').strip("'")


_load_env()

from sqlalchemy import create_engine, text  # noqa: E402

from app.services import registry as reg  # noqa: E402

TODAY = date.today().isoformat()

# Fixed columns read from every market source. A missing column stops the run.
SOURCE_SQL = """
    SELECT b.id AS brand_id, b.display_name AS name, b.logo_data, b.logo_source,
           mb.category, mb.sub_category,
           mb.baseline->>'hq_country' AS base_country, mb.baseline->>'founded_year' AS base_founded,
           p.hq_country AS prof_country, p.founded_year AS prof_founded, p.description,
           COALESCE(c.status, 'active') AS status, c.acquired_by, c.segment,
           (SELECT COALESCE(vi.display_value, vi.normalized_value) FROM bw_vendor_identifiers vi
             WHERE vi.brand_id = b.id AND vi.kind = 'website_url' AND vi.valid_to IS NULL ORDER BY vi.id LIMIT 1) AS website,
           (SELECT vi.normalized_value FROM bw_vendor_identifiers vi
             WHERE vi.brand_id = b.id AND vi.kind = 'domain' AND vi.valid_to IS NULL ORDER BY vi.id LIMIT 1) AS domain,
           (SELECT COALESCE(vi.display_value, vi.normalized_value) FROM bw_vendor_identifiers vi
             WHERE vi.brand_id = b.id AND vi.kind = 'linkedin_company_url' AND vi.valid_to IS NULL ORDER BY vi.id LIMIT 1) AS linkedin_url,
           (SELECT vi.normalized_value FROM bw_vendor_identifiers vi
             WHERE vi.brand_id = b.id AND vi.kind = 'crunchbase_url' AND vi.valid_to IS NULL ORDER BY vi.id LIMIT 1) AS crunchbase_url,
           (SELECT s.data FROM bw_vendor_snapshots s
             WHERE s.brand_id = b.id AND s.snapshot_type = 'funding' ORDER BY s.observed_at DESC LIMIT 1) AS funding
      FROM bw_market_brands mb
      JOIN bw_brands b ON b.id = mb.brand_id
      LEFT JOIN bw_entity_profiles p ON p.brand_id = b.id
      LEFT JOIN bw_market_vendor_controls c ON c.market_id = mb.market_id AND c.brand_id = mb.brand_id
     WHERE mb.market_id = :m AND mb.role = 'vendor'
     ORDER BY b.display_name
"""

# (source, category, sub_category) -> tags, primary first (spec 10.2).
CATEGORY_TAGS = {
    ("aisocnews", "AI Security", "SOC Automation"): ["soc-automation"],
    ("aisocnews", "Operations", "SOC Automation"): ["soc-automation"],
    ("aisocnews", "AI Security", "SOC Automation (forensic investigation)"): ["soc-automation", "dfir"],
    ("aisocnews", "AI Security", "SOC Automation (threat hunting)"): ["soc-automation", "threat-hunting"],
    ("aisecwire", "AI Security", "Runtime Protection"): ["ai-runtime-protection"],
    ("aisecwire", "AI Security", "Agent Governance"): ["agent-governance"],
    ("aisecwire", "AI Security", "AI Gateway"): ["ai-gateway"],
    ("aisecwire", "AI Security", "AI Red Teaming & Testing"): ["ai-red-teaming"],
    ("aisecwire", "AI Security", "Agent Identity"): ["agent-identity"],
    ("ctem", "Exposure Management", "Continuous Testing / PTaaS / Crowdsourced"): ["pentest"],
    ("ctem", "Exposure Management", "Exposure Assessment Platform / RBVM"): ["vulnerability-management"],
    ("ctem", "Exposure Management", "Security Ratings / Third-party Exposure"): ["security-ratings"],
    ("ctem", "Exposure Management", "External Attack Surface Management"): ["attack-surface-management"],
    ("ctem", "Exposure Management", "Digital Risk Protection"): ["digital-risk-protection"],
    ("ctem", "Exposure Management", "Adversarial Exposure Validation"): ["exposure-validation"],
    ("ctem", "Exposure Management", "Cyber Asset Attack Surface Management / Controls Monitoring"): ["caasm"],
    ("ctem", "Exposure Management", "Large incumbent"): ["exposure-management"],
}
TRACKED = {"aisocnews": {"site": "aisocnews.com", "url": "https://aisocnews.com"},
           "aisecwire": {"site": "aisecwire.com", "url": "https://aisecwire.com"}}
OLD_SITE_SKIP = {"ericsson enterprise", "ericsson"}
SOURCES = (("aisocnews", "REGISTRY_AISOCNEWS_DSN", 2),
           ("aisecwire", "REGISTRY_AISECURITY_DSN", 1),
           ("ctem", "REGISTRY_CTEM_DSN", 1))

# Analyst decisions made on the first import (3 Nov 2026), applied only where the
# listing has no capability tag or no country, so a later edit wins.
ANALYST_TAGS = {
    "A-Irene - Cybersec, Anomaly Detection": ["security-operations"],
    "Cymph": ["soc-automation"],
    "HarfangLab": ["endpoint-security", "xdr"],
    "Keepnet": ["training-cyber-ranges", "email-security"],
    "Nord Security": ["zero-trust-sase", "iam"],
    "Tines": ["soc-automation"],
}
ANALYST_COUNTRIES = {"Hornetsecurity": "Germany", "Thales Cyber Solutions": "France",
                     "Nord Security": "Lithuania"}
GROUP_UNITS = {"Thales Cyber Solutions", "Rohde & Schwarz Cybersecurity"}
INVESTOR_FIXES = {"startup wiuse guys": "Startup Wise Guys", "dts global": "DST Global"}
INVESTOR_SAME = {"sequoia": "Sequoia Capital", "a16z": "Andreessen Horowitz"}


# ---------------------------------------------------------------- old site dump

def _unescape(v):
    if v == r"\N":
        return None
    return re.sub(r"\\(.)", lambda m: {"t": "\t", "n": "\n", "r": "\r", "\\": "\\"}.get(m.group(1), m.group(1)), v)


def read_dump_tables(path, tables):
    out = {t: [] for t in tables}
    opener = gzip.open if str(path).endswith(".gz") else open
    cur, cols = None, None
    with opener(path, "rt", encoding="utf-8", errors="replace") as fh:
        for line in fh:
            if cur is None:
                m = re.match(r"^COPY public\.(\w+) \((.*)\) FROM stdin;$", line.rstrip("\n"))
                if m and m.group(1) in tables:
                    cur = m.group(1)
                    cols = [c.strip().strip('"') for c in m.group(2).split(",")]
                continue
            if line.rstrip("\n") == r"\.":
                cur = None
                continue
            vals = [_unescape(v) for v in line.rstrip("\n").split("\t")]
            out[cur].append(dict(zip(cols, vals)))
    return out


def _json_list(v):
    try:
        x = json.loads(v) if v else []
        return [str(i) for i in x] if isinstance(x, list) else []
    except ValueError:
        return []


# ---------------------------------------------------------------- candidates

def market_candidates(conn, source, market_id):
    rows = conn.execute(text(SOURCE_SQL), {"m": market_id}).mappings().all()
    out = []
    for r in rows:
        r = dict(r)
        country = reg.normalize_country(r["prof_country"]) or reg.normalize_country(r["base_country"])
        founded = r["prof_founded"] or (int(r["base_founded"]) if (r["base_founded"] or "").isdigit() else None)
        mapped = list(CATEGORY_TAGS.get((source, r["category"], r["sub_category"]), []))
        offering, ctype = [], None
        if source == "aisocnews" and r["segment"] == "ai_mdr":
            mapped = ["mdr"] + [t for t in mapped if t != "mdr"]
            offering.append("managed-service")
        if r["sub_category"] == "Large incumbent" or r["status"] == "incumbent":
            ctype = "incumbent"
        funding = r["funding"] or {}
        if isinstance(funding, str):
            funding = json.loads(funding)
        leads = [x for x in (funding.get("lead_investors") or []) if isinstance(x, str)]
        invs = [x for x in (funding.get("investors") or []) if isinstance(x, str)]
        if set(leads) == set(invs):
            leads = []  # Crunchbase sometimes repeats the whole list as "lead"; that says nothing
        investors = [{"name": n, "source": "crunchbase", "relation": "lead" if n in leads else "investor"}
                     for n in dict.fromkeys(invs + leads)]
        out.append({
            "source": source, "source_brand_id": r["brand_id"], "name": r["name"],
            "website": r["website"] or (f"https://{r['domain']}" if r["domain"] else None),
            "linkedin_url": r["linkedin_url"], "crunchbase_url": r["crunchbase_url"],
            "hq_country": country, "founded_year": founded,
            "description": reg.excerpt(r["description"]), "description_source": reg.LINKEDIN_CREDIT if r["description"] else None,
            "mapped": mapped, "offering": offering, "company_type": ctype,
            "keyword_text": r["description"] or "",
            "status": "active" if r["status"] == "incumbent" else r["status"], "acquired_by": r["acquired_by"],
            "investors": investors, "logo_data": r["logo_data"], "logo_source": r["logo_source"],
            "unmapped_category": None if mapped or r["sub_category"] == "Large incumbent"
            else f"{r['category']} / {r['sub_category']}",
        })
    return out


def old_site_candidates(dump):
    t = read_dump_tables(dump, {"vendordata", "vendors", "investors"})
    out = []
    for r in t["vendordata"]:
        name = (r.get("name") or "").strip()
        if not name or name.lower() in OLD_SITE_SKIP:
            continue
        codes = [c.strip() for c in (r.get("country_code") or "").split(",") if c.strip()]
        founded = r.get("founded")
        out.append({
            "source": "old_site", "source_brand_id": None, "name": name,
            "website": r.get("website") or (f"https://{r['website_simplified']}" if r.get("website_simplified") else None),
            "linkedin_url": r.get("url"), "crunchbase_url": reg.crunchbase_url(r.get("crunchbase_url")),
            "hq_country": reg.normalize_country(codes[0]) if codes else None,
            "founded_year": int(founded) if (founded or "").isdigit() else None,
            "description": reg.excerpt(r.get("about")), "description_source": reg.LINKEDIN_CREDIT if r.get("about") else None,
            "mapped": [], "offering": [], "company_type": None,
            "keyword_text": " ".join(filter(None, [r.get("about"), r.get("specialties"), r.get("slogan")])),
            "status": "active", "acquired_by": None,
            "investors": [{"name": n, "source": "old_site", "relation": "investor"} for n in _json_list(r.get("investors"))],
            "logo_data": None, "logo_source": None, "unmapped_category": None,
        })
    for r in t["vendors"]:
        name = (r.get("vendor_name") or "").strip()
        if not name or "test" in (r.get("analyst_comments") or "").lower() or name.lower() == "cyberfuturists":
            continue
        cats = _json_list(r.get("categories"))
        out.append({
            "source": "old_site", "source_brand_id": None, "name": name, "website": r.get("website"),
            "linkedin_url": r.get("linkedin_url"), "crunchbase_url": None, "hq_country": None,
            "founded_year": int(r["founding_year"]) if (r.get("founding_year") or "").isdigit() else None,
            "description": reg.excerpt(r.get("description")), "description_source": "vendor" if r.get("description") else None,
            "mapped": [], "offering": [], "company_type": None,
            "keyword_text": " ".join(filter(None, [r.get("description"), " ".join(cats)])),
            "status": "acquired" if (r.get("stage") or "").lower() == "acquired" else "active",
            "acquired_by": "Proofpoint" if name.lower() == "hornetsecurity" else None,
            "investors": [], "logo_data": None, "logo_source": None, "unmapped_category": None,
            "old_request": {"company": name, "website": r.get("website"),
                            "email": (json.loads(r["submitted_by"]).get("email") if r.get("submitted_by") else None)},
        })
    return out, t["investors"]


# ---------------------------------------------------------------- tags

def build_tags(cand, tags):
    chosen = OrderedDict()
    for i, slug in enumerate(cand["mapped"]):
        if slug in tags:
            chosen[slug] = {"slug": slug, "source": "source_map", "primary": i == 0}
    caps = [s for s in chosen if tags[s]["facet"] == "capability"]
    for slug, _n in reg.keyword_tags(cand["keyword_text"], tags, facets=("capability",)):
        if len(caps) >= 5:
            break
        if slug not in chosen:
            chosen[slug] = {"slug": slug, "source": "keyword", "primary": not caps}
            caps.append(slug)
    for slug in cand["offering"]:
        chosen.setdefault(slug, {"slug": slug, "source": "source_map"})
    for slug, _n in reg.keyword_tags(cand["keyword_text"], tags, facets=("offering",)):
        chosen.setdefault(slug, {"slug": slug, "source": "keyword"})
    ctype = cand.get("company_type") or "specialist"
    chosen[ctype] = {"slug": ctype, "source": "source_map" if cand.get("company_type") else "keyword"}
    return list(chosen.values())


def merge(into, other):
    """Two sources describe one company: keep the first source's facts, add the rest."""
    for k in ("website", "linkedin_url", "crunchbase_url", "hq_country", "founded_year", "description",
              "description_source", "logo_data", "logo_source"):
        if not into.get(k) and other.get(k):
            into[k] = other[k]
    into["keyword_text"] = f"{into['keyword_text']} {other['keyword_text']}"
    into["mapped"] += [t for t in other["mapped"] if t not in into["mapped"]]
    into["offering"] += [t for t in other["offering"] if t not in into["offering"]]
    into["company_type"] = into.get("company_type") or other.get("company_type")
    into["investors"] += other["investors"]
    into["sources"].append(other["source"])
    if other.get("old_request"):
        into["old_request"] = other["old_request"]
    if other["status"] == "acquired":
        into["status"], into["acquired_by"] = "acquired", into.get("acquired_by") or other.get("acquired_by")


# ---------------------------------------------------------------- main

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--market", type=int, required=True)
    ap.add_argument("--old-site", help="path to the old cyberfuturists.com pg_dumpall (.gz is fine)")
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--load-tags-only", action="store_true")
    ap.add_argument("--no-logos", action="store_true", help="skip fetching logos for new brands")
    args = ap.parse_args()

    from app.database import get_database_instance
    conn = get_database_instance()._temp_get_connection()
    try:
        market = reg.load_registry(conn, args.market, public_only=False)
        if not market:
            sys.exit(f"market {args.market} is not a registry (config.kind = 'registry')")
        print("tags:", reg.load_tags(conn))
        if args.load_tags_only:
            if args.apply:
                conn.commit()
            else:
                conn.rollback()
            return 0
        tags = reg.tag_index(conn)

        cands = []
        for source, env, source_market in SOURCES:
            dsn = os.environ.get(env)
            if not dsn:
                sys.exit(f"{env} is not set")
            with create_engine(dsn, pool_pre_ping=True).connect() as rc:
                cands += market_candidates(rc, source, source_market)
        old_investors = []
        if args.old_site:
            oc, old_investors = old_site_candidates(args.old_site)
            cands += oc
        print(f"candidates: {len(cands)} "
              + str({s: sum(1 for c in cands if c['source'] == s) for s in ('aisocnews', 'aisecwire', 'ctem', 'old_site')}))

        # One entry per company: same domain, then same LinkedIn page.
        merged, by_dom, by_li = [], {}, {}
        skipped = []
        for c in cands:
            if reg.is_blocked(c["name"], c.get("website")):
                skipped.append(f"{c['name']} (blocked)")
                continue
            if c.get("hq_country") in reg.EXCLUDED_COUNTRIES:
                skipped.append(f"{c['name']} ({c['hq_country']})")
                continue
            dom, li = reg.domain_of(c.get("website")), reg.linkedin_key(c.get("linkedin_url"))
            hit = by_dom.get(dom) if dom else None
            hit = hit or (by_li.get(li) if li else None)
            if hit:
                merge(hit, c)
                continue
            c["sources"] = [c["source"]]
            merged.append(c)
            if dom:
                by_dom[dom] = c
            if li:
                by_li[li] = c
        print(f"distinct companies: {len(merged)}; skipped: {len(skipped)} {skipped}")

        stats = {"created": 0, "updated": 0, "held_for_review": 0, "untagged": 0, "warnings": 0}
        listed_ids, new_without_logo = set(), []
        for c in merged:
            brand_id, how = reg.find_brand(conn, website=c.get("website"), linkedin_url=c.get("linkedin_url"),
                                           name=c["name"])
            if c["name"] in GROUP_UNITS:
                c["company_type"] = "group-unit"
            if not c.get("hq_country") and c["name"] in ANALYST_COUNTRIES:
                c["hq_country"] = ANALYST_COUNTRIES[c["name"]]
            tag_list = build_tags(c, tags)
            if c["name"] in ANALYST_TAGS and not any(
                    tags[t["slug"]]["facet"] == "capability" for t in tag_list if t["slug"] in tags):
                tag_list = [{"slug": s, "source": "analyst", "primary": i == 0}
                            for i, s in enumerate(ANALYST_TAGS[c["name"]])] + tag_list
            spec = {
                "display_name": c["name"], "website": c.get("website"), "linkedin_url": c.get("linkedin_url"),
                "crunchbase_url": c.get("crunchbase_url"), "hq_country": c.get("hq_country"),
                "founded_year": c.get("founded_year"), "description": c.get("description"),
                "description_source": c.get("description_source"), "tags": tag_list,
                "status": c["status"], "acquired_by": c.get("acquired_by"),
                "origin": {"source": c["sources"][0], "sources": c["sources"],
                           "source_brand_id": c.get("source_brand_id")},
                "tracked_at": [TRACKED[s] for s in dict.fromkeys(c["sources"]) if s in TRACKED],
                "investors": c["investors"], "logo_data": c.get("logo_data"), "logo_source": c.get("logo_source"),
            }
            if how == "name":
                # A same-named brand may be another company: the analyst decides.
                listed = conn.execute(text("""SELECT 1 FROM bw_market_brands
                        WHERE market_id = :m AND brand_id = :b"""), {"m": args.market, "b": brand_id}).first()
                if not listed:
                    reg.raise_task(conn, args.market, "registry_match",
                                   f"Same name, different website: is '{c['name']}' ({reg.domain_of(c.get('website'))}) "
                                   f"the existing brand {brand_id}?",
                                   brand_id=brand_id, source_ref={"spec": spec, "candidate_brand_id": brand_id})
                    stats["held_for_review"] += 1
                    continue
            result = reg.add_listing(conn, args.market, spec, brand_id=brand_id)
            listed_ids.add(result["brand_id"])
            stats["created" if result["created"] else "updated"] += 1
            stats["warnings"] += len(result["warnings"])
            for w in result["warnings"]:
                print(f"  warning {c['name']}: {w}")
            if result["created"] and not c.get("logo_data"):
                new_without_logo.append((result["brand_id"], c.get("website")))
            if c.get("unmapped_category"):
                print(f"  unmapped category for {c['name']}: {c['unmapped_category']}")
            if not any(t["slug"] in tags and tags[t["slug"]]["facet"] == "capability" for t in tag_list):
                reg.raise_task(conn, args.market, "registry_match",
                               f"No capability tag: {c['name']}. Pick tags on the listing.",
                               brand_id=result["brand_id"], severity="low")
                stats["untagged"] += 1
            if c.get("old_request"):
                req = c["old_request"]
                if not conn.execute(text("""SELECT 1 FROM market_vendor_requests WHERE market_id = :m
                                             AND source = 'old_site' AND lower(company) = lower(:c)"""),
                                    {"m": args.market, "c": req["company"]}).first():
                    conn.execute(text("""
                        INSERT INTO market_vendor_requests
                            (market_id, company, website, email, note, source, status, brand_id, decided_at, decided_by,
                             payload, notified)
                        VALUES (:m, :c, :w, :e, 'Submitted on the old cyberfuturists.com site, 2026-03-23',
                                'old_site', 'approved', :b, NOW(), 'registry import', '{}'::jsonb, TRUE)
                    """), {"m": args.market, "c": req["company"], "w": req["website"], "e": req["email"],
                           "b": result["brand_id"]})

        # Vendors no longer on a source market keep their listing but lose that link.
        for bid, regjson in conn.execute(text("""SELECT brand_id, baseline->'registry' FROM bw_market_brands
                                                 WHERE market_id = :m AND role = 'vendor'"""),
                                         {"m": args.market}).fetchall():
            if bid not in listed_ids and regjson and regjson.get("tracked_at"):
                regjson["tracked_at"] = []
                conn.execute(text("""UPDATE bw_market_brands
                                        SET baseline = jsonb_set(baseline, '{registry}', CAST(:r AS JSONB))
                                      WHERE market_id = :m AND brand_id = :b"""),
                             {"r": json.dumps(regjson), "m": args.market, "b": bid})

        if old_investors:
            published = 0
            for r in old_investors:
                raw = (r.get("firm_name") or "").strip()
                if not raw:
                    continue
                key = raw.lower()
                name = INVESTOR_FIXES.get(key, INVESTOR_SAME.get(key, raw))
                iid = reg.investor_for(conn, name, investor_type="vc", website=r.get("website_url"), is_public=True)
                conn.execute(text("""
                    UPDATE bw_investors SET is_public = TRUE, investor_type = CASE WHEN investor_type = 'other'
                           THEN 'vc' ELSE investor_type END, website_url = COALESCE(website_url, :w),
                           aliases = ARRAY(SELECT DISTINCT unnest(aliases || ARRAY[:k])), updated_at = NOW()
                     WHERE id = :i"""), {"w": r.get("website_url"), "k": reg._normalize_investor(raw), "i": iid})
            published = conn.execute(text("SELECT COUNT(*) FROM bw_investors WHERE is_public")).scalar()
            print(f"old-site investors: {len(old_investors)} rows, {published} public investors")

        print("listings:", stats)
        print("investors:", conn.execute(text("SELECT COUNT(*), COUNT(*) FILTER (WHERE is_public) FROM bw_investors")).fetchone(),
              "links:", conn.execute(text("SELECT COUNT(*) FROM bw_investor_links")).scalar())
        print("registry vendors:", conn.execute(text("""SELECT COUNT(*) FROM bw_market_brands
                                                         WHERE market_id = :m AND role = 'vendor'"""), {"m": args.market}).scalar())
        if args.apply:
            conn.commit()
            print("applied")
        else:
            conn.rollback()
            print("dry run: nothing written")
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

    if args.apply and not args.no_logos and new_without_logo:
        fetch_logos(new_without_logo)
    return 0


def fetch_logos(todo):
    """Logos for new brands that no source had, from their own websites (no paid calls)."""
    from concurrent.futures import ThreadPoolExecutor
    from fetch_vendor_logos import find_mark, _google_default_fingerprint
    from app.database import get_database_instance

    google_default = _google_default_fingerprint()
    todo = [(b, w) for b, w in todo if w]
    with ThreadPoolExecutor(max_workers=6) as ex:
        found = list(ex.map(lambda bw: (bw[0], *find_mark(bw[1], google_default)), todo))
    conn = get_database_instance()._temp_get_connection()
    try:
        n = 0
        for bid, uri, src in found:
            if uri:
                conn.execute(text("""UPDATE bw_brands SET logo_data = :u, logo_source = :s, logo_fetched_at = NOW()
                                      WHERE id = :b AND logo_data IS NULL"""), {"u": uri, "s": src, "b": bid})
                n += 1
        conn.commit()
        print(f"logos: {n} of {len(todo)} found")
    finally:
        conn.close()


if __name__ == "__main__":
    sys.exit(main())
