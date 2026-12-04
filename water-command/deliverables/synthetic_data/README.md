# NRW Command – Synthetic Data (v1)

These are the synthetic datasets used by the NRW Command platform (NeuraHack 2026 Final). All of them are
reproducible from fixed random seeds, are clearly labelled, and never overwrite Data_Pack rows.

| File | Rows | What it is |
|---|---|---|
| `synthetic_history_v1.csv` | 280 | 35 generated days of daily DMA metrics for each of the 8 DMAs (24 Oct – 30 Nov 2025), placed before each DMA's first real row. Lets the temporal role build its 28-day baseline |
| `metrics_real_plus_synthetic.csv` | 297 | The same 280 synthetic rows plus the 17 real Data_Pack rows (`is_generated = 0`), i.e. the full metric history used at baseline |
| `hydraulic_training_episodes_v1.csv` | 4,000 | Synthetic labelled episodes used to train the hydraulic role's logistic regression (the pack has no labelled hydraulic outcomes) |

## 1. Synthetic DMA history (`synthetic_history_v1.csv`)
**Generator:** `app/ingest/history.py`, seed `20251201`.
**Labels:** `is_generated = 1`, `source = synthetic_v1`.

For each DMA, the generator anchors to that DMA's **first real row** (consumption c0, night flow nf0,
inflow i0, loss l0 = i0 − c0), so each area keeps its own scale. It then generates 35 earlier days:

```
consumption = c0 × weekday_factor × (1 + N(0, 1.2%))
loss        = l0 × (1 + N(0, 8%))            small and steady: no leaks in the history
inflow      = consumption + loss
night_flow  = nf0 × (1 + N(0, 2.5%)), kept below 0.9 × inflow / 24
weekday_factor: Friday 0.97, Saturday 0.985 (Bangladesh weekend), other days ≈ 1.0
```

**Billing-batch artifacts:** 2 rows are monthly billing-batch artifacts (DMA-DHN-003 on 31 Oct, DMA-JTR-002 on
2 Nov), with consumption × 1.33, inflow unchanged and flag `billing_batch`. They are placed one month before
the real artifacts in the pack, so the temporal role learns that this signature is not a leak.

**Columns:** `dma_id, ts, metered_consumption_kl, night_flow_kl_h, inflow_kl, data_quality_flags,
is_generated, source, apparent_loss_kl` (apparent loss = inflow − metered).

## 2. Hydraulic training episodes (`hydraulic_training_episodes_v1.csv`)
**Generator:** `app/roles/hydraulic.py` `_train_synthetic`, seed `11`, n = 4,000. 1,409 are labelled as
stress.

**Features (all 0–1):**
- `severity_x_recency`: event severity (low .33 / medium .66 / high 1) × recency
- `pressure_low_x_recency`: how low the pressure fell, × recency
- `event_recency`: 1 (≤6 h), 0.6 (≤24 h), 0.3 (≤48 h), 0.1 (≤96 h), 0
- `leak_wo_age`: days an open suspected-leak work order has been open, / 21
- `sla_urgency`: 1 − SLA hours left / 72
- `open_leak_wo`: 1 if a suspected-leak work order is open

**Label:** an expert latent function plus Gaussian noise, encoding engineering judgement:
```
latent = −2.2 + 2.6·x1 + 2.2·x2 + 0.4·x3 + 1.8·x4 + 0.8·x5 + 0.7·x6 + N(0, 1)
label_stress = 1 if latent > 0 else 0
```
Fitting `LogisticRegression(max_iter=1000)` on this file reproduces the app's hydraulic model exactly.

## Rules we follow
- **Labelled:** synthetic rows are always marked and never mixed silently with real data.
- **Deterministic:** the same seed gives the same data on every machine.
- **No leakage:** `ground_truth_tag` is never generated or used for ranking.
- **Limitation:** the synthetic data supports behaviour tests and baselines, not field-accuracy claims.

Regenerate inside the app: Scenarios & resilience → **Reset to baseline** (history), or app start (episodes).
