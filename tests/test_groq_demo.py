import getpass
import json
import os
import warnings

import httpx
import pytest
from dotenv import dotenv_values
from fastapi.testclient import TestClient

from scripts import groq_demo as demo

# Intentionally synthetic. These tests never contact Groq.
EXAMPLE = "gsk_" + "sample_" * 6


def allowed(url, **kwargs):
    assert url == demo.MODELS_URL
    assert kwargs["headers"]["Authorization"] == "Bearer " + EXAMPLE
    assert not kwargs["follow_redirects"]
    return httpx.Response(200, json={"data": [{"id": demo.DEFAULT_MODEL}]})


@pytest.fixture(autouse=True)
def isolated(monkeypatch):
    for k in (
        "GROQ_API_KEY",
        "GROQ_MODEL",
        "RENDER",
        "CANARY_PUBLIC_HOST",
        "RENDER_EXTERNAL_HOSTNAME",
        "CANARY_DATA",
    ):
        monkeypatch.delenv(k, raising=False)


def test_verified_key_is_private_and_reused(tmp_path, monkeypatch, capsys):
    path = tmp_path / ".env"
    path.write_text("OTHER=keep\nGROQ_API_KEY=\n", encoding="utf8")
    entered = iter([EXAMPLE])
    monkeypatch.setattr(demo, "prompt", lambda: next(entered))
    monkeypatch.setattr(httpx, "get", allowed)
    for _ in range(2):
        assert demo.configure(path) == (EXAMPLE, demo.DEFAULT_MODEL)
    assert dotenv_values(path) == {"OTHER": "keep", "GROQ_API_KEY": EXAMPLE}
    if os.name == "posix":
        assert path.stat().st_mode & 0o777 == 0o600
    assert EXAMPLE not in capsys.readouterr().out


@pytest.mark.parametrize("status", [401, 403, 429, 500, 302])
def test_bad_response_never_stores_or_prints_key(tmp_path, monkeypatch, capsys, status):
    path = tmp_path / ".env"
    path.write_text("OTHER=keep\n")
    monkeypatch.setattr(demo, "prompt", lambda: EXAMPLE)
    monkeypatch.setattr(httpx, "get", lambda *a, **kw: httpx.Response(status, text=EXAMPLE))
    with pytest.raises(SystemExit) as exc:
        demo.configure(path)
    assert EXAMPLE not in str(exc.value) + capsys.readouterr().out
    assert path.read_text() == "OTHER=keep\n"


def test_fail_closed_if_input_cannot_be_hidden(monkeypatch):
    monkeypatch.setattr(demo.sys.stdin, "isatty", lambda: True)

    def insecure(*args):
        warnings.warn("Cannot turn off echo.", getpass.GetPassWarning)
        pytest.fail("Echoing input was allowed")

    monkeypatch.setattr(getpass, "getpass", insecure)
    with pytest.raises(SystemExit, match="cancelled"):
        demo.prompt()


@pytest.mark.parametrize("fallback", [False, True])
def test_dashboard_and_logs_exclude_secret(monkeypatch, tmp_path, capsys, fallback):
    monkeypatch.setattr(demo, "ENV_FILE", tmp_path / ".env")
    monkeypatch.setenv("GROQ_API_KEY", "")
    monkeypatch.setenv("GROQ_MODEL", demo.DEFAULT_MODEL)
    monkeypatch.setattr(demo, "prompt", lambda: EXAMPLE)
    monkeypatch.setattr(httpx, "get", allowed)
    choices = iter(["replay_pairs", "check_timeouts"])

    def post(url, **kwargs):
        assert kwargs["headers"]["Authorization"] == "Bearer " + EXAMPLE
        assert EXAMPLE not in json.dumps(kwargs["json"])
        if fallback:
            raise httpx.ReadTimeout("Provider timed out")
        call = {"type": "function", "function": {"name": next(choices), "arguments": "{}"}}
        return httpx.Response(
            200,
            request=httpx.Request("POST", url),
            json={"choices": [{"message": {"tool_calls": [call]}}]},
        )

    monkeypatch.setattr(httpx, "post", post)

    def open_browser(url):
        assert url.startswith("http://127.0.0.1:")
        assert "GROQ_API_KEY" not in os.environ

    monkeypatch.setattr(demo.webbrowser, "open", open_browser)

    def serve(server, sockets):
        assert sockets[0].getsockname()[0] == "127.0.0.1"
        with TestClient(server.config.app) as client:
            assert client.get("/api/config").json()["groq"]
            r = client.get("/api/runs").json()[0]
            assert r["sample"] == "I" and r["status"] == "pending"
            details = client.get("/api/runs/" + r["run_id"])
            assert EXAMPLE not in details.text
            assert "receipt" not in details.json()

    monkeypatch.setattr(demo.uvicorn.Server, "run", serve)
    demo.main()
    output = capsys.readouterr().out
    assert EXAMPLE not in output
    assert ("Local fallback detected" in output) == fallback
    assert ("Verified live Groq" in output) != fallback
    for path in (tmp_path / "data").glob("*.sqlite*"):
        assert EXAMPLE.encode() not in path.read_bytes()
