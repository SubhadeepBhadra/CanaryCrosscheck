"""Score frozen planners on new mechanisms. Write individual results and a summary."""

import argparse
import csv
import json
from collections import Counter
from hashlib import sha256
from pathlib import Path
from statistics import mean
from tempfile import TemporaryDirectory
from time import perf_counter

from canarycrosscheck.bandit import MODEL_PATH
from canarycrosscheck.lab import Window, as_csv
from canarycrosscheck.service import Service
from canarycrosscheck.workflow import build_graph, initial
from scripts.blind_cases import EXPECTED, make_window

MODES = ("fixed", "rules", "local", "bandit")
ROLLBACK = {"release", "compound"}


def trials(seeds, budgets=(4, 6), confirm=False):
    for name, target in EXPECTED.items():
        for seed in seeds:
            window = make_window(name, seed)
            graph = build_graph(window)
            for budget in budgets:
                for mode in MODES:
                    start = perf_counter()
                    result = graph.invoke(initial("blind", window, budget, mode, confirm))
                    duration = (perf_counter() - start) * 1000
                    steps = result["steps"]
                    assert result["spent"] <= budget and all(s["source"] == mode for s in steps)
                    yield {
                        "fault": name,
                        "seed": seed,
                        "budget": budget,
                        "planner": mode,
                        "target": target,
                        "observed": result["finding"]["code"],
                        "spent": result["spent"],
                        "ms": round(duration, 2),
                        "cold": any(s.get("cold_start") for s in steps),
                        "path": " > ".join(s["tool"] for s in steps),
                    }


def recovery_trials(seeds):
    # Test recovery from a sparse first minute using count-only, ordered batches.
    with TemporaryDirectory() as directory:
        service = Service(directory)
        for name in ("equal_builds", "regional_bursts", "traffic_wave", "telemetry_loss"):
            for seed in seeds:
                events = make_window(name, seed).events
                head = as_csv(Window([e for e in events if e.minute == 0]))
                run = service.start("CSV", None, 6, "local", head, recover=True)
                assert run["status"] == "waiting"
                tail = [e for e in events if e.minute > 0]
                text = as_csv(Window(tail)) if len({e.build for e in tail}) == 2 else None
                final = service.advance(run["run_id"], 0, text)
                if final["status"] == "waiting":
                    final = service.advance(run["run_id"], 1)
                yield name, final["finding"]["code"] == EXPECTED[name]


def fraction(n, d):
    return {"count": n, "out_of": d, "rate": round(n / d, 4) if d else None}


def metrics(rows):
    total = len(rows)
    right = sum(r["observed"] == r["target"] for r in rows)
    negative = [r for r in rows if r["target"] not in ROLLBACK]
    positive = [r for r in rows if r["target"] in ROLLBACK]
    holds = [r for r in rows if r["observed"] == "hold"]
    needed = [r for r in rows if r["target"] == "hold"]
    good_holds = sum(r["target"] == "hold" for r in holds)
    return {
        "exact": fraction(right, total),
        "false_rollback": fraction(sum(r["observed"] in ROLLBACK for r in negative), len(negative)),
        "missed_rollback": fraction(
            sum(r["observed"] not in ROLLBACK for r in positive), len(positive)
        ),
        "hold_precision": fraction(good_holds, len(holds)),
        "hold_recall": fraction(good_holds, len(needed)),
        "mean_ms": round(mean(r["ms"] for r in rows), 2),
        "credits_per_correct": round(sum(r["spent"] for r in rows) / right, 3) if right else None,
        "cold_windows": sum(r["cold"] for r in rows),
        "outcomes": {
            fault: dict(Counter(r["observed"] for r in rows if r["fault"] == fault))
            for fault in EXPECTED
        },
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seeds", type=int, choices=range(1, 101), default=25)
    parser.add_argument("--confirm", action="store_true")
    parser.add_argument(
        "--validation", action="store_true", help="Use the new seed block without confirmation"
    )
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    first = 9000 if args.confirm or args.validation else 8000
    seeds = range(first, first + args.seeds)
    if args.out is None:
        args.out = Path(
            "docs/confirmed.json"
            if args.confirm
            else "docs/validation.json"
            if args.validation
            else "docs/holdout.json"
        )
    model = sha256(MODEL_PATH.read_bytes()).hexdigest()
    rows = list(trials(seeds, confirm=args.confirm))
    recovery = list(recovery_trials(seeds))
    assert model == sha256(MODEL_PATH.read_bytes()).hexdigest()
    scores = {}
    for budget in (4, 6):
        for mode in MODES:
            group = [r for r in rows if r["planner"] == mode and r["budget"] == budget]
            scores[f"{mode}_{budget}"] = metrics(group)
            print(mode, budget, scores[f"{mode}_{budget}"]["exact"])
    counts = [ok for name, ok in recovery if name != "telemetry_loss"]
    missing = [ok for name, ok in recovery if name == "telemetry_loss"]
    report = {
        "model_sha256": model,
        "confirm": args.confirm,
        "first_seed": seeds.start,
        "seeds": len(seeds),
        "targets": EXPECTED,
        "scores": scores,
        "recovery": fraction(sum(counts), len(counts)),
        "missing_data_holds": fraction(sum(missing), len(missing)),
    }
    args.out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf8", newline="\n")
    with args.out.with_suffix(".csv").open("w", newline="", encoding="utf8") as f:
        writer = csv.DictWriter(f, fieldnames=rows[0].keys(), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


if __name__ == "__main__":
    main()
