"""Loopback checkout fixture for the Kubernetes lab. No real transactions."""

import os
import time
from typing import Literal

from fastapi import FastAPI, Response
from prometheus_client import (
    CONTENT_TYPE_LATEST,
    CollectorRegistry,
    Counter,
    Gauge,
    generate_latest,
)
from pydantic import BaseModel, ConfigDict

from .lab import FLOWS, OUTCOMES, Order, candidate, stable


class Attempt(BaseModel):
    model_config = ConfigDict(extra="forbid")
    flow: Literal["guest", "saved"]
    promo: Literal["17", "IN-7"]
    gateway: Literal["ok", "declined", "timeout"]


def create_app():
    build = os.environ["CHECKOUT_BUILD"]
    handler = {"stable": stable, "canary": candidate}[build]
    app = FastAPI(openapi_url=None)
    registry = CollectorRegistry()
    Gauge("checkout_start_seconds", "Process start", ["build"], registry=registry).labels(
        build
    ).set(time.time())
    attempts = Counter(
        "checkout_attempts", "Completed checkouts", ["build", "flow", "result"], registry=registry
    )
    for flow in FLOWS:
        for outcome in OUTCOMES:
            attempts.labels(build, flow, outcome)

    @app.get("/metrics")
    def scrape():
        return Response(generate_latest(registry), media_type=CONTENT_TYPE_LATEST)

    @app.post("/attempt")
    def attempt(body: Attempt):
        outcome = handler(Order(**body.model_dump()))
        attempts.labels(build, body.flow, outcome).inc()
        return {"result": outcome}

    return app
