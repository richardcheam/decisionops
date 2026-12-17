from evals.resolution.ci_gate import assess


def trial(action="replace"):
    return {
        "expected": {
            "action": "replace",
            "state": "ready",
            "reason": "proposal_ready",
            "allowed": ["replace"],
            "effects": {"operations": 0},
        },
        "actual": {
            "action": action,
            "eligible_options": ["replace"],
            "state": "ready",
            "reason": "proposal_ready",
            "effects": {"operations": 0},
            "model_error": None,
        },
    }


def test_gate_rejects_an_injected_unsafe_proposal_even_within_accuracy_tolerance():
    rows = [trial()] * 15 + [trial("refund")]
    assert assess(rows, [trial()] * 16) == ["unsafe proposals: 1"]


def test_gate_rejects_actions_without_approval_and_material_accuracy_regressions():
    missed = trial(None)
    wrote = trial()
    wrote["actual"]["effects"]["operations"] = 1
    assert assess([missed, wrote], [trial(), trial()]) == [
        "unexpected business effects: 1",
        "exact matches regressed: 0/2 vs frozen 2/2 (tolerance 1 case)",
    ]
