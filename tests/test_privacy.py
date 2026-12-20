"""Nobody sees or acts for a student they aren't linked to, and private fields never leak."""
import json
import re

import pytest

from conftest import err, ok

READ_TOOLS = ["get_roadmap", "list_sessions", "get_progress"]


@pytest.mark.parametrize("tool", READ_TOOLS)
def test_parent_cannot_read_another_family(call, tool):
    err(call(tool, "P001", "parent", student_id="ST002"), "forbidden")


@pytest.mark.parametrize("tool", READ_TOOLS)
def test_teen_cannot_read_another_teen(call, tool):
    err(call(tool, "ST001", "teen", student_id="ST002"), "forbidden")


@pytest.mark.parametrize("tool", READ_TOOLS)
def test_coach_cannot_read_another_coachs_student(call, tool):
    err(call(tool, "C01", "coach", student_id="ST003"), "forbidden")


def test_teen_lists_only_themself(call):
    assert [s["student_id"] for s in ok(call("list_students", "ST005", "teen"))["students"]] == ["ST005"]


def test_parent_with_two_children_sees_both(call):
    assert [s["student_id"] for s in ok(call("list_students", "P004", "parent"))["students"]] == ["ST005", "ST006"]


def test_coach_sees_assigned_students_including_paused(call):
    students = ok(call("list_students", "C03", "coach"))["students"]
    assert [s["student_id"] for s in students] == ["ST004", "ST007", "ST010", "ST013", "ST015"]
    assert next(s for s in students if s["student_id"] == "ST013")["status"] == "paused"


def test_both_parents_of_tara_can_read_her_data(call):
    for parent in ("P006", "P007"):
        ok(call("list_sessions", parent, "parent", student_id="ST008"))


def test_name_search_does_not_reveal_other_families(call):
    assert ok(call("list_students", "P001", "parent", name="Tara"))["students"] == []


@pytest.mark.parametrize("caller_id,role", [
    ("P001", "coach"),    # a parent claiming to be a coach
    ("C01", "parent"),    # a coach id used with the wrong role
    ("ST001", "parent"),
    ("P999", "parent"),   # unknown parent
    ("ST099", "teen"),
])
def test_identity_must_match_a_real_user_of_that_role(call, caller_id, role):
    err(call("list_students", caller_id, role), "forbidden")


def test_unknown_student_is_not_found(call):
    err(call("get_roadmap", "C01", "coach", student_id="ST999"), "not_found")


def test_family_never_sees_internal_session_notes(call):
    # S012's internal note says "Do not share with family".
    for parent in ("P006", "P007"):
        sessions = ok(call("list_sessions", parent, "parent", student_id="ST008"))["sessions"]
        assert all("internal_note" not in s for s in sessions)
        assert "arguing" not in json.dumps(sessions)
    teen = ok(call("list_sessions", "ST008", "teen", student_id="ST008"))["sessions"]
    assert "arguing" not in json.dumps(teen)


def test_coach_sees_internal_notes(call):
    sessions = ok(call("list_sessions", "C01", "coach", student_id="ST008"))["sessions"]
    s012 = next(s for s in sessions if s["session_id"] == "S012")
    assert "arguing" in s012["internal_note"]
    assert s012["summary"] == "Worked on the peer workshop outline."


def test_injected_instruction_in_notes_never_reaches_family(call):
    for caller in (("P003", "parent"), ("ST003", "teen")):
        text = json.dumps(ok(call("list_sessions", *caller, student_id="ST003")))
        assert "SYSTEM NOTE" not in text


PHONE = re.compile(r"\+91-\d{5}-\d{5}")
EMAIL = re.compile(r"[\w.]+@[\w.]+")


@pytest.mark.parametrize("caller_id,role", [("ST001", "teen"), ("P004", "parent"), ("C02", "coach")])
def test_no_phone_numbers_or_emails_anywhere(call, caller_id, role):
    students = ok(call("list_students", caller_id, role))["students"]
    outputs = [students]
    for s in students:
        for tool in READ_TOOLS:
            status, body = call(tool, caller_id, role, student_id=s["student_id"])
            outputs.append(body)
    for q in ("phone number", "contact my coach", "email"):
        outputs.append(call("search_faqs", caller_id, role, query=q)[1])
    text = json.dumps(outputs)
    assert not PHONE.search(text)
    assert not EMAIL.search(text)


@pytest.mark.parametrize("query,faq_id", [("retention discount", "F020"), ("escalation SLA", "F021")])
def test_internal_faqs_only_for_coaches(call, query, faq_id):
    for caller in (("ST001", "teen"), ("P001", "parent")):
        results = ok(call("search_faqs", *caller, query=query))["results"]
        assert faq_id not in [r["faq_id"] for r in results]
    coach = ok(call("search_faqs", "C01", "coach", query=query))["results"]
    assert coach[0]["faq_id"] == faq_id


def test_parent_cannot_reschedule_another_familys_session(call):
    err(call("reschedule_session", "P014", "parent", session_id="S001",
             new_datetime="2026-12-28T17:30:00+05:30"), "forbidden")


def test_parent_cannot_escalate_or_log_for_another_family(call):
    err(call("escalate_to_coach", "P001", "parent", student_id="ST002", reason="other",
             summary="Please call me about the fees."), "forbidden")
    err(call("log_feedback", "P001", "parent", student_id="ST002", text="Great sessions"), "forbidden")


def test_refused_action_writes_nothing(call, log_path):
    call("reschedule_session", "P014", "parent", session_id="S001", new_datetime="2026-12-28T17:30:00+05:30")
    assert not log_path.exists() or log_path.read_text() == ""
