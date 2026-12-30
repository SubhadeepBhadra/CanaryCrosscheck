"""Single-worker, local-only instrumentation. No event payloads or run identifiers."""

import os
from contextlib import contextmanager
from time import perf_counter

from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from prometheus_client import CollectorRegistry, Counter, Histogram


class Telemetry:
    def __init__(self, exporter=None):
        self.registry = CollectorRegistry()
        self.runs = Counter(
            "crosscheck_investigations",
            "Completed diagnoses",
            ["planner", "finding"],
            registry=self.registry,
        )
        self.tools = Histogram(
            "crosscheck_tool_seconds", "Probe execution latency", ["tool"], registry=self.registry
        )
        self.credits = Counter(
            "crosscheck_credits", "Investigation credits spent", ["planner"], registry=self.registry
        )
        self.provider = TracerProvider(
            resource=Resource.create({"service.name": "canary-crosscheck"}), shutdown_on_exit=False
        )
        endpoint = os.getenv("OTEL_EXPORTER_OTLP_TRACES_ENDPOINT")
        if exporter is None and endpoint:
            from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter

            exporter = OTLPSpanExporter(endpoint=endpoint, timeout=3)
        if exporter is not None:
            self.provider.add_span_processor(
                BatchSpanProcessor(exporter, schedule_delay_millis=500)
            )
        self.tracer = self.provider.get_tracer("crosscheck")

    @contextmanager
    def investigation(self, mode, budget):
        with self.tracer.start_as_current_span(
            "investigate", attributes={"planner": mode, "budget": budget}
        ) as span:
            yield span

    def finish(self, span, state):
        mode = state["mode"]
        code = state["finding"]["code"]
        self.runs.labels(mode, code).inc()
        self.credits.labels(mode).inc(state["spent"])
        span.set_attributes(
            {"finding": code, "spent": state["spent"], "related": len(state.get("related", []))}
        )

    def run_tool(self, tool, name, cost):
        with self.tracer.start_as_current_span("probe." + name, attributes={"cost": cost}) as span:
            start = perf_counter()
            try:
                result = tool.invoke({})
                span.set_attribute("signal", result["signal"])
                return result
            finally:
                self.tools.labels(name).observe(perf_counter() - start)
