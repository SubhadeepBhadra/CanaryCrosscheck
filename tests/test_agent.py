from collections import Counter
from concurrent.futures import ThreadPoolExecutor

import pytest
from langgraph.types import Command

from canarycrosscheck.lab import Event, Window, as_csv, parse_csv, simulate
from canarycrosscheck.planner import expected_gain
from canarycrosscheck.probes import make_tools
from canarycrosscheck.service import Conflict, Service, config
from canarycrosscheck.workflow import build_graph, initial


@pytest.mark.parametrize(
    "sample,expected",
    [
        ("A", "mix"),
        ("B", "release"),
        ("C", "release"),
        ("D", "gateway"),
        ("E", "compound"),
        ("F", "steady"),
        ("G", "hold"),
        ("H", "hold"),
    ],
)
def test_seed_42(sample, expected):
    w = simulate(sample, 42)
    r = build_graph(w).invoke(initial("test", w))
    assert r["finding"]["code"] == expected
    assert r["spent"] == sum(step["cost"] for step in r["steps"]) <= 6
    assert max(Counter(s["tool"] for s in r["steps"]).values(), default=0) <= 1
    assert bool(r.get("__interrupt__")) == bool(r["finding"]["action"])
    if sample == "G":
        assert not r["steps"]


def test_hidden_regression_has_small_observed_gap():
    w = simulate("C", 42)
    s = initial("test", w)
    assert abs(s["overview"]["gap"]) < 0.03
    assert make_tools(w)["replay_pairs"].invoke({})["lost"] == 627


def test_correct_standardization_with_known_cells():
    # Stable has 90% saved, canary has 10% saved. Within each flow rates are identical.
    events = []
    for b, saved in [("stable", 900), ("canary", 100)]:
        for flow, n in [("saved", saved), ("guest", 1000 - saved)]:
            for i in range(n):
                result = "declined" if flow == "guest" and i < n // 5 else "ok"
                events.append(Event(0, b, flow, result))
    w = Window(events)
    assert initial("t", w)["overview"]["gap"] == pytest.approx(0.16)
    assert make_tools(w)["match_flows"].invoke({})["gap"] == pytest.approx(0)


def test_minimum_credits_no_unproven_rollback():
    w = simulate("B", 42)
    r = build_graph(w).invoke(initial("test", w, budget=2))
    assert r["finding"]["code"] == "hold"
    assert not r["finding"]["action"] and r["spent"] <= 2


def test_known_information_gain():
    rows = [
        {"family": "x", "split": "a", "same": "c", "count": 10},
        {"family": "y", "split": "b", "same": "c", "count": 10},
    ]
    assert expected_gain(rows, "split") == pytest.approx(1)
    assert expected_gain(rows, "same") == 0
    assert expected_gain([], "split") == 0


def test_no_replay_for_csv():
    w = parse_csv(as_csv(simulate("B", 42)))
    result = build_graph(w).invoke(initial("t", w))
    assert "replay_pairs" not in make_tools(w)
    assert result["finding"]["code"] == "hold"
    assert "CSV" in result["finding"]["detail"]


def test_resumes_after_restart_without_rerunning_probes(tmp_path):
    first = Service(tmp_path)
    run = first.start("E", 42, 6, "local")
    with first.connect() as db:
        assert db.execute("SELECT count(*) FROM decisions").fetchone()[0] == 0
    second = Service(tmp_path)
    done = second.decide(run["run_id"], "approve")
    assert done["steps"] == run["steps"]
    assert done["receipt"]["simulation"] == {
        "orders": 6000,
        "before": 1193,
        "after": 1026,
        "canary_share": 0,
    }
    with pytest.raises(Conflict):
        second.decide(run["run_id"], "reject")
    assert second.get(run["run_id"]) == done


def test_concurrent_decisions_have_one_winner(tmp_path):
    service = Service(tmp_path)
    run = service.start("A", 42, 6, "local")

    def decide(choice):
        try:
            return service.decide(run["run_id"], choice)["status"]
        except Conflict:
            return "conflict"

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert list(pool.map(decide, ["approve", "reject"])).count("conflict") == 1


def test_crash_between_commit_and_snapshot_recovers_same_receipt(tmp_path):
    service = Service(tmp_path)
    rid = service.start("C", 42, 6, "local")["run_id"]
    with service.graph(service.window(rid)) as graph:
        saved = graph.invoke(Command(resume="approve"), config(rid))
    recovered = Service(tmp_path).decide(rid, "approve")
    assert recovered["receipt"] == saved["receipt"]


def test_forbidden_planner_output_does_not_execute():
    w = simulate("C", 42)
    graph = build_graph(w, choose=lambda *_: {"tool": "commit"})
    with pytest.raises(ValueError, match="not allowed"):
        graph.invoke(initial("test", w))


def test_budget_reservation_changes_the_investigation():
    from canarycrosscheck.planner import information_plan

    w = simulate("B", 42)
    state = initial("test", w, budget=5)
    greedy = build_graph(w, choose=information_plan).invoke(state)
    reserved = build_graph(w).invoke(state)
    assert greedy["finding"]["code"] == "hold"
    assert reserved["finding"]["code"] == "release"
    assert reserved["spent"] == 5
    assert "constraint" in reserved["steps"][0]
    assert "match_flows" not in [s["tool"] for s in reserved["steps"]]
