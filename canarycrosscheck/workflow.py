"""A bounded LangGraph loop with a durable human decision point."""

from typing import TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from . import planner, recovery
from .lab import as_csv, overview
from .policy import assess
from .probes import COST, make_tools


class Investigation(TypedDict, total=False):
    run_id: str
    mode: str
    budget: int
    overview: dict
    spent: int
    steps: list[dict]
    available: list[str]
    plan: dict
    finding: dict | None
    status: str
    choice: str
    receipt: dict
    related: list[dict]
    confirm: bool
    recovery: dict
    evidence_csv: str


def initial(run_id, window, budget=6, mode="local", confirm=False):
    return Investigation(
        run_id=run_id,
        mode=mode,
        confirm=confirm,
        budget=budget,
        overview=overview(window),
        spent=0,
        steps=[],
        status="running",
    )


def build_graph(
    window, saver=None, record=None, choose=planner.choose, recall=None, telemetry=None
):
    tools = make_tools(window)

    def verify(state):
        finding, available = assess(state, tools)
        status = "running"
        if finding:
            status = "pending" if finding["action"] else "complete"
        update = {"finding": finding, "available": available, "status": status}
        if finding:
            update.update(recovery.route(state, finding, window))
        return update

    def collect(state):
        # Service resumes this checkpoint with tools bound to the enlarged window.
        info = state["recovery"]
        received = interrupt({"revision": info["revision"], "request": info["request"]})
        if not received:
            return {
                "status": "complete",
                "recovery": {**info, "escalation": "No fresh evidence before collection stopped."},
            }
        update = {
            "recovery": recovery.refreshed(state, window),
            "overview": overview(window),
            "steps": [],
            "plan": {},
            "finding": None,
            "status": "running",
        }
        if window.orders is None:
            update["evidence_csv"] = as_csv(window)
        return update

    def plan(state):
        allowed = {n: tools[n] for n in state["available"]}
        return {"plan": choose(state, allowed)}

    def probe(state):
        choice = state["plan"]
        name = choice["tool"]
        if name not in state["available"]:
            raise ValueError("Tool not allowed by the evidence policy.")
        result = (
            telemetry.run_tool(tools[name], name, COST[name])
            if telemetry
            else tools[name].invoke({})
        )
        step = {**choice, "cost": COST[name], "result": result}
        return {"steps": [*state["steps"], step], "spent": state["spent"] + COST[name]}

    def retrieve(state):
        # Advisory only. No history is available to the evidence verifier or the model.
        return {"related": recall(state) if recall else []}

    def review(state):
        # LangGraph re-enters this node on resume. Keep all writes downstream.
        choice = interrupt({"run_id": state["run_id"], "proposal": state["finding"]["action"]})
        if choice not in ("approve", "reject"):
            raise ValueError("Unknown decision.")
        return {"choice": choice}

    def commit(state):
        if record is None:
            raise RuntimeError("A durable decision recorder is required.")
        receipt = record(state, window)
        status = "approved" if state["choice"] == "approve" else "rejected"
        return {"receipt": receipt, "status": status}

    graph = StateGraph(Investigation)
    for node in (verify, collect, plan, probe, retrieve, review, commit):
        graph.add_node(node.__name__, node)
    graph.add_edge(START, "verify")
    graph.add_conditional_edges(
        "verify",
        lambda state: state["status"],
        {"running": "plan", "waiting": "collect", "pending": "retrieve", "complete": "retrieve"},
    )
    graph.add_conditional_edges(
        "collect",
        lambda state: state["status"],
        {"running": "verify", "complete": "retrieve"},
    )
    graph.add_conditional_edges(
        "retrieve",
        lambda state: state["status"],
        {"pending": "review", "complete": END},
    )
    graph.add_edge("plan", "probe")
    graph.add_edge("probe", "verify")
    graph.add_edge("review", "commit")
    graph.add_edge("commit", END)
    return graph.compile(checkpointer=saver)
