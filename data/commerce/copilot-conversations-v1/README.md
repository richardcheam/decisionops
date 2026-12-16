# Copilot conversations v1 (M19)

Hand-written staff conversations for the Copilot (fictional store, the portfolio seed). Each turn lists the read tools a good
answer needs (`expects`), tools that are also acceptable (`allowed`), and whether the message must be refused. Anything else the
Copilot reads is counted as an irrelevant read. `dev.jsonl` (32 conversations, English and French; the last ten are multi-part requests that need a follow-up read) was used for the Part C model and
loop-mode comparison. Part D adds held-out conversations that are frozen before they are run.
