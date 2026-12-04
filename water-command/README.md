# NRW Command – Water Loss & Leak Prioritization Command Platform

Decision support for a water utility control room. It watches DMA indicators, pressure, work orders and
citizen reports, fuses **four intelligence roles** through an explicit **fusion policy**, and ranks what to
investigate first under crew limits. It is honest about uncertainty: stale or conflicting data lowers
confidence and triggers `review_required`. Every case has a human owner and an audit trail.
**Nothing is auto-dispatched.**

```
Data_Pack ─► Ingest + schema validation ─► R1 Temporal · R2 Hydraulic · R3 Reports(NLP) · R4 Impact
          (rejects logged)                        └──────────► Fusion policy ◄────────┘
                                                  confidence · review_required · conflict rules
                                                         ▼
                              Ranked queue + explanations (EN/বাংলা) ─► Operator UI + case workflow
                                                         ▼
                                     /health · /metrics (Prometheus/Grafana) · JSON logs
```

## Quick start

**Prerequisites:** Docker with Compose v2 (or `docker-compose`). `Data_Pack/` must sit next to this folder
(`../Data_Pack`); otherwise set `DATA_PACK_DIR=/abs/path/Data_Pack`.

```bash
cd water-command
docker compose up --build            # → http://localhost:8000
# optional monitoring stack (Prometheus :9090, Grafana :3000, dashboard "NRW Command")
docker compose --profile monitoring up --build
```

**Without Docker** (Python 3.11 or 3.12): `./run.sh`, which creates a venv, installs pinned dependencies and
serves on :8000.

On first start the app **loads the Data_Pack baseline** and generates labelled synthetic history automatically.

### Confirm it is healthy
```bash
curl localhost:8000/health   # {"status":"ok", "roles":{...all "ok"}, "mode":"fusion", ...}
curl localhost:8000/ready    # 200 once the first fusion snapshot exists
curl localhost:8000/metrics  # Prometheus metrics (wc_*)
open http://localhost:8000/docs   # OpenAPI
```

### Load data and replay scenarios (3 equivalent ways)
| What | UI | API | CLI (local DB, or `--api URL` for a running server) |
|---|---|---|---|
| Reset to baseline | Scenarios tab → *Reset* | `POST /api/admin/reset` | `python -m scripts.cli seed` |
| Replay scenario B, C, … | *Replay B* | `POST /api/scenarios/B/replay` | `python -m scripts.cli replay B C` |
| Invalid-ingest test | *Run invalid-ingest test* | `POST /api/ingest-tests/invalid` | `python -m scripts.cli invalid` |
| Holdout self-test | *Run holdout self-test* | `POST /api/ingest-tests/holdout` | `python -m scripts.cli holdout` |
| Ingest a file | *Upload ingest file* | `POST /api/ingest/{entity}` (multipart) or `/api/ingest/{entity}/rows` (JSON) | `python -m scripts.cli ingest dma_metrics file.csv` |

In Docker: `docker compose exec app python -m scripts.cli --api http://localhost:8000 replay B C`.

### Tests
```bash
.venv/bin/python -m pytest -q           # 36 tests: ingest, roles, scenarios A–E, B+C together, cases, resilience
docker compose exec app python -m pytest -q tests
```

### Load test
```bash
pip install -r requirements-dev.txt
loadtest/run_loadtest.sh http://localhost:8000 50 60s    # normal + one-role-down runs → loadtest/results/
```
See [docs/LOADTEST.md](docs/LOADTEST.md). Result: 0 errors over about 9,000 requests; queue p95 110 ms at about 77 req/s.

## Documentation
**Architecture diagram:** [deliverables/architecture/architecture.png](deliverables/architecture/architecture.png) (also [PDF](deliverables/architecture/architecture.pdf)) · **Synthetic data:** [deliverables/synthetic_data/](deliverables/synthetic_data/)

| Doc | Contents |
|---|---|
| [docs/SOLUTION_GUIDE.md](docs/SOLUTION_GUIDE.md) | **Start here:** problem, solution mapped to every PDF requirement, full user manual |
| [docs/FUSION.md](docs/FUSION.md) | What the fusion policy does: when it runs, rules, maths, outputs, worked examples |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | Diagram ingest → roles → fusion → app → monitoring, data flow, API |
| [docs/INTELLIGENCE.md](docs/INTELLIGENCE.md) | The 4 roles + explainer, fusion policy & rules, validation approach |
| [docs/DATA_NOTE.md](docs/DATA_NOTE.md) | Data handling, quirks, generated history, assumptions, limitations |
| [docs/RESPONSIBLE_DESIGN.md](docs/RESPONSIBLE_DESIGN.md) | Human-review boundaries, safe wording, known false positives |
| [docs/DEMO_SCRIPT.md](docs/DEMO_SCRIPT.md) | Click-by-click demo of Scenario B, C, resilience |
| [docs/LOADTEST.md](docs/LOADTEST.md) | Method and results |
| [docs/OBSERVABILITY.md](docs/OBSERVABILITY.md) | Health, metrics, logs, dashboard |

## Rubric → evidence map
| Rubric item | Where to see it |
|---|---|
| ≥3 distinct roles that **all affect rank** | R1–R4 in `app/roles/`; per-item factor table; **role ablation** (Scenarios tab, `GET /api/queue/ablation`, `test_every_role_affects_rank`) |
| Fusion handles conflict; confidence / `review_required` | `app/fusion/policy.py` rules R-VERIFY-FIRST, R-STALE-CAP, R-ARTIFACT, R-MULTI-CAUSE, R-HYDRAULIC-CONFLICT, R-ROLE-GAP, R-LOW-CONF; shown per item |
| Ranked queue with visible factors | Command tab: stacked contribution bar + factor table (score, conf, weight, contribution, rank without role) |
| Evidence and explanations | Evidence card (PDF format), Bangla alert, evidence per role with cited fields, disagreements, alternatives, "humans still decide" |
| Case assign → act → resolve/escalate with audit | Case box in detail panel, Cases tab, Audit tab, `GET /api/audit/export.csv` |
| ≥2 source types, schema validation | 8 source types validated with `Data_Pack/schemas/*.json` (`app/ingest/validate.py`) |
| Invalid rows rejected and logged | Ingest log tab, `GET /api/ingest/rejections`, JSON log `ingest_row_rejected`, metric `wc_ingest_rejections_total` |
| Scenarios B and C replay correctly | `tests/test_scenarios.py` (B, C, **B+C together**, A, D, E, holdout) |
| Extended history labelled | `is_generated=1`, `source=synthetic_v1`; sparkline marks real vs generated rows |
| Per-DMA degraded mode, fallback ranker, no auto-dispatch | Scenario C; fault toggles; `review_ack` gate on assign; crew capacity checks |
| Safe wording | Guard test `test_safe_wording_in_all_generated_text`; wording in templates |
| Reproducible launch, health, metrics, load test | `docker compose up`, `/health`, `/metrics`, Grafana dashboard, `docs/LOADTEST.md` |
| Model/policy version in API (recommended) | `policy_version`, `role_versions` on `/api/queue`, `/health` |
| Bangla/Banglish NLP, map, crew scheduling (recommended/optional) | R3; Leaflet map; R4 crew allocation |

## Pre-demo checklist (§14)
- [x] ≥2 ingest source types operational (8)
- [x] ≥3 intelligence roles named and demonstrated (R1–R4, plus the R5 explainer)
- [x] Fusion policy shown on conflicting / multi-role signals (B: R-VERIFY-FIRST; D: R-MULTI-CAUSE)
- [x] Ranked queue with visible factors
- [x] ≥2 risk pattern types with evidence (physical loss, billing artifact, demand surge, multi-cause, report cluster, pressure stress)
- [x] Case: owner, status, at least one transition
- [x] Stale/missing data handled safely (C)  · [x] Report flood without over-certainty (B)
- [x] Deploy steps work on a clean machine (`docker compose up`)
- [x] Architecture diagram; load-test results with latency and errors
- [x] Operator-facing application · [x] Safe language · [x] Resilience + load-test evidence

## Configuration (environment variables)
`DATA_PACK_DIR`, `DB_PATH`, `MODELS_DIR`, `LOG_LEVEL`, `SIM_NOW` (pin the simulation clock), `SIM_NOW_FLOOR`
(default `2025-12-01T18:00:00Z`), `HISTORY_DAYS` (35), `HISTORY_SEED`, `ADMIN_TOKEN` (if set, fault/reset endpoints
require the `X-Admin-Token` header), `GRAFANA_ADMIN_PASSWORD`. No secrets are hard-coded.

## Optional GPU / Colab models
`notebooks/train_and_validate.ipynb` can fine-tune a multilingual report encoder and export it into
`models/report_encoder/`. If that folder or `sentence-transformers` is absent, R3 uses TF-IDF plus a lexicon. All
`models/*.joblib` files are optional: roles train small CPU models at startup when the files are missing.
