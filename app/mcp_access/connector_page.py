"""The one page an MKIntelUser sees: how to connect an assistant, and what
the account may read. Any signed-in account can open it; the gate
middleware sends MKIntelUser sessions here from everywhere else."""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, Depends, Request

from app.security.session import verify_session

from . import config, grants as _grants, store

router = APIRouter(tags=["mcp"])


@router.get("/connector")
async def connector_page(request: Request, session=Depends(verify_session)):
    user = session.get("user") if isinstance(session, dict) else None
    username = (user.get("username") if isinstance(user, dict) else user) or ""
    row = await asyncio.to_thread(store.get_user, username)
    grants = await asyncio.to_thread(_grants.load_for_user, username, (row or {}).get("role"))
    access = grants.describe() if grants.restricted else {"markets": ["every market on this site"],
                                                           "brands": ["every brand on this site"]}
    templates = request.app.state.templates
    return templates.TemplateResponse("mcp_connector.html", {
        "request": request, "session": request.session,
        "username": username, "site": config.host_name(),
        "site_short": config.host_name().split(".")[0],
        "mcp_url": config.mcp_audience(), "access": access,
    })
