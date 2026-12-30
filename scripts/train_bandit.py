"""Fit a table of mean returns under balanced exploration on simulator families A-H."""

import json
from collections import defaultdict
from itertools import permutations

from canarycrosscheck.bandit import MODEL_PATH, context
from canarycrosscheck.lab import TRAINING, Window, overview, simulate
from canarycrosscheck.policy import assess
from canarycrosscheck.probes import COST, make_tools
from scripts.benchmark import TARGETS

SEEDS = range(100, 132)
BUDGETS = (4, 5, 6)


def reward(target, observed, spent):
    if observed == target:
        value = 1.0
    elif observed in {"release", "compound"} and target not in {"release", "compound"}:
        value = -2.0
    elif observed == "hold":
        value = -0.1
    else:
        value = -0.5
    return value - 0.025 * spent


def explore(ov, results, order, budget):
    state = {"overview": ov, "steps": [], "budget": budget, "spent": 0}
    trajectory = []
    while True:
        verdict, eligible = assess(state, results)
        if verdict:
            return trajectory, verdict["code"], state["spent"]
        name = next(n for n in order if n in eligible)
        trajectory.append((context(state), name))
        state["steps"].append({"tool": name, "result": results[name]})
        state["spent"] += COST[name]


def fit(seeds=SEEDS):
    totals = defaultdict(lambda: defaultdict(lambda: [0.0, 0]))
    for case in sorted(TRAINING):
        for seed in seeds:
            w = simulate(case, seed)
            # A count-only version of the same traffic cannot support release attribution.
            for window in (w, Window(w.events)):
                target = TARGETS[case]
                if not window.orders and target in ("release", "compound"):
                    target = "hold"
                ov = overview(window)
                results = {k: t.invoke({}) for k, t in make_tools(window).items()}
                for order in permutations(sorted(results)):
                    for budget in BUDGETS:
                        path, observed, cost = explore(ov, results, order, budget)
                        value = reward(target, observed, cost)
                        for key, tool in path:
                            pair = totals[key][tool]
                            pair[0] += value
                            pair[1] += 1
    return {
        "schema": 1,
        "costs": COST,
        "families": sorted(TRAINING),
        "seeds": list(seeds),
        "budgets": list(BUDGETS),
        "contexts": {
            key: {name: [round(total / n, 6), n] for name, (total, n) in arms.items()}
            for key, arms in totals.items()
        },
    }


if __name__ == "__main__":
    data = fit()
    MODEL_PATH.write_text(
        json.dumps(data, sort_keys=True, separators=(",", ":")) + "\n",
        encoding="utf8",
        newline="\n",
    )
    print("Saved", len(data["contexts"]), "contexts")
