#!/usr/bin/env bash
# Usage: loadtest/run_loadtest.sh [BASE_URL] [USERS] [DURATION]
# Runs (1) normal fusion mode and (2) a degraded run with one role down, then writes results CSVs.
set -euo pipefail
cd "$(dirname "$0")/.."
BASE="${1:-http://localhost:8000}"; USERS="${2:-50}"; DUR="${3:-60s}"
LOCUST="${LOCUST:-.venv/bin/locust}"
mkdir -p loadtest/results
curl -sf -X POST -H 'Content-Type: application/json' "$BASE/api/admin/faults" -d '{}' >/dev/null
"$LOCUST" -f loadtest/locustfile.py --host "$BASE" --headless -u "$USERS" -r 10 -t "$DUR" \
  --csv loadtest/results/normal --only-summary
curl -sf -X POST -H 'Content-Type: application/json' "$BASE/api/admin/faults" -d '{"roles_down":["hydraulic"]}' >/dev/null
"$LOCUST" -f loadtest/locustfile.py --host "$BASE" --headless -u "$USERS" -r 10 -t "$DUR" \
  --csv loadtest/results/role_down --only-summary
curl -sf -X POST -H 'Content-Type: application/json' "$BASE/api/admin/faults" -d '{}' >/dev/null
.venv/bin/python loadtest/report.py loadtest/results/normal "Run 1 – normal fusion mode ($USERS users, $DUR)" \
  loadtest/results/role_down "Run 2 – degraded: hydraulic role down ($USERS users, $DUR)" > loadtest/results/summary.md
cat loadtest/results/summary.md
