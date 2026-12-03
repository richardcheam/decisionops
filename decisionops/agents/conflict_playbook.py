"""Read-only LangGraph work-up for disagreeing delivery records."""

from collections.abc import Callable
from typing import NotRequired, TypedDict

from langgraph.graph import END, START, StateGraph


class ConflictState(TypedDict):
    case_id: str
    carrier_statuses: list[str]
    customer_reply: NotRequired[str]
    proof: NotRequired[str | None]
    pickup: NotRequired[str | None]
    result: NotRequired[dict]


def build_conflict_playbook(
    read_proof: Callable[[str], str | None],
    read_pickup: Callable[[str], str | None],
):
    """Call scoped record readers and prepare one question for staff to send."""

    def proof(state):
        return {"proof": read_proof(state["case_id"])}

    def pickup(state):
        return {"pickup": read_pickup(state["case_id"])}

    def summarize(state):
        records = [
            {"source": "carrier", "status": status}
            for status in sorted(set(state["carrier_statuses"]))
        ]
        for key in ("proof", "pickup", "customer_reply"):
            if state.get(key):
                records.append({"source": key, "status": state[key]})
        return {
            "result": {
                "status": "needs_staff_review",
                "source_summary": records,
                "unresolved": "The sources disagree about whether the parcel arrived.",
                "suggestion": "Reconcile the carrier records before promising a replacement.",
                "draft_question": None
                if state.get("customer_reply")
                else (
                    "Do you have a locker, pickup point or neighbour who might have accepted your parcel?"
                ),
            }
        }

    graph = StateGraph(ConflictState)
    graph.add_node("read_proof", proof)
    graph.add_node("read_pickup", pickup)
    graph.add_node("summarize", summarize)
    graph.add_edge(START, "read_proof")
    graph.add_edge(START, "read_pickup")
    graph.add_edge(["read_proof", "read_pickup"], "summarize")
    graph.add_edge("summarize", END)
    return graph.compile()
