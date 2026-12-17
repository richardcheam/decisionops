# Router benchmark inputs

The fictional split contains labelled staff and customer messages. A phrase
family belongs to one split. Formatting variants within one family are related,
so the number of messages is larger than the number of independent phrases.

The ABCD comparison uses human-written role-play from [ASAPP ABCD v1.1 at the
pinned revision](https://github.com/asappresearch/abcd/tree/6b8700ce67c6b37b062dd7a60abc76d7ef832a97)
under the upstream [MIT licence](https://github.com/asappresearch/abcd/blob/6b8700ce67c6b37b062dd7a60abc76d7ef832a97/LICENSE).
The benchmark extracts delexicalized opening customer requests from the original
dev and test splits. `evals/routing/router_data.py` records the source-scenario to
DecisionOps intent and claim mapping. Unmapped subflows are clarification
examples. The files here store dataset hashes and fictional text. ABCD utterances
stay in the original local archive and are used for local inference only.
