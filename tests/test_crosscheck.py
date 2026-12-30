from itertools import product

import httpx
import pytest
from fastapi.testclient import TestClient
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from canarycrosscheck.api import create_app
from canarycrosscheck.checkout import create_app as checkout
from canarycrosscheck.lab import BUILDS, CHALLENGE, FLOWS, OUTCOMES, simulate
from canarycrosscheck.planner import TABLE
from canarycrosscheck.service import Service
from canarycrosscheck.telemetry import Telemetry
from canarycrosscheck.workflow import build_graph, initial
from scripts.capture import delta, snapshot
from scripts.compare import CASES, compare
from scripts.orders import replay


@pytest.mark.parametrize("sample", CHALLENGE)
def test_held_out_mechanisms(sample):
    assert set(CHALLENGE).isdisjoint(row["family"] for row in TABLE)
    window = simulate(sample, 42)
    state = build_graph(window).invoke(initial("probe", window, 4))
    assert state["finding"]["code"] == CASES[sample]
    results = {s["tool"]: s["result"] for s in state["steps"]}
    if sample in "IL":
        assert results["replay_pairs"]["new_declines"] == results["replay_pairs"]["lost"] > 0
        assert not any(e.result == "error" for e in window.events)
    if sample in "JL":
        assert len(results["check_timeouts"]["shared_minutes"]) == 1
    if sample == "K":
        assert results["check_timeouts"]["uneven_minutes"]
        assert not state["finding"]["action"]


def test_comparison_is_stateless(tmp_path):
    with TestClient(create_app(tmp_path)) as c:
        first = c.post("/api/runs", json={"sample": "I", "budget": 4}).json()
        response = c.post(f"/api/runs/{first['run_id']}/compare", json={})
        local, fixed = response.json()
        assert local["title"] == "Release regression" and local["spent"] == 4
        assert fixed["title"] == "More evidence needed" and fixed["spent"] == 3
        assert len(c.get("/api/runs").json()) == 1
        assert c.get("/api/runs/" + first["run_id"]).json() == first
        assert c.post("/api/runs/unknown/compare", json={}).status_code == 404


def test_memory_requires_compatible_reviewed_evidence(tmp_path):
    s = Service(tmp_path)
    rejected = s.start("I", 42, 4, "local")
    s.decide(rejected["run_id"], "reject")
    accepted = s.start("I", 42, 4, "local")
    assert not accepted["related"]
    s.decide(accepted["run_id"], "approve")
    next_run = Service(tmp_path).start("I", 43, 4, "local")
    assert next_run["status"] == "pending"
    assert [m["run_id"] for m in next_run["related"]] == [accepted["run_id"]]
    assert s.decide(next_run["run_id"], "reject")["related"] == next_run["related"]
    assert not s.start("L", 42, 4, "local")["related"]
    assert not s.start("B", 42, 4, "local")["related"]
    assert not s.start("G", 42, 4, "local")["related"]


def test_public_compare_and_session_boundary(monkeypatch):
    monkeypatch.setenv("CANARY_PUBLIC_HOST", "example.org")
    app = create_app()
    with (
        TestClient(app, base_url="https://example.org") as a,
        TestClient(app, base_url="https://example.org") as b,
    ):
        a.get("/api/runs")
        b.get("/api/runs")
        run = a.post("/api/runs", json={"sample": "I", "budget": 4}).json()
        url = "/api/runs/" + run["run_id"]
        assert a.get("/metrics").status_code == 404
        assert "trace_id" not in run
        assert a.post(url + "/compare", json={}).status_code == 200
        assert b.post(url + "/compare", json={}).status_code == 404
        a.post(url + "/decision", json={"choice": "approve"}).raise_for_status()
        assert not b.post("/api/runs", json={"sample": "I", "budget": 4}).json()["related"]
        assert a.post("/api/runs", json={"sample": "I", "budget": 4}).json()["related"]


def test_local_instrumentation(tmp_path, monkeypatch):
    monkeypatch.setenv("OTEL_TRACES_SAMPLER", "always_on")
    exporter = InMemorySpanExporter()
    obs = Telemetry(exporter)
    try:
        run = Service(tmp_path, obs).start("I", 42, 4, "local")
        assert obs.provider.force_flush()
        spans = exporter.get_finished_spans()
        assert {s.name for s in spans} == {
            "investigate",
            "probe.check_timeouts",
            "probe.replay_pairs",
        }
        assert {format(s.context.trace_id, "032x") for s in spans} == {run["trace_id"]}
        assert run["run_id"] not in str([s.attributes for s in spans])
    finally:
        obs.provider.shutdown()
    with TestClient(create_app(tmp_path)) as c:
        r = c.post("/api/runs", json={"sample": "B", "mode": "fixed"}).json()
        body = c.get("/metrics").text
        assert 'crosscheck_investigations_total{finding="release",planner="fixed"} 1.0' in body
        assert r["run_id"] not in body and "crosscheck_tool_seconds_count" in body


@pytest.mark.parametrize("build,expected", [("stable", "ok"), ("canary", "error")])
def test_instrumented_handlers(monkeypatch, build, expected):
    monkeypatch.setenv("CHECKOUT_BUILD", build)
    with TestClient(checkout()) as client:
        r = client.post("/attempt", json={"flow": "guest", "promo": "IN-7", "gateway": "ok"})
        assert r.json() == {"result": expected}
        assert (
            f'checkout_attempts_total{{build="{build}",flow="guest",result="{expected}"}} 1.0'
            in client.get("/metrics").text
        )


def test_counter_capture_is_bounded_and_rejects_resets():
    def query(points, timestamp):
        def respond(request):
            assert request.url.path == "/api/v1/query"
            result = []
            for build in BUILDS:
                result.append(
                    {
                        "metric": {"__name__": "checkout_start_seconds", "build": build},
                        "value": [timestamp, "1"],
                    }
                )
            for b, f, r in product(BUILDS, FLOWS, OUTCOMES):
                value = points if r == "ok" else 0
                result.append(
                    {
                        "metric": {
                            "__name__": "checkout_attempts_total",
                            "build": b,
                            "flow": f,
                            "result": r,
                        },
                        "value": [timestamp, str(value)],
                    }
                )
            return httpx.Response(
                200, json={"status": "success", "data": {"resultType": "vector", "result": result}}
            )

        with httpx.Client(base_url="http://test", transport=httpx.MockTransport(respond)) as client:
            return snapshot(client)

    a, b = query(3, 20), query(8, 80)
    assert len(delta(a, b, 1)) == 20
    with pytest.raises(ValueError):
        delta(a, b, 1, remaining=19)
    with pytest.raises(ValueError):
        delta(a, query(2, 50), 1)
    b.starts["canary"] += 1
    with pytest.raises(ValueError):
        delta(a, b, 1)


def test_benchmark_rejects_fallback():
    def bad(state, available):
        return {"source": "local", "tool": next(iter(available)), "fallback": "bad call"}

    with pytest.raises(RuntimeError, match="fallback"):
        list(compare(1, [4], {"qwen": bad}, 3000))


def test_sweep_reproduces_fixed_graph():
    from canarycrosscheck.probes import make_tools

    w = simulate("I", 42)
    s = initial("t", w, 4, "fixed")
    r = build_graph(w).invoke(s)
    results = {name: t.invoke({}) for name, t in make_tools(w).items()}
    code, cost = replay(
        s["overview"], results, ["trace_errors", "check_timeouts", "match_flows", "replay_pairs"], 4
    )
    assert (code, cost) == (r["finding"]["code"], r["spent"])
