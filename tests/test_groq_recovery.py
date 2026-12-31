"""Reproduce the second-step failure in case I with synthetic Groq responses only."""

import json
from copy import deepcopy

import httpx
import pytest

from canarycrosscheck import planner
from canarycrosscheck.groq_selection import DEFAULT_MODEL
from canarycrosscheck.lab import simulate
from canarycrosscheck.workflow import build_graph, initial
from scripts.handoff import sanitize, summarize


def function(name, args="{}"):
    return {"type": "function", "function": {"name": name, "arguments": args}}


def message(**fields):
    return httpx.Response(200, json={"choices": [{"message": fields}]})


def calls(*values):
    return message(tool_calls=list(values))


def choice(name):
    return message(content=json.dumps({"tool": name}))


def exercise(monkeypatch, responses, model=DEFAULT_MODEL):
    monkeypatch.setenv("GROQ_API_KEY", "test-key")
    monkeypatch.setenv("GROQ_MODEL", model)
    sent = []
    replies = iter(responses)

    def respond(request):
        body = json.loads(request.content)
        assert request.headers["Authorization"] == "Bearer test-key"
        assert "test-key" not in str(body)
        assert "private-reply" not in str(body)
        assert body["model"] == model
        sent.append(body)
        return next(replies)

    window = simulate("I", 42)
    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        graph = build_graph(window, choose=lambda s, a: planner.choose(s, a, client))
        state = graph.invoke(initial("test", window, budget=6, mode="groq"))
    assert "private-reply" not in str(state)
    report = summarize({**state, "sample": "I", "seed": 42})
    assert sanitize(report) == report
    return sent, state, report


@pytest.mark.parametrize(
    ("broken", "issue"),
    [
        (message(content="private-reply"), "missing_tool_call"),
        (calls(), "missing_tool_call"),
        (
            message(function_call={"name": "commit"}, tool_calls=[function("match_flows")]),
            "malformed_tool_call",
        ),
        (calls(function("trace_errors"), function("replay_pairs")), "multiple_tool_calls"),
        (calls(function("check_timeouts")), "unavailable_tool"),
        (calls(function("approve")), "unavailable_tool"),
        (calls({"type": "function", "function": {"name": "trace_errors"}}), "missing_arguments"),
        (calls(function("trace_errors", "private-reply")), "malformed_arguments"),
        (calls(function("trace_errors", "null")), "malformed_arguments"),
        (calls(function("trace_errors", '{"x":"private-reply"}')), "unexpected_arguments"),
        (
            calls({"type": "server_tool", "function": {"name": "trace_errors", "arguments": "{}"}}),
            "malformed_tool_call",
        ),
        (httpx.Response(200, text="private-reply"), "invalid_response"),
        (
            httpx.Response(200, json={"choices": [{"finish_reason": "length", "message": {}}]}),
            "truncated_response",
        ),
        (
            httpx.Response(
                400,
                json={"error": {"code": "tool_use_failed", "failed_generation": "private-reply"}},
            ),
            "tool_use_failed",
        ),
    ],
)
def test_second_step_recovers_without_executing_rejected_tool(monkeypatch, broken, issue):
    sent, state, report = exercise(
        monkeypatch, [calls(function("check_timeouts")), broken, choice("replay_pairs")]
    )
    assert len(sent) == report["planner_requests"] == 3
    assert report["retries"] == 1 and report["groq_selections"] == 2
    first, second, retry = sent
    for req in (first, second):
        assert req["parallel_tool_calls"] is False and req["tool_choice"] == "required"
        assert "response_format" not in req
        for spec in req["tools"]:
            assert spec["function"]["parameters"] == {
                "type": "object",
                "properties": {},
                "additionalProperties": False,
            }
    assert not set(retry).intersection({"tools", "tool_choice", "parallel_tool_calls"})
    assert retry["messages"][1] == second["messages"][1]
    assert issue in retry["messages"][0]["content"]
    definition = retry["response_format"]["json_schema"]
    assert definition["strict"] is True
    schema = definition["schema"]
    assert schema["required"] == ["tool"] and schema["additionalProperties"] is False
    assert set(schema["properties"]["tool"]["enum"]) == {
        "trace_errors",
        "replay_pairs",
        "match_flows",
    }
    assert [s["tool"] for s in state["steps"]] == ["check_timeouts", "replay_pairs"]
    assert state["spent"] == 4 and state["steps"][1]["result"]["lost"] == 633
    assert report["checks"][1]["attempts"] == [
        {"method": "tool_call", "outcome": issue},
        {"method": "schema_choice", "outcome": "accepted"},
    ]
    assert report["all_steps_groq"] and not any(r["fallback"] for r in report["checks"])
    assert report["finding"] == "release" and report["review"] == "pending"
    assert "receipt" not in state


@pytest.mark.parametrize(
    "bad_retry",
    [
        choice("check_timeouts"),
        choice("commit"),
        message(content='{"tool":"replay_pairs","extra":"private-reply"}'),
        message(content='{"tool":"commit","tool":"replay_pairs"}'),
        message(content='{"tool":["replay_pairs"]}'),
        message(content='{"tool":"replay_pairs"}', tool_calls=[function("trace_errors")]),
        message(content="private-reply"),
        calls(function("replay_pairs")),
    ],
)
def test_bad_retry_is_never_trusted_or_repeated(monkeypatch, bad_retry):
    sent, result, report = exercise(
        monkeypatch, [calls(function("check_timeouts")), calls(function("commit")), bad_retry]
    )
    assert len(sent) == 3 and report["retries"] == 1 and not report["all_steps_groq"]
    assert [s["source"] for s in result["steps"]] == ["groq", "local", "local", "local"]
    assert report["checks"][1]["fallback"]
    assert report["checks"][1]["provider_issue"] in {"invalid_schema_choice", "unavailable_tool"}
    assert report["groq_selections"] == 1 and result["spent"] == 6
    assert result["status"] == "pending" and result["finding"]["code"] == "release"


@pytest.mark.parametrize(
    ("failure", "category"),
    [
        (httpx.Response(401), "key_rejected"),
        (httpx.Response(403), "access_denied"),
        (httpx.Response(404), "model_unavailable"),
        (httpx.Response(429), "rate_limit"),
        (httpx.Response(400, text="bad request"), "bad_request"),
        (httpx.Response(503), "provider_error"),
        (message(refusal="private-reply"), "refused"),
    ],
)
def test_non_repairable_stops_provider_requests(monkeypatch, failure, category):
    sent, _, report = exercise(monkeypatch, [failure])
    assert len(sent) == 1 and report["retries"] == 0
    assert not report["all_steps_groq"] and report["checks"][0]["provider_issue"] == category


def test_other_models_use_one_corrective_native_request(monkeypatch):
    sent, _, report = exercise(
        monkeypatch,
        [calls(), calls(function("replay_pairs")), calls(function("check_timeouts", {}))],
        model="another-tool-model",
    )
    assert all("tools" in body and "response_format" not in body for body in sent)
    assert "missing_tool_call" in sent[1]["messages"][0]["content"]
    assert report["all_steps_groq"] and report["retries"] == 1


def test_successful_retry_does_not_disable_next_groq_step(monkeypatch):
    sent, _, report = exercise(
        monkeypatch,
        [
            calls(function("check_timeouts")),
            calls(),
            choice("match_flows"),
            calls(function("trace_errors")),
            calls(function("replay_pairs")),
        ],
        model="openai/gpt-oss-20b",
    )
    assert len(sent) == 5 and report["groq_selections"] == 4
    assert report["retries"] == 1 and report["all_steps_groq"]
    assert "tools" in sent[3]
    assert {x["function"]["name"] for x in sent[3]["tools"]} == {"trace_errors", "replay_pairs"}


def test_share_report_is_closed_to_raw_model_details(monkeypatch):
    _, _, report = exercise(
        monkeypatch, [calls(function("check_timeouts")), calls(), choice("replay_pairs")]
    )
    dirty = deepcopy(report)
    dirty["checks"][1]["attempts"][0]["detail"] = "private-reply"
    assert sanitize(dirty) == report
    for k in ("method", "outcome"):
        edited = deepcopy(report)
        edited["checks"][1]["attempts"][0][k] = "private-reply"
        with pytest.raises(ValueError):
            sanitize(edited)
    dirty["checks"][1]["attempts"].append({"method": "tool_call", "outcome": "accepted"})
    with pytest.raises(ValueError):
        sanitize(dirty)


def test_earlier_uploads_keep_their_unknown_request_count():
    previous = {
        "status": "completed",
        "review": "pending",
        "finding": "release",
        "checks": [
            {"tool": "check_timeouts", "source": "groq", "signal": "quiet"},
            {
                "tool": "match_flows",
                "source": "local",
                "signal": "worse",
                "fallback": True,
                "provider_issue": "invalid_tool_call",
            },
            {"tool": "trace_errors", "source": "local", "signal": "quiet"},
            {"tool": "replay_pairs", "source": "local", "signal": "regression"},
        ],
    }
    report = sanitize(previous)
    assert report["groq_selections"] == 1
    assert report["all_steps_groq"] is False
    assert report["retries"] is None and report["planner_requests"] is None
    assert report["checks"][1]["provider_issue"] == "invalid_tool_call"
