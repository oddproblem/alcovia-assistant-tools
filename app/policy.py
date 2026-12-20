"""Rules for moving a session. Each rule comes from the FAQs or the data; see README."""
from datetime import date, datetime, time, timedelta

from .errors import ToolError
from .store import Store
from .timeutil import IST, to_ist_string

NOTICE = timedelta(hours=12)       # F017 (2026-09-01) replaces F002's 24 hours
MAX_RESCHEDULES_PER_MONTH = 3      # F017 (F002 said 2); every move counts
DAY_START = time(9, 0)             # assumption: no sessions before 9 AM IST
DAY_END = time(21, 0)              # assumption: sessions end by 9 PM IST
WORKSHOP = (time(11, 0), time(13, 0))  # F009: 2nd and 4th Saturday
MAX_AHEAD = timedelta(days=90)     # assumption: no moving a session months away


def in_winter_break(d: date) -> bool:
    """F016: no sessions from 30 December to 3 January."""
    return (d.month == 12 and d.day >= 30) or (d.month == 1 and d.day <= 3)


def is_workshop_saturday(d: date) -> bool:
    return d.weekday() == 5 and (d.day - 1) // 7 + 1 in (2, 4)


def overlaps(a_start, a_min, b_start, b_min) -> bool:
    return a_start < b_start + timedelta(minutes=b_min) and b_start < a_start + timedelta(minutes=a_min)


def parse_new_start(text: str) -> datetime:
    if "T" not in text and " " not in text.strip():
        raise ToolError("needs_clarification", "new_datetime has a date but no time. Ask the user what time.")
    try:
        dt = datetime.fromisoformat(text.strip().replace("Z", "+00:00"))
    except ValueError:
        raise ToolError("invalid_request",
                        "new_datetime must be ISO-8601 with a UTC offset, e.g. 2026-12-28T17:30:00+05:30.")
    if dt.tzinfo is None:
        raise ToolError("needs_clarification",
                        "new_datetime has no time zone. Confirm the time zone with the user "
                        "(students are in IST, +05:30) and send the offset.")
    return dt


def check_reschedule(store: Store, session: dict, student: dict, new_start: datetime):
    """Raise ToolError with the first rule the move breaks. Returns None if allowed."""
    now = store.now

    if session["status"] == "cancelled":
        raise ToolError("invalid_request", "This session was cancelled, so it can't be moved. "
                        "The coach can book a new one (escalate_to_coach).")
    if session["status"] != "scheduled" or session["start"] <= now:
        raise ToolError("invalid_request", "This session has already taken place, so it can't be moved.")
    if student["status"] != "active":
        raise ToolError("invalid_request", f"The student's programme is {student['status']}; "
                        "sessions can't be moved. Ask the coach.")
    if session["start"] - now < NOTICE:
        raise ToolError("invalid_request", "Sessions can only be moved with at least 12 hours' notice. "
                        "This one starts sooner; the coach can help (escalate_to_coach).")

    if new_start == session["start"]:
        raise ToolError("invalid_request", "The session is already at that time.")
    if new_start - now < NOTICE:
        raise ToolError("invalid_request", "The new time must be at least 12 hours from now.")
    if new_start - now > MAX_AHEAD:
        raise ToolError("invalid_request", "The new time must be within 90 days from now.")

    local = new_start.astimezone(IST)
    end = local + timedelta(minutes=session["duration_min"])
    if in_winter_break(local.date()):
        raise ToolError("invalid_request", "There are no sessions during the winter break (30 Dec to 3 Jan).")
    if local.time() < DAY_START or end.date() != local.date() or end.time() > DAY_END:
        raise ToolError("invalid_request", "Sessions must start at 9 AM IST or later and end by 9 PM IST.")
    if is_workshop_saturday(local.date()) and local.time() < WORKSHOP[1] and end.time() > WORKSHOP[0]:
        raise ToolError("invalid_request", "That time clashes with the Saturday workshop (11 AM to 1 PM IST).")

    for other in store.sessions.values():
        if other["session_id"] == session["session_id"] or other["status"] != "scheduled":
            continue
        if not overlaps(new_start, session["duration_min"], other["start"], other["duration_min"]):
            continue
        if other["student_id"] == session["student_id"]:
            raise ToolError("invalid_request", "The student already has another session at that time "
                            f"({to_ist_string(other['start'])}).")
        if other["mentor_id"] == session["mentor_id"]:
            # Don't say whose session it is: that would leak another student's schedule.
            raise ToolError("invalid_request", "The mentor is not free at that time. Try another time.")

    month = now.astimezone(IST).strftime("%Y-%m")
    if store.reschedules[(session["student_id"], month)] >= MAX_RESCHEDULES_PER_MONTH:
        raise ToolError("invalid_request", "This student has already rescheduled 3 times this month, "
                        "which is the limit. The coach can help (escalate_to_coach).")
