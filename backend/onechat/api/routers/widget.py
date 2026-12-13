"""/v1/widget/* — public endpoints used by the embeddable chat widget.

CORS here is per widget key, not the console list: WidgetCorsMiddleware answers preflights, and each route marks
the request's origin as allowed only after checking it against the key (request.state.cors_origin). Responses to
origins that were not checked carry no Access-Control-Allow-Origin, so other sites' scripts cannot read them.
"""
from __future__ import annotations

import json
import logging

from fastapi import APIRouter, Depends, Header, Query, Request
from fastapi.responses import JSONResponse, StreamingResponse

from ...core.errors import AppError
from ...services import widget
from ...services.context import AppContext
from ..deps import client_ip, get_ctx
from ..schemas import WidgetChatIn, WidgetFeedbackIn, WidgetSessionIn

log = logging.getLogger("onechat.widget")
router = APIRouter(prefix="/widget", tags=["widget"])


def _allow(request: Request, origin: str) -> None:
    request.state.cors_origin = origin


def _origin(request: Request, ctx: AppContext) -> str | None:
    """The page's origin. Browsers leave out the Origin header on same-origin GET requests, for example when the
    widget runs on OneChat's own landing page; there Sec-Fetch-Site says "same-origin" and the page's origin is ours.
    The key's allow-list still has to contain it."""
    origin = request.headers.get("origin")
    if not origin and request.headers.get("sec-fetch-site") == "same-origin":
        from urllib.parse import urlsplit
        u = urlsplit(ctx.settings.public_base_url)
        origin = f"{u.scheme}://{u.netloc}" if u.scheme and u.netloc else None
    return origin


def _sse(event: dict) -> bytes:
    return f"event: {event['type']}\ndata: {json.dumps(event, ensure_ascii=False, default=str)}\n\n".encode()


@router.get("/config")
async def config(request: Request, key: str = Query(min_length=10, max_length=40), ctx: AppContext = Depends(get_ctx)):
    """Name, colours, texts and UI strings (bn and en) for the widget. Cached for 60 s per workspace."""
    cfg, origin = await widget.get_config(ctx, key, _origin(request, ctx))
    _allow(request, origin)
    return JSONResponse(cfg, headers={"Cache-Control": "private, max-age=60"})


@router.post("/session")
async def session(body: WidgetSessionIn, request: Request, ctx: AppContext = Depends(get_ctx)):
    """Exchange the public key (checked with the page's Origin) for a 15-minute widget token plus the config."""
    out, origin = await widget.start_session(ctx, body.key, _origin(request, ctx), body.visitor, client_ip(request))
    _allow(request, origin)
    return out


@router.post("/chat")
async def chat(body: WidgetChatIn, request: Request, ctx: AppContext = Depends(get_ctx),
               authorization: str | None = Header(default=None)):
    """Server-sent events: meta, status, delta, sources, done (or error). Limits answer inside the stream."""
    caller = widget.caller_from_token(ctx, authorization, _origin(request, ctx))
    _allow(request, caller.origin)
    stream = widget.chat(ctx, caller, question=body.question, conversation_id=body.conversation_id, lang=body.lang,
                         ip=client_ip(request))
    first = await stream.__anext__()          # setup errors become a normal JSON error before streaming starts
    rid = getattr(request.state, "request_id", None)

    async def events():
        yield _sse(first)
        try:
            async for ev in stream:
                yield _sse(ev)
        except AppError as exc:
            yield _sse({"type": "error", "code": exc.code, "message": exc.message, "request_id": rid})
        except Exception:
            log.exception("widget stream failed", extra={"tenant_id": str(caller.tenant_id), "request_id": rid})
            yield _sse({"type": "error", "code": "internal_error", "message": "Something went wrong. Try again.",
                        "request_id": rid})

    return StreamingResponse(events(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})


@router.post("/feedback", status_code=204)
async def feedback(body: WidgetFeedbackIn, request: Request, ctx: AppContext = Depends(get_ctx),
                   authorization: str | None = Header(default=None)):
    """Rate an answer from the widget; only the visitor who owns the conversation can."""
    caller = widget.caller_from_token(ctx, authorization, _origin(request, ctx))
    _allow(request, caller.origin)
    await widget.feedback(ctx, caller, conversation_id=body.conversation_id, message_id=body.message_id,
                          value=body.value, note=body.note)


class WidgetCorsMiddleware:
    """Pure ASGI. For /v1/widget/*: answer OPTIONS preflights for any well-formed origin (a preflight grants nothing;
    the actual request is still checked against the key), and add CORS headers to actual responses only when the
    route confirmed the origin. Everything else passes through to the console CORS middleware."""

    PREFIX = "/v1/widget/"

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or not scope.get("path", "").startswith(self.PREFIX):
            return await self.app(scope, receive, send)
        headers = dict(scope.get("headers") or [])
        origin = headers.get(b"origin", b"").decode("latin-1")
        if scope["method"] == "OPTIONS":
            ok = _well_formed(origin)
            out = [(b"vary", b"Origin"), (b"content-length", b"0")]
            if ok:
                out += [(b"access-control-allow-origin", origin.encode("latin-1")),
                        (b"access-control-allow-methods", b"GET, POST"),
                        (b"access-control-allow-headers", b"Authorization, Content-Type, X-Request-ID"),
                        (b"access-control-max-age", b"600")]
            await send({"type": "http.response.start", "status": 204 if ok else 400, "headers": out})
            await send({"type": "http.response.body", "body": b""})
            return

        async def send_wrapper(message):
            if message["type"] == "http.response.start":
                allowed = (scope.get("state") or {}).get("cors_origin")
                if not allowed and message.get("status") == 401 and _well_formed(origin):
                    allowed = origin          # "session expired" must be readable so the widget can start a new one
                hs = [(k, v) for k, v in (message.get("headers") or []) if not k.lower().startswith(b"access-control-")]
                hs.append((b"vary", b"Origin"))
                if allowed:
                    hs += [(b"access-control-allow-origin", allowed.encode("latin-1")),
                           (b"access-control-expose-headers", b"X-Request-ID, Retry-After")]
                message["headers"] = hs
            await send(message)
        await self.app(scope, receive, send_wrapper)


def _well_formed(origin: str) -> bool:
    from ...core.origins import InvalidOrigin, normalize_origin
    try:
        normalize_origin(origin)
        return True
    except InvalidOrigin:
        return False
