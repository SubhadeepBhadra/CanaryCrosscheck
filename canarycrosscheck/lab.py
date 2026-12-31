"""Reproducible checkout traffic. Only this module knows which handler is deployed."""

import csv
import io
import random
from collections import Counter
from dataclasses import dataclass
from typing import Callable

BUILDS = ("stable", "canary")
FLOWS = ("saved", "guest")
OUTCOMES = ("ok", "declined", "timeout", "error")
COLUMNS = ("minute", "build", "flow", "result")
MAX_ROWS = 20_000


@dataclass(frozen=True, slots=True)
class Order:
    flow: str
    promo: str
    gateway: str  # captured downstream reply, held fixed in replay


def stable(order: Order) -> str:
    return order.gateway


def candidate(order: Order) -> str:
    # The new analytics field assumes numeric campaign IDs. Legacy IDs contain a hyphen.
    if order.promo:
        try:
            int(order.promo)
        except ValueError:
            return "error"
    return order.gateway


def reject_legacy(order: Order) -> str:
    # A bad eligibility rule mislabels valid orders as business declines.
    if order.gateway == "ok" and "-" in order.promo:
        return "declined"
    return order.gateway


@dataclass(frozen=True)
class Experiment:
    name: str
    guest_stable: float = 0.5
    guest_canary: float = 0.5
    handler: Callable = stable
    outage: bool = False
    size: int = 6000
    spike: str | None = None


# Identifiers and display names stay out of the planner's observation space.
TRAINING = {
    "A": Experiment("Uneven traffic", 0.24, 0.78, size=10000),
    "B": Experiment("Broken promotion parser", handler=candidate),
    "C": Experiment("Hidden regression", 0.84, 0.16, candidate),
    "D": Experiment("Shared gateway fault", outage=True),
    "E": Experiment("Two simultaneous faults", handler=candidate, outage=True),
    "F": Experiment("Clean release"),
    "G": Experiment("Early rollout", handler=candidate, size=180),
    "H": Experiment("No overlapping traffic", 0, 1),
}

CHALLENGE = {
    "I": Experiment("Silent promotion declines", handler=reject_legacy),
    "J": Experiment("One-minute gateway outage", spike="both"),
    "K": Experiment("Canary-only timeout spike", spike="canary"),
    "L": Experiment("Silent declines during an outage", handler=reject_legacy, spike="both"),
}
CASES = {**TRAINING, **CHALLENGE}


@dataclass(frozen=True, slots=True)
class Event:
    minute: int
    build: str
    flow: str
    result: str


@dataclass
class Window:
    events: list[Event]
    orders: list[Order] | None = None
    handler: Callable | None = None

    def paired(self) -> Counter:
        """Replay each captured input twice without a second network request."""
        if self.orders is None or self.handler is None:
            raise ValueError("This window has no replayable inputs.")
        return Counter((stable(o), self.handler(o)) for o in self.orders)


def simulate(case: str, seed: int, *, size: int | None = None) -> Window:
    exp = CASES[case]
    size = exp.size if size is None else size
    rng = random.Random(seed)
    events, orders = [], []
    # Vary the mix and failure rates even for two runs of the same incident family.
    promo_rate = rng.uniform(0.078, 0.13)
    timeout_rate = rng.uniform(0.105, 0.18) if exp.outage else 0.003
    guest_decline = rng.uniform(0.125, 0.175)
    exposure = rng.uniform(0.26, 0.44)
    spike_minute = rng.randrange(20) if exp.spike else None
    for i in range(size):
        is_new = rng.random() < exposure
        guest = rng.random() < (exp.guest_canary if is_new else exp.guest_stable)
        promo = "IN-7" if rng.random() < promo_rate else "17"
        decline = rng.random() < (guest_decline if guest else 0.008)
        minute = i * 20 // size
        spike = minute == spike_minute and (exp.spike == "both" or is_new)
        timeout = rng.random() < (0.55 if spike else timeout_rate)
        reply = "timeout" if timeout else ("declined" if decline else "ok")
        order = Order("guest" if guest else "saved", promo, reply)
        result = (exp.handler if is_new else stable)(order)
        events.append(Event(minute, BUILDS[is_new], order.flow, result))
        orders.append(order)
    return Window(events, orders, exp.handler)


def parse_csv(raw: str) -> Window:
    """Accept only a small vocabulary. Never send free-form event text to a model."""
    rows = csv.reader(io.StringIO(raw.lstrip("\ufeff")), strict=True)
    if tuple(next(rows, [])) != COLUMNS:
        raise ValueError("Expected the header minute,build,flow,result")
    events = []
    for i, row in enumerate(rows, 2):
        if i > MAX_ROWS + 1:
            raise ValueError(f"Maximum {MAX_ROWS:,} events.")
        if len(row) != 4:
            raise ValueError(f"Expected four fields on line {i}.")
        minute, build, flow, result = row
        if not (
            minute.isascii()
            and minute.isdecimal()
            and len(minute) <= 2
            and 0 <= int(minute) < 20
            and build in BUILDS
            and flow in FLOWS
            and result in OUTCOMES
        ):
            raise ValueError(f"Invalid value on line {i}. Check the CSV schema.")
        events.append(Event(int(minute), build, flow, result))
    if {e.build for e in events} != set(BUILDS):
        raise ValueError("Include at least one stable and one canary event.")
    return Window(events)


def as_csv(window: Window) -> str:
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(COLUMNS)
    writer.writerows((e.minute, e.build, e.flow, e.result) for e in window.events)
    return out.getvalue()


def overview(window: Window) -> dict:
    stats = {}
    timeline = {b: [[0, 0] for _ in range(20)] for b in BUILDS}
    guests = Counter()
    for e in window.events:
        guests[e.build] += e.flow == "guest"
        cell = timeline[e.build][e.minute]
        cell[0] += e.result != "ok"
        cell[1] += 1
    for b, cells in timeline.items():
        count = sum(c[1] for c in cells)
        failed = sum(c[0] for c in cells)
        stats[b] = {
            "n": count,
            "guest_share": guests[b] / count,
            "fail": failed,
            "rate": failed / count,
            "trend": [f / n if n else None for f, n in cells],
        }
    gap = stats["canary"]["rate"] - stats["stable"]["rate"]
    return {
        **stats,
        "gap": gap,
        "replayable": window.orders is not None,
        "signal": "up" if gap >= 0.03 else "down" if gap <= -0.03 else "flat",
    }
