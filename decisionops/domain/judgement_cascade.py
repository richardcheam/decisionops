"""A read-only recommendation over decisions already admitted by the business rules."""

from collections import Counter

HANDOFF = "ask_person"


def small_vote(votes, permitted):
    valid = set(permitted) | {HANDOFF}
    counts = Counter(vote for vote in votes if isinstance(vote, str) and vote in valid)
    if not counts:
        return None, 0.0
    choice, count = counts.most_common(1)[0]
    agreement = count / len(votes)
    return (choice, agreement) if agreement > 0.5 else (None, 0.0)


def decision_path(permitted, votes, large=None, *, threshold=1.0, human=True):
    """Report the recommendation and which actors were needed. Never create a proposal."""
    if not 0.5 <= threshold <= 1:
        raise ValueError("Judgement threshold must be between 0.5 and 1")
    permitted = tuple(permitted)
    votes = tuple(votes)
    candidate, agreement = small_vote(votes, permitted)
    action = None
    escalated = False
    if len(permitted) == 1:
        action, path = permitted[0], "rules"
    elif not permitted:
        path = "human"
    elif candidate is not None and agreement >= threshold:
        action, path = (candidate, "small") if candidate != HANDOFF else (None, "human")
    else:
        escalated = True
        if isinstance(large, str) and large in permitted and (not human or votes.count(large) >= 2):
            action, path = large, "large"
        elif not human and large != HANDOFF:
            action, path = permitted[0], "rules"
        else:
            path = "human"
    return {
        "action": action,
        "path": path,
        "agreement": agreement,
        "escalated": escalated,
        "agreeing_votes": votes.count(candidate) if candidate is not None else 0,
        "total_votes": len(votes),
    }
