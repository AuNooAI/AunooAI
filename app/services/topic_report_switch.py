"""Off switch for report generation in the app.

``TOPIC_REPORT_GENERATION_ENABLED=0`` in a site's ``.env`` makes the topic
report routes refuse every request that is not a read: starting a report,
clearing one to rebuild it, and the writer routes behind it. Stored reports
can still be listed, opened and downloaded, because those are GETs.

The default is on, so a site that does not set the variable is unchanged.
The switch exists for the Wiley site: the writer behind these routes gives
the model each article's title and summary, never the article, which is
cause 1 in docs/WILEY_Q4_ROOT_CAUSE_ANALYSIS_2026-11-30.md. Wiley's quarterly
report is built with scripts/wiley_q4_gen/ instead.

The variable is read on every request, but systemd passes the environment at
start, so changing it needs a restart.
"""
from __future__ import annotations

import os

from fastapi import HTTPException, Request

_OFF = {'0', 'false', 'off', 'no'}
MESSAGE = ('Report generation in the app is switched off on this site '
           '(TOPIC_REPORT_GENERATION_ENABLED=0). Stored reports can still be opened and downloaded; '
           'nothing is generated or changed here.')


def generation_enabled() -> bool:
    return os.getenv('TOPIC_REPORT_GENERATION_ENABLED', '1').strip().lower() not in _OFF


def generation_switch(request: Request) -> None:
    """FastAPI dependency: 403 on any request that is not a read while the switch is off."""
    if request.method.upper() in ('GET', 'HEAD', 'OPTIONS'):
        return
    if not generation_enabled():
        raise HTTPException(status_code=403, detail=MESSAGE)
