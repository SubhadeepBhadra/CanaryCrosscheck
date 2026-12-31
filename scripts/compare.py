"""Paired, cold-start evaluation. No approval writes, history, labels or fallback for LLMs."""

import argparse
import csv
import json
import os
from pathlib import Path
from statistics import mean

import httpx

from canarycrosscheck.groq_selection import PROMPT, groq_plan
from canarycrosscheck.lab import CHALLENGE, simulate
from canarycrosscheck.planner import choose
from canarycrosscheck.probes import COST
from canarycrosscheck.workflow import build_graph, initial
from scripts.benchmark import TARGETS

CASES = {**TARGETS, "I": "release", "J": "gateway", "K": "hold", "L": "compound"}
MODEL = "Qwen/Qwen2.5-0.5B-Instruct"


def qwen_planner():
    # Optional dependency set kept out of the web service.
    import torch
    from transformers import AutoModelForCausalLM, AutoTokenizer

    revision = os.getenv("QWEN_REVISION") or "7ae557604adf67be50417f59c2c2f167def9a775"
    print(f"{MODEL} @ {revision}", flush=True)
    torch.set_num_threads(min(4, os.cpu_count() or 1))
    tok = AutoTokenizer.from_pretrained(MODEL, revision=revision)
    model = AutoModelForCausalLM.from_pretrained(
        MODEL, revision=revision, use_safetensors=True, dtype=torch.float32
    ).eval()

    def select(state, available):
        # Rank single-token answer choices under the actual model. Mask all other tokens.
        choices = dict(zip("ABCD", sorted(available)))
        prompt = question(state, available, choices)
        ids = tok.apply_chat_template(
            [{"role": "system", "content": PROMPT}, {"role": "user", "content": prompt}],
            tokenize=True,
            add_generation_prompt=True,
            return_tensors="pt",
        )
        tokens = [tok.encode(k, add_special_tokens=False) for k in choices]
        if not all(len(t) == 1 for t in tokens):
            raise RuntimeError("Each choice must be one token")
        with torch.inference_mode():
            logits = model(input_ids=ids, use_cache=False, logits_to_keep=1).logits[0, -1]
            scores = logits[[t[0] for t in tokens]]
            if not torch.isfinite(scores).all():
                raise RuntimeError("Invalid model scores")
            index = int(torch.argmax(scores))
        return {
            "tool": list(choices.values())[index],
            "source": "qwen",
            "reason": "Highest allowed next-token logit.",
        }

    return select


def question(state, available, choices):
    ov = state["overview"]
    rates = [
        f"{b}: failure {ov[b]['rate']:.2%}, guest {ov[b]['guest_share']:.2%}"
        for b in ("stable", "canary")
    ]
    readings = [s["tool"] + " " + s["result"]["summary"] for s in state["steps"]]
    options = [
        f"{letter}. {name} ({COST[name]} credits) {available[name].description}"
        for letter, name in choices.items()
    ]
    return "\n".join(
        [
            *rates,
            *readings,
            f"Remaining credits: {state['budget'] - state['spent']}",
            *options,
            "Reply with one option letter only.",
        ]
    )


def compare(seeds, budgets, policies, first_seed):
    for sample, target in CASES.items():
        for seed in range(first_seed, first_seed + seeds):
            w = simulate(sample, seed)
            for budget in budgets:
                for name, policy in policies.items():
                    result = build_graph(w, choose=policy).invoke(initial("eval", w, budget, name))
                    observed = result["finding"]["code"]
                    steps = result["steps"]
                    if any(step["source"] != name or step.get("fallback") for step in steps):
                        raise RuntimeError("Unexpected fallback in strict evaluation")
                    yield {
                        "case": sample,
                        "split": "challenge" if sample in CHALLENGE else "original",
                        "seed": seed,
                        "budget": budget,
                        "planner": name,
                        "target": target,
                        "observed": observed,
                        "spent": result["spent"],
                        "calls": len(steps),
                        "planner_requests": sum(len(s.get("attempts", [])) for s in steps),
                        "path": " > ".join(s["tool"] for s in steps),
                    }


def report(rows):
    for budget, mode in sorted({(r["budget"], r["planner"]) for r in rows}):
        group = [r for r in rows if r["budget"] == budget and r["planner"] == mode]
        print(
            json.dumps(
                {
                    "budget": budget,
                    "planner": mode,
                    "cases": len(group),
                    "correct": sum(r["target"] == r["observed"] for r in group),
                    "challenge_correct": sum(
                        r["target"] == r["observed"] and r["split"] == "challenge" for r in group
                    ),
                    "credits": round(mean(r["spent"] for r in group), 3),
                    "calls": sum(r["calls"] for r in group),
                    "planner_requests": sum(r["planner_requests"] for r in group),
                }
            )
        )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seeds", type=int, default=1)
    parser.add_argument("--first", type=int, default=3000)
    parser.add_argument("--budgets", nargs="+", type=int, choices=range(1, 7), default=[4, 5, 6])
    parser.add_argument("--llm", choices=["groq", "qwen"])
    parser.add_argument("--out", type=Path, default=Path("comparison.csv"))
    args = parser.parse_args()
    if args.seeds < 1 or len(set(args.budgets)) != len(args.budgets):
        parser.error("Use positive seed counts and distinct budgets")
    policies = {"fixed": choose, "local": choose}
    if args.llm == "groq":
        from scripts.groq_settings import load_for_cli

        load_for_cli()
        policies["groq"] = lambda state, available: groq_plan(state, available, httpx)
    elif args.llm == "qwen":
        policies["qwen"] = qwen_planner()
    rows = list(compare(args.seeds, args.budgets, policies, args.first))
    with args.out.open("w", encoding="utf8", newline="") as out:
        writer = csv.DictWriter(out, fieldnames=rows[0].keys(), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    report(rows)


if __name__ == "__main__":
    main()
