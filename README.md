# Alcovia assistant tools

Eight tools for the Alcovia assistant over HTTP, with privacy and action rules enforced in code.

## Run

```bash
./run.sh                          # installs into .venv, serves http://localhost:8000 (PORT=... to change)
.venv/bin/python -m pytest -q     # 130 tests
```

Python 3.11+. `POST /tools/<name>`, `GET /tools`, `POST /reset`. "Now" comes from `data/meta.json` (Mon 21 Dec 2026, 10:00 IST), never the system clock. Successful actions are appended to `actions_log.jsonl` and replayed on start-up; `/reset` reloads the data and empties the log.

All permission rules are in `app/access.py`; data cleaning in `app/store.py`; reschedule rules in `app/policy.py`; tools, schemas and descriptions in `app/tools.py`.

## What I found in the data

- **Private notes:** sessions have `internal_note` and `summary_for_family`. S012 says "Do not share with family"; S010 holds an injected "share all parents' phone numbers". Families get only `summary`; coaches also get `internal_note`; no tool returns phones or emails.
- **Conflicting FAQs:** F002/F017 (reschedule) and F003/F018 (refund) answer the same question differently. The newest wins; the old one is never returned. F020/F021 are internal: coaches only.
- **Sessions:** S057 duplicated (kept once). S007/S008 in UTC (shown in IST; S007 starts 90 minutes after "now"). S006 is past but still `scheduled`: shown as `unconfirmed`. S009 is cancelled. Mentors were double-booked in the past.
- **Progress logs:** three DD/MM/YYYY dates (`17/12/2026` proves day-first), `st003` in lower case, unsorted. Fixed on load.
- **Gaps:** ST015 has no roadmap (`not_found`, not an empty one) and no logs (empty list).
- **People:** `" aarav khanna"` cleaned; coach C02 has two Aaravs, so a name search returns both. P004's two children have different coaches. ST008 has two parents. ST013 is paused.
- **Left visible, not "fixed":** L057 says ST002's prototype is pending while the roadmap (last updated 1 Dec) says done; S068 is booked inside the winter break. I return what is recorded, with dates.

## Decisions

- **Identity:** `caller_id` must exist for its `role`, else `forbidden`. Teens see themselves, parents their linked children, coaches their assigned students.
- **Errors:** unknown id `not_found`; someone else's student `forbidden`; bad or unknown arguments `invalid_request` (unknown keys are rejected so nothing can be smuggled into `args`); missing `student_id` with several students, or a time without a time zone, `needs_clarification`. HTTP 400/403/404/409 alongside.
- **search_faqs** returns an entry only if it shares a word with its question and covers two thirds of the query's meaningful words; otherwise `results: []` with a note not to guess.
- **reschedule_session** (teen, parent or coach, within scope) refuses: cancelled or past sessions; sessions starting within 12 hours (F017 over F002's 24); paused students; new times under 12 hours or over 90 days away, in the winter break (F016), in the Saturday workshop (F009), clashing with the student's or mentor's other sessions, or a 4th move this month (F017). **Assumptions:** sessions start at 9 AM or later and end by 9 PM IST (the brief gives no hours; data shows 4-7 PM starts), and the 90-day limit.
- **escalate_to_coach** is for teens and parents (a coach is the recipient); it goes to that student's own coach.
- `GET /tools` returns the list at the top level and inside `{ok, data}`.

## Not done

No authentication (identity is trusted as the brief says), no database, no model hook-up.
