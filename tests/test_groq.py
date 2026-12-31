"""Contract tests with a fake transport. No live provider or credentials."""

import json

import httpx
import pytest

from canarycrosscheck import planner
from canarycrosscheck.lab import simulate
from canarycrosscheck.workflow import build_graph, initial


def call(name, arguments="{}"):
    return {"function": {"name": name, "arguments": arguments}, "type": "function"}


def complete(calls):
    return httpx.Response(200, json={"choices": [{"message": {"tool_calls": calls}}]})


def run_with(handler, monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "dummy-test-value")
    window = simulate("C", 42)
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        graph = build_graph(window, choose=lambda s, a: planner.choose(s, a, client))
        return graph.invoke(initial("test", window, mode="groq"))


def test_tool_call_loop(monkeypatch):
    sequence = ["trace_errors", "replay_pairs", "check_timeouts"]

    def handler(request):
        payload = json.loads(request.content)
        seen = json.loads(payload["messages"][1]["content"])
        assert set(seen) == {"rates", "remaining", "costs", "observations"}
        assert set(seen["observations"]) == set(sequence[: len(seen["observations"])])
        assert payload["tool_choice"] == "required"
        schemas = {t["function"]["name"] for t in payload["tools"]}
        assert not schemas.intersection({"commit", "approve", "reject"})
        name = sequence[len(seen["observations"])]
        assert name in schemas
        return complete([call(name)])

    result = run_with(handler, monkeypatch)
    assert [s["tool"] for s in result["steps"]] == sequence
    assert result["finding"]["code"] == "release"
    assert all(s["source"] == "groq" for s in result["steps"])
    assert "dummy-test-value" not in str(result)


@pytest.mark.parametrize(
    "calls",
    [
        [],
        [call("commit")],
        [call("trace_errors", '{"x": 1}')],
        [call("trace_errors", "broken")],
        [call("trace_errors"), call("replay_pairs")],
    ],
)
def test_invalid_calls_retry_once_then_switch_to_local(calls, monkeypatch):
    attempts = []

    def handler(request):
        attempts.append(1)
        return complete(calls)

    r = run_with(handler, monkeypatch)
    assert len(attempts) == 2
    assert r["steps"][0]["fallback"] and r["finding"]["code"] == "release"


def test_timeout_is_visible(monkeypatch):
    def handler(request):
        raise httpx.ReadTimeout("external service unavailable", request=request)

    r = run_with(handler, monkeypatch)
    assert r["steps"][0]["source"] == "local"
    assert "fallback" in r["steps"][0]


def test_rate_limit_is_safe_to_export(monkeypatch):
    def handler(request):
        return httpx.Response(429, text="private provider response", request=request)

    r = run_with(handler, monkeypatch)
    assert r["steps"][0]["provider_issue"] == "rate_limit"
    assert "private provider response" not in str(r)
