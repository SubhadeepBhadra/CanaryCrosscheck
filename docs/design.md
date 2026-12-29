# Design notes

## What the agent decides

A FastAPI request supplies either a simulator case and seed or validated event rows. The service constructs a fixed window and binds four LangChain tools to it. The LangGraph state contains the aggregate overview, budget, plan, observations, finding and eventual receipt. The planner sees observations and allowed tools. The case identifier and labels used to score the benchmark stay outside its input.

The agent chooses **which observation to buy next**. A separate verifier decides whether the measured observations justify a conclusion. The human decides whether to record an action. This separates a fallible tool choice from the authority to act.

| Module | Responsibility |
| --- | --- |
| canaryscope/lab.py | Generate orders, run the two checkout handlers, validate CSV and compute raw rates. |
| canaryscope/probes.py | Bind four zero-argument LangChain tools to a window. Each returns a finite signal and measured values. |
| canaryscope/planner.py | Rank eligible tools locally or ask Groq for one validated function call. |
| canaryscope/policy.py | Apply support, effect-size, consistency and cost constraints. |
| canaryscope/workflow.py | Compile the state graph and route between verification, planning, execution and human review. |
| canaryscope/service.py | Manage run IDs, SQLite checkpoints, review recovery and idempotent receipts. |
| canaryscope/api.py | Validate inputs and expose runs, decisions, events and the browser client. |

## Why matching matters

A failure means any outcome other than `ok`. In case A, guest checkouts decline more frequently even when both builds run identical code. The canary receives about 78% guest traffic and stable receives about 24%. A raw comparison attributes much of this mix difference to the build.

For each flow f, let w be the fraction of canary requests in that flow. Let p be a cell's observed failure rate. Compute the matched gap as the sum over flows of **w × (p_canary − p_stable)**. In effect, stable serves a hypothetical population with the same flow proportions as the canary. Displayed gaps are computed before rounding rates.

For each cell use q = (failures + 1) / (n + 2) in the variance estimate only. Sum w² × q × (1 − q) / (n + 2) over both builds and flows. The approximate interval is the gap plus or minus 1.96 standard errors. It treats flow weights as fixed and assumes independent attempts. Repeated users, changing time trends or unobserved confounders can invalidate the comparison. This is a diagnostic heuristic. It cannot establish causal impact on real users.

## Probe contracts

| Probe | Cost | Signals used in the decision |
| --- | ---: | --- |
| match_flows | 1 | Require 60 observations in every cell. A lower bound above +1 pp is adverse. Otherwise an interval contained in ±4 pp is aligned. Other intervals remain uncertain. |
| check_timeouts | 1 | Shared requires both timeout rates at least 6% and a difference at most 6 pp. Quiet requires both below 2%. Other patterns trigger a hold. |
| trace_errors | 1 | New requires stable below 1% and canary at least 2 pp higher. Quiet requires both below 1%. Other patterns trigger a hold. |
| replay_pairs | 3 | Replay every synthetic order on both handlers. Require at least 300 pairs, at least 2% lost successes and fewer than 0.5% gained successes to signal a regression. |

A regression requires new internal errors, paired harm and a gateway check. A shared timeout signal alongside the regression produces a compound finding. A traffic-mix finding requires quiet application errors, a quiet gateway, alignment, a raw gap of at least 3 pp in magnitude, a guest share shift of at least 20 pp and a reduction of at least 2 pp in absolute gap. An aligned shared timeout pattern with quiet application errors supports a gateway investigation. Read the verifier for the full precedence of these rules.

The campaign parser in the defective version converts a promotion ID to an integer for analytics. A legacy value such as `IN-7` fails conversion. Replay holds the simulated gateway response fixed, so it isolates the difference between the two functions. The replay tool evaluates **every order twice**. An approved routing simulation changes only the allocation that actually occurred. This is why a paired loss count can exceed the reduction in simulated failures.

## Planning with a budget

The training script generates a window for every case at seeds 0–11. The 12 undersized windows stop before planning. The other 84 observations become a joint frequency table over family, raw signal and tool signals. The training prior gives families equal weight. It is a property of the experiment.

1. Filter the table to rows consistent with the raw gap bucket and observed tool results.
2. Compute entropy H of the remaining family distribution in bits.
3. For each available tool, estimate the expected entropy after observing its possible signals. Rank by (H − expected H) / cost.
4. Prefer cheaper tools on ties, then break ties by name. When the table has no matching row, use the cheapest remaining check.
5. If both evidence paths are still open but the combined checks exceed the remaining budget, prioritize the shared checks first. The internal-error signal identifies whether matching or replay is needed.

A high information score means a check separates simulated families. It is neither a probability of a bug nor a guarantee of the shortest proof. The five-credit experiment tests this distinction.

In provider mode the current allowlist becomes a set of function schemas. Only one known tool with an empty argument object is accepted. The server reconstructs the evidence summary on each request, ignores free-form model text, and records a local fallback on failure. Each tool may run only once. The graph allows at most four tool calls and has a separate recursion cap.

## Storage and recovery

The run ID is also the LangGraph thread ID. A review calls `interrupt()` before any action. The decision endpoint restores the checkpoint using `Command(resume=...)`. The commit node creates a receipt keyed by run ID. A unique SQLite key prevents a second receipt. A process lock serializes reviews in the supported single-worker deployment.

The summary and checkpoint are separate durable writes. If commit completed but the UI snapshot did not, another review request recovers the saved result. The service also handles a checkpoint waiting at commit. A crash before the initial summary is written can leave an unlisted run. There is no multi-host transaction or external delivery guarantee.

| Method and path | Purpose |
| --- | --- |
| GET /api/config | Sample names and whether provider mode is configured |
| POST /api/runs | Create an investigation with sample, seed, mode, budget or csv_text |
| GET /api/runs | Retrieve the 50 most recent completed or paused runs |
| GET /api/runs/{id} | Retrieve one complete trace and any receipt |
| GET /api/runs/{id}/events | Download the original window as CSV |
| POST /api/runs/{id}/decision | Accept a single choice of approve or reject. A repeat returns HTTP 409. |

## Implementation references

The simulator, incident cases, planning logic, verifier, UI and tests were written for this project. It uses standard statistical methods and third-party libraries. The framework interfaces are documented in [LangGraph's overview](https://docs.langchain.com/oss/python/langgraph/overview), [persistence guide](https://docs.langchain.com/oss/python/langgraph/persistence) and [Groq's local tool calling guide](https://console.groq.com/docs/tool-use/local-tool-calling). Dependencies retain their own licenses.
