"""Follow one investigation using a bounded series of local Prometheus deltas."""

import time

import httpx

from canarycrosscheck.lab import BUILDS, MAX_ROWS, Window, as_csv
from scripts.capture import delta, snapshot


def submit(app, events, prior=None):
    text = as_csv(Window(events)) if events else None
    if prior is None:
        if not text:
            raise ValueError("Initial scrape contained no traffic.")
        path, body = "/api/runs", {"csv_text": text, "recover": True}
    else:
        path = f"/api/runs/{prior['run_id']}/evidence"
        body = {"revision": prior["recovery"]["revision"], "csv_text": text}
    run = app.post(path, json=body).raise_for_status().json()
    print(run["run_id"], run["status"], run["finding"]["detail"], flush=True)
    return run


def follow(app, prom, pause=time.sleep):
    # Keep the baseline until both targets have new observations. A skipped interval
    # must not silently drop a one-sided delta from the investigation.
    previous = snapshot(prom)
    run, remaining = None, MAX_ROWS
    for minute in range(4):
        if run and run["status"] != "waiting":
            return run
        pause(60)
        try:
            current = snapshot(prom)
            batch = delta(previous, current, minute, remaining)
        except (httpx.HTTPError, ValueError, KeyError):
            if run:
                submit(app, [], run)
            raise
        if {e.build for e in batch} != set(BUILDS):
            if run:
                return submit(app, [], run)
            continue
        run = submit(app, batch, run)
        remaining -= len(batch)
        previous = current
    if not run:
        raise ValueError("No usable traffic on both builds.")
    return submit(app, [], run) if run["status"] == "waiting" else run


if __name__ == "__main__":
    with (
        httpx.Client(base_url="http://127.0.0.1:8000", trust_env=False, timeout=15) as app,
        httpx.Client(base_url="http://127.0.0.1:9090", trust_env=False) as prom,
    ):
        follow(app, prom)
