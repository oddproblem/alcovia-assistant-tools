"""The request/response format from the brief, and every example in sample_calls.json."""
import json
from pathlib import Path

import pytest

from conftest import err

SAMPLES = json.loads((Path(__file__).parent.parent / "data" / "sample_calls.json").read_text())


@pytest.mark.parametrize("sample", SAMPLES, ids=[s["tool"] for s in SAMPLES])
def test_sample_calls_match_exactly(client, sample):
    r = client.post(f"/tools/{sample['tool']}", json=sample["request"])
    assert r.json() == sample["response"]


def test_get_tools_lists_eight_tools_with_descriptions_and_schemas(client):
    body = client.get("/tools").json()
    tools = body["data"]["tools"]
    assert body["tools"] == tools
    assert sorted(t["name"] for t in tools) == sorted([
        "list_students", "get_roadmap", "list_sessions", "get_progress", "search_faqs",
        "reschedule_session", "escalate_to_coach", "log_feedback"])
    for t in tools:
        assert len(t["description"]) > 150
        assert t["input_schema"]["type"] == "object"
        assert t["input_schema"]["additionalProperties"] is False
        for prop in t["input_schema"]["properties"].values():
            assert prop["description"]


def test_unknown_tool_is_not_found(client):
    r = client.post("/tools/delete_student", json={"caller_id": "C01", "role": "coach", "args": {}})
    assert r.status_code == 404 and r.json()["error"]["code"] == "not_found"


def test_body_that_is_not_json_is_invalid_request(client):
    r = client.post("/tools/list_students", content=b"{not json", headers={"content-type": "application/json"})
    assert r.status_code == 400 and r.json()["error"]["code"] == "invalid_request"


def test_body_that_is_a_list_is_invalid_request(client):
    r = client.post("/tools/list_students", json=[1, 2])
    assert r.json()["error"]["code"] == "invalid_request"


def test_missing_role_is_invalid_request(call):
    err(call("list_students", "P001", None), "invalid_request")


def test_unknown_role_is_invalid_request(call):
    err(call("list_students", "P001", "admin"), "invalid_request")


def test_missing_args_object_means_no_args(client):
    r = client.post("/tools/list_students", json={"caller_id": "P001", "role": "parent"})
    assert r.json()["ok"] is True


def test_unknown_argument_is_rejected(call):
    # Stops a model from smuggling identity into args.
    err(call("list_students", "P001", "parent", caller_id="C01"), "invalid_request")


def test_wrong_argument_type_is_rejected(call):
    err(call("get_roadmap", "ST001", "teen", student_id=1), "invalid_request")


def test_missing_required_argument(call):
    err(call("search_faqs", "ST001", "teen"), "invalid_request")
    err(call("reschedule_session", "P014", "parent", session_id="S005"), "invalid_request")


def test_bad_status_value(call):
    err(call("list_sessions", "ST001", "teen", student_id="ST001", status="cancelled"), "invalid_request")


def test_wrong_path_and_method_still_use_the_error_shape(client):
    for method, path in (("get", "/nope"), ("get", "/tools/list_students"), ("post", "/tools")):
        body = getattr(client, method)(path).json()
        assert body["ok"] is False and body["error"]["code"] in ("not_found", "invalid_request")
