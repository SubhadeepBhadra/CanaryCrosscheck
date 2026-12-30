"""Run real graph executions on held-out seeds. All labels come from the lab design."""

import argparse
import csv
import json
from pathlib import Path
from statistics import mean

from canarycrosscheck.lab import simulate
from canarycrosscheck.planner import choose, information_plan
from canarycrosscheck.workflow import build_graph, initial

TARGETS = {
    "A": "mix",
    "B": "release",
    "C": "release",
    "D": "gateway",
    "E": "compound",
    "F": "steady",
    "G": "hold",
    "H": "hold",
}


def benchmark(per_family=25, budget=6, first_seed=1000, greedy=False):
    rows = []
    for case, target in TARGETS.items():
        for seed in range(first_seed, first_seed + per_family):
            window = simulate(case, seed)
            state = initial("evaluation", window, budget)
            result = build_graph(window, choose=information_plan if greedy else choose).invoke(
                state
            )
            code = result["finding"]["code"]
            rows.append(
                {
                    "sample": case,
                    "seed": seed,
                    "target": target,
                    "observed": code,
                    "gap_pp": round(state["overview"]["gap"] * 100, 4),
                    "raw_revert": state["overview"]["gap"] >= 0.03,
                    "agent_revert": code in ("release", "compound"),
                    "expected_revert": target in ("release", "compound"),
                    "spent": result["spent"],
                    "fallback": any(s.get("fallback") for s in result["steps"]),
                    "path": " > ".join(s["tool"] for s in result["steps"]),
                }
            )
    return rows


def summary(rows):
    # Score abstentions explicitly. For rollback metrics, a hold means no rollback.
    scores = {
        "windows": len(rows),
        "exact": sum(r["target"] == r["observed"] for r in rows),
        "unplanned_holds": sum(r["target"] != "hold" and r["observed"] == "hold" for r in rows),
        "mean_credits": mean(r["spent"] for r in rows),
        "fallback_runs": sum(r["fallback"] for r in rows),
    }
    for key in ("raw_revert", "agent_revert"):
        counts = {name: 0 for name in ("tp", "fp", "tn", "fn")}
        for r in rows:
            name = ("t" if r[key] == r["expected_revert"] else "f") + ("p" if r[key] else "n")
            counts[name] += 1
        scores[key] = counts
    return scores


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--per-family", type=int, default=25)
    parser.add_argument("--budget", type=int, choices=range(1, 7), default=6)
    parser.add_argument("--out", type=Path, default=Path("docs/benchmark.csv"))
    parser.add_argument("--first-seed", type=int, default=1000)
    parser.add_argument("--greedy", action="store_true", help="Disable the reservation rule")
    args = parser.parse_args()
    if args.per_family < 1:
        parser.error("--per-family must be positive")
    runs = benchmark(args.per_family, args.budget, args.first_seed, args.greedy)
    with args.out.open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=runs[0].keys(), lineterminator="\n")
        writer.writeheader()
        writer.writerows(runs)
    print(json.dumps(summary(runs), indent=2))
