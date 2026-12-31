"""
Clinical Intelligence Hub: what changed since the last visit

The front sheet of Visit Prep, from the records and nothing else. It starts from a
day the app suggests, so the person is asked nothing.
"""

import math
import re
from calendar import monthrange
from datetime import date, timedelta
from functools import lru_cache
from typing import Optional, TypedDict

from src.analysis.checks_with_sources import not_found
from src.analysis.flag_questions import CRITICAL, critical_note, day_text, in_order, lab_name, on_day, own_goal, range_text
from src.report.lab_charts import CONVERSATION_STARTER
from src.standardization.loinc import LOINCDatabase, units_confirm
from src.standardization.record_categories import (
    is_flagged, lab_flag, lab_result_text, lab_test_key, mark_text, marked_critical, matches_test, newest_results,
    number_text, plain_number, result_day, unit_key,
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
    """The latest day in any list of records, not after today. The person's own symptom entries are no record."""
    days = [_lab_day(lab) for lab in timeline.get("labs") or []]
    for section, fields in (
        ("notes", ("note_date",)),
        ("procedures", ("procedure_date",)),
        ("imaging", ("study_date",)),
        ("medications", ("start_date", "end_date")),
        ("vitals", ("measurement_date",)),
        ("diagnoses", ("date_diagnosed",)),
        ("allergies", ("date_reported",)),
        ("genetics", ("test_date",)),
    ):
        days += [_iso_day(record.get(field)) for record in timeline.get(section) or [] for field in fields]
    latest = (today or date.today()).isoformat()
    return max((day for day in days if day and day <= latest), default=None)


def _bounds(lab) -> tuple:
    """The range stored with a result, as numbers. One with a bound that is no number is no range."""
    try:
        low, high = (None if bound in (None, "") else float(bound)
                     for bound in (lab.get("reference_low"), lab.get("reference_high")))
    except (TypeError, ValueError):
        return None, None
    if not all(bound is None or math.isfinite(bound) for bound in (low, high)):
        return None, None
    return low, high


def _with_printed_ranges(labs: list) -> list:
    """Copies of the results that keep a range only when it can only be the record's.

    The app fills in a range of its own where a record gave none. A result says
    whose range it carries in "reference_range_source"; one saved before that was
    written down does not, and there a range equal to the one the app would have
    filled in may be either's. A range that is or may be the app's is moved to
    "app_range", so nothing is measured against it; "app_filled" is True when it is
    known to be the app's.

    "critical" is the mark and the note of a result marked critical, else empty. It is
    read here, since what a bare "C" means goes by the range on file.
    """
    table = LOINCDatabase()
    by_name = lru_cache(maxsize=None)(table.lookup)
    read = []
    for lab in labs:
        low, high = _bounds(lab)
        lab = {**lab, "reference_low": low, "reference_high": high}
        lab["critical"] = (mark_text(lab), critical_note(lab)) if marked_critical(lab) else ()
        source = lab.get("reference_range_source")
        if (low, high) != (None, None) and source != "record":
            code = lab.get("loinc_code")
            known = table.lookup_by_code(code) if code else by_name(lab_name(lab))
            if source == "app" or (
                    known and units_confirm(lab.get("unit"), known["unit"])
                    and (low, high) == (known["reference_low"], known["reference_high"])):
                lab.update(app_range=range_text(lab), app_filled=source == "app",
                           reference_low=None, reference_high=None)
        read.append(lab)
    return read


def _measurable(lab) -> bool:
    """A plain number with at least one printed bound to measure it against."""
    return plain_number(lab) is not None and (
        lab.get("reference_low") is not None or lab.get("reference_high") is not None)


def _side(lab) -> int:
    """Where the result stands: -1 below its own printed range, 1 above it, 0 inside it or not measurable."""
    if not _measurable(lab):
        return 0
    value, low, high = plain_number(lab), lab.get("reference_low"), lab.get("reference_high")
    if low is not None and value < low:
        return -1
    return 1 if high is not None and value > high else 0


def _distance(lab) -> float:
    """How far past its range the result is, rounded so that float noise never decides."""
    side = _side(lab)
    if not side:
        return 0
    return round(abs(plain_number(lab) - lab["reference_low" if side < 0 else "reference_high"]), 9)


def _outside(lab) -> bool:
    """Outside by its number. The record's flag decides only where the number cannot be measured."""
    return _side(lab) != 0 if _measurable(lab) else is_flagged(lab_flag(lab))


def _value(lab) -> dict:
    number = plain_number(lab)
    if number is None:
        # A result made of words has no unit: "Negative", never "Negative mg/dL".
        bare = lab_result_text(lab, include_unit=False)
        text = lab_result_text(lab) if re.match(r"\W*\d", bare) else bare
    else:
        text = number_text(number)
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
    then flagged, then higher. The result text settles the rest, so stored order does not."""
    number = plain_number(lab)
    return (_outside(lab), _measurable(lab), _distance(lab), is_flagged(lab_flag(lab)),
            float("-inf") if number is None else number, lab_result_text(lab, include_unit=False))


def _once(results) -> list:
    """The results with one stored twice (same day, unit and result) counted once.

    The copy kept is one that can be measured, then one with a stored range, then
    one that names its source, then one whose range may still be the record's.
    It is flagged, or marked critical, if any copy is; the stored records are left as they are.
    """
    def worth(lab):
        return _measurable(lab), _why_not_sorted(lab) != "no_range", _source(lab) is not None, \
            not lab.get("app_filled"), _standing(lab)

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
        kept = {**kept, "critical": max(lab["critical"] for lab in group)}
        once.append(kept)
    return once


def _why_not_sorted(lab) -> Optional[str]:
    """Why a result is listed without comparison, or None when it is sorted by its range."""
    if lab.get("app_range"):
        return "app_range"
    if lab["reference_low"] is None and lab["reference_high"] is None:
        return "no_range"
    if plain_number(lab) is None:
        return "not_a_number"
    return "flagged_inside" if is_flagged(lab_flag(lab)) and not _outside(lab) else None


def _is_first(now, group: list, labs: list) -> bool:
    """Whether no earlier result that may be of the test is on file, in any unit or under any code or
    longer or shorter name, and none without a day."""
    name, newest = lab_name(now), _lab_day(now)
    same_name = [lab for lab in labs if lab_test_key({"name": lab_name(lab)}) == lab_test_key({"name": name})
                 or matches_test(lab, name) or matches_test(now, lab_name(lab))]
    return all((day := _lab_day(lab)) and day >= newest for lab in newest_results(group + same_name))


def _same_result(lab, other) -> bool:
    """Whether two entries of one test hold one result. A copy may lack its unit."""
    def said(entry):
        return lab_test_key(entry), _lab_day(entry), lab_result_text(entry, include_unit=False)

    return said(lab) == said(other) and (unit_key(lab) == unit_key(other) or not unit_key(lab) or not unit_key(other))


def _before(lab) -> dict:
    """The value of the result before, with its mark when the records mark it critical."""
    return {**_value(lab), "marked": lab["critical"][0]} if lab["critical"] else _value(lab)


def _told_alone(lab) -> dict:
    """What a line says of a result marked critical that stands by itself, beside nothing and against no range."""
    return {"name": lab_name(lab) or "Unknown", "result": lab_result_text(lab), "on": on_day(lab),
            "also_that_day": [], "source": _source(lab), "was": None}


def lab_changes(labs: list, since: str, today: Optional[date] = None, order=None) -> dict:
    """The tests with a result on or after `since`, sorted by how they moved against their own range.

    Each result is measured against the range printed with it, and only results
    in one unit are compared. A range that may be the app's own is not one the
    record printed (see _with_printed_ranges). A result with no plain date cannot
    be placed, so it is left out, as is one dated after today. Results are
    compared day to day, never within a day, since nothing says which came first:
    each day is stood for by one result, an outside one first (see _standing).
    Where the result before cannot be measured, a result now outside its range is
    listed with compared False. What has a range that may be the app's own is in
    "app_range", and what else cannot be sorted is in "not_sorted".

    A test whose newest result is marked critical is in "critical" and in no other
    list; "was" names the one it would be in. With it stands every other result the
    printout gives a critical note, whatever its day. order: flag_questions.in_order.
    """
    order = in_order({"labs": labs} if order is None else order)
    latest = (today or date.today()).isoformat()
    found = {"moved_away": [], "moved_toward": [], "unchanged_outside": [],
             "inside_moving": [], "app_range": [], "not_sorted": []}
    critical, told = [], []
    labs = _with_printed_ranges([lab for lab in labs or [] if lab_name(lab)])
    tests = {}
    for lab in labs:
        tests.setdefault(lab_test_key(lab), []).append(lab)

    for group in tests.values():
        dated = _once(lab for lab in newest_results(group)
                      if (day := _lab_day(lab)) and day <= latest)
        if not dated or _lab_day(dated[0]) < since:
            continue
        newest = _lab_day(dated[0])
        now = max((lab for lab in dated if _lab_day(lab) == newest),
                  key=lambda lab: (bool(lab["critical"]), _standing(lab)))
        by_day = {}
        for lab in dated:
            if unit_key(lab) == unit_key(now):
                by_day.setdefault(_lab_day(lab), []).append(lab)
        others = sorted(((_standing(lab), _value(lab)["value"]) for lab in by_day[newest]), reverse=True)
        marks = {_value(lab)["value"]: f", marked {lab['critical'][0]}" for lab in by_day[newest] if lab["critical"]}
        also = [value + marks.get(value, "") for value in dict.fromkeys(value for _, value in others)
                if value != _value(now)["value"]]
        test = {"name": lab_name(now), "unit": str(now.get("unit") or ""),
                "range": now.get("app_range") or range_text(now), "now": _value(now),
                "also_that_day": also, "source": _source(now)}

        if now["critical"]:
            mark, note = now["critical"]
            test.update(marked=mark, note=note, on_day=newest)
            told += by_day[newest]
            if own_goal(now, order):  # the range printed for people without the medicine says nothing here
                critical.append({**test, **_told_alone(now), "also_that_day": also})
                continue

        series = [now] + [max(results, key=_standing) for day, results in by_day.items() if day != newest]
        why = _why_not_sorted(now)
        if why == "app_range":
            # Two measured values side by side, judged by no range; words are not measured.
            before = next((lab for lab in series[1:] if plain_number(lab) is not None), None)
            found["app_range"].append({
                **test, "flagged": is_flagged(lab_flag(now)), "app_filled": now["app_filled"],
                "before": _before(before) if before and plain_number(now) is not None else None})
            continue
        if why:
            if why == "not_a_number":  # its unit is printed with the range
                test["now"] = {**test["now"], "value": lab_result_text(now, include_unit=False)}
            found["not_sorted"].append({**test, "why": why, "flagged": is_flagged(lab_flag(now))})
            continue

        before = series[1] if len(series) > 1 else None
        # The newest days in a row that can be measured in this unit; any other day on file ends them.
        in_a_row = []
        for lab, day in zip(series, dict.fromkeys(map(_lab_day, dated))):
            if _lab_day(lab) != day or not _measurable(lab):
                break
            in_a_row.append(lab)

        newest_three = in_a_row[:3][::-1]
        if (len(newest_three) == 3
                and not any(_outside(lab) or is_flagged(lab_flag(lab)) for lab in newest_three)
                and (direction := _direction(newest_three))):
            found["inside_moving"].append({**test, "values": [_value(lab) for lab in newest_three],
                                           "direction": direction})

        compared, crossed = True, None
        if _outside(now):
            if before is not None and not _measurable(before):
                moved, compared = "moved_away", False
            elif before is not None and _side(before) == -_side(now):
                moved, crossed = "moved_away", "up" if _side(now) > 0 else "down"
            elif before is None or not _outside(before) or _distance(now) > _distance(before):
                moved = "moved_away"
            elif _distance(now) < _distance(before):
                moved = "moved_toward"
            else:
                moved = "unchanged_outside"
        elif before is not None and _outside(before) and not before.get("app_range"):
            moved = "moved_toward"
        else:
            continue
        found[moved].append({**test, "before": None if before is None else _before(before),
                             "before_app_range": bool(before and before.get("app_range")),
                             "before_app_filled": bool(before and before.get("app_filled")),
                             "run": _run(in_a_row), "crossed": crossed,
                             "first_on_file": before is None and _is_first(now, group, labs),
                             "compared": compared, "outside": _outside(now)})

    for section, lines in found.items():
        critical += [{**line, "was": section} for line in lines if line.get("marked")]
        found[section] = sorted((line for line in lines if not line.get("marked")), key=lambda line: line["name"].casefold())
    for lab in (results[0] for results in order.to_judge()):
        if (note := critical_note(lab)) and not any(_same_result(lab, line) for line in told):
            critical.append({**_told_alone(lab), "marked": mark_text(lab), "note": note, "on_day": result_day(lab)[:10]})
    # What needs a call first, then the newest day, then by name (stable sorts).
    critical.sort(key=lambda line: line["name"].casefold())
    critical.sort(key=lambda line: (bool(line["note"]), line["on_day"]), reverse=True)
    return {"critical": critical, **found}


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


def _known_by_year(day: str) -> bool:
    return day.endswith("-01-01")


def medicine_day_text(day: str) -> str:
    """A medicine's day in words, no more exact than its record may have given it.

    A record often gives only a month or a year, and that is stored as its first
    day. So a first of the month reads "October 2025", and January 1 reads "2025".
    """
    if _known_by_year(day):
        return day[:4]
    return f"{date.fromisoformat(day):%B %Y}" if day.endswith("-01") else day_text(day)


def _last_it_can_be(day: str) -> str:
    """The latest day a medicine's stored day may stand for: the end of its year or month."""
    if _known_by_year(day):
        return f"{day[:4]}-12-31"
    if day.endswith("-01"):
        return f"{day[:8]}{monthrange(int(day[:4]), int(day[5:7]))[1]}"
    return day


def _without_renewals(recorded: list) -> list:
    """The changes without the two halves of a course that carried on at the same dose.

    A course that ended the day another of the same name and dose began was
    renewed, so it neither stopped nor started. A course that began and ended on
    one day is not a renewal of itself. Two with no dose on file, or that share
    only a year, stay as recorded: nothing says the course carried on unchanged.
    """
    days = {}
    for change in recorded:
        key = (_plain(change["name"]), _plain_dose(change["dose"]), change["day"])
        days.setdefault(key, []).append(change)

    kept = []
    for (_, dose, day), group in days.items():
        others = {change["what"] == "started" for change in group if not change["one_day"]}
        for change in group:
            # A start is no start when an earlier course ended that day; a stop is none when one goes on.
            if not dose or _known_by_year(day) or (change["what"] != "started") not in others:
                kept.append(change)
    return kept


def _dose_changes(changes) -> list:
    """The changes with a dose that ended the day another began told as one "changed".

    A dose on both sides carried on, so it is no change. A change needs both doses
    on file. With more than one other dose on a side, nothing says which became
    which, so they stay as recorded; so do two that share only a year.
    """
    days = {}
    for change in changes:
        days.setdefault((_plain(change["name"]), change["day"]), []).append(change)

    told = []
    for (_, day), group in days.items():
        begun = {_plain_dose(c["dose"]): c for c in group if c["what"] == "started"}
        ended = {_plain_dose(c["dose"]): c for c in group if c["what"] != "started"}
        new, old = begun.keys() - ended.keys(), ended.keys() - begun.keys()
        if len(new) == 1 and len(old) == 1 and all(new | old) and not _known_by_year(day):
            started, before = begun[new.pop()], ended[old.pop()]
            group = [c for c in group if _plain_dose(c["dose"]) not in
                     (_plain_dose(started["dose"]), _plain_dose(before["dose"]))]
            group.append({**started, "what": "changed", "before_dose": before["dose"]})
        told += group
    return told


# A status that says a medicine ended.
_STOPPED = {"discontinued", "stopped", "completed", "ended", "inactive"}


def _days_of(med) -> tuple:
    return _iso_day(med.get("start_date")), _iso_day(med.get("end_date"))


def _dose_of(med) -> Optional[str]:
    """The dose on file; one that is only spaces is none."""
    return next((dose for dose in (med.get("dosage"), med.get("dose")) if _plain_dose(dose)), None)


def _without_days(entries: list, latest: str) -> tuple:
    """The medicines (name and dose) with an entry that has no day at all, and those with an
    ended entry that has no stop day.

    Counted entry by entry, since an older course says nothing of a newer one. An
    entry is passed over only when another of the same medicine reads as a copy of it,
    ended or not as it is: an active entry's end day is not a stopped one's stop day,
    and neither is a day after `latest`, which is still to come.
    Each entry is (medicine, (start, stop), whether it is marked ended, whether it reads as ended).
    """
    of_medicine = {}
    for medicine, days, _, ended in entries:
        of_medicine.setdefault(medicine, set()).add((days, ended))
    undated, stopped = set(), set()
    for medicine, (start, stop), marked, ended in entries:
        others = of_medicine[medicine]
        if not start and not stop and not any(any(days) and reads == ended for days, reads in others):
            undated.add(medicine)
        if marked and not stop and not any(
                reads and days[1] and days[1] <= latest and start in (None, days[0]) for days, reads in others):
            stopped.add(medicine)
    return undated, stopped


def medicine_changes(medications: list, since: str, today: Optional[date] = None) -> dict:
    """The medicines started, stopped or changed in dose on or after `since`, newest first,
    none after today. A medicine whose status is active is never listed as stopped:
    its end day is told as "ended", unless another course carried on from it, and
    is not the newest change on file.

    Also how many are active, how many of those name a prescriber, how many
    prescribers they name, the newest change on file however old, how many
    medicines have no day at all, how many stopped ones have no stop day, and
    whether any has a day on or after `since`.
    """
    latest = (today or date.today()).isoformat()
    named = [med for med in medications or [] if med.get("name")]
    dosed = {}
    for med in named:
        if _plain_dose(_dose_of(med)) and any(_days_of(med)):
            dosed.setdefault((_plain(med["name"]), _days_of(med)), set()).add(_plain_dose(_dose_of(med)))

    recorded, active, entries = [], [], []
    for med in named:
        name, dose, days = _plain(med["name"]), _dose_of(med), _days_of(med)
        # With no dose, and the days of a course that has one, it is a copy of that course.
        copied = None if _plain_dose(dose) else dosed.get((name, days))
        medicine = (name, min(copied) if copied else _plain_dose(dose))
        status = (med.get("status") or "unknown").lower()
        marked = status in _STOPPED
        entries.append((medicine, days, marked, marked or (status != "active" and days[1] is not None)))
        if status == "active" or (status == "unknown" and not med.get("end_date")):
            active.append((medicine, _plain(med.get("prescriber"))))
        if copied:
            continue
        # An active medicine's end day is not a stop: the record says both.
        for what, day in (("started", days[0]), ("ended" if status == "active" else "stopped", days[1])):
            if day and day <= latest:
                recorded.append({
                    "name": med["name"], "what": what, "day": day, "dose": dose, "before_dose": None,
                    "prescriber": med.get("prescriber") or None,
                    "reason": med.get("reason") or None,
                    "source": _source(med), "one_day": days[0] == days[1],
                })
    undated, stopped = _without_days(entries, latest)
    changes = [{key: value for key, value in change.items() if key != "one_day"}
               for change in _without_renewals(recorded)]
    on_file = _dose_changes(_listed_once(changes))
    # By name, then "changed", "ended", "started", "stopped"; then newest day first (a stable sort).
    on_file.sort(key=lambda c: (_plain(c["name"]), c["what"], str(c)))
    on_file.sort(key=lambda c: c["day"], reverse=True)
    newest = next(({key: change[key] for key in ("name", "what", "day")}
                   for change in on_file if change["what"] != "ended"), None)
    return {"changes": [c for c in on_file if _last_it_can_be(c["day"]) >= since],
            "active": len({medicine for medicine, _ in active}),
            "prescribers": len({prescriber for _, prescriber in active if prescriber}),
            "with_prescriber": len({medicine for medicine, prescriber in active if prescriber}),
            "newest_on_file": newest,
            "undated": len(undated),
            "stopped_undated": len(stopped),
            "any_day_since": any(day and _last_it_can_be(day) >= since for med in named for day in _days_of(med))}


# Stored strengths, weakest first; an entry with none of them ranks -1, which reads the last word.
_STRENGTHS = ("low", "mid", "high")
_STRENGTH_WORDS = ("mild", "medium", "strong", "not recorded")


def symptom_changes(symptoms: list, since: str, today: Optional[date] = None) -> dict:
    """What the person logged on or after `since`, the most entries first, none after today.

    First and last are by day, never by time within a day: a day is stood for by
    its strongest entry. A symptom with an entry that has no day is not called new.
    """
    latest = (today or date.today()).isoformat()
    found, every_day, undated = [], [], 0
    for symptom in symptoms or []:
        episodes = symptom.get("episodes") or []
        without_day = sum(_iso_day(e.get("episode_date")) is None for e in episodes)
        undated += without_day
        entries = [
            (day, _STRENGTHS.index(e["intensity"]) if e.get("intensity") in _STRENGTHS else -1)
            for e in episodes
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
                      "last": _STRENGTH_WORDS[by_day[-1]], "new": not without_day and min(entries)[0] >= since})
    found.sort(key=lambda s: (-s["entries"], s["name"].casefold(), str(s)))
    return {"symptoms": found, "log_begins": min(every_day, default=None), "undated": undated}


# The chart of labs, medicines and symptoms on the same dates, by the names it has
# where it is drawn: the tab on the Symptoms page and the heading in the printout.
CHART_TAB = "With Labs and Medicines"
CHART_PAGE = "Lab Values, Medicines and Symptoms Together"
CHART = {
    "screen": f'Lab values, medicines and symptoms are drawn on the same dates under Symptoms, "{CHART_TAB}".',
    "print": f'Lab values, medicines and symptoms are drawn on the same dates further on, under "{CHART_PAGE}".',
}


def _charted(timeline: dict, profile_data: dict, today: date) -> bool:
    """Whether the chart has a page, by the chart's own rule. A chart that fails is not pointed to."""
    try:
        from src.report import one_axis  # it imports what this module imports from
        return one_axis.has_page(one_axis.sheet(timeline, today=today, readings=one_axis.readings_of(profile_data)))
    except Exception:
        return False


def front_sheet(profile_data: dict, since: Optional[str] = None, today: Optional[date] = None) -> dict:
    """Everything the sheet says, from one stored profile, for one day."""
    today = today or date.today()
    # A list stored as None is a list with nothing in it.
    timeline = {key: value for key, value in (profile_data.get("clinical_timeline") or {}).items()
                if value is not None}
    start = suggest_start(timeline, today, since)
    day = start["day"]
    medications = timeline.get("medications", [])
    newest = newest_record_day(timeline, today)
    return {
        "start": start,
        "choices": visit_days(timeline, today),
        "newest_record": newest,
        # A day only a medicine gives may stand for its month or year.
        "newest_is_a_medicine": newest != newest_record_day({**timeline, "medications": []}, today),
        "labs": lab_changes(timeline.get("labs", []), day, today, in_order(timeline)),
        "medicines": {**medicine_changes(medications, day, today),
                      "on_file": any(med.get("name") for med in medications)},
        "symptoms": symptom_changes(timeline.get("symptoms", []), day, today),
        "not_found": not_found(timeline, today),
        "charted": _charted(timeline, profile_data, today),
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


def _also(lab: dict) -> str:
    # Beside a mark a comma would run on into the next value.
    between = "; " if any(", marked " in value for value in lab["also_that_day"]) else ", "
    return f" Also that day: {between.join(lab['also_that_day'])}." if lab["also_that_day"] else ""


def _marked(lab: dict, inside: str = "") -> str:
    """The mark and the day of a newest result that is marked critical, right beside it."""
    return f" Marked {lab['marked']} in the records{inside}. Result dated {day_text(lab['on_day'])}." if lab.get("marked") else ""


def _value_before(before: dict) -> str:
    return f"{before['value']} (marked {before['marked']})" if before.get("marked") else before["value"]


def _result_line(lab: dict, mark: str) -> dict:
    """A result against its range: before and now, then its run and the day's other values."""
    name, now, before, limits = lab["name"], lab["now"]["value"], lab["before"], lab["range"]
    if not lab["compared"]:
        why = ("The range stored with that result is the app's own" if lab["before_app_filled"]
               else "The range stored with that result is the same as the app's own" if lab["before_app_range"]
               else "That result has no number or no range on file")
        since = (f"marked {before['marked']}, " if before.get("marked") else "") + _short_day(before["day"])
        text = (f"{name}: {now}, range {limits}.{_marked(lab)} Before it: {before['value']} ({since}). "
                f"{why}, so the two are not compared.")
    elif lab["first_on_file"]:
        text = f"{name}: {now}, range {limits}, first result on file.{_marked(lab)}"
    elif before is None:
        text = (f"{name}: {now}, range {limits}.{_marked(lab)} Another result that may be the same test is on file. "
                "The two are not compared.")
    else:
        text = f"{name}: {_value_before(before)} → {now}, range {limits}.{_marked(lab)}"
    if lab["crossed"]:
        was, is_now = ("below", "above") if lab["crossed"] == "up" else ("above", "below")
        text += f" Was {was} its range, now {is_now} it."
    elif lab["compared"] and (run := lab["run"]):
        count = len(run["values"])
        text += (f" {_COUNT_WORDS.get(count, count)} results in a row, each {run['direction']}: "
                 f"{', '.join(run['values'])}.")
    return _line(text + _also(lab), mark, _where(lab["source"]))


def _inside_line(lab: dict) -> dict:
    values = ", ".join(f"{v['value']} ({_short_day(v['day'])})" for v in lab["values"])
    return _line(f"{lab['name']}: {values}, range {lab['range']}.", "in", _where(lab["source"]))


def _with_unit(lab: dict) -> str:
    """The newest value with its unit. Only a bare number lacks it: any other result text already carries it."""
    value = lab["now"]["value"]
    return f"{value} {lab['unit']}" if lab["unit"] and plain_number({"value": value}) is not None else value


def _app_range_line(lab: dict) -> dict:
    """What was measured, before and now. It carries no mark and no range: nothing was compared."""
    before = f"{_value_before(lab['before'])} → " if lab["before"] else ""
    flagged = ", flagged in the record" if lab["flagged"] and not lab.get("marked") else ""
    return _line(f"{lab['name']}: {before}{_with_unit(lab)}{flagged}.{_marked(lab)}{_also(lab)}", source=_where(lab["source"]))


def _not_sorted_line(lab: dict) -> dict:
    """A result the sheet does not sort, and why. It carries no mark: nothing was measured."""
    name, value, limits = lab["name"], lab["now"]["value"], lab["range"]
    flagged = _marked(lab) or (" Flagged in the record." if lab["flagged"] else "")
    if lab["why"] == "no_range":
        text = f"{name}: {_with_unit(lab)} ({_short_day(lab['now']['day'])}).{flagged}"
        return _line(text + (_also(lab) if lab.get("marked") else ""), source=_where(lab["source"]))
    if lab["why"] == "not_a_number":
        text = f"{name}: {value}, range {limits}. The result is not a plain number, so it is not compared.{flagged}"
    else:
        inside = ", inside the printed range"
        text = f"{name}: {value}, range {limits}.{_marked(lab, inside) or f' Flagged in the record{inside}.'}"
    return _line(text + _also(lab), source=_where(lab["source"]))


def _critical_line(lab: dict) -> dict:
    """The line the test had where it came from, or the result alone. Its mark is said in both."""
    if lab["was"] is None:
        return _line(f"{lab['name']}: {lab['result']}{lab['on']}, marked {lab['marked']} in the records.{_also(lab)}",
                     source=_where(lab["source"]))
    if lab["was"] == "app_range":
        return _app_range_line(lab)
    return _not_sorted_line(lab) if lab["was"] == "not_sorted" else _result_line(lab, "out")


def _change_line(change: dict) -> dict:
    day, dose = medicine_day_text(change["day"]), change["dose"]
    if change["what"] == "changed":
        text = f"{change['name']}: dose changed {day}, {change['before_dose']} → {dose}"
    else:
        named = f"{change['name']} {dose}" if dose else change["name"]
        if change["what"] == "ended":
            return _line(f"{named}: listed as active, with an end day of {day} on file.", source=_where(change["source"]))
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
    lines = [_change_line(change) for change in found["changes"]]
    if not lines and not found["undated"] and not found["stopped_undated"]:
        lines.append(_line(f"No medicine started or stopped since {day_text(day)} in the records uploaded."))
    elif not lines and not found["any_day_since"]:
        lines.append(_line(f"No medicine has a start or stop day on or after {day_text(day)}."))
    if found["undated"]:
        have = "has" if found["undated"] == 1 else "have"
        lines.append(_line(f"{_counted(found['undated'], 'medicine')} {have} no start or stop day on file."))
    if found["stopped_undated"]:
        have = "has" if found["stopped_undated"] == 1 else "have"
        lines.append(_line(f"{_counted(found['stopped_undated'], 'stopped medicine')} {have} no stop day on file."))
    text = _counted(found["active"], "active medicine")
    # With no prescriber named in the records, their number is not known: it is not "0".
    if found["prescribers"]:
        if found["with_prescriber"] < found["active"]:
            text += f", {found['with_prescriber']} of them"
        text += f" from {_counted(found['prescribers'], 'prescriber')}"
    text += "."
    if newest := found["newest_on_file"]:
        what = "dose changed" if newest["what"] == "changed" else newest["what"]
        text += f" Newest change on file: {newest['name']} {what} {medicine_day_text(newest['day'])}."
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
        if near := missing["near"]:
            on = day_text(near["day"])
            how = "Since then on file" if near["resulted"] else "Since then on file with no result"
            text += f' {how}: "{near["name"]}", {on}.' if near["name"] else f" A note dated {on} mentions it."
    elif missing["undated"]:
        text = f"{check} with a day. One is on file with no day given."
    elif near := missing["near"]:
        if near["name"]:
            on = day_text(near["day"]) if near["day"] else "no day given"
            how = "Not found by that name. On file" if near["resulted"] else "On file with no result"
            text = f'{check}. {how}: "{near["name"]}", {on}.'
        else:
            note = f"A note dated {day_text(near['day'])}" if near["day"] else "A note with no day given"
            text = f"{check}. Not found by that name. {note} mentions it."
    else:
        text = f"{check}. No entry by that name was found."
    text += f" The records list {missing['applies']}."
    return _line(text, source=missing["source"]["title"])


def as_text(sheet: dict, questions: list[str]) -> dict:
    """The sheet in the exact words that are printed. A section with no lines is left
    out, except Medicines. An urgent section's note can't wait for the visit."""
    start, labs, symptoms = sheet["start"], sheet["labs"], sheet["symptoms"]
    subtitle = _FROM_WORDS[start["from"]]
    if start["from"] == "visit" and start["provider"]:
        subtitle += f", with {start['provider']}"
    newest = sheet["newest_record"]
    in_words = medicine_day_text if sheet["newest_is_a_medicine"] else day_text
    subtitle += f" · Newest record on file: {in_words(newest)}" if newest else " · No dated medical records on file"

    log_note = None
    if symptoms["log_begins"]:
        log_note = f"The log begins {day_text(symptoms['log_begins'])}. Nothing earlier was written down."
        if count := symptoms["undated"]:
            log_note = (f"The dated entries begin {day_text(symptoms['log_begins'])}. "
                        f"{count} {'entry has' if count == 1 else 'entries have'} no day.")
    sections = [
        ("Marked critical in the records", [_critical_line(lab) for lab in labs["critical"]],
         CRITICAL if any(lab["note"] for lab in labs["critical"]) else None),
        ("Results that moved away from their range",
         [_result_line(lab, "out") for lab in labs["moved_away"]], None),
        ("Outside its range, unchanged",
         [_result_line(lab, "out") for lab in labs["unchanged_outside"]], None),
        ("Inside the range, moving the same way three times",
         [_inside_line(lab) for lab in labs["inside_moving"]],
         "No result is flagged on its own. All three moved the same way, so it is listed."),
        ("Results that moved toward their range",
         [_result_line(lab, "out" if lab["outside"] else "in") for lab in labs["moved_toward"]], None),
        ("Not compared: the range on file is the app's own",
         [_app_range_line(lab) for lab in labs["app_range"] if lab["app_filled"]],
         "The app filled these ranges in from its own table, so nothing is measured against them."),
        ("Not compared: the range on file may be the app's own",
         [_app_range_line(lab) for lab in labs["app_range"] if not lab["app_filled"]],
         "The range stored with each of these is the same as the app's own table, "
         "so the app cannot tell if the record printed it."),
        ("Listed without comparison", [_not_sorted_line(lab) for lab in labs["not_sorted"]], None),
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
        "sections": [{"heading": heading, "lines": lines, "note": note, "urgent": note == CRITICAL}
                     for heading, lines, note in sections if lines],
        # Each place is told where the chart is in that place; the printout checks it holds the page.
        "chart": {"heading": "Over time", **CHART} if sheet["charted"] else None,
        "closing": CONVERSATION_STARTER,
    }
