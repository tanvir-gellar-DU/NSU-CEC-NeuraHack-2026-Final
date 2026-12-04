"""R2 – Hydraulic / stress role.

Hybrid rules + learned weights. Rule layer turns pressure events, sensor feed freshness and work-order
age/SLA into features; a logistic regression (weights learned from synthetic labelled episodes, see
DATA_NOTE.md, replaceable with real labelled history via models/hydraulic_logreg.joblib) maps them to a
hydraulic-stress probability. Freshness never raises the score; it only lowers this role's confidence:
a stale or offline feed is reported as such, with its last-live timestamp, never as live certainty.
"""
import logging

import joblib
import numpy as np
import pandas as pd
from sklearn.linear_model import LogisticRegression

from .. import config
from .common import RoleOutput, clip, ev, fmt_ts

ROLE = "hydraulic"
VERSION = "r2-hydraulic-v1.0"
log = logging.getLogger("roles.hydraulic")
FEATURES = ["severity_x_recency", "pressure_low_x_recency", "event_recency", "leak_wo_age", "sla_urgency",
            "open_leak_wo"]
SEV = {"low": 0.33, "medium": 0.66, "high": 1.0}
FRESHNESS = {"live": 1.0, "stale": 0.35, "offline": 0.15}
_MODEL = {"m": None, "source": None}


def _train_synthetic(seed=11, n=4000):
    """Synthetic labelled episodes (documented in DATA_NOTE.md). Interaction terms are explicit features so a
    linear model can express 'a severe event matters only if it is recent'."""
    rng = np.random.default_rng(seed)
    sev = rng.choice([0, 0.33, 0.66, 1.0], n, p=[0.45, 0.2, 0.2, 0.15])
    plow = clip_arr(sev * 0.6 + rng.normal(0.1, 0.15, n))
    rec = rng.choice([0, 0.1, 0.3, 0.6, 1.0], n, p=[0.35, 0.15, 0.15, 0.15, 0.2])
    leak = rng.integers(0, 2, n).astype(float)
    age = clip_arr(rng.exponential(0.35, n)) * leak
    sla = clip_arr(rng.uniform(0, 1, n))
    X = np.column_stack([sev * rec, plow * rec, rec, age, sla, leak])
    latent = (-2.2 + 2.6 * X[:, 0] + 2.2 * X[:, 1] + 0.4 * X[:, 2] + 1.8 * X[:, 3] + 0.8 * X[:, 4] + 0.7 * X[:, 5]
              + rng.normal(0, 1.0, n))
    return LogisticRegression(max_iter=1000).fit(X, (latent > 0).astype(int))


def clip_arr(a):
    return np.clip(a, 0, 1)


def model():
    if _MODEL["m"] is None:
        path = config.MODELS_DIR / "hydraulic_logreg.joblib"
        if path.exists():
            try:
                _MODEL.update(m=joblib.load(path), source="models/hydraulic_logreg.joblib")
            except Exception:  # noqa: BLE001
                log.warning("could not load hydraulic_logreg.joblib; using synthetic-episode model")
        if _MODEL["m"] is None:
            _MODEL.update(m=_train_synthetic(), source="synthetic_episodes_v1")
    return _MODEL["m"], _MODEL["source"]


def run(ctx):
    now = ctx["now"]
    m, src = model()
    pe = ctx["pressure_events"].copy()
    wos = ctx["work_orders"]
    sensors = ctx["sensors"]
    outputs = {}
    for dma_id in ctx["dma_ids"]:
        evidence, caveats = [], []
        s = sensors[sensors["dma_id"] == dma_id]
        feed, stale_min, last_live = None, None, None
        if not s.empty:
            worst = s.sort_values("feed_status", key=lambda c: c.map({"offline": 0, "stale": 1, "live": 2})).iloc[0]
            feed = worst["feed_status"]
            if worst["last_live_at"]:
                last_live = pd.to_datetime(worst["last_live_at"], utc=True)
                stale_min = max(0.0, (now - last_live).total_seconds() / 60) if feed != "live" else 0.0
            else:
                stale_min = 0.0 if feed == "live" else None

        ev_d = pe[pe["dma_id"] == dma_id]
        sev_r = plow_r = recency = 0.0
        if not ev_d.empty:
            ev_d = ev_d.assign(start=pd.to_datetime(ev_d["ts_start"], utc=True),
                               end=pd.to_datetime(ev_d["ts_end"], utc=True))
            for _, e in ev_d.sort_values("start").iterrows():
                if pd.notna(e["start"]) and e["start"] > now:
                    continue
                end = e["end"]
                repaired = ctx.get("repairs", {}).get(dma_id)
                if repaired is not None and e["start"] <= repaired and (pd.isna(end) or end > repaired):
                    end = repaired  # event addressed by a completed repair work order
                age_h = 0.0 if pd.isna(end) else (now - end).total_seconds() / 3600
                rec = 1.0 if age_h <= 6 else 0.6 if age_h <= 24 else 0.3 if age_h <= 48 else 0.1 if age_h <= 96 else 0.0
                sev_r = max(sev_r, SEV.get(e["severity"], 0.3) * rec)
                plow_r = max(plow_r, clip((170 - e["pressure_kpa"]) / 60) * rec)
                recency = max(recency, rec)
                state = ("open" if pd.isna(end) else f"ended {fmt_ts(end)}"
                         + (" (addressed by repair WO)" if end is not e["end"] else ""))
                evidence.append(ev(f"pressure_events.{e['event_id']}", float(e["pressure_kpa"]),
                                   f"Pressure event {e['event_id']} {e['severity']}, {e['pressure_kpa']:.0f} kPa, "
                                   f"started {fmt_ts(e['start'])}, {state}"))
        w_d = wos[(wos["dma_id"] == dma_id) & (wos["status"] != "closed")]
        wo_age = sla_urg = leak_wo = 0.0
        open_wos = []
        for _, w in w_d.iterrows():
            age_d = (now - pd.to_datetime(w["opened_at"], utc=True)).total_seconds() / 86400
            sla = w["sla_hours_remaining"]
            if w["type"] == "suspected_leak":
                leak_wo = 1.0
                wo_age = max(wo_age, clip(age_d / 21))
            if sla == sla and sla is not None:
                sla_urg = max(sla_urg, clip(1 - sla / 72))
            label = "connection review – not a finding" if w["type"] == "illegal_connection_review" else w["type"]
            open_wos.append({"wo_id": w["wo_id"], "type": w["type"], "status": w["status"], "age_days": round(age_d, 1),
                             "sla_hours_remaining": sla, "assignee_role": w["assignee_role"]})
            evidence.append(ev(f"work_orders.{w['wo_id']}", round(age_d, 1),
                               f"{w['wo_id']} {label} {w['status']} for {age_d:.0f} d"
                               + (f", SLA {sla:.0f} h remaining" if sla == sla and sla is not None else "")))
        x = np.array([[sev_r, plow_r, recency, wo_age * leak_wo, sla_urg, leak_wo]])
        prob = float(m.predict_proba(x)[0, 1])
        contrib = dict(zip(FEATURES, (m.coef_[0] * x[0]).round(3).tolist()))

        if feed is None:
            conf, status = 0.45, "no_data"
            caveats.append("No pressure telemetry for this DMA: hydraulic view relies on work orders only.")
        else:
            conf = 0.85 * FRESHNESS.get(feed, 0.5)
            status = "ok" if feed == "live" else "degraded"
            if feed != "live":
                when = fmt_ts(last_live) if last_live is not None else "unknown"
                mins = f"{stale_min:.0f} min" if stale_min is not None else "unknown duration"
                caveats.append(f"Pressure feed {feed.upper()} since {when} ({mins}); hydraulic inputs frozen at last "
                               "live reading.")
                evidence.append(ev("sensor_status.feed_status", feed,
                                   f"Pressure sensor feed {feed}, last live {when} ({mins} ago)"))
        outputs[dma_id] = RoleOutput(
            ROLE, dma_id, clip(prob), clip(conf), status, VERSION,
            "pressure_stress" if prob >= 0.5 else "stable_hydraulics" if feed == "live" else "unverified",
            evidence, caveats,
            data={"features": dict(zip(FEATURES, x[0].round(3).tolist())), "contributions": contrib,
                  "feed_status": feed or "none", "staleness_min": None if stale_min is None else round(stale_min),
                  "last_live_at": fmt_ts(last_live), "open_work_orders": open_wos, "model_source": src})
    return outputs
