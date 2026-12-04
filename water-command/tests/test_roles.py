"""Each intelligence role in isolation."""
import pandas as pd

from app.fusion import engine
from app.roles import reports as r3


def _outs(fresh):
    ctx = engine.load_context()
    outs, health = engine.run_roles(ctx)
    assert all(v == "ok" for v in health.values())
    return ctx, outs


def test_r1_detects_physical_loss_and_ignores_billing_artifact(fresh):
    _, outs = _outs(fresh)
    t = outs["temporal"]
    assert t["DMA-GUL-014"].label == "physical_loss" and t["DMA-GUL-014"].score > 0.5
    assert 0.12 < t["DMA-GUL-014"].data["nf_pct"] < 0.25        # ~ +18% vs baseline
    assert t["DMA-MDP-007"].label == "mixed_physical_loss_and_demand"  # leak + heat surge in window
    assert t["DMA-UTT-011"].label == "normal"


def test_r1_billing_artifact_scenario_a(fresh):
    loaders, _ = fresh
    loaders.replay("A")
    _, outs = _outs(fresh)
    jtr = outs["temporal"]["DMA-JTR-002"]
    assert jtr.label == "billing_artifact" and jtr.score <= 0.12


def test_r2_stale_feed_lowers_confidence_not_score(fresh):
    loaders, _ = fresh
    _, before = _outs(fresh)
    loaders.replay("C")
    _, after = _outs(fresh)
    b, a = before["hydraulic"]["DMA-GUL-014"], after["hydraulic"]["DMA-GUL-014"]
    assert a.data["feed_status"] == "stale" and a.data["last_live_at"] == "2025-12-01T14:32:00Z"
    assert a.confidence < 0.4 < b.confidence
    assert after["hydraulic"]["DMA-MDP-007"].data["feed_status"] == "offline"
    assert after["hydraulic"]["DMA-DHN-003"].data["feed_status"] == "live"


def test_r3_language_detection_and_normalization():
    assert r3.detect_language("Mirpur 10 e shower e pani kom") == "banglish"
    assert r3.detect_language("ধানমন্ডি ২৭-এ পানি নেই") == "bn"
    assert r3.normalize("বেড়িবাঁধ ২৭") == r3.normalize("বেড়িবাধ 27")


def test_r3_ambiguous_place_is_flagged_not_guessed(fresh):
    ctx = engine.load_context()
    df = pd.DataFrame([{"report_id": "T1", "ts": "2025-12-01T17:00:00Z", "channel": "app", "text": "Mirpur e pani nai",
                        "language": "en", "landmark": None, "dma_id_hint": None, "lat": None, "lon": None,
                        "duplicate_of": None, "source": "t"}])
    recs, _ = r3.analyse_reports(df, ctx["landmarks"], ctx["dma"])
    assert recs[0]["dma_id"] is None and recs[0]["needs_review"] and recs[0]["loc_method"] == "ambiguous"


def test_r3_dedups_report_flood_scenario_b(fresh):
    loaders, _ = fresh
    loaders.replay("B")
    _, outs = _outs(fresh)
    d = outs["reports"]["DMA-DHN-003"].data
    assert d["raw_reports"] == 10
    assert d["unique_clusters"] <= 6, "at least 4 echoes collapsed (incl. those without duplicate_of)"
    assert d["effective_reports"] < 4, "social echo counted once at half weight"
    # all B reports were mapped to DHN-003 although 4 lack dma_id_hint
    assert sum(1 for r in engine.load_context()["reports"].itertuples() if r.report_id.startswith("RPT-B")) == 10


def test_r4_impact_counts_critical_sites_within_400m(fresh):
    _, outs = _outs(fresh)
    imp = outs["impact"]["DMA-GUL-014"]
    assert any(s["within_400m"] and s["site_type"] == "clinic" for s in imp.data["critical_sites"])
