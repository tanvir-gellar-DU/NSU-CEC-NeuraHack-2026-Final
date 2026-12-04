"""Orchestrates ingest snapshot -> roles R1..R4 -> fusion policy -> ranking -> crew suggestions -> explanations.

Each role runs in isolation: a failure (or an injected fault) marks that role down and fusion continues with
the rest (R-ROLE-GAP). If fusion itself fails or the 'model service' fault is on, the fallback ranker is used.
The last good snapshot is cached and served read-only when the database is unavailable.
"""
import copy
import json
import logging
import threading
import time
import traceback

import pandas as pd

from .. import config, db
from ..ingest.loaders import sim_now
from ..logging_setup import log_event
from ..observability import (DEGRADED, DMA_CONFIDENCE, DMA_PRIORITY, DMA_STALENESS, FUSION_RULES, FUSION_RUNS,
                             REVIEW_REQUIRED, ROLE_ERRORS, ROLE_LATENCY, ROLE_STATUS)
from ..roles import explain, hydraulic, impact, reports, temporal
from ..roles.common import RoleOutput, fmt_ts, jsonable
from . import fallback, policy

log = logging.getLogger("fusion")
ROLE_MODULES = {"temporal": temporal, "hydraulic": hydraulic, "reports": reports}
ALL_ROLES = ["temporal", "hydraulic", "reports", "impact"]

FAULTS = {"roles_down": set(), "model_service_down": False, "db_unavailable": False}
_LOCK = threading.RLock()
_CACHE = {"snapshot": None, "computed_at": 0.0}


def load_context():
    ctx = {
        "now": pd.Timestamp(sim_now()),
        "dma": db.frame("SELECT * FROM dma ORDER BY dma_id"),
        "metrics": db.frame("SELECT * FROM metrics ORDER BY dma_id, ts"),
        "reports": db.frame("SELECT * FROM reports ORDER BY ts"),
        "work_orders": db.frame("SELECT * FROM work_orders"),
        "pressure_events": db.frame("SELECT * FROM pressure_events"),
        "sensors": db.frame("SELECT * FROM sensor_status"),
        "critical_sites": db.frame("SELECT * FROM critical_sites"),
        "crews": db.frame("SELECT * FROM crews"),
        "landmarks": db.frame("SELECT * FROM landmarks"),
        "active_cases": db.frame("SELECT * FROM cases WHERE status IN ('assigned','acknowledged','in_progress') "
                                 "AND crew_id IS NOT NULL"),
        "global_ingest_status": db.get_state("global_ingest_status", "ok"),
        "scenarios_applied": db.get_state("scenarios_applied", []),
    }
    ctx["dma_ids"] = ctx["dma"]["dma_id"].tolist()
    # latest completed repair per DMA: signals that started before it are treated as addressed
    wo = ctx["work_orders"]
    rep = wo[(wo["status"] == "closed") & wo["closed_at"].notna()
             & wo["resolution_code"].fillna("").str.contains("repair|fixed|clamp", regex=True)]
    ctx["repairs"] = {d: pd.Timestamp(g["closed_at"].max()) for d, g in rep.groupby("dma_id")}
    return ctx


def _run_role(name, fn, ctx, *args):
    if name in FAULTS["roles_down"]:
        ROLE_STATUS.labels(name).set(0)
        return None, "down (injected fault)"
    t0 = time.perf_counter()
    try:
        out = fn(ctx, *args) if args else fn(ctx)
        ROLE_STATUS.labels(name).set(1)
        return out, "ok"
    except Exception as exc:  # noqa: BLE001 - isolate role failures
        ROLE_ERRORS.labels(name).inc()
        ROLE_STATUS.labels(name).set(0)
        log_event(log, "role_failed", logging.ERROR, role=name, error=str(exc), tb=traceback.format_exc()[-800:])
        return None, f"down (error: {exc})"
    finally:
        ROLE_LATENCY.labels(name).observe(time.perf_counter() - t0)


def run_roles(ctx):
    outs, health = {}, {}
    for name, mod in ROLE_MODULES.items():
        outs[name], health[name] = _run_role(name, mod.run, ctx)
    outs["impact"], health["impact"] = _run_role("impact", impact.run, ctx, outs.get("temporal"), outs.get("reports"))
    return outs, health


def fuse(ctx, outs, down=frozenset()):
    items = []
    for _, d in ctx["dma"].iterrows():
        per = {k: (outs[k] or {}).get(d["dma_id"]) if outs.get(k) is not None else None for k in policy.EVIDENCE_ROLES}
        imp = outs["impact"].get(d["dma_id"]) if outs.get("impact") is not None else None
        items.append(policy.fuse_one(d.to_dict(), per, imp, down=down))
    items.sort(key=lambda x: (-x["priority_score"], -x["confidence"]))
    for i, it in enumerate(items, 1):
        it["rank"] = i
    return items


def ablation(ctx, outs, base_items):
    """Recompute ranking with each role removed: proves every role affects the rank."""
    base = {it["dma_id"]: (it["rank"], it["priority_score"]) for it in base_items}
    res = {}
    for role in ALL_ROLES:
        if outs.get(role) is None:
            res[role] = {"available": False}
            continue
        items = fuse(ctx, outs, down=frozenset({role}))
        res[role] = {"available": True, "changes": [
            {"dma_id": it["dma_id"], "rank_with": base[it["dma_id"]][0], "rank_without": it["rank"],
             "score_with": base[it["dma_id"]][1], "score_without": it["priority_score"],
             "score_delta": round(it["priority_score"] - base[it["dma_id"]][1], 1)} for it in items]}
        res[role]["max_abs_score_delta"] = max((abs(c["score_delta"]) for c in res[role]["changes"]), default=0.0)
        res[role]["rank_changes"] = sum(1 for c in res[role]["changes"] if c["rank_with"] != c["rank_without"])
    return res


def compute(trigger="manual"):
    """Full recompute. Returns the snapshot dict (also cached)."""
    with _LOCK:
        t0 = time.perf_counter()
        ctx = load_context()
        now = ctx["now"]
        outs, health = run_roles(ctx)
        mode, error = "fusion", None
        if FAULTS["model_service_down"]:
            mode, error = "fallback", "model/fusion service unavailable (injected fault)"
        else:
            try:
                items = fuse(ctx, outs)
            except Exception as exc:  # noqa: BLE001
                mode, error = "fallback", f"fusion error: {exc}"
                log_event(log, "fusion_failed", logging.ERROR, error=str(exc), tb=traceback.format_exc()[-800:])
        if mode == "fallback":
            items = fallback.rank(ctx)
        else:
            sugg = impact.allocate_crews(items, ctx["crews"], ctx["active_cases"], now)
            for it in items:
                it["crew_suggestion"] = sugg.get(it["dma_id"])
                per = {k: (outs[k] or {}).get(it["dma_id"]) if outs.get(k) is not None else None
                       for k in policy.EVIDENCE_ROLES}
                imp = outs["impact"].get(it["dma_id"]) if outs.get("impact") is not None else None
                it["explanation"] = explain.build(it, per, imp, ctx["landmarks"])
                it["role_outputs"] = {k: (v.to_dict() if isinstance(v, RoleOutput) else None)
                                      for k, v in {**per, "impact": imp}.items()}
        cases = db.frame("SELECT case_id, dma_id, status, owner, assignee_role, crew_id FROM cases "
                         "WHERE status NOT IN ('closed','closed_false_positive')")
        case_map = {r["dma_id"]: r for r in cases.to_dict("records")}
        for it in items:
            it["case"] = case_map.get(it["dma_id"])
        abl = ablation(ctx, outs, items) if mode == "fusion" else None
        ra = ctx.get("report_analysis", {"reports": [], "clusters": []})
        sensors = ctx["sensors"].to_dict("records")
        snapshot = {
            "generated_at": db.utcnow_iso(), "sim_now": fmt_ts(now), "mode": mode, "mode_reason": error,
            "policy_version": config.POLICY_VERSION if mode == "fusion" else config.FALLBACK_VERSION,
            "role_versions": {"temporal": temporal.VERSION, "hydraulic": hydraulic.VERSION,
                              "reports": reports.VERSION, "impact": impact.VERSION, "explain": explain.VERSION},
            "role_health": health, "global_ingest_status": ctx["global_ingest_status"],
            "scenarios_applied": ctx["scenarios_applied"], "items": items, "ablation": abl,
            "report_review": [{k: r[k] for k in ("report_id", "ts", "channel", "landmark", "loc_method", "review_reason",
                                                  "language_label", "language_detected")}
                              for r in ra["reports"] if r["needs_review"]],
            "sensors": sensors, "faults": {"roles_down": sorted(FAULTS["roles_down"]),
                                           "model_service_down": FAULTS["model_service_down"],
                                           "db_unavailable": FAULTS["db_unavailable"]},
            "compute_ms": None, "trigger": trigger,
        }
        snapshot = jsonable(snapshot)
        snapshot["compute_ms"] = round((time.perf_counter() - t0) * 1000, 1)
        _observe(snapshot)
        _record_run(snapshot)
        _CACHE.update(snapshot=snapshot, computed_at=time.time())
        return snapshot


def _observe(snap):
    FUSION_RUNS.labels(snap["mode"]).inc()
    DEGRADED.labels("fallback").set(1 if snap["mode"] == "fallback" else 0)
    DEGRADED.labels("ingest").set(0 if snap["global_ingest_status"] == "ok" else 1)
    DEGRADED.labels("role_gap").set(1 if any(v != "ok" for v in snap["role_health"].values()) else 0)
    REVIEW_REQUIRED.set(sum(1 for it in snap["items"] if it["review_required"]))
    for it in snap["items"]:
        DMA_PRIORITY.labels(it["dma_id"]).set(it["priority_score"])
        DMA_CONFIDENCE.labels(it["dma_id"]).set(it["confidence"])
        for r in it.get("rules_fired", []):
            FUSION_RULES.labels(r).inc()
        h = (it.get("role_outputs") or {}).get("hydraulic") or {}
        st = (h.get("data") or {}).get("staleness_min")
        if st is not None:
            DMA_STALENESS.labels(it["dma_id"]).set(st)


def _record_run(snap):
    summary = [{"rank": it["rank"], "dma_id": it["dma_id"], "score": it["priority_score"], "conf": it["confidence"],
                "review": it["review_required"], "rules": it.get("rules_fired")} for it in snap["items"]]
    log_event(log, "fusion_run", mode=snap["mode"], policy_version=snap["policy_version"], trigger=snap["trigger"],
              compute_ms=snap["compute_ms"], sim_now=snap["sim_now"], role_health=snap["role_health"],
              top=summary[:3])
    try:
        with db.tx() as conn:
            conn.execute("INSERT INTO fusion_runs(ts, sim_ts, mode, policy_version, trigger, summary) VALUES "
                         "(?,?,?,?,?,?)", (db.utcnow_iso(), snap["sim_now"], snap["mode"], snap["policy_version"],
                                           snap["trigger"], json.dumps(summary)))
    except Exception as exc:  # noqa: BLE001
        log_event(log, "fusion_run_not_persisted", logging.WARNING, error=str(exc))


def snapshot(fresh=False):
    """Serve the cached snapshot; recompute if asked or missing. In DB-unavailable mode serve cache read-only."""
    if FAULTS["db_unavailable"]:
        snap = copy.deepcopy(_CACHE["snapshot"]) if _CACHE["snapshot"] else None
        if snap:
            snap["read_only"] = True
            snap["mode_reason"] = "Database unavailable: serving cached snapshot (read-only)"
        return snap
    if fresh or _CACHE["snapshot"] is None:
        return compute("api_fresh" if fresh else "cold_start")
    return _CACHE["snapshot"]


def item(dma_id):
    snap = snapshot()
    for it in (snap or {}).get("items", []):
        if it["dma_id"] == dma_id:
            return it
    return None


# ------------------------------------------------------------------ debounced background refresh
_DIRTY = threading.Event()
_STOP = threading.Event()


def request_refresh(trigger="ingest"):
    """Mark the queue stale; the worker recomputes at most once per interval (coalesces ingest bursts)."""
    _DIRTY.set()


def _worker(interval):
    while not _STOP.is_set():
        if _DIRTY.wait(timeout=interval):
            _STOP.wait(interval)  # coalesce a burst of writes into one recompute
            _DIRTY.clear()
            if FAULTS["db_unavailable"]:
                continue
            try:
                compute("debounced_ingest")
            except Exception as exc:  # noqa: BLE001
                log_event(log, "background_refresh_failed", logging.ERROR, error=str(exc))


def start_worker(interval=1.0):
    _STOP.clear()
    t = threading.Thread(target=_worker, args=(interval,), name="fusion-refresh", daemon=True)
    t.start()
    return t


def stop_worker():
    _STOP.set()
    _DIRTY.set()
