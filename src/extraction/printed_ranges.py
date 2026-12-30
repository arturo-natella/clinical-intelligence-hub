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
from typing import Optional

_DASH = r"\-" "\u2010\u2011\u2013\u2014\u2212~"
_NUMBER = r"(?:\d+(?:[.,]\d+)*|(?<![a-z\d])\.\d+)"  # "Ref.70" is 70, not .70
# A number stands on its own: not inside a longer one, a day or a phone number.
_START = rf"(?<!\d)(?<!\d[.,/:{_DASH}])"
_END = rf"(?!\d|[.,/:{_DASH}]\d)"
_UNIT = r"(?:[a-z\u00b5\u03bc%][a-z\u00b5\u03bc%/]{0,11}\s{0,3})?"
_OR_EQUAL = r"\s{0,3}(?:or\s{1,3}(?:equal\s{1,3}(?:to\s{1,3})?)?)?=?\s{0,3}"

# Looked for at every position: "1 -2 to +3" holds "1 -2" and "-2 to +3".
_BETWEEN = re.compile(
    rf"(?=(?:{_START}|(?<!\d)(?=[-\u2212+]))([-\u2212+]?{_NUMBER})\s{{0,3}}{_UNIT}"
    rf"(?:[{_DASH}]{{1,2}}|to|through|thru)\s{{0,3}}([-\u2212+]?{_NUMBER}){_END})", re.I)
_UP_TO = re.compile(
    rf"(?:<|\u2264|&lt;|\b(?<!no )(?<!not )less than|\bbelow|\bunder|\bup to|\bno more than|\bnot more than)"
    rf"{_OR_EQUAL}({_NUMBER}){_END}"
    rf"|{_START}({_NUMBER})\s{{0,3}}{_UNIT}or (?:less|lower|below|under)\b", re.I)
_FROM = re.compile(
    rf"(?:>|\u2265|&gt;|\b(?<!no )(?<!not )(?:more|greater|higher) than|\babove|\bover|\bat least|\bnot? less than)"
    rf"{_OR_EQUAL}({_NUMBER}){_END}"
    rf"|{_START}({_NUMBER})\s{{0,3}}{_UNIT}or (?:greater|more|higher|above|over)\b", re.I)
_FHIR_LOW, _FHIR_HIGH = (
    rf'"{bound}"\s*:\s*\{{[^{{}}]*?"value"\s*:\s*(-?{_NUMBER})[^{{}}]*\}}' for bound in ("low", "high"))
_FHIR = re.compile(rf"{_FHIR_LOW}\s*,\s*{_FHIR_HIGH}|{_FHIR_LOW}|{_FHIR_HIGH}")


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


def printed_ranges(text: str) -> set:
    """Every (low, high) the text prints as a range; the open side of a limit is None."""
    found = {(_number(low), _number(high)) for low, high in _BETWEEN.findall(text)}
    found = {pair for pair in found if None not in pair}
    found |= {(None, _number(before or after)) for before, after in _UP_TO.findall(text)}
    found |= {(_number(before or after), None) for before, after in _FROM.findall(text)}
    for low, high, only_low, only_high in _FHIR.findall(text):
        found.add((_number(low or only_low or None), _number(high or only_high or None)))
    return found - {(None, None)}
