"""Run one tool call: check args, run it off the event loop with a timeout,
cap the result, and always write an audit row."""

from __future__ import annotations

import asyncio
import inspect
import json
import logging
import time
from typing import Any, Awaitable, Callable

from . import config, grants as _grants, store, tools
from .auth import McpAuthContext
from .errors import McpError, TimeoutToolError, ToolError
from app.middleware.non_admin_read_only import read_only_enabled

# MCP tools that change shared data. With NON_ADMIN_READ_ONLY=1 only admin
# accounts may call them. A tool can also mark itself with writes=True on its
# ToolSpec; the names here cover site-specific tools that predate that flag.
WRITE_TOOLS = frozenset({"add_dalet_battlecard_note"})


def is_write_tool(spec: Any) -> bool:
    return bool(getattr(spec, "writes", False)) or getattr(spec, "name", "") in WRITE_TOOLS


# Arguments that name a scope of their own. When one is given, the call is
# checked where that scope is resolved (brand_tools._brand_row and friends),
# and no default topic is filled in.
_SCOPE_ARGS = ("brand", "brand_id", "market", "market_id", "vendor", "vendor_id", "entity", "entity_id")


def apply_grants(spec: Any, arguments: dict[str, Any], grants: _grants.Grants) -> dict[str, Any]:
    """Refuse site-wide tools for a restricted account, check a given topic
    against its grant, and fill in the grant's default topic where the tool
    would otherwise read every topic."""
    if not grants.restricted:
        return arguments
    if getattr(spec, "site_wide", False):
        raise ToolError(f"{spec.name} is not available to this account; it reads outside the "
                        "markets and brands the account is granted.")
    out = dict(arguments)
    if "topic" in spec.properties:
        given = out.get("topic")
        if given not in (None, ""):
            if not grants.allows_topic(str(given)):
                raise ToolError(f"topic {given!r} is not available to this account; its topics are "
                                f"{', '.join(grants.topics) or '-'}. Call list_capabilities for the names.")
            out["topic"] = grants.topic_spelling(str(given))
        elif not any(out.get(k) not in (None, "") for k in _SCOPE_ARGS):
            if grants.default_topic:
                out["topic"] = grants.default_topic
            else:
                raise ToolError("this account has no topic to read; ask the site administrator")
    return out

logger = logging.getLogger(__name__)

_TOOL_SLOTS: asyncio.Semaphore | None = None


def _slots() -> asyncio.Semaphore:
    global _TOOL_SLOTS
    if _TOOL_SLOTS is None:
        _TOOL_SLOTS = asyncio.Semaphore(config.MAX_CONCURRENT_TOOL_CALLS)
    return _TOOL_SLOTS


def coerce_arguments(spec: tools.ToolSpec, arguments: dict[str, Any]) -> dict[str, Any]:
    """Some clients (mcp-remote) send every value as a string. Convert by
    the schema's declared type so ``limit="10"`` does not blow up as
    ``str * int`` inside the tool."""
    out = dict(arguments)
    for key, prop in spec.properties.items():
        if key not in out or out[key] is None:
            continue
        wanted = prop.get("type")
        raw = out[key]
        try:
            if wanted == "integer" and isinstance(raw, str):
                out[key] = int(raw.strip())
            elif wanted == "number" and isinstance(raw, str):
                out[key] = float(raw.strip())
            elif wanted == "boolean" and isinstance(raw, str):
                out[key] = raw.strip().lower() in {"true", "1", "yes"}
            elif wanted == "array" and isinstance(raw, str):
                out[key] = [s.strip() for s in raw.split(",") if s.strip()]
        except (TypeError, ValueError):
            raise ToolError(f"argument {key!r} must be a {wanted}, got {raw!r}")
    missing = [k for k in spec.required if out.get(k) in (None, "", [])]
    if missing:
        raise ToolError(f"missing required argument(s): {', '.join(missing)}")
    return out


def filter_kwargs_to_signature(fn: Callable[..., Any], kwargs: dict[str, Any]) -> dict[str, Any]:
    sig = inspect.signature(fn)
    accepted = {p.name for p in sig.parameters.values()}
    return {k: v for k, v in kwargs.items() if k in accepted}


# The UI never shows an article whose topic alignment is below this; a topic's
# keyword collection pulls in name-collisions ("second nature", Juniper
# Networks) that the relevance step scores near zero and the views hide. The
# MCP tools returned them anyway, so an assistant reading a brand topic saw
# iOS release notes and college football (oviva, 14 Sep 2026). Same gate here,
# applied to any list of article rows in a tool result. Unscored rows pass.
RELEVANCE_FLOOR = 0.4
_ARTICLE_LIST_KEYS = ("articles", "results", "sample_articles", "related_articles")


def _row_alignment(row: Any) -> float | None:
    if not isinstance(row, dict):
        return None
    for key in ("topic_alignment_score", "alignment", "relevance"):
        v = row.get(key)
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            return float(v)
    return None


def _raise_if_tool_reported_failure(tool_name: str, result: Any) -> None:
    """Turn a tool's own failure report into a real error.

    Several tools answer a failure with ``{"error": ..., "articles": []}``
    rather than raising. Left alone that reaches the client as a successful
    empty result and is recorded in ``mcp_tool_calls`` as ``ok``, so a broken
    tool is indistinguishable from a quiet corpus. Only a top-level ``error``
    counts: a per-item one (a single market analysis that failed while the
    others succeeded) leaves the rest of the payload worth returning.
    """
    if not isinstance(result, dict):
        return
    message = result.get("error")
    if isinstance(message, str) and message.strip():
        raise ToolError(f"{tool_name}: {message.strip()}")


def gate_low_relevance(result: Any) -> Any:
    """Drop article rows scored below RELEVANCE_FLOOR from a tool result."""
    if not isinstance(result, dict):
        return result
    dropped = 0
    for key in _ARTICLE_LIST_KEYS:
        rows = result.get(key)
        if not isinstance(rows, list) or not rows:
            continue
        kept = [r for r in rows if (a := _row_alignment(r)) is None or a >= RELEVANCE_FLOOR]
        if len(kept) != len(rows):
            dropped += len(rows) - len(kept)
            result[key] = kept
            for count_key in ("total_articles", "total_results", "count", "total"):
                if isinstance(result.get(count_key), int):
                    result[count_key] = len(kept)
    if dropped:
        result["filtered_low_relevance"] = dropped
    return result


# Columns of an article row that describe our own processing (retry counters,
# identity keys, policy versions). They are a third of the bytes in a row and
# say nothing to a reader.
_INTERNAL_ROW_KEYS = frozenset({
    "url_key", "identity_method", "record_type", "analyzed", "auto_ingested",
    "first_seen_at", "last_seen_at", "source_indexed_at", "published_at_raw",
    "enrichment_block_reason", "enrichment_attempts", "extraction_status",
    "relevance_threshold_applied", "relevance_accepted_applied",
    "relevance_decision_engine", "relevance_engine_scores", "relevance_policy_version",
    "relevance_decision_group_id", "relevance_attempts", "relevance_next_retry_at",
    "relevance_last_error", "embedding_due_at", "embedding_attempts",
    "embedding_last_error", "embedding_next_retry_at", "user_preference",
    "preference_date", "future_date_flag", "quality_issues",
})


def compact_article_rows(result: Any) -> Any:
    """Drop empty fields and our own bookkeeping columns from article rows.

    get_topic_articles returned 75 columns per article, about 60 of them null,
    so 50 articles were 148 KB against a 64 KB cap and the answer was cut in
    the middle (13 Nov 2026). The same 50 articles are about 45 KB without
    the empty and internal columns.
    """
    if not isinstance(result, dict):
        return result
    for key in _ARTICLE_LIST_KEYS:
        rows = result.get(key)
        if not isinstance(rows, list):
            continue
        out = []
        for row in rows:
            if isinstance(row, dict):
                row = {k: v for k, v in row.items()
                       if k not in _INTERNAL_ROW_KEYS and v not in (None, "", [], {})
                       and not (k == "canonical_url" and v == row.get("uri"))
                       # The untranslated text is worth sending only when it
                       # differs. For an English article it is a second copy
                       # of the title and summary, and 50 such rows went over
                       # the limit again on 15 Nov 2026.
                       and not (k == "original_title" and v == row.get("title"))
                       and not (k == "original_summary" and v == row.get("summary"))}
            out.append(row)
        result[key] = out
    return result


def _size(obj: Any) -> int:
    return len(json.dumps(obj, default=str, ensure_ascii=False).encode("utf-8"))


def _lists_in(obj: Any, path: tuple = (), depth: int = 0):
    """Every list of two or more rows in a payload, with the path to it."""
    if depth > 4:
        return
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield from _lists_in(v, path + (k,), depth + 1)
    elif isinstance(obj, list):
        if len(obj) >= 2:
            yield path, obj
        if obj and all(isinstance(x, dict) for x in obj[:3]) and len(obj) <= 12:
            for i, x in enumerate(obj):
                yield from _lists_in(x, path + (i,), depth + 1)


def _set_at(obj: Any, path: tuple, value: Any) -> None:
    for step in path[:-1]:
        obj = obj[step]
    obj[path[-1]] = value


def trim_rows_to_fit(payload: Any, max_bytes: int) -> tuple[Any, dict[str, dict[str, int]]] | None:
    """Shorten the payload's longest lists until it fits, keeping it valid.

    Returns the shortened copy and, per list, how many rows were returned of
    how many. None when there is no list to shorten or shortening is not
    enough, and the caller falls back to cutting the text.
    """
    try:
        work = json.loads(json.dumps(payload, default=str, ensure_ascii=False))
    except (TypeError, ValueError):
        return None
    omitted: dict[str, dict[str, int]] = {}
    for _ in range(40):
        total = _size(work)
        if total <= max_bytes:
            return work, omitted
        lists = [(p, lst, _size(lst)) for p, lst in _lists_in(work)]
        lists = [x for x in lists if len(x[1]) >= 2]
        if not lists:
            return None
        path, lst, nbytes = max(lists, key=lambda x: x[2])
        over = total - max_bytes
        # Keep the share of rows that would bring the payload under the cap,
        # and always drop at least one so the loop ends.
        keep = int(len(lst) * max(0.0, (nbytes - over * 1.1)) / nbytes) if nbytes else 0
        keep = max(1, min(keep, len(lst) - 1))
        name = ".".join(str(s) for s in path) or "rows"
        first = omitted.get(name, {}).get("total", len(lst))
        omitted[name] = {"returned": keep, "total": first}
        if path:
            _set_at(work, path, lst[:keep])
        else:
            work = lst[:keep]
    return None


def cap_payload(payload: Any, *, max_bytes: int) -> dict[str, Any]:
    """Keep a result under the byte cap without breaking it.

    A result over the cap used to be cut at the byte limit and returned as a
    string of unfinished JSON. Every get_market_vendors call in the month to
    13 Nov 2026 came back that way: 313 KB against 32 KB, so the client got
    the first dozen of 129 vendors and no way to parse them. Now the longest
    lists lose rows from the end until the result fits, the result stays an
    object, and ``omitted`` says which lists are short and by how much.
    """
    serialised = json.dumps(payload, default=str, ensure_ascii=False)
    encoded = serialised.encode("utf-8")
    if len(encoded) <= max_bytes:
        return {"truncated": False, "data": payload}
    note_room = 600
    trimmed = trim_rows_to_fit(payload, max(0, max_bytes - note_room))
    if trimmed is not None:
        data, omitted = trimmed
        return {
            "truncated": True,
            "marker": ("Some lists are shorter than the full result; `omitted` gives rows "
                       "returned of the total for each. Narrow the query, lower the limit, "
                       "or ask for one item by name to get the rest."),
            "omitted": omitted,
            "data": data,
            "byte_count": len(encoded),
        }
    cap = max(0, max_bytes - len(config.TRUNCATION_MARKER.encode("utf-8")) - 64)
    safe = encoded[:cap].decode("utf-8", errors="ignore")
    return {
        "truncated": True,
        "marker": config.TRUNCATION_MARKER,
        "data": safe,
        "byte_count": len(encoded),
    }


async def _run_tool(fn: Callable[..., Awaitable[dict]], kwargs: dict[str, Any], timeout: float) -> Any:
    """Run the tool coroutine on a worker thread with its own event loop.

    The Auspex tools are ``async def`` but do synchronous database work
    inside, which would freeze this process's loop if awaited directly.
    Creating the coroutine inside the thread keeps it bound to that
    thread's loop.
    """
    async with _slots():
        return await asyncio.wait_for(
            asyncio.to_thread(lambda: asyncio.run(fn(**kwargs))),
            timeout=timeout,
        )


def _status_for(exc: BaseException) -> str:
    if isinstance(exc, TimeoutToolError):
        return "timeout"
    return "error"


async def record_tool_call(ctx: McpAuthContext, **fields: Any) -> None:
    row = {
        "username": ctx.username,
        "api_key_id": ctx.api_key_id,
        "oauth_client_id": ctx.oauth_client_id,
        "auth_kind": ctx.auth_kind,
        **fields,
    }
    try:
        await asyncio.to_thread(store.insert_tool_call, row)
        if ctx.api_key_id:
            await asyncio.to_thread(store.touch_api_key, ctx.api_key_id)
    except Exception:  # noqa: BLE001 — audit must never break a call
        logger.exception("mcp: failed to record tool call")


async def dispatch(
    ctx: McpAuthContext,
    *,
    tool_name: str,
    arguments: dict[str, Any] | None,
    user_agent: str | None = None,
) -> dict[str, Any]:
    started = time.monotonic()
    arguments = arguments or {}
    request_bytes = len(json.dumps(arguments, default=str).encode("utf-8"))
    status = "ok"
    error_code: str | None = None
    response_bytes: int | None = None
    grants = getattr(ctx, "grants", None) or _grants.EVERYTHING
    token = _grants.current.set(grants)
    try:
        spec, fn = tools.resolve(tool_name)
        if is_write_tool(spec) and read_only_enabled() and (ctx.role or "user") != "admin":
            raise ToolError(f"{tool_name} changes shared data, and this account can only read. "
                            "Ask an administrator to make the change.")
        if grants.restricted and is_write_tool(spec):
            raise ToolError(f"{tool_name} changes shared data; this account can only read.")
        given_topic = arguments.get("topic") if "topic" in spec.properties else None
        if isinstance(given_topic, str) and given_topic.strip():
            # A market's name stands for its topic, for every account.
            stored = await asyncio.to_thread(_grants.canonical_topic, given_topic)
            if stored != given_topic:
                arguments = {**arguments, "topic": stored}
        arguments = apply_grants(spec, arguments, grants)
        args = coerce_arguments(spec, arguments)
        # get_topic_articles takes the newest N rows and the relevance gate
        # below then drops the weak ones, so a small N often came back empty
        # (3 of 3 dropped on the AI SOC topic, 10 Nov 2026). Fetch more and
        # trim to N after the gate.
        wanted = None
        if tool_name == "get_topic_articles":
            wanted = max(1, int(args.get("limit") or 50))
            args["limit"] = min(wanted * 5, 500)
        args["ctx"] = ctx
        kwargs = filter_kwargs_to_signature(fn, args)
        try:
            if spec.method is None:
                result = await asyncio.wait_for(fn(**kwargs), timeout=spec.timeout)
            else:
                result = await _run_tool(fn, kwargs, spec.timeout)
        except asyncio.TimeoutError:
            raise TimeoutToolError(f"{tool_name} timed out after {spec.timeout:.0f}s")
        except McpError:
            raise
        except Exception as exc:  # noqa: BLE001
            logger.exception("mcp: tool %s failed", tool_name)
            raise ToolError(f"{tool_name} failed: {type(exc).__name__}")
        _raise_if_tool_reported_failure(tool_name, result)
        result = gate_low_relevance(result)
        result = compact_article_rows(result)
        if wanted is not None and isinstance(result, dict) and isinstance(result.get("articles"), list):
            result["articles"] = result["articles"][:wanted]
            if isinstance(result.get("total_articles"), int):
                result["total_articles"] = len(result["articles"])
        payload = cap_payload(result, max_bytes=spec.max_bytes)
        response_bytes = len(json.dumps(payload, default=str, ensure_ascii=False).encode("utf-8"))
        return payload
    except BaseException as exc:
        status = _status_for(exc)
        error_code = type(exc).__name__
        raise
    finally:
        _grants.current.reset(token)
        await record_tool_call(
            ctx,
            tool_name=tool_name[:64],
            status=status,
            error_code=error_code,
            duration_ms=int((time.monotonic() - started) * 1000),
            request_bytes=request_bytes,
            response_bytes=response_bytes,
            user_agent=(user_agent or "")[:400] or None,
        )
