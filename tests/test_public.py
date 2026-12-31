"""Exercise the public app as separate users behind a TLS-terminating proxy."""

import pytest
from fastapi.testclient import TestClient

from canarycrosscheck import demo, planner
from canarycrosscheck.api import create_app

HOST = "test-canary.onrender.com"
ORIGIN = f"https://{HOST}"


@pytest.fixture()
def public(monkeypatch):
    monkeypatch.setenv("RENDER_EXTERNAL_HOSTNAME", HOST)
    monkeypatch.setenv("GROQ_API_KEY", "not-a-real-key")
    return create_app()


def test_demo_isolation_and_approval(public):
    with TestClient(public, base_url=ORIGIN) as a, TestClient(public, base_url=ORIGIN) as b:
        first = a.get("/api/runs")
        assert first.json() == []
        assert all(v in first.headers["set-cookie"] for v in ("HttpOnly", "Secure", "SameSite=lax"))
        assert "no-store" in first.headers["cache-control"]
        run = a.post("/api/runs", json={"sample": "C"}, headers={"origin": ORIGIN})
        assert run.status_code == 201, run.text
        path = "/api/runs/" + run.json()["run_id"]
        assert b.get("/api/runs").json() == []
        assert b.get(path).status_code == 404
        assert b.get(path + "/events").status_code == 404
        assert b.post(path + "/decision", json={"choice": "approve"}).status_code == 404
        assert a.get(path).json()["status"] == "pending"
        result = a.post(path + "/decision", json={"choice": "approve"})
        assert result.json()["receipt"]["simulation"]["after"] == 507
        assert a.get(path).json()["status"] == "approved"


def test_public_policy(public):
    with TestClient(public, base_url=ORIGIN) as client:
        assert client.get("/healthz").json() == {"status": "ok"}
        assert client.get("/healthz", headers={"host": "other.example"}).status_code == 400
        config = client.get("/api/config").json()
        assert config["demo"] and config["groq"]
        assert client.get("/docs").status_code == 404
        assert client.post("/api/runs", json={}).status_code == 401
        client.get("/api/runs")
        assert client.post("/api/runs", json={"csv_text": "untrusted"}).status_code == 403
        assert client.post("/api/runs", json={"csv_text": "x" * 4096}).status_code == 413
        assert (
            client.post(
                "/api/runs", json={}, headers={"origin": "https://fake.example"}
            ).status_code
            == 403
        )
        assert client.get("/api/runs").json() == []


def test_public_limits_and_expiry(public, monkeypatch):
    monkeypatch.setattr(demo, "MAX_RUNS", 1)
    with TestClient(public, base_url=ORIGIN) as client:
        client.get("/api/runs")
        assert client.post("/api/runs", json={"sample": "G"}).status_code == 201
        assert client.post("/api/runs", json={"sample": "G"}).status_code == 429
        monkeypatch.setattr(demo, "LIFETIME", 0)
        assert client.get("/api/runs").json() == []


def test_public_groq_limit(public, monkeypatch):
    def choose(state, available, client):
        return {
            "source": "groq",
            "tool": next(iter(available)),
            "attempts": [{"method": "tool_call", "outcome": "accepted"}],
        }

    monkeypatch.setattr(planner, "groq_plan", choose)
    with TestClient(public, base_url=ORIGIN) as client:
        client.get("/api/runs")
        assert client.post("/api/runs", json={"sample": "I", "mode": "groq"}).status_code == 201
        assert client.post("/api/runs", json={"sample": "I", "mode": "groq"}).status_code == 429


def test_render_requires_host(monkeypatch):
    monkeypatch.setenv("RENDER", "true")
    monkeypatch.delenv("CANARY_PUBLIC_HOST", raising=False)
    monkeypatch.delenv("RENDER_EXTERNAL_HOSTNAME", raising=False)
    with pytest.raises(RuntimeError, match="hostname"):
        create_app()
