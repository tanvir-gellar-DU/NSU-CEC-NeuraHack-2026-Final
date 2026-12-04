# The Fusion Policy: What It Does

**Code:** `app/fusion/policy.py` (the policy), `app/fusion/engine.py` (when it runs), `app/fusion/fallback.py`
(the backup). **Version:** `fusion-policy-v1.2`, shown on every API response and in the header chip.

---

## 1. In one paragraph

Four intelligence roles each look at one part of the problem: **R1 Temporal** (meters), **R2 Hydraulic**
(pressure and work orders), **R3 Reports** (citizens) and **R4 Impact** (how much it matters). Each gives
an opinion per DMA. **Fusion is the decision layer that combines these opinions into one ranked queue.**
It does not simply add scores. It checks whether the roles **agree or conflict**, applies **named rules**
when they conflict, and produces for each DMA:
- a **priority** (0–100),
- an honest **confidence** (0–1),
- a **review_required** flag,
- a **pattern** and a **next safe step**,
- a full **explanation** of how the result was reached.

> The PDF (§7) requires this: *"a dedicated policy layer combines the outputs of the roles and deals with
> conflict. For example, if reports spike while SCADA stays flat, it should go verification-first and
> lower its hydraulic confidence. It then emits a confidence value or review_required."*
> It also says a single global anomaly score is **not sufficient**.

---

## 2. Where fusion sits

```mermaid
flowchart LR
    R1[R1 Temporal<br/>score, conf, label] --> F
    R2[R2 Hydraulic<br/>score, conf, feed status] --> F
    R3[R3 Reports<br/>score, conf, clusters] --> F
    R4[R4 Impact<br/>impact score] --> F
    F{{FUSION POLICY<br/>rules → combine →<br/>priority → confidence →<br/>decision}} --> Q[Ranked queue item<br/>per DMA]
    Q --> R5[R5 Explainer<br/>card + বাংলা alert]
    Q --> UI[Operator UI]
    F -. fails / switched off .-> FB[Fallback ranker<br/>conf 0.30, all review]
    FB --> UI
```

---

## 3. When fusion runs

Fusion runs whenever the data or the system state changes. Ordinary page views read the saved result
(the *snapshot*) and do not recompute.

| Trigger | Example |
|---|---|
| App start | `docker compose up` |
| New data | File upload, JSON ingest (debounced: a burst becomes one run), CLI |
| Scenario replay | Replay A–E |
| Case action | Open, assign, acknowledge, resolve… (crew capacity changes) |
| Fault toggled | Role down, model down, DB recovered |
| Reset / clock change | Reset to baseline |
| Explicit request | `GET /api/queue?fresh=true` |

Each run is logged in `fusion_runs` (`GET /api/fusion/runs`) with its trigger, mode, policy version and
duration. A run takes a fraction of a second for all DMAs.

---

## 4. What fusion receives

For each DMA, every role returns a `RoleOutput`:

| Field | Meaning |
|---|---|
| `score` s ∈ [0,1] | How strongly this role sees a problem |
| `confidence` c ∈ [0,1] | How much the role trusts its own inputs (e.g. low if its sensor is stale) |
| `label` | e.g. `physical_loss`, `billing_artifact`, `report_cluster`, `pressure_stress` |
| `evidence` | Facts that cite the exact data fields used |
| `data` | Details for rules and explanations (feed status, nf_pct, clusters…) |
| `status` | `ok`, `degraded` or `down` |

Base weights of the evidence roles: **temporal 0.40, reports 0.35, hydraulic 0.25**. R4 Impact is kept
separate: it decides *how much a problem matters*, not *whether there is one*.

---

## 5. What fusion does, step by step (per DMA)

```mermaid
flowchart TD
    A[Role outputs for one DMA] --> B[1. Which roles are available?<br/>down / fault-injected roles excluded]
    B --> C[2. Check conflict & quality rules<br/>artifact? verify-first? stale? multi-cause?<br/>hydraulic conflict? role gap?]
    C --> D[3. Evidence strength L<br/>0.7 × weighted avg + 0.3 × peak]
    D --> E[4. Priority P<br/>100 × 0.75L + 0.25 × gate × impact]
    E --> G[5. Confidence<br/>coverage × 1 − 0.35·disagreement<br/>× penalties, then caps]
    G --> H[6. Decide<br/>review_required, pattern,<br/>next safe step, alternatives]
    H --> I[7. Explain<br/>factor contributions, disagreements,<br/>caveats, rules fired, humans decide]
    I --> J[Queue item]
```

### Step 1: Available roles
A role is excluded if it crashed, returned nothing, or was switched off with fault injection. Its
confidence then counts as 0, which lowers coverage automatically.

### Step 2: Rules (checked before combining)

| Rule | Fires when | Effect |
|---|---|---|
| **R-ARTIFACT** | R1 labels `billing_artifact` (billing_batch flag, negative loss, or metered ↑ > 12% with inflow < +3%) | Next step = **desk data review, no crew**; caveat "not evidence of a leak". R1 has already capped its own score at 0.12 |
| **R-VERIFY-FIRST** | Reports ≥ 0.40 **and** temporal < 0.30 **and** hydraulic < 0.45, not an artifact | Hydraulic confidence × **0.6**; overall confidence **capped at 0.50**; **review required**; disagreement recorded; next step = **verify first** |
| **R-STALE-CAP** | Pressure feed `stale`/`offline`, or metric row `stale`/`estimated` | Confidence **capped at 0.55**; **review required**; caveat with the timestamp and minutes; "rank frozen on last live values" |
| **R-MULTI-CAUSE** | R1 labels `mixed_physical_loss_and_demand` | Pattern names both causes |
| **R-CORROBORATED** | Physical-loss signal (R1 ≥ 0.35) **and** (reports ≥ 0.30 **or** hydraulic ≥ 0.50) | Label "independent signals agree". *Does not raise confidence* |
| **R-HYDRAULIC-CONFLICT** | Physical loss, live feed, hydraulic < 0.20, no recent pressure event | Disagreement recorded; confidence × **0.85** |
| **R-ROLE-GAP** | Any evidence role, or the impact role, unavailable | Confidence × **0.85**; **review required**; caveat "fused from remaining roles" |
| **R-LOW-CONF** | Final confidence < 0.50 **and** priority ≥ 20 | **Review required** |
| **R-NO-AUTO-DISPATCH** | Always | Recommendations are advisory; a named human assigns |

Other recorded disagreements, without a rule name:
- loss high but no reports ("leak may not be visible yet")
- reports present during a billing artifact ("check supply separately")

### Step 3: Evidence strength L
```
avg  = Σ w·c·s / Σ w·c        (confidence-weighted average of the evidence roles)
peak = max(c·s)                (strongest single trusted signal)
L    = 0.7·avg + 0.3·peak
```
- **Consensus** decides most of the result.
- The **peak** keeps one very strong signal from being averaged away.
- An untrusted role (low c) automatically counts less.

### Step 4: Priority P (0–100)
```
gate = min(1, L / 0.3)
P    = 100 × (0.75·L + 0.25·gate·impact)
```
- **Evidence dominates (75%).** Impact (NRW volume, population, critical sites, SLA) adds up to 25%.
- **The gate:** impact only counts fully once there is real evidence (L ≥ 0.3). A hospital area with no
  evidence cannot jump the queue.

### Step 5: Confidence
```
coverage     = Σ w·c / Σ w                          (missing or untrusted roles lower it)
disagreement = max(s) − min(s) over roles with c ≥ 0.4
confidence   = coverage × (1 − 0.35·disagreement)
             × 0.85 (hydraulic conflict) × 0.85 (role gap)
             → min(confidence, cap)                 cap 0.50 verify-first, 0.55 stale
band: high ≥ 0.70 · medium ≥ 0.45 · low < 0.45
```
**Key property:** confidence is **monotone**. Missing, stale or conflicting data can only **lower** it.
No rule ever raises it.

### Step 6: Decide

**`review_required`** is true when at least one review reason exists (verify-first, stale, role gap, low
confidence) **and** P ≥ 15. While it is true, the case workflow **refuses Assign** until the operator
ticks "I reviewed the evidence".

**Pattern label**, first match wins:
1. Corroborated + report cluster → "Night-flow uplift + report cluster"
2. Verify-first → "Report-driven suspicion (unconfirmed by metrics)"
3. Otherwise R1's label (physical loss, multi-cause, billing artifact, demand surge, unusual pattern), then
   R3's report cluster, then R2's pressure stress
4. Otherwise "No unusual pattern"

**Next safe step**, first match wins:

| Condition | Step | Crew types |
|---|---|---|
| Billing artifact | DMA data review: meter/billing reconciliation (no excavation) | none |
| Verify-first | Verify first: call back reporters, spot-check pressure | pressure / acoustic |
| Physical loss + stale data | Acoustic crew: verify before excavation; restore telemetry | acoustic |
| Physical loss | Acoustic crew: verify before excavation | acoustic |
| Hydraulic ≥ 0.5 | Pressure survey / DMA boundary review | pressure / acoustic |
| L ≥ 0.2 | NRW analyst review (desk) | none |
| Otherwise | Monitor: no action needed now | none |

The system **never recommends excavation directly**; the strongest step is "verify before excavation".

**Alternatives considered:** every item lists five hypotheses, each marked supported / possible / not
supported / unknown, with a reason:
- physical leak
- billing/metering artifact
- demand surge
- report echo / rumour
- sensor/telemetry fault

**Humans still decide:** a list of the decisions left to people, e.g. whether to assign now or wait,
whether field findings justify excavation, and whether a billing batch fully explains a spike.

### Step 7: Explain
- **Factor table:** each role's score, confidence, weight and **contribution in points**. The
  contributions add up to P (the coloured bar on the card).
- **Rules fired,** each with its plain-English text.
- **Disagreements, caveats** (from every role), and the NRW loss band.

---

## 6. What fusion outputs (per DMA)

| Field | Example (GUL-014 baseline) |
|---|---|
| `priority_score` | 71.9 |
| `evidence_strength` (L) | 0.740 |
| `confidence` / `confidence_band` | 0.697 / medium |
| `review_required` / `review_reasons` | false / [] |
| `pattern_label` | Night-flow uplift + report cluster |
| `next_safe_step` | Acoustic crew – verify before excavation |
| `rules_fired` | R-CORROBORATED, R-NO-AUTO-DISPATCH |
| `factors` | temporal 15.6 · hydraulic 31.9 · reports 7.9 · impact 16.4 |
| `disagreements`, `caveats`, `alternatives_considered`, `human_decides` | … |
| `policy_version` | fusion-policy-v1.2 |

The engine then adds a crew suggestion (R4), the evidence card and Bangla alert (R5), and any open case.

---

## 7. Worked examples

### A. Agreement: GUL-014 at baseline
| Role | s | c | w |
|---|---|---|---|
| Temporal | 0.713 | 0.90 | 0.40 |
| Hydraulic | 0.995 | 0.85 | 0.25 |
| Reports | 0.451 | 0.825 | 0.35 |
| Impact | 0.656 | n/a | n/a |

- **Evidence strength:** avg = 0.598 / 0.861 = 0.695 · peak = 0.846 · **L = 0.740**
- **Priority:** gate = 1 → **P = 100 × (0.555 + 0.164) = 71.9**
- **Confidence:** coverage = 0.861 · disagreement = 0.995 − 0.451 = 0.544 → **0.861 × 0.810 = 0.697 (medium)**
- **Rules:** R-CORROBORATED. No cap, no review → **#1, acoustic crew, verify before excavation**.

### B. Conflict: DHN-003 in Scenario B (report flood)
- **The roles:** reports 0.70 (10 raw → 5 distinct), temporal 0.01 (meters normal), hydraulic 0.06
  (pressure normal).
- **Rule:** **R-VERIFY-FIRST** fires, so hydraulic confidence × 0.6 and the cap is 0.50.
- **Result:** P ≈ 22 (noticed, but not top), **confidence 0.50, review required**, pattern "Report-driven
  suspicion (unconfirmed by metrics)", next step **verify first**.
- **Assign gate:** the coordinator cannot assign a crew without ticking the review box.

### C. Stale data: GUL-014 in Scenario C (pressure stale 208 min)
- **R2 trusts itself less:** confidence 0.85 × 0.35, so coverage falls.
- **Rule:** **R-STALE-CAP** caps confidence at 0.55.
- **Result:** confidence **0.45 (low)**, review required, caveat "Pressure feed STALE since 14:32 (208
  min); rank frozen on last live values", next step **acoustic verify + restore telemetry**.
- **Per DMA:** DHN-003 (live sensor) is unaffected.

### D. Billing artifact: JTR-002 in Scenario A
- **R1:** labels `billing_artifact` (metered ↑, inflow flat) and caps its score at 0.12.
- **Rule:** **R-ARTIFACT**, giving P ≈ 10, next step **desk data review, no crew**.
- **Alternatives:** "Billing artifact: supported" and "Physical leak: not supported".

### E. Missing role: R3 switched off
- **Remaining roles:** temporal, hydraulic and impact are fused as usual.
- **Rule:** **R-ROLE-GAP** on every item: confidence × 0.85, review required.
- **UI:** yellow "Intelligence gap" banner.

---

## 8. Fallback ranker (when fusion is unavailable)

Used when the policy throws an error or **Model / fusion DOWN** is ticked (`app/fusion/fallback.py`):
```
P_fb = 100 × (0.4·clip(nf_pct/0.25) + 0.3·clip(loss_excess/60) + 0.2·[open leak WO] + 0.1·clip(reports_24h/10))
confidence = 0.30 (low), review_required = true, next step = manual review
```
- **Display:** a red **FALLBACK** banner, and the policy version changes to `fallback-rules-v1.0`.
- **Missing:** the fallback has no deduplication, no freshness checks and no artifact rule.
- **What that shows:** a billing artifact can climb the ranking in this mode, which demonstrates why the
  fusion layer matters.

---

## 9. Ablation: proving every role matters

After each fusion run, the engine **re-runs fusion with each role removed in turn** (`engine.ablation`)
and records, for every DMA, the rank and score with and without that role.
- **Where to see it:** the *Role ablation* table in the Scenarios & resilience tab,
  `GET /api/queue/ablation`, and the "rank without role" column in each item's factor table.
- **Test:** `test_every_role_affects_rank` checks that removing any role changes the result.

---

## 10. Design principles

1. **Separate layer.** Roles judge; fusion decides. Each can be tested and versioned independently.
2. **Explainable.** Every point of the priority can be traced to a role's contribution, and every rule
   has a name and a plain-English text.
3. **Conflict-aware.** Disagreement lowers confidence and is shown to the operator, not hidden.
4. **Monotone confidence.** Bad data can only make the system more cautious.
5. **Evidence before impact.** Impact orders credible problems but never creates them.
6. **Human in the loop.** `review_required` blocks assignment until a person acknowledges it.
   R-NO-AUTO-DISPATCH always applies.
7. **Graceful degradation.** Role gap → fused from the rest. Fusion failure → transparent fallback.
   DB failure → cached read-only snapshot.
8. **Versioned.** `policy_version` is in every response, so results can be audited and compared.

---

## 11. Code map

| What | Where |
|---|---|
| Weights, rule texts, next steps, pattern labels | `policy.py`: `BASE_W`, `RULES`, `STEPS`, `PATTERN_LABELS` |
| Per-DMA fusion (rules → L → P → confidence → decision) | `policy.py`: `fuse_one`; called for every DMA by `engine.fuse` |
| Alternatives considered | `policy.py`: `_alternatives` |
| When it runs, snapshot cache, debounce worker | `engine.py`: `compute`, `snapshot`, `request_refresh`, `_worker` |
| Ablation | `engine.py`: `ablation` |
| Fallback | `fallback.py`: `rank` |
| Tests | `tests/test_scenarios.py` (B, C, B+C, A, D, E), `tests/test_roles.py`, `tests/test_resilience_and_cases.py` |

See also: [INTELLIGENCE.md](INTELLIGENCE.md) for how each role scores, and [ARCHITECTURE.md](ARCHITECTURE.md) for
the end-to-end flow.
