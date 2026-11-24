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

# Bot checks shared by the four public forms (news tip, missing vendor, trial,
# data access). Pure rules, no model. The 8 Nov 2026 bot filled every field
# with random letters from a dotted Gmail address, working through Tor, and
# posted within seconds of loading the page; scripts that post straight to the
# API never load the page at all. A post that fails is stored with the reason
# in spam_reason and not mailed; the sender gets the same answer as everyone.
HONEYPOT_FIELD = "nickname"       # off-screen input people never see
MIN_SECONDS_TO_SUBMIT = 4


def _random_token(tok: str) -> bool:
    """A word of eight or more letters whose case flips four or more times,
    e.g. 'cjTDXTndgroJTAVPiGOGBFAr'. Real names and words flip once or twice
    at most (McDonald, iPhone, LinkedIn)."""
    if len(tok) < 8 or not tok.isalpha():
        return False
    flips = sum(1 for a, b in zip(tok, tok[1:]) if a.isupper() != b.isupper())
    return flips >= 4


def looks_random(value: Optional[str]) -> bool:
    words = (value or "").split()
    if any(_random_token(w) for w in words):
        return True
    # one unbroken run of letters and digits, no spaces, as the whole value
    return len(words) == 1 and len(words[0]) >= 15 and words[0].isalnum()


def dotted_gmail(email: Optional[str]) -> bool:
    """Gmail ignores dots, so one inbox signs up as many addresses."""
    local, _, domain = (email or "").lower().rpartition("@")
    return domain in ("gmail.com", "googlemail.com") and local.count(".") >= 4


# Tor exit addresses, one per line, refreshed hourly by
# scripts/tor_exits_refresh.sh from Tor's bulk exit list. All three of the
# 8 Nov 2026 bot's addresses were on it. Missing or stale file = rule skipped.
TOR_EXITS_FILE = os.getenv("TOR_EXITS_FILE", "/home/orochford/tenants/_shared/tor_exits.txt")
TOR_EXITS_MAX_AGE_S = 6 * 3600
_tor_cache: Dict[str, Any] = {"mtime": None, "checked": 0.0, "ips": frozenset()}


def is_tor_exit(ip: Optional[str]) -> bool:
    """True when ``ip`` is on the Tor exit list. The file is re-read when its
    mtime changes, checked at most once a minute."""
    if not ip:
        return False
    import time
    now = time.time()
    if now - _tor_cache["checked"] > 60:
        _tor_cache["checked"] = now
        try:
            st = os.stat(TOR_EXITS_FILE)
            if now - st.st_mtime > TOR_EXITS_MAX_AGE_S:
                if _tor_cache["ips"]:
                    logger.warning("tor exit list %s is %.0f h old; rule skipped",
                                   TOR_EXITS_FILE, (now - st.st_mtime) / 3600)
                _tor_cache.update(mtime=None, ips=frozenset())
            elif st.st_mtime != _tor_cache["mtime"]:
                with open(TOR_EXITS_FILE, encoding="ascii", errors="ignore") as fh:
                    ips = frozenset(line.strip() for line in fh if line.strip())
                _tor_cache.update(mtime=st.st_mtime, ips=ips)
        except OSError as exc:
            logger.warning("tor exit list %s unreadable (%s); rule skipped", TOR_EXITS_FILE, exc)
            _tor_cache.update(mtime=None, ips=frozenset())
    return ip.strip() in _tor_cache["ips"]


OWN_SITE_REASON = "names this site's own address"


def names_own_site(host: Optional[str], values) -> bool:
    """True when a request for advisory or data access spells out the address
    of the site it was posted on, in any field or in the sender's email domain.
    By 19 Nov 2026 all 20 advisory requests on the three market sites were
    cold pitches (SEO, Instagram growth, "search index" invoices) and all 20
    did this; a buyer describing what they need has no reason to. The form
    tells the sender what to change, so a person can send it again."""
    site = (host or "").split(":")[0].strip().lower()
    if site.startswith("www."):
        site = site[4:]
    if "." not in site or site.replace(".", "").isdigit():
        return False
    return any(site in (v or "").lower() for v in values)


def spam_reason(*, honeypot: Optional[str], elapsed_ms: Optional[float],
                email: Optional[str], texts, ip: Optional[str] = None) -> Optional[str]:
    """Why a public-form post is a bot, or None. ``texts`` is a list of
    (label, value) pairs to check for random strings."""
    if (honeypot or "").strip():
        return "honeypot field filled"
    if is_tor_exit(ip):
        return "Tor exit address"
    if elapsed_ms is None:
        return "posted without loading the form"
    if elapsed_ms < MIN_SECONDS_TO_SUBMIT * 1000:
        return f"submitted {elapsed_ms / 1000:.1f}s after page load"
    for label, value in texts:
        if value and looks_random(value):
            return f"{label} is a random string"
    if dotted_gmail(email):
        return "dotted gmail address"
    return None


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
          ip: Optional[str], ua: str, spam: Optional[str] = None) -> int:
    """Write the row, mail the editors, return the row id. A row held by the
    bot checks (``spam`` is the reason) is written and never mailed."""
    if kind not in KINDS:
        raise ValueError(f"unknown request kind {kind!r}")
    row_id = conn.execute(text("""
        INSERT INTO market_trial_requests
            (market_id, name, email, title, company, note, surface, viewer_reason,
             ip, user_agent, spam_reason)
        VALUES (:m, :n, :e, :t, :c, :note, :s, 'public site', :ip, :ua, :spam)
        RETURNING id
    """), {"m": market["id"], "n": name, "e": email, "t": title, "c": company,
           "note": note, "s": kind, "ip": ip, "ua": (ua or "")[:400],
           "spam": (spam or None) and spam[:80]}).scalar()
    conn.commit()
    if spam:
        logger.info("%s %s from %s held by the bot check: %s", kind, row_id, ip, spam)
        return int(row_id)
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
