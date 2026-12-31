"""Frozen, offline contextual bandit. The action is a probe, never a verdict."""

import json
from functools import lru_cache
from pathlib import Path

from .probes import COST

MODEL_PATH = Path(__file__).with_name("bandit.json")


def context(state):
    ov = state["overview"]
    delta = ov["canary"]["guest_share"] - ov["stable"]["guest_share"]
    mix = "more" if delta >= 0.2 else "less" if delta <= -0.2 else "similar"
    left = state["budget"] - state["spent"]
    seen = sorted(s["tool"] + "=" + s["result"]["signal"] for s in state["steps"])
    kind = "paired" if ov["replayable"] else "counts"
    return "|".join([kind, str(left), ov["signal"], mix, *seen])


@lru_cache(maxsize=1)
def load_model():
    model = json.loads(MODEL_PATH.read_text(encoding="utf8"))
    if model["schema"] != 1 or model["costs"] != COST:
        raise ValueError("Rebuild the bandit for the current tool costs.")
    return model["contexts"]


def select(state, available):
    key = context(state)
    arms = load_model().get(key, {})
    if not all(a in arms for a in available):
        return {
            "source": "bandit",
            "tool": min(available, key=lambda a: (COST[a], a)),
            "reason": "Unseen context. Choose the cheapest eligible check.",
            "cold_start": True,
        }
    scores = {a: arms[a][0] for a in available}
    best = min(scores, key=lambda a: (-scores[a], COST[a], a))
    return {
        "source": "bandit",
        "tool": best,
        "reason": "Highest mean training reward for this evidence and remaining budget.",
        "scores": scores,
        "support": {a: arms[a][1] for a in available},
    }
