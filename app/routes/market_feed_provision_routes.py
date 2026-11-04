"""Signed endpoints Cyberfuturists calls to fulfil feed subscriptions it sells.

See app/services/market_feed_provision.py. Included from market_monitor_routes
like the subscription routes, so the Market Monitor module switch governs them.
"""

import asyncio
import json
import logging

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse

from app.services import market_feed_provision as prov
from app.services.market_inquiry import conn, load_market

logger = logging.getLogger(__name__)

router = APIRouter(tags=["Market feed provisioning"])
_NO_STORE = {"Cache-Control": "no-store"}


async def _verified_body(request: Request) -> bytes:
    if not prov.secret():
        raise HTTPException(404, "Not found")
    body = await request.body()
    if not prov.signature_ok(request.headers.get("x-feed-timestamp"),
                             request.headers.get("x-feed-signature"), body):
        raise HTTPException(401, "Bad signature")
    return body


def _market(c, market_id: int):
    market = load_market(c, market_id, public_only=False)
    if not market:
        raise HTTPException(404, "No such market")
    return market


@router.post("/markets/{market_id}/feed-provision")
async def feed_provision(market_id: int, request: Request):
    body = await _verified_body(request)
    try:
        payload = json.loads(body or b"{}")
    except ValueError:
        raise HTTPException(400, "Body must be JSON")
    handler = prov.ACTIONS.get(payload.get("action"))
    if handler is None:
        raise HTTPException(400, "Unknown action")

    # Database work and key minting are blocking; keep them off the event loop.
    def _work():
        c = conn()
        try:
            market = _market(c, market_id)
            try:
                return 200, handler(c, market, payload)
            except prov.ProvisionError as e:
                c.rollback()
                return e.status, {"error": e.message, **e.extra}
        finally:
            c.close()

    status, result = await asyncio.to_thread(_work)
    return JSONResponse(result, status_code=status, headers=_NO_STORE)


@router.get("/markets/{market_id}/feed-health")
async def feed_health(market_id: int, request: Request):
    await _verified_body(request)

    def _work():
        c = conn()
        try:
            return prov.health(c, _market(c, market_id))
        finally:
            c.close()

    return JSONResponse(await asyncio.to_thread(_work), headers=_NO_STORE)


@router.get("/markets/{market_id}/developments")
async def developments(market_id: int, request: Request, days: int = 180):
    await _verified_body(request)

    def _work():
        c = conn()
        try:
            return prov.developments(c, _market(c, market_id), days)
        finally:
            c.close()

    return JSONResponse(await asyncio.to_thread(_work), headers=_NO_STORE)
