"""
Clinical Intelligence Hub: a question for the doctor with every finding

A finding without a question leaves the reader alone with it. The analysis writes
its own question for some findings; the others get one here, from what the record
says and nothing else: no cause, no rating, no advice.
"""

import re
from datetime import date

from src.analysis.text_match import mentions
from src.standardization.record_categories import (
    flag_direction, is_flagged, lab_flag, lab_result_text, lab_test_key, newest_results, number_text,
)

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


def _lab_question(lab) -> str:
    where = _WHERE.get(flag_direction(lab), "outside")
    on_day = f" on {_day(lab)}" if _day(lab) else ""
    return (f"My {lab_name(lab)} result was {lab_result_text(lab)}{on_day}, {where} the reference range. "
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
            if is_flagged(lab_flag(results[0])) and _is_about(flag, results[0]):
                return _lab_question(results[0])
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
    The lab's own mark decides. Nothing here rates how serious a result is.
    """
    found = []
    for results in _newest_by_test(timeline):
        newest = results[0]
        mark = lab_flag(newest)
        if not is_flagged(mark) or any(_is_about(flag, newest) for flag in known):
            continue
        reference = range_text(newest)
        on_day = f" on {_day(newest)}" if _day(newest) else ""
        critical = re.search(r"\b(critical|panic|hh|ll)\b", mark.lower())
        found.append({
            "category": "Lab Finding",
            "severity": "critical" if critical else "moderate",
            "severity_label": "Marked critical" if critical else "Outside range",
            "title": f"{lab_name(newest)} {_WHERE.get(flag_direction(newest), 'outside')} the reference range",
            "description": f"{lab_result_text(newest)}{on_day}. "
                           + (f"Reference range: {reference}." if reference else f"The record marks it \"{mark}\"."),
            "evidence": [f"{_day(lab) or 'No date'}: {lab_result_text(lab)}" for lab in results[:3]],
            "question_for_doctor": _lab_question(newest),
        })
    return found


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
