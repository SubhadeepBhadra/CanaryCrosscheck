"""Explicit, optional provider smoke test. Uses only synthetic windows."""

import os
from tempfile import TemporaryDirectory

from canarycrosscheck.service import Service


def main():
    if not os.environ.get("GROQ_API_KEY"):
        raise SystemExit("Set GROQ_API_KEY for this optional check.")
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
