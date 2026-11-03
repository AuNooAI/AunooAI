"""Cyberfuturists registry: public JSON, the listing form, and review actions.

Spec: docs/CYBERFUTURISTS_REGISTRY_SPEC.md, sections 7-9.

The landing page draws every page from these JSON endpoints. They answer only
for a market with ``config.kind = 'registry'`` that is public, and they carry
``Access-Control-Allow-Origin: *`` because the landing page is on another host.
Like market_inquiry_routes, nothing here imports market_monitor_routes.
"""
import asyncio
import html as _html
import json
import logging
import os
import re
from datetime import date, datetime, timezone
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field
from sqlalchemy import text

from app.security.session import require_admin
from app.services import market_inquiry as inq
from app.services import registry as reg

logger = logging.getLogger(__name__)
router = APIRouter(tags=["Market registry"])

_PUBLIC = {"Cache-Control": "public, max-age=300", "Access-Control-Allow-Origin": "*"}
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]{2,}$")
REQUESTS_PER_IP_PER_DAY = 20


def _registry_or_404(c, market_id: int, *, public_only: bool = True) -> Dict[str, Any]:
    market = reg.load_registry(c, market_id, public_only=public_only)
    if market is None:
        raise HTTPException(status_code=404, detail="Market not found")
    return market


def _json(body: Any, status: int = 200) -> JSONResponse:
    return JSONResponse(json.loads(json.dumps(body, default=str)), status_code=status, headers=_PUBLIC)


# ---------------------------------------------------------------- public JSON

@router.get("/markets/{market_id}/registry/directory.json")
async def registry_directory(market_id: int, request: Request,
                             tag: List[str] = Query(default=[]),
                             region: Optional[str] = Query(None, max_length=40),
                             country: Optional[str] = Query(None, max_length=60),
                             q: Optional[str] = Query(None, max_length=100)):
    # Absolute, because the landing page that reads this is on another host.
    logo_base = f"{inq.base_url(request)}/api/market-monitor/markets/{market_id}/registry/logos"

    def _work():
        c = inq.conn()
        try:
            _registry_or_404(c, market_id)
            return reg.directory(c, market_id, tags=tag[:10], region=region, country=country,
                                 q=q, logo_base=logo_base)
        finally:
            c.close()

    return _json(await asyncio.to_thread(_work))


@router.get("/markets/{market_id}/registry/tags.json")
async def registry_tags(market_id: int):
    def _work():
        c = inq.conn()
        try:
            _registry_or_404(c, market_id)
            out = reg.tags_summary(c, market_id)
            out["meta"]["countries"] = sorted(n for n in reg.COUNTRIES if n not in reg.EXCLUDED_COUNTRIES)
            out["meta"]["regions"] = ["Europe", "North America", "Israel", "Asia-Pacific", "Other"]
            return out
        finally:
            c.close()

    return _json(await asyncio.to_thread(_work))


@router.get("/markets/{market_id}/registry/investors.json")
async def registry_investors(market_id: int):
    def _work():
        c = inq.conn()
        try:
            _registry_or_404(c, market_id)
            return reg.investors_public(c, market_id)
        finally:
            c.close()

    return _json(await asyncio.to_thread(_work))


@router.get("/markets/{market_id}/registry/logos/{slug}.png")
async def registry_logo(market_id: int, slug: str):
    if not re.fullmatch(r"[a-z0-9-]{1,120}", slug):
        raise HTTPException(status_code=404, detail="Not found")

    def _work():
        c = inq.conn()
        try:
            _registry_or_404(c, market_id)
            return reg.logo_png(c, market_id, slug)
        finally:
            c.close()

    png = await asyncio.to_thread(_work)
    if not png:
        raise HTTPException(status_code=404, detail="Not found")
    return Response(png, media_type="image/png",
                    headers={"Cache-Control": "public, max-age=86400", "Access-Control-Allow-Origin": "*"})


# ---------------------------------------------------------------- submission form

def _validate_submission(data: Dict[str, Any], tags: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    """Spec section 8. A correction (with a note) needs only company, website,
    email and consent; a new listing needs the rest too."""
    def s(k, n=300):
        v = data.get(k)
        return (str(v).strip()[:n] if v is not None else "") or None

    company, website, email, note = s("company", 200), s("website"), (s("email", 254) or "").lower(), s("note", 2000)
    errors = []
    if not company:
        errors.append("company is required")
    if not website or not reg.domain_of(website):
        errors.append("website is required")
    if not _EMAIL_RE.match(email or ""):
        errors.append("a valid email address is required")
    consent = str(data.get("consent") or "").lower() in ("1", "true", "on", "yes")
    if not consent:
        errors.append("consent to be listed is required")
    correction = bool(note)

    linkedin = s("linkedin_url")
    country = reg.normalize_country(s("hq_country", 60))
    if s("hq_country", 60) and not country:
        errors.append("hq_country is not on the country list")
    if country in reg.EXCLUDED_COUNTRIES:
        errors.append("companies headquartered there are not listed")

    raw_caps = data.get("capability_tags") or []
    if isinstance(raw_caps, str):
        raw_caps = [x for x in re.split(r"[,\s]+", raw_caps) if x]
    caps = [c for c in raw_caps[:5]]
    bad = [c for c in caps if c not in tags or tags[c]["facet"] != "capability"]
    if bad:
        errors.append(f"unknown capability tags: {', '.join(bad[:5])}")
    primary = s("primary_tag", 80) or (caps[0] if caps else None)
    if caps and primary not in caps:
        errors.append("primary_tag must be one of capability_tags")
    raw_off = data.get("offering_tags") or []
    if isinstance(raw_off, str):
        raw_off = [x for x in re.split(r"[,\s]+", raw_off) if x]
    offs = [o for o in raw_off[:5] if o in tags and tags[o]["facet"] == "offering"]
    description = s("description", 2000)
    if description and len(description) > reg.DESCRIPTION_MAX:
        errors.append(f"description must be at most {reg.DESCRIPTION_MAX} characters")

    if not correction:
        if not reg.linkedin_key(linkedin):
            errors.append("a LinkedIn company page is required")
        if not country:
            errors.append("hq_country is required")
        if not caps:
            errors.append("at least one capability tag is required")
        if not description:
            errors.append("a description is required")
    founded = s("founded_year", 4)
    founded_year = int(founded) if founded and founded.isdigit() and 1900 <= int(founded) <= 2100 else None
    investors = [x.strip()[:120] for x in re.split(r"[,;\n]", s("investors", 1000) or "") if x.strip()][:20]
    if errors:
        raise HTTPException(status_code=422, detail="; ".join(errors))
    return {
        "company": company, "website": website, "email": email, "note": note,
        "payload": {
            "kind": "correction" if correction else "new",
            "linkedin_url": linkedin, "hq_country": country, "capability_tags": caps,
            "primary_tag": primary if caps else None, "offering_tags": offs,
            "description": description, "contact_name": s("contact_name", 200),
            "founded_year": founded_year, "crunchbase_url": reg.crunchbase_url(s("crunchbase_url")),
            "investors": investors,
        },
    }


def _notify(market: Dict[str, Any], row_id: int, sub: Dict[str, Any]) -> bool:
    to = [a.strip() for a in (os.getenv("MARKET_TRIAL_NOTIFY_EMAIL") or "").split(",") if a.strip()]
    if not to:
        return False
    try:
        from app.services.email_service import EmailService
        svc = EmailService()
        if not svc.is_available():
            return False
        p = sub["payload"]
        lines = [f"{'Correction' if p['kind'] == 'correction' else 'New listing'}: {sub['company']}",
                 f"Website: {sub['website']}", f"Contact: {sub['email']}",
                 f"Country: {p.get('hq_country') or '-'}",
                 f"Tags: {', '.join(p.get('capability_tags') or []) or '-'}",
                 f"Note: {sub.get('note') or '-'}",
                 f"Registry: {market['name']} (id {market['id']}), request {row_id}",
                 "Review it under Market Monitor > Vendors > Needs review."]
        body = "<p>" + "<br>".join(_html.escape(l) for l in lines) + "</p>"
        return bool(svc.send_email(to, f"Registry request: {sub['company']}", body, "\n".join(lines)))
    except Exception as exc:  # noqa: BLE001 - never fail the request over mail
        logger.warning("registry request %s stored; notification failed: %s", row_id, exc)
        return False


@router.post("/markets/{market_id}/registry/submit", status_code=201)
async def registry_submit(market_id: int, request: Request):
    """Login-free listing or correction request. Accepts JSON or a plain form
    post (a form post needs no CORS preflight from the landing page)."""
    ctype = (request.headers.get("content-type") or "").lower()
    try:
        if "application/json" in ctype:
            data = await request.json()
        else:
            form = await request.form()
            data = {k: (form.getlist(k) if k in ("capability_tags", "offering_tags") else form.get(k))
                    for k in form.keys()}
    except Exception:  # noqa: BLE001
        raise HTTPException(status_code=400, detail="Could not read the request")
    if not isinstance(data, dict):
        raise HTTPException(status_code=400, detail="Could not read the request")
    if str(data.get("website_confirm") or "").strip():
        # Honeypot field hidden from people; a bot filled it.
        return _json({"ok": True}, 201)
    ip, agent = inq.client_ip(request), inq.user_agent(request)

    def _work():
        c = inq.conn()
        try:
            market = _registry_or_404(c, market_id)
            sub = _validate_submission(data, reg.tag_index(c))
            if ip:
                recent = c.execute(text("""
                    SELECT COUNT(*) FROM market_vendor_requests
                     WHERE ip = :ip AND created_at > NOW() - INTERVAL '1 day'"""), {"ip": ip}).scalar() or 0
                if recent >= REQUESTS_PER_IP_PER_DAY:
                    raise HTTPException(status_code=429, detail="Too many requests from this address today")
            listed, how = reg.find_brand(c, website=sub["website"], linkedin_url=sub["payload"]["linkedin_url"])
            if listed and not c.execute(text("""SELECT 1 FROM bw_market_brands
                    WHERE market_id = :m AND brand_id = :b AND role = 'vendor'"""),
                    {"m": market_id, "b": listed}).first():
                listed = None
            sub["payload"]["consent_at"] = datetime.now(timezone.utc).isoformat()
            row_id = c.execute(text("""
                INSERT INTO market_vendor_requests
                    (market_id, company, website, email, note, ip, user_agent, source, payload, status, brand_id)
                VALUES (:m, :c, :w, :e, :n, :ip, :ua, 'form', CAST(:p AS JSONB), 'new', :b)
                RETURNING id
            """), {"m": market_id, "c": sub["company"], "w": sub["website"], "e": sub["email"],
                   "n": sub["note"], "ip": ip, "ua": agent, "p": json.dumps(sub["payload"]),
                   "b": listed}).scalar()
            kind = "Correction" if sub["payload"]["kind"] == "correction" else "Listing request"
            reg.raise_task(c, market_id, "listing_request",
                           f"{kind} #{row_id}: {sub['company']} ({reg.domain_of(sub['website'])})",
                           brand_id=listed, source_ref={"request_id": int(row_id)})
            c.commit()
            if _notify(market, row_id, sub):
                c.execute(text("UPDATE market_vendor_requests SET notified = TRUE WHERE id = :i"), {"i": row_id})
                c.commit()
            return {"ok": True, "id": int(row_id),
                    "message": "We received your request; a person reviews every listing."}
        except Exception:
            c.rollback()
            raise
        finally:
            c.close()

    return _json(await asyncio.to_thread(_work), 201)


# ---------------------------------------------------------------- admin

def _request_spec(row: Dict[str, Any]) -> Dict[str, Any]:
    p = row.get("payload") or {}
    caps = p.get("capability_tags") or []
    primary = p.get("primary_tag") or (caps[0] if caps else None)
    tags = [{"slug": t, "source": "vendor", "primary": t == primary} for t in caps]
    tags += [{"slug": t, "source": "vendor"} for t in p.get("offering_tags") or []]
    return {
        "display_name": row["company"], "website": row["website"], "linkedin_url": p.get("linkedin_url"),
        "crunchbase_url": p.get("crunchbase_url"), "hq_country": p.get("hq_country"),
        "founded_year": p.get("founded_year"), "description": p.get("description"),
        "description_source": "vendor" if p.get("description") else None,
        "tags": tags, "origin": {"source": "form", "request_id": row["id"]},
        "reviewed_at": date.today().isoformat(),
        "investors": [{"name": n, "source": "vendor_submitted"} for n in p.get("investors") or []],
    }


def _close_tasks(c, market_id: int, request_id: int, decision: str, user: str) -> None:
    # bw_review_tasks.outcome allows fixed/accepted/dismissed/superseded; the
    # registry's own decision goes in resolution.
    outcome = "fixed" if decision == "added" else "dismissed"
    c.execute(text("""
        UPDATE bw_review_tasks
           SET status = 'resolved', outcome = :o, resolved_at = NOW(), updated_at = NOW(),
               resolution = CAST(:r AS JSONB)
         WHERE market_id = :m AND kind = 'listing_request' AND status = 'open'
           AND (source_ref->>'request_id')::int = :rid
    """), {"o": outcome, "r": json.dumps({"by": user, "decision": decision}), "m": market_id,
           "rid": request_id})


def _user(session: Any) -> str:
    return str((session or {}).get("user") or "admin") if isinstance(session, dict) else "admin"


@router.post("/markets/{market_id}/listing-requests/{request_id}/add")
async def listing_request_add(market_id: int, request_id: int, session=Depends(require_admin)):
    """Add the requested company to the registry, or apply a vendor's correction."""
    def _work():
        c = inq.conn()
        try:
            _registry_or_404(c, market_id, public_only=False)
            row = c.execute(text("""SELECT * FROM market_vendor_requests
                                     WHERE id = :i AND market_id = :m"""),
                            {"i": request_id, "m": market_id}).mappings().first()
            if not row:
                raise HTTPException(404, "Request not found")
            if row["status"] != "new":
                raise HTTPException(409, f"Request already {row['status']}")
            spec = _request_spec(dict(row))
            brand_id = row["brand_id"]
            if not brand_id:
                brand_id, how = reg.find_brand(c, website=row["website"], linkedin_url=spec["linkedin_url"])
                if how == "name":
                    brand_id = None  # a same-named brand may be another company
            result = reg.add_listing(c, market_id, spec, brand_id=brand_id)
            c.execute(text("""UPDATE market_vendor_requests
                                 SET status = 'approved', decided_at = NOW(), decided_by = :u, brand_id = :b
                               WHERE id = :i"""), {"u": _user(session), "b": result["brand_id"], "i": request_id})
            _close_tasks(c, market_id, request_id, "added", _user(session))
            c.commit()
            return {"ok": True, **result}
        except ValueError as exc:
            c.rollback()
            raise HTTPException(400, str(exc))
        except Exception:
            c.rollback()
            raise
        finally:
            c.close()

    return await asyncio.to_thread(_work)


class Decide(BaseModel):
    status: str = Field(..., pattern="^(declined|duplicate)$")


@router.post("/markets/{market_id}/listing-requests/{request_id}/decide")
async def listing_request_decide(market_id: int, request_id: int, body: Decide,
                                 session=Depends(require_admin)):
    def _work():
        c = inq.conn()
        try:
            _registry_or_404(c, market_id, public_only=False)
            n = c.execute(text("""UPDATE market_vendor_requests
                                     SET status = :s, decided_at = NOW(), decided_by = :u
                                   WHERE id = :i AND market_id = :m AND status = 'new'"""),
                          {"s": body.status, "u": _user(session), "i": request_id, "m": market_id}).rowcount
            if not n:
                raise HTTPException(409, "Request not found or already decided")
            _close_tasks(c, market_id, request_id, body.status, _user(session))
            c.commit()
            return {"ok": True, "status": body.status}
        except Exception:
            c.rollback()
            raise
        finally:
            c.close()

    return await asyncio.to_thread(_work)


class MatchDecision(BaseModel):
    action: str = Field(..., pattern="^(attach|new)$")


@router.post("/markets/{market_id}/registry-match/{task_id}")
async def registry_match_decide(market_id: int, task_id: int, body: MatchDecision,
                                session=Depends(require_admin)):
    """Settle a name-only match the sync would not decide: attach the vendor to
    the same-named brand, or list it as a new brand."""
    def _work():
        c = inq.conn()
        try:
            _registry_or_404(c, market_id, public_only=False)
            t = c.execute(text("""SELECT * FROM bw_review_tasks WHERE id = :i AND market_id = :m
                                     AND kind = 'registry_match' AND status = 'open'"""),
                          {"i": task_id, "m": market_id}).mappings().first()
            if not t:
                raise HTTPException(404, "Open match task not found")
            ref = t["source_ref"] or {}
            spec = ref.get("spec")
            if not spec:
                raise HTTPException(409, "This task has no listing attached; pick tags on the listing instead")
            brand_id = ref.get("candidate_brand_id") if body.action == "attach" else None
            result = reg.add_listing(c, market_id, spec, brand_id=brand_id)
            c.execute(text("""UPDATE bw_review_tasks SET status = 'resolved', outcome = 'fixed',
                                     resolved_at = NOW(), updated_at = NOW(), brand_id = :b,
                                     resolution = CAST(:r AS JSONB)
                               WHERE id = :i"""), {"b": result["brand_id"], "i": task_id,
                                                  "r": json.dumps({"by": _user(session), "decision": body.action})})
            c.commit()
            return {"ok": True, **result}
        except ValueError as exc:
            c.rollback()
            raise HTTPException(400, str(exc))
        except Exception:
            c.rollback()
            raise
        finally:
            c.close()

    return await asyncio.to_thread(_work)


class ListingEdit(BaseModel):
    hq_country: Optional[str] = None
    founded_year: Optional[int] = Field(None, ge=1900, le=2100)
    description: Optional[str] = Field(None, max_length=reg.DESCRIPTION_MAX)
    tags: Optional[List[str]] = None          # replaces capability and offering tags
    primary_tag: Optional[str] = None
    company_type: Optional[str] = None


@router.put("/markets/{market_id}/listings/{brand_id}")
async def listing_edit(market_id: int, brand_id: int, body: ListingEdit, session=Depends(require_admin)):
    """Replace a listing's facts and tags by hand; marks it reviewed today."""
    def _work():
        c = inq.conn()
        try:
            _registry_or_404(c, market_id, public_only=False)
            mb = c.execute(text("""SELECT id, baseline FROM bw_market_brands
                                    WHERE market_id = :m AND brand_id = :b"""),
                           {"m": market_id, "b": brand_id}).mappings().first()
            if not mb:
                raise HTTPException(404, "Listing not found")
            base = mb["baseline"] or {}
            r = dict(base.get("registry") or {})
            if body.hq_country is not None:
                country = reg.normalize_country(body.hq_country)
                if not country:
                    raise HTTPException(422, "Unknown country")
                r["hq_country"] = country
            if body.founded_year is not None:
                r["founded_year"] = body.founded_year
            if body.description is not None:
                r["description"], r["description_source"] = body.description.strip() or None, "analyst"
            r["reviewed_at"] = date.today().isoformat()
            base["registry"] = r
            idx = reg.tag_index(c)
            cat = sub = None
            if body.tags is not None:
                bad = [t for t in body.tags if t not in idx or idx[t]["facet"] == "company_type"]
                if bad:
                    raise HTTPException(422, f"Unknown tags: {', '.join(bad)}")
                primary = body.primary_tag or next((t for t in body.tags if idx[t]["facet"] == "capability"), None)
                if primary and (primary not in body.tags or idx[primary]["facet"] != "capability"):
                    raise HTTPException(422, "primary_tag must be one of the capability tags")
                c.execute(text("""DELETE FROM bw_brand_tags bt USING bw_tags t
                                   WHERE bt.tag_id = t.id AND bt.brand_id = :b
                                     AND t.facet IN ('capability', 'offering')"""), {"b": brand_id})
                for slug in body.tags:
                    c.execute(text("""INSERT INTO bw_brand_tags (brand_id, tag_id, source, is_primary)
                                      VALUES (:b, :t, 'analyst', :p)"""),
                              {"b": brand_id, "t": idx[slug]["id"], "p": slug == primary})
                if primary:
                    pt = idx[primary]
                    cat, sub = (pt["label"], None) if pt["parent_id"] is None else (pt["area_label"], pt["label"])
            if body.company_type is not None:
                if body.company_type not in idx or idx[body.company_type]["facet"] != "company_type":
                    raise HTTPException(422, "Unknown company type")
                c.execute(text("""DELETE FROM bw_brand_tags bt USING bw_tags t
                                   WHERE bt.tag_id = t.id AND bt.brand_id = :b AND t.facet = 'company_type'"""),
                          {"b": brand_id})
                c.execute(text("""INSERT INTO bw_brand_tags (brand_id, tag_id, source) VALUES (:b, :t, 'analyst')"""),
                          {"b": brand_id, "t": idx[body.company_type]["id"]})
            c.execute(text("""UPDATE bw_market_brands SET baseline = CAST(:bl AS JSONB),
                                     category = COALESCE(:cat, category),
                                     sub_category = CASE WHEN :cat IS NULL THEN sub_category ELSE :sub END,
                                     updated_at = NOW() WHERE id = :id"""),
                      {"bl": json.dumps(base, default=str), "cat": cat, "sub": sub, "id": mb["id"]})
            if body.tags:
                c.execute(text("""UPDATE bw_review_tasks SET status = 'resolved', outcome = 'fixed',
                                         resolution = '{"decision": "tagged"}', resolved_at = NOW(),
                                         updated_at = NOW()
                                   WHERE market_id = :m AND brand_id = :b AND kind = 'registry_match'
                                     AND status = 'open' AND NOT (source_ref ? 'spec')"""),
                          {"m": market_id, "b": brand_id})
            c.commit()
            return {"ok": True, "brand_id": brand_id}
        except Exception:
            c.rollback()
            raise
        finally:
            c.close()

    return await asyncio.to_thread(_work)


@router.get("/markets/{market_id}/registry/admin/investors")
async def registry_investors_admin(market_id: int, session=Depends(require_admin)):
    """Every investor linked to a registry vendor, private ones included."""
    def _work():
        c = inq.conn()
        try:
            _registry_or_404(c, market_id, public_only=False)
            return [dict(r) for r in c.execute(text("""
                SELECT i.id, i.slug, i.display_name, i.investor_type, i.website_url, i.is_public, i.aliases,
                       COUNT(DISTINCT l.brand_id) AS vendors
                  FROM bw_investors i
                  JOIN bw_investor_links l ON l.investor_id = i.id
                  JOIN bw_market_brands mb ON mb.brand_id = l.brand_id AND mb.market_id = :m
                 GROUP BY i.id ORDER BY vendors DESC, lower(i.display_name)
            """), {"m": market_id}).mappings().all()]
        finally:
            c.close()

    return await asyncio.to_thread(_work)


class InvestorEdit(BaseModel):
    display_name: Optional[str] = Field(None, max_length=200)
    investor_type: Optional[str] = Field(None, pattern="^(vc|cvc|pe|angel|public|accelerator|other)$")
    website_url: Optional[str] = Field(None, max_length=300)
    is_public: Optional[bool] = None
    add_aliases: Optional[List[str]] = None


@router.put("/investors/{investor_id}")
async def investor_edit(investor_id: int, body: InvestorEdit, session=Depends(require_admin)):
    def _work():
        c = inq.conn()
        try:
            from app.services.market_lists import _normalize_investor
            aliases = [a for a in (_normalize_investor(x) for x in body.add_aliases or []) if a]
            n = c.execute(text("""
                UPDATE bw_investors SET
                    display_name = COALESCE(:n, display_name),
                    investor_type = COALESCE(:t, investor_type),
                    website_url = COALESCE(:w, website_url),
                    is_public = COALESCE(:p, is_public),
                    aliases = ARRAY(SELECT DISTINCT unnest(aliases || CAST(:a AS TEXT[]))),
                    updated_at = NOW()
                 WHERE id = :i"""), {"n": body.display_name, "t": body.investor_type, "w": body.website_url,
                                     "p": body.is_public, "a": aliases, "i": investor_id}).rowcount
            if not n:
                raise HTTPException(404, "Investor not found")
            c.commit()
            return {"ok": True}
        except Exception:
            c.rollback()
            raise
        finally:
            c.close()

    return await asyncio.to_thread(_work)


class Merge(BaseModel):
    into: int


@router.post("/investors/{investor_id}/merge")
async def investor_merge(investor_id: int, body: Merge, session=Depends(require_admin)):
    def _work():
        c = inq.conn()
        try:
            if not c.execute(text("SELECT 1 FROM bw_investors WHERE id = :i"), {"i": body.into}).first():
                raise HTTPException(404, "Target investor not found")
            reg.merge_investor(c, investor_id, body.into)
            c.commit()
            return {"ok": True}
        except ValueError as exc:
            c.rollback()
            raise HTTPException(400, str(exc))
        except Exception:
            c.rollback()
            raise
        finally:
            c.close()

    return await asyncio.to_thread(_work)
