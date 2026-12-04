# NRW Command – Problem, Solution and User Manual

This guide has three parts:
- **Part 1** – the problem the NeuraHack 2026 final asks us to solve
- **Part 2** – how our platform meets each requirement in the problem statement
- **Part 3** – a complete user manual: every screen, panel, badge and button

---

# Part 1 – The problem

## 1.1 The situation
A city water utility (think WASA in Dhaka) loses a large share of the water it produces before it is billed.
This is **non-revenue water (NRW)**. The causes include:
- leaking pipes and failed joints (physical loss)
- metering errors and billing artifacts (apparent loss, but not real water lost)
- problems at the boundaries between district metering areas (DMAs)

The city is divided into **DMAs**, zones where the water flowing in (**inflow**) is compared with the water
billed (**metered consumption**). The gap between them is the **apparent loss**. The minimum flow in the
middle of the night (**night flow**) is a classic leak indicator: hardly anyone uses water at 3 a.m., so
rising night flow usually means water escaping.

## 1.2 Why it is hard
The control room works from **several imperfect signals that overlap and sometimes contradict each other**:

| Signal | What can go wrong |
|---|---|
| DMA metrics (night flow, inflow, consumption) | A **billing batch** inflates consumption and looks like an anomaly; a **heat wave** raises demand |
| Pressure sensors (SCADA) | Feeds go **stale or offline**; a frozen reading looks like "everything is fine" |
| Work orders | Old open orders pile up; SLAs expire |
| Citizen reports | **Duplicated, viral, vague**, written in Bangla, English or Banglish, often without a location |

And the operational constraints:
- **Crews are limited.** On the demo evening only **one** night acoustic crew is free.
- **Wrong priorities cost twice:** wasted crew time, and people (including clinics and schools) left with
  low pressure for longer.
- **Overconfident automation is dangerous.** If the system sounds certain while its data is stale, operators
  will be misled.

## 1.3 What the challenge asks for
Build a **decision-support platform** that:
1. watches DMA indicators and open work
2. flags **more than one type of risk pattern**, with evidence and a statement of uncertainty
3. reads citizen reports **without mistaking a viral post for the truth**
4. **ranks** what to investigate, considering SLA, critical sites and crew limits
5. **fuses** signals that agree and signals that conflict, and says how confident it is
6. supports **human-owned cases**: assign, acknowledge, escalate, close, audit
7. **explains** every recommendation with evidence the operator can inspect
8. **stays observable** and degrades safely when ingest or a model fails
9. handles modest **load** on a documented API path

**It must not:** prove illegal use, change billing or service automatically, control valves, or show high
confidence on stale or missing data.

---

# Part 2 – Our solution, requirement by requirement

## 2.1 Architecture in one picture
```
Data_Pack ─► INGEST (schema validation, rejections logged, labelled synthetic history)
                 │
                 ▼
   ┌──────────────┬──────────────┬──────────────┬──────────────┐
   R1 Temporal     R2 Hydraulic   R3 Citizen      R4 Impact
   / NRW anomaly   / stress       reports (NLP)   ranker + crews
   └──────────────┴──────┬───────┴──────────────┴──────────────┘
                         ▼
          FUSION POLICY (conflict rules, confidence, review_required)
                         ▼   (fallback ranker if fusion/model fails)
          R5 EXPLAINER (English + বাংলা, bound to evidence)
                         ▼
     OPERATOR UI  ◄──►  API  ◄──►  CASE WORKFLOW + AUDIT
                         ▼
          /health · /metrics (Prometheus, Grafana) · JSON logs
```
**Technology:** Python 3.11, FastAPI, SQLite, scikit-learn, rapidfuzz; a web UI in plain JavaScript with
Leaflet maps; Docker Compose with Prometheus and Grafana. Everything runs on CPU.

## 2.2 Mandatory capabilities (PDF §6)
| Requirement | How we meet it |
|---|---|
| **Ingest ≥2 source types** | **8** source types: DMA master, metrics, citizen reports, work orders, pressure events, critical sites, crews, landmark gazetteer, plus the scenario JSON files |
| **≥2 risk pattern types with evidence** | **6** patterns: physical loss (night-flow uplift), billing/metering artifact, demand surge, multi-cause (loss + surge), citizen report cluster, pressure stress / aging work order. Each comes with a written statement of evidence, not just a colour |
| **Ranked queue with explicit factors** | Each item shows its score split into the 4 role contributions, each role's own score, confidence and weight, and the rank it would have without that role |
| **Lower confidence or safe fallback on missing / late / conflicting data** | Confidence is capped at 0.55 on stale data and 0.50 on unconfirmed reports; a role that fails is dropped and the gap shown; if fusion fails a fallback ranker takes over; if the database fails the UI goes read-only |
| **Case workflow** | open → assign → acknowledge → start → resolve → close, plus escalate, reopen, and close-as-false-positive; status is visible on the queue and every step is audited |
| **Operator-facing application** | Web UI with 6 tabs (Part 3) |
| **Meaningful AI / ML / NLP / statistics / optimization** | Robust statistics, CUSUM, IsolationForest, logistic regression, TF-IDF clustering, fuzzy matching, multi-criteria scoring and constrained crew allocation, all of which change the ranking |
| **Reproducible deploy, observability, resilience demo, load test** | `docker compose up`; `/health`, `/metrics`, Grafana dashboard, JSON logs; fault-injection switches; Locust load test with 0 errors over about 9,000 requests |
| *Recommended:* map, Bangla/English report NLP, Bangla alert | Leaflet map; R3 handles all three languages; every item has a Bangla alert |
| *Optional:* crew scheduling | R4 suggests crews within shift and capacity limits |

## 2.3 The intelligence roles (PDF §7)
Each role is a separate module (`app/roles/`) with its own version number, and all of them feed one fusion
step.

| Role | Question it answers | Techniques |
|---|---|---|
| **R1 Temporal / NRW anomaly** | "Is more water leaving this DMA than usual, and is it real loss or a data artifact?" | Per-DMA 28-day baseline (median/MAD), robust z-scores, CUSUM drift with onset date, IsolationForest, and a classifier that tells physical loss, billing artifacts and demand surges apart |
| **R2 Hydraulic / stress** | "Do pressure and work orders point to a problem, and can we trust the pressure feed right now?" | Rules turn pressure events (severity × recency) and work-order age and SLA into features; a logistic regression weights them; feed freshness lowers confidence |
| **R3 Citizen reports** | "What are people actually reporting, where, and how many *independent* reports are there?" | Bangla/English/Banglish normalisation, language re-detection, landmark → DMA mapping (ambiguous places flagged), symptom tagging, duplicate clustering (TF-IDF plus echo detection), credibility weighting (social posts count half; each cluster counts once) |
| **R4 Impact ranker** | "How much does it matter, and who can go?" | Multi-criteria impact: loss volume, population, critical sites within 400 m, SLA. Greedy crew allocation that respects crew type, shift and job limits |
| **R5 Explainer** | "Tell the operator why, in English and Bangla." | Fixed templates; every number comes from stored evidence, and the fields used are listed |

**Fusion policy (mandatory).** A dedicated policy layer combines the roles, then applies named rules:

| Rule | When | What it does |
|---|---|---|
| **R-VERIFY-FIRST** | Reports are high while metrics and pressure look normal | Verification first; hydraulic confidence lowered; overall confidence capped at 0.50; review required |
| **R-STALE-CAP** | Pressure feed stale/offline, or values stale/estimated | Confidence capped at 0.55; timestamps shown; rank based on last known values; review required |
| **R-ARTIFACT** | Billing-batch signature | Not treated as a leak; next step is a desk data review with no crew |
| **R-MULTI-CAUSE** | Leak and demand surge at the same time | Multi-cause narrative; loss estimated net of demand |
| **R-CORROBORATED** | Independent signals agree | Pattern "night-flow uplift + report cluster" |
| **R-HYDRAULIC-CONFLICT** | Loss indicators high but live pressure stable | Disagreement shown; confidence reduced |
| **R-ROLE-GAP** | A role is down | Remaining roles re-weighted; gap shown; review required |
| **R-LOW-CONF** | Confidence below 0.50 | Review required |
| **R-NO-AUTO-DISPATCH** | Always | Recommendations are advisory only |

Every item gets a **confidence** value from 0 to 1, a **band** (high / medium / low), and a
**`review_required`** flag.

## 2.4 Decision support and explainability (PDF §8)
For every DMA the platform shows the PDF's evidence-card format:
```
PRIORITY CASE: DMA-GUL-014 | Rank #1
Pattern: Night-flow uplift + report cluster
Evidence: night flow +17% vs 28d baseline; apparent loss +36 kL/day; 3 reports in 6h (2 distinct); WO-8831 open 13d
Impact: suspected loss band 33-83 kL/day; clinic within 163 m
Next step: Acoustic crew – verify before excavation
Confidence: medium (0.70)
Caveat: …
```
It also shows **where signals disagree**, the **alternatives considered** (leak, billing artifact, demand
surge, rumour, sensor fault, each with a verdict), **what humans still decide**, and a **Bangla alert** in
the style of the PDF example.

## 2.5 Scenarios (PDF §9)
Each scenario can be replayed from the UI, the API or the command line.

| ID | Condition | What our platform does | Verified by |
|---|---|---|---|
| **A** | Billing-cycle spike (JTR-002) | Labelled *billing artifact*, rule R-ARTIFACT, routed to data review, low priority | test |
| **B** | Report flood, flat metrics (DHN-003) | 10 reports → 5 distinct; R-VERIFY-FIRST; confidence 0.50; review required; disagreement shown | test |
| **C** | Stale / offline pressure | GUL-014 is stale (since 14:32) and MDP-007 offline: confidence falls to 0.45 and 0.30, timestamps are shown, values are carried forward with their original observation time, and DHN-003 (live) is unaffected | test |
| **D** | Heat + real leak (MDP-007) | Multi-cause narrative; both hypotheses "supported" | test |
| **E** | Work order closed | WO-8831 merged with its owner kept; linked case resolved and closed in the audit; GUL-014 score falls from 72 to 26 | test |
| **B + C** | Tie-break: both on the same baseline | Both behaviours hold at the same time | test |

## 2.6 Resilience (PDF §10)
| Condition | Behaviour | How to demo it |
|---|---|---|
| Model service unavailable | Fallback ranker + manual-review flag on every item | Fault switch "Model / fusion service DOWN" |
| Invalid ingest | Rejected with a reason, logged, counted | "Run invalid-ingest test" → Ingest log tab |
| Low confidence | Human review; assignment refused without acknowledgement | Try to assign a review-required item |
| DB / cache issue | Cached snapshot served read-only; writes refused | Fault switch "Database unavailable" |
| One role down | Remaining roles fused; gap shown | Fault switch on any role |

## 2.7 Deployment and testing (PDF §11)
| Area | Our evidence |
|---|---|
| Deploy | `docker compose up --build` (or `./run.sh` without Docker); the Data_Pack loads automatically |
| Observe | `/health`, `/ready`, `/metrics`; Grafana dashboard with 15 panels; JSON logs for ingest, fusion runs and case events |
| Load | Locust, 50 users, 60 s, normal run and one-role-down run: **0 errors**, queue p95 110 ms (`docs/LOADTEST.md`) |
| Hygiene | No hard-coded secrets; schema and request validation; citizen text, phone numbers and e-mails redacted from logs; non-root container |

## 2.8 Data responsibilities (PDF §12)
- Baseline files loaded; `invalid_ingest.csv` run separately (all 6 rows rejected with reasons).
- **Extended history:** 35 generated days per DMA, labelled `is_generated=1`, `source=synthetic_v1`;
  original rows unchanged.
- `ground_truth_tag` used **only** for offline validation; a test proves the ranking ignores it.
- Data note: `docs/DATA_NOTE.md`.

## 2.9 Validation results
| Check | Result |
|---|---|
| Automated tests | **36 / 36 pass** |
| Ground-truth rows (no look-ahead) | **22 / 22** classified as expected |
| Synthetic leak benchmark | Leaks ≥15% night-flow uplift detected **100%**; 10% → 70%; 5% → 10% |
| False "leak" alarms | **0 / 240** across billing artifacts, demand surges and normal days |
| Holdout self-test | BRD-005 leak detected; UTT-011 control stays normal |

## 2.10 Guardrails (PDF §15)
- Wording is limited to "suspected loss", "needs verification" and "unusual pattern"; a test scans all
  generated English and Bangla text for banned terms.
- No automation dispatches crews, touches valves or changes billing.
- Explanations are templates bound to stored evidence; no LLM generates them.
- Known false positives (billing spike, heat surge, viral posts, waterlogging posts, frozen sensors) are
  documented in `docs/RESPONSIBLE_DESIGN.md`.

---

# Part 3 – User manual

## 3.1 Starting and stopping
| Task | Command / action |
|---|---|
| Start | `docker compose up --build` in `water-command/`, then open **http://localhost:8000** |
| Start with monitoring | `docker compose --profile monitoring up --build` (Grafana at http://localhost:3000) |
| Start without Docker | `./run.sh` |
| Check health | http://localhost:8000/health shows `"status":"ok"` |
| Stop | `docker compose down` |
| Return to clean data | UI: Scenarios & resilience → **Reset to baseline** |

> **About time in the app:** the data describes the evening of **1 December 2025 (UTC)**. The app runs on
> this **simulation time**, shown in the header, not on today's date. All times are UTC (Dhaka = UTC+6).

## 3.2 Screen layout
```
┌──────────────────────────────────────────────────────────────────────────────┐
│ HEADER: logo · status chips · role selector · your name                      │
├──────────────────────────────────────────────────────────────────────────────┤
│ BANNERS (only when something is degraded)                                    │
├──────────────────────────────────────────────────────────────────────────────┤
│ TABS: Command queue | Cases | Citizen reports | Scenarios & resilience |     │
│       Ingest log | Audit                                                     │
├───────────────────────┬────────────────────────┬─────────────────────────────┤
│ QUEUE (ranked list)   │ MAP                    │ DETAIL (evidence & case)    │
└───────────────────────┴────────────────────────┴─────────────────────────────┘
```

## 3.3 Header
### Status chips
| Chip | Meaning |
|---|---|
| 🕒 **sim time** | The platform's current time on the data's timeline (UTC) |
| **FUSION · fusion-policy-v1.2** (green) | Normal mode: all intelligence is fused by the policy, version shown |
| **FALLBACK** (red) | The fusion/model service is unavailable; ranking uses simple rules and everything needs manual review |
| **READ-ONLY (cached)** (red) | The database is unavailable; you see the last good snapshot and cannot change anything |
| **ingest: ok / degraded** | `degraded` means at least one data feed (e.g. a pressure sensor) is stale or offline |
| **temporal ● / hydraulic ● / reports ● / impact ●** | Health of each intelligence role. **○ down** means that role is not contributing right now |
| **scenarios: B, C** | Which scenario files have been replayed since the last reset |

### Role selector and name
- **Role selector:** Control-room coordinator, Crew / leak-detection lead, or NRW analyst. Switching role
  opens that role's most useful tab (Command queue, Cases, Citizen reports) and fills in a demo name.
- **Name box:** the name recorded in the audit trail for your actions. Type your own name before acting on
  cases.

## 3.4 Banners
Banners appear under the header only when something needs attention:
| Banner | Meaning | What to do |
|---|---|---|
| 🟥 **FALLBACK MODE** | The intelligence pipeline is down; rule-based ranking only | Treat the queue as a rough list; review everything manually |
| 🟥 **READ-ONLY** | Database unavailable; showing a cached snapshot (time given) | Don't rely on new data; case actions are disabled until recovery |
| 🟨 **Intelligence gap** | One or more roles are unavailable; the ranking uses the rest | Expect lower confidence; affected items need review |
| 🟨 **Degraded ingest** | Lists sensors that are stale/offline and since when | Treat those DMAs' hydraulic evidence as old; restore telemetry if possible |

## 3.5 Tab 1 – Command queue
This is the main working screen for the coordinator.

### A. Queue (left column)
The DMAs are sorted by **priority**, highest first. Header: number of DMAs and how long the last computation
took. Legend: blue = Temporal, teal = Hydraulic, orange = Reports, purple = Impact.

**Each queue card shows:**
| Element | Meaning |
|---|---|
| **#1, #2 …** | Rank in the investigation queue |
| **Name and DMA ID** | e.g. Mohammadpur Beribadh, DMA-GUL-014 |
| **Big number** (0–100) | **Priority score**: how strongly this DMA should be investigated, combining evidence and impact |
| **Coloured bar** | The score split by role: each segment is how many points that role contributed. Hover a segment for its value |
| **conf high/medium/low 0.xx** | **Fused confidence**: how much the system trusts its own assessment (green ≥ 0.70, amber 0.45–0.70, red < 0.45) |
| **REVIEW REQUIRED** (red) | A human must review the evidence before a crew can be assigned. Reasons are in the detail panel |
| **pressure live / stale Nm / offline Nm** | State of the DMA's pressure sensor and minutes since its last live reading. "no pressure sensor" = no telemetry in this DMA |
| **fallback** | The item came from the fallback ranker |
| **CASE-… · status · owner** (blue) | An active case exists, with its status and owner |
| **Pattern line** | What kind of problem is suspected, e.g. "Night-flow uplift + report cluster" |
| **→ Next step** | The **safe next step** the system recommends (advisory) |

Click a card to open its details on the right; the map pans to it. The queue refreshes automatically every
15 seconds.

### B. Map (centre)
| Symbol | Meaning |
|---|---|
| Circle (one per DMA) | **Size and colour = priority**: red ≥ 50, amber 20–50, grey < 20 |
| **Dashed thick outline** | That DMA is review-required |
| Blue outlined areas | DMA boundary polygons (provided for 2 DMAs; the rest show as circles at their centre) |
| 🏥 / 🏫 | Critical sites (clinic/hospital, school). Hover for the name |
| Small orange dots | Citizen reports with coordinates |

Hover a circle for rank, score and confidence; click it to select that DMA. The base map is OpenStreetMap
and needs internet. Without it the circles still show on a plain background.

### C. Detail panel (right), top to bottom
1. **Title line:** rank, name, DMA ID and the confidence badge.
2. **review_required box** (red, if present): why review is needed (e.g. "Reports not corroborated by
   metrics", "Stale/offline/estimated input data", "Role(s) unavailable", "Confidence below 0.50"), and a
   reminder that there is no auto-dispatch.
3. **Evidence card** (dark box), in the PDF's format:
   - *Pattern:* the suspected problem type
   - *Evidence:* the key measured facts (e.g. night flow vs baseline, apparent loss, report counts, old work
     orders)
   - *Impact:* suspected loss band in kL/day and the nearest critical site
   - *Next step:* the safe action recommended
   - *Confidence:* band and value, and whether review is required
   - *Caveat:* the most important limitation (stale feed, estimated values, etc.)
4. **Bangla alert (বাংলা সতর্কবার্তা):** the same message in Bangla for field staff. The line underneath says
   how it was generated (templates, no AI text generation) and which data fields it cites.
5. **Case ownership:** the case box (see 3.6) and the **crew suggestion**, e.g. "Suggest Night Acoustic
   Crew 1 (CREW-N1); 1 slot left this shift. Human assignment required." If no crew fits it says why
   (busy, off shift, at capacity) and names the next shift.
6. **Ranking factors table:**
   | Column | Meaning |
   |---|---|
   | Role | R1 Temporal, R2 Hydraulic, R3 Reports, R4 Impact, plus the role's finding (e.g. `physical_loss`, `stable_hydraulics`, `report_cluster`) |
   | score | That role's signal strength, 0–1 |
   | conf | How much that role trusts its own signal (data quality, freshness), 0–1 |
   | weight | The role's base weight in the fusion policy |
   | contrib. | Points this role added to the priority score (the contributions add up to the score) |
   | status | ok / degraded / no_data / down |
   | rank w/o role | **Ablation:** where this DMA would rank if the role were removed, with the score change. This shows every role really matters |
7. **Fusion rules fired:** each rule ID (see 2.3) with a plain-language description.
8. **Where signals disagree** (amber boxes): which roles contradict each other and how, e.g. "Reports elevated
   but night flow/apparent loss and pressure look normal".
9. **Caveats & data quality** (pink boxes): every limitation, e.g. stale feed with timestamp, values carried
   forward, echo pattern in reports, synthetic share of the baseline.
10. **Night flow & apparent loss chart:** the last 21 days. Blue line = night flow, orange line = apparent
    loss. Small dots mark **real** data rows (the others are generated history); red dashed lines mark
    flagged days (billing batch, stale).
11. **Evidence by role:** the full evidence list from each role. Each line cites its source field in
    `[brackets]`; caveats are in grey.
12. **Alternatives considered:** each hypothesis (physical leak, billing artifact, demand surge, report
    rumour, sensor fault) with a verdict (supported / possible / not supported / unlikely) and the reason.
13. **Humans still decide:** decisions the system deliberately leaves to people, e.g. whether to send a crew
    now, and whether field findings justify excavation.

## 3.6 Case workflow
A **case** records who owns the response for a DMA. Opening a case does **not** send anyone.

### Case box buttons
| Button | Allowed when | What it does | Notes |
|---|---|---|---|
| **Open case** | No active case for this DMA | Creates a case (status `open`), links the DMA's open work order if one exists, records the rank, score and confidence at that moment | One active case per DMA |
| **Assign** | open, assigned, escalated | Sets the **owner**, optional **crew** and **next step** → `assigned` | Owner required; crew must be available and under its job limit; for review-required items you must tick "I reviewed the evidence…" |
| **Acknowledge** | assigned | The owner confirms receipt → `acknowledged` | Usually done by the crew lead |
| **Start work** | acknowledged, escalated | → `in_progress` | |
| **Resolve** | acknowledged, in_progress | → `resolved` | Add a note on what was found |
| **Close** | resolved | → `closed` | |
| **Reopen** | resolved | → `in_progress` | If the problem returns |
| **Escalate** | open, assigned, acknowledged, in_progress | → `escalated` | Add a note explaining why (e.g. "needs excavation team") |
| **Close as false positive** | any non-closed status | → `closed_false_positive` | **Note required**: the analyst documents why (e.g. "billing batch explains spike") |
| **Add note** | any non-closed status | Adds a note to the audit; status unchanged | Write the note in the dialog |
| **Timeline** | always | Shows the case's full audit history | |

### Status flow
```
open ──assign──► assigned ──acknowledge──► acknowledged ──start──► in_progress ──resolve──► resolved ──close──► closed
  │                 │                          │                      │                       │
  └──escalate───────┴──────────escalate────────┴───────escalate───────┘                    reopen
                                    any status ──close as false positive──► closed_false_positive
```
Invalid moves (e.g. closing an unresolved case) are refused with an explanation.

### The assign dialog
- **Owner:** the named person responsible.
- **Crew:** list of crews with status and current jobs vs maximum. Busy or off-shift crews are greyed out.
  The suggested crew is pre-selected.
- **Next step:** pre-filled with the system's safe next step; edit if needed.
- **Review checkbox** (only for review-required items): you confirm you read the evidence, caveats and
  confidence. Without it, assignment is refused. This is the "no auto-dispatch" safeguard.
- **Note:** optional, but recommended.

### Automatic closure from the work-order system (Scenario E)
When a linked work order is closed in the utility's system (e.g. `work_order_update.json`), the case is
resolved and closed automatically. The owner is kept and the resolution code and notes are recorded in the
audit.

## 3.7 Tab 2 – Cases
A table of all cases. **Export audit CSV** downloads the full audit.
| Column | Meaning |
|---|---|
| Case | Case ID (CASE-zone-DMA number-suffix) |
| DMA | District metering area |
| Status | Current workflow status |
| Owner | Named person responsible |
| Role | Assignee role (e.g. crew_lead_night) |
| Crew | Assigned crew |
| Next step | Agreed next action |
| WO | Linked work order |
| Rank @open | Queue rank when the case was opened |
| Conf | Fused confidence when the case was opened |
| Timeline | Opens the audit history |

If there are no cases yet, the tab says so and offers a **Go to Command queue** button. Cases are only created by
a person (Command queue → select a DMA → **Open case**), and **Reset to baseline** deletes all cases.

**Work orders table** (below the cases): the utility's existing work orders, including ID, DMA, type, status,
priority hint, opened time, SLA hours left, assignee role, closure time, resolution code and notes, and the
**linked case**. A case links automatically to its DMA's open work order. Closing that work order (Scenario E)
closes the case.

## 3.8 Tab 3 – Citizen reports
Every report after NLP processing, grouped into **duplicate clusters**. The summary line at the top gives
total reports vs distinct clusters.
| Column | Meaning |
|---|---|
| Cluster | Cluster ID (named after its first report) and how many reports it contains. **A cluster counts as one piece of evidence** |
| Report | Report ID |
| Time (UTC) | When it was received |
| Channel | app, call_center, ward_booth or social. **Social posts count half** |
| Text | The original citizen text, exactly as received |
| Lang label → detected | The language label in the data and what the system detected (bn, en, banglish, mixed). ⚠ = the label was wrong |
| DMA (method) | Which DMA it was mapped to and how: `dma_id_hint`, `landmark_field`, `alias_in_text`, `fuzzy_alias`, `nearest_centroid`. **needs review** (red) = the place was ambiguous or unknown, so it is not counted toward any DMA |
| Symptom | no_water, low_pressure, leak_visible, vague, ambiguous (mixed with an unrelated topic), off_topic (e.g. waterlogging) |
| Why grouped | Why this report joined the cluster: explicit duplicate_of, text similarity score, or "same landmark + symptom + channel echo" |

The NRW analyst uses this tab to validate the report signal and spot rumours.

## 3.9 Tab 4 – Scenarios & resilience
### Scenario replay
| Button | Effect |
|---|---|
| **Replay A–E** | Loads that scenario's files from `Data_Pack/scenarios/` through the same validation as all ingest. A green ✓ marks scenarios already applied. The result (including the new queue) appears in the output box |
| **Reset to baseline** | Wipes everything (data, cases, audit) and reloads the baseline plus generated history. **Use before every demo** |
| **Run invalid-ingest test** | Runs `invalid_ingest.csv`; all 6 bad rows are rejected; see the Ingest log tab |
| **Run holdout self-test** | Injects `holdout_injection.csv` (a leak in BRD-005 and a normal control in UTT-011) and shows the new ranking |

To replay **B and C together** (the tie-break case): Reset → Replay B → Replay C.

### Fault injection (resilience demo)
| Switch | What happens | Why |
|---|---|---|
| **R1 / R2 / R3 / R4 … DOWN** | That role stops contributing; the rest are fused; rule R-ROLE-GAP; items review-required; banner shown | Shows "one role down → fuse remaining roles; surface gap" |
| **Model / fusion service DOWN** | Fallback ranker; red banner; every item needs manual review at confidence 0.30 | Shows "model unavailable → fallback ranker + manual review" |
| **Database unavailable** | Read-only cached snapshot; case buttons disabled; `/health` reports degraded | Shows "DB issue → degraded read-only UI" |

Untick a switch to recover. The change takes effect immediately.

### Upload ingest file
Choose the data type, pick a file and click **Ingest**. CSV is used for table data; JSON for
`pressure_feed_status` and `work_order_update`. The result shows accepted and rejected counts; rejected rows
appear in the Ingest log.

### Role ablation table
For each role: the largest score change and the number of rank changes when that role is removed, plus the
top 5 ranking without it. **Proof that every role affects the ranking.**

### Fusion policy rules
The full text of every policy rule and the current policy version.

## 3.10 Tab 5 – Ingest log
**Rejected rows:**
| Column | Meaning |
|---|---|
| When | Real time of the rejection |
| File | Source file name (or `api_json`) |
| Entity | Type of data |
| Row | Row number in the file (header = row 1) |
| Reason | Machine-readable reason (see table below) |
| Row content | The rejected values (free-text fields removed for privacy) |

| Reason code | Meaning |
|---|---|
| `out_of_range:<field>` | Value outside the allowed range (e.g. negative consumption) |
| `invalid_timestamp:<field>` | Timestamp not in ISO-8601 UTC format |
| `unknown_dma` | DMA ID not in the master list |
| `invalid_enum:<field>` | Value not in the allowed list (e.g. an unknown quality flag) |
| `type_error:<field>` | Wrong type (e.g. text where a number is expected) |
| `missing_required:<field>` | A required field is empty |
| `implausible:night_flow_exceeds_inflow` | Physically impossible combination |
| `invalid_json`, `unknown_wo_id` | Bad JSON upload; work-order update for an unknown order |

**Ingest runs:** every file ingested, with accepted and rejected counts.

## 3.11 Tab 6 – Audit
The full, append-only history of cases and work orders. **Export CSV** downloads it.
| Column | Meaning |
|---|---|
| # | Event number |
| Sim time | Simulation time of the event |
| Case / WO | Case and/or work order affected |
| Actor / Role | Who acted (the name in the header) and in what role; `ingest:scenario_E` = the work-order system |
| Action | open, assign, acknowledge, start, resolve, close, escalate, close_false_positive, note, work_order_update |
| From → To | Status change |
| Note | Free-text note |
| Details | Extra facts: owner, crew, review acknowledgement, rank and confidence at opening, resolution code, preserved owner |

## 3.12 Typical workflows by role
**Control-room coordinator**
1. Read the queue top-down; check the confidence badge and REVIEW REQUIRED on each item.
2. Open the top item and read the evidence card, disagreements, caveats and alternatives.
3. Open a case → Assign an owner and the suggested crew. For review-required items, tick the review box only
   after reading the reasons.
4. Watch the banners. When feeds go stale, prefer verification steps and avoid committing scarce crews to
   low-confidence items.

**Crew / leak-detection lead** (switch role to *Crew lead*)
1. The Cases tab lists the work. Open the DMA in the Command queue to see *why this site* (evidence, chart)
   and *where* (map, critical sites, report locations).
2. **Acknowledge** → **Start work** → **Resolve** with a note on what was found; **Escalate** if excavation
   or another team is needed.

**NRW analyst** (switch role to *NRW analyst*)
1. The Citizen reports tab: check clusters, language corrections and "needs review" places.
2. In the queue, check items labelled *billing artifact* or *demand surge*.
3. When an alert proves wrong, use **Close as false positive** with a note. This documents false positives
   for future tuning.

## 3.13 Glossary
| Term | Meaning |
|---|---|
| NRW | Non-revenue water: water produced but not billed |
| DMA | District metering area: a zone where inflow and consumption are compared |
| Night flow | Minimum overnight flow (kL/h); rises when water leaks |
| Apparent loss | Inflow − metered consumption (kL/day) |
| Baseline | A DMA's normal level, from the median of up to 28 clean days |
| Billing artifact | A billing batch raises metered consumption without real water moving; apparent loss goes negative |
| Demand surge | Consumption and inflow rise together (e.g. heat); night flow stays flat |
| CUSUM | Statistical method that detects slow drifts and when they started |
| IsolationForest | Machine-learning method that scores how unusual a combination of readings is |
| Priority score | 0–100 ranking value combining evidence strength and impact |
| Confidence | 0–1: how much the system trusts its own assessment, given data quality and agreement between signals |
| review_required | A human must review before any crew assignment |
| Stale / offline | Sensor data delayed / not arriving; the last live time is shown |
| Ablation | Re-ranking with one role removed, to prove each role matters |
| Fallback ranker | Simple rules used when the main intelligence is unavailable |

## 3.14 Troubleshooting
| Symptom | Fix |
|---|---|
| Page does not load | Check `docker compose ps` and http://localhost:8000/health; startup takes about 10 seconds |
| "Data_Pack not found" in logs | Put `Data_Pack/` next to `water-command/` or set `DATA_PACK_DIR` |
| Map is blank but circles show | No internet for map tiles; everything else works |
| A button does nothing / red message | Read the message: it explains the rule (e.g. review acknowledgement missing, crew at capacity, invalid status move) |
| Queue looks odd after testing | Scenarios & resilience → **Reset to baseline** |
| Everything shows review required | Check the fault switches: a role or the model service may be switched off |
