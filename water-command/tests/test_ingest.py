"""Ingest + schema validation + rejection logging."""
from app import db


def test_baseline_loads_all_sources(fresh):
    assert db.count("dma") == 8
    assert db.count("reports") == 5
    assert db.count("work_orders") == 4
    assert db.count("pressure_events") == 3
    real = db.query("SELECT COUNT(*) n FROM metrics WHERE is_generated=0")[0]["n"]
    assert real == 17, "original rows must be loaded unchanged"


def test_generated_history_is_labelled_and_long_enough(fresh):
    rows = db.query("SELECT dma_id, COUNT(*) n, MIN(source) s FROM metrics WHERE is_generated=1 GROUP BY dma_id")
    assert len(rows) == 8
    assert all(r["n"] >= 28 and r["s"] == "synthetic_v1" for r in rows)
    # originals unchanged
    o = db.query("SELECT * FROM metrics WHERE dma_id='DMA-GUL-014' AND ts='2025-12-01T00:00:00Z'")[0]
    assert (o["night_flow_kl_h"], o["inflow_kl"], o["is_generated"]) == (21.5, 778.0, 0)


def test_null_literal_assignee_role_becomes_null(fresh):
    wo = db.query("SELECT assignee_role FROM work_orders WHERE wo_id='WO-9100'")[0]
    assert wo["assignee_role"] is None


def test_invalid_ingest_rejects_all_six_rows_with_reasons(fresh):
    loaders, _ = fresh
    res = loaders.run_invalid_ingest()
    assert res["accepted"] == 0 and res["rejected"] == 6
    reasons = [r["reason"] for r in res["reasons"]]
    assert reasons == ["out_of_range:metered_consumption_kl", "invalid_timestamp:ts", "unknown_dma",
                       "invalid_enum:data_quality_flags", "type_error:metered_consumption_kl", "missing_required:dma_id"]
    assert db.count("ingest_rejections") == 6


def test_pipe_separated_flags_are_split(fresh):
    loaders, _ = fresh
    res = loaders.ingest_rows("dma_metrics", [{"dma_id": "DMA-UTT-011", "ts": "2025-12-02T00:00:00Z",
                                                "metered_consumption_kl": "398", "night_flow_kl_h": "11.2",
                                                "inflow_kl": "405", "data_quality_flags": "stale|estimated"}], "t")
    assert res["accepted"] == 1
    row = db.query("SELECT data_quality_flags FROM metrics WHERE dma_id='DMA-UTT-011' AND ts='2025-12-02T00:00:00Z'")[0]
    assert row["data_quality_flags"] == "stale|estimated"


def test_api_upload_rejects_bad_json(client):
    r = client.post("/api/ingest/pressure_feed_status", files={"file": ("x.json", b"{not json", "application/json")})
    assert r.status_code == 400
    assert client.get("/api/ingest/rejections").json()["rows"][0]["reason"] == "invalid_json"


def test_api_json_rows_ingest(client):
    r = client.post("/api/ingest/dma_metrics/rows", json=[{"dma_id": "DMA-XXX-999", "ts": "2025-12-02T00:00:00Z",
                                                          "metered_consumption_kl": 1, "night_flow_kl_h": 1,
                                                          "inflow_kl": 2, "data_quality_flags": ["ok"]}])
    assert r.status_code == 200 and r.json()["rejected"] == 1
