"""Read the two supported settings in a private, local session. Never write .env."""

import os
import re
from pathlib import Path

import httpx
from dotenv import dotenv_values

from canarycrosscheck.groq_selection import DEFAULT_MODEL

ENV_FILE = Path(__file__).resolve().parents[1] / ".env"
MODELS_URL = "https://api.groq.com/openai/v1/models"


class SetupError(SystemExit):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def configure(path):
    if path.is_symlink() or not path.is_file():
        raise SetupError("missing_file", "Create .env beside Run-Groq.bat. See START-HERE.md.")
    try:
        saved = dotenv_values(path, encoding="utf-8-sig", interpolate=False)
    except (UnicodeError, OSError):
        raise SetupError("invalid_settings", "Save .env as UTF-8 in VS Code and retry.") from None
    key = (saved.get("GROQ_API_KEY") or "").strip()
    model = (saved.get("GROQ_MODEL") or DEFAULT_MODEL).strip()
    if not re.fullmatch(r"gsk_[A-Za-z0-9_-]{24,200}", key):
        raise SetupError(
            "invalid_key_format", "Check GROQ_API_KEY in .env. Paste the full Groq key."
        )
    if not re.fullmatch(r"[A-Za-z0-9._/-]{1,120}", model) or "gsk_" in model:
        raise SetupError("invalid_settings", "Remove GROQ_MODEL from .env to use the default.")
    try:
        response = httpx.get(
            MODELS_URL,
            headers={"Authorization": "Bearer " + key},
            follow_redirects=False,
            timeout=15,
        )
        if response.status_code == 401:
            raise SetupError("key_rejected", "Groq rejected the key. Check GROQ_API_KEY in .env.")
        if response.status_code == 403:
            raise SetupError("access_denied", "Groq denied access. Check your project permissions.")
        if response.status_code == 429:
            raise SetupError("rate_limit", "Groq has rate limited this check. Retry later.")
        if response.status_code != 200:
            raise SetupError(
                "provider_error", f"Groq model check returned HTTP {response.status_code}."
            )
        models = {item["id"] for item in response.json()["data"]}
    except (httpx.HTTPError, ValueError, KeyError, TypeError, ImportError):
        raise SetupError(
            "network_error", "Unable to check Groq model access. Check your internet connection."
        ) from None
    if model not in models:
        raise SetupError(
            "model_unavailable",
            "This model is unavailable. Set GROQ_MODEL to a Groq model that supports tools.",
        )
    return key, model


def load_for_cli():
    """Optional benchmarks can also run with an existing CI environment."""
    if not os.environ.get("GROQ_API_KEY"):
        key, model = configure(ENV_FILE)
        os.environ.update(GROQ_API_KEY=key, GROQ_MODEL=model)
