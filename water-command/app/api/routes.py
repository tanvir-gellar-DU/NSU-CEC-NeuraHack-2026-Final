"""HTTP API. Input is validated (pydantic + schema validation); writes are refused in read-only degraded mode."""
import csv
import io
import json
import logging
from typing import List, Optional

from fastapi import APIRouter, Body, Depends, File, Header, HTTPException, Query, UploadFile
from fastapi.responses import PlainTextResponse, StreamingResponse
from pydantic import BaseModel, Field

from .. import config, db
from ..cases import workflow
from ..fusion import engine
from ..ingest import loaders
from ..logging_setup import log_event

router = APIRouter()
log = logging.getLogger("api")

ROLE_NAMES = {"temporal", "hydraulic", "reports", "impact"}


def writable():
    if engine.FAULTS["db_unavailable"]:
        raise HTTPException(503, "Database unavailable: platform is in read-only degraded mode (cached snapshot).")


def admin(x_admin_token: Optional[str] = Header(default=None)):
    if config.ADMIN_TOKEN and x_admin_token != config.ADMIN_TOKEN:
        raise HTTPException(401, "admin token required")


def _snap():
    snap = engine.snapshot()
    if snap is None:
        raise HTTPException(503, "No snapshot available yet")
    return snap


def _refresh(trigger):
    try:
        return engine.compute(trigger)
    except Exception as exc:  # noqa: BLE001
        log_event(log, "refresh_failed", logging.ERROR, trigger=trigger, error=str(exc))
        return None


# ----------------------------------------------------------------------------------------------- queue
@router.get("/api/queue")
def queue(fresh: bool = False, limit: int = Query(default=50, ge=1, le=500), compact: bool = False):
    snap = engine.snapshot(fresh=fresh)
    if snap is None:
        raise HTTPException(503, "No snapshot available")
    items = snap["items"][:limit]
    if compact:
        items = [{k: it.get(k) for k in ("rank", "dma_id", "dma_name", "priority_score", "confidence",
                                          "confidence_band", "review_required", "pattern_label", "next_safe_step",
                                          "factors", "rules_fired", "mode")} for it in items]
    return {k: v for k, v in snap.items() if k not in ("items", "ablation")} | {"items": items}


@router.get("/api/queue/ablation")
def queue_ablation():
    return {"policy_version": _snap()["policy_version"], "ablation": _snap()["ablation"]}


@router.get("/api/dma/{dma_id}")
def dma_detail(dma_id: str):
    it = engine.item(dma_id)
    if it is None:
        raise HTTPException(404, "unknown DMA")
    return it


@router.get("/api/map")
def map_layers():
    geo_path = config.SAMPLES_DIR / "dma_boundaries.geojson"
    geo = json.loads(geo_path.read_text(encoding="utf-8")) if geo_path.exists() else {"type": "FeatureCollection",
                                                                                         "features": []}
    return {"boundaries": geo, "dmas": db.query("SELECT * FROM dma"), "critical_sites": db.query(
        "SELECT * FROM critical_sites"), "landmarks": db.query("SELECT landmark_id, landmark, dma_id, lat, lon FROM landmarks"),
        "reports": db.query("SELECT report_id, ts, channel, lat, lon, dma_id_hint, landmark FROM reports WHERE lat IS NOT NULL")}


@router.get("/api/reports")
def reports_list():
    from ..roles import reports as r3
    ctx = engine.load_context()
    recs, clusters = r3.analyse_reports(ctx["reports"], ctx["landmarks"], ctx["dma"])
    for r in recs:
        r.pop("ts_dt", None)
        r.pop("norm", None)
    for c in clusters:
        c.pop("last_dt", None)
    from ..roles.common import jsonable
    return jsonable({"reports": recs, "clusters": clusters})


# ----------------------------------------------------------------------------------------------- ingest
@router.post("/api/ingest/{entity}/rows", dependencies=[Depends(writable)])
def ingest_json(entity: str, rows: List[dict] = Body(...)):
    """JSON ingest: an array of row objects (same fields as the CSV)."""
    if entity not in loaders.ENTITY_TABLES:
        raise HTTPException(404, f"unknown entity '{entity}'")
    if len(rows) > 10000:
        raise HTTPException(413, "too many rows")
    data = [{k: ("" if v is None else "|".join(v) if isinstance(v, list) else str(v)) for k, v in r.items()}
            for r in rows]
    res = loaders.ingest_rows(entity, data, "api_json", extra={"source": "api_json"} if entity in (
        "dma_metrics", "citizen_reports") else None)
    if res["accepted"]:
        engine.request_refresh(f"ingest:{entity}")  # debounced: bursts of ingest coalesce into one re-fusion
        res["queue_refresh"] = "scheduled (≤1 s)"
    return res


@router.post("/api/ingest/{entity}", dependencies=[Depends(writable)])
async def ingest(entity: str, file: UploadFile = File(...)):
    """File ingest: CSV for table entities; JSON for pressure_feed_status / work_order_update."""
    if entity in ("pressure_feed_status", "work_order_update"):
        try:
            doc = json.loads((await file.read()).decode("utf-8"))
            if not isinstance(doc, dict):
                raise ValueError("expected a JSON object")
        except (ValueError, UnicodeDecodeError) as exc:
            with db.tx() as conn:
                loaders._reject(conn, file.filename or "upload.json", entity, 0, "invalid_json", {"error": str(exc)})
            raise HTTPException(400, f"invalid JSON: {exc}") from exc
        res = (loaders.apply_pressure_feed_status(doc) if entity == "pressure_feed_status"
               else loaders.apply_work_order_update(doc, actor="api_upload"))
    elif entity in loaders.ENTITY_TABLES:
        raw = (await file.read()).decode("utf-8")
        if len(raw) > 5_000_000:
            raise HTTPException(413, "file too large")
        data = loaders.read_csv_text(raw)
        name = file.filename or "upload.csv"
        res = loaders.ingest_rows(entity, data, name, extra={"source": f"api:{name}"} if entity in (
            "dma_metrics", "citizen_reports") else None)
    else:
        raise HTTPException(404, f"unknown entity '{entity}'")
    _refresh(f"ingest:{entity}")
    return res


@router.get("/api/ingest/rejections")
def rejections(limit: int = Query(default=200, le=1000)):
    rows = db.query("SELECT * FROM ingest_rejections ORDER BY id DESC LIMIT ?", (limit,))
    for r in rows:
        r["raw"] = json.loads(r["raw"] or "{}")
    return {"count": db.count("ingest_rejections"), "rows": rows}


@router.get("/api/ingest/runs")
def ingest_runs():
    return db.query("SELECT * FROM ingest_runs ORDER BY id DESC LIMIT 100")


@router.post("/api/ingest-tests/invalid", dependencies=[Depends(writable)])
def invalid_test():
    return loaders.run_invalid_ingest()


@router.post("/api/ingest-tests/holdout", dependencies=[Depends(writable)])
def holdout_test():
    res = loaders.apply_holdout()
    snap = _refresh("holdout")
    res["queue_after"] = [{"rank": i["rank"], "dma_id": i["dma_id"], "priority_score": i["priority_score"],
                           "pattern": i["pattern_label"]} for i in (snap or {}).get("items", [])]
    return res


# ----------------------------------------------------------------------------------------------- scenarios
@router.get("/api/scenarios")
def scenarios():
    return {"available": {k: v[1] for k, v in loaders.SCENARIOS.items()},
            "applied": db.get_state("scenarios_applied", [])}


@router.post("/api/scenarios/{sid}/replay", dependencies=[Depends(writable)])
def replay(sid: str):
    try:
        res = loaders.replay(sid)
    except ValueError as exc:
        raise HTTPException(404, str(exc)) from exc
    snap = _refresh(f"scenario:{sid}")
    res["queue_after"] = [{"rank": i["rank"], "dma_id": i["dma_id"], "priority_score": i["priority_score"],
                           "confidence": i["confidence"], "review_required": i["review_required"],
                           "pattern": i["pattern_label"], "rules": i.get("rules_fired")}
                          for i in (snap or {}).get("items", [])]
    return res


# ----------------------------------------------------------------------------------------------- admin / resilience
class Faults(BaseModel):
    roles_down: List[str] = Field(default_factory=list)
    model_service_down: bool = False
    db_unavailable: bool = False


@router.get("/api/admin/faults")
def get_faults():
    return {"roles_down": sorted(engine.FAULTS["roles_down"]), "model_service_down": engine.FAULTS["model_service_down"],
            "db_unavailable": engine.FAULTS["db_unavailable"]}


@router.post("/api/admin/faults", dependencies=[Depends(admin)])
def set_faults(f: Faults):
    bad = set(f.roles_down) - ROLE_NAMES
    if bad:
        raise HTTPException(400, f"unknown roles {sorted(bad)}")
    was_db_down = engine.FAULTS["db_unavailable"]
    engine.FAULTS["db_unavailable"] = f.db_unavailable
    engine.FAULTS["roles_down"] = set(f.roles_down)
    engine.FAULTS["model_service_down"] = f.model_service_down
    log_event(log, "faults_changed", logging.WARNING, **f.model_dump())
    if not f.db_unavailable:
        _refresh("faults_changed" if not was_db_down else "db_recovered")
    return get_faults()


@router.post("/api/admin/reset", dependencies=[Depends(admin), Depends(writable)])
def reset():
    res = loaders.load_baseline(reset=True)
    engine.FAULTS.update(roles_down=set(), model_service_down=False)
    _refresh("reset")
    return {"status": "baseline reloaded", "generated_history_rows": res["generated_history_rows"]}


class Clock(BaseModel):
    sim_now: Optional[str] = None


@router.post("/api/admin/clock", dependencies=[Depends(admin), Depends(writable)])
def set_clock(c: Clock):
    if c.sim_now:
        from ..ingest.validate import parse_ts
        try:
            c.sim_now = parse_ts(c.sim_now)
        except ValueError as exc:
            raise HTTPException(400, "sim_now must be ISO-8601 UTC") from exc
    db.set_state("sim_now_pinned", c.sim_now)
    snap = _refresh("clock")
    return {"sim_now": snap["sim_now"] if snap else None, "pinned": c.sim_now}


# ----------------------------------------------------------------------------------------------- cases
class OpenCase(BaseModel):
    dma_id: str = Field(pattern=r"^DMA-[A-Z]{3}-[0-9]{3}$")
    actor: str = Field(min_length=2, max_length=60)
    actor_role: str = Field(default="coordinator", max_length=40)
    note: Optional[str] = Field(default=None, max_length=1000)


class Transition(BaseModel):
    action: str
    actor: str = Field(min_length=2, max_length=60)
    actor_role: str = Field(default="coordinator", max_length=40)
    note: Optional[str] = Field(default=None, max_length=1000)
    owner: Optional[str] = Field(default=None, max_length=60)
    assignee_role: Optional[str] = Field(default=None, max_length=60)
    crew_id: Optional[str] = Field(default=None, max_length=20)
    next_step: Optional[str] = Field(default=None, max_length=300)
    review_ack: bool = False


@router.get("/api/cases")
def cases(status: Optional[str] = None, dma_id: Optional[str] = None):
    return workflow.list_cases(status, dma_id)


@router.post("/api/cases", dependencies=[Depends(writable)])
def open_case(body: OpenCase):
    it = engine.item(body.dma_id)
    if it is None:
        raise HTTPException(404, "unknown DMA")
    try:
        c = workflow.open_case(it, body.actor, body.actor_role, body.note)
    except workflow.WorkflowError as exc:
        raise HTTPException(exc.code, str(exc)) from exc
    _refresh("case_opened")
    return c


@router.get("/api/cases/{case_id}")
def case_detail(case_id: str):
    try:
        return workflow.get_case(case_id)
    except workflow.WorkflowError as exc:
        raise HTTPException(exc.code, str(exc)) from exc


@router.post("/api/cases/{case_id}/transition", dependencies=[Depends(writable)])
def case_transition(case_id: str, body: Transition):
    try:
        case = workflow.get_case(case_id)
        c = workflow.transition(case_id, body.action, body.actor, body.actor_role, body.note, body.owner,
                                body.assignee_role, body.crew_id, body.next_step, body.review_ack,
                                engine.item(case["dma_id"]))
    except workflow.WorkflowError as exc:
        raise HTTPException(exc.code, str(exc)) from exc
    _refresh(f"case:{body.action}")
    return c


@router.get("/api/audit")
def audit(limit: int = Query(default=500, le=5000)):
    rows = db.query("SELECT * FROM audit_events ORDER BY id DESC LIMIT ?", (limit,))
    for r in rows:
        r["details"] = json.loads(r["details"] or "{}")
    return rows


@router.get("/api/audit/export.csv")
def audit_export():
    rows = workflow.audit_rows()
    buf = io.StringIO()
    cols = ["id", "ts", "sim_ts", "case_id", "wo_id", "actor", "actor_role", "action", "from_status", "to_status",
            "note", "details"]
    w = csv.DictWriter(buf, fieldnames=cols)
    w.writeheader()
    for r in rows:
        w.writerow({k: r.get(k) for k in cols})
    return StreamingResponse(iter([buf.getvalue()]), media_type="text/csv",
                             headers={"Content-Disposition": "attachment; filename=case_audit.csv"})


@router.get("/api/crews")
def crews():
    rows = db.query("SELECT * FROM crews")
    load = {r["crew_id"]: r["n"] for r in db.query(
        "SELECT crew_id, COUNT(*) n FROM cases WHERE status IN ('assigned','acknowledged','in_progress') GROUP BY crew_id")}
    for r in rows:
        r["active_jobs"] = load.get(r["crew_id"], 0)
    return rows


@router.get("/api/work-orders")
def work_orders():
    return db.query("SELECT * FROM work_orders ORDER BY opened_at")


@router.get("/api/fusion/runs")
def fusion_runs(limit: int = Query(default=50, le=500)):
    rows = db.query("SELECT * FROM fusion_runs ORDER BY id DESC LIMIT ?", (limit,))
    for r in rows:
        r["summary"] = json.loads(r["summary"] or "[]")
    return rows


@router.get("/api/system")
def system():
    snap = engine.snapshot()
    return {"app_version": config.APP_VERSION, "policy_version": config.POLICY_VERSION,
            "fallback_version": config.FALLBACK_VERSION, "sim_now": snap["sim_now"] if snap else None,
            "mode": snap["mode"] if snap else None, "role_health": snap["role_health"] if snap else None,
            "role_versions": snap["role_versions"] if snap else None, "faults": get_faults(),
            "global_ingest_status": snap["global_ingest_status"] if snap else None,
            "scenarios_applied": db.get_state("scenarios_applied", []) if not engine.FAULTS["db_unavailable"] else None,
            "data_pack_dir": str(config.DATA_PACK_DIR.name)}


@router.get("/api/rules", response_class=PlainTextResponse)
def rules():
    from ..fusion.policy import RULES
    return "\n".join(f"{k}: {v}" for k, v in RULES.items())
