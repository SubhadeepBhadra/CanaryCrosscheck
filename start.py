"""Set up the extracted desktop release, using the Python version that opened it."""

import hashlib
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
VENV = ROOT / ".venv"


def prepare(env):
    executable = VENV / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    packages = ROOT / "requirements.txt"
    digest = hashlib.sha256(packages.read_bytes()).hexdigest()
    state = VENV / ".installed"
    stamp = f"{sys.implementation.cache_tag} {digest}"
    if executable.is_file() and state.is_file() and state.read_text() == stamp:
        return executable
    if (
        executable.is_file()
        and state.is_file()
        and not state.read_text().startswith(sys.implementation.cache_tag + " ")
    ):
        raise SystemExit("Use a fresh extraction for a different Python version.")
    print(
        "Creating a private Python environment and installing the required packages...", flush=True
    )
    subprocess.run([sys.executable, "-I", "-m", "venv", str(VENV)], check=True, cwd=ROOT, env=env)
    subprocess.run(
        [
            str(executable),
            "-I",
            "-m",
            "pip",
            "--isolated",
            "install",
            "--disable-pip-version-check",
            "--only-binary=:all:",
            "--index-url",
            "https://pypi.org/simple",
            "-r",
            str(packages),
        ],
        check=True,
        cwd=ROOT,
        env=env,
    )
    state.write_text(stamp)
    return executable


def main():
    if not (3, 12) <= sys.version_info[:2] <= (3, 14):
        raise SystemExit("This distribution supports Python 3.12 through 3.14.")
    print(f"CanaryCrosscheck 3.1 | Python {sys.version.split()[0]}", flush=True)
    mode = sys.argv[1] if len(sys.argv) == 2 else "local"
    if mode == "upload":
        # The handoff uses only the Python standard library and never opens .env.
        sys.path.insert(0, str(ROOT))
        from scripts.handoff import make_upload

        make_upload(ROOT)
        return 0
    if mode not in {"groq", "local"} or len(sys.argv) > 2:
        raise SystemExit("Choose groq, local or upload.")
    if mode == "groq":
        config = ROOT / ".env"
        if config.is_symlink() or not config.is_file():
            if (ROOT / ".env.txt").exists():
                raise SystemExit("Rename .env.txt to .env in VS Code. Keep the leading dot.")
            raise SystemExit(
                "Create .env beside Run-Groq.bat and set GROQ_API_KEY. See START-HERE.md."
            )
    clean = os.environ.copy()
    for name in ("GROQ_API_KEY", "GROQ_MODEL", "PYTHONPATH", "PYTHONHOME"):
        clean.pop(name, None)
    clean["PYTHONUTF8"] = "1"
    python = prepare(clean)
    if mode == "groq":
        command = ["-m", "scripts.groq_demo"]
    else:
        print("Open http://127.0.0.1:8000 in your browser when startup completes.", flush=True)
        command = [
            "-m",
            "uvicorn",
            "canarycrosscheck.api:create_app",
            "--factory",
            "--host",
            "127.0.0.1",
            "--port",
            "8000",
        ]
    return subprocess.call([str(python), "-s", *command], cwd=ROOT, env=clean)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except subprocess.CalledProcessError:
        sys.exit("Package setup failed. Check Python, internet access and the pip message above.")
    except (OSError, ValueError) as exc:
        sys.exit(f"Could not prepare this folder ({type(exc).__name__}). Extract a fresh copy.")
    except KeyboardInterrupt:
        pass
