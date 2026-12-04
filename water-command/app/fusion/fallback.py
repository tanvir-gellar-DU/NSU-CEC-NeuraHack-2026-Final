"""Fallback ranker: transparent rules on raw data, used when the model/fusion pipeline is unavailable.

Everything it emits is review_required with low confidence; the UI shows a FALLBACK banner.
"""
import pandas as pd

from .. import config
from ..roles.common import clip


def rank(ctx):
    now = ctx["now"]
    m = ctx["metrics"].copy()
    m["loss"] = m["inflow_kl"] - m["metered_consumption_kl"]
    items = []
    for _, d in ctx["dma"].iterrows():
        dm = m[(m["dma_id"] == d["dma_id"]) & m["night_flow_kl_h"].notna()].sort_values("ts")
        nf_pct = loss_x = 0.0
        if len(dm) >= 5:
            base = dm.iloc[:-3].tail(28)
            nf_pct = (dm["night_flow_kl_h"].iloc[-1] - base["night_flow_kl_h"].median()) / base["night_flow_kl_h"].median()
            loss_x = dm["loss"].iloc[-1] - base["loss"].median()
        w = ctx["work_orders"]
        leak_wo = int(((w["dma_id"] == d["dma_id"]) & (w["type"] == "suspected_leak") & (w["status"] != "closed")).any())
        rp = ctx["reports"]
        n_rep = int(((rp["dma_id_hint"] == d["dma_id"]) &
                     (pd.to_datetime(rp["ts"], utc=True) >= now - pd.Timedelta(hours=24))).sum()) if len(rp) else 0
        score = 100 * (0.4 * clip(nf_pct / 0.25) + 0.3 * clip(loss_x / 60) + 0.2 * leak_wo + 0.1 * clip(n_rep / 10))
        items.append({
            "dma_id": d["dma_id"], "dma_name": d["name"], "zone_code": d["zone_code"],
            "centroid": [d["centroid_lat"], d["centroid_lon"]], "priority_score": round(score, 1),
            "confidence": 0.3, "confidence_band": "low", "review_required": True,
            "review_reasons": ["Fallback ranker active: intelligence pipeline unavailable"],
            "pattern_label": "Fallback rule score (not fused)", "patterns": [],
            "next_safe_step": {"action": "Manual review by coordinator before any action", "crew_types": [],
                               "key": "manual_review"},
            "rules_fired": ["FALLBACK"], "rule_text": {"FALLBACK": "Rule-based ranking on raw night flow, apparent "
                                                                   "loss, open leak WO and raw report counts."},
            "factors": {"night_flow_pct": round(float(nf_pct), 3), "loss_excess_kl": round(float(loss_x), 1),
                        "open_leak_wo": leak_wo, "raw_reports_24h": n_rep},
            "caveats": ["Fallback mode: no dedup, no freshness checks, no conflict handling. Manual review required."],
            "disagreements": [], "alternatives_considered": [], "human_decides": ["Everything – fallback is advisory"],
            "nrw_band_kl_day": None, "policy_version": config.FALLBACK_VERSION, "mode": "fallback",
        })
    items.sort(key=lambda x: -x["priority_score"])
    for i, it in enumerate(items, 1):
        it["rank"] = i
    return items
