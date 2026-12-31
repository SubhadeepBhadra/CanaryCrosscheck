# When should the agent pay for replay?

A new build can break some orders and repair others, leaving its total failure rate nearly unchanged. A comparison of traffic groups can miss that swap. The agent needs the original inputs to find it.

## What the experiment found

The first [200 windows](holdout.csv) used a separate checkout generator with seeds 8000–8024. At six credits the learned planner matched 172 expected diagnoses. In all 25 windows with opposing effects it called the release steady. The other planners made the same mistake. A shared stopping rule accepted the matched rates without asking for replay.

We added an optional verifier setting, **Require paired confirmation**. When aligned rates would justify a traffic, gateway or steady finding, the verifier now asks for paired replay unless it already has that evidence. Conflicting outcomes trigger a hold. A missing replay or an insufficient budget also triggers a hold. The planner, model weights and tool prices stay fixed.

The table compares the same 200 new windows on each side, with seeds 9000–9024. Both budgets use those same windows. A correct answer must match the expected code, including cases where the appropriate response is to hold.

| Planner | 4 credits | 4 with confirmation | 6 credits | 6 with confirmation |
| --- | ---: | ---: | ---: | ---: |
| Fixed priority | 96 | 50 | 170 | 196 |
| Budget rules with fixed ranking | 165 | 119 | 170 | 196 |
| Adaptive | 165 | 119 | 170 | 196 |
| Offline bandit | 165 | 119 | 170 | 196 |

With six credits, confirmation caught all 25 conflicting windows and one release defect obscured by a shared outage. The four remaining errors were cautious holds on traffic shifts. The learned planner proposed zero false rollbacks in 125 negative windows and missed zero of the 75 expected rollback cases in this sample. All four planners tied on accuracy at this budget.

With four credits, buying three one-credit checks left too little for a three-credit replay. The learned planner held 131 cases, only 50 of which required a hold. Confirmation stays optional. Use it with six credits when incorrectly clearing a release matters more than issuing a quick answer.

The bandit and adaptive planner also tied on accuracy at four credits. Without confirmation, the bandit used 3.582 credits per correct result at six credits, compared with 4.371 for Adaptive. At four credits the figures were 3.600 and 3.576 respectively. Credits measure the chosen cost model. They do not measure money or wall time.

## What was held out

[Training](../scripts/train_bandit.py) uses A–H and seeds 100–131. [The evaluation generator](../scripts/blind_cases.py) builds its own orders, gateway replies, traffic and candidate behavior. It shares the checkout data types with the app and never calls the training simulator. It varies volume and mix by minute. Fault names and expected answers are available to the scorer only. Each planner sees the overview, its own observations, eligible probes and remaining credits. No planner can access the handler or order objects through its input.

| Mechanism | Expected finding |
| --- | --- |
| Stale eligibility cache rejects valid guest orders | Release |
| Retry identifier causes internal errors on saved orders | Release |
| Stale cache and two shared dependency bursts | Compound |
| Two regional bursts on both builds | Gateway |
| Guest mix changes with time and build assignment | Mix |
| Identical handlers with time-varying demand | Steady |
| Canary telemetry vanishes after minute one | Hold |
| Gains and losses on different orders cancel in aggregate | Hold |

The original failures informed the confirmation rule, so the second block tests fresh draws of known mechanisms. This is a synthetic evaluation maintained in this repository. No third party has validated these results against production incidents.

## Recovery

A separate experiment in [the scoring script](../scripts/holdout.py) sends only minute zero to a SQLite-backed investigation, then supplies later events under the same run ID. These are count-only CSV windows using Adaptive, six credits and the standard verifier. Of 75 recoverable validation windows, 71 reached their expected diagnosis. In all 25 windows with disappearing telemetry, the collector stopped without approving an action. The recovery numbers repeated in the two validation reports cover the same inputs.

## What the learned planner does

Training enumerates the possible probe orders for each window at four, five and six credits. It also includes count-only versions where paired evidence is unavailable. Each eligible choice is credited with its trajectory's final reward. Correct diagnoses earn 1. An unnecessary rollback earns −2, an unnecessary hold −0.1, and other errors −0.5. Each credit used subtracts 0.025. The estimator averages returns by action and observed context. Repeated paths from one window are correlated, so the support counts in the dashboard count paths, not independent observations.

Context includes the replay capability, remaining credits, direction of the raw gap, guest-share shift and previously observed tool signals. The offline contextual bandit chooses the eligible probe with the best mean return. Unseen contexts use the cheapest eligible probe and are marked in the trace. The model remains frozen at runtime. In the six-credit confirmation run 106 windows included an unfamiliar context, often a compulsory final check. Those decisions should not be attributed solely to learning. Human reviews never change the model or grant it permission to reroute traffic.

## Reproduce the measurements

From the repository root in the Python environment described in the [README](../README.md), run the following commands. The first rebuilds the shipped table. The others write new files to the working directory.

```sh
python -m scripts.train_bandit
python -m scripts.holdout --out discovery-local.json
python -m scripts.holdout --validation --out validation-local.json
python -m scripts.holdout --confirm --out confirmed-local.json
```

| Data | Per-window results | Summary and model digest |
| --- | --- | --- |
| Discovery | [holdout.csv](holdout.csv) | [holdout.json](holdout.json) |
| Fresh seeds | [validation.csv](validation.csv) | [validation.json](validation.json) |
| Same fresh seeds with paired confirmation | [confirmed.csv](confirmed.csv) | [confirmed.json](confirmed.json) |

The 4,800 scored graph runs reuse 400 distinct checkout windows. Timing covers graph invocation and excludes input generation, compilation, collection and human review. It will vary across machines. Hold precision counts correct holds among issued holds. Hold recall counts correct holds among required holds. Missed rollback includes holding a known release fault. Reports show the denominator and use null for undefined rates. The original [v2 experiment](evaluation.md) uses a different generator and should be compared separately.
