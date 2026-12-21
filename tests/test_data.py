"""Read tools on top of messy data: each test names the mess it covers."""
from conftest import err, ok


def sessions(call, student, status=None, caller=("C01", "coach")):
    args = {"student_id": student}
    if status:
        args["status"] = status
    return ok(call("list_sessions", *caller, **args))["sessions"]


def test_duplicate_session_row_is_returned_once(call):
    ids = [s["session_id"] for s in sessions(call, "ST012")]
    assert ids.count("S057") == 1


def test_utc_times_are_converted_to_ist(call):
    s007 = sessions(call, "ST007", caller=("C03", "coach"))
    assert next(s for s in s007 if s["session_id"] == "S007")["start"] == "2026-12-21T11:30:00+05:30"
    s008 = sessions(call, "ST010", caller=("C03", "coach"))
    assert next(s for s in s008 if s["session_id"] == "S008")["start"] == "2026-12-20T18:00:00+05:30"


def test_session_in_one_hour_is_still_upcoming(call):
    # S007 starts at 11:30 IST; "now" is 10:00 IST. Comparing raw strings would get this wrong.
    upcoming = sessions(call, "ST007", "upcoming", caller=("C03", "coach"))
    assert [s["session_id"] for s in upcoming] == ["S007", "S040"]


def test_upcoming_hides_cancelled_but_all_shows_it(call):
    assert "S009" not in [s["session_id"] for s in sessions(call, "ST004", "upcoming", caller=("C03", "coach"))]
    everything = sessions(call, "ST004", caller=("C03", "coach"))
    assert next(s for s in everything if s["session_id"] == "S009")["status"] == "cancelled"


def test_past_session_never_marked_done_is_unconfirmed(call):
    # S006 (15 Dec) still says "scheduled" in the data.
    past = sessions(call, "ST002", "past")
    assert next(s for s in past if s["session_id"] == "S006")["status"] == "unconfirmed"
    assert "S006" not in [s["session_id"] for s in sessions(call, "ST002", "upcoming")]


def test_sessions_sorted_by_start(call):
    starts = [s["start"] for s in sessions(call, "ST001")]
    assert starts == sorted(starts)


def test_empty_notes_become_null(call):
    s011 = next(s for s in sessions(call, "ST009", caller=("C02", "coach")) if s["session_id"] == "S011")
    assert s011["summary"] is None and s011["internal_note"] is None


def test_paused_student_has_no_upcoming_sessions(call):
    assert sessions(call, "ST013", "upcoming", caller=("C03", "coach")) == []


def test_messy_name_is_cleaned(call):
    names = [s["name"] for s in ok(call("list_students", "C02", "coach"))["students"]]
    assert "Aarav Khanna" in names


def test_name_filter_returns_every_match_so_the_model_can_ask(call):
    found = ok(call("list_students", "C02", "coach", name="  AARAV "))["students"]
    assert [s["student_id"] for s in found] == ["ST003", "ST011"]


def test_omitted_student_id_defaults_when_there_is_only_one(call):
    assert ok(call("get_roadmap", "P001", "parent"))["student_id"] == "ST001"


def test_omitted_student_id_asks_when_there_are_several(call):
    message = err(call("list_sessions", "P004", "parent"), "needs_clarification")
    assert "ST005" in message and "ST006" in message


def test_student_id_case_is_forgiven(call):
    assert ok(call("get_roadmap", "ST001", "teen", student_id="st001"))["student_id"] == "ST001"


def test_new_student_without_roadmap_is_not_found_not_empty(call):
    message = err(call("get_roadmap", "P015", "parent", student_id="ST015"), "not_found")
    assert "roadmap" in message


def test_new_student_with_no_progress_gets_an_empty_list(call):
    assert ok(call("get_progress", "P015", "parent", student_id="ST015"))["entries"] == []


def test_lowercase_student_id_in_logs_is_still_found(call):
    entries = ok(call("get_progress", "P003", "parent", student_id="ST003"))["entries"]
    assert "L010" in [e["log_id"] for e in entries]


def test_day_first_dates_are_parsed(call):
    dates = {e["log_id"]: e["date"] for e in ok(call("get_progress", "C01", "coach", student_id="ST002"))["entries"]}
    assert dates["L006"] == "2026-12-17"
    other = {e["log_id"]: e["date"] for e in ok(call("get_progress", "C02", "coach", student_id="ST006"))["entries"]}
    assert other["L023"] == "2026-12-07"


def test_progress_sorted_and_range_inclusive(call):
    window = {"from": "2026-12-07", "to": "2026-12-17"}
    entries = ok(call("get_progress", "C01", "coach", student_id="ST002", **window))["entries"]
    assert [e["log_id"] for e in entries] == ["L005", "L006"]


def test_progress_hides_who_logged_it(call):
    entries = ok(call("get_progress", "P001", "parent", student_id="ST001"))["entries"]
    assert all(set(e) == {"log_id", "student_id", "date", "text"} for e in entries)


def test_bad_dates_are_refused(call):
    err(call("get_progress", "P001", "parent", student_id="ST001", **{"from": "last week"}), "invalid_request")
    err(call("get_progress", "P001", "parent", student_id="ST001", **{"from": "2026-12-10", "to": "2026-12-01"}),
        "invalid_request")


def test_roadmap_keeps_its_last_updated_date(call):
    assert ok(call("get_roadmap", "ST002", "teen", student_id="ST002"))["updated_at"] == "2026-12-01"
