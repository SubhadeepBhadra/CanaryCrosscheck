"""Collect additional evidence only when a larger window could resolve a hold."""

import time

from .lab import MAX_ROWS, Window, parse_csv, simulate

LIMIT = 2
TIMEOUT = 240
PREFIXES = (180, 540, 1800)


def early(seed, revision):
    # A single deterministic stream. Extending a prefix never changes an earlier minute.
    source = simulate("G", seed, size=PREFIXES[-1])
    end = PREFIXES[revision]
    return Window(source.events[:end], source.orders[:end], source.handler)


def append(window, text):
    fresh = parse_csv(text)
    if min(e.minute for e in fresh.events) <= max(e.minute for e in window.events):
        raise ValueError("Send only later, non-overlapping minute buckets.")
    if len(window.events) + len(fresh.events) > MAX_ROWS:
        raise ValueError("Combined traffic exceeds the event limit.")
    return Window(window.events + fresh.events)


def route(state, finding, window):
    if not state.get("recovery") or finding["code"] != "hold":
        return {}
    info = dict(state["recovery"])
    signals = {s["tool"]: s["result"]["signal"] for s in state["steps"]}
    small = min(state["overview"][b]["n"] for b in ("stable", "canary")) < 300
    more = small or (
        signals.get("match_flows") in ("thin", "uncertain")
        and signals.get("trace_errors") == "quiet"
        and signals.get("check_timeouts") != "uneven"
        and signals.get("replay_pairs") not in ("conflict", "regression")
    )
    # Invalidate every old probe after collection. A full matched comparison costs three.
    if not more:
        reason = "More traffic alone cannot resolve this hold."
    elif info["revision"] >= LIMIT:
        reason = "Collection limit reached."
    elif state["budget"] - state["spent"] < 3:
        reason = "Too few credits to recheck the evidence."
    elif time.time() >= info["deadline"]:
        reason = "Collection deadline reached."
    elif len(window.events) >= MAX_ROWS or (
        window.orders is None and max(e.minute for e in window.events) == 19
    ):
        reason = "No room for a later batch."
    else:
        info["request"] = finding["detail"]
        return {"status": "waiting", "recovery": info}
    return {"status": "complete", "recovery": {**info, "escalation": reason}}


def refreshed(state, window):
    info = state["recovery"]
    earlier = state["overview"]
    record = {
        "count": earlier["stable"]["n"] + earlier["canary"]["n"],
        "reason": info["request"],
        "steps": state["steps"],
        "spent": state["spent"],
        "received": len(window.events),
    }
    return {
        "deadline": info["deadline"],
        "revision": info["revision"] + 1,
        "history": [*info["history"], record],
    }
