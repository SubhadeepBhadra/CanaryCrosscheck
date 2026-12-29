"""Local, single-user HTTP interface."""

import csv
import os
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .lab import CASES, as_csv
from .service import Conflict, Service

WEB = Path(__file__).with_name("web")


class Run(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    sample: str = "A"
    seed: int = Field(default=42, ge=0, le=999999)
    budget: int = Field(default=6, ge=1, le=6)
    mode: Literal["local", "groq"] = "local"
    csv_text: str | None = Field(default=None, max_length=900_000)


class Decision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    choice: Literal["approve", "reject"]


def create_app(directory=None):
    app = FastAPI(title="CanaryScope", version="1.0.0")
    service = Service(directory or os.getenv("CANARY_DATA", "data"))
    app.add_middleware(
        TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1", "testserver"]
    )
    app.mount("/assets", StaticFiles(directory=WEB), name="assets")

    @app.middleware("http")
    async def local_posts(request: Request, call_next):
        if request.method == "POST":
            origin = request.headers.get("origin")
            if origin and origin != str(request.base_url).rstrip("/"):
                return JSONResponse({"detail": "Cross-origin writes disabled."}, status_code=403)
            if request.headers.get("content-type", "").split(";")[0] != "application/json":
                return JSONResponse({"detail": "Send JSON."}, status_code=415)
            size = request.headers.get("content-length", "")
            if not size.isdecimal() or len(size) > 8 or int(size) > 1_100_000:
                return JSONResponse({"detail": "Body too large or missing size."}, status_code=413)
        return await call_next(request)

    @app.get("/", include_in_schema=False)
    def home():
        return FileResponse(WEB / "index.html")

    @app.get("/api/config")
    def settings():
        return {
            "samples": {k: v.name for k, v in CASES.items()},
            "groq": bool(os.environ.get("GROQ_API_KEY")),
        }

    @app.get("/api/runs")
    def history():
        return service.history()

    @app.post("/api/runs", status_code=201)
    def start(body: Run):
        if body.sample not in CASES and body.csv_text is None:
            raise HTTPException(422, "Unknown sample.")
        if body.mode == "groq" and not os.environ.get("GROQ_API_KEY"):
            raise HTTPException(422, "Set GROQ_API_KEY before starting the server.")
        try:
            return service.start(**body.model_dump())
        except (ValueError, csv.Error) as exc:
            raise HTTPException(422, str(exc)) from exc

    @app.get("/api/runs/{run_id}")
    def read(run_id: str):
        try:
            return service.get(run_id)
        except KeyError as exc:
            raise HTTPException(404, "Run not found.") from exc

    @app.post("/api/runs/{run_id}/decision")
    def decide(run_id: str, body: Decision):
        try:
            return service.decide(run_id, body.choice)
        except KeyError as exc:
            raise HTTPException(404, "Run not found.") from exc
        except Conflict as exc:
            raise HTTPException(409, str(exc)) from exc

    @app.get("/api/runs/{run_id}/events")
    def events(run_id: str):
        try:
            return Response(
                as_csv(service.window(run_id)),
                media_type="text/csv",
                headers={"Content-Disposition": 'attachment; filename="events.csv"'},
            )
        except KeyError as exc:
            raise HTTPException(404, "Run not found.") from exc

    return app
