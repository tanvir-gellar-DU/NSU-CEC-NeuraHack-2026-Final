"""Synthetic-episode benchmark for R1 (temporal role): detection rate by leak size, false alarms on
billing artifacts / demand surges / normal days. Episodes are injected into each DMA's generated baseline
in memory (the database is untouched).

  PYTHONPATH=. python scripts/eval_synthetic_episodes.py [--n 300] [--seed 7]
"""
import argparse
import os
import sys
import tempfile
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("DB_PATH", str(Path(tempfile.mkdtemp()) / "eval.db"))
os.environ.setdefault("LOG_LEVEL", "ERROR")

from app.fusion import engine  # noqa: E402
from app.ingest import loaders  # noqa: E402
from app.roles import temporal  # noqa: E402

PHYS = {"physical_loss", "mixed_physical_loss_and_demand"}


def inject(base, kind, rng, size=None):
    """Append 4 episode days after the clean history. Returns (df, label)."""
    last = base.iloc[-1]
    rows = []
    ts0 = pd.to_datetime(last["ts"], utc=True)
    c0, nf0, i0 = base["metered_consumption_kl"].median(), base["night_flow_kl_h"].median(), base["inflow_kl"].median()
    for k in range(1, 5):
        ramp = k / 4
        c = c0 * (1 + rng.normal(0, 0.012))
        nf = nf0 * (1 + rng.normal(0, 0.025))
        loss = (i0 - c0) * (1 + rng.normal(0, 0.08))
        flags = "ok"
        if kind == "leak":            # physical loss: night flow and apparent loss rise together
            extra_nf = nf0 * size * ramp
            nf += extra_nf
            loss += extra_nf * 24
        elif kind == "surge":         # heat demand: consumption and inflow rise, night flow flat
            c *= 1 + 0.10 * ramp
        inflow = c + loss
        if kind == "billing" and k == 4:  # billing batch: metered up, inflow unchanged
            c *= 1.30
            flags = "billing_batch"
        rows.append({"dma_id": last["dma_id"], "ts": (ts0 + pd.Timedelta(days=k)).strftime("%Y-%m-%dT%H:%M:%SZ"),
                     "observed_ts": None, "metered_consumption_kl": round(c, 1), "night_flow_kl_h": round(nf, 2),
                     "inflow_kl": round(inflow, 1), "data_quality_flags": flags, "ground_truth_tag": None,
                     "is_generated": 1, "source": "eval"})
    df = pd.concat([base, pd.DataFrame(rows)], ignore_index=True)
    return df, pd.to_datetime(rows[-1]["ts"], utc=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=300)
    ap.add_argument("--seed", type=int, default=7)
    a = ap.parse_args()
    rng = np.random.default_rng(a.seed)
    loaders.load_baseline(reset=True)
    m = engine.load_context()["metrics"]
    gen = {d: g[g["is_generated"] == 1].sort_values("ts") for d, g in m.groupby("dma_id")}
    kinds = ["leak", "billing", "surge", "normal"]
    sizes = [0.05, 0.10, 0.15, 0.25]
    res = []
    for i in range(a.n):
        dma = rng.choice(sorted(gen))
        kind = kinds[i % 4]
        size = sizes[(i // 4) % 4] if kind == "leak" else None
        base = gen[dma][gen[dma]["data_quality_flags"] == "ok"].tail(31)
        df, last_ts = inject(base, kind, rng, size)
        ctx = {"metrics": df, "now": last_ts + pd.Timedelta(hours=6), "dma_ids": [dma]}
        out = temporal.run(ctx)[dma]
        res.append({"kind": kind, "size": size, "label": out.label, "flagged": out.label in PHYS})
    r = pd.DataFrame(res)
    print("Leak detection rate by night-flow uplift (4-day ramp):")
    print(r[r.kind == "leak"].groupby("size")["flagged"].agg(["mean", "count"]).rename(
        columns={"mean": "detected"}).to_string())
    print("\nFalse 'physical loss' rate on negatives:")
    print(r[r.kind != "leak"].groupby("kind")["flagged"].agg(["mean", "count"]).rename(
        columns={"mean": "false_alarm"}).to_string())
    print("\nLabels assigned to billing / surge episodes:")
    print(r[r.kind.isin(["billing", "surge"])].groupby(["kind", "label"]).size().to_string())


if __name__ == "__main__":
    main()
