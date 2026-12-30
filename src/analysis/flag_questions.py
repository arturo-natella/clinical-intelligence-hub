"""
Clinical Intelligence Hub: a question for the doctor with every finding

A finding without a question leaves the reader alone with it. The analysis writes
its own question for some findings; the others get one here, from what the record
says and nothing else: no cause, no rating, and one piece of advice, not to wait
with a result the lab marked critical.
"""

import math
import re
from datetime import date, timedelta

from src.analysis.med_lab_mapping import BEYOND_BOTH, INR_GOALS, clotting, dosed_by_inr, inr_goals, inr_words
from src.analysis.text_match import mentions
from src.standardization.loinc import is_typical_range, longer_names
from src.standardization.record_categories import (
    FLAG_ONLY_TEXT, against, flag_direction, is_flagged, lab_flag, lab_result_text, lab_test_key, mark_differs, mark_text,
    marked_critical, matches_test, newest_results, number_text, plain_number, result_day, says_abnormal,
)

# A lab must alert whoever ordered the test at once (42 CFR 493.1291(g)), so this never waits for a visit
CRITICAL = ("A result marked critical may need care right away, and labs tell the doctor who ordered the test at once. "
            "If nobody has talked with you about it, call your doctor today.")

# On these nobody has put a rating
OUTSIDE, OWN_GOAL, MARKED = "Outside range", "Has its own goal", "Marked in the records"
MARKED_CRITICAL = "Marked critical"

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


def critical_note(lab) -> str:
    """What to do about a result marked critical, else ''. One from over a year ago, like the lactate of a hospital
    stay that nobody repeated, can wait for the visit, and would bury the one that can't."""
    day, year_ago = result_day(lab), (date.today() - timedelta(days=365)).isoformat()
    return CRITICAL if marked_critical(lab) and (not day or day >= year_ago[:len(day)]) else ""


def critical_notes(timeline) -> dict:
    """id(result) -> critical_note, for the newest result of each test."""
    return {id(results[0]): critical_note(results[0]) for results in _newest_by_test(timeline)}


def with_critical_notes(known, timeline) -> list:
    """The findings of the analysis, where one names a result that can't wait with what to do about it."""
    urgent = [results[0] for results in _newest_by_test(timeline) if critical_note(results[0])]
    return [{**flag, "severity": "critical", "severity_label": MARKED_CRITICAL,
             "description": f"{flag.get('description') or ''} {CRITICAL}".strip()}
            if any(_covers(flag, lab) for lab in urgent) else flag for flag in known or []]


def _one_test(lab, other) -> bool:
    return matches_test(lab, lab_name(other)) or matches_test(other, lab_name(lab))


def _is_about(flag, lab) -> bool:
    """Whether a lab finding speaks of this test: by its name, or its first word and value.
    "Hemoglobin A1c" speaks of another test than hemoglobin."""
    if flag.get("category") not in _LAB_CATEGORIES:
        return False
    said = " ".join(str(flag.get(key) or "") for key in ("title", "description", "detail")).replace("-", " ")
    name = lab_name(lab)

    def named(way) -> bool:
        text = f" {' '.join(re.findall(r'[a-z0-9]+|[<>]', said.lower()))} "
        for longer in longer_names(way):
            if not _one_test(lab, {"name": longer}):  # "hs-CRP" is the "CRP (hs)" of the record
                text = text.replace(f" {longer} ", " ")
        return mentions(text, way)

    written = [re.sub(r"\([^)]*\)", " ", name).strip(), *re.findall(r"\(([^)]*)\)", name)]
    if any(len(way) > 2 and named(way) for way in written):
        return True
    return bool(name) and named(name.split()[0]) and mentions(said, str(lab.get("value")))


def _covers(flag, lab) -> bool:
    """Whether a finding speaks of this very result, by its value."""
    if not _is_about(flag, lab):
        return False
    evidence = flag.get("evidence") if isinstance(flag.get("evidence"), list) else []
    said = " ".join(str(part or "") for part in (*map(flag.get, ("title", "description", "detail")), *evidence)).lower()
    value = plain_number(lab)
    if value is None:
        return lab_result_text(lab).lower() in said
    return value in {float(number.replace(",", "")) for number in re.findall(r"\d[\d,]*(?:\.\d+)?", said)}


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


def _outside(lab, borrowed, timeline, medicines=None) -> dict | None:
    """Where a result lies that is outside its range while nothing in the records marks it, else None.

    borrowed: whose range the chart reads the test's results against when they came without one.
    On warfarin an INR is held against its usual goals. medicines: medicines_of(timeline), for many results at once.
    """
    if lab_flag(lab):
        return None
    if goal := own_goal(lab, timeline, medicines):
        side = inr_goals(lab)[0]
        return {"side": side, "of": f"the usual goals with {goal['medicine']}", "short": "usual goals", "range": "",
                "typical": False, "goal": goal, "edge": INR_GOALS[0][0] if side == "below" else INR_GOALS[1][1],
                } if inr_goals(lab) in BEYOND_BOTH else None
    ranged = borrowed.get(id(lab), lab)
    side, typical = against(lab, ranged.get("reference_low"), ranged.get("reference_high")), is_typical_range(ranged)
    return {"side": side, "of": "a typical range" if typical else "its range", "short": "typical range" if typical else "its range",
            "range": range_text(ranged), "typical": typical, "goal": None,
            "edge": ranged["reference_low" if side == "below" else "reference_high"]} if side in _WHERE.values() else None


def outside_words(timeline) -> dict:
    """id(result) -> "Above typical range" and the like, for each outside its range that nothing in the records marks.
    It stands where the mark would be: "Not flagged" alone reads like "fine"."""
    from src.report.lab_charts import borrowed_ranges
    from src.report.one_axis import medicines_of

    medicines, words = medicines_of(timeline), {}
    for results in _newest_by_test(timeline):
        borrowed = borrowed_ranges(results)
        for lab in results:
            if found := _outside(lab, borrowed, timeline, medicines):
                words[id(lab)] = f"{found['side'].capitalize()} {found['short']}"
    return words


def unmarked_outside(timeline, known=()) -> list:
    """Every test whose newest result is outside its range while nothing in the records marks it, the farthest first:
    what _outside says about it, with the test's "results", newest first.

    One that a newer result of the test follows under another code, unit or name isn't the newest.
    """
    from src.report.lab_charts import borrowed_ranges

    tests, found = _newest_by_test(timeline), []
    for results in tests:
        newest = results[0]
        outside = _outside(newest, borrowed_ranges(results), timeline)
        if (not outside or any(_covers(flag, newest) for flag in known)
                or any(result_day(newest) < result_day(other[0]) and _one_test(newest, other[0]) for other in tests)):
            continue
        value, edge = plain_number(newest), outside["edge"]
        found.append((abs(value - edge) / (abs(edge) or 1) if value is not None else math.inf, {**outside, "results": results}))
    return [entry for _, entry in sorted(found, key=lambda row: -row[0])]


def _outside_a_typical_range(outside) -> dict:
    """One entry for all of them: the range is the app's own, and the lab may have found nothing to mark."""
    labs, side = [entry["results"][0] for entry in outside], outside[0]["side"]
    names, one = [lab_name(lab) for lab in labs], len(labs) == 1
    said = [f"{lab_name(lab)} {lab_result_text(lab)}" + (f" ({_day(lab)})" if _day(lab) else "") for lab in labs]
    on_day = f" on {_day(labs[0])}" if _day(labs[0]) else ""
    return {
        "category": "Lab Finding", "severity": "moderate", "severity_label": OUTSIDE,
        "title": (f"{names[0]} is {side}" if one else f"{_listed(names) if len(names) < 4 else f'{len(names)} results'} are outside")
                 + " a typical range, not marked in your records",
        "description": f"Nothing in your records marks {'it' if one else 'them'}. {TYPICAL}",
        "evidence": [f"{lab_name(lab)}: {lab_result_text(lab)}" + (f" on {_day(lab)}" if _day(lab) else "")
                     + f", {entry['side']} the typical range ({entry['range']})" for lab, entry in zip(labs, outside)],
        "tests": names,
        "question_for_doctor": f"My {names[0]} was {lab_result_text(labs[0])}{on_day}. That is {side} a typical range, and "
                               "nothing in my records marks it. Does it need a closer look?" if one else
                               "These results are outside a typical range, and nothing in my records marks them: "
                               f"{_listed(said[:5] + [f'{len(said) - 5} more'] * (len(said) > 5))}. Does one of them need a closer look?",
    }


def _only_marked(lab) -> bool:
    """Whether the mark is all there is to say: the range says something else, or only the app's own range could
    tell which way a "*" or "Abnormal" points."""
    return bool(_beside_its_mark(lab)) or says_abnormal(lab_flag(lab)) and is_typical_range(lab)


def _lab_question(lab, timeline) -> str:
    side = against(lab, lab.get("reference_low"), lab.get("reference_high"))
    where = _WHERE.get(flag_direction(lab)) or (side if side in _WHERE.values() else "outside")
    on_day = f" on {_day(lab)}" if _day(lab) else ""
    if goal := own_goal(lab, timeline):
        return (f"My {lab_name(lab)} was {lab_result_text(lab)}{on_day}. "
                f"Is that where it should be for me with {goal['medicine']}?")
    result, mark = lab_result_text(lab), mark_text(lab)
    was = (f"was marked {mark}{on_day}" if result == FLAG_ONLY_TEXT else
           f"was {result}{on_day}, marked {mark} in the records" if _only_marked(lab) or marked_critical(lab) else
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
    """A finding for every test whose newest result is outside its range, what can't wait first.

    `known` are the findings the analysis wrote; a result one of them names isn't repeated.
    The mark in the records decides, for an INR on warfarin also the usual goal, and without a mark the
    range beside the result. Nothing here rates how serious a result is.
    """
    found = []
    for results in _newest_by_test(timeline):
        newest = results[0]
        mark, goal, urgent = lab_flag(newest), own_goal(newest, timeline), critical_note(newest)
        if not (is_flagged(mark) or goal and not goal["met"]) or any(_covers(flag, newest) for flag in known):
            continue
        reference = range_text(newest)
        whose = "Typical range" if is_typical_range(newest) else "Reference range"
        on_day = f" on {_day(newest)}" if _day(newest) else ""
        words, lies, only_marked = mark_text(newest), _beside_its_mark(newest), _only_marked(newest)
        found.append({
            "category": "Lab Finding",
            "severity": "critical" if urgent else "moderate",
            "severity_label": MARKED_CRITICAL if marked_critical(newest) else
                              goal["label"] if goal else MARKED if only_marked else OUTSIDE,
            "title": f"{lab_name(newest)} {lab_result_text(newest)} {goal['beside']} {goal['medicine']}" if goal
                     else f"{lab_name(newest)} marked {words}" if only_marked
                     else f"{lab_name(newest)} {_WHERE.get(flag_direction(newest), 'outside')} the reference range",
            "description": f"{lab_result_text(newest)}{on_day}. "
                           + (goal["says"] if goal else f"{whose}: {reference}." if reference
                              else f"The record marks it \"{mark}\".")
                           + (f" The records mark it {words}" + (f", though it's {lies} that range." if lies else ".")
                              if only_marked and reference and not goal else "")
                           + (f" {urgent}" if urgent else ""),
            "evidence": [f"{_day(lab) or 'No date'}: {lab_result_text(lab)}" for lab in results[:3]],
            "question_for_doctor": _lab_question(newest, timeline), "tests": [lab_name(newest)],
        })
    found.sort(key=lambda flag: (flag["severity"] != "critical", flag["severity_label"] != MARKED_CRITICAL))
    typical = []
    for entry in unmarked_outside(timeline, known):
        results, newest = entry["results"], entry["results"][0]
        if entry["typical"]:
            typical.append(entry)
        if entry["typical"] or entry["goal"]:  # an INR that misses its goals is among those above
            continue
        on_day = f" on {_day(newest)}" if _day(newest) else ""
        found.append({
            "category": "Lab Finding", "severity": "moderate", "severity_label": OUTSIDE,
            "title": f"{lab_name(newest)} {entry['side']} the reference range",
            "description": f"{lab_result_text(newest)}{on_day}. Reference range: {entry['range']}. Nothing in your records marks it.",
            "evidence": [f"{_day(lab) or 'No date'}: {lab_result_text(lab)}" for lab in results[:3]],
            "question_for_doctor": _lab_question(newest, timeline), "tests": [lab_name(newest)],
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
