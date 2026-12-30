"""
Clinical Intelligence Hub: what changed since the last visit

The front sheet of Visit Prep, from the records and nothing else. It starts from a
day the app suggests, so the person is asked nothing.
"""

from datetime import date, timedelta
from typing import Optional, TypedDict

_VISIT_NOTES = {"visit_summary", "provider_note"}
_DEFAULT_REACH = timedelta(days=90)

Start = TypedDict("Start", {"day": str, "from": str, "provider": Optional[str]})


def _iso_day(value) -> Optional[str]:
    """'YYYY-MM-DD' from a date or a stored string, or None when there is no plain date."""
    try:
        return date.fromisoformat(str(value)[:10]).isoformat()
    except ValueError:
        return None


def _lab_day(lab) -> Optional[str]:
    return _iso_day(lab.get("test_date") or lab.get("date") or lab.get("collected_date"))


def visit_days(timeline: dict) -> list[dict]:
    """The newest visit on file for each provider, newest first, none after today.

    A visit is a visit or provider note, or a procedure. Records that name no
    provider share one entry.
    """
    return _visits_until(timeline, date.today().isoformat())


def _visits_until(timeline: dict, latest: str) -> list[dict]:
    visits = [
        (note.get("note_date"), note.get("provider"))
        for note in timeline.get("notes") or []
        if note.get("note_type") in _VISIT_NOTES
    ] + [
        (procedure.get("procedure_date"), procedure.get("provider"))
        for procedure in timeline.get("procedures") or []
    ]
    dated = [(day, provider or None) for value, provider in visits
             if (day := _iso_day(value)) and day <= latest]
    # On one day, a visit that names its provider comes before one that does not.
    dated.sort(key=lambda visit: (visit[0], visit[1] is not None), reverse=True)

    newest = {}
    for day, provider in dated:
        newest.setdefault(provider, day)
    return [{"day": day, "provider": provider} for provider, day in newest.items()]


def suggest_start(timeline: dict, today: date, chosen: Optional[str] = None) -> Start:
    """The day the sheet starts from, and where that day came from.

    A chosen day wins unless it is malformed or ahead of today. Otherwise the
    newest visit, then the lab day before the newest, then 90 days back.
    """
    latest = today.isoformat()
    visits = _visits_until(timeline, latest)

    picked = _iso_day(chosen) if chosen and len(chosen) == 10 else None
    if picked and picked <= latest:
        provider = next((v["provider"] for v in visits if v["day"] == picked), None)
        return {"day": picked, "from": "chosen", "provider": provider}

    if visits:
        return {"day": visits[0]["day"], "from": "visit", "provider": visits[0]["provider"]}

    lab_days = sorted(
        {day for lab in timeline.get("labs") or [] if (day := _lab_day(lab)) and day <= latest}
    )
    if len(lab_days) > 1:
        return {"day": lab_days[-2], "from": "lab", "provider": None}

    return {"day": (today - _DEFAULT_REACH).isoformat(), "from": "default", "provider": None}


def newest_record_day(timeline: dict) -> Optional[str]:
    """The latest day in any lab, note, procedure, imaging study or medicine, not after today."""
    days = [_lab_day(lab) for lab in timeline.get("labs") or []]
    for section, fields in (
        ("notes", ("note_date",)),
        ("procedures", ("procedure_date",)),
        ("imaging", ("study_date",)),
        ("medications", ("start_date", "end_date")),
    ):
        days += [_iso_day(record.get(field)) for record in timeline.get(section) or [] for field in fields]
    latest = date.today().isoformat()
    return max((day for day in days if day and day <= latest), default=None)
