"""Ingest: baseline load, generic CSV/JSON ingest with rejection logging, scenario replays A-E."""
import csv
import io
import json
import logging
from datetime import datetime, timedelta

from .. import config, db
from ..logging_setup import log_event
from ..observability import INGEST_REJECT_REASON, INGEST_ROWS
from . import history
from .validate import parse_ts, validate

log = logging.getLogger("ingest")

# entity -> (table, columns, conflict policy)
ENTITY_TABLES = {
    "dma_master": ("dma", ["dma_id", "name", "zone_code", "centroid_lat", "centroid_lon", "population_est",
                           "pipe_km_est", "parent_dma_id"], "REPLACE"),
    "dma_metrics": ("metrics", ["dma_id", "ts", "observed_ts", "metered_consumption_kl", "night_flow_kl_h",
                                "inflow_kl", "data_quality_flags", "ground_truth_tag", "is_generated", "source",
                                "ingested_at"], "REPLACE"),
    "citizen_reports": ("reports", ["report_id", "ts", "channel", "text", "language", "landmark", "dma_id_hint",
                                    "lat", "lon", "duplicate_of", "source", "ingested_at"], "IGNORE"),
    "work_orders": ("work_orders", ["wo_id", "dma_id", "opened_at", "type", "status", "priority_hint",
                                    "sla_hours_remaining", "assignee_role", "closed_at", "resolution_code", "notes",
                                    "updated_at"], "REPLACE"),
    "pressure_events": ("pressure_events", ["event_id", "dma_id", "ts_start", "ts_end", "severity", "pressure_kpa",
                                            "sensor_id", "feed_status"], "REPLACE"),
    "critical_sites": ("critical_sites", ["site_id", "name", "site_type", "dma_id", "lat", "lon"], "REPLACE"),
    "crews": ("crews", ["crew_id", "crew_name", "crew_type", "assignee_role", "shift", "shift_start", "shift_end",
                        "status", "base_zone_code", "max_jobs_per_shift"], "REPLACE"),
    "landmark_gazetteer": ("landmarks", ["landmark_id", "landmark", "aliases", "dma_id", "lat", "lon"], "REPLACE"),
}

BASELINE_FILES = [
    ("dma_master", "dma_master.csv"),
    ("landmark_gazetteer", "landmark_gazetteer.csv"),
    ("critical_sites", "critical_sites.csv"),
    ("crews", "crews.csv"),
    ("dma_metrics", "dma_metrics.csv"),
    ("work_orders", "work_orders.csv"),
    ("pressure_events", "pressure_events.csv"),
    ("citizen_reports", "citizen_reports.csv"),
]

SCENARIOS = {
    "A": ("scenario_a_billing_spike", "Billing-cycle consumption spike"),
    "B": ("scenario_b_report_flood", "Report flood, stable DMA metrics"),
    "C": ("scenario_c_stale_pressure", "Stale / offline pressure ingest"),
    "D": ("scenario_d_combined_stress", "Heat demand + real leak in one DMA"),
    "E": ("scenario_e_case_closure", "Work order closed; metrics normalize"),
}


def known_dmas():
    return {r["dma_id"] for r in db.query("SELECT dma_id FROM dma")}


def _reject(conn, source_file, entity, row_num, reason, raw):
    raw_safe = {k: v for k, v in (raw or {}).items() if k != "text"}
    conn.execute("INSERT INTO ingest_rejections(ts, source_file, entity, row_num, reason, raw) VALUES (?,?,?,?,?,?)",
                 (db.utcnow_iso(), source_file, entity, row_num, reason, json.dumps(raw_safe, ensure_ascii=False)))
    INGEST_ROWS.labels(entity, "rejected").inc()
    INGEST_REJECT_REASON.labels(entity, reason.split(":")[0]).inc()
    log_event(log, "ingest_row_rejected", logging.WARNING, source_file=source_file, entity=entity,
              row_num=row_num, reason=reason, raw=raw_safe)


def _insert(conn, entity, rec, source):
    table, cols, policy = ENTITY_TABLES[entity]
    rec = dict(rec)
    now = db.utcnow_iso()
    if entity == "dma_metrics":
        rec["data_quality_flags"] = "|".join(rec.get("data_quality_flags") or ["ok"])
        rec.setdefault("observed_ts", rec["ts"])
        rec.setdefault("is_generated", 0)
        rec.setdefault("source", source)
        rec.setdefault("ingested_at", now)
    elif entity == "citizen_reports":
        rec.setdefault("source", source)
        rec.setdefault("ingested_at", now)
    elif entity == "work_orders":
        rec.setdefault("updated_at", now)
    values = [rec.get(c) for c in cols]
    conn.execute(f"INSERT OR {policy} INTO {table}({','.join(cols)}) VALUES ({','.join('?' * len(cols))})", values)


def ingest_rows(entity, rows, source_file, conn=None, extra=None):
    """Validate and store rows. Returns {'accepted': n, 'rejected': n, 'reasons': [...]}."""
    if entity not in ENTITY_TABLES:
        raise ValueError(f"unknown entity {entity}")
    if conn is None:
        with db.tx() as c:
            return _ingest_rows(c, entity, rows, source_file, extra)
    return _ingest_rows(conn, entity, rows, source_file, extra)


def _ingest_rows(conn, entity, rows, source_file, extra):
    dmas = None if entity == "dma_master" else {r[0] for r in conn.execute("SELECT dma_id FROM dma").fetchall()}
    accepted, rejected, reasons = 0, 0, []
    for i, raw in enumerate(rows, start=2):  # row 1 is the header
        rec, reason = validate(entity, raw, dmas)
        if rec is not None and entity == "citizen_reports" and rec.get("dma_id_hint") and dmas \
                and rec["dma_id_hint"] not in dmas:
            rec["dma_id_hint"] = None  # unknown hint -> resolve via gazetteer instead of rejecting
        if rec is None:
            rejected += 1
            reasons.append({"row": i, "reason": reason})
            _reject(conn, source_file, entity, i, reason, raw)
            continue
        if extra:
            rec.update(extra)
        _insert(conn, entity, rec, source_file)
        accepted += 1
        INGEST_ROWS.labels(entity, "accepted").inc()
    conn.execute("INSERT INTO ingest_runs(ts, source_file, entity, accepted, rejected) VALUES (?,?,?,?,?)",
                 (db.utcnow_iso(), source_file, entity, accepted, rejected))
    log_event(log, "ingest_file_done", source_file=source_file, entity=entity, accepted=accepted, rejected=rejected)
    return {"entity": entity, "source_file": source_file, "accepted": accepted, "rejected": rejected,
            "reasons": reasons}


def read_csv_text(text):
    return list(csv.DictReader(io.StringIO(text.lstrip("﻿"))))


def read_csv_file(path):
    with open(path, encoding="utf-8") as fh:
        return read_csv_text(fh.read())


def ingest_csv_file(entity, path, conn=None, extra=None):
    return ingest_rows(entity, read_csv_file(path), path.name, conn=conn, extra=extra)


# ---------------------------------------------------------------- baseline
def load_baseline(reset=True):
    db.init_db()
    if reset:
        db.wipe()
    results = []
    with db.tx() as conn:
        for entity, fname in BASELINE_FILES:
            results.append(ingest_csv_file(entity, config.SAMPLES_DIR / fname, conn=conn))
        # sensors: initial feed status from pressure_events.feed_status ('live' = reporting now; no last_live_at yet)
        conn.execute("""INSERT OR REPLACE INTO sensor_status(sensor_id, dma_id, feed_status, last_live_at,
                        updated_at, source)
                        SELECT sensor_id, dma_id, feed_status, NULL, ?, 'pressure_events'
                        FROM pressure_events GROUP BY sensor_id""", (db.utcnow_iso(),))
        n_gen = history.generate(conn)
        db.set_state("global_ingest_status", "ok", conn)
        db.set_state("scenarios_applied", [], conn)
        db.set_state("baseline_loaded_at", db.utcnow_iso(), conn)
    log_event(log, "baseline_loaded", generated_history_rows=n_gen,
              files=[{k: r[k] for k in ("source_file", "accepted", "rejected")} for r in results])
    return {"files": results, "generated_history_rows": n_gen}


def run_invalid_ingest():
    """Separate rejection test (problem statement section 12)."""
    return ingest_csv_file("dma_metrics", config.SAMPLES_DIR / "invalid_ingest.csv")


def apply_holdout():
    """Optional self-test: holdout rows only carry night flow. We supply the missing fields:
    metered consumption = last known value (customers unchanged), inflow = last inflow +
    (night-flow uplift x 24h) (a leak runs all day), flags = estimated (fields were supplied)."""
    rows = read_csv_file(config.SAMPLES_DIR / "holdout_injection.csv")
    completed = []
    for r in rows:
        last = db.query("SELECT * FROM metrics WHERE dma_id=? ORDER BY ts DESC LIMIT 1", (r["dma_id"],))
        if not last:
            continue
        last = last[0]
        nf = float(r["night_flow_kl_h"])
        completed.append({
            "dma_id": r["dma_id"], "ts": r["ts"], "metered_consumption_kl": str(last["metered_consumption_kl"]),
            "night_flow_kl_h": str(nf),
            "inflow_kl": str(round(last["inflow_kl"] + (nf - last["night_flow_kl_h"]) * 24, 1)),
            "data_quality_flags": "estimated", "ground_truth_tag": r.get("ground_truth_tag") or ""})
    res = ingest_rows("dma_metrics", completed, "holdout_injection.csv", extra={"source": "holdout_test"})
    _mark_scenario("HOLDOUT")
    return res


# ---------------------------------------------------------------- scenarios
def _mark_scenario(sid):
    applied = db.get_state("scenarios_applied", [])
    if sid not in applied:
        applied.append(sid)
    db.set_state("scenarios_applied", applied)


def replay(sid):
    sid = sid.upper()
    if sid not in SCENARIOS:
        raise ValueError(f"unknown scenario {sid}")
    folder = config.SCENARIOS_DIR / SCENARIOS[sid][0]
    out = {"scenario": sid, "title": SCENARIOS[sid][1], "steps": []}
    if sid in ("A", "D"):
        out["steps"].append(ingest_csv_file("dma_metrics", folder / "dma_metrics_overlay.csv",
                                            extra={"source": f"scenario_{sid}"}))
    elif sid == "B":
        out["steps"].append(ingest_csv_file("citizen_reports", folder / "citizen_reports_burst.csv",
                                            extra={"source": "scenario_B"}))
        out["steps"].append(ingest_csv_file("dma_metrics", folder / "dma_metrics_overlay.csv",
                                            extra={"source": "scenario_B"}))
    elif sid == "C":
        out["steps"].append(apply_pressure_feed_status(folder / "pressure_feed_status.json"))
    elif sid == "E":
        with open(folder / "work_order_update.json", encoding="utf-8") as fh:
            out["steps"].append(apply_work_order_update(json.load(fh), actor="ingest:scenario_E"))
        out["steps"].append(ingest_csv_file("dma_metrics", folder / "dma_metrics_normalize.csv",
                                            extra={"source": "scenario_E"}))
    _mark_scenario(sid)
    log_event(log, "scenario_replayed", scenario=sid)
    return out


def apply_pressure_feed_status(path_or_obj):
    """Scenario C: apply sensor status + last_live_at; overlay flags onto last known readings, keeping the
    original observation timestamp (observed_ts) while ts records when the flags apply."""
    if isinstance(path_or_obj, dict):
        doc, source = path_or_obj, "api"
    else:
        with open(path_or_obj, encoding="utf-8") as fh:
            doc, source = json.load(fh), path_or_obj.name
    rec, reason = validate("pressure_feed_status", doc)
    if rec is None:
        with db.tx() as conn:
            _reject(conn, source, "pressure_feed_status", 0, reason, {"keys": list(doc.keys())})
        return {"entity": "pressure_feed_status", "accepted": 0, "rejected": 1, "reasons": [reason]}
    dmas = known_dmas()
    accepted, rejected, reasons = 0, 0, []
    with db.tx() as conn:
        for i, s in enumerate(doc["sensors"]):
            try:
                last_live = parse_ts(s["last_live_at"]) if s.get("last_live_at") else None
            except ValueError:
                last_live = "bad"
            if s.get("dma_id") not in dmas or last_live == "bad":
                rejected += 1
                r = "unknown_dma" if s.get("dma_id") not in dmas else "invalid_timestamp:last_live_at"
                reasons.append(r)
                _reject(conn, source, "pressure_feed_status.sensor", i, r, s)
                continue
            conn.execute("""INSERT INTO sensor_status(sensor_id, dma_id, feed_status, last_live_at, updated_at, source)
                            VALUES (?,?,?,?,?,?) ON CONFLICT(sensor_id) DO UPDATE SET feed_status=excluded.feed_status,
                            last_live_at=excluded.last_live_at, updated_at=excluded.updated_at, source=excluded.source""",
                         (s["sensor_id"], s["dma_id"], s["feed_status"], last_live, db.utcnow_iso(), source))
            conn.execute("UPDATE pressure_events SET feed_status=? WHERE sensor_id=?", (s["feed_status"], s["sensor_id"]))
            accepted += 1
        for i, ov in enumerate(doc["dma_metric_overlay"]):
            try:
                ts = parse_ts(ov["ts"])
            except (ValueError, KeyError):
                rejected += 1
                reasons.append("invalid_timestamp:ts")
                _reject(conn, source, "pressure_feed_status.overlay", i, "invalid_timestamp:ts", ov)
                continue
            if ov.get("dma_id") not in dmas:
                rejected += 1
                reasons.append("unknown_dma")
                _reject(conn, source, "pressure_feed_status.overlay", i, "unknown_dma", ov)
                continue
            last = conn.execute("""SELECT * FROM metrics WHERE dma_id=? AND ts<=? AND metered_consumption_kl IS NOT NULL
                                   ORDER BY ts DESC LIMIT 1""", (ov["dma_id"], ts)).fetchone()
            flags = "|".join(ov.get("data_quality_flags") or ["stale"])
            conn.execute("""INSERT OR REPLACE INTO metrics(dma_id, ts, observed_ts, metered_consumption_kl,
                            night_flow_kl_h, inflow_kl, data_quality_flags, ground_truth_tag, is_generated, source,
                            ingested_at) VALUES (?,?,?,?,?,?,?,?,0,?,?)""",
                         (ov["dma_id"], ts, last["observed_ts"] if last else None,
                          last["metered_consumption_kl"] if last else None, last["night_flow_kl_h"] if last else None,
                          last["inflow_kl"] if last else None, flags, None, "scenario_C_overlay", db.utcnow_iso()))
            accepted += 1
        db.set_state("global_ingest_status", doc["global_ingest_status"], conn)
    log_event(log, "pressure_feed_status_applied", accepted=accepted, rejected=rejected,
              global_ingest_status=doc["global_ingest_status"])
    return {"entity": "pressure_feed_status", "source_file": source, "accepted": accepted, "rejected": rejected,
            "reasons": reasons}


def apply_work_order_update(update, actor="ingest"):
    """Scenario E: merge into the existing work order by wo_id, preserving owner (assignee_role) and other
    fields; record the change in audit history and sync linked cases."""
    from ..cases import workflow  # local import to avoid a cycle
    rec, reason = validate("work_order_update", update)
    if rec is None:
        with db.tx() as conn:
            _reject(conn, "work_order_update", "work_order_update", 0, reason, update)
        return {"entity": "work_order_update", "accepted": 0, "rejected": 1, "reasons": [reason]}
    existing = db.query("SELECT * FROM work_orders WHERE wo_id=?", (rec["wo_id"],))
    if not existing:
        with db.tx() as conn:
            _reject(conn, "work_order_update", "work_order_update", 0, "unknown_wo_id", update)
        return {"entity": "work_order_update", "accepted": 0, "rejected": 1, "reasons": ["unknown_wo_id"]}
    wo = existing[0]
    merged = {**wo, **{k: v for k, v in rec.items() if v is not None}}
    with db.tx() as conn:
        conn.execute("""UPDATE work_orders SET status=?, closed_at=?, resolution_code=?, notes=?, updated_at=?
                        WHERE wo_id=?""", (merged["status"], merged.get("closed_at"), merged.get("resolution_code"),
                                           merged.get("notes"), db.utcnow_iso(), rec["wo_id"]))
        workflow.audit(conn, case_id=None, wo_id=rec["wo_id"], actor=actor, actor_role="system",
                       action="work_order_update", from_status=wo["status"], to_status=merged["status"],
                       note=merged.get("notes"),
                       details={"closed_at": merged.get("closed_at"), "resolution_code": merged.get("resolution_code"),
                                "owner_preserved": wo["assignee_role"]})
    synced = workflow.sync_cases_with_work_order(rec["wo_id"], merged, actor)
    return {"entity": "work_order_update", "accepted": 1, "rejected": 0, "wo_id": rec["wo_id"],
            "from_status": wo["status"], "to_status": merged["status"], "owner_preserved": wo["assignee_role"],
            "cases_synced": synced}


# ---------------------------------------------------------------- simulation clock
def sim_now():
    """Platform 'now' on the data's timeline (data pack is historical/synthetic)."""
    pinned = db.get_state("sim_now_pinned") or config.SIM_NOW
    if pinned:
        return datetime.fromisoformat(pinned.replace("Z", "+00:00"))
    floor = datetime.fromisoformat(config.SIM_NOW_FLOOR.replace("Z", "+00:00"))
    cands = [floor]
    for sql in ("SELECT MAX(ts) v FROM reports", "SELECT MAX(last_live_at) v FROM sensor_status",
                "SELECT MAX(ts) v FROM metrics WHERE is_generated=0"):
        v = db.query(sql)[0]["v"]
        if v:
            dt = datetime.fromisoformat(v.replace("Z", "+00:00"))
            if "metrics" in sql and dt.hour == 0 and dt.minute == 0:
                dt = dt + timedelta(hours=6)  # a daily row is published after the day starts
            cands.append(dt)
    return max(cands)
