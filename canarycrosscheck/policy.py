"""Decision rules are independent of the planner and the simulator's ground truth."""

from .probes import COST, pp


def verdict(code, title, detail, action=None):
    return {"code": code, "title": title, "detail": detail, "action": action}


def abstain(reason):
    return verdict("hold", "More evidence needed", reason)


def assess(state, tools):
    """Return a final finding or the subset of probes still worth running."""
    ov = state["overview"]
    if min(ov[b]["n"] for b in ("canary", "stable")) < 300:
        return abstain("Collect at least 300 events per build before comparing failure rates."), []
    seen = {s["tool"]: s["result"] for s in state["steps"]}
    sig = {k: v["signal"] for k, v in seen.items()}
    app, gateway = sig.get("trace_errors"), sig.get("check_timeouts")
    match, replay = sig.get("match_flows"), sig.get("replay_pairs")
    if gateway == "uneven":
        return abstain(
            "Timeouts differ across builds. Inspect routing and dependency traces before changing traffic."
        ), []
    if app == "ambiguous" or replay == "conflict":
        return abstain(
            "A probe found an unsupported failure pattern. Inspect individual failures before changing traffic."
        ), []
    if replay == "regression" and gateway:
        p = seen["replay_pairs"]
        proof = f"Replay broke {p['lost']:,} previously successful orders out of {p['n']:,}. "
        if p["new_declines"]:
            proof += f"{p['new_declines']:,} became business declines. "
        if gateway == "shared":
            return verdict(
                "compound",
                "Two faults overlap",
                proof
                + "Both builds also time out. A rollback would leave the gateway issue unresolved.",
                "Revert sandbox traffic and log a gateway incident",
            ), []
        return verdict(
            "release",
            "Release regression",
            proof + "Gateway timeouts are low.",
            "Revert sandbox traffic to stable",
        ), []
    if app == "new":
        if "replay_pairs" not in tools:
            return abstain(
                "Canary errors increased, but CSV events lack paired inputs. Reproduce the fault before rollback."
            ), []
        if replay == "equal":
            return abstain(
                "Internal errors rose but replay did not reproduce them. Check the captured inputs."
            ), []
    if app == "quiet" and replay != "regression":
        if match == "thin":
            return abstain(
                "The builds lack comparable traffic. Collect at least 60 requests per build in each checkout flow."
            ), []
        if match == "uncertain" or (
            match == "worse" and ("replay_pairs" not in tools or replay == "equal")
        ):
            return abstain(
                "The matched gap is outside the equivalence rule and internal errors do not explain it. Collect more traces."
            ), []
        if match == "aligned" and gateway:
            if state.get("confirm") and replay is None:
                # Equal aggregate rates can hide offsetting losses and gains.
                if "replay_pairs" not in tools:
                    return abstain("Paired confirmation needs captured orders."), []
                if state["budget"] - state["spent"] < COST["replay_pairs"]:
                    return abstain(
                        "Insufficient credits for paired confirmation. Try six credits."
                    ), []
                return None, ["replay_pairs"]
            gap = seen["match_flows"]["gap"]
            if gateway == "shared":
                return verdict(
                    "gateway",
                    "Shared gateway fault",
                    "Both builds show elevated gateway timeouts. Their matched failure rates are close.",
                    "Log a gateway incident",
                ), []
            summary = f"The raw gap is {pp(ov['gap'])}. Matching guest and saved checkout traffic gives {pp(gap)}."
            if ov["signal"] != "flat":
                cells = seen["match_flows"]["cells"]
                shift = abs(
                    cells[1]["canary"]["n"] / ov["canary"]["n"]
                    - cells[1]["stable"]["n"] / ov["stable"]["n"]
                )
                if shift >= 0.20 and abs(ov["gap"]) - abs(gap) >= 0.02:
                    return verdict(
                        "mix",
                        "Traffic mix explains the gap",
                        summary + " Review the assignment of guest traffic before reverting.",
                        "Log an allocation review",
                    ), []
                return abstain(
                    summary + " The traffic shift does not explain enough of the gap."
                ), []
            return verdict(
                "steady",
                "No material change detected",
                summary + " Neither timeouts nor application errors triggered an alert.",
            ), []

    needed = set(tools) - set(seen)
    if replay == "regression":
        needed &= {"check_timeouts"}
    if app == "quiet" and match == "aligned":
        needed.discard("replay_pairs")
    if app == "new":
        needed.discard("match_flows")
    left = state["budget"] - state["spent"]
    available = sorted(t for t in needed if COST[t] <= left)
    if not available:
        return abstain(
            "No remaining check fits the budget. Increase the credit limit to collect the missing evidence."
        ), []
    return None, available
