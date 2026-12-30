"""A second checkout generator. Only the data types are shared with the training lab."""

import random

from canarycrosscheck.lab import Event, Order, Window

# Fixed before scoring. A hold is correct when traffic cannot justify a direction.
EXPECTED = {
    "stale_cache": "release",
    "retry_key": "release",
    "cache_and_bursts": "compound",
    "regional_bursts": "gateway",
    "traffic_wave": "mix",
    "equal_builds": "steady",
    "telemetry_loss": "hold",
    "opposing_effects": "hold",
}


def make_window(fault, seed):
    if fault not in EXPECTED:
        raise ValueError("Unknown experiment")
    rng = random.Random(seed)
    burst = rng.randrange(3, 7)
    affected = rng.uniform(0.09, 0.18)
    events, orders = [], []

    def run_new(order):
        if order.gateway == "timeout":
            return order.gateway
        if fault in {"stale_cache", "cache_and_bursts"} and order.promo == "expired":
            return "declined"
        if fault == "retry_key" and order.promo == "retry":
            return "error"
        if fault == "opposing_effects" and order.promo == "swap":
            return "ok" if order.gateway == "declined" else "declined"
        return order.gateway

    for minute in range(20):
        # Request rates change during the window. No calls to the primary simulator.
        for build in ("stable", "canary"):
            new = build == "canary"
            if fault == "telemetry_loss" and new and minute >= 1:
                continue
            for _ in range(rng.randint(130, 210)):
                guest_rate = 0.4 if minute < 10 else 0.6
                if fault == "traffic_wave":
                    guest_rate += 0.27 if new else -0.27
                guest = rng.random() < guest_rate
                flow = "guest" if guest else "saved"
                reply = "declined" if rng.random() < (0.14 if guest else 0.01) else "ok"
                promo = ""
                if fault in {"regional_bursts", "cache_and_bursts"}:
                    if minute in (burst, burst + 9) and rng.random() < 0.45:
                        reply = "timeout"
                if guest and minute >= 5 and rng.random() < affected:
                    promo = "expired"
                if fault == "retry_key" and not guest and rng.random() < affected:
                    promo = "retry"
                if fault == "opposing_effects" and rng.random() < affected:
                    promo = "swap"
                    reply = rng.choice(("ok", "declined"))
                order = Order(flow, promo, reply)
                orders.append(order)
                events.append(Event(minute, build, flow, run_new(order) if new else reply))
    if fault == "telemetry_loss":
        return Window(events)
    return Window(events, orders, run_new)
