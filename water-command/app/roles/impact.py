"""R4 – Impact ranker + crew-constrained allocation (suggestions only, never dispatch).

Multi-criteria impact score per DMA:
  0.40 * NRW volume at risk   (band from R1, or raw apparent-loss excess if R1 is down)
  0.20 * population served
  0.25 * critical sites (hospital 1.0, clinic 0.8, school 0.6) in the DMA or within 400 m of the
         suspected hotspot (report-cluster centroid if known, else DMA centroid)
  0.15 * SLA urgency of open work orders
Crew allocation is a greedy constrained assignment in rank order: crew type must match the safe next step,
crew must be on shift and available, and max_jobs_per_shift is respected (including active cases).
"""
import pandas as pd

from .common import RoleOutput, clip, ev, haversine_m

ROLE = "impact"
VERSION = "r4-impact-v1.0"
SITE_W = {"hospital": 1.0, "clinic": 0.8, "school": 0.6, "other": 0.3}
W = {"nrw": 0.40, "population": 0.20, "critical": 0.25, "sla": 0.15}


def _raw_loss_excess(metrics, dma_id):
    d = metrics[(metrics["dma_id"] == dma_id) & metrics["inflow_kl"].notna()].sort_values("ts")
    if len(d) < 5:
        return None
    loss = d["inflow_kl"] - d["metered_consumption_kl"]
    return float(loss.iloc[-1] - loss.iloc[:-3].tail(28).median())


def run(ctx, temporal=None, reports=None):
    dma = ctx["dma"].set_index("dma_id")
    max_pop = float(dma["population_est"].max() or 1)
    sites = ctx["critical_sites"]
    wos = ctx["work_orders"]
    outputs = {}
    for dma_id in ctx["dma_ids"]:
        row = dma.loc[dma_id]
        t = (temporal or {}).get(dma_id)
        band = t.data.get("nrw_band_kl_day") if t is not None and t.status != "down" else None
        caveats = []
        if band:
            nrw_mid = sum(band) / 2
        else:
            raw = _raw_loss_excess(ctx["metrics"], dma_id) if (t is None or t.status == "down") else None
            nrw_mid = max(raw or 0.0, 0.0)
            if t is None or t.status == "down":
                caveats.append("NRW volume from raw apparent loss (temporal role unavailable).")
        nrw_norm = clip(nrw_mid / 120)
        pop_norm = clip(float(row["population_est"] or 0) / max_pop)
        r = (reports or {}).get(dma_id)
        hotspot = r.data.get("center") if r is not None and r.data.get("center") else None
        hot_lat, hot_lon = hotspot if hotspot else (row["centroid_lat"], row["centroid_lon"])
        crit, crit_list = 0.0, []
        for _, s in sites.iterrows():
            dist = haversine_m(hot_lat, hot_lon, s["lat"], s["lon"])
            if s["dma_id"] == dma_id or dist <= 400:
                w = SITE_W.get(s["site_type"], 0.3) * (1.0 if dist <= 400 else 0.6)
                crit += w
                crit_list.append({"site_id": s["site_id"], "name": s["name"], "site_type": s["site_type"],
                                  "distance_m": round(dist), "within_400m": dist <= 400})
        crit_norm = clip(crit / 1.4)
        w_d = wos[(wos["dma_id"] == dma_id) & (wos["status"] != "closed")]
        slas = [x for x in w_d["sla_hours_remaining"].tolist() if x == x and x is not None]
        min_sla = min(slas) if slas else None
        sla_norm = clip(1 - min_sla / 72) if min_sla is not None else 0.0
        score = W["nrw"] * nrw_norm + W["population"] * pop_norm + W["critical"] * crit_norm + W["sla"] * sla_norm
        evidence = [ev("population_est", int(row["population_est"] or 0), f"Population served ~{int(row['population_est']):,}")]
        if band:
            evidence.append(ev("nrw_band_kl_day", band, f"Suspected loss band {band[0]}–{band[1]} kL/day"))
        near = [c for c in crit_list if c["within_400m"]]
        if crit_list:
            evidence.append(ev("critical_sites", [c["site_id"] for c in crit_list],
                               "; ".join(f"{c['site_type']} {c['name']} {c['distance_m']} m" for c in crit_list)))
        if min_sla is not None:
            evidence.append(ev("work_orders.sla_hours_remaining", min_sla, f"Tightest open SLA {min_sla:.0f} h"))
        outputs[dma_id] = RoleOutput(
            ROLE, dma_id, clip(score), 0.8 if band or nrw_mid else 0.65, "ok", VERSION, "impact", evidence, caveats,
            data={"components": {"nrw": round(nrw_norm, 3), "population": round(pop_norm, 3),
                                 "critical": round(crit_norm, 3), "sla": round(sla_norm, 3)},
                  "weights": W, "nrw_mid_kl_day": round(nrw_mid, 1), "critical_sites": crit_list,
                  "critical_within_400m": near, "hotspot": [hot_lat, hot_lon],
                  "hotspot_source": "report_cluster_centroid" if hotspot else "dma_centroid",
                  "min_sla_hours": min_sla})
    return outputs


def allocate_crews(queue, crews, active_cases, now):
    """Greedy suggestion of crews for ranked items. Returns {dma_id: suggestion}. Never dispatches."""
    load = active_cases.groupby("crew_id").size().to_dict() if len(active_cases) else {}
    cap = {}
    for _, c in crews.iterrows():
        start, end = pd.to_datetime(c["shift_start"], utc=True), pd.to_datetime(c["shift_end"], utc=True)
        on_shift = start <= now <= end
        cap[c["crew_id"]] = {"crew": c.to_dict(), "on_shift": on_shift,
                             "remaining": (int(c["max_jobs_per_shift"] or 1) - load.get(c["crew_id"], 0))
                             if c["status"] == "available" and on_shift else 0}
    out = {}
    for item in queue:
        types = item["next_safe_step"].get("crew_types") or []
        if not types:
            out[item["dma_id"]] = {"crew_id": None, "status": "no_field_crew_needed",
                                   "text": "No field crew: desk review by NRW analyst."}
            continue
        pick = next((cid for cid, c in cap.items() if c["crew"]["crew_type"] in types and c["remaining"] > 0), None)
        if pick:
            cap[pick]["remaining"] -= 1
            c = cap[pick]["crew"]
            out[item["dma_id"]] = {"crew_id": pick, "crew_name": c["crew_name"], "assignee_role": c["assignee_role"],
                                   "status": "suggested",
                                   "text": f"Suggest {c['crew_name']} ({pick}); {cap[pick]['remaining']} slot(s) left "
                                           "this shift. Human assignment required."}
        else:
            nxt = sorted((c["crew"] for c in cap.values() if c["crew"]["crew_type"] in types
                          and pd.to_datetime(c["crew"]["shift_start"], utc=True) > now
                          or (c["crew"]["crew_type"] in types and c["crew"]["status"] == "off_shift")),
                         key=lambda c: c["shift_start"])
            busy = [c["crew"]["crew_id"] for c in cap.values() if c["crew"]["crew_type"] in types
                    and c["crew"]["status"] == "busy"]
            txt = "No matching crew free now (crew limit)."
            if busy:
                txt += f" Busy: {', '.join(busy)}."
            if nxt:
                txt += f" Next: {nxt[0]['crew_name']} ({nxt[0]['crew_id']}, {nxt[0]['shift']} shift)."
            out[item["dma_id"]] = {"crew_id": None, "status": "waiting_for_crew", "text": txt}
    return out
