"""Who may see what. Every permission rule in the service lives in this file.

Tools call resolve_caller() first and require_student() before touching a
student's data. Fields are filtered by role in the serializers below.
"""
from dataclasses import dataclass

from .errors import ToolError
from .store import Store, norm_id

ROLES = ("teen", "parent", "coach")


@dataclass(frozen=True)
class Caller:
    id: str
    role: str
    student_ids: frozenset  # the students this caller may see and act for


def resolve_caller(store: Store, caller_id, role) -> Caller:
    if not isinstance(caller_id, str) or not caller_id.strip():
        raise ToolError("invalid_request", "caller_id is required.")
    if role not in ROLES:
        raise ToolError("invalid_request", "role must be one of: teen, parent, coach.")
    cid = norm_id(caller_id)

    if role == "teen" and cid in store.students:
        scope = {cid}
    elif role == "parent" and cid in store.parents:
        # A link counts only if both files agree.
        scope = {s for s in store.parents[cid]["student_ids"]
                 if s in store.students and cid in store.students[s]["parent_ids"]}
    elif role == "coach" and cid in store.coaches:
        scope = {s for s in store.coaches[cid]["student_ids"]
                 if s in store.students and store.students[s]["coach_id"] == cid}
    else:
        # Unknown id, or an id that doesn't belong to the claimed role (e.g. P001 as coach).
        raise ToolError("forbidden", f"{caller_id} is not a known {role}.")
    return Caller(cid, role, frozenset(scope))


def require_student(store: Store, caller: Caller, student_id) -> dict:
    """Return the student if the caller may act for them; otherwise refuse."""
    if student_id is None:
        if len(caller.student_ids) == 1:
            return store.students[next(iter(caller.student_ids))]
        options = ", ".join(f"{s} ({store.students[s]['name']})" for s in sorted(caller.student_ids))
        raise ToolError("needs_clarification",
                        f"Which student? Ask the user to choose one of: {options or 'none'}.")
    sid = norm_id(student_id)
    if sid not in store.students:
        raise ToolError("not_found", f"No student with id {student_id}.")
    if sid not in caller.student_ids:
        raise ToolError("forbidden", "This caller is not allowed to see or act for that student.")
    return store.students[sid]


def can_see_internal(caller: Caller) -> bool:
    """Internal session notes and internal FAQs are for coaches only."""
    return caller.role == "coach"


def can_escalate(caller: Caller) -> bool:
    """Escalations go to the student's coach, so a coach doesn't escalate to themselves."""
    return caller.role in ("teen", "parent")


def faq_visible(caller: Caller, faq: dict) -> bool:
    return faq.get("audience", "all") == "all" or can_see_internal(caller)


# ---------- serializers: the only place records become output ----------

def student_out(s: dict) -> dict:
    # Phone numbers and emails are never returned to anyone.
    return {k: s[k] for k in ("student_id", "name", "grade", "coach_id", "status")}


def session_out(store: Store, caller: Caller, s: dict) -> dict:
    status = s["status"]
    if status == "scheduled" and s["start"] <= store.now:
        # In the past but never updated (e.g. S006). Don't present it as scheduled.
        status = "unconfirmed"
    out = {
        "session_id": s["session_id"],
        "student_id": s["student_id"],
        "type": s["type"],
        "mentor_name": s["mentor_name"],
        "start": s["start"].astimezone(store.now.tzinfo).isoformat(timespec="seconds"),
        "duration_min": s["duration_min"],
        "status": status,
        "summary": s["summary_for_family"],
    }
    if can_see_internal(caller):
        out["internal_note"] = s["internal_note"]
    return out
