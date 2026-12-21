"""Rate limit, body size limit, token revocation and schema upgrades."""
import sqlite3
import time

import pytest
from fastapi.testclient import TestClient

from app import auth, limits, schema
from app.main import create_app
from conftest import actions, ok

SECRET = "test-secret-" + "x" * 32
LIST = {"caller_id": "P001", "role": "parent"}


def list_students(client, token=None):
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    return client.post("/tools/list_students", json=LIST, headers=headers)


def test_rate_limit_refuses_then_recovers(db_path, monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr(limits.time, "monotonic", lambda: clock[0])
    client = TestClient(create_app(db_path=db_path, rate_limit=3))
    assert [list_students(client).status_code for _ in range(3)] == [200] * 3
    r = list_students(client)
    assert r.status_code == 429 and r.json()["error"]["code"] == "rate_limited"
    assert r.headers["retry-after"] == "61"
    assert client.get("/health").status_code == 200  # monitoring is not counted
    clock[0] += 61
    assert list_students(client).status_code == 200


def test_rate_limit_can_be_switched_off(db_path):
    client = TestClient(create_app(db_path=db_path, rate_limit=0))
    assert {list_students(client).status_code for _ in range(200)} == {200}


@pytest.mark.parametrize("chunked", [False, True])
def test_oversized_body_is_refused(db_path, chunked):
    client = TestClient(create_app(db_path=db_path, max_body=1000))
    big = b"x" * 1001
    r = client.post("/tools/list_students", content=iter([big[:600], big[600:]]) if chunked else big)
    assert r.status_code == 413 and r.json()["error"]["code"] == "invalid_request"
    assert list_students(client).status_code == 200


def test_revoking_one_token_leaves_others(db_path):
    app = create_app(db_path=db_path, auth_secret=SECRET)
    client = TestClient(app)
    first, second = (auth.issue(SECRET, "P001", "parent") for _ in range(2))
    claims = auth.verify(SECRET, first)
    app.state.db.revoke_token(claims["jti"], claims["exp"])
    assert list_students(client, first).status_code == 401
    assert list_students(client, second).status_code == 200


def test_revoking_a_user_survives_reset_and_allows_new_tokens(db_path):
    app = create_app(db_path=db_path, auth_secret=SECRET)
    client = TestClient(app)
    old = auth.issue(SECRET, "P001", "parent")
    app.state.db.revoke_user("p001")
    app.state.db.reset()
    assert list_students(client, old).status_code == 401
    time.sleep(0.05)
    assert list_students(client, auth.issue(SECRET, "P001", "parent")).status_code == 200


def test_command_line_revocation(db_path, monkeypatch):
    monkeypatch.setenv("ALCOVIA_AUTH_SECRET", SECRET)
    monkeypatch.setenv("ALCOVIA_DB", str(db_path))
    token = auth.main(["P001", "parent"])
    auth.main(["revoke", token])
    assert list_students(TestClient(create_app(db_path=db_path)), token).status_code == 401


def version(path):
    conn = sqlite3.connect(path)
    value = conn.execute("PRAGMA user_version").fetchone()[0]
    conn.close()
    return value


def make_old(db_path):
    """A database as the previous release left it: base tables only, no version, one recorded move."""
    client = TestClient(create_app(db_path=db_path))
    ok((200, client.post("/tools/reschedule_session", json={
        "caller_id": "P014", "role": "parent",
        "args": {"session_id": "S005", "new_datetime": "2026-12-28T17:30:00+05:30"}}).json()))
    conn = sqlite3.connect(db_path)
    conn.executescript("DROP TABLE revoked_tokens; DROP TABLE revoked_users; PRAGMA user_version = 0;")
    conn.close()


def test_old_database_is_upgraded_and_keeps_its_actions(db_path):
    make_old(db_path)
    create_app(db_path=db_path)
    assert version(db_path) == len(schema.MIGRATIONS)
    assert [a["tool"] for a in actions(db_path)] == ["reschedule_session"]


def test_failed_upgrade_changes_nothing(db_path, monkeypatch):
    make_old(db_path)
    broken = (*schema.MIGRATIONS, "CREATE TABLE extra (x); THIS IS NOT SQL")
    monkeypatch.setattr(schema, "MIGRATIONS", broken)
    with pytest.raises(sqlite3.OperationalError):
        create_app(db_path=db_path)
    conn = sqlite3.connect(db_path)
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    conn.close()
    assert version(db_path) == 0 and not tables & {"extra", "revoked_tokens"}


def test_newer_database_is_refused(db_path):
    create_app(db_path=db_path)
    conn = sqlite3.connect(db_path)
    conn.execute("PRAGMA user_version = 99")
    conn.close()
    with pytest.raises(RuntimeError, match="newer than this code"):
        create_app(db_path=db_path)
