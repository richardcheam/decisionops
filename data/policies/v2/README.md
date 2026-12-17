# Fictional policy retrieval benchmark

Rebuild `clauses.jsonl` with `uv run --locked python -m evals.retrieval.policy_v2_corpus`.
The generator varies policy editions and store terms across English and French sources.
FAQ examples, campaign copy, and superseded drafts are stored with an explicit
non-authoritative flag. The narrative policy corpus covers search and evaluation.
The separately versioned deterministic policy records govern eligibility.

`dev.jsonl` and `heldout.jsonl` contain individually authored questions with
clause judgments recorded before retrieval. The sets share the policy corpus
and cover distinct question wording. The date, store and requested source
language in each row are mandatory retrieval scope. Questions can ask for a
source in a different language from the question. Conversational rows give a
prior turn that supplies context for the final question. The split is fixed by
question ID. Use the dev file to tune and choose the configuration.

A grade of 2 marks a clause necessary to address the question, and grade 1 marks
additional relevant context. A row with empty grades is unsupported in its
scope. Grades come from one benchmark author who had access to the corpus,
before observing retrieval. The corpus and queries are synthetic and the
translations are intentionally parallel. These results cannot establish
performance on independently collected support traffic.
