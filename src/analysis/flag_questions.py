"""
Clinical Intelligence Hub: a question for the doctor with every finding

A finding without a question leaves the reader alone with it. The analysis writes
its own question for some findings; the others get one here, from what the record
says and nothing else: no cause, no rating, no advice.
"""

import math
import re
from datetime import date

from src.analysis.med_lab_mapping import BEYOND_BOTH, clotting, dosed_by_inr, inr_goals, inr_words
from src.analysis.text_match import mentions
from src.standardization.loinc import is_typical_range
from src.standardization.record_categories import (
    FLAG_ONLY_TEXT, against, flag_direction, is_flagged, lab_flag, lab_result_text, lab_test_key, mark_differs,
    mark_text, newest_results, number_text, plain_number,
)

# On these nobody has put a rating
OUTSIDE, OWN_GOAL, MARKED = "Outside range", "Has its own goal", "Marked in the records"

_LAB_CATEGORIES = {"Lab Finding", "Trend Analysis", "Vital Sign", "lab_threshold"}
_WHERE = {"high": "above", "low": "below"}


def day_text(value) -> str:
    """'December 1, 2025', or the text as written when it is no plain date."""
    try:
        day = date.fromisoformat(str(value)[:10])
    except ValueError:
        return str(value or "")
    return f"{day:%B} {day.day}, {day.year}"


def lab_name(lab) -> str:
    return str(lab.get("name") or lab.get("test_name") or "").strip()


def _day(lab) -> str:
    """The day a result was measured, in words, or '' when the record gives none."""
    return day_text(lab.get("test_date") or lab.get("date") or lab.get("collected_date"))


TYPICAL = "A typical range comes from this app's own table. The range your lab uses can differ."


def range_text(lab) -> str:
    low, high = lab.get("reference_low"), lab.get("reference_high")
    unit = f" {lab['unit']}" if lab.get("unit") else ""
    if low is not None and high is not None:
        return f"{number_text(low)} to {number_text(high)}{unit}"
    if high is not None:
        return f"up to {number_text(high)}{unit}"
    if low is not None:
        return f"{number_text(low)}{unit} or more"
    return str(lab.get("reference_range") or "").strip()


def _newest_by_test(timeline) -> list:
    """Each test's results, newest first."""
    groups = {}
    for lab in (timeline or {}).get("labs") or []:
        groups.setdefault(lab_test_key(lab), []).append(lab)
    return [found for found in map(newest_results, groups.values()) if found]


def _is_about(flag, lab) -> bool:
    """Whether a lab finding speaks of this test: by its name, or its first word and value."""
    if flag.get("category") not in _LAB_CATEGORIES:
        return False
    text = " ".join(str(flag.get(key) or "") for key in ("title", "description", "detail")).replace("-", " ")
    name = lab_name(lab)
    written = [re.sub(r"\([^)]*\)", " ", name).strip(), *re.findall(r"\(([^)]*)\)", name)]
    if any(len(way) > 2 and mentions(text, way) for way in written):
        return True
    return bool(name) and mentions(text, name.split()[0]) and mentions(text, str(lab.get("value")))


def own_goal(lab, timeline, medicines=None) -> dict | None:
    """The medicine, the words, the label and whether both goals are met, for the INR of somebody who takes warfarin.

    The range a lab prints is for people who don't: an INR of 2.6 is "high" there, one of 1.0 "normal".
    """
    if not clotting(lab) or not re.search(r"\d", lab_result_text(lab)):
        return None
    from src.report.one_axis import medicines_of  # it imports from this module

    try:
        day = date.fromisoformat(str(lab.get("test_date") or "")[:10])
    except ValueError:
        day = None
    medicine, goals = dosed_by_inr(lab, day, medicines_of(timeline) if medicines is None else medicines), inr_goals(lab)
    return {"medicine": medicine["name"], "beside": "with" if medicine["periods"] else "and",
            "says": inr_words(medicine, lab, range_text(lab)),
            "met": goals == ("within", "within") or clotting(lab) == "seconds",  # there the INR tells
            "label": OUTSIDE if goals in BEYOND_BOTH else OWN_GOAL} if medicine else None


def _beside_its_mark(lab) -> str:
    """Where a marked result lies when its mark says something else: 'inside', 'below' or 'above' a range that may
    be the app's own. An evening cortisol of 5.5, marked High, lies below the typical range of the morning."""
    low, high = lab.get("reference_low"), lab.get("reference_high")
    side = against(lab, low, high) if mark_differs(lab, low, high) else ""
    return "inside" if side == "within" else side


def _unmarked_side(lab, timeline, medicines=None) -> str:
    """'below' or 'above' for a result outside the range beside it that nothing in the records marks, else ''.
    On warfarin an INR has its own goals."""
    side = "" if lab_flag(lab) else against(lab, lab.get("reference_low"), lab.get("reference_high"))
    return side if side in _WHERE.values() and not own_goal(lab, timeline, medicines) else ""


def outside_words(lab, timeline, medicines=None) -> str:
    """What stands where the mark would be for such a result: "Not flagged" alone reads like "fine".

    medicines: medicines_of(timeline), for many results at once.
    """
    side = _unmarked_side(lab, timeline, medicines)
    return f"{side.capitalize()} {'typical' if is_typical_range(lab) else 'its'} range" if side else ""


def unmarked_outside(timeline, known=()) -> list:
    """([a test's results, newest first], 'below' or 'above') for every test whose newest result lies outside the
    range beside it while nothing in the records marks it, the farthest first."""
    found = []
    for results in _newest_by_test(timeline):
        newest = results[0]
        side = _unmarked_side(newest, timeline)
        if not side or any(_is_about(flag, newest) for flag in known):
            continue
        value, edge = plain_number(newest), newest["reference_low" if side == "below" else "reference_high"]
        found.append((abs(value - edge) / (abs(edge) or 1) if value is not None else math.inf, results, side))
    return [(results, side) for _, results, side in sorted(found, key=lambda row: -row[0])]


def _outside_a_typical_range(outside) -> dict:
    """One entry for all of them: the range is the app's own, and the lab may have found nothing to mark."""
    labs, side = [results[0] for results, _ in outside], outside[0][1]
    names, one = [lab_name(lab) for lab in labs], len(labs) == 1
    said = [f"{lab_name(lab)} {lab_result_text(lab)}" + (f" ({_day(lab)})" if _day(lab) else "") for lab in labs]
    on_day = f" on {_day(labs[0])}" if _day(labs[0]) else ""
    return {
        "category": "Lab Finding", "severity": "moderate", "severity_label": OUTSIDE,
        "title": (f"{names[0]} is {side}" if one else f"{_listed(names) if len(names) < 4 else f'{len(names)} results'} are outside")
                 + " a typical range, not marked in your records",
        "description": f"Nothing in your records marks {'it' if one else 'them'}. {TYPICAL}",
        "evidence": [f"{lab_name(lab)}: {lab_result_text(lab)}" + (f" on {_day(lab)}" if _day(lab) else "")
                     + f", {where} the typical range ({range_text(lab)})" for lab, (_, where) in zip(labs, outside)],
        "question_for_doctor": f"My {names[0]} was {lab_result_text(labs[0])}{on_day}. That is {side} a typical range, and "
                               "nothing in my records marks it. Does it need a closer look?" if one else
                               "These results are outside a typical range, and nothing in my records marks them: "
                               f"{_listed(said[:5] + [f'{len(said) - 5} more'] * (len(said) > 5))}. Does one of them need a closer look?",
    }


def _lab_question(lab, timeline) -> str:
    side = against(lab, lab.get("reference_low"), lab.get("reference_high"))
    where = _WHERE.get(flag_direction(lab)) or (side if side in _WHERE.values() else "outside")
    on_day = f" on {_day(lab)}" if _day(lab) else ""
    if goal := own_goal(lab, timeline):
        return (f"My {lab_name(lab)} was {lab_result_text(lab)}{on_day}. "
                f"Is that where it should be for me with {goal['medicine']}?")
    result, mark = lab_result_text(lab), mark_text(lab)
    was = (f"was marked {mark}{on_day}" if result == FLAG_ONLY_TEXT else
           f"was {result}{on_day}, marked {mark} in the records" if _beside_its_mark(lab) else
           f"was {result}{on_day}, {where} the reference range")
    return (f"My {lab_name(lab)} result {was}. "
            f"What could be behind it, and should we check it again or do something about it?")


def question_for_flag(flag, timeline=None) -> str:
    """The analysis's own question for a finding, or one made from the record."""
    written = str(flag.get("question_for_doctor") or "").strip()
    if written:
        return written
    title = str(flag.get("title") or "").strip()
    category = flag.get("category") or ""

    if category in _LAB_CATEGORIES:
        for results in _newest_by_test(timeline):
            marked = is_flagged(lab_flag(results[0])) or own_goal(results[0], timeline)
            if marked and _is_about(flag, results[0]):
                return _lab_question(results[0], timeline)
    if category in ("Monitoring Gap", "screening_gap"):
        test = flag.get("missing_test") or title
        return f"I don't see this in my records: {test}. Do I need it, and how often?"
    if category == "adverse_event":
        medicine = title.split(":")[0].strip()
        if "boxed warning" in title.lower():
            return f"{medicine} has an FDA boxed warning. Does it apply to me, and is there anything we should check?"
        if "recall" in title.lower():
            return f"The FDA lists a recall for {medicine}. Is mine affected, and what should I do?"
        reaction = re.search(r" is '([^']+)'", str(flag.get("description") or ""))
        if reaction:
            return (f"The side effect reported most often to the FDA for {medicine} is "
                    f"{reaction.group(1).lower()}. Is that something I should watch for?")
    if category in ("Imaging Finding", "imaging_change"):
        return f"My imaging report mentions this: {title}. What does it mean for me, and when should we look at it again?"
    if category == "Environmental Risk":
        return f"This is more common where I live: {title}. Does it matter for me, and is there anything we should check?"
    if category == "cross_disciplinary":
        return f"This came up in my records: {title}. Could these things be connected, and who should look at them together?"
    return f"This came up in my records: {title}. What could be behind it, and is there anything we should check?"


def lab_flags(timeline, known) -> list:
    """A finding for every test whose newest result is outside its range.

    `known` are the findings the analysis wrote; a test one of them speaks of isn't repeated.
    The mark in the records decides, for an INR on warfarin also the usual goal, and without a mark the
    range beside the result. Nothing here rates how serious a result is.
    """
    found = []
    for results in _newest_by_test(timeline):
        newest = results[0]
        mark, goal = lab_flag(newest), own_goal(newest, timeline)
        if not (is_flagged(mark) or goal and not goal["met"]) or any(_is_about(flag, newest) for flag in known):
            continue
        reference = range_text(newest)
        whose = "Typical range" if is_typical_range(newest) else "Reference range"
        on_day = f" on {_day(newest)}" if _day(newest) else ""
        words, lies = mark_text(newest), _beside_its_mark(newest)
        critical = re.search(r"\b(critical|panic|hh|ll)\b", mark.lower())
        found.append({
            "category": "Lab Finding",
            "severity": "critical" if critical else "moderate",
            "severity_label": "Marked critical" if critical else goal["label"] if goal else MARKED if lies else OUTSIDE,
            "title": f"{lab_name(newest)} {lab_result_text(newest)} {goal['beside']} {goal['medicine']}" if goal
                     else f"{lab_name(newest)} marked {words}" if lies
                     else f"{lab_name(newest)} {_WHERE.get(flag_direction(newest), 'outside')} the reference range",
            "description": f"{lab_result_text(newest)}{on_day}. "
                           + (goal["says"] if goal else f"{whose}: {reference}." if reference
                              else f"The record marks it \"{mark}\".")
                           + (f" The records mark it {words}, though it's {lies} that range." if lies and not goal else ""),
            "evidence": [f"{_day(lab) or 'No date'}: {lab_result_text(lab)}" for lab in results[:3]],
            "question_for_doctor": _lab_question(newest, timeline),
        })
    typical = []
    for results, side in unmarked_outside(timeline, known):
        newest = results[0]
        if is_typical_range(newest):
            typical.append((results, side))
            continue
        on_day = f" on {_day(newest)}" if _day(newest) else ""
        found.append({
            "category": "Lab Finding", "severity": "moderate", "severity_label": OUTSIDE,
            "title": f"{lab_name(newest)} {side} the reference range",
            "description": f"{lab_result_text(newest)}{on_day}. Reference range: {range_text(newest)}. Nothing in your records marks it.",
            "evidence": [f"{_day(lab) or 'No date'}: {lab_result_text(lab)}" for lab in results[:3]],
            "question_for_doctor": _lab_question(newest, timeline),
        })
    return found + ([_outside_a_typical_range(typical)] if typical else [])


def gaps_by_test(gaps) -> list:
    """One entry for each missing test, with every condition that asks for it."""
    merged = {}
    for gap in gaps:
        entry = merged.setdefault(gap["missing_test"], {**gap, "conditions": []})
        if gap["condition"] not in entry["conditions"]:
            entry["conditions"].append(gap["condition"])
    return list(merged.values())


def _listed(words) -> str:
    words = list(words)
    return words[0] if len(words) == 1 else ", ".join(words[:-1]) + " and " + words[-1]


def question_for_gap(gap) -> str:
    conditions = _listed(c.lower() for c in gap.get("conditions") or [gap["condition"]])
    if gap["status"] == "never_tested":
        return (f"I have {conditions}, and I don't see this test in my records: {gap['missing_test']}. "
                f"It's typically done {gap['expected_frequency']}. Should we schedule one?")
    return (f"My last {gap['missing_test']} was on {day_text(gap['last_tested'])}. For {conditions} it's "
            f"typically done {gap['expected_frequency']}. Should we repeat it?")
