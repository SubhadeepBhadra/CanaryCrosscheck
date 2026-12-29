# CanaryScope

**Should a checkout release be rolled back?** A new build can look worse simply because it serves more guest checkouts. It can also look healthy while breaking valid promotions. CanaryScope investigates both cases using a LangGraph agent, four LangChain tools and a human review step.

In the first sample the failure gap falls from **+6.15 percentage points to +0.01** after matching the traffic mix. In the third sample, a raw gap of only **+1.21 points** hides a regression that breaks **627 of 6,000** paired orders.

[Open the recorded cases](docs/index.html) by downloading the HTML and opening it in a browser. The viewer requires no network. The Python app below runs new investigations.

![CanaryScope reviewing 6,000 simulated checkouts and showing the result of an approved sandbox rollback](docs/dashboard.png)

## Public demo on Render

[Deploy to Render](https://render.com/deploy?repo=https://github.com/SubhadeepBhadra/CanaryScope) uses the included free web service definition. No database, credit-based model or API key is needed.

The hosted app runs the graph on demand for all eight synthetic scenarios. Each browser session gets separate temporary SQLite files. The public API rejects CSV imports and hosted model requests. Select **C**, keep seed **42** and click **Run investigation**. Approve the simulation to see what happens to the 6,000 orders.

The public demo keeps up to 48 browser sessions and allows 30 runs per session. It discards inactive sessions after an hour on the next request. History can also disappear on restart or eviction. Export a run to keep it. A free instance may take time to wake up after inactivity.

Render supplies the HTTPS hostname automatically. For another HTTPS host, set `CANARY_PUBLIC_HOST` to its exact hostname and run one worker. The readiness endpoint is `/healthz`.

## Run locally

Use Python 3.12. On Windows, extract the project and double-click **run.bat**. The launcher creates a virtual environment, installs dependencies and starts the server. You can also run these commands in PowerShell from the project directory.

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m uvicorn canaryscope.api:create_app --factory
```

On macOS or Linux, use a terminal.

```sh
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m uvicorn canaryscope.api:create_app --factory
```

Open [the lab](http://127.0.0.1:8000) or [the interactive API](http://127.0.0.1:8000/docs). Stop the server with Ctrl+C. The first visit creates a local sample if history is empty. The default planner needs no key. Package installation needs an internet connection.

## A two-minute walkthrough

Use seed **42** and six credits. Expand any step in **Agent trace** for its observation, planner and selection scores.

| Case | What to inspect |
| --- | --- |
| A · Uneven traffic | Compare the raw alert with the flow table. The two builds received very different proportions of guest users. |
| B · Broken promotion parser | See how a hyphenated campaign ID produces an internal error. Try five credits next. |
| C · Hidden regression | The 3-point rule misses the bug. Approve locally to replay the original allocation against all-stable traffic. Failures change from 678 to 507. |
| D · Shared gateway fault | Timeouts affect both builds. A release reversal alone cannot repair the gateway. |
| E · Two simultaneous faults | Approve the simulation. Even after the code change is removed, 1,026 checkouts fail. |
| F · Clean release | The run finishes without an approval request. |
| G · Early rollout | The sample-size check stops the graph without spending a credit. |
| H · No overlapping traffic | There are no saved orders on one side and no guest orders on the other. The agent refuses to extrapolate. |

**History** keeps the last 50 runs visible. Restart the server with a review pending, reopen it and reject the proposal. Decisions are stored in SQLite. An approval writes a local ticket and, where appropriate, computes a rerouting simulation. No payment, deployment or issue tracker is connected.

## How it works

```mermaid
flowchart TD
    A["Synthetic window or CSV"] --> V{"Verify evidence"}
    V -->|"More evidence needed"| P["Select one eligible tool"]
    P --> T["Run a LangChain tool"]
    T -->|"Record result and cost"| V
    V -->|"Steady or insufficient"| S["Close with report"]
    V -->|"Action supported"| H["Pause at SQLite checkpoint"]
    H -->|"Human approval"| C["Save local ticket and any replay result"]
    H -->|"Human rejection"| R["Record rejection only"]
```

The local planner estimates information gain per credit from an empirical frequency table. It changes its next query based on the observed results. The optional Groq planner selects from the same read-only tools. A separate policy verifies the evidence. The planner never receives a case name or an expected answer.

[Architecture and formulas](docs/design.md) · [Experiments and failure analysis](docs/evaluation.md) · [Sample CSV](examples/traffic.csv)

## Optional live tool calling

Set **GROQ_API_KEY** in the server environment before starting the app. Select **Groq · tool calling** in the planner menu. The default model is `llama-3.3-70b-versatile`. Set `GROQ_MODEL` to override it with a tool-capable Groq model. Keep credentials out of files and version control.

In PowerShell 7, the following commands read a key without printing it and exercise the provider on synthetic cases. Activate the virtual environment first or use the full Python path above.

```powershell
$env:GROQ_API_KEY = Read-Host "Groq API key" -MaskInput
.\.venv\Scripts\python.exe -m scripts.live_check
.\.venv\Scripts\python.exe -m uvicorn canaryscope.api:create_app --factory
```

This mode sends aggregate failure rates, costs, tool descriptions and previous numerical summaries to Groq. Provider charges may apply. A timeout or invalid tool call switches the remaining steps to local planning and marks the trace. A successful finding alone does not prove that a provider answered. Check the source of every step. The included provider tests use mocked HTTP responses.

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
python -m ruff check canaryscope scripts tests
python -m scripts.train
python -m scripts.benchmark
python -m scripts.playback
```

Training regenerates the local frequency table. Restart the server after retraining. Playback creates a single HTML file in `docs/` using eight new runs and recorded local approvals. It uses temporary storage. It does not read the app's history.

A Dockerfile is included for a local container.

```sh
docker build -t canaryscope .
docker run --rm -p 127.0.0.1:8000:8000 -v canary-data:/data canaryscope
```

## Operating boundaries

Without a public hostname, the app runs as a single-user lab. Keep this local mode on one worker and bind to loopback. There is no user authentication. Use synthetic or de-identified data only. The app retains imports, decisions and graph checkpoints under `data/` or `CANARY_DATA`. These local stores are unencrypted. Keep the same version of the simulator when resuming a run because seeded windows are reconstructed from code. Use a new data directory after changing the simulator.

The benchmark measures behavior on a controlled simulator. Its rates and thresholds are illustrative. [Evaluation notes](docs/evaluation.md) document the remaining false holds, a cost-sensitive planning failure and how to reproduce both.
