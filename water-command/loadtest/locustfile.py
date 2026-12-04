"""Load test: the prioritization path an operator console polls.

Mix (weights): GET /api/queue 8 · GET /api/dma/{id} 3 · GET /health 1 · POST /api/ingest/citizen_reports/rows 1
The POST path exercises validation + ingest + full re-fusion (the expensive write path).
"""
import random
import uuid
from datetime import datetime, timezone

from locust import HttpUser, between, task

DMAS = ["DMA-GUL-014", "DMA-DHN-003", "DMA-MDP-007", "DMA-UTT-011", "DMA-JTR-002", "DMA-BRD-005", "DMA-MOT-012",
        "DMA-MDP-019"]


class Operator(HttpUser):
    wait_time = between(0.2, 1.0)

    @task(8)
    def queue(self):
        self.client.get("/api/queue?limit=20", name="GET /api/queue")

    @task(3)
    def detail(self):
        self.client.get(f"/api/dma/{random.choice(DMAS)}", name="GET /api/dma/{id}")

    @task(1)
    def health(self):
        self.client.get("/health", name="GET /health")

    @task(1)
    def ingest_report(self):
        row = {"report_id": f"LT-{uuid.uuid4().hex[:10]}", "ts": "2025-12-01T17:30:00Z", "channel": "app",
               "text": "load test report – low pressure", "language": "en", "landmark": "Uttara Sector 7",
               "dma_id_hint": "DMA-UTT-011", "lat": None, "lon": None, "duplicate_of": None}
        self.client.post("/api/ingest/citizen_reports/rows", json=[row], name="POST /api/ingest/citizen_reports/rows")
