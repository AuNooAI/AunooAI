"""Requests from the public market site that need a reply, not a payment.

Two kinds: a buyer asking for an advisory proposal, and a team asking for
data or MCP access. Both land in ``market_trial_requests`` (the ``surface``
column says which kind) next to the trial requests, so one table holds
every "please get back to me" and one per-IP limit covers them all.

Stored first, mailed second: the row is the record, the mail is a
convenience, and a mail outage loses nothing.
"""

import html as _html
import logging
import os
import re
from typing import Any, Dict, Optional

from sqlalchemy import text

logger = logging.getLogger(__name__)

KINDS = {
    "advisory": "Advisory request",
    "data": "Data access request",
}
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]{2,}$")
REQUESTS_PER_IP_PER_DAY = 20   # shared with trial and vendor requests


def too_many_today(conn, ip: Optional[str]) -> bool:
    if not ip:
        return False
    recent = conn.execute(text("""
        SELECT (SELECT COUNT(*) FROM market_vendor_requests
                 WHERE ip = :ip AND created_at > NOW() - INTERVAL '1 day')
             + (SELECT COUNT(*) FROM market_trial_requests
                 WHERE ip = :ip AND created_at > NOW() - INTERVAL '1 day')
    """), {"ip": ip}).scalar() or 0
    return recent >= REQUESTS_PER_IP_PER_DAY


def store(conn, market: Dict[str, Any], *, kind: str, name: str, email: str,
          company: Optional[str], title: Optional[str], note: Optional[str],
          ip: Optional[str], ua: str) -> int:
    """Write the row, mail the editors, return the row id."""
    if kind not in KINDS:
        raise ValueError(f"unknown request kind {kind!r}")
    row_id = conn.execute(text("""
        INSERT INTO market_trial_requests
            (market_id, name, email, title, company, note, surface, viewer_reason,
             ip, user_agent)
        VALUES (:m, :n, :e, :t, :c, :note, :s, 'public site', :ip, :ua)
        RETURNING id
    """), {"m": market["id"], "n": name, "e": email, "t": title, "c": company,
           "note": note, "s": kind, "ip": ip, "ua": (ua or "")[:400]}).scalar()
    conn.commit()
    if _notify(market, int(row_id), kind=kind, name=name, email=email,
               company=company, title=title, note=note):
        conn.execute(text("UPDATE market_trial_requests SET notified = true WHERE id = :i"),
                     {"i": row_id})
        conn.commit()
    return int(row_id)


def _notify(market: Dict[str, Any], row_id: int, *, kind: str, name: str, email: str,
            company: Optional[str], title: Optional[str], note: Optional[str]) -> bool:
    to = [a.strip() for a in (os.getenv("MARKET_TRIAL_NOTIFY_EMAIL") or "").split(",")
          if a.strip()]
    if not to:
        logger.info("%s %s stored; MARKET_TRIAL_NOTIFY_EMAIL is unset, so no mail was sent",
                    kind, row_id)
        return False
    try:
        from app.services.email_service import EmailService
        svc = EmailService()
        if not svc.is_available():
            logger.warning("%s %s stored; email service not configured", kind, row_id)
            return False
        lines = [f"Name: {name}", f"Email: {email}", f"Company: {company or '-'}",
                 f"Title: {title or '-'}", f"What they need: {note or '-'}",
                 f"Market: {market['name']} (id {market['id']})",
                 f"Request id: {row_id}"]
        html_body = "<p>" + "<br>".join(_html.escape(l) for l in lines) + "</p>"
        who = company or name
        return bool(svc.send_email(
            to, f"{KINDS[kind]}: {who} ({market['name']})",
            html_body, "\n".join(lines)))
    except Exception as exc:  # noqa: BLE001 — never fail the request over mail
        logger.warning("%s %s stored; notification failed: %s", kind, row_id, exc)
        return False
