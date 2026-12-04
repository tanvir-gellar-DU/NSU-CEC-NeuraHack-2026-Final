# Data note

All data is synthetic, from the organizer's `Data_Pack/`. The pack is mounted **read-only** and never
modified. Nothing here is real customer data, and no public datasets were added.

## What is loaded
| Source | File | Rows | Notes |
|---|---|---|---|
| DMA master | `dma_master.csv` | 8 | geometry for 2 DMAs in `dma_boundaries.geojson`; centroids for all |
| DMA metrics | `dma_metrics.csv` | 17 real | 4 days for GUL-014 / DHN-003 / MDP-007, 1 day for the rest |
| Citizen reports | `citizen_reports.csv` | 5 | + 10 in Scenario B |
| Work orders | `work_orders.csv` | 4 | + merge update in Scenario E |
| Pressure events | `pressure_events.csv` | 3 | sensor feed status derived from `feed_status` |
| Critical sites, crews, landmark gazetteer | CSVs | 5 / 5 / 8 | crews are used as a capacity constraint |
| Invalid rows | `invalid_ingest.csv` | 6 | run separately; **all 6 rejected and logged** |
| Holdout | `holdout_injection.csv` | 2 | optional self-test (below) |

## Quirks handled at ingest
| Quirk | Handling |
|---|---|
| `data_quality_flags` is a string in CSV but an array in the schema | split on `|`, validated against the enum, stored pipe-joined |
| `assignee_role` written as the literal `null` | `null`, `NULL`, `None`, `nan` and empty all become NULL |
| Invalid timestamps / DMA IDs not in the master list | rejected (`invalid_timestamp:ts`, `unknown_dma`) and logged with the row number |
| Negative values, non-numeric values, unknown flags, missing DMA | `out_of_range`, `type_error`, `invalid_enum`, `missing_required` |
| `duplicate_of` only on some duplicates | TF-IDF / echo-signature clustering finds the rest (Scenario B: 10 → 5 clusters) |
| Language label sometimes wrong (Banglish labelled `en`) | re-detected from script + Banglish lexicon; mismatch flagged |
| Reports with no `dma_id_hint` or no coordinates | gazetteer alias → fuzzy alias → nearest centroid; ambiguous → `needs_review` |
| Billing batch: metered up, inflow flat, apparent loss negative | classified `billing_artifact`, never physical loss |
| Scenario C overlay has flags but no values | last known values carried forward; `observed_ts` keeps the original observation time, `ts` records when the flags apply |
| Intraday overlay (Scenario B at 18:00) | stored as a point-in-time row; used as the current observation |
| `ground_truth_tag` | stored for offline validation only; ranking proven independent (`test_ground_truth_tag_not_used_by_ranking`) |
| Dhaka local time | all logic in UTC; the UI shows UTC (local = UTC+6) |

## Generated history (required extension)
`app/ingest/history.py`, seed `20251201`. Every generated row has `is_generated = 1` and
`source = 'synthetic_v1'`. Original rows are unchanged; a test checks this.

* **Window:** 35 daily rows per DMA *before* that DMA's first real row (280 rows in total). That gives every
  DMA a 28-day robust baseline.
* **Anchoring:** each DMA keeps its own scale. Values are anchored to its first real row (consumption c₀,
  night flow nf₀, apparent loss l₀ = inflow₀ − c₀).
* **Model:**
  * consumption = c₀ · weekday factor (Friday 0.97, Saturday 0.985) · (1 + N(0, 1.2%))
  * apparent loss = l₀ · (1 + N(0, 8%))
  * inflow = consumption + loss
  * night flow = nf₀ · (1 + N(0, 2.5%)), capped below inflow/24
* **Recurring billing artifact:** placed one month before each observed artifact (DHN-003 on 2025-10-31,
  JTR-002 on 2025-11-02), with flag `billing_batch` and metered consumption ×1.33. It is excluded from
  baselines and exercises R1's artifact logic.
* **Hydraulic model training data:** 4,000 synthetic labelled episodes (seed 11) built from a documented
  latent rule (`_train_synthetic` in `hydraulic.py`). The learned weights encode the stated assumptions and
  are a placeholder for real labelled work-order outcomes. They are not field-validated.

## Holdout completion (documented test)
`holdout_injection.csv` only carries night flow. To make a complete metric record we supply:
* metered consumption = the last known value (customers unchanged)
* inflow = last inflow + Δnight-flow × 24 h (a leak runs all day)
* flags = `estimated`, `source = holdout_test`

Result: BRD-005 → `physical_loss` with priority > 30; UTT-011 (control) → `normal`.

## Scenario E post-repair assumption
When a work order closes with a repair resolution (`repair|fixed|clamp`), pressure events that began before
`closed_at` are treated as ending at `closed_at`. Reports received before then get weight 0.2 ("addressed").
New observations after the repair still count fully.

## Simulation clock
`now = max(2025-12-01T18:00Z, latest ingested timestamp)`, where a daily metric row counts as published 6 h
after it starts. It can be pinned with `SIM_NOW`.

## Assumptions
* Night flow measures physical loss better than daily consumption does; billing affects metered consumption
  only (from the pack README).
* Social-media reports are half as credible as app, call-centre or ward-booth reports; each duplicate
  cluster is one piece of evidence.
* Critical-site impact uses a 400 m radius around the report hotspot (or the DMA centroid).
* Crew availability is the snapshot in `crews.csv` (the evening of 2025-12-01).

## Limitations
* 8 DMAs and a few real days: the results are behaviour tests, not statistically meaningful accuracy.
* Generated history is stationary (no seasonality beyond weekdays, no rainfall). Real baselines would need
  60–90 days and holiday handling.
* Hydraulic weights come from synthetic episodes, not field outcomes.
* The gazetteer is incomplete. Unknown places are flagged for review, not resolved.
* Boundary polygons exist for only 2 DMAs; the others show as centroids.
* No rainfall/weather context. A demand surge is inferred from consumption and inflow, not from temperature.
