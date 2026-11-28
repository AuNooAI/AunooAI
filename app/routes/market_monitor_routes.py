"""Market Monitor API — markets, registry import, vendors, collection health.

Monolith port. Mounted through the module registry as ``market_monitor``, so
the whole feature can be switched off from the Explore gear icon and its routes
404 rather than 403 — an unfinished market should not be advertised.

**Route order matters.** ``/markets/import/validate`` is declared before
``/markets/{market_id}``. FastAPI matches in declaration order, and with the
dynamic route first "import" is parsed as a market id and the request dies at
422 before reaching a handler.

Every handler that touches the database does so on a thread. The connection
facade is synchronous, and an 83-row import held on the event loop blocks every
other request in the process — the failure mode is a 504 on unrelated pages,
not a slow import.

The Bright Data callback lives here too but declares no ``verify_session``:
a provider has no session to present. It authenticates on the shared secret the
provider echoes back, and finds its market from the run row.
"""

import asyncio
from urllib.parse import urlencode
import json
import logging
import os
import threading
import re
from datetime import date, datetime, timezone
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, File, Form, Header, HTTPException, Query, Request, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import text

from app.database import get_database_instance
from app.security.session import verify_session, verify_session_optional, verify_session_api
from app.services import market_collect as mc
from app.services import market_publish as mp
from app.services import market_import as mi
from app.services import entity_dual_read as _dr

from app.services.market_corpus import own_voice_sql

_OWN_VOICE = own_voice_sql("a")

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/market-monitor", tags=["Market Monitor"])

# 10 MB. The SOC Automation workbook is 36 KB; anything three orders of
# magnitude larger is not a vendor registry.
MAX_UPLOAD_BYTES = 10 * 1024 * 1024

KNOWN_SOURCES = {
    "linkedin_company_post", "linkedin_company_profile",
    "crunchbase_company", "linkedin_jobs",
    "vendor_web", "vendor_web_discovery",
    "pitchbook_company", "zoominfo_company", "indeed_jobs",
}

# Sources that spend money at Bright Data. Gated on BRIGHTDATA_LINKEDIN_ENABLED
# and billed per record, unlike the internal fetchers.
#
# pitchbook_company, zoominfo_company and indeed_jobs are manual-only — see
# app/tasks/market_monitor.py's SOURCE_PITCHBOOK/SOURCE_ZOOMINFO/SOURCE_INDEED
# comments for why they never run on the scheduled cadence: PitchBook and
# ZoomInfo need a URL an operator entered by hand, and Indeed's employer
# attribution field is an inference not yet confirmed against a real
# response. They still route through the same manual-run/webhook machinery
# as everything else here — nothing about them is a bespoke pipeline.
# One definition, in the module that prices a record. A second copy here
# would let a new paid source be added to one list and missed by the other,
# and the one that matters for spend is the pricing side.
PAID_SOURCES = mc.PAID_SOURCES

# indeed_jobs matches a listing back to a vendor by employer name, a field
# inferred from Bright Data's own sample request and not yet confirmed
# against a real response — see trigger_indeed_discover's docstring. Until
# that is verified, it may only run one vendor at a time, never batched
# across the whole registry in one call.
MANUAL_ONLY_SOURCES = {"indeed_jobs"}


def _conn():
    return get_database_instance()._temp_get_connection()


def _public_base(request: Request) -> Optional[str]:
    """``https://<host>`` when the request came in on a public host such as
    aisocnews.com, where the market is served at ``/``; None on the app host
    and on localhost. Same rule as the inquiry pages' ``_links``."""
    from urllib.parse import urlparse as _urlparse
    host = (request.headers.get("x-forwarded-host") or request.headers.get("host") or "").split(",")[0].split(":")[0].lower()
    app_host = (_urlparse(os.getenv("APP_URL") or "").hostname or "").lower()
    if not host or host == app_host or host.startswith("127.") or host == "localhost":
        return None
    return f"https://{host}"


def _slugify(value: str) -> str:
    import re

    s = re.sub(r"[^a-z0-9]+", "-", (value or "").strip().lower()).strip("-")
    return s[:100] or "market"


def _load_market(conn, market_id: int) -> Dict[str, Any]:
    row = conn.execute(text("""
        SELECT id, name, slug, question, description, ontology, config,
               enabled, is_public, created_at, updated_at,
               market_scope_description, inclusion_criteria, exclusion_criteria
        FROM bw_markets WHERE id = :m
    """), {"m": market_id}).mappings().first()
    if not row:
        raise HTTPException(status_code=404, detail="Market not found")
    return dict(row)


# ---------------------------------------------------------------------------
# Schemas
# ---------------------------------------------------------------------------

class MarketCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=255)
    question: Optional[str] = None
    description: Optional[str] = None
    ontology: Dict[str, Any] = Field(default_factory=dict)
    config: Dict[str, Any] = Field(default_factory=dict)


class MarketUpdate(BaseModel):
    name: Optional[str] = None
    question: Optional[str] = None
    description: Optional[str] = None
    ontology: Optional[Dict[str, Any]] = None
    config: Optional[Dict[str, Any]] = None
    enabled: Optional[bool] = None
    is_public: Optional[bool] = None
    # What the tracked vendor cohort actually covers, in the operator's own
    # words. The report states this verbatim when set, and says plainly that
    # scope was never defined when it isn't — never inferred from who
    # happens to be in the registry.
    market_scope_description: Optional[str] = None
    inclusion_criteria: Optional[str] = None
    exclusion_criteria: Optional[str] = None


class VendorFilter(BaseModel):
    """Rule for selecting vendors out of a market registry.

    Reads the ``baseline`` block the importer wrote, so the same spreadsheet
    columns an analyst reasoned about are the ones a rule can act on. Fields are
    ANDed; values within a field are ORed. An empty filter matches nothing — a
    toggle that silently means "all 82" is how a bill gets a surprise in it.
    """

    funding_status: Optional[List[str]] = None
    countries: Optional[List[str]] = None
    categories: Optional[List[str]] = None
    sub_categories: Optional[List[str]] = None
    roles: Optional[List[str]] = None
    min_headcount: Optional[int] = None
    max_headcount: Optional[int] = None
    min_founded_year: Optional[int] = None
    max_founded_year: Optional[int] = None
    min_funding_musd: Optional[float] = None
    has_linkedin: Optional[bool] = None
    brand_ids: Optional[List[int]] = None


class VendorCollectionToggle(BaseModel):
    enabled: bool
    filter: VendorFilter = Field(default_factory=VendorFilter)
    # Which switch to throw. ``collection`` is whether we spend on watching a
    # vendor; ``brand_monitoring`` is whether it appears in Brand Watcher as a
    # brand in its own right. They are independent — a vendor can be collected
    # for the market without being a brand, which is the default.
    field: str = Field("collection", pattern="^(collection|brand_monitoring)$")
    # Preview by default: a bulk toggle over a registry should be confirmed,
    # not fired by accident.
    dry_run: bool = True


class VendorVisibility(BaseModel):
    brand_ids: List[int]
    is_public: bool


class ReviewTaskUpdate(BaseModel):
    status: str = Field(..., pattern="^(open|in_progress|resolved|dismissed)$")
    resolution: Dict[str, Any] = Field(default_factory=dict)


class ManualRun(BaseModel):
    source: str = Field(..., min_length=1, max_length=64)
    # Set from a vendor's own page's "Fetch now" — the poller scopes the
    # batch to this one vendor instead of the whole market's registry.
    brand_id: Optional[int] = None


def _refresh_brand_keywords(conn, brand_ids: List[int]) -> int:
    """Rewrite brand keywords for vendors joining Brand Watcher.

    The importer stores the workbook's names verbatim, which is right for a
    registry and wrong for a classifier. ``brand_keywords_for_vendor`` adds a
    qualifier to the names that are ordinary English words, so "Variance"
    becomes "Variance security" and stops matching statistics articles.

    Existing aliases are preserved by reading them back out of the row: an
    operator may have added a former name or a ticker by hand, and this must
    not throw that away.
    """
    rows = conn.execute(text("""
        SELECT b.id, b.display_name, b.brand_keywords
        FROM bw_brands b WHERE b.id = ANY(:ids)
    """), {"ids": brand_ids}).fetchall()

    changed = 0
    for brand_id, display_name, existing in rows:
        current = existing if isinstance(existing, list) else []
        # Drop the bare form of the display name; keep everything else as an
        # alias so hand-added entries survive.
        base = display_name.split("(")[0].strip()
        aliases = [k for k in current
                   if k and k.strip().lower() != base.lower()]
        wanted = mc.brand_keywords_for_vendor(display_name, aliases)
        if wanted and wanted != current:
            conn.execute(text("""
                UPDATE bw_brands
                SET brand_keywords = CAST(:kw AS JSONB), updated_at = NOW()
                WHERE id = :id
            """), {"kw": json.dumps(wanted), "id": brand_id})
            changed += 1
    return changed


def _filter_sql(f: VendorFilter):
    """Turn a VendorFilter into a WHERE fragment over ``bw_market_brands mb``.

    Returns ``("", {})`` when nothing was specified, which callers treat as
    "matches nothing" rather than "matches everything".

    Which store the value comes from is decided per field by
    ``entity_dual_read``, gated on ENTITY_INTELLIGENCE_CANONICAL_READ. With the
    flag off these are the same baseline JSON paths they have always been; with
    it on they read the resolved canonical value instead. Callers must include
    ``entity_dual_read.PROFILE_JOIN`` so the canonical side resolves — it is a
    LEFT JOIN, so it is inert when the flag is off.
    """
    clauses: List[str] = []
    params: Dict[str, Any] = {}

    if f.brand_ids:
        clauses.append("mb.brand_id = ANY(:f_ids)")
        params["f_ids"] = f.brand_ids
    if f.roles:
        clauses.append("mb.role = ANY(:f_roles)")
        params["f_roles"] = f.roles
    if f.funding_status:
        clauses.append(f"{_dr.expression('funding_status')} = ANY(:f_fund)")
        params["f_fund"] = f.funding_status
    if f.countries:
        clauses.append(f"{_dr.expression('hq_country')} = ANY(:f_country)")
        params["f_country"] = f.countries
    if f.categories:
        clauses.append(f"{_dr.expression('category')} = ANY(:f_cat)")
        params["f_cat"] = f.categories
    if f.sub_categories:
        clauses.append(f"{_dr.expression('sub_category')} = ANY(:f_sub)")
        params["f_sub"] = f.sub_categories
    # A NULL stays NULL and drops out of the comparison, which is what we want:
    # "headcount at least 50" must not sweep in vendors whose headcount we
    # never learned.
    if f.min_headcount is not None:
        clauses.append(f"{_dr.expression('employee_count')} >= :f_hc_min")
        params["f_hc_min"] = f.min_headcount
    if f.max_headcount is not None:
        clauses.append(f"{_dr.expression('employee_count')} <= :f_hc_max")
        params["f_hc_max"] = f.max_headcount
    if f.min_founded_year is not None:
        clauses.append(f"{_dr.expression('founded_year')} >= :f_fy_min")
        params["f_fy_min"] = f.min_founded_year
    if f.max_founded_year is not None:
        clauses.append(f"{_dr.expression('founded_year')} <= :f_fy_max")
        params["f_fy_max"] = f.max_founded_year
    if f.min_funding_musd is not None:
        clauses.append(f"{_dr.expression('funding_total_musd')} >= :f_amt")
        params["f_amt"] = f.min_funding_musd
    if f.has_linkedin is not None:
        exists = ("EXISTS (SELECT 1 FROM bw_vendor_identifiers i "
                  "WHERE i.brand_id = mb.brand_id AND i.valid_to IS NULL "
                  "AND i.kind = 'linkedin_company_url')")
        clauses.append(exists if f.has_linkedin else f"NOT {exists}")

    if not clauses:
        return "", {}
    return " AND ".join(clauses), params


# ---------------------------------------------------------------------------
# Import — static paths declared before /markets/{market_id}
# ---------------------------------------------------------------------------

async def _read_upload(file: UploadFile) -> bytes:
    data = await file.read()
    if not data:
        raise HTTPException(status_code=400, detail="Uploaded file is empty")
    if len(data) > MAX_UPLOAD_BYTES:
        raise HTTPException(
            status_code=413,
            detail=f"File is larger than {MAX_UPLOAD_BYTES // (1024 * 1024)} MB",
        )
    return data


@router.post("/markets/import/validate")
async def validate_import(
    file: UploadFile = File(...),
    session=Depends(verify_session_api),
):
    """Parse a registry workbook and report exactly what an import would do.

    Writes nothing. The returned ``batch_id`` is derived from the file's bytes
    and the mapping version, so committing a different file — or the same file
    after the mapping rules changed — is rejected rather than silently applied.
    """
    data = await _read_upload(file)
    parsed = await asyncio.to_thread(mi.parse_workbook, data)
    return mi.build_report(parsed)


@router.post("/markets/import/commit")
async def commit_import(
    file: UploadFile = File(...),
    market_id: int = Form(...),
    batch_id: str = Form(...),
    allow_partial: bool = Form(False),
    session=Depends(verify_session_api),
):
    """Apply a validated workbook to a market, in one transaction.

    The file is re-sent rather than cached server-side: the ``batch_id`` an
    operator approved is a hash of the bytes, so re-deriving it here proves they
    are committing the registry they actually reviewed.
    """
    data = await _read_upload(file)
    parsed = await asyncio.to_thread(mi.parse_workbook, data)
    if parsed.batch_id != batch_id:
        raise HTTPException(
            status_code=409,
            detail="This file does not match the validated batch. Re-run "
                   "validation and review the report before committing.",
        )
    report = mi.build_report(parsed)
    if not report["ok"] and not allow_partial:
        raise HTTPException(status_code=422, detail=report)

    def _work():
        conn = _conn()
        try:
            _load_market(conn, market_id)
            result = mi.commit_import(conn, market_id=market_id, parsed=parsed)
            conn.commit()
            return result
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    try:
        result = await asyncio.to_thread(_work)
    except HTTPException:
        raise
    except Exception as e:
        logger.exception("Market import failed for market %s", market_id)
        raise HTTPException(
            status_code=500, detail=f"Import failed and was rolled back: {e}"
        )
    result["report"] = report["counts"]
    return result


# ---------------------------------------------------------------------------
# Market CRUD
# ---------------------------------------------------------------------------

@router.get("/markets/{market_id}/weekly-post.txt")
async def weekly_post(market_id: int, session=Depends(verify_session_api)):
    """The newest stored weekly LinkedIn post, as mailed to the editors."""
    from fastapi.responses import Response

    def _work():
        conn = _conn()
        try:
            _load_market(conn, market_id)
            return conn.execute(text("""
                SELECT content FROM bw_market_weekly_posts
                WHERE market_id = :m ORDER BY week_start DESC LIMIT 1
            """), {"m": market_id}).scalar()
        finally:
            conn.close()

    body = await asyncio.to_thread(_work)
    if not body:
        raise HTTPException(status_code=404, detail="No weekly post stored for this market yet")
    return Response(body, media_type="text/plain; charset=utf-8")


@router.get("/markets")
async def list_markets(session=Depends(verify_session_api)):
    def _work():
        conn = _conn()
        try:
            from app.services.market_publish import is_unranked
            rows = conn.execute(text(f"""
                SELECT m.id, m.name, m.slug, m.question, m.description,
                       m.enabled, m.is_public, m.created_at, m.updated_at,
                       m.market_scope_description, m.inclusion_criteria,
                       m.exclusion_criteria,
                       COUNT(mb.id) FILTER (WHERE mb.role <> 'excluded'
                                            AND NOT {is_unranked("mb")}) AS vendors,
                       COUNT(mb.id) FILTER (WHERE mb.collection_enabled
                                            AND mb.role <> 'excluded'
                                            AND NOT {is_unranked("mb")}) AS collecting,
                       COUNT(mb.id) FILTER (WHERE mb.is_public) AS public_vendors
                FROM bw_markets m
                LEFT JOIN bw_market_brands mb ON mb.market_id = m.id
                GROUP BY m.id ORDER BY m.name
            """)).mappings().all()
            return [dict(r) for r in rows]
        finally:
            conn.close()

    return await asyncio.to_thread(_work)


@router.post("/markets", status_code=201)
async def create_market(payload: MarketCreate, session=Depends(verify_session_api)):
    def _work():
        conn = _conn()
        try:
            market_id = conn.execute(text("""
                INSERT INTO bw_markets (name, slug, question, description,
                                        ontology, config)
                VALUES (:n, :s, :q, :d, CAST(:o AS JSONB), CAST(:c AS JSONB))
                RETURNING id
            """), {"n": payload.name, "s": _slugify(payload.name),
                   "q": payload.question, "d": payload.description,
                   "o": json.dumps(payload.ontology),
                   "c": json.dumps(payload.config)}).scalar()
            conn.commit()
            return _load_market(conn, market_id)
        except Exception as e:
            conn.rollback()
            if "bw_markets_slug_key" in str(e):
                raise HTTPException(409, "A market with that name exists")
            raise
        finally:
            conn.close()

    return await asyncio.to_thread(_work)


# Declared above ``/markets/{market_id}``, and it has to stay there. FastAPI
# matches routes in registration order, so with the parameterised route first
# this literal path is read as a market id of "benchmark-metrics" and the
# request fails validation instead of reaching this function.
@router.get("/markets/benchmark-metrics")
async def benchmark_metrics(session=Depends(verify_session_api)):
    """What the Benchmark view can compare on, and on what clock."""
    from app.services import market_benchmark as mbench
    return {"metrics": mbench.available_metrics(),
            "min_peers": mbench.MIN_PEERS, "top_n": mbench.TOP_N}


@router.get("/markets/{market_id}")
async def get_market(market_id: int, session=Depends(verify_session_api)):
    def _work():
        conn = _conn()
        try:
            market = _load_market(conn, market_id)
            from app.services.market_publish import is_acquired, is_unranked
            counts = conn.execute(text(f"""
                SELECT COUNT(*) FILTER (WHERE role = 'vendor'
                                        AND NOT {is_unranked("mb")}) AS vendors,
                       COUNT(*) FILTER (WHERE role = 'excluded') AS excluded,
                       COUNT(*) FILTER (WHERE role <> 'excluded'
                                        AND {is_acquired("mb")}) AS acquired,
                       COUNT(*) FILTER (WHERE collection_enabled
                                        AND role <> 'excluded'
                                        AND NOT {is_unranked("mb")}) AS collecting,
                       COUNT(*) FILTER (WHERE is_public) AS public_vendors
                FROM bw_market_brands mb WHERE market_id = :m
            """), {"m": market_id}).mappings().first()
            market["counts"] = dict(counts or {})
            market["open_review_tasks"] = conn.execute(text(
                "SELECT COUNT(*) FROM bw_review_tasks "
                "WHERE market_id = :m AND status = 'open'"
            ), {"m": market_id}).scalar() or 0
            return market
        finally:
            conn.close()

    return await asyncio.to_thread(_work)


@router.put("/markets/{market_id}")
async def update_market(market_id: int, payload: MarketUpdate,
                        session=Depends(verify_session_api)):
    fields = payload.model_dump(exclude_none=True)

    def _work():
        conn = _conn()
        try:
            _load_market(conn, market_id)
            if not fields:
                return _load_market(conn, market_id)
            sets, params = [], {"m": market_id}
            for key in ("name", "question", "description", "enabled", "is_public",
                       "market_scope_description", "inclusion_criteria",
                       "exclusion_criteria"):
                if key in fields:
                    sets.append(f"{key} = :{key}")
                    params[key] = fields[key]
            for key in ("ontology", "config"):
                if key in fields:
                    sets.append(f"{key} = CAST(:{key} AS JSONB)")
                    params[key] = json.dumps(fields[key])
            conn.execute(text(
                f"UPDATE bw_markets SET {', '.join(sets)}, updated_at = NOW() "
                "WHERE id = :m"), params)
            conn.commit()
            return _load_market(conn, market_id)
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    return await asyncio.to_thread(_work)


@router.delete("/markets/{market_id}")
async def delete_market(market_id: int, session=Depends(verify_session_api)):
    """Delete the market. Vendor brands survive.

    Cascading into ``bw_brands`` would destroy monitoring configuration and
    every article attribution built on it. The membership rows go; the brands
    stay and can be re-imported or reassigned.
    """
    def _work():
        conn = _conn()
        try:
            _load_market(conn, market_id)
            conn.execute(text("DELETE FROM bw_markets WHERE id = :m"), {"m": market_id})
            conn.commit()
            return {"ok": True, "deleted": market_id}
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    return await asyncio.to_thread(_work)


# ---------------------------------------------------------------------------
# Vendors
# ---------------------------------------------------------------------------

@router.get("/markets/{market_id}/vendors")
async def list_vendors(
    market_id: int,
    role: Optional[str] = Query(None, pattern="^(vendor|watch|excluded)$"),
    collecting_only: bool = Query(False),
    session=Depends(verify_session_api),
):
    def _work():
        conn = _conn()
        try:
            _load_market(conn, market_id)
            sql = """SELECT mb.brand_id, mb.role, mb.sort_order, mb.is_public,
                            mb.collection_enabled, mb.brand_monitoring_enabled,
                            mb.review_status, mb.baseline,
                            b.name AS slug, b.display_name, b.enabled, b.color,
                            (SELECT json_agg(json_build_object(
                                 'kind', i.kind, 'value', i.display_value,
                                 'normalized', i.normalized_value))
                             FROM bw_vendor_identifiers i
                             WHERE i.brand_id = b.id AND i.valid_to IS NULL)
                                AS identifiers
                     FROM bw_market_brands mb
                     JOIN bw_brands b ON b.id = mb.brand_id
                     WHERE mb.market_id = :m"""
            params: Dict[str, Any] = {"m": market_id}
            if role:
                sql += " AND mb.role = :r"
                params["r"] = role
            if collecting_only:
                sql += " AND mb.collection_enabled"
            sql += " ORDER BY mb.sort_order, b.display_name"
            return [dict(r) for r in conn.execute(text(sql), params).mappings().all()]
        finally:
            conn.close()

    return await asyncio.to_thread(_work)


class AddVendor(BaseModel):
    display_name: str = Field(..., min_length=1, max_length=200)
    website: Optional[str] = None


@router.post("/markets/{market_id}/vendors", status_code=201)
async def add_vendor(market_id: int, payload: AddVendor,
                     session=Depends(verify_session_api)):
    """Add one competitor to the market's registry.

    A company that shows up in the market's own phrase-matched coverage
    without being a tracked vendor is exactly the gap this closes — no
    workbook needed for one name. Reuses an existing ``bw_brands`` row by
    display name if one already exists (a vendor tracked in another market,
    or a Brand Watcher brand) rather than creating a duplicate.
    """
    from app.services.market_collect import brand_keywords_for_vendor

    name = payload.display_name.strip()
    if not name:
        raise HTTPException(400, "Name cannot be empty")

    def _work():
        conn = _conn()
        try:
            _load_market(conn, market_id)
            brand_id = conn.execute(text("""
                SELECT id FROM bw_brands WHERE display_name = :n
            """), {"n": name}).scalar()
            created_brand = False
            if not brand_id:
                slug = _slugify(name)
                brand_id = conn.execute(text("""
                    INSERT INTO bw_brands (name, display_name, brand_keywords)
                    VALUES (:slug, :name, CAST(:kw AS JSONB))
                    RETURNING id
                """), {"slug": slug, "name": name,
                       "kw": json.dumps(brand_keywords_for_vendor(name))}).scalar()
                created_brand = True

            already = conn.execute(text("""
                SELECT 1 FROM bw_market_brands
                WHERE market_id = :m AND brand_id = :b
            """), {"m": market_id, "b": brand_id}).first()
            if already:
                raise HTTPException(
                    409, f"{name} is already in this market's registry.")

            next_sort = conn.execute(text("""
                SELECT COALESCE(MAX(sort_order), 0) + 1 FROM bw_market_brands
                WHERE market_id = :m
            """), {"m": market_id}).scalar()
            conn.execute(text("""
                INSERT INTO bw_market_brands
                    (market_id, brand_id, role, sort_order, collection_enabled)
                VALUES (:m, :b, 'vendor', :s, TRUE)
            """), {"m": market_id, "b": brand_id, "s": next_sort})

            if payload.website:
                import re
                domain = re.sub(r"^https?://(www\.)?", "", payload.website.strip()) \
                    .split("/")[0]
                if domain:
                    conn.execute(text("""
                        INSERT INTO bw_vendor_identifiers
                            (brand_id, kind, normalized_value, display_value, provenance)
                        SELECT :b, 'domain', :d, :d, CAST(:p AS JSONB)
                        WHERE NOT EXISTS (
                            SELECT 1 FROM bw_vendor_identifiers
                            WHERE brand_id = :b AND kind = 'domain' AND valid_to IS NULL)
                    """), {"b": brand_id, "d": domain,
                           "p": json.dumps({"source": "manual"})})

            # The names the mention linker looks for; without them the vendor
            # is never matched in any post or article. Idempotent.
            from app.services.entity_content import seed_query_terms
            seed_query_terms(conn, brand_id)

            conn.commit()

            # Search for the new vendor by name from the next cycle. A failure
            # here must not undo the vendor, which is already committed.
            keywords_added: List[str] = []
            try:
                from app.services.market_collect import resync_market_keywords
                market_name = _load_market(conn, market_id)["name"]
                synced = resync_market_keywords(
                    conn, get_database_instance(), market_id, market_name)
                if synced:
                    conn.commit()
                    keywords_added = synced.get("keywords_added") or []
            except Exception as exc:
                conn.rollback()
                logger.warning("market %s: keyword re-sync after adding %s "
                               "failed: %s", market_id, name, exc)
            return {"brand_id": brand_id, "display_name": name,
                    "created_brand": created_brand,
                    "keywords_added": keywords_added}
        except HTTPException:
            conn.rollback()
            raise
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    return await asyncio.to_thread(_work)


@router.post("/markets/{market_id}/vendors/collection")
async def set_vendor_collection(market_id: int, payload: VendorCollectionToggle,
                                session=Depends(verify_session_api)):
    """Turn collection, or brand monitoring, on or off for selected vendors.

    The motivating case is narrowing a large registry to the vendors worth
    paying to follow — "only collect for funded vendors" is
    ``{"funding_status": ["Disclosed"]}``. Defaults to a dry run: the response
    lists exactly which vendors would change before anything does.

    ``field="brand_monitoring"`` throws the other switch. Turning it on also
    rewrites that vendor's ``brand_keywords`` through
    ``brand_keywords_for_vendor``, because the names the importer stored are
    raw and some of them are ordinary words — an unqualified "Variance" matched
    13 analysed articles here, none of them about the company.
    """
    where, params = _filter_sql(payload.filter)
    if not where:
        raise HTTPException(
            status_code=400,
            detail="Specify at least one filter field or an explicit brand_ids "
                   "list. An empty rule is not treated as 'all vendors'.",
        )
    if not payload.filter.roles and not payload.filter.brand_ids:
        # A rule about funding or headcount says nothing about scope. Without
        # this, "collect for every funded vendor" also switches on the rows an
        # analyst marked out of scope — Edge Delta is funded and excluded. Ask
        # for them by naming the role.
        #
        # Naming brand_ids is exempt because it is not a rule: it is a choice
        # about specific vendors, as deliberate as naming a role. Without the
        # exemption a per-vendor toggle on an excluded row silently does
        # nothing, which is worse than either outcome.
        where += " AND mb.role <> 'excluded'"

    def _work():
        conn = _conn()
        try:
            _load_market(conn, market_id)
            p = dict(params)
            p["m"] = market_id
            column = ("collection_enabled" if payload.field == "collection"
                      else "brand_monitoring_enabled")
            selected = [dict(r) for r in conn.execute(text(f"""
                SELECT mb.brand_id, b.display_name, mb.role,
                       mb.{column} AS current_value
                FROM bw_market_brands mb
                JOIN bw_brands b ON b.id = mb.brand_id
                {_dr.PROFILE_JOIN}
                WHERE mb.market_id = :m AND {where}
                ORDER BY b.display_name
            """), p).mappings().all()]
            changing = [r for r in selected
                        if r["current_value"] != payload.enabled]

            if payload.dry_run:
                return {
                    "dry_run": True, "enabled": payload.enabled,
                    "field": payload.field,
                    "matched": len(selected), "would_change": len(changing),
                    "vendors": [{"brand_id": r["brand_id"],
                                 "name": r["display_name"],
                                 "currently": r["current_value"]}
                                for r in selected],
                }

            ids = [r["brand_id"] for r in changing]
            if not ids:
                return {"dry_run": False, "enabled": payload.enabled,
                        "field": payload.field,
                        "matched": len(selected), "changed": 0}
            conn.execute(text(f"""
                UPDATE bw_market_brands
                SET {column} = :target, updated_at = NOW()
                WHERE market_id = :m AND brand_id = ANY(:ids)
            """), {"target": payload.enabled, "m": market_id, "ids": ids})

            keywords_fixed = 0
            if payload.field == "brand_monitoring":
                # bw_brands.enabled is the gate Brand Watcher already reads
                # everywhere — classification, the dashboard, the alert config.
                # Driving it from here means the toggle works with no changes
                # to that code, and "enabled" keeps meaning what it says.
                # Market collection does not read it, so a vendor switched off
                # as a brand is still collected for the market.
                conn.execute(text("""
                    UPDATE bw_brands SET enabled = :target, updated_at = NOW()
                    WHERE id = ANY(:ids)
                """), {"target": payload.enabled, "ids": ids})
                if payload.enabled:
                    keywords_fixed = _refresh_brand_keywords(conn, ids)
                    # Glassdoor is opt-in per brand through
                    # config.extra_sources, and nothing else sets it. A vendor
                    # promoted to a brand without it gets a brand page with an
                    # empty employer panel and no indication why.
                    conn.execute(text("""
                        UPDATE bw_brands
                        SET config = jsonb_set(
                                COALESCE(config, '{}'::jsonb),
                                '{extra_sources}',
                                COALESCE(config->'extra_sources', '[]'::jsonb)
                                    || '["glassdoor"]'::jsonb)
                        WHERE id = ANY(:ids)
                          AND NOT COALESCE(config->'extra_sources', '[]'::jsonb)
                              ? 'glassdoor'
                    """), {"ids": ids})
            conn.commit()
            return {"dry_run": False, "enabled": payload.enabled,
                    "field": payload.field,
                    "keywords_rewritten": keywords_fixed,
                    "matched": len(selected), "changed": len(ids),
                    "vendors": [{"brand_id": r["brand_id"],
                                 "name": r["display_name"]} for r in changing]}
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    return await asyncio.to_thread(_work)


@router.get("/markets/{market_id}/vendors/facets")
async def vendor_facets(market_id: int, session=Depends(verify_session_api)):
    """The distinct values a vendor filter can be built from, with counts.

    So the toggle UI offers the funding statuses and countries this registry
    actually contains, rather than a hardcoded list that drifts from the data.
    """
    def _work():
        conn = _conn()
        try:
            _load_market(conn, market_id)
            out: Dict[str, Any] = {}
            for name, expr in (
                ("funding_status", "mb.baseline->'funding_baseline'->>'status'"),
                ("countries", "mb.baseline->>'hq_country'"),
                ("categories", "mb.baseline->'taxonomy'->>'category'"),
                ("sub_categories", "mb.baseline->'taxonomy'->>'sub_category'"),
                ("roles", "mb.role"),
            ):
                rows = conn.execute(text(
                    f"SELECT {expr} AS value, COUNT(*) AS n "
                    "FROM bw_market_brands mb WHERE mb.market_id = :m "
                    f"AND {expr} IS NOT NULL GROUP BY 1 ORDER BY 2 DESC, 1"
                ), {"m": market_id}).mappings().all()
                out[name] = [dict(r) for r in rows]
            totals = conn.execute(text("""
                SELECT COUNT(*) AS total,
                       COUNT(*) FILTER (WHERE collection_enabled) AS collecting,
                       COUNT(*) FILTER (WHERE is_public) AS public
                FROM bw_market_brands WHERE market_id = :m
            """), {"m": market_id}).mappings().first()
            out["totals"] = dict(totals or {})
            return out
        finally:
            conn.close()

    return await asyncio.to_thread(_work)


@router.put("/markets/{market_id}/vendors/visibility")
async def set_vendor_visibility(market_id: int, payload: VendorVisibility,
                                session=Depends(verify_session_api)):
    """Opt named vendors into or out of a public surface.

    Tracking a vendor and publishing a page about it are separate decisions, so
    they are separate flags rather than one.
    """
    def _work():
        conn = _conn()
        try:
            _load_market(conn, market_id)
            if not payload.brand_ids:
                return {"updated": 0}
            result = conn.execute(text("""
                UPDATE bw_market_brands SET is_public = :p, updated_at = NOW()
                WHERE market_id = :m AND brand_id = ANY(:ids)
            """), {"p": payload.is_public, "m": market_id,
                   "ids": payload.brand_ids})
            conn.commit()
            return {"updated": result.rowcount or 0, "is_public": payload.is_public}
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    return await asyncio.to_thread(_work)


# ---------------------------------------------------------------------------
# Review queue
# ---------------------------------------------------------------------------

@router.get("/markets/{market_id}/review-tasks")
async def list_review_tasks(
    market_id: int,
    status: Optional[str] = Query(None),
    severity: Optional[str] = Query(None),
    limit: int = Query(200, ge=1, le=1000),
    session=Depends(verify_session_api),
):
    def _work():
        conn = _conn()
        try:
            _load_market(conn, market_id)
            sql = """SELECT t.id, t.brand_id, t.kind, t.severity, t.status,
                            t.field, t.target_field, t.outcome,
                            t.message, t.source_ref, t.resolution,
                            t.created_at, t.updated_at, t.resolved_at,
                            t.auto_closed_at, b.display_name AS vendor,
                            -- The value the task complains about, so the fix
                            -- form can show what is there now rather than an
                            -- empty box.
                            CASE t.target_field
                              WHEN 'employee_count' THEN
                                mb.baseline->'metrics'->>'employee_count'
                              WHEN 'employee_growth_ytd' THEN
                                mb.baseline->'metrics'->>'employee_growth_ytd'
                              WHEN 'total_funding_musd' THEN
                                mb.baseline->'funding_baseline'->>'total_musd'
                              WHEN 'founded_year' THEN
                                mb.baseline->>'founded_year'
                              WHEN 'hq_country' THEN mb.baseline->>'hq_country'
                            END AS current_value
                     FROM bw_review_tasks t
                     LEFT JOIN bw_brands b ON b.id = t.brand_id
                     LEFT JOIN bw_market_brands mb
                            ON mb.brand_id = t.brand_id
                           AND mb.market_id = t.market_id
                     WHERE t.market_id = :m"""
            params: Dict[str, Any] = {"m": market_id, "lim": limit}
            if status:
                sql += " AND t.status = :s"
                params["s"] = status
            if severity:
                sql += " AND t.severity = :sev"
                params["sev"] = severity
            sql += (" ORDER BY CASE t.severity WHEN 'high' THEN 0 "
                    "WHEN 'medium' THEN 1 ELSE 2 END, t.id LIMIT :lim")
            return [dict(r) for r in conn.execute(text(sql), params).mappings().all()]
        finally:
            conn.close()

    return await asyncio.to_thread(_work)


@router.put("/markets/{market_id}/review-tasks/{task_id}")
async def update_review_task(market_id: int, task_id: int,
                             payload: ReviewTaskUpdate,
                             session=Depends(verify_session_api)):
    def _work():
        conn = _conn()
        try:
            _load_market(conn, market_id)
            result = conn.execute(text("""
                UPDATE bw_review_tasks
                SET status = :s, resolution = CAST(:r AS JSONB),
                    resolved_at = CASE WHEN :s IN ('resolved','dismissed')
                                       THEN NOW() ELSE NULL END,
                    updated_at = NOW()
                WHERE id = :id AND market_id = :m
            """), {"s": payload.status, "r": json.dumps(payload.resolution),
                   "id": task_id, "m": market_id})
            if not result.rowcount:
                conn.rollback()
                raise HTTPException(404, "Review task not found")
            conn.commit()
            return {"ok": True, "id": task_id, "status": payload.status}
        except HTTPException:
            raise
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    return await asyncio.to_thread(_work)


# ---------------------------------------------------------------------------
# Collection setup
# ---------------------------------------------------------------------------


class CollectionSetup(BaseModel):
    # Appended to vendor names too short or too ordinary to search alone. The
    # firehose collector reads a two-word keyword as AND-of-words.
    qualifier: str = Field("security", min_length=2, max_length=40)
    # none | funded | all. Left out, a re-run keeps the mode the market was
    # last set up with; a first setup defaults to funded, because a disclosed
    # raise is the best available proxy for a vendor active enough to generate
    # coverage.
    vendor_names: Optional[str] = Field(None, pattern="^(none|funded|all)$")
    # Preview by default. Creating the group starts spending provider quota on
    # the next collection cycle.
    dry_run: bool = True


class CollectionTerms(BaseModel):
    """The market's own search language — what the category is called."""

    terms: List[str] = Field(default_factory=list, max_length=60)


@router.put("/markets/{market_id}/collection-terms")
async def set_collection_terms(market_id: int, payload: CollectionTerms,
                               session=Depends(verify_session_api)):
    """Replace the market's collection terms.

    These are what actually gets searched. Changing them does not re-run
    collection; the next cycle picks them up once the group is rebuilt.
    """
    cleaned = list(dict.fromkeys(
        t.strip() for t in payload.terms if t and t.strip()))
    # Report what will really be searched. The normalizer truncates past 30
    # characters, and a term that quietly broadens is worse than one refused.
    truncated = [
        {"term": term, "searched_as": shortened}
        for term in cleaned
        for shortened in [mc.check_term(term)] if shortened
    ]

    def _work():
        conn = _conn()
        try:
            _load_market(conn, market_id)
            conn.execute(text("""
                UPDATE bw_markets
                SET config = COALESCE(config, '{}'::jsonb)
                             || jsonb_build_object('collection_terms',
                                                   CAST(:t AS JSONB)),
                    updated_at = NOW()
                WHERE id = :m
            """), {"m": market_id, "t": json.dumps(cleaned)})
            conn.commit()
            return {"terms": cleaned, "truncated": truncated}
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    return await asyncio.to_thread(_work)


@router.get("/markets/{market_id}/collection-plan")
async def collection_plan(market_id: int, qualifier: str = Query("security"),
                          vendor_names: Optional[str] = Query(None),
                          zero_match: bool = Query(False),
                          session=Depends(verify_session_api)):
    """What the market's collection group would search for. Reads only.

    The zero-match warning is off unless asked for: the market page calls this
    on every load, and the check alone took 14s there, during which the page
    showed "No collection configured".
    """
    def _work():
        conn = _conn()
        try:
            market = _load_market(conn, market_id)
            plan = mc.plan_market_keywords(
                conn, market_id, qualifier,
                vendor_names or mc.stored_collection_settings(
                    conn, market_id)["vendor_names"],
                                           check_zero_match=zero_match)
            plan["group_name"] = f"{market['name']} - Market Watch"
            plan["topic_name"] = f"Market Monitoring {market['name']}"
            plan["existing"] = (market.get("config") or {}).get("collection")
            return plan
        finally:
            conn.close()

    return await asyncio.to_thread(_work)


@router.post("/markets/{market_id}/collection-setup")
async def collection_setup(market_id: int, payload: CollectionSetup,
                           session=Depends(verify_session_api)):
    """Create the market's collection topic and keyword group.

    One group for the whole market, not one per vendor. Brand Watcher's own
    setup-monitoring makes a group per brand, which is right for two brands and
    ruinous for 82 — each group polls the news providers on its own interval
    and spends the same finite quota.
    """
    def _work():
        conn = _conn()
        try:
            market = _load_market(conn, market_id)
            result = mc.setup_market_collection(
                conn, get_database_instance(), market_id, market["name"],
                qualifier=payload.qualifier,
                vendor_names=payload.vendor_names or mc.stored_collection_settings(
                    conn, market_id)["vendor_names"],
                dry_run=payload.dry_run,
            )
            if not payload.dry_run:
                conn.commit()
            return result
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    return await asyncio.to_thread(_work)


# ---------------------------------------------------------------------------
# Source and schedule configuration
# ---------------------------------------------------------------------------


class SourceSetting(BaseModel):
    enabled: bool = True
    # Hours. Clamped at the floor by the loop — a market source polled faster
    # is spending money to learn nothing sooner.
    interval_hours: Optional[int] = Field(None, ge=1, le=8760)


@router.get("/markets/{market_id}/sources")
async def get_sources(market_id: int, session=Depends(verify_session_api)):
    """Every source, its schedule, and when it last ran."""
    from app.tasks import market_monitor as mm

    def _work():
        conn = _conn()
        try:
            _load_market(conn, market_id)
            overrides = mm.source_config(conn, market_id)
            last = {r[0]: r[1] for r in conn.execute(text("""
                SELECT source, MAX(started_at) FROM bw_collection_runs
                WHERE market_id = :m AND status = 'succeeded' GROUP BY 1
            """), {"m": market_id}).fetchall()}
            out = []
            for src in sorted(KNOWN_SOURCES | {mm.SOURCE_CANDIDATES,
                                              mm.SOURCE_CORPUS,
                                              mm.SOURCE_POST_REVIEW,
                                              mm.SOURCE_BRIEFING,
                                              mm.SOURCE_WEEKLY_BRIEFING}):
                entry = overrides.get(src) if isinstance(overrides.get(src), dict) else {}
                out.append({
                    "source": src,
                    "paid": src in PAID_SOURCES,
                    "enabled": entry.get("enabled", True),
                    "interval_hours": entry.get("interval_hours"),
                    "default_interval_hours": round(
                        mm.cadence(src).total_seconds() / 3600),
                    "effective_interval_hours": round(
                        mm.cadence_for(conn, market_id, src).total_seconds() / 3600),
                    "last_success": last.get(src).isoformat() if last.get(src) else None,
                })
            return {"sources": out, "min_interval_hours": mm.MIN_INTERVAL_HOURS}
        finally:
            conn.close()

    return await asyncio.to_thread(_work)


@router.put("/markets/{market_id}/sources")
async def set_sources(market_id: int, payload: Dict[str, SourceSetting],
                      session=Depends(verify_session_api)):
    """Replace the per-source schedule and on/off settings."""
    cleaned = {
        src: {k: v for k, v in setting.model_dump().items() if v is not None}
        for src, setting in payload.items()
        if src in KNOWN_SOURCES
    }

    def _work():
        conn = _conn()
        try:
            _load_market(conn, market_id)
            conn.execute(text("""
                UPDATE bw_markets
                SET config = COALESCE(config, '{}'::jsonb)
                             || jsonb_build_object('sources', CAST(:s AS JSONB)),
                    updated_at = NOW()
                WHERE id = :m
            """), {"m": market_id, "s": json.dumps(cleaned)})
            conn.commit()
            return {"sources": cleaned}
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    return await asyncio.to_thread(_work)


# ---------------------------------------------------------------------------
# Outputs: dataset, feed, brief
# ---------------------------------------------------------------------------


@router.get("/markets/{market_id}/dataset")
async def market_dataset(
    market_id: int,
    fmt: str = Query("json", pattern="^(json|csv)$"),
    session=Depends(verify_session),
):
    """The registry joined to its latest observations, one row per vendor."""
    from fastapi.responses import Response

    def _work():
        conn = _conn()
        try:
            _load_market(conn, market_id)
            return mp.build_dataset(conn, market_id)
        finally:
            conn.close()

    rows = await asyncio.to_thread(_work)
    if fmt == "csv":
        return Response(
            content=mp.dataset_csv(rows),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition":
                     f'attachment; filename="market-{market_id}-dataset.csv"'},
        )
    return {"rows": len(rows), "columns": mp.DATASET_COLUMNS, "data": rows}


# The free feed (user, 27 Oct 2026): an anonymous reader of a public market
# gets the last 30 days and at most 50 items, so the history stays with the
# paid key. A session or a signed link keeps the full range.
FREE_FEED_DAYS = 30
FREE_FEED_LIMIT = 50


def _free_feed_window(days, limit, *, session, signed):
    if session or signed:
        return days, limit
    return min(days or FREE_FEED_DAYS, FREE_FEED_DAYS), min(limit, FREE_FEED_LIMIT)


@router.get("/markets/{market_id}/feed.xml")
async def market_feed(
    market_id: int,
    request: Request,
    kind: str = Query("all", pattern="^(all|articles|events)$"),
    classes: Optional[str] = Query(
        None, description="Comma-separated: news, vendor, social, research. "
                          "Defaults to news,vendor,research — vendor LinkedIn "
                          "posts are excluded unless asked for."),
    days: Optional[int] = Query(None, ge=1, le=3650),
    limit: int = Query(50, ge=1, le=200),
    exp: Optional[int] = Query(None),
    token: Optional[str] = Query(None),
    session=Depends(verify_session_optional),
):
    """The market timeline as RSS, so the wire can be subscribed to.

    A feed reader carries no session. Behind ``verify_session`` this route
    answered every subscriber with a 307 to the login page, which is not a feed
    — so the session is optional here and a market marked ``is_public`` serves
    anonymously. A private market still needs a session, and answers 404 rather
    than redirecting, because a redirect is what broke it.
    """
    from fastapi.responses import Response

    base = (os.getenv("APP_URL") or "").rstrip("/")
    if not base:
        base = str(request.base_url).rstrip("/")
    public_base = _public_base(request)

    def _work():
        conn = _conn()
        try:
            market = _load_market(conn, market_id)
            signed = _feed_signed(market_id, exp, token)
            if not (market.get("is_public") or session or signed):
                raise HTTPException(status_code=404, detail="Market not found")
            picked = [c.strip() for c in (classes or "").split(",") if c.strip()]
            # An anonymous subscriber is a shared viewer, so it sees the same
            # vendor set a shared report does. This feed named 20 of the
            # market's 84 vendors to anyone who asked.
            from app.services import market_entitlements as ent
            entitlement = ent.resolve(
                session=session, signed_link=signed,
                market_is_public=bool(market.get("is_public")))
            allowed = ent.authorized_brand_ids(
                conn, market_id, entitlement.vendor_limit)
            ent.log_access(market_id=market_id, entitlement=entitlement,
                           surface="feed.xml")
            win_days, win_limit = _free_feed_window(days, limit, session=session, signed=signed)
            return mp.build_feed(conn, market, base_url=base, kind=kind,
                                 classes=picked or None, days=win_days,
                                 limit=win_limit, allowed_brand_ids=allowed,
                                 public_base=public_base)
        finally:
            conn.close()

    xml = await asyncio.to_thread(_work)
    return Response(content=xml,
                    media_type="application/rss+xml; charset=utf-8",
                    headers={"Cache-Control": "public, max-age=900"})


@router.get("/markets/{market_id}/feed.json")
async def market_feed_json(
    market_id: int,
    request: Request,
    kind: str = Query("all", pattern="^(all|articles|events)$"),
    classes: Optional[str] = Query(None, description="Comma-separated: news, vendor, social, research."),
    days: Optional[int] = Query(None, ge=1, le=3650),
    limit: int = Query(50, ge=1, le=200),
    exp: Optional[int] = Query(None),
    token: Optional[str] = Query(None),
    session=Depends(verify_session_optional),
):
    """The same feed as ``feed.xml``, as JSON Feed 1.1 for assistants and
    scripts. Same access rule: a public market serves anonymously as the
    shared view; a private one needs a session and answers 404 otherwise."""
    from fastapi.responses import Response

    base = (os.getenv("APP_URL") or "").rstrip("/")
    if not base:
        base = str(request.base_url).rstrip("/")
    public_base = _public_base(request)

    def _work():
        conn = _conn()
        try:
            market = _load_market(conn, market_id)
            signed = _feed_signed(market_id, exp, token)
            if not (market.get("is_public") or session or signed):
                raise HTTPException(status_code=404, detail="Market not found")
            picked = [c.strip() for c in (classes or "").split(",") if c.strip()]
            from app.services import market_entitlements as ent
            entitlement = ent.resolve(
                session=session, signed_link=signed,
                market_is_public=bool(market.get("is_public")))
            allowed = ent.authorized_brand_ids(
                conn, market_id, entitlement.vendor_limit)
            ent.log_access(market_id=market_id, entitlement=entitlement,
                           surface="feed.json")
            win_days, win_limit = _free_feed_window(days, limit, session=session, signed=signed)
            return mp.build_feed_json(conn, market, base_url=base, kind=kind,
                                      classes=picked or None, days=win_days,
                                      limit=win_limit, allowed_brand_ids=allowed,
                                      public_base=public_base)
        finally:
            conn.close()

    body = await asyncio.to_thread(_work)
    return Response(content=body,
                    media_type="application/feed+json; charset=utf-8",
                    headers={"Cache-Control": "public, max-age=900",
                             "Access-Control-Allow-Origin": "*"})


# Report sharing reuses the signal-report token scheme rather than inventing
# one: same secret, same HMAC, same expiry shape. A report link that expires is
# better than a public flag that does not, which is why this does not simply
# ride on ``bw_markets.is_public`` the way the feed does.
REPORT_LINK_TTL_SECONDS = 7 * 24 * 3600


#: A feed link minted for a signed-in reader lasts a year: a feed reader
#: subscription is meant to keep working.
FEED_LINK_TTL_SECONDS = 365 * 24 * 3600

#: How many report pages build at once. A build is 10-30 s of CPU in a thread; a burst of distinct query
#: strings (14 in one minute at 20:02 on 10 Nov 2026, each a cache miss) ran them all concurrently, the
#: threads fought over the GIL, and the event loop stalled 14 s for every request on the site. Past the
#: cap a build waits its turn in its thread, which holds no GIL. nginx's proxy_cache_lock already
#: collapses repeats of one URL; this covers different URLs.
REPORT_BUILD_SLOTS = int(os.getenv("MARKET_REPORT_BUILD_SLOTS", "2"))
_REPORT_BUILD_GATE = threading.BoundedSemaphore(REPORT_BUILD_SLOTS)


def _feed_signed(market_id: int, exp: Optional[int], token: Optional[str]) -> bool:
    """True when ``exp``/``token`` are a valid, unexpired report signature.

    A feed reader carries no session, so a private market's feed links carry
    this pair. It opens the same shared view a signed report link does."""
    import hmac
    import time
    return bool(exp and token and exp > int(time.time())
                and hmac.compare_digest(token, _market_report_token(market_id, exp)))


def _market_switch_links(market: Dict[str, Any], *, days: int,
                         signed_exp: Optional[int], full_view: bool) -> List[Dict[str, Any]]:
    """The links of the market switch (``config.market_switch``): the same
    market read at another scope, such as global and Europe only.

    Each entry is ``{"label", "market_id"}`` with an optional ``public_href``,
    the address on the public website, used once the market is public. On the
    app's own address a signed link is signed again for the other market,
    because a token opens only the market it was made for. Empty when the
    market has no switch.
    """
    from urllib.parse import urlencode

    out: List[Dict[str, Any]] = []
    for entry in ((market.get("config") or {}).get("market_switch") or []):
        try:
            mid = int(entry["market_id"])
        except (KeyError, TypeError, ValueError):
            continue
        current = mid == int(market["id"])
        if market.get("is_public") and entry.get("public_href"):
            href = str(entry["public_href"])
        else:
            q: Dict[str, Any] = {"days": days}
            if signed_exp:
                q.update(exp=signed_exp, token=_market_report_token(mid, signed_exp))
            elif full_view:
                q["full"] = 1
            href = f"/api/market-monitor/markets/{mid}/report.html?{urlencode(q)}"
        out.append({"label": str(entry.get("label") or mid), "href": href,
                    "current": current})
    return out if len(out) > 1 else []


def _market_report_token(market_id: int, exp: int) -> str:
    import hashlib
    import hmac

    from app.routes.vector_routes import _report_link_secret

    return hmac.new(_report_link_secret(),
                    f"market-report:{market_id}:{exp}".encode(),
                    hashlib.sha256).hexdigest()


@router.get("/markets/{market_id}/report-link")
async def market_report_link(
    market_id: int,
    days: int = Query(30, ge=1, le=365),
    session=Depends(verify_session_api),
):
    """A signed, expiring URL for the report that needs no login to open."""
    import time

    def _work():
        conn = _conn()
        try:
            return _load_market(conn, market_id)
        finally:
            conn.close()

    await asyncio.to_thread(_work)
    exp = int(time.time()) + REPORT_LINK_TTL_SECONDS
    token = _market_report_token(market_id, exp)
    base = (os.getenv("APP_URL") or "").rstrip("/")
    return {
        "url": (f"{base}/api/market-monitor/markets/{market_id}/report.html"
                f"?days={days}&exp={exp}&token={token}"),
        "expires_at": datetime.fromtimestamp(exp, tz=timezone.utc).isoformat(),
        "ttl_days": REPORT_LINK_TTL_SECONDS // 86400,
    }


@router.get("/markets/{market_id}/report.html")
async def market_report(
    market_id: int,
    request: Request,
    days: int = Query(30, ge=1, le=365),
    exp: Optional[int] = Query(None),
    token: Optional[str] = Query(None),
    key: Optional[str] = Query(None, max_length=120,
                               description="A subscriber's access key: the full dataset, no session needed."),
    view: str = Query("v2", description="v2 (the front page, the default), report (the assessment), news, briefing."),
    id: Optional[int] = Query(None, description="view=briefing: which approved briefing; the latest when absent."),
    section: Optional[str] = Query(None, description="view=v2: one section as its own page (analysis, moves, launches, hiring, cases, voices, social, research)."),
    piece: Optional[int] = Query(None, description="view=v2: one of our own pieces (an approved analysis or note) as a page."),
    page: Optional[str] = Query(None, description="view=v2: a page of the site that is not a section (about)."),
    sort: Optional[str] = Query(None, description="view=v2 section pages: newest first by default; 'rank' restores the front page's order."),
    full: Optional[int] = Query(None, description="1 with a session: the whole market. Without it the page is the shared view, whoever opens it."),
    topic: Optional[int] = Query(None, description="view=v2: one discussed or emerging subject as a page of its articles."),
    run: Optional[str] = Query(None, max_length=40, description="page=consensus|horizons: an earlier run's id; the newest when absent."),
    region: Optional[str] = Query(None, max_length=20, description="view=v2: 'europe' shows only European vendors in the vendor views, on markets with config.region_filter."),
    vendor: Optional[int] = Query(None, description="view=v2: one company's page (its brand id). Cyberfuturists' vendor directory links here."),
    session=Depends(verify_session_optional),
):
    """The market as one self-contained HTML file.

    The plain URL is the shared view for everybody, session or not: the
    vendor cap, the blur and the trial form. That is the URL people paste,
    and an operator looking at it sees what the recipient will see. The
    whole market needs ``full=1`` *and* a session; the app's own Report
    button adds it. Access is still decided by the session, token or
    public flag — ``full`` only chooses how much of it is rendered.

    ``view=v2``, the default since 29 August 2026, is the front page: the
    period laid out like a news site, one section per kind of development;
    ``section=`` makes one section a page of its own. ``view=report`` is the
    assessment. ``view=news`` is the river: every record in the period as a
    time-ordered list of headlines, no analysis.

    Four ways in, in order: a valid signed link, a session, a subscriber's
    ``key``, or a public market. Anything else is a 404 rather than a
    redirect — a redirect is what made the feed unusable for machines. A
    subscriber's key is the one credential that renders the full dataset
    without a session; it is sold on the subscribe page and revoked by
    Stripe's lifecycle webhook.
    """
    import hmac
    import time

    from fastapi.responses import Response

    from app.services.market_report_html import (V2_SECTIONS,
                                                 build_market_briefing_page,
                                                 build_market_news_page,
                                                 build_market_report,
                                                 build_market_report_v2)

    signed = bool(
        exp and token
        and exp > int(time.time())
        and hmac.compare_digest(token, _market_report_token(market_id, exp)))

    from app.services import market_entitlements as ent

    def _work():
        conn = _conn()
        try:
            market = _load_market(conn, market_id)
            # A paying subscriber's key opens the full dataset without a
            # session. It is looked up by hash and dies with the Stripe
            # subscription, on the next request.
            subscriber = None
            if key:
                from app.services import market_subscription as msub
                subscriber = msub.active_by_key(conn, market_id, key)
            if not (signed or session or subscriber or market.get("is_public")):
                raise HTTPException(status_code=404, detail="Market not found")
            # A signed link and a public market are both shared views. Neither
            # is the account holder, so neither gets the whole roster: this
            # report used to name all 84 vendors to anybody with the URL, and
            # because is_public was true it needed no token at all.
            full_view = bool(session) and full == 1
            if subscriber:
                entitlement = ent.Entitlement("full", None, "active subscription")
            else:
                entitlement = ent.resolve(
                    session=session if full_view else None,
                    signed_link=signed or bool(session),
                    market_is_public=bool(market.get("is_public")))
            allowed = ent.authorized_brand_ids(
                conn, market_id, entitlement.vendor_limit)
            ent.log_access(market_id=market_id, entitlement=entitlement,
                           surface="report.html",
                           viewer=(f"subscription {subscriber['id']}" if subscriber
                                   else (session or {}).get("user")
                                   if isinstance(session, dict) else None))
            # The signed pair travels with every period link. Without it a
            # shared reader switching from 30 days to 7 loses the token and
            # lands on a 404 — and `days` is not part of what the token
            # signs, so changing the window is safe. A subscriber's key
            # travels the same way.
            params = ({"key": key} if subscriber
                      else {"exp": exp, "token": token} if signed
                      else ({"full": 1} if full_view else {}))
            # What the RSS and AI feed links carry so the feed lets the reader
            # in: nothing on a public market, the signed pair on a shared
            # link, and a fresh year-long pair for a signed-in reader, whose
            # feed reader will not have the session.
            if market.get("is_public"):
                feed_params = {}
            elif signed:
                feed_params = {"exp": exp, "token": token}
            elif session:
                fexp = int(time.time()) + FEED_LINK_TTL_SECONDS
                feed_params = {"exp": fexp, "token": _market_report_token(market_id, fexp)}
            else:
                feed_params = None
            if view == "briefing":
                return build_market_briefing_page(
                    conn, market, briefing_id=id, days=days,
                    allowed_brand_ids=allowed, link_params=params)
            if view == "v2":
                if section is not None and section not in V2_SECTIONS:
                    raise HTTPException(status_code=404, detail="Section not found")
                from app.services import market_brand
                allowed_pages = ("about", "consensus", "horizons") if market_brand.about_page() \
                    else ("consensus", "horizons")
                if page is not None and page not in allowed_pages:
                    raise HTTPException(status_code=404, detail="Page not found")
                if vendor is not None:
                    from app.services.market_vendor_page import build_market_vendor_page
                    try:
                        return build_market_vendor_page(conn, market, vendor, days=days,
                                                        link_params=params, feed_params=feed_params)
                    except LookupError:
                        raise HTTPException(status_code=404, detail="Company not found")
                if page in ("consensus", "horizons"):
                    # Our reports on the coverage: public in full, like the
                    # editorial pieces, and served as their own document.
                    from app.services import market_foresight as mf
                    front = "?" + urlencode({**params, "days": days, "view": "v2"})
                    try:
                        blob = mf.render(conn, page, market, run_id=run, front_href=front)
                    except LookupError:
                        raise HTTPException(status_code=404, detail="Run not found")
                    if blob is None:
                        raise HTTPException(status_code=404,
                                            detail="No analysis has been run for this market yet")
                    return blob
                try:
                    return build_market_report_v2(
                        conn, market, days=days, section=section, piece=piece, page=page,
                        sort=sort, topic=topic, allowed_brand_ids=allowed, link_params=params,
                        feed_params=feed_params,
                        market_switch=_market_switch_links(
                            market, days=days, signed_exp=exp if signed else None,
                            full_view=full_view),
                        region=region)
                except LookupError:
                    raise HTTPException(status_code=404, detail="Piece or topic not found")
            builder = (build_market_news_page if view == "news"
                       else build_market_report)
            return builder(
                conn, market, days=days, allowed_brand_ids=allowed,
                link_params=params, feed_params=feed_params)
        finally:
            conn.close()

    def _gated_work():
        import time as _time

        t0 = _time.monotonic()
        with _REPORT_BUILD_GATE:
            waited = _time.monotonic() - t0
            if waited > 1:
                logger.info("market %s report build waited %.1f s for a build slot", market_id, waited)
            return _work()

    html = await asyncio.to_thread(_gated_work)
    # The reader counter goes on the shared, public view only: an operator
    # signed in to the app is not a reader, and a subscriber's own copy is
    # not the public site.
    if not session and not key:
        from app.services import market_audience as _aud
        tag = _aud.beacon_tag(market_id)
        if isinstance(html, bytes) and b"</body>" in html:
            head, _, tail = html.rpartition(b"</body>")
            html = head + tag.encode("utf-8") + b"</body>" + tail
        elif isinstance(html, str) and "</body>" in html:
            head, _, tail = html.rpartition("</body>")
            html = head + tag + "</body>" + tail
    return Response(content=html, media_type="text/html; charset=utf-8",
                    headers={"Cache-Control": "private, max-age=300"})


class TrialRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=200)
    email: str = Field(..., min_length=3, max_length=254)
    title: Optional[str] = Field(None, max_length=200)
    nickname: Optional[str] = Field(None, max_length=300)   # honeypot, see market_contact
    elapsed_ms: Optional[float] = None                        # page load -> submit


_TRIAL_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]{2,}$")
TRIAL_REQUESTS_PER_IP_PER_DAY = 20


def _notify_trial_request(market: Dict[str, Any], row_id: int, name: str,
                          email: str, title: Optional[str]) -> bool:
    """Tell whoever handles trials. Stored first, mailed second: the row is
    the record, the mail is a convenience, and a mail outage loses nothing."""
    import html as _html

    to = [a.strip() for a in (os.getenv("MARKET_TRIAL_NOTIFY_EMAIL") or "").split(",")
          if a.strip()]
    if not to:
        logger.info("trial request %s stored; MARKET_TRIAL_NOTIFY_EMAIL is unset, "
                    "so no mail was sent", row_id)
        return False
    try:
        from app.services.email_service import EmailService
        svc = EmailService()
        if not svc.is_available():
            logger.warning("trial request %s stored; email service not configured", row_id)
            return False
        lines = [f"Name: {name}", f"Email: {email}", f"Title: {title or '-'}",
                 f"Market: {market['name']} (id {market['id']})",
                 f"Request id: {row_id}"]
        html_body = "<p>" + "<br>".join(_html.escape(l) for l in lines) + "</p>"
        return bool(svc.send_email(
            to, f"Trial request: {name} — {market['name']}",
            html_body, "\n".join(lines)))
    except Exception as exc:  # noqa: BLE001 — never fail the request over mail
        logger.warning("trial request %s stored; notification failed: %s", row_id, exc)
        return False


def _client_ip(request: Request) -> Optional[str]:
    """The reader's address for the per-IP limits (see market_inquiry.client_ip)."""
    from app.services.market_inquiry import client_ip
    return client_ip(request)


@router.post("/markets/{market_id}/trial-request", status_code=201)
async def market_trial_request(market_id: int, body: TrialRequest, request: Request):
    """A reader of the shared report asks for a trial.

    No session, by design: the people filling this in are the ones without
    one. The market has to exist, the address has to look like one, and one
    address gets a small number of requests a day.
    """
    name = body.name.strip()
    email = body.email.strip().lower()
    title = (body.title or "").strip() or None
    if not name or not _TRIAL_EMAIL_RE.match(email):
        raise HTTPException(status_code=422,
                            detail="A name and a valid email address are required")
    ip = _client_ip(request)
    from app.services import market_contact as mc
    spam = mc.spam_reason(honeypot=body.nickname, elapsed_ms=body.elapsed_ms, email=email,
                          ip=ip, texts=[("name", name), ("title", title)])
    agent = (request.headers.get("user-agent") or "")[:400]

    def _work():
        conn = _conn()
        try:
            market = _load_market(conn, market_id)
            if ip:
                recent = conn.execute(text("""
                    SELECT COUNT(*) FROM market_trial_requests
                     WHERE ip = :ip AND created_at > NOW() - INTERVAL '1 day'
                """), {"ip": ip}).scalar() or 0
                if recent >= TRIAL_REQUESTS_PER_IP_PER_DAY:
                    raise HTTPException(status_code=429,
                                        detail="Too many requests from this address today")
            row_id = conn.execute(text("""
                INSERT INTO market_trial_requests
                    (market_id, name, email, title, surface, viewer_reason, ip, user_agent,
                     spam_reason)
                VALUES (:m, :n, :e, :t, 'report.html', 'shared view', :ip, :ua, :spam)
                RETURNING id
            """), {"m": market_id, "n": name, "e": email, "t": title,
                   "ip": ip, "ua": agent, "spam": spam}).scalar()
            conn.commit()
            if spam:
                logger.info("trial request %s from %s held by the bot check: %s", row_id, ip, spam)
            elif _notify_trial_request(market, row_id, name, email, title):
                conn.execute(text("UPDATE market_trial_requests SET notified = true "
                                  "WHERE id = :i"), {"i": row_id})
                conn.commit()
            return {"ok": True, "id": int(row_id)}
        finally:
            conn.close()

    return await asyncio.to_thread(_work)


class VendorRequest(BaseModel):
    company: str = Field(..., min_length=1, max_length=200)
    website: Optional[str] = Field(None, max_length=300)
    email: str = Field(..., min_length=3, max_length=254)
    note: Optional[str] = Field(None, max_length=2000)
    nickname: Optional[str] = Field(None, max_length=300)   # honeypot, see market_contact
    elapsed_ms: Optional[float] = None                        # page load -> submit


def _notify_vendor_request(market: Dict[str, Any], row_id: int, company: str,
                           website: Optional[str], email: str,
                           note: Optional[str]) -> bool:
    """Same handling as a trial request: stored first, mailed second."""
    import html as _html

    to = [a.strip() for a in (os.getenv("MARKET_TRIAL_NOTIFY_EMAIL") or "").split(",")
          if a.strip()]
    if not to:
        logger.info("vendor request %s stored; MARKET_TRIAL_NOTIFY_EMAIL is unset, "
                    "so no mail was sent", row_id)
        return False
    try:
        from app.services.email_service import EmailService
        svc = EmailService()
        if not svc.is_available():
            logger.warning("vendor request %s stored; email service not configured", row_id)
            return False
        lines = [f"Company: {company}", f"Website: {website or '-'}",
                 f"Contact: {email}", f"Note: {note or '-'}",
                 f"Market: {market['name']} (id {market['id']})",
                 f"Request id: {row_id}"]
        html_body = "<p>" + "<br>".join(_html.escape(l) for l in lines) + "</p>"
        return bool(svc.send_email(
            to, f"Missing vendor: {company} — {market['name']}",
            html_body, "\n".join(lines)))
    except Exception as exc:  # noqa: BLE001 — never fail the request over mail
        logger.warning("vendor request %s stored; notification failed: %s", row_id, exc)
        return False


@router.post("/markets/{market_id}/vendor-request", status_code=201)
async def market_vendor_request(market_id: int, body: VendorRequest, request: Request):
    """A reader says their company belongs on this market's list.

    No session, like the trial request, and the same limits: the market has
    to exist, the address has to look like one, and one address gets a small
    number of requests a day (shared with trial requests).
    """
    company = body.company.strip()
    website = (body.website or "").strip()[:300] or None
    email = body.email.strip().lower()
    note = (body.note or "").strip() or None
    if not company or not _TRIAL_EMAIL_RE.match(email):
        raise HTTPException(status_code=422,
                            detail="A company name and a valid email address are required")
    ip = _client_ip(request)
    from app.services import market_contact as mc
    spam = mc.spam_reason(honeypot=body.nickname, elapsed_ms=body.elapsed_ms, email=email,
                          ip=ip, texts=[("company", company), ("note", note)])
    agent = (request.headers.get("user-agent") or "")[:400]

    def _work():
        conn = _conn()
        try:
            market = _load_market(conn, market_id)
            if ip:
                recent = conn.execute(text("""
                    SELECT (SELECT COUNT(*) FROM market_vendor_requests
                             WHERE ip = :ip AND created_at > NOW() - INTERVAL '1 day')
                         + (SELECT COUNT(*) FROM market_trial_requests
                             WHERE ip = :ip AND created_at > NOW() - INTERVAL '1 day')
                """), {"ip": ip}).scalar() or 0
                if recent >= TRIAL_REQUESTS_PER_IP_PER_DAY:
                    raise HTTPException(status_code=429,
                                        detail="Too many requests from this address today")
            row_id = conn.execute(text("""
                INSERT INTO market_vendor_requests
                    (market_id, company, website, email, note, ip, user_agent, spam_reason)
                VALUES (:m, :c, :w, :e, :n, :ip, :ua, :spam)
                RETURNING id
            """), {"m": market_id, "c": company, "w": website, "e": email,
                   "n": note, "ip": ip, "ua": agent, "spam": spam}).scalar()
            conn.commit()
            if spam:
                logger.info("vendor request %s from %s held by the bot check: %s", row_id, ip, spam)
            elif _notify_vendor_request(market, row_id, company, website, email, note):
                conn.execute(text("UPDATE market_vendor_requests SET notified = true "
                                  "WHERE id = :i"), {"i": row_id})
                conn.commit()
            return {"ok": True, "id": int(row_id)}
        finally:
            conn.close()

    return await asyncio.to_thread(_work)


class ContactRequest(BaseModel):
    kind: str = Field(..., max_length=20)
    name: str = Field(..., min_length=1, max_length=200)
    email: str = Field(..., min_length=3, max_length=254)
    company: Optional[str] = Field(None, max_length=200)
    title: Optional[str] = Field(None, max_length=200)
    note: Optional[str] = Field(None, max_length=2000)
    nickname: Optional[str] = Field(None, max_length=300)   # honeypot, see market_contact
    elapsed_ms: Optional[float] = None                        # page load -> submit


@router.post("/markets/{market_id}/contact-request", status_code=201)
async def market_contact_request(market_id: int, body: ContactRequest, request: Request):
    """A reader asks for an advisory proposal or for data and MCP access.
    No session and the same per-address limit as the other forms."""
    from app.services import market_contact as mc

    kind = body.kind.strip()
    name = body.name.strip()
    email = body.email.strip().lower()
    if kind not in mc.KINDS:
        raise HTTPException(status_code=422, detail="Unknown request type")
    if not name or not mc.EMAIL_RE.match(email):
        raise HTTPException(status_code=422,
                            detail="A name and a valid email address are required")
    ip = _client_ip(request)
    spam = mc.spam_reason(honeypot=body.nickname, elapsed_ms=body.elapsed_ms, email=email,
                          ip=ip, texts=[("name", name), ("company", body.company),
                                        ("title", body.title), ("note", body.note)])
    agent = request.headers.get("user-agent") or ""

    def _work():
        conn = _conn()
        try:
            market = _load_market(conn, market_id)
            if mc.too_many_today(conn, ip):
                raise HTTPException(status_code=429,
                                    detail="Too many requests from this address today")
            row_id = mc.store(conn, market, kind=kind, name=name, email=email,
                              company=(body.company or "").strip() or None,
                              title=(body.title or "").strip() or None,
                              note=(body.note or "").strip() or None, ip=ip, ua=agent,
                              spam=spam)
            return {"ok": True, "id": row_id}
        finally:
            conn.close()

    return await asyncio.to_thread(_work)


class NewsTip(BaseModel):
    url: str = Field(..., min_length=8, max_length=1000)
    note: Optional[str] = Field(None, max_length=2000)
    email: Optional[str] = Field(None, max_length=254)
    nickname: Optional[str] = Field(None, max_length=300)   # honeypot, see market_contact
    elapsed_ms: Optional[float] = None                        # page load -> submit


_TIP_URL_RE = re.compile(r"^https?://[^\s/]+\.[^\s]+$", re.I)


def _notify_news_tip(market: Dict[str, Any], row_id: int, url: str,
                     note: Optional[str], email: Optional[str]) -> bool:
    """Stored first, mailed second, like a vendor request."""
    import html as _html

    to = [a.strip() for a in (os.getenv("MARKET_TRIAL_NOTIFY_EMAIL") or "").split(",")
          if a.strip()]
    if not to:
        logger.info("news tip %s stored; MARKET_TRIAL_NOTIFY_EMAIL is unset, so no mail was sent",
                    row_id)
        return False
    try:
        from app.services.email_service import EmailService
        svc = EmailService()
        if not svc.is_available():
            logger.warning("news tip %s stored; email service not configured", row_id)
            return False
        lines = [f"Link: {url}", f"Note: {note or '-'}", f"From: {email or '-'}",
                 f"Market: {market['name']} (id {market['id']})", f"Tip id: {row_id}"]
        html_body = "<p>" + "<br>".join(_html.escape(l) for l in lines) + "</p>"
        return bool(svc.send_email(to, f"News tip — {market['name']}", html_body, "\n".join(lines)))
    except Exception as exc:  # noqa: BLE001 — never fail the request over mail
        logger.warning("news tip %s stored; notification failed: %s", row_id, exc)
        return False


@router.post("/markets/{market_id}/news-tip", status_code=201)
async def market_news_tip(market_id: int, body: NewsTip, request: Request):
    """A reader points us at a story: a link, what it is, and an email if
    they want an answer. No session; the same daily limit per address as
    the trial and vendor requests, shared with them."""
    url = body.url.strip()
    note = (body.note or "").strip() or None
    email = (body.email or "").strip().lower() or None
    if not _TIP_URL_RE.match(url):
        raise HTTPException(status_code=422, detail="A link starting with http:// or https:// is required")
    if email and not _TRIAL_EMAIL_RE.match(email):
        raise HTTPException(status_code=422, detail="That email address does not look right")
    ip = _client_ip(request)
    from app.services import market_contact as mc
    spam = mc.spam_reason(honeypot=body.nickname, elapsed_ms=body.elapsed_ms, email=email,
                          ip=ip, texts=[("note", note)])
    agent = (request.headers.get("user-agent") or "")[:400]

    def _work():
        conn = _conn()
        try:
            market = _load_market(conn, market_id)
            if ip:
                recent = conn.execute(text("""
                    SELECT (SELECT COUNT(*) FROM market_news_tips
                             WHERE ip = :ip AND created_at > NOW() - INTERVAL '1 day')
                         + (SELECT COUNT(*) FROM market_vendor_requests
                             WHERE ip = :ip AND created_at > NOW() - INTERVAL '1 day')
                         + (SELECT COUNT(*) FROM market_trial_requests
                             WHERE ip = :ip AND created_at > NOW() - INTERVAL '1 day')
                """), {"ip": ip}).scalar() or 0
                if recent >= TRIAL_REQUESTS_PER_IP_PER_DAY:
                    raise HTTPException(status_code=429,
                                        detail="Too many requests from this address today")
            row_id = conn.execute(text("""
                INSERT INTO market_news_tips (market_id, url, note, email, ip, user_agent, spam_reason)
                VALUES (:m, :u, :n, :e, :ip, :ua, :spam)
                RETURNING id
            """), {"m": market_id, "u": url, "n": note, "e": email, "ip": ip, "ua": agent,
                   "spam": spam}).scalar()
            conn.commit()
            if spam:
                logger.info("news tip %s from %s held by the bot check: %s", row_id, ip, spam)
            elif _notify_news_tip(market, row_id, url, note, email):
                conn.execute(text("UPDATE market_news_tips SET notified = true WHERE id = :i"),
                             {"i": row_id})
                conn.commit()
            return {"ok": True, "id": int(row_id)}
        finally:
            conn.close()

    return await asyncio.to_thread(_work)


# ---------------------------------------------------------------------------
# Held posts: what the bot checks kept back from the public forms
# ---------------------------------------------------------------------------

_HELD_TABLES = {"tip": "market_news_tips", "vendor": "market_vendor_requests",
                "request": "market_trial_requests"}
_HELD_SQL = """
    SELECT 'tip' AS kind, id, created_at, spam_reason, ip, user_agent, notified,
           url AS link, note, email, NULL AS name, NULL AS company, NULL AS title,
           'News tip' AS label
      FROM market_news_tips WHERE market_id = :m AND spam_reason IS NOT NULL
    UNION ALL
    SELECT 'vendor', id, created_at, spam_reason, ip, user_agent, notified,
           website, note, email, NULL, company, NULL, 'Missing vendor'
      FROM market_vendor_requests WHERE market_id = :m AND spam_reason IS NOT NULL
    UNION ALL
    SELECT 'request', id, created_at, spam_reason, ip, user_agent, notified,
           NULL, note, email, name, company, title,
           CASE surface WHEN 'advisory' THEN 'Advisory request'
                        WHEN 'data' THEN 'Data access request'
                        ELSE 'Trial request' END
      FROM market_trial_requests WHERE market_id = :m AND spam_reason IS NOT NULL
"""


@router.get("/markets/{market_id}/held-posts")
async def list_held_posts(market_id: int, limit: int = Query(200, ge=1, le=1000),
                          session=Depends(verify_session_api)):
    """Posts the bot checks kept back (market_contact.spam_reason), newest
    first, across the three form tables. Held rows were never mailed; the
    Held posts tab releases or deletes them."""
    def _work():
        conn = _conn()
        try:
            _load_market(conn, market_id)
            rows = conn.execute(text(_HELD_SQL + " ORDER BY created_at DESC LIMIT :lim"),
                                {"m": market_id, "lim": limit}).mappings().all()
            return {"items": [dict(r) for r in rows]}
        finally:
            conn.close()

    return await asyncio.to_thread(_work)


def _held_row(conn, market_id: int, kind: str, row_id: int) -> Dict[str, Any]:
    if kind not in _HELD_TABLES:
        raise HTTPException(status_code=404, detail="Unknown kind")
    row = conn.execute(text(f"""
        SELECT * FROM {_HELD_TABLES[kind]}
         WHERE market_id = :m AND id = :i AND spam_reason IS NOT NULL"""),
                       {"m": market_id, "i": row_id}).mappings().first()
    if not row:
        raise HTTPException(status_code=404, detail="No held post with that id")
    return dict(row)


# ---------------------------------------------------------------------------
# News tips: accept one onto the pages, or decline it
# ---------------------------------------------------------------------------

_TIP_READS: set = set()


def _who(session) -> str:
    """The signed-in editor's username. ``verify_session_api`` returns the
    user's record for a password login and the session for an OAuth one."""
    if isinstance(session, dict):
        user = session.get("username") or session.get("user") or session.get("email")
        if isinstance(user, dict):
            user = user.get("username") or user.get("email")
        return str(user or "editor")
    return str(getattr(session, "username", None) or "editor")


@router.get("/markets/{market_id}/news-tips")
async def list_news_tips(market_id: int, session=Depends(verify_session_api)):
    """Open news tips and the ones handled in the last 30 days. Opening the
    list also closes any open tip whose link the market already holds."""
    from app.services import market_tips

    def _work():
        conn = _conn()
        try:
            _load_market(conn, market_id)
            return market_tips.list_tips(conn, market_id)
        finally:
            conn.close()

    return await asyncio.to_thread(_work)


@router.post("/markets/{market_id}/news-tips/{tip_id}/accept")
async def accept_news_tip(market_id: int, tip_id: int, session=Depends(verify_session_api)):
    """Fetch the tip's link, store it as a market article and have it read.
    The read (model calls) runs in the background; the tab shows its result."""
    from app.services import market_tips

    try:
        out = await market_tips.accept(market_id, tip_id, _who(session))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    if out.get("read"):
        job = asyncio.create_task(market_tips.read_and_record(market_id, tip_id, out["uri"]))
        _TIP_READS.add(job)
        job.add_done_callback(_TIP_READS.discard)
    return out


@router.post("/markets/{market_id}/news-tips/{tip_id}/decline")
async def decline_news_tip(market_id: int, tip_id: int, session=Depends(verify_session_api)):
    from app.services import market_tips

    def _work():
        conn = _conn()
        try:
            _load_market(conn, market_id)
            try:
                return market_tips.decline(conn, market_id, tip_id, _who(session))
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc))
        finally:
            conn.close()

    return await asyncio.to_thread(_work)


@router.post("/markets/{market_id}/held-posts/{kind}/{row_id}/release")
async def release_held_post(market_id: int, kind: str, row_id: int,
                            session=Depends(verify_session_api)):
    """A wrong call: clear the reason and send the editors the mail the post
    would have had, so it is handled like any other request from here on."""
    from app.services import market_contact as mc

    def _work():
        conn = _conn()
        try:
            market = _load_market(conn, market_id)
            row = _held_row(conn, market_id, kind, row_id)
            table = _HELD_TABLES[kind]
            conn.execute(text(f"UPDATE {table} SET spam_reason = NULL WHERE id = :i"), {"i": row_id})
            conn.commit()
            if kind == "tip":
                sent = _notify_news_tip(market, row_id, row["url"], row.get("note"), row.get("email"))
            elif kind == "vendor":
                sent = _notify_vendor_request(market, row_id, row["company"], row.get("website"),
                                              row["email"], row.get("note"))
            elif row.get("surface") in mc.KINDS:
                sent = mc._notify(market, row_id, kind=row["surface"], name=row["name"], email=row["email"],
                                  company=row.get("company"), title=row.get("title"), note=row.get("note"))
            else:
                sent = _notify_trial_request(market, row_id, row["name"], row["email"], row.get("title"))
            if sent:
                conn.execute(text(f"UPDATE {table} SET notified = true WHERE id = :i"), {"i": row_id})
                conn.commit()
            logger.info("held %s %s released by %s; mailed=%s", kind, row_id,
                        getattr(session, "username", None) or session, sent)
            return {"ok": True, "mailed": bool(sent)}
        finally:
            conn.close()

    return await asyncio.to_thread(_work)


@router.delete("/markets/{market_id}/held-posts/{kind}/{row_id}")
async def delete_held_post(market_id: int, kind: str, row_id: int,
                           session=Depends(verify_session_api)):
    def _work():
        conn = _conn()
        try:
            _load_market(conn, market_id)
            _held_row(conn, market_id, kind, row_id)
            conn.execute(text(f"DELETE FROM {_HELD_TABLES[kind]} WHERE id = :i"), {"i": row_id})
            conn.commit()
            return {"ok": True}
        finally:
            conn.close()

    return await asyncio.to_thread(_work)


@router.get("/markets/{market_id}/export.zip")
async def market_export_bundle(market_id: int,
                               session=Depends(verify_session)):
    """Every dataset this market holds, as one download.

    Nine CSVs, the registry and analyses as JSON, and a README saying what each
    file is and when it was collected. A folder of numbers with no note about
    where they came from is a folder somebody will misread in six months.
    """
    import io
    import zipfile

    from fastapi.responses import Response

    def _work():
        conn = _conn()
        try:
            market = _load_market(conn, market_id)
            from app.services import market_analysis as man

            buf = io.BytesIO()
            stamp = datetime.now(timezone.utc)
            manifest = []
            with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
                for name in mp.DATASETS:
                    try:
                        rows = mp.build_table(conn, market_id, name)
                    except Exception as exc:  # noqa: BLE001
                        logger.warning("export %s failed: %s", name, exc)
                        continue
                    zf.writestr(f"{name}.csv", mp.table_csv(rows))
                    manifest.append((f"{name}.csv", len(rows),
                                     mp.DATASETS[name]))

                analyses = {}
                for name in man.ANALYSES:
                    try:
                        analyses[name] = man.run(conn, market_id, name)
                    except Exception as exc:  # noqa: BLE001
                        logger.warning("export analysis %s: %s", name, exc)
                payload = {
                    "market": {k: market[k] for k in
                               ("id", "name", "slug", "question",
                                "description")},
                    "generated_at": stamp.isoformat(),
                    "overview": mp.build_overview(conn, market, days=30),
                    "analyses": analyses,
                }
                zf.writestr("market.json",
                            json.dumps(payload, indent=1, default=str))

                readme = [
                    f'{market["name"]} — Market Monitor export',
                    f'Generated {stamp.strftime("%Y-%m-%d %H:%M UTC")}',
                    "",
                    (market.get("question") or "").strip(),
                    "",
                    "Files:",
                ]
                for filename, count, description in manifest:
                    readme.append(f"  {filename:16s} {count:>6} rows  {description}")
                readme += [
                    "  market.json           the registry, the standing "
                    "picture and the four analyses",
                    "",
                    "Notes:",
                    "  Every figure is a count of stored records. Nothing here "
                    "is estimated or modelled.",
                    "  Coverage varies by dataset: company measurements exist "
                    "only for vendors whose",
                    "  pages have been read, and each analysis in market.json "
                    "carries its own coverage.",
                    "  Vendor posts carry a review verdict saying whether the "
                    "post states a fact.",
                    "  Funding figures are floors — they cover disclosed "
                    "raises only.",
                ]
                zf.writestr("README.txt", "\n".join(readme))

            return market["slug"], buf.getvalue()
        finally:
            conn.close()

    slug, blob = await asyncio.to_thread(_work)
    name = f'{slug}-{datetime.now(timezone.utc).strftime("%Y-%m-%d")}.zip'
    return Response(content=blob, media_type="application/zip",
                    headers={"Content-Disposition":
                             f'attachment; filename="{name}"'})


class BriefingRequest(BaseModel):
    period_kind: str = Field("month", pattern="^(day|week|month|year)$")
    # Any date inside the desired period — "August 2026" from ref_date
    # 2026-08-01 or 2026-08-17, either resolves the same month. Kept as a
    # single field rather than year+month+day so one shape covers all four
    # kinds. Omit it for the last complete period of the chosen kind.
    ref_date: Optional[date] = None
    model: Optional[str] = None
    store: bool = True


@router.post("/markets/{market_id}/briefings")
async def market_briefing_generate(market_id: int, body: BriefingRequest,
                                   session=Depends(verify_session_api)):
    """Write the briefing for one day, week, month or year: facts from stored
    rows, prose on top.

    Defaults to the last complete period of the chosen kind. A briefing about
    a period still in progress is one that will be wrong by the time it ends,
    so that is rejected outright rather than only defaulted around.
    """
    from app.services import market_briefing as mbr

    ref = body.ref_date or mbr.default_ref(body.period_kind)
    start, end, period_label = mbr.period_bounds(body.period_kind, ref)
    if end >= datetime.now(timezone.utc).date():
        raise HTTPException(400, "That period is not complete yet.")

    conn = _conn()
    try:
        market = await asyncio.to_thread(_load_market, conn, market_id)
        result = await mbr.generate(conn, market, start=start, end=end,
                                    period_label=period_label,
                                    model=body.model, store=body.store)
        # The facts block is large and the caller usually wants the prose. It
        # is stored either way and readable through the detail route.
        result.pop("facts", None)
        return result
    finally:
        conn.close()


@router.get("/markets/{market_id}/briefings")
async def market_briefings(market_id: int,
                           limit: int = Query(24, ge=1, le=120),
                           session=Depends(verify_session_api)):
    """Briefings for this market, newest period first."""
    from app.services import market_briefing as mbr

    def _work():
        conn = _conn()
        try:
            _load_market(conn, market_id)
            return {"briefings": mbr.listing(conn, market_id, limit)}
        finally:
            conn.close()

    return await asyncio.to_thread(_work)


@router.get("/markets/{market_id}/briefings/{briefing_id}")
async def market_briefing_detail(market_id: int, briefing_id: int,
                                 session=Depends(verify_session_api)):
    """One briefing, with the facts it was written from.

    The facts are returned deliberately: they are how a reader checks the
    prose. A figure in the briefing that is not in the facts is a fabrication,
    and without them that check cannot be made.
    """
    from app.services import market_briefing as mbr

    def _work():
        conn = _conn()
        try:
            _load_market(conn, market_id)
            row = mbr.get(conn, market_id, briefing_id)
            if not row:
                raise HTTPException(status_code=404, detail="Briefing not found")
            return row
        finally:
            conn.close()

    return await asyncio.to_thread(_work)


class BriefingStatus(BaseModel):
    status: str = Field(..., pattern="^(draft|approved|rejected)$")
    override: bool = Field(False, description="Approve despite citation findings that would otherwise refuse it.")


class BriefingWrite(BaseModel):
    kind: str = Field("analysis", pattern="^(analysis|note)$")
    title: str = Field(..., min_length=1, max_length=300)
    report_content: str = Field(..., min_length=1, max_length=200_000)
    author: Optional[str] = Field(None, max_length=120)


@router.post("/markets/{market_id}/briefings/write")
async def market_piece_write(market_id: int, body: BriefingWrite,
                             session=Depends(verify_session_api)):
    """A piece a person wrote — an analysis or a note — saved as a draft.
    Approve it like a briefing and it goes on the front page and into the
    feed; edits keep every earlier text."""
    from app.services import market_briefing as mbr
    by = _session_user(session)

    def _work():
        conn = _conn()
        try:
            market = _load_market(conn, market_id)
            try:
                row = mbr.create_piece(conn, market, kind=body.kind, title=body.title,
                                       content=body.report_content,
                                       author=body.author, saved_by=by)
            except ValueError as exc:
                raise HTTPException(status_code=422, detail=str(exc))
            # Every save reads each citation against its source (piece_citations);
            # the findings land in the piece's lint, and approval refuses an
            # unsupported one.
            from app.services import piece_citations as pc
            pc.run_and_store(conn, market_id, row)
            return mbr.get(conn, market_id, int(row["id"]))
        finally:
            conn.close()

    return await asyncio.to_thread(_work)


@router.put("/markets/{market_id}/briefings/{briefing_id}/status")
async def market_briefing_status(market_id: int, briefing_id: int,
                                 body: BriefingStatus,
                                 session=Depends(verify_session_api)):
    """Approve or reject a briefing. Regenerating one returns it to draft."""
    from app.services import market_briefing as mbr

    def _work():
        conn = _conn()
        try:
            market = _load_market(conn, market_id)
            if body.status == "approved" and not body.override:
                from app.services import piece_citations as pc
                current = mbr.get(conn, market_id, briefing_id)
                if current and current.get("kind") in ("analysis", "note"):
                    # Re-read the citations now: the index or the text may have
                    # changed since the last save.
                    findings = pc.run_and_store(conn, market_id, current)
                    bad = pc.blocking(findings)
                    if bad:
                        raise HTTPException(
                            status_code=409,
                            detail="Not approved: " + "; ".join(b["detail"] for b in bad)
                                   + ". Fix the citation, or approve with override=true.")
            if not mbr.set_status(conn, market_id, briefing_id, body.status):
                raise HTTPException(status_code=404, detail="Briefing not found")
            # An approved briefing is a news-feed item; anything else is not.
            feed = mbr.sync_feed_entry(conn, market, briefing_id)
            return {"ok": True, "id": briefing_id, "status": body.status,
                    "feed": feed}
        finally:
            conn.close()

    return await asyncio.to_thread(_work)


class BriefingEdit(BaseModel):
    report_content: str = Field(..., min_length=1, max_length=200_000)
    title: Optional[str] = Field(None, max_length=300)


def _session_user(session) -> Optional[str]:
    """The person's name for an audit column. The session's ``user`` is a
    dict on this stack, so take its username or email, never its repr."""
    if not isinstance(session, dict):
        return None
    user = session.get("user")
    if isinstance(user, dict):
        for key in ("username", "email", "name"):
            if user.get(key):
                return str(user[key])[:120]
    for key in ("username", "email"):
        if session.get(key):
            return str(session[key])[:120]
    return str(user)[:120] if isinstance(user, str) and user else None


@router.put("/markets/{market_id}/briefings/{briefing_id}")
async def market_briefing_edit(market_id: int, briefing_id: int, body: BriefingEdit,
                               session=Depends(verify_session_api)):
    """Replace the briefing's text with a person's. The previous text is
    kept as a revision; an approved briefing's feed item follows the edit."""
    from app.services import market_briefing as mbr
    by = _session_user(session)

    def _work():
        conn = _conn()
        try:
            market = _load_market(conn, market_id)
            try:
                row = mbr.save_edit(conn, market, briefing_id,
                                    content=body.report_content, title=body.title,
                                    saved_by=by)
                if row and row.get("kind") in ("analysis", "note"):
                    from app.services import piece_citations as pc
                    pc.run_and_store(conn, market_id, row)
                    row = mbr.get(conn, market_id, briefing_id)
            except ValueError as exc:
                raise HTTPException(status_code=422, detail=str(exc))
            if not row:
                raise HTTPException(status_code=404, detail="Briefing not found")
            return row
        finally:
            conn.close()

    return await asyncio.to_thread(_work)


@router.get("/markets/{market_id}/briefings/{briefing_id}/revisions")
async def market_briefing_revisions(market_id: int, briefing_id: int,
                                    session=Depends(verify_session_api)):
    from app.services import market_briefing as mbr

    def _work():
        conn = _conn()
        try:
            _load_market(conn, market_id)
            if not mbr.get(conn, market_id, briefing_id):
                raise HTTPException(status_code=404, detail="Briefing not found")
            return {"revisions": mbr.revisions(conn, market_id, briefing_id)}
        finally:
            conn.close()

    return await asyncio.to_thread(_work)


@router.get("/markets/{market_id}/briefings/{briefing_id}/revisions/{revision_id}")
async def market_briefing_revision(market_id: int, briefing_id: int, revision_id: int,
                                   session=Depends(verify_session_api)):
    from app.services import market_briefing as mbr

    def _work():
        conn = _conn()
        try:
            _load_market(conn, market_id)
            row = mbr.revision(conn, market_id, briefing_id, revision_id)
            if not row:
                raise HTTPException(status_code=404, detail="Revision not found")
            return row
        finally:
            conn.close()

    return await asyncio.to_thread(_work)


@router.post("/markets/{market_id}/briefings/{briefing_id}/revisions/{revision_id}/restore")
async def market_briefing_restore(market_id: int, briefing_id: int, revision_id: int,
                                  session=Depends(verify_session_api)):
    from app.services import market_briefing as mbr
    by = _session_user(session)

    def _work():
        conn = _conn()
        try:
            market = _load_market(conn, market_id)
            row = mbr.restore(conn, market, briefing_id, revision_id, saved_by=by)
            if not row:
                raise HTTPException(status_code=404, detail="Revision not found")
            return row
        finally:
            conn.close()

    return await asyncio.to_thread(_work)


@router.get("/markets/{market_id}/briefings/{briefing_id}/report.html")
async def market_briefing_page(market_id: int, briefing_id: int,
                               session=Depends(verify_session)):
    """The briefing as a page. This is the URL its news-feed item opens.

    A session is required, and a reader without one is sent to the login
    page rather than shown a 401, because this link is followed by people
    clicking a feed card, not by machines.
    """
    from fastapi.responses import HTMLResponse
    from app.services import market_briefing as mbr

    def _work():
        conn = _conn()
        try:
            market = _load_market(conn, market_id)
            row = mbr.get(conn, market_id, briefing_id)
            if not row:
                raise HTTPException(status_code=404, detail="Briefing not found")
            return mbr.render_page(market, row)
        finally:
            conn.close()

    return HTMLResponse(await asyncio.to_thread(_work))


class ReviewFix(BaseModel):
    value: Any = None
    source: str = Field(..., min_length=1, max_length=500)
    note: str = ""


#: Event rebuilds started by an Accept, held so they are not collected mid-run.
_EVENT_REBUILDS: set = set()


class ReviewClose(BaseModel):
    outcome: str = Field(..., pattern="^(accepted|dismissed)$")
    note: str = ""


@router.post("/markets/{market_id}/review-tasks/{task_id}/fix")
async def market_review_fix(market_id: int, task_id: int, body: ReviewFix,
                            session=Depends(verify_session_api)):
    """Answer a review task by correcting the value it complains about."""
    from app.services import market_review as mrv

    def _work():
        conn = _conn()
        try:
            _load_market(conn, market_id)
            try:
                return mrv.apply_fix(conn, market_id, task_id, value=body.value,
                                     source=body.source, note=body.note)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc))
        finally:
            conn.close()

    return await asyncio.to_thread(_work)


@router.post("/markets/{market_id}/review-tasks/{task_id}/close")
async def market_review_close(market_id: int, task_id: int, body: ReviewClose,
                              session=Depends(verify_session_api)):
    """Accept a task as unanswerable, or dismiss it as mistaken.

    Accepting a refused vendor article admits it to the market; its events are
    then rebuilt in the background, so the reply does not wait on the model.
    """
    from app.services import market_review as mrv

    def _work():
        conn = _conn()
        try:
            _load_market(conn, market_id)
            try:
                return mrv.close_task(conn, market_id, task_id,
                                      outcome=body.outcome, note=body.note)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc))
        finally:
            conn.close()

    out = await asyncio.to_thread(_work)
    if out.get("admitted"):
        job = asyncio.create_task(
            mrv.rebuild_events(market_id, task_id, out["admitted"]))
        _EVENT_REBUILDS.add(job)
        job.add_done_callback(_EVENT_REBUILDS.discard)
        out["rebuilding"] = True
    return out


@router.post("/markets/{market_id}/review-tasks/auto-close")
async def market_review_auto_close(market_id: int,
                                   dry_run: bool = Query(False),
                                   session=Depends(verify_session_api)):
    """Close tasks that collection has since answered."""
    from app.services import market_review as mrv

    def _work():
        conn = _conn()
        try:
            _load_market(conn, market_id)
            return mrv.auto_close(conn, market_id, dry_run=dry_run)
        finally:
            conn.close()

    return await asyncio.to_thread(_work)


@router.get("/markets/{market_id}/jobs")
async def market_jobs(market_id: int,
                      brand_id: Optional[int] = Query(None),
                      status: Optional[str] = Query(
                          None, description="currently_observed, "
                                            "newly_observed, "
                                            "no_longer_observed or "
                                            "first_observation."),
                      source: Optional[str] = Query(
                          None, description="linkedin_jobs, or ats_jobs for "
                                            "the company's own hiring system."),
                      page: int = Query(1, ge=1),
                      page_size: int = Query(50, ge=1, le=500),
                      sort: str = Query("vendor:asc"),
                      fmt: str = Query("json", pattern="^(json|csv)$"),
                      session=Depends(verify_session_api)):
    """The job listings behind the hiring counts, each with its URL.

    ``openings`` and ``postings`` are still returned so existing callers keep
    working, alongside the paginated envelope every other list uses.
    """
    from fastapi.responses import Response

    from app.services import market_lists as ml

    def _work():
        conn = _conn()
        try:
            market = _load_market(conn, market_id)
            return market, ml.jobs(conn, market_id, brand_id=brand_id,
                                   status=status, source=source, page=page,
                                   page_size=(500 if fmt == "csv" else page_size),
                                   sort=sort, include_all=(fmt != "csv"))
        finally:
            conn.close()

    market, out = await asyncio.to_thread(_work)
    if fmt == "csv":
        return _list_csv(market, "jobs", out)
    # The old shape, kept beside the new one rather than replaced: the vendor
    # page and the hiring panel both read `postings` today, and both expect
    # every listing rather than the first page.
    out["openings"] = out["meta"]["pagination"]["total"]
    out["postings"] = out.pop("_all", out["data"])
    return out


def _list_csv(market: Dict[str, Any], name: str, out: Dict[str, Any]):
    """A list as CSV, from the same rows the JSON returned.

    Same rows and same filters, so an export cannot disagree with the screen.
    """
    from fastapi.responses import Response

    from app.services import market_lists as ml

    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    filename = f"{market['slug']}-{name}-{stamp}.csv"
    return Response(
        content=ml.csv_of(out["data"]), media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'})


@router.get("/markets/{market_id}/posts")
async def market_posts(
    market_id: int,
    days: Optional[int] = Query(None, ge=1, le=3650),
    vendor_id: Optional[int] = Query(None),
    platform: Optional[str] = Query(None),
    ownership: Optional[str] = Query(
        None, description="owned, reshared or earned. A reshare is neither the "
                          "vendor speaking nor coverage of it."),
    classification: Optional[str] = Query(
        None, description="signal, commentary, noise or unreviewed."),
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=500),
    sort: str = Query("published_at:desc"),
    fmt: str = Query("json", pattern="^(json|csv)$"),
    session=Depends(verify_session_api),
):
    """The posts behind a post count.

    Pass the same ``days`` the card used. The window bound is a string
    comparison against a TEXT column, so a window computed independently here
    would disagree with the card by whatever sits on the boundary.
    """
    from app.services import market_lists as ml

    def _work():
        conn = _conn()
        try:
            market = _load_market(conn, market_id)
            return market, ml.posts(
                conn, market_id, days=days, vendor_id=vendor_id,
                platform=platform, ownership=ownership,
                classification=classification, page=page,
                page_size=(500 if fmt == "csv" else page_size), sort=sort)
        finally:
            conn.close()

    market, out = await asyncio.to_thread(_work)
    return _list_csv(market, "posts", out) if fmt == "csv" else out


@router.get("/markets/{market_id}/coverage/items")
async def market_coverage_items(
    market_id: int,
    days: Optional[int] = Query(None, ge=1, le=3650),
    week: Optional[str] = Query(
        None, description="ISO date inside the week, as the chart's x-axis "
                          "carries it."),
    source: Optional[str] = Query(
        None, description="news, vendor_linkedin, or a platform name."),
    vendor_id: Optional[int] = Query(None),
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=500),
    sort: str = Query("published_at:desc"),
    fmt: str = Query("json", pattern="^(json|csv)$"),
    session=Depends(verify_session_api),
):
    """The records behind one bar of the weekly content chart."""
    from app.services import market_lists as ml

    def _work():
        conn = _conn()
        try:
            market = _load_market(conn, market_id)
            return market, ml.coverage_items(
                conn, market_id, days=days, week=week, source=source,
                vendor_id=vendor_id, page=page,
                page_size=(500 if fmt == "csv" else page_size), sort=sort)
        finally:
            conn.close()

    market, out = await asyncio.to_thread(_work)
    return _list_csv(market, "coverage", out) if fmt == "csv" else out


@router.get("/markets/{market_id}/funding/vendors")
async def market_funding_vendors(
    market_id: int,
    stage: Optional[str] = Query(None, description="A stage group name."),
    disclosure: Optional[str] = Query(
        None, description="disclosed, undisclosed or unavailable. Undisclosed "
                          "is a company that did not say; unavailable is data "
                          "we do not have."),
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=500),
    sort: str = Query("disclosed:desc"),
    fmt: str = Query("json", pattern="^(json|csv)$"),
    session=Depends(verify_session_api),
):
    """Funding per vendor, each field labelled with where it came from."""
    from app.services import market_lists as ml

    def _work():
        conn = _conn()
        try:
            market = _load_market(conn, market_id)
            return market, ml.funding_vendors(
                conn, market_id, stage=stage, disclosure=disclosure, page=page,
                page_size=(500 if fmt == "csv" else page_size), sort=sort)
        finally:
            conn.close()

    market, out = await asyncio.to_thread(_work)
    return _list_csv(market, "funding", out) if fmt == "csv" else out


# Literal before parameterised: `/funding/investors` must not be captured by
# `/funding/investors/{investor}`, and FastAPI matches in declaration order.
@router.get("/markets/{market_id}/funding/investors")
async def market_investors(
    market_id: int,
    min_vendors: int = Query(2, ge=1, le=50),
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=500),
    fmt: str = Query("json", pattern="^(json|csv)$"),
    session=Depends(verify_session_api),
):
    """Investors appearing in more than one monitored vendor's record.

    Portfolio overlap only. It says nothing about amount invested, ownership,
    who led a round, or how the investment did.
    """
    from app.services import market_lists as ml

    def _work():
        conn = _conn()
        try:
            market = _load_market(conn, market_id)
            return market, ml.investors(
                conn, market_id, min_vendors=min_vendors, page=page,
                page_size=(500 if fmt == "csv" else page_size))
        finally:
            conn.close()

    market, out = await asyncio.to_thread(_work)
    return _list_csv(market, "investors", out) if fmt == "csv" else out


@router.get("/markets/{market_id}/funding/investors/{investor}")
async def market_investor_vendors(
    market_id: int, investor: str,
    fmt: str = Query("json", pattern="^(json|csv)$"),
    session=Depends(verify_session_api),
):
    """Every monitored vendor whose record names one investor."""
    from app.services import market_lists as ml

    def _work():
        conn = _conn()
        try:
            market = _load_market(conn, market_id)
            return market, ml.investor_vendors(conn, market_id, investor)
        finally:
            conn.close()

    market, out = await asyncio.to_thread(_work)
    return _list_csv(market, "investor", out) if fmt == "csv" else out


@router.get("/markets/{market_id}/voices/{author}/posts")
async def market_voice_posts(
    market_id: int, author: str,
    days: Optional[int] = Query(None, ge=1, le=3650),
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=500),
    fmt: str = Query("json", pattern="^(json|csv)$"),
    session=Depends(verify_session_api),
):
    """Every relevant post by one account, and what made each one match."""
    from app.services import market_lists as ml

    def _work():
        conn = _conn()
        try:
            market = _load_market(conn, market_id)
            return market, ml.voice_posts(
                conn, market_id, author, days=days, page=page,
                page_size=(500 if fmt == "csv" else page_size))
        finally:
            conn.close()

    market, out = await asyncio.to_thread(_work)
    return _list_csv(market, "voice", out) if fmt == "csv" else out


@router.get("/markets/{market_id}/drilldown/{name}")
async def market_drilldown(market_id: int, name: str,
                           session=Depends(verify_session_api)):
    """The vendors behind one figure on the overview.

    Every number on that page used to be a dead end. "62 vendors with no
    signal" is the most useful figure there and there was no way to see which
    62.
    """
    from app.services import market_analysis as man

    def _work():
        conn = _conn()
        try:
            _load_market(conn, market_id)
            try:
                return man.drilldown(conn, market_id, name)
            except ValueError as exc:
                raise HTTPException(status_code=404, detail=str(exc))
        finally:
            conn.close()

    return await asyncio.to_thread(_work)


@router.get("/markets/{market_id}/voices")
async def market_voices(market_id: int,
                        days: Optional[int] = Query(None, ge=1, le=3650),
                        limit: int = Query(25, ge=1, le=200),
                        session=Depends(verify_session_api)):
    """The accounts posting about this market, ranked."""
    from app.services import market_analysis as man

    def _work():
        conn = _conn()
        try:
            _load_market(conn, market_id)
            return man.top_voices(conn, market_id, days=days, limit=limit)
        finally:
            conn.close()

    return await asyncio.to_thread(_work)


# ---------------------------------------------------------------------------
# Suspected seeding (docs/SPEC_reddit_seeding_detection.md, 6.10-6.11).
# Admin-only: a group names vendors and accounts, which is a claim about them.
# ---------------------------------------------------------------------------

def _require_admin(request: Request):
    from app.security.session import require_admin
    return require_admin(request)


@router.get("/markets/{market_id}/seeding")
async def market_seeding(market_id: int, session=Depends(_require_admin)):
    """The latest seeding run: every probable and possible group with its
    evidence, the published pieces that cited its posts, and any dismissal."""
    from app.services import market_seeding_store as mss

    def _work():
        conn = _conn()
        try:
            _load_market(conn, market_id)
            run = mss.latest_run(conn, market_id)
            if not run:
                return {"run": None, "groups": [], "write_enabled": mss.write_enabled()}
            groups = run.get("groups") or []
            for g in groups:
                if g.get("grade") == "probable":
                    g["citations"] = mss.published_citations(
                        conn, market_id, [p["uri"] for p in g.get("seed_posts") or []])
            excluded_total = conn.execute(text("""
                SELECT COUNT(*) FROM bw_market_articles
                 WHERE market_id = :m AND review_verdict = 'excluded'
                   AND review_kind = 'seeding'
            """), {"m": market_id}).scalar()
            return {
                "run": {k: (v.isoformat() if hasattr(v, "isoformat") else v)
                        for k, v in run.items() if k != "groups"},
                "groups": groups,
                "excluded_now": int(excluded_total or 0),
                "write_enabled": mss.write_enabled(),
            }
        finally:
            conn.close()

    return await asyncio.to_thread(_work)


class SeedingDismiss(BaseModel):
    reason: str = Field(..., min_length=1, max_length=1000)


@router.post("/markets/{market_id}/seeding/{group_key}/dismiss")
async def market_seeding_dismiss(market_id: int, group_key: str, body: SeedingDismiss,
                                 request: Request, session=Depends(_require_admin)):
    """Undo a group: its posts get their earlier verdicts back at once, and
    later runs leave them alone unless the group gains a new account."""
    from app.security.session import get_current_username
    from app.services import market_seeding_store as mss

    user = get_current_username(request)

    def _work():
        conn = _conn()
        try:
            _load_market(conn, market_id)
            return mss.dismiss_group(conn, market_id, group_key, user, body.reason)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        finally:
            conn.close()

    return await asyncio.to_thread(_work)


class FollowRequest(BaseModel):
    platform: str = Field(..., pattern="^(twitter|bluesky|reddit)$")
    handle: str = Field(..., min_length=1, max_length=200)


@router.get("/markets/{market_id}/follow")
async def market_follow_list(market_id: int, session=Depends(verify_session_api)):
    """The accounts we follow for this market: their timelines are read and
    the posts that touch the market kept, whatever the keyword collector saw."""
    from app.services import market_follow as mf

    def _work():
        conn = _conn()
        try:
            _load_market(conn, market_id)
            return {"accounts": mf.followed(conn, market_id)}
        finally:
            conn.close()

    return await asyncio.to_thread(_work)


@router.post("/markets/{market_id}/follow")
async def market_follow_add(market_id: int, body: FollowRequest,
                            session=Depends(verify_session_api)):
    """Follow an account. It is profiled first when it has no profile (two
    xpoz calls and one short model call), so the page can say who it is."""
    from app.services import market_follow as mf

    conn = _conn()
    try:
        market = await asyncio.to_thread(_load_market, conn, market_id)
    finally:
        conn.close()
    try:
        row = await mf.follow(get_database_instance(), body.platform, body.handle,
                              market["name"], market_id)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    except RuntimeError as exc:
        raise HTTPException(status_code=429, detail=str(exc))
    if not row:
        raise HTTPException(status_code=404,
                            detail=f"No {body.platform} account found for @{body.handle}")
    return row


@router.delete("/markets/{market_id}/follow")
async def market_follow_remove(market_id: int, body: FollowRequest,
                               session=Depends(verify_session_api)):
    from app.services import market_follow as mf

    if not await asyncio.to_thread(mf.unfollow, get_database_instance(),
                                   body.platform, body.handle, market_id):
        raise HTTPException(status_code=404, detail="Not on the list")
    return {"ok": True}


class AnalystFeed(BaseModel):
    firm: str = Field(..., min_length=1, max_length=60)
    url: str = Field(..., min_length=8, max_length=500, pattern=r"^https?://")


class AnalystFeeds(BaseModel):
    feeds: List[AnalystFeed] = Field(default_factory=list, max_length=20)


@router.get("/markets/{market_id}/analyst-feeds")
async def market_analyst_feeds(market_id: int, session=Depends(verify_session_api)):
    """The analyst firms' public feeds read for this market, and whether
    they are the defaults (nothing set on the market yet)."""
    from app.services import market_research as mres

    def _work():
        conn = _conn()
        try:
            market = _load_market(conn, market_id)
            return {"feeds": mres.feeds(market), "defaults": mres.uses_defaults(market)}
        finally:
            conn.close()

    return await asyncio.to_thread(_work)


@router.put("/markets/{market_id}/analyst-feeds")
async def set_market_analyst_feeds(market_id: int, payload: AnalystFeeds,
                                   session=Depends(verify_session_api)):
    """Replace the list and register it with the RSS monitor under the
    market's collection topic; a feed taken off the list is switched off."""
    from app.services import market_research as mres

    cleaned: List[Dict[str, str]] = []
    seen = set()
    for f in payload.feeds:
        url = f.url.strip()
        if url in seen:
            continue
        seen.add(url)
        cleaned.append({"firm": f.firm.strip(), "url": url})

    def _work():
        conn = _conn()
        try:
            market = _load_market(conn, market_id)
            conn.execute(text("""
                UPDATE bw_markets
                SET config = COALESCE(config, '{}'::jsonb)
                             || jsonb_build_object('analyst_feeds', CAST(:f AS JSONB)),
                    updated_at = NOW()
                WHERE id = :m
            """), {"m": market_id, "f": json.dumps(cleaned)})
            conn.commit()
            market = _load_market(conn, market_id)
            result = mres.sync_feeds(conn, market)
            return {"feeds": mres.feeds(market), "defaults": False, "sync": result}
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    return await asyncio.to_thread(_work)


@router.post("/markets/{market_id}/follow/collect")
async def market_follow_collect(market_id: int, session=Depends(verify_session_api)):
    """Read the followed accounts' timelines now and keep what touches the
    market. The poller does this on its own cadence as well."""
    from app.services import market_follow as mf

    def _work():
        conn = _conn()
        try:
            market = _load_market(conn, market_id)
            return mf.collect_followed(conn, market)
        finally:
            conn.close()

    return await asyncio.to_thread(_work)


class VoiceProfileRequest(BaseModel):
    author: str = Field(..., min_length=1, max_length=200)
    platform: str = Field(..., min_length=1, max_length=40)


class VoiceProfileAllRequest(BaseModel):
    days: Optional[int] = Field(None, ge=1, le=3650)
    limit: int = Field(50, ge=1, le=200)
    refresh: bool = False
    # "build" fetches from the platform; "reread" re-runs the model step over
    # stored profiles only (adds the market role to older profiles cheaply).
    mode: str = Field("build", pattern="^(build|reread)$")


@router.post("/markets/{market_id}/voices/profile")
async def market_voice_profile(market_id: int, body: VoiceProfileRequest,
                               session=Depends(verify_session_api)):
    """Build one voice's account profile, framed by this market.

    The same profile brand monitoring builds from the Accounts tab, stored in
    the same ``social_accounts`` row, so the two never disagree about a handle.
    """
    from app.services import market_voice_profiles as mvp

    conn = _conn()
    try:
        market = await asyncio.to_thread(_load_market, conn, market_id)
    finally:
        conn.close()
    try:
        prof = await mvp.profile_one(get_database_instance(), body.platform,
                                     body.author, market["name"])
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except RuntimeError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    if not prof:
        raise HTTPException(
            status_code=404,
            detail=f"No {body.platform} account found for @{body.author}")
    try:
        await asyncio.to_thread(mvp.link_vendor_accounts, get_database_instance(), market_id)
    except Exception as exc:  # noqa: BLE001
        logger.warning("linking vendor accounts failed: %s", exc)
    return prof


@router.post("/markets/{market_id}/voices/profile-all", status_code=202)
async def market_voice_profile_all(market_id: int, body: VoiceProfileAllRequest,
                                   session=Depends(verify_session_api)):
    """Profile every voice on the list that has no profile yet.

    Runs in the background; poll the GET for progress. ``refresh`` rebuilds
    the ones already profiled too.
    """
    from app.services import market_analysis as man
    from app.services import market_voice_profiles as mvp

    def _work():
        conn = _conn()
        try:
            market = _load_market(conn, market_id)
            return market, man.top_voices(conn, market_id, days=body.days,
                                          limit=body.limit)
        finally:
            conn.close()

    market, voices = await asyncio.to_thread(_work)
    try:
        return mvp.start_many(get_database_instance(), market_id, market["name"],
                              voices.get("voices") or [], refresh=body.refresh,
                              mode=body.mode)
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc))


@router.get("/markets/{market_id}/horizon")
async def market_horizon(market_id: int, session=Depends(verify_session_api)):
    """The latest stored Market Horizon, with movement against the one before.

    404 until a map has been computed; the page offers the compute button.
    """
    from app.services import market_horizon as mh

    def _work():
        conn = _conn()
        try:
            _load_market(conn, market_id)
            stored = mh.latest(conn, market_id, n=2)
            if not stored:
                raise HTTPException(status_code=404,
                                    detail="No Market Horizon computed yet")
            return mh.with_movement(stored[0], stored[1] if len(stored) > 1 else None)
        finally:
            conn.close()

    return await asyncio.to_thread(_work)


@router.post("/markets/{market_id}/horizon/compute", status_code=201)
async def market_horizon_compute(market_id: int,
                                 session=Depends(verify_session_api)):
    """Compute the map from today's readings, store it, and return it."""
    from app.services import market_horizon as mh

    def _work():
        conn = _conn()
        try:
            market = _load_market(conn, market_id)
            previous = mh.latest(conn, market_id, n=1)
            result = mh.compute(conn, market)
            result["id"] = mh.store(conn, result)
            return mh.with_movement(result, previous[0] if previous else None)
        finally:
            conn.close()

    return await asyncio.to_thread(_work)


@router.get("/markets/{market_id}/topics")
async def market_topics(market_id: int, session=Depends(verify_session_api)):
    """The newest stored "Being discussed" and "Emerging" run. 404 until
    one has been computed; the tick computes one a day."""
    from app.services import market_topics as mt

    def _work():
        conn = _conn()
        try:
            _load_market(conn, market_id)
            stored = mt.latest(conn, market_id)
            if not stored:
                raise HTTPException(status_code=404, detail="No topics computed yet")
            return stored
        finally:
            conn.close()

    return await asyncio.to_thread(_work)


@router.post("/markets/{market_id}/topics/compute", status_code=201)
async def market_topics_compute(
        market_id: int,
        model: Optional[str] = Query(None, description="Override the naming model."),
        session=Depends(verify_session_api)):
    """Group the last 30 days' headlines now, store and return the run.
    The gather and the store run in a thread on their own connections; the
    one model call is awaited on the loop between them."""
    from app.services import market_topics as mt

    def _compute():
        conn = _conn()
        try:
            market = _load_market(conn, market_id)
            return market, mt.compute(conn, market)
        finally:
            conn.close()

    market, result = await asyncio.to_thread(_compute)
    if not result.get("items"):
        raise HTTPException(status_code=422,
                            detail=result.get("reason") or "Nothing to group")
    try:
        await mt.group(result, market["name"], model=model)
    except mt.GroupingFailed as exc:
        raise HTTPException(status_code=502, detail=f"Grouping failed: {exc}")
    mt.rank(result)
    result.pop("items", None)

    def _store():
        conn = _conn()
        try:
            return mt.store(conn, result)
        finally:
            conn.close()

    result["id"] = await asyncio.to_thread(_store)
    return result


class HorizonControls(BaseModel):
    multipliers: Dict[str, float] = Field(default_factory=dict)
    note: Optional[str] = Field(None, max_length=4000)
    status: str = Field("active", pattern="^(active|acquired|closed|pivoted|incumbent)$")
    acquired_by: Optional[str] = Field(None, max_length=200)
    status_date: Optional[str] = Field(None, pattern=r"^\d{4}-\d{2}-\d{2}$")


@router.get("/markets/{market_id}/vendors/{brand_id}/horizon-controls")
async def get_horizon_controls(market_id: int, brand_id: int,
                               session=Depends(verify_session_api)):
    """The analyst's controls for one vendor on this market's horizon, and
    the inputs they can weight."""
    from app.services import market_horizon as mh

    def _work():
        conn = _conn()
        try:
            _load_market(conn, market_id)
            cfg = mh.load_config()
            return {"controls": mh.load_controls(conn, market_id).get(brand_id)
                    or {"multipliers": {}, "note": None, "status": "active",
                        "acquired_by": None, "status_date": None},
                    "inputs": {k: {"label": v["label"], "axis": v["axis"],
                                   "weight": v["weight"]}
                               for k, v in cfg["inputs"].items()},
                    "statuses": list(mh.STATUSES)}
        finally:
            conn.close()

    return await asyncio.to_thread(_work)


@router.put("/markets/{market_id}/vendors/{brand_id}/horizon-controls")
async def put_horizon_controls(market_id: int, brand_id: int, body: HorizonControls,
                               session=Depends(verify_session_api)):
    """Save the controls. Applied on the next compute, printed beside the
    vendor, so an adjustment is never silent."""
    from app.services import market_horizon as mh
    by = None
    if isinstance(session, dict):
        by = session.get("username") or session.get("user") or session.get("email")

    def _work():
        conn = _conn()
        try:
            _load_market(conn, market_id)
            if not conn.execute(text(
                    "SELECT 1 FROM bw_market_brands WHERE market_id = :m AND brand_id = :b"),
                    {"m": market_id, "b": brand_id}).scalar():
                raise HTTPException(status_code=404, detail="Vendor is not on this market")
            return mh.save_controls(
                conn, market_id, brand_id, multipliers=body.multipliers, note=body.note,
                status=body.status, acquired_by=body.acquired_by,
                status_date=body.status_date, updated_by=str(by) if by else None)
        finally:
            conn.close()

    return await asyncio.to_thread(_work)


@router.get("/markets/{market_id}/horizon/config")
async def market_horizon_config(market_id: int,
                                session=Depends(verify_session_api)):
    """The weights, window and cut-offs in force, and where to change them."""
    from app.services import market_horizon as mh
    return {"config": mh.load_config(), "path": mh.config_path(),
            "tiers": mh.TIERS, "what_it_is_not": mh.WHAT_IT_IS_NOT}


@router.get("/markets/{market_id}/voices/profile-all")
async def market_voice_profile_status(market_id: int,
                                      session=Depends(verify_session_api)):
    from app.services import market_voice_profiles as mvp
    return mvp.status(market_id)


@router.get("/markets/{market_id}/channel-mix")
async def market_channel_mix(market_id: int,
                             days: Optional[int] = Query(None, ge=1, le=3650),
                             session=Depends(verify_session_api)):
    """How coverage splits across kinds of source, and how that moved."""
    from app.services import market_analysis as man

    def _work():
        conn = _conn()
        try:
            _load_market(conn, market_id)
            return man.channel_mix(conn, market_id, days=days)
        finally:
            conn.close()

    return await asyncio.to_thread(_work)


@router.get("/markets/{market_id}/leaderboards")
async def market_leaderboards(market_id: int,
                              days: Optional[int] = Query(30, ge=1, le=3650),
                              session=Depends(verify_session_api)):
    """Per-network rankings and named hires — the Coverage tab's highlights.

    Kept as its own endpoint rather than folded into ``/analysis`` because
    these two reads only ever make sense windowed, and the market-wide
    ``/analysis`` dispatch mixes some period-aware analyses (signal/noise,
    hiring, share of voice) with two that describe the market's current
    state regardless of period (formation, funding) — see
    ``market_analysis.run``.
    """
    from app.services import market_analysis as man

    def _work():
        conn = _conn()
        try:
            _load_market(conn, market_id)
            return {
                "networks": man.network_leaderboard(conn, market_id, days=days)["networks"],
                "career_moves": man.career_moves(conn, market_id, days=days),
            }
        finally:
            conn.close()

    return await asyncio.to_thread(_work)


@router.get("/markets/{market_id}/analysis/{name}")
async def market_analysis(market_id: int, name: str,
                          days: Optional[int] = Query(None, ge=1, le=365),
                          session=Depends(verify_session_api)):
    """One cross-sectional analysis of the market.

    ``formation`` — founding years against announcement volume.
    ``signal_noise`` — which vendors announce things and which just post.
    ``funding`` — stage mix, momentum, investors backing more than one vendor.
    ``hiring`` — what the market is recruiting for.

    Every one returns its own ``coverage``, because most of them rest on a
    subset of the registry and a figure without its denominator invites the
    wrong conclusion. ``days`` only affects the analyses where a period has a
    real meaning — see ``market_analysis.run`` — same as the bulk endpoint.
    """
    from app.services import market_analysis as man

    def _work():
        conn = _conn()
        try:
            _load_market(conn, market_id)
            try:
                return man.run(conn, market_id, name, days=days)
            except ValueError as exc:
                raise HTTPException(status_code=404, detail=str(exc))
        finally:
            conn.close()

    return await asyncio.to_thread(_work)


@router.get("/markets/{market_id}/analysis")
async def market_analysis_all(market_id: int,
                              days: Optional[int] = Query(None, ge=1, le=365),
                              session=Depends(verify_session_api)):
    """All four analyses in one call — what the Analysis view loads.

    ``days`` only affects the analyses where a period has a real meaning
    (signal/noise, hiring, share of voice) — see ``market_analysis.run``.
    """
    from app.services import market_analysis as man

    def _work():
        conn = _conn()
        try:
            _load_market(conn, market_id)
            out = {}
            for name in man.ANALYSES:
                try:
                    out[name] = man.run(conn, market_id, name, days=days)
                except Exception as exc:  # noqa: BLE001
                    # One failing analysis should not blank the whole view.
                    logger.warning("analysis %s failed: %s", name, exc)
                    out[name] = {"error": str(exc)[:300]}
            return out
        finally:
            conn.close()

    return await asyncio.to_thread(_work)


@router.get("/markets/{market_id}/data")
async def market_data_inventory(market_id: int,
                                session=Depends(verify_session_api)):
    """Everything this market has stored, with row counts and download links.

    The monitor writes to eight tables and the UI showed two of them, so the
    honest answer to "where can I see all of the data" was "you cannot". This
    is the index.
    """
    def _work():
        conn = _conn()
        try:
            _load_market(conn, market_id)
            return {"datasets": mp.data_inventory(conn, market_id)}
        finally:
            conn.close()

    return await asyncio.to_thread(_work)


@router.get("/markets/{market_id}/data/{dataset}")
async def market_dataset(
    market_id: int,
    dataset: str,
    fmt: str = Query("json", pattern="^(json|csv)$"),
    limit: int = Query(500, ge=1, le=5000),
    session=Depends(verify_session),
):
    """One dataset, as JSON for the table view or CSV for a spreadsheet."""
    from fastapi.responses import Response

    def _work():
        conn = _conn()
        try:
            market = _load_market(conn, market_id)
            try:
                rows = mp.build_table(conn, market_id, dataset)
            except ValueError as exc:
                raise HTTPException(status_code=404, detail=str(exc))
            return market, rows
        finally:
            conn.close()

    market, rows = await asyncio.to_thread(_work)

    if fmt == "csv":
        stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        name = f"{market['slug']}-{dataset}-{stamp}.csv"
        return Response(
            content=mp.table_csv(rows), media_type="text/csv",
            headers={"Content-Disposition": f'attachment; filename="{name}"'})

    # The JSON form is for the on-screen table, so it is capped. The CSV is
    # not — a download that silently stopped at 500 rows would be worse than
    # no download.
    return {"dataset": dataset, "total": len(rows), "limit": limit,
            "rows": rows[:limit]}


class PostReviewRequest(BaseModel):
    limit: int = Field(200, ge=1, le=2000)
    batch: int = Field(20, ge=1, le=50)
    days: Optional[int] = Field(None, ge=1, le=3650)
    redo: bool = False
    # With redo: only posts already given one of these kinds.
    kinds: Optional[List[str]] = None
    dry_run: bool = False
    # With redo: also re-read posts whose reading Jev has checked.
    force: bool = False


@router.post("/markets/{market_id}/posts/review")
async def market_post_review(market_id: int, body: PostReviewRequest,
                             session=Depends(verify_session_api)):
    """Read unreviewed vendor posts and record what each one is.

    Vendor LinkedIn posts cannot be used wholesale — 562 against 122 news
    articles buries everything — and cannot be discarded either, because
    launches, raises and customer wins appear there first. No keyword rule
    separates the two, so each post is read once and judged, and only the ones
    judged to state a fact reach the feed, the timeline or an observer.

    Reviewed once, not per query: the judgement does not change, and asking
    again is paying twice for the same answer.
    """
    from app.services import market_post_review as mpr

    conn = _conn()
    try:
        market = await asyncio.to_thread(_load_market, conn, market_id)
        return await mpr.review(
            conn, market_id, market["name"],
            limit=body.limit, batch=body.batch, days=body.days,
            redo=body.redo, kinds=body.kinds, dry_run=body.dry_run,
            force=body.force)
    finally:
        conn.close()


@router.get("/markets/{market_id}/overview")
async def market_overview(
    market_id: int,
    days: int = Query(30, ge=1, le=365),
    session=Depends(verify_session_api),
):
    """The market's standing picture: coverage, money, activity, corpus.

    Separate from the brief, which is a change log for one week. A reader
    should not have to reconstruct the state of a market from a list of the
    week's events.
    """
    def _work():
        conn = _conn()
        try:
            market = _load_market(conn, market_id)
            return mp.build_overview(conn, market, days=days)
        finally:
            conn.close()

    return await asyncio.to_thread(_work)


# ---------------------------------------------------------------------------
# Corpus — the market's own language matched against articles we already have
# ---------------------------------------------------------------------------

class CorpusScanRequest(BaseModel):
    days: Optional[int] = Field(None, ge=1, le=3650)
    limit: int = Field(5000, ge=1, le=100000)
    min_score: float = Field(12.0, ge=0, le=100)
    require_analyzed: bool = False
    dry_run: bool = False
    terms: Optional[List[str]] = None


@router.post("/markets/{market_id}/corpus/scan")
async def market_corpus_scan(market_id: int, body: CorpusScanRequest,
                             session=Depends(verify_session_api)):
    """Match the existing article corpus against the market's phrases.

    Brand Watcher's classifier answers "which articles named this vendor". This
    answers "which articles are about this category", which is a different
    question and the one a market brief is written from. It reads articles that
    were already collected and analysed, so it calls no provider and costs
    nothing beyond the query.

    ``dry_run`` writes nothing, so a proposed term list can be measured before
    it is adopted.
    """
    from app.services import market_corpus as mcorp

    def _work():
        conn = _conn()
        try:
            market = _load_market(conn, market_id)
            result = mcorp.scan(
                conn, market_id,
                terms=body.terms,
                topic_name=mcorp.market_topic_name(market),
                days=body.days, limit=body.limit,
                min_score=body.min_score,
                require_analyzed=body.require_analyzed,
                dry_run=body.dry_run,
            )
            if not body.dry_run:
                conn.commit()
            return result
        finally:
            conn.close()

    return await asyncio.to_thread(_work)


@router.get("/markets/{market_id}/corpus")
async def market_corpus_articles(
    market_id: int,
    limit: int = Query(50, ge=1, le=500),
    offset: int = Query(0, ge=0),
    days: Optional[int] = Query(None, ge=1, le=3650),
    origin: Optional[str] = Query(None),
    classes: Optional[str] = Query(
        None, description="Comma-separated: news, vendor, social, research."),
    min_score: float = Query(0.0, ge=0, le=100),
    vendor_id: Optional[int] = Query(
        None, description="Only coverage attributed to this vendor."),
    group: bool = Query(True, description="Group coverage of the same story. "
                                          "Off shows every post separately."),
    all_posts: bool = Query(
        False, description="Include vendor posts the review judged noise. Off "
                           "by default — a post is shown once it is known to "
                           "say something."),
    session=Depends(verify_session_api),
):
    """The matched corpus, newest first."""
    from app.services import market_corpus as mcorp

    def _work():
        conn = _conn()
        try:
            _load_market(conn, market_id)
            # Over-fetch when grouping: a page of 25 cards may consume more
            # than 25 rows, and paginating before grouping gives pages of
            # inconsistent size with duplicates split across the boundary.
            fetch = min(limit * 4, 500) if group else limit
            rows = mcorp.articles(
                conn, market_id, limit=fetch, offset=offset, days=days,
                origin=origin, min_score=min_score,
                classes=[c.strip() for c in (classes or "").split(",")
                         if c.strip()] or None,
                require_signal_for_social=not all_posts,
                vendor_id=vendor_id)
            if group:
                names = [r[0] for r in conn.execute(text("""
                    SELECT b.display_name FROM bw_brands b
                    JOIN bw_market_brands mb ON mb.brand_id = b.id
                                             AND mb.market_id = :m
                """), {"m": market_id}).fetchall()]
                rows = mcorp.cluster(rows, names)
            return {
                "articles": rows[:limit],
                "limit": limit, "offset": offset,
                "grouped": group,
                "has_more": len(rows) > limit,
            }
        finally:
            conn.close()

    return await asyncio.to_thread(_work)


@router.get("/markets/{market_id}/corpus/summary")
async def market_corpus_summary(
    market_id: int,
    days: int = Query(30, ge=1, le=365),
    session=Depends(verify_session_api),
):
    """Counts, top phrases and top sources for the matched corpus."""
    from app.services import market_corpus as mcorp

    def _work():
        conn = _conn()
        try:
            _load_market(conn, market_id)
            out = mcorp.summary(conn, market_id, days=days)
            out["collection_terms"] = mc.market_terms(conn, market_id)
            out["context_terms"] = mcorp.context_terms(conn, market_id)
            return out
        finally:
            conn.close()

    return await asyncio.to_thread(_work)


@router.get("/markets/{market_id}/themes")
async def market_themes(
    market_id: int,
    scope: str = Query("all", pattern="^(all|vendor)$"),
    days: int = Query(30, ge=1, le=365),
    narrate: bool = Query(
        False, description="Also ask a model to name and describe each "
                           "cluster. Off by default — clustering alone is "
                           "free; this is a model call."),
    model: Optional[str] = Query(None),
    session=Depends(verify_session_api),
):
    """Embedding clusters over the matched corpus — what it is actually about,
    not just what matched a phrase. ``scope=vendor`` narrows to vendor-
    originated posts: what competitors are saying about themselves."""
    from app.services import market_themes as mthemes

    def _work():
        conn = _conn()
        try:
            market = _load_market(conn, market_id)
            return market["name"], mthemes.cluster(
                conn, market_id, scope=scope, days=days)
        finally:
            conn.close()

    market_name, result = await asyncio.to_thread(_work)
    if narrate:
        result["narrative"] = await mthemes.narrate(
            result, market_name, scope, model=model)
    return result


@router.get("/markets/{market_id}/brief")
async def market_brief(
    market_id: int,
    days: int = Query(7, ge=1, le=90),
    session=Depends(verify_session_api),
):
    """What changed, who moved, and what is still unknown.

    Assembled from stored rows. The timeline already did the extraction; asking
    a model to re-summarise its own summary costs money for a different answer
    to the same question.
    """
    def _work():
        conn = _conn()
        try:
            market = _load_market(conn, market_id)
            return mp.build_brief(conn, market, days=days)
        finally:
            conn.close()

    return await asyncio.to_thread(_work)


@router.get("/markets/{market_id}/headcount-trend")
async def market_headcount_trend(
    market_id: int,
    weeks: int = Query(26, ge=4, le=104),
    session=Depends(verify_session_api),
):
    """Market-wide headcount trend, as-of each week against each vendor's baseline.

    Fetched lazily by the Pulse view's chart rather than folded into
    /overview — the as-of join is O(vendors x weeks) and shouldn't run on
    every overview load.
    """
    def _work():
        conn = _conn()
        try:
            market = _load_market(conn, market_id)
            return mp.headcount_trend(conn, market, weeks=weeks)
        finally:
            conn.close()

    return await asyncio.to_thread(_work)


@router.get("/markets/{market_id}/headcount/movers")
async def market_headcount_movers(
    market_id: int,
    session=Depends(verify_session_api),
):
    """Observed market headcount, the vendors that moved, and who we cannot say.

    Separate from /headcount-trend, which is a normalized weekly index. This is
    the absolute figure and the mover list, and it holds itself to the rule that
    movement needs two readings of the same measurement. Vendors with one
    reading come back under ``insufficient_history`` rather than as unchanged.
    """
    def _work():
        conn = _conn()
        try:
            market = _load_market(conn, market_id)
            return mp.headcount_market(conn, market)
        finally:
            conn.close()

    return await asyncio.to_thread(_work)


@router.get("/markets/{market_id}/collection-state")
async def market_collection_state(
    market_id: int,
    session=Depends(verify_session_api),
):
    """Per source: what state it is in, how much of the market it reached.

    The panel that tells a reader whether a zero on this page is a measurement.
    ``source-health`` answers "is the collector working"; this answers "may I
    believe this number", which is a different question with a different
    denominator — that source's own eligible vendors, not the whole registry.
    """
    from app.services import market_metrics as mmet

    def _work():
        conn = _conn()
        try:
            _load_market(conn, market_id)
            states = [mmet.collection_state(conn, market_id, src)
                      for src in mmet.tracked_sources()]
            return {
                "market_id": market_id,
                "sources": states,
                "legend": mmet.SOURCE_LEGEND,
                "state_labels": mmet.STATE_LABELS,
                "unmeasured_states": sorted(mmet.UNMEASURED),
            }
        finally:
            conn.close()

    return await asyncio.to_thread(_work)


@router.get("/markets/{market_id}/findings")
async def market_findings(
    market_id: int,
    days: Optional[int] = Query(30, ge=1, le=3650),
    theme: Optional[str] = Query(None, description="One of the six themes."),
    vendor_id: Optional[int] = Query(None),
    status: Optional[str] = Query(
        None, description="confirmed, corroborated, watch or dismissed."),
    materiality: Optional[str] = Query(None, description="high, medium or low."),
    sort: str = Query("recommended"),
    include_dismissed: bool = Query(False),
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=500),
    fmt: str = Query("json", pattern="^(json|csv)$"),
    session=Depends(verify_session_api),
):
    """What changed in this market, as findings rather than a feed.

    A finding is a deduplicated change with its evidence attached, so several
    reports of one event are one finding. The default order is the
    specification's deterministic tiers, not a relevance score.
    """
    from app.services import market_findings as mf

    def _work():
        conn = _conn()
        try:
            market = _load_market(conn, market_id)
            return market, mf.findings(
                conn, market_id, days=days, theme=theme, vendor_id=vendor_id,
                status=status, materiality=materiality, sort=sort,
                include_dismissed=include_dismissed, page=page,
                page_size=(500 if fmt == "csv" else page_size))
        finally:
            conn.close()

    market, out = await asyncio.to_thread(_work)
    return _list_csv(market, "findings", out) if fmt == "csv" else out


@router.get("/markets/{market_id}/findings/{finding_id}/evidence")
async def market_finding_evidence(
    market_id: int, finding_id: int,
    fmt: str = Query("json", pattern="^(json|csv)$"),
    session=Depends(verify_session_api),
):
    """Every record behind one finding, with whose voice each one is."""
    from app.services import market_findings as mf

    def _work():
        conn = _conn()
        try:
            market = _load_market(conn, market_id)
            try:
                return market, mf.evidence(conn, market_id, finding_id)
            except ValueError as exc:
                raise HTTPException(status_code=404, detail=str(exc))
        finally:
            conn.close()

    market, out = await asyncio.to_thread(_work)
    return _list_csv(market, "evidence", out) if fmt == "csv" else out


# ---------------------------------------------------------------------------
# Discovery — vendors the registry does not have yet
# ---------------------------------------------------------------------------


@router.post("/markets/{market_id}/discover")
async def discover_candidates(
    market_id: int,
    days: int = Query(14, ge=1, le=180),
    min_alignment: float = Query(0.4, ge=0.0, le=1.0),
    dry_run: bool = Query(False),
    session=Depends(verify_session_api),
):
    """Read the market's recent funding coverage and propose new vendors.

    A registry goes stale the moment it is imported, and in this category new
    entrants announce themselves by raising money. Each unknown company becomes
    a review task with the article behind it — never a vendor added on a
    headline's say-so.
    """
    from app.services import market_discovery as md

    def _work():
        conn = _conn()
        try:
            _load_market(conn, market_id)
            result = md.discover_funding_candidates(
                conn, market_id, days=days, min_alignment=min_alignment,
                dry_run=dry_run)
            if not dry_run:
                conn.commit()
            return result
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    return await asyncio.to_thread(_work)


# ---------------------------------------------------------------------------
# Collection health and manual runs
# ---------------------------------------------------------------------------

@router.get("/markets/{market_id}/source-health")
async def source_health(market_id: int, session=Depends(verify_session_api)):
    """Per-source freshness and outcome.

    "Failed" and "ran but found nothing" are reported as different things.
    Collapsing them is how a broken source hides for a month behind a quiet
    dashboard.

    Spend is deliberately absent. ``bw_collection_runs.cost_amount`` exists and
    is always NULL — the provider does not return a price with a job and no
    caller computes one — so reporting it as a number implied we track spend
    when we do not. The column stays for the day there is a price list.
    """
    from app.services import entity_scheduler as sch
    from app.services.brightdata_linkedin import linkedin_enabled, webhook_secret

    def _work():
        conn = _conn()
        try:
            _load_market(conn, market_id)
            # Health is the state of the most recent run, not a tally over 30
            # days. A source that failed once and has succeeded twice since is
            # working; reporting the old error as current sends someone to
            # debug a bug that was fixed.
            rows = conn.execute(text("""
                SELECT source, provider,
                       COUNT(*) AS runs,
                       COUNT(*) FILTER (WHERE status = 'failed') AS failed,
                       COUNT(*) FILTER (WHERE status = 'succeeded') AS succeeded,
                       COUNT(*) FILTER (WHERE status IN ('queued','running'))
                           AS in_flight,
                       MAX(started_at) FILTER (WHERE status = 'succeeded')
                           AS last_success,
                       MAX(started_at) AS last_attempt,
                       SUM(records_new) AS records_new,
                       SUM(records_received) AS records_received,
                       (ARRAY_AGG(status ORDER BY started_at DESC))[1]
                           AS latest_status,
                       (ARRAY_AGG(error ORDER BY started_at DESC))[1]
                           AS latest_error
                FROM bw_collection_runs
                WHERE market_id = :m AND started_at >= NOW() - INTERVAL '30 days'
                GROUP BY source, provider ORDER BY source
            """), {"m": market_id}).mappings().all()
            sources = []
            for r in rows:
                row = dict(r)
                last = row.get("last_success")
                row["stale_hours"] = (
                    round((datetime.now(timezone.utc) - last).total_seconds() / 3600, 1)
                    if last else None
                )
                latest = row.pop("latest_status", None)
                latest_error = row.pop("latest_error", None)
                # Whether this source is dispatched on a cadence at all, and
                # why not. Without it, a source that is correctly never
                # dispatched reports the last run before that policy took
                # effect — so PitchBook, ZoomInfo and Indeed each read
                # "failing" indefinitely on a stranded row from 24 August,
                # which is not their state and is not actionable.
                row["scheduled"] = (
                    row["source"] not in sch.MANUAL_ONLY_SOURCES
                    and row["source"] not in sch.PAUSED_SOURCES)
                row["policy"] = (
                    "manual_only" if row["source"] in sch.MANUAL_ONLY_SOURCES
                    else "paused" if row["source"] in sch.PAUSED_SOURCES
                    else "scheduled")
                row["policy_reason"] = (
                    sch.PAUSED_SOURCES.get(row["source"])
                    or sch.MANUAL_ONLY_REASONS.get(row["source"]))
                # In flight is neither healthy nor failing — it is pending. A
                # source that is not scheduled is neither: nothing is going to
                # replace its last run, so reporting that run as the current
                # state means the panel never stops accusing it.
                row["state"] = (
                    "not_scheduled" if not row["scheduled"]
                    else "in_flight" if latest in ("queued", "running")
                    else "failing" if latest == "failed"
                    else "healthy" if latest == "succeeded"
                    else "unknown"
                )
                # Not healthy and not broken. A caller counting unhealthy
                # sources should not count these, and a caller listing what to
                # fix should not list them either.
                row["healthy"] = row["state"] == "healthy"
                # Only surface the error when the most recent run is the one
                # that failed. Historical errors stay in the run log.
                row["last_error"] = latest_error if latest == "failed" else None
                row["found_nothing"] = bool(last) and (row.get("records_new") or 0) == 0
                sources.append(row)
            coverage = conn.execute(text("""
                SELECT COUNT(*) FILTER (WHERE mb.collection_enabled
                                        AND mb.role <> 'excluded') AS collecting,
                       COUNT(*) FILTER (WHERE NOT EXISTS (
                           SELECT 1 FROM bw_vendor_identifiers i
                           WHERE i.brand_id = mb.brand_id AND i.valid_to IS NULL
                             AND i.kind = 'linkedin_company_url')
                           AND mb.role <> 'excluded') AS without_linkedin
                FROM bw_market_brands mb WHERE mb.market_id = :m
            """), {"m": market_id}).mappings().first()
            return {
                "market_id": market_id,
                "sources": sources,
                "coverage": dict(coverage or {}),
                "providers": {
                    "brightdata_linkedin_enabled": linkedin_enabled(),
                    "webhook_secret_set": bool(webhook_secret()),
                },
            }
        finally:
            conn.close()

    return await asyncio.to_thread(_work)


@router.get("/markets/{market_id}/runs")
async def list_runs(market_id: int, source: Optional[str] = Query(None),
                    limit: int = Query(50, ge=1, le=500),
                    session=Depends(verify_session_api)):
    def _work():
        conn = _conn()
        try:
            _load_market(conn, market_id)
            sql = """SELECT r.id, r.brand_id, r.source, r.provider, r.job_id,
                            r.status, r.records_received, r.records_new,
                            r.records_skipped, r.started_at, r.completed_at,
                            r.latency_ms, r.error,
                            b.display_name AS vendor
                     FROM bw_collection_runs r
                     LEFT JOIN bw_brands b ON b.id = r.brand_id
                     WHERE r.market_id = :m"""
            params: Dict[str, Any] = {"m": market_id, "lim": limit}
            if source:
                sql += " AND r.source = :s"
                params["s"] = source
            sql += " ORDER BY r.started_at DESC LIMIT :lim"
            return [dict(r) for r in conn.execute(text(sql), params).mappings().all()]
        finally:
            conn.close()

    return await asyncio.to_thread(_work)


@router.post("/markets/{market_id}/runs", status_code=202)
async def start_run(market_id: int, payload: ManualRun,
                    session=Depends(verify_session_api)):
    """Queue a manual collection run and return its id immediately.

    202 with a durable row rather than 200 with a background closure: a Bright
    Data batch outlives the request that started it, and a restart mid-flight
    must leave something behind that a callback can still find.
    """
    from app.services.brightdata_linkedin import linkedin_enabled

    if payload.source not in KNOWN_SOURCES:
        raise HTTPException(
            400, f"Unknown source. Expected one of: {', '.join(sorted(KNOWN_SOURCES))}")
    if payload.source in PAID_SOURCES and not linkedin_enabled():
        raise HTTPException(
            409, "Bright Data LinkedIn collection is disabled "
                 "(BRIGHTDATA_LINKEDIN_ENABLED).")
    if payload.source in MANUAL_ONLY_SOURCES and payload.brand_id is None:
        raise HTTPException(
            400, "This source needs a specific vendor. Its attribution field "
                 "is not yet confirmed against a real response, so it does "
                 "not run across the whole registry in one call.")

    provider = "brightdata" if payload.source in PAID_SOURCES else "internal"

    def _work():
        conn = _conn()
        try:
            _load_market(conn, market_id)
            if payload.brand_id is not None:
                in_market = conn.execute(text("""
                    SELECT 1 FROM bw_market_brands
                    WHERE market_id = :m AND brand_id = :b
                """), {"m": market_id, "b": payload.brand_id}).first()
                if not in_market:
                    raise HTTPException(404, "Vendor is not in this market.")
            run_id = conn.execute(text("""
                INSERT INTO bw_collection_runs (market_id, brand_id, source, provider, status)
                VALUES (:m, :b, :s, :p, 'queued') RETURNING id
            """), {"m": market_id, "b": payload.brand_id, "s": payload.source,
                   "p": provider}).scalar()
            conn.commit()
            return {"run_id": run_id, "status": "queued", "source": payload.source}
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    return await asyncio.to_thread(_work)


# ---------------------------------------------------------------------------
# Provider callback — no session, by necessity
# ---------------------------------------------------------------------------

_TERMINAL = {"succeeded", "failed", "cancelled", "partial"}


def callback_url(run_id: int) -> str:
    """Where Bright Data should post this run's results.

    The run id travels in the URL because the payload does not reliably carry
    anything identifying the batch — and a value from a request body is not
    something we would use to choose a market.
    """
    import os

    base = (os.getenv("APP_URL") or os.getenv("PUBLIC_BASE_URL") or "").rstrip("/")
    return f"{base}/api/market-monitor/webhooks/brightdata/linkedin?run_id={run_id}"


def _records_from(body: Any):
    """Bright Data posts either the records themselves or a status envelope."""
    if isinstance(body, list):
        return [r for r in body if isinstance(r, dict)]
    if isinstance(body, dict):
        for key in ("data", "records", "results"):
            value = body.get(key)
            if isinstance(value, list):
                return [r for r in value if isinstance(r, dict)]
    return None


@router.post("/webhooks/brightdata/linkedin", include_in_schema=False)
async def brightdata_linkedin_callback(
    request: Request,
    run_id: int = Query(...),
    authorization: Optional[str] = Header(default=None),
):
    """Accept an async Bright Data delivery.

    Declares no ``verify_session`` on purpose — a provider has no session. It
    authenticates on the shared secret the provider echoes back, which is
    fail-closed on an unset secret, and takes its market from the run row
    rather than from anything in the body.
    """
    from app.services.brightdata_linkedin import verify_webhook_auth

    if not verify_webhook_auth(authorization):
        # Same 401 whether the secret is unset, absent or wrong: a caller
        # probing this endpoint learns nothing about which.
        logger.warning("brightdata webhook: rejected delivery for run %s", run_id)
        raise HTTPException(401, "Unauthorized")

    try:
        body = await request.json()
    except Exception:
        raise HTTPException(400, "Body is not JSON")

    def _work():
        conn = _conn()
        try:
            run = mc.load_run(conn, run_id)
            if run is None:
                raise HTTPException(404, "Unknown run")
            if run["status"] in _TERMINAL:
                # Bright Data retries; a retry must not double-count records.
                return {"status": "already_processed", "run_id": run_id,
                        "run_status": run["status"]}

            records = _records_from(body)
            if records is None:
                state = (body or {}).get("status") if isinstance(body, dict) else None
                if str(state).lower() in ("failed", "error"):
                    mc.close_run(conn, run_id, status="failed",
                                 error=f"provider reported {state}")
                    conn.commit()
                    return {"status": "failed", "run_id": run_id}
                conn.commit()
                return {"status": "acknowledged", "run_id": run_id}

            result = mc.ingest_for_source(conn, run=run, records=records)
            mc.close_run(
                conn, run_id,
                status=mc.outcome_status(len(records), result.get("stored", 0),
                                         result.get("provider_errors", 0)),
                provider_errors=result.get("provider_errors", 0),
                received=len(records),
                new=result.get("stored", 0),
                skipped=(result.get("unchanged", 0) + result.get("unmatched", 0)
                         + result.get("dropped", 0)),
            )
            conn.commit()
            if run["source"] == mc.JOBS_SOURCE:
                try:
                    mc.fill_job_functions(conn, run_id)
                except Exception as e:  # noqa: BLE001 - the jobs are stored either way
                    conn.rollback()
                    logger.warning("brightdata webhook: job function fill failed "
                                   "for run %s: %s", run_id, e)
            return {"status": "ok", "run_id": run_id, **result}
        except HTTPException:
            conn.rollback()
            raise
        except Exception as e:
            conn.rollback()
            logger.exception("brightdata webhook: ingest failed for run %s", run_id)
            # Record the failure, or the run sits in "running" forever with
            # nobody looking for it.
            try:
                mc.close_run(conn, run_id, status="failed", error=str(e))
                conn.commit()
            except Exception:
                conn.rollback()
            raise HTTPException(500, "Ingest failed")
        finally:
            conn.close()

    return await asyncio.to_thread(_work)


# ---------------------------------------------------------------------------
# One vendor, everything we hold
# ---------------------------------------------------------------------------
#
# Declared after /vendors/facets so the static path wins the match. One call
# rather than six: the page needs all of this at once, and six round trips
# would render six times.


@router.get("/markets/{market_id}/vendors/{brand_id}")
async def vendor_detail(market_id: int, brand_id: int,
                        session=Depends(verify_session_api)):
    def _work():
        conn = _conn()
        try:
            _load_market(conn, market_id)
            row = conn.execute(text("""
                SELECT mb.brand_id, mb.role, mb.collection_enabled,
                       mb.brand_monitoring_enabled, mb.is_public,
                       mb.review_status, mb.baseline, mb.sort_order,
                       b.name AS slug, b.display_name, b.enabled, b.brand_keywords,
                       b.color
                FROM bw_market_brands mb
                JOIN bw_brands b ON b.id = mb.brand_id
                WHERE mb.market_id = :m AND mb.brand_id = :b
            """), {"m": market_id, "b": brand_id}).mappings().first()
            if not row:
                raise HTTPException(404, "Vendor not in this market")
            vendor = dict(row)

            # Live and superseded together. A corrected identifier is part of
            # how the registry got here — Crogl's crossed LinkedIn URL is the
            # reason one of its numbers was wrong for a day.
            vendor["identifiers"] = [dict(r) for r in conn.execute(text("""
                SELECT kind, display_value, normalized_value, provenance,
                       verified_at IS NOT NULL AS verified,
                       valid_to IS NULL AS live, valid_to
                FROM bw_vendor_identifiers WHERE brand_id = :b
                ORDER BY valid_to IS NOT NULL, kind
            """), {"b": brand_id}).mappings().all()]

            # Ascending: this is the series the headcount chart plots. The
            # workbook value is a reference line, not its first point.
            vendor["profile_series"] = [dict(r) for r in conn.execute(text("""
                SELECT observed_at,
                       (data->>'employee_count')::numeric AS employee_count,
                       COALESCE((data->>'employee_count_from_band')::boolean, false)
                           AS employee_count_from_band,
                       (data->>'followers')::numeric AS followers
                FROM bw_vendor_snapshots
                WHERE brand_id = :b AND snapshot_type = 'profile'
                ORDER BY observed_at
            """), {"b": brand_id}).mappings().all()]

            vendor["funding"] = conn.execute(text("""
                SELECT data FROM bw_vendor_snapshots
                WHERE brand_id = :b AND snapshot_type = 'funding'
                ORDER BY observed_at DESC LIMIT 1
            """), {"b": brand_id}).scalar()
            # Bright Data's Crunchbase record gives the acquirer as an object
            # ({acquirer, transaction_name, acquirer_permalink}); the vendor
            # page prints it as text, and React refuses an object as a child
            # (the Explore page went blank on 31 August after the first full
            # Crunchbase sweep). Hand the page the name.
            acq = (vendor["funding"] or {}).get("acquired_by") if isinstance(vendor["funding"], dict) else None
            if isinstance(acq, dict):
                vendor["funding"]["acquired_by"] = acq.get("acquirer") or acq.get("transaction_name") or None

            # Latest state per watched page, with whatever changed last time.
            vendor["pages"] = [dict(r) for r in conn.execute(text("""
                SELECT DISTINCT ON (provider_item_id)
                       provider_item_id AS url, observed_at,
                       data->>'kind' AS kind, data->>'title' AS title,
                       data->'diff' AS diff, data->>'http_status' AS http_status
                FROM bw_vendor_snapshots
                WHERE brand_id = :b AND snapshot_type = 'page_state'
                ORDER BY provider_item_id, observed_at DESC
            """), {"b": brand_id}).mappings().all()]

            vendor["jobs"] = [dict(r) for r in conn.execute(text("""
                SELECT DISTINCT ON (provider_item_id)
                       data->>'title' AS title, data->>'location' AS location,
                       data->>'seniority' AS seniority,
                       COALESCE(NULLIF(data->>'function', ''), data->>'function_hint') AS function,
                       data->>'posted_date' AS posted_date, data->>'url' AS url
                FROM bw_vendor_snapshots
                WHERE brand_id = :b AND snapshot_type = 'job_posting'
                ORDER BY provider_item_id, observed_at DESC
            """), {"b": brand_id}).mappings().all()]

            # DISTINCT ON the uri, not just an ORDER BY: bw_article_categories
            # is keyed on (article, brand, category), so a post filed under
            # three categories was taking three of these ten slots.
            vendor["posts"] = [dict(r) for r in conn.execute(text(f"""
                SELECT * FROM (
                    SELECT DISTINCT ON (a.uri)
                           a.uri, a.title, a.summary, a.publication_date,
                           a.url, a.social_meta
                    FROM bw_article_categories bac
                    JOIN articles a ON a.uri = bac.article_uri
                    WHERE bac.brand_id = :b
                      AND a.bias_source = 'vendor:linkedin'
                      AND {_OWN_VOICE}
                    ORDER BY a.uri, a.publication_date DESC NULLS LAST
                ) p
                ORDER BY p.publication_date DESC NULLS LAST LIMIT 10
            """), {"b": brand_id}).mappings().all()]

            # What this vendor actually announced, as opposed to what it
            # posted. Without the split a product launch sits in the same list
            # as a conference booth notice.
            vendor["announcements"] = [dict(r) for r in conn.execute(text("""
                SELECT * FROM (
                    SELECT DISTINCT ON (a.uri)
                           a.uri, a.title, a.publication_date, a.url,
                           ma.review_kind, ma.review_reason
                    FROM bw_article_categories bac
                    JOIN articles a ON a.uri = bac.article_uri
                    JOIN bw_market_articles ma ON ma.article_uri = a.uri
                    WHERE bac.brand_id = :b
                      AND ma.review_verdict = 'signal'
                    ORDER BY a.uri, a.publication_date DESC NULLS LAST
                ) p
                ORDER BY p.publication_date DESC NULLS LAST LIMIT 25
            """), {"b": brand_id}).mappings().all()]

            vendor["post_verdicts"] = dict(conn.execute(text("""
                SELECT ma.review_verdict, COUNT(DISTINCT ma.article_uri)
                FROM bw_market_articles ma
                JOIN bw_article_categories bac
                     ON bac.article_uri = ma.article_uri
                WHERE bac.brand_id = :b AND ma.review_verdict IS NOT NULL
                GROUP BY 1
            """), {"b": brand_id}).fetchall())

            vendor["coverage_by_category"] = [dict(r) for r in conn.execute(text("""
                SELECT category, COUNT(*) AS n FROM bw_article_categories
                WHERE brand_id = :b GROUP BY 1 ORDER BY 2 DESC
            """), {"b": brand_id}).mappings().all()]

            vendor["recent_coverage"] = [dict(r) for r in conn.execute(text("""
                SELECT DISTINCT ON (a.uri) a.uri, a.title, a.news_source,
                       a.publication_date, a.sentiment, a.url
                FROM bw_article_categories bac
                JOIN articles a ON a.uri = bac.article_uri
                WHERE bac.brand_id = :b
                  AND COALESCE(a.bias_source, '') <> 'vendor:linkedin'
                ORDER BY a.uri, a.publication_date DESC NULLS LAST LIMIT 10
            """), {"b": brand_id}).mappings().all()]

            vendor["review_tasks"] = [dict(r) for r in conn.execute(text("""
                SELECT id, kind, severity, status, field, target_field,
                       outcome, message
                FROM bw_review_tasks WHERE brand_id = :b AND status = 'open'
                ORDER BY CASE severity WHEN 'high' THEN 0 WHEN 'medium' THEN 1
                                       ELSE 2 END
            """), {"b": brand_id}).mappings().all()]

            vendor["feeds"] = [dict(r) for r in conn.execute(text("""
                SELECT name, url, is_active, last_checked_at, articles_fetched
                FROM rss_feeds WHERE name LIKE :n
            """), {"n": f"{vendor['display_name']}%"}).mappings().all()]

            return vendor
        finally:
            conn.close()

    return await asyncio.to_thread(_work)


# Kinds an operator can hand-enter here. Not every identifier kind — most are
# either guessed (crunchbase_url) or discovered by the crawler (domain,
# website_url) and correcting those belongs with that machinery, not a bare
# form. These two have no discovery path at all: see
# app/services/brightdata_linkedin.py's trigger_pitchbook/trigger_zoominfo
# docstrings for why their URLs cannot be guessed the way Crunchbase's can.
MANUAL_IDENTIFIER_KINDS = {"pitchbook_url", "zoominfo_url"}


@router.get("/markets/{market_id}/vendors/{brand_id}/benchmarks")
async def vendor_benchmarks(market_id: int, brand_id: int,
                            days: int = 30, metrics: Optional[str] = None,
                            session=Depends(verify_session_api)):
    """One vendor against the measured market and the top of it (spec 4.16).

    ``metrics`` is an optional comma-separated subset of
    ``market_benchmark.METRICS``; without it every supported metric is
    returned, which is what the comparison table needs.

    The route requires a session, so the caller is always entitled to the whole
    market and the Top-N members are named. The restricted path is the shared
    report, which never reaches here.
    """
    from app.services import market_benchmark as mbench

    def _work():
        conn = _conn()
        try:
            market = _load_market(conn, market_id)
            keys = ([k.strip() for k in metrics.split(",") if k.strip()]
                    if metrics else None)
            return mbench.benchmarks(conn, market, brand_id,
                                     days=max(1, min(int(days), 365)),
                                     metric_keys=keys, include_cohort=True)
        except KeyError as exc:
            raise HTTPException(404, str(exc))
        finally:
            conn.close()

    return await asyncio.to_thread(_work)


_VENDOR_EXPORT_FMTS = ("md", "csv", "pdf")


def _fmt_bench(val, unit: str) -> str:
    if val is None:
        return "—"
    if unit == "musd":
        return f"${val:g}M"
    if unit == "percent":
        return f"{val:+.1f}%"
    return f"{val:g}"


def _bench_rows(bench: Optional[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """The benchmark metrics flattened for the exports, suppressed ones out."""
    rows = []
    for m in (bench or {}).get("metrics") or []:
        if m.get("suppressed"):
            continue
        unit = (m.get("metric") or {}).get("unit") or ""
        rows.append({
            "metric": (m.get("metric") or {}).get("label"),
            "unit": unit,
            "vendor_value": m.get("vendor_value"),
            "unmeasured_because": m.get("vendor_unmeasured_because"),
            "market_median": m.get("market_median"),
            "market_average": m.get("market_average"),
            "top10_median": m.get("top_median"),
            "vendor_percentile": m.get("vendor_percentile"),
            "delta_from_market_median": m.get("delta_from_market_median"),
            "measured": f'{m.get("measured_count")} of {m.get("eligible_count")}',
            "as_of": (m.get("metric") or {}).get("as_of_note"),
            "degraded": bool(m.get("degraded")),
        })
    return rows


def _vendor_markdown(market: Dict[str, Any], v: Dict[str, Any],
                     bench: Optional[Dict[str, Any]] = None) -> str:
    """The vendor page as a Markdown dossier, same data as the screen."""
    from app.services import market_horizon as mh
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    lines = [f"# {v['display_name']} — vendor dossier",
             f"_Market: {market['name']} · compiled {stamp} from collected public data_", ""]
    base = (v.get("baseline") or {})
    idents = [i for i in v.get("identifiers") or [] if i.get("live")]
    lines += ["## Registry",
              f"- Role {v.get('role')}; collection {'on' if v.get('collection_enabled') else 'off'}.",
              "- Identifiers: " + ("; ".join(f"{i['kind']} = {i['display_value']}" for i in idents) or "none"), ""]
    fund = base.get("funding_baseline") or {}
    if fund:
        total = fund.get("total_musd")
        lines += ["## Funding (registry baseline)",
                  f"- {fund.get('status')}" + (f", ${total}M total" if isinstance(total, (int, float)) else "")
                  + (f". {fund.get('notes')}" if fund.get("notes") else ""), ""]
    series = v.get("profile_series") or []
    if series:
        last = series[-1]
        lines += ["## LinkedIn profile",
                  f"- Latest: {last.get('employee_count')} employees, {last.get('followers')} followers "
                  f"({str(last.get('observed_at'))[:10]}); {len(series)} reading(s) on file.", ""]
    cb = v.get("funding") or {}
    if cb:
        inv = ", ".join(cb.get("investors") or [])
        lines += ["## Crunchbase",
                  f"- Rounds {cb.get('num_funding_rounds')}, last {cb.get('last_funding_type')}; "
                  f"rank {cb.get('cb_rank')}, growth {cb.get('growth_score')}, heat {cb.get('heat_score')}."
                  + (f" Acquired by {cb.get('acquired_by')}." if cb.get("acquired_by") else "")
                  + (f" Investors: {inv}." if inv else ""), ""]
    jobs = v.get("jobs") or []
    if jobs:
        lines += [f"## Open roles ({len(jobs)})"] + [
            f"- {j.get('title')} — {j.get('location') or ''} {('(' + j['function'] + ')') if j.get('function') else ''}".rstrip()
            for j in jobs[:25]] + [""]
    ann = v.get("announcements") or []
    if ann:
        lines += [f"## Announcements the review pass kept ({len(ann)})"] + [
            f"- {str(a.get('publication_date') or '')[:10]} · {a.get('review_kind') or ''} — {(a.get('title') or '')[:120]}"
            for a in ann] + [""]
    posts = v.get("posts") or []
    if posts:
        lines += ["## Latest own LinkedIn posts"] + [
            f"- {str(p.get('publication_date') or '')[:10]} — {(p.get('title') or '')[:120]}" for p in posts] + [""]
    brows = _bench_rows(bench)
    if brows:
        lines += [f"## Benchmarks (last {bench.get('period_days')} days, against "
                  f"{bench.get('metrics')[0].get('eligible_count')} vendors)"]
        for b in brows:
            if b["vendor_value"] is None:
                lines.append(f"- {b['metric']}: not measured — {b['unmeasured_because']}")
                continue
            u = b["unit"]
            lines.append(
                f"- {b['metric']}: {_fmt_bench(b['vendor_value'], u)}"
                + (f" (p{b['vendor_percentile']:.0f})" if b.get("vendor_percentile") is not None else "")
                + f" — market median {_fmt_bench(b['market_median'], u)}"
                + (f", top-{bench.get('metrics')[0].get('top_peer_count') or 10} median {_fmt_bench(b['top10_median'], u)}"
                   if b.get("top10_median") is not None else "")
                + (f"; measured for {b['measured']}" if b.get("measured") else "")
                + (" (collection degraded)" if b["degraded"] else ""))
        lines.append("")
    cov = v.get("coverage_by_category") or []
    if cov:
        lines += ["## Coverage by category",
                  "; ".join(f"{c['category']} {c['n']}" for c in cov), ""]
    try:
        conn2 = _conn()
        try:
            maps = mh.latest(conn2, market["id"], n=1)
        finally:
            conn2.close()
        if maps:
            m0 = maps[0]
            r = next((x for x in m0.get("rated") or [] if x.get("brand_id") == v["brand_id"]), None)
            if r:
                lines += ["## Market Maturity Map",
                          f"- Stage {mh.TIERS.get(r['tier'], {}).get('label', r['tier'])}, band {r['band']}; "
                          f"scale {r['scale']:.1f}, momentum {r['momentum']:.1f} "
                          f"(map computed {str(m0.get('computed_at'))[:10]}).", ""]
    except Exception:  # noqa: BLE001 — the dossier is still useful without the map
        pass
    return "\n".join(lines)


async def _vendor_html(market_id: int, brand_id: int, market: Dict[str, Any],
                       vendor: Dict[str, Any]) -> str:
    """The vendor page as the screen draws it, for the HTML download.

    The benchmark uses the screen's 30 days, not the 90 the other exports
    use, so the file matches what the reader was looking at. The Current
    profile, Events and Coverage panels come from the entity layer, and are
    left out when that layer is switched off, as they are on screen.
    """
    from app.services import entity_flags
    from app.services import market_benchmark as mbench
    from app.services import market_vendor_html as mvh

    def _bench():
        conn = _conn()
        try:
            return mbench.benchmarks(conn, market, brand_id, days=30,
                                     metric_keys=None, include_cohort=True)
        except Exception:  # noqa: BLE001 — the page is useful without it
            logger.warning("vendor html: benchmark failed", exc_info=True)
            return None
        finally:
            conn.close()
    bench = await asyncio.to_thread(_bench)
    profile = events = summary = None
    if entity_flags.enabled():
        from app.routes import market_entity_routes as ment
        try:
            profile = await ment.canonical_profile(market_id, brand_id, session=None)
            events = (await ment.vendor_events(market_id, brand_id, limit=25,
                                               session=None))["events"]
            summary = (await ment.vendor_mentions(
                market_id, brand_id, channel=None, platform=None, sentiment=None,
                limit=1, cursor=None, session=None))["summary"]
        except Exception:  # noqa: BLE001 — drop the three panels, keep the page
            logger.warning("vendor html: entity reads failed", exc_info=True)
            profile = events = summary = None
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    return mvh.render(market, vendor, bench=bench, profile=profile, events=events,
                      mention_summary=summary, stamp=stamp)


@router.get("/markets/{market_id}/vendors/{brand_id}/export")
async def vendor_export(market_id: int, brand_id: int,
                        fmt: str = Query("md", pattern="^(md|csv|pdf|html)$"),
                        session=Depends(verify_session_api)):
    """The vendor page as a file: Markdown, CSV, PDF or HTML, from the same
    payload the screen renders, so an export cannot disagree with it."""
    from fastapi.responses import Response
    from app.services import market_lists as ml
    vendor = await vendor_detail(market_id, brand_id, session)
    from app.services import market_benchmark as mbench

    def _market_and_bench():
        conn = _conn()
        try:
            market = _load_market(conn, market_id)
            try:
                bench = mbench.benchmarks(conn, market, brand_id, days=90,
                                          metric_keys=None, include_cohort=True)
            except Exception:  # noqa: BLE001 — the dossier is useful without it
                bench = None
            return market, bench
        finally:
            conn.close()
    market, bench = await asyncio.to_thread(_market_and_bench)
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    slug = vendor.get("slug") or str(brand_id)
    if fmt == "csv":
        sections = []
        for name, rows in (("benchmarks", _bench_rows(bench)),
                           ("announcements", vendor.get("announcements")),
                           ("posts", vendor.get("posts")),
                           ("jobs", vendor.get("jobs")),
                           ("profile_series", vendor.get("profile_series")),
                           ("identifiers", [i for i in vendor.get("identifiers") or [] if i.get("live")])):
            if rows:
                sections.append(f"# {name}\r\n" + ml.csv_of([dict(r) for r in rows]))
        body = "\r\n".join(sections) or "# empty\r\n"
        return Response(content=body, media_type="text/csv",
                        headers={"Content-Disposition": f'attachment; filename="{slug}-{stamp}.csv"'})
    md = await asyncio.to_thread(_vendor_markdown, market, vendor, bench)
    if fmt == "html":
        page = await _vendor_html(market_id, brand_id, market, vendor)
        return Response(content=page, media_type="text/html; charset=utf-8",
                        headers={"Content-Disposition": f'attachment; filename="{slug}-{stamp}.html"'})
    if fmt == "pdf":
        from app.services.report_pdf import markdown_report_to_pdf
        pdf = await asyncio.to_thread(markdown_report_to_pdf,
                                      f"{vendor['display_name']} — vendor dossier", md)
        return Response(content=pdf, media_type="application/pdf",
                        headers={"Content-Disposition": f'attachment; filename="{slug}-{stamp}.pdf"'})
    return Response(content=md, media_type="text/markdown; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{slug}-{stamp}.md"'})


class SetIdentifier(BaseModel):
    kind: str
    value: str = Field(..., min_length=1, max_length=500)


@router.put("/markets/{market_id}/vendors/{brand_id}/identifier")
async def set_vendor_identifier(market_id: int, brand_id: int,
                                body: SetIdentifier,
                                session=Depends(verify_session_api)):
    """Record a hand-entered identifier for one vendor.

    Supersedes rather than overwrites: the old row's ``valid_to`` is stamped
    rather than deleted, so a wrong entry is still visible in the vendor's
    "corrected" history instead of vanishing.
    """
    if body.kind not in MANUAL_IDENTIFIER_KINDS:
        raise HTTPException(
            400, f"Unknown identifier kind. Expected one of: "
                 f"{', '.join(sorted(MANUAL_IDENTIFIER_KINDS))}")
    value = body.value.strip()
    if not value:
        raise HTTPException(400, "Value cannot be empty")

    def _work():
        conn = _conn()
        try:
            _load_market(conn, market_id)
            in_market = conn.execute(text("""
                SELECT 1 FROM bw_market_brands
                WHERE market_id = :m AND brand_id = :b
            """), {"m": market_id, "b": brand_id}).first()
            if not in_market:
                raise HTTPException(404, "Vendor is not in this market.")

            conn.execute(text("""
                UPDATE bw_vendor_identifiers SET valid_to = NOW()
                WHERE brand_id = :b AND kind = :k AND valid_to IS NULL
            """), {"b": brand_id, "k": body.kind})
            conn.execute(text("""
                INSERT INTO bw_vendor_identifiers
                    (brand_id, kind, normalized_value, display_value, provenance)
                VALUES (:b, :k, :v, :v, CAST(:p AS JSONB))
            """), {"b": brand_id, "k": body.kind, "v": value,
                   "p": json.dumps({"source": "manual", "verified": False})})
            conn.commit()
            return {"ok": True, "kind": body.kind, "value": value}
        except HTTPException:
            conn.rollback()
            raise
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    return await asyncio.to_thread(_work)


# Entity reads, corrections, events and narratives. Included here rather than
# registered on its own so the Market Monitor module gate still governs them —
# a separately mounted router would stay reachable with the module switched
# off.
from app.routes.market_entity_routes import router as _entity_router  # noqa: E402

router.include_router(_entity_router, prefix="")
from app.routes.market_inquiry_routes import router as _inquiry_router  # noqa: E402

router.include_router(_inquiry_router, prefix="")
from app.routes.market_subscription_routes import router as _subscription_router  # noqa: E402

router.include_router(_subscription_router, prefix="")
from app.routes.market_feed_provision_routes import router as _feed_provision_router  # noqa: E402

router.include_router(_feed_provision_router, prefix="")
from app.routes.market_audience_routes import router as _audience_router  # noqa: E402

router.include_router(_audience_router, prefix="")
