"""Estimate the joint frequencies used by the active diagnosis planner."""

import json
from collections import Counter
from pathlib import Path

from canarycrosscheck.lab import TRAINING, overview, simulate
from canarycrosscheck.probes import make_tools


def train():
    table = Counter()
    for case in TRAINING:
        for seed in range(12):
            window = simulate(case, seed)
            if min(overview(window)[b]["n"] for b in ("canary", "stable")) < 300:
                continue
            row = {"family": case, "raw": overview(window)["signal"]}
            row.update({name: t.invoke({})["signal"] for name, t in make_tools(window).items()})
            table[tuple(row.items())] += 1
    return [dict(key, count=count) for key, count in sorted(table.items())]


if __name__ == "__main__":
    path = Path(__file__).resolve().parents[1] / "canarycrosscheck" / "frequencies.json"
    path.write_text(json.dumps(train(), indent=2) + "\n", encoding="utf-8")
