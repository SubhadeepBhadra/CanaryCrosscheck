"""Run inside the disposable investigator pod. No route accepts an experiment name."""

from collections import Counter
from contextlib import ExitStack
from dataclasses import asdict
from time import perf_counter

import httpx

from canarycrosscheck.lab import BUILDS, Event, Order, Window
from canarycrosscheck.workflow import build_graph, initial


def attempt(client, order):
    start = perf_counter()
    result = client.post("/attempt", json=asdict(order)).raise_for_status().json()["result"]
    if order.gateway == "timeout":
        # A real sleep in the fixture, not just a timeout label.
        assert perf_counter() - start >= 0.035
    return result


class HTTPWindow(Window):
    def __init__(self, clients, traffic):
        self.clients = clients
        self.replays = 0
        events, orders = [], []
        for index, order in traffic:
            result = attempt(clients[index], order)
            events.append(Event(0, BUILDS[index], order.flow, result))
            orders.append(order)
        super().__init__(events, orders)

    def paired(self):
        # Call the handlers only if the agent actually buys a replay.
        self.replays += 1
        return Counter(tuple(attempt(c, o) for c in self.clients) for o in self.orders)


def traffic(fault):
    for i in range(720 if fault == "shared_delay" else 360):
        for index in (0, 1):
            bad = fault == "legacy_id" and i % 8 == 0
            slow = (fault == "shared_delay" and i % 12 == 0) or (
                index and fault == "one_side" and i % 3 == 0
            )
            yield (
                index,
                Order(
                    "guest" if i % 2 else "saved",
                    "IN-7" if bad else "17",
                    "timeout" if slow else "ok",
                ),
            )


def exercise(clients):
    for fault, expected in (
        ("legacy_id", "release"),
        ("one_side", "hold"),
        ("shared_delay", "gateway"),
    ):
        window = HTTPWindow(clients, traffic(fault))
        result = build_graph(window).invoke(initial("lab", window, 6, "bandit"))
        code = result["finding"]["code"]
        print(fault, code, [s["tool"] for s in result["steps"]], flush=True)
        assert code == expected, result["finding"]
        if fault == "legacy_id":
            assert result["status"] == "pending" and window.replays == 1
            replay = next(s["result"] for s in result["steps"] if s["tool"] == "replay_pairs")
            assert replay["lost"] == 90 and replay["gained"] == 0
        if fault == "one_side":
            assert result["status"] == "complete" and not result["finding"]["action"]


if __name__ == "__main__":
    with ExitStack() as stack:
        exercise(
            [
                stack.enter_context(
                    httpx.Client(base_url=f"http://127.0.0.1:{port}", trust_env=False)
                )
                for port in (8101, 8102)
            ]
        )
