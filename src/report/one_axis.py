"""
Clinical Intelligence Hub: a lab value, the medicines and the symptoms on one time axis

The chart a doctor asked for (docs/scope-lab-treatment-timeline.md), one card per lab test:
its course on top, the medicines that act on it as bars below, each symptom somebody linked
to a medicine right under its bar, then the other symptoms and what the records say happened.
For every result it tells what was going on in the weeks before.

It puts things side by side and says what fits. It never says that one thing led to another,
and never rates how likely that is.
"""

import io
import logging
import re
import unicodedata
from datetime import date, timedelta
from functools import lru_cache

from src.analysis.anomaly_investigator import AnomalyInvestigator
from src.analysis.med_lab_mapping import DOSED_BY_KIDNEYS, MED_LAB_EFFECTS, acts_on
from src.analysis.diagnostic_engine.pharmacogenomics import gene_result_types
from src.analysis.side_effect_scorer import COMMON_SIDE_EFFECTS, GENE_DRUG_RISK
from src.analysis.text_match import stated, tells_of_family_or_past
from src.models import is_negated_status
from src.report.lab_charts import (
    TYPICAL, MIN_DAYS, _ticks as value_ticks, beside_the_mark, dated_ahead, in_no_one_unit, limits, measured_on, outside_now,
    series, without_a_day,
)
from src.standardization.record_categories import is_flagged, matches_test, number_text
from src.standardization.rxnorm_db import generic_name

logger = logging.getLogger("CIH-OneAxis")

MAX_CARDS, MAX_MEDICINES, MAX_SYMPTOMS = 4, 5, 4  # printed: two cards to a page
MAX_NAMES = 6
# A medicine keeps its color on every card. Checked for color blindness, on dark and on white,
# and white text can be read on each. The first five medicines get one, the others stay gray.
COLORS, OTHER = ("#00836b", "#b8490f", "#7a5fd6", "#8a6400", "#b92d6b"), "#5d666e"
LEAD = timedelta(days=60)  # a medicine started this long before the first result or symptom is still shown starting
SIDE_BY_SIDE = ("Things that happen at the same time don't have to be connected. "
                "What they mean is a question for your doctor.")
_OVER = ("discontinued", "stopped", "completed")
_DOSE = re.compile(r"[\s,(]+\d[\d.,/ ]*(mg|mcg|µg|g|ml|iu|units?|%).*$", re.I)
_BRACKETS = re.compile(r"\s*[(\[][^)\]]*[)\]]")
_FORM = re.compile(r"\b(hcl|hydrochloride|tablets?|capsules?|oral)\b", re.I)
_STRENGTH = {"low": (1, "mild"), "mid": (2, "moderate"), "high": (3, "strong")}
_AMOUNT = re.compile(r"(\d[\d.,]*(?:\s*[-/]\s*\d[\d.,]*)*)\s*(mg|mcg|µg|ug|g|ml|iu|units?|meq|%)(?![a-z])", re.I)
_PIECES = re.compile(r"\b(\d+(?:\.\d+)?)\s*(?:tab|cap|pill|puff|drop|spray)[a-z]*", re.I)
_MICROGRAMS = {"g": 1_000_000, "mg": 1_000, "mcg": 1, "µg": 1, "ug": 1}
_TIMES_A_DAY = (  # the first that fits counts; 0 is taken, but not every day
    (0, r"week|month|needed|\bprn\b|other day|every \d+ days"),
    (4, r"\b(four|4) times|\bqid\b|(every|q) ?(six|6) ?h"),
    (3, r"\b(three|3) times|\btid\b|(every|q) ?(eight|8) ?h"),
    (2, r"\btwice\b|\b(two|2) times|\bbid\b|(every|q) ?(twelve|12) ?h"),
    (1, r"\b(once|daily|nightly|bedtime|qd|qhs)\b|every (day|morning|evening|night)"),
)
_HOSPITAL = re.compile(r"\b(hospitali[sz]\w*|admi(tted|ssion)|inpatient|discharged?|emergency|urgent care|er visit)\b", re.I)
_TRACKED = {"blood_pressure_sys": "Blood pressure, upper", "blood_pressure_dia": "Blood pressure, lower",
            "heart_rate": "Heart rate", "blood_glucose": "Blood glucose", "weight": "Weight",
            "temperature": "Temperature", "oxygen_sat": "Oxygen", "a1c": "HbA1c"}
# What people write in a symptom log, in the words of the lists of side effects
_FACE, _LIMB, _SWOLLEN = r"(?:lips?|tongue|face|throat|eyelids?)", r"(?:ankles?|feet|foot|legs?|hands?|fingers?)", r"(?:swollen|swelling|puffy)"
_PLAIN_WORDS = tuple((re.compile(rf"\b({words})\b"), meant) for words, meant in (
    (rf"{_SWOLLEN} (?:of |in |up )?(?:my |the )?{_FACE}|{_FACE} (?:is |are |feels? )?{_SWOLLEN}", "angioedema"),
    (rf"{_SWOLLEN} (?:of |in |up )?(?:my |the )?{_LIMB}|{_LIMB} (?:is |are |feels? )?{_SWOLLEN}|(?:water|fluid) retention", "edema"),
    (r"(?:black|tarry|dark) (?:and tarry )?(?:stools?|poop|bowel movements?)|(?:stools?|poop) (?:is |are )?(?:black|tarry)",
     "dark stools bleeding"),
    (r"nose ?bleeds?|bloody (?:nose|stools?|urine)|blood in (?:my |the )?(?:stools?|urine|poop)|bleeds?|gums bleeding", "bleeding"),
    (r"bruises?|bruised", "bruising"), (r"ringing(?: in (?:my |the )?ears?)?|ears? ringing", "tinnitus"),
    (r"(?:slow|low) (?:heart ?beat|heart rate|pulse)|(?:heart ?beat|heart rate|pulse) (?:is |too )?(?:slow|low)", "bradycardia"),
    (r"(?:racing|pounding|fast|rapid) (?:heart(?: ?beat| rate)?|pulse)|heart (?:is )?(?:racing|pounding|fluttering)", "palpitations"),
    (r"high (?:blood )?sugar|(?:blood )?sugar (?:is |too )?high|hyperglycemia", "elevated blood sugar"),
    (r"peeing (?:a lot|often|more)|(?:frequent|more) urination|urinating (?:a lot|often|more)|nocturia", "increased urination"),
    (r"(?:leg|calf|foot|thigh|muscle) cramps?", "muscle pain"), (r"trembling|trembles?|tremors", "tremor"), (r"hives", "rash"),
    (r"blurry(?: vision)?|vision (?:is )?blurry", "blurred vision"), (r"forgetful(?:ness)?|memory loss|bad memory", "memory problems"),
    (r"gain(?:ed|ing) weight", "weight gain"), (r"los(?:t|ing) weight", "weight loss"), (r"low blood pressure", "hypotension"),
    (r"los(?:t|ing) (?:my )?hair|hair (?:is )?(?:falling out|thinning)", "hair loss"), (r"(?:acid )?reflux", "heartburn"),
    (r"cold (?:hands|feet|fingers|toes)", "cold extremities"), (r"stuffy nose", "nasal congestion"), (r"bloated", "bloating"),
    (r"mood swings|moody|irritab(?:le|ility)", "mood changes"), (r"depressed|low mood", "depression"), (r"anxious", "anxiety"),
    (r"always hungry|hungry all the time|more hungry", "increased appetite"), (r"constipated", "constipation"),
    (r"weak muscles", "muscle weakness"), (r"mouth ulcers|sore mouth", "mouth sores"), (r"bladder infection|uti", "urinary tract infection"),
    (r"ache|aches|achy|aching|sore|soreness|cramps?|cramping|hurts?|hurting|pains|painful", "pain"),
    (r"myalgia|achy (legs|thighs|calves)", "muscle pain"), (r"shaky|shakiness|low (blood )?sugar|sugar low", "hypoglycemia"),
    (r"sleepy|sleepiness|drowsy|somnolence|sedation", "drowsiness"), (r"dizzy|lightheaded(ness)?|light-headed(ness)?", "dizziness"),
    (r"tired|tiredness|exhausted|exhaustion|no energy", "fatigue"), (r"throwing up|vomit", "vomiting"),
    (r"(upset stomach|stomach upset|stomach pain|belly pain|tummy pain)", "abdominal pain"), (r"itchy|itch", "itching"),
    (r"loose stools?", "diarrhea"), (r"trouble sleeping|can't sleep|sleepless(ness)?", "insomnia"), (r"feeling sick|queasy", "nausea")))
_OFTEN = {1: "once a day", 2: "twice a day", 3: "3 times a day", 4: "4 times a day"}


def _plain(text) -> str:
    """A medicine's name without its strength and what stands in brackets."""
    return _BRACKETS.sub("", _DOSE.sub("", str(text or ""))).strip(" ,;")


def _key(name) -> str:
    return " ".join(_FORM.sub(" ", _plain(name)).lower().split())


def _day(value):
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def _month(day) -> str:
    # Records often give a medicine's year alone; it is kept as January 1.
    return str(day.year) if (day.month, day.day) == (1, 1) else f"{day:%b %Y}"


def _full(day) -> str:
    return f"{day:%b} {day.day}, {day.year}"


def _both(first, last) -> tuple:
    """The months of two results, or their days when both are of one month."""
    if (first.year, first.month) == (last.year, last.month):
        return _full(first), _full(last)
    return f"{first:%b %Y}", f"{last:%b %Y}"


def _when(day) -> str:
    """A medicine's day, no more exact than the records may have given it."""
    return _month(day) if day.day == 1 else _full(day)


def _times(text):
    return next((times for times, words in _TIMES_A_DAY if re.search(words, text, re.I)), None)


def _dose(med) -> tuple:
    """(words, amount, times a day); None for what the entry doesn't say.

    Records write one dose in many ways: "500 mg", "500mg twice daily", "Take 1 tablet
    (500 mg total) by mouth 2 times a day". Comparing the words would call that a change.
    """
    text = str(med.get("dosage") or med.get("dose") or "").strip(" .")
    own, named = _AMOUNT.search(text), _AMOUNT.search(str(med.get("name") or ""))
    pieces = _PIECES.search(text)
    times = _times(str(med.get("frequency") or ""))
    times = _times(text) if times is None else times
    if own or named:
        found = own or named
        count = float(pieces[1]) if pieces and not own else 1
        unit = found[2].lower()
        amount = (tuple(float(number.replace(",", "").rstrip(".")) * count * _MICROGRAMS.get(unit, 1)
                        for number in re.split(r"\s*[-/]\s*", found[1])),
                  "mass" if unit in _MICROGRAMS else unit.rstrip("s"))
        words = found[0] if count == 1 else f"{pieces[1]} × {found[0]}"
    else:
        amount, words = (float(pieces[1]), "piece") if pieces else None, pieces[0] if pieces else ""
    if text and len(text) <= 24 and _times(text) is None and (own or not named):
        words = text
    return words, amount, times


def _span(first, last) -> str:
    """When a stretch ran: by the day when it was a short one, like an antibiotic's."""
    if last is None:
        return f"since {_month(first)}"
    if last - first > timedelta(days=62):
        return f"{_month(first)} to {_month(last)}"
    return f"{first:%b} {first.day}{f', {first.year}' if first.year != last.year else ''} to {_full(last)}"


def _same_dose(one, other) -> bool:
    return all(a is None or b is None or a == b for a, b in zip(one[1:], other[1:]))


def _arrow(one, other) -> str:
    """Whether a day's amount went up or down, where the two can be compared."""
    (_, before, often), (_, after, now) = one, other
    if before and after and before[1] == after[1]:
        before, after = [[part * (times or 1) for part in (amount[0] if isinstance(amount[0], tuple) else (amount[0],))]
                         for amount, times in ((before, often), (after, now))]
        return "↑" if after > before else "↓" if after < before else "→"
    return "→"


def _periods(dated) -> list:
    """[start, end, dose] for each stretch on one dose. An open end is None.

    Records repeat a medicine in document after document: the same dose written down
    again is the same stretch, and a new dose ends the one before it. A stop with a date
    counts for more than a list that still names the medicine: lists are often older.
    """
    def both(one, other):
        return tuple(b if a is None or a == "" else a for a, b in zip(one, other))

    def renewed(last, start, end):
        """Up to a month between two long stretches is a new prescription, not a break."""
        long = last[1] - last[0] > timedelta(days=60) and (end is None or end - start > timedelta(days=60))
        return start - last[1] <= timedelta(days=31 if long else 1)

    periods = []
    for start, end, dose in sorted(dated, key=lambda entry: (entry[0], entry[1] or date.max)):
        last = periods[-1] if periods else None
        if last and start == last[0]:
            last[1] = max((day for day in (last[1], end) if day), default=None)
            if _same_dose(last[2], dose):
                last[2] = both(last[2], dose)
            else:  # one day, two doses: both are named, and neither counts as a change
                last[2] = (f"{last[2][0]} or {dose[0]}" if last[2][0] != dose[0] else dose[0], None, None)
        elif last and _same_dose(last[2], dose) and (last[1] is None or renewed(last, start, end)):
            if last[1] is None or start > last[1]:
                last[1] = end
            else:
                last[1] = max(last[1], end or last[1])
            last[2] = both(last[2], dose)
        else:
            if last and (last[1] is None or last[1] > start or renewed(last, start, end)):
                last[1] = start
            periods.append([start, end, dose])
    return periods


def _page_days(timeline, today) -> dict:
    """The day of each read page: its visit note's, or else its newest lab result's.

    Most records list medicines without dates. A medicine on such a page was written
    down around that day. A file read without page numbers counts as one page when all
    its days lie within a month.
    """
    days = {}
    for field, name in (("notes", "note_date"), ("labs", "test_date")):
        for entry in timeline.get(field) or []:
            source, day = entry.get("provenance") or {}, _day(entry.get(name))
            if source.get("source_file") and day and day <= today:
                page = (source["source_file"], source.get("source_page"))
                days.setdefault(page, {}).setdefault(field, []).append(day)
    found = {}
    for page, fields in days.items():
        every = [day for some in fields.values() for day in some]
        if page[1] is not None or max(every) - min(every) <= timedelta(days=31):
            found[page] = max(fields.get("notes") or every)
    return found


def _medicines(timeline, today) -> tuple:
    """One item per medicine with its periods, words for those that can't be drawn, and those without any date.

    taken: whether the records name it as taken now. record: its newest entry.
    """
    groups, page_days, loose = {}, _page_days(timeline, today), []
    for med in timeline.get("medications") or []:
        name = _plain(med.get("name"))
        if name:
            groups.setdefault(_key(med.get("generic_name")) or _key(name) or name.lower(), []).append((name, med))
    found, undated = [], []
    for key, rows in groups.items():
        name, dated, stops, seen, unknown, running = rows[-1][0], [], [], {}, "", False
        known_as = {key, *(_key(name) for name, _ in rows)}
        known_as = (known_as | {generic_name(name) for name in known_as}) - {""}
        for _, med in rows:
            dose = _dose(med)
            start, end = (day if day and day <= today else None
                          for day in (_day(med.get("start_date")), _day(med.get("end_date"))))
            over = end or str(med.get("status") or "").lower() in _OVER
            later = not start and _day(med.get("start_date"))  # a start that is still to come
            running = running or not (over or later)
            source = med.get("provenance") or {}
            page_day = page_days.get((source.get("source_file"), source.get("source_page")))
            if page_day and not (over or later):
                seen[page_day] = seen.get(page_day) or dose[0]
            if start and (not over or (end and start <= end)):
                dated.append((start, end, dose))
            elif end:
                stops.append((end, dose))
                unknown = unknown or f"{name} (stopped {_month(end)})"
            elif over:
                unknown = f"{name} ({f'started {_month(start)}, ' if start else ''}stopped on an unknown day)"
            else:
                unknown = unknown or (f"{name} (starts {_month(later)})" if later else name)
        # A stop without a start ends the stretch it falls into
        dated += [(start, end, dose) for end, dose in stops for start, until, other in dated
                  if until is None and start < end and _same_dose(dose, other)]
        record = max((med for _, med in rows), key=lambda med: str(med.get("start_date") or ""))
        if not dated and seen:
            found.append({"name": name, "known_as": known_as, "periods": [], "changes": [], "seen": sorted(seen.items()),
                          "taken": True, "record": record})
            continue
        if not dated:
            undated.append(unknown)
            loose.append({"name": name, "known_as": known_as, "periods": [], "changes": [], "taken": running, "record": record})
            continue
        periods, changes = _periods(dated), []
        stop = periods[-1][1]
        if not stop and "unknown day" in unknown:
            undated.append(unknown)
        again = sorted(mark for mark in seen.items() if stop and mark[0] > stop)
        often = any(one[2][1] == other[2][1] and not _same_dose(one[2], other[2])
                    for one, other in zip(periods, periods[1:]))
        doses = [period[2] for period in periods]
        for period in periods:
            words, _, times = period[2]
            period[2] = " ".join(part for part in (words, _OFTEN.get(times, "") if often else "") if part)
        for i, (start, end, dose) in enumerate(periods):
            before = periods[i - 1] if i else None
            if before and before[1] == start and before[2] and dose:
                changes.append((start, f"{name} changed from {before[2]} to {dose}",
                                f"{name} {_arrow(doses[i - 1], doses[i])} {dose}"))
            else:
                started = f"{name} started{' again' if before else ''}"
                changes.append((start, f"{started}, {dose}" if dose else started, started))
            if end and not (i + 1 < len(periods) and periods[i + 1][0] == end):
                changes.append((end, f"{name} stopped", f"{name} stopped"))
        found.append({"name": name, "known_as": known_as, "periods": periods, "changes": changes, "seen": again,
                      "taken": not stop and "unknown day" not in unknown, "record": record})
    return found, undated, loose


def medicines_of(timeline, today=None) -> list:
    """Every medicine of the records, with and without dates."""
    found, _, loose = _medicines(timeline or {}, today or date.today())
    return [*found, *loose]


def _words(text) -> str:
    return f" {' '.join(re.findall(r'[a-z0-9]+', str(text or '').lower()))} "


@lru_cache(maxsize=65536)  # the same names are compared for every test on a large record
def _within(one, other) -> bool:
    """Whether one name holds the other, in whole words: "ast" is not part of "fasting"."""
    one, other = _words(one), _words(other)
    return bool(one.strip() and other.strip()) and (one in other or other in one)


@lru_cache(maxsize=65536)
def _same_symptom(one, other) -> bool:
    """Whether a logged symptom is one from a list of side effects: "muscle aches" is "muscle pain"."""
    both = []
    for text in (one, other):
        text = str(text or "").lower().replace("’", "'")
        for words, meant in _PLAIN_WORDS:
            text = words.sub(meant, text)
        both.append(text)
    return _within(*both)


def _linked(name) -> str:
    """The medicine an entry was linked to, by the name the lists share: "Zestril" is lisinopril."""
    return generic_name(_key(name)) or _key(name)


def _known(med, table):
    """The table's entry for this medicine, under any name the records use for it."""
    return next((table[key] for key in table if any(_within(name, key) for name in med["known_as"])), None)


def _acts_on(med, test) -> bool:
    return any(acts_on(key, test) for key in MED_LAB_EFFECTS if any(_within(name, key) for name in med["known_as"]))


def is_egfr(test) -> bool:
    """Also under its older names: "eGFR Non-African American"."""
    return bool(re.search(r"\be?gfr\b|glomerular filtration", str(test or ""), re.I))


def is_kidney_value(test) -> bool:
    return is_egfr(test) or matches_test({"name": test}, "creatinine")


def dosed_by_kidneys(med) -> bool:
    """Whether the kidney values decide how much of this medicine is right. It doesn't change them."""
    return any(_within(name, key) for key in DOSED_BY_KIDNEYS for name in med["known_as"])


def dosed_words(medicines, test) -> str:
    """For a kidney value: which medicines taken now are dosed by it."""
    names = [med["name"] for med in medicines if med["taken"] and dosed_by_kidneys(med)] if is_kidney_value(test) else []
    return f"The right dose of {_listing(names)} depends on this value." if names else ""


def _symptoms(entries, medicines, today) -> list:
    """One item per symptom and the medicine the person linked it to, if any."""
    rows = {}
    for symptom in entries or []:
        name = str(symptom.get("symptom_name") or symptom.get("name") or "").strip()
        for episode in symptom.get("episodes") or []:
            day, linked = _day(episode.get("episode_date")), _plain(episode.get("linked_medication_id"))
            if not name or not day or day > today:
                continue
            if linked:
                linked = next((med["name"] for med in medicines if _linked(linked) in med["known_as"]), linked)
            row = rows.setdefault((name.lower(), linked.lower()), {"name": name, "medicine": linked, "entries": []})
            row["entries"].append((day, str(episode.get("intensity") or "").lower(),
                                   str(episode.get("description") or "").strip()))
    for row in rows.values():
        row["entries"].sort()
    return list(rows.values())


def scan_name(entry) -> str:
    """"CT, Abdomen", and "Abdominal Ultrasound" without naming the abdomen twice."""
    kind, region = str(entry.get("modality") or "Imaging"), str(entry.get("body_region") or "")
    known = any(word[:5].lower() in kind.lower() for word in region.split())
    return kind if known or not region else f"{kind}, {region}"


def is_hospital(entry) -> bool:
    """Whether a note of the records tells of a stay in hospital or an emergency visit, and not of none."""
    said = str(entry.get("summary") or "")
    return bool(_HOSPITAL.search(str(entry.get("note_type") or "").replace("_", " "))) or any(
        stated(said, found[0]) for found in _HOSPITAL.finditer(said))


def _events(timeline, today) -> list:
    """What the records say happened, with the day and the page that says so."""
    found = []

    def add(day, kind, text, entry):
        text = " ".join(str(text or "").split())
        same = any(event["day"] == day and _within(event["text"], text) for event in found)
        if day and day <= today and text and not same:
            source = entry.get("provenance") or {}
            page = f", page {source['source_page']}" if source.get("source_page") else ""
            found.append({"day": day, "kind": kind, "text": text if len(text) <= 160 else text[:157].rstrip() + "…",
                          "source": f"{source['source_file']}{page}" if source.get("source_file") else ""})

    for entry in timeline.get("diagnoses") or []:
        if not is_negated_status(entry.get("status"), entry.get("name")) and not tells_of_family_or_past(entry.get("name")):
            add(_day(entry.get("date_diagnosed")), "condition", entry.get("name"), entry)
    for entry in timeline.get("procedures") or []:
        add(_day(entry.get("procedure_date") or entry.get("date")), "procedure", entry.get("name"), entry)
    for entry in timeline.get("imaging") or []:
        add(_day(entry.get("study_date")), "imaging", scan_name(entry), entry)
    for entry in timeline.get("notes") or []:
        add(_day(entry.get("note_date")), "hospital" if is_hospital(entry) else "visit", entry.get("summary"), entry)
    return sorted(found, key=lambda event: event["day"])


def readings_of(profile) -> list:
    """(day, name, value, unit) of every vital sign, from the health tracker and from the records."""
    found = [(_day(entry.get("timestamp")), _TRACKED.get(entry.get("vital_type")), entry.get("value"), entry.get("unit"))
             for entry in (profile or {}).get("vitals_log") or []]
    found += [(_day(entry.get("measurement_date")), entry.get("name"), entry.get("value"), entry.get("unit"))
              for entry in ((profile or {}).get("clinical_timeline") or {}).get("vitals") or []]
    return sorted((day, str(name), str(value), str(unit or ""))
                  for day, name, value, unit in found if day and name and value is not None)


def _genes(timeline, med) -> list:
    """The person's gene results that matter for this medicine. A normal result isn't one."""
    found = []
    for entry in timeline.get("genetics") or []:
        gene, form = str(entry.get("gene") or "").upper(), str(entry.get("phenotype") or "")
        risk = next((text for (pair, drug), text in GENE_DRUG_RISK.items()
                     if pair == gene and any(_within(name, drug) for name in med["known_as"])), None)
        if risk and gene_result_types(entry):
            result = ", ".join(part for part in (f"{gene} {entry.get('variant') or ''}".strip(), form) if part)
            found.append({"medicine": med["name"], "gene": gene, "text": f"{result}: {entry.get('implications') or risk}"})
    return found


def _checks(row, med, medicines, symptoms, genes) -> list:
    """The five things the doctor wanted looked at when a symptom is linked to a medicine.

    Each says whether it fits a connection, or None when the records can't show it.
    How likely one is, nobody here can say.
    What counts is every time the symptom was logged: also before the time shown, and
    also when nobody linked it to the medicine.
    """
    name, medicine = row["name"], med["name"]
    entries = sorted((entry for other in symptoms if other["name"].lower() == name.lower() for entry in other["entries"]),
                     key=lambda entry: entry[0])
    first, last = entries[0][0], row["entries"][-1][0]

    def listed(other):
        return any(_same_symptom(name, effect) for effect in _known(other, COMMON_SIDE_EFFECTS) or ())

    def add(fits, text, short):
        found.append({"fits": fits if fits is None else bool(fits), "text": text, "short": short})

    found, known, start = [], listed(med), med["periods"][0][0] if med["periods"] else None
    add(known, f"{name} is on the app's list of side effects of {medicine}" if known
        else f"{name} isn't on the app's short list of side effects of {medicine}", "yes" if known else "not on the short list")
    days = [entry[0] for other in symptoms for entry in other["entries"]]

    def logged_before(day, reach):  # an empty log isn't a time without the symptom
        return any(day - reach <= one < day for one in days)

    if not start:
        add(None, f"The records don't say since when {medicine} is taken", "start not known")
    elif first < start:
        add(False, f"First logged before {medicine} was started, as far as the records say ({_month(start)})", f"taken since {_month(start)}")
    elif not logged_before(start, timedelta(days=365)):
        add(None, f"The symptom log holds nothing from the year before {medicine} was started ({_month(start)}), so it can't say "
                  "which came first", "no log from before")
    else:
        add(True, f"First logged after {medicine} was started ({_month(start)})", f"taken since {_month(start)}")
    ups = [day for day, _, short in med["changes"] if "↑" in short and day <= last]
    reach = min(timedelta(days=90), max(days) - ups[-1]) if ups else None  # as much time before it as there is after it
    if ups and not logged_before(ups[-1], reach):
        add(None, f"The symptom log holds nothing from shortly before the dose went up ({_when(ups[-1])})", "no log from before")
    elif ups:
        before = [_STRENGTH.get(entry[1], (2,))[0] for entry in entries if ups[-1] - reach <= entry[0] < ups[-1]]
        after = [_STRENGTH.get(entry[1], (2,))[0] for entry in entries if ups[-1] <= entry[0] <= ups[-1] + reach]
        more = sum(after) > sum(before)
        if len(before) + len(after) < 4:
            add(None, f"Too few entries around the day the dose went up to compare ({_when(ups[-1])})", "too few entries")
        else:
            add(more, f"{'Stronger or more often' if more else 'Not stronger or more often'} after the dose went up ({_when(ups[-1])})",
                f"dose up {_when(ups[-1])}")
    else:
        add(None, "No higher dose to compare with", "no higher dose")
    mine = [gene["gene"] for gene in genes if gene["medicine"] == medicine]
    add(mine, f"A gene result matters for {medicine} ({', '.join(mine)})" if mine
        else f"None of your gene results is on the app's list for {medicine}", ", ".join(mine) or "none on the app's list")
    also = [other for other in medicines if other is not med and listed(other)]
    others = [other["name"] for other in also
              if any(start <= last and (end or last) >= first for start, end, _ in other["periods"])]
    unsure = [other["name"] for other in also if not other["periods"]]
    named = ", and of ".join(f"{', '.join(names)}, {when}" for names, when in (
        (others, "taken at the same time"), (unsure, "with no dates in the records")) if names)
    others += unsure
    add(not others, f"Also on the list of {named}" if others else "On the list of no other medicine taken at the same time",
        f"{', '.join(others[:2])}{f' and {len(others) - 2} more' if len(others) > 2 else ''}" or "none")
    return found


def _side(item, value) -> str:
    """'below' or 'above' the range, or '' inside it."""
    low, high = item["low"], item["high"]
    return "below" if low is not None and value < low else "above" if high is not None and value > high else ""


def _off(item, value) -> float:
    """How far a value lies outside the range."""
    return {"below": (item["low"] or 0) - value, "above": value - (item["high"] or 0)}.get(_side(item, value), 0)


def _state(item):
    """Where the newest result stands, in a few words, and whether they are good news."""
    state = _against_the_oldest(item)
    if item.get("aside") and (not state or state["kind"] != "bad"):  # nothing is well while that one is unclear
        return {"text": f"A{item['aside'][1:]}", "kind": "bad"}
    return state


def _against_the_oldest(item):
    """Where the newest result stands against the oldest one shown."""
    if item["newer"]:
        return {"text": f"Newest: {item['newer']['result']}", "kind": item["newer"]["kind"]}
    if item["mark"]:  # the records say something else than the range
        return ({"text": f"Marked {item['mark']}", "kind": "bad"} if is_flagged(item["mark"]) else
                {"text": "Outside the typical range", "kind": "watch"})
    if item["low"] is None and item["high"] is None:
        return None
    values = [value for _, value, _ in item["points"]]
    first, last = _off(item, values[0]), _off(item, values[-1])
    if last:
        if not first:
            return {"text": "Moved out of the range", "kind": "bad"}
        if (was := _side(item, values[0])) != (now := _side(item, values[-1])):
            return {"text": f"From {was} to {now} the range", "kind": "bad"}
        if last <= 0.95 * first:
            return {"text": "Closer to the range", "kind": "good"}
        return {"text": "Farther from the range" if first <= 0.95 * last else "Outside the range", "kind": "bad"}
    if first:
        return {"text": "Back inside the range", "kind": "good"}
    newest = values[-4:]
    steps = [b - a for a, b in zip(newest, newest[1:])]
    if len(steps) >= 2 and abs(values[-1] - values[0]) >= 0.1 * abs(values[0]) and (min(steps) > 0 or max(steps) < 0):
        return {"text": f"Inside the range, {'rising' if steps[0] > 0 else 'falling'}", "kind": "watch"}
    return {"text": "Inside the range", "kind": "good"}


def _moved_away(item) -> set:
    """The two results that moved farthest away from the range, by five percent or more each."""
    values = [value for _, value, _ in item["points"]]
    steps = [(_off(item, now) - _off(item, before), i + 1) for i, (before, now) in enumerate(zip(values, values[1:]))]
    return {i for step, i in sorted(steps)[-2:] if step > 0 and step >= 0.05 * abs(values[i - 1])}


def _few(lines, most=8) -> list:
    return lines if len(lines) <= most else lines[:most] + [f"and {len(lines) - most} more"]


def _around(item, i, medicines, symptoms, events, readings) -> dict:
    """What was going on in the weeks before a result, in words, and a question for the doctor."""
    day, value, _ = item["points"][i]
    window = max(30, AnomalyInvestigator()._get_window_days(item["name"]))
    first = day - timedelta(days=window)
    changes = sorted((when, text, short) for med in medicines for when, text, short in med["changes"] if first <= when <= day)
    lines = [f"{_when(when)}: {text}" for when, text, _ in changes]
    steady = [f"{med['name']} {dose}".strip() for med in medicines for start, end, dose in med["periods"]
              if start < first and (end is None or end > day)]
    if steady and not lines:
        lines.append("Nothing was started, stopped or changed, as far as the records say")
    named = sorted({f"{med['name']} {dose or ''}".strip() for med in medicines if not med["periods"]
                    for when, dose in med["seen"] if first <= when <= day}, key=str.lower)
    if named:
        lines.append(f"Named in a record from that time: {', '.join(_few(named))}")
    felt, felt_names = [], []

    def weight(row):  # what came up for the first time counts most, then what was strongest
        inside = [entry for entry in row["entries"] if first <= entry[0] <= day]
        return (not inside or row["entries"][0][0] < first,
                -max((_STRENGTH.get(entry[1], (2,))[0] for entry in inside), default=0), -len(inside))

    for row in sorted(symptoms, key=weight):
        entries = [entry for entry in row["entries"] if first <= entry[0] <= day]
        if entries:
            times = ", ".join(f"{when:%b} {when.day}" + (f" ({_STRENGTH[strength][1]})" if strength in _STRENGTH else "")
                              for when, strength, _ in entries[-5:])
            earlier = f"{len(entries) - 5} earlier, " if len(entries) > 5 else ""
            said = next((text for _, _, text in reversed(entries) if text), "")
            felt.append(f"{row['name']}: {earlier}{times}" + (f", linked to {row['medicine']}" if row["medicine"] else "")
                        + (f". “{said}”" if said else ""))
            felt_names.append(row["name"])
    then = [event for event in events if first <= event["day"] <= day]
    records = [f"{_full(event['day'])}: {event['text']}" + (f" ({event['source']})" if event["source"] else "") for event in then]
    measured = {}
    for when, name, amount, unit in readings:
        if first <= when <= day:
            measured.setdefault((name, unit), []).append(amount)
    tracked = []
    for (name, unit), amounts in measured.items():
        numbers = sorted(amounts, key=lambda text: float(re.sub(r"[^\d.].*", "", text) or 0))
        tracked.append(f"{name}: {len(amounts)} readings, {numbers[0]} to {numbers[-1]} {unit}".strip()
                       if len(amounts) > 1 else f"{name}: {amounts[0]} {unit}".strip())
    unit, question = _unit(item), ""
    if i and (changes or then or felt_names):
        came = [f"{event['text']} ({event['day']:%b %Y})" for event in then if event["kind"] in ("condition", "hospital")][:2]
        came += [f"{text} ({when:%b %Y})" for when, text, _ in changes[-3:]]
        own = f"I logged {_listing(list(dict.fromkeys(felt_names))[:3]).lower()}" if felt_names else ""
        that = ". ".join(part for part in (f"In that time: {'; '.join(came)}" if came else "", own) if part)
        if that:
            (since, before, _), now = item["points"][i - 1], number_text(value)
            same = number_text(before) == now
            question = (f"My {item['name']} {f'stayed at {now}' if same else f'went from {number_text(before)} to {now}'}{unit} "
                        f"between {' and '.join(_both(since, day))}. {that}. "
                        + ("Is that what you'd expect?" if same else "Could any of this have to do with it?"))
    return {"title": f"Before the result of {_full(day)}: {number_text(value)}{unit}", "days": window, "question": question,
            "steady": f"Taken all this time: {', '.join(_few(steady))}" if steady else "",
            "groups": [{"title": title, "lines": lines[:8], "more": len(lines[8:])} for title, lines in (
                ("Medicines", lines), ("Symptoms logged", felt), ("From the records", records),
                ("From the Health Tracker", tracked)) if lines]}


def _listing(names) -> str:
    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} and {names[-1]}"


def _unit(item) -> str:
    return f" {item['unit']}" if item["unit"] else ""


def _count(times) -> str:
    return "once" if times == 1 else f"{times} times"


def _lab_words(item, mine) -> list:
    """What the lab shows, in sentences: the whole course first, then the steps with a change of medicine."""
    points, unit, newer = item["points"], _unit(item), item["newer"]
    (start, first, _), (end, last, _) = points[0], points[-1]
    moved = "stayed at" if first == last else f"{'fell' if last < first else 'rose'} from {number_text(first)} to"
    lab = [f"{item['name']} {moved} {number_text(last)}{unit} between {' and '.join(_both(start, end))}." if end > start
           else f"{item['name']} was {number_text(last)}{unit} on {_full(end)}."]
    if newer:
        lab.insert(0, newer["says"])
    elif item["range"] or item["mark"]:
        where = f"the {'typical ' if item['typical'] else ''}range ({item['range']})"
        lab.append(f"The records mark the newest result {item['mark']}{beside_the_mark(item, where)}." if is_flagged(item["mark"]) else
                   f"The newest result is {_side(item, last) or 'inside'} {where}"
                   + (f", though the records mark it {item['mark']}." if item["mark"] else "."))
    lab += item["notes"]
    turns = sorted(change for med in mine for change in med["changes"])
    for (since, before, _), (until, after, _) in reversed(list(zip(points, points[1:]))):
        between = [short for day, _, short in turns if since < day <= until]
        if between and len(lab) < 5 + len(item["notes"]):
            since, until = _both(since, until)
            before, after = number_text(before), number_text(after)
            lab.append((f"From {before} ({since}) to {after} ({until})" if before != after else
                        f"{after} both times ({since} and {until})") + f", with this in between: {', '.join(between)}.")
    return lab


def _felt_words(mine, symptoms) -> list:
    """What the person reported, in sentences: the symptoms linked to these medicines, then the others."""
    felt, names = [], {med["name"] for med in mine}
    for med in mine:
        rows = [row for row in symptoms if row["medicine"] == med["name"]]
        entries = sorted((entry for row in rows for entry in row["entries"]), key=lambda entry: entry[0])
        if entries:
            strongest = max(entries, key=lambda entry: (_STRENGTH.get(entry[1], (2,))[0], entry[0]))
            what = ", ".join(f"{row['name']} {_count(len(row['entries']))}" for row in rows)
            felt.append(f"Linked to {med['name']}: {what}. Strongest {strongest[0]:%b %Y}, newest {_full(entries[-1][0])}"
                        + (f" ({_STRENGTH[entries[-1][1]][1]})." if entries[-1][1] in _STRENGTH else "."))
    loose = [f"{row['name']} {_count(len(row['entries']))}" for row in symptoms if row["medicine"] not in names]
    if loose:
        felt.append(f"{'Other symptoms: ' if felt else ''}{', '.join(_few(loose, 6))}.")
    return felt or ["No symptom was logged in this time."]


def _ticks(start, end) -> list:
    """At most nine round days between start and end, with the words for them."""
    first, last = start.year * 12 + start.month - 1, end.year * 12 + end.month - 1
    step = next((size for size in (1, 2, 3, 6, 12, 24, 60, 120) if (last - first) / size <= 8), 240)
    days = [date(month // 12, month % 12 + 1, 1) for month in range(first, last + 1) if month % step == 0]
    days = [day for day in days if start <= day <= end]
    return [(day, str(day.year) if step >= 12 else f"{day:%b %Y}") for day in days] or [(start, _full(start))]


def place(card, day) -> float:
    """Where a day lies on a card's time axis, in percent. one_axis.js works it out the same way."""
    start, end = _day(card["start"]), _day(card["end"])
    return round(2 + 96 * (_day(day) - start).days / (end - start).days, 2)  # a dot has room at both ends


def sheet(timeline, years=None, today=None, readings=()) -> dict:
    """Everything the page and the printout draw. Every card has a time axis of its own.

    years: how far back from the newest entry, 0 for everything. None picks two years when
    they hold enough results to compare, else five, else everything.
    """
    timeline, today = timeline or {}, today or date.today()
    labs = [lab for lab in timeline.get("labs") or [] if (day := measured_on(lab)) and day <= today]
    medicines, undated, loose = _medicines(timeline, today)
    symptoms = _symptoms(timeline.get("symptoms"), medicines, today)
    turns = [change[0] for med in medicines for change in med["changes"]]
    days = [measured_on(lab) for lab in labs] + [entry[0] for row in symptoms for entry in row["entries"]]
    days = days or turns + [day for med in medicines for day, _ in med["seen"]]
    if not days:
        return {"cards": [], "medicines": [], "symptoms": [], "events": [], "years": 0,
                "start": None, "end": None, "undated": undated, "earlier": [], "older": [], "worded": [], "mixed": [], "ahead": []}
    end = max(days + turns)

    def back(count):
        return end - timedelta(days=round(365.25 * count)) if count else date.min

    courses = series([*labs, *without_a_day(timeline.get("labs"))], medicines=[*medicines, *loose])

    def inside_of(item, count):
        return [point for point in item["points"] if point[0] >= back(count)]

    if years is None:
        enough = min(3, len(courses))
        years = next((count for count in (2, 5) if enough <= sum(
            len({point[0] for point in inside_of(item, count)}) >= MIN_DAYS for item in courses)), 0)
    found = [{**item, "points": inside_of(item, years)} for item in courses]
    older, worded = [], []
    for item in found:
        if not item["points"] and item["newer"] and item["newer"]["day"] >= back(years):
            worded.append(f"{item['name']} (newest {item['newer']['result']}, {_full(item['newer']['day'])})")
        elif not item["points"]:
            older.append(item["name"])
    found = [item for item in found if item["points"]]
    # Outside the range first, and there the test with the most results: it has the most to compare
    found.sort(key=lambda item: (not outside_now(item), -len(item["points"])))
    inside = [point[0] for item in found for point in item["points"]]
    inside += [entry[0] for row in symptoms for entry in row["entries"] if entry[0] >= back(years)]
    start = min(inside or [day for day in days if day >= back(years)] or [end])
    start = min([start] + [day for day in turns if max(start - LEAD, back(years)) <= day < start])
    start = min(start, end - timedelta(days=30))

    shown, earlier = [], []
    for med in medicines:
        bars = []
        for first, last, dose in med["periods"]:
            if last and last <= start:
                continue
            words = _span(first, last)
            bars.append({"from": first.isoformat(), "to": last and last.isoformat(),
                         "dose": dose, "text": f"{dose}, {words}" if dose else words})
        seen = [{"date": day.isoformat(), "dose": dose,
                 "text": f"named in a record from around {_month(day)}{f', {dose}' if dose else ''}"}
                for day, dose in med["seen"] if day >= start]
        if not bars and not seen:
            if med["periods"]:
                earlier.append(f"{med['name']} (until {_month(med['periods'][-1][1])})")
            else:
                undated.append(f"{med['name']} (named in a record from around {_month(med['seen'][-1][0])})")
            continue
        here = [change for change in med["changes"] if change[0] >= start]
        # What changed last comes first, then what runs on, then what is only named somewhere
        newest = max(here)[0] if here else med["periods"][-1][0] if bars else med["seen"][-1][0]
        shown.append((0 if here else 1 if bars else 2, -newest.toordinal(), med["name"], med, {
            "name": med["name"], "bars": bars, "seen": seen, "color": OTHER, "changes": [
                {"date": day.isoformat(), "day": _when(day), "text": text, "short": short}
                for day, text, short in sorted(here)]}))
    shown.sort(key=lambda row: row[:3])
    genes = [gene for med in medicines for gene in _genes(timeline, med)]
    events = [event for event in _events(timeline, today) if start <= event["day"] <= end]

    felt = [{**row, "entries": [entry for entry in row["entries"] if entry[0] >= start]} for row in symptoms]
    felt = sorted((row for row in felt if row["entries"]), key=lambda row: (-len(row["entries"]), row["name"]))
    symptom_rows = []
    for row in felt:
        med = next((med for med in medicines if med["name"] == row["medicine"]), None)
        symptom_rows.append({
            "name": row["name"], "medicine": row["medicine"], "times": len(row["entries"]),
            "checks": _checks(row, med, [*medicines, *loose], symptoms, genes) if med else [],
            "entries": [{"date": day.isoformat(), "day": f"{day:%b} {day.day}", "size": _STRENGTH.get(strength, (2, ""))[0],
                         "strength": _STRENGTH.get(strength, (2, ""))[1], "text": text}
                        for day, strength, text in row["entries"]]})

    cards = []
    for item in found:
        low, high = limits(item)

        def up(value):
            return round(100 * (min(max(value, low), high) - low) / (high - low), 1)

        mine = [row for row in shown if _acts_on(row[3], item["name"])]
        names = {row[2] for row in mine}
        first = item["points"][0][0]
        lead = [change[0] for row in mine for change in row[3]["changes"]]
        lead += [entry[0] for row in felt if row["medicine"] in names for entry in row["entries"]]
        axis = {"start": min([first, end - timedelta(days=60)] + [day for day in lead if max(first - LEAD, start) <= day < first]),
                "end": end}
        away, points, labelled, last = _moved_away(item), [], -99, place(axis, item["points"][-1][0])
        for i, (day, value, outside) in enumerate(item["points"]):
            beside = [item["points"][j][1] for j in (i - 1, i + 1) if 0 <= j < len(item["points"])]
            at = place(axis, day)
            label = i in away or i in (0, len(item["points"]) - 1) or min(at - labelled, last - at) >= 7
            labelled = at if label else labelled
            points.append({"up": up(value), "date": day.isoformat(), "value": number_text(value),
                           "outside": outside, "label": label, "below": sum(beside) / max(1, len(beside)) > value,
                           "away": i in away, "around": _around(item, i, medicines, symptoms, events, readings)})
        bottom = 0 if item["low"] is None else up(item["low"])
        top = 100 if item["high"] is None else up(item["high"])
        ranged = item["low"] is not None or item["high"] is not None
        dosed = dosed_words(medicines, item["name"])
        cards.append({
            "name": item["name"], "unit": item["unit"], "range": item["range"], "typical": item["typical"], "unfit": item["unfit"],
            "state": _state(item), "points": points,
            "start": axis["start"].isoformat(), "end": end.isoformat(),
            "ticks": [{"date": day.isoformat(), "text": text} for day, text in _ticks(axis["start"], end)],
            "band": [bottom, top] if ranged and top > bottom else None,
            "scale": [{"up": up(value), "text": number_text(value)} for value in value_ticks(low, high)],
            "medicines": [row[2] for row in mine], "genes": [gene for gene in genes if gene["medicine"] in names],
            "summary": {"lab": _lab_words(item, [row[3] for row in mine]) + ([dosed] if dosed else []),
                        "felt": _felt_words([row[3] for row in mine], felt)}})
    if not cards and (shown or felt):
        # No test was measured often enough for a course: medicines and symptoms still meet on one axis
        axis = [min(start, end - timedelta(days=60)), end]
        cards.append({
            "name": "Medicines and symptoms", "unit": "", "range": "", "typical": False, "unfit": "", "state": None, "points": [], "band": None,
            "scale": [],
            "start": axis[0].isoformat(), "end": end.isoformat(),
            "ticks": [{"date": day.isoformat(), "text": text} for day, text in _ticks(*axis)],
            "medicines": [row[2] for row in shown], "genes": genes,
            "summary": {"lab": [], "felt": _felt_words([row[3] for row in shown], felt)}})
    colors = iter(COLORS)
    for card in cards:
        for row in shown:
            if row[2] in card["medicines"] and row[4]["color"] == OTHER:
                row[4]["color"] = next(colors, OTHER)

    return {
        "cards": cards, "medicines": [row[4] for row in shown], "symptoms": symptom_rows,
        "events": [{"date": event["day"].isoformat(), "kind": event["kind"], "text": event["text"],
                    "source": event["source"]} for event in events],
        "years": years, "start": start.isoformat(), "end": end.isoformat(),
        "undated": undated, "earlier": earlier, "older": older, "worded": worded,
        "mixed": in_no_one_unit(labs), "ahead": dated_ahead(timeline.get("labs")),
    }


def _printable(text) -> str:
    """The text in letters the picture's font has. A power stays one: 10³ is 10^3, never 103."""
    text = re.sub("[⁰¹²³⁴-⁹⁻]+", lambda found: "^" + unicodedata.normalize("NFKC", found[0]).replace("−", "-"), text)
    for sign, plain in (("↑", "up to"), ("↓", "down to"), ("→", "to"), ("µ", "u"), ("μ", "u"), ("×", "x"), ("–", "-"), ("—", "-"), ("≥", ">="), ("≤", "<="),
                        ("α", "alpha"), ("β", "beta"), ("γ", "gamma"), ("ß", "ss"), ("ø", "o"), ("æ", "ae"), ("œ", "oe")):
        text = text.replace(sign, plain)
    return "".join(letter for letter in unicodedata.normalize("NFKD", text) if not unicodedata.combining(letter))


def rows_of(data, card, most=None) -> tuple:
    """A card's rows: each medicine with the symptoms linked to it, then the other symptoms.

    Only what lies on the card's time axis. When no medicine is known to act on the test,
    all of them are shown.
    """
    def on(marks):
        return [mark for mark in marks if card["start"] <= mark["date"] <= card["end"]]

    medicines = [{**row, "bars": [bar for bar in row["bars"] if not bar["to"] or bar["to"] > card["start"]],
                  "seen": on(row["seen"]), "changes": on(row["changes"])} for row in data["medicines"]]
    medicines = [row for row in medicines if row["bars"] or row["seen"]]
    medicines = ([row for row in medicines if row["name"] in card["medicines"]] or medicines)[:most]
    symptoms = [{**row, "entries": on(row["entries"])} for row in data["symptoms"]]
    symptoms = sorted(({**row, "times": len(row["entries"])} for row in symptoms if row["entries"]),
                      key=lambda row: (-row["times"], row["name"]))
    names = {row["name"] for row in medicines}
    return ([(row, [felt for felt in symptoms if felt["medicine"] == row["name"]]) for row in medicines],
            [felt for felt in symptoms if felt["medicine"] not in names])


def _pack(items, wide, left, right, gap, most) -> list:
    """Texts on as few lines as fit without touching: (line, left edge, item). Those that don't fit are left out."""
    lines, placed = [[] for _ in range(most)], []
    for middle, text, item in items:
        size = wide(text)
        start = min(max(middle - size / 2, left), right - size)
        line = next((i for i, taken in enumerate(lines)
                     if all(start + size + gap < a or b + gap < start for a, b in taken)), None)
        if line is not None:
            lines[line].append((start, start + size))
            placed.append((line, start, item))
    return placed


def draw(data, card) -> io.BytesIO:
    """One card as a PNG for six inches of paper."""
    from PIL import Image, ImageDraw, ImageFont

    k = 2  # drawn twice as large, then scaled down, for smooth lines
    ink, gray, faint, blue, red, amber = "#191919", "#5c5c5c", "#e2e2e2", "#257de0", "#dc3c3d", "#8a6400"
    names, width, title, line_high, chip, plot, axis = 480, 1950, 48, 48, 40, 290 if card["points"] else 0, 50
    big, small = ImageFont.load_default(34 * k), ImageFont.load_default(29 * k)
    measure = ImageDraw.Draw(Image.new("RGB", (1, 1)))
    wide = lambda text, font=small: measure.textlength(_printable(text), font=font)

    def x(at):
        return (names + (width - names - 6) * at / 100) * k

    def on(day):
        return x(min(100, max(0, place(card, day))))

    medicines, loose = rows_of(data, card, MAX_MEDICINES)
    loose = loose[:MAX_SYMPTOMS]
    changes = [(on(change["date"]), change["short"], (change, row["color"])) for row, _ in medicines for change in row["changes"]]
    chips = _pack(sorted(changes, key=lambda item: item[2][0]["date"], reverse=True), wide, x(0), width * k, 22 * k, 3)
    said = {id(event): f"{event['text'][:38].rstrip()}{'…' if len(event['text']) > 38 else ''}, {_day(event['date']):%b} "
                       f"{_day(event['date']).day}" for event in data["events"] if card["start"] <= event["date"] <= card["end"]}
    first = {"hospital": 0, "condition": 1, "procedure": 2, "imaging": 3}
    events = sorted((event for event in data["events"] if event["kind"] in first and id(event) in said), key=lambda event: first[event["kind"]])
    notes = _pack([(on(event["date"]), said[id(event)], event) for event in events], wide, x(0), width * k, 26 * k, 2)
    depth = lambda placed: max((line for line, _, _ in placed), default=-1) + 1
    rows = sum(1 + len(felt) for _, felt in medicines) + len(card["genes"][:2])
    height = (depth(chips) * chip + plot + axis + (title + rows * line_high if rows else 0)
              + (title + len(loose) * line_high if loose else 0) + (title + depth(notes) * chip + 14 if notes else 0))
    image = Image.new("RGB", (width * k, height * k), "white")
    pen = ImageDraw.Draw(image)

    def words(place, text, font=small, fill=gray, anchor="lm", room=None):
        text = _printable(text)
        while room and len(text) > 2 and pen.textlength(text, font=font) > room * k:
            text = text[:-2].rstrip() + "…"
        halo = {} if fill == "white" else {"stroke_width": 3 * k, "stroke_fill": "white"}  # above the dashed lines
        pen.text(place, text, font=font, fill=fill, anchor=anchor, **halo)

    def dots(row, middle, color):
        pen.line([x(0), middle, x(100), middle], fill=faint, width=2 * k)
        for entry in row["entries"]:
            r = (6 + 4 * entry["size"]) * k
            pen.ellipse([on(entry["date"]) - r, middle - r, on(entry["date"]) + r, middle + r], fill=color, outline="white", width=3 * k)
        edges = [(on(entry["date"]), (6 + 4 * entry["size"]) * k) for entry in row["entries"]] + [(width * k, 0)]
        taken = x(0)
        for (at, r), (ahead, wider), entry in zip(edges, edges[1:], row["entries"]):
            size, left = wide(entry["day"]), at + r + 7 * k
            if left + size > ahead - wider - 7 * k:
                left = at - r - 7 * k - size  # no room on the right: before the dot, if there is any
            if left >= taken:
                words((left, middle), entry["day"])
            taken = max(at + r, left + size if left >= taken else 0) + 9 * k

    top, foot = depth(chips) * chip, depth(chips) * chip + plot
    rise = lambda up: (foot - (plot - 32) * up / 100) * k  # the highest value's label stays below the names above
    if card["band"]:
        pen.rectangle([x(0), rise(card["band"][1]), x(100), rise(card["band"][0])], fill="#ececec")
    for value in card["scale"]:
        pen.line([x(0), rise(value["up"]), x(100), rise(value["up"])], fill=faint, width=k)
        words((x(0) - 14 * k, rise(value["up"])), value["text"], anchor="rm")
    for tick in card["ticks"]:
        pen.line([on(tick["date"]), foot * k, on(tick["date"]), (foot + 9) * k], fill=gray, width=2 * k)
        words((min(max(on(tick["date"]), x(0) + 70 * k), (width - 75) * k), (foot + 30) * k), tick["text"], anchor="mm")
    bottom = height - (title + depth(notes) * chip + 14 if notes else 0)
    for across, _, (_, color) in changes:
        for y in range(top * k, bottom * k, 20 * k):
            if not foot * k <= y < (foot + axis) * k:
                pen.line([across, y, across, min(y + 11 * k, bottom * k)], fill=color, width=3 * k)
    for line, left, (change, color) in chips:
        words((left, (line * chip + 19) * k), change["short"], fill=color)
    path = [(on(point["date"]), rise(point["up"])) for point in card["points"]]
    if path:
        pen.line(path, fill=blue, width=5 * k, joint="curve")
    for (px, py), point in zip(path, card["points"]):
        r = 11 * k
        pen.ellipse([px - r - 3 * k, py - r - 3 * k, px + r + 3 * k, py + r + 3 * k], fill="white")
        pen.ellipse([px - r, py - r, px + r, py + r], fill=red if point["outside"] else "white",
                    outline=red if point["outside"] else blue, width=5 * k)
        if point["label"]:
            pen.text((px, py + (18 if point["below"] else -18) * k), point["value"], font=small, fill=ink,
                     anchor="mt" if point["below"] else "mb", stroke_width=4 * k, stroke_fill="white")

    y = foot + axis
    middle = lambda: (y + line_high / 2) * k
    if rows:
        words((0, (y + 26) * k), "MEDICINES" if card["medicines"] else "MEDICINES AT THE TIME")
        y += title
    for row, felt in medicines:
        dose = row["seen"][-1]["dose"] if row["seen"] and not row["bars"] else ""
        words((0, middle()), f"{row['name']}, {dose}" if dose else row["name"], big, ink, room=names - 20)
        for bar in row["bars"]:
            left = on(bar["from"]) if bar["from"] >= card["start"] else x(0)
            right = max(on(bar["to"]) if bar["to"] else x(100), left + 8 * k)
            pen.rounded_rectangle([left + 2 * k, (y + 4) * k, right - 2 * k, (y + line_high - 4) * k], 8 * k, fill=row["color"])
            need = lambda text: wide(text) + 32 * k
            text = next((text for text in (bar["text"], bar["dose"] if len(row["bars"]) > 1 else "")
                         if text and need(text) < right - left), "")
            if text:
                words((left + 16 * k, middle()), text, fill="white")
            elif len(row["bars"]) == 1:
                after = right + need(bar["text"]) < width * k
                words((right + 14 * k if after else left - 14 * k, middle()), bar["text"], fill=ink, anchor="lm" if after else "rm")
        for mark in row["seen"]:
            at, r = on(mark["date"]), 14 * k
            pen.polygon([(at - r, middle()), (at, middle() - r), (at + r, middle()), (at, middle() + r)],
                        fill="white", outline=row["color"], width=4 * k)
        y += line_high
        for symptom in felt:
            words((26 * k, middle()), f"{symptom['name']} ({symptom['times']})", small, red, room=names - 46)
            dots(symptom, middle(), red)
            y += line_high
    for gene in card["genes"][:2]:
        words((0, middle()), "Gene result", big, amber)
        pen.rounded_rectangle([x(0), (y + 4) * k, x(100), (y + line_high - 4) * k], 8 * k, fill="#fdf6e3", outline=amber, width=2 * k)
        text, room = _printable(gene["text"]), x(100) - x(0) - 30 * k
        while pen.textlength(text, font=small) > room:
            text = text[:-2].rstrip() + "…"
        pen.text((x(0) + 16 * k, middle()), text, font=small, fill=ink, anchor="lm")
        y += line_high
    if loose:
        words((0, (y + 26) * k), "SYMPTOMS LOGGED" if not any(felt for _, felt in medicines) else "OTHER SYMPTOMS LOGGED")
        y += title
        for symptom in loose:
            words((0, middle()), f"{symptom['name']} ({symptom['times']})", big, ink, room=names - 20)
            dots(symptom, middle(), "#4a4a4a")
            y += line_high
    if notes:
        words((0, (y + 26) * k), "FROM THE RECORDS")
        y += title
        for line, left, event in notes:
            at = on(event["date"])
            pen.polygon([(at - 10 * k, (y - 12) * k), (at + 10 * k, (y - 12) * k), (at, (y + 4) * k)], fill=ink)
            words((left, (y + 8 + line * chip + 18) * k), said[id(event)], fill=ink)

    out = io.BytesIO()
    image.resize((width, height), Image.LANCZOS).save(out, "PNG", dpi=(325, 325))
    out.seek(0)
    return out


def left_out(data, cards=MAX_CARDS, names_each=MAX_NAMES) -> list:
    """Sentences that name what the cards don't show. None: every card is shown."""
    shown = {row["name"] for card in data["cards"][:cards] for row, _ in rows_of(data, card, cards and MAX_MEDICINES)[0]}
    lines = []
    for text, names in (
        ("Other medicines at the time", [row["name"] for row in data["medicines"] if cards and row["name"] not in shown]),
        ("Medicines with no start date in the records", data["undated"]),
        ("Medicines stopped before this time", data["earlier"]),
        ("Tests not measured in this time", data["older"]),
        ("Tests with no exact number in this time", data["worded"]),
        ("Tests whose results aren't in one unit", data["mixed"]),
        ("Results left out because their day is still to come", data["ahead"]),
    ):
        if names:
            more = f" and {len(names) - names_each} more" if len(names) > names_each else ""
            between = "; " if any("," in name for name in names) else ", "
            lines.append(f"{text}: {between.join(names[:names_each])}{more}.")
    return lines


def has_page(data) -> bool:
    """Whether there is something to compare: two of a test's course, medicines and symptoms."""
    return sum(map(bool, (any(card["points"] for card in data["cards"]), data["medicines"], data["symptoms"]))) >= 2


def add_one_axis(doc, timeline, level=1, readings=()) -> list:
    """Put the first cards into a Word document; returns the names of their tests."""
    from docx.shared import Inches, Pt, RGBColor

    data = sheet(timeline, readings=readings)
    if not has_page(data):
        return []
    doc.add_heading("Lab Values, Medicines and Symptoms Together", level=level).paragraph_format.page_break_before = True

    def small(text, title="", size=9, after=3, together=False, inside=False):
        paragraph = doc.add_paragraph()
        paragraph.paragraph_format.left_indent = Inches(0.2) if inside else None
        for part, bold in ((title, True), (text, False)):
            run = paragraph.add_run(part)
            run.font.size, run.font.color.rgb, run.bold = Pt(size), RGBColor(0x33, 0x33, 0x33), bold
        paragraph.paragraph_format.space_after = Pt(after)
        paragraph.paragraph_format.keep_with_next = together
        paragraph.paragraph_format.keep_together = True

    cards = data["cards"][:MAX_CARDS]
    rows = [row for card in cards for row in rows_of(data, card, MAX_MEDICINES)[0]]
    small(" ".join(text for text, needed in (
        ("On each card, everything stands on the same dates.", True),
        ("● outside the reference range   ○ inside it   Gray band: the reference range.", cards[0]["points"]),
        (TYPICAL, any(card["typical"] for card in cards)),
        ("Dashed line: a medicine was started, stopped or changed.", any(row["changes"] for row, _ in rows)),
        ("A bar that runs to the edge: the records don't say the medicine was stopped.",
         any(not bar["to"] for row, _ in rows for bar in row["bars"])),
        ("◇ a record from around that day names the medicine, without saying since when.", any(row["seen"] for row, _ in rows)),
        ("The bigger a symptom's dot, the stronger it was.", data["symptoms"]),
        ("Red: a symptom that was linked to the medicine above it when it was logged.", any(felt for _, felt in rows)),
        (SIDE_BY_SIDE, True),
    ) if needed), after=6)
    linked = {}
    for card in cards:
        small(f"   {card['state']['text']}" if card["state"] else "",
              f"{card['name']}{f' ({card_unit})' if (card_unit := card['unit']) else ''}", 11, 2, True)
        try:
            paragraph = doc.add_paragraph()
            paragraph.paragraph_format.space_after = Pt(3)
            paragraph.paragraph_format.keep_with_next = True
            run = paragraph.add_run()
            run.add_picture(draw(data, card), width=Inches(6))
            run._r.xpath(".//wp:docPr")[0].set("descr", f"{card['name']} with medicines and symptoms on one time axis. "
                                                        + " ".join(card["summary"]["lab"] + card["summary"]["felt"]))
        except Exception as e:  # the sentences below still tell it
            logger.error("A card could not be drawn (error_type=%s)", type(e).__name__)
        away = next((point["around"] for point in reversed(card["points"]) if point["away"] and point["around"]["groups"]), None)
        if card["summary"]["lab"]:
            small(" ".join(card["summary"]["lab"]), "What the lab shows: ", together=True)
        small(" ".join(card["summary"]["felt"]), "What was reported: ", after=3 if away else 12, together=bool(away))
        if away:
            small(f"{away['title']}. Written down in the {away['days']} days before:", "What happened here? ", after=1, together=True)
            for group in away["groups"]:
                more = group["more"] + len(group["lines"][5:])
                said = [line.rstrip(".") for line in group["lines"][:5]] + ([f"and {more} more"] if more else [])
                small("; ".join(said) + ".", f"{group['title']}: ", after=1, together=True, inside=True)
            small(f"“{away['question']}”" if away["question"] else "", "To ask: " if away["question"] else "", after=12)
        for _, felt in rows_of(data, card, MAX_MEDICINES)[0]:
            linked.update({(symptom["name"], symptom["medicine"]): symptom for symptom in felt})
    if linked:
        small("What fits (✓), what doesn't (–), and what the records can't show (?). Whether one caused the other, only a "
              "doctor can say.",
              "Symptoms that were linked to a medicine. ", after=4, together=True)
        table = doc.add_table(rows=0, cols=6)
        table.style = "Table Grid"
        lines = [("Symptom and medicine", "On the app's short list of side effects", "Began after the medicine",
                  "Stronger or more often after a higher dose", "Own gene result", "On no other medicine's list")]
        mark = {True: "✓", False: "–", None: "?"}
        lines += [(f"{name} and {medicine}, {sum(check['fits'] is True for check in symptom['checks'])} of 5",
                   *(f"{mark[check['fits']]} {check['short']}" for check in symptom["checks"]))
                  for (name, medicine), symptom in linked.items()]
        for i, line in enumerate(lines):
            for cell, text, wide in zip(table.add_row().cells, line, (1.5, 0.85, 0.95, 1.0, 0.8, 0.9)):
                cell.width = Inches(wide)
                paragraph = cell.paragraphs[0]
                paragraph.paragraph_format.space_after = Pt(1)
                paragraph.paragraph_format.keep_with_next = i + 1 < len(lines)
                run = paragraph.add_run(text)
                run.font.size, run.bold = Pt(8), not i
        small("", after=2)
    if missing := left_out(data):
        small("Not drawn: " + " ".join(missing), size=8.5)
    return [card["name"] for card in cards]
