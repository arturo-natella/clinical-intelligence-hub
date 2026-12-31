"""
Clinical Intelligence Hub: the ranges a text prints

A model that reads a lab report can answer with a usual range from memory. A
range counts as the record's only when the text prints it as one: two numbers
joined as a range ("3.5-5.1", "3.5 to 5.1 mmol/L"), a limit on one side
("<100", "> OR = 60", "40 or greater"), or a FHIR record's low and high. The
same two numbers apart, like a height and a phone number, are not a range. A
layout this does not know, such as low and high in columns of their own, gives
none, and the app then marks the range it fills in as its own.
"""

import re
from collections import Counter
from typing import Optional

_DASH = r"\-" "\u2010\u2011\u2013\u2014\u2212~"
_NUMBER = r"(?:\d+(?:[.,]\d+)*|(?<![a-z\d])\.\d+)"  # "Ref.70" is 70, not .70
# A number stands on its own: not inside a longer one, a day, a phone number, a page count or "x10E3".
_START = rf"(?<![a-z\d^*])(?<!\d[.,/:{_DASH}])(?<!page )(?<!pages )"
_END = rf"(?!\d|[.,/:{_DASH}]\d)"
_GAP = r"[ \t\u00a0]{0,10}"
_UNIT = rf"(?:[a-z\u00b5\u03bc%][a-z\u00b5\u03bc%/\d.^*]{{0,15}}{_GAP})?"
_OR_EQUAL = r"\s{0,3}(?:(?:or\s{0,3}|/)(?:equal\s{1,3}(?:to\s{1,3})?)?)?=?\s{0,3}"

# Looked for at every position: "1 -2 to +3" holds "1 -2" and "-2 to +3". A dash that
# opens a line starts a list, so the two numbers may part only after it.
_BETWEEN = re.compile(
    rf"(?=(?:{_START}|(?<!\d)(?=[-\u2212+]))([-\u2212+]?{_NUMBER}){_GAP}{_UNIT}"
    rf"(?:[{_DASH}]{{1,2}}|to|through|thru)\s{{0,10}}([-\u2212+]?{_NUMBER}){_END})", re.I)
# Words a sentence would use as well ("under 100", "at least 40 minutes") are left out.
_UP_TO = re.compile(
    rf"(?:<|\u2264|&lt;|\b(?<!no )(?<!not )less than|\bnot? more than){_OR_EQUAL}({_NUMBER}){_END}"
    rf"|{_START}({_NUMBER}){_GAP}{_UNIT}(?:or|and) (?:less|lower|below|under)\b", re.I)
_FROM = re.compile(
    rf"(?:>|\u2265|&gt;|\b(?<!no )(?<!not )(?:more|greater|higher) than|\bnot? less than){_OR_EQUAL}({_NUMBER}){_END}"
    rf"|{_START}({_NUMBER}){_GAP}{_UNIT}(?:or|and) (?:greater|more|higher|above|over)\b", re.I)
_LOW, _HIGH = (
    rf'"{bound}"\s*:\s*\{{[^{{}}]*?"value"\s*:\s*(-?{_NUMBER})[^{{}}]*\}}' for bound in ("low", "high"))
_FHIR = re.compile(rf"{_LOW}\s*,\s*{_HIGH}|{_HIGH}\s*,\s*{_LOW}|{_LOW}|{_HIGH}")


def _number(written: Optional[str]) -> Optional[float]:
    """The number, or None for "1.2.2000". A comma groups thousands ("150,000") or marks decimals ("3,5")."""
    if written is None:
        return None
    written = written.replace("\u2212", "-")
    grouped = re.fullmatch(r"[-+]?[1-9]\d{0,2}(?:,\d{3})+(?:\.\d+)?", written)
    try:
        return float(written.replace(",", "" if grouped else "."))
    except ValueError:
        return None


def printed_ranges(text: str) -> Counter:
    """How often the text prints each (low, high) as a range; the open side of a limit is None."""
    found = [(_number(low), _number(high)) for low, high in _BETWEEN.findall(text)]
    found = [pair for pair in found if None not in pair]
    found += [(None, _number(before or after)) for before, after in _UP_TO.findall(text)]
    found += [(_number(before or after), None) for before, after in _FROM.findall(text)]
    for low, high, high_first, low_last, only_low, only_high in _FHIR.findall(text):
        found.append((_number(low or low_last or only_low or None),
                      _number(high or high_first or only_high or None)))
    return Counter(pair for pair in found if pair != (None, None))
