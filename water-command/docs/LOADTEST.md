# Load test – method and results

## Method
* **Tool:** Locust 2.32 (headless), `loadtest/locustfile.py`, run by `loadtest/run_loadtest.sh`.
* **Target:** the Docker image (`nrw-command:1.0.0`, a single uvicorn worker) on an Apple M1 (8 cores) running
  Colima (2 vCPU / 4 GB VM).
* **Path under test:** the **prioritization API** that operator consoles poll, plus the ingest write path.

  | Task | Weight | What it exercises |
  |---|---:|---|
  | `GET /api/queue?limit=20` | 8 | fused ranked queue (cached snapshot, JSON serialization) |
  | `GET /api/dma/{id}` | 3 | per-DMA evidence |
  | `GET /health` | 1 | health with DB probe |
  | `POST /api/ingest/citizen_reports/rows` | 1 | schema validation + insert + **re-fusion** of all roles (debounced ≤ 1/s) |

* **Load:** 50 concurrent users, ramp 10 users/s, 60 s per run, think time 0.2–1.0 s.
* **Two runs:** (1) normal fusion mode; (2) **degraded**, with the hydraulic role down (fault injected through
  `/api/admin/faults`), to show the platform keeps serving while it fuses the remaining roles.

## Results
_Generated 2026-12-04 04:54 UTC on Darwin arm64, Python 3.11.15_

### Run 1 – normal fusion mode (50 users, 60s)

| Endpoint | Requests | Failures | Error % | RPS | p50 ms | p95 ms | p99 ms | max ms |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `GET /api/dma/{id}` | 1068 | 0 | 0.00 | 18.1 | 10 | 91 | 180 | 337 |
| `GET /api/queue` | 2845 | 0 | 0.00 | 48.1 | 18 | 110 | 220 | 358 |
| `GET /health` | 337 | 0 | 0.00 | 5.7 | 12 | 110 | 220 | 337 |
| `POST /api/ingest/citizen_reports/rows` | 324 | 0 | 0.00 | 5.5 | 23 | 240 | 400 | 437 |
| **All** | 4574 | 0 | 0.00 | 77.3 | 16 | 110 | 240 | 437 |

### Run 2 – degraded: hydraulic role down (50 users, 60s)

| Endpoint | Requests | Failures | Error % | RPS | p50 ms | p95 ms | p99 ms | max ms |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `GET /api/dma/{id}` | 973 | 0 | 0.00 | 16.4 | 19 | 160 | 260 | 361 |
| `GET /api/queue` | 2733 | 0 | 0.00 | 46.2 | 31 | 180 | 280 | 417 |
| `GET /health` | 338 | 0 | 0.00 | 5.7 | 39 | 190 | 270 | 316 |
| `POST /api/ingest/citizen_reports/rows` | 329 | 0 | 0.00 | 5.6 | 60 | 330 | 440 | 514 |
| **All** | 4373 | 0 | 0.00 | 73.9 | 29 | 200 | 300 | 514 |

## Reading the results
* **0 errors in about 9,000 requests**, including about 650 validated writes, each of which triggers
  re-fusion.
* In normal mode the queue's p95 latency is **110 ms** and its p50 18 ms, at about 77 req/s overall.
* In degraded mode (one role down) there are still 0 errors, with a p95 of 180 ms. The fusion engine keeps
  producing a ranked queue with R-ROLE-GAP.
* **Design choices that keep reads fast:**
  * GET requests serve a cached snapshot.
  * Ingest bursts are coalesced into at most one re-fusion per second by a background worker.
  * Operator actions (case transitions, scenario replays) recompute synchronously, so the operator sees the
    result immediately.
* One full fusion pass (4 roles + policy + ablation + explanations for 8 DMAs) takes about 230 ms on this
  machine (`compute_ms` in `/api/queue`).

## Reproduce
```bash
docker compose up -d --build
pip install -r requirements-dev.txt        # locust
loadtest/run_loadtest.sh http://localhost:8000 50 60s
curl -X POST localhost:8000/api/admin/reset   # remove the load-test reports afterwards
```
Raw CSVs: `loadtest/results/normal_*.csv`, `loadtest/results/role_down_*.csv`.
