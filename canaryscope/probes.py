"""LangChain tools scoped to one immutable observation window."""

from collections import Counter
from math import sqrt

from langchain_core.tools import tool

from .lab import BUILDS, FLOWS, Window

COST = {"match_flows": 1, "check_timeouts": 1, "trace_errors": 1, "replay_pairs": 3}


def pp(value: float) -> str:
    return f"{value * 100:+.2f} pp"


def make_tools(window: Window) -> dict:
    counts = Counter((e.build, e.flow, e.result) for e in window.events)
    totals = Counter((e.build, e.flow) for e in window.events)
    sizes = Counter(e.build for e in window.events)

    def rate(build, result):
        return sum(counts[build, f, result] for f in FLOWS) / sizes[build]

    @tool
    def match_flows() -> dict:
        """Compare failure rates after giving stable the canary's saved/guest traffic mix."""
        rows, variance, adjusted = [], 0.0, 0.0
        for f in FLOWS:
            row = {"flow": f}
            weight = totals["canary", f] / sizes["canary"]
            for b in BUILDS:
                n = totals[b, f]
                fail = n - counts[b, f, "ok"]
                row[b] = {"n": n, "fail": fail, "rate": fail / n if n else None}
                # Smoothed proportions keep the variance nonzero in all-success cells.
                p = (fail + 1) / (n + 2)
                variance += weight**2 * p * (1 - p) / (n + 2)
            rows.append(row)
            if min(totals[b, f] for b in BUILDS) >= 60:
                adjusted += weight * (row["canary"]["rate"] - row["stable"]["rate"])
        if min(totals[b, f] for b in BUILDS for f in FLOWS) < 60:
            return {
                "signal": "thin",
                "summary": "A build has fewer than 60 requests in a flow. Matching would extrapolate.",
                "cells": rows,
            }
        margin = 1.96 * sqrt(variance)
        low, high = adjusted - margin, adjusted + margin
        if low > 0.01:
            signal = "worse"
        elif low >= -0.04 and high <= 0.04:
            signal = "aligned"
        else:
            signal = "uncertain"
        return {
            "signal": signal,
            "gap": adjusted,
            "interval": [low, high],
            "cells": rows,
            "summary": f"Matched gap {pp(adjusted)}. Approx. 95% interval from {pp(low)} to {pp(high)}.",
        }

    @tool
    def check_timeouts() -> dict:
        """Test whether both builds see elevated payment gateway timeouts."""
        a, b = (rate(build, "timeout") for build in BUILDS)
        # A one-minute outage is easy to miss in a 20-minute average.
        samples = Counter((e.minute, e.build) for e in window.events)
        failures = Counter((e.minute, e.build) for e in window.events if e.result == "timeout")
        shared, skewed = [], []
        for minute in range(20):
            if min(samples[minute, bld] for bld in BUILDS) < 30:
                continue
            rates = [failures[minute, bld] / samples[minute, bld] for bld in BUILDS]
            if min(rates) >= 0.25:
                shared.append(minute + 1)
            elif max(rates) >= 0.25 and min(rates) < 0.05:
                skewed.append(minute + 1)
        if skewed:
            signal = "uneven"
        elif shared and abs(a - b) <= 0.06:
            signal = "shared"
        elif min(a, b) >= 0.06 and abs(a - b) <= 0.06:
            signal = "shared"
        elif max(a, b) < 0.02:
            signal = "quiet"
        else:
            signal = "uneven"
        return {
            "signal": signal,
            "stable": a,
            "canary": b,
            "shared_minutes": shared,
            "uneven_minutes": skewed,
            "summary": f"Gateway timeouts affected {a:.2%} of stable and {b:.2%} of canary requests."
            + (f" Shared spike at minute(s) {', '.join(map(str, shared))}." if shared else "")
            + (f" Uneven spike at minute(s) {', '.join(map(str, skewed))}." if skewed else ""),
        }

    @tool
    def trace_errors() -> dict:
        """Isolate internal application errors from gateway timeouts and business declines."""
        a, b = (rate(build, "error") for build in BUILDS)
        if a < 0.01 and b - a >= 0.02:
            signal = "new"
        elif max(a, b) < 0.01:
            signal = "quiet"
        else:
            signal = "ambiguous"
        return {
            "signal": signal,
            "stable": a,
            "canary": b,
            "summary": f"Internal errors affected {a:.2%} of stable and {b:.2%} of canary requests.",
        }

    @tool
    def replay_pairs() -> dict:
        """Run both sandbox handlers on identical orders and frozen gateway replies to reproduce harm."""
        pairs = window.paired()
        n = sum(pairs.values())
        lost = sum(v for (a, b), v in pairs.items() if a == "ok" and b != "ok")
        gained = sum(v for (a, b), v in pairs.items() if a != "ok" and b == "ok")
        if n >= 300 and lost / n >= 0.02 and gained / n < 0.005:
            signal = "regression"
        elif all(a == b for a, b in pairs):
            signal = "equal"
        else:
            signal = "conflict"
        return {
            "signal": signal,
            "n": n,
            "lost": lost,
            "new_declines": pairs["ok", "declined"],
            "gained": gained,
            "summary": f"{lost:,} of {n:,} orders succeeded only on stable. {gained:,} succeeded only on canary.",
        }

    tools = [match_flows, check_timeouts, trace_errors]
    if window.orders is not None:
        tools.append(replay_pairs)
    return {t.name: t for t in tools}
