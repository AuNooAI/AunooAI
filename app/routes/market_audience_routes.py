"""Reader counting for a public market site: the page script's endpoint and
the stats the Readers tab and the sponsor CSV read. See
app/services/market_audience.py for what is counted and what is not stored."""

import asyncio
import json
import logging

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import Response
from sqlalchemy import text

from app.database import get_database_instance
from app.security.session import verify_session_api
from app.services import market_audience as aud

logger = logging.getLogger(__name__)
router = APIRouter(tags=["Market audience"])


def _conn():
    return get_database_instance()._temp_get_connection()


@router.post("/markets/{market_id}/beacon", status_code=204)
async def market_beacon(market_id: int, request: Request):
    """One reader event from the public page. Always 204, so a script cannot
    tell a stored event from a refused one."""
    body = await request.body()
    if len(body) > 4096:
        return Response(status_code=204)
    try:
        event = json.loads(body or b"{}")
        if not isinstance(event, dict):
            raise ValueError
    except ValueError:
        return Response(status_code=204)
    host = (request.headers.get("host") or "").split(":")[0].lower()
    own = tuple({host, host[4:] if host.startswith("www.") else host})
    ip = (request.headers.get("x-real-ip")
          or (request.client.host if request.client else "") or "")
    ua = request.headers.get("user-agent") or ""

    def _work():
        conn = _conn()
        try:
            public = conn.execute(text(
                "SELECT is_public FROM bw_markets WHERE id = :m"), {"m": market_id}).scalar()
            if public:
                aud.record(conn, market_id, event, ip=ip, user_agent=ua, own_hosts=own)
        except Exception as exc:  # noqa: BLE001 — never break the reader's page
            logger.warning("beacon market %s: %s", market_id, exc)
        finally:
            conn.close()

    await asyncio.to_thread(_work)
    return Response(status_code=204)


@router.get("/markets/{market_id}/audience")
async def market_audience(market_id: int,
                          days: int = Query(30, ge=1, le=365),
                          fmt: str = Query("json", pattern="^(json|csv|html)$"),
                          session=Depends(verify_session_api)):
    """Readers of the public site over the period, for the Readers tab; with
    fmt=csv the daily figures, and with fmt=html a one-page report, each as a
    file to send a sponsor."""
    def _work():
        conn = _conn()
        try:
            if not conn.execute(text("SELECT 1 FROM bw_markets WHERE id = :m"),
                                {"m": market_id}).first():
                raise HTTPException(status_code=404, detail="Market not found")
            result = aud.stats(conn, market_id, days)
            name = conn.execute(text("SELECT name FROM bw_markets WHERE id = :m"),
                                {"m": market_id}).scalar() or f"Market {market_id}"
            return result, name
        finally:
            conn.close()

    result, name = await asyncio.to_thread(_work)
    if fmt == "html":
        return Response(content=aud.stats_html(result, name), media_type="text/html; charset=utf-8",
                        headers={"Content-Disposition":
                                 f'attachment; filename="readers-market-{market_id}-{days}d.html"'})
    if fmt == "csv":
        return Response(content=aud.stats_csv(result), media_type="text/csv",
                        headers={"Content-Disposition":
                                 f'attachment; filename="readers-market-{market_id}-{days}d.csv"'})
    return result
