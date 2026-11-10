"""Keep keys and tokens out of everything the package stores or logs.

Bright Data's token travels in its server URL, Firecrawl's in a header,
TypeSafe's in a header. Any of them can end up in an exception message.
Every error string, URL and log line the package writes passes through
:func:`redact`, which replaces the value of every environment variable
whose name ends in KEY, TOKEN, SECRET or PASSWORD, and any ``token=`` or
``key=`` query value, with a placeholder. The test suite forces each error
path and searches the stored rows for the secrets.
"""
from __future__ import annotations

import os
import re
from typing import Any

_QUERY_RE = re.compile(r"((?:token|key|api_key|apikey|secret)=)[^&\s'\"]+", re.I)
_SUFFIXES = ("_KEY", "_TOKEN", "_SECRET", "_PASSWORD")


def _secrets() -> list:
    out = []
    for name, value in os.environ.items():
        if name.upper().endswith(_SUFFIXES) and value and len(value) >= 8:
            out.append(value)
    return sorted(set(out), key=len, reverse=True)


def redact(message: Any) -> str:
    s = str(message)
    for secret in _secrets():
        s = s.replace(secret, "<redacted>")
    return _QUERY_RE.sub(r"\1<redacted>", s)
