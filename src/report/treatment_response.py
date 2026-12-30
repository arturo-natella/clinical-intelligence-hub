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

from src.analysis.side_effect_scorer import COMMON_SIDE_EFFECTS
from src.analysis.flag_questions import critical_note, lab_name, on_day
from src.report.lab_charts import (
    beside_the_mark, how_off, in_words, measured_on, newest_in_words, outside_now, series, without_a_day,
)
from src.report.one_axis import (
    _STRENGTH, _acts_on, _count, _day, _full, _key, _known, _linked, _listing, _off, _plain, _same_symptom, _side, _span,
    _unit, _when, _words, dosed_by_kidneys, is_egfr, is_kidney_value, medicines_of,
)
from src.standardization.record_categories import (
    against, flag_direction, is_flagged, lab_flag, lab_result_text, mark_text, newest_results, number_text, plain_number,
)
from src.standardization.rxnorm_db import generic_name

ABOUT = ("For each medicine you take: the results of the tests it acts on, before you started it or before its "
         "last change of dose, and now, and what you logged with it. That things happen at the same time doesn't "
         "mean one led to the other. What it means is a question for your doctor.")
_LATELY = timedelta(days=183)
_KIDNEYS = 60  # KDIGO: an eGFR below 60 in any unit. Many records hold it without a range or mark
_SUBSTANCES = {"insulin", "magnesium"}  # the list of medicines has them only with a second word
_PUBLIC = ("source_file", "source_page", "date_extracted", "extraction_model", "confidence")


def _said(item, point) -> str:
    return f"{number_text(point[1])}{_unit(item)} ({_full(point[0])})"


def _newest(item) -> str:
    """The newest result with its day, also when it is no plain number."""
    newer = item["newer"]
    return f"{newer['result']} ({_full(newer['day'])})" if newer else _said(item, item["points"][-1])


def _begun(med) -> date:
    return med["periods"][-1][0] if med["periods"] else date.min


def _sides(item, med) -> tuple:
    """The last result up to the day the medicine or its dose began, and those after it."""
    start = _begun(med)
    before = [point for point in item["points"] if point[0] <= start]
    return before[-1] if before else None, [point for point in item["points"] if point[0] > start]


def _direction(item, before, now) -> str:
    """Where the newest result stands against the range, compared with the one before. Without a range only its mark."""
    where = f"{'the typical' if item['typical'] else 'its'} range ({item['range']})"
    if is_flagged(item["mark"]):
        return f" The records mark it {item['mark']}{beside_the_mark(item, where)}."
    if item["low"] is None and item["high"] is None:
        return ""
    first, last = _off(item, before[1]), _off(item, now[1])
    if not last:
        return f" Now inside {where}." if first else f" Inside {where} both times."
    told = f" The records mark it {item['mark']}." if item["mark"] else ""
    if not first:
        return f" Now outside {where}.{told}"
    if (was := _side(item, before[1])) != (now_at := _side(item, now[1])):
        return f" Was {was} {where}, is now {now_at} it.{told}"
    if last <= 0.95 * first:
        return f" Closer to {where} than before.{told}"
    return (f" Farther from {where} than before." if first <= 0.95 * last else f" About as far from {where} as before.") + told


def _course(item, med) -> str:
    """A test before the medicine or its dose began, and now."""
    (before, since), newer = _sides(item, med), item["newer"]
    if newer and newer["day"] <= _begun(med) or not newer and not since:
        return " ".join([f"{_newest(item)} before{how_off(item)}. The records hold no result since then.", *item["notes"]])
    if newer:
        between = [number_text(point[1]) for point in since]
        return " ".join([f"{_said(item, before)} before{f', in between {_listing(between)}' if between else ''}.",
                         newer["says"], *item["notes"]])
    between = [number_text(point[1]) for point in since[:-1]]
    return (f"{_said(item, before)} before, {_said(item, since[-1])} now"
            + (f", in between {_listing(between)}." if between else ".") + _direction(item, before, since[-1])
            + "".join(f" {note}" for note in item["notes"]))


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


def _failing(lab) -> bool:
    """Whether a kidney value is off in the way that counts for a dose: a low eGFR, a high creatinine.
    A low creatinine speaks of little muscle, not of the kidneys."""
    egfr, value = is_egfr(lab_name(lab)), plain_number(lab)
    bad, beyond = ("low", "below") if egfr else ("high", "above")
    return (is_flagged(lab_flag(lab)) and flag_direction(lab) in ("", bad)
            or against(lab, lab.get("reference_low"), lab.get("reference_high")) == beyond
            or (egfr and value < _KIDNEYS if value is not None else lab_result_text(lab).startswith("<" if egfr else ">")))


def _last(item) -> dict:
    """The last point of a course as a lab result."""
    return {"name": item["name"], "value": item["points"][-1][1], "flag": item["flag"],
            "reference_low": item["low"], "reference_high": item["high"]}


def _kidneys(med, label, courses, labs, dayless) -> tuple:
    """For a medicine dosed by the kidney values: what they are, a question if they moved, one if they are missing,
    and what else has to be said about them.

    The newest value counts, and of one day the eGFR: an eGFR of 2019 says nothing beside a creatinine of today.
    Another one of that day is named when it is off. dayless: the results without a usable day.
    """
    if not dosed_by_kidneys(med):
        return "", "", "", []
    values = [(item["points"][-1][0], is_egfr(item["name"]), item)
              for item in courses if is_kidney_value(item["name"])]
    day, egfr_first, item = max(values, key=lambda value: value[:2], default=(date.min, False, None))
    # One that isn't a plain number, like ">60". Of one day, one that is off comes first
    worded = []
    for lab in newest_in_words(labs).values():
        if is_kidney_value(name := lab_name(lab)):
            said = in_words(lab)
            worded.append((said["day"], _failing(lab), is_egfr(name), name, said, critical_note(lab)))
    when, off, egfr, name, said, urgent = max(worded, key=lambda value: value[:3], default=(date.min, False, False, "", None, ""))
    lead, right, ask, notes = "Its dose depends on the kidneys.", f"Is {label} still the right dose for me?", "", []
    if said and ((when, egfr) > (day, egfr_first) or off and when == day):
        lead += f" {name}: {said['result']} ({_full(when)}){said['mark'] if off else ''}."
        notes = next((other["notes"] for _, _, other in values if other["newer"] == said), [urgent] if urgent else [])
        if off:
            ask = f"My {name} {said['was']} ({_full(when)}){said['mark']}. {right}"
        if when > day and (egfr_first or not egfr or not item or item["newer"] or off):
            return lead, ask, "", notes
    if not item:
        if lab := max((lab for lab in dayless if is_kidney_value(lab_name(lab))), key=_failing, default=None):
            result = f"{lab_result_text(lab)}{on_day(lab)}" + (f", marked {mark_text(lab)}" if is_flagged(lab_flag(lab)) else "")
            return (f"{lead} {lab_name(lab)}: {result}.", f"My {lab_name(lab)} was {result}. {right}" if _failing(lab) else "",
                    f"My records hold no kidney value with a date to go by. Should my kidneys be checked for {label}?",
                    [critical_note(lab)] if critical_note(lab) else [])
        return (f"{lead} The records hold no eGFR or creatinine.", "",
                f"I don't see a kidney value in my records. Should my kidneys be checked for {label}?", [])
    earlier, failing = _sides(item, med)[0], _failing(_last(item))
    before, now = earlier or item["points"][0], item["points"][-1]
    first, last, beyond = before[1], now[1], how_off({**item, "newer": None}) if failing else ""
    text = f"{lead} {item['name']}: "
    if before == now or not med["periods"]:
        text += f"{_said(item, now)}{beyond}."
    elif earlier:
        text += f"{_said(item, before)} before, {_said(item, now)} now{beyond}."
    else:
        text += f"{_said(item, before)} first, {_said(item, now)} now{beyond}. The records hold none from before you started it."
    others = [other for when, _, other in values
              if when == day and other is not item and not other["newer"] and _failing(_last(other))]
    text += "".join(f" {other['name']}: {_newest(other)}{how_off(other)}." for other in others)
    if (last <= 0.9 * first if egfr_first else last >= 1.1 * first) and before != now:
        ask = f"My {item['name']} went from {number_text(first)} to {number_text(last)}{_unit(item)}. {right}"
    elif failing:
        ask = f"My {item['name']} was {_said(item, now)}{beyond}. {right}"
    elif not ask:  # the app's own range alone doesn't outweigh a fine eGFR
        ask = next((f"My {other['name']} was {_newest(other)}{how_off(other)}. {right}"
                    for other in others if other["flag"] or not other["typical"]), "")
    return text, ask, "", [*notes, *(note for shown in (item, *others) for note in shown["notes"])]


def _names(note, med) -> bool:
    """Whether a note names the medicine: in full, or by a word the app's list knows as a medicine.

    "Metoprolol" and "Toprol" both name metoprolol succinate. An everyday word of a product's name
    doesn't count: "my regular self" isn't Regular Insulin.
    """
    said, own = _words(note), {word for name in med["known_as"] for word in _words(name).split()}
    substances = {generic_name(word) for word in own} - {""} | own & _SUBSTANCES
    return any(_words(name) in said for name in med["known_as"]) or any(
        (generic_name(word) or word) in substances | med["known_as"] for word in said.split())


def _logged(symptoms, start, end) -> dict:
    """symptom -> its entries of that time, oldest first: (day, strength, note, medicine it was linked to)."""
    rows = {}
    for symptom in symptoms or []:
        name = str(symptom.get("symptom_name") or symptom.get("name") or "").strip()
        for episode in symptom.get("episodes") or []:
            day = _day(episode.get("episode_date"))
            if name and day and start <= day <= end:
                note = ". ".join(str(episode[field]).strip(" .") for field in ("description", "triggers") if episode.get(field))
                rows.setdefault(name, []).append(
                    (day, str(episode.get("intensity") or "").lower(), note, _linked(episode.get("linked_medication_id"))))
    return {name: sorted(entries, key=lambda entry: entry[0]) for name, entries in rows.items()}


def when_logged(entries) -> str:
    """"twice, Aug 2, 2024 to Aug 30, 2025, the newest strong"."""
    first, (last, strength) = entries[0][0], entries[-1][:2]
    word = _STRENGTH.get(strength, (0, ""))[1]
    if len(entries) == 1:
        return _full(last) + (f", {word}" if word else "")
    return (f"{'twice' if len(entries) == 2 else _count(len(entries))}, {_full(first)} to {_full(last)}"
            + (f", the newest {word}" if word else ""))


def _felt(symptoms, med, today) -> list:
    """(newest day, its strength, symptom, linked, text) for what the person logged with this medicine, newest first.

    An entry counts when the person linked it to the medicine, or when the note names it.
    """
    found = []
    for name, entries in _logged(symptoms, date.min, today).items():
        entries = [entry for entry in entries if entry[3] in med["known_as"] or _names(entry[2], med)]
        if not entries:
            continue
        linked = any(entry[3] in med["known_as"] for entry in entries)
        said = next((note for _, _, note, _ in reversed(entries) if note), "")
        text = f"{'linked by you' if linked else 'your note names it'}: {when_logged(entries)}" + (f". “{said}”" if said else "")
        found.append((*entries[-1][:2], name, linked, text))
    return sorted(found, key=lambda row: row[0], reverse=True)


def logged_with(symptoms, names, start, end) -> list:
    """What was logged while these medicines were taken together and has to do with one of them.

    A symptom counts when it was linked to one of them, when a note names one, or when it is on the
    app's list of side effects of one. Whatever else came up in those years says nothing about them.
    """
    medicines, found = [{"name": name, "known_as": {_key(name), _linked(name)}} for name in names], []
    for symptom, entries in _logged(symptoms, start, end).items():
        for rank, (why, fits) in enumerate((
                ("linked by you to", lambda med, entry: entry[3] in med["known_as"]),
                ("your note names", lambda med, entry: _names(entry[2], med)),
                ("on the app's list of side effects of",
                 lambda med, entry: any(_same_symptom(symptom, effect) for effect in _known(med, COMMON_SIDE_EFFECTS) or ())))):
            of = [med for med in medicines if any(fits(med, entry) for entry in entries)]
            if of:
                mine = [entry for entry in entries if any(fits(med, entry) for med in of)]
                found.append((rank, -mine[-1][0].toordinal(), {
                    "symptom_name": symptom, "why": f"{why} {_listing([med['name'] for med in of])}", "when": when_logged(mine)}))
                break
    return [item for _, _, item in sorted(found, key=lambda row: row[:2])]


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


def _question(name, label, felt, kidneys, mine, missing, today) -> str:
    """One question per medicine: the INR of somebody who takes warfarin, what was logged lately and hasn't
    faded, the kidneys, a result out of range, what was logged long ago, and last a missing kidney value."""
    def logged(rows):
        linked = [row for row in rows if row[3]]
        names = _listing([f"“{row[2]}”" for row in (linked or rows)[:3]]) if rows else ""
        how = f" and linked {'it' if len(linked) == 1 else 'them'} to {name}" if linked else f", and my note names {name}"
        return names and f"I've logged {names}{how}. Could the two have to do with each other, and what can we do about it?"

    def about(item, then):
        newer = item["newer"]
        was = f"{newer['was']} ({_full(newer['day'])})" if newer else f"was {_newest(item)}"
        return f"My {item['name']} {was}{then} with {label}?"

    inr = [about(item, ". Is that where it should be for me") for item in mine if item["unfit"]]
    out = [about(item, f"{how_off(item)}. Is that where we want it") for item in mine if outside_now(item)]
    lately = [row for row in felt if row[0] >= today - _LATELY and row[1] != "low"]
    return next(filter(None, (*inr[:1], logged(lately), kidneys, *out[:1], logged(felt), missing)), "")


def compare(timeline, today=None) -> dict:
    """What the page and the printout say about each medicine.

    A stopped medicine is there only for what was logged with it: "now" says nothing about it.
    """
    timeline, today = timeline or {}, today or date.today()
    medicines = medicines_of(timeline, today)
    labs = [lab for lab in timeline.get("labs") or [] if (day := measured_on(lab)) and day <= today]
    dayless = newest_results(without_a_day(timeline.get("labs")))
    courses = series([*labs, *dayless], 1, medicines)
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
        named = [f"{item['name']} {_newest(item)}{how_off(item)}" for item in alone]
        kidneys, moved, missing, notes = _kidneys(med, label, courses, labs, dayless) if med["taken"] else ("", "", "", [])
        if not (felt or mine or kidneys):
            nothing += [label] if med["taken"] and label not in undated else []
            continue
        undated = [name for name in undated if name != label]
        source = med["record"].get("provenance") or {}
        tests = [{"name": item["name"], "text": _course(item, med), "also": _also(item, med, medicines),
                  "source": _source(item, med)} for item in mine if item not in alone]
        first = " ".join([f"{'; '.join(named) if any(map(how_off, alone)) else _listing(named)}. The records hold no result "
                          f"from before {_full(_begun(med))} to compare with.",
                          *dict.fromkeys(note for item in alone for note in item["notes"])]) if alone else ""
        told = " ".join([first, *(test["text"] for test in tests)])
        rows.append({
            "name": med["name"], "dose": dose, "since": _since(med),
            "tests": tests, "alone": first,
            "kidneys": " ".join([kidneys, *(note for note in dict.fromkeys(notes) if note not in told)]),
            "felt": [{"name": row[2], "text": row[4]} for row in felt],
            "question": _question(med["name"], label, felt if med["taken"] else [], moved,
                                  mine, missing, today),
            "provenance": {key: source[key] for key in _PUBLIC if source.get(key) is not None},
            "confidence": source.get("confidence"),
        })
    listed = {name for med in medicines for name in med["known_as"]}
    linked = {f"“{_plain(symptom.get('symptom_name') or symptom.get('name'))}” to {_plain(medicine)}": None
              for symptom in timeline.get("symptoms") or [] for episode in symptom.get("episodes") or []
              if (medicine := episode.get("linked_medication_id")) and _linked(medicine) not in listed}
    return {"about": ABOUT, "medicines": rows, "undated": undated, "nothing": nothing, "not_listed": list(linked)}
