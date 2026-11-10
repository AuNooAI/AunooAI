"""URLs: one canonical form, wrapper unwrapping, and the fetch guard.

Eight URL normalisers exist across the monolith today (spec, appendix A).
This is the one the package uses. It is deliberately conservative: scheme
and host lowercased, default ports and fragments dropped, known tracking
parameters removed, trailing slash kept as given except on a bare host.
Two URLs that differ only in these ways are the same page; anything else
is left alone, because a query string can select a different article.

:func:`unwrap` opens Google News and ``google.com/url`` redirect wrappers
without a network call. :func:`fetch_allowed` is the guard the direct
fetcher runs before any request: http(s) only, no private, loopback or
link-local address, no bare IP literals for hosts we have not seen.
"""
from __future__ import annotations

import base64
import ipaddress
import re
import socket
from typing import Optional, Tuple
from urllib.parse import parse_qsl, quote, urlencode, urlsplit, urlunsplit, unquote

TRACKING_PARAMS = frozenset({
    "utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content", "utm_id", "utm_name",
    "fbclid", "gclid", "dclid", "msclkid", "mc_cid", "mc_eid", "igshid", "yclid", "twclid",
    "_ga", "_gl", "ref", "ref_src", "ref_url", "source", "cmpid", "ncid", "sr_share", "ocid",
    "guccounter", "guce_referrer", "guce_referrer_sig", "smid", "smtyp", "share", "spm",
    "s_cid", "ito", "mbid", "CMP", "cmp", "at_medium", "at_campaign", "ei", "ved", "usg",
})

# Second-level public suffixes where "last two labels" is wrong.
_SECOND_LEVEL = frozenset({
    "co.uk", "org.uk", "ac.uk", "gov.uk", "me.uk", "net.uk", "co.jp", "ne.jp", "or.jp", "co.in",
    "net.in", "org.in", "com.au", "net.au", "org.au", "gov.au", "co.nz", "com.br", "com.cn",
    "com.hk", "com.sg", "com.tw", "co.za", "co.kr", "com.mx", "com.ar", "com.tr", "co.il",
})


def registered_domain(host: str) -> str:
    """bbc.co.uk from www.bbc.co.uk; wsj.com from www.wsj.com."""
    parts = (host or "").lower().rstrip(".").split(".")
    if len(parts) >= 3 and ".".join(parts[-2:]) in _SECOND_LEVEL:
        return ".".join(parts[-3:])
    return ".".join(parts[-2:]) if len(parts) >= 2 else (host or "").lower()


def host_of(url: str) -> str:
    try:
        return (urlsplit(url).hostname or "").lower()
    except ValueError:
        return ""


def canonical(url: Optional[str]) -> str:
    """The canonical form; the input unchanged when it does not parse."""
    u = (url or "").strip()
    if not u:
        return ""
    try:
        parts = urlsplit(u)
    except ValueError:
        return u
    scheme = (parts.scheme or "http").lower()
    host = (parts.hostname or "").lower()
    if not host:
        return u
    port = parts.port
    if port and not ((scheme == "http" and port == 80) or (scheme == "https" and port == 443)):
        host = f"{host}:{port}"
    path = parts.path or "/"
    path = re.sub(r"/{2,}", "/", path)
    if path != "/" and path.endswith("/"):
        path = path  # kept as given: some sites distinguish
    query = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True)
             if k not in TRACKING_PARAMS and not k.lower().startswith("utm_")]
    query.sort()
    return urlunsplit((scheme, host, quote(unquote(path), safe="/%:@!$&'()*+,;=~-._"),
                       urlencode(query, doseq=True), ""))


_GN_ARTICLE = re.compile(r"^https?://news\.google\.com/(?:rss/)?articles/([A-Za-z0-9_\-]+)")


def is_wrapper(url: str) -> bool:
    h = host_of(url)
    if h == "news.google.com":
        return True
    if h.endswith("google.com") and urlsplit(url).path in ("/url", "/url/"):
        return True
    return False


def unwrap(url: str) -> Optional[str]:
    """The URL inside a Google News or google.com/url wrapper, when it can be
    read without a request; None otherwise (the newer Google News ids are
    opaque and need the resolver the ingest path already has)."""
    try:
        parts = urlsplit(url)
    except ValueError:
        return None
    h = (parts.hostname or "").lower()
    if h.endswith("google.com") and parts.path.rstrip("/") == "/url":
        q = dict(parse_qsl(parts.query))
        target = q.get("url") or q.get("q")
        return target if target and target.startswith("http") else None
    m = _GN_ARTICLE.match(url)
    if m:
        token = m.group(1)
        try:
            raw = base64.urlsafe_b64decode(token + "=" * (-len(token) % 4))
        except Exception:  # noqa: BLE001
            return None
        found = re.findall(rb"https?://[^\x00-\x20\"'<>]+", raw)
        for cand in found:
            s = cand.decode("utf-8", "ignore")
            if "google.com" not in s:
                return s
    return None


def fetch_allowed(url: str, *, resolve: bool = True) -> Tuple[bool, str]:
    """(allowed, reason). The direct fetcher calls this before any request."""
    try:
        parts = urlsplit(url)
    except ValueError:
        return False, "url does not parse"
    if parts.scheme not in ("http", "https"):
        return False, f"scheme {parts.scheme!r} is not fetched"
    host = (parts.hostname or "").lower()
    if not host or host == "localhost" or host.endswith(".local") or host.endswith(".internal"):
        return False, "local host names are not fetched"
    try:
        ip = ipaddress.ip_address(host)
        if not ip.is_global:
            return False, "private or loopback address"
        return True, ""
    except ValueError:
        pass
    if not resolve:
        return True, ""
    try:
        infos = socket.getaddrinfo(host, None)
    except socket.gaierror:
        return False, "host does not resolve"
    for info in infos:
        try:
            ip = ipaddress.ip_address(info[4][0])
        except ValueError:
            continue
        if not ip.is_global:
            return False, f"{host} resolves to a private or loopback address"
    return True, ""


def same_page(a: str, b: str) -> bool:
    return canonical(a) == canonical(b)


def path_changed(original: str, final: str) -> str:
    """'' when the final URL is the same page; 'home' when it is the site's
    front page or a bare section; 'other' when it is a different path."""
    if not final or same_page(original, final):
        return ""
    op = urlsplit(original).path.strip("/")
    fp = urlsplit(final).path.strip("/")
    if registered_domain(host_of(original)) == registered_domain(host_of(final)):
        if op and (not fp or fp.count("/") == 0 and len(fp) <= 24 and not re.search(r"\d{4,}|-", fp)):
            return "home"
    if fp != op:
        return "other"
    return ""
