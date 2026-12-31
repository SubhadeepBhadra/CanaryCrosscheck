"""Closed vocabulary shared by the planner and the offline report exporter."""

# Only model output problems merit a second selection. Never repeat an auth or quota failure.
REPAIRABLE = {
    "missing_tool_call",
    "multiple_tool_calls",
    "malformed_tool_call",
    "unavailable_tool",
    "missing_arguments",
    "malformed_arguments",
    "unexpected_arguments",
    "invalid_response",
    "truncated_response",
    "tool_use_failed",
}


ISSUES = (
    {
        "timeout",
        "bad_request",
        "key_rejected",
        "access_denied",
        "model_unavailable",
        "rate_limit",
        "provider_error",
        "network_error",
        "invalid_tool_call",
    }
    | REPAIRABLE
    | {"refused", "invalid_schema_choice"}
)


def clean_attempts(attempts, source, issue):
    """Never carry free text, request IDs, credentials or hidden reasoning into an export."""
    if not isinstance(attempts, list) or len(attempts) > 2:
        raise ValueError
    result = []
    for i, attempt in enumerate(attempts):
        if not isinstance(attempt, dict):
            raise ValueError
        method, outcome = attempt["method"], attempt["outcome"]
        if method not in ("tool_call", "schema_choice") or (i == 0 and method != "tool_call"):
            raise ValueError
        if outcome != "accepted" and outcome not in ISSUES:
            raise ValueError
        if i and result[-1]["outcome"] not in REPAIRABLE:
            raise ValueError
        result.append({"method": method, "outcome": outcome})
    if result and result[-1]["outcome"] != ("accepted" if source == "groq" else issue):
        raise ValueError
    return result
