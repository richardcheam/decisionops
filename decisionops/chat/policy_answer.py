"""Format verified policy citations for staff and offline evaluation."""


def policy_answer(result):
    citations = result["citations"][:2]
    lines = []
    for clause in citations:
        quote = clause["text"] if len(clause["text"]) <= 350 else clause["title"]
        lines.append(f"{quote} [{clause['clause_id']}]")
    return {"text": "\n".join(lines) or "No policy covers this.", "actions": []}
