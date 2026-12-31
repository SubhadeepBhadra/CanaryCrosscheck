"""Choose exactly one read-only tool. The planner has no write capability."""

import json
import math
from collections import Counter
from pathlib import Path

import httpx

from . import bandit
from .groq_selection import SelectionFailed, groq_plan
from .probes import COST

TABLE = json.loads(Path(__file__).with_name("frequencies.json").read_text(encoding="utf-8"))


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


def select(state, available, client):
    if state["mode"] == "groq" and not any(s.get("fallback") for s in state["steps"]):
        try:
            return groq_plan(state, available, client)
        except SelectionFailed as exc:
            reason = exc.issue
            return {
                **information_plan(state, available),
                "provider_issue": reason,
                "attempts": exc.attempts,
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
