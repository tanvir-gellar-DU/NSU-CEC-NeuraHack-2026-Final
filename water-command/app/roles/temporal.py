"""R1 – Temporal / NRW anomaly role.

Per DMA, against that DMA's own robust baseline (median/MAD of up to 28 clean days, excluding the most
recent 3 days so a creeping leak does not contaminate its own baseline):
  * night-flow uplift (% and robust z)          -> physical-loss indicator
  * apparent loss (inflow - metered) excess      -> physical-loss indicator
  * CUSUM on standardized night flow             -> slow drift / onset date
  * IsolationForest on [nf_z, loss_z, cons_z, inflow_z] (fit on clean history of all DMAs)
Pattern classifier separates physical_loss / billing_artifact / demand_surge / mixed so a billing batch or
a heat-driven demand surge is not mistaken for a leak.
"""
import logging
from datetime import timedelta

import joblib
import numpy as np
import pandas as pd
from sklearn.ensemble import IsolationForest

from .. import config
from .common import RoleOutput, clip, ev, fmt_ts

ROLE = "temporal"
VERSION = "r1-temporal-v1.1"
log = logging.getLogger("roles.temporal")

_MODEL_CACHE = {"key": None, "model": None, "source": None}


def _parse(df):
    df = df.copy()
    df["ts_dt"] = pd.to_datetime(df["ts"], utc=True)
    df["obs_dt"] = pd.to_datetime(df["observed_ts"].fillna(df["ts"]), utc=True)
    df["flags"] = df["data_quality_flags"].fillna("ok").str.split("|")
    df["loss"] = df["inflow_kl"] - df["metered_consumption_kl"]
    return df.sort_values("ts_dt")


def _is_clean(flags):
    return flags == ["ok"]


def _baseline(d, cur_ts):
    cutoff = cur_ts - timedelta(days=3)
    b = d[(d["ts_dt"] < cutoff) & d["flags"].apply(_is_clean) & (d["loss"] >= 0)].tail(28)
    return b


def _stats(b):
    out = {}
    for col, floor in (("night_flow_kl_h", 0.02), ("loss", None), ("metered_consumption_kl", 0.015),
                       ("inflow_kl", 0.015)):
        s = b[col].dropna()
        med = float(s.median()) if len(s) else float("nan")
        mad = float((s - med).abs().median()) if len(s) else float("nan")
        if col == "loss":
            sigma = max(1.4826 * mad, 0.02 * float(b["inflow_kl"].median()) if len(b) else 1.0)
        else:
            sigma = max(1.4826 * mad, floor * med if med == med else 1.0)
        out[col] = (med, sigma)
    return out


def _z(row, st):
    return np.array([(row[c] - st[c][0]) / st[c][1] for c in
                     ("night_flow_kl_h", "loss", "metered_consumption_kl", "inflow_kl")], dtype=float)


def _iforest(metrics):
    """Fit (or load) the isolation forest on clean history z-vectors."""
    path = config.MODELS_DIR / "temporal_iforest.joblib"
    key = (len(metrics), path.exists())
    if _MODEL_CACHE["key"] == key:
        return _MODEL_CACHE["model"], _MODEL_CACHE["source"]
    if path.exists():
        try:
            model = joblib.load(path)
            _MODEL_CACHE.update(key=key, model=model, source="models/temporal_iforest.joblib")
            return model, _MODEL_CACHE["source"]
        except Exception:  # noqa: BLE001 - fall back to training locally
            log.warning("could not load temporal_iforest.joblib; training locally")
    X = []
    for _, d in metrics.groupby("dma_id"):
        d = d[d["flags"].apply(_is_clean)]
        if len(d) < 10:
            continue
        st = _stats(d)
        X.extend(_z(r, st) for _, r in d.iterrows())
    if len(X) < 20:
        return None, None
    model = IsolationForest(n_estimators=150, random_state=7, contamination="auto").fit(np.array(X))
    _MODEL_CACHE.update(key=key, model=model, source="trained_at_startup_on_clean_history")
    return model, _MODEL_CACHE["source"]


def _cusum(d, st, k=0.5, h=5.0):
    sub = d[d["flags"].apply(lambda f: "billing_batch" not in f)].tail(14)
    s, onset, peak, alarm_ts = 0.0, None, 0.0, None
    for _, r in sub.iterrows():
        z = (r["night_flow_kl_h"] - st["night_flow_kl_h"][0]) / st["night_flow_kl_h"][1]
        prev = s
        s = max(0.0, s + z - k)
        if prev == 0 and s > 0:
            onset = r["ts_dt"]
        if s == 0:
            onset = None
        if s > h and alarm_ts is None:
            alarm_ts = r["ts_dt"]
        if s <= h:
            alarm_ts = None if s == 0 else alarm_ts
        peak = s
    return peak, onset, alarm_ts


def run(ctx):
    metrics = _parse(ctx["metrics"])
    now = ctx["now"]
    model, model_source = _iforest(metrics)
    outputs = {}
    for dma_id in ctx["dma_ids"]:
        d = metrics[metrics["dma_id"] == dma_id]
        d = d[d["night_flow_kl_h"].notna()]
        if d.empty:
            outputs[dma_id] = RoleOutput(ROLE, dma_id, 0.0, 0.0, "no_data", VERSION, "no_data",
                                         caveats=["No metric observations for this DMA."])
            continue
        cur = d.iloc[-1]
        b = _baseline(d, cur["ts_dt"])
        st = _stats(b) if len(b) else None
        caveats, evidence = [], []
        if st is None or len(b) < 7:
            outputs[dma_id] = RoleOutput(ROLE, dma_id, 0.0, 0.2, "degraded", VERSION, "insufficient_baseline",
                                         caveats=[f"Only {len(b)} clean baseline days."])
            continue
        n_gen = int(b["is_generated"].sum())
        nf_med, nf_sig = st["night_flow_kl_h"]
        loss_med, _ = st["loss"]
        c_med, _ = st["metered_consumption_kl"]
        i_med, _ = st["inflow_kl"]
        z = _z(cur, st)
        nf_pct = (cur["night_flow_kl_h"] - nf_med) / nf_med
        cons_pct = (cur["metered_consumption_kl"] - c_med) / c_med
        inflow_pct = (cur["inflow_kl"] - i_med) / i_med
        loss_excess = cur["loss"] - loss_med
        cus, onset, alarm = _cusum(d, st)
        iso = 0.0
        if model is not None:
            iso = clip(-float(model.decision_function(z.reshape(1, -1))[0]) / 0.12)
        flags = cur["flags"]

        artifact = ("billing_batch" in flags or cur["loss"] < 0 or (cons_pct > 0.12 and inflow_pct < 0.03))
        phys = (nf_pct >= 0.08 and z[0] >= 3) or (z[1] >= 4 and loss_excess > 0.03 * cur["inflow_kl"])
        surge = cons_pct >= 0.05 and inflow_pct >= 0.04
        recent = d[d["ts_dt"] >= cur["ts_dt"] - timedelta(days=7)]
        surge_days = [fmt_ts(r["ts_dt"])[:10] for _, r in recent.iterrows()
                      if (r["metered_consumption_kl"] - c_med) / c_med >= 0.05
                      and (r["inflow_kl"] - i_med) / i_med >= 0.04]

        score = (0.40 * clip(nf_pct / 0.25) + 0.30 * clip(loss_excess / (0.10 * cur["inflow_kl"]))
                 + 0.15 * clip(cus / 10) + 0.15 * iso)
        if artifact:
            label = "billing_artifact"
            score = min(score, 0.12)
        elif phys and (surge or surge_days):
            label = "mixed_physical_loss_and_demand"
        elif phys:
            label = "physical_loss"
        elif surge:
            label = "demand_surge"
            score = min(score, 0.25)
        elif iso > 0.6:
            label = "unusual_pattern"
        else:
            label = "normal"

        # confidence: baseline depth, data-quality flags, observation age
        conf = 0.9 if len(b) >= 21 else 0.75 if len(b) >= 14 else 0.55
        obs_age_h = (now - cur["obs_dt"]).total_seconds() / 3600
        if "stale" in flags:
            conf *= 0.5
            caveats.append(f"Metric row flagged stale (values carried from {fmt_ts(cur['obs_dt'])}).")
        if "estimated" in flags:
            conf *= 0.75
            caveats.append("Latest values are estimated, not measured.")
        if "interpolated" in flags:
            conf *= 0.8
        if obs_age_h > 36:
            conf *= 0.6
            caveats.append(f"Latest metric observation is {obs_age_h:.0f} h old.")
        if n_gen:
            caveats.append(f"Baseline uses {n_gen} of {len(b)} days of generated (synthetic_v1) history.")

        evidence.append(ev("night_flow_kl_h", round(float(cur["night_flow_kl_h"]), 2),
                           f"Night flow {cur['night_flow_kl_h']:.1f} kL/h, {nf_pct:+.0%} vs {len(b)}d baseline "
                           f"{nf_med:.1f} (robust z {z[0]:+.1f})"))
        evidence.append(ev("apparent_loss_kl", round(float(cur["loss"]), 1),
                           f"Apparent loss (inflow − metered) {cur['loss']:.0f} kL/day vs baseline {loss_med:.0f} "
                           f"({loss_excess:+.0f} kL)"))
        if cus > 0:
            evidence.append(ev("cusum_night_flow", round(cus, 1),
                               f"CUSUM night-flow drift S={cus:.1f}" + (f", rising since {fmt_ts(onset)[:10]}" if onset else "")
                               + (" – drift alarm" if cus > 5 else "")))
        evidence.append(ev("iforest_score", round(iso, 2), f"Isolation-forest anomaly score {iso:.2f} (0–1)"))
        if artifact:
            evidence.append(ev("data_quality_flags", "|".join(flags),
                               f"Metered {cur['metered_consumption_kl']:.0f} kL vs inflow {cur['inflow_kl']:.0f} kL "
                               f"(consumption {cons_pct:+.0%}, inflow {inflow_pct:+.0%}): billing-artifact signature, "
                               "not physical loss"))
        if surge or surge_days:
            evidence.append(ev("metered_consumption_kl", round(float(cur["metered_consumption_kl"]), 1),
                               f"Consumption {cons_pct:+.0%} and inflow {inflow_pct:+.0%} vs baseline: demand surge"
                               + (f" (days: {', '.join(surge_days)})" if surge_days else "")))

        band = None
        if label in ("physical_loss", "mixed_physical_loss_and_demand", "unusual_pattern") and score > 0.2:
            e1 = max((cur["night_flow_kl_h"] - nf_med) * 24, 0)
            e2 = max(loss_excess, 0)
            lo, hi = sorted([e1, e2])
            band = [round(lo * 0.9), round(hi * 1.1)]

        series = [{"ts": fmt_ts(r["ts_dt"])[:10] if r["ts_dt"].hour == 0 else fmt_ts(r["ts_dt"]),
                   "nf": r["night_flow_kl_h"], "loss": round(r["loss"], 1) if r["loss"] == r["loss"] else None,
                   "cons": r["metered_consumption_kl"], "inflow": r["inflow_kl"], "flags": "|".join(r["flags"]),
                   "gen": int(r["is_generated"])} for _, r in d.tail(21).iterrows()]
        outputs[dma_id] = RoleOutput(
            ROLE, dma_id, clip(score), clip(conf), "degraded" if conf < 0.5 else "ok", VERSION, label, evidence, caveats,
            data={"nf_pct": round(nf_pct, 4), "nf_z": round(z[0], 2), "loss_z": round(z[1], 2),
                  "cons_pct": round(cons_pct, 4), "inflow_pct": round(inflow_pct, 4),
                  "loss_excess_kl": round(loss_excess, 1), "loss_cur_kl": round(cur["loss"], 1),
                  "nf_baseline": round(nf_med, 2), "nf_cur": cur["night_flow_kl_h"], "baseline_days": len(b),
                  "baseline_generated_days": n_gen, "cusum": round(cus, 2), "cusum_onset": fmt_ts(onset),
                  "iforest": round(iso, 3), "model_source": model_source, "nrw_band_kl_day": band,
                  "artifact": bool(artifact), "physical": bool(phys), "demand_surge": bool(surge or surge_days),
                  "surge_days": surge_days, "flags": flags, "observed_ts": fmt_ts(cur["obs_dt"]),
                  "row_ts": fmt_ts(cur["ts_dt"]), "series": series})
    return outputs
