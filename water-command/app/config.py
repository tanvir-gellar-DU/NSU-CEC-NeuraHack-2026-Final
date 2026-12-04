"""Runtime settings. Everything comes from environment variables; no secrets in code."""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

DATA_PACK_DIR = Path(os.getenv("DATA_PACK_DIR", str(ROOT.parent / "Data_Pack"))).resolve()
DB_PATH = Path(os.getenv("DB_PATH", str(ROOT / "var" / "water.db"))).resolve()
MODELS_DIR = Path(os.getenv("MODELS_DIR", str(ROOT / "models"))).resolve()
LOG_LEVEL = os.getenv("LOG_LEVEL", "INFO")
# Simulation clock: the data pack is set on the evening of 2025-12-01 (UTC).
# The platform clock = max(SIM_NOW_FLOOR, latest timestamp ingested) unless SIM_NOW is pinned.
SIM_NOW_FLOOR = os.getenv("SIM_NOW_FLOOR", "2025-12-01T18:00:00Z")
SIM_NOW = os.getenv("SIM_NOW")  # optional hard pin
HISTORY_DAYS = int(os.getenv("HISTORY_DAYS", "35"))
HISTORY_SEED = int(os.getenv("HISTORY_SEED", "20251201"))
ADMIN_TOKEN = os.getenv("ADMIN_TOKEN")  # optional; if set, fault/reset endpoints require X-Admin-Token

POLICY_VERSION = "fusion-policy-v1.2"
FALLBACK_VERSION = "fallback-rules-v1.0"
APP_VERSION = "1.0.0"

SCHEMAS_DIR = DATA_PACK_DIR / "schemas"
SAMPLES_DIR = DATA_PACK_DIR / "samples"
SCENARIOS_DIR = DATA_PACK_DIR / "scenarios"
