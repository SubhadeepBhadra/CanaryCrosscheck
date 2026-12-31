# Design notes

## What the agent decides

A FastAPI request supplies either a simulator case and seed or validated event rows. The service constructs a fixed window and binds four LangChain tools to it. The LangGraph state contains the aggregate overview, budget, plan, observations, finding and eventual receipt. The planner sees observations and allowed tools. The case identifier and expected answers stay outside its input. The verifier routes a finished diagnosis through an advisory retrieval step before review or completion.

The agent chooses **which observation to buy next**. A separate verifier decides whether the measured observations justify a conclusion. The human decides whether to record an action. This separates a fallible tool choice from the authority to act.

| Module | Responsibility |
| --- | --- |
| canarycrosscheck/lab.py | Generate orders, run the two checkout handlers, validate CSV and compute raw rates. |
| canarycrosscheck/probes.py | Bind four zero-argument LangChain tools to a window. Each returns a finite signal and measured values. |
| canarycrosscheck/planner.py | Rank checks by expected information, use a fixed order or request a Groq decision. |
| canarycrosscheck/groq_selection.py | Validate one model choice and ask for a correction on a malformed response. |
| canarycrosscheck/attempts.py | Restrict diagnostic output to known attempt methods and result categories. |
| canarycrosscheck/policy.py | Apply support, effect-size, consistency and cost constraints. |
| canarycrosscheck/workflow.py | Compile the state graph and route between verification, planning, execution and human review. |
| canarycrosscheck/service.py | Manage run IDs, SQLite checkpoints, review recovery and idempotent receipts. |
| canarycrosscheck/api.py | Validate inputs and expose runs, decisions, events and the browser client. |
| canarycrosscheck/memory.py | Rank prior approved reports by agreement on measured signals and proximity in failure rates. |
| canarycrosscheck/telemetry.py | Collect aggregate Prometheus counters and OpenTelemetry spans. |
| canarycrosscheck/checkout.py | Run one version of the HTTP checkout fixture inside the cluster. |

## Additional paths in v3

[Recovery](../canarycrosscheck/recovery.py) routes a recoverable hold to a dedicated LangGraph interrupt. On resume, tools bind to the enlarged window. Expired claims, missing traffic and spent budgets cannot authorize a rollback. A separate interrupt retains the human review boundary. [The lab guide](lab.md) covers the collector contract.

[The offline bandit](../canarycrosscheck/bandit.py) chooses a probe using a frozen table. Confirmation is an independent verifier option. The [evaluation](experiments.md) explains the reward, held-out data and the credit trade-off.

## Why matching matters

A failure means any outcome other than `ok`. In case A, guest checkouts decline more frequently even when both builds run identical code. The canary receives about 78% guest traffic and stable receives about 24%. A raw comparison attributes much of this mix difference to the build.

For each flow f, let w be the fraction of canary requests in that flow. Let p be a cell's observed failure rate. Compute the matched gap as the sum over flows of **w × (p_canary − p_stable)**. In effect, stable serves a hypothetical population with the same flow proportions as the canary. Displayed gaps are computed before rounding rates.

For each cell use q = (failures + 1) / (n + 2) in the variance estimate only. Sum w² × q × (1 − q) / (n + 2) over both builds and flows. The approximate interval is the gap plus or minus 1.96 standard errors. It treats flow weights as fixed and assumes independent attempts. Repeated users, changing time trends or unobserved confounders can invalidate the comparison. This is a diagnostic heuristic. It cannot establish causal impact on real users.

## Probe contracts

| Probe | Cost | Signals used in the decision |
| --- | ---: | --- |
| match_flows | 1 | Require 60 observations in every cell. A lower bound above +1 pp is adverse. Otherwise an interval contained in ±4 pp is aligned. Other intervals remain uncertain. |
| check_timeouts | 1 | Inspect minutes with ≥30 requests per build. A spike ≥25% on one side and <5% on the other triggers a hold. A simultaneous ≥25% spike or ≥6% overall on both sides is shared if the overall gap is ≤6 pp. Otherwise both totals must be below 2% for a quiet result. All other patterns cause a hold. |
| trace_errors | 1 | New requires stable below 1% and canary at least 2 pp higher. Quiet requires both below 1%. Other patterns trigger a hold. |
| replay_pairs | 3 | Replay every synthetic order on both handlers. Require at least 300 pairs, at least 2% lost successes and fewer than 0.5% gained successes to signal a regression. |

A regression requires paired harm and a gateway check. A promotion defect can appear as a business decline even with quiet internal errors. A quiet error check therefore leaves replay available until other evidence rules it out. A shared timeout signal alongside the regression produces a compound finding. A traffic-mix finding requires quiet application errors, a quiet gateway, alignment, a raw gap of at least 3 pp in magnitude, a guest share shift of at least 20 pp and a reduction of at least 2 pp in absolute gap. An aligned shared timeout pattern with quiet application errors supports a gateway investigation. Read the verifier for the full precedence of these rules.

The campaign parser in the defective version converts a promotion ID to an integer for analytics. A legacy value such as `IN-7` fails conversion. Replay holds the simulated gateway response fixed, so it isolates the difference between the two functions. The replay tool evaluates **every order twice**. An approved routing simulation changes only the allocation that actually occurred. This is why a paired loss count can exceed the reduction in simulated failures.

## Planning with a budget

The training script generates a window for the eight original cases A–H at seeds 0–11. The 12 undersized windows stop before planning. The other 84 observations become a joint frequency table over family, raw signal and tool signals. The training prior gives families equal weight. It is a property of the experiment.

1. Filter the table to rows consistent with the raw gap bucket and observed tool results.
2. Compute entropy H of the remaining family distribution in bits.
3. For each available tool, estimate the expected entropy after observing its possible signals. Rank by (H − expected H) / cost.
4. Prefer cheaper tools on ties, then break ties by name. When the table has no matching row, use the cheapest remaining check.
5. Before ranking, reserve the cheap common checks if both evidence paths exceed the remaining budget. The local planner makes an exception at the last opportunity to buy paired replay plus any outstanding gateway check. It takes that route if the gap is at least +3 pp with a guest share increase below 20 pp, or if a flat gap hides a guest share drop of at least 20 pp. The overview supplies aggregate routing shares. The more expensive matching tool computes within-flow failure rates and intervals. The exception applies before matching and before a new error signal has already made replay necessary.
6. The fixed baseline takes the first eligible check in the order errors, timeouts, matching, replay. Both planners use the same cost cap and stopping rules. Changing the order can change which checks fit.

A high information score means a check separates simulated families. It is neither a probability of a bug nor a guarantee of the shortest proof. The five-credit experiment tests this distinction.

## Recovery from malformed model choices

1. The evidence policy supplies the eligible tools. The planner excludes completed checks and checks that exceed the remaining budget. It disables parallel calls and requests a single function call with an empty argument object.
2. If Groq returns an invalid selection, the planner records a fixed error category. No tool executes and the credit balance stays unchanged. The second request carries the same observations and budget. No text from the rejected response is sent back.
3. For the two GPT-OSS models, the second request uses [Groq strict structured output](https://console.groq.com/docs/structured-outputs) with one required field. Its allowed values are exactly the remaining tool names. The request omits function definitions because the two response modes are separate. Other configured models receive one corrected native request.
4. The application validates the response again, then the graph runs a single eligible probe. The model cannot execute a tool, approve an action or increase the budget. When both attempts fail, the local planner finishes the investigation. Access errors, timeouts, refusals and quota errors skip retries.
5. The graph executes at most four probes. An investigation uses at most eight planner requests plus the initial model check. The report records method and outcome for each attempt. Reports from earlier versions lack this information, so their request and retry counts are unknown.

The regression suite simulates failures during the second decision of case I. The first probe checks the gateway. When the corrected choice is paired replay, the verifier identifies 633 losses in 6,000 synthetic orders. The two probes cost four credits. The extra selection request consumes no diagnostic credit. The simulation remains paused for a person to approve or reject.

## Incident memory

After verification, the retrieval node reads up to 50 recently approved investigations from the same SQLite store. It requires at least two shared probe signals, agreement on every shared signal and no more than five percentage points of difference in either build’s failure rate. Silent declines are distinguished from internal errors. It ranks by the number of shared probes, then by the larger of the two rate differences, showing up to three results. The links and prior simulation outcomes are frozen in the current checkpoint. Retrieval can miss plausible incidents. Approval records are context for a reviewer and never become training labels or model input.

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
| POST /api/runs/{id}/compare | Compare adaptive and fixed planning without creating a second history record or calling a hosted model |
| GET /metrics | Local-only counts of diagnoses, spent credits and probe latency histograms |
| POST /api/runs/{id}/decision | Accept a single choice of approve or reject. A repeat returns HTTP 409. |

## Implementation references

The simulator, incident cases, planning logic, verifier, UI and tests were written for this project. It uses standard statistical methods and third-party libraries. The framework interfaces are documented in [LangGraph's overview](https://docs.langchain.com/oss/python/langgraph/overview), [persistence guide](https://docs.langchain.com/oss/python/langgraph/persistence) and [Groq's local tool calling guide](https://console.groq.com/docs/tool-use/local-tool-calling). Dependencies retain their own licenses.
