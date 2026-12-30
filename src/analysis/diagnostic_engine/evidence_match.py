"""How the pattern rules read one person's record.

A lab result counts only under its own test's name and in the direction asked for, and each
test's newest day of results decides. Text counts in whole words, and not when its sentence denies
the finding, doubts it, gives it as the reason for a test or speaks of a relative. A medicine
is never a lab result or a complaint.

Every match comes back as the person's own line, for the alert to show. Nothing here writes
those lines to a log.
"""

from __future__ import annotations

import re
import unicodedata
from datetime import date
from itertools import dropwhile, takewhile

from src.analysis.imaging_findings import normalize_findings
from src.models import is_negated_status
from src.standardization.loinc import is_typical_range
from src.standardization.record_categories import (
    FLAG_ONLY_TEXT,
    NO_RESULT_TEXT,
    flag_direction,
    flag_key,
    is_flagged,
    lab_flag,
    lab_result_text,
    matches_test,
    newest_results,
    outcome_states_result,
    procedure_outcome,
    says_abnormal,
)

# ── Words and sentences ─────────────────────────────────────

# "r/o" and its kin are one word each. "?" is kept as a word, because a question is a doubt.
_WORD = re.compile(r"(?<![^\W_])(?:r/o|w/o|h/o|c/o|s/p|f/h)(?![^\W_])|[^\W_]+(?:['’][^\W_]+)*|\?", re.IGNORECASE)
# A hyphen or dash with no space joins two words into one compound: "pre-diabetes", "lupus-like".
_JOINS = frozenset("-‐‑–")
_STOP = re.compile(r"[;!\n\r]|\.(?=[)\]\"'”’]*\s)")
# A full stop after one of these shortens a word and ends no sentence: "Pt. has no hx. of DVT."
_NOT_AN_END = frozenset({"vs", "dr", "mr", "mrs", "ms", "approx", "st", "pt", "hx", "dx", "neg", "fam"})
_EDGES = " \t\n\r,;:-–—"
_LONGEST = 200  # characters of a sentence shown whole; a longer one is cut around the finding
_AROUND = 80


def _fold(word: str) -> str:
    """A word for comparing: lower case, without accents or apostrophes."""
    word = word.lower().replace("'", "").replace("’", "")
    if not word.isascii():
        word = "".join(ch for ch in unicodedata.normalize("NFKD", word) if not unicodedata.combining(ch))
    return word


def _words_of(text) -> list:
    return [_fold(match.group()) for match in _WORD.finditer(str(text or ""))]


def _forms(word: str, alone: bool = True) -> tuple:
    """A word and its plurals. A short form that stands alone, such as "CRP", only ever means
    itself, never "CRPS". Inside a phrase a short word is a plain noun: "dry eye", "dry eyes"."""
    if len(word) < (4 if alone else 3):
        return (word,)
    if word.endswith("y"):
        return word, word + "s", word + "es", word[:-1] + "ies"
    return word, word + "s", word + "es"


def _stop(gap: str, last: str) -> int:
    """Where the gap after a word ends its sentence, or -1."""
    for match in _STOP.finditer(gap):
        if match.group() == "." and match.start() == 0 and last in _NOT_AN_END:
            continue
        return match.start()
    return -1


def _shown(value) -> str:
    return " ".join(str(value or "").split())


def _plain(value) -> str:
    return re.sub(r"[\s_\-]+", " ", str(value or "")).strip().lower()


def _day_text(value) -> str:
    """'2026-10-01' as 'October 1, 2026'. A date written another way stays as written."""
    text = value.isoformat() if hasattr(value, "isoformat") else _shown(value)
    written = re.match(r"(\d{4})-(\d{2})-(\d{2})(?!\d)", text)
    if not written:
        return text
    try:
        day = date(*map(int, written.groups()))
    except ValueError:
        return text
    return f"{day:%B} {day.day}, {day.year}"


def _dated(label: str, day) -> str:
    day = _day_text(day)
    return f"{label}, {day}" if day else label


class _Text:
    """One entry of the record: its words, which of them a hyphen joins, and its sentences."""

    __slots__ = ("label", "text", "finding", "words", "joined", "spans", "sentence", "ends")

    def __init__(self, label: str, text: str, finding: bool = True):
        self.label, self.text, self.finding = label, text, finding
        self.words, self.joined, self.spans = [], [], []
        self.sentence = []  # the number of the sentence each word is in
        self.ends = []      # for each sentence: the word after its last, the character after its end
        end, asked = 0, False
        for match in _WORD.finditer(text):
            gap = text[end:match.start()]
            stop = _stop(gap, self.words[-1]) if self.words else -1
            if self.words and (asked or stop >= 0):
                self.ends.append((len(self.words), end + stop + 1))
            word = _fold(match.group())
            self.joined.append(bool(self.words) and gap in _JOINS and not asked)
            asked = word == "?" and bool(self.words) and gap == ""  # "chest pain?" ends its sentence
            self.words.append(word)
            self.spans.append(match.span())
            self.sentence.append(len(self.ends))
            end = match.end()
        self.ends.append((len(self.words), len(text)))

    def bounds(self, i: int) -> tuple:
        """The first word of the sentence word i is in, and the word after its last."""
        number = self.sentence[i]
        return (self.ends[number - 1][0] if number else 0), self.ends[number][0]

    def line(self, i: int, j: int) -> str:
        """The label and the sentence that holds words i to j, cut around them when it is long."""
        number = self.sentence[i]
        start = self.ends[number - 1][1] if number else 0
        shown = self.text[start:self.ends[number][1]].strip(_EDGES)
        if len(shown) > _LONGEST:
            first, last = self.bounds(i)
            left, right = self.spans[i][0] - _AROUND, self.spans[j - 1][1] + _AROUND
            begins = [begin for begin, _ in self.spans[first:i + 1] if begin >= left]
            finishes = [finish for _, finish in self.spans[j - 1:last] if finish <= right]
            shown = self.text[begins[0]:finishes[-1]]
            shown = ("…" if begins[0] > self.spans[first][0] else "") + shown + (
                "…" if finishes[-1] < self.spans[last - 1][1] else "")
        return f"{self.label}: {shown}" if self.label else shown


# ── What a sentence says about a finding ────────────────────

def _table(rows) -> dict:
    """Phrases by their first word, longest first, each with what it means."""
    table = {}
    for phrases, meaning in rows:
        for phrase in phrases:
            words = tuple(phrase.split())
            table.setdefault(words[0], []).append((words, meaning))
    for found in table.values():
        found.sort(key=lambda row: -len(row[0]))
    return table


def _at(table: dict, words: list, k: int, limit: int) -> tuple:
    """The longest phrase of a table that starts at word k and ends by ``limit``: its length and meaning."""
    for phrase, meaning in table.get(words[k], ()):
        if k + len(phrase) <= limit and tuple(words[k:k + len(phrase)]) == phrase:
            return len(phrase), meaning
    return 0, None


# Blood relatives. A wife or a partner is the one who reports the snoring, so neither is here.
_RELATIVES = frozenset("""
    mother mothers father fathers mom moms dad dads parent parents sister sisters brother brothers
    sibling siblings aunt aunts uncle uncles grandmother grandmothers grandfather grandfathers
    grandparent grandparents grandma grandpa cousin cousins daughter daughters son sons child children
    niece nieces nephew nephews grandson grandsons granddaughter granddaughters grandchild grandchildren
    maternal paternal relative relatives
""".split())

# "CT angiogram for pulmonary embolism" names what the scan looks for, not what it found.
_TESTS = (
    "ct", "cta", "mri", "mra", "ultrasound", "doppler", "scan", "study", "imaging", "angiogram", "angiography",
    "radiograph", "echo", "echocardiogram", "exam", "examination", "biopsy", "tests", "labs", "panel", "protocol",
)

# What a cue before a finding means, and within how many words the finding must start. None is to
# the end of the sentence, because a denial is often a list: "no fever, chills or chest pain".
_CUES = _table([
    (("no", "not", "never", "none", "nor", "neither", "without", "w/o", "denies", "denied", "deny",
      "denying", "cannot", "cant", "dont", "doesnt", "didnt", "isnt", "wasnt", "arent", "werent",
      "hasnt", "havent", "hadnt", "negative for", "neg for", "free of", "absence of", "lack of",
      "lacks", "ruled out", "rules out", "rather than", "instead of", "no longer"), ("denied", None)),
    (("resolved", "absent"), ("denied", 3)),
    (("unlikely", "less likely"), ("denied", 4)),
    # The reason for a test, or one of several possibilities, is not a finding.
    (("rule out", "r/o", "to exclude", "evaluate for", "evaluated for", "evaluating for",
      "evaluation for", "assess for", "assessed for", "assessment for", "screen for", "screened for",
      "screening for", "test for", "tested for", "testing for", "check for", "checked for",
      "checking for", "look for", "looking for", "workup for", "work up for", "monitor for",
      "watch for", "differential", "ddx", "may represent", "might represent", "could represent",
      "may reflect", "might reflect", "could reflect", "may indicate", "might indicate",
      "could indicate", "may suggest", "might suggest", "could suggest", "indication", "indications",
      "reason for exam", "reason for examination", "reason for study", "reason for test",
      *(f"{test} for" for test in _TESTS)), ("doubted", None)),
    (("suspect", "suspects", "suspected", "suspicious for", "suspicion of", "suspicion for",
      "concern for", "concerning for", "can be seen in", "can be seen with", "may be seen in",
      "may be seen with", "if", "unless", "in case of", "whether"), ("doubted", 6)),
    (("possible", "possibly", "questionable", "query", "?", "may be", "might be", "could be",
      "may have", "might have", "could have"), ("doubted", 5)),
    (("worried about", "worry about", "worries about", "concerned about", "concern about", "consider",
      "versus", "vs", "probable", "probably", "likely", "presumed", "presumptive"), ("doubted", 4)),
    (("risk of", "risk for", "fear of", "afraid of"), ("doubted", 3)),
    ((*_RELATIVES, "family history", "family hx", "fam hx", "fhx", "fh of", "family member",
      "family members", "runs in the family", "runs in family", "run in the family", "fh", "f/h",
      "famhx"), ("relative", None)),
])

# After these the sentence speaks of something the person does have.
_TURNS = _table([((
    "but", "however", "although", "though", "except", "aside from", "apart from", "other than",
    "nevertheless", "whereas", "then", "patient", "pt", "reports", "says", "states", "describes",
    "noticed", "notices", "complains of", "presents with", "presenting with", "endorses",
    "positive for", "remarkable for", "significant for", "notable for", "shows", "showing",
    "demonstrates", "demonstrating", "reveals", "revealing", "there is", "there are", "showed", "revealed",
    "demonstrated",
), True)])

# "No change in the chest pain" says the chest pain is there.
_NOT = frozenset({"no", "not", "without", "w/o"})
_HOW_MUCH = frozenset({
    "significant", "interval", "appreciable", "definite", "substantial", "obvious", "major", "real",
    "much", "any", "further", "iv", "intravenous", "oral",
})
_STILL_THERE = frozenset({
    "change", "changes", "improvement", "progression", "worsening", "increase", "decrease", "relief",
    "resolution", "response", "improved", "improving", "resolved", "resolving", "controlled", "better",
    "relieved", "responding", "only", "necessarily",
    # "Without contrast" says how a scan was done, and denies nothing after it.
    "contrast", "gadolinium", "sedation", "difficulty", "complication", "complications", "incident",
})

# Said right after a finding, with at most a few words such as "is" or "has been" between.
_AFTER = _table([
    (("not present", "not seen", "not identified", "not visualized", "not demonstrated", "not detected",
      "not found", "not noted", "not observed", "not appreciated", "not evident", "not apparent",
      "not reported", "not likely", "not suspected", "not confirmed", "ruled out", "excluded", "absent",
      "resolved", "unlikely", "less likely", "no longer", "denied", "negative", "none"), "denied"),
    (("cannot be excluded", "cannot be ruled out", "cant be excluded", "cant be ruled out",
      "can not be excluded", "can not be ruled out", "not excluded", "not ruled out",
      "not entirely excluded", "suspected", "possible", "possibly", "questionable", "considered",
      "in the differential", "on the differential", "a consideration", "versus", "vs", "uncertain",
      "not certain",
      # "Osteoporosis screening" orders a test; it does not say the person has osteoporosis.
      "screening", "screen", "evaluation", "workup", "work up", "testing", "risk", "prophylaxis",
      "precautions", "counseling", "education", "r/o"), "doubted"),
])
_BETWEEN = frozenset("""
    is was are were has have had been being be remains remain appears appear seems now also since then
    later currently can could would should to largely essentially completely entirely fully mostly
    on by study scan ultrasound doppler imaging exam examination
""".split())
# Right after a finding these name a test for it: "DVT study", "stroke protocol".
_A_TEST = frozenset({"study", "scan", "protocol", "panel", "ultrasound", "doppler"})
_ADVERBS = frozenset({"currently", "now", "presently", "clearly", "definitely"})  # "not currently present"
_MINUS = re.compile(r"\s*:?\s*\(\s*[-–−]\s*\)")  # "DVT (-)"
_LAST_WORD = frozenset({"no", "denies", "neg", "nil"})  # "Chest pain: no"
# A rule often names a finding by its telling word, and the record goes on with the rest of the
# name: "demyelinating | lesions are not seen", "Kayser-Fleischer | rings absent".
_NAME_GOES_ON = frozenset("""
    lesion lesions disease process plaque plaques change changes ring rings rash papule papules
    sign signs phenomenon syndrome disorder pattern
""".split())
_WHOSE = frozenset({"her", "his", "their", "the", "my", "a", "an", "patients", "one"})


def _whole(joined: list, k: int) -> bool:
    """Whether word k starts a compound of its own: a phrase that ends before it ends whole."""
    return k >= len(joined) or not joined[k]


def _before(entry: _Text, first: int, i: int) -> set:
    """What the words of a sentence before word i say about a finding that starts there."""
    words, joined = entry.words, entry.joined
    reach = []  # the cues met: what each means, the word after it, how far it reaches
    k = first
    while k < i:
        # A colon ends the reason for a test: "Ultrasound for leg swelling: DVT in the left leg".
        # Right after its cue it only opens the list: "Differential: DVT, cellulitis".
        if k > first and ":" in entry.text[entry.spans[k - 1][1]:entry.spans[k][0]]:
            reach = [cue for cue in reach if not (cue[0] == "doubted" and cue[2] is None and cue[1] < k)]
        if joined[k] and words[k] not in _RELATIVES:  # "great-aunt" and "half-brother" are relatives
            k += 1
            continue
        size, _ = _at(_TURNS, words, k, i)
        # "No evidence that the patient has it" is still a denial.
        if size and _whole(joined, k + size) and "that" not in words[max(first, k - 2):k]:
            if not (reach and reach[-1][:2] == ("denied", k)):  # "no reports of" is still a denial
                reach.clear()
            k += size
            continue
        if words[k] in _NOT:
            still = k + 1
            while still < i and still - k <= 2 and words[still] in _HOW_MUCH:
                still += 1
            if still < i and words[still] in _STILL_THERE:
                k = still + 1
                continue
        size, meaning = _at(_CUES, words, k, i)
        if size and _whole(joined, k + size):
            reach.append((meaning[0], k + size, meaning[1]))
            k += size
            continue
        k += 1
    if i > first and ":" in entry.text[entry.spans[i - 1][1]:entry.spans[i][0]]:
        reach = [cue for cue in reach if not (cue[0] == "doubted" and cue[2] is None and cue[1] < i)]
    return {kind for kind, end, far in reach if far is None or i - end < far}


def _names_a_relative(rest: list) -> bool:
    """A finding followed by "in her father" or "runs in the family"."""
    if rest[:2] in (["runs", "in"], ["run", "in"]):
        return "family" in rest[2:4]
    if rest[:1] != ["in"]:
        return False
    k = 2 if rest[1:2] and rest[1] in _WHOSE else 1
    if rest[k:k + 2] in (["first", "degree"], ["second", "degree"]):
        k += 2
    return bool(rest[k:k + 1]) and (rest[k] in _RELATIVES or rest[k] == "family")


def _after(rest: list, commas=()) -> set:
    """What the words of a sentence after a finding say about it. ``commas`` tells for each of
    those words whether a comma stands before it."""
    said = set()
    if not rest:
        return said
    if rest[-1] == "?":
        said.add("doubted")
    skip = sum(1 for _ in takewhile(_NAME_GOES_ON.__contains__, rest[:2]))
    rest, commas = rest[skip:], list(commas[skip:]) or [False] * (len(rest) - skip)
    if len(rest) == 1 and rest[0] in _LAST_WORD:
        said.add("denied")
    if rest and rest[0] in _A_TEST:
        said.add("doubted")
    for start in range(min(len(rest), 4)):
        words = rest[start:]
        if words[0] == "not":
            words = ["not", *dropwhile(_ADVERBS.__contains__, words[1:])]
        size, meaning = _at(_AFTER, words, 0, len(words))
        end = start + size + (len(rest) - start - len(words))
        # After a comma the words speak of the finding only when they end there: "DVT, ruled out".
        # "DVT, negative for PE" and "DVT, no longer on warfarin" go on about something else.
        if size and (not any(commas[:start + 1]) or end == len(rest) or commas[end]):
            said.add(meaning)
        if rest[start] not in _BETWEEN:
            break
    if _names_a_relative(rest):
        said.add("relative")
    return said


# ── Lab results ─────────────────────────────────────────────

_IN_BRACKETS = re.compile(r"\(([^)]*)\)")


class LabNames:
    """The names one lab test goes by, and words that leave it the same test ("antibody", "IgG").

    ``after_only`` lists such words that may follow the name and not lead it: "TSH with reflex to
    free T4" is a TSH, and "Free T4 with reflex TSH" is a free T4.
    """

    __slots__ = ("names", "also", "after_only")

    def __init__(self, *names: str, also=(), after_only=()):
        self.names, self.after_only = names, frozenset(after_only)
        self.also = frozenset(also) | self.after_only

    def fits(self, lab) -> bool:
        if not any(matches_test(lab, name, self.also) for name in self.names):
            return False
        written = _shown(lab.get("name") or lab.get("test_name")).lower()
        # Words in brackets can name another specimen, form or time of day: "Sodium (Urine)",
        # "Hemoglobin (A1c)", "Cortisol (PM)". A unit in brackets changes nothing.
        for inside in _IN_BRACKETS.findall(written):
            if inside.strip() and "/" not in inside and "%" not in inside and not any(
                    matches_test({"name": f"{name} {inside}"}, name, self.also) for name in self.names):
                return False
        if self.after_only:
            words = re.findall(r"[a-z0-9]+", written)
            own = {word for name in self.names for word in re.findall(r"[a-z0-9]+", name.lower())}
            first = next((k for k, word in enumerate(words) if word in own), 0)
            if self.after_only.intersection(words[:first]):
                return False
        return True


class LabTests:
    """Several different tests that answer one question, such as any antiphospholipid antibody.
    Each is read on its own newest day: a later negative on one does not erase a positive on another."""

    __slots__ = ("tests",)

    def __init__(self, *tests: LabNames):
        self.tests = tests

    def fits(self, lab) -> bool:
        return any(test.fits(lab) for test in self.tests)


_ISOTYPES = frozenset({"iga", "igg", "igm"})


def _isotype(lab) -> frozenset:
    """IgA and IgG of one antibody are two tests."""
    return _ISOTYPES.intersection(re.findall(r"[a-z]+", _shown(lab.get("name") or lab.get("test_name")).lower()))


_SAYS_NEGATIVE = re.compile(
    r"\b(?:negative|neg|non[- ]?reactive|undetected|undetectable|absent"
    r"|not (?:detected|reactive|present|seen|found|positive)|none (?:detected|seen|found)"
    # "No lupus anticoagulant was detected", "No oligoclonal bands seen"
    r"|no\b[^.;:]{0,60}?\b(?:detected|seen|found|present|identified|observed|demonstrated))\b"
)
_SAYS_UNCLEAR = re.compile(r"\b(?:equivocal|indeterminate|borderline|inconclusive)\b")
_SAYS_POSITIVE = re.compile(r"\b(?:positive|pos|reactive|detected|present)\b")
_OFF = frozenset({"high", "low", "positive", "abnormal"})
_WANTED = {
    "high": {"high"}, "low": {"low"}, "normal": {"normal"}, "abnormal": _OFF,
    # A number the lab left unmarked, with no range printed beside it: nothing says what it means.
    "unread": {"unmarked"},
    # A lab marks a positive antibody as "Positive", as "Abnormal" or as a number above its cutoff.
    "positive": {"positive", "abnormal", "high"},
}
_WAYS = (("high", {"high", "elevated", "increased", "hi"}), ("low", {"low", "decreased", "reduced", "deficient", "lo"}))
# "6 (L)", "6 L": a result that carries its mark in its own text.
_OWN_MARK = re.compile(r"[<>≤≥=]*\s*-?\d[\d.,]*\s*\(?\s*(hh|ll|h|l|hi|lo|high|low)\s*\)?")
_SIDES = {"high": "above", "low": "below"}


def _number(value):
    try:
        return float(str(value).replace(",", "").strip().lstrip("<>≤≥= "))
    except (TypeError, ValueError):
        return None


def _result_number(lab):
    value = _number(lab.get("value"))
    return value if value is not None else _number(lab.get("value_text"))


def _marked_way(flag: str) -> str:
    """'high' or 'low' when the lab's own mark says which."""
    way = flag_direction({"flag": flag})
    if way:
        return way
    words = set(flag_key(flag).split())
    if "not" in words:
        return ""
    # "Below normal" and "Below low normal" are under the range. "Low normal" is inside it.
    if "below" in words:
        return "low"
    if "above" in words:
        return "high"
    if words & {"normal", "within"}:
        return ""
    return next((way for way, names in _WAYS if words & names), "")


def _own_mark(told: str) -> str:
    """The mark a result carries in its own text ("6 (L)"), or the text itself when it is words ("Low")."""
    marked = _OWN_MARK.fullmatch(told)
    if marked:
        return marked.group(1)
    return "" if _number(told) is not None else told


def _bound(lab) -> str:
    """'<' or '>' when the result is written as a limit: "<10"."""
    for part in (lab.get("value"), lab.get("value_text")):
        written = _shown(part)
        if written.startswith(("<", "≤")):
            return "<"
        if written.startswith((">", "≥")):
            return ">"
    return ""


def _beside_range(lab) -> str:
    """Where a number stands beside the range the lab printed, or '' without both."""
    number = _result_number(lab)
    low, high = _number(lab.get("reference_low")), _number(lab.get("reference_high"))
    if number is None or (low is None and high is None):
        return ""
    bound = _bound(lab)  # "<10" beside a range that starts at 10 is under it
    if high is not None and (number > high or (bound == ">" and number >= high)):
        return "high"
    if low is not None and (number < low or (bound == "<" and number <= low)):
        return "low"
    return "normal"


def _outside(lab, beside: str) -> str:
    """'above its range'. One that may be the app's own is "the typical range", as on every other page."""
    of = "the typical range" if is_typical_range(lab) else "its range"
    return f"{_SIDES[beside]} {of}" if beside in _SIDES else ""


def _read(lab) -> tuple:
    """What a result says ("high", "low", "positive", "abnormal", "normal", "unmarked" or
    "unclear"), and the words that tell the reader how the app knows.

    A word such as "Negative" beats a mark, and the lab's own mark beats the printed range. A
    number with no mark and no range is "unmarked": never abnormal, and never called normal.
    """
    flag = lab_flag(lab)
    value = lab.get("value")
    outcome = procedure_outcome(lab)
    told = " ".join(_shown(part) for part in (
        value if isinstance(value, str) else "",
        lab.get("value_text"),
        outcome if outcome_states_result(outcome) else "",
    )).lower()
    said = f"{told} {flag.lower()}"
    if _SAYS_NEGATIVE.search(said):
        return "normal", ""
    if _SAYS_UNCLEAR.search(said):
        return "unclear", ""
    if _SAYS_POSITIVE.search(said):
        return "positive", "" if _SAYS_POSITIVE.search(told) or not flag else f"marked {flag.lower()}"
    if flag_key(told) and not is_flagged(told):  # "Normal", "Within normal limits"
        return "normal", ""

    way = _marked_way(flag) or ("" if flag else _marked_way(_own_mark(told.strip())))
    if way:
        return way, way
    beside = _beside_range(lab)
    if is_flagged(flag):
        if beside in _SIDES:
            return beside, _outside(lab, beside)
        return ("abnormal", f"marked {flag.lower()}") if says_abnormal(flag) else ("unclear", "")
    if flag:
        return "normal", ""
    if beside:
        return beside, _outside(lab, beside)
    return ("unmarked", "") if _result_number(lab) is not None else ("unclear", "")


def _lab_day(lab):
    # The order the Labs page reads a lab's date in.
    return lab.get("test_date") or lab.get("date") or lab.get("collected_date")


def _lab_line(lab, how: str) -> str:
    """The person's own line: "Ferritin 6 ng/mL (low), October 1, 2026"."""
    name = _shown(lab.get("name") or lab.get("test_name"))
    result = lab_result_text(lab)
    if result in (FLAG_ONLY_TEXT, NO_RESULT_TEXT):
        line = f"{name}, marked {lab_flag(lab)}" if lab_flag(lab) else name
    else:
        line = f"{name} {result} ({how})" if how else f"{name} {result}"
    return _dated(line, _lab_day(lab))


# ── The record ──────────────────────────────────────────────

# Lay and clinical words for one complaint. Only match_symptom reads these: it checks what a
# model lists as found. A pattern rule names every word it accepts itself.
_SYNONYM_GROUPS = (
    ("dyspnea", "shortness of breath", "breathlessness"),
    ("fatigue", "tiredness", "exhaustion"),
    ("pruritus", "itching", "itchy skin"),
    ("syncope", "fainting", "passing out"),
    ("myalgia", "muscle pain", "muscle aches"),
    ("arthralgia", "joint pain"),
    ("paresthesia", "numbness", "tingling"),
    ("edema", "swelling"),
    ("palpitations", "racing heart", "heart racing"),
    ("alopecia", "hair loss"),
    ("dysphagia", "trouble swallowing", "difficulty swallowing"),
    ("pyrexia", "fever"),
    ("epistaxis", "nosebleed", "nose bleeds"),
    ("xerostomia", "dry mouth"),
)
_SYNONYMS = {term: group for group in _SYNONYM_GROUPS for term in group}

_STOPPED = frozenset({"discontinued", "stopped", "completed", "inactive", "ended", "past", "previous", "former"})
# How a strength or a salt is written does not make a second medicine.
_FORM = frozenset("""
    hcl hydrochloride er xr sr dr cr xl la ir tablet tablets tab tabs capsule capsules cap caps oral
    sodium potassium calcium succinate tartrate besylate maleate
""".split())
_OVER = re.compile(r"(?<!not )\b(?:resolved|inactive|historical|remission)\b")  # "Resolved 2019"
_SEX = {"f": "female", "female": "female", "woman": "female", "m": "male", "male": "male", "man": "male"}
_UNSURE = re.compile(r"\b(?:suspected|possible|differential|questionable|rule out|r/o|family)\b")
_HARMLESS_GENE = re.compile(
    r"\b(?:benign|uncertain|vus|negative|normal|not detected|non-?carrier|wild[- ]?type"
    r"|no (?:\w+ )?(?:variants?|mutations?))\b"
)


class Evidence:
    """One person's record, as the pattern rules read it."""

    def __init__(self, labs=(), text_entries=(), *, medicines=(), sex: str = "", age=None):
        self.labs = list(labs or ())
        self.text_entries = [
            entry if isinstance(entry, _Text) else _Text("", str(entry)) for entry in text_entries or ()
        ]
        self.medicines = list(medicines)
        self.sex, self.age = sex, age
        self._places = None  # each word of the text entries: the entries and positions it is at
        self._days = {}      # each lab test asked for: the rows of its newest day

    # ── text ────────────────────────────────────────────────

    def _hits(self, term):
        """Every place a term stands in whole words, in the order of the record."""
        wanted = _words_of(term)
        if not wanted:
            return
        if self._places is None:
            self._places = {}
            for number, entry in enumerate(self.text_entries):
                for position, word in enumerate(entry.words):
                    self._places.setdefault(word, []).append((number, position))
        alone = len(wanted) == 1
        starts = {place for form in _forms(wanted[0], alone) for place in self._places.get(form, ())}
        for number, i in sorted(starts):
            entry = self.text_entries[number]
            j = i + len(wanted)
            if j > len(entry.words) or entry.joined[i] or not _whole(entry.joined, j):
                continue  # "diabetes" inside "pre-diabetes", "lupus" inside "lupus-like"
            if entry.sentence[i] == entry.sentence[j - 1] and all(
                    entry.words[i + k] in _forms(wanted[k], alone) for k in range(1, len(wanted))):
                yield number, i, j

    def _first(self, terms, counts, but_not=()) -> str:
        """The line of the first entry where one of the terms stands and counts."""
        other = {(number, k) for phrase in but_not for number, i, j in self._hits(phrase) for k in range(i, j)}
        best = None
        for term in terms:
            for number, i, j in self._hits(term):
                if any((number, k) in other for k in range(i, j)):
                    continue
                entry = self.text_entries[number]
                first, last = entry.bounds(i)
                commas = ["," in entry.text[entry.spans[k - 1][1]:entry.spans[k][0]] for k in range(j, last)]
                said = _before(entry, first, i) | _after(entry.words[j:last], commas)
                if _MINUS.match(entry.text, entry.spans[j - 1][1]):
                    said.add("denied")
                if counts(entry, said):
                    best = min(best or (number, i, j), (number, i, j))
                    break
        return self.text_entries[best[0]].line(best[1], best[2]) if best else ""

    def find_text(self, *terms: str, but_not=()) -> str:
        """The person's line that names one of the terms as something they have: a diagnosis the
        record doesn't rule out, a symptom or a note under it, a scan or a gene result.

        ``but_not`` lists longer names that mean something else: "demyelinating" is a sign of
        multiple sclerosis in the brain, and "demyelinating polyneuropathy" is another illness.
        """
        return self._first(terms, lambda entry, said: entry.finding and not said, but_not)

    def find_family(self, *terms: str) -> str:
        """The person's line that names one of the terms as a blood relative's."""
        return self._first(terms, lambda entry, said: said == {"relative"})

    def known(self, *terms: str, but_not=()) -> bool:
        """Whether the record already names one of the terms as the person's, now or in the past."""
        return bool(self._first(terms, lambda entry, said: not said, but_not))

    def match_symptom(self, term: str) -> bool:
        """Whether the record names a complaint, under this word or its lay or clinical twin."""
        plain = " ".join(_words_of(term))
        return bool(self.find_text(*_SYNONYMS.get(plain, (plain,))))

    # ── medicines ───────────────────────────────────────────

    def find_medicine(self, *names: str) -> str:
        """The line of a current medicine with one of these names: esomeprazole is not omeprazole."""
        for medicine in self.medicines:
            words = _words_of(medicine)
            for wanted in map(_words_of, names):
                size = len(wanted)
                if size and any(words[k:k + size] == wanted for k in range(len(words) - size + 1)):
                    return f"Medicine: {medicine}"
        return ""

    # ── labs ────────────────────────────────────────────────

    def _newest(self, names: LabNames) -> list:
        """The rows of a test's newest day, each with what it says. IgA and IgG have their own days."""
        key = (names.names, names.also, names.after_only)
        if key not in self._days:
            kinds = {}
            for lab in newest_results([lab for lab in self.labs if names.fits(lab)]):
                kinds.setdefault(_isotype(lab), []).append(lab)
            self._days[key] = [
                (lab, *_read(lab)) for rows in kinds.values() for lab in rows
                if _day_text(_lab_day(lab)) == _day_text(_lab_day(rows[0]))
            ]
        return self._days[key]

    def find_lab(self, test, want: str) -> str:
        """The person's line for a lab test whose newest day of results is ``want``: "high",
        "low", "positive", "abnormal" (either way), "normal", "unread" (a bare number) or "any".

        A lab prints one test as several rows, so the rows of that day are read together: one
        positive row is a positive test, and a test is normal only when no row says otherwise.
        """
        if isinstance(test, LabTests):
            tests = test.tests
        else:
            tests = (test if isinstance(test, LabNames) else LabNames(*([test] if isinstance(test, str) else test)),)
        rows = [row for names in tests for row in self._newest(names)]
        if want == "any":
            return _lab_line(rows[0][0], rows[0][2]) if rows else ""
        if want == "normal" and any(state in _OFF for _, state, _ in rows):
            return ""
        return next((_lab_line(lab, how) for lab, state, how in rows if state in _WANTED[want]), "")


def _ended(medicine: dict) -> bool:
    """Whether a medicine's end date has passed."""
    end = re.match(r"\d{4}-\d{2}-\d{2}", _shown(medicine.get("end_date")))
    return bool(end) and end.group() < date.today().isoformat()


def _medicines(timeline: dict) -> list:
    """The medicines the person takes now, each once however its strength is written."""
    names, seen = [], set()
    listed = timeline.get("medications")
    for medicine in listed if isinstance(listed, list) else []:
        if not isinstance(medicine, dict) or _plain(medicine.get("status")) in _STOPPED or _ended(medicine):
            continue
        name = _shown(medicine.get("name"))
        words = _words_of(name)
        named = list(takewhile(lambda word: not word[0].isdigit(), words)) or words
        while len(named) > 1 and named[-1] in _FORM:
            named.pop()
        key = " ".join(named)
        if key and key not in seen:
            seen.add(key)
            names.append(name)
    return names


def _age(demographics: dict):
    """The age the profile states, or the one its year of birth gives."""
    try:
        return int(float(demographics.get("age")))
    except (TypeError, ValueError, OverflowError):
        pass
    try:
        return date.today().year - int(demographics.get("birth_year"))
    except (TypeError, ValueError):
        return None


def sex_and_age(profile_data: dict) -> dict:
    """What the pattern rules read about the person: the sex, and the age today."""
    demographics = (profile_data or {}).get("demographics")
    if not isinstance(demographics, dict):
        demographics = {}
    sex = _plain(demographics.get("biological_sex"))
    return {"sex": _SEX.get(sex, sex), "age": _age(demographics)}


def build_evidence(profile_data: dict) -> Evidence:
    """Read a profile the way the pattern rules need it."""
    profile_data = profile_data or {}
    timeline = profile_data.get("clinical_timeline")
    if not isinstance(timeline, dict):
        timeline = {}
    entries = []

    def add(label, text, finding=True):
        text = str(text or "").strip()
        if text:
            entries.append(_Text(label, text, finding))

    def each(key):
        listed = timeline.get(key)
        return [item for item in listed if isinstance(item, dict)] if isinstance(listed, list) else []

    for diagnosis in each("diagnoses"):
        name, status = _shown(diagnosis.get("name")), _shown(diagnosis.get("status"))
        if is_negated_status(status, name) or _UNSURE.search(_plain(status)):
            continue  # ruled out, or only a guess: neither a finding nor an illness the person has
        label = _dated("Diagnosis", diagnosis.get("date_diagnosed") or diagnosis.get("date"))
        add(label, name, finding=not _OVER.search(_plain(status)))

    for symptom in each("symptoms"):
        add("Symptom", symptom.get("symptom_name") or symptom.get("name"))
        for episode in symptom.get("episodes") or []:
            if isinstance(episode, dict):
                # What set a symptom off ("triggers") is not something the person has.
                add(_dated("Symptom note", episode.get("episode_date")), episode.get("description"))

    for study in each("imaging"):
        label = _dated(_shown(study.get("modality")) or "Scan", study.get("study_date") or study.get("date"))
        add(label, study.get("description"))
        for finding in normalize_findings(study.get("findings")):
            add(label, finding.get("description"))

    for result in each("genetics"):
        significance = _shown(result.get("clinical_significance") or result.get("significance"))
        named = " ".join(filter(None, (_shown(result.get("gene")), _shown(result.get("variant")))))
        if not _HARMLESS_GENE.search(f"{named} {significance} {_shown(result.get('phenotype'))}".lower()):
            add("Gene result", f"{named} ({significance})" if significance else named)

    return Evidence(
        labs=each("labs"),
        text_entries=entries,
        medicines=_medicines(timeline),
        **sex_and_age(profile_data),
    )
