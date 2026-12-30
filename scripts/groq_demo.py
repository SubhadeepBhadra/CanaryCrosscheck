"""Configure Groq privately, run a synthetic case and open the local dashboard."""

import getpass
import os
import re
import socket
import sys
import warnings
import webbrowser
from pathlib import Path

import httpx
import uvicorn
from dotenv import dotenv_values, set_key

from canarycrosscheck.api import create_app
from canarycrosscheck.service import Service

ENV_FILE = Path(__file__).resolve().parents[1] / ".env"
MODELS_URL = "https://api.groq.com/openai/v1/models"
DEFAULT_MODEL = "llama-3.3-70b-versatile"


def prompt():
    if not sys.stdin.isatty():
        raise SystemExit("Open a private terminal to enter the Groq key.")
    with warnings.catch_warnings():
        # getpass can otherwise fall back to a visible input stream.
        warnings.simplefilter("error", getpass.GetPassWarning)
        try:
            return getpass.getpass("Paste your Groq key (hidden), then press Enter: ").strip()
        except (getpass.GetPassWarning, EOFError, KeyboardInterrupt):
            raise SystemExit("Private input cancelled. No key saved.") from None


def validate(key, model):
    if not re.fullmatch(r"gsk_[A-Za-z0-9_-]{24,200}", key):
        return False
    try:
        response = httpx.get(
            MODELS_URL,
            headers={"Authorization": f"Bearer {key}"},
            follow_redirects=False,
            timeout=15,
        )
        if response.status_code == 401:
            return False
        if response.status_code != 200:
            raise SystemExit(f"Groq model check returned HTTP {response.status_code}. No changes.")
        models = {item["id"] for item in response.json()["data"]}
    except (httpx.HTTPError, ValueError, KeyError, TypeError, ImportError):
        raise SystemExit("Could not verify the key with Groq. Check network access.") from None
    if model not in models:
        raise SystemExit("Model unavailable. Set GROQ_MODEL to a supported tool-calling model.")
    return True


def configure(path):
    if path.is_symlink() or (path.exists() and not path.is_file()):
        raise SystemExit("Expected a regular .env file in the project root.")
    saved = dotenv_values(path, interpolate=False) if path.exists() else {}
    model = os.environ.get("GROQ_MODEL") or saved.get("GROQ_MODEL") or DEFAULT_MODEL
    key = saved.get("GROQ_API_KEY")
    if key and validate(key, model):
        return key, model
    if key:
        print("The saved key was rejected. Enter a replacement or press Ctrl+C to cancel.")
    print("The verified key will be saved in plaintext in this project's Git-ignored .env.")
    key = prompt()
    if not validate(key, model):
        raise SystemExit("Groq key invalid or incomplete. The .env file was left unchanged.")
    # python-dotenv rewrites via a temporary file, preserving other settings.
    if not path.exists():
        path.touch(mode=0o600, exist_ok=False)
    set_key(str(path), "GROQ_API_KEY", key, quote_mode="always")
    if os.name == "posix":
        path.chmod(0o600)
    return key, model


def investigate(directory):
    result = Service(directory).start("I", 42, 6, "groq")
    steps = result["steps"]
    live = bool(steps) and all(s["source"] == "groq" and not s.get("fallback") for s in steps)
    for i, step in enumerate(steps, 1):
        print(f"{i}. [{step['source']}] {step['tool']} -> {step['result']['signal']}")
    if live:
        print("Verified live Groq selection for every step.")
    else:
        print("Local fallback detected. This was not a fully Groq-selected run.")
    print(result["finding"]["title"])
    print(result["finding"]["detail"])
    return result


def main():
    if (
        os.getenv("RENDER") == "true"
        or os.getenv("RENDER_EXTERNAL_HOSTNAME")
        or os.getenv("CANARY_PUBLIC_HOST")
    ):
        raise SystemExit("Run this launcher only on your own computer.")
    print("Groq will receive synthetic checkout summaries. API usage counts toward your quota.")
    key, model = configure(ENV_FILE)
    print("Key validated. Running case I with six credits.")
    os.environ["GROQ_MODEL"] = model
    os.environ["GROQ_API_KEY"] = key
    directory = os.getenv("CANARY_DATA") or str(ENV_FILE.parent / "data")
    investigate(directory)
    # Bind before opening the dashboard. A browser subprocess must not inherit the key.
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen(16)
        url = f"http://127.0.0.1:{listener.getsockname()[1]}/"
        print(f"Dashboard: {url}  (Ctrl+C to stop)", flush=True)
        os.environ.pop("GROQ_API_KEY")
        try:
            webbrowser.open(url)
        except (webbrowser.Error, OSError):
            print("Open the dashboard URL above in your browser.")
        finally:
            os.environ["GROQ_API_KEY"] = key
        config = uvicorn.Config(create_app(directory), log_level="warning")
        uvicorn.Server(config).run(sockets=[listener])


if __name__ == "__main__":
    main()
