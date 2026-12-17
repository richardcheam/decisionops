# M18 · Delivery-delay risk that updates as the parcel moves (v2)

Exploration findings and plan additions: docs/data/m18-exploration-notes.md

Read this file, `AGENTS.md`, `docs/architecture.md` and the end of
`docs/plan/PROGRESS.md`. Do this milestone after M17 and the demo recording.

## Why

Today the sweep reacts when a carrier reports a problem. M18 adds a model that
estimates **when a parcel will really arrive** and therefore **how likely it is
to miss its promise**, first when the parcel is handed to the carrier and again
when it goes out for delivery. Staff can act before the customer writes in.

It is also the project's classic ML and data-engineering track: PySpark, Delta
Lake, Databricks pipelines, MLflow and a model registry, used for what they are
built for. The model reaches the agents as one more **read-only, model-read
signal with a confidence**, never as a decision.

## What changed from v1, and why

| v1 | v2 | Reason |
|---|---|---|
| Olist only (~100k orders) | **Two real datasets, two stages**: Olist (order level, days) + **LaDe-D** (last mile, millions of packages) | 100k rows fit in pandas, so "why Spark?" had no answer. LaDe needs distributed processing, and it is real carrier operations data |
| Yes/no "late" classifier | **Delivery-time distribution** (quantiles + conformal intervals), from which the late probability follows for any promise | Gives "likely Tue–Thu" for customer messages, and the risk for whatever promise the shop made |
| One prediction moment | **Risk updates at handover and when out for delivery** | That is how tracking works; the agents see the risk change as events arrive |
| Random features + threshold | **Leakage tests, temporal and group splits, cost-based alert threshold, drift monitoring** | What an interviewer probes in an applied-ML project |
| Notebooks only | **Lakeflow pipeline with data-quality expectations, jobs as code (Asset Bundles), champion/challenger aliases** | Production practice on Databricks |
| Demo on the fictional French store | **Replay mode**: held-out real orders replayed through the carrier port | The tool is shown on real-world data, not only on invented parcels |

## Data

Record the licence and terms of both in `docs/data.md` (both are fine for a
non-commercial portfolio; check the exact terms before use). Never commit raw data.

1. **Olist Brazilian E-Commerce** (Kaggle `olistbr/brazilian-ecommerce`): ~100k
   real orders 2016–2018 with promised (`order_estimated_delivery_date`) and
   actual (`order_delivered_customer_date`) dates, carrier handover time,
   sellers, customers, products, geolocation. **Stage 1: handover → delivered
   (days).**
2. **LaDe**, delivery subset LaDe-D (Hugging Face `Cainiao-AI/LaDe`, paper
   arXiv 2306.10675): real last-mile operations from Cainiao, about 10.7M
   packages and 21k couriers over 6 months in several cities, with courier,
   region, area of interest, accept time, delivery time and GPS at both events.
   **Stage 2: out for delivery → delivered (hours).** Start with one or two
   cities, then scale.

The owner downloads both (Kaggle login; Hugging Face) and uploads them to a
Unity Catalog volume. Free Edition restricts outbound internet, so don't
download from a notebook. If LaDe-D is too large for Free Edition quotas, use
fewer cities and record the reduced size.

## Who does what

- **The owner** runs Parts A and B in **Databricks Free Edition** (serverless
  only, Python and SQL, non-commercial, usage quotas). Hands-on learning is a
  goal of this milestone.
- **The coding agent** writes all pipeline, notebook and job code in the repo
  (`analytics/databricks/`), plus Parts C and D.
- Each Part A/B step in `docs/plan/PROGRESS.md` is `NEEDS HUMAN: run in
  Databricks` with exact instructions; the agent continues from exported results.

## Part A · Data pipeline

1. **Lakeflow Declarative Pipeline** (one pipeline; Free Edition allows one
   active pipeline per type) building **bronze → silver → gold** Delta tables in
   `workspace.delivery`, with **expectations** (data-quality rules) whose pass
   and drop counts are reported:
   - Olist: delivered before purchase, missing dates, impossible coordinates.
   - LaDe: delivery before accept, GPS outside the city, durations beyond
     plausible bounds, duplicate package events.
2. **Gold, Olist (stage 1)**: one row per order, features known **at carrier
   handover**: promised remaining days, seller–customer distance, same-state
   flag, seller and customer region, product weight and volume, item count,
   freight value, category, weekday, month, and the seller's past late rate
   computed **only from earlier orders**.
3. **Gold, LaDe-D (stage 2)**: one row per package, features known **at
   accept time**: courier's packages in hand, courier's recent pace (earlier
   deliveries only), area of interest and type, region, hour, weekday, distance
   from courier's accept location. PySpark window functions for the
   "earlier only" aggregates.
4. **Jobs as code**: a Databricks Asset Bundle in the repo defines the pipeline
   and the training job, so the workspace can be rebuilt from git. If a bundle
   feature is unavailable in Free Edition, document the manual equivalent.

**Leakage rules** (notebook header + tests on a small local sample):
- No feature from after the prediction moment: not the delivery time, not
  reviews (written after delivery, and they correlate with lateness), no
  future aggregates.
- Every "history" feature is computed from strictly earlier events.

## Part B · Models and MLflow

1. **Splits:** temporal (train older, validate next period, test most recent).
   Also a **group split** (unseen sellers for stage 1, unseen couriers for
   stage 2) to measure generalisation to new partners.
2. **Targets:** delivery duration from the prediction moment.
   - Baselines first: promise-based or median-by-region, then a linear model.
   - Main model: gradient-boosted trees (LightGBM) for **quantiles** (p10, p50,
     p90), plus **split conformal prediction** on validation for intervals
     with guaranteed coverage.
   - The late probability for any promise is read from the predicted
     distribution.
3. **Metrics on test:** MAE of p50; interval coverage and width; for lateness,
   PR-AUC, recall at a fixed alert budget (e.g. top 10% riskiest parcels) and
   **calibration** (reliability curve, ECE). Report per region to show where it
   is weaker.
4. **Alert threshold by cost:** pick the threshold from a stated cost of a
   missed late parcel vs a needless alert, and report the resulting staff
   workload (alerts per 100 parcels).
5. **Explanations:** SHAP top factors per prediction (shown to staff as "why").
6. **MLflow:** every run logs parameters, metrics, feature list, the Delta table
   versions used, plots. Register both stage models in Unity Catalog with
   signatures and input examples; aliases **champion** and **challenger**, and
   a short written rule for promoting a challenger.
7. **Model cards** (`model_card.md` per stage): data, splits and dates,
   metrics with intervals, calibration, known limits, intended use.

## Part C · Use it in DecisionOps

- Both model artifacts are **pinned by hash** and loaded inside DecisionOps (like
  the policy reranker): **no runtime dependency on Databricks**.
- A feature adapter builds the same features from DecisionOps data through the
  shop and carrier ports. Missing feature → "unknown", never a guess.
- Read-only tool `delivery_risk(order)`: predicted arrival window, probability
  of missing the shop's promise, risk band, top factors, and which stage
  produced it. Stored as a **model-read finding** with source
  `delivery-risk:<stage>:<version>`.
- **The risk updates when a carrier event arrives** (handover → stage 1; out
  for delivery → stage 2). The Copilot shows the change ("risk rose from 18% to
  64% after the depot scan").
- Sweep and Copilot: a group "parcels at high risk of missing their promise",
  with suggested actions (check with the carrier; prepare a proactive message
  **for review**).
- **The approval policy never reads the risk**, and it never triggers
  compensation or a customer message on its own (test with the policy On).
- **Replay mode:** a carrier-port adapter that replays held-out real Olist and
  LaDe parcels as live events, so the demo and the evaluation run on real data.
  The fictional store keeps working as before.
- **Monitoring:** log every prediction with its features; a small report
  compares feature distributions with training (population stability index)
  and, in replay mode, tracks live calibration as outcomes arrive. Document
  when retraining would be triggered.

## Part D · Evaluation and docs

- `docs/evaluation.md`: "Delivery-delay risk" section from frozen metrics:
  baselines vs model per stage, temporal vs group split, coverage, calibration,
  alert-budget recall, cost-based threshold and workload, replay-mode results.
- `docs/architecture.md`: training on Databricks vs serving as a pinned artifact,
  the two stages, and the monitoring loop.
- README: one paragraph and the stack line (PySpark, Delta Lake, Lakeflow
  pipelines, MLflow, Unity Catalog, Databricks) only once Parts A–C are done.
- Label the limits plainly: Brazilian marketplace (2016–2018) and Chinese
  last-mile (LaDe) data; the fictional French store shows the pipeline, while
  replay mode shows performance on the real data it was trained for.

## Done when

- The pipeline and training job run end to end in Free Edition (owner-verified);
  both stage models are registered with aliases; metrics are frozen in the repo.
- DecisionOps loads both pinned artifacts; the tool, the updating risk, replay
  mode and monitoring work; the policy-never-reads-it test passes; full serial
  suite and CI on main green.
- Tag `v1.2-rc1`.

## Scope control

If time is short, do it in this order and stop at any line with a complete
result: (1) Olist stage 1 with quantiles and calibration; (2) the DecisionOps
tool and policy test; (3) LaDe stage 2 and the updating risk; (4) replay mode
and monitoring; (5) Asset Bundles and champion/challenger.

## Working rules

One PR per part where code is involved; CI green on main after each merge; at
most two follow-up rounds per problem; never create or change AWS resources;
report in the AGENTS.md format.
