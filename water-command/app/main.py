"""FastAPI entrypoint: seeds the Data_Pack on first start, serves API, operator UI, health and metrics."""
import logging
import time
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest

from . import config, db
from .api.routes import router
from .fusion import engine
from .ingest import loaders
from .logging_setup import log_event, setup_logging
from .observability import HTTP_LATENCY

setup_logging()
log = logging.getLogger("app")
STATIC = config.ROOT / "app" / "static"


@asynccontextmanager
async def lifespan(_app):
    db.init_db()
    if db.count("dma") == 0:
        if not config.SAMPLES_DIR.exists():
            log_event(log, "data_pack_missing", logging.ERROR, data_pack_dir=str(config.DATA_PACK_DIR))
        else:
            loaders.load_baseline(reset=True)
    try:
        engine.compute("startup")
    except Exception as exc:  # noqa: BLE001
        log_event(log, "startup_compute_failed", logging.ERROR, error=str(exc))
    engine.start_worker()
    log_event(log, "app_started", version=config.APP_VERSION, policy=config.POLICY_VERSION)
    yield
    engine.stop_worker()


app = FastAPI(title="Water Loss & Leak Prioritization Command Platform", version=config.APP_VERSION,
              lifespan=lifespan)


@app.middleware("http")
async def timing(request: Request, call_next):
    t0 = time.perf_counter()
    try:
        response = await call_next(request)
        status = response.status_code
    except Exception as exc:  # noqa: BLE001
        log_event(log, "unhandled_error", logging.ERROR, path=request.url.path, error=str(exc))
        response, status = JSONResponse({"detail": "internal error"}, status_code=500), 500
    route = request.scope.get("route")
    path = getattr(route, "path", "unmatched")
    if not path.startswith("/static"):
        HTTP_LATENCY.labels(request.method, path, str(status)).observe(time.perf_counter() - t0)
    return response


app.include_router(router)
app.mount("/static", StaticFiles(directory=STATIC), name="static")


@app.get("/", include_in_schema=False)
def index():
    return FileResponse(STATIC / "index.html")


@app.get("/health")
def health():
    """Liveness + component health. Always 200 while the process is up; components report their own state."""
    snap = engine._CACHE["snapshot"]
    db_ok = True
    if not engine.FAULTS["db_unavailable"]:
        try:
            db.query("SELECT 1")
        except Exception:  # noqa: BLE001
            db_ok = False
    else:
        db_ok = False
    roles = snap["role_health"] if snap else {}
    degraded = (not db_ok or (snap or {}).get("mode") == "fallback" or any(v != "ok" for v in roles.values())
                or (snap or {}).get("global_ingest_status") not in (None, "ok"))
    return {"status": "degraded" if degraded else "ok", "version": config.APP_VERSION,
            "policy_version": config.POLICY_VERSION, "db": "ok" if db_ok else "unavailable",
            "mode": (snap or {}).get("mode"), "roles": roles,
            "ingest": (snap or {}).get("global_ingest_status"), "sim_now": (snap or {}).get("sim_now"),
            "last_fusion_at": (snap or {}).get("generated_at")}


@app.get("/ready")
def ready():
    ok = engine._CACHE["snapshot"] is not None
    return JSONResponse({"ready": ok}, status_code=200 if ok else 503)


@app.get("/metrics", include_in_schema=False)
def metrics():
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)
