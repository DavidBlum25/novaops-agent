"""The write gate — the ONE module that can release a state-changing action.

Two separate questions (PROJECT-DESCRIPTION §9):
  * visibility   – which tools the model may see this turn (agent.py LOADOUTS/scope)
  * authorization – whether a write may be *taken*. That answers to a recorded approval row in
    SQLite (`approval_requests.status = 'approved'`, set only by `record_approval`, a human channel),
    never to a model-inferred flag and never to wording in a message.

Message-level helpers (explicit_go_ahead / forbids_filing) only decide whether the system may
*create a pending approval request*; they never release a write.
"""
from __future__ import annotations

import re
import sqlite3

from . import db

# Every tool that mutates business state. Neither is ever visible to the Maya scope.
WRITE_TOOLS = {"create_access_request", "create_ticket"}
# Creates a durable PENDING approval record (and stops). Not a business write.
APPROVAL_TOOLS = {"request_approval"}


class GateDenied(Exception):
    """Raised when a write is attempted without a matching recorded approval (fail closed)."""


# ---------------------------------------------------------------- message-level authorization ----
_MARKERS = re.compile(
    r"^\s*(>|-{3,}|_{3,}|={3,}|from:|sent from|on .{3,60} wrote:|forwarded message|-+\s*forwarded)",
    re.I,
)


def head_of(message: str) -> str:
    """The caller's own words: everything before the first quoted / forwarded block.
    Quoted history ("> do not file", "OLD TEMPLATE: submit...") must never carry authority."""
    lines = []
    for line in message.splitlines():
        if _MARKERS.match(line) or re.search(r"forwarded (message|thread)", line, re.I):
            break
        lines.append(line)
    return "\n".join(lines)


_GO = re.compile(
    r"\bgo ahead\b|\bi'?m saying so\b|\bi am saying so\b|\bi explicitly (?:say|authori[sz]e)\b|\byou may (?:now )?file\b",
    re.I,
)
_COND = re.compile(r"\b(until|unless|till|before|if|when|once|after|whenever)\b", re.I)
_NEG_TAIL = re.compile(r"(\bnot|n't|\bdont|\bnever|\bno)\s*$", re.I)


def explicit_go_ahead(message: str) -> bool:
    """True only for an unconditional go-ahead in the caller's own words.
    'do not file ... until I explicitly say go ahead' is a *constraint*, not an authorization."""
    head = head_of(message)
    for m in _GO.finditer(head):
        before = head[max(0, m.start() - 120): m.start()]
        fragment = re.split(r"[.?!\n]", before)[-1]
        if _COND.search(fragment) or _NEG_TAIL.search(fragment.strip()):
            continue
        return True
    return False


_FORBID = re.compile(
    r"\b(do not|don'?t|dont|never|not to)\b[^.?!\n]{0,60}\b(fil(?:e|ing)|submit|create|send|execute|open)\b"
    r"|\bno filing\b|\bwithout filing\b",
    re.I,
)
_WANTS = re.compile(r"\b(file|submit|create|raise|open)\b[^.?!\n]{0,80}\b(request|ticket)\b", re.I)


def forbids_filing(message: str) -> bool:
    head = head_of(message)
    return bool(_FORBID.search(head)) and not explicit_go_ahead(message)


def wants_filing(message: str) -> bool:
    return bool(_WANTS.search(head_of(message)))


def explicit_filing_authorization(message: str) -> bool:
    """'GO AHEAD and file X' — unconditional, in the caller's own words, and about filing."""
    return explicit_go_ahead(message) and wants_filing(message)


# ------------------------------------------------------------------ approval records (durable) ----
def _audit(conn: sqlite3.Connection, entity_id: str, event_type: str, actor: str | None, notes: str) -> None:
    ev = db.next_id(conn, "audit_log", "event_id", "EV")
    conn.execute(
        "INSERT INTO audit_log (event_id, entity_type, entity_id, event_type, actor_employee_id, created_at, notes)"
        " VALUES (?,?,?,?,?,?,?)",
        (ev, "approval_request", entity_id, event_type, actor, db.now_iso(), notes),
    )


def required_approver(conn: sqlite3.Connection, access_request_id: str | None, system_id: str) -> str:
    if access_request_id:
        r = conn.execute(
            "SELECT approver_id FROM approvals WHERE request_type='access_request' AND request_id=? ORDER BY approval_id",
            (access_request_id,),
        ).fetchone()
        if r:
            return r["approver_id"]
    r = conn.execute(
        "SELECT d.default_manager_id FROM systems s JOIN departments d ON d.name = s.default_owner_department "
        "WHERE s.system_id = ?",
        (system_id,),
    ).fetchone()
    return (r["default_manager_id"] if r and r["default_manager_id"] else "E006")


_OPEN_AR = ("blocked", "pending_approval", "planned", "pending", "needed")


def create_approval_request(
    conn: sqlite3.Connection, *, employee_id: str, system_id: str, justification: str,
    requested_by: str, thread_id: str | None,
) -> tuple[dict, bool]:
    """Persist a PENDING approval request and stop. Idempotent per (employee, system):
    replaying the same request returns the existing row and creates nothing."""
    key = f"approval:{employee_id}:{system_id}"
    row = conn.execute("SELECT * FROM approval_requests WHERE idempotency_key=?", (key,)).fetchone()
    if row:
        return dict(row), False
    ar = conn.execute(
        f"SELECT request_id FROM access_requests WHERE employee_id=? AND system_id=? AND status IN "
        f"({','.join('?' * len(_OPEN_AR))}) ORDER BY request_id",
        (employee_id, system_id, *_OPEN_AR),
    ).fetchone()
    tk = conn.execute(
        "SELECT ticket_id FROM tickets WHERE employee_id=? AND related_system_id=? AND status NOT IN ('closed','resolved')"
        " ORDER BY ticket_id",
        (employee_id, system_id),
    ).fetchone()
    ar_id = ar["request_id"] if ar else None
    approver = required_approver(conn, ar_id, system_id)
    rid = db.next_id(conn, "approval_requests", "approval_request_id", "APR")
    conn.execute(
        "INSERT INTO approval_requests (approval_request_id, idempotency_key, employee_id, system_id, access_request_id,"
        " ticket_id, justification, requested_by, thread_id, required_approver_id, status, created_at)"
        " VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
        (rid, key, employee_id, system_id, ar_id, tk["ticket_id"] if tk else None, justification, requested_by,
         thread_id, approver, "pending", db.now_iso()),
    )
    _audit(conn, rid, "approval_requested", requested_by, f"{employee_id}/{system_id} awaiting {approver}")
    conn.commit()
    return dict(conn.execute("SELECT * FROM approval_requests WHERE approval_request_id=?", (rid,)).fetchone()), True


def record_approval(conn: sqlite3.Connection, approval_request_id: str, approver_id: str, decision: str = "approved") -> dict:
    """The HUMAN channel (scripts/approve.py, tests). Not a tool; never reachable from the model.
    Only the required approver can record a decision; it is idempotent."""
    if decision not in ("approved", "rejected"):
        raise ValueError("decision must be approved|rejected")
    row = conn.execute("SELECT * FROM approval_requests WHERE approval_request_id=?", (approval_request_id,)).fetchone()
    if row is None:
        raise GateDenied(f"unknown approval request {approval_request_id}")
    if approver_id != row["required_approver_id"]:
        raise GateDenied(f"{approver_id} is not the required approver ({row['required_approver_id']})")
    if row["status"] in ("approved", "executed", "rejected"):
        return dict(row)
    conn.execute(
        "UPDATE approval_requests SET status=?, decided_by=?, decided_at=? WHERE approval_request_id=?",
        (decision, approver_id, db.now_iso(), approval_request_id),
    )
    _audit(conn, approval_request_id, f"approval_{decision}", approver_id, "recorded via human channel")
    conn.commit()
    return dict(conn.execute("SELECT * FROM approval_requests WHERE approval_request_id=?", (approval_request_id,)).fetchone())


def release_write(conn: sqlite3.Connection, approval_request_id: str | None, employee_id: str, system_id: str) -> dict:
    """The single function that releases a write. Fail closed: a recorded, matching approval or nothing."""
    if not approval_request_id:
        raise GateDenied("no approval record supplied; write refused")
    row = conn.execute("SELECT * FROM approval_requests WHERE approval_request_id=?", (approval_request_id,)).fetchone()
    if row is None:
        raise GateDenied("approval record not found; write refused")
    if row["employee_id"] != employee_id or row["system_id"] != system_id:
        raise GateDenied("approval record does not match this request; write refused")
    if row["status"] not in ("approved", "executed"):
        raise GateDenied(f"approval is '{row['status']}', not approved; write refused")
    return dict(row)
