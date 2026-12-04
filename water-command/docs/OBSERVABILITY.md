# Observability

## Health
* `GET /health` returns `status` (`ok` | `degraded`), db, mode (fusion | fallback), per-role status, ingest
  status, sim time and last fusion time. It returns 200 whenever the process is alive; components report
  their own state.
* `GET /ready` returns 200 once the first fusion snapshot exists. The Docker `HEALTHCHECK` uses it.

## Metrics (`GET /metrics`, Prometheus format)
| Metric | Meaning |
|---|---|
| `wc_http_request_seconds{method,route,status}` | API latency histogram (route templates, so cardinality stays low) |
| `wc_ingest_rows_total{entity,result}` / `wc_ingest_rejections_total{entity,reason}` | ingest accepted/rejected, by reason |
| `wc_role_up{role}` / `wc_role_seconds{role}` / `wc_role_errors_total{role}` | intelligence worker health and latency |
| `wc_fusion_runs_total{mode}` / `wc_fusion_rule_fired_total{rule}` | fusion runs (fusion/fallback), rule firings |
| `wc_dma_priority_score{dma_id}` / `wc_dma_confidence{dma_id}` | current ranking state |
| `wc_dma_pressure_staleness_minutes{dma_id}` | feed staleness per DMA (Scenario C: GUL-014 = 208, MDP-007 = 475) |
| `wc_review_required_items`, `wc_degraded_mode{kind}` | safety posture |
| `wc_case_transitions_total{action}` | case workflow activity |

`docker compose --profile monitoring up` starts Prometheus (:9090, scraping every 5 s) and Grafana (:3000,
anonymous viewer). Grafana has a provisioned dashboard, **NRW Command – platform health**, with 15 panels:
latency p95 by route, request rate, 5xx share, roles up, role latency, degraded mode, ingest and rejection
reasons, rules fired, priority, confidence, staleness, review-required items, case transitions, and fusion
mode.

## Logs (stdout, JSON, one event per line)
Key events: `baseline_loaded`, `ingest_file_done`, `ingest_row_rejected` (with reason and row number),
`pressure_feed_status_applied`, `scenario_replayed`, `fusion_run` (mode, policy version, trigger,
compute_ms, top 3 with rules), `role_failed`, `fusion_failed`, `faults_changed`, `case_event` (actor, action,
from → to), `background_refresh_failed`, `unhandled_error`.

PII hygiene: citizen free text is replaced by `[text redacted, N chars]`; phone numbers, e-mails and long ID
numbers are masked.

Fusion runs are also persisted (`GET /api/fusion/runs`), and the case audit can be exported
(`GET /api/audit/export.csv`).

```bash
docker compose logs -f app | grep -E 'fusion_run|case_event|ingest_row_rejected'
```
