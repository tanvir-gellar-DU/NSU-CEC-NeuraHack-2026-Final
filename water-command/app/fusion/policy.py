"""Fusion policy layer: combines R1 temporal, R2 hydraulic, R3 reports (evidence of a problem) with R4 impact
(how much it matters), resolves conflicts with named rules, and emits confidence + review_required.

  evidence L = 0.7 * (sum w_i c_i s_i / sum w_i c_i) + 0.3 * max_i(c_i s_i)      over available roles
  priority P = 100 * (0.75 * L + 0.25 * min(1, L/0.3) * impact)                   impact only amplifies evidence
  confidence = coverage * (1 - 0.35 * disagreement), then rule caps
where coverage = sum w_i c_i / sum w_i (a missing/down role contributes c=0, so gaps lower confidence).
"""
from .. import config
from ..roles.common import clip

BASE_W = {"temporal": 0.40, "hydraulic": 0.25, "reports": 0.35}
EVIDENCE_ROLES = list(BASE_W)

RULES = {
    "R-ARTIFACT": "Billing/metering artifact signature: physical-loss evidence suppressed, route to data review.",
    "R-VERIFY-FIRST": "Reports elevated while metrics/SCADA flat: verification first, hydraulic hypothesis confidence "
                      "lowered, confidence capped at 0.50, review required.",
    "R-CORROBORATED": "Independent signals agree (night-flow/loss + reports or pressure): corroborated suspicion.",
    "R-STALE-CAP": "Stale/offline/estimated inputs: affected role confidence cut, overall confidence capped at 0.55, "
                   "ranking uses frozen last-known values, review required.",
    "R-MULTI-CAUSE": "Demand surge and physical-loss signals co-occur: multi-cause narrative, loss estimated net of "
                     "demand.",
    "R-HYDRAULIC-CONFLICT": "Loss indicators high but live pressure stable: disagreement surfaced, confidence reduced.",
    "R-ROLE-GAP": "One or more intelligence roles unavailable: remaining roles re-weighted, gap surfaced, review "
                  "required.",
    "R-LOW-CONF": "Confidence below 0.50: human review required before any crew assignment.",
    "R-NO-AUTO-DISPATCH": "Recommendations are advisory; crews are only assigned by a named human.",
}

STEPS = {
    "data_review": {"action": "DMA data review – meter/billing reconciliation (no excavation)",
                    "crew_types": [], "key": "data_review"},
    "verify_first": {"action": "Verify first – call back reporters and spot-check pressure at the landmark "
                                "before any crew excavation", "crew_types": ["pressure_survey", "acoustic_survey"],
                     "key": "verify_first"},
    "acoustic_verify_stale": {"action": "Acoustic crew – verify before excavation; restore/verify pressure telemetry "
                                        "first if possible", "crew_types": ["acoustic_survey"],
                              "key": "acoustic_verify_stale"},
    "acoustic": {"action": "Acoustic crew – verify before excavation", "crew_types": ["acoustic_survey"],
                 "key": "acoustic"},
    "pressure_survey": {"action": "Pressure survey / DMA boundary review", "crew_types": ["pressure_survey",
                                                                                        "acoustic_survey"],
                        "key": "pressure_survey"},
    "analyst_review": {"action": "NRW analyst review of signals (desk)", "crew_types": [], "key": "analyst_review"},
    "monitor": {"action": "Monitor – no action needed now", "crew_types": [], "key": "monitor"},
}

PATTERN_LABELS = {
    "physical_loss": "Night-flow uplift / apparent-loss rise (suspected physical loss)",
    "mixed_physical_loss_and_demand": "Suspected physical loss + demand surge (multi-cause)",
    "billing_artifact": "Billing-batch / metering artifact suspected (not physical loss)",
    "demand_surge": "Demand surge (consumption and inflow up together)",
    "unusual_pattern": "Unusual pattern (statistical anomaly)",
    "report_cluster": "Citizen report cluster",
    "pressure_stress": "Pressure stress / aging work order",
}


def band(conf):
    return "high" if conf >= 0.7 else "medium" if conf >= 0.45 else "low"


def fuse_one(dma, outs, impact, down=frozenset()):
    """outs: {role: RoleOutput or None}; impact: RoleOutput or None. Returns a fused queue item (unranked)."""
    rules, caveats, disagreements, review_reasons = [], [], [], []
    t, h, r = outs.get("temporal"), outs.get("hydraulic"), outs.get("reports")
    avail = {k: v for k, v in outs.items() if v is not None and v.status != "down" and k not in down}
    c = {k: v.confidence for k, v in avail.items()}
    s = {k: v.score for k, v in avail.items()}
    cap = 1.0

    # --- conflict / quality rules -------------------------------------------------------------------------
    t_on, h_on, r_on = "temporal" in avail, "hydraulic" in avail, "reports" in avail
    artifact = t_on and t.label == "billing_artifact"
    phys = t_on and t.label in ("physical_loss", "mixed_physical_loss_and_demand") and t.score >= 0.35
    stale_feed = h_on and h.data.get("feed_status") in ("stale", "offline")
    stale_metric = t_on and any(f in (t.data.get("flags") or []) for f in ("stale", "estimated"))
    if artifact:
        rules.append("R-ARTIFACT")
        caveats.append("Consumption spike matches a billing batch (metered up, inflow flat): not evidence of a leak.")
    if t_on and t.label == "mixed_physical_loss_and_demand":
        rules.append("R-MULTI-CAUSE")
    verify_first = (r_on and s.get("reports", 0) >= 0.4 and s.get("temporal", 0) < 0.3
                    and s.get("hydraulic", 0) < 0.45 and not artifact)
    if verify_first:
        rules.append("R-VERIFY-FIRST")
        if h_on:
            c["hydraulic"] *= 0.6
        cap = min(cap, 0.5)
        review_reasons.append("Reports not corroborated by metrics or pressure")
        disagreements.append({"roles": ["reports", "temporal", "hydraulic"],
                              "text": f"Reports elevated (score {s['reports']:.2f}) but night flow/apparent loss "
                                      f"(score {s.get('temporal', 0):.2f}) and pressure (score "
                                      f"{s.get('hydraulic', 0):.2f}) look normal."})
    if stale_feed or stale_metric:
        rules.append("R-STALE-CAP")
        cap = min(cap, 0.55)
        review_reasons.append("Stale/offline/estimated input data")
        if stale_feed:
            caveats.append(f"Pressure feed {h.data['feed_status']} since {h.data.get('last_live_at') or 'unknown'}"
                           f" ({h.data.get('staleness_min')} min): rank frozen on last live values.")
        if stale_metric:
            caveats.append(f"Metric values carried forward from {t.data.get('observed_ts')} (flags "
                           f"{'|'.join(t.data.get('flags'))}).")
    if phys and (s.get("reports", 0) >= 0.3 or s.get("hydraulic", 0) >= 0.5):
        rules.append("R-CORROBORATED")
    if (phys and h_on and h.data.get("feed_status") == "live" and s.get("hydraulic", 1) < 0.2
            and h.data["features"]["event_recency"] == 0):
        rules.append("R-HYDRAULIC-CONFLICT")
        disagreements.append({"roles": ["temporal", "hydraulic"],
                              "text": "Night-flow/loss indicators high while live pressure looks stable."})
    if r_on and t_on and s.get("reports", 0) < 0.15 and phys:
        disagreements.append({"roles": ["temporal", "reports"],
                              "text": "Loss indicators high but few/no citizen reports (leak may not be visible yet)."})
    if artifact and r_on and s.get("reports", 0) >= 0.3:
        disagreements.append({"roles": ["temporal", "reports"],
                              "text": "Reports present while consumption spike is a billing artifact: check supply "
                                      "separately."})
    gaps = [k for k in EVIDENCE_ROLES if k not in avail]
    if gaps:
        rules.append("R-ROLE-GAP")
        review_reasons.append(f"Role(s) unavailable: {', '.join(gaps)}")
        caveats.append(f"Intelligence gap: {', '.join(gaps)} role unavailable – fused from remaining roles.")

    # --- combination ---------------------------------------------------------------------------------------
    num = sum(BASE_W[k] * c[k] * s[k] for k in avail if k in BASE_W)
    den = sum(BASE_W[k] * c[k] for k in avail if k in BASE_W)
    wmean = num / den if den > 0 else 0.0
    peak = max((c[k] * s[k] for k in avail if k in BASE_W), default=0.0)
    peak_role = max((k for k in avail if k in BASE_W), key=lambda k: c[k] * s[k], default=None)
    L = 0.7 * wmean + 0.3 * peak
    imp = impact.score if impact is not None and "impact" not in down else 0.0
    if impact is None or "impact" in down:
        if "R-ROLE-GAP" not in rules:
            rules.append("R-ROLE-GAP")
        caveats.append("Impact ranker unavailable: priority uses evidence only.")
    gate = min(1.0, L / 0.3)
    P = 100 * (0.75 * L + 0.25 * gate * imp)

    coverage = sum(BASE_W[k] * c.get(k, 0) for k in BASE_W) / sum(BASE_W.values())
    strong = [s[k] for k in avail if k in BASE_W and c[k] >= 0.4]
    disagreement = (max(strong) - min(strong)) if len(strong) >= 2 else 0.3
    conf = coverage * (1 - 0.35 * disagreement)
    if "R-HYDRAULIC-CONFLICT" in rules:
        conf *= 0.85
    if gaps:
        conf *= 0.85
    conf = min(conf, cap)
    if conf < 0.5 and P >= 20:
        rules.append("R-LOW-CONF")
        review_reasons.append("Confidence below 0.50")
    review_required = bool(review_reasons) and P >= 15
    rules.append("R-NO-AUTO-DISPATCH")

    # --- pattern + next safe step -------------------------------------------------------------------------
    patterns = []
    if t_on and t.label in PATTERN_LABELS:
        patterns.append(t.label)
    if r_on and r.label == "report_cluster":
        patterns.append("report_cluster")
    if h_on and h.label == "pressure_stress":
        patterns.append("pressure_stress")
    if "R-CORROBORATED" in rules and "report_cluster" in patterns:
        pattern_label = "Night-flow uplift + report cluster"
    elif verify_first:
        pattern_label = "Report-driven suspicion (unconfirmed by metrics)"
    elif patterns:
        pattern_label = PATTERN_LABELS[patterns[0]]
    else:
        pattern_label = "No unusual pattern"
    if artifact:
        step = STEPS["data_review"]
    elif verify_first:
        step = STEPS["verify_first"]
    elif phys and (stale_feed or stale_metric):
        step = STEPS["acoustic_verify_stale"]
    elif phys:
        step = STEPS["acoustic"]
    elif s.get("hydraulic", 0) >= 0.5:
        step = STEPS["pressure_survey"]
    elif L >= 0.2:
        step = STEPS["analyst_review"]
    else:
        step = STEPS["monitor"]

    alternatives = _alternatives(t, h, r, avail, artifact, phys, verify_first, stale_feed or stale_metric)
    human = ["Whether to assign a crew now or wait for verification/telemetry",
             "Whether field findings justify excavation (system never recommends excavation directly)"]
    if verify_first:
        human.append("Whether the reports reflect a real supply outage, a local plumbing issue or a rumour")
    if artifact:
        human.append("Whether the billing batch fully explains the spike (analyst sign-off)")
    if stale_feed or stale_metric:
        human.append("Whether to act on last-known values or wait for the feed to recover")

    factors = {}
    for k in BASE_W:
        o = outs.get(k)
        on = k in avail
        factors[k] = {"score": round(s.get(k, 0), 3), "confidence": round(c.get(k, 0), 3), "weight": BASE_W[k],
                      "contribution": round(100 * 0.75 * (0.7 * BASE_W[k] * c.get(k, 0) * s.get(k, 0) / den
                                                          + (0.3 * peak if k == peak_role else 0)), 1)
                      if on and den > 0 else 0.0,
                      "status": "down" if not on else o.status, "label": o.label if on else "unavailable"}
    factors["impact"] = {"score": round(imp, 3), "confidence": round(impact.confidence, 3) if impact else 0,
                         "weight": 0.25, "contribution": round(100 * 0.25 * gate * imp, 1),
                         "status": "down" if impact is None or "impact" in down else "ok",
                         "components": impact.data.get("components") if impact else None}
    for k in BASE_W:
        o = outs.get(k)
        if o is not None and k in avail:
            caveats.extend(x for x in o.caveats if x not in caveats)
    return {
        "dma_id": dma["dma_id"], "dma_name": dma["name"], "zone_code": dma["zone_code"],
        "centroid": [dma["centroid_lat"], dma["centroid_lon"]],
        "priority_score": round(P, 1), "evidence_strength": round(L, 3), "confidence": round(clip(conf), 3),
        "confidence_band": band(conf), "review_required": review_required, "review_reasons": review_reasons,
        "pattern_label": pattern_label, "patterns": patterns, "next_safe_step": step, "rules_fired": rules,
        "rule_text": {k: RULES[k] for k in rules}, "factors": factors, "caveats": caveats,
        "disagreements": disagreements, "alternatives_considered": alternatives, "human_decides": human,
        "nrw_band_kl_day": t.data.get("nrw_band_kl_day") if t_on else None,
        "policy_version": config.POLICY_VERSION, "mode": "fusion",
    }


def _alternatives(t, h, r, avail, artifact, phys, verify_first, stale):
    alts = []
    td = t.data if t is not None and "temporal" in avail else {}
    alts.append({"hypothesis": "Physical leak / burst",
                 "verdict": "supported" if phys else "not supported" if td else "unknown",
                 "why": (f"night flow {td.get('nf_pct', 0):+.0%}, loss excess {td.get('loss_excess_kl', 0):+.0f} kL"
                         if td else "temporal role unavailable")})
    alts.append({"hypothesis": "Billing / metering artifact",
                 "verdict": "supported" if artifact else "not supported" if td else "unknown",
                 "why": "metered up with flat inflow (negative apparent loss)" if artifact else
                 "inflow and metered consumption move consistently" if td else "temporal role unavailable"})
    alts.append({"hypothesis": "Demand surge (heat / usage)",
                 "verdict": "supported" if td.get("demand_surge") else "not supported" if td else "unknown",
                 "why": (f"consumption {td.get('cons_pct', 0):+.0%}, inflow {td.get('inflow_pct', 0):+.0%}"
                         + (f"; surge days {', '.join(td.get('surge_days'))}" if td.get("surge_days") else ""))
                 if td else "temporal role unavailable"})
    rd = r.data if r is not None and "reports" in avail else {}
    if rd.get("raw_reports"):
        alts.append({"hypothesis": "Report echo / rumour (no physical problem)",
                     "verdict": "possible" if verify_first or rd.get("amplification", 1) >= 1.8 else "unlikely",
                     "why": f"{rd.get('raw_reports')} raw → {rd.get('unique_clusters')} distinct reports, "
                            f"social share {rd.get('social_share', 0):.0%}"})
    if stale:
        alts.append({"hypothesis": "Telemetry / sensor fault", "verdict": "possible",
                     "why": "feed stale/offline or values estimated – cannot confirm current state"})
    return alts
