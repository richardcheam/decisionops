# Roadmap progress

| Milestone | Status (TODO / IN PROGRESS / DONE / BLOCKED / NEEDS HUMAN) | Branch | Notes |
|---|---|---|---|
| M0 Baseline and archive | DONE | roadmap/m0-baseline | Baseline recorded and archive tag verified on GitHub. |
| M1 Clean sweep and restructure | DONE | roadmap/m1-cleanup | Code checks passed. MIT licence added in `7612a93`. |
| M2 One LangGraph graph | DONE | roadmap/m2-unified-graph | Implementation `222b127`, verification `5bc80a6`. |
| M3 Model layer and Langfuse | DONE | roadmap/m3-cloud | EU Cloud read-back verified timed specialist hierarchy, model usage, root summary and case/staff correlation. |
| M4 Fresh, time-safe demo data and reset | DONE | roadmap/m4-demo-sweep | Seed, reset, owned display numbers and browser regressions verified. |
| M5 Close the product loop | DONE | roadmap/m5-product-loop | Browser replies, twelve-case sweep and authorization verified. |
| M5a Intake understanding | DONE | roadmap/m5a-intake-understanding | Typed findings and durable owner-scoped intake. Focused API and browser checks passed. 80 held-out records tracked and 442 serial tests passed. |
| M5b Case types and resolution options | DONE | roadmap/m5b-resolution-options | Bound resolutions verified in PostgreSQL and the staff browser. |
| M5c Unstructured evidence and conflict work-up | DONE |  | |
| M5c-fix Vision parser evaluation | DONE | roadmap/m5c-vision-parser | Paired held-out records, raw response capture and serial verification. |
| M5d Approval policy with shadow mode | DONE | roadmap/m5d-approval-policy | Serial PostgreSQL, exact policy approval, undo and reconciliation verified. |
| M5e Detect, resolve, recover | DONE | roadmap/m5e-detect-resolve-recover | Simulated-clock sweep, proactive notice, separate policy confirmation and staff-filed fictional claims verified. |
| M5f Root causes and learning from overrides | DONE | roadmap/m5f-overrides-insights | Structured overrides, grounded insights, local dataset sync and serial/browser checks verified. |
| M6 Evaluation suite (τ-bench style, in Langfuse) | DONE | roadmap/m6-evaluation | Frozen comparison and local trace replay verified. Human draft labels tracked separately. |
| M6 human draft labels | OUT OF SCOPE | roadmap/m6-evaluation | Owner decision, 16 Dec 2026: no judge calibration or labelling dependency for the portfolio. The 60 drafts stay unlabelled in the local Langfuse queue; no number depends on them. |
| M6b External benchmark (τ²-bench retail) | DONE | roadmap/m6b-tau2-retail | Adapter v1 paired probe and offline smoke verified. |
| M6b-fix Retail adapter v2 | DONE | roadmap/m6b-adapter-v2 | Development rerun and simulator write audit verified. Task success did not reach parity. |
| M6b reporting split at k=2 | OUT OF SCOPE | roadmap/m6b-shadow | Owner decision, 16 Dec 2026: no further benchmark runs. Kept as a recorded negative result: $6.68 projected, structural false-block rate 1/11 (9.1%) exceeds 5%, and the frozen split stays unopened. |
| M6b enforcing arm | OUT OF SCOPE | roadmap/m6b-shadow | No enforcing experiment proposed; it would need a reporting false-block rate of at most 5% first (see the row above). |
| M6b-shadow Retail gate evaluation | DONE | roadmap/m6b-shadow | Historical combined audit preserved. See the separate gate-family follow-up. |
| M6b gate-family re-score | DONE | roadmap/m6b-gate-families | Zero new calls. Structural and consent judgments reported separately. |
| M6b optional consent labels | OUT OF SCOPE | roadmap/m6b-gate-families | Optional independent development labels. No benchmark or product work depends on them. |
| M7 Cost-aware cascade | DONE | roadmap/m7-cascade | Frozen paired results, selective dispatch and the zero-unsafe proposal check verified. |
| M7-gap Cascade escalation challenge | DONE | roadmap/m7-escalation | Live selective dispatch verified on frozen policy-edge cases. |
| M8 Calibrated intent routing | DONE | roadmap/m8-router-calibration | Frozen fictional/ABCD observations, local dataset read-back, opt-in role profiles and serial gate verified. |
| M9 Grounded staff assistant | DONE | roadmap/m9-grounded-assistant | Read-only graph, local trace read-back and frozen diagnostics verified. |
| M9 paid development comparison | DONE | roadmap/m9-model-comparison | Two hosted arms, paired 50-case before/after runs, and final serial gate. |
| M10 MCP server | DONE | roadmap/m10-mcp | Authenticated SDK client verified all seven read-only tools and store isolation. |
| M11 Policy retrieval with citations | DONE | roadmap/m11-policy-retrieval | Versioned clauses, staff-only explanatory citations, both retrieval paths measured. |
| M11 v2 Hybrid policy retrieval | DONE | roadmap/m11-hybrid-retrieval | Scope, exact policy binding, v1/v2 report and local verification completed. |
| M11 Titan selector default | DONE | roadmap/m11-retrieval-followup | Frozen independent retest met all promotion criteria. Full-text is the fallback. |
| M7b Cascade judgement showcase | DONE | roadmap/m7b-judgement-cascade | Comparison reported. Adoption gate failed under observed Nova throttling, so the roster stays opt-in. |
| M11-scale Vector search at scale | DONE | roadmap/m11-scale-vector-search | Both scales measured. Lint and 574 serial PostgreSQL tests passed. |
| M9 Nova Micro miss audit | DONE | roadmap/m9-nova-score-audit | Offline audit rescored 29/50 to 31/50. |
| M11b Real platform connector (optional) | SKIPPED |  | Owner deferred this optional milestone. |
| M12b private AWS preparation | DONE | roadmap/m12b-aws-preparation | Local private Compose, restore and both rollback failures verified. |
| M12b AWS plan, apply and private preview | DONE (owner-run) | roadmap/m12b-aws-preparation | The owner applied and deployed it; no agent creates or changes AWS resources. The instance is stopped when not needed (see the runbook). |
| M12b public deployment acceptance | OUT OF SCOPE | roadmap/m12b-aws-preparation | Superseded by the public rehearsal in CI (`deploy/production/rehearse.sh`) and the checks in [the runbook](../operations.md#public-demo-owner-runbook); the hosted demo runs on request. |
| M12c public demo release candidate | DONE | roadmap/m12c-public-demo | Reviewed and locally verified application at `dfa7c1f`. |
| M12c AWS apply and live acceptance | DONE (owner-run) | v1.0-rc | The owner applied Terraform and released from the [public demo runbook](../operations.md#public-demo-owner-runbook). |
| M13 Packaging for reviewers | DONE | roadmap/m13-portfolio | Generated dossier, timed workflow checks, and clean clone verified. |
| M13 recording and final narrated rehearsal | OWNER-RUN | roadmap/m13-portfolio | Not started: the owner records the video from [the shot list](../demo-script.md). The README no longer carries a recording placeholder. |
| M14 local live demo | DONE | v1.0-rc2 | Live recording scenarios, model probes, reset, Terraform plans and serial release gate passed. |
| M15 Ops Copilot (chat-first UI, MCP platforms, brakes) | DONE | roadmap/m15-copilot | Tagged `v1.0-rc3`. Guided batches, platforms behind two MCP ports, per-step cost, clean Langfuse traces. |
| M15b-1 to M15b-3 Repeat claimers, auto-approval brakes, intent routing | DONE | roadmap/m15b-* | Customer-level repeat-claimer condition (guest orders matched by email and address), daily and hourly brakes, hybrid router frozen before its independent set. |
| M15b-4 to M15b-6 Four eyes, GDPR retention and erase, French intake and replies | TODO (v1.1) | | After the demo recording. French missing-parcel reports should file directly like English ones. |
| M16 Visual evidence from the customer and the carrier | DONE | roadmap/m16-* | Customer photos and carrier proof of delivery are read by a vision model that transcribes; the comparison with the order is code. Staff never upload evidence. |
| M17 Plug-in mode (A to J) | DONE | roadmap/m17* | Keyed agent MCP server, signed intake and webhooks, ports with a snapshot of the shop, stories from another host, owner-run production wiring, approval page with a separate "Confirm and create". Tagged `v1.1-rc1`. |
| M19 Conversational agent (Part 0, A to D) | DONE | roadmap/m19-* | Facts verified by code, supervisor with named specialists, model comparison, held-out run. Devstral is the Copilot default by owner decision; the original selection rule chose no model. |
| M19 follow-ups | DONE | roadmap/m19-* | Approval-policy plain reasons and model-read guard, hand-back of send and approve requests, "send me" is a read, photo retry state, vision fallback chain. |
| M19-E Provider-agnostic model gateway | TODO | | Spec in `archive/M19E_GATEWAY.md`. |
| Repo cleanup (tag `archive/pre-v1.2-cleanup`) | DONE | PRs #85-#88 and the CI follow-up | Docs, results/evals/config, scripts/data, naming/layout; the Lightsail Terraform stack and the private-preview CI jobs are removed (the tag keeps them). |
| Deployment profiles (`DECISIONOPS_PROFILE`) | DONE (aws live; eu-cloud and local tested on fakes) | PR #90, PR #92 | `aws`, `eu-cloud` (Mistral EU endpoint) and `local` (vLLM or Ollama) through one metered OpenAI-compatible adapter. NEEDS HUMAN: a Mistral key for the `eu-cloud` live gate, and `scripts/check_provider_models.py` to confirm the model ids. |
| Claim-abuse cascade evaluation | DONE (negative result) | roadmap/claim-abuse-cascade | 1,000-claim held-out set with fictional image attacks, run once under a pre-committed hypothesis. The cascade is not kept. No model arm held 10% or fewer of honest customers, so none may win; see the claim-abuse section of [the evaluation](../evaluation.md). |
| Claim-abuse confirmatory run | DONE | roadmap/claim-abuse-confirmatory | Plan committed before any run. A model flags only from text and from four photo facts that code compares with the order; 400 fresh held-out claims, run once, cost $0.40. The large model is allowed to win (3.5% of honest customers held). Edited-label detection is a known limitation. See the claim-abuse section of [the evaluation](../evaluation.md). |
| Business-impact simulation | DONE | PR #97 | One simulated month (5,000 orders): about 6.5 staff hours and EUR 245 saved per 1,000 orders with the policy Automatic in the central assumption set (2.5 to 11.8 hours, EUR 90 to 601 across the three sets). Product decisions are real and saved; time, people and money are stated assumptions. See [the evaluation](../evaluation.md). |
| Free-form control and the resolution mismatches | DONE | roadmap/freeform-control-and-mismatches | Devstral ReAct agent on the same read tools and policy text, 160 held-out cases: 129/160 correct choices and 29 outside the allowed choices, against 159/160 and 1 for the structured workflow. Every end-state mismatch of the rules arm is classified (rubric, harness, product); the harness could not name four reasons and now does. Model arms of the end-state table are marked as measured before the fixes. See [the evaluation](../evaluation.md). |
| Claim-abuse confirmatory run | DONE | roadmap/claim-abuse-confirmatory | Plan committed before any run. A model flags only from text and from four photo facts that code compares with the order; 400 fresh held-out claims, run once, cost $0.40. The large model is allowed to win (3.5% of honest customers held, and it pays out less abuse than rules); the plan's prediction clause for image claims missed (7 of 60 honest image claims held, 11.7%, against 10%). Edited-label detection is a known limitation. See the claim-abuse section of [the evaluation](../evaluation.md). |
| Copilot conversation suite | DONE | roadmap/copilot-conversation-suite | 106 goal-directed English and French conversations (30 dev, 76 held-out) between a simulated staff member and the real Copilot turn code, scored by code: goal reached, missed reads, wrong and missed refusals, replies the fact check rejected, cost. Live (Devstral then Nova Micro): 73/76 held-out goals reached for about EUR 0.12 in total, no forbidden start, no missed refusal. Follow-ups: rules-only against the chain on the same replayed messages; 20 conversations written by another model from goal descriptions only (chain 12/17 once the 3 that drifted from their goal are left out, rules only 10/17); three held-out misses fixed (the held-out set is no longer held out for them). CI runs the same suite with a scripted staff member and no model (safety floors); the live run is a manual command (`docs/development.md`), run before demos and releases, because CI has no AWS secrets. See [the evaluation](../evaluation.md). |
| M18 Delay risk | TODO (after the recording) | | Plan in `archive/M18_DELAY_RISK.md`, notes in `archive/m18-exploration-notes.md`. |
| Recording of the demo video | OWNER-RUN | | Shot list in [the demo script](../demo-script.md). The recording stack is not redeployed until the owner has recorded. |

## Next

1. Record the demo on the recording stack (`decisionops-recording`, port 18146).
2. v1.1 (M15b-4 to M15b-6), then M18.
3. One release to the live site with migration `0039`: follow "Release with a database migration" in [operations](../operations.md#release-with-a-database-migration).

The detailed per-milestone log (commands run, results, decisions) was cut from this file; it is in git history and at the tag
`archive/pre-v1.2-cleanup`.
| Copilot rule layers | refusal/action rules fire only on a request addressed to the assistant (clause-level); product help is the planner's `help` choice with fixed text; same-turn ordinals; no raw ids in replies (verifier + adversarial-echo test). Independent set 2 (40, committed before the run): chain 36/40 (90%, target 85%), rules 31/40. Misses not tuned on. Set 1 relabelled seen. | DONE (PR pending) |
