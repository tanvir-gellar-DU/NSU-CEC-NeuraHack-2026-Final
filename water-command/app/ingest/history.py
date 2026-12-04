"""Synthetic baseline history generator (clearly labelled: is_generated=1, source='synthetic_v1').

For every DMA we generate HISTORY_DAYS daily rows *before* its first real row. Values are anchored to
that first real row so each DMA keeps its own scale (the pack says: measure change vs the DMA's own
baseline). Model:
  consumption  = c0 * weekday_factor * (1 + N(0, 1.2%))
  apparent loss= l0 * (1 + N(0, 8%))           (small and steady when nothing is wrong)
  inflow       = consumption + apparent loss
  night flow   = nf0 * (1 + N(0, 2.5%))         (kept < inflow/24)
A monthly billing-batch artifact is placed on the same day-of-month as observed real artifacts so the
temporal role must learn to ignore it (flag billing_batch, metered up, inflow flat -> negative loss).
Original rows are never modified.
"""
from datetime import datetime, timedelta, timezone

import numpy as np

from .. import config, db

# Friday is the Bangladesh weekend day (lower daytime consumption), Saturday partially.
WEEKDAY_FACTOR = {0: 1.0, 1: 1.0, 2: 1.005, 3: 1.01, 4: 0.97, 5: 0.985, 6: 1.0}
# Billing artifacts that recur monthly (day before the real artifact's date, one month earlier).
BILLING_DAYS = {"DMA-DHN-003": "2025-10-31", "DMA-JTR-002": "2025-11-02"}


def generate(conn, days=None, seed=None):
    days = days or config.HISTORY_DAYS
    rng = np.random.default_rng(seed or config.HISTORY_SEED)
    firsts = conn.execute(
        """SELECT m.dma_id, m.ts, m.metered_consumption_kl, m.night_flow_kl_h, m.inflow_kl
           FROM metrics m JOIN (SELECT dma_id, MIN(ts) ts FROM metrics WHERE is_generated=0 GROUP BY dma_id) f
           ON m.dma_id=f.dma_id AND m.ts=f.ts ORDER BY m.dma_id""").fetchall()
    now = db.utcnow_iso()
    rows = []
    for r in firsts:
        d0 = datetime.fromisoformat(r["ts"].replace("Z", "+00:00"))
        c0, nf0, i0 = r["metered_consumption_kl"], r["night_flow_kl_h"], r["inflow_kl"]
        l0 = max(i0 - c0, 0.01 * i0)
        for k in range(days, 0, -1):
            day = (d0 - timedelta(days=k)).astimezone(timezone.utc)
            ts = day.strftime("%Y-%m-%dT%H:%M:%SZ")
            c = c0 * WEEKDAY_FACTOR[day.weekday()] * (1 + rng.normal(0, 0.012))
            loss = l0 * (1 + rng.normal(0, 0.08))
            inflow = c + loss
            nf = min(nf0 * (1 + rng.normal(0, 0.025)), inflow / 24 * 0.9)
            flags = "ok"
            if BILLING_DAYS.get(r["dma_id"]) == day.strftime("%Y-%m-%d"):
                c = c * 1.33  # billing batch posts extra consumption; inflow unchanged
                flags = "billing_batch"
            rows.append((r["dma_id"], ts, ts, round(c, 1), round(nf, 2), round(inflow, 1), flags, None, 1,
                         "synthetic_v1", now))
    conn.executemany(
        """INSERT OR IGNORE INTO metrics(dma_id, ts, observed_ts, metered_consumption_kl, night_flow_kl_h,
           inflow_kl, data_quality_flags, ground_truth_tag, is_generated, source, ingested_at)
           VALUES (?,?,?,?,?,?,?,?,?,?,?)""", rows)
    return len(rows)
