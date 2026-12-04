"""Offline validation of R1 against ground_truth_tag (validation only – never used by ranking).

For every real metric row carrying a ground_truth_tag (plus untagged real rows as negatives), R1 is re-run
using ONLY data up to and including that row (no look-ahead). Scenario overlays A and D and the holdout are
included. Prints a confusion table: expected class vs R1 label.

  PYTHONPATH=. python scripts/validate_ground_truth.py
"""
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("DB_PATH", str(Path(tempfile.mkdtemp()) / "gt.db"))
os.environ.setdefault("LOG_LEVEL", "ERROR")

from app.fusion import engine  # noqa: E402
from app.ingest import loaders  # noqa: E402
from app.roles import temporal  # noqa: E402

EXPECT = {"physical_leak_onset": {"physical_loss", "mixed_physical_loss_and_demand"},
          "billing_batch_artifact": {"billing_artifact"},
          "heat_demand_surge": {"demand_surge", "mixed_physical_loss_and_demand"},
          None: {"normal", "demand_surge", "unusual_pattern"}}
EXPECT["ok"] = EXPECT[None]  # holdout negative control is tagged literally "ok"


def main():
    loaders.load_baseline(reset=True)
    loaders.replay("A")
    loaders.replay("D")
    loaders.apply_holdout()
    ctx = engine.load_context()
    m = ctx["metrics"]
    real = m[(m["is_generated"] == 0) & m["metered_consumption_kl"].notna()].sort_values(["dma_id", "ts"])
    rows, ok = [], 0
    for _, r in real.iterrows():
        sub = dict(ctx)
        sub["metrics"] = m[(m["dma_id"] == r["dma_id"]) & (m["ts"] <= r["ts"])]
        sub["dma_ids"] = [r["dma_id"]]
        out = temporal.run(sub)[r["dma_id"]]
        tag = r["ground_truth_tag"] if isinstance(r["ground_truth_tag"], str) and r["ground_truth_tag"] else None
        hit = out.label in EXPECT.get(tag, set())
        ok += hit
        rows.append((r["dma_id"], r["ts"][:10], tag or "-", out.label, round(out.score, 2), "✔" if hit else "✘"))
    print(f"{'DMA':12} {'day':10} {'ground_truth_tag':24} {'R1 label':32} score  ok")
    for row in rows:
        print(f"{row[0]:12} {row[1]:10} {row[2]:24} {row[3]:32} {row[4]:5}  {row[5]}")
    print(f"\n{ok}/{len(rows)} rows classified as expected")


if __name__ == "__main__":
    main()
