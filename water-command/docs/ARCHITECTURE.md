# Architecture

![NRW Command architecture](../deliverables/architecture/architecture.png)

High-resolution diagram: [architecture.png](../deliverables/architecture/architecture.png) ·
[architecture.pdf](../deliverables/architecture/architecture.pdf). Detailed flow:

```mermaid
flowchart LR
  subgraph Sources["Data_Pack (read-only)"]
    S1[dma_master / boundaries]:::src
    S2[dma_metrics + overlays]:::src
    S3[citizen_reports]:::src
    S4[work_orders + updates]:::src
    S5[pressure_events + feed status]:::src
    S6[critical_sites · crews · landmark_gazetteer]:::src
  end
  subgraph Ingest["Ingest (app/ingest)"]
    V[Schema validation<br/>Data_Pack/schemas + DMA/ts checks]
    RJ[(ingest_rejections<br/>+ JSON log + metric)]
    G[History generator<br/>synthetic_v1, labelled]
    SC[Scenario replays A–E<br/>CLI · API · UI]
  end
  DB[(SQLite WAL<br/>metrics, reports, WOs,<br/>sensors, cases, audit)]
  subgraph Roles["Intelligence roles (app/roles) – isolated, each can fail alone"]
    R1[R1 Temporal / NRW anomaly<br/>robust baseline · CUSUM · IsolationForest<br/>pattern classifier]
    R2[R2 Hydraulic / stress<br/>pressure events · feed freshness · WO age/SLA<br/>rules + logistic regression]
    R3[R3 Citizen reports NLP<br/>BN/EN/Banglish · landmark→DMA · TF-IDF dedup<br/>credibility weighting]
    R4[R4 Impact ranker<br/>NRW band · population · critical sites ≤400 m · SLA<br/>+ crew-constrained allocation]
  end
  F{{Fusion policy v1.2<br/>conflict rules · confidence · review_required}}
  FB[Fallback ranker<br/>rules on raw data]
  X[R5 Explainer<br/>EN + বাংলা templates bound to evidence]
  Q[(Snapshot cache<br/>ranked queue + ablation)]
  subgraph App["Operator app"]
    API[FastAPI /api/*]
    UI[Web UI: queue · map · evidence · cases · audit · ops]
  end
  subgraph Obs["Observability"]
    H[/health /ready/]
    M[/metrics → Prometheus → Grafana/]
    L[JSON logs, PII-redacted]
  end
  Sources --> V --> DB
  V -- invalid --> RJ
  G --> DB
  SC --> V
  DB --> R1 & R2 & R3 & R4
  R1 --> R4
  R3 --> R4
  R1 & R2 & R3 & R4 --> F --> X --> Q
  F -. fusion/model down .-> FB --> Q
  Q --> API --> UI
  UI -- case actions (human) --> API --> DB
  API --> H & M & L
  classDef src fill:#eef4ff,stroke:#7a9cdf
```

## Data flow
1. **Ingest.** Each row is coerced to the types the schema declares and validated with `jsonschema`
   (draft 2020-12, the provided schemas). Then it gets checks the schema can't express: the DMA must exist in
   the master list, timestamps must parse (UTC), and night flow must stay below the mean hourly inflow.
   Rejected rows go to the `ingest_rejections` table with a reason code, a structured log line
   (`ingest_row_rejected`) and the counter `wc_ingest_rejections_total{reason}`.
2. **History.** `app/ingest/history.py` generates 35 days of labelled synthetic history per DMA. It runs
   before that DMA's first real row; real rows stay untouched.
3. **Roles.** `engine.run_roles()` runs R1–R3 independently, then R4, which consumes R1's NRW band and R3's
   report hotspot. Each role returns `RoleOutput{score, confidence, status, label, evidence[], caveats[], data}`.
   An exception or an injected fault marks only that role down.
4. **Fusion.** `policy.fuse_one()` combines the roles per DMA, applies the conflict rules, and emits
   `priority_score`, `confidence`, `confidence_band`, `review_required`, `next_safe_step`, `rules_fired`,
   `disagreements`, `alternatives_considered` and `human_decides`. The queue is sorted by priority.
5. **Crew suggestion** (greedy, constrained) and the **explanation** (R5) are attached. **Role ablation**
   re-fuses the queue with each role removed. The result is cached as a snapshot.
6. **Serving.** GET endpoints read the cached snapshot (fast). Operator actions and scenario replays
   recompute synchronously. Bulk API ingest marks the queue dirty, and a background worker coalesces those
   bursts into at most one re-fusion per second.
7. **Cases.** A strict state machine with an append-only `audit_events` table. Assignment requires a named
   owner, a crew that is available and within its capacity, and `review_ack` when the item is
   `review_required`.

## Simulation clock
The data pack describes the evening of 2025-12-01 UTC. The platform clock is
`max(SIM_NOW_FLOOR=2025-12-01T18:00Z, latest ingested timestamp)`, or it can be pinned with `SIM_NOW` /
`POST /api/admin/clock`. All freshness, report recency and work-order age calculations use this clock, never
the wall clock.

## API (main)
| Method | Path | Purpose |
|---|---|---|
| GET | `/api/queue[?fresh=true&compact=true]` | Ranked queue with factors, confidence, rules, explanations, versions |
| GET | `/api/queue/ablation` | Rank and score without each role |
| GET | `/api/dma/{id}` | Full item for one DMA |
| GET | `/api/reports` | Every report enriched (language, DMA resolution, symptom, cluster) |
| POST | `/api/ingest/{entity}` · `/api/ingest/{entity}/rows` | File / JSON ingest (validated) |
| GET | `/api/ingest/rejections` · `/api/ingest/runs` | Rejection log, ingest runs |
| POST | `/api/scenarios/{A..E}/replay` | Scenario replay |
| POST | `/api/ingest-tests/invalid` · `/api/ingest-tests/holdout` | Validation tests |
| GET/POST | `/api/cases` · `/api/cases/{id}` · `/api/cases/{id}/transition` | Case workflow |
| GET | `/api/audit` · `/api/audit/export.csv` | Audit trail |
| GET/POST | `/api/admin/faults` · `/api/admin/reset` · `/api/admin/clock` | Resilience demo, reset |
| GET | `/health` · `/ready` · `/metrics` · `/docs` | Ops |

## Code map
```
app/ingest/   validate.py (schema), loaders.py (baseline, scenarios, holdout, clock), history.py (generator)
app/roles/    temporal.py R1 · hydraulic.py R2 · reports.py R3 · impact.py R4 · explain.py R5 · common.py
app/fusion/   policy.py (rules) · engine.py (orchestration, faults, cache, ablation) · fallback.py
app/cases/    workflow.py (state machine + audit)
app/api/      routes.py ; app/main.py (health, metrics, middleware) ; app/static (UI)
```
