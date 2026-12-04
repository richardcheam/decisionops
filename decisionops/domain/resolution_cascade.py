"""Fail closed when ranking business options supplied by the eligibility service."""

from collections import Counter


def summarize(votes, permitted):
    if not votes or any(vote not in permitted for vote in votes):
        return None, 0.0
    count = Counter(votes)
    choice, agreement = count.most_common(1)[0]
    return (choice, agreement / len(votes)) if agreement * 2 > len(votes) else (None, 0.0)


def choose(small, large, eligible, threshold):
    """Select a recommendation. Business options remain the caller's authority."""
    if len(eligible) < 2:
        return next(iter(eligible), None), False
    candidate, confidence = small
    if candidate in eligible and confidence >= threshold:
        return candidate, False
    return (large if large in eligible else eligible[0]), True


def boundary_review(value_minor):
    """Treat monetary values within one euro of the eligibility limit as uncertain."""
    from decisionops.domain.resolution_policy import MAX_COMPENSABLE_EUR_MINOR

    return type(value_minor) is int and 0 <= MAX_COMPENSABLE_EUR_MINOR - value_minor <= 100
