"""Turn consecutive Prometheus scrapes into bounded, minute-bucketed checkout events."""

import argparse
import math
import time
from dataclasses import dataclass
from itertools import product
from pathlib import Path

import httpx

from canarycrosscheck.lab import BUILDS, FLOWS, MAX_ROWS, OUTCOMES, Event, Window, as_csv

QUERY = '{job="checkout",__name__=~"checkout_attempts_total|checkout_start_seconds"}'
KEYS = set(product(BUILDS, FLOWS, OUTCOMES))


@dataclass
class Snapshot:
    starts: dict
    counts: dict
    times: dict


def snapshot(client):
    response = client.get("/api/v1/query", params={"query": QUERY})
    response.raise_for_status()
    data = response.json()
    if data["status"] != "success" or data["data"]["resultType"] != "vector":
        raise ValueError("Expected an instant vector")
    counts, starts, times = {}, {}, {}
    for row in data["data"]["result"]:
        labels = row["metric"]
        build = labels["build"]
        value = float(row["value"][1])
        if not math.isfinite(value) or value < 0 or build not in BUILDS:
            raise ValueError("Invalid checkout sample")
        if labels["__name__"] == "checkout_start_seconds":
            if build in starts:
                raise ValueError("Expected one target per build")
            starts[build] = value
            times[build] = float(row["value"][0])
        else:
            key = (build, labels["flow"], labels["result"])
            if key in counts or key not in KEYS or not value.is_integer():
                raise ValueError("Invalid series or duplicate target")
            counts[key] = int(value)
    if set(counts) != KEYS or set(starts) != set(BUILDS):
        raise ValueError("Missing series. Check both checkout targets and wait for a scrape.")
    return Snapshot(starts, counts, times)


def delta(before, after, minute, remaining=MAX_ROWS):
    if before.starts != after.starts or any(after.times[b] <= before.times[b] for b in BUILDS):
        raise ValueError("Checkout target restarted or observation time did not advance")
    changes = {key: after.counts[key] - before.counts[key] for key in KEYS}
    if min(changes.values()) < 0 or sum(changes.values()) > remaining:
        raise ValueError("Counter reset or too many events")
    return [Event(minute, *key) for key, n in sorted(changes.items()) for _ in range(n)]


def collect(client, minutes):
    events = []
    previous = snapshot(client)
    for minute in range(minutes):
        time.sleep(60)
        current = snapshot(client)
        events.extend(delta(previous, current, minute, MAX_ROWS - len(events)))
        previous = current
    if {event.build for event in events} != set(BUILDS):
        raise ValueError("Expected traffic on both builds")
    return as_csv(Window(events))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--minutes", type=int, choices=range(1, 21), default=20)
    parser.add_argument("--out", type=Path, default=Path("capture.csv"))
    args = parser.parse_args()
    with httpx.Client(base_url="http://127.0.0.1:9090", trust_env=False) as client:
        args.out.write_text(collect(client, args.minutes), encoding="utf8")
