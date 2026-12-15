# M18 · Data exploration notes (owner, Databricks Free Edition)

Findings from the owner's first exploration session (16 Dec 2026), run in a
Databricks Free Edition notebook on serverless compute. These notes feed the M18
pipeline and model work described in `docs/plan/M18_DELAY_RISK.md`. Raw data is
not in this repository.

## Workspace layout

| Item | Value |
|---|---|
| Catalog / schema | `workspace.delivery` |
| Volume for raw files | `workspace.delivery.raw` |
| Olist files | `/Volumes/workspace/delivery/raw/olist/` (all 9 CSVs from Kaggle) |
| LaDe files | `/Volumes/workspace/delivery/raw/LaDe/delivery_*.csv` (all 5 cities, delivery subset) |

Created with:

```sql
CREATE SCHEMA IF NOT EXISTS workspace.delivery;
CREATE VOLUME IF NOT EXISTS workspace.delivery.raw;
```

Still to record in `docs/data.md`: the licence and terms of both datasets (Olist on
Kaggle; LaDe on Hugging Face, research-use terms accepted at download).

## Olist (stage 1: handover → delivered, days)

| Measure | Value |
|---|---|
| Orders (`olist_orders_dataset.csv`) | 99,441 |
| Delivered with a delivery date | 96,470 |
| Late | 6,534 (**6.8%**) |
| On time | 89,936 |

- **Label definition:** `late = to_date(order_delivered_customer_date) >
  to_date(order_estimated_delivery_date)`, for `order_status = 'delivered'` with a
  non-null delivery date. Compare **dates, not timestamps**: the estimated date has
  no time of day (midnight), so a timestamp comparison would wrongly mark same-day
  deliveries as late.
- **Class imbalance:** about 1 late order in 15. Accuracy is not a useful metric
  (always predicting "on time" scores 93%); use PR-AUC, recall at a fixed alert
  budget, and calibration, as the plan says.
- The monthly late rate varies over time (owner's chart), which supports the
  **temporal split** in the plan.
- To verify in the pipeline: the exact purchase-date range covered.

## LaDe, delivery subset (stage 2: accept → delivered, hours)

### Size per city

| City | Deliveries |
|---|---:|
| Hangzhou | 1,861,600 |
| Shanghai | 1,483,864 |
| Chongqing | 931,351 |
| Yantai | 206,431 |
| Jilin | 31,415 |
| **Total** | **4,514,661** |

Strong imbalance: Jilin has about 60× fewer rows than Hangzhou. Report every metric
**per city** as well as overall.

### Schema and time format

Columns: `order_id, region_id, city, courier_id, lng, lat, aoi_id, aoi_type,
accept_time, accept_gps_time, accept_gps_lng, accept_gps_lat, delivery_time,
delivery_gps_time, delivery_gps_lng, delivery_gps_lat, ds`.

- `accept_time` and `delivery_time` are **strings `MM-dd HH:mm:ss` with no year**
  (e.g. `10-22 10:26:00`).
- `ds` is an integer equal to the **accept date as MMDD** (e.g. `1022`).
- There is **no promised delivery time** in the delivery subset. Stage 2 therefore
  predicts the delivery-duration distribution; the promise comes from the shop's own
  order (as planned in M18 v2).
- Parsing used a placeholder year, because only durations matter. **2024** (a leap
  year) so that a `02-29` value cannot fail to parse. If delivery appears before
  accept, one year is added (New Year crossing). The sample showed June–October;
  verify the full month range in the pipeline.

```python
Y = "2024"
ts = lambda c: F.to_timestamp(F.concat(F.lit(Y + "-"), F.col(c)), "yyyy-MM-dd HH:mm:ss")
hours = (unix_timestamp(delivery_ts) - unix_timestamp(accept_ts)) / 3600
```

### Duration distribution

Chongqing (931,351 rows): **0 unparsed, 0 negative.**

| Quantile | Hours |
|---|---:|
| p10 | 0.75 |
| p50 | 2.52 |
| p90 | 8.13 |
| p99 | 55.4 |
| max | 2,143.8 (about 89 days) |

Per city:

| City | p50 hours | p90 hours | Over 7 days | Share over 7 days |
|---|---:|---:|---:|---:|
| Hangzhou | 1.92 | 5.05 | 686 | 0.037% |
| Shanghai | 1.20 | 3.52 | 89 | 0.006% |
| Chongqing | 2.52 | 8.13 | 1,024 | 0.110% |
| Yantai | 3.47 | 8.28 | 5 | 0.002% |
| Jilin | 2.92 | 6.45 | 0 | 0% |
| **All** | | | **1,804** | **0.040%** |

Observations:
- Most deliveries are **same-day, a few hours**, with a **long right tail**. The
  target is skewed, which supports **quantile models** (p10/p50/p90) and conformal
  intervals rather than predicting a mean; a log transform of hours is worth testing.
- **Cities differ strongly:** Yantai's median is about 3× Shanghai's. City (and area of
  interest) will be among the strongest features; one global average would be wrong
  everywhere.
- **Outliers:** durations over 7 days are rare (0.04%) but present, and data quality
  differs by city (Chongqing has 57% of them with 21% of the rows). The 89-day maximum
  is not a real delivery.

## Decisions and additions to the M18 plan

1. **Olist label:** compare dates, not timestamps (above).
2. **LaDe parsing:** placeholder leap year 2024, New Year guard, `ds` cross-checked
   against the accept date as a data-quality expectation.
3. **Outlier expectation:** drop deliveries with duration ≤ 0 or > 168 hours (7 days),
   reported per city as an expectation with pass and drop counts, never silently.
4. **Per-city reporting** for every stage-2 metric (imbalanced cities).
5. **New evaluation, leave-one-city-out (Part B):** train on four cities, test on the
   fifth, for each city. This measures transfer to a place the model has never seen,
   and turns the plan's domain-gap caveat (Brazilian and Chinese data shown on a
   fictional French shop) into a measured number. Report it next to the temporal and
   unseen-courier splits.
6. **Target transform:** compare raw hours vs log(hours) for the quantile models on the
   validation split.
