"""
Clinical Intelligence Hub: what changed since the last visit

The front sheet of Visit Prep, from the records and nothing else. It starts from a
day the app suggests, so the person is asked nothing.
"""

from datetime import date, timedelta
from typing import Optional, TypedDict

from src.analysis.checks_with_sources import not_found
from src.analysis.flag_questions import day_text, lab_name, range_text
from src.report.lab_charts import CONVERSATION_STARTER
from src.standardization.record_categories import (
    is_flagged, lab_flag, lab_result_text, lab_test_key, newest_results, number_text, plain_number,
    unit_key,
)

_VISIT_NOTES = {"visit_summary", "provider_note"}
_DEFAULT_REACH = timedelta(days=90)
# Words the sheet's own wording never uses: it names no cause and passes no judgment.
BANNED = ("because", "caused", "due to", "suggests", "likely", "explains", "worsening", "improving")

Start = TypedDict("Start", {"day": str, "from": str, "provider": Optional[str]})


def _iso_day(value) -> Optional[str]:
    """'YYYY-MM-DD' from a date or a stored string, or None when there is no plain date."""
    try:
        return date.fromisoformat(str(value)[:10]).isoformat()
    except ValueError:
        return None


def _lab_day(lab) -> Optional[str]:
    return _iso_day(lab.get("test_date") or lab.get("date") or lab.get("collected_date"))


def visit_days(timeline: dict, today: Optional[date] = None) -> list[dict]:
    """The newest visit on file for each provider, newest first, none after today.

    A visit is a visit or provider note, or a procedure. Records that name no
    provider share one entry.
    """
    latest = (today or date.today()).isoformat()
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
    visits = visit_days(timeline, today)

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


def newest_record_day(timeline: dict, today: Optional[date] = None) -> Optional[str]:
    """The latest day in any lab, note, procedure, imaging study or medicine, not after today."""
    days = [_lab_day(lab) for lab in timeline.get("labs") or []]
    for section, fields in (
        ("notes", ("note_date",)),
        ("procedures", ("procedure_date",)),
        ("imaging", ("study_date",)),
        ("medications", ("start_date", "end_date")),
    ):
        days += [_iso_day(record.get(field)) for record in timeline.get(section) or [] for field in fields]
    latest = (today or date.today()).isoformat()
    return max((day for day in days if day and day <= latest), default=None)


def _distance(lab) -> float:
    """How far the result is past its own printed range: 0 inside it, or when it cannot be measured."""
    value = plain_number(lab)
    if value is None:
        return 0
    low, high = lab.get("reference_low"), lab.get("reference_high")
    if low is not None and value < float(low):
        return float(low) - value
    if high is not None and value > float(high):
        return value - float(high)
    return 0


def _outside(lab) -> bool:
    return _distance(lab) > 0 or is_flagged(lab_flag(lab))


def _measurable(lab) -> bool:
    """A plain number with at least one printed bound to measure it against."""
    return plain_number(lab) is not None and (
        lab.get("reference_low") is not None or lab.get("reference_high") is not None)


def _value(lab) -> dict:
    number = plain_number(lab)
    text = lab_result_text(lab) if number is None else number_text(number)
    return {"value": text, "day": _lab_day(lab)}


def _source(lab) -> Optional[dict]:
    where = lab.get("provenance") or {}
    if not where.get("source_file"):
        return None
    return {"file": where["source_file"], "page": where.get("source_page")}


def _direction(results) -> Optional[str]:
    """'lower' or 'higher' when each result, oldest first, moved that way from the one before."""
    numbers = [plain_number(lab) for lab in results]
    if len(numbers) < 2 or None in numbers:
        return None
    steps = list(zip(numbers, numbers[1:]))
    if all(after < before for before, after in steps):
        return "lower"
    if all(after > before for before, after in steps):
        return "higher"
    return None


def _run(series) -> Optional[dict]:
    """The longest stretch of three or more results, ending at the newest, that moved one way."""
    for length in range(len(series), 2, -1):
        stretch = series[:length][::-1]
        if direction := _direction(stretch):
            return {"direction": direction, "values": [_value(lab)["value"] for lab in stretch]}
    return None


def _standing(lab) -> tuple:
    """How strongly a result speaks for its day: outside, then measurable, then further out,
    then higher. The result text settles the rest, so stored order does not."""
    number = plain_number(lab)
    return (_outside(lab), _measurable(lab), _distance(lab),
            float("-inf") if number is None else number, lab_result_text(lab, include_unit=False))


def _once(results) -> list:
    """The results with one stored twice (same day, unit and result) counted once.

    The copy kept is one that can be measured, then one that names its source.
    It is flagged if any copy is; the stored records are left as they are.
    """
    def worth(lab):
        return _measurable(lab), _source(lab) is not None, _standing(lab)

    copies = {}
    for lab in results:
        key = (_lab_day(lab), unit_key(lab), lab_result_text(lab, include_unit=False))
        copies.setdefault(key, []).append(lab)

    once = []
    for group in copies.values():
        kept = max(group, key=worth)
        flags = [lab_flag(lab) for lab in group if is_flagged(lab_flag(lab))]
        if flags and not is_flagged(lab_flag(kept)):
            kept = {**kept, "flag": max(flags)}
        once.append(kept)
    return once


def lab_changes(labs: list, since: str, today: Optional[date] = None) -> dict:
    """The tests with a result on or after `since`, sorted by how they moved against their own range.

    Each result is measured against the range printed with it, and only results
    in one unit are compared. A result with no plain date cannot be placed, so
    it is left out, as is one dated after today. Results are compared day to
    day, never within a day, since nothing says which came first: each day is
    stood for by one result, an outside one first (see _standing). Where the
    result before cannot be measured, a result now outside its range is listed
    with compared False.
    """
    latest = (today or date.today()).isoformat()
    found = {"moved_away": [], "moved_toward": [], "unchanged_outside": [],
             "inside_moving": [], "no_range": []}
    tests = {}
    for lab in labs or []:
        if lab_name(lab):
            tests.setdefault(lab_test_key(lab), []).append(lab)

    for group in tests.values():
        dated = _once(lab for lab in newest_results(group)
                      if (day := _lab_day(lab)) and day <= latest)
        if not dated or _lab_day(dated[0]) < since:
            continue
        newest = _lab_day(dated[0])
        now = max((lab for lab in dated if _lab_day(lab) == newest), key=_standing)
        if not _measurable(now):
            found["no_range"].append({"name": lab_name(now), "now": _value(now),
                                      "unit": now.get("unit") or None,
                                      "flagged": is_flagged(lab_flag(now)), "source": _source(now)})
            continue

        by_day = {}
        for lab in dated:
            if unit_key(lab) == unit_key(now):
                by_day.setdefault(_lab_day(lab), []).append(lab)
        series = [max(results, key=_standing) for results in by_day.values()]
        others = sorted(((_standing(lab), _value(lab)["value"]) for lab in by_day[newest]), reverse=True)
        also = [value for value in dict.fromkeys(value for _, value in others)
                if value != _value(now)["value"]]
        before = series[1] if len(series) > 1 else None
        # First only with no earlier result in any unit, and none that has no day.
        first = all((day := _lab_day(lab)) and day >= newest for lab in newest_results(group))
        test = {"name": lab_name(now), "unit": str(now.get("unit") or ""), "range": range_text(now)}

        newest_three = series[:3][::-1]
        # A day measured only in another unit, among the newest three, breaks the sequence.
        if (len(newest_three) == 3
                and list(by_day)[:3] == list(dict.fromkeys(map(_lab_day, dated)))[:3]
                and all(_measurable(lab) and not _outside(lab) for lab in newest_three)
                and (direction := _direction(newest_three))):
            found["inside_moving"].append({**test, "values": [_value(lab) for lab in newest_three],
                                           "direction": direction, "source": _source(now)})

        compared = True
        if _outside(now):
            if before is not None and not _measurable(before):
                moved, compared = "moved_away", False
            elif before is None or not _outside(before) or _distance(now) > _distance(before):
                moved = "moved_away"
            elif _distance(now) < _distance(before):
                moved = "moved_toward"
            else:
                moved = "unchanged_outside"
        elif before is not None and _outside(before):
            moved = "moved_toward"
        else:
            continue
        found[moved].append({**test, "before": None if before is None else _value(before),
                             "now": _value(now), "also_that_day": also, "run": _run(series),
                             "first_on_file": first, "compared": compared,
                             "outside": _outside(now), "source": _source(now)})

    for lines in found.values():
        lines.sort(key=lambda line: line["name"].casefold())
    return found


def _plain(text) -> str:
    """A name as compared: case and surrounding spaces aside."""
    return str(text or "").strip().casefold()


def _plain_dose(text) -> str:
    """A dose as compared: case and every space aside, so "1000mg" is "1000 mg"."""
    return "".join(str(text or "").split()).casefold()


def _listed_once(changes) -> list:
    """The changes with one recorded more than once (name, what, day and dose) listed once.

    The record kept is the one that says the most; its text settles equals.
    """
    copies = {}
    for change in changes:
        key = (_plain(change["name"]), change["what"], change["day"], _plain_dose(change["dose"]))
        copies.setdefault(key, []).append(change)
    return [max(group, key=lambda c: (sum(bool(c[field]) for field in
                                          ("dose", "prescriber", "reason", "source")), str(c)))
            for group in copies.values()]


def _dose_changes(changes) -> list:
    """The changes with a dose that stopped the day another began told as one "changed".

    A dose on both sides carried on, so it is no change. A change needs both doses
    on file. With more than one other dose on a side, nothing says which became
    which, so they stay as recorded.
    """
    days = {}
    for change in changes:
        days.setdefault((_plain(change["name"]), change["day"]), []).append(change)

    told = []
    for group in days.values():
        doses = {what: {_plain_dose(c["dose"]) for c in group if c["what"] == what}
                 for what in ("started", "stopped")}
        new = [c for c in group if c["what"] == "started" and _plain_dose(c["dose"]) not in doses["stopped"]]
        old = [c for c in group if c["what"] == "stopped" and _plain_dose(c["dose"]) not in doses["started"]]
        if len(new) == 1 and len(old) == 1 and all(_plain_dose(c["dose"]) for c in new + old):
            group = [c for c in group if c is not new[0] and c is not old[0]]
            group.append({**new[0], "what": "changed", "before_dose": old[0]["dose"]})
        told += group
    return told


def medicine_changes(medications: list, since: str, today: Optional[date] = None) -> dict:
    """The medicines started, stopped or changed in dose on or after `since`, newest first,
    none after today.

    Also how many are active, how many of those name a prescriber, how many
    prescribers they name, and the newest change on file however old.
    """
    latest = (today or date.today()).isoformat()
    recorded, active = [], []
    for med in medications or []:
        name = med.get("name")
        if not name:
            continue
        dose = med.get("dosage") or med.get("dose") or None
        status = (med.get("status") or "unknown").lower()
        if status == "active" or (status == "unknown" and not med.get("end_date")):
            active.append((_plain(name), _plain_dose(dose), med.get("prescriber")))
        for what, field in (("started", "start_date"), ("stopped", "end_date")):
            if (day := _iso_day(med.get(field))) and day <= latest:
                recorded.append({
                    "name": name, "what": what, "day": day, "dose": dose, "before_dose": None,
                    "prescriber": med.get("prescriber") or None,
                    "reason": med.get("reason") or None,
                    "source": _source(med),
                })
    on_file = _dose_changes(_listed_once(recorded))
    # By name, then "changed", "started", "stopped"; then newest day first (a stable sort).
    on_file.sort(key=lambda c: (_plain(c["name"]), c["what"], str(c)))
    on_file.sort(key=lambda c: c["day"], reverse=True)
    newest = {key: on_file[0][key] for key in ("name", "what", "day")} if on_file else None
    return {"changes": [c for c in on_file if c["day"] >= since],
            "active": len({(name, dose) for name, dose, _ in active}),
            "prescribers": len({prescriber for _, _, prescriber in active if prescriber}),
            "with_prescriber": len({(name, dose) for name, dose, prescriber in active if prescriber}),
            "newest_on_file": newest}


# Stored strengths, weakest first; an entry with none of them ranks -1, which reads the last word.
_STRENGTHS = ("low", "mid", "high")
_STRENGTH_WORDS = ("mild", "medium", "strong", "not recorded")


def symptom_changes(symptoms: list, since: str, today: Optional[date] = None) -> dict:
    """What the person logged on or after `since`, the most entries first, none after today.

    First and last are by day, never by time within a day: a day is stood for by
    its strongest entry.
    """
    latest = (today or date.today()).isoformat()
    found, every_day = [], []
    for symptom in symptoms or []:
        entries = [
            (day, _STRENGTHS.index(e["intensity"]) if e.get("intensity") in _STRENGTHS else -1)
            for e in symptom.get("episodes") or []
            if (day := _iso_day(e.get("episode_date"))) and day <= latest
        ]
        every_day += [day for day, _ in entries]
        name = symptom.get("symptom_name") or symptom.get("name")
        recent = [entry for entry in entries if entry[0] >= since]
        if not name or not recent:
            continue
        strongest = dict(sorted(recent))  # day -> its highest rank, days in order
        by_day = list(strongest.values())
        found.append({"name": name, "entries": len(recent), "first": _STRENGTH_WORDS[by_day[0]],
                      "last": _STRENGTH_WORDS[by_day[-1]], "new": min(entries)[0] >= since})
    found.sort(key=lambda s: (-s["entries"], s["name"].casefold(), str(s)))
    return {"symptoms": found, "log_begins": min(every_day, default=None)}


def front_sheet(profile_data: dict, since: Optional[str] = None, today: Optional[date] = None) -> dict:
    """Everything the sheet says, from one stored profile, for one day."""
    today = today or date.today()
    # A list stored as None is a list with nothing in it.
    timeline = {key: value for key, value in (profile_data.get("clinical_timeline") or {}).items()
                if value is not None}
    start = suggest_start(timeline, today, since)
    day = start["day"]
    medications = timeline.get("medications", [])
    return {
        "start": start,
        "choices": visit_days(timeline, today),
        "newest_record": newest_record_day(timeline, today),
        "labs": lab_changes(timeline.get("labs", []), day, today),
        "medicines": {**medicine_changes(medications, day, today),
                      "on_file": any(med.get("name") for med in medications)},
        "symptoms": symptom_changes(timeline.get("symptoms", []), day, today),
        "not_found": not_found(timeline, today),
    }


# The printed form

_COUNT_WORDS = {3: "Three", 4: "Four", 5: "Five", 6: "Six", 7: "Seven", 8: "Eight", 9: "Nine", 10: "Ten"}
_FROM_WORDS = {
    "visit": "Your last visit on file",
    "lab": "The day of your lab results before the newest",
    "default": "No visit is on file, so this covers the last 90 days",
    "chosen": "The day you picked",
}


def _short_day(day: str) -> str:
    return f"{date.fromisoformat(day):%b %Y}"


def _line(text: str, mark: Optional[str] = None, source: Optional[str] = None) -> dict:
    return {"text": text, "mark": mark, "source": source}


def _where(source: Optional[dict]) -> Optional[str]:
    if not source:
        return None
    page = source["page"]
    return source["file"] if page is None else f"{source['file']}, p. {page}"


def _result_line(lab: dict, mark: str) -> dict:
    """A result against its range: before and now, then its run and the day's other values."""
    name, now, before, limits = lab["name"], lab["now"]["value"], lab["before"], lab["range"]
    if not lab["compared"]:
        text = (f"{name}: {now}, range {limits}. Before it: {before['value']} ({_short_day(before['day'])}). "
                "That result has no number or no range on file, so the two are not compared.")
    elif lab["first_on_file"]:
        text = f"{name}: {now}, range {limits}, first result on file."
    elif before is None:
        text = (f"{name}: {now}, range {limits}. An earlier result is on file in another unit or with no day, "
                "so the two are not compared.")
    else:
        text = f"{name}: {before['value']} → {now}, range {limits}."
    if lab["compared"] and (run := lab["run"]):
        count = len(run["values"])
        text += (f" {_COUNT_WORDS.get(count, count)} results in a row, each {run['direction']}: "
                 f"{', '.join(run['values'])}.")
    if lab["also_that_day"]:
        text += f" Also that day: {', '.join(lab['also_that_day'])}."
    return _line(text, mark, _where(lab["source"]))


def _inside_line(lab: dict) -> dict:
    values = ", ".join(f"{v['value']} ({_short_day(v['day'])})" for v in lab["values"])
    return _line(f"{lab['name']}: {values}, range {lab['range']}.", "in", _where(lab["source"]))


def _no_range_line(lab: dict) -> dict:
    value = lab["now"]["value"]
    # Only a bare number lacks its unit: any other result text already carries it.
    if lab["unit"] and plain_number({"value": value}) is not None:
        value = f"{value} {lab['unit']}"
    text = f"{lab['name']}: {value} ({_short_day(lab['now']['day'])})."
    if lab["flagged"]:
        text += " Flagged in the record."
    return _line(text, "out" if lab["flagged"] else None, _where(lab["source"]))


def _change_line(change: dict) -> dict:
    day, dose = day_text(change["day"]), change["dose"]
    if change["what"] == "changed":
        text = f"{change['name']}: dose changed {day}, {change['before_dose']} → {dose}"
    else:
        named = f"{change['name']} {dose}" if dose else change["name"]
        text = f"{named}: {change['what']} {day}"
    if change["prescriber"]:
        text += f", {change['prescriber']}"
    if change["reason"]:
        text += f', "{change["reason"]}"'
    return _line(text, source=_where(change["source"]))


def _counted(count: int, word: str) -> str:
    return f"{count} {word}" if count == 1 else f"{count} {word}s"


def _medicine_lines(found: dict, day: str) -> list:
    if not found["on_file"]:
        return [_line("No medicine is on file.")]
    lines = [_change_line(change) for change in found["changes"]] or [
        _line(f"No medicine started or stopped since {day_text(day)} in the records uploaded.")]
    text = _counted(found["active"], "active medicine")
    # With no prescriber named in the records, their number is not known: it is not "0".
    if found["prescribers"]:
        if found["with_prescriber"] < found["active"]:
            text += f", {found['with_prescriber']} of them"
        text += f" from {_counted(found['prescribers'], 'prescriber')}"
    text += "."
    if newest := found["newest_on_file"]:
        what = "dose changed" if newest["what"] == "changed" else newest["what"]
        text += f" Newest change on file: {newest['name']} {what} {day_text(newest['day'])}."
    return lines + [_line(text)]


def _symptom_line(symptom: dict) -> dict:
    if symptom["entries"] == 1:
        text = f"{symptom['name']}: 1 entry, {symptom['first']}"
    else:
        text = f"{symptom['name']}: {symptom['entries']} entries, {symptom['first']} → {symptom['last']}"
    return _line(text + (" (new)" if symptom["new"] else ""))


def _not_found_line(missing: dict) -> dict:
    check = missing["check"]
    if missing["last"]:
        text = f"{check} newer than the one on {day_text(missing['last'])}."
    elif missing["undated"]:
        text = f"{check} with a day. One is on file with no day given."
    else:
        text = f"{check}. None on file."
    text += f" The records list {missing['applies']}."
    return _line(text, source=missing["source"]["title"])


def as_text(sheet: dict, questions: list[str]) -> dict:
    """The sheet in the exact words that are printed. A section with no lines is left
    out, except Medicines."""
    start, labs, symptoms = sheet["start"], sheet["labs"], sheet["symptoms"]
    subtitle = _FROM_WORDS[start["from"]]
    if start["from"] == "visit" and start["provider"]:
        subtitle += f", with {start['provider']}"
    newest = sheet["newest_record"]
    subtitle += f" · Newest record on file: {day_text(newest)}" if newest else " · No dated records on file"

    log_note = None
    if symptoms["log_begins"]:
        log_note = f"The log begins {day_text(symptoms['log_begins'])}. Nothing earlier was written down."
    sections = [
        ("Results that moved away from their range",
         [_result_line(lab, "out") for lab in labs["moved_away"]], None),
        ("Outside its range, unchanged",
         [_result_line(lab, "out") for lab in labs["unchanged_outside"]], None),
        ("Inside the range, moving the same way three times",
         [_inside_line(lab) for lab in labs["inside_moving"]],
         "No result is flagged on its own. All three moved the same way, so it is listed."),
        ("Results that moved toward their range",
         [_result_line(lab, "out" if lab["outside"] else "in") for lab in labs["moved_toward"]], None),
        ("No range printed", [_no_range_line(lab) for lab in labs["no_range"]], None),
        ("Medicines", _medicine_lines(sheet["medicines"], start["day"]),
         "A change of dose is listed only when the records give the day it changed."),
        ("What you wrote down", [_symptom_line(s) for s in symptoms["symptoms"]], log_note),
        ("Looked for and not found in the records uploaded",
         [_not_found_line(missing) for missing in sheet["not_found"]],
         "It may have been done somewhere whose records were not uploaded."),
        ("Three things to ask", [_line(question) for question in questions[:3]], None),
    ]
    return {
        "title": f"Since {day_text(start['day'])}",
        "subtitle": subtitle,
        "sections": [{"heading": heading, "lines": lines, "note": note}
                     for heading, lines, note in sections if lines],
        "closing": CONVERSATION_STARTER,
    }
