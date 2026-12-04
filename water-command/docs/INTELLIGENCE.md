# Intelligence roles, fusion policy and validation

Every role is a separate module with its own version string. Each one is visible in the UI (factor table and
"Evidence by role") and in the API (`role_outputs`, `role_versions`). All of them change the rank; the
ablation panel proves it.

## How each role gives its score (plain words + equations)

Every role answers one question per DMA and returns two numbers:
- **score s** (0–1): how strongly it sees a problem.
- **confidence c** (0–1): how much it trusts its own data.

Notation: `clip(x)` means "limit x to the range 0…1". Example numbers are DMA-GUL-014 at baseline.

### R1 Temporal: "Is water really being lost?"
**In plain words:**
1. Learn what is *normal* for this DMA: the middle value (median) of the last 28 clean days, leaving out
   the latest 3.
2. Measure how far today is from normal: as a percentage, and in "normal-wobble units" (a robust z-score).
3. Add four signals:
   - night flow up (the main leak sign, since almost nobody uses water at night)
   - extra apparent loss
   - a slow steady drift (CUSUM)
   - "this combination looks odd" (Isolation Forest)
4. If the pattern looks like **billing paperwork** or **heat demand** instead of a leak, cap the score
   low.

```
nf_pct      = (night_flow_today − night_flow_median) / night_flow_median
loss_excess = (inflow − metered)_today − median(inflow − metered)          [kL/day]
z           = (today − median) / (1.4826 × MAD)                            robust z-score
CUSUM       S = max(0, S_prev + z_nightflow − 0.5)                         slow drift, alarm at S > 5
iso         = clip(−IsolationForest.decision_function(z) / 0.12)          odd combination

s_R1 = 0.40·clip(nf_pct / 0.25)                 night flow: +25% → full marks
     + 0.30·clip(loss_excess / (0.10·inflow))   loss: +10% of inflow → full marks
     + 0.15·clip(S / 10)                        drift
     + 0.15·iso                                 anomaly

billing artifact → s_R1 = min(s_R1, 0.12)       demand surge only → s_R1 = min(s_R1, 0.25)

c_R1 = 0.90 (≥21 baseline days) | 0.75 (≥14) | 0.55
       × 0.5 stale × 0.75 estimated × 0.8 interpolated × 0.6 if latest reading > 36 h old
```
*Example:* GUL-014 night flow +17% → s_R1 = **0.713**, c = 0.90.

### R2 Hydraulic: "Does the pipe network back it up, and can we trust the sensor?"
**In plain words:**
1. Look at pressure events: how severe, how low the pressure dropped, and **how recent** (old events fade
   out).
2. Look at open work orders: is a suspected-leak job open, how long has it been open, and how close is
   its SLA deadline.
3. A small **logistic-regression** model turns these into a probability (0–1) that the DMA is under real
   hydraulic stress.
4. Sensor freshness **does not change the score; it lowers the confidence.** Old data should make us
   less sure, never more alarmed.

```
recency       = 1.0 (≤6 h) | 0.6 (≤24 h) | 0.3 (≤48 h) | 0.1 (≤96 h) | 0
severity      = low 0.33 | medium 0.66 | high 1.0
pressure_low  = clip((170 − pressure_kPa) / 60)          0 at normal, 1 at ≤110 kPa
leak_wo_age   = clip(days_open / 21)                     3 weeks → 1
sla_urgency   = clip(1 − SLA_hours_left / 72)

x    = [severity×recency, pressure_low×recency, recency, leak_wo_age, sla_urgency, has_open_leak_WO]
s_R2 = 1 / (1 + e^−(β0 + β·x))                           logistic regression (β learned from 4,000 synthetic episodes)

c_R2 = 0.85 × (live 1.0 | stale 0.35 | offline 0.15)     no telemetry → 0.45
```
*Example:* GUL-014 has an open medium pressure event at 142 kPa and WO-8831 open 13 days →
s_R2 = **0.995**, c = 0.85 (live). In Scenario C the score stays the same but c drops to 0.85 × 0.35 ≈
0.30.

### R3 Citizen reports: "How many *independent* complaints are there?"
**In plain words:**
1. Clean each report, detect its language (Bangla / English / Banglish) and find its DMA from the
   landmark. Unclear places go to review.
2. Group duplicates into **clusters**:
   - the same post shared again (`duplicate_of`)
   - near-identical wording (TF-IDF similarity ≥ 0.75)
   - the same place + symptom + channel within 3 h (an echo)
3. Each **cluster counts once**, weighted by how trustworthy its channel is, how relevant the symptom is,
   and how recent it is.
4. Turn the total into a score with **diminishing returns**: the first few independent reports matter a
   lot, and a viral flood cannot reach 1.

```
cluster weight = channel × relevance × recency × addressed
    channel   : app / call centre / ward booth 1.0,  social 0.5
    relevance : no water / low pressure / leak visible 1.0,  ambiguous / vague 0.5,  off-topic 0.2
    recency   : ≤6 h 1.0 | ≤24 h 0.5 | ≤72 h 0.2 | older 0
    addressed : 0.2 if before a completed repair work order, else 1.0

eff  = Σ cluster weights                                  "effective number of witnesses"
s_R3 = 1 − e^(−eff / 2.5)                                 eff 1 → 0.33, eff 2.5 → 0.63, eff 5 → 0.86

c_R3 = 0.35 + 0.25·min(non-social clusters / 2, 1) + 0.20·(share of reports located) + 0.15·[≥2 channels]
```
*Example:* GUL-014 has 3 reports in 2 clusters, eff ≈ 1.5 → s_R3 = **0.451**. In Scenario B, DHN-003's 10
reports become 5 clusters with about 3 effective witnesses.

### R4 Impact: "How much does it matter?"
**In plain words:** score four things on a 0–1 scale, then take a weighted sum:
- how much water is being lost
- how many people live there
- whether hospitals, clinics or schools are nearby (within 400 m, measured with the haversine
  great-circle distance)
- how close the SLA deadline is

```
nrw  = clip(estimated loss kL/day / 120)                  middle of R1's loss band
pop  = population / largest DMA population
crit = clip(Σ site weights / 1.4)                         hospital 1.0, clinic 0.8, school 0.6 (×0.6 if > 400 m)
sla  = clip(1 − tightest SLA hours / 72)

s_R4 = 0.40·nrw + 0.20·pop + 0.25·crit + 0.15·sla
c_R4 = 0.80 (loss estimate available) | 0.65
```
*Example:* GUL-014: nrw 0.483, pop 0.689, crit 1.0 (clinic 163 m), sla 0.5 →
0.40×0.483 + 0.20×0.689 + 0.25×1.0 + 0.15×0.5 = **0.656**.

R4 also **suggests a crew**. It walks the queue in priority order and gives each item the first crew of the
right type that is on shift and has a free slot. This is a suggestion only.

### R5 Explainer: no score
R5 does not score anything. It fills fixed English and Bangla templates with the numbers above (e.g.
"night flow +17% vs 28d baseline", "রাতে পানির প্রবাহ … ১৭% বেশি") and lists the data fields it cited.

### How the scores become one priority (fusion, summary)
```
L    = 0.7 × (Σ w·c·s / Σ w·c) + 0.3 × max(c·s)          w: temporal 0.40, reports 0.35, hydraulic 0.25
P    = 100 × (0.75·L + 0.25·min(1, L/0.3)·s_R4)           impact only amplifies real evidence
conf = (Σ w·c / Σ w) × (1 − 0.35 × (max s − min s)), then rule caps (0.50 verify-first, 0.55 stale)
```
GUL-014: L = 0.740 → **P = 71.9**, confidence **0.697**. See [FUSION.md](FUSION.md) for the rules,
thresholds and worked examples.

## R1 – Temporal / NRW anomaly (`app/roles/temporal.py`, `r1-temporal-v1.1`)
* **Baseline:** for each DMA, the median and MAD of up to 28 clean days (flags `ok`, apparent loss ≥ 0). The 3
  days before the current row are excluded so a slowly building leak can't contaminate its own baseline.
  Changes are measured against the DMA's own baseline, never as absolute levels.
* **Signals:** night-flow uplift (% and robust z-score); apparent-loss (inflow − metered) excess; **CUSUM** on
  the standardized night flow (k = 0.5, h = 5), which gives the drift and its onset date; and an
  **IsolationForest** over `[nf_z, loss_z, consumption_z, inflow_z]`. The forest is trained on clean history
  from all DMAs, or loaded from `models/temporal_iforest.joblib`.
* **Pattern classifier** (separates the risk patterns):
  * `billing_artifact`: `billing_batch` flag, or negative apparent loss, or consumption up >12% while inflow
    is up <3%. Physical-loss score is capped at 0.12.
  * `physical_loss`: night flow ≥ +8% with z ≥ 3, or loss z ≥ 4 with excess above 3% of inflow.
  * `demand_surge`: consumption and inflow both up, with night flow flat. Score is capped at 0.25.
  * `mixed_physical_loss_and_demand`: both of the above, e.g. Scenario D.
* **Score** = 0.40·night-flow term + 0.30·loss term + 0.15·CUSUM + 0.15·IsolationForest.
* **NRW band** = the range between Δnight-flow × 24 h and the loss excess, ±10%.
* **Confidence** depends on baseline depth and is cut by `stale` (×0.5), `estimated` (×0.75) and
  observations older than 36 h (×0.6).

## R2 – Hydraulic / stress (`app/roles/hydraulic.py`, `r2-hydraulic-v1.0`)
* **Rule layer:**
  * pressure events become severity × recency and low-pressure × recency (open events count as current)
  * work orders become the age of an open `suspected_leak` order (days/21) and SLA urgency (1 − hours/72)
  * a completed repair work order marks earlier events as addressed
* **Learned weights:** a logistic regression trained on 4,000 synthetic labelled episodes (seeded), or loaded
  from `models/hydraulic_logreg.joblib`. Current coefficients: severity×recency 4.77, low-pressure×recency
  2.51, recency 0.94, leak-WO age 3.27, SLA urgency 1.19, open leak WO 1.08, intercept −3.62. The UI shows
  each feature's contribution.
* **Freshness only lowers confidence; it never raises the score.** Confidence is 0.85 × {live 1.0,
  stale 0.35, offline 0.15}; with no sensor it is 0.45. The `last_live_at` timestamp and minutes stale are
  reported.

## R3 – Citizen reports NLP (`app/roles/reports.py`, `r3-reports-v1.1`)
* **Normalize:** NFC, Bangla digits to ASCII, nukta forms folded (ড় ≡ ড+়), chandrabindu dropped
  (বাঁধ ≈ বাধ), punctuation removed.
* **Language** is re-detected from the script plus a Banglish lexicon. This catches "Mirpur 10 e shower e pani
  kom" labelled `en`. Mismatches are reported.
* **DMA resolution order:**
  1. valid `dma_id_hint`; a conflict with the gazetteer is flagged for review
  2. landmark field matched to gazetteer aliases
  3. an alias found in the text
  4. fuzzy alias match (rapidfuzz ≥ 90)
  5. nearest DMA centroid within 1.5 km

  **More than one candidate DMA → `needs_review`, never a guess** ("Mirpur" alone matches both MDP-007 and
  MDP-019).
* **Symptom tagging** uses a bilingual lexicon: no_water, low_pressure, leak_visible, off_topic
  (জলাবদ্ধতা/waterlogging), ambiguous, vague.
* **Dedup** (union-find), applied within the same DMA and a 3 h window. Two reports are grouped when any of
  these holds:
  * an explicit `duplicate_of`
  * character n-gram TF-IDF cosine ≥ 0.75
  * same landmark + symptom + channel (a repost echo)
  * optionally, multilingual embedding similarity ≥ 0.85 (when `models/report_encoder` exists)
* **Credibility:** each cluster counts once, at the weight of its best channel (app/call centre/ward booth
  1.0, social 0.5). That is multiplied by symptom relevance and recency (≤6 h 1.0, ≤24 h 0.5, ≤72 h 0.2).
  Score = 1 − exp(−effective/2.5).
* **Scenario B:** 10 raw reports collapse to 5 clusters with an effective weight of 3.0. The *viral post is
  not mistaken for the truth.*

## R4 – Impact ranker + crew allocation (`app/roles/impact.py`, `r4-impact-v1.0`)
* **Impact** = 0.40·NRW volume (band midpoint / 120 kL/day) + 0.20·population + 0.25·critical sites
  (hospital 1.0 / clinic 0.8 / school 0.6, inside the DMA or within 400 m of the report hotspot) + 0.15·SLA
  urgency.
* **Crew allocation:** greedy, in rank order. The crew type must match the safe next step, the crew must be
  on shift and `available`, and `max_jobs_per_shift` is respected, counting active cases. The output is a
  **suggestion only**.

## R5 – Explainer (`app/roles/explain.py`)
Deterministic English and Bangla templates. Each number comes from a role's stored evidence, and
`cited_fields` lists which fields were used. No LLM; wording is constrained to "suspected loss / needs
verification / unusual pattern".

## Fusion policy (`app/fusion/policy.py`, `fusion-policy-v1.2`)
```
evidence  L = 0.7·Σ(wᵢcᵢsᵢ)/Σ(wᵢcᵢ) + 0.3·max(cᵢsᵢ)        w: temporal .40, hydraulic .25, reports .35
priority  P = 100·(0.75·L + 0.25·min(1, L/0.3)·impact)     (impact only amplifies real evidence)
confidence = coverage·(1 − 0.35·disagreement), then rule caps; coverage = Σwᵢcᵢ / Σwᵢ (down role → c = 0)
```
| Rule | Trigger | Effect |
|---|---|---|
| R-ARTIFACT | R1 = billing artifact | physical evidence suppressed, next step = data review, no field crew |
| R-VERIFY-FIRST | reports ≥ 0.4 while temporal < 0.3 and hydraulic < 0.45 | hydraulic confidence ×0.6, confidence capped at 0.50, review_required, next step = verify first |
| R-STALE-CAP | feed stale/offline or values stale/estimated | confidence capped at 0.55, review_required, rank uses frozen last-known values, caveat with timestamps |
| R-CORROBORATED | physical loss + (reports ≥ 0.3 or hydraulic ≥ 0.5) | pattern "night-flow uplift + report cluster" |
| R-MULTI-CAUSE | physical loss and demand surge together | multi-cause narrative and alternatives |
| R-HYDRAULIC-CONFLICT | loss high but live pressure stable with no recent event | disagreement surfaced, confidence ×0.85 |
| R-ROLE-GAP | role down / failed | remaining roles re-weighted, gap shown, confidence ×0.85, review_required |
| R-LOW-CONF | confidence < 0.50 | review_required |
| R-NO-AUTO-DISPATCH | always | advisory only |

**Fallback ranker** (`fallback.py`): transparent rules on raw data (night flow %, loss excess, open leak work
order, raw report count). Confidence is 0.3 and every item is `review_required`.

## Validation approach
* **Scenario assertions** (`tests/test_scenarios.py`):
  * A: artifact, not a leak
  * B: verification-first, confidence ≤ 0.5, disagreement surfaced
  * C: confidence capped, timestamps kept, values carried forward
  * **B + C on the same baseline**
  * D: multi-cause
  * E: work order merged with owner kept, audit trail, case closed, score drops by > 20
* **Holdout self-test:** `holdout_injection.csv` is completed with documented assumptions. BRD-005 is detected
  as `physical_loss` (score > 30); the negative control UTT-011 stays `normal`.
* **Leakage guard:** the ranking is identical when `ground_truth_tag` is wiped
  (`test_ground_truth_tag_not_used_by_ranking`).
* **Ablation:** every role changes scores by ≥ 2 points (`test_every_role_affects_rank`). The live ablation is
  in the UI.
* **Offline ground-truth check** (`scripts/validate_ground_truth.py`): R1 is re-run at every real metric row
  using only the data up to that row (no look-ahead), with Scenarios A and D and the holdout included.
  **22/22 rows match the expected class.** That covers physical-leak onsets (GUL-014, MDP-007, BRD-005),
  billing artifacts (DHN-003 11-30, JTR-002 12-02), the heat surge (MDP-007 11-29 → `demand_surge`) and
  every negative. GUL-014 is already flagged `unusual_pattern` on 11-29 and 11-30 (scores 0.23 and 0.43),
  before its tagged onset on 12-01. That is an early warning, not a false alarm: night flow was already
  rising. The MDP-007 12-03 row (tagged heat surge) is reported as `mixed`, because the leak is still present.
* **Synthetic-episode benchmark** (`scripts/eval_synthetic_episodes.py --n 320`, seed 7): leak, billing,
  surge and normal episodes are injected into each DMA's clean history, 80 of each.

  | Night-flow uplift (4-day ramp) | 5% | 10% | 15% | 25% |
  |---|---|---|---|---|
  | R1 detection rate | 0.10 | 0.70 | 1.00 | 1.00 |

  False "physical loss" rate: **0/80** billing artifacts (all labelled `billing_artifact`), **0/80** demand
  surges (all labelled `demand_surge`), **0/80** normal days. Small leaks (≈5%) sit inside normal noise and
  are caught later by CUSUM as they grow. That is the honest sensitivity floor.
* **Limits:** with 8 DMAs and a few labelled days, these are behaviour tests, not statistical accuracy
  estimates. The notebook (`notebooks/train_and_validate.ipynb`) shows how to measure precision/recall on
  generated leak episodes and how to train replacement models.
