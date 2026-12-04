#!/usr/bin/env bash
# Local launch without Docker: ./run.sh   (needs Python 3.11 or 3.12)
set -euo pipefail
cd "$(dirname "$0")"
PY="${PYTHON:-$(command -v python3.11 || command -v python3.12 || command -v python3)}"
"$PY" -c 'import sys; v=sys.version_info; sys.exit(0 if (3,11)<=v[:2]<=(3,12) else "Python 3.11 or 3.12 required (found %d.%d). Set PYTHON=/path/to/python3.11" % v[:2])'
[ -d .venv ] || "$PY" -m venv .venv
.venv/bin/pip install -q -r requirements.txt
export DATA_PACK_DIR="${DATA_PACK_DIR:-$(cd .. && pwd)/Data_Pack}"
export PYTHONPATH=.
[ -d "$DATA_PACK_DIR/samples" ] || { echo "Data_Pack not found at $DATA_PACK_DIR (set DATA_PACK_DIR)"; exit 1; }
echo "Data_Pack: $DATA_PACK_DIR"
echo "Open http://localhost:${PORT:-8000}  (health: /health, metrics: /metrics, API docs: /docs)"
exec .venv/bin/uvicorn app.main:app --host 0.0.0.0 --port "${PORT:-8000}"
