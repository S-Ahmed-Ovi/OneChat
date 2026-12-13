"""FastAPI application factory."""
from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from .. import __version__
from ..core import metrics
from ..core.config import Settings, get_settings
from ..core.errors import AppError, RateLimited
from ..core.ids import request_id as new_request_id
from ..core.logging import configure_logging

log = logging.getLogger("onechat.api")


def _envelope(request: Request, code: str, message: str, status: int, details: Any = None, headers: dict | None = None):
    rid = getattr(request.state, "request_id", None)
    return JSONResponse(status_code=status, headers={**(headers or {}), **({"X-Request-ID": rid} if rid else {})},
                        content={"error": {"code": code, "message": message, "request_id": rid, "details": details or {}}})


def route_template(scope) -> str:
    """The matched route's path template (/v1/tenants/{tenant_id}/documents), never the raw path (label cardinality)."""
    app = scope.get("app")
    if app is None:
        return "unmatched"
    from starlette.routing import Match
    for route in getattr(app, "routes", []):
        match, _ = route.matches(scope)
        if match == Match.FULL:
            return getattr(route, "path", "unmatched")
    return "unmatched"


class RequestContextMiddleware:
    """Assigns a request id, adds security headers, records metrics and logs one line per request.
    Pure ASGI (streaming-safe): duration is measured to the response headers."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        incoming = dict(scope.get("headers") or []).get(b"x-request-id", b"").decode()[:64]
        rid = incoming if incoming.replace("-", "").isalnum() and incoming else new_request_id()
        scope.setdefault("state", {})["request_id"] = rid
        t0 = time.perf_counter()
        status = {"code": 500}

        async def send_wrapper(message):
            if message["type"] == "http.response.start":
                status["code"] = message["status"]
                headers = list(message.get("headers") or [])
                headers += [(b"x-request-id", rid.encode()), (b"x-content-type-options", b"nosniff"),
                            (b"referrer-policy", b"no-referrer"), (b"x-frame-options", b"DENY")]
                if not any(k.lower() == b"cache-control" for k, _ in headers):
                    headers.append((b"cache-control", b"no-store"))
                message["headers"] = headers
                elapsed = time.perf_counter() - t0
                route = route_template(scope)
                if route not in ("/metrics", "/healthz"):
                    metrics.HTTP_REQUESTS.inc(scope["method"], route, f"{message['status'] // 100}xx")
                    metrics.HTTP_SECONDS.observe(elapsed, route)
                    access_log.info("request", extra={"request_id": rid, "method": scope["method"], "route": route,
                                                      "status": message["status"], "ms": int(elapsed * 1000)})
            await send(message)
        try:
            await self.app(scope, receive, send_wrapper)
        except Exception:
            metrics.HTTP_REQUESTS.inc(scope["method"], route_template(scope), "5xx")
            raise


access_log = logging.getLogger("onechat.access")


def create_app(settings: Settings | None = None, ctx: Any = None) -> FastAPI:
    """`ctx` may be injected (tests); otherwise it is built from settings in the lifespan."""
    settings = settings or get_settings()
    configure_logging(settings)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        from ..services.context import build_context, close_context
        from ..worker.dispatch import make_enqueue
        own = ctx is None
        app.state.ctx = ctx or await build_context(settings)
        if app.state.ctx.enqueue is None:
            app.state.ctx.enqueue = make_enqueue(app.state.ctx)
        flusher = asyncio.create_task(metrics.flush_forever(app.state.ctx.redis)) if app.state.ctx.redis is not None else None
        try:
            yield
        finally:
            if flusher is not None:
                flusher.cancel()
                with contextlib.suppress(Exception):
                    await metrics.REGISTRY.flush(app.state.ctx.redis)
            if own:
                await close_context(app.state.ctx)

    app = FastAPI(title="OneChat API", version=__version__, lifespan=lifespan, docs_url="/v1/docs",
                  openapi_url="/v1/openapi.json", redoc_url=None)

    @app.exception_handler(AppError)
    async def _app_error(request: Request, exc: AppError):
        headers = {"Retry-After": str(exc.retry_after_s)} if isinstance(exc, RateLimited) else None
        return _envelope(request, exc.code, exc.message, exc.status_code, exc.details, headers)

    @app.exception_handler(RequestValidationError)
    async def _validation(request: Request, exc: RequestValidationError):
        fields = [{"field": ".".join(str(p) for p in e.get("loc", [])[1:]), "problem": e.get("msg", "")} for e in exc.errors()]
        return _envelope(request, "validation_failed", "Some fields are not valid.", 422, {"fields": fields})

    @app.exception_handler(StarletteHTTPException)
    async def _http(request: Request, exc: StarletteHTTPException):
        code = {404: "not_found", 405: "method_not_allowed"}.get(exc.status_code, "http_error")
        message = {404: "Not found.", 405: "Method not allowed."}.get(exc.status_code, "Request failed.")
        return _envelope(request, code, message, exc.status_code)

    @app.exception_handler(Exception)
    async def _unhandled(request: Request, exc: Exception):
        log.exception("unhandled error", extra={"request_id": getattr(request.state, "request_id", None)})
        return _envelope(request, "internal_error", "Something went wrong on our side. Try again.", 500)

    app.add_middleware(CORSMiddleware, allow_origins=settings.console_origin_list, allow_credentials=True,
                       allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
                       allow_headers=["Authorization", "Content-Type", "X-Requested-With", "X-Request-ID"],
                       expose_headers=["X-Request-ID", "Retry-After"], max_age=600)
    from .routers.widget import WidgetCorsMiddleware
    app.add_middleware(WidgetCorsMiddleware)     # outside the console CORS: owns /v1/widget/* entirely
    app.add_middleware(RequestContextMiddleware)

    from .routers import auth, console, ingest, knowledge, platform, system, tenant, widget
    app.include_router(system.router)
    app.include_router(auth.router, prefix="/v1")
    app.include_router(tenant.router, prefix="/v1")
    app.include_router(knowledge.router, prefix="/v1")
    app.include_router(ingest.router, prefix="/v1")
    app.include_router(platform.router, prefix="/v1")
    app.include_router(console.router, prefix="/v1")
    app.include_router(widget.router, prefix="/v1")
    return app
