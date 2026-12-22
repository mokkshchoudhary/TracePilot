import time

from fastapi import FastAPI, Request, Response

from tracepilot_api.config import Settings, get_settings
from tracepilot_api.errors import install_error_handlers
from tracepilot_api.metrics import DROPPED, HTTP_DURATION, HTTP_REQUESTS, scrape
from tracepilot_api.routes.alerts import router as alerts_router
from tracepilot_api.routes.analytics import router as analytics_router
from tracepilot_api.routes.datasets import router as datasets_router
from tracepilot_api.routes.health import router as health_router
from tracepilot_api.routes.identity import router as identity_router
from tracepilot_api.routes.ingest_extensions import router as ingest_extensions_router
from tracepilot_api.routes.pricing import router as pricing_router
from tracepilot_api.routes.prompts_experiments import router as prompts_experiments_router
from tracepilot_api.routes.replay_snapshots import router as replay_snapshots_router
from tracepilot_api.routes.runs import label_router as run_labels_router
from tracepilot_api.routes.runs import router as runs_router
from tracepilot_api.routes.traces import router as traces_router


def create_app(settings: Settings | None = None) -> FastAPI:
    chosen = settings or get_settings()
    app = FastAPI(title="TracePilot API", version="0.1.0")
    app.state.settings = chosen
    from tracepilot_api.db import make_session_factory

    app.state.db_session_factory = make_session_factory(chosen)
    install_error_handlers(app)

    @app.middleware("http")
    async def demo_read_only(request: Request, call_next):
        allowed = {"/v1/auth/demo", "/v1/auth/login", "/v1/auth/logout"}
        if chosen.tracepilot_mode == "demo" and request.url.path.startswith("/v1/"):
            if (
                request.method in {"POST", "PUT", "PATCH", "DELETE"}
                and request.url.path not in allowed
            ):
                import json

                payload = json.dumps(
                    {
                        "error": {
                            "code": "demo_read_only",
                            "message": (
                                "The local demo is read-only. "
                                "Synthetic demo data cannot be changed."
                            ),
                            "details": [],
                        }
                    }
                ).encode()
                return Response(payload, status_code=403, media_type="application/json")
            if request.method == "POST" and request.url.path == "/v1/auth/setup":
                import json

                payload = json.dumps(
                    {
                        "error": {
                            "code": "demo_read_only",
                            "message": "First-run setup is disabled in demo mode.",
                            "details": [],
                        }
                    }
                ).encode()
                return Response(payload, status_code=403, media_type="application/json")
        return await call_next(request)

    @app.middleware("http")
    async def collect_http_metrics(request: Request, call_next):
        started = time.perf_counter()
        response = await call_next(request)
        route = getattr(request.scope.get("route"), "path", "unmatched")
        status_class = f"{response.status_code // 100}xx"
        if status_class not in {"2xx", "3xx", "4xx", "5xx"}:
            status_class = "5xx"
        method = (
            request.method
            if request.method in {"GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "HEAD"}
            else "OTHER"
        )
        HTTP_REQUESTS.labels(method, route, status_class).inc()
        HTTP_DURATION.labels(method, route).observe(time.perf_counter() - started)
        return response

    if chosen.metrics_enabled:

        @app.get("/metrics", include_in_schema=False)
        def metrics():
            return Response(
                scrape(app.state.db_session_factory, chosen),
                media_type="text/plain; version=0.0.4; charset=utf-8",
            )

    class BodyLimitMiddleware:
        def __init__(self, inner):
            self.inner = inner

        async def __call__(self, scope, receive, send):
            if (
                scope["type"] != "http"
                or scope["method"] not in {"POST", "PUT", "PATCH"}
                or not scope["path"].startswith("/v1")
            ):
                await self.inner(scope, receive, send)
                return
            headers = {k.lower(): v for k, v in scope.get("headers", [])}
            length = headers.get(b"content-length", b"").decode("latin1")
            if scope["path"] == "/v1/traces/batch":
                limit = 1024 * 1024
            elif scope["path"] == "/v1/otlp/v1/traces":
                limit = 8 * 1024 * 1024
            else:
                limit = (
                    5 * 1024 * 1024 if scope["path"].endswith("/import") else chosen.max_body_bytes
                )
            if length.isdigit() and int(length) > limit:
                await self._too_large(send)
                return
            chunks, total, more = [], 0, True
            while more:
                message = await receive()
                chunk = message.get("body", b"")
                total += len(chunk)
                if total > limit:
                    await self._too_large(send)
                    return
                chunks.append(chunk)
                more = message.get("more_body", False)
            body = b"".join(chunks)
            delivered = False

            async def replay():
                nonlocal delivered
                if not delivered:
                    delivered = True
                    return {"type": "http.request", "body": body, "more_body": False}
                return {"type": "http.request", "body": b"", "more_body": False}

            await self.inner(scope, replay, send)

        @staticmethod
        async def _too_large(send):
            DROPPED.labels("body_too_large").inc()
            import json

            body = json.dumps(
                {
                    "error": {
                        "code": "payload_too_large",
                        "message": "Request body exceeds the allowed size.",
                        "details": [],
                    }
                }
            ).encode()
            await send(
                {
                    "type": "http.response.start",
                    "status": 413,
                    "headers": [
                        (b"content-type", b"application/json"),
                        (b"content-length", str(len(body)).encode()),
                    ],
                }
            )
            await send({"type": "http.response.body", "body": body})

    app.add_middleware(BodyLimitMiddleware)

    app.include_router(health_router)
    app.include_router(traces_router)
    app.include_router(ingest_extensions_router)
    app.include_router(identity_router)
    app.include_router(analytics_router)
    app.include_router(alerts_router)
    app.include_router(pricing_router)
    app.include_router(datasets_router)
    app.include_router(runs_router)
    app.include_router(prompts_experiments_router)
    app.include_router(run_labels_router)
    app.include_router(replay_snapshots_router)
    return app


app = create_app()
