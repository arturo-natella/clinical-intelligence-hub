"""
Clinical Intelligence Hub — PubMed Monitoring (v2.0)

Checks for new publications relevant to the patient's conditions,
medications, genetic variants, and tracked symptoms.

Uses NCBI E-utilities (free, 3 req/sec without API key, 10/sec with key).

v2.0 additions:
  - Symptom-based queries from the symptom log
  - Medication combination queries (polypharmacy interaction research)
  - Expanded genetic variant queries (all variants, not just "actionable")
  - Gemini relevance scoring to filter noise
  - Dict-based input for vault compatibility
"""

import json
import logging
import re
from collections.abc import Callable
from datetime import date, timedelta
from functools import cached_property
from itertools import combinations, groupby
from typing import NamedTuple
from unicodedata import normalize

from src.analysis.gemini_config import create_client, generate_content
from src.models import AlertSeverity, MonitoringAlert, PatientProfile
from src.privacy import redactor
from src.standardization.rxnorm_db import RxNormLocalDB
from src.standardization.snomed import SNOMEDDatabase

logger = logging.getLogger("CIH-Monitor-PubMed")


# ── Query Category Tags ──────────────────────────────────

CATEGORY_SYMPTOM = "symptom_research"
CATEGORY_MED_SAFETY = "medication_safety"
CATEGORY_MED_COMBO = "medication_combination"
CATEGORY_DIAGNOSIS = "diagnosis_treatment"
CATEGORY_GENETICS = "genetic_variant"

# Someone is waiting at "Sweep Now". After this long the articles are shown unscored.
SCORING_SECONDS = 60

# Look-alikes of the hyphen and the apostrophe, and a space nobody can see
_PLAIN_SIGNS = str.maketrans("‐‑−’´`\u200b", "---''' ")

# Never the part to search for: brackets and tags with what is in them, and a list number,
# bullet or quote in front. "Migraine (Thomas Cardiology)", "<b>Gout</b>", "1) Gout"
_NOT_THE_NAME = re.compile(r"[(\[<].*?[)\]>]|^(?:\d{1,2}\.\s|\w{1,2}\)|\*(?!\d)|[^\w*(\[<@])+")

# Where a remark about the person starts. The redactor misses many of these: "per Joyce
# Contreras NP", "born March fifteenth 1962". Words that are often part of a name are
# not listed, such as the "to" in "Sensitivity to light".
_REMARK = re.compile(r"""
      # Signs that no name has, unlike the ones in "677C>T", "HLA-B*57:01", "Tylenol #3"
      # and "c.68_69delAG"
      [-–]{2} | \s' | [^\w\s'.,:/%+&*\#>–-] | (?<!\d)_ | \*(?!\d) | \#(?!\d\b)
    | [\w.+-]+@ | [\w.-]+\.(?:com|edu|gov|net|org)\b
    # "Gout J. Smith", "GOUT J SMITH", not "Hepatitis B Virus" or "H. Pylori gastritis"
    | (?<!\bone)(?<!type)(?<!class|grade|group|stage|super)(?<!factor)(?<!protein|vitamin)
      (?<!hepatitis|influenza)\s(?-i:[A-Z](?:\.\s?|\s)[A-Z])
    # A ZIP or an ID, "W482913" or "XEH482A7139", not the gene variant "rs12345"
    | \b(?!rs\d|G20210A)\w*\d{5} | \b(?!rs\d)(?=(?:[\w-]*\d){7})
    # A year, or an ID such as "W4829", not "HLA-B*1502", "Janumet 50-1000", "5382insC" or
    # "2000 IU"
    | (?<![\w.*-])(?!rs)[a-z]{0,3}\d{4}(?!\w|\s(?:iu|mcg|mg|ml|units?)\b)
    | \b[1-9][a-z]\w\d-?[a-z]\w\d-?[a-z]{2}\d\d\b   # a Medicare number
    | \d+(\s?[-–/.\s]\s?)\d+\1\d+                   # a date, an SSN, a phone number
    # "14MAR62", "3rd of May" and "March 14", not "Pain that may come and go"
    | (?: (?P<day>\b\d{1,2}(?:st|nd|rd|th)?[-.\s]{0,2}(?:of\s)?) | \b )
      (?: jan(?:uary)? | feb(?:ruary)? | mar(?:ch)? | apr(?:il)? | may | june? | july?
        | aug(?:ust)? | sept?(?:ember)? | oct(?:ober)? | nov(?:ember)? | dec(?:ember)? )(?![a-z])
      (?(day) | [-.\s]{1,2}\d)
    | (?:\d{3}[-–.\s])?\d{3}[-–.\s]\d{4}
    # "Mary Cox Family Practice", and in lower case the two words in front
    | (?P<place> (?: [\s/](?-i:[A-Z])[\w'.-]* )+ | (?: \s[\w'.-]+ ){1,2} | ^[\w'.]+(?:-\w+)* )
      \s(?: Associates | Center | Clinic | County | Hospital | Institute | Pharmacy | Practice
          | School | Township | University | (?: Cardi | Dermat | Neur | Onc | Radi | Ur )ology
          | (?-i:Health) )\b
    | \b(?: D\.?O\.?B | MRN | SSN )(?![a-z])
    | \b(?: born | b(?:irth)?[-\s]?da(?:te|y) | date\ of\ birth | Medicaid | Medicare )\b
    | \b(?P<care> (?:\w+ed\s+)?by | c/o | doctor | (?-i:[Dd]r|DR\.?(?=\s[A-Z])) | per | since
          | (?:patient|pt)(?=:|\ of)
          | (?: diagnosed | followed | given | managed | moved | ordered | prescribed
              | referred | seen | started | taken | told | treated )\s+(?:at|by|to) )\b
    """, re.IGNORECASE | re.VERBOSE)

# What follows one of these is often a remark too, and is kept only when it is medical:
# "Arthritis, rheumatoid" and "Pain in left eye", not "Arthritis, Cox Neurology"
_SIGN = r"(?<!\d),|,(?!\d)|:(?!\d)|(?<=[^\W\d_]{3})\.(?=\s?[^\W\d_]{2})|\s[-–]|[-–]\s"
_ASIDE = re.compile(
    rf"({_SIGN}|\s(?:after|at|because|for|from|in|via|w/|when)\s)", re.IGNORECASE
)

# What comes before one of these may be a label or a person: "PCP: Scott, HTN", "Opal's asthma"
_FRONT = re.compile(rf"{_SIGN}|'s?\s")

# An entry about somebody is not a name: "Mehta said it's stress"
_SENTENCE = re.compile(
    r"\b(?:are|had|has|have|is|said|says|sees|thinks|wants|was|were)\b", re.IGNORECASE
)

# Not worth a search, and without the remark Gemini would take it for the patient's own:
# "Breast cancer (mother)", "Stroke, ruled out", "COVID - negative"
_RELATIVE = re.compile(r"""
    \b(?: aunt | brother | cousin | dad | husband | mom | nephew | niece | sister | uncle | wife
        | grandma | grandpa | (?:grand|step)?(?:daughter|father|mother|son) )s?\b
    """, re.IGNORECASE | re.VERBOSE)
_DOUBT = re.compile(r"""
    (?: (?<!\w)[-–] | [,(\[] )\s*neg(?:ative)?\b
    | \b(?: denie[ds] | family\s(?:history|hx) | possible | probable | r/o | ruled?\sout
          | suspected | unlikely )\b
    """, re.IGNORECASE | re.VERBOSE)

# What only a medicine's name is followed by: "Montelukast sodium", "Advair Diskus"
_FORMS = set("""
    acetate besylate capsule capsules diskus dm ellipta er flexhaler flexpen flextouch fumarate
    handihaler hcl hct hfa hydrochloride kwikpen oral respiclick respimat sodium succinate sulfate
    sureclick tablet tablets tartrate twisthaler xl xr xt
""".split())

# Medical words that the app's own lists of conditions and medicines lack. A missing one
# only makes a search broader. A person's or a place's name in here would be sent out.
_MORE_MEDICAL_WORDS = set("""
    abdominal angle anterior aortic arm arms autoimmune basal benign bilateral breath burkitt cell
    cerebral cervical chest children class cluster cohosh compression congenital cough cream
    curcumin cystic dementia dizziness drop drops dry ear ears extremity eye eyes falling fanconi
    fatigue feet femoral femur fever fingers flu focal foot frozen gammopathy gestational grade gum
    hallux hands hernia hiatal hypotension inguinal inhaler itching jaw left leg legs limb lower
    lumbar lymphocytic malignant meniscus mild mixed moderate mouth multiple myeloid nasal nausea
    neck neoplasm nephropathy nodule numbness nystatin ointment open orthostatic ovarian
    palpitations pancreatic paroxysmal patch pelvic plaque pneumovax polycythemia polymyalgia
    positional postmenopausal powder prevnar psoriatic rash recurrent rheumatica right screening
    seasonal senile severe shortness shot shoulder sick sickle side situ skin sore spinal spray
    squamous stage stool swelling systemic tear tension thirsty throat tingling toe toes trait
    tremor umbilical urine valgus vascular vertigo viral vomiting vulgaris weakness wrist
    and bedtime both my night of or rest the with work
""".split())

# These are on the app's own lists, but are people's names too: "Asthma, Ida"
_ALSO_NAMES = set("allegra bayer cal fe gad graves ida mag tia".split())

# An amount of a medicine: "100 mg", "0.5 mg/mL"
_AMOUNT = re.compile(r"""
    \s? \d[\d.,/]*\s? (?: g | iu | mcg | mg | ml | units? | % )
    (?: / (?: actuat | day | dose | hr | ml ) )? (?!\w)
    """, re.IGNORECASE | re.VERBOSE)

# Two or more words in capitals, as scanned pages print a name: "FOX, KEISHA"
_IN_CAPITALS = re.compile(r"(?:\b[^\W\da-z_](?:[^\W\da-z_]|')+\W*){2,}")


class _Entry(NamedTuple):
    """A condition, medicine, symptom or gene from the profile."""
    typed: str  # for the page, the database and the report, which stay on this Mac
    cleaned: str  # for PubMed and Gemini


def _reasons(sentence: Callable[..., str], *entries: _Entry) -> dict[str, str]:
    """Why a search matters: for the page, and for Gemini."""
    return {
        "relevance": sentence(*(entry.typed for entry in entries)),
        "relevance_context": sentence(*(entry.cleaned for entry in entries)),
    }


class PubMedMonitor:
    """Monitors PubMed for new relevant publications.

    Builds targeted queries across 5 categories:
      1. Symptom research — new findings for tracked symptoms
      2. Medication safety — adverse reactions for active meds
      3. Medication combinations — interaction studies for drug pairs
      4. Diagnosis treatment — clinical trials and reviews for conditions
      5. Genetic variants — pharmacogenomic updates for all known variants
    """

    def __init__(self, api_key: str = None, gemini_api_key: str = None):
        self._api_key = api_key
        self._gemini_api_key = gemini_api_key
        # Entries that may name a person or a place, or that the patient may not have
        self.not_searched: list[str] = []
        self._contexts: dict[str, str] = {}  # what Gemini is told about each alert, by its id

    # ── Public API ──────────────────────────────────────────

    def check(self, profile: PatientProfile,
              days_back: int = 7) -> list[MonitoringAlert]:
        """Legacy interface: check using PatientProfile model."""
        alerts = []
        queries = self._build_queries(profile)
        return self._execute_queries(queries, days_back)

    def check_from_dict(self, profile_data: dict,
                        days_back: int = 30) -> list[MonitoringAlert]:
        """
        v2.0 interface: check using raw profile_data dict from vault.

        Supports symptom-based queries, medication combos, and expanded
        genetic queries. Optionally scores results with Gemini.

        Args:
            profile_data: The patient profile dict from the vault
            days_back: How many days back to search (default 30 for sweeps)

        Returns:
            List of monitoring alerts, optionally ranked by relevance
        """
        queries = self._build_queries_from_dict(profile_data)
        alerts = self._execute_queries(queries, days_back)

        # Score with Gemini if available
        if self._gemini_api_key and alerts:
            alerts = self._score_relevance(alerts, profile_data)

        return alerts

    # ── Query Execution ────────────────────────────────────

    def _execute_queries(self, queries: list[dict],
                         days_back: int) -> list[MonitoringAlert]:
        """Execute a batch of PubMed queries and return alerts."""
        if not queries:
            return []

        try:
            from src.validation.pubmed import PubMedClient
            client = PubMedClient(api_key=self._api_key)
        except Exception as e:
            logger.error("PubMed client init failed (error_type=%s)", type(e).__name__)
            return []

        # Date filter
        end_date = date.today()
        start_date = end_date - timedelta(days=days_back)
        date_filter = (
            f' AND ("{start_date.strftime("%Y/%m/%d")}"'
            f'[Date - Publication] : "{end_date.strftime("%Y/%m/%d")}"'
            f'[Date - Publication])'
        )

        alerts = []
        seen_titles = set()  # deduplicate across queries

        for query_info in queries:
            try:
                full_query = query_info["query"] + date_filter
                citations = client.search(full_query, max_results=3)

                for cit in citations:
                    # Skip duplicates
                    title_key = (cit.title or "").lower().strip()
                    if title_key in seen_titles:
                        continue
                    seen_titles.add(title_key)

                    alert = MonitoringAlert(
                        source="PubMed",
                        title=cit.title or "New publication",
                        description=(
                            f"New study: \"{cit.title}\" "
                            f"({cit.authors or 'Unknown'}, {cit.year}). "
                            f"Published in {cit.journal or 'Unknown journal'}."
                        ),
                        # Half an emoji, as in an entry that was cut short, can't be saved
                        relevance_explanation=(
                            query_info["relevance"].encode(errors="ignore").decode()
                        ),
                        severity=query_info.get("severity", AlertSeverity.LOW),
                        url=(
                            f"https://pubmed.ncbi.nlm.nih.gov/{cit.pubmed_id}/"
                            if cit.pubmed_id else None
                        ),
                    )
                    self._contexts[alert.alert_id] = query_info.get("relevance_context", "")
                    alerts.append(alert)

            except Exception as e:
                logger.debug("PubMed query failed (error_type=%s)", type(e).__name__)

        logger.info("PubMed monitor found %d alerts from %d queries",
                     len(alerts), len(queries))
        return alerts

    # ── What May Leave This Mac ────────────────────────────

    @cached_property
    def _finds_names(self) -> bool:
        """Whether the redactor has Presidio. Without it, redact_for_cloud still
        returns text, with every name left in.

        Asked once per sweep: when only the language model is missing, every try
        is a download that fails.
        """
        try:
            redactor.redact_for_cloud("", "pubmed_query")
        # spaCy calls sys.exit() when it can't install the model
        except (Exception, SystemExit) as e:
            logger.warning("The redactor did not start (error_type=%s)", type(e).__name__)
            return False
        return getattr(redactor._shared_redactor, "_presidio_available", False)

    def _nothing_private(self, texts: list[str]) -> bool:
        """Whether the redactor has nothing to remove from any of these."""
        spellings = {*texts}
        for text in texts:
            # It often misses "FOX, KEISHA", and a name beside a condition: "Gout & Keisha Fox"
            in_title_case = _IN_CAPITALS.sub(lambda words: words[0].title(), text)
            spellings.add(in_title_case)
            for side in re.split("[/&+]", _AMOUNT.sub(" ", in_title_case)):
                for medical, words in groupby(side.split(), self._is_medical):
                    others = " ".join(words)
                    # Of a single word it can't tell a rare medicine from a surname
                    if not medical and " " in others:
                        spellings.add(others)
                        # It misses "asthma keisha fox", and takes "Rib Fracture" for a person
                        if others.islower() and others != text:
                            spellings.add(others.title())
        return self._finds_names and all(
            redactor.redact_for_cloud(spelling, "pubmed_query") == spelling
            for spelling in spellings
        )

    @cached_property
    def _known_names(self) -> set[str]:
        """The conditions and medicines on the app's own lists, in lower case."""
        return {*SNOMEDDatabase()._name_index, *RxNormLocalDB()._name_index}

    @cached_property
    def _medical_words(self) -> set[str]:
        """The words in those names, and the ones added above."""
        words = re.findall(r"[^\W_]+", " ".join(self._known_names))
        words = {word for word in words if not word.isdigit()}
        return (words | _FORMS | _MORE_MEDICAL_WORDS) - _ALSO_NAMES

    def _is_medical(self, text: str) -> bool:
        """Whether every word is a medical one, so that none can be a person's or a place's."""
        # The number in "type 2" and "stage 3b" is part of the name, unlike an age
        text = re.sub(r"(?<=[^\W\d])\s\d\w?\b", " ", _AMOUNT.sub(" ", text.lower()))
        return self._medical_words.issuperset(re.findall(r"[^\W_]+", text))

    def _search_term(self, entry: str) -> str:
        """The condition or medicine an entry names, without any remark about the person.

        Empty when a person or a place may be part of the name itself, or when the patient
        may not have the condition. The entry then goes into `not_searched`.
        """
        # No name is longer than this, and judging a pasted page would take too long
        entry = " ".join(normalize("NFC", str(entry or "")).split())[:300]
        name = self._name_in(entry)
        if entry and not name and entry not in self.not_searched:
            self.not_searched.append(entry)
        return name

    def _entry(self, typed: str) -> _Entry:
        return _Entry(typed, self._search_term(typed))

    def _name_in(self, entry: str) -> str:
        # Without the characters nobody can see, such as soft hyphens
        plain = "".join(filter(str.isprintable, entry.translate(_PLAIN_SIGNS)))
        text = " ".join(_NOT_THE_NAME.sub(" ", plain).split())

        remark = _REMARK.search(text)
        before = text[:remark.start()].strip() if remark else text
        judged = [before]
        # With a space at the end, "Tremor at" and "Migraine -" have a side note too, an empty one
        name, *asides = _ASIDE.split(before + " ")
        for sign, aside in zip(asides[::2], asides[1::2]):
            if not aside.strip():
                break
            if not self._is_medical(aside):
                if " " not in name:
                    # The redactor finds "Fox, An" but not "fox, an", and "Simpson, George" only
                    # the other way round
                    last, first = name.title(), aside.split()[0].title()
                    judged += [f"{last}, {first}", f"{first} {last}"]
                break
            name += sign + aside
        name = name.strip(" .")

        if _RELATIVE.search(plain) or (_DOUBT.search(plain) and not _DOUBT.search(name)):
            return ""

        # A single word is searched as typed, and so is a medicine's with its form. The
        # redactor takes many for people, "Rivaroxaban" and "Montelukast sodium" among them.
        word, *form = re.sub(r"\b-\b", "", _AMOUNT.sub(" ", text.lower())).split() or [""]
        if word.isalnum() and sum(map(str.isdigit, word)) < 4 and _FORMS.issuperset(form):
            return text
        if self._is_medical(name):
            return name

        if _SENTENCE.search(name):
            return ""
        # "Dunmore Regional Hospital - gout" was cut after "Dunmore"
        if remark and remark["place"] and name == before and " " not in name:
            return ""
        # The condition only comes after it in "Scott, CKD", "Opal's asthma" and "Kline 3/15/62
        # gout", unlike in "Meclizine, prescribed by Dr. Cox for vertigo"
        rest = _FRONT.split(before.lower())[1:]
        if remark and not remark["care"]:
            rest += _FRONT.split(text[remark.end():].lower())
        if not self._known_names.isdisjoint([*map(str.strip, rest), *" ".join(rest).split()]):
            return ""

        # "Fox (Keisha) gout" has lost its brackets
        if re.search(r"[)\]>]\s*\w", plain):
            judged.append(plain)
        return name if self._nothing_private(judged) else ""

    # ── Query Builders ─────────────────────────────────────

    def _build_queries(self, profile: PatientProfile) -> list[dict]:
        """Build queries from PatientProfile (legacy v1 interface)."""
        queries = []
        timeline = profile.clinical_timeline

        if not timeline:
            return []

        # Medication safety
        for med in (timeline.medications or []):
            status_val = getattr(med.status, "value", str(med.status)).lower()
            if med.status and status_val in ("active", "prn"):
                med_name = self._search_term(med.name)
                if not med_name:
                    continue
                queries.append({
                    "query": (
                        f'"{med_name}"[MeSH Terms] AND '
                        f'("drug-related side effects and adverse reactions"[MeSH] '
                        f'OR "safety"[Title])'
                    ),
                    "relevance": f"Patient is currently taking {med.name}.",
                    "severity": AlertSeverity.MODERATE,
                    "category": CATEGORY_MED_SAFETY,
                })

        # Diagnosis treatment
        for dx in (timeline.diagnoses or []):
            if dx.status and dx.status.lower() in ("active", "chronic"):
                dx_name = self._search_term(dx.name)
                if not dx_name:
                    continue
                queries.append({
                    "query": (
                        f'"{dx_name}"[MeSH Terms] AND '
                        f'("therapy"[Subheading] OR "treatment"[Title]) AND '
                        f'(clinical trial[pt] OR meta-analysis[pt])'
                    ),
                    "relevance": f"Patient has active diagnosis: {dx.name}.",
                    "severity": AlertSeverity.LOW,
                    "category": CATEGORY_DIAGNOSIS,
                })

        # Genetic variants
        for variant in (timeline.genetics or []):
            if variant.clinical_significance and "actionable" in variant.clinical_significance.lower():
                gene = self._search_term(variant.gene)
                if not gene:
                    continue
                queries.append({
                    "query": (
                        f'"{gene}"[Title] AND '
                        f'"pharmacogenomics"[MeSH Terms]'
                    ),
                    "relevance": (
                        f"Patient has {variant.gene} {variant.variant} variant "
                        f"({variant.phenotype})."
                    ),
                    "severity": AlertSeverity.MODERATE,
                    "category": CATEGORY_GENETICS,
                })

        logger.info("Built %d PubMed queries, %d entries not searched",
                    len(queries), len(self.not_searched))
        return queries

    def _build_queries_from_dict(self, profile_data: dict) -> list[dict]:
        """
        Build expanded queries from raw profile_data dict.

        Generates 5 categories of queries:
          1. Symptom research
          2. Medication safety
          3. Medication combinations (pairs)
          4. Diagnosis treatment advances
          5. Genetic variant updates
        """
        queries = []
        timeline = profile_data.get("clinical_timeline", {})

        # ── 1. Symptom-based queries ──────────────────────
        symptoms = timeline.get("symptoms", [])
        for symptom in symptoms:
            name = symptom.get("symptom_name", "")
            if not name:
                continue

            episodes = symptom.get("episodes", [])
            episode_count = len(episodes)

            # Only search for symptoms with enough data to be meaningful
            if episode_count < 2:
                continue

            tracked = self._entry(name)
            if not tracked.cleaned:
                continue

            # Core symptom research
            queries.append({
                "query": (
                    f'"{tracked.cleaned}"[Title/Abstract] AND '
                    f'("etiology"[Subheading] OR "pathophysiology"[MeSH] '
                    f'OR "diagnosis"[Subheading]) AND '
                    f'(review[pt] OR systematic review[pt])'
                ),
                **_reasons(
                    lambda name: f"Patient tracks {name} ({episode_count} episodes logged). "
                    f"Searching for recent research on causes and diagnosis.",
                    tracked,
                ),
                "severity": AlertSeverity.LOW,
                "category": CATEGORY_SYMPTOM,
            })

            # If the symptom has counter-evidence, search for that too
            counters = symptom.get("counter_definitions", [])
            for counter in counters:
                archived = counter.get("archived", False)
                claim = self._entry("" if archived else counter.get("doctor_claim", ""))
                if claim.cleaned:
                    queries.append({
                        "query": (
                            f'"{tracked.cleaned}"[Title/Abstract] AND '
                            f'"{claim.cleaned}"[Title/Abstract] AND '
                            f'("risk factors"[MeSH] OR "causality"[MeSH])'
                        ),
                        **_reasons(
                            lambda name, claim: f"Doctor attributes {name} to {claim}. "
                            f"Searching for evidence on this association.",
                            tracked, claim,
                        ),
                        "severity": AlertSeverity.LOW,
                        "category": CATEGORY_SYMPTOM,
                    })

        # ── 2. Medication safety queries ──────────────────
        active_meds = []
        for med in timeline.get("medications", []):
            status = med.get("status", "")
            if isinstance(status, dict):
                status = status.get("value", "")
            status = str(status).lower()
            if status in ("active", "prn", "current"):
                entry = self._entry(med.get("name", ""))
                if entry.cleaned:
                    active_meds.append(entry)
                    queries.append({
                        "query": (
                            f'"{entry.cleaned}"[MeSH Terms] AND '
                            f'("drug-related side effects and adverse reactions"[MeSH] '
                            f'OR "safety"[Title])'
                        ),
                        **_reasons(lambda med: f"Patient is currently taking {med}.", entry),
                        "severity": AlertSeverity.MODERATE,
                        "category": CATEGORY_MED_SAFETY,
                    })

        # ── 3. Medication combination queries ─────────────
        # Search for interaction research between pairs of active meds
        if len(active_meds) >= 2:
            # Limit to first 5 meds to avoid query explosion
            med_subset = active_meds[:5]
            for drug_a, drug_b in combinations(med_subset, 2):
                queries.append({
                    "query": (
                        f'"{drug_a.cleaned}"[MeSH Terms] AND "{drug_b.cleaned}"[MeSH Terms] '
                        f'AND ("drug interactions"[MeSH Terms] '
                        f'OR "polypharmacy"[MeSH Terms])'
                    ),
                    **_reasons(
                        lambda drug_a, drug_b: f"Patient takes both {drug_a} and {drug_b}. "
                        f"Searching for interaction studies.",
                        drug_a, drug_b,
                    ),
                    "severity": AlertSeverity.MODERATE,
                    "category": CATEGORY_MED_COMBO,
                })

        # Also search for medication + condition combos
        diagnoses = timeline.get("diagnoses", [])
        active_dx = []
        for dx in diagnoses:
            dx_status = str(dx.get("status", "")).lower()
            if dx_status in ("active", "chronic"):
                entry = self._entry(dx.get("name", ""))
                if entry.cleaned:
                    active_dx.append(entry)

        # For each active med × active condition (limit combos)
        for med in active_meds[:3]:
            for dx in active_dx[:3]:
                queries.append({
                    "query": (
                        f'"{med.cleaned}"[MeSH Terms] AND '
                        f'"{dx.cleaned}"[MeSH Terms] AND '
                        f'("efficacy"[Title/Abstract] OR "outcome"[Title/Abstract]) '
                        f'AND (clinical trial[pt] OR meta-analysis[pt])'
                    ),
                    **_reasons(
                        lambda med, dx: f"Patient takes {med} for {dx}. "
                        f"Searching for treatment efficacy updates.",
                        med, dx,
                    ),
                    "severity": AlertSeverity.LOW,
                    "category": CATEGORY_MED_COMBO,
                })

        # ── 4. Diagnosis treatment queries ────────────────
        for dx in active_dx:
            queries.append({
                "query": (
                    f'"{dx.cleaned}"[MeSH Terms] AND '
                    f'("therapy"[Subheading] OR "treatment"[Title]) AND '
                    f'(clinical trial[pt] OR meta-analysis[pt])'
                ),
                **_reasons(lambda dx: f"Patient has active diagnosis: {dx}.", dx),
                "severity": AlertSeverity.LOW,
                "category": CATEGORY_DIAGNOSIS,
            })

        # ── 5. Genetic variant queries (expanded) ─────────
        genetics = timeline.get("genetics", [])
        for variant in genetics:
            gene = self._entry(variant.get("gene", ""))
            variant_name = variant.get("variant", "")
            phenotype = variant.get("phenotype", "")

            if not gene.cleaned:
                continue

            # Pharmacogenomic research (all variants, not just actionable)
            queries.append({
                "query": (
                    f'"{gene.cleaned}"[Title] AND '
                    f'("pharmacogenomics"[MeSH Terms] OR '
                    f'"pharmacogenetics"[MeSH Terms])'
                ),
                **_reasons(
                    lambda gene: f"Patient has {gene} variant"
                    f"{' (' + variant_name + ')' if variant_name else ''}"
                    f"{' — ' + phenotype if phenotype else ''}.",
                    gene,
                ),
                "severity": AlertSeverity.MODERATE,
                "category": CATEGORY_GENETICS,
            })

            # If we have the specific allele, search for that too
            allele = self._entry(variant_name if "*" in (variant_name or "") else "")
            if allele.cleaned:
                queries.append({
                    "query": (
                        f'"{gene.cleaned}"[Title] AND "{allele.cleaned}"[Title/Abstract]'
                    ),
                    **_reasons(
                        lambda gene, allele: f"Searching for research on specific allele "
                        f"{gene} {allele}.",
                        gene, allele,
                    ),
                    "severity": AlertSeverity.MODERATE,
                    "category": CATEGORY_GENETICS,
                })

            # Gene × active medications
            for med in active_meds[:5]:
                queries.append({
                    "query": (
                        f'"{gene.cleaned}"[Title/Abstract] AND '
                        f'"{med.cleaned}"[MeSH Terms] AND '
                        f'"pharmacogenomics"[MeSH Terms]'
                    ),
                    **_reasons(
                        lambda gene, med: f"Patient has {gene} variant and takes {med}. "
                        f"Searching for gene-drug interaction updates.",
                        gene, med,
                    ),
                    "severity": AlertSeverity.HIGH,
                    "category": CATEGORY_GENETICS,
                })

        logger.info("Built %d PubMed queries across 5 categories, %d entries not searched",
                    len(queries), len(self.not_searched))
        return queries

    # ── Gemini Relevance Scoring ───────────────────────────

    def _score_relevance(self, alerts: list[MonitoringAlert],
                         profile_data: dict) -> list[MonitoringAlert]:
        """
        Use Gemini to score alert relevance and filter noise.

        Each alert is scored 0.0-1.0 for clinical relevance to the
        specific patient. Alerts below 0.3 are dropped.

        Falls back to returning all alerts if Gemini is unavailable, or if
        the patient's details can't be redacted first.
        """
        try:
            scored = self._gemini_score(alerts, profile_data)
            # Filter out low-relevance noise
            filtered = [a for a in scored if a.get("score", 1.0) >= 0.3]
            # Sort by score descending
            filtered.sort(key=lambda x: x.get("score", 0), reverse=True)
            return [a["alert"] for a in filtered]
        except Exception as e:
            logger.warning(
                "Gemini relevance scoring failed; returning unscored results "
                "(error_type=%s)",
                type(e).__name__,
            )
            return alerts

    def _gemini_score(self, alerts: list[MonitoringAlert],
                      profile_data: dict) -> list[dict]:
        """Call Gemini to score alert relevance, without saying who the patient is."""
        if not self._finds_names:
            raise RuntimeError("Presidio is required before Gemini relevance scoring")

        # Build a concise patient summary for context
        summary = redactor.redact_for_cloud(
            self._build_patient_summary(profile_data), "pubmed_relevance"
        )

        # Build alert summaries. Redact before json.dumps: it writes Muñoz as
        # Mu\u00f1oz, which the redactor would not recognize as a name.
        alert_items = []
        for i, alert in enumerate(alerts):
            alert_items.append({
                "index": i,
                "title": alert.title,
                "relevance_context": redactor.redact_for_cloud(
                    self._contexts[alert.alert_id], "pubmed_relevance"
                ),
            })

        prompt = (
            "You are a clinical relevance assessor. Score each PubMed article "
            "for relevance to this specific patient (0.0 = irrelevant, "
            "1.0 = highly relevant).\n\n"
            f"PATIENT SUMMARY:\n{summary}\n\n"
            f"ARTICLES TO SCORE:\n{json.dumps(alert_items, indent=2)}\n\n"
            "Return ONLY a JSON array of objects with 'index' and 'score' "
            "fields. No explanation needed."
        )

        response = generate_content(
            create_client(self._gemini_api_key),
            prompt,
            temperature=0.1,
            max_output_tokens=8192,  # this model's thinking counts toward it
            response_mime_type="application/json",
            timeout_seconds=SCORING_SECONDS,
        )

        # Parse the JSON response — strip markdown fences if present
        text = response.text.strip()
        if text.startswith("```"):
            text = text.split("\n", 1)[1] if "\n" in text else text[3:]
        if text.endswith("```"):
            text = text[:-3]
        text = text.strip()

        scores = json.loads(text)
        score_map = {s["index"]: s["score"] for s in scores}

        results = []
        for i, alert in enumerate(alerts):
            score = score_map.get(i, 0.5)
            # The redactor takes some drug names for people's names. A low score then
            # only means that Gemini couldn't see why the article matters.
            if alert_items[i]["relevance_context"] != self._contexts[alert.alert_id]:
                score = max(score, 0.5)
            results.append({
                "alert": alert,
                "score": score,
            })

        return results

    def _build_patient_summary(self, profile_data: dict) -> str:
        """Build a concise patient summary for Gemini context."""
        parts = []
        timeline = profile_data.get("clinical_timeline", {})

        # Demographics
        demo = profile_data.get("demographics", {})
        if demo:
            age = demo.get("age", "")
            sex = demo.get("sex", "")
            if age or sex:
                parts.append(f"Demographics: {sex} {age}")

        # Diagnoses
        dx_names = []
        for dx in timeline.get("diagnoses", []):
            status = str(dx.get("status", "")).lower()
            if status in ("active", "chronic") and (name := self._search_term(dx.get("name"))):
                dx_names.append(name)
        if dx_names:
            parts.append(f"Active diagnoses: {', '.join(dx_names)}")

        # Medications
        med_names = []
        for med in timeline.get("medications", []):
            status = str(med.get("status", "")).lower()
            if status in ("active", "prn", "current") and (
                name := self._search_term(med.get("name"))
            ):
                med_names.append(name)
        if med_names:
            parts.append(f"Active medications: {', '.join(med_names)}")

        # Symptoms
        symptom_names = []
        for sym in timeline.get("symptoms", []):
            name = self._search_term(sym.get("symptom_name"))
            count = len(sym.get("episodes", []))
            if name:
                symptom_names.append(f"{name} ({count} episodes)")
        if symptom_names:
            parts.append(f"Tracked symptoms: {', '.join(symptom_names)}")

        # Genetics
        gene_info = []
        for g in timeline.get("genetics", []):
            gene = self._search_term(g.get("gene"))
            phenotype = g.get("phenotype", "")
            if gene:
                gene_info.append(f"{gene} ({phenotype})" if phenotype else gene)
        if gene_info:
            parts.append(f"Genetic variants: {', '.join(gene_info)}")

        return "\n".join(parts) if parts else "No patient data available."
