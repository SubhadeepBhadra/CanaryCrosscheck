"""Choose exactly one read-only tool. The planner has no write capability."""

import json
import math
import os
from collections import Counter
from pathlib import Path

import httpx
from langchain_core.utils.function_calling import convert_to_openai_tool

from . import bandit
from .probes import COST

TABLE = json.loads(Path(__file__).with_name("frequencies.json").read_text(encoding="utf-8"))
DEFAULT_MODEL = "openai/gpt-oss-120b"
GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"
PROMPT = """Investigate a checkout rollout. Choose ONE of the supplied read-only tools.
You will receive a new observation after each call. Spend as little as possible.
Proving a release fault requires paired harm and a gateway check. A bug can look like a decline.
Explaining traffic mix or clearing a release requires matching, quiet internal errors and
a gateway check. A shared outage can coexist with a release fault. Never infer causality
from the raw gap. Favor cheap disambiguation. All rates are proportions. Use no arguments."""


def entropy(rows):
    counts = Counter()
    for row in rows:
        counts[row["family"]] += row["count"]
    n = sum(counts.values())
    return -sum(v / n * math.log2(v / n) for v in counts.values())


def expected_gain(rows, name):
    total = sum(r["count"] for r in rows)
    remaining = 0
    for signal in {r[name] for r in rows}:
        subset = [r for r in rows if r[name] == signal]
        remaining += sum(r["count"] for r in subset) / total * entropy(subset)
    return max(0.0, entropy(rows) - remaining)


def information_plan(state, available):
    observations = {"raw": state["overview"]["signal"]}
    observations.update({r["tool"]: r["result"]["signal"] for r in state["steps"]})
    rows = [r for r in TABLE if all(r[k] == v for k, v in observations.items())]
    scores = {name: expected_gain(rows, name) / COST[name] for name in available}
    choice = max(scores, key=lambda name: (scores[name], -COST[name], name))
    score = scores[choice]
    if score > 1e-8:
        reason = f"Highest estimated information gain per credit ({score:.2f} bits)."
    elif not rows:
        reason = "No matching training pattern. Collect the cheapest missing evidence."
    else:
        reason = "Collect the cheapest remaining check required by the evidence rules."
    return {
        "tool": choice,
        "source": "local",
        "reason": reason,
        "scores": {k: round(v, 4) for k, v in scores.items()},
    }


def groq_plan(state, available, client):
    overview = state["overview"]
    payload = {
        "rates": {b: overview[b]["rate"] for b in ("stable", "canary")},
        "remaining": state["budget"] - state["spent"],
        "costs": {n: COST[n] for n in available},
        "observations": {r["tool"]: r["result"]["summary"] for r in state["steps"]},
    }
    response = client.post(
        GROQ_URL,
        headers={"Authorization": f"Bearer {os.environ['GROQ_API_KEY']}"},
        json={
            "model": os.getenv("GROQ_MODEL", DEFAULT_MODEL),
            "temperature": 0,
            "tool_choice": "required",
            "messages": [
                {"role": "system", "content": PROMPT},
                {"role": "user", "content": json.dumps(payload)},
            ],
            "tools": [convert_to_openai_tool(t) for t in available.values()],
        },
        timeout=12.0,
    )
    response.raise_for_status()
    calls = response.json()["choices"][0]["message"]["tool_calls"]
    if not isinstance(calls, list) or len(calls) != 1:
        raise ValueError("Expected one tool.")
    call = calls[0]["function"]
    name = call["name"]
    if name not in available or json.loads(call["arguments"]) != {}:
        raise ValueError("Invalid tool or arguments.")
    return {
        "tool": name,
        "source": "groq",
        "reason": "Groq selected this check from the current allowed tools.",
    }


def failure_code(exc):
    """Record a fixed category without storing response bodies or request headers."""
    if isinstance(exc, httpx.TimeoutException):
        return "timeout"
    if isinstance(exc, httpx.HTTPStatusError):
        return {
            400: "bad_request",
            401: "key_rejected",
            403: "access_denied",
            404: "model_unavailable",
            429: "rate_limit",
        }.get(exc.response.status_code, "provider_error")
    if isinstance(exc, httpx.HTTPError):
        return "network_error"
    return "invalid_tool_call"


def select(state, available, client):
    if state["mode"] == "groq" and not any(s.get("fallback") for s in state["steps"]):
        try:
            return groq_plan(state, available, client)
        except (httpx.HTTPError, KeyError, IndexError, TypeError, ValueError) as exc:
            reason = failure_code(exc)
            return {
                **information_plan(state, available),
                "provider_issue": reason,
                "fallback": f"Groq ({reason}). Local planning for the rest of this run.",
            }
    return information_plan(state, available)


def fixed(state, available):
    for name in ("trace_errors", "check_timeouts", "match_flows", "replay_pairs"):
        if name in available:
            return {
                "tool": name,
                "source": "fixed",
                "reason": "First eligible check in fixed order.",
            }
    raise ValueError("No eligible tool")


def choose(state, available, client=httpx):
    """Preserve both evidence paths when a premature choice would rule one out."""
    if state["mode"] == "bandit":
        return bandit.select(state, available)
    if state["mode"] == "fixed":
        return fixed(state, available)
    if state["mode"] in ("local", "rules"):
        # At the last affordable point, preserve the only direct test of harm.
        # A decline can hide a defect even after an error check comes back quiet.
        seen = {step["tool"]: step["result"]["signal"] for step in state["steps"]}
        left = state["budget"] - state["spent"]
        proof_cost = COST["replay_pairs"] + (
            0 if "check_timeouts" in seen else COST["check_timeouts"]
        )
        ov = state["overview"]
        shift = ov["canary"]["guest_share"] - ov["stable"]["guest_share"]
        suspect = (ov["signal"] == "up" and shift < 0.2) or (
            shift <= -0.2 and ov["signal"] == "flat"
        )
        if (
            "replay_pairs" in available
            and left == proof_cost
            and suspect
            and "match_flows" not in seen
            and seen.get("trace_errors") != "new"
        ):
            return {
                "tool": "replay_pairs",
                "source": state["mode"],
                "reason": "The gap looks adverse given the traffic shift. Another read would rule out paired replay and a gateway check.",
            }
    common = {"check_timeouts", "trace_errors"} & available.keys()
    left = state["budget"] - state["spent"]
    reserve = (
        "trace_errors" in common
        and {"replay_pairs", "match_flows"} <= available.keys()
        and left < sum(COST[name] for name in available)
    )
    if reserve:
        available = {k: v for k, v in available.items() if k in common}
    if state["mode"] == "rules":
        plan = {**fixed(state, available), "source": "rules"}
    else:
        plan = select(state, available, client)
    if reserve:
        plan["constraint"] = (
            "Prioritize common checks. The budget cannot cover both matching and replay."
        )
    return plan
