"""
Clinical Intelligence Hub — Whole-Token Text Matching

Record text and clinical terms are compared as whole tokens, never as raw
substrings. Substring tests let short forms fire inside unrelated words:
"tia" in "essential", "mi" in "albumin", "pe" in "hypertension", and the
rule-out "normal EEG" inside "abnormal EEG". The Snowball engine and its
synonym matcher route every comparison between patient text and a condition
pattern or synonym through mentions().
"""

import re
import unicodedata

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
