"""Authentication, two-step rescheduling, error reporting, migration and concurrency."""
import json
import shutil
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import auth
from app.main import create_app
from app.migrate import DataError
from conftest import actions

DATA = Path(__file__).parent.parent / "data"
SECRET = "test-secret-" + "x" * 32
MOVE = {"session_id": "S005", "new_datetime": "2026-12-28T17:30:00+05:30"}


def post(client, tool="list_students", token=None, **body):
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    return client.post(f"/tools/{tool}", json=body, headers=headers)


@pytest.fixture
def secure(db_path):
    return TestClient(create_app(db_path=db_path, auth_secret=SECRET))


@pytest.fixture
def two_step(db_path):
    return TestClient(create_app(db_path=db_path, confirm=True))


def test_token_identifies_the_caller(secure):
    r = post(secure, token=auth.issue(SECRET, "P001", "parent"))
    assert [s["student_id"] for s in r.json()["data"]["students"]] == ["ST001"]


@pytest.mark.parametrize("token", [
    None, "junk", "a.b.c",
    auth.issue("another-secret-" + "y" * 32, "C01", "coach"),
    auth.issue(SECRET, "C01", "coach", ttl_seconds=-5),
])
def test_missing_forged_or_expired_token_is_refused(secure, token):
    r = post(secure, token=token, caller_id="C01", role="coach")
    assert r.status_code == 401 and r.json()["error"]["code"] == "forbidden"


def test_body_cannot_claim_someone_else(secure):
    r = post(secure, token=auth.issue(SECRET, "P001", "parent"), caller_id="C01", role="coach")
    assert r.status_code == 403


def test_reset_needs_an_admin_token(secure):
    assert secure.post("/reset").status_code == 401
    parent = {"Authorization": "Bearer " + auth.issue(SECRET, "P001", "parent")}
    assert secure.post("/reset", headers=parent).status_code == 403
    admin = {"Authorization": "Bearer " + auth.issue(SECRET, "ops", "admin")}
    assert secure.post("/reset", headers=admin).json()["ok"] is True


@pytest.mark.parametrize("secret", ["", "short"])
def test_weak_secret_stops_start_up(db_path, secret):
    with pytest.raises(RuntimeError):
        create_app(db_path=db_path, auth_secret=secret)


def move(client, **extra):
    return post(client, "reschedule_session", caller_id="P014", role="parent", args={**MOVE, **extra})


def test_preview_changes_nothing_and_token_works_once(two_step, db_path):
    preview = move(two_step).json()["data"]
    assert preview["confirmation_required"] is True and actions(db_path) == []
    token = preview["confirmation_token"]
    done = move(two_step, confirmation_token=token).json()["data"]
    assert done["session"]["start"] == MOVE["new_datetime"] and len(actions(db_path)) == 1
    assert move(two_step, confirmation_token=token).status_code == 400


def test_token_is_tied_to_the_previewed_time(two_step, db_path):
    token = move(two_step).json()["data"]["confirmation_token"]
    r = move(two_step, new_datetime="2026-12-28T18:00:00+05:30", confirmation_token=token)
    assert r.status_code == 400 and actions(db_path) == []


def test_confirmation_is_void_if_the_session_moved_after_the_preview(two_step, db_path):
    stale = move(two_step).json()["data"]["confirmation_token"]
    other = "2026-12-23T18:00:00+05:30"
    fresh = move(two_step, new_datetime=other).json()["data"]["confirmation_token"]
    assert move(two_step, new_datetime=other, confirmation_token=fresh).status_code == 200
    assert move(two_step, confirmation_token=stale).status_code == 400
    assert len(actions(db_path)) == 1


@pytest.mark.parametrize("key", ["student_id", "from", "to"])
def test_oversized_arguments_are_refused(client, key):
    r = post(client, "get_progress", caller_id="P001", role="parent", args={key: "ST" + "1" * 5000})
    assert r.status_code == 400 and "too long" in r.json()["error"]["message"]


def test_deeply_nested_body_is_invalid_request(client):
    r = client.post("/tools/list_students", content=b"[" * 60_000)
    assert r.status_code == 400 and r.json()["error"]["code"] == "invalid_request"


def test_token_argument_is_rejected_when_two_step_is_off(client):
    assert move(client, confirmation_token="x").status_code == 400  # noqa: S106


def test_crash_is_reported_as_internal_error(db_path, monkeypatch, caplog):
    app = create_app(db_path=db_path)
    monkeypatch.setattr("app.db.Tx.user_exists", lambda *a: 1 / 0)
    r = post(TestClient(app, raise_server_exceptions=False), caller_id="P001", role="parent")
    assert r.status_code == 500 and r.json()["error"]["code"] == "internal_error"
    assert "ZeroDivisionError" in caplog.text


@pytest.mark.parametrize("file,change", [
    ("sessions.json", lambda rows: rows[0].update(start="2026-12-22T18:00:00")),
    ("sessions.json", lambda rows: rows[0].update(student_id="ST999")),
    ("faqs.json", lambda rows: [r.pop("supersedes", None) for r in rows]),
    ("faqs.json", lambda rows: rows[-1].pop("audience")),
])
def test_migration_rejects_bad_data(tmp_path, file, change):
    data = tmp_path / "data"
    shutil.copytree(DATA, data)
    rows = json.loads((data / file).read_text(encoding="utf-8"))
    change(rows)
    (data / file).write_text(json.dumps(rows), encoding="utf-8")
    with pytest.raises(DataError):
        create_app(data_dir=data, db_path=tmp_path / "bad.db")


def test_two_server_instances_cannot_both_book_past_the_limit(db_path):
    clients = [TestClient(create_app(db_path=db_path)) for _ in range(2)]
    times = [f"2026-12-22T{h}:00:00+05:30" for h in range(10, 18)]

    def attempt(i):
        return move(clients[i % 2], new_datetime=times[i]).status_code

    with ThreadPoolExecutor(8) as pool:
        codes = list(pool.map(attempt, range(8)))
    assert codes.count(200) == 3 and codes.count(400) == 5
    assert len(actions(db_path)) == 3
