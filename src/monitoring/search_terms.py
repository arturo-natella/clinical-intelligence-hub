"""
Clinical Intelligence Hub — What an Outside Service May Be Asked About

People type remarks into the names of conditions and medicines, and records are copied into
them: "Hypertension, followed by Dr. Alan Whitcombe". Before a monitor looks a name up, this
keeps only the part that names the condition, medicine or gene. The alert keeps the name as it
is stored, because alerting/relevance.py drops an alert without it.
"""

import logging
import re
from collections import Counter
from collections.abc import Iterator
from functools import cached_property
from itertools import groupby
from unicodedata import normalize

from src.privacy import redactor
from src.standardization.rxnorm_db import RxNormLocalDB
from src.standardization.snomed import SNOMEDDatabase

logger = logging.getLogger("CIH-Search-Terms")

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
      \s(?: Associates | Center | Clinic | County | Drug\ Store | Hospital | Institute
          | Medical\ Group | Nursing\ Home | Pharmacy | Physicians | Practice | School | Township
          | University | (?: Family | Internal )\ Medicine | (?: Primary | Urgent )\ Care
          | (?: Cardi | Dermat | Endocrin | Gastroenter | Hemat | Nephr | Neur | Onc | Ophthalm
              | Pulmon | Radi | Rheumat | Ur )ology | Orthopedics | Pediatrics | Psychiatry
          | (?-i:Health) )\b
    | \b(?: D\.?O\.?B | MRN | SSN )(?![a-z])
    | \b(?: born | b(?:irth)?[-\s]?da(?:te|y) | date\ of\ birth | Medicaid | Medicare )\b
    | \b(?P<care> (?:\w+ed\s+)?by | c/o | doctor | (?-i:[Dd]r|DR\.?(?=\s[A-Z])) | per | since
          | (?<=\s)rx
          | (?:patient|pt)(?=:|\ of)
          | (?: diagnosed | followed | given | managed | moved | ordered | prescribed
              | referred | seen | started | taken | told | treated )\s+(?:at|by|to) )\b
    """, re.IGNORECASE | re.VERBOSE)

# What follows one of these is often a remark too, and is kept only when it is medical:
# "Arthritis, rheumatoid" and "Pain in left eye", not "Arthritis, Cox Neurology"
_SIGN = r"(?<!\d),|,(?!\d)|(?<!:):(?![\d:])|(?<=[^\W\d_]{3})\.(?=\s?[^\W\d_]{2})|\s[-–]|[-–]\s"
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
    acetate besylate bromide capsule capsules delayed diskus dm ellipta er extended flexhaler
    flexpen flextouch fumarate handihaler hcl hct hfa hour hydrochloride immediate kwikpen oral
    release respiclick respimat sodium succinate sulfate sureclick tablet tablets tartrate
    twisthaler xl xr xt
""".split())

# Medical words that the app's own lists of conditions and medicines lack. Without one, a
# search is broader than it could be, or the entry is left out. A person's or a place's name in
# here would be sent out.
_MORE_MEDICAL_WORDS = set("""
    abdominal adenocarcinoma afrin alphagan angle anterior aortic aplastic apoe arm arms
    autoimmune basal benign bilateral biliary bismol braf breath breo bumetanide burkitt
    candesartan cell cerebral cervical cftr chest chewable children class clear climara cluster
    cohosh compression congenital cosentyx cosopt cough cream curcumin cystic daily dementia
    diastolic dilated dizziness donepezil doxazosin dpyd drop drops dry ductal ear ears egfr
    embolic eosinophilic epipen etexilate extremity eye eyes factor falling fanconi fatigue feet
    femoral femur fever fingers flu focal follicular foot frontotemporal frozen gammopathy
    gestational grade gum hallux hands hemolytic hemorrhagic hereditary hernia hfe hiatal hycela
    hypertrophic hypotension idiopathic ii iii inguinal inhaler injection intravenous invasive
    itching iv jaw kras left leg legs leukemia limb lobular lower lumbar lupus lymphocytic
    maintena malignant medullary meniscus metastatic metered microscopic mild mix mixed moderate
    mouth mthfr multiple myeloid narcan nasal nausea nebulizer neck neoplasm nephropathy nightly
    nodule nonalcoholic numbness nyquil nystatin ofloxacin ointment once open ophthalmic
    orthostatic otic ovarian palpitations pancreatic papillary paroxysmal patch pelvic pepto
    pernicious persistent pf phosphate plaque pneumovax polycythemia polymyalgia positional
    postmenopausal powder prefilled preserved prevnar primary pro progressive propionate
    psoriatic qvar rash recurrent redihaler reduced refractory relapsing remitting resistant
    rheumatica right rituxan screening seasonal secondary senile sensoready seronegative
    seropositive severe shortness shot shoulder sick sickle side simponi situ skin solostar
    solution sore spinal spray squamous sr stage stool sublingual sucrose sulfasalazine
    suspension swelling syringe systemic systolic tear telmisartan temporal tension thirsty
    throat tingling toe toes tolterodine topical tpmt trait transdermal tremor triple twice
    umbilical unilateral urine valgus vancomycin vaporub vascular verapamil vertigo viral
    vomiting vulgaris weakness weekly wrist
    and bedtime both my night of or rest the with work
""".split())

# These are on the app's own lists, but are people's names too: "Asthma, Ida"
_ALSO_NAMES = set("allegra bayer cal fe gad graves ida mag tia".split())

# An amount of a medicine: "100 mg", "0.5 mg/mL", and "70/30" or "100-25", which can't be a date
_AMOUNT = re.compile(r"""
    \s? \d[\d.,/]*\s? (?: g | iu | mcg | mg | ml | units? | % )
    (?: / (?: actuat | day | dose | hr | ml ) )? (?!\w)
    | \s (?: [4-9]\d | \d{3} ) [/-] \d{1,3} (?: \.\d+ )? (?![\w/.-])
    """, re.IGNORECASE | re.VERBOSE)

# A gene, "CYP2C19" or "HLA-B*57:01". No name of a person or a place has a number in it
_GENE = re.compile(r"[^\W\d_]\S*\d\S*")

# A word or an address with something glued on in front: "Gout-Margaret", "Gout-14 Maple Street"
_GLUED = re.compile(r"(?<!\S)(\S*?)-(?=[^\W\d_]{3}|\d+\s)")

# A letter that is neither Latin nor Greek. The redactor reads only English
_OTHER_ALPHABET = re.compile(r"(?=[^\W\d_])[\u0400-\u1cff\u2c00-\ufaff\ufb07-\U0010ffff]")

# Two or more words in capitals, as scanned pages print a name: "FOX, KEISHA"
_IN_CAPITALS = re.compile(r"(?:\b[^\W\da-z_](?:[^\W\da-z_]|')+\W*){2,}")


class SearchTerms:
    """The names that may be looked up. Monitors that run together share one of these."""

    def __init__(self):
        # Entries that may name a person or a place, or that the patient may not have
        self.not_searched: list[str] = []
        # Lookups that got no answer, or one that can't be read, by service
        self.failed: Counter[str] = Counter()

    @cached_property
    def finds_names(self) -> bool:
        """Whether the redactor has Presidio. Without it, redact_for_cloud still
        returns text, with every name left in.

        Asked once: when only the language model is missing, every try is a download
        that fails.
        """
        try:
            redactor.redact_for_cloud("", "search_term")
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
            for others in self._other_words(in_title_case):
                spellings.add(others)
                # It misses "asthma keisha fox", and takes "Rib Fracture" for a person
                if others.islower() and others != text:
                    spellings.add(others.title())
        return self.finds_names and all(
            redactor.redact_for_cloud(spelling, "search_term") == spelling
            for spelling in spellings
        )

    def _other_words(self, text: str) -> Iterator[str]:
        """The words side by side that are neither medical nor a gene, and may be somebody."""
        def known(word: str) -> bool:
            return self._is_medical(word) or bool(_GENE.fullmatch(word))

        for side in re.split("[/&+]", _AMOUNT.sub(" ", text)):
            side = _GLUED.sub(lambda word: word[1] + " " if known(word[1]) else word[0], side)
            for position, (is_known, words) in enumerate(groupby(side.split(), known)):
                words = [*words]
                # Of a single word the redactor can't tell a rare medicine from a surname
                if is_known or len(words) == 1:
                    continue
                yield " ".join(words)
                # It finds "Priya Raghunathan" but not "Attn Priya Raghunathan". Words in front of
                # a medical one are more often a part of the name: "Von Hippel Lindau syndrome"
                if position:
                    yield from map(" ".join, zip(words, words[1:]))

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

    def clean(self, entry: str) -> str:
        """The condition or medicine an entry names, without any remark about the person.

        Empty when a person or a place may be part of the name itself, or when the patient
        may not have the condition. The entry then goes into `not_searched`.
        """
        # No name is longer than this, and judging a pasted page would take too long
        entry = " ".join(normalize("NFC", str(entry or "")).split())[:300]
        try:
            name = self._name_in(entry)
        except Exception as e:
            # The entries after it still need their lookups
            logger.warning("An entry could not be judged (error_type=%s)", type(e).__name__)
            name = ""
        if entry and not name and entry not in self.not_searched:
            self.not_searched.append(entry)
        return name

    def _name_in(self, entry: str) -> str:
        # Without the characters nobody can see, such as soft hyphens
        plain = "".join(filter(str.isprintable, entry.translate(_PLAIN_SIGNS)))
        text = " ".join(_NOT_THE_NAME.sub(" ", plain).split())

        remark = _REMARK.search(text)
        end = remark.start() if remark else len(text)
        if remark and remark["place"]:
            # The words in front of "Clinic" may be the condition's: "Chronic Kidney Disease Cox
            # Clinic", but not in "Migraine Heart Clinic"
            for word in re.finditer(r"\S+", remark["place"]):
                if not self._is_medical(word[0]):
                    break
                end = remark.start() + word.end()
            else:
                end = remark.start()
        before = text[:end].strip()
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
        name = name.strip(" ./")
        if " " in name:
            judged.append(name)

        if _OTHER_ALPHABET.search(name):
            return ""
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
        if remark and remark["place"] and name == before.strip(" ./") and " " not in name:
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
