"""Human-owned case workflow with a strict state machine and an append-only audit trail.

No automation ever dispatches a crew: every assignment is an explicit human action, and items the fusion
layer marks review_required need an explicit review acknowledgement before assignment.
"""
import json
import logging
import uuid

from .. import db
from ..logging_setup import log_event
from ..observability import CASE_TRANSITIONS

log = logging.getLogger("cases")

STATES = ["open", "assigned", "acknowledged", "in_progress", "resolved", "escalated", "closed",
          "closed_false_positive"]
TERMINAL = {"closed", "closed_false_positive"}

# action -> (allowed from-states, to-state)
ACTIONS = {
    "assign": ({"open", "escalated", "assigned"}, "assigned"),
    "acknowledge": ({"assigned"}, "acknowledged"),
    "start": ({"acknowledged", "escalated"}, "in_progress"),
    "escalate": ({"open", "assigned", "acknowledged", "in_progress"}, "escalated"),
    "resolve": ({"in_progress", "acknowledged"}, "resolved"),
    "reopen": ({"resolved"}, "in_progress"),
    "close": ({"resolved"}, "closed"),
    "close_false_positive": ({"open", "assigned", "acknowledged", "in_progress", "escalated", "resolved"},
                             "closed_false_positive"),
    "note": (set(STATES) - TERMINAL, None),
}


class WorkflowError(Exception):
    def __init__(self, msg, code=409):
        super().__init__(msg)
        self.code = code


def audit(conn, case_id, wo_id, actor, actor_role, action, from_status, to_status, note=None, details=None):
    from ..ingest.loaders import sim_now
    conn.execute("""INSERT INTO audit_events(ts, sim_ts, case_id, wo_id, actor, actor_role, action, from_status,
                    to_status, note, details) VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                 (db.utcnow_iso(), sim_now().strftime("%Y-%m-%dT%H:%M:%SZ"), case_id, wo_id, actor, actor_role,
                  action, from_status, to_status, note, json.dumps(details or {}, ensure_ascii=False)))
    CASE_TRANSITIONS.labels(action).inc()
    log_event(log, "case_event", case_id=case_id, wo_id=wo_id, actor=actor, actor_role=actor_role, action=action,
              from_status=from_status, to_status=to_status)


def get_case(case_id):
    rows = db.query("SELECT * FROM cases WHERE case_id=?", (case_id,))
    if not rows:
        raise WorkflowError("case not found", 404)
    c = rows[0]
    c["review_required"] = bool(c["review_required"])
    c["audit"] = db.query("SELECT * FROM audit_events WHERE case_id=? OR (wo_id IS NOT NULL AND wo_id=?) ORDER BY id",
                          (case_id, c["wo_id"] or "__none__"))
    for a in c["audit"]:
        a["details"] = json.loads(a["details"] or "{}")
    return c


def list_cases(status=None, dma_id=None):
    sql, params = "SELECT * FROM cases WHERE 1=1", []
    if status:
        sql += " AND status=?"
        params.append(status)
    if dma_id:
        sql += " AND dma_id=?"
        params.append(dma_id)
    rows = db.query(sql + " ORDER BY COALESCE(priority_rank, 999), created_at", tuple(params))
    for r in rows:
        r["review_required"] = bool(r["review_required"])
    return rows


def open_case(queue_item, actor, actor_role, note=None):
    """Create a case from a queue item (human action). One active case per DMA."""
    dma_id = queue_item["dma_id"]
    active = db.query("SELECT case_id FROM cases WHERE dma_id=? AND status NOT IN ('closed','closed_false_positive')",
                      (dma_id,))
    if active:
        raise WorkflowError(f"active case {active[0]['case_id']} already exists for {dma_id}")
    wo = db.query("""SELECT wo_id FROM work_orders WHERE dma_id=? AND status NOT IN ('closed')
                     ORDER BY CASE type WHEN 'suspected_leak' THEN 0 ELSE 1 END, opened_at LIMIT 1""", (dma_id,))
    case_id = f"CASE-{dma_id.split('-', 1)[1]}-{uuid.uuid4().hex[:4].upper()}"
    now = db.utcnow_iso()
    with db.tx() as conn:
        conn.execute("""INSERT INTO cases(case_id, dma_id, title, status, owner, assignee_role, crew_id, next_step, wo_id,
                        priority_rank, priority_score, confidence, review_required, created_at, updated_at, created_by)
                        VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                     (case_id, dma_id, f"{queue_item.get('pattern_label', 'Unusual pattern')} – {queue_item['dma_name']}",
                      "open", None, None, None, queue_item.get("next_safe_step", {}).get("action"),
                      wo[0]["wo_id"] if wo else None, queue_item.get("rank"), queue_item.get("priority_score"),
                      queue_item.get("confidence"), int(bool(queue_item.get("review_required"))), now, now, actor))
        audit(conn, case_id, wo[0]["wo_id"] if wo else None, actor, actor_role, "open", None, "open", note,
              {"rank": queue_item.get("rank"), "priority_score": queue_item.get("priority_score"),
               "confidence": queue_item.get("confidence"), "review_required": queue_item.get("review_required"),
               "policy_version": queue_item.get("policy_version"), "rules_fired": queue_item.get("rules_fired")})
    return get_case(case_id)


def transition(case_id, action, actor, actor_role, note=None, owner=None, assignee_role=None, crew_id=None,
               next_step=None, review_ack=False, queue_item=None):
    if action not in ACTIONS:
        raise WorkflowError(f"unknown action '{action}'", 400)
    case = get_case(case_id)
    allowed, to_state = ACTIONS[action]
    if case["status"] not in allowed:
        raise WorkflowError(f"cannot '{action}' a case in status '{case['status']}' "
                            f"(allowed from: {sorted(allowed)})")
    if action == "assign":
        if not owner:
            raise WorkflowError("assign requires an owner (a named person)", 400)
        needs_review = bool(queue_item.get("review_required")) if queue_item else case["review_required"]
        if needs_review and not review_ack:
            raise WorkflowError("review_required: a coordinator must confirm they reviewed the evidence and caveats "
                                "(review_ack=true) before assigning. No auto-dispatch.", 409)
        if crew_id:
            crew = db.query("SELECT * FROM crews WHERE crew_id=?", (crew_id,))
            if not crew:
                raise WorkflowError("unknown crew", 400)
            if crew[0]["status"] != "available":
                raise WorkflowError(f"crew {crew_id} is {crew[0]['status']}", 409)
            load = db.query("""SELECT COUNT(*) n FROM cases WHERE crew_id=? AND status IN
                               ('assigned','acknowledged','in_progress') AND case_id<>?""", (crew_id, case_id))[0]["n"]
            if load >= (crew[0]["max_jobs_per_shift"] or 1):
                raise WorkflowError(f"crew {crew_id} is at capacity ({load}/{crew[0]['max_jobs_per_shift']})", 409)
            assignee_role = assignee_role or crew[0]["assignee_role"]
    if action in ("close_false_positive",) and not note:
        raise WorkflowError("closing as false positive requires an analyst note", 400)
    new_status = to_state or case["status"]
    fields = {"status": new_status, "updated_at": db.utcnow_iso()}
    if owner:
        fields["owner"] = owner
    if assignee_role:
        fields["assignee_role"] = assignee_role
    if crew_id:
        fields["crew_id"] = crew_id
    if next_step:
        fields["next_step"] = next_step
    with db.tx() as conn:
        conn.execute(f"UPDATE cases SET {', '.join(f'{k}=?' for k in fields)} WHERE case_id=?",
                     (*fields.values(), case_id))
        audit(conn, case_id, case["wo_id"], actor, actor_role, action, case["status"], new_status, note,
              {k: v for k, v in {"owner": owner, "assignee_role": assignee_role, "crew_id": crew_id,
                                 "next_step": next_step, "review_ack": review_ack or None}.items() if v})
    return get_case(case_id)


def sync_cases_with_work_order(wo_id, wo, actor):
    """When a linked work order is closed (e.g. Scenario E), resolve then close linked cases, keeping the owner."""
    cases = db.query("SELECT * FROM cases WHERE wo_id=? AND status NOT IN ('closed','closed_false_positive')", (wo_id,))
    synced = []
    for c in cases:
        if wo["status"] != "closed":
            continue
        with db.tx() as conn:
            note = f"Linked {wo_id} closed ({wo.get('resolution_code')}): {wo.get('notes') or ''}".strip()
            frm = c["status"]
            if frm != "resolved":
                conn.execute("UPDATE cases SET status='resolved', updated_at=? WHERE case_id=?", (db.utcnow_iso(), c["case_id"]))
                audit(conn, c["case_id"], wo_id, actor, "system", "resolve", frm, "resolved", note,
                      {"closed_at": wo.get("closed_at"), "resolution_code": wo.get("resolution_code"),
                       "owner_preserved": c["owner"]})
            conn.execute("UPDATE cases SET status='closed', updated_at=? WHERE case_id=?", (db.utcnow_iso(), c["case_id"]))
            audit(conn, c["case_id"], wo_id, actor, "system", "close", "resolved", "closed",
                  "Closed from work-order system of record; metrics will be re-checked on next observation.",
                  {"owner_preserved": c["owner"]})
        synced.append(c["case_id"])
    return synced


def audit_rows():
    return db.query("SELECT * FROM audit_events ORDER BY id")
