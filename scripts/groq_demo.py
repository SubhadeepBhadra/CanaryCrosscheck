"""Read a local .env, investigate case I, then present the result for human review."""

import os
import socket
import webbrowser

import uvicorn

from canarycrosscheck.api import create_app
from canarycrosscheck.service import Service
from scripts.groq_settings import ENV_FILE, SetupError, configure
from scripts.handoff import make_upload, summarize


def export(report):
    # A missing distribution manifest should not prevent a developer running the source.
    try:
        make_upload(ENV_FILE.parent, report)
    except SystemExit as exc:
        print(str(exc))


def dashboard(directory, key):
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen(16)
        url = f"http://127.0.0.1:{listener.getsockname()[1]}/"
        print(f"Dashboard: {url}  (Ctrl+C to stop)", flush=True)
        # A newly launched browser process must not inherit the key.
        os.environ.pop("GROQ_API_KEY", None)
        try:
            webbrowser.open(url)
        except (webbrowser.Error, OSError):
            print("Open the dashboard URL above in your browser.")
        os.environ["GROQ_API_KEY"] = key
        config = uvicorn.Config(create_app(directory), log_level="warning")
        uvicorn.Server(config).run(sockets=[listener])


def main():
    if (
        os.getenv("RENDER") == "true"
        or os.getenv("RENDER_EXTERNAL_HOSTNAME")
        or os.getenv("CANARY_PUBLIC_HOST")
    ):
        raise SystemExit("Run this launcher only on your own computer.")
    print("Groq receives synthetic checkout summaries. Requests use your quota.", flush=True)
    try:
        key, model = configure(ENV_FILE)
    except SetupError as exc:
        export({"status": exc.status})
        raise
    print("Model access confirmed. Running case I with six credits.", flush=True)
    directory = str(ENV_FILE.parent / "data")
    os.environ.update(GROQ_MODEL=model, GROQ_API_KEY=key)
    try:
        try:
            result = Service(directory).start("I", 42, 6, "groq")
            report = summarize(result)
        except Exception:
            export({"status": "investigation_failed"})
            raise SystemExit(
                "Investigation stopped. Review the new upload ZIP for its status."
            ) from None
        for idx, step in enumerate(report["checks"], 1):
            print(f"{idx}. [{step['source']}] {step['tool']} -> {step['signal']}")
            if step["attempts"]:
                line = " -> ".join(f"{a['method']} ({a['outcome']})" for a in step["attempts"])
                print("   " + line)
        retry_label = "retry" if report["retries"] == 1 else "retries"
        print(
            f"Groq selected {report['groq_selections']}/{len(report['checks'])} checks "
            f"using {report['planner_requests']} planner requests ({report['retries']} {retry_label})."
        )
        if report["all_steps_groq"]:
            print("Verified live Groq selection for every step.")
        else:
            print("Local fallback detected. Some or all checks were selected locally.")
        print(result["finding"]["title"])
        print(result["finding"]["detail"])
        export(report)
        dashboard(directory, key)
    finally:
        os.environ.pop("GROQ_API_KEY", None)
        os.environ.pop("GROQ_MODEL", None)


if __name__ == "__main__":
    main()
