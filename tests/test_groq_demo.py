"""No actual credentials, HTTP requests to Groq or browser launches are used."""

import hashlib
import json
import os
import zipfile

import httpx
import pytest
from fastapi.testclient import TestClient

from scripts import groq_demo as demo
from scripts import groq_settings as settings
from scripts.handoff import MANIFEST, REPORT, UPLOAD, make_upload

EXAMPLE = "gsk_" + "sample_" * 6


@pytest.fixture(autouse=True)
def isolated(monkeypatch, tmp_path):
    for name in (
        "GROQ_API_KEY",
        "GROQ_MODEL",
        "RENDER",
        "CANARY_PUBLIC_HOST",
        "RENDER_EXTERNAL_HOSTNAME",
        "CANARY_DATA",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(demo, "ENV_FILE", tmp_path / ".env")
    monkeypatch.setattr(httpx, "get", blocked)
    monkeypatch.setattr(httpx, "post", blocked)
    monkeypatch.setattr(demo.webbrowser, "open", blocked)
    files = {"start.py": b"# sample", ".env.example": b"GROQ_API_KEY=\n"}
    for name, content in files.items():
        (tmp_path / name).write_bytes(content)
    (tmp_path / MANIFEST).write_text(
        json.dumps({name: hashlib.sha256(content).hexdigest() for name, content in files.items()})
    )


def blocked(*args, **kwargs):
    pytest.fail("Unexpected network or dashboard access")


def set_env():
    demo.ENV_FILE.write_bytes(
        ("GROQ_API_KEY=" + EXAMPLE + "\r\nOTHER=ignored\r\n").encode("utf-8-sig")
    )
    return demo.ENV_FILE.read_bytes()


def allowed(url, **kwargs):
    assert url == settings.MODELS_URL
    assert kwargs["headers"]["Authorization"] == "Bearer " + EXAMPLE
    assert not kwargs["follow_redirects"]
    return httpx.Response(200, json={"data": [{"id": settings.DEFAULT_MODEL}]})


def check_zip(root):
    with zipfile.ZipFile(root / UPLOAD) as archive:
        assert set(archive.namelist()) == {
            "CanaryCrosscheck/" + f for f in [MANIFEST, REPORT, "start.py", ".env.example"]
        }
        assert all(EXAMPLE.encode() not in archive.read(n) for n in archive.namelist())
        return json.loads(archive.read("CanaryCrosscheck/" + REPORT))


def test_read_only_utf8_bom(monkeypatch, capsys):
    before = set_env()
    monkeypatch.setattr(httpx, "get", allowed)
    monkeypatch.setenv("GROQ_API_KEY", "stale-shell-key")
    assert settings.configure(demo.ENV_FILE) == (EXAMPLE, settings.DEFAULT_MODEL)
    assert demo.ENV_FILE.read_bytes() == before
    assert EXAMPLE not in capsys.readouterr().out


@pytest.mark.parametrize("value", [None, "", "REPLACE_ME", "half", "${OTHER}"])
def test_missing_or_invalid_never_sent_or_written(value):
    if value is not None:
        demo.ENV_FILE.write_text("GROQ_API_KEY=" + value)
    with pytest.raises(settings.SetupError):
        settings.configure(demo.ENV_FILE)
    assert demo.ENV_FILE.exists() == (value is not None)


@pytest.mark.parametrize(
    "status, category",
    [
        (401, "key_rejected"),
        (403, "access_denied"),
        (429, "rate_limit"),
        (500, "provider_error"),
        (302, "provider_error"),
    ],
)
def test_bad_response_is_private(tmp_path, monkeypatch, capsys, status, category):
    before = set_env()
    monkeypatch.setattr(httpx, "get", lambda *a, **kw: httpx.Response(status, text=EXAMPLE))
    with pytest.raises(SystemExit) as exc:
        demo.main()
    assert EXAMPLE not in str(exc.value) + capsys.readouterr().out
    assert demo.ENV_FILE.read_bytes() == before
    assert check_zip(tmp_path) == {"status": category}


@pytest.mark.parametrize("fallback", [False, True])
def test_demo_then_safe_share(monkeypatch, tmp_path, capsys, fallback):
    before = set_env()
    monkeypatch.setattr(httpx, "get", allowed)
    choices = iter(["replay_pairs", "check_timeouts"])

    def post(url, **kwargs):
        assert url == "https://api.groq.com/openai/v1/chat/completions"
        assert kwargs["headers"]["Authorization"] == "Bearer " + EXAMPLE
        assert kwargs["json"]["model"] == "openai/gpt-oss-120b"
        assert EXAMPLE not in json.dumps(kwargs["json"])
        if fallback:
            raise httpx.ReadTimeout(EXAMPLE)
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
        assert (tmp_path / UPLOAD).is_file()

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
    assert "GROQ_API_KEY" not in os.environ
    assert demo.ENV_FILE.read_bytes() == before
    for path in (tmp_path / "data").glob("*.sqlite*"):
        assert EXAMPLE.encode() not in path.read_bytes()
    report = check_zip(tmp_path)
    assert report["all_steps_groq"] != fallback
    assert report["finding"] == "release"
    assert report["review"] == "pending"
    assert report["checks"]
    assert report["checks"][0]["provider_issue"] == ("timeout" if fallback else None)
    make_upload(tmp_path)
    assert check_zip(tmp_path) == report


def test_handoff_excludes_private_and_extra_files(tmp_path):
    for name in [
        ".env",
        ".env.bak",
        "error.log",
        ".git/config",
        "data/runs.sqlite",
        ".venv/private",
        ".env.txt",
        "secret.py",
        ".vscode/settings.json",
    ]:
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(EXAMPLE)
    make_upload(tmp_path)
    assert check_zip(tmp_path) == {"status": "not_run"}
    (tmp_path / REPORT).write_text(json.dumps({"status": "network_error", "debug": EXAMPLE}))
    make_upload(tmp_path)
    assert check_zip(tmp_path) == {"status": "network_error"}


@pytest.mark.parametrize("name", ["start.py", ".env.example", REPORT])
def test_refuse_changed_sources_or_corrupt_report(tmp_path, name):
    (tmp_path / name).write_text(EXAMPLE)
    with pytest.raises(SystemExit):
        make_upload(tmp_path)
    assert not (tmp_path / UPLOAD).exists()


def test_public_host_cannot_use_local_credentials(monkeypatch):
    set_env()
    monkeypatch.setenv("RENDER", "true")
    with pytest.raises(SystemExit, match="own computer"):
        demo.main()
