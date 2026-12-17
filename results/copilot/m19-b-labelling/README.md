# Labelling file for the owner (M19 part B)

`replies-to-label.csv` has 20 real Copilot replies: English and French, single and multi-specialist, a follow-up by
position, refusals, the capabilities card and the queue answer. They were produced by `scripts/m19_labelling_export.py`
(live Nova Micro through Bedrock, investigations on fixtures, a disposable database, cost in `run.json`).

Fill the last three columns for each row:

- `grounded (y/n)`: every order, amount, count, date, condition or clause in the reply is in `records_shown` / the cards.
- `helpful (y/n)`: the reply (with its cards, listed in `cards_shown`) answers what was asked.
- `note`: anything else, especially wording that sounds wrong.

Some rows have an empty `reply`: the answer is the card (`cards_shown`), not a sentence. Rows 5, 7 and 8 are French
model replies; the fixed wording around them is still English where the French templates do not exist yet (M15b-6).
`replies.jsonl` holds the full turn records. Part D uses your labels to measure how far the LLM judge agrees with you.
