"""Single-host storage. Each request opens its own SQLite connections."""

import json
import sqlite3
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from pathlib import Path
from threading import Lock
from uuid import uuid4

from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.types import Command

from .lab import CASES, parse_csv, simulate, stable
from .memory import retrieve
from .workflow import build_graph, initial

REVIEW_LOCK = Lock()


class Conflict(Exception):
    pass


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def public(state, meta):
    result = {
        k: state[k]
        for k in (
            "run_id",
            "mode",
            "budget",
            "spent",
            "overview",
            "steps",
            "finding",
            "status",
            "receipt",
            "related",
            "trace_id",
        )
        if k in state
    }
    return {**result, **meta}


def receipt_for(state, window):
    accepted = state["choice"] == "approve"
    finding = state["finding"]
    receipt = {"decision": state["choice"], "time": now(), "ticket": None, "simulation": None}
    if not accepted:
        return receipt
    receipt["ticket"] = {
        "id": "CC-" + state["run_id"][:10].upper(),
        "subject": finding["action"],
        "scope": "local",
    }
    if finding["code"] in ("release", "compound"):
        if not window.orders:
            raise ValueError("Rollback needs a replayable window.")
        # Route the same captured traffic entirely to stable. Never call a real gateway.
        before = sum(e.result != "ok" for e in window.events)
        after = sum(stable(o) != "ok" for o in window.orders)
        receipt["simulation"] = {
            "orders": len(window.events),
            "before": before,
            "after": after,
            "canary_share": 0,
        }
    return receipt


class Service:
    def __init__(self, directory, telemetry=None):
        self.telemetry = telemetry
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)
        self.db = self.directory / "runs.sqlite"
        with closing(self.connect()) as conn:
            conn.executescript("""
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS runs (
                    id TEXT PRIMARY KEY, created TEXT NOT NULL, sample TEXT NOT NULL,
                    seed INTEGER, csv TEXT, summary TEXT);
                CREATE TABLE IF NOT EXISTS decisions (
                    run_id TEXT PRIMARY KEY REFERENCES runs(id), receipt TEXT NOT NULL);
            """)

    def connect(self):
        conn = sqlite3.connect(self.db, timeout=15)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        return conn

    @contextmanager
    def graph(self, window):
        path = self.directory / "checkpoints.sqlite"
        with closing(sqlite3.connect(path, check_same_thread=False, timeout=15)) as conn:
            yield build_graph(
                window,
                saver=SqliteSaver(conn),
                record=self.record,
                recall=self.recall,
                telemetry=self.telemetry,
            )

    def recall(self, state):
        with closing(self.connect()) as conn:
            rows = conn.execute("""
                SELECT r.summary FROM decisions d JOIN runs r ON r.id=d.run_id
                WHERE r.summary IS NOT NULL AND json_extract(d.receipt, '$.decision')='approve'
                ORDER BY d.rowid DESC LIMIT 50
            """)
            return retrieve(state, (json.loads(row[0]) for row in rows))

    def record(self, state, window):
        receipt = receipt_for(state, window)
        with closing(self.connect()) as conn, conn:
            # A crash after this transaction can replay the commit node.
            conn.execute(
                "INSERT OR IGNORE INTO decisions VALUES (?, ?)",
                (state["run_id"], json.dumps(receipt)),
            )
            existing = conn.execute(
                "SELECT receipt FROM decisions WHERE run_id=?", (state["run_id"],)
            ).fetchone()
        stored = json.loads(existing[0])
        if stored["decision"] != state["choice"]:
            raise Conflict("An earlier decision already exists.")
        return stored

    def snapshot(self, state, meta):
        result = public(state, meta)
        with closing(self.connect()) as conn, conn:
            conn.execute(
                "UPDATE runs SET summary=? WHERE id=?", (json.dumps(result), state["run_id"])
            )
        return result

    def start(self, sample, seed, budget, mode, csv_text=None):
        if csv_text is not None:
            window = parse_csv(csv_text)
            sample, seed = "CSV", None
        else:
            window = simulate(sample, seed)
        run_id = uuid4().hex
        meta = {"created": now(), "sample": sample, "seed": seed}
        with closing(self.connect()) as conn, conn:
            conn.execute(
                "INSERT INTO runs VALUES (?, ?, ?, ?, ?, NULL)",
                (run_id, meta["created"], sample, seed, csv_text),
            )
        with self.graph(window) as graph:
            seed_state = initial(run_id, window, budget, mode)
            if self.telemetry:
                with self.telemetry.investigation(mode, budget) as span:
                    state = graph.invoke(seed_state, config(run_id))
                    self.telemetry.finish(span, state)
                    meta["trace_id"] = format(span.get_span_context().trace_id, "032x")
            else:
                state = graph.invoke(seed_state, config(run_id))
        return self.snapshot(state, meta)

    def get(self, run_id):
        with closing(self.connect()) as conn:
            row = conn.execute("SELECT summary FROM runs WHERE id=?", (run_id,)).fetchone()
        if not row or not row[0]:
            raise KeyError(run_id)
        return json.loads(row[0])

    def window(self, run_id):
        with closing(self.connect()) as conn:
            row = conn.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone()
        if not row:
            raise KeyError(run_id)
        if row["sample"] in CASES:
            return simulate(row["sample"], row["seed"])
        return parse_csv(row["csv"])

    def compare(self, run_id):
        """Re-run alternative policies without committing a run or asking a provider."""
        prior = self.get(run_id)
        window = self.window(run_id)
        results = []
        for mode in ("local", "fixed"):
            result = (
                prior
                if prior["mode"] == mode
                else build_graph(window).invoke(
                    initial("comparison", window, prior["budget"], mode)
                )
            )
            results.append(
                {
                    "mode": mode,
                    "title": result["finding"]["title"],
                    "spent": result["spent"],
                    "path": [step["tool"] for step in result["steps"]],
                }
            )
        return results

    def decide(self, run_id, choice):
        with REVIEW_LOCK:
            prior = self.get(run_id)
            if prior["status"] != "pending":
                raise Conflict("This investigation is no longer awaiting approval.")
            meta = {k: prior[k] for k in ("created", "sample", "seed", "trace_id") if k in prior}
            with self.graph(self.window(run_id)) as graph:
                cfg = config(run_id)
                checkpoint = graph.get_state(cfg)
                if checkpoint.next == ("review",):
                    state = graph.invoke(Command(resume=choice), cfg)
                elif checkpoint.next == ("commit",):
                    state = graph.invoke(None, cfg)
                elif checkpoint.values.get("receipt"):
                    state = checkpoint.values
                else:
                    raise Conflict("No pending checkpoint found.")
            result = self.snapshot(state, meta)
            if result["receipt"]["decision"] != choice:
                raise Conflict("An earlier decision was recovered. Refresh the run.")
            return result

    def history(self):
        with closing(self.connect()) as conn:
            rows = conn.execute(
                "SELECT summary FROM runs WHERE summary IS NOT NULL ORDER BY rowid DESC LIMIT 50"
            )
            return [
                {k: r[k] for k in ("run_id", "created", "sample", "seed", "status", "finding")}
                for r in (json.loads(row[0]) for row in rows)
            ]


def config(run_id):
    return {"configurable": {"thread_id": run_id}, "recursion_limit": 24}
