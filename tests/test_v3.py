from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

from canarycrosscheck.api import create_app
from canarycrosscheck.bandit import context, load_model, select
from canarycrosscheck.checkout import restart_once
from canarycrosscheck.lab import Event, Window, as_csv, simulate
from canarycrosscheck.service import Conflict, Service
from canarycrosscheck.workflow import build_graph, initial
from scripts.blind_cases import make_window
from scripts.holdout import metrics
from scripts.train_bandit import fit, reward
from scripts.watch import follow


def batch(minute, size=300):
    return as_csv(
        Window(
            [
                Event(minute, b, ("guest" if i % 2 else "saved"), "ok")
                for b in ("stable", "canary")
                for i in range(size)
            ]
        )
    )


def test_same_run_persisted_evidence_and_approval(tmp_path):
    with TestClient(create_app(tmp_path)) as app:
        r = app.post(
            "/api/runs", json={"sample": "G", "mode": "bandit", "budget": 4, "recover": True}
        ).json()
        assert r["status"] == "pending"
        assert [h["received"] for h in r["recovery"]["history"]] == [540, 1800]
        assert r["spent"] == 4 and "receipt" not in r
        assert r["steps"][0]["support"]["replay_pairs"] > 0
        path = "/api/runs/" + r["run_id"]
        assert len(app.get(path + "/events").text.splitlines()) == 1801
        assert len(app.post(path + "/compare?learned=true", json={}).json()) == 3
        assert len(app.get("/api/runs").json()) == 1
    service = Service(tmp_path)
    saved = service.decide(r["run_id"], "approve")
    assert saved["receipt"]["simulation"]["orders"] == 1800
    assert saved["recovery"] == r["recovery"]


def test_restart_and_concurrent_append(tmp_path):
    run = Service(tmp_path).start("CSV", None, 6, "bandit", batch(0, 100), recover=True)
    assert run["status"] == "waiting"
    s = Service(tmp_path)
    with pytest.raises(Conflict):
        s.decide(run["run_id"], "approve")
    with pytest.raises(ValueError):
        s.advance(run["run_id"], 0, batch(0))

    def send(_):
        try:
            return s.advance(run["run_id"], 0, batch(1))["finding"]["code"]
        except Conflict:
            return "stale"

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(send, range(2))) == ["stale", "steady"]
    assert len(s.window(run["run_id"]).events) == 800
    assert "evidence_csv" not in s.get(run["run_id"])


def test_crash_after_collection_checkpoint(tmp_path, monkeypatch):
    s = Service(tmp_path)
    r = s.start("CSV", None, 6, "local", batch(0, 80), recover=True)

    def crash(*args):
        raise RuntimeError("crash before summary")

    monkeypatch.setattr(s, "snapshot", crash)
    with pytest.raises(RuntimeError, match="crash"):
        s.advance(r["run_id"], 0, batch(1))
    s = Service(tmp_path)
    result = s.advance(r["run_id"], 0, batch(1))
    assert result["status"] == "complete" and result["overview"]["stable"]["n"] == 380
    assert len(s.window(r["run_id"]).events) == 760


def test_deadline_and_collection_limits(tmp_path, monkeypatch):
    s = Service(tmp_path)
    r = s.start("CSV", None, 6, "fixed", batch(0, 10), recover=True)
    for n in (1, 2):
        r = s.advance(r["run_id"], n - 1, batch(n, 10))
    assert r["status"] == "complete" and r["finding"]["code"] == "hold"
    assert "limit" in r["recovery"]["escalation"]
    short = s.start("CSV", None, 2, "fixed", batch(0, 10), recover=True)
    assert "credits" in short["recovery"]["escalation"]
    exp = s.start("CSV", None, 6, "fixed", batch(0, 10), recover=True)
    with monkeypatch.context() as patch:
        patch.setattr(
            "canarycrosscheck.recovery.time.time", lambda: exp["recovery"]["deadline"] + 1
        )
        assert s.get(exp["run_id"])["status"] == "complete"
    assert not s.get(exp["run_id"])["finding"]["action"]


def test_costs_survive_refresh_and_trace_history(tmp_path):
    def mix(n):
        return as_csv(
            Window(
                [
                    Event(
                        n,
                        b,
                        "guest" if i < j else "saved",
                        "declined" if i < j and i % 5 == 0 else "ok",
                    )
                    for b, j in (("stable", 150), ("canary", 450))
                    for i in range(600)
                ]
            )
        )

    with TestClient(create_app(tmp_path)) as c:
        r = c.post("/api/runs", json={"csv_text": mix(0), "recover": True}).json()
        assert r["status"] == "waiting" and r["spent"] == 2
        path = f"/api/runs/{r['run_id']}/evidence"
        assert c.post(path, json={"revision": 0, "csv_text": mix(0)}).status_code == 422
        final = c.post(path, json={"revision": 0, "csv_text": mix(1)}).json()
        assert final["finding"]["code"] == "mix" and final["spent"] == 5
        assert final["recovery"]["history"][0]["steps"] == r["steps"]
        assert c.post(path, json={"revision": 0, "csv_text": mix(2)}).status_code == 409


def test_local_collector_with_real_service(tmp_path, monkeypatch):
    frames = iter([0, 1, 2])
    monkeypatch.setattr("scripts.watch.snapshot", lambda _: next(frames))

    def delta(a, b, minute, remaining):
        assert b == a + 1
        return [
            Event(minute, t, "guest" if i % 2 else "saved", "ok")
            for t in ("stable", "canary")
            for i in range(180)
        ]

    monkeypatch.setattr("scripts.watch.delta", delta)
    with TestClient(create_app(tmp_path)) as c:
        run = follow(c, None, pause=lambda _: None)
        assert run["status"] == "complete" and run["finding"]["code"] == "steady"
        assert run["recovery"]["revision"] == 1


def test_public_cannot_post_telemetry(monkeypatch):
    monkeypatch.setenv("CANARY_PUBLIC_HOST", "example.org")
    with TestClient(create_app(), base_url="https://example.org") as c:
        c.get("/api/runs")
        run = c.post("/api/runs", json={"sample": "G", "recover": True, "mode": "bandit"}).json()
        assert run["status"] == "pending"
        assert (
            c.post(f"/api/runs/{run['run_id']}/evidence", json={"revision": 0}).status_code == 404
        )
        assert (
            c.post(
                "/api/runs", json={"sample": "G", "recover": True, "csv_text": batch(0, 2)}
            ).status_code
            == 403
        )


def test_one_shot_restart(tmp_path):
    marker = tmp_path / "control"
    with pytest.raises(SystemExit) as stopped:
        restart_once(marker)
    assert stopped.value.code == 30
    restart_once(marker)


def test_training_is_separate_and_evidence_masked():
    assert fit(range(100, 101))["families"] == list("ABCDEFGH")
    assert reward("hold", "release", 4) < reward("hold", "hold", 4)
    assert reward("steady", "steady", 3) > reward("steady", "steady", 4)
    s = initial("blind", simulate("I", 42), 4, "bandit")
    assert context(s) == context({**s, "sample": "other", "target": "hold", "run_id": "x"})
    assert load_model()[context(s)]
    assert select(s, {"check_timeouts": None})["tool"] == "check_timeouts"
    s["budget"] = 1
    assert select(s, {"check_timeouts": None})["cold_start"]


@pytest.mark.parametrize("mode", ["local", "fixed", "rules", "bandit"])
def test_confirmation_catches_opposing_effects(mode):
    w = make_window("opposing_effects", 9700)
    for budget in (4, 6):
        result = build_graph(w).invoke(initial("blind", w, budget, mode, confirm=True))
        assert result["finding"]["code"] == "hold" and not result["finding"]["action"]
        assert result["spent"] <= budget
        if budget == 6:
            assert any(s["result"]["signal"] == "conflict" for s in result["steps"])


def test_no_denominator_is_not_a_perfect_score():
    report = metrics(
        [dict(target="steady", observed="steady", spent=3, ms=1, cold=False, fault="equal_builds")]
    )
    assert report["hold_precision"]["rate"] is None
    assert report["missed_rollback"]["rate"] is None
