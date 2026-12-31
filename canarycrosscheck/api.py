"""Local lab and isolated, synthetic-only public demo."""

import csv
import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from pydantic import BaseModel, ConfigDict, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .demo import DemoPool
from .lab import CASES, as_csv
from .service import Conflict, GroqLimitExceeded, Service
from .telemetry import Telemetry

WEB = Path(__file__).with_name("web")


class Run(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    sample: str = "A"
    seed: int = Field(default=42, ge=0, le=999999)
    budget: int = Field(default=6, ge=1, le=6)
    mode: Literal["local", "fixed", "groq", "bandit"] = "local"
    recover: bool = False
    confirm: bool = False
    csv_text: str | None = Field(default=None, max_length=900_000)


class Evidence(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    revision: int = Field(ge=0, le=1)
    csv_text: str | None = Field(default=None, max_length=900_000)


class Decision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    choice: Literal["approve", "reject"]


def create_app(directory=None):
    host = os.getenv("RENDER_EXTERNAL_HOSTNAME") or os.getenv("CANARY_PUBLIC_HOST")
    if os.getenv("RENDER") == "true" and not host:
        raise RuntimeError("Render needs an external hostname for the public demo.")
    metrics = None if host else Telemetry()

    @asynccontextmanager
    async def lifespan(app):
        try:
            yield
        finally:
            if metrics:
                metrics.provider.shutdown()

    app = FastAPI(
        title="CanaryCrosscheck",
        version="3.1.0",
        lifespan=lifespan,
        openapi_url=None if host else "/openapi.json",
    )
    if host:
        provide = DemoPool().request_service
    else:
        local = Service(directory or os.getenv("CANARY_DATA", "data"), metrics)

        @app.get("/metrics", include_in_schema=False)
        def scrape():
            return Response(generate_latest(metrics.registry), media_type=CONTENT_TYPE_LATEST)

        def provide():
            return local

    app.add_middleware(
        TrustedHostMiddleware,
        allowed_hosts=[host.split(":")[0]] if host else ["localhost", "127.0.0.1", "testserver"],
    )
    app.mount("/assets", StaticFiles(directory=WEB), name="assets")

    @app.middleware("http")
    async def request_policy(request: Request, call_next):
        if request.method == "POST":
            origin = request.headers.get("origin")
            # Compare with the configured external URL, even behind Render's TLS proxy.
            expected = f"https://{host}" if host else str(request.base_url).rstrip("/")
            if origin and origin != expected:
                return JSONResponse({"detail": "Cross-origin writes disabled."}, status_code=403)
            if request.headers.get("content-type", "").split(";")[0] != "application/json":
                return JSONResponse({"detail": "Send JSON."}, status_code=415)
            size = request.headers.get("content-length", "")
            if not size.isdecimal() or len(size) > 8 or int(size) > (2048 if host else 1_100_000):
                return JSONResponse({"detail": "Body too large or missing size."}, status_code=413)
        response = await call_next(request)
        if host:
            response.headers["Cache-Control"] = "private, no-store"
            response.headers["X-Content-Type-Options"] = "nosniff"
            response.headers["Content-Security-Policy"] = (
                "default-src 'self'; style-src 'self' 'unsafe-inline'; object-src 'none'; "
                "base-uri 'none'; frame-ancestors 'none'; form-action 'self'"
            )
        return response

    @app.get("/healthz", include_in_schema=False)
    def health():
        return {"status": "ok"}

    @app.get("/", include_in_schema=False)
    def home():
        return FileResponse(WEB / "index.html")

    @app.get("/api/config")
    def settings():
        return {
            "samples": {k: v.name for k, v in CASES.items()},
            "groq": bool(os.environ.get("GROQ_API_KEY")),
            "demo": bool(host),
        }

    @app.get("/api/runs")
    def history(service: Service = Depends(provide)):
        return service.history()

    @app.post("/api/runs", status_code=201)
    def start(body: Run, service: Service = Depends(provide)):
        if host and body.csv_text is not None:
            raise HTTPException(
                403,
                "The public demo supports only built-in scenarios.",
            )
        if body.sample not in CASES and body.csv_text is None:
            raise HTTPException(422, "Unknown sample.")
        if body.mode == "groq" and not os.environ.get("GROQ_API_KEY"):
            raise HTTPException(422, "Set GROQ_API_KEY before starting the server.")
        try:
            return service.start(**body.model_dump(), public_demo=bool(host))
        except GroqLimitExceeded as exc:
            raise HTTPException(429, str(exc)) from exc
        except (ValueError, csv.Error) as exc:
            raise HTTPException(422, str(exc)) from exc

    if not host:

        @app.post("/api/runs/{run_id}/evidence")
        def evidence(run_id: str, body: Evidence, service: Service = Depends(provide)):
            try:
                return service.advance(run_id, body.revision, body.csv_text)
            except KeyError as exc:
                raise HTTPException(404, "Run not found.") from exc
            except Conflict as exc:
                raise HTTPException(409, str(exc)) from exc
            except (ValueError, csv.Error) as exc:
                raise HTTPException(422, str(exc)) from exc

    @app.get("/api/runs/{run_id}")
    def read(run_id: str, service: Service = Depends(provide)):
        try:
            return service.get(run_id)
        except KeyError as exc:
            raise HTTPException(404, "Run not found.") from exc

    @app.post("/api/runs/{run_id}/compare")
    def compare(run_id: str, learned: bool = False, service: Service = Depends(provide)):
        try:
            return service.compare(run_id, learned)
        except KeyError as exc:
            raise HTTPException(404, "Run not found.") from exc

    @app.post("/api/runs/{run_id}/decision")
    def decide(run_id: str, body: Decision, service: Service = Depends(provide)):
        try:
            return service.decide(run_id, body.choice)
        except KeyError as exc:
            raise HTTPException(404, "Run not found.") from exc
        except Conflict as exc:
            raise HTTPException(409, str(exc)) from exc

    @app.get("/api/runs/{run_id}/events")
    def events(run_id: str, service: Service = Depends(provide)):
        try:
            return Response(
                as_csv(service.window(run_id)),
                media_type="text/csv",
                headers={"Content-Disposition": 'attachment; filename="events.csv"'},
            )
        except KeyError as exc:
            raise HTTPException(404, "Run not found.") from exc

    return app
