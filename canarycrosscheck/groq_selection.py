"""Ask Groq for a single read-only choice. Execution belongs to the graph."""

import json
import os

import httpx
from langchain_core.utils.function_calling import convert_to_openai_tool

from .attempts import REPAIRABLE
from .probes import COST

DEFAULT_MODEL = "openai/gpt-oss-120b"
STRICT_MODELS = {DEFAULT_MODEL, "openai/gpt-oss-20b"}
GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"

PROMPT = """Investigate a checkout rollout. Choose ONE of the supplied read-only tools.
You will receive a new observation after each call. Spend as little as possible.
Proving a release fault requires paired harm and a gateway check. A bug can look like a decline.
Explaining traffic mix or clearing a release requires matching, quiet internal errors and
a gateway check. A shared outage can coexist with a release fault. Never infer causality
from the raw gap. Favor cheap disambiguation. All rates are proportions. Use no arguments."""


class SelectionFailed(RuntimeError):
    """Safe to summarize. Does not retain the API request, raw body or exception text."""

    def __init__(self, attempts):
        self.attempts = attempts
        self.issue = attempts[-1]["outcome"]
        super().__init__(self.issue)


class Rejected(ValueError):
    """A fixed category, never a provider-controlled message."""


def _unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("Duplicate field")
    return obj


def _decode(value, issue):
    try:
        return json.loads(value, object_pairs_hook=_unique)
    except (ValueError, TypeError, RecursionError):
        raise Rejected(issue) from None


def _message(response):
    if response.status_code != 200:
        if response.status_code in {400, 422}:
            try:
                failure = response.json()
                code = failure.get("error", {}).get("code")
            except (AttributeError, ValueError, RecursionError):
                code = None
            if code == "tool_use_failed":
                raise Rejected("tool_use_failed")
        raise Rejected(
            {
                400: "bad_request",
                401: "key_rejected",
                403: "access_denied",
                404: "model_unavailable",
                422: "bad_request",
                429: "rate_limit",
            }.get(response.status_code, "provider_error")
        )
    body = _decode(response.content, "invalid_response")
    choices = body.get("choices") if isinstance(body, dict) else None
    if not isinstance(choices, list) or len(choices) != 1 or not isinstance(choices[0], dict):
        raise Rejected("invalid_response")
    choice = choices[0]
    message = choice.get("message")
    if not isinstance(message, dict):
        raise Rejected("invalid_response")
    if choice.get("finish_reason") == "content_filter" or message.get("refusal"):
        raise Rejected("refused")
    if choice.get("finish_reason") == "length":
        raise Rejected("truncated_response")
    return message


def _native_name(message):
    if message.get("function_call") is not None:
        raise Rejected("malformed_tool_call")
    calls = message.get("tool_calls")
    if calls is None or calls == []:
        raise Rejected("missing_tool_call")
    if not isinstance(calls, list):
        raise Rejected("malformed_tool_call")
    if len(calls) != 1:
        raise Rejected("multiple_tool_calls")
    call = calls[0]
    if not isinstance(call, dict) or call.get("type") != "function":
        raise Rejected("malformed_tool_call")
    fn = call.get("function")
    if not isinstance(fn, dict) or not isinstance(fn.get("name"), str):
        raise Rejected("malformed_tool_call")
    if "arguments" not in fn:
        raise Rejected("missing_arguments")
    args = fn["arguments"]
    if isinstance(args, str):
        args = _decode(args, "malformed_arguments")
    if not isinstance(args, dict):
        raise Rejected("malformed_arguments")
    if args:
        raise Rejected("unexpected_arguments")
    return fn["name"]


def _schema_name(message):
    if message.get("tool_calls") or message.get("function_call"):
        raise Rejected("invalid_schema_choice")
    choice = _decode(message.get("content"), "invalid_schema_choice")
    if (
        not isinstance(choice, dict)
        or set(choice) != {"tool"}
        or not isinstance(choice["tool"], str)
    ):
        raise Rejected("invalid_schema_choice")
    return choice["tool"]


def _request(model, payload, tools, method, previous):
    names = list(payload["costs"])
    prompt = PROMPT + "\nEligible now: " + ", ".join(names) + ". Choose only from this list."
    prompt += " Checks in observations already ran. Never select one again."
    if previous:
        prompt += f" The last answer was rejected ({previous}). No check ran. Choose again."
    if method == "schema_choice":
        # Groq structured output and native tool calling are separate request modes.
        prompt += ' Return only a JSON object with one key "tool" and one eligible name.'
        prompt += "\n" + "\n".join(f"{name}: {tools[name].description}" for name in names)
        schema = {
            "type": "object",
            "additionalProperties": False,
            "required": ["tool"],
            "properties": {"tool": {"type": "string", "enum": names}},
        }
        options = {
            "response_format": {
                "type": "json_schema",
                "json_schema": {
                    "name": "next_diagnostic",
                    "strict": True,
                    "schema": schema,
                },
            }
        }
    else:
        prompt += " Send exactly one function call with {} as its argument object. No prose."
        specs = [convert_to_openai_tool(tools[n]) for n in names]
        for spec in specs:
            spec["function"]["parameters"] = {
                "type": "object",
                "properties": {},
                "additionalProperties": False,
            }
        options = {"tools": specs, "tool_choice": "required", "parallel_tool_calls": False}
    return {
        "model": model,
        "temperature": 0,
        "messages": [
            {"role": "system", "content": prompt},
            {"role": "user", "content": json.dumps(payload)},
        ],
        **options,
    }


def groq_plan(state, available, client):
    model = os.getenv("GROQ_MODEL") or DEFAULT_MODEL
    remaining = state["budget"] - state["spent"]
    observations = {step["tool"]: step["result"]["summary"] for step in state["steps"]}
    eligible = {
        name: COST[name]
        for name in available
        if name in COST and name not in observations and COST[name] <= remaining
    }
    if not eligible:
        raise ValueError("No eligible check within the remaining diagnostic budget.")
    payload = {
        "rates": {b: state["overview"][b]["rate"] for b in ("stable", "canary")},
        "remaining": remaining,
        "costs": eligible,
        "observations": observations,
    }
    attempts = []
    retry = "schema_choice" if model in STRICT_MODELS else "tool_call"
    for method in ("tool_call", retry):
        previous = attempts[-1]["outcome"] if attempts else None
        request = _request(model, payload, available, method, previous)
        try:
            response = client.post(
                GROQ_URL,
                headers={"Authorization": "Bearer " + os.environ["GROQ_API_KEY"]},
                json=request,
                timeout=20.0,
            )
            message = _message(response)
            name = _native_name(message) if method == "tool_call" else _schema_name(message)
            if name not in eligible:
                raise Rejected("unavailable_tool")
        except Rejected as exc:
            outcome = str(exc)
        except httpx.TimeoutException:
            outcome = "timeout"
        except httpx.HTTPError:
            outcome = "network_error"
        else:
            attempts.append({"method": method, "outcome": "accepted"})
            return {
                "source": "groq",
                "tool": name,
                "attempts": attempts,
                "reason": "Groq selected the check on a validated retry."
                if previous
                else "Groq selected this check from the current allowed tools.",
            }
        attempts.append({"method": method, "outcome": outcome})
        if outcome not in REPAIRABLE:
            break
    raise SelectionFailed(attempts)
