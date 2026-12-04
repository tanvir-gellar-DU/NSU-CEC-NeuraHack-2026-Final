"""Shared types for intelligence roles."""
import math
from dataclasses import asdict, dataclass, field


@dataclass
class RoleOutput:
    role: str
    dma_id: str
    score: float            # 0..1 strength of this role's signal for "needs investigation"
    confidence: float       # 0..1 how much this role trusts its own score (data quality / coverage)
    status: str = "ok"      # ok | degraded | no_data | down
    version: str = ""
    label: str = ""         # short finding, e.g. 'physical_loss'
    evidence: list = field(default_factory=list)   # [{"field":..., "value":..., "text":...}]
    caveats: list = field(default_factory=list)
    data: dict = field(default_factory=dict)       # structured values used by fusion/explainer

    def to_dict(self):
        d = asdict(self)
        d["score"] = round(self.score, 3)
        d["confidence"] = round(self.confidence, 3)
        return d


def ev(field_name, value, text):
    """Evidence item bound to a stored field (explanations may only cite these)."""
    return {"field": field_name, "value": value, "text": text}


def clip(x, lo=0.0, hi=1.0):
    if x is None or (isinstance(x, float) and math.isnan(x)):
        return lo
    return max(lo, min(hi, x))


def haversine_m(lat1, lon1, lat2, lon2):
    r = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def fmt_ts(dt):
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ") if dt is not None else None


def jsonable(obj):
    """Recursively convert numpy/pandas scalars to plain Python; NaN/inf -> None; timestamps -> ISO strings."""
    import numpy as np
    import pandas as pd
    if isinstance(obj, dict):
        return {str(k): jsonable(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple, set)):
        return [jsonable(v) for v in obj]
    if isinstance(obj, (np.bool_, bool)):
        return bool(obj)
    if isinstance(obj, (np.integer,)):
        return int(obj)
    if isinstance(obj, (np.floating, float)):
        f = float(obj)
        return None if math.isnan(f) or math.isinf(f) else f
    if isinstance(obj, pd.Timestamp):
        return None if pd.isna(obj) else fmt_ts(obj)
    if obj is pd.NaT:
        return None
    return obj
