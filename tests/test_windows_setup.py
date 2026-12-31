"""Exercise the extracted project interface without invoking pip, a browser or Groq."""

import os
import sys
from pathlib import Path

import pytest

import start


@pytest.fixture(autouse=True)
def folder(monkeypatch, tmp_path):
    monkeypatch.setattr(start, "ROOT", tmp_path)
    monkeypatch.setattr(start, "VENV", tmp_path / ".venv")
    monkeypatch.setattr(sys, "argv", ["start.py", "groq"])


def test_missing_env_and_text_extension_stop_before_setup(tmp_path):
    with pytest.raises(SystemExit, match="Create .env"):
        start.main()
    (tmp_path / ".env.txt").write_text("GROQ_API_KEY=")
    with pytest.raises(SystemExit, match="Rename .env.txt"):
        start.main()
    assert not (tmp_path / ".venv").exists()


@pytest.mark.parametrize("mode", ["groq", "local"])
def test_no_key_in_install_or_child_arguments(tmp_path, mode, monkeypatch):
    key = "gsk_" + "example" * 7
    path = tmp_path / ".env"
    path.write_text("GROQ_API_KEY=" + key)
    monkeypatch.setenv("GROQ_API_KEY", key)
    monkeypatch.setattr(sys, "argv", ["start.py", mode])

    def prepare(clean):
        assert "GROQ_API_KEY" not in clean
        return Path(sys.executable)

    def call(cmd, cwd, env):
        assert cwd == tmp_path
        assert "GROQ_API_KEY" not in env and key not in " ".join(cmd)
        assert ("scripts.groq_demo" in cmd) == (mode == "groq")
        if mode == "local":
            assert "127.0.0.1" in cmd
        return 0

    monkeypatch.setattr(start, "prepare", prepare)
    monkeypatch.setattr(start.subprocess, "call", call)
    assert start.main() == 0
    assert path.read_text() == "GROQ_API_KEY=" + key
    assert os.environ["GROQ_API_KEY"] == key
