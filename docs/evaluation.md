# Where does planning help?

The first version produced identical diagnoses to a fixed priority on 400 windows at five and six credits. That made it hard to tell whether adaptive selection helped. The second version asks a narrower question. If several valid paths through the evidence exist, can a planner pick one it can finish?

## Paired comparison on 300 windows

Each of 12 cases uses 25 seeds from 3000 through 3024. Every planner sees the same orders and the same cost limits. A correct result is an exact finding code, including a deliberate hold when appropriate. Cases I–L account for 100 windows. They are absent from the frequency table. Their mechanisms were known when designing the probes and rules, so the experiment tests generalization across simulator seeds and held-out training families. It does not measure discovery of arbitrary new faults.

| Credits | Fixed matches | Adaptive matches | Fixed mean spend | Adaptive mean spend | Strongest fixed matches |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 4 | 173/300 | 298/300 | 2.417 | 2.980 | 200/300 |
| 5 | 248/300 | 298/300 | 3.167 | 3.420 | 248/300 |
| 6 | 298/300 | 298/300 | 3.677 | 3.703 | 298/300 |

[1,800 full graph executions](paired.csv) · [All fixed priorities](orders.csv)

The app baseline always tries errors, timeouts, matching and replay in that order, skipping ineligible checks. For a stronger comparison, the sweep tries every permutation of four tools. It computes each probe once per window and uses the real verifier to score the 24 orders without showing the verifier future results. Choosing the best priority retrospectively favors the baseline. At four credits, checking timeouts and then replaying is one of the best fixed orders. Adaptive planning can reserve replay for an adverse gap and still afford to explain an innocent mix shift in a different window.

The two adaptive misses at every budget were shared gateway faults in D, seeds 3004 and 3011. With four credits, 3004 spends three credits on replay, finds no harm and runs out of budget after matching. At 3011, the matched interval reaches +4.17 percentage points, outside the ±4 point band. Both are holds. Additional credits alone do not resolve the uncertainty in the observed rates.

The planner combines information gain with an explicit rule about the last affordable chance for replay. The experiment measures the whole policy. It cannot attribute the improvement to information gain or LangGraph in isolation. The adaptive policy spends more credits on average than the standard fixed order at every budget. At six credits the two have equal exact accuracy.

## Language model experiment

[Recorded Qwen run](qwen.csv) · [Model card](https://huggingface.co/Qwen/Qwen2.5-0.5B-Instruct) · [Benchmark implementation](../scripts/compare.py)

A separate CPU run used Qwen2.5-0.5B-Instruct at revision `7ae557604adf67be50417f59c2c2f167def9a775`, PyTorch 2.8.0 CPU and Transformers 4.57.3. Seeds 4100 and 4101 give 24 different windows, each reused across three budgets and three methods. The app and fixed planner results were replayed locally and matched the logged paths. Qwen ran 196 next-tool selections, including steps with only one permitted choice. The evaluator uses the highest model logit among eligible option letters. It makes no fallback to the adaptive planner. This is constrained classification with a live model, distinct from Groq function calling.

| Credits | Fixed | Qwen | Adaptive | Mean Qwen credits |
| ---: | ---: | ---: | ---: | ---: |
| 4 | 14/24 | 14/24 | 24/24 | 2.583 |
| 5 | 20/24 | 16/24 | 24/24 | 4.250 |
| 6 | 24/24 | 24/24 | 24/24 | 4.667 |

For example, on A at seed 4100 with five credits, Qwen checked the gateway, matched flows and then spent its last three credits replaying orders. The verifier still required the error check and held the case. This small run tests one model, prompt, option order and simulator. Real provider variability, model latency and monetary costs are outside the comparison.

## Reproduce version 2

Use Python 3.12 with the development dependencies installed. The first two commands need no model or API key. Run the model commands in a separate CPU environment or use the **CPU model comparison** workflow in GitHub Actions. The model weights download on the first run.

```bash
python -m scripts.compare --seeds 25 --out paired-local.csv
python -m scripts.orders
python -m pip install --index-url https://download.pytorch.org/whl/cpu torch==2.8.0
python -m pip install transformers==4.57.3
python -m scripts.compare --llm qwen --first 4100 --seeds 2 --out qwen-local.csv
```

The [cluster test](lab.md) measures the telemetry and review path. It is separate from all accuracy tables. Approval history is never consulted during policy scoring.

---

## Original release experiments

The following archived results use Python 3.12, the local information-gain planner and the actual LangGraph workflow. No hosted model was evaluated. Each window was scored before any human decision. All data was generated by the included simulator.

### Experiment 1 · What does a raw alert miss?

At six credits the graph returned the expected finding on **196 of 200 windows**. Four shared-gateway windows led to a hold. The default baseline recommends rollback when the canary failure rate exceeds or equals the stable rate plus three percentage points.

| Scenario | Expected | Correct findings | Other findings |
| --- | --- | ---: | --- |
| Uneven traffic | mix | 25 / 25 | — |
| Broken promotion parser | release | 25 / 25 | — |
| Hidden regression | release | 25 / 25 | — |
| Shared gateway fault | gateway | 21 / 25 | 4 holds |
| Both faults | compound | 25 / 25 | — |
| Clean release | steady | 25 / 25 | — |
| Early rollout | hold | 25 / 25 | — |
| No overlap | hold | 25 / 25 | — |

The binary rollback comparison answers a narrower question. A rollback is expected for B, C and E. Holds count as no rollback. This includes G, where a fault exists but the specified behavior is to wait for enough data. False positives here mean **unsupported rollback recommendations**, even when a ground-truth defect exists in an undersized sample.

| Decision method | Correct rollback | Unsupported rollback | Missed required rollback | Correct no rollback |
| --- | ---: | ---: | ---: | ---: |
| Raw 3 pp threshold | 50 | 74 | 25 | 51 |
| Agent with verifier | 75 | 0 | 0 | 125 |

The agent uses richer data and an executable sandbox. This comparison cannot isolate the value of LangGraph or prove performance on production traffic. The four misses in the full diagnosis metric were D at seeds **1001, 1007, 1017 and 1022**. The matched intervals failed the alignment rule. The agent had evidence of shared timeouts but could not exclude a build-specific difference, so it declined to label the cause.

[All six-credit results](benchmark.csv) use 25 seeds per family from 1000 through 1024. The policy averaged 3.50 credits per case including the undersized cases that exit immediately.

### Experiment 2 · Does reserving credits matter?

A five-credit trial on the first seed set exposed a failure in greedy information gain. For a rising raw gap, matching was highly informative. It used one credit. Checking errors and timeouts then used two more. This left two credits for a replay costing three.

The revised planner buys common checks first when the budget cannot cover both possible evidence paths. A new internal-error signal makes replay the priority. Quiet errors make matching the priority. The verifier and costs are identical between variants.

A second set of seeds, **2000 through 2024**, was used for the comparison. Both variants saw the same 200 windows at five credits each.

| Variant | Correct findings | Unexpected holds | Mean credits |
| --- | ---: | ---: | ---: |
| [Greedy information gain](greedy.csv) | 147 / 200 | 53 | 2.75 |
| [Reserve common checks first](reserved.csv) | 197 / 200 | 3 | 3.25 |

The 50 additional correct findings came from B and E. The cost rose because the revised planner could complete the expensive replay. Credits are design weights, independent of money, tokens and elapsed time. Use the paired five-credit results when discussing this change. Comparing 197 to 196 would mix different seeds and budgets.

### Reproduce the original experiments

Check out version `7a253682bad4fd429d5a841011977757d29d257f` in a separate worktree to reproduce these original CSVs. Use an activated virtual environment in the root of that worktree. Only the frequency table uses seeds 0–11. Restart any running server after regenerating it.

```sh
python -m scripts.train
python -m scripts.benchmark
python -m scripts.benchmark --budget 5 --first-seed 2000 --greedy --out docs/greedy.csv
python -m scripts.benchmark --budget 5 --first-seed 2000 --out docs/reserved.csv
```

To inspect one miss, select D, enter seed 1001 and use six credits. Expand **Match checkout flows**. Check the interval against the ±4 pp equivalence band.

### Original experiment limits

- The test seeds differ from the training seeds. The incident mechanisms are shared. The experiment measures repeatability within this simulator.
- Thresholds were designed around the simulator. A clean hold is an intended outcome in two families, which makes full finding accuracy sensitive to scenario mix.
- There is one induced application defect, one gateway fault mechanism, two flows and no delayed outcomes. There is no claim of global novelty, production accuracy or revenue recovery.
- The built-in frequency table has no unseen-family model. If support is empty the planner falls back to an inexpensive check. Unknown faults could still mimic known signatures.
- The provider transport tests use mocked completions. To exercise an authorized live provider separately, run `python -m scripts.live_check` with the key configured.
