"""Schema-driven validation using the JSON schemas shipped in Data_Pack/schemas.

CSV rows arrive as strings. We coerce them using the schema's declared types, then validate with
jsonschema (draft 2020-12), then apply referential / timestamp checks the schema cannot express.
Every failure returns a machine-readable reason code so it can be logged and counted.
"""
import json
from datetime import datetime, timezone
from functools import lru_cache

from jsonschema import Draft202012Validator

from .. import config

TS_FIELDS = {"ts", "opened_at", "ts_start", "ts_end", "shift_start", "shift_end", "closed_at", "last_live_at"}
NULL_TOKENS = {"", "null", "NULL", "None", "none", "NaN", "nan"}


@lru_cache(maxsize=None)
def schema(entity):
    with open(config.SCHEMAS_DIR / f"{entity}.schema.json", encoding="utf-8") as fh:
        return json.load(fh)


@lru_cache(maxsize=None)
def validator(entity):
    return Draft202012Validator(schema(entity))


def parse_ts(value):
    """Parse an ISO-8601 UTC timestamp; return normalized '...Z' string or raise ValueError."""
    if not isinstance(value, str) or "T" not in value:
        raise ValueError("not an ISO timestamp")
    dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        raise ValueError("timestamp lacks timezone")
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _types(prop):
    t = prop.get("type")
    if t is None and "enum" in prop:
        return ["enum"]
    return t if isinstance(t, list) else [t]


def coerce(entity, raw):
    """Coerce a CSV/JSON row into schema types. Returns (record, error_reason)."""
    props = schema(entity).get("properties", {})
    out = {}
    for key, value in raw.items():
        if key is None:
            return None, "malformed_row:extra_columns"
        key = key.strip()
        if key not in props:
            out[key] = value  # unknown columns are kept for the caller to decide (e.g. notes)
            continue
        types = _types(props[key])
        if isinstance(value, str):
            value = value.strip()
            if value in NULL_TOKENS:
                value = None
        if value is None:
            if "null" in types:
                out[key] = None
            continue  # absent optional / missing required -> schema will catch required
        if "array" in types:
            if isinstance(value, str):
                value = [v.strip() for v in value.split("|") if v.strip()]
            out[key] = value
        elif "integer" in types and not isinstance(value, int):
            try:
                f = float(value)
                if not f.is_integer():
                    return None, f"type_error:{key}"
                out[key] = int(f)
            except (TypeError, ValueError):
                return None, f"type_error:{key}"
        elif "number" in types and not isinstance(value, (int, float)):
            try:
                out[key] = float(value)
            except (TypeError, ValueError):
                return None, f"type_error:{key}"
        else:
            out[key] = value
    return out, None


def validate(entity, raw, known_dmas=None):
    """Full validation. Returns (record, None) or (None, reason)."""
    rec, err = coerce(entity, raw)
    if err:
        return None, err
    errors = sorted(validator(entity).iter_errors(rec), key=lambda e: list(e.path))
    if errors:
        e = errors[0]
        field = e.path[0] if e.path else (e.message.split("'")[1] if "'" in e.message else "?")
        if e.validator == "required":
            return None, f"missing_required:{field}"
        if e.validator == "enum":
            return None, f"invalid_enum:{field}"
        if e.validator == "minimum":
            return None, f"out_of_range:{field}"
        if e.validator == "pattern":
            return None, f"invalid_format:{field}"
        return None, f"schema_violation:{field}:{e.validator}"
    for f in TS_FIELDS:
        if rec.get(f) is not None:
            try:
                rec[f] = parse_ts(rec[f])
            except (ValueError, TypeError):
                return None, f"invalid_timestamp:{f}"
    if known_dmas is not None and entity != "dma_master" and "dma_id" in rec and rec["dma_id"] is not None:
        if rec["dma_id"] not in known_dmas:
            return None, "unknown_dma"
    # physics sanity (metrics): night flow must stay below mean hourly inflow
    if entity == "dma_metrics" and rec.get("inflow_kl") is not None:
        if rec["night_flow_kl_h"] >= rec["inflow_kl"] / 24.0 * 1.5:
            return None, "implausible:night_flow_exceeds_inflow"
    return rec, None
