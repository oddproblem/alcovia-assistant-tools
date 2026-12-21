"""Who may see what. Every permission rule in the service lives here and in the
caller_scope view (app/schema.py), which decides which students a caller has.

Tools call resolve_caller() first and require_student() before touching a
student's data. Fields are filtered by role in the serializers below.
"""
from dataclasses import dataclass

from .db import Tx, norm_id
from .errors import ToolError

ROLES = ("teen", "parent", "coach")


@dataclass(frozen=True)
class Caller:
    id: str
    role: str
    student_ids: frozenset  # the students this caller may see and act for


def resolve_caller(tx: Tx, caller_id, role) -> Caller:
    if not isinstance(caller_id, str) or not caller_id.strip():
        raise ToolError("invalid_request", "caller_id is required.")
    if role not in ROLES:
        raise ToolError("invalid_request", "role must be one of: teen, parent, coach.")
    cid = norm_id(caller_id)
    if not tx.user_exists(cid, role):
        # Unknown id, or an id that doesn't belong to the claimed role (e.g. P001 as coach).
        raise ToolError("forbidden", f"{caller_id} is not a known {role}.")
    return Caller(cid, role, tx.scope(cid, role))


def require_student(tx: Tx, caller: Caller, student_id) -> dict:
    """Return the student if the caller may act for them; otherwise refuse."""
    if student_id is None:
        if len(caller.student_ids) == 1:
            return tx.student(next(iter(caller.student_ids)))
        options = ", ".join(f"{s} ({tx.student(s)['name']})" for s in sorted(caller.student_ids))
        raise ToolError("needs_clarification",
                        f"Which student? Ask the user to choose one of: {options or 'none'}.")
    sid = norm_id(student_id)
    student = tx.student(sid)
    if student is None:
        raise ToolError("not_found", f"No student with id {student_id}.")
    if sid not in caller.student_ids:
        raise ToolError("forbidden", "This caller is not allowed to see or act for that student.")
    return student


def can_see_internal(caller: Caller) -> bool:
    """Internal session notes and internal FAQs are for coaches only."""
    return caller.role == "coach"


def can_escalate(caller: Caller) -> bool:
    """Escalations go to the student's coach, so a coach doesn't escalate to themselves."""
    return caller.role in ("teen", "parent")


# ---------- serializers: the only place records become output ----------

def student_out(s: dict) -> dict:
    # Phone numbers and emails are never loaded into the database.
    return {k: s[k] for k in ("student_id", "name", "grade", "coach_id", "status")}


def session_out(tx: Tx, caller: Caller, s: dict) -> dict:
    status = s["status"]
    if status == "scheduled" and s["start"] <= tx.now:
        # In the past but never updated (e.g. S006). Don't present it as scheduled.
        status = "unconfirmed"
    out = {
        "session_id": s["session_id"],
        "student_id": s["student_id"],
        "type": s["type"],
        "mentor_name": s["mentor_name"],
        "start": s["start"].astimezone(tx.now.tzinfo).isoformat(timespec="seconds"),
        "duration_min": s["duration_min"],
        "status": status,
        "summary": s["summary_for_family"],
    }
    if can_see_internal(caller):
        out["internal_note"] = s["internal_note"]
    return out
