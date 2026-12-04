"""End-to-end scenario expectations (problem statement section 9) and fusion policy behaviour."""
import re

from tests.conftest import by_dma


def test_baseline_ranking_and_explanation(fresh):
    _, engine = fresh
    q = by_dma(engine.compute("test"))
    top2 = {it["dma_id"] for it in engine.compute("test")["items"][:2]}
    assert top2 == {"DMA-GUL-014", "DMA-MDP-007"}
    g = q["DMA-GUL-014"]
    assert "R-CORROBORATED" in g["rules_fired"]
    assert g["next_safe_step"]["key"] == "acoustic"
    assert g["crew_suggestion"]["crew_id"] == "CREW-N1"
    assert "জলাবদ্ধতা" not in g["explanation"]["bn"] and "শব্দ শনাক্তকারী" in g["explanation"]["bn"]


def test_scenario_b_report_flood_verification_first(fresh):
    loaders, engine = fresh
    loaders.replay("B")
    dhn = by_dma(engine.compute("test"))["DMA-DHN-003"]
    assert "R-VERIFY-FIRST" in dhn["rules_fired"]
    assert dhn["next_safe_step"]["key"] == "verify_first"
    assert dhn["review_required"] is True
    assert dhn["confidence"] <= 0.5, "no over-certainty on a report flood"
    assert dhn["factors"]["reports"]["score"] > dhn["factors"]["temporal"]["score"]
    assert dhn["disagreements"], "conflict between reports and metrics must be surfaced"


def test_scenario_c_stale_pressure_degraded_mode(fresh):
    loaders, engine = fresh
    before = by_dma(engine.compute("test"))
    loaders.replay("C")
    snap = engine.compute("test")
    q = by_dma(snap)
    assert snap["global_ingest_status"] == "degraded"
    for d in ("DMA-GUL-014", "DMA-MDP-007"):
        assert "R-STALE-CAP" in q[d]["rules_fired"]
        assert q[d]["confidence"] <= 0.55 and q[d]["confidence"] < before[d]["confidence"]
        assert q[d]["review_required"]
        assert q[d]["confidence_band"] != "high"
    assert "14:32" in " ".join(q["DMA-GUL-014"]["caveats"])
    assert "R-STALE-CAP" not in q["DMA-DHN-003"]["rules_fired"]
    from app import db
    ov = db.query("SELECT * FROM metrics WHERE dma_id='DMA-GUL-014' AND ts='2025-12-01T18:00:00Z'")[0]
    assert ov["observed_ts"] == "2025-12-01T00:00:00Z" and ov["night_flow_kl_h"] == 21.5  # last known kept
    assert ov["data_quality_flags"] == "stale|estimated"


def test_scenarios_b_and_c_together_same_baseline(fresh):
    loaders, engine = fresh
    loaders.replay("B")
    loaders.replay("C")
    q = by_dma(engine.compute("test"))
    assert "R-VERIFY-FIRST" in q["DMA-DHN-003"]["rules_fired"]
    assert "R-STALE-CAP" in q["DMA-GUL-014"]["rules_fired"] and "R-STALE-CAP" in q["DMA-MDP-007"]["rules_fired"]


def test_scenario_a_billing_artifact_not_a_leak(fresh):
    loaders, engine = fresh
    loaders.replay("A")
    j = by_dma(engine.compute("test"))["DMA-JTR-002"]
    assert "R-ARTIFACT" in j["rules_fired"] and j["next_safe_step"]["key"] == "data_review"
    assert j["priority_score"] < 20


def test_scenario_d_multi_cause(fresh):
    loaders, engine = fresh
    loaders.replay("D")
    m = by_dma(engine.compute("test"))["DMA-MDP-007"]
    assert "R-MULTI-CAUSE" in m["rules_fired"]
    hyps = {a["hypothesis"]: a["verdict"] for a in m["alternatives_considered"]}
    assert hyps["Physical leak / burst"] == "supported" and hyps["Demand surge (heat / usage)"] == "supported"


def test_scenario_e_closure_audit_and_rank_refresh(fresh):
    loaders, engine = fresh
    from app.cases import workflow as W
    snap = engine.compute("test")
    before = by_dma(snap)["DMA-GUL-014"]
    c = W.open_case(before, "coord.a", "coordinator")
    W.transition(c["case_id"], "assign", "coord.a", "coordinator", owner="lead.n1", crew_id="CREW-N1")
    loaders.replay("E")
    after = by_dma(engine.compute("test"))["DMA-GUL-014"]
    assert after["priority_score"] < before["priority_score"] - 20
    assert after["rank"] > before["rank"]
    case = W.get_case(c["case_id"])
    assert case["status"] == "closed" and case["owner"] == "lead.n1"
    actions = [a["action"] for a in case["audit"]]
    assert "work_order_update" in actions and actions[-1] == "close"
    from app import db
    wo = db.query("SELECT * FROM work_orders WHERE wo_id='WO-8831'")[0]
    assert wo["status"] == "closed" and wo["assignee_role"] == "crew_lead_night"
    assert wo["resolution_code"] == "leak_repaired" and wo["closed_at"] == "2025-12-01T20:15:00Z"


def test_holdout_leak_detected_and_negative_control_clean(fresh):
    loaders, engine = fresh
    loaders.apply_holdout()
    q = by_dma(engine.compute("test"))
    assert q["DMA-BRD-005"]["factors"]["temporal"]["label"] == "physical_loss"
    assert q["DMA-BRD-005"]["priority_score"] > 30
    assert q["DMA-UTT-011"]["factors"]["temporal"]["label"] == "normal"


def test_every_role_affects_rank(fresh):
    loaders, engine = fresh
    loaders.replay("B")
    abl = engine.compute("test")["ablation"]
    for role in ("temporal", "hydraulic", "reports", "impact"):
        assert abl[role]["max_abs_score_delta"] >= 2.0, f"{role} must change scores"


def test_ground_truth_tag_not_used_by_ranking(fresh):
    _, engine = fresh
    from app import db
    a = by_dma(engine.compute("test"))
    with db.tx() as conn:
        conn.execute("UPDATE metrics SET ground_truth_tag=NULL")
    b = by_dma(engine.compute("test"))
    assert all(a[k]["priority_score"] == b[k]["priority_score"] for k in a)


BANNED = re.compile(r"\b(theft|thief|steal|illegal use|fraud|culprit|confirmed leak|guaranteed)\b", re.I)


def test_safe_wording_in_all_generated_text(fresh):
    loaders, engine = fresh
    for s in "ABCD":
        loaders.replay(s)
    snap = engine.compute("test")
    for it in snap["items"]:
        blob = " ".join([it["pattern_label"], it["next_safe_step"]["action"], " ".join(it["caveats"]),
                         it["explanation"]["en"], it["explanation"]["bn"], " ".join(it["explanation"]["card"])])
        assert not BANNED.search(blob), f"unsafe wording in {it['dma_id']}"
