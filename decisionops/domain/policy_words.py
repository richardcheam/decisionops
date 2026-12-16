"""The words people read for the approval policy's three modes (labels only).

The code, the API and the audit log keep `off`, `shadow` and `on`. People read Manual, Test run and Automatic.
"Test run" is shadow mode, as in shadow testing: the policy runs on real cases and records what it would have
approved, and no action is taken. This is the one place that wording lives; the Copilot says the same words
and the screens show them (`frontend/src/copilot/policy-words.ts` repeats these labels, and a test compares them).
"""

MODE_NAMES = {
    "off": {"en": "Manual", "fr": "Manuel"},
    "shadow": {"en": "Test run (no actions)", "fr": "Test (aucune action)"},
    "on": {"en": "Automatic", "fr": "Automatique"},
}
MODE_LINES = {
    "off": "Staff decide every case.",
    "shadow": "Checks real cases and records what it would approve. Staff still decide.",
    "on": "Approves cases that meet your rules, within your daily limits. You can undo.",
}


# The rule of three says little below ten cases (3/N is 100% or more for N < 3), so no bound is shown there.
MIN_FOR_BOUND = 10


def mode_name(mode, french=False):
    return MODE_NAMES[mode]["fr" if french else "en"]


def mode_line(mode):
    return MODE_LINES[mode]


def _cases(count):
    return f"{count} case" if count == 1 else f"{count} cases"


def agreement_sentence(statistics):
    """What the test run found, in plain words. Empty reviewed count says there is nothing to compare yet."""
    reviewed = statistics["reviewed"]
    if not reviewed:
        return "The test run has no reviewed cases to compare with yet."
    return (
        f"In the test run, the policy agreed with your team on {statistics['agreed']} of {reviewed} cases. "
        f"It would have approved {_cases(statistics['unsafe'])} your team rejected."
    )


def activation_progress(statistics, minimum):
    """'Reviewed N/50 · unsafe 0 · with 0 unsafe in N cases, the unsafe rate is below ~3/N (95%)'."""
    reviewed, unsafe = statistics["reviewed"], statistics["unsafe"]
    line = f"Reviewed {reviewed}/{minimum} · unsafe {unsafe}"
    if reviewed and not unsafe:
        if reviewed >= MIN_FOR_BOUND:
            line += f" · with 0 unsafe in {reviewed} cases, the unsafe rate is below ~3/{reviewed} (95%)"
        else:
            line += " · too few cases to estimate yet"
    return line
