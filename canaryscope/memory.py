"""Rank reviewed incidents by shared evidence, without using labels as features."""


def signals(run):
    observed = {s["tool"]: s["result"]["signal"] for s in run["steps"]}
    replay = next((s["result"] for s in run["steps"] if s["tool"] == "replay_pairs"), None)
    if replay and replay["signal"] == "regression" and replay.get("new_declines"):
        observed["replay_pairs"] = "silent declines"
    return observed


def retrieve(current, history):
    actual = signals(current)
    matches = []
    for old in history:
        if old["run_id"] == current["run_id"] or old["status"] != "approved":
            continue
        previous = signals(old)
        common = sorted(actual.keys() & previous.keys())
        if len(common) < 2 or any(actual[k] != previous[k] for k in common):
            continue
        distance = max(
            abs(old["overview"][b]["rate"] - current["overview"][b]["rate"])
            for b in ("stable", "canary")
        )
        if distance > 0.05:
            continue
        matches.append(
            {
                "run_id": old["run_id"],
                "created": old["created"],
                "title": old["finding"]["title"],
                "gap": old["overview"]["gap"],
                "signals": {k: actual[k] for k in common},
                "distance": distance,
                "simulation": old["receipt"]["simulation"],
            }
        )
    return sorted(matches, key=lambda m: (-len(m["signals"]), m["distance"]))[:3]
