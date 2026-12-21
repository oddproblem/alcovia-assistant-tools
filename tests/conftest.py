import json
import sqlite3

import pytest
from fastapi.testclient import TestClient

from app.main import create_app


@pytest.fixture
def db_path(tmp_path):
    return tmp_path / "alcovia.db"


@pytest.fixture
def client(db_path):
    return TestClient(create_app(db_path=db_path))


@pytest.fixture
def call(client):
    """call('list_sessions', 'P001', 'parent', student_id='ST001') -> (http_status, body)"""
    def _call(tool, caller_id, role, /, **args):
        r = client.post(f"/tools/{tool}", json={"caller_id": caller_id, "role": role, "args": args})
        return r.status_code, r.json()
    return _call


def actions(db_path):
    """The recorded actions, oldest first."""
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    rows = [dict(r) for r in conn.execute("SELECT * FROM actions ORDER BY id")]
    conn.close()
    return [{**r, "args": json.loads(r["args"]), "result": json.loads(r["result"])} for r in rows]


def ok(result):
    status, body = result
    assert status == 200 and body["ok"] is True, body
    return body["data"]


def err(result, code):
    status, body = result
    assert body["ok"] is False and body["error"]["code"] == code, body
    assert body["error"]["message"]
    return body["error"]["message"]
