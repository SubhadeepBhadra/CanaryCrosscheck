"""Build a return ZIP from the exact distribution files and a bounded, synthetic run report."""

import hashlib
import json
import os
import re
import tempfile
import zipfile
from pathlib import Path, PurePosixPath

from canarycrosscheck.attempts import ISSUES, clean_attempts

MANIFEST = "release-files.json"
REPORT = "RUN-REPORT.json"
UPLOAD = "CanaryCrosscheck-Upload.zip"
ERRORS = {
    "not_run",
    "missing_file",
    "invalid_key_format",
    "key_rejected",
    "model_unavailable",
    "invalid_settings",
    "access_denied",
    "rate_limit",
    "network_error",
    "provider_error",
    "investigation_failed",
}
SIGNALS = {
    "trace_errors": {"new", "quiet", "ambiguous"},
    "check_timeouts": {"uneven", "shared", "quiet"},
    "match_flows": {"worse", "aligned", "uncertain", "thin"},
    "replay_pairs": {"regression", "equal", "conflict"},
}
FINDINGS = {"hold", "release", "gateway", "compound", "mix", "steady"}


def summarize(run):
    # Never serialize raw requests, provider replies, imported events or user history.
    if (run["sample"], run["seed"], run["budget"], run["mode"]) != ("I", 42, 6, "groq"):
        raise ValueError("Expected the synthetic startup investigation")
    return sanitize(
        {
            "status": "completed",
            "finding": run["finding"]["code"],
            "review": run["status"],
            "checks": [
                {
                    "tool": s["tool"],
                    "source": s["source"],
                    "signal": s["result"]["signal"],
                    "fallback": bool(s.get("fallback")),
                    "provider_issue": s.get("provider_issue"),
                    "attempts": s.get("attempts", []),
                }
                for s in run["steps"]
            ],
        }
    )


def sanitize(report):
    """Reconstruct from approved values even if someone has edited the report on disk."""
    state = report["status"]
    if state in ERRORS:
        return {"status": state}
    if state != "completed" or report["finding"] not in FINDINGS:
        raise ValueError
    if report["review"] not in ("pending", "complete") or not 1 <= len(report["checks"]) <= 4:
        raise ValueError
    rows = []
    local_only = False
    for item in report["checks"]:
        tool, source, signal = item["tool"], item["source"], item["signal"]
        if source not in ("groq", "local") or signal not in SIGNALS[tool]:
            raise ValueError
        issue = item.get("provider_issue")
        if issue is not None and issue not in ISSUES:
            raise ValueError
        fallback = item.get("fallback", False)
        if type(fallback) is not bool or fallback != (issue is not None):
            raise ValueError
        attempts = clean_attempts(item.get("attempts", []), source, issue)
        if source == "groq" and (local_only or fallback):
            raise ValueError
        if source == "local":
            if local_only and (fallback or attempts):
                raise ValueError
            local_only = True
        if any(row["tool"] == tool for row in rows):
            raise ValueError
        rows.append(
            {
                "tool": tool,
                "source": source,
                "signal": signal,
                "fallback": fallback,
                "attempts": attempts,
                "provider_issue": issue,
            }
        )
    # Older uploads do not contain attempt traces. Their counts are unknown.
    complete_trace = all(
        r["attempts"] or (r["source"] == "local" and not r["fallback"]) for r in rows
    )
    return {
        "status": state,
        "groq_selections": sum(r["source"] == "groq" for r in rows),
        "planner_requests": sum(len(r["attempts"]) for r in rows) if complete_trace else None,
        "retries": sum(len(r["attempts"]) == 2 for r in rows) if complete_trace else None,
        "synthetic_case": "I",
        "seed": 42,
        "budget": 6,
        "checks": rows,
        "finding": report["finding"],
        "review": report["review"],
        "all_steps_groq": all(r["source"] == "groq" and not r["fallback"] for r in rows),
    }


def encode(value):
    return (json.dumps(value, indent=2, sort_keys=True) + "\n").encode()


def release_files(root):
    # Never walk the working directory. Verify every allowed byte before adding it.
    manifest = root / MANIFEST
    if not manifest.is_file() or manifest.is_symlink():
        raise ValueError("Missing release manifest")
    entries = json.loads(manifest.read_bytes())
    if not isinstance(entries, dict) or not entries:
        raise ValueError("Invalid release manifest")
    files = {}
    for name, checksum in entries.items():
        path = PurePosixPath(name)
        if (
            path.as_posix() != name
            or path.is_absolute()
            or ".." in path.parts
            or not re.fullmatch(r"[A-Za-z0-9_./-]+", name)
            or any(
                p.lower() in {".venv", "venv", ".git", "data", "__pycache__"} for p in path.parts
            )
            or (any(p.lower().startswith(".env") for p in path.parts) and name != ".env.example")
            or name in {MANIFEST, REPORT, UPLOAD}
            or path.suffix.lower() in {".log", ".db", ".sqlite", ".zip", ".pem", ".key"}
        ):
            raise ValueError("Disallowed release path")
        file = root / name
        if (
            not file.is_file()
            or file.is_symlink()
            or not file.resolve().is_relative_to(root.resolve())
        ):
            raise ValueError("Missing release file")
        data = file.read_bytes()
        if hashlib.sha256(data).hexdigest() != checksum or re.search(
            rb"gsk_[a-zA-Z0-9_-]{20,}", data
        ):
            raise ValueError("Changed release file")
        files[name] = data
    files[MANIFEST] = encode(entries)
    return files


def make_upload(root, report=None):
    """Rebuild locally. Nothing is uploaded by this function."""
    try:
        path = root / REPORT
        if report is None:
            report = {"status": "not_run"}
            if path.is_file() and not path.is_symlink() and path.stat().st_size <= 8192:
                report = json.loads(path.read_bytes())
        data = encode(sanitize(report))
        files = release_files(root)
        files[REPORT] = data
        # Replacements are atomic. No existing symlink is followed for either output.
        with tempfile.TemporaryDirectory(dir=root) as work:
            staging = Path(work)
            (staging / REPORT).write_bytes(data)
            with zipfile.ZipFile(
                staging / UPLOAD, "w", compression=zipfile.ZIP_DEFLATED
            ) as archive:
                for name, content in sorted(files.items()):
                    archive.writestr("CanaryCrosscheck/" + name, content)
            os.replace(staging / REPORT, path)
            os.replace(staging / UPLOAD, root / UPLOAD)
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        raise SystemExit(
            "No new ZIP created. A release file changed or the folder cannot be written. "
            "Use a fresh extraction and keep your .env private."
        ) from None
    print(f"Ready to share: {UPLOAD} (project + {REPORT}). No files were sent.", flush=True)
    return root / UPLOAD
