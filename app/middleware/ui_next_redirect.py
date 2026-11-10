"""Send the old page addresses to the pages rebuilt on the aunoo design (ui-next/).

Switched on per site with AUNOO_UI_NEXT=1 in .env. With it off (the default) nothing changes.
Only exact page paths are redirected, and only for GET and HEAD; API calls and every other page
pass through. The query string is kept, so old links such as /explore?tab=swiss_disinfo still land
on the right tab (the new pages map the old parameters themselves). Adding ?old=1 serves the old
page, for comparing the two.

Rollback: remove AUNOO_UI_NEXT from .env and restart the site.
"""

import os
from urllib.parse import parse_qsl, urlencode

from starlette.responses import RedirectResponse

# Old page path -> rebuilt page path
UI_NEXT_PAGES = {
    "/": "/operations/next",
    "/trend-convergence": "/anticipate",
    "/explore": "/explore/next",
    "/gather": "/gather/next",
    "/submit-articles": "/submit-articles/next",
    "/config": "/settings/config",
    "/create_topic": "/settings/topic-editor",
    "/promptmanager": "/settings/prompts",
    "/model-bias-arena": "/settings/bias-arena",
    "/vector-analysis-improved": "/settings/exploratory",
    "/database-editor": "/settings/database",
    "/analytics": "/settings/analytics",
}


def ui_next_enabled() -> bool:
    return (os.getenv("AUNOO_UI_NEXT") or "").strip().lower() in ("1", "true", "yes", "on")


class UiNextRedirectMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and scope["method"] in ("GET", "HEAD"):
            path = scope["path"].rstrip("/") or "/"
            target = UI_NEXT_PAGES.get(path)
            if target and ui_next_enabled():
                query = parse_qsl(scope.get("query_string", b"").decode("latin-1"), keep_blank_values=True)
                if not any(k == "old" and v == "1" for k, v in query):
                    url = target + (f"?{urlencode(query)}" if query else "")
                    await RedirectResponse(url, status_code=302)(scope, receive, send)
                    return
        await self.app(scope, receive, send)
