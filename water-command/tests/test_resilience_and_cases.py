"""Case workflow, no auto-dispatch, resilience modes, API health."""
import pytest

from app.cases import workflow as W
from tests.conftest import by_dma


def test_case_lifecycle_and_audit(fresh):
    _, engine = fresh
    it = by_dma(engine.compute("t"))["DMA-GUL-014"]
    c = W.open_case(it, "coord", "coordinator")
    assert c["status"] == "open" and c["wo_id"] == "WO-8831"
    for act, kw in [("assign", {"owner": "lead", "crew_id": "CREW-N1"}), ("acknowledge", {}), ("start", {}),
                    ("resolve", {"note": "joint clamped"}), ("close", {})]:
        c = W.transition(c["case_id"], act, "lead", "crew_lead", **kw)
    assert c["status"] == "closed"
    assert [a["action"] for a in c["audit"]] == ["open", "assign", "acknowledge", "start", "resolve", "close"]


def test_invalid_transition_rejected(fresh):
    _, engine = fresh
    c = W.open_case(by_dma(engine.compute("t"))["DMA-GUL-014"], "coord", "coordinator")
    with pytest.raises(W.WorkflowError):
        W.transition(c["case_id"], "close", "coord", "coordinator")


def test_review_required_blocks_assignment_without_ack(fresh):
    loaders, engine = fresh
    loaders.replay("B")
    it = by_dma(engine.compute("t"))["DMA-DHN-003"]
    assert it["review_required"]
    c = W.open_case(it, "coord", "coordinator")
    with pytest.raises(W.WorkflowError, match="review_required"):
        W.transition(c["case_id"], "assign", "coord", "coordinator", owner="lead", queue_item=it)
    c = W.transition(c["case_id"], "assign", "coord", "coordinator", owner="lead", review_ack=True, queue_item=it)
    assert c["status"] == "assigned"


def test_crew_capacity_respected(fresh):
    loaders, engine = fresh
    loaders.replay("B")
    q = by_dma(engine.compute("t"))
    for d in ("DMA-GUL-014", "DMA-MDP-007"):
        c = W.open_case(q[d], "coord", "coordinator")
        W.transition(c["case_id"], "assign", "coord", "coordinator", owner="lead", crew_id="CREW-N1", review_ack=True)
    c = W.open_case(q["DMA-DHN-003"], "coord", "coordinator")
    with pytest.raises(W.WorkflowError, match="capacity"):
        W.transition(c["case_id"], "assign", "coord", "coordinator", owner="lead", crew_id="CREW-N1", review_ack=True)
    with pytest.raises(W.WorkflowError, match="busy"):
        W.transition(c["case_id"], "assign", "coord", "coordinator", owner="lead", crew_id="CREW-N2", review_ack=True)


def test_false_positive_requires_note(fresh):
    _, engine = fresh
    c = W.open_case(by_dma(engine.compute("t"))["DMA-MDP-007"], "an", "nrw_analyst")
    with pytest.raises(W.WorkflowError):
        W.transition(c["case_id"], "close_false_positive", "an", "nrw_analyst")
    c = W.transition(c["case_id"], "close_false_positive", "an", "nrw_analyst", note="heat surge only")
    assert c["status"] == "closed_false_positive"


def test_one_role_down_fuses_remaining_and_surfaces_gap(fresh):
    _, engine = fresh
    engine.FAULTS["roles_down"] = {"reports"}
    snap = engine.compute("t")
    assert snap["mode"] == "fusion" and snap["role_health"]["reports"].startswith("down")
    g = by_dma(snap)["DMA-GUL-014"]
    assert "R-ROLE-GAP" in g["rules_fired"] and g["review_required"]
    assert g["factors"]["reports"]["status"] == "down"


def test_role_exception_is_isolated(fresh, monkeypatch):
    _, engine = fresh
    from app.roles import temporal

    def boom(ctx):
        raise RuntimeError("model file corrupt")
    monkeypatch.setattr(temporal, "run", boom)
    monkeypatch.setitem(engine.ROLE_MODULES, "temporal", temporal)
    snap = engine.compute("t")
    assert snap["mode"] == "fusion" and "error" in snap["role_health"]["temporal"]
    assert all("R-ROLE-GAP" in it["rules_fired"] for it in snap["items"])


def test_model_service_down_uses_fallback_with_review(fresh):
    _, engine = fresh
    engine.FAULTS["model_service_down"] = True
    snap = engine.compute("t")
    assert snap["mode"] == "fallback"
    assert all(it["review_required"] and it["confidence"] <= 0.3 for it in snap["items"])


def test_db_unavailable_serves_cached_read_only(client):
    from app.fusion import engine
    engine.compute("t")
    engine.FAULTS["db_unavailable"] = True
    r = client.get("/api/queue")
    assert r.status_code == 200 and r.json()["read_only"] is True
    assert client.post("/api/cases", json={"dma_id": "DMA-GUL-014", "actor": "x1"}).status_code == 503
    assert client.get("/health").json()["status"] == "degraded"
    engine.FAULTS["db_unavailable"] = False


def test_health_ready_metrics(client):
    assert client.get("/health").json()["status"] == "ok"
    assert client.get("/ready").status_code == 200
    m = client.get("/metrics").text
    assert "wc_role_up" in m and "wc_fusion_runs_total" in m


def test_api_scenario_replay_and_versions(client):
    r = client.post("/api/scenarios/B/replay").json()
    assert r["queue_after"][0]["rank"] == 1
    q = client.get("/api/queue").json()
    assert q["policy_version"].startswith("fusion-policy") and "temporal" in q["role_versions"]
    assert client.post("/api/scenarios/Z/replay").status_code == 404
