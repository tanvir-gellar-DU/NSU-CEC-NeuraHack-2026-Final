"""SQLite storage (WAL). Small, file-based, zero-ops; fits a single-node control-room prototype."""
import json
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timezone

import pandas as pd

from . import config

_WRITE_LOCK = threading.RLock()

SCHEMA = """
CREATE TABLE IF NOT EXISTS dma (
  dma_id TEXT PRIMARY KEY, name TEXT, zone_code TEXT, centroid_lat REAL, centroid_lon REAL,
  population_est INTEGER, pipe_km_est REAL, parent_dma_id TEXT);
CREATE TABLE IF NOT EXISTS metrics (
  id INTEGER PRIMARY KEY AUTOINCREMENT, dma_id TEXT, ts TEXT, observed_ts TEXT,
  metered_consumption_kl REAL, night_flow_kl_h REAL, inflow_kl REAL,
  data_quality_flags TEXT, ground_truth_tag TEXT, is_generated INTEGER DEFAULT 0,
  source TEXT, ingested_at TEXT, UNIQUE(dma_id, ts));
CREATE TABLE IF NOT EXISTS reports (
  report_id TEXT PRIMARY KEY, ts TEXT, channel TEXT, text TEXT, language TEXT, landmark TEXT,
  dma_id_hint TEXT, lat REAL, lon REAL, duplicate_of TEXT, source TEXT, ingested_at TEXT);
CREATE TABLE IF NOT EXISTS work_orders (
  wo_id TEXT PRIMARY KEY, dma_id TEXT, opened_at TEXT, type TEXT, status TEXT, priority_hint TEXT,
  sla_hours_remaining REAL, assignee_role TEXT, closed_at TEXT, resolution_code TEXT, notes TEXT,
  updated_at TEXT);
CREATE TABLE IF NOT EXISTS pressure_events (
  event_id TEXT PRIMARY KEY, dma_id TEXT, ts_start TEXT, ts_end TEXT, severity TEXT,
  pressure_kpa REAL, sensor_id TEXT, feed_status TEXT);
CREATE TABLE IF NOT EXISTS sensor_status (
  sensor_id TEXT PRIMARY KEY, dma_id TEXT, feed_status TEXT, last_live_at TEXT, updated_at TEXT, source TEXT);
CREATE TABLE IF NOT EXISTS critical_sites (
  site_id TEXT PRIMARY KEY, name TEXT, site_type TEXT, dma_id TEXT, lat REAL, lon REAL);
CREATE TABLE IF NOT EXISTS crews (
  crew_id TEXT PRIMARY KEY, crew_name TEXT, crew_type TEXT, assignee_role TEXT, shift TEXT,
  shift_start TEXT, shift_end TEXT, status TEXT, base_zone_code TEXT, max_jobs_per_shift INTEGER);
CREATE TABLE IF NOT EXISTS landmarks (
  landmark_id TEXT PRIMARY KEY, landmark TEXT, aliases TEXT, dma_id TEXT, lat REAL, lon REAL);
CREATE TABLE IF NOT EXISTS ingest_rejections (
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, source_file TEXT, entity TEXT, row_num INTEGER,
  reason TEXT, raw TEXT);
CREATE TABLE IF NOT EXISTS ingest_runs (
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, source_file TEXT, entity TEXT,
  accepted INTEGER, rejected INTEGER, note TEXT);
CREATE TABLE IF NOT EXISTS cases (
  case_id TEXT PRIMARY KEY, dma_id TEXT, title TEXT, status TEXT, owner TEXT, assignee_role TEXT,
  crew_id TEXT, next_step TEXT, wo_id TEXT, priority_rank INTEGER, priority_score REAL,
  confidence REAL, review_required INTEGER, created_at TEXT, updated_at TEXT, created_by TEXT);
CREATE TABLE IF NOT EXISTS audit_events (
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, sim_ts TEXT, case_id TEXT, wo_id TEXT, actor TEXT,
  actor_role TEXT, action TEXT, from_status TEXT, to_status TEXT, note TEXT, details TEXT);
CREATE TABLE IF NOT EXISTS fusion_runs (
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, sim_ts TEXT, mode TEXT, policy_version TEXT,
  trigger TEXT, summary TEXT);
CREATE TABLE IF NOT EXISTS system_state (key TEXT PRIMARY KEY, value TEXT);
"""

TABLES = ["dma", "metrics", "reports", "work_orders", "pressure_events", "sensor_status",
          "critical_sites", "crews", "landmarks", "ingest_rejections", "ingest_runs", "cases",
          "audit_events", "fusion_runs", "system_state"]


def utcnow_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def connect():
    config.DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(config.DB_PATH), timeout=10, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=5000")
    return conn


@contextmanager
def tx():
    """Serialized write transaction."""
    with _WRITE_LOCK:
        conn = connect()
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()


def init_db():
    with tx() as conn:
        conn.executescript(SCHEMA)


def wipe():
    with tx() as conn:
        for t in TABLES:
            conn.execute(f"DELETE FROM {t}")
        conn.execute("DELETE FROM sqlite_sequence")


def query(sql, params=()):
    conn = connect()
    try:
        return [dict(r) for r in conn.execute(sql, params).fetchall()]
    finally:
        conn.close()


def frame(sql, params=()):
    conn = connect()
    try:
        return pd.read_sql_query(sql, conn, params=params)
    finally:
        conn.close()


def get_state(key, default=None):
    rows = query("SELECT value FROM system_state WHERE key=?", (key,))
    return json.loads(rows[0]["value"]) if rows else default


def set_state(key, value, conn=None):
    sql = "INSERT INTO system_state(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value"
    if conn is not None:
        conn.execute(sql, (key, json.dumps(value)))
    else:
        with tx() as c:
            c.execute(sql, (key, json.dumps(value)))


def count(table):
    return query(f"SELECT COUNT(*) AS n FROM {table}")[0]["n"]
