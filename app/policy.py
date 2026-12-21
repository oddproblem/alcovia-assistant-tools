"""Rules for moving a session. The numbers are in config/policy.json.

Sources: notice and monthly limit F017, winter break F016, workshop F009.
Day hours and the 90-day limit are assumptions (see README).
The config is read at start-up, so restart the service after changing it.
"""
import json
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from pathlib import Path

from .db import Tx
from .errors import ToolError
from .timeutil import IST, to_ist_string


@dataclass(frozen=True)
class Rules:
    notice_hours: int
    max_per_month: int
    day_start: time
    day_end: time
    max_days_ahead: int
    break_from: tuple  # (month, day)
    break_to: tuple
    workshop_saturdays: tuple
    workshop_from: time
    workshop_to: time
    confirmation_minutes: int


def _clock(t: time) -> str:
    return f"{t.hour % 12 or 12}{f':{t.minute:02d}' if t.minute else ''} {'AM' if t.hour < 12 else 'PM'}"


def _day(md: tuple) -> str:
    return f"{md[1]} {date(2000, md[0], 1):%b}"


def load_rules(path) -> Rules:
    """Fails at start-up on a missing or malformed value, not in the middle of a request."""
    c = json.loads(Path(path).read_text(encoding="utf-8"))

    def month_day(text):
        return tuple(int(p) for p in text.split("-"))

    return Rules(
        int(c["notice_hours"]), int(c["max_reschedules_per_month"]),
        time.fromisoformat(c["day_start"]), time.fromisoformat(c["day_end"]), int(c["max_days_ahead"]),
        month_day(c["winter_break"]["from"]), month_day(c["winter_break"]["to"]),
        tuple(c["workshop"]["saturdays_of_month"]),
        time.fromisoformat(c["workshop"]["from"]), time.fromisoformat(c["workshop"]["to"]),
        int(c["confirmation_minutes"]))


def describe(rules: Rules) -> str:
    """The rule sentence in the tool description, so it can't drift from the config."""
    ordinals = {1: "1st", 2: "2nd", 3: "3rd", 4: "4th", 5: "5th"}
    saturdays = " and ".join(ordinals[n] for n in rules.workshop_saturdays)
    return (
        f"Rules (refused with invalid_request and the reason): the session must be scheduled and in the future, "
        f"at least {rules.notice_hours} hours away; the new time must be {rules.notice_hours} hours to "
        f"{rules.max_days_ahead} days from now, start at {_clock(rules.day_start)} IST or later and end by "
        f"{_clock(rules.day_end)} IST, not fall in the winter break ({_day(rules.break_from)} to "
        f"{_day(rules.break_to)}) or the Saturday workshop ({saturdays} Saturday, {_clock(rules.workshop_from)} "
        f"to {_clock(rules.workshop_to)}), and not clash with the student's or mentor's other sessions; a student "
        f"can move at most {rules.max_per_month} sessions a month.")


def in_winter_break(rules: Rules, d: date) -> bool:
    md, start, end = (d.month, d.day), rules.break_from, rules.break_to
    return start <= md <= end if start <= end else md >= start or md <= end


def is_workshop_saturday(rules: Rules, d: date) -> bool:
    return d.weekday() == 5 and (d.day - 1) // 7 + 1 in rules.workshop_saturdays


def overlaps(a_start, a_min, b_start, b_min) -> bool:
    return a_start < b_start + timedelta(minutes=b_min) and b_start < a_start + timedelta(minutes=a_min)


def parse_new_start(text: str) -> datetime:
    if "T" not in text and " " not in text.strip():
        raise ToolError("needs_clarification", "new_datetime has a date but no time. Ask the user what time.")
    try:
        dt = datetime.fromisoformat(text.strip().replace("Z", "+00:00"))
    except ValueError:
        raise ToolError("invalid_request",
                        "new_datetime must be ISO-8601 with a UTC offset, e.g. 2026-12-28T17:30:00+05:30.") from None
    if dt.tzinfo is None:
        raise ToolError("needs_clarification",
                        "new_datetime has no time zone. Confirm the time zone with the user "
                        "(students are in IST, +05:30) and send the offset.")
    return dt


def check_reschedule(rules: Rules, tx: Tx, session: dict, student: dict, new_start: datetime):
    """Raise ToolError with the first rule the move breaks. Returns None if allowed."""
    now = tx.now
    notice = timedelta(hours=rules.notice_hours)

    if session["status"] == "cancelled":
        raise ToolError("invalid_request", "This session was cancelled, so it can't be moved. "
                        "The coach can book a new one (escalate_to_coach).")
    if session["status"] != "scheduled" or session["start"] <= now:
        raise ToolError("invalid_request", "This session has already taken place, so it can't be moved.")
    if student["status"] != "active":
        raise ToolError("invalid_request", f"The student's programme is {student['status']}; "
                        "sessions can't be moved. Ask the coach.")
    if session["start"] - now < notice:
        raise ToolError("invalid_request",
                        f"Sessions can only be moved with at least {rules.notice_hours} hours' notice. "
                        "This one starts sooner; the coach can help (escalate_to_coach).")

    if new_start == session["start"]:
        raise ToolError("invalid_request", "The session is already at that time.")
    if new_start - now < notice:
        raise ToolError("invalid_request",
                        f"The new time must be at least {rules.notice_hours} hours from now.")
    if new_start - now > timedelta(days=rules.max_days_ahead):
        raise ToolError("invalid_request",
                        f"The new time must be within {rules.max_days_ahead} days from now.")

    local = new_start.astimezone(IST)
    end = local + timedelta(minutes=session["duration_min"])
    if in_winter_break(rules, local.date()):
        raise ToolError("invalid_request", "There are no sessions during the winter break "
                        f"({_day(rules.break_from)} to {_day(rules.break_to)}).")
    if local.time() < rules.day_start or end.date() != local.date() or end.time() > rules.day_end:
        raise ToolError("invalid_request", f"Sessions must start at {_clock(rules.day_start)} IST or later "
                        f"and end by {_clock(rules.day_end)} IST.")
    if (is_workshop_saturday(rules, local.date()) and local.time() < rules.workshop_to
            and end.time() > rules.workshop_from):
        raise ToolError("invalid_request", "That time clashes with the Saturday workshop "
                        f"({_clock(rules.workshop_from)} to {_clock(rules.workshop_to)} IST).")

    for other in tx.booked_around(session):
        if not overlaps(new_start, session["duration_min"], other["start"], other["duration_min"]):
            continue
        if other["student_id"] == session["student_id"]:
            raise ToolError("invalid_request", "The student already has another session at that time "
                            f"({to_ist_string(other['start'])}).")
        # Don't say whose session it is: that would leak another student's schedule.
        raise ToolError("invalid_request", "The mentor is not free at that time. Try another time.")

    if tx.reschedules_this_month(session["student_id"]) >= rules.max_per_month:
        raise ToolError("invalid_request", f"This student has already rescheduled {rules.max_per_month} times "
                        "this month, which is the limit. The coach can help (escalate_to_coach).")
