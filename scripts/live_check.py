"""Explicit, optional provider smoke test. Uses only synthetic windows."""

from tempfile import TemporaryDirectory

from canarycrosscheck.service import Service
from scripts.groq_settings import load_for_cli


def main():
    load_for_cli()
    with TemporaryDirectory() as tmp:
        service = Service(tmp)
        for sample in ("A", "C"):
            run = service.start(sample, 42, 6, "groq")
            print(sample, run["finding"]["code"], [(s["source"], s["tool"]) for s in run["steps"]])
            if not run["steps"] or any(s["source"] != "groq" for s in run["steps"]):
                raise SystemExit(
                    "The provider check was inconclusive. Inspect access, model name and quotas."
                )
    print("Both runs used provider-selected tools throughout.")


if __name__ == "__main__":
    main()
