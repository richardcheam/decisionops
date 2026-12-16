"""The Copilot as a supervisor of named specialists (M19 part B).

Manager pattern: the Copilot calls a specialist as a tool and always writes the reply itself. No
specialist takes over the conversation, and none can approve, confirm, create, send or file.

The set is the one that already exists, named for what it does and labelled honestly: `rules` is
deterministic code, `retrieval` is search over the policy index, `AI agent` is the model-read
investigation specialists, `AI model` is a single model call. Each specialist carries its own short
just-in-time instructions for the reply, versioned here beside the tools it owns. The tool result that
the Copilot composes from carries them, and the turn records which ones were attached.
"""

from dataclasses import dataclass

# Tools a model-driven loop may call after the first plan. Reading, or drafting text a person sends.
# investigate_case and prepare_batch start work: only the person's own words may do that.
LOOP_TOOLS = frozenset(
    {
        "get_attention_summary",
        "get_case_evidence",
        "explain_conflict",
        "search_policy",
        "draft_customer_reply",
        "draft_carrier_claim",
    }
)


@dataclass(frozen=True)
class Specialist:
    name: str
    tools: tuple
    version: str
    instructions: tuple
    kind: str  # "rules" | "retrieval" | "AI agent" | "AI model" | "templates"

    def label(self, mode=None, model=None):
        """The honest label for this turn: what actually did the work."""
        if self.name == "Investigation agents":
            if mode == "llm":
                return "AI agent" + (f" · {model}" if model else "")
            if mode == "mock-specialists":
                return "fixture agents · no model"
            return "rules"
        return self.kind

    @property
    def id(self):
        return f"{self.name.lower().replace(' ', '-')}@{self.version}"


SPECIALISTS = (
    Specialist(
        "Triage",
        ("get_attention_summary", "prepare_batch"),
        "1",
        (
            "Give counts exactly as listed and say how many wait for a person.",
            "A batch is checked together but a person approves and confirms; nothing is created by the system.",
        ),
        "rules",
    ),
    Specialist(
        "Investigation agents",
        ("investigate_case",),
        "1",
        (
            "Never say a replacement or refund was created unless the proposal says created.",
            "Describe a condition that is not verified as 'not checked yet'.",
            "An investigation only reads records; a person approves, then confirms.",
        ),
        "AI agent",
    ),
    Specialist(
        "Evidence reader",
        ("get_case_evidence", "explain_conflict"),
        "1",
        (
            "State only the conditions and records listed, with their values.",
            "Anything a model read from a photo or note is 'model-read' and only informs a person.",
        ),
        "rules",
    ),
    Specialist(
        "Policy lookup",
        ("search_policy",),
        "1",
        ("Quote only the clauses cited; never state a limit or period that is not in them.",),
        "retrieval",
    ),
    Specialist(
        "Communication",
        ("draft_customer_reply",),
        "1",
        ("Drafts come from fixed templates; nothing is sent until a person presses Send.",),
        "templates",
    ),
    Specialist(
        "Recovery",
        ("draft_carrier_claim",),
        "1",
        (
            "A claim is drafted only after a replacement exists for a verified loss.",
            "Nothing is filed until a person presses File.",
        ),
        "rules",
    ),
)
BY_TOOL = {tool: specialist for specialist in SPECIALISTS for tool in specialist.tools}


def for_tool(tool):
    return BY_TOOL[tool]


def attach(tools):
    """The just-in-time instructions for the specialists these tools belong to, in call order."""
    seen, out = set(), []
    for tool in tools:
        specialist = BY_TOOL.get(tool)
        if specialist is None or specialist.id in seen:
            continue
        seen.add(specialist.id)
        out.append(
            {
                "specialist": specialist.name,
                "id": specialist.id,
                "version": specialist.version,
                "instructions": list(specialist.instructions),
            }
        )
    return out


def plan_line(tools, mode=None, model=None):
    """'Copilot, Triage, Investigation agents, waiting for you' as one readable line."""
    names = list(dict.fromkeys(BY_TOOL[t].name for t in tools if t in BY_TOOL))
    return " → ".join(["Copilot", *names])
