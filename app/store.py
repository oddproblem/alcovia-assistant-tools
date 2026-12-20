"""Loads the JSON files, cleans them once, and keeps the live state.

All data fixes live here, so the tools only ever see clean records.
Actions are appended to actions_log.jsonl and replayed on start-up,
so a restart keeps every reschedule.
"""
import json
import threading
from collections import defaultdict
from datetime import datetime
from pathlib import Path

from .timeutil import IST, parse_date, parse_datetime


def norm_id(value) -> str:
    return str(value).strip().upper()


def clean_name(name: str) -> str:
    """' aarav khanna' -> 'Aarav Khanna'. Words that already have capitals are kept as written."""
    words = name.split()
    return " ".join(w[:1].upper() + w[1:] if w.islower() else w for w in words)


def blank_to_none(value):
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    return value


class Store:
    def __init__(self, data_dir: Path, log_path: Path):
        self.data_dir = Path(data_dir)
        self.log_path = Path(log_path)
        self.lock = threading.Lock()
        self.warnings: list[str] = []
        self.load()

    # ---------- loading ----------

    def _read(self, name):
        with open(self.data_dir / name, encoding="utf-8") as f:
            return json.load(f)

    def load(self):
        """Read the original files, clean them, then replay the action log."""
        meta = self._read("meta.json")
        self.now: datetime = parse_datetime(meta["now"])

        self.students = {}
        for s in self._read("students.json"):
            sid = norm_id(s["student_id"])
            self.students[sid] = {
                **s,
                "student_id": sid,
                "name": clean_name(s["name"]),
                "coach_id": norm_id(s["coach_id"]),
                "parent_ids": [norm_id(p) for p in s["parent_ids"]],
            }

        self.parents = {}
        for p in self._read("parents.json"):
            pid = norm_id(p["parent_id"])
            self.parents[pid] = {**p, "parent_id": pid, "student_ids": [norm_id(x) for x in p["student_ids"]]}

        self.coaches = {}
        for c in self._read("coaches.json"):
            cid = norm_id(c["coach_id"])
            self.coaches[cid] = {**c, "coach_id": cid, "student_ids": [norm_id(x) for x in c["student_ids"]]}

        self.roadmaps = {norm_id(r["student_id"]): r for r in self._read("roadmaps.json")}

        self.sessions = {}
        for raw in self._read("sessions.json"):
            sid = norm_id(raw["session_id"])
            if sid in self.sessions:
                self.warnings.append(f"duplicate session {sid} ignored")
                continue
            self.sessions[sid] = {
                **raw,
                "session_id": sid,
                "student_id": norm_id(raw["student_id"]),
                "start": parse_datetime(raw["start"]),  # aware; mixed Z and +05:30 in the file
                "internal_note": blank_to_none(raw.get("internal_note")),
                "summary_for_family": blank_to_none(raw.get("summary_for_family")),
            }

        self.progress = sorted(
            (
                {
                    "log_id": p["log_id"],
                    "student_id": norm_id(p["student_id"]),  # one row says 'st003'
                    "date": parse_date(p["date"]),  # some rows are DD/MM/YYYY
                    "text": p["text"],
                }
                for p in self._read("progress_logs.json")
            ),
            key=lambda p: (p["date"], p["log_id"]),
        )

        self.faqs, self.superseded_faqs = self._dedupe_faqs(self._read("faqs.json"))

        self.actions: list[dict] = []
        self.reschedules = defaultdict(int)  # (student_id, "YYYY-MM") -> moves made that month
        self._replay_log()

    @staticmethod
    def _dedupe_faqs(faqs):
        """Some questions appear twice with different answers. The newest one wins."""
        latest = {}
        for f in faqs:
            key = " ".join(f["question"].lower().split())
            if key not in latest or f["updated_at"] > latest[key]["updated_at"]:
                latest[key] = f
        kept_ids = {f["faq_id"] for f in latest.values()}
        superseded = [f["faq_id"] for f in faqs if f["faq_id"] not in kept_ids]
        kept = [f for f in faqs if f["faq_id"] in kept_ids]
        return kept, superseded

    def _replay_log(self):
        if not self.log_path.exists():
            return
        with open(self.log_path, encoding="utf-8") as f:
            for line in f:
                if line.strip():
                    self._apply(json.loads(line))

    def _apply(self, entry: dict):
        self.actions.append(entry)
        if entry["tool"] == "reschedule_session":
            session = self.sessions[entry["result"]["session_id"]]
            session["start"] = parse_datetime(entry["result"]["start"])
            month = parse_datetime(entry["ts"]).astimezone(IST).strftime("%Y-%m")
            self.reschedules[(session["student_id"], month)] += 1

    # ---------- writing ----------

    def record(self, tool: str, caller, args: dict, result: dict) -> dict:
        """Append one successful action to the log and apply it to the live state."""
        entry = {
            "ts": self.now.isoformat(),
            "tool": tool,
            "caller_id": caller.id,
            "role": caller.role,
            "args": args,
            "result": result,
        }
        with open(self.log_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry) + "\n")
        self._apply(entry)
        return entry

    def next_id(self, tool: str, prefix: str) -> str:
        count = sum(1 for a in self.actions if a["tool"] == tool)
        return f"{prefix}-{count + 1:04d}"

    def reset(self):
        """Back to the original files, with an empty action log."""
        self.log_path.write_text("", encoding="utf-8")
        self.warnings = []
        self.load()
