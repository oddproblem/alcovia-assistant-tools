"""SQLite storage. One connection and one transaction per request.

Actions take the write lock up front (BEGIN IMMEDIATE), so a rule check and the
write that follows it cannot be interleaved with another request, even from
another server process.
"""
import json
import sqlite3
import time
from contextlib import contextmanager
from datetime import date
from pathlib import Path

from . import migrate, schema
from .migrate import norm_id  # noqa: F401  (re-exported)
from .timeutil import IST, parse_datetime


class Tx:
    """Every query the service makes, bound to one open transaction."""

    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn
        self.now = parse_datetime(conn.execute("SELECT value FROM meta WHERE key='now'").fetchone()[0])

    def _one(self, sql, *params):
        row = self.conn.execute(sql, params).fetchone()
        return dict(row) if row else None

    def _all(self, sql, *params):
        return [dict(r) for r in self.conn.execute(sql, params)]

    # ---------- identity and scope ----------

    def user_exists(self, user_id: str, role: str) -> bool:
        return self._one("SELECT 1 FROM users WHERE user_id=? AND role=?", user_id, role) is not None

    def scope(self, user_id: str, role: str) -> frozenset:
        rows = self._all("SELECT student_id FROM caller_scope WHERE caller_id=? AND role=?", user_id, role)
        return frozenset(r["student_id"] for r in rows)

    # ---------- reads ----------

    def student(self, student_id: str):
        return self._one("SELECT * FROM students WHERE student_id=?", student_id)

    def roadmap(self, student_id: str):
        row = self._one("SELECT updated_at, goals FROM roadmaps WHERE student_id=?", student_id)
        return {"updated_at": row["updated_at"], "goals": json.loads(row["goals"])} if row else None

    @staticmethod
    def _session(row: dict) -> dict:
        return {**row, "start": parse_datetime(row["start"])}

    def session(self, session_id: str):
        row = self._one("SELECT * FROM sessions WHERE session_id=?", session_id)
        return self._session(row) if row else None

    def sessions_for(self, student_id: str) -> list:
        rows = self._all("SELECT * FROM sessions WHERE student_id=?", student_id)
        return sorted((self._session(r) for r in rows), key=lambda s: s["start"])

    def booked_around(self, session: dict) -> list:
        """Other scheduled sessions of the same student or mentor."""
        rows = self._all(
            "SELECT * FROM sessions WHERE status='scheduled' AND session_id<>? AND (student_id=? OR mentor_id=?)",
            session["session_id"], session["student_id"], session["mentor_id"])
        return [self._session(r) for r in rows]

    def progress(self, student_id: str, start: date | None, end: date | None) -> list:
        return self._all(
            "SELECT log_id, student_id, date, text FROM progress WHERE student_id=? "
            "AND date>=? AND date<=? ORDER BY date, log_id",
            student_id, (start or date.min).isoformat(), (end or date.max).isoformat())

    def faqs(self, include_internal: bool) -> list:
        return self._all("SELECT * FROM faqs WHERE audience='all' OR ? ORDER BY faq_id", int(include_internal))

    def reschedules_this_month(self, student_id: str) -> int:
        return self._one(
            "SELECT COUNT(*) AS n FROM actions WHERE tool='reschedule_session' AND student_id=? AND month=?",
            student_id, self.month())["n"]

    def month(self) -> str:
        return self.now.astimezone(IST).strftime("%Y-%m")

    # ---------- writes ----------

    def move_session(self, session_id: str, new_start) -> None:
        self.conn.execute("UPDATE sessions SET start=? WHERE session_id=?",
                          (new_start.astimezone(IST).isoformat(timespec="seconds"), session_id))

    def next_id(self, tool: str, prefix: str) -> str:
        n = self._one("SELECT COUNT(*) AS n FROM actions WHERE tool=?", tool)["n"]
        return f"{prefix}-{n + 1:04d}"

    def record(self, tool: str, caller, student_id: str, args: dict, result: dict) -> None:
        self.conn.execute(
            "INSERT INTO actions (ts, month, tool, caller_id, role, student_id, args, result) "
            "VALUES (?,?,?,?,?,?,?,?)",
            (self.now.isoformat(), self.month(), tool, caller.id, caller.role, student_id,
             json.dumps(args), json.dumps(result)))

    def save_pending(self, token: str, caller_id: str, session_id: str, old_start: str, new_start: str,
                     expires: float):
        self.conn.execute("DELETE FROM pending WHERE expires<?", (time.time(),))
        self.conn.execute("INSERT INTO pending VALUES (?,?,?,?,?,?)",
                          (token, caller_id, session_id, old_start, new_start, expires))

    def take_pending(self, token: str):
        """Return and delete a pending move, so a token works once."""
        row = self._one("SELECT * FROM pending WHERE token=?", token)
        self.conn.execute("DELETE FROM pending WHERE token=?", (token,))
        return row


class Database:
    def __init__(self, data_dir, db_path):
        self.data_dir = Path(data_dir)
        self.path = Path(db_path)
        with self._connect() as conn:
            conn.execute("PRAGMA journal_mode=WAL")
        # Brings the schema up to date and loads the data into an empty database. All or nothing.
        with self._begin(write=True) as conn:
            schema.upgrade(conn)
            if not migrate.is_loaded(conn):
                migrate.load(conn, self.data_dir)

    # ---------- token revocation ----------

    def revoke_token(self, jti: str, expires: float):
        with self._begin(write=True) as conn:
            conn.execute("DELETE FROM revoked_tokens WHERE expires<?", (time.time(),))
            conn.execute("INSERT OR REPLACE INTO revoked_tokens VALUES (?,?)", (jti, expires))

    def revoke_user(self, user_id: str):
        with self._begin(write=True) as conn:
            conn.execute("INSERT OR REPLACE INTO revoked_users VALUES (?,?)", (norm_id(user_id), time.time()))

    def is_revoked(self, jti: str, user_id: str, issued_at: float) -> bool:
        with self._begin(write=False) as conn:
            return conn.execute(
                "SELECT 1 FROM revoked_tokens WHERE jti=? UNION ALL "
                "SELECT 1 FROM revoked_users WHERE user_id=? AND revoked_at>=?",
                (jti, norm_id(user_id), issued_at)).fetchone() is not None

    @contextmanager
    def _connect(self):
        conn = sqlite3.connect(self.path, timeout=10, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        try:
            yield conn
        finally:
            conn.close()

    @contextmanager
    def _begin(self, write: bool):
        """A raw connection inside a transaction: committed on success, rolled back on any error."""
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            try:
                yield conn
                conn.execute("COMMIT")
            except BaseException:
                conn.execute("ROLLBACK")
                raise

    @contextmanager
    def transaction(self, write: bool = False):
        with self._begin(write) as conn:
            yield Tx(conn)

    def reset(self):
        """Back to the original files. All or nothing: a bad data file leaves the database as it was."""
        with self._begin(write=True) as conn:
            migrate.load(conn, self.data_dir)
