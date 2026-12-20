"""reschedule_session: the one tool that changes a family's week. "Now" is Mon 21 Dec 10:00 IST."""
import json

import pytest

from app.main import create_app
from conftest import err, ok


def move(call, session_id, when, caller=("P014", "parent")):
    return call("reschedule_session", *caller, session_id=session_id, new_datetime=when)


def start_of(call, session_id, student, caller=("C02", "coach")):
    sessions = ok(call("list_sessions", *caller, student_id=student))["sessions"]
    return next(s for s in sessions if s["session_id"] == session_id)["start"]


def test_move_shows_in_later_calls_and_is_logged(call, log_path):
    session = ok(move(call, "S005", "2026-12-28T17:30:00+05:30"))["session"]
    assert session["start"] == "2026-12-28T17:30:00+05:30"
    upcoming = ok(call("list_sessions", "P014", "parent", student_id="ST014", status="upcoming"))["sessions"]
    assert [s["session_id"] for s in upcoming] == ["S067", "S005"]  # re-sorted by the new time
    entry = json.loads(log_path.read_text().splitlines()[0])
    assert entry["tool"] == "reschedule_session" and entry["caller_id"] == "P014"
    assert entry["result"]["start"] == "2026-12-28T17:30:00+05:30"


def test_utc_input_is_accepted_and_shown_in_ist(call):
    session = ok(move(call, "S005", "2026-12-28T12:00:00Z"))["session"]
    assert session["start"] == "2026-12-28T17:30:00+05:30"


def test_teen_and_coach_can_move_their_own_sessions(call):
    ok(move(call, "S001", "2026-12-23T18:00:00+05:30", caller=("ST001", "teen")))
    ok(move(call, "S003", "2026-12-23T18:30:00+05:30", caller=("C02", "coach")))


def test_session_id_case_is_forgiven(call):
    ok(move(call, "s005", "2026-12-28T17:30:00+05:30"))


def test_unknown_session(call):
    err(move(call, "S999", "2026-12-28T17:30:00+05:30"), "not_found")


@pytest.mark.parametrize("session_id,caller,why", [
    ("S009", ("P005", "parent"), "cancelled"),
    ("S013", ("P001", "parent"), "already taken place"),
    ("S006", ("P002", "parent"), "already taken place"),   # past but still "scheduled" in the data
])
def test_sessions_that_cannot_move(call, session_id, caller, why):
    assert why in err(move(call, session_id, "2026-12-28T17:30:00+05:30", caller=caller), "invalid_request")


def test_session_starting_within_12_hours_cannot_move(call):
    # S007 is stored in UTC and starts at 11:30 IST today.
    message = err(move(call, "S007", "2026-12-28T17:30:00+05:30", caller=("P008", "parent")), "invalid_request")
    assert "12 hours" in message


@pytest.mark.parametrize("when,why", [
    ("2026-12-20T17:00:00+05:30", "12 hours"),   # in the past
    ("2026-12-21T18:00:00+05:30", "12 hours"),   # later today, too soon
    ("2026-12-31T17:00:00+05:30", "winter break"),
    ("2027-01-03T17:00:00+05:30", "winter break"),
    ("2026-12-28T03:00:00+05:30", "9 AM"),
    ("2026-12-28T20:30:00+05:30", "9 PM"),       # would end at 21:15
    ("2026-12-26T11:30:00+05:30", "workshop"),   # 4th Saturday
    ("2026-12-29T16:30:00+05:30", "already at that time"),
    ("2027-06-01T17:00:00+05:30", "90 days"),
    ("9999-12-31T23:30:00+05:30", "90 days"),
])
def test_new_times_that_are_refused(call, when, why):
    assert why in err(move(call, "S005", when), "invalid_request")


def test_latest_allowed_slot_is_accepted(call):
    ok(move(call, "S005", "2026-12-28T20:15:00+05:30"))


def test_workshop_saturday_afternoon_is_fine(call):
    ok(move(call, "S005", "2026-12-26T15:00:00+05:30"))


def test_clash_with_the_students_own_session(call):
    # ST006 has S004 on 24 Dec at 17:00; 17:30 still overlaps the 45-minute session.
    for when in ("2026-12-24T17:00:00+05:30", "2026-12-24T17:30:00+05:30"):
        assert "student already has" in err(move(call, "S003", when, caller=("P004", "parent")), "invalid_request")


def test_clash_with_the_mentors_other_student_does_not_leak_who(call):
    # Karan (M01) sees Tara (ST008) on 27 Dec at 17:00.
    message = err(move(call, "S001", "2026-12-27T17:00:00+05:30", caller=("P001", "parent")), "invalid_request")
    assert "mentor is not free" in message
    assert "ST008" not in message and "Tara" not in message


def test_cancelled_session_does_not_block_its_slot(call):
    # S009 (cancelled) was Nikhil (M05) on 23 Dec 18:00; S005 is also Nikhil's.
    ok(move(call, "S005", "2026-12-23T18:00:00+05:30"))


def test_fourth_reschedule_in_a_month_is_refused(call):
    for when in ("2026-12-22T17:00:00+05:30", "2026-12-22T18:00:00+05:30", "2026-12-22T19:00:00+05:30"):
        ok(move(call, "S005", when))
    assert "3 times" in err(move(call, "S005", "2026-12-28T17:30:00+05:30"), "invalid_request")


@pytest.mark.parametrize("when", ["2026-12-28T17:30:00", "2026-12-28"])
def test_missing_time_zone_or_time_asks_first(call, when):
    err(move(call, "S005", when), "needs_clarification")


def test_garbage_time_is_invalid(call):
    err(move(call, "S005", "next tuesday evening"), "invalid_request")


def test_refused_move_changes_nothing(call):
    move(call, "S005", "2026-12-31T17:00:00+05:30")
    assert start_of(call, "S005", "ST014") == "2026-12-29T16:30:00+05:30"


def test_reset_restores_data_and_clears_log(client, call, log_path):
    ok(move(call, "S005", "2026-12-28T17:30:00+05:30"))
    assert client.post("/reset").json()["ok"] is True
    assert start_of(call, "S005", "ST014") == "2026-12-29T16:30:00+05:30"
    assert log_path.read_text() == ""


def test_moves_survive_a_restart(call, log_path):
    from fastapi.testclient import TestClient
    ok(move(call, "S005", "2026-12-28T17:30:00+05:30"))
    restarted = TestClient(create_app(log_path=log_path))
    body = restarted.post("/tools/list_sessions", json={
        "caller_id": "P014", "role": "parent", "args": {"student_id": "ST014", "status": "upcoming"}}).json()
    assert "2026-12-28T17:30:00+05:30" in [s["start"] for s in body["data"]["sessions"]]
