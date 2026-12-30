# A disposable checkout lab

The Kubernetes test runs two HTTP checkout handlers, an investigation API, Prometheus and Jaeger in one pod. This deliberately keeps the application endpoints on loopback and avoids a public ingress, a Kubernetes service account token or access to a production cluster. The two handlers are separate processes. They exercise different versions of the same checkout code.

## Run the integration test

Use a Linux terminal or WSL2 with Python 3.12, Docker, kind and kubectl. Start in the repository root with the virtual environment active. The first run downloads the node and telemetry images. The script creates a new kind cluster using a temporary kubeconfig, loads the locally built app image and forwards five ports on 127.0.0.1. It deletes that cluster on exit. Local Docker images can remain cached.

```bash
python -m pip install -r requirements-dev.txt
bash deploy/kind.sh test
```

Test mode enables a one-shot startup failure in the candidate container. A marker on the disposable pod's emptyDir survives the process exit. The script verifies exit code 30, exactly one restart and readiness before generating traffic. The lab also enables a fixed 40 ms delay on designated timeout replies. Normal serve mode enables neither fault. The fixture has no fault-control HTTP endpoint.

The first stage drives 2,400 actual HTTP requests with synthetic inputs. Stable receives 25% guest traffic, canary 75%. Every fifth guest checkout is declined in both handlers. No external payments are made. Prometheus scrapes the counters every two seconds.

| Check | Expected result |
| --- | --- |
| 1,200 requests | The matched interval is about ±5.56 percentage points. The graph pauses after spending two credits. |
| 2,400 requests | A second batch resumes the same run. The raw gap is 10 points. Matching gives a zero gap with an interval of about ±3.92 points. The agent attributes the difference to traffic mix. |
| Separate replayable case I | Approval reduces simulated failures. The next run retrieves the approved report. |
| Observability | Prometheus sees the diagnosis counter. Jaeger returns the investigation and both child spans under the same trace ID. |

Prometheus counters cannot reconstruct the original promotion code or gateway response. The first two checks use CSV mode and cannot propose a rollback. The approval and recall checks use a separate seeded incident.

## Paired HTTP replay

After the smoke test, the script runs [a second experiment](../scripts/fault_lab.py) inside the investigator container. It retains synthetic inputs and frozen gateway replies. Only when the planner buys replay does the tool send each input to both HTTP services. Labels stay in the test driver. No human decision is submitted for these experiments.

| Fault | Check |
| --- | --- |
| Invalid legacy campaign IDs | Replay detects 90 losses among 720 orders and waits for review. |
| Delayed timeout replies on one side | A hold prevents a traffic change. |
| Delayed timeout replies on both sides | The investigation identifies a shared gateway issue. |

A designated timeout is a delayed fixture response carrying a timeout outcome. The test checks actual elapsed time. It does not disconnect a real network or call a payment service. The startup restart is verified by the cluster driver independently of the checkout agent.

## Follow a live observation

While both fixtures are receiving synthetic traffic in serve mode, run `python -m scripts.watch` from a second terminal. The collector uses only the local Prometheus and investigation ports. It samples once per minute, submits a count-only window and supplies another delta only when the verifier requests more evidence. The printed ID stays the same. Open that investigation in History to see earlier steps.

For a custom local collector, start a CSV run with `recover` set to true. When status is `waiting`, POST the latest integer `revision` from the recovery object and a `csv_text` delta to `/api/runs/{run_id}/evidence`. Each new batch must contain both builds, use later minute buckets and stay inside the combined 20,000-event limit. Omit the CSV to stop collection. A stale revision returns 409. The public demo has no submission endpoint.

The graph accepts at most two additional batches within 240 seconds and retains the original credit limit. It archives previous checks and recomputes probes on the enlarged window. The local collector exits on completion or missing observations. Without an active collector the deadline is evaluated on the next read or submission. Escalation is an on-screen request for review. It sends no external notification.

## Inspect the running services

Run `bash deploy/kind.sh` without the test argument and leave the process open. In a second terminal with the virtual environment active, run `python -m scripts.cluster_smoke` once. Stop the first terminal with Ctrl+C when finished. The database and telemetry are temporary.

| Local endpoint | What to inspect |
| --- | --- |
| [Investigation UI](http://127.0.0.1:8000) | History, previous approvals and the trace ID under incident memory |
| [Prometheus](http://127.0.0.1:9090) | Query `sum by (build, result) (checkout_attempts_total)` or `crosscheck_investigations_total` |
| [Jaeger](http://127.0.0.1:16686) | Search service `canary-crosscheck` or paste the trace ID |
| Ports 8101 and 8102 | Stable and canary fixtures accept POST /attempt with flow, promo and gateway enums |

For a longer observation, run `python -m scripts.capture --minutes 2 --out capture.csv` while the handlers are receiving traffic. Import the CSV in the local UI. The collector samples one instant vector per minute. It expects one target per build with a start time and all flow/outcome counters initialized. It rejects missing series, changed start times, decreasing counters and windows over 20,000 events. These are bucketed counts, so row order within a minute carries no timing information. Scrape delays can shift events across adjacent buckets.

The standalone app exposes /metrics locally. Setting `OTEL_EXPORTER_OTLP_TRACES_ENDPOINT` to an authorized OTLP/HTTP trace receiver enables export. The Kubernetes manifest points it at Jaeger on the pod loopback interface. Instrumentation records planner, tool, signal, cost and verdict. No CSV rows, credentials, session IDs or order details are added to the spans. Public Render mode disables these endpoints and exports.
