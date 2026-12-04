"""Prometheus metrics shared across the app."""
from prometheus_client import Counter, Gauge, Histogram

HTTP_LATENCY = Histogram("wc_http_request_seconds", "HTTP request latency", ["method", "route", "status"],
                         buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5))
INGEST_ROWS = Counter("wc_ingest_rows_total", "Ingested rows", ["entity", "result"])
INGEST_REJECT_REASON = Counter("wc_ingest_rejections_total", "Rejected rows by reason", ["entity", "reason"])
ROLE_LATENCY = Histogram("wc_role_seconds", "Intelligence role execution time", ["role"],
                         buckets=(0.001, 0.005, 0.01, 0.05, 0.1, 0.25, 0.5, 1, 2.5))
ROLE_STATUS = Gauge("wc_role_up", "1 if the role produced output on the last run, 0 if down/failed", ["role"])
ROLE_ERRORS = Counter("wc_role_errors_total", "Role failures", ["role"])
FUSION_RUNS = Counter("wc_fusion_runs_total", "Fusion runs", ["mode"])
FUSION_RULES = Counter("wc_fusion_rule_fired_total", "Fusion policy rules fired", ["rule"])
CASE_TRANSITIONS = Counter("wc_case_transitions_total", "Case workflow transitions", ["action"])
DMA_STALENESS = Gauge("wc_dma_pressure_staleness_minutes", "Minutes since last live pressure reading", ["dma_id"])
DMA_PRIORITY = Gauge("wc_dma_priority_score", "Fused priority score", ["dma_id"])
DMA_CONFIDENCE = Gauge("wc_dma_confidence", "Fused confidence", ["dma_id"])
REVIEW_REQUIRED = Gauge("wc_review_required_items", "Queue items flagged review_required")
DEGRADED = Gauge("wc_degraded_mode", "1 when platform is in degraded / fallback mode", ["kind"])
