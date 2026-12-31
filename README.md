# CanaryCrosscheck

[Recorded v3 demo](docs/index.html) · [New evaluation](docs/experiments.md) · [Hosted v2](https://canaryscope.onrender.com/) · [Architecture](docs/design.md) · [Kubernetes lab](docs/lab.md)

A checkout release starts rejecting valid promotions. The dashboard counts them as ordinary declines. There are no exceptions to trace. With only enough time for two checks, which evidence should an investigator collect?

CanaryCrosscheck uses LangGraph to choose a diagnostic tool, observe its result and decide whether to keep investigating. Four read-only LangChain tools compare traffic, inspect errors, localize gateway outages and replay identical orders. A separate verifier checks the evidence and a person reviews any proposed action. The app only simulates traffic changes.

## Groq planning in 3.1

The planner validates one read-only choice at a time. An invalid response gets one correction request before local fallback. The dashboard, terminal and upload report identify which selection succeeded, how many requests it used and which response was rejected. The original report format did not distinguish these errors.

If you already have a private `.env`, copy it into the freshly extracted folder next to **Run-Groq.bat**. Keep your original folder for its local history.

## Windows quick start

[Start here for the full setup](START-HERE.md). Extract the ZIP and create a file named `.env` beside `Run-Groq.bat`. Add `GROQ_API_KEY=` followed by your Groq key. Leave the bundled `.env.example` blank. The launcher reads the file and never modifies it.

- **Run-Groq.bat** checks your model access, sends synthetic summaries to Groq, investigates case I, saves a limited startup report and opens the local dashboard. Provider usage counts toward your quota.
- **Make-Upload.bat** makes a shareable project ZIP without contacting any provider. Share only `CanaryCrosscheck-Upload.zip`. Your configured working folder contains secrets.
- **run.bat** starts the local planners without loading your key.

The downloaded distribution includes the server, dashboard, test suite, reference experiments and deployment files. It runs independently of the older standalone launcher. The optional Kubernetes lab has its own requirements.

## Try early rollout recovery

This download contains v3.1. Run it locally or download [the offline HTML recording](docs/index.html) and open it in a browser. The hosted demo still runs the earlier version.

1. Choose **G · Early rollout**, seed **42**, **4 credits**, and **Learned · bandit**. Leave **Follow the early rollout** on.
2. Open **Evidence collection**. The same LangGraph investigation follows a deterministic stream from 180 to 540 to 1,800 orders. Earlier observations stay in its history.
3. Open **Agent trace**. Replay finds 173 orders that would fail only on the new build. The next check rules out a shared timeout. **Compare planners** shows why the fixed priority runs out of affordable checks.
4. Approve the simulation. Only a subset of those 173 orders went to the canary. Moving that subset back to stable reduces simulated failures from 167 to 126.

![Early rollout investigation with three planners, evidence collection and learned scores](docs/recovery.png)

## What changed in v3?

The learned planner scores eligible checks using past outcomes from offline training. The verifier still controls the finding. In a separate validation set, **Require paired confirmation** caught 25 cases where gains and losses on different orders hid a defect. For the learned planner it raised exact matches from 170 to 196 of 200 at six credits. At four credits, more holds lowered exact matches from 165 to 119. The other planners tied at six credits. [Read the failure analysis, model limits and raw results](docs/experiments.md).

The [Kubernetes lab](docs/lab.md) now verifies a single candidate restart, delayed replies, real HTTP replay and the same investigation resuming after a second Prometheus scrape. All failure experiments use disposable fixtures.

## Try the silent failure

1. In the [demo](https://canaryscope.onrender.com/), choose **I · Silent promotion declines**, seed **42**, **4 credits** and **Adaptive**. Run the investigation.
2. Click **Compare planners**. The fixed order spends three credits on cheap checks. It cannot afford a three-credit replay. Adaptive planning buys replay first and checks the gateway. On the same 6,000 orders, **633 valid checkouts fail only on the new build**.
3. Approve the simulation. Failures fall from **578 to 418** when the orders actually assigned to the canary move to stable. Run the case again. **Incident memory** links the earlier approval and its evidence. A fresh decision is still required.

![Comparison of two planners, replay evidence and an earlier approval](docs/dashboard.png)

## Earlier benchmark on the original simulator

Expected diagnoses on the same 300 synthetic windows per row, with 25 seeds for each of 12 cases. Four cases were excluded from the training table. The strongest fixed result is selected retrospectively from all 24 priorities.

| Credits | Fixed order in app | Best fixed order | Adaptive |
| ---: | ---: | ---: | ---: |
| 4 | 173 | 200 | 298 |
| 5 | 248 | 248 | 298 |
| 6 | 298 | 298 | 298 |

A separate [CPU model run](docs/qwen.csv) compared Qwen2.5-0.5B-Instruct, adaptive and fixed selection on 24 additional windows per budget. The methods tied at six credits. [See the results, costs and two misses](docs/evaluation.md). Credits represent diagnostic weights. These experiments do not establish production accuracy or the performance of a hosted language model.

## Public demo on Render

The hosted public demo runs the adaptive, fixed and Groq planners. The learned planner and recovery controls are available locally in this download. Each browser gets separate temporary SQLite storage. It rejects CSV imports. Public Groq is limited to one investigation per browser session. Prometheus and trace export are limited to the local lab. No credentials are required from the browser.

The service retains up to 48 browser sessions and 30 investigations per session. It clears idle sessions after one hour on the next request. Restarting the service or evicting a session clears its history. Export a run you want to keep. The free instance may need time to wake up.

Render supplies the HTTPS hostname automatically. On another HTTPS host set `CANARY_PUBLIC_HOST` to its exact hostname and use a single worker.

## Run locally

Use Python 3.12 through 3.14. On Windows, extract the project and double-click **run.bat**. The launcher creates a virtual environment, installs dependencies and starts the server. You can also run these commands in PowerShell from the project directory.

```powershell
py -3.14 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m uvicorn canarycrosscheck.api:create_app --factory
```

On macOS or Linux, use a terminal.

```sh
python3.14 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m uvicorn canarycrosscheck.api:create_app --factory
```

Open [the lab](http://127.0.0.1:8000) or [the interactive API](http://127.0.0.1:8000/docs). Stop the server with Ctrl+C. The first visit creates a local sample if history is empty. The default planner needs no key. Package installation needs an internet connection.

## Other cases to try

Use seed **42** and six credits. Expand any step in **Agent trace** for its observation, planner and selection scores.

| Case | What to inspect |
| --- | --- |
| A · Uneven traffic | Compare the raw alert with the flow table. The two builds received very different proportions of guest users. |
| B · Broken promotion parser | See how a hyphenated campaign ID produces an internal error. Try five credits next. |
| C · Hidden regression | The 3-point rule misses the bug. Approve locally to replay the original allocation against all-stable traffic. Failures change from 678 to 507. |
| D · Shared gateway fault | Timeouts affect both builds. A release reversal alone cannot repair the gateway. |
| E · Two simultaneous faults | Approve the simulation. Even after the code change is removed, 1,026 checkouts fail. |
| F · Clean release | The run finishes without an approval request. |
| G · Early rollout | Turn off follow-up to stop at the sample check, or follow the seeded rollout to resume twice. |
| H · No overlapping traffic | There are no saved orders on one side and no guest orders on the other. The agent refuses to extrapolate. |
| I · Silent promotion declines | A valid order becomes a decline. At four credits, compare adaptive replay with fixed ordering. |
| J · One-minute outage | Inspect the spike minute in the gateway probe. |
| K · One-sided timeouts | The agent holds because only the canary sees the spike. |
| L · Overlapping silent faults | Replay identifies the decline bug. A shared gateway spike remains after rerouting. |

**History** keeps the last 50 runs visible. Restart the server with a review pending, reopen it and reject the proposal. Decisions are stored in SQLite. An approval writes a local ticket and, where appropriate, computes a rerouting simulation. No real payments, deployments or issue trackers are changed.

## How it works

```mermaid
flowchart TD
    A["Synthetic window or CSV"] --> V{"Verify evidence"}
    V -->|"More traffic can help"| W["Pause for the next batch"]
    W -->|"Refresh evidence within budget"| V
    V -->|"Another check needed"| P["Select one eligible tool"]
    P --> T["Run a LangChain tool"]
    T -->|"Record result and cost"| V
    V -->|"Finding ready"| M["Retrieve reviewed incidents"]
    M -->|"Steady or insufficient"| S["Close with report"]
    M -->|"Action supported"| H["Pause at SQLite checkpoint"]
    H -->|"Human approval"| C["Save local ticket and any replay result"]
    H -->|"Human rejection"| R["Record rejection only"]
```

The adaptive planner estimates information gain per credit from an empirical frequency table. It changes its next query based on the observed results. The optional Groq planner selects from the same read-only tools. A separate policy verifies the evidence. The planner never receives a case name or an expected answer.

[Architecture and formulas](docs/design.md) · [Experiments and failure analysis](docs/evaluation.md) · [Sample CSV](examples/traffic.csv)

## Optional live tool calling

Use `py -3.14 -I start.py groq` in PowerShell or `python3.14 -I start.py groq` in a compatible terminal. This starts the same live demo as the Windows launcher. The optional `GROQ_MODEL` setting overrides the default `openai/gpt-oss-120b` served by Groq. You do not need any other provider key. For available options see [Groq tool use](https://console.groq.com/docs/tool-use/overview) and [model changes](https://console.groq.com/docs/deprecations).

The local file is read only when explicitly running a Groq entry point. The raw Uvicorn factory uses process variables and does not load the file. Public demo mode allows Groq investigations with a server-side key and limits each browser session to one Groq investigation. From an activated virtual environment, `python -m scripts.live_check` runs two additional synthetic windows with your Groq key. Optional command-line benchmarks prioritize an existing process key and use the local file otherwise.

This mode sends aggregate failure rates, costs, tool descriptions and previous numerical summaries to Groq. Provider charges may apply. A malformed tool choice gets one retry. A second failure, a timeout, an access issue or a quota error switches the remaining steps to local planning. Each retry uses a separate provider request. A successful finding alone does not prove that a provider answered. Check the source of every step. The provider unit tests use mocked HTTP responses. Run `python -m scripts.compare --llm groq --budgets 4` for an optional strict live test with your own credentials. This sends multiple requests and exits on provider failure. The included Qwen results used local CPU inference.

## Import and inspect events

Select **Import CSV** and choose the sample file or a UTF-8 file of at most 20,000 events and 900 KB in the UI. No extra columns are accepted.

```csv
minute,build,flow,result
0,stable,saved,ok
0,canary,guest,declined
```

| Column | Allowed values |
| --- | --- |
| minute | 0 through 19 |
| build | stable, canary |
| flow | saved, guest |
| result | ok, declined, timeout, error |

Each row is a checkout attempt. The two rows illustrate the schema only. The analyzer needs 300 events per build and matching needs 60 per flow on both builds. CSV events have no executable handler or frozen dependency reply. The app cannot authorize a simulated rollback from CSV data alone.

## Develop and verify

Run the following in an activated environment. On Windows you can replace `python` with `.\.venv\Scripts\python.exe`.

```sh
python -m pip install -r requirements-dev.txt
python -m pytest -q
python -m ruff check canarycrosscheck scripts tests
python -m scripts.train
python -m scripts.train_bandit
python -m scripts.benchmark
python -m scripts.playback
```

Training regenerates the local frequency table and offline bandit model. Restart the server after retraining. Playback creates a single HTML file in `docs/` using twelve new runs and recorded local approvals. It uses temporary storage. It does not read the app's history.

A Dockerfile is included for a local container.

```sh
docker build -t canarycrosscheck .
docker run --rm -p 127.0.0.1:8000:8000 -v canary-data:/data canarycrosscheck
```

## Operating boundaries

Without a public hostname, the app runs as a single-user lab. Keep this local mode on one worker and bind to loopback. There is no user authentication. Use synthetic or de-identified data only. The app retains imports, decisions and graph checkpoints under `data/` or `CANARY_DATA`. These local stores are unencrypted. Keep the same version of the simulator when resuming a run because seeded windows are reconstructed from code. Use a new data directory after changing the simulator.

To exercise the HTTP checkout handlers, Prometheus, Jaeger and checkpointed approval together, follow the [disposable Kubernetes lab](docs/lab.md). The local lab requires Docker, kind and kubectl. The live demo does not require any of these tools.
