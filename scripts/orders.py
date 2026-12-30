"""Check every fixed ordering against the same evidence policy using memoized probes."""

import csv
from collections import defaultdict
from itertools import permutations
from pathlib import Path

from canarycrosscheck.lab import overview, simulate
from canarycrosscheck.policy import assess
from canarycrosscheck.probes import COST, make_tools
from scripts.compare import CASES


def replay(ov, results, order, budget):
    state = {"overview": ov, "steps": [], "spent": 0, "budget": budget}
    while True:
        finding, available = assess(state, results)
        if finding:
            return finding["code"], state["spent"]
        name = next(n for n in order if n in available)
        state["steps"].append({"tool": name, "result": results[name]})
        state["spent"] += COST[name]


def sweep(seeds=range(3000, 3025)):
    totals = defaultdict(lambda: [0, 0, 0])
    for case, target in CASES.items():
        for seed in seeds:
            window = simulate(case, seed)
            ov = overview(window)
            results = {name: tool.invoke({}) for name, tool in make_tools(window).items()}
            for budget in (4, 5, 6):
                for order in permutations(COST):
                    code, spent = replay(ov, results, order, budget)
                    group = totals[budget, order]
                    group[0] += code == target
                    group[1] += spent
                    group[2] += 1
    return [
        (budget, " > ".join(order), correct, count, round(cost / count, 3))
        for (budget, order), (correct, cost, count) in sorted(totals.items())
    ]


if __name__ == "__main__":
    with Path("docs/orders.csv").open("w", newline="", encoding="utf-8") as file:
        writer = csv.writer(file, lineterminator="\n")
        writer.writerow(("budget", "priority", "correct", "cases", "mean_credits"))
        writer.writerows(sweep())
