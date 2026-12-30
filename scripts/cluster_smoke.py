"""Exercise real HTTP handlers, Prometheus, the graph, approval and Jaeger in a fresh lab."""

import time
from concurrent.futures import ThreadPoolExecutor

import httpx

from canarycrosscheck.lab import Window, as_csv
from scripts.capture import delta, snapshot


def wait(check):
    for _ in range(45):
        try:
            if result := check():
                return result
        except (httpx.HTTPError, ValueError, KeyError):
            pass
        time.sleep(1)
    raise RuntimeError(f"Timed out waiting for {check.__name__}")


def exercise(app, prom, jaeger, clients):
    # Force a large mix shift while holding failure rates within each flow constant.
    def send(item):
        index, guest_count = item
        for i in range(600):
            reply = clients[index].post(
                "/attempt",
                json={
                    "flow": "guest" if i < guest_count else "saved",
                    "promo": "17",
                    "gateway": "declined" if i < guest_count and i % 5 == 0 else "ok",
                },
            )
            reply.raise_for_status()

    before = wait(lambda: snapshot(prom))
    for expected_count, expected_code in [(1200, "hold"), (2400, "mix")]:
        with ThreadPoolExecutor(max_workers=2) as pool:
            list(pool.map(send, [(0, 150), (1, 450)]))

        def captured():
            now = snapshot(prom)
            rows = delta(before, now, 0)
            return rows if len(rows) == expected_count else None

        events = wait(captured)
        run = (
            app.post("/api/runs", json={"csv_text": as_csv(Window(events))})
            .raise_for_status()
            .json()
        )
        print("Prometheus input", len(events), "events", run["finding"]["title"], flush=True)
        assert run["finding"]["code"] == expected_code and not run["overview"]["replayable"]
    incident = app.post("/api/runs", json={"sample": "I", "budget": 4}).raise_for_status().json()
    assert incident["status"] == "pending" and incident["finding"]["code"] == "release"
    receipt = (
        app.post(f"/api/runs/{incident['run_id']}/decision", json={"choice": "approve"})
        .raise_for_status()
        .json()
    )
    assert receipt["receipt"]["simulation"]["after"] < receipt["receipt"]["simulation"]["before"]
    repeat = app.post("/api/runs", json={"sample": "I", "budget": 4}).raise_for_status().json()
    assert repeat["related"][0]["run_id"] == incident["run_id"]

    def scrapes():
        data = (
            prom.get("/api/v1/query", params={"query": "crosscheck_investigations_total"})
            .raise_for_status()
            .json()
        )
        return sum(float(r["value"][1]) for r in data["data"]["result"]) >= 3

    def traced():
        data = jaeger.get("/api/traces/" + incident["trace_id"]).raise_for_status().json()["data"]
        names = {span["operationName"] for trace in data for span in trace["spans"]}
        return (
            names
            if {"investigate", "probe.replay_pairs", "probe.check_timeouts"} <= names
            else None
        )

    wait(scrapes)
    print("Approved, retrieved prior incident and found Jaeger spans", sorted(wait(traced)))


if __name__ == "__main__":
    from contextlib import ExitStack

    with ExitStack() as stack:
        app, prom, jaeger, *clients = [
            stack.enter_context(
                httpx.Client(base_url=f"http://127.0.0.1:{port}", timeout=15, trust_env=False)
            )
            for port in [8000, 9090, 16686, 8101, 8102]
        ]
        exercise(app, prom, jaeger, clients)
