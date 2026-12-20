"""escalate_to_coach and log_feedback."""
import json

from conftest import err, ok

SUMMARY = "Parent asked to move sessions to weekday evenings after 6 PM."


def test_escalation_goes_to_each_childs_own_coach(call):
    # Manish Sethi (P004) has two children with different coaches.
    t1 = ok(call("escalate_to_coach", "P004", "parent", student_id="ST006", reason="schedule", summary=SUMMARY))["task"]
    t2 = ok(call("escalate_to_coach", "P004", "parent", student_id="ST005", reason="schedule", summary=SUMMARY))["task"]
    assert (t1["coach_id"], t2["coach_id"]) == ("C02", "C01")
    assert t1["task_id"] != t2["task_id"]


def test_teen_can_escalate(call):
    task = ok(call("escalate_to_coach", "ST010", "teen", student_id="ST010", reason="wellbeing",
                   summary="I feel overwhelmed with exams and sessions."))["task"]
    assert task["coach_id"] == "C03"


def test_coach_cannot_escalate_to_themself(call):
    err(call("escalate_to_coach", "C02", "coach", student_id="ST009", reason="other", summary=SUMMARY), "forbidden")


def test_escalation_needs_reason_and_a_real_summary(call):
    err(call("escalate_to_coach", "P009", "parent", student_id="ST009", reason="", summary=SUMMARY), "invalid_request")
    err(call("escalate_to_coach", "P009", "parent", student_id="ST009", reason="other", summary="help"),
        "invalid_request")


def test_escalation_is_logged(call, log_path):
    ok(call("escalate_to_coach", "P009", "parent", student_id="ST009", reason="mentor_change", summary=SUMMARY))
    entry = json.loads(log_path.read_text().splitlines()[-1])
    assert entry["tool"] == "escalate_to_coach" and entry["args"]["summary"] == SUMMARY


def test_feedback_ids_are_unique_and_logged(call, log_path):
    a = ok(call("log_feedback", "ST010", "teen", student_id="ST010", text="The workshop was too fast."))["feedback"]
    b = ok(call("log_feedback", "P010", "parent", student_id="ST010", text="Loved the last session."))["feedback"]
    assert a["feedback_id"] != b["feedback_id"]
    assert len(log_path.read_text().splitlines()) == 2


def test_feedback_defaults_to_the_only_student(call):
    assert ok(call("log_feedback", "ST010", "teen", text="Great mentor!"))["feedback"]["student_id"] == "ST010"


def test_empty_feedback_is_refused(call):
    err(call("log_feedback", "ST010", "teen", student_id="ST010", text="  "), "invalid_request")
