"""FAQ search: the newest policy wins, and no answer beats a wrong one."""
import pytest

from conftest import err, ok


def first_ids(call, query, caller=("ST001", "teen")):
    return [r["faq_id"] for r in ok(call("search_faqs", *caller, query=query))["results"]]


@pytest.mark.parametrize("query,expected", [
    ("how long is a mentor session", "F004"),
    ("how do I reschedule a session", "F017"),
    ("move my class", "F017"),
    ("what is the refund policy", "F018"),
    ("can I get my money back", "F018"),
    ("is there a winter break", "F016"),
    ("sessions during the christmas holidays", "F016"),
    ("discount for my brother", "F015"),
    ("when are workshops held", "F009"),
    ("how do I talk to my coach", "F006"),
    ("what happens if I miss a session", "F005"),
    ("is my data safe", "F019"),
])
def test_right_entry_comes_first(call, query, expected):
    assert first_ids(call, query)[0] == expected


@pytest.mark.parametrize("query,old", [("reschedule a session", "F002"), ("refund policy", "F003")])
def test_outdated_duplicate_policy_is_never_returned(call, query, old):
    assert old not in first_ids(call, query)
    assert old not in first_ids(call, query, caller=("C01", "coach"))


@pytest.mark.parametrize("query", [
    "what is the capital of France",
    "how much does the programme cost",
    "retention discount",        # internal: a teen must not get the sibling discount instead
    "hello",
])
def test_no_guess_when_nothing_answers(call, query):
    data = ok(call("search_faqs", "ST001", "teen", query=query))
    assert data["results"] == []
    assert "escalate_to_coach" in data["message"]


def test_empty_query_is_refused(call):
    err(call("search_faqs", "ST001", "teen", query="  "), "invalid_request")
