"""
Clinical Intelligence Hub — Whole-Token Text Matching

Record text and clinical terms are compared as whole tokens, never as raw
substrings. Substring tests let short forms fire inside unrelated words:
"tia" in "essential", "mi" in "albumin", "pe" in "hypertension", and the
rule-out "normal EEG" inside "abnormal EEG". The Snowball engine and its
synonym matcher route every comparison between patient text and a condition
pattern or synonym through mentions(). What counts as a finding of the person
goes through stated(), which also reads "no", "denies" and "mother had".
"""

import re
import unicodedata
from functools import lru_cache

from src.analysis.diagnostic_engine.evidence_match import Evidence

# A hyphen or underscore keeps a compound together, because its parts mean
# something else on their own: "pre-diabetes" is not diabetes, "anti-Mi-2" is
# not an MI, and "non-caseating granulomas" must not satisfy the rule-out
# "caseating granulomas". "<" and ">" stay as tokens so "age <50" and
# "age >50" remain different findings.
_TOKEN_RE = re.compile(r"[a-z0-9]+(?:[-_][a-z0-9]+)*|[<>]")


def _tokens(text: str) -> tuple:
    """Lowercase word tokens, with accents and apostrophes folded away."""
    text = text.lower()
    if not text.isascii():
        text = "".join(
            ch for ch in unicodedata.normalize("NFKD", text)
            if not unicodedata.combining(ch)
        )
    return tuple(_TOKEN_RE.findall(text.replace("'", "").replace("’", "")))


def _token_matches(found: str, wanted: str) -> bool:
    """Exact token, or the plural of a word of 4+ characters ("seizures").

    Abbreviations of 3 characters or fewer only ever match exactly, so
    "caps" (capsules) is not "cap" (community-acquired pneumonia).
    """
    if found == wanted:
        return True
    return len(wanted) >= 4 and found in (wanted + "s", wanted + "es")


def words_in(text: str) -> frozenset:
    return frozenset(_tokens(text))


@lru_cache(maxsize=None)
def _begins_with(phrase: str) -> tuple:
    first, *more = _tokens(phrase) or ("",)
    return (first,) if more or len(first) < 4 else (first, first + "s", first + "es")


def may_mention(words: frozenset, phrase: str) -> bool:
    """False when the phrase's first word is not among a text's words. Spares a look at every sentence."""
    return any(first in words for first in _begins_with(phrase))


def mentions(text: str, phrase: str) -> bool:
    """True when ``phrase`` occurs in ``text`` as a run of whole tokens."""
    wanted = _tokens(phrase)
    found = _tokens(text)
    size = len(wanted)
    if not size or size > len(found):
        return False
    head, last = wanted[:-1], wanted[-1]
    for start in range(len(found) - size + 1):
        if (found[start:start + size - 1] == head
                and _token_matches(found[start + size - 1], last)):
            return True
    return False


# "H. pylori": this full stop ends no sentence.
_SHORT_GENUS = re.compile(r"\b([A-Z])\.\s+(?=[a-z])")
_CLOSED_UP = re.compile(r"\b([A-Z])\.(?=[a-z])")

# Longer names that hold a finding's word and mean something else.
SOMETHING_ELSE = {
    "hypertension": ("pulmonary hypertension", "pulmonary arterial hypertension", "portal hypertension",
                     "ocular hypertension", "intracranial hypertension"),
    "diabetes": ("diabetes insipidus", "gestational diabetes"),
    "lupus": ("lupus anticoagulant",),
    "depression": ("ST depression", "PR depression", "respiratory depression", "marrow depression"),
    "edema": ("macular edema", "pulmonary edema", "cerebral edema", "corneal edema", "marrow edema"),
    "neuropathy": ("optic neuropathy",),
    "stroke": ("stroke volume", "stroke prevention", "heat stroke"),
    "kidney failure": ("acute kidney failure",),
    "renal failure": ("acute renal failure",),
    "confused": ("confused about", "confused by"),
}


def stated(text: str, phrase: str) -> str:
    """The sentence of ``text`` that names ``phrase`` as something the person has, or "".

    "No gallstones" mentions gallstones and states none. Denials, doubts and relatives are
    read by the rules the pattern alerts use, so the app reads a sentence one way everywhere.
    """
    if not mentions(text, phrase):
        return ""
    said = Evidence(text_entries=[_SHORT_GENUS.sub(r"\1.", text)]).find_text(
        _SHORT_GENUS.sub(r"\1.", phrase), but_not=SOMETHING_ELSE.get(phrase.lower().strip(), ()))
    return _CLOSED_UP.sub(r"\1. ", said).rstrip(". ")


_KIN = (r"(?:(?:maternal|paternal)\s+)?(?:(?:grand|great[- ]?)*(?:mother|father|aunt|uncle)|grandparent|parent|mom|dad|"
        r"sister|brother|sibling|cousin|daughter|son|niece|nephew|husband|wife|spouse|partner)s?")
_OF_THE_PAST = re.compile(
    r"^\W*(?:(?:personal|past)\s+(?:medical\s+)?(?:history|hx)|history\s+of|hx\s+of|h/o)\b", re.I)
_OF_FAMILY = re.compile(
    r"^\W*(?:(?:family|fam)\s+(?:medical\s+)?(?:history|hx)|fhx?|f/h)\b"
    rf"|^\W*{_KIN}\s*(?::|with\b|had\b|has\b|died\b)|[,(]\s*{_KIN}\W*$"
    rf"|\bin\s+(?:(?:his|her|their|the|my)\s+)?{_KIN}\W*$"
    r"|\bruns?\s+in\s+(?:(?:his|her|their|the|my)\s+)?family\b", re.I)


def tells_of_family(name) -> bool:
    """True when an entry among the diagnoses is a relative's: "Family history of diabetes"."""
    return bool(_OF_FAMILY.search(str(name or "")))


def tells_of_family_or_past(name) -> bool:
    """True when an entry among the diagnoses is no news of its day: "Family history of diabetes",
    "Mother with lupus", "Personal history of melanoma". Lists of problems hold such entries."""
    return tells_of_family(name) or bool(_OF_THE_PAST.search(str(name or "")))


def stated_of_a_relative(text: str, phrase: str) -> bool:
    """True when ``text`` names ``phrase`` as a relative's: "Family history of diabetes"."""
    return bool(Evidence(text_entries=[text]).find_family(phrase))
