"""The database schema as numbered steps. PRAGMA user_version records how many have run.

To change the schema, append a step to MIGRATIONS. Never edit one that has shipped.
"""

BASE = """
CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE users (user_id TEXT, role TEXT CHECK (role IN ('teen','parent','coach')), PRIMARY KEY (user_id, role));
CREATE TABLE students (student_id TEXT PRIMARY KEY, name TEXT NOT NULL, grade INTEGER NOT NULL,
                       coach_id TEXT NOT NULL, status TEXT NOT NULL);
CREATE TABLE student_parents (student_id TEXT, parent_id TEXT);
CREATE TABLE parent_links (parent_id TEXT, student_id TEXT);
CREATE TABLE coach_students (coach_id TEXT, student_id TEXT);
CREATE TABLE roadmaps (student_id TEXT PRIMARY KEY REFERENCES students, updated_at TEXT NOT NULL, goals TEXT NOT NULL);
CREATE TABLE sessions (session_id TEXT PRIMARY KEY, student_id TEXT NOT NULL REFERENCES students,
                       type TEXT NOT NULL, mentor_id TEXT, mentor_name TEXT, start TEXT NOT NULL,
                       duration_min INTEGER NOT NULL, status TEXT NOT NULL,
                       internal_note TEXT, summary_for_family TEXT);
CREATE TABLE progress (log_id TEXT PRIMARY KEY, student_id TEXT NOT NULL REFERENCES students,
                       date TEXT NOT NULL, text TEXT NOT NULL);
CREATE TABLE faqs (faq_id TEXT PRIMARY KEY, question TEXT NOT NULL, answer TEXT NOT NULL,
                   updated_at TEXT NOT NULL, audience TEXT NOT NULL CHECK (audience IN ('all','internal')));
CREATE TABLE actions (id INTEGER PRIMARY KEY, ts TEXT, month TEXT, tool TEXT, caller_id TEXT, role TEXT,
                      student_id TEXT, args TEXT, result TEXT);
CREATE TABLE pending (token TEXT PRIMARY KEY, caller_id TEXT, session_id TEXT, old_start TEXT,
                      new_start TEXT, expires REAL);
CREATE VIEW caller_scope (caller_id, role, student_id) AS
    SELECT student_id, 'teen', student_id FROM students
    UNION
    SELECT l.parent_id, 'parent', l.student_id FROM parent_links l      -- both files must agree
      JOIN student_parents p ON p.parent_id = l.parent_id AND p.student_id = l.student_id
    UNION
    SELECT c.coach_id, 'coach', c.student_id FROM coach_students c
      JOIN students s ON s.student_id = c.student_id AND s.coach_id = c.coach_id
"""

REVOCATION = """
CREATE TABLE revoked_tokens (jti TEXT PRIMARY KEY, expires REAL NOT NULL);
CREATE TABLE revoked_users (user_id TEXT PRIMARY KEY, revoked_at REAL NOT NULL)
"""

MIGRATIONS = (BASE, REVOCATION)


def upgrade(conn) -> None:
    """Run the steps this database is missing, inside the caller's transaction."""
    version = conn.execute("PRAGMA user_version").fetchone()[0]
    if version == 0 and conn.execute("SELECT 1 FROM sqlite_master WHERE name='meta'").fetchone():
        version = 1  # made before versions were recorded
    if version > len(MIGRATIONS):
        raise RuntimeError(f"The database is at version {version}, newer than this code "
                           f"({len(MIGRATIONS)}). Run the newer code.")
    for step in MIGRATIONS[version:]:
        for statement in step.split(";"):
            conn.execute(statement)
    conn.execute(f"PRAGMA user_version = {len(MIGRATIONS):d}")
