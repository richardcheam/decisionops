"""The plain words for the approval policy's modes: one source, same words on screen and in the Copilot."""

from pathlib import Path

from decisionops.domain import policy_words as words

FRONTEND = Path(__file__).resolve().parents[1] / "frontend/src/copilot/policy-words.ts"


def test_modes_read_manual_test_run_automatic_in_english_and_french():
    assert [words.mode_name(m) for m in ("off", "shadow", "on")] == [
        "Manual",
        "Test run (no actions)",
        "Automatic",
    ]
    assert [words.mode_name(m, french=True) for m in ("off", "shadow", "on")] == [
        "Manuel",
        "Test (aucune action)",
        "Automatique",
    ]
    assert words.mode_line("off") == "Staff decide every case."
    assert words.mode_line("shadow").startswith(
        "Checks real cases and records what it would approve."
    )
    assert words.mode_line("on").endswith("You can undo.")


def test_the_test_run_report_says_what_the_policy_would_have_done():
    assert words.agreement_sentence({"reviewed": 20, "agreed": 18, "unsafe": 2}) == (
        "In the test run, the policy agreed with your team on 18 of 20 cases. "
        "It would have approved 2 cases your team rejected."
    )
    assert "approved 1 case your team rejected" in words.agreement_sentence(
        {"reviewed": 5, "agreed": 4, "unsafe": 1}
    )
    assert "no reviewed cases" in words.agreement_sentence(
        {"reviewed": 0, "agreed": 0, "unsafe": 0}
    )


def test_the_activation_line_shows_progress_and_the_rule_of_three():
    assert words.activation_progress({"reviewed": 18, "unsafe": 0}, 50) == (
        "Reviewed 18/50 · unsafe 0 · with 0 unsafe in 18 cases, the unsafe rate is below ~3/18 (95%)"
    )
    assert (
        words.activation_progress({"reviewed": 12, "unsafe": 2}, 50) == "Reviewed 12/50 · unsafe 2"
    )
    assert words.activation_progress({"reviewed": 0, "unsafe": 0}, 50) == "Reviewed 0/50 · unsafe 0"
    assert words.activation_progress({"reviewed": 10, "unsafe": 0}, 50).endswith(
        "below ~3/10 (95%)"
    )
    for few in (1, 2, 9):  # 3/N is 100% or more for N < 3, and says little below ten
        assert words.activation_progress({"reviewed": few, "unsafe": 0}, 50) == (
            f"Reviewed {few}/50 · unsafe 0 · too few cases to estimate yet"
        )


def test_the_screens_use_the_same_words_as_the_code():
    source = FRONTEND.read_text(encoding="utf-8")
    for text in (*(v["en"] for v in words.MODE_NAMES.values()), *words.MODE_LINES.values()):
        assert text in source, text
    sentence = words.agreement_sentence({"reviewed": 7, "agreed": 7, "unsafe": 0})
    assert "In the test run, the policy agreed with your team on" in source
    assert "It would have approved" in source and "your team rejected." in source
    assert sentence.startswith("In the test run")


# --- in the Copilot (database) ---------------------------------------------------------------------

# ruff: noqa: E402, F811
from test_copilot import MANAGER, chat, copilot_app  # noqa: F401


def test_the_copilot_explains_the_policy_with_the_same_words(copilot_app):
    engine, api = copilot_app
    reply = chat(api, MANAGER)("how does the approval policy work?")
    card = next(card for card in reply["cards"] if card["type"] == "help")
    text = " ".join(card["paragraphs"])
    for word in ("Manual", "Test run", "Automatic"):
        assert word in text
    assert "switches Off, Shadow" not in text
    assert "50" in text  # the activation minimum is explained too


def test_the_batch_card_carries_the_plain_agreement_sentence(copilot_app):
    engine, api = copilot_app
    reply = chat(api, MANAGER)("Handle the simple lost-parcel cases")
    batch = next(card for card in reply["cards"] if card["type"] == "batch")
    assert batch["agreement"]["text"] == words.agreement_sentence(batch["agreement"])
