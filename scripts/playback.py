"""Build an offline, read-only HTML viewer from twelve genuine local executions."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory

from canarycrosscheck.api import WEB
from canarycrosscheck.lab import CASES
from canarycrosscheck.service import Service


def capture():
    runs = {}
    with TemporaryDirectory() as tmp:
        service = Service(tmp)
        for sample in CASES:
            if sample == "G":
                run = service.start(sample, 42, 4, "bandit", recover=True)
            else:
                run = service.start(sample, 42, 6, "local")
            if run["status"] == "pending":
                run = service.decide(run["run_id"], "approve")
            runs[sample] = run
    return {"runs": runs, "samples": {k: e.name for k, e in CASES.items()}}


def build(destination):
    page = (WEB / "index.html").read_text(encoding="utf-8")
    style = (WEB / "style.css").read_text(encoding="utf-8")
    js = (WEB / "app.js").read_text(encoding="utf-8")
    saved = json.dumps(capture(), ensure_ascii=True).replace("<", r"\u003c")
    page = page.replace(
        '<link rel="stylesheet" href="/assets/style.css">', f"<style>{style}</style>"
    )
    page = page.replace(
        '<script src="/assets/app.js"></script>',
        f"<script>window.RECORDED_RUNS={saved};\n{js}</script>",
    )
    destination.write_text(page, encoding="utf-8")


if __name__ == "__main__":
    build(Path("docs/index.html"))
