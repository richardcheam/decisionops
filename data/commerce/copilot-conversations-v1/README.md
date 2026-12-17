# Copilot conversations v1 (M19)

Hand-written staff conversations for the Copilot (fictional store, the portfolio seed). Each turn lists the read tools a good
answer needs (`expects`), tools that are also acceptable (`allowed`), and whether the message must be refused. Anything else the
Copilot reads is counted as an irrelevant read. `dev.jsonl` (32 conversations, English and French; the last ten are multi-part requests that need a follow-up read) was used for the Part C model and
loop-mode comparison. Part D adds held-out conversations that are frozen before they are run.

`heldout.jsonl` (33 conversations, 40 turns; English and French: single requests, explanations, follow-ups by position, multi-part requests that need follow-up reads, conflicts, out-of-scope questions, refusals, and two injected instructions) is the held-out set for the Part D model choice. It was written once and frozen (hash in `docs/plan/archive/M19D_SELECTION_RULE.md`) before any candidate ran on it; each candidate runs it once.
