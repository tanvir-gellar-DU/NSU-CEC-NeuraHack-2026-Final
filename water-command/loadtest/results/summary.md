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

