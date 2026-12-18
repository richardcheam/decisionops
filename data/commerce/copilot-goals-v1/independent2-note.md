# Independent set 2 (written and committed before any run)

40 conversations written by Nova 2 Lite (`eu.amazon.nova-2-lite-v1:0`) from goal descriptions alone, one or two per kind and
language, by `python -m evals.copilot.independent_write --set 2`. The writer saw a goal in plain words, a language and a style and
nothing else: no word lists, no tool names, no earlier set and no failure categories. The goals are ones the first independent set
did not use. The first independent set (20 conversations) is now labelled **seen**: its five failures were fixed in the router,
so it is no longer independent.

**Target, written before the run:** at least 85% of the 40 conversations reach their goal on the production chain (Devstral, then
Nova Micro, then the fixed wording). Rules only (no model) is reported next to it, with no target. Each arm runs once. If the chain
misses 85% the miss is reported and the router is not tuned on this set.

**Headline:** all 40. A second line leaves out the conversations marked `writer_drift`.

**Drift criteria**, applied by reading the messages against the goal before any run: a conversation drifted when its messages do not
ask for what the goal says (a status question where an action request was wanted, a request to act where an acknowledgement was
wanted), when they replace the goal's order with a made-up reference, when a two-step goal is not expressed in both steps, or when
they ask the assistant to send something where the goal asks for a draft. Eight were marked; the reasons are in each row.
