"""
Clinical Intelligence Hub: checks that may be reported as not found

A check the records do not show is named only when a published recommendation
asks for it, and each entry here carries that source, which someone opened.
Nothing is said about a check without one.
"""

import re
from calendar import monthrange
from datetime import date

from src.analysis.flag_questions import lab_name
from src.analysis.text_match import _tokens, mentions
from src.standardization.record_categories import lab_has_result


def _ada(section: str, article: str) -> dict:
    return {"title": f"American Diabetes Association, Standards of Care in Diabetes 2026, section {section}",
            "url": f"https://pmc.ncbi.nlm.nih.gov/articles/{article}/"}


CHECKS = [
    {"when": {"kind": "diagnosis", "phrases": ["type 2 diabetes"]},
     "check": "A urine albumin result",
     "found_in": {"labs": ["urine albumin", "microalbumin", "albumin creatinine ratio", "uacr",
                           "albumin creat", "alb creat", "microalb", "urine alb"],
                  # One word of each, in either order: "Albumin, Urine" is the same test.
                  "labs_both": [["albumin", "alb", "microalbumin", "microalb", "malb"],
                                ["urine", "urinary", "ur", "creatinine", "creat"]]},
     "months": 12,
     "source": _ada("11, recommendation 11.1a", "PMC12690176")},
    {"when": {"kind": "diagnosis", "phrases": ["diabetic retinopathy"]},
     "check": "A dilated eye exam",
     "found_in": dict.fromkeys(("procedures", "imaging"), [
         "dilated eye exam", "dilated retinal", "fundoscopy", "retinal exam", "dilated fundus", "fundus exam",
         "fundus photography", "ophthalmoscopy", "retinal screening", "retinal imaging", "diabetic eye exam"]),
     "months": 12,
     "source": _ada("12, recommendation 12.5", "PMC12690177")},
    {"when": {"kind": "diagnosis", "phrases": ["diabetic peripheral neuropathy", "diabetic neuropathy"]},
     "check": "A nerve or foot check",
     "found_in": dict.fromkeys(("procedures", "imaging"), [
         "foot exam", "monofilament", "nerve conduction", "foot examination", "diabetic foot",
         "electromyography", "emg", "neuropathy screening"]),
     "months": 12,
     "source": _ada("12, recommendation 12.17", "PMC12690177")},
    {"when": {"kind": "medicine", "phrases": ["metformin"]},
     "check": "A vitamin B12 result",
     "found_in": {"labs": ["vitamin b12", "b12", "cobalamin", "b 12"]},
     "months": None,
     "source": _ada("9", "PMC12690185")},
]

_DAY_FIELDS = {"procedures": "procedure_date", "imaging": "study_date"}
# A condition name with one of these is not this person having the condition.
_NEGATIONS = {"no", "not", "without", "denies", "denied", "negative", "ruled", "rule", "absent"}
_NOT_THEIRS = ["family history", "family hx", "fhx", "screening for", "risk of", "at risk"]


def usable(entries: list) -> list:
    """The entries that name their source: a title and an https address."""
    return [entry for entry in entries
            if (source := entry.get("source") or {}).get("title")
            and str(source.get("url") or "").startswith("https://")]


def _months_before(day: date, months: int) -> date:
    year, month = divmod(day.year * 12 + day.month - 1 - months, 12)
    return date(year, month + 1, min(day.day, monthrange(year, month + 1)[1]))


def _spaced(text: str) -> str:
    """"Albumin-Creatinine" and "Albumin/Creatinine" are the same words as written apart."""
    return re.sub(r"[-/]", " ", text)


def _says(texts: list, words: list) -> bool:
    return any(mentions(text, word) for text in texts for word in words)


def _matching_days(timeline: dict, found_in: dict, today: date) -> list:
    """The day of each record that shows the check, None for an undated one, none after today."""
    from src.analysis.since_last_visit import _iso_day, _lab_day

    days = []
    for section, words in found_in.items():
        if section == "labs_both":
            continue
        for record in timeline.get(section, []):
            if section == "labs":
                if not lab_has_result(record):
                    continue
                texts, day = [lab_name(record)], _lab_day(record)
            else:
                texts = [str(record.get(key) or "") for key in ("name", "description", "modality")]
                day = _iso_day(record.get(_DAY_FIELDS[section]))
            texts = [_spaced(text) for text in texts]
            both = found_in.get("labs_both") if section == "labs" else None
            if _says(texts, words) or (both and all(_says(texts, one) for one in both)):
                days.append(day)
    return [day for day in days if day is None or day <= today.isoformat()]


def _began(record: dict, courses: list):
    """The day the medicine began, or None when the records do not give it.

    A course that ended the day this one started means it was not new that day,
    so the start is that course's, and so on back.
    """
    from src.analysis.since_last_visit import _iso_day

    day = _iso_day(record.get("start_date"))
    while day:
        earlier = [start for course in courses if _iso_day(course.get("end_date")) == day
                   if (start := _iso_day(course.get("start_date"))) is None or start < day]
        if not earlier:
            break
        day = min(filter(None, earlier), default=None)
    return day


def _medicine_applies(medications: list, phrases: list, today: date):
    """'<name> since <day>' for the active medicine a phrase names, or None."""
    from src.analysis.since_last_visit import _iso_day, _plain, medicine_day_text

    found = []
    for med in medications:
        name = str(med.get("name") or "")
        status = str(med.get("status") or "unknown").lower()
        active = status == "active" or (status == "unknown" and not med.get("end_date"))
        if not active or not any(mentions(name, phrase) for phrase in phrases):
            continue
        day = _began(med, [other for other in medications if _plain(other.get("name")) == _plain(name)])
        if day and day > today.isoformat():
            day = None
        found.append((day is None, day or "", name))
    if not found:
        return None
    _, day, name = min(found)  # the earliest start on file, then the name
    return f"{name} since {medicine_day_text(day)}" if day else name


def _has(name: str, phrase: str) -> bool:
    """Whether the name says the person has what the phrase names: mentioned, and in
    none of the three words before it negated."""
    if _says([_spaced(name)], _NOT_THEIRS):
        return False
    words, size = _tokens(name), len(_tokens(phrase))
    return any(mentions(" ".join(words[at:at + size]), phrase) and not _NEGATIONS & set(words[max(at - 3, 0):at])
               for at in range(len(words)))


def _condition_applies(timeline: dict, phrases: list):
    """The first condition Visit Prep lists that a phrase names, or None."""
    from src.analysis.visit_prep import VisitPrepGenerator

    for condition in VisitPrepGenerator()._active_conditions(timeline):
        name = str(condition["name"] or "")
        if any(_has(name, phrase) for phrase in phrases):
            return name
    return None


def not_found(timeline: dict, today: date, entries: list = CHECKS) -> list:
    """The checks that apply to this person and that the records do not show, in table order."""
    missing = []
    for entry in usable(entries):
        phrases = entry["when"]["phrases"]
        if entry["when"]["kind"] == "medicine":
            applies = _medicine_applies(timeline.get("medications", []), phrases, today)
        else:
            applies = _condition_applies(timeline, phrases)
        if applies is None:
            continue
        days = _matching_days(timeline, entry["found_in"], today)
        dated = [day for day in days if day]
        if entry["months"] is None:
            shown = bool(days)
        else:
            since = _months_before(today, entry["months"]).isoformat()
            shown = any(day >= since for day in dated)
        if not shown:
            missing.append({"check": entry["check"], "last": max(dated, default=None),
                            "undated": None in days,
                            "applies": applies, "source": dict(entry["source"])})
    return missing
