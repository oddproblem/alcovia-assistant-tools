"""Turn the JSON files into the database, cleaning known problems and rejecting the rest.

    python -m app.migrate [data_dir] [db_path]     rebuild (this discards recorded actions)

Fixed silently: id case, name spacing, day-first dates, mixed time zones, blank notes,
exact duplicate sessions, links listed by only one side (they grant no access).
Rejected (nothing is written): missing fields, unreadable or zone-less times,
references to unknown records, duplicate ids that disagree, two live FAQs
asking the same question.
"""
import json
import sys
from pathlib import Path

from .timeutil import IST, parse_date, parse_datetime

# Tables filled from the data files, children before parents. Revocations are not data and stay.
DATA_TABLES = ("pending", "actions", "faqs", "progress", "sessions", "roadmaps",
               "coach_students", "parent_links", "student_parents", "students", "users", "meta")


class DataError(Exception):
    pass


def norm_id(value) -> str:
    return str(value).strip().upper()


def clean_name(name: str) -> str:
    """' aarav khanna' -> 'Aarav Khanna'. Words that already have capitals are kept as written."""
    return " ".join(w[:1].upper() + w[1:] if w.islower() else w for w in name.split())


def blank_to_none(value):
    return None if value is None or (isinstance(value, str) and not value.strip()) else value


def aware(text: str):
    dt = parse_datetime(text)
    if dt.tzinfo is None:
        raise ValueError(f"'{text}' has no time zone")
    return dt


def is_loaded(conn) -> bool:
    return conn.execute("SELECT 1 FROM meta").fetchone() is not None


def load(conn, data_dir: Path) -> None:
    """Replace the data with what is in the files, inside the caller's transaction."""
    data_dir = Path(data_dir)
    for table in DATA_TABLES:
        conn.execute(f"DELETE FROM {table}")  # noqa: S608  # nosec B608

    problems = []

    def read(name):
        return json.loads((data_dir / name).read_text(encoding="utf-8"))

    def each(name, load_row):
        for number, row in enumerate(read(name), 1):
            try:
                load_row(row)
            except Exception as exc:  # collect every bad row, then reject the lot
                problems.append(f"{name} row {number}: {exc!r}")

    def insert(table, *values):
        # The table name is always a constant from this file; values are bound parameters.
        conn.execute(f"INSERT INTO {table} VALUES ({','.join('?' * len(values))})", values)  # noqa: S608  # nosec B608

    conn.execute("INSERT INTO meta VALUES ('now', ?)", (aware(read("meta.json")["now"]).isoformat(),))

    def student(s):
        sid = norm_id(s["student_id"])
        insert("students", sid, clean_name(s["name"]), s["grade"], norm_id(s["coach_id"]), s["status"])
        insert("users", sid, "teen")
        for parent in s["parent_ids"]:
            insert("student_parents", sid, norm_id(parent))

    def parent(p):
        pid = norm_id(p["parent_id"])
        insert("users", pid, "parent")
        for sid in p["student_ids"]:
            insert("parent_links", pid, norm_id(sid))

    def coach(c):
        cid = norm_id(c["coach_id"])
        insert("users", cid, "coach")
        for sid in c["student_ids"]:
            insert("coach_students", cid, norm_id(sid))

    def roadmap(r):
        insert("roadmaps", norm_id(r["student_id"]), r["updated_at"], json.dumps(r["goals"]))

    seen_sessions = {}

    def session(raw):
        row = (norm_id(raw["session_id"]), norm_id(raw["student_id"]), raw["type"], raw.get("mentor_id"),
               raw.get("mentor_name"), aware(raw["start"]).astimezone(IST).isoformat(timespec="seconds"),
               raw["duration_min"], raw["status"], blank_to_none(raw.get("internal_note")),
               blank_to_none(raw.get("summary_for_family")))
        if row[0] in seen_sessions:
            if seen_sessions[row[0]] != row:
                raise DataError(f"session {row[0]} appears twice with different contents")
            return
        seen_sessions[row[0]] = row
        insert("sessions", *row)

    def progress(p):
        insert("progress", p["log_id"], norm_id(p["student_id"]), parse_date(p["date"]).isoformat(), p["text"])

    each("students.json", student)
    each("parents.json", parent)
    each("coaches.json", coach)
    each("roadmaps.json", roadmap)
    each("sessions.json", session)
    each("progress_logs.json", progress)

    faqs = read("faqs.json")
    ids = {f["faq_id"] for f in faqs}
    superseded = {f["supersedes"] for f in faqs if f.get("supersedes")}
    problems += [f"faqs.json: supersedes unknown entry {x}" for x in sorted(superseded - ids)]
    questions = {}
    for f in faqs:
        if f["faq_id"] in superseded:
            continue
        key = " ".join(f["question"].lower().split())
        if key in questions:
            problems.append(f"faqs.json: {questions[key]} and {f['faq_id']} ask the same question; "
                            "add 'supersedes' to the newer one")
        questions[key] = f["faq_id"]
        try:
            insert("faqs", f["faq_id"], f["question"], f["answer"], f["updated_at"], f["audience"])
        except Exception as exc:
            problems.append(f"faqs.json {f['faq_id']}: {exc!r}")

    coaches = "SELECT user_id FROM users WHERE role='coach'"
    parents = "SELECT user_id FROM users WHERE role='parent'"
    for label, sql in (
        ("student with unknown coach",
         f"SELECT student_id FROM students WHERE coach_id NOT IN ({coaches})"),  # noqa: S608  # nosec B608
        ("unknown parent listed for student",
         f"SELECT student_id FROM student_parents WHERE parent_id NOT IN ({parents})"),  # noqa: S608  # nosec B608
        ("parent linked to unknown student",
         "SELECT parent_id FROM parent_links WHERE student_id NOT IN (SELECT student_id FROM students)"),
        ("coach assigned unknown student",
         "SELECT coach_id FROM coach_students WHERE student_id NOT IN (SELECT student_id FROM students)"),
    ):
        problems += [f"{label}: {row[0]}" for row in conn.execute(sql)]

    if problems:
        raise DataError("Data rejected:\n  " + "\n  ".join(problems))


def main() -> None:
    from .db import Database

    root = Path(__file__).resolve().parent.parent
    data_dir = Path(sys.argv[1]) if len(sys.argv) > 1 else root / "data"
    db_path = Path(sys.argv[2]) if len(sys.argv) > 2 else root / "alcovia.db"
    Database(data_dir, db_path).reset()
    print(f"Built {db_path} from {data_dir}")


if __name__ == "__main__":
    main()
