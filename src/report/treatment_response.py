"""
Clinical Intelligence Hub: each medicine, before and now

For every medicine somebody takes: the tests it is known to act on, before it was started
or its dose last changed, and now; what else changed in that time; and what the person
logged with it. The page and the printout show the same sentences.

It rates nothing. A medicine between two results doesn't say that the medicine did it, and
the number of entries in a symptom log doesn't say how well somebody gets along with it.
"""

import re
from datetime import date, timedelta

from src.report.lab_charts import measured_on, series
from src.report.one_axis import (
    _STRENGTH, _acts_on, _count, _day, _full, _key, _listing, _medicines, _off, _span, _unit, _when, _words, dosed_by_kidneys,
    is_kidney_value,
)
from src.standardization.record_categories import matches_test, number_text

ABOUT = ("For each medicine you take: the results of the tests it acts on, before you started it or before its "
         "last change of dose, and now, and what you logged with it. That things happen at the same time doesn't "
         "mean one led to the other. What it means is a question for your doctor.")
_LATELY = timedelta(days=183)
_COMMON = {"vitamin", "calcium", "sodium", "potassium"}  # first words that many products share
_PUBLIC = ("source_file", "source_page", "date_extracted", "extraction_model", "confidence")


def _said(item, point) -> str:
    return f"{number_text(point[1])}{_unit(item)} ({_full(point[0])})"


def _sides(item, med) -> tuple:
    """The last result up to the day the medicine or its dose began, and those after it."""
    start = med["periods"][-1][0] if med["periods"] else date.min
    before = [point for point in item["points"] if point[0] <= start]
    return before[-1] if before else None, [point for point in item["points"] if point[0] > start]


def _direction(item, before, now) -> str:
    """Where the newest result stands against the range, compared with the one before. Nothing without a range."""
    if item["low"] is None and item["high"] is None:
        return ""
    first, last = _off(item, before[1]), _off(item, now[1])
    where = f"its range ({item['range']})"
    if not last:
        return f" Now inside {where}." if first else f" Inside {where} both times."
    if not first:
        return f" Now outside {where}."
    if last <= 0.95 * first:
        return f" Closer to {where} than before."
    return f" Farther from {where} than before." if first <= 0.95 * last else f" About as far from {where} as before."


def _course(item, med) -> str:
    """A test before the medicine or its dose began, and now."""
    before, since = _sides(item, med)
    if not since:
        return f"{_said(item, before)} before. The records hold no result since then."
    between = [number_text(point[1]) for point in since[:-1]]
    return (f"{_said(item, before)} before, {_said(item, since[-1])} now"
            + (f", in between {_listing(between)}." if between else ".") + _direction(item, before, since[-1]))


def _also(item, med, medicines) -> str:
    """Other medicines that act on the same test and changed between the two results."""
    before, since = _sides(item, med)
    if not since:
        return ""
    turns = []
    for other in medicines:
        if other is med or not _acts_on(other, item["name"]):
            continue
        inside = [(day, text) for day, text, _ in other["changes"] if before[0] < day <= since[-1][0]]
        if len(inside) == 2 and inside[1][1] == f"{other['name']} stopped" and " started" in inside[0][1]:
            dose = other["periods"][-1][2]  # a short course, like a week of prednisone
            turns.append((inside[0][0], f"{other['name']} {dose}".strip() + f" ({_span(inside[0][0], inside[1][0])})"))
        else:
            turns += [(day, f"{text} ({_when(day)})") for day, text in inside]
    return f"Also in that time: {', '.join(text for _, text in sorted(turns))}." if turns else ""


def _source(item, med) -> str:
    before, since = _sides(item, med)
    pages = []
    for point in (before, since[-1] if since else None):
        source = item["sources"].get(point[:2], {}) if point else {}
        if source.get("source_file"):
            pages.append(source["source_file"] + (f", page {source['source_page']}" if source.get("source_page") else ""))
    return "; ".join(dict.fromkeys(pages))


def _kidneys(med, label, courses) -> tuple:
    """For a medicine dosed by the kidney values: what they are, and a question if they moved or are missing."""
    if not dosed_by_kidneys(med):
        return "", "", ""
    values = [item for item in courses if is_kidney_value(item["name"])]
    item = min(values, key=lambda item: not matches_test({"name": item["name"]}, "egfr"), default=None)
    if not item:
        return ("Its dose depends on the kidneys. The records hold no eGFR or creatinine.", "",
                f"I don't see a kidney value in my records. Should my kidneys be checked for {label}?")
    before, now = _sides(item, med)[0] or item["points"][0], item["points"][-1]
    first, last = before[1], now[1]
    text = f"Its dose depends on the kidneys. {item['name']}: "
    if before == now or not med["periods"]:
        text += f"{_said(item, now)}."
    else:
        text += f"{_said(item, before)} before, {_said(item, now)} now."
    fell = last <= 0.9 * first if matches_test({"name": item["name"]}, "egfr") else last >= 1.1 * first
    if fell and before != now:
        return text, (f"My {item['name']} went from {number_text(first)} to {number_text(last)}{_unit(item)}. "
                      f"Is {label} still the right dose for me?"), ""
    if now[2]:
        return text, f"My {item['name']} is {number_text(last)}{_unit(item)}, outside its range. Is {label} still the right dose for me?", ""
    return text, "", ""


def _names(note, med) -> bool:
    """Whether a note names the medicine: in full, or by its first word as people write it ("metoprolol")."""
    for name in med["known_as"]:
        first = name.split()[0] if name else ""
        if _words(name) in _words(note) or (len(first) > 5 and first not in _COMMON and _words(first) in _words(note)):
            return True
    return False


def _felt(symptoms, med, today) -> list:
    """(newest day, its strength, symptom, linked, text) for what the person logged with this medicine, newest first.

    An entry counts when the person linked it to the medicine, or when the note names it.
    """
    rows = {}
    for symptom in symptoms or []:
        name = str(symptom.get("symptom_name") or symptom.get("name") or "").strip()
        for episode in symptom.get("episodes") or []:
            day = _day(episode.get("episode_date"))
            note = ". ".join(str(episode[field]).strip(" .") for field in ("description", "triggers") if episode.get(field))
            linked = _key(episode.get("linked_medication_id")) in med["known_as"]
            if name and day and day <= today and (linked or _names(note, med)):
                rows.setdefault(name, []).append((day, str(episode.get("intensity") or "").lower(), note, linked))
    found = []
    for name, entries in rows.items():
        entries.sort(key=lambda entry: entry[0])
        (first, *_), (last, strength, _, _) = entries[0], entries[-1]
        linked = any(entry[3] for entry in entries)
        word = _STRENGTH.get(strength, (0, ""))[1]
        text = "linked by you: " if linked else "your note names it: "
        if len(entries) == 1:
            text += _full(last) + (f", {word}" if word else "")
        else:
            text += (f"{'twice' if len(entries) == 2 else _count(len(entries))}, {_full(first)} to {_full(last)}"
                     + (f", the newest {word}" if word else ""))
        said = next((note for _, _, note, _ in reversed(entries) if note), "")
        found.append((last, strength, name, linked, text + (f". “{said}”" if said else "")))
    return sorted(found, key=lambda row: row[0], reverse=True)


def _since(med) -> str:
    if not med["periods"]:
        return "The records don't say since when it's taken." if med["taken"] else "The records don't say when it was taken."
    start, end, _ = med["periods"][-1]
    before = med["periods"][-2] if len(med["periods"]) > 1 else None
    if not med["taken"]:
        return f"Taken from {_when(med['periods'][0][0])} to {_when(end)}." if end else f"Started {_when(start)}, stopped on an unknown day."
    if before and before[1] == start:
        return f"At this dose since {_when(start)}" + (f", before that {before[2]}." if before[2] else ".")
    return f"Taken since {_when(start)}."


def _question(name, label, felt, kidneys, outside, missing, today) -> str:
    """One question per medicine: what was logged lately and hasn't faded, then the kidneys, a result
    out of range, what was logged long ago, and last a missing kidney value."""
    def logged(rows):
        linked = [row for row in rows if row[3]]
        names = _listing([f"“{row[2]}”" for row in (linked or rows)[:3]]) if rows else ""
        how = f" and linked {'it' if len(linked) == 1 else 'them'} to {name}" if linked else f", and my note names {name}"
        return names and f"I've logged {names}{how}. Could the two have to do with each other, and what can we do about it?"

    out = "".join(f"My {item['name']} is {number_text(item['points'][-1][1])}{_unit(item)}, outside its range. "
                  f"Is {label} still right for me, or should something change?" for item in outside[:1])
    lately = [row for row in felt if row[0] >= today - _LATELY and row[1] != "low"]
    return next(filter(None, (logged(lately), kidneys, out, logged(felt), missing)), "")


def compare(timeline, today=None) -> dict:
    """What the page and the printout say about each medicine.

    A stopped medicine is there only for what was logged with it: "now" says nothing about it.
    """
    timeline, today = timeline or {}, today or date.today()
    found, _, loose = _medicines(timeline, today)
    medicines = [*found, *loose]
    courses = series([lab for lab in timeline.get("labs") or [] if (day := measured_on(lab)) and day <= today], 1)
    rows, nothing, undated = [], [], []
    for med in medicines:
        dose = med["periods"][-1][2] if med["periods"] else str(med["record"].get("dosage") or med["record"].get("dose") or "")
        label = f"{med['name']} {dose}".strip()
        felt = _felt(timeline.get("symptoms"), med, today)
        mine = [item for item in courses if med["taken"] and _acts_on(med, item["name"])]
        if not med["periods"] and mine:
            mine = []  # without a start there is no before and now
            undated.append(label)
        alone = [item for item in mine if not _sides(item, med)[0]]
        named = _listing([item["name"] + " " + _said(item, item["points"][-1]) for item in alone]) if alone else ""
        kidneys, moved, missing = _kidneys(med, label, courses) if med["taken"] else ("", "", "")
        if not (felt or mine or kidneys):
            nothing += [label] if med["taken"] and label not in undated else []
            continue
        undated = [name for name in undated if name != label]
        source = med["record"].get("provenance") or {}
        rows.append({
            "name": med["name"], "dose": dose, "since": _since(med),
            "tests": [{"name": item["name"], "text": _course(item, med), "also": _also(item, med, medicines),
                       "source": _source(item, med)} for item in mine if item not in alone],
            "alone": named and f"{named}. The records hold no result from before to compare with.",
            "kidneys": kidneys, "felt": [{"name": row[2], "text": row[4]} for row in felt],
            "question": _question(med["name"], label, felt if med["taken"] else [], moved,
                                  [item for item in mine if item["points"][-1][2]], missing, today),
            "provenance": {key: source[key] for key in _PUBLIC if source.get(key) is not None},
            "confidence": source.get("confidence"),
        })
    return {"about": ABOUT, "medicines": rows, "undated": undated, "nothing": nothing}
