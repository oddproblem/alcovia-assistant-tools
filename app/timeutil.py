"""Dates and times. "Now" comes from data/meta.json, never from the system clock."""
from datetime import date, datetime, timedelta, timezone

# Asia/Kolkata has no daylight saving, so a fixed offset is exact.
IST = timezone(timedelta(hours=5, minutes=30))


def parse_datetime(text: str) -> datetime:
    """ISO-8601 datetime. Accepts a trailing 'Z'. May return a naive datetime."""
    return datetime.fromisoformat(text.strip().replace("Z", "+00:00"))


def to_ist_string(dt: datetime) -> str:
    return dt.astimezone(IST).isoformat(timespec="seconds")


def parse_date(text: str) -> date:
    """ISO date (2026-12-17) or day-first date (17/12/2026), as found in the data."""
    text = text.strip()
    if "/" in text:
        day, month, year = (int(p) for p in text.split("/"))
        return date(year, month, day)
    return date.fromisoformat(text)
