"""Cyberfuturists registry: a list-only market of vendors, tags and investors.

Spec: docs/CYBERFUTURISTS_REGISTRY_SPEC.md.

A registry is a ``bw_markets`` row with ``config.kind = 'registry'``. The market
tick skips it, its vendors have collection switched off, and the public only
sees it as JSON built from the allow-list in ``vendor_row``. Vendors are
copied in by ``scripts/registry_sync.py`` and through the submission form.
"""
from __future__ import annotations

import json
import logging
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

from sqlalchemy import text

from app.services.market_lists import _normalize_investor, envelope

logger = logging.getLogger(__name__)

TAGS_FILE = Path(__file__).resolve().parents[2] / "data" / "registry_tags.yaml"
DESCRIPTION_MAX = 300
LINKEDIN_CREDIT = "From the company's LinkedIn page"

# ---------------------------------------------------------------- countries

# name -> (ISO code, region). Region is for filtering only (spec 4.4).
_EU = "Europe"
_NA = "North America"
_IL = "Israel"
_AP = "Asia-Pacific"
_OT = "Other"
COUNTRIES: Dict[str, Tuple[str, str]] = {
    "Albania": ("AL", _EU), "Austria": ("AT", _EU), "Belgium": ("BE", _EU),
    "Bosnia and Herzegovina": ("BA", _EU), "Bulgaria": ("BG", _EU), "Croatia": ("HR", _EU),
    "Cyprus": ("CY", _EU), "Czech Republic": ("CZ", _EU), "Denmark": ("DK", _EU),
    "Estonia": ("EE", _EU), "Finland": ("FI", _EU), "France": ("FR", _EU),
    "Germany": ("DE", _EU), "Greece": ("GR", _EU), "Hungary": ("HU", _EU),
    "Iceland": ("IS", _EU), "Ireland": ("IE", _EU), "Italy": ("IT", _EU),
    "Kosovo": ("XK", _EU), "Latvia": ("LV", _EU), "Liechtenstein": ("LI", _EU),
    "Lithuania": ("LT", _EU), "Luxembourg": ("LU", _EU), "Malta": ("MT", _EU),
    "Moldova": ("MD", _EU), "Monaco": ("MC", _EU), "Montenegro": ("ME", _EU),
    "Netherlands": ("NL", _EU), "North Macedonia": ("MK", _EU), "Norway": ("NO", _EU),
    "Poland": ("PL", _EU), "Portugal": ("PT", _EU), "Romania": ("RO", _EU),
    "Serbia": ("RS", _EU), "Slovakia": ("SK", _EU), "Slovenia": ("SI", _EU),
    "Spain": ("ES", _EU), "Sweden": ("SE", _EU), "Switzerland": ("CH", _EU),
    "Ukraine": ("UA", _EU), "United Kingdom": ("GB", _EU),
    "United States": ("US", _NA), "Canada": ("CA", _NA),
    "Israel": ("IL", _IL),
    "Australia": ("AU", _AP), "New Zealand": ("NZ", _AP), "Singapore": ("SG", _AP),
    "India": ("IN", _AP), "Japan": ("JP", _AP), "South Korea": ("KR", _AP),
    "Taiwan": ("TW", _AP), "Hong Kong": ("HK", _AP), "China": ("CN", _AP),
    "Vietnam": ("VN", _AP), "Malaysia": ("MY", _AP), "Indonesia": ("ID", _AP),
    "Philippines": ("PH", _AP), "Thailand": ("TH", _AP),
    "Türkiye": ("TR", _OT), "United Arab Emirates": ("AE", _OT), "Saudi Arabia": ("SA", _OT),
    "Bahrain": ("BH", _OT), "Qatar": ("QA", _OT), "Jordan": ("JO", _OT), "Egypt": ("EG", _OT),
    "South Africa": ("ZA", _OT), "Nigeria": ("NG", _OT), "Kenya": ("KE", _OT),
    "Brazil": ("BR", _OT), "Mexico": ("MX", _OT), "Argentina": ("AR", _OT),
    "Chile": ("CL", _OT), "Colombia": ("CO", _OT),
    "Russia": ("RU", _OT), "Belarus": ("BY", _OT),
}
_ALIASES = {
    "the netherlands": "Netherlands", "holland": "Netherlands",
    "slovakia (slovak republic)": "Slovakia", "czechia": "Czech Republic",
    "turkey": "Türkiye", "uk": "United Kingdom", "great britain": "United Kingdom",
    "england": "United Kingdom", "scotland": "United Kingdom", "usa": "United States",
    "us": "United States", "united states of america": "United States",
    "uae": "United Arab Emirates", "korea, republic of": "South Korea",
    "russian federation": "Russia",
}
_BY_CODE = {code: name for name, (code, _r) in COUNTRIES.items()}
_BY_LOWER = {name.lower(): name for name in COUNTRIES}
# Spec 4.4 / Q3: companies headquartered here are not listed.
EXCLUDED_COUNTRIES = {"Russia", "Belarus"}
# Standing rule for every market: never list these or what they own.
BLOCKED_NAMES = ("darktrace", "qualys")


def normalize_country(value: Optional[str]) -> Optional[str]:
    """One spelling per country, from a name or an ISO code; None if unknown."""
    v = (value or "").strip()
    if not v:
        return None
    if len(v) == 2 and v.upper() in _BY_CODE:
        return _BY_CODE[v.upper()]
    low = v.lower()
    return _BY_LOWER.get(low) or _ALIASES.get(low)


def region_of(country: Optional[str]) -> Optional[str]:
    hit = COUNTRIES.get(country or "")
    return hit[1] if hit else None


# ---------------------------------------------------------------- identifiers

def domain_of(url: Optional[str]) -> Optional[str]:
    u = (url or "").strip().lower()
    if not u:
        return None
    u = re.sub(r"^[a-z]+://", "", u)
    u = re.sub(r"^www\.", "", u)
    return u.split("/")[0].split("?")[0].split(":")[0] or None


def linkedin_key(url: Optional[str]) -> Optional[str]:
    """``linkedin.com/company/<slug>`` without scheme, www, query or trailing slash."""
    u = (url or "").strip().lower()
    m = re.search(r"linkedin\.com/(company|school|showcase)/([^/?#]+)", u)
    return f"linkedin.com/{m.group(1)}/{m.group(2)}" if m else None


def name_key(name: Optional[str]) -> str:
    n = (name or "").lower()
    n = re.sub(r"\b(gmbh|ltd|limited|inc|llc|sa|sas|ag|bv|b\.v\.|oy|ab|as|spa|s\.p\.a\.|plc|corp|corporation|co)\b\.?", " ", n)
    return re.sub(r"[^a-z0-9]+", "", n)


def slugify(name: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", (name or "").lower()).strip("-")
    return s or "vendor"


def crunchbase_url(url_or_slug: Optional[str]) -> Optional[str]:
    v = (url_or_slug or "").strip()
    if not v:
        return None
    m = re.search(r"crunchbase\.com/organization/([^/?#]+)", v)
    slug = m.group(1) if m else (v if re.fullmatch(r"[a-z0-9-]+", v) else None)
    return f"https://www.crunchbase.com/organization/{slug}" if slug else None


def excerpt(description: Optional[str], limit: int = DESCRIPTION_MAX) -> Optional[str]:
    """At most two sentences and ``limit`` characters (spec 4.7)."""
    d = re.sub(r"\s+", " ", (description or "")).strip()
    if not d:
        return None
    sentences = re.split(r"(?<=[.!?])\s+", d)
    out = ""
    for s in sentences[:2]:
        cand = f"{out} {s}".strip()
        if len(cand) > limit:
            break
        out = cand
    if not out:  # first sentence alone is too long: cut at a word
        out = d[:limit].rsplit(" ", 1)[0].rstrip(",;:") + "…"
    return out


def is_blocked(name: Optional[str], website: Optional[str] = None) -> bool:
    hay = f"{name or ''} {website or ''}".lower()
    return any(b in hay for b in BLOCKED_NAMES)


# ---------------------------------------------------------------- markets

def is_registry(market: Optional[Dict[str, Any]]) -> bool:
    cfg = (market or {}).get("config") or {}
    if isinstance(cfg, str):
        try:
            cfg = json.loads(cfg)
        except ValueError:
            cfg = {}
    return isinstance(cfg, dict) and cfg.get("kind") == "registry"


def load_registry(conn, market_id: int, *, public_only: bool = True) -> Optional[Dict[str, Any]]:
    row = conn.execute(text("""
        SELECT id, name, slug, config, is_public, inclusion_criteria, exclusion_criteria
          FROM bw_markets WHERE id = :m
    """), {"m": market_id}).mappings().first()
    if not row or not is_registry(dict(row)):
        return None
    if public_only and not row["is_public"]:
        return None
    return dict(row)


# ---------------------------------------------------------------- tags

def load_tags(conn, path: Path = TAGS_FILE) -> Dict[str, int]:
    """Upsert the tag list from the YAML file. Tags no longer in the file stay
    (removing one would silently drop vendors' tags); the summary lists them."""
    import yaml

    data = yaml.safe_load(Path(path).read_text())
    seen = set()
    order = 0

    def upsert(facet, slug, label, parent_id=None, terms=()):
        nonlocal order
        order += 1
        seen.add((facet, slug))
        return conn.execute(text("""
            INSERT INTO bw_tags (facet, slug, label, parent_id, match_terms, sort_order)
            VALUES (:f, :s, :l, :p, :t, :o)
            ON CONFLICT (facet, slug) DO UPDATE
               SET label = EXCLUDED.label, parent_id = EXCLUDED.parent_id,
                   match_terms = EXCLUDED.match_terms, sort_order = EXCLUDED.sort_order
            RETURNING id
        """), {"f": facet, "s": slug, "l": label, "p": parent_id,
               "t": list(terms or []), "o": order}).scalar()

    for area in data.get("capability") or []:
        area_id = upsert("capability", area["slug"], area["label"], None, area.get("match_terms"))
        for cap in area.get("children") or []:
            upsert("capability", cap["slug"], cap["label"], area_id, cap.get("match_terms"))
    for facet in ("offering", "company_type"):
        for t in data.get(facet) or []:
            upsert(facet, t["slug"], t["label"], None, t.get("match_terms"))
    existing = conn.execute(text("SELECT facet, slug FROM bw_tags")).fetchall()
    stale = sorted(f"{f}:{s}" for f, s in existing if (f, s) not in seen)
    return {"tags": len(seen), "not_in_file": len(stale), "stale": stale}


def tag_index(conn) -> Dict[str, Dict[str, Any]]:
    """slug -> tag row, with the area's slug and label for capabilities."""
    rows = conn.execute(text("""
        SELECT t.id, t.facet, t.slug, t.label, t.parent_id, t.match_terms, t.sort_order,
               p.slug AS area_slug, p.label AS area_label
          FROM bw_tags t LEFT JOIN bw_tags p ON p.id = t.parent_id
         ORDER BY t.sort_order
    """)).mappings().all()
    return {r["slug"]: dict(r) for r in rows}


def _term_re(term: str):
    return re.compile(r"(?<![a-z0-9])" + re.escape(term.lower()) + r"(?![a-z0-9])")


def keyword_tags(text_: str, tags: Dict[str, Dict[str, Any]],
                 facets: Iterable[str] = ("capability", "offering")) -> List[Tuple[str, int]]:
    """Tags whose terms appear in the text: two different terms, or the exact
    label once. Returns (slug, number of matching terms), most matches first,
    ties in tag-list order. Area tags are not matched; capabilities are."""
    hay = (text_ or "").lower()
    if not hay:
        return []
    out = []
    for slug, t in tags.items():
        if t["facet"] not in facets:
            continue
        if t["facet"] == "capability" and t["parent_id"] is None:
            continue
        hits = sum(1 for term in (t["match_terms"] or []) if _term_re(term).search(hay))
        label_hit = bool(_term_re(t["label"]).search(hay))
        if hits >= 2 or label_hit:
            out.append((slug, max(hits, 1), t["sort_order"]))
    out.sort(key=lambda x: (-x[1], x[2]))
    return [(s, n) for s, n, _o in out]


# ---------------------------------------------------------------- matching

def find_brand(conn, *, website: Optional[str] = None, linkedin_url: Optional[str] = None,
               name: Optional[str] = None) -> Tuple[Optional[int], Optional[str]]:
    """(brand_id, how) for an existing brand: 'domain', 'linkedin', or 'name'.

    A 'name' match is only a candidate: callers raise a review task rather than
    attaching, because a same-named brand may be an unrelated company.
    """
    dom = domain_of(website)
    if dom:
        bid = conn.execute(text("""
            SELECT brand_id FROM bw_vendor_identifiers
             WHERE kind = 'domain' AND valid_to IS NULL
               AND regexp_replace(lower(normalized_value), '^www\\.', '') = :d
             ORDER BY id LIMIT 1"""), {"d": dom}).scalar()
        if bid:
            return bid, "domain"
    lk = linkedin_key(linkedin_url)
    if lk:
        rows = conn.execute(text("""
            SELECT brand_id, normalized_value FROM bw_vendor_identifiers
             WHERE kind = 'linkedin_company_url' AND valid_to IS NULL
               AND normalized_value ILIKE :p"""), {"p": f"%{lk.split('/')[-1]}%"}).fetchall()
        for bid, val in rows:
            if linkedin_key(val) == lk:
                return bid, "linkedin"
    nk = name_key(name)
    if nk:
        for bid, dn in conn.execute(text("SELECT id, display_name FROM bw_brands")).fetchall():
            if name_key(dn) == nk:
                return bid, "name"
    return None, None


# ---------------------------------------------------------------- add

def _identifier(conn, brand_id: int, kind: str, normalized: str, display: str,
                provenance: Dict[str, Any]) -> bool:
    """Insert an identifier the brand does not have; skip one another brand owns."""
    owner = conn.execute(text("""
        SELECT brand_id FROM bw_vendor_identifiers
         WHERE kind = :k AND normalized_value = :n AND valid_to IS NULL
    """), {"k": kind, "n": normalized}).scalar()
    if owner is not None:
        return False
    conn.execute(text("""
        INSERT INTO bw_vendor_identifiers (brand_id, kind, normalized_value, display_value, provenance)
        VALUES (:b, :k, :n, :d, CAST(:p AS JSONB))
    """), {"b": brand_id, "k": kind, "n": normalized, "d": display, "p": json.dumps(provenance)})
    return True


def _unique_slug(conn, name: str) -> str:
    base = slugify(name)
    slug, n = base, 1
    while conn.execute(text("SELECT 1 FROM bw_brands WHERE name = :s"), {"s": slug}).first():
        n += 1
        slug = f"{base}-{n}"
    return slug


def add_listing(conn, market_id: int, spec: Dict[str, Any],
                brand_id: Optional[int] = None) -> Dict[str, Any]:
    """Create or update one registry listing (spec 6.3). Does not commit.

    With ``brand_id`` the brand itself is left as it is. Without it a new
    brand is created switched off. Only empty fields are filled on an existing
    listing. Nothing here touches keywords, query terms, social accounts,
    collection schedules or paid reads.
    """
    warnings: List[str] = []
    name = (spec.get("display_name") or "").strip()
    if not name:
        raise ValueError("display_name is required")
    if is_blocked(name, spec.get("website")):
        raise ValueError(f"{name} is on the blocked list")
    created = False
    if brand_id is None:
        brand_id = conn.execute(text("""
            INSERT INTO bw_brands (name, display_name, brand_keywords, enabled, logo_data, logo_source,
                                   logo_fetched_at)
            VALUES (:s, :n, '[]'::jsonb, FALSE, :logo, :lsrc, CASE WHEN :logo IS NULL THEN NULL ELSE NOW() END)
            RETURNING id
        """), {"s": _unique_slug(conn, name), "n": name, "logo": spec.get("logo_data"),
               "lsrc": spec.get("logo_source")}).scalar()
        created = True

    tags = tag_index(conn)
    wanted = [t for t in (spec.get("tags") or []) if t.get("slug") in tags]
    for t in spec.get("tags") or []:
        if t.get("slug") not in tags:
            warnings.append(f"unknown tag {t.get('slug')}")
    primary = next((t["slug"] for t in wanted if t.get("primary")), None)
    area = label = None
    if primary:
        pt = tags[primary]
        if pt["parent_id"] is None:
            area, label = pt["label"], None
        else:
            area, label = pt["area_label"], pt["label"]

    registry_part = {k: spec.get(k) for k in (
        "hq_country", "founded_year", "description", "description_source", "origin", "tracked_at")}
    registry_part["reviewed_at"] = spec.get("reviewed_at")
    existing = conn.execute(text("""
        SELECT id, baseline FROM bw_market_brands WHERE market_id = :m AND brand_id = :b
    """), {"m": market_id, "b": brand_id}).mappings().first()
    if existing:
        base = existing["baseline"] or {}
        cur = dict(base.get("registry") or {})
        for k, v in registry_part.items():
            if k == "tracked_at" and v is not None:
                cur[k] = v  # the sync owns this list
            elif cur.get(k) in (None, "", []) and v not in (None, "", []):
                cur[k] = v
        base["registry"] = cur
        conn.execute(text("""
            UPDATE bw_market_brands
               SET baseline = CAST(:bl AS JSONB),
                   category = COALESCE(category, :cat), sub_category = COALESCE(sub_category, :sub),
                   collection_enabled = FALSE, social_collection_enabled = FALSE, updated_at = NOW()
             WHERE id = :id
        """), {"bl": json.dumps(base, default=str), "cat": area, "sub": label, "id": existing["id"]})
    else:
        conn.execute(text("""
            INSERT INTO bw_market_brands
                (market_id, brand_id, role, sort_order, collection_enabled, social_collection_enabled,
                 social_collection_config, category, sub_category, baseline)
            VALUES (:m, :b, 'vendor',
                    (SELECT COALESCE(MAX(sort_order), 0) + 1 FROM bw_market_brands WHERE market_id = :m),
                    FALSE, FALSE, '{}'::jsonb, :cat, :sub, CAST(:bl AS JSONB))
        """), {"m": market_id, "b": brand_id, "cat": area, "sub": label,
               "bl": json.dumps({"registry": registry_part}, default=str)})

    prov = {"source": "registry", "origin": (spec.get("origin") or {}).get("source"),
            "added": datetime.now(timezone.utc).date().isoformat()}
    dom = domain_of(spec.get("website"))
    idents = []
    if dom:
        idents += [("domain", dom, dom),
                   ("website_url", spec["website"].strip().rstrip("/").lower(), spec["website"].strip())]
    if spec.get("linkedin_url"):
        idents.append(("linkedin_company_url", spec["linkedin_url"].strip().rstrip("/").lower(),
                       spec["linkedin_url"].strip()))
    cb = crunchbase_url(spec.get("crunchbase_url"))
    if cb:
        idents.append(("crunchbase_url", cb, cb))
    for kind, norm, disp in idents:
        has = conn.execute(text("""SELECT 1 FROM bw_vendor_identifiers
                                    WHERE brand_id = :b AND kind = :k AND valid_to IS NULL"""),
                           {"b": brand_id, "k": kind}).first()
        if not has and not _identifier(conn, brand_id, kind, norm, disp, prov):
            warnings.append(f"{kind} {norm} belongs to another brand")

    have_primary = conn.execute(text(
        "SELECT 1 FROM bw_brand_tags WHERE brand_id = :b AND is_primary"), {"b": brand_id}).first()
    current = {r[0]: r[1] for r in conn.execute(text("""
        SELECT t.slug, t.facet FROM bw_brand_tags bt JOIN bw_tags t ON t.id = bt.tag_id
         WHERE bt.brand_id = :b"""), {"b": brand_id}).fetchall()}
    if existing and any(f == "capability" for f in current.values()):
        # An already-tagged listing only gains tags mapped from a source
        # category, so a tag the analyst removed is not put back every week.
        wanted = [t for t in wanted if t.get("source") in ("source_map", "vendor", "analyst")
                  and tags[t["slug"]]["facet"] != "company_type"]
    elif any(f == "company_type" for f in current.values()):
        wanted = [t for t in wanted if tags[t["slug"]]["facet"] != "company_type"]
    for t in wanted:
        is_p = bool(t.get("primary")) and not have_primary
        conn.execute(text("""
            INSERT INTO bw_brand_tags (brand_id, tag_id, source, is_primary)
            VALUES (:b, :t, :s, :p) ON CONFLICT (brand_id, tag_id) DO NOTHING
        """), {"b": brand_id, "t": tags[t["slug"]]["id"], "s": t.get("source") or "analyst", "p": is_p})
        if is_p:
            have_primary = True

    status = spec.get("status") or "active"
    conn.execute(text("""
        INSERT INTO bw_market_vendor_controls (market_id, brand_id, status, acquired_by, updated_by)
        VALUES (:m, :b, :s, :a, 'registry')
        ON CONFLICT (market_id, brand_id) DO UPDATE
           SET status = EXCLUDED.status, acquired_by = COALESCE(EXCLUDED.acquired_by,
               bw_market_vendor_controls.acquired_by), updated_at = NOW()
    """), {"m": market_id, "b": brand_id, "s": status, "a": spec.get("acquired_by")})

    for inv in spec.get("investors") or []:
        link_investor(conn, brand_id, inv["name"], source=inv.get("source", "manual"),
                      relation=inv.get("relation", "investor"))
    return {"brand_id": brand_id, "created": created, "warnings": warnings}


# ---------------------------------------------------------------- investors

_TRUNCATION = re.compile(r"^\+ ?\d+ other investors?$", re.I)


def _unique_investor_slug(conn, name: str) -> str:
    base = slugify(name)
    slug, n = base, 1
    while conn.execute(text("SELECT 1 FROM bw_investors WHERE slug = :s"), {"s": slug}).first():
        n += 1
        slug = f"{base}-{n}"
    return slug


def investor_for(conn, raw_name: str, *, create: bool = True, investor_type: str = "other",
                 website: Optional[str] = None, is_public: bool = False) -> Optional[int]:
    """The investor a name belongs to, created private if unknown."""
    key = _normalize_investor(raw_name)
    if not key or _TRUNCATION.match(raw_name.strip()):
        return None
    iid = conn.execute(text("SELECT id FROM bw_investors WHERE :k = ANY(aliases) ORDER BY id LIMIT 1"),
                       {"k": key}).scalar()
    if iid or not create:
        return iid
    return conn.execute(text("""
        INSERT INTO bw_investors (slug, display_name, investor_type, website_url, aliases, is_public)
        VALUES (:s, :n, :t, :w, ARRAY[:k], :pub) RETURNING id
    """), {"s": _unique_investor_slug(conn, raw_name.strip()), "n": raw_name.strip(), "t": investor_type,
           "w": website, "k": key, "pub": is_public}).scalar()


def link_investor(conn, brand_id: int, raw_name: str, *, source: str,
                  relation: str = "investor") -> bool:
    iid = investor_for(conn, raw_name)
    if not iid:
        return False
    conn.execute(text("""
        INSERT INTO bw_investor_links (investor_id, brand_id, relation, source)
        VALUES (:i, :b, :r, :s)
        ON CONFLICT (investor_id, brand_id, source) DO UPDATE
           SET relation = CASE WHEN EXCLUDED.relation = 'lead' THEN 'lead'
                               ELSE bw_investor_links.relation END
    """), {"i": iid, "b": brand_id, "r": relation, "s": source})
    return True


def merge_investor(conn, investor_id: int, into_id: int) -> None:
    if investor_id == into_id:
        raise ValueError("cannot merge an investor into itself")
    conn.execute(text("""
        INSERT INTO bw_investor_links (investor_id, brand_id, relation, source)
        SELECT :into, brand_id, relation, source FROM bw_investor_links WHERE investor_id = :i
        ON CONFLICT (investor_id, brand_id, source) DO NOTHING
    """), {"i": investor_id, "into": into_id})
    conn.execute(text("""
        UPDATE bw_investors SET aliases = ARRAY(SELECT DISTINCT unnest(aliases || (
               SELECT aliases FROM bw_investors WHERE id = :i))), updated_at = NOW()
         WHERE id = :into
    """), {"i": investor_id, "into": into_id})
    conn.execute(text("DELETE FROM bw_investors WHERE id = :i"), {"i": investor_id})


# ---------------------------------------------------------------- review tasks

def raise_task(conn, market_id: int, kind: str, message: str, *, brand_id: Optional[int] = None,
               source_ref: Optional[Dict[str, Any]] = None, severity: str = "medium") -> None:
    conn.execute(text("""
        INSERT INTO bw_review_tasks (market_id, brand_id, kind, severity, message, source_ref)
        VALUES (:m, :b, :k, :sev, :msg, CAST(:ref AS JSONB))
        ON CONFLICT DO NOTHING
    """), {"m": market_id, "b": brand_id, "k": kind, "sev": severity, "msg": message,
           "ref": json.dumps(source_ref or {}, default=str)})


# ---------------------------------------------------------------- public output

def _registry_rows(conn, market_id: int) -> List[Dict[str, Any]]:
    return [dict(r) for r in conn.execute(text("""
        SELECT b.id AS brand_id, b.name AS slug, b.display_name AS name,
               b.logo_data IS NOT NULL AS has_logo,
               mb.baseline->'registry' AS reg,
               COALESCE(c.status, 'active') AS status,
               (SELECT COALESCE(vi.display_value, vi.normalized_value) FROM bw_vendor_identifiers vi
                 WHERE vi.brand_id = b.id AND vi.kind = 'website_url' AND vi.valid_to IS NULL
                 ORDER BY vi.id LIMIT 1) AS website,
               (SELECT COALESCE(vi.display_value, vi.normalized_value) FROM bw_vendor_identifiers vi
                 WHERE vi.brand_id = b.id AND vi.kind = 'linkedin_company_url' AND vi.valid_to IS NULL
                 ORDER BY vi.id LIMIT 1) AS linkedin_url,
               (SELECT vi.normalized_value FROM bw_vendor_identifiers vi
                 WHERE vi.brand_id = b.id AND vi.kind = 'crunchbase_url' AND vi.valid_to IS NULL
                 ORDER BY vi.id LIMIT 1) AS crunchbase_url
          FROM bw_market_brands mb
          JOIN bw_brands b ON b.id = mb.brand_id
          LEFT JOIN bw_market_vendor_controls c ON c.market_id = mb.market_id AND c.brand_id = mb.brand_id
         WHERE mb.market_id = :m AND mb.role = 'vendor'
         ORDER BY lower(b.display_name)
    """), {"m": market_id}).mappings().all()]


def _tags_by_brand(conn, brand_ids: List[int]) -> Dict[int, List[Dict[str, Any]]]:
    out: Dict[int, List[Dict[str, Any]]] = {}
    if not brand_ids:
        return out
    for r in conn.execute(text("""
        SELECT bt.brand_id, bt.source, bt.is_primary, t.slug, t.label, t.facet, t.sort_order,
               p.slug AS area_slug, p.label AS area_label, t.parent_id
          FROM bw_brand_tags bt JOIN bw_tags t ON t.id = bt.tag_id
          LEFT JOIN bw_tags p ON p.id = t.parent_id
         WHERE bt.brand_id = ANY(:ids)
         ORDER BY bt.is_primary DESC, t.sort_order
    """), {"ids": brand_ids}).mappings().all():
        out.setdefault(r["brand_id"], []).append(dict(r))
    return out


def _investors_by_brand(conn, brand_ids: List[int]) -> Dict[int, List[Dict[str, Any]]]:
    out: Dict[int, List[Dict[str, Any]]] = {}
    if not brand_ids:
        return out
    for r in conn.execute(text("""
        SELECT l.brand_id, i.display_name AS name, i.slug, i.is_public,
               CASE WHEN bool_or(l.relation = 'lead') THEN 'lead' ELSE 'investor' END AS relation
          FROM bw_investor_links l JOIN bw_investors i ON i.id = l.investor_id
         WHERE l.brand_id = ANY(:ids)
         GROUP BY l.brand_id, i.id, i.display_name, i.slug, i.is_public
         ORDER BY i.display_name
    """), {"ids": brand_ids}).mappings().all():
        out.setdefault(r["brand_id"], []).append(
            {"name": r["name"], "slug": r["slug"] if r["is_public"] else None, "relation": r["relation"]})
    return out


def vendor_row(row: Dict[str, Any], tags: List[Dict[str, Any]], investors: List[Dict[str, Any]],
               logo_base: str) -> Dict[str, Any]:
    """The public allow-list (spec section 7). Nothing else leaves the app."""
    reg = row.get("reg") or {}
    if isinstance(reg, str):
        reg = json.loads(reg)
    primary = next((t for t in tags if t["is_primary"]), None)
    status = row.get("status") or "active"
    country = reg.get("hq_country")
    return {
        "slug": row["slug"],
        "name": row["name"],
        "website": row.get("website"),
        "linkedin_url": row.get("linkedin_url"),
        "crunchbase_url": row.get("crunchbase_url"),
        "logo_url": f"{logo_base}/{row['slug']}.png" if row.get("has_logo") else None,
        "description": reg.get("description"),
        "description_source": reg.get("description_source"),
        "primary_tag": ({"slug": primary["slug"], "label": primary["label"],
                         "area": primary["area_label"] or primary["label"]} if primary else None),
        "tags": [{"slug": t["slug"], "label": t["label"], "facet": t["facet"], "source": t["source"]}
                 for t in tags],
        "hq_country": country,
        "region": region_of(country),
        "founded_year": reg.get("founded_year"),
        "status": "active" if status == "incumbent" else status,
        "investors": investors,
        "tracked_at": reg.get("tracked_at") or [],
        "reviewed_at": reg.get("reviewed_at"),
    }


def directory(conn, market_id: int, *, tags: Optional[List[str]] = None, region: Optional[str] = None,
              country: Optional[str] = None, q: Optional[str] = None,
              logo_base: str = "") -> Dict[str, Any]:
    rows = _registry_rows(conn, market_id)
    ids = [r["brand_id"] for r in rows]
    tag_map = _tags_by_brand(conn, ids)
    inv_map = _investors_by_brand(conn, ids)
    out = [vendor_row(r, tag_map.get(r["brand_id"], []), inv_map.get(r["brand_id"], []), logo_base)
           for r in rows]
    want = [t for t in (tags or []) if t]
    if want:
        refresh_area_cache(conn)

        def has(v, slug):
            # An area tag also matches every vendor tagged with one of its capabilities.
            return any(t["slug"] == slug or _AREA_OF.get(t["slug"]) == slug for t in v["tags"])
        out = [v for v in out if all(has(v, s) for s in want)]
    if region:
        out = [v for v in out if (v["region"] or "").lower() == region.lower()]
    if country:
        c = normalize_country(country) or country
        out = [v for v in out if v["hq_country"] == c]
    if q:
        ql = q.lower()
        out = [v for v in out if ql in v["name"].lower()]
    filters = {"tag": want, "region": region, "country": country, "q": q}
    return envelope(out, total=len(out), page=1, page_size=max(len(out), 1), sort="name", filters=filters)


_AREA_OF: Dict[str, str] = {}


def refresh_area_cache(conn) -> None:
    _AREA_OF.clear()
    for slug, t in tag_index(conn).items():
        if t["facet"] == "capability" and t["area_slug"]:
            _AREA_OF[slug] = t["area_slug"]


def tags_summary(conn, market_id: int) -> Dict[str, Any]:
    counts = dict(conn.execute(text("""
        SELECT t.slug, COUNT(DISTINCT bt.brand_id)
          FROM bw_tags t
          JOIN bw_brand_tags bt ON bt.tag_id = t.id
          JOIN bw_market_brands mb ON mb.brand_id = bt.brand_id AND mb.market_id = :m AND mb.role = 'vendor'
         GROUP BY t.slug
    """), {"m": market_id}).fetchall())
    idx = tag_index(conn)
    facets: Dict[str, List[Dict[str, Any]]] = {"capability": [], "offering": [], "company_type": []}
    areas: Dict[str, Dict[str, Any]] = {}
    for slug, t in idx.items():
        if t["facet"] == "capability" and t["parent_id"] is None:
            areas[slug] = {"slug": slug, "label": t["label"], "count": 0, "capabilities": []}
            facets["capability"].append(areas[slug])
    area_members: Dict[str, set] = {}
    members = conn.execute(text("""
        SELECT bt.brand_id, t.slug, p.slug AS area
          FROM bw_brand_tags bt JOIN bw_tags t ON t.id = bt.tag_id
          LEFT JOIN bw_tags p ON p.id = t.parent_id
          JOIN bw_market_brands mb ON mb.brand_id = bt.brand_id AND mb.market_id = :m AND mb.role = 'vendor'
         WHERE t.facet = 'capability'
    """), {"m": market_id}).fetchall()
    for bid, slug, area in members:
        area_members.setdefault(area or slug, set()).add(bid)
    for slug, t in idx.items():
        if t["facet"] == "capability" and t["parent_id"] is not None:
            areas[t["area_slug"]]["capabilities"].append(
                {"slug": slug, "label": t["label"], "count": counts.get(slug, 0)})
        elif t["facet"] != "capability":
            facets[t["facet"]].append({"slug": slug, "label": t["label"], "count": counts.get(slug, 0)})
    for slug, a in areas.items():
        a["count"] = len(area_members.get(slug, set()))
    return {"data": facets, "meta": {"market_id": market_id}}


def investors_public(conn, market_id: int) -> Dict[str, Any]:
    rows = conn.execute(text("""
        SELECT i.slug, i.display_name AS name, i.investor_type AS type, i.website_url AS website,
               array_agg(DISTINCT b.name ORDER BY b.name) AS vendors,
               array_agg(DISTINCT b.name ORDER BY b.name) FILTER (WHERE l.relation = 'lead') AS led
          FROM bw_investors i
          JOIN bw_investor_links l ON l.investor_id = i.id
          JOIN bw_market_brands mb ON mb.brand_id = l.brand_id AND mb.market_id = :m AND mb.role = 'vendor'
          JOIN bw_brands b ON b.id = l.brand_id
         WHERE i.is_public
         GROUP BY i.id ORDER BY lower(i.display_name)
    """), {"m": market_id}).mappings().all()
    out = [{"slug": r["slug"], "name": r["name"], "type": r["type"], "website": r["website"],
            "vendors": list(r["vendors"] or []), "led": list(r["led"] or [])} for r in rows]
    return envelope(out, total=len(out), page=1, page_size=max(len(out), 1), sort="name",
                    filters={})


def logo_png(conn, market_id: int, slug: str) -> Optional[bytes]:
    import base64
    uri = conn.execute(text("""
        SELECT b.logo_data FROM bw_brands b
          JOIN bw_market_brands mb ON mb.brand_id = b.id AND mb.market_id = :m AND mb.role = 'vendor'
         WHERE b.name = :s
    """), {"m": market_id, "s": slug}).scalar()
    if not uri or "," not in uri:
        return None
    head, data = uri.split(",", 1)
    try:
        return base64.b64decode(data) if ";base64" in head else None
    except ValueError:
        return None
