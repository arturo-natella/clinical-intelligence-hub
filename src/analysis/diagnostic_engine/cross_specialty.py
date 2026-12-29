"""
Clinical Intelligence Hub — Cross-Specialty Correlation Engine

Reads one person's whole record for findings that different specialists each
see a piece of, and asks whether they belong together.

One rule per condition decides when to ask. A rule names the few findings that
its source lets decide (a lab result in the right direction, a finding a scan
or a diagnosis names), never a count of complaints: tiredness alone points to
dozens of illnesses. Each rule was written for this app from the source named
with it. No doctor has reviewed the rules, and an alert carries no rating of
how likely or how serious anything is.

An alert shows the person's own lines it rests on and one question for the
doctor. An illness the record already names is not suggested again.

A local model may add suggestions of its own. What it lists as found is
checked against the record before it is shown.

Results feed into:
  - Cross-Disciplinary view
  - Doctor Visit Prep
  - Snowball (as additional context)
"""

import logging

from src.analysis.crossdisc_merge import dismissal_key
from src.analysis.diagnostic_engine.evidence_match import Evidence, LabNames, LabTests, build_evidence
from src.analysis.imaging_findings import normalize_findings
from src.local_llm import call_local_text_model, parse_json_array_from_text
from src.standardization.record_categories import lab_has_result

logger = logging.getLogger("CIH-CrossSpecialty")

# Printed with every pattern alert, so nobody takes a rule for more than it is.
PATTERN_SOURCE = (
    "Systemic disease pattern database. Each rule was written for this app from the source "
    "named with it. No doctor has reviewed the rules."
)


# ── What a rule looks for ────────────────────────────────────
#
# Each of these gives a function that reads a record and returns the person's
# own line, or "" when the record doesn't show the finding.

def says(*terms, but_not=()):
    """A finding the record names in words. ``but_not`` lists longer names that mean something else."""
    return lambda record: record.find_text(*terms, but_not=but_not)


def lab(test, *wants):
    """A lab test whose newest result reads one of these ways: "high", "low", "positive", "abnormal",
    "normal", or "unread" for a bare number with no mark and no range."""
    return lambda record: next(filter(None, (record.find_lab(test, want) for want in wants)), "")


def either(*finders):
    """One finding the record can show in several ways. The first way found is the line shown."""
    return lambda record: next(filter(None, (find(record) for find in finders)), "")


def named(test, way, *terms):
    """A finding the record names in words, unless the newest result of its own test says
    otherwise: "anemia" among the diagnoses and a normal hemoglobin last month is no anemia now."""
    def find(record):
        refuted = record.find_lab(test, "any") and not (record.find_lab(test, way) or record.find_lab(test, "unread"))
        return "" if refuted else record.find_text(*terms)
    return find


def unread(called: str) -> str:
    """What to ask about a result that stands in the record as a bare number."""
    article = "an" if called[0] in "AEIOS" else "a"
    return f"My records hold {article} {called} result with no normal range beside it. What does it show?"


def never_measured(test, called):
    """The test that would decide is not in the record at all."""
    return lambda record: "" if record.find_lab(test, "any") else f"No {called} result in these records"


def takes(*names):
    return lambda record: record.find_medicine(*names)


def unless_known(finder, *explained_by):
    """A finding that an illness already in the record explains is not counted."""
    return lambda record: "" if record.known(*explained_by) else finder(record)


def _many_medicines(record) -> str:
    listed = record.medicines
    return f"Medicines you take now ({len(listed)}): {', '.join(listed)}" if len(listed) >= 5 else ""


def _woman_before_menopause(record) -> str:
    return "a woman under 50" if record.sex == "female" and (record.age is None or record.age < 50) else ""


def n(found, *names) -> int:
    """How many of these parts of a rule were found."""
    return sum(name in found for name in names)


# ── The names lab tests go by ────────────────────────────────

_ANTIBODY = ("anti", "antibody", "antibodies", "ab", "abs", "igg", "igm", "iga", "screen", "titer", "titre")
_URINE = ("urine", "urinary", "24", "hour", "hr", "h", "24h")
# Several antibodies or enzymes answer one question. Each is its own test, read on its own newest
# day: a negative endomysial antibody in April does not erase a positive transglutaminase in March.

ACE = LabNames("ace", "angiotensin converting enzyme")
ACTH = LabNames("acth", "adrenocorticotropic hormone", "corticotropin")
ALBUMIN = LabNames("albumin")
AMH = LabNames("amh", "anti mullerian hormone", "anti müllerian hormone", "antimullerian hormone", "mullerian hormone")
ANA = LabNames(
    "ana", "antinuclear", "anti nuclear",
    also=(*_ANTIBODY, "ifa", "reflex", "by", "w", "with", "direct", "multiplex", "hep", "2", "substrate"),
)
ANCA = LabTests(*(
    LabNames(*names, also=(*_ANTIBODY, "anca", "p", "c", "perinuclear", "cytoplasmic", "ifa")) for names in (
        ("anca", "neutrophil cytoplasmic", "antineutrophil cytoplasmic"),
        ("mpo", "myeloperoxidase"),
        ("pr3", "proteinase 3"),
    )
))
ANTIPHOSPHOLIPID = LabTests(*(
    LabNames(*names, also=(*_ANTIBODY, "1", "i")) for names in (
        ("lupus anticoagulant",),
        ("cardiolipin", "anticardiolipin"),
        ("beta 2 glycoprotein", "beta2 glycoprotein", "b2 glycoprotein"),
    )
))
B12 = LabNames("vitamin b12", "vitamin b 12", "b12", "b 12", "cobalamin", also=("vitamin", "vit", "active"))
C_ANCA = LabTests(
    LabNames("c anca", "canca", "cytoplasmic anca", also=(*_ANTIBODY, "anca")),
    LabNames("pr3", "proteinase 3", also=(*_ANTIBODY, "anca")),
)
CALCIUM = LabNames("calcium", also=("ionized", "corrected", "adjusted", "albumin", "ca"))
CALPROTECTIN = LabNames("calprotectin", also=("fecal", "faecal", "stool"))
CELIAC_TEST = LabTests(
    LabNames("transglutaminase", "ttg", also=(*_ANTIBODY, "tissue", "t")),
    LabNames("endomysial", "ema", also=_ANTIBODY),
)
CERULOPLASMIN = LabNames("ceruloplasmin")
CK = LabTests(LabNames("creatine kinase", "ck", "cpk", "creatine phosphokinase"), LabNames("aldolase"))
COMPLEMENT = LabTests(
    LabNames("c3", also=("complement", "component")),
    LabNames("c4", also=("complement", "component")),
    LabNames("ch50", "complement", also=("complement", "component")),
)
# A morning cortisol. In the evening a low one is the healthy one, so "PM" does not fit.
CORTISOL = LabNames("cortisol", also=("am", "morning", "8", "8am"))
CORTISOL_AFTER_DEXAMETHASONE = LabNames(
    "dexamethasone suppression", "dexamethasone cortisol",
    also=("suppression", "cortisol", "post", "after", "overnight", "1", "mg", "1mg", "low", "dose", "am", "morning"),
)
CORTISOL_IN_SALIVA = LabNames("salivary cortisol", "saliva cortisol", also=("late", "night", "midnight", "bedtime"))
CORTISOL_IN_URINE = LabNames("urine cortisol", "urinary cortisol", "ufc", also=("free", *_URINE))
DSDNA_OR_SMITH = LabTests(
    LabNames("dsdna", "ds dna", "double stranded dna", also=(*_ANTIBODY, "crithidia", "elisa", "eia")),
    LabNames("smith", "sm", also=(*_ANTIBODY, "elisa", "eia")),
)
FERRITIN = LabNames("ferritin")
FOLATE = LabNames("folate", "folic acid", also=("rbc",))
HEMOGLOBIN = LabNames("hemoglobin", "haemoglobin", "hgb", "hb")
LEAD = LabNames("lead", also=("whole",))
# A ratio out of range either way shows one kind of chain in excess, so it is read apart from the chains.
LIGHT_CHAIN_RATIO = LabNames(
    "kappa lambda ratio", "light chain ratio", "flc ratio", also=("free", "light", "chain", "kappa", "lambda"),
)
LIGHT_CHAINS = LabNames("light chain", "kappa", "lambda", "flc", also=("free", "kappa", "lambda", "flc"))
LYME = LabNames(
    "lyme", "borrelia", "burgdorferi",
    also=(*_ANTIBODY, "disease", "borrelia", "burgdorferi", "b", "western", "blot", "immunoblot", "elisa", "eia",
          "serology", "c6", "peptide", "vlse", "w", "with", "reflex", "to"),
)
MAGNESIUM = LabNames("magnesium", also=("mg",))
MAST_CELL_MEDIATOR = LabTests(*(
    LabNames(*names, also=(*_URINE, "n", "d2", "f2", "alpha", "11", "beta", "2", "3", "dinor")) for names in (
        ("tryptase",), ("histamine", "methylhistamine"), ("prostaglandin",),
    )
))
MCV = LabNames("mcv", "mean corpuscular volume", "mean cell volume")
METANEPHRINES = LabTests(
    LabNames("metanephrines", also=("free", "fractionated", *_URINE)),
    LabNames("normetanephrine", also=("free", "fractionated", *_URINE)),
)
METHYLMALONIC_ACID = LabNames("methylmalonic acid", "mma", "methylmalonate")
MYOSITIS_ANTIBODY = LabTests(
    LabNames("jo 1", "jo1", also=_ANTIBODY), LabNames("mi 2", "mi2", also=_ANTIBODY),
    LabNames("mda 5", "mda5", also=_ANTIBODY),
)
NEURONAL_ANTIBODY = LabTests(
    LabNames("hu", "anna 1", also=_ANTIBODY), LabNames("yo", "pca 1", also=_ANTIBODY),
    LabNames("amphiphysin", also=_ANTIBODY),
)
OLIGOCLONAL_BANDS = LabNames(
    "oligoclonal bands", "oligoclonal banding", also=("csf", "cerebrospinal", "spinal", "fluid", "igg"),
)
PLATELETS = LabNames("platelets", "plt")
POTASSIUM = LabNames("potassium", also=("k",))
PTH = LabNames("pth", "ipth", "parathyroid hormone", "parathormone", also=("whole", "molecule"))
SATURATION = LabNames(
    "transferrin saturation", "iron saturation", "transferrin sat", "iron sat", "tsat", "saturation",
    also=("iron", "transferrin", "percent", "pct", "index"),
)
SCLERODERMA_ANTIBODY = LabTests(
    LabNames("scl 70", "scl70", "topoisomerase", also=(*_ANTIBODY, "1", "i")),
    LabNames("centromere", "anticentromere", also=(*_ANTIBODY, "b")),
)
SODIUM = LabNames("sodium", also=("na",))
SSA = LabNames("ssa", "ss a", "ro", also=(*_ANTIBODY, "ro", "ssa", "ro52", "ro60", "52", "60"))
TESTOSTERONE = LabNames("testosterone", also=("free", "bioavailable"))
THYROID_RECEPTOR_ANTIBODY = LabTests(
    LabNames("trab", "tsh receptor", "thyrotropin receptor", also=_ANTIBODY),
    LabNames("thyroid stimulating immunoglobulin", "tsi", also=_ANTIBODY),
)
TSH = LabNames(
    "tsh", "thyroid stimulating hormone", "thyrotropin",
    also=("reflex", "with", "w", "to", "cascade"), after_only=("free", "t4", "ft4"),
)
COPPER_IN_URINE = LabNames("urine copper", "urinary copper", also=(*_URINE, "excretion"))
# The active form ("1,25-Dihydroxy") and the D2 or D3 part alone are other rows, and none fits here.
VITAMIN_D = LabNames("vitamin d", "hydroxyvitamin d", "25ohd", "calcidiol", also=("25", "oh", "hydroxy"))


# ── Findings several rules share ─────────────────────────────

HIGH_CALCIUM = either(lab(CALCIUM, "high"), named(CALCIUM, "high", "hypercalcemia", "hypercalcaemia"))
NUMBNESS = says("numbness", "tingling", "paresthesia", "pins and needles")
TIREDNESS = says("fatigue", "tired", "tiredness", "exhaustion", "exhausted")
TROUBLE_THINKING = says("brain fog", "cognitive dysfunction", "cognitive impairment", "trouble concentrating")
ANEMIA = either(named(HEMOGLOBIN, "low", "anemia", "anaemia"), lab(HEMOGLOBIN, "low"))
LUNG_SCARRING = says("pulmonary fibrosis", "interstitial lung disease")
# Losing weight on purpose is no sign of illness.
WEIGHT_LOSS = says("weight loss", but_not=(
    "intentional weight loss", "weight loss surgery", "weight loss program", "weight loss programme",
    "weight loss medication", "weight loss diet", "weight loss goal", "weight loss plan",
))
# A scar of an old infection and a few skin and dental findings share the word and nothing else.
GRANULOMAS = says(
    "granuloma", "granulomata", "granulomatous inflammation",
    but_not=("calcified granuloma", "granuloma annulare", "pyogenic granuloma", "periapical granuloma",
             "dental granuloma", "suture granuloma"),
)


# ── The pattern table ────────────────────────────────────────
#
# One entry per condition:
#   specialties        which departments might each see a piece
#   description        plain-English explanation for the reader
#   diagnostic_source  what the rule and the description were compared with
#   newer_edition      a newer edition that exists and was not compared (optional)
#   known_as           what a record calls the illness; a record that names it gets no alert
#   not_meant          longer names that hold one of those words and mean something else (optional)
#   findings           the parts of the rule: a name, the words a question uses for it, and how to find it
#   not_shown          parts the rule needs that are not findings of the person's (optional)
#   rule               which found parts are enough to ask
#   unless             a deciding test that stops the alert (optional)
#   question           what the reader can ask the doctor: a text with {found}, or a function of the found parts
#
# The name of the table is older than its content: it began as lists of three symptoms.

SYSTEMIC_DISEASE_TRIADS = {
    "Sarcoidosis": {
        "specialties": ["Pulmonology", "Ophthalmology", "Dermatology"],
        "description": (
            "An inflammatory disease that forms tiny clumps of cells (granulomas) "
            "in multiple organs — most commonly the lungs, skin, and eyes."
        ),
        "diagnostic_source": "Crouser et al., Diagnosis and Detection of Sarcoidosis (Am J Respir Crit Care Med 2020)",
        "known_as": ("sarcoidosis", "sarcoid"),
        "findings": {
            # Enlarged nodes, not the place alone ("hilar lymph nodes are normal"), and not one side only.
            "nodes": ("enlarged lymph nodes at both lung roots", says(
                "hilar lymphadenopathy", "hilar adenopathy", "enlarged hilar lymph node",
                "hilar lymph node enlargement", "bilateral hilar enlargement",
                but_not=("right hilar", "left hilar", "unilateral hilar"))),
            "granulomas": ("granulomas", GRANULOMAS),
            "uveitis": ("inflammation inside the eye (uveitis)", says("uveitis")),
            "nodosum": ("erythema nodosum", says("erythema nodosum")),
            "calcium": ("a high calcium", HIGH_CALCIUM),
            "ACE": ("a high ACE level", lab(ACE, "high")),
        },
        "rule": lambda f: "nodes" in f or ("granulomas" in f and len(f) > 1),
        "question": "My records name {found}. Could this be sarcoidosis, and what would confirm or rule it out?",
    },
    "Lupus (SLE)": {
        "specialties": ["Rheumatology", "Dermatology", "Nephrology"],
        "description": (
            "An autoimmune disease where the immune system attacks its own tissues, "
            "causing widespread inflammation in the joints, skin, kidneys, and other organs."
        ),
        "diagnostic_source": "2019 EULAR/ACR Classification Criteria for SLE (Ann Rheum Dis 2019;78:1151-1159)",
        "known_as": ("lupus", "sle"),
        "not_meant": ("lupus anticoagulant", "lupus pernio"),
        "findings": {
            "ANA": ("a positive ANA test", lab(ANA, "positive")),
            "rash": ("a butterfly rash on the face", says("butterfly rash", "malar rash")),
            "mouth_ulcers": ("mouth ulcers", says("mouth ulcer", "oral ulcer")),
            "swollen_joints": ("swollen joints", says("swollen joint", "joint swelling", "synovitis")),
            "fluid": ("fluid or inflammation around the lung or heart", says(
                "pleural effusion", "pericardial effusion", "pericarditis", "serositis")),
            "urine_protein": ("protein in the urine", says("proteinuria")),
            "low_complement": ("a low complement level", lab(COMPLEMENT, "low")),
            "dsDNA_or_Smith": ("anti-dsDNA or anti-Smith antibodies", lab(DSDNA_OR_SMITH, "positive")),
            "antiphospholipid": ("antiphospholipid antibodies", lab(ANTIPHOSPHOLIPID, "positive")),
        },
        # The source's own first condition is a positive ANA, so a negative one gives no alert.
        "rule": lambda f: "ANA" in f and len(f) >= 3,
        "question": lambda f: (
            f"My ANA test is positive, and my records name {f.rest('ANA')}. Should I be checked for lupus?"
        ),
    },
    "Hemochromatosis": {
        "specialties": ["Hepatology", "Endocrinology", "Cardiology", "Rheumatology"],
        "description": (
            "A genetic disorder causing the body to absorb too much iron "
            "from food, leading to organ toxicity over decades."
        ),
        "diagnostic_source": (
            "AASLD Practice Guidelines: Diagnosis and Management of Hemochromatosis (Hepatology 2011;54:328-343); "
            "EASL Clinical Practice Guidelines (J Hepatol 2022)"
        ),
        "known_as": ("hemochromatosis", "haemochromatosis"),
        "findings": {
            "saturation": ("a high transferrin saturation", lab(SATURATION, "high")),
            "ferritin": ("a high ferritin", lab(FERRITIN, "high")),
            "no_saturation_test": ("", never_measured(SATURATION, "transferrin saturation")),
            "liver": ("liver disease", says("liver disease", "cirrhosis", "hepatomegaly")),
            "bronze_skin": ("bronze skin", says("bronze skin")),
            "joints": ("joint pain", says("joint pain")),
        },
        "rule": lambda f: "saturation" in f or n(f, "ferritin", "no_saturation_test") == 2,
        "question": lambda f: (
            "My transferrin saturation is high. Should I be tested for hemochromatosis (iron overload)?"
            if "saturation" in f else
            "My ferritin is high. Has my transferrin saturation been measured?"
        ),
    },
    "Ehlers-Danlos Syndrome (EDS)": {
        "specialties": ["Rheumatology", "Cardiology", "Gastroenterology"],
        "description": (
            "A group of connective tissue disorders, many of which affect collagen, "
            "leading to fragile skin, unstable joints, and digestive issues."
        ),
        "diagnostic_source": (
            "2017 International Classification of EDS (Am J Med Genet Part C 2017;175C:8-26); "
            "Hypermobile Ehlers-Danlos Syndromes: Complex Phenotypes, Challenging Diagnoses, and Poorly "
            "Understood Causes (Dev Dyn 2021)"
        ),
        "known_as": ("ehlers danlos",),
        "findings": {
            "flexible": ("very flexible joints", says("joint hypermobility", "hypermobile", "hypermobility")),
            "stretchy_skin": ("stretchy skin", says("skin hyperextensibility", "hyperextensible skin")),
            "dislocations": ("joints that slip out of place", says("subluxation", "dislocation", but_not=(
                "lens subluxation", "lens dislocation", "subluxation of the lens", "dislocation of the lens"))),
            "bruising": ("easy bruising", says("easy bruising")),
            "pain": ("chronic pain", says("chronic pain")),
        },
        "rule": lambda f: "flexible" in f and len(f) >= 3,
        "question": (
            "My records name {found}. Could this be a connective tissue condition such as "
            "Ehlers-Danlos syndrome, and who could assess it?"
        ),
    },
    "Multiple Sclerosis (MS)": {
        "specialties": ["Neurology", "Ophthalmology", "Urology"],
        "description": (
            "A demyelinating disease where the immune system attacks the protective "
            "covering of nerves, causing communication problems between the brain and body."
        ),
        "diagnostic_source": (
            "2017 Revised McDonald Criteria for Diagnosis of MS (Lancet Neurol 2018;17:162-173); "
            "Clinical Presentation and Diagnosis of Multiple Sclerosis (Clin Med (Lond) 2020); "
            "NICE Guideline NG220: Multiple Sclerosis in Adults: Management (2022)"
        ),
        "newer_edition": "Diagnosis of Multiple Sclerosis: 2024 Revisions of the McDonald Criteria (Lancet Neurol 2025)",
        "known_as": ("multiple sclerosis",),
        "findings": {
            "optic_neuritis": ("optic neuritis", says("optic neuritis")),
            # The word also names illnesses of the nerves in arms and legs, which are no sign of this one.
            # "Periventricular lesions" alone is not asked for: past 60 they mostly come from small vessels.
            "scan": ("demyelinating lesions on a scan", says(
                "demyelinating", "demyelination",
                but_not=("demyelinating polyneuropathy", "demyelinating neuropathy",
                         "demyelinating polyradiculoneuropathy"))),
            "spinal_fluid": ("oligoclonal bands in the spinal fluid", either(
                says("oligoclonal band"), lab(OLIGOCLONAL_BANDS, "positive"))),
            "feeling": ("numbness or tingling", NUMBNESS),
            "weakness": ("muscle weakness", says("muscle weakness")),
        },
        "rule": lambda f: n(f, "optic_neuritis", "scan", "spinal_fluid") >= 1,
        "question": lambda f: (
            f"My records name {f.say('optic_neuritis', 'scan', 'spinal_fluid')}. "
            "Has multiple sclerosis been looked for, and what did that show?"
        ),
    },
    "Sjögren's Syndrome": {
        "specialties": ["Rheumatology", "Ophthalmology", "Dentistry", "Pulmonology"],
        "description": (
            "An autoimmune disease that attacks moisture-producing glands, causing persistent "
            "dryness of eyes and mouth — but can also affect joints, lungs, and kidneys."
        ),
        "diagnostic_source": (
            "2016 ACR/EULAR Classification Criteria for Primary Sjögren's Syndrome (Ann Rheum Dis 2017;76:9-16); "
            "British Society for Rheumatology Guideline on Management of Adult and Juvenile Onset Sjögren Disease "
            "(Rheumatology (Oxford) 2025)"
        ),
        "known_as": ("sjogren",),
        "findings": {
            "dry_eyes": ("dry eyes", says("dry eye")),
            "dry_mouth": ("a dry mouth", says("dry mouth", "xerostomia")),
            "SSA": ("a positive SSA (Ro) antibody test", lab(SSA, "positive")),
            "eye_damage": ("damage to the surface of the eye", says("keratoconjunctivitis sicca")),
            "glands": ("swollen salivary glands", says(
                "parotid swelling", "parotid enlargement", "parotid gland swelling", "parotid gland enlargement",
                "swollen salivary gland", "salivary gland swelling", "salivary gland enlargement")),
            "SSA_negative": ("", lab(SSA, "normal")),
            "SSA_unread": ("", lab(SSA, "unread")),
        },
        "not_shown": ("SSA_negative",),
        # Complaints alone only ask whether to test, and a negative test has answered that.
        "rule": lambda f: n(f, "dry_eyes", "dry_mouth") >= 1 and ("SSA" in f or (
            "SSA_negative" not in f and n(f, "dry_eyes", "dry_mouth") == 2 and n(f, "eye_damage", "glands") >= 1)),
        "question": lambda f: (
            f"I have {f.say('dry_eyes', 'dry_mouth')}, and my SSA (Ro) antibody test is positive. "
            "Could this be Sjögren's syndrome?"
            if "SSA" in f else
            f"My records name {f.say()}. " + (
                unread("SSA (Ro) antibody") if "SSA_unread" in f else "Should I be tested for Sjögren's syndrome?")
        ),
    },
    "Celiac Disease": {
        "specialties": ["Gastroenterology", "Dermatology", "Neurology", "Endocrinology"],
        "description": (
            "An immune reaction to eating gluten that damages the small intestine lining. "
            "Can cause neurological, skin, and nutritional problems far beyond the gut."
        ),
        "diagnostic_source": (
            "ACG Clinical Guideline: Diagnosis and Management of Celiac Disease "
            "(Am J Gastroenterol 2013;108:656-676); ESPGHAN Guidelines (J Pediatr Gastroenterol Nutr 2020)"
        ),
        "newer_edition": (
            "American College of Gastroenterology Guidelines Update: Diagnosis and Management of Celiac Disease "
            "(Am J Gastroenterol 2023)"
        ),
        "known_as": ("celiac disease", "coeliac disease", "celiac sprue"),
        "findings": {
            "antibodies": ("a positive celiac antibody test", lab(CELIAC_TEST, "positive")),
            "skin": ("dermatitis herpetiformis", says("dermatitis herpetiformis")),
            "diarrhea": ("diarrhea", says("chronic diarrhea", "diarrhea")),
            "fatty_stools": ("fatty stools", says("steatorrhea")),
            "weight_loss": ("weight loss", WEIGHT_LOSS),
            "iron": ("iron deficiency", says("iron deficiency")),
            "bloating": ("bloating", says("bloating")),
            "test_negative": ("", lab(CELIAC_TEST, "normal")),
            "test_unread": ("", lab(CELIAC_TEST, "unread")),
        },
        "not_shown": ("test_negative",),
        # Complaints alone only ask whether to test, and a test that came back negative has answered that.
        "rule": lambda f: "antibodies" in f or "skin" in f or (
            "test_negative" not in f and n(f, "diarrhea", "fatty_stools") >= 1
            and n(f, "weight_loss", "iron", "bloating") >= 1),
        "question": lambda f: (
            "My celiac antibody test is positive. What is the next step to confirm or rule out celiac disease?"
            if "antibodies" in f else
            "My records name dermatitis herpetiformis, a skin condition that goes with celiac disease" + (
                ", and a negative celiac antibody test. Is anything more needed to rule celiac disease out?"
                if "test_negative" in f else
                ". " + (unread("celiac antibody") if "test_unread" in f else "Have I been tested for celiac disease?"))
            if "skin" in f else
            f"I have {f.say('diarrhea', 'fatty_stools')} together with {f.say('weight_loss', 'iron', 'bloating')}. "
            + (unread("celiac antibody") if "test_unread" in f else "Should I be tested for celiac disease?")
        ),
    },
    "Mast Cell Activation Syndrome (MCAS)": {
        "specialties": ["Allergy/Immunology", "Gastroenterology", "Dermatology", "Cardiology"],
        "description": (
            "A condition where mast cells release too many chemical mediators, "
            "causing episodes of flushing, GI distress, cardiovascular symptoms, and allergic-type reactions."
        ),
        "diagnostic_source": (
            "Valent et al., Proposed Diagnostic Algorithm for MCAS (J Allergy Clin Immunol Pract 2019;7:1125-1133); "
            "Akin et al., Proposed Diagnostic Criteria for MCAS (J Allergy Clin Immunol 2010;126:1099-1104)"
        ),
        "known_as": ("mast cell activation", "mcas", "mastocytosis"),
        "findings": {
            "skin": ("flushing or hives", says("flushing", "hives", "urticaria", "angioedema")),
            "gut": ("diarrhea or belly cramps", says("diarrhea", "abdominal cramp")),
            "circulation": ("low blood pressure or fainting", says("hypotension", "fainting", "syncope")),
            "airways": ("wheezing", says("wheezing")),
            "mediator": ("a raised tryptase, histamine or prostaglandin", lab(MAST_CELL_MEDIATOR, "high")),
        },
        "rule": lambda f: "mediator" in f and len(f) >= 3,
        "question": "My records name {found}. Could mast cells be behind this, and how would that be checked?",
    },
    "POTS (Postural Orthostatic Tachycardia Syndrome)": {
        "specialties": ["Cardiology", "Neurology", "Gastroenterology"],
        "description": (
            "A dysautonomia condition where heart rate increases abnormally upon standing, "
            "causing dizziness, brain fog, and fatigue."
        ),
        "diagnostic_source": "Heart Rhythm Society Expert Consensus Statement on POTS (Heart Rhythm 2015;12:e41-e63)",
        "known_as": ("pots", "postural orthostatic tachycardia syndrome", "postural tachycardia syndrome"),
        "findings": {
            "dizzy_standing": ("dizziness on standing up", says(
                "dizziness on standing", "lightheadedness on standing", "lightheaded on standing",
                "orthostatic intolerance")),
            "racing_standing": ("a racing heart on standing up", says(
                "postural tachycardia", "racing heart on standing", "palpitations on standing",
                "heart rate rises on standing")),
        },
        "rule": lambda f: len(f) == 2,
        # The source's definition excludes a drop in blood pressure on standing.
        "unless": says("orthostatic hypotension", "postural hypotension"),
        "question": (
            "I get dizzy and my heart races when I stand up. Could my heart rate and blood pressure be "
            "measured lying down and then standing, to check for POTS?"
        ),
    },
    "Wilson's Disease": {
        "specialties": ["Hepatology", "Neurology", "Psychiatry", "Ophthalmology"],
        "description": (
            "A rare genetic disorder where copper accumulates in the liver, brain, and eyes "
            "— causing liver disease, neurological problems, and psychiatric symptoms."
        ),
        "diagnostic_source": (
            "EASL Clinical Practice Guidelines: Wilson's Disease (J Hepatol 2012;56:671-685); "
            "AASLD Practice Guidance on Wilson Disease (Hepatology 2023)"
        ),
        "newer_edition": "EASL-ERN Clinical Practice Guidelines on Wilson's Disease (J Hepatol 2025)",
        "known_as": ("wilson disease", "hepatolenticular degeneration"),
        "findings": {
            "eye_rings": ("copper rings in the eyes (Kayser-Fleischer rings)", says("kayser-fleischer")),
            "ceruloplasmin": ("a low ceruloplasmin", lab(CERULOPLASMIN, "low")),
            "urine_copper": ("a high copper level in urine", lab(COPPER_IN_URINE, "high")),
            # Liver disease that already has a cause is not counted.
            "liver": ("liver disease", unless_known(
                says("liver disease", "cirrhosis", "autoimmune hepatitis"),
                "hepatitis c", "hepatitis b", "fatty liver", "steatotic liver", "alcoholic", "alcohol related",
                "alcohol associated")),
            "movement": ("a tremor or another movement problem", says("tremor", "dysarthria", "parkinsonism")),
            "mood": ("depression or a change of personality", says("depression", "personality change", but_not=(
                "st depression", "st segment depression", "respiratory depression", "bone marrow depression"))),
        },
        "rule": lambda f: "eye_rings" in f or (
            n(f, "ceruloplasmin", "urine_copper") >= 1 and n(f, "liver", "movement", "mood") >= 1),
        "question": "My records name {found}. Have I been checked for Wilson's disease?",
    },
    "Addison's Disease": {
        "specialties": ["Endocrinology", "Dermatology", "Gastroenterology"],
        "description": (
            "Adrenal insufficiency — the adrenal glands don't produce enough cortisol and aldosterone, "
            "causing fatigue, weight loss, and darkening of the skin."
        ),
        "diagnostic_source": (
            "Endocrine Society Clinical Practice Guideline: Diagnosis and Treatment of Primary Adrenal "
            "Insufficiency (J Clin Endocrinol Metab 2016;101:364-389)"
        ),
        "known_as": ("addison", "adrenal insufficiency"),
        "findings": {
            "cortisol": ("a low cortisol", lab(CORTISOL, "low")),
            "ACTH": ("a high ACTH", lab(ACTH, "high")),
            "dark_skin": ("darkening skin", says("hyperpigmentation", but_not=(
                "post-inflammatory hyperpigmentation", "postinflammatory hyperpigmentation",
                "periorbital hyperpigmentation"))),
            "salt": ("salt craving", says("salt craving")),
            "sodium": ("a low sodium", either(lab(SODIUM, "low"), named(SODIUM, "low", "hyponatremia", "hyponatraemia"))),
            "potassium": ("a high potassium", either(lab(POTASSIUM, "high"), named(POTASSIUM, "high", "hyperkalemia", "hyperkalaemia"))),
            "low_pressure": ("low blood pressure", says("hypotension", "low blood pressure")),
            "weight_loss": ("weight loss", WEIGHT_LOSS),
            "cortisol_not_low": ("", lab(CORTISOL, "normal", "high")),
            "cortisol_unread": ("", lab(CORTISOL, "unread")),
        },
        "not_shown": ("cortisol_not_low",),
        # Complaints alone only ask whether to measure the cortisol, and one that is not low has answered that.
        "rule": lambda f: "cortisol" in f or (
            "ACTH" in f and n(f, "dark_skin", "salt", "sodium", "potassium", "low_pressure", "weight_loss") >= 1
        ) or (
            "cortisol_not_low" not in f and n(f, "dark_skin", "salt") >= 1
            and n(f, "sodium", "potassium", "low_pressure", "weight_loss") >= 1),
        "question": lambda f: (
            "My cortisol is low. Could my adrenal glands be underactive, and what test would show it?"
            if "cortisol" in f else
            f"My ACTH is high and my cortisol is not low, and my records name {f.rest('ACTH')}. "
            "What does the high ACTH mean?"
            if "cortisol_not_low" in f else
            f"My records name {f.say()}. " + (
                unread("cortisol") if "cortisol_unread" in f else
                "Should my cortisol be measured, to check whether my adrenal glands are underactive?")
        ),
    },
    "Cushing's Syndrome": {
        "specialties": ["Endocrinology", "Psychiatry", "Dermatology", "Orthopedics"],
        "description": (
            "Excess cortisol production causing weight gain in the face and trunk, skin changes, mood swings, "
            "and bone weakening. The first thing to check is steroid medicine, which is the most common cause."
        ),
        "diagnostic_source": (
            "Endocrine Society Clinical Practice Guideline: Treatment of Cushing's Syndrome "
            "(J Clin Endocrinol Metab 2015;100:2807-2831); "
            "Nieman et al., Diagnosis of Cushing's (J Clin Endocrinol Metab 2008;93:1526-1540)"
        ),
        "known_as": ("cushing",),
        "findings": {
            "urine": ("a high cortisol in urine", lab(CORTISOL_IN_URINE, "high")),
            "saliva": ("a high cortisol in saliva late at night", lab(CORTISOL_IN_SALIVA, "high")),
            "dexamethasone": ("a cortisol that stayed high after dexamethasone", lab(
                CORTISOL_AFTER_DEXAMETHASONE, "high")),
            "bruising": ("easy bruising", says("easy bruising")),
            "red_face": ("a red, full face", says("facial plethora", "moon face")),
            "thighs": ("weak upper arms or thighs", says("proximal muscle weakness", "proximal myopathy")),
            # Ordinary stretch marks ("striae") are common and are not the guideline's sign.
            "purple_marks": ("wide purple stretch marks", says(
                "purple striae", "violaceous striae", "purplish striae", "purple abdominal striae",
                "purple stretch mark")),
        },
        "rule": lambda f: n(f, "urine", "saliva", "dexamethasone") >= 1 or (
            n(f, "bruising", "red_face", "thighs", "purple_marks") >= 2),
        "question": (
            "My records name {found}. Could a steroid medicine (tablets, inhalers, creams or injections) "
            "explain this, and if not, what is the next step?"
        ),
    },
    "Fibromyalgia": {
        "specialties": ["Rheumatology", "Neurology", "Psychiatry", "Pain Medicine"],
        "description": (
            "A chronic condition causing widespread musculoskeletal pain, fatigue, sleep issues, "
            "and cognitive difficulties. No test shows it — diagnosis is clinical."
        ),
        "diagnostic_source": (
            "2016 Revisions to the 2010/2011 ACR Fibromyalgia Diagnostic Criteria "
            "(Semin Arthritis Rheum 2016;46:319-329); "
            "Wolfe et al., 2010 ACR Preliminary Criteria (Arthritis Care Res 2010;62:600-610)"
        ),
        "newer_edition": "AAPT Diagnostic Criteria for Fibromyalgia (J Pain 2019)",
        "known_as": ("fibromyalgia",),
        "findings": {
            "pain": ("widespread pain", says("widespread pain", "pain all over")),
            "tired": ("tiredness", TIREDNESS),
            "sleep": ("sleep that doesn't refresh", says(
                "unrefreshing sleep", "waking unrefreshed", "sleep disturbance")),
            "thinking": ("trouble thinking", TROUBLE_THINKING),
        },
        "rule": lambda f: "pain" in f and len(f) >= 3,
        "question": "I have {found}. Could this be fibromyalgia, and what else should be ruled out first?",
    },
    "Chronic Fatigue Syndrome (ME/CFS)": {
        "specialties": ["Rheumatology", "Neurology", "Infectious Disease", "Psychiatry"],
        "description": (
            "A complex, long-term illness causing extreme fatigue that worsens after "
            "physical or mental effort and doesn't improve with rest."
        ),
        "diagnostic_source": (
            "IOM (NAM) Report: Beyond Myalgic Encephalomyelitis/Chronic Fatigue Syndrome: Redefining an Illness "
            "(National Academies Press, 2015); Fukuda et al., CDC Criteria (Ann Intern Med 1994;121:953-959)"
        ),
        "newer_edition": (
            "NICE Guideline NG206: Myalgic Encephalomyelitis (or Encephalopathy)/Chronic Fatigue Syndrome: "
            "Diagnosis and Management (2021)"
        ),
        "known_as": ("chronic fatigue syndrome", "myalgic encephalomyelitis", "me cfs"),
        "findings": {
            "tired": ("long-lasting tiredness", TIREDNESS),
            "after_effort": ("feeling worse after effort", says("post-exertional malaise", "postexertional malaise")),
            "sleep": ("sleep that doesn't refresh", says("unrefreshing sleep", "waking unrefreshed")),
            "thinking": ("trouble thinking", TROUBLE_THINKING),
            "upright": ("trouble being upright", says("orthostatic intolerance")),
        },
        "rule": lambda f: n(f, "tired", "after_effort", "sleep") == 3 and n(f, "thinking", "upright") >= 1,
        "question": (
            "My records name {found}. Could this be ME/CFS (chronic fatigue syndrome), and what else should be "
            "ruled out first?"
        ),
    },
    "Antiphospholipid Syndrome (APS)": {
        "specialties": ["Rheumatology", "Hematology", "Vascular Medicine", "Obstetrics/Gynecology", "Neurology"],
        "description": (
            "An autoimmune disorder where the immune system mistakenly produces antibodies that make blood "
            "too sticky, leading to clots in veins and arteries and to pregnancy losses."
        ),
        "diagnostic_source": (
            "2023 ACR/EULAR Antiphospholipid Syndrome Classification Criteria "
            "(Ann Rheum Dis 2023;82:1258-1270); supersedes 2006 Revised Sapporo Criteria"
        ),
        "known_as": ("antiphospholipid syndrome", "antiphospholipid antibody syndrome"),
        "findings": {
            "antibody": ("a positive antiphospholipid antibody test", lab(ANTIPHOSPHOLIPID, "positive")),
            "clot": ("a blood clot", says(
                "deep vein thrombosis", "deep venous thrombosis", "dvt", "dvts", "pulmonary embolism",
                "pulmonary embolus", "pulmonary emboli", "venous thromboembolism")),
            "stroke": ("a stroke", says(
                "stroke", "cerebrovascular accident", but_not=("stroke volume", "heat stroke"))),
            "pregnancy_losses": ("repeated pregnancy losses", says(
                "recurrent miscarriage", "recurrent pregnancy loss", "multiple miscarriages",
                "repeated miscarriages")),
            "platelets": ("low platelets", either(named(PLATELETS, "low", "thrombocytopenia"), lab(PLATELETS, "low"))),
        },
        "rule": lambda f: "antibody" in f and len(f) > 1,
        "question": lambda f: (
            f"My antiphospholipid antibody test is positive, and my records name {f.rest('antibody')}. "
            "Could this be antiphospholipid syndrome, and what would confirm it?"
        ),
    },
    "Behçet's Disease": {
        "specialties": ["Rheumatology", "Ophthalmology", "Dermatology", "Gastroenterology"],
        "description": (
            "A rare disorder causing blood vessel inflammation throughout the body, "
            "presenting as recurrent mouth sores, genital sores, eye inflammation, and skin problems."
        ),
        "diagnostic_source": (
            "International Criteria for Behçet's Disease (ICBD) (J Eur Acad Dermatol Venereol 2014;28:338-347); "
            "ISG Criteria for Behçet's (Lancet 1990;335:1078-1080); "
            "Behçet's Disease, Pathogenesis, Clinical Features, and Treatment Approaches: A Comprehensive Review "
            "(Medicina (Kaunas) 2024)"
        ),
        "known_as": ("behcet",),
        "findings": {
            "eyes": ("inflammation inside the eye (uveitis)", says("uveitis")),
            "mouth": ("mouth ulcers", says("oral ulcer", "mouth ulcer")),
            "genital": ("genital ulcers", says("genital ulcer")),
            "skin": ("erythema nodosum", says("erythema nodosum")),
            "vessels": ("inflamed blood vessels", says("vasculitis")),
            # The word alone names the test, whatever it showed.
            "pathergy": ("a positive skin prick (pathergy) test", says(
                "positive pathergy", "pathergy positive", "pathergy test positive", "pathergy reaction",
                "pathergy phenomenon")),
        },
        # The published scale: eyes, mouth and genital ulcers 2 points each, the others 1; 4 points or more.
        "rule": lambda f: 2 * n(f, "eyes", "mouth", "genital") + n(f, "skin", "vessels", "pathergy") >= 4,
        "question": (
            "My records name {found}. Could these belong together, as in Behçet's disease, and who could "
            "assess that?"
        ),
    },
    "Amyloidosis": {
        "specialties": ["Hematology", "Cardiology", "Nephrology", "Neurology"],
        "description": (
            "A group of diseases where abnormal proteins (amyloid) build up in organs, "
            "affecting the heart, kidneys, nerves, and digestive system."
        ),
        "diagnostic_source": (
            "NCCN Guidelines for Systemic Light Chain Amyloidosis; "
            "Gillmore et al., Nonbiopsy Diagnosis of Cardiac Transthyretin Amyloidosis "
            "(Circulation 2016;133:2404-2412); "
            "Immunoglobulin Light Chain Amyloidosis Diagnosis and Treatment Algorithm 2021 (Blood Cancer J 2021); "
            "American Society of Hematology 2026 Guidelines on Diagnosis of Light Chain Amyloidosis (Blood Adv 2026)"
        ),
        "known_as": ("amyloidosis",),
        "findings": {
            "light_chains": ("abnormal light chains or a monoclonal protein", either(
                lab(LIGHT_CHAINS, "high"), lab(LIGHT_CHAIN_RATIO, "abnormal"),
                says("monoclonal protein", "monoclonal gammopathy", "mgus"))),
            # Heart muscle that is stiff or thick. A heart weakened by something already named is another matter.
            "heart": ("heart muscle disease", says(
                "cardiomyopathy", "heart failure with preserved ejection fraction", "hfpef",
                but_not=("ischemic cardiomyopathy", "ischaemic cardiomyopathy", "dilated cardiomyopathy",
                         "alcoholic cardiomyopathy", "takotsubo cardiomyopathy", "stress cardiomyopathy",
                         "stress induced cardiomyopathy", "peripartum cardiomyopathy",
                         "tachycardia induced cardiomyopathy", "chemotherapy induced cardiomyopathy"))),
            "kidney": ("nephrotic syndrome", says("nephrotic", "nephrotic range proteinuria")),
            # Diabetes is by far the commoner cause of nerve damage.
            "nerves": ("nerve damage", unless_known(says("neuropathy"), "diabetic", "diabetes")),
            "liver": ("an enlarged liver", says("hepatomegaly")),
            "tongue": ("an enlarged tongue", says("macroglossia")),
            "eye_bruises": ("bruising around the eyes", says("periorbital purpura", "bruising around the eyes")),
            "carpal": ("carpal tunnel syndrome", says("carpal tunnel")),
        },
        "rule": lambda f: n(f, "tongue", "eye_bruises") >= 1 or (
            "light_chains" in f and n(f, "heart", "kidney", "nerves", "liver") >= 1) or (
            n(f, "heart", "carpal") == 2),
        "question": "My records name {found}. Could amyloidosis be behind this, and what test would show it?",
    },
    "Thyroid Eye Disease (Graves')": {
        "specialties": ["Endocrinology", "Ophthalmology", "Cardiology"],
        "description": (
            "An autoimmune thyroid condition that also attacks eye muscles and tissue, "
            "causing bulging eyes and vision changes alongside hyperthyroid symptoms."
        ),
        "diagnostic_source": (
            "ATA Guidelines for Hyperthyroidism and Thyrotoxicosis (Thyroid 2016;26:1343-1421); "
            "ETA/EUGOGO Guidelines for the Management of Graves' Orbitopathy (Eur Thyroid J 2016;5:9-26); "
            "Hyperthyroidism (Lancet 2016)"
        ),
        "newer_edition": (
            "The 2021 European Group on Graves' Orbitopathy (EUGOGO) Clinical Practice Guidelines for the "
            "Medical Management of Graves' Orbitopathy (Eur J Endocrinol 2021)"
        ),
        "known_as": (
            "thyroid eye disease", "graves ophthalmopathy", "graves orbitopathy", "thyroid orbitopathy",
            "thyroid associated ophthalmopathy",
        ),
        "findings": {
            "bulging": ("bulging eyes", says("exophthalmos", "proptosis", "bulging eye", "eye bulging")),
            "double_vision": ("double vision", says("double vision", "diplopia")),
            "overactive": ("an overactive thyroid", either(lab(TSH, "low"), says("graves", "hyperthyroidism"))),
            "antibodies": ("a positive thyroid receptor antibody test", lab(THYROID_RECEPTOR_ANTIBODY, "positive")),
        },
        "rule": lambda f: n(f, "bulging", "double_vision") >= 1 and n(f, "overactive", "antibodies") >= 1,
        "question": (
            "My records name {found}. Could this be thyroid eye disease, and should an eye specialist see me?"
        ),
    },
    "Inflammatory Bowel Disease (IBD)": {
        "specialties": ["Gastroenterology", "Rheumatology", "Dermatology", "Ophthalmology"],
        "description": (
            "Chronic inflammation of the digestive tract that can also cause joint pain, "
            "skin problems, and eye inflammation — symptoms that span multiple specialties."
        ),
        "diagnostic_source": (
            "ACG Clinical Guidelines: Ulcerative Colitis (Am J Gastroenterol 2019;114:384-413); "
            "ACG Clinical Guidelines: Management of Crohn's Disease (Am J Gastroenterol 2018;113:481-517)"
        ),
        "newer_edition": (
            "ACG Clinical Guideline Update: Ulcerative Colitis in Adults (Am J Gastroenterol 2025); "
            "ACG Clinical Guideline: Management of Crohn's Disease in Adults (Am J Gastroenterol 2025)"
        ),
        "known_as": ("crohn", "ulcerative colitis", "inflammatory bowel disease", "ibd"),
        "findings": {
            "bloody": ("bloody diarrhea", says("bloody diarrhea")),
            "fistula": ("a fistula near the anus", says("perianal fistula")),
            "calprotectin": ("a high calprotectin", lab(CALPROTECTIN, "high")),
            "diarrhea": ("diarrhea", says("diarrhea")),
            "belly": ("belly pain", says("abdominal pain")),
            "weight_loss": ("weight loss", WEIGHT_LOSS),
        },
        "rule": lambda f: n(f, "bloody", "fistula") >= 1 or ("calprotectin" in f and len(f) > 1),
        "question": (
            "My records name {found}. Has inflammatory bowel disease (Crohn's disease or ulcerative colitis) "
            "been looked for?"
        ),
    },
    "Systemic Vasculitis": {
        "specialties": ["Rheumatology", "Pulmonology", "Nephrology", "Neurology"],
        "description": (
            "A group of disorders where blood vessel inflammation causes organ damage across the lungs, "
            "kidneys, skin, and nerves — each piece often seen by a different specialist."
        ),
        "diagnostic_source": (
            "2022 ACR/EULAR Classification Criteria for ANCA-Associated Vasculitis: EGPA, GPA, and MPA "
            "(Ann Rheum Dis 2022;81:309-314, 315-320, 321-326); "
            "Revised Chapel Hill Consensus Conference Nomenclature (Arthritis Rheum 2013;65:1-11); "
            "ANCA-Associated Vasculitis: Overview and Practical Issues of Diagnosis and Therapy from a European "
            "Perspective (Porto Biomed J 2023); "
            "The 2025 British Society for Rheumatology Management Recommendations for ANCA-Associated Vasculitis "
            "(Rheumatology (Oxford) 2025)"
        ),
        "known_as": ("vasculitis", "polyangiitis", "polyarteritis nodosa", "giant cell arteritis", "takayasu"),
        "findings": {
            "ANCA": ("a positive ANCA test", lab(ANCA, "positive")),
            # Purpura from too few platelets or from thin, sun-damaged skin is no sign of inflamed vessels.
            "purpura": ("purple spots on the skin (purpura)", says("purpura", but_not=(
                "thrombocytopenic purpura", "senile purpura", "actinic purpura", "solar purpura",
                "periorbital purpura"))),
            "kidney": ("kidney inflammation (glomerulonephritis)", says("glomerulonephritis")),
            "lungs": ("coughing up blood", says("hemoptysis", "haemoptysis", "coughing up blood")),
            "skin": ("skin ulcers", says("skin ulcer")),
            "nerves": ("several single nerves failing (mononeuritis multiplex)", says("mononeuritis multiplex")),
        },
        "rule": lambda f: ("ANCA" in f and len(f) > 1) or n(f, "purpura", "kidney") == 2,
        "question": (
            "My records name {found}. Could this be an inflammation of the blood vessels (vasculitis), and who "
            "should assess it?"
        ),
    },
    "Hyperparathyroidism": {
        "specialties": ["Endocrinology", "Nephrology", "Orthopedics", "Gastroenterology"],
        "description": (
            "Overactive parathyroid glands cause high calcium levels — the classic \"bones, stones, groans, "
            "and moans\" presentation spans orthopedics, urology, GI, and psychiatry. That picture is rare "
            "today: in the US and Western Europe more than 80% of people have no bone or kidney illness, "
            "and a routine calcium test finds it."
        ),
        "diagnostic_source": (
            "Fourth International Workshop on Asymptomatic Primary Hyperparathyroidism "
            "(J Clin Endocrinol Metab 2014;99:3580-3594); "
            "AAES Guidelines for Definitive Management of Primary Hyperparathyroidism (JAMA Surg 2016;151:959-968); "
            "Primary Hyperparathyroidism (Nat Rev Endocrinol 2018)"
        ),
        "newer_edition": (
            "Evaluation and Management of Primary Hyperparathyroidism: Summary Statement and Guidelines from "
            "the Fifth International Workshop (J Bone Miner Res 2022)"
        ),
        "known_as": ("hyperparathyroidism",),
        "findings": {
            "calcium": ("a high calcium", HIGH_CALCIUM),
            # With a high calcium, healthy glands switch the hormone off: one that is not low is the finding,
            # and a low one gives no alert.
            "PTH": ("a parathyroid hormone that is not low", lab(PTH, "high", "normal")),
            "PTH_unread": ("", lab(PTH, "unread")),
            "no_PTH_test": ("", never_measured(PTH, "parathyroid hormone")),
            "stones": ("kidney stones", says(
                "kidney stone", "nephrolithiasis", "renal stone", "renal calculus", "renal calculi")),
            "bones": ("osteoporosis", says("osteoporosis")),
        },
        "rule": lambda f: "calcium" in f and n(f, "PTH", "PTH_unread", "no_PTH_test") >= 1,
        "question": lambda f: (
            "My calcium is high and my parathyroid hormone is not low. Could my parathyroid glands be overactive?"
            if "PTH" in f else
            "My calcium is high. " + (
                unread("parathyroid hormone") if "PTH_unread" in f else "Has my parathyroid hormone been measured?")
        ),
    },
    "Systemic Sclerosis (Scleroderma)": {
        "specialties": ["Rheumatology", "Pulmonology", "Gastroenterology", "Cardiology"],
        "description": (
            "An autoimmune connective tissue disease causing skin hardening and internal organ fibrosis "
            "— the lungs, GI tract, and heart can all be affected."
        ),
        "diagnostic_source": (
            "2013 ACR/EULAR Classification Criteria for Systemic Sclerosis (Ann Rheum Dis 2013;72:1747-1755)"
        ),
        "known_as": ("scleroderma", "systemic sclerosis", "crest syndrome"),
        "findings": {
            # Of the fingers, as the criteria say. A mammogram report uses "skin thickening" too.
            "thick_skin": ("thickened skin of the fingers", says(
                "skin thickening of the fingers", "skin thickening of both hands", "skin thickening of the hands",
                "thickened skin of the fingers", "thickened skin of both hands", "thickened skin of the hands",
                "thickening of the skin of the fingers", "finger skin thickening")),
            "raynaud": ("fingers that turn white or blue in the cold (Raynaud's)", says("raynaud")),
            "fingers": ("tight skin on the fingers", says("sclerodactyly")),
            "sores": ("sores on the fingertips", says("digital ulcer")),
            "antibodies": ("a centromere or Scl-70 antibody", lab(SCLERODERMA_ANTIBODY, "positive")),
            "lungs": ("scarring of the lungs", LUNG_SCARRING),
            "lung_arteries": ("high pressure in the lung arteries", says("pulmonary arterial hypertension")),
        },
        "rule": lambda f: "thick_skin" in f or ("raynaud" in f and len(f) > 1),
        "question": (
            "My records name {found}. Could this be systemic sclerosis (scleroderma), and should a "
            "rheumatologist assess it?"
        ),
    },

    # ── Nutrition-Related ────────────────────────────────────

    "Vitamin B12 Deficiency": {
        "specialties": ["Nutrition", "Neurology", "Hematology", "Psychiatry"],
        "description": (
            "Low vitamin B12 can damage nerves and affect thinking, mood, and blood cell production."
        ),
        "diagnostic_source": (
            "NICE Guideline NG239: Vitamin B12 Deficiency in Over 16s: Diagnosis and Management (2024); "
            "Langan RC, Goodbred AJ, Vitamin B12 Deficiency: Recognition and Management "
            "(Am Fam Physician 2017;96:384-389); BMJ Best Practice: Vitamin B12 Deficiency"
        ),
        "known_as": ("vitamin b12 deficiency", "b12 deficiency", "cobalamin deficiency", "pernicious anemia"),
        "findings": {
            "low_B12": ("a low vitamin B12", lab(B12, "low")),
            "MMA": ("a high methylmalonic acid", lab(METHYLMALONIC_ACID, "high")),
            "feeling": ("numbness or tingling", NUMBNESS),
            "tongue": ("a sore, red tongue", says("glossitis")),
            "balance": ("trouble with balance", says("balance problem", "gait ataxia")),
            "memory": ("memory loss", says("memory loss")),
            "tired": ("tiredness", TIREDNESS),
            "anemia": ("anemia", ANEMIA),
            "big_cells": ("large red blood cells", lab(MCV, "high")),
            # The medicines and conditions the NICE guideline names: metformin, acid blockers of both
            # kinds, a few others, stomach surgery and illnesses of the stomach or gut lining.
            "risk": ("a medicine or condition that can lower vitamin B12", either(
                takes("metformin", "omeprazole", "pantoprazole", "esomeprazole", "lansoprazole", "rabeprazole",
                      "dexlansoprazole", "famotidine", "ranitidine", "cimetidine", "nizatidine", "pregabalin",
                      "topiramate", "colchicine", "phenobarbital", "primidone"),
                says("celiac disease", "coeliac disease", "gastric bypass", "gastrectomy", "bariatric surgery",
                     "atrophic gastritis"))),
            "test_not_low": ("", lab(B12, "normal", "high")),
            "test_unread": ("", lab(B12, "unread")),
        },
        "not_shown": ("test_not_low",),
        # A sign together with a known risk only asks whether to test, and a result that is not low has answered that.
        "rule": lambda f: n(f, "low_B12", "MMA") >= 1 or (
            "risk" in f and "test_not_low" not in f
            and n(f, "feeling", "tongue", "balance", "memory", "tired", "anemia", "big_cells") >= 1),
        "question": lambda f: (
            "My vitamin B12 is low. What could be the cause, and what should we do about it?"
            if "low_B12" in f else
            "My methylmalonic acid is high, which can mean too little vitamin B12. Should that be checked?"
            if "MMA" in f else
            f"My records name {f.rest('risk')}, together with a medicine or condition that can lower "
            "vitamin B12. " + (unread("vitamin B12") if "test_unread" in f else "Has my vitamin B12 been measured?")
        ),
    },
    "Iron Deficiency": {
        "specialties": ["Nutrition", "Hematology", "Gastroenterology", "Cardiology"],
        "description": (
            "Iron deficiency causes anemia and fatigue, but also heart symptoms like "
            "palpitations and breathlessness. It often signals hidden GI blood loss — "
            "connecting blood work to digestive health."
        ),
        "diagnostic_source": (
            "British Society of Gastroenterology Guidelines for the Management of Iron Deficiency Anaemia in "
            "Adults (Gut 2021); Camaschella C, Iron-Deficiency Anemia (NEJM 2015;372:1832-1843)"
        ),
        # A recorded iron deficiency is itself the finding: the question is whether its cause was found.
        "findings": {
            "ferritin": ("a low ferritin", lab(FERRITIN, "low")),
            "saturation": ("a low transferrin saturation", lab(SATURATION, "low")),
            "diagnosed": ("iron deficiency", says("iron deficiency")),
            "anemia": ("anemia", ANEMIA),
            "small_cells": ("small red blood cells", either(lab(MCV, "low"), named(MCV, "low", "microcytic"))),
            "no_ferritin_test": ("", never_measured(FERRITIN, "ferritin")),
        },
        "rule": lambda f: n(f, "ferritin", "saturation", "diagnosed") >= 1 or (
            n(f, "anemia", "small_cells", "no_ferritin_test") == 3),
        "question": lambda f: (
            "My ferritin is low, which means too little iron. Has the cause been looked for?"
            if "ferritin" in f else
            "My transferrin saturation is low, which can mean too little iron. Has the cause been looked for?"
            if "saturation" in f else
            "My records name iron deficiency. Has the cause been found?"
            if "diagnosed" in f else
            "I have anemia with small red blood cells. Has my ferritin been measured?"
        ),
    },
    "Vitamin D Deficiency": {
        "specialties": ["Nutrition", "Endocrinology", "Rheumatology", "Psychiatry"],
        "description": "Vitamin D deficiency weakens bones and muscles. It can mimic fibromyalgia.",
        "diagnostic_source": (
            "Endocrine Society Clinical Practice Guideline: Vitamin D Deficiency "
            "(J Clin Endocrinol Metab 2011;96:1911-1930)"
        ),
        "known_as": ("vitamin d deficiency", "vitamin d insufficiency", "hypovitaminosis d"),
        # By the lab's own limit: the source of the limit is the lab, not this table.
        "findings": {"low": ("a low vitamin D", lab(VITAMIN_D, "low"))},
        "rule": lambda f: "low" in f,
        "question": "My vitamin D is low. Do I need treatment, and when should it be measured again?",
    },
    "Obstructive Sleep Apnea": {
        "specialties": ["Sleep Medicine", "Cardiology", "Neurology", "Endocrinology"],
        "description": (
            "Sleep apnea doesn't just cause snoring — it is linked with high blood pressure, heart rhythm "
            "problems and insulin resistance, and may raise the risk of cognitive decline. Each specialist "
            "sees their piece; behind them are disrupted sleep and low oxygen at night."
        ),
        "diagnostic_source": (
            "AASM Clinical Practice Guideline for Diagnostic Testing for OSA (J Clin Sleep Med 2017;13:479-504); "
            "AHA Scientific Statement on Sleep Apnea and CV Disease (Circulation 2021;144:e56-e67)"
        ),
        "known_as": ("sleep apnea", "sleep apnoea", "osa"),
        "findings": {
            "sleepy": ("sleepiness in the daytime", says("daytime sleepiness", "excessive sleepiness")),
            "snoring": ("loud snoring", says("snoring")),
            "pauses": ("pauses in breathing at night", says(
                "witnessed apnea", "gasping at night", "stops breathing", "pauses in breathing",
                "breathing pauses")),
            # High pressure in the lungs, the liver's veins, the eye or the skull is another matter.
            "pressure": ("high blood pressure", says("hypertension", "high blood pressure", but_not=(
                "pulmonary hypertension", "pulmonary arterial hypertension", "portal hypertension",
                "ocular hypertension", "intracranial hypertension"))),
        },
        "rule": lambda f: "sleepy" in f and len(f) >= 3,
        "question": lambda f: (
            f"I am sleepy in the daytime, and my records name {f.rest('sleepy')}. "
            "Should I have a sleep study to check for sleep apnea?"
        ),
    },
    "Paraneoplastic Syndrome": {
        "specialties": ["Oncology", "Neurology", "Endocrinology", "Dermatology"],
        "description": (
            "Sometimes a cancer causes symptoms far from the tumor itself — nerve damage, skin changes, or "
            "hormone imbalances. The nerve damage comes from the immune system's response to the tumor, and "
            "hormone imbalances come from hormones the tumor itself makes. These clues from different "
            "specialists are, seen together, a reason to ask whether a cancer should be looked for."
        ),
        "diagnostic_source": (
            "Graus F et al., Updated Diagnostic Criteria for Paraneoplastic Neurologic Syndromes "
            "(Neurol Neuroimmunol Neuroinflamm 2021;8:e1014)"
        ),
        "known_as": ("paraneoplastic",),
        "findings": {
            "antibody": ("a positive anti-Hu, anti-Yo or amphiphysin antibody", lab(NEURONAL_ANTIBODY, "positive")),
            "fast_ataxia": ("a loss of balance that got worse quickly", says(
                "rapidly progressive cerebellar", "subacute cerebellar degeneration")),
            "lambert_eaton": ("Lambert-Eaton syndrome", says("lambert-eaton")),
        },
        "rule": lambda f: len(f) >= 1,
        "question": (
            "My records name {found}. What could be the underlying cause, and what further checks does "
            "this call for?"
        ),
    },
    "Marfan Syndrome": {
        "specialties": ["Genetics", "Cardiology", "Ophthalmology", "Orthopedics"],
        "description": (
            "A genetic connective tissue disorder affecting the heart, eyes, and skeleton. "
            "An eye doctor notices a shifted lens, a cardiologist finds an enlarged aorta, "
            "and an orthopedist sees unusual height — seen together, they are a reason to ask about Marfan syndrome."
        ),
        "diagnostic_source": (
            "Revised Ghent Nosology for Marfan Syndrome (J Med Genet 2010;47:476-485); "
            "2022 ACC/AHA Guideline for the Diagnosis and Management of Aortic Disease"
        ),
        "known_as": ("marfan",),
        "findings": {
            "lens": ("a shifted eye lens", says(
                "ectopia lentis", "lens subluxation", "lens dislocation", "dislocated lens", "subluxed lens")),
            "aorta": ("a widened aortic root", says(
                "aortic root dilation", "aortic root dilatation", "aortic root aneurysm", "aortic root enlargement",
                "dilated aortic root", "enlarged aortic root")),
            "gene": ("an FBN1 gene variant", says("fbn1")),
            "wrist_thumb": ("long, slender fingers", says("arachnodactyly")),
            "chest": ("a sunken chest", says("pectus excavatum")),
            "spine": ("a curved spine (scoliosis)", says("scoliosis")),
            "lung": ("a collapsed lung", says("spontaneous pneumothorax")),
            "dura": ("dural ectasia", says("dural ectasia")),
            "valve": ("mitral valve prolapse", says("mitral valve prolapse")),
        },
        # The published rule: lens and aorta; the gene with either; or the aorta with 7 points for other signs.
        "rule": lambda f: n(f, "lens", "aorta") == 2 or ("gene" in f and n(f, "lens", "aorta") >= 1) or (
            "aorta" in f
            and 3 * n(f, "wrist_thumb") + 2 * n(f, "lung", "dura") + n(f, "chest", "spine", "valve") >= 7),
        "question": (
            "My records name {found}. Could this be Marfan syndrome, and should a geneticist or cardiologist "
            "assess it?"
        ),
    },
    "Lead Toxicity": {
        "specialties": ["Toxicology", "Neurology", "Hematology", "Nephrology"],
        "description": (
            "Lead exposure causes damage to the brain, nerves, kidneys, and blood. "
            "Symptoms include belly pain, tingling hands, memory problems, and anemia."
        ),
        "diagnostic_source": (
            "CDC/ATSDR Toxicological Profile for Lead (2020); "
            "Hauptman M et al., An Update on Childhood Lead Poisoning (Clin Ped Emerg Med 2017;18:181-192)"
        ),
        "known_as": ("lead poisoning", "lead toxicity", "plumbism"),
        "findings": {"blood_lead": ("a high blood lead level", lab(LEAD, "high"))},
        "rule": lambda f: "blood_lead" in f,
        "question": "My blood lead level is high. Where could the lead come from, and what should happen next?",
    },
    "Lyme Disease": {
        "specialties": ["Infectious Disease", "Neurology", "Rheumatology", "Cardiology"],
        "description": (
            "A tick-borne infection that can affect the joints, nervous system, and heart. "
            "A rheumatologist sees arthritis, a neurologist sees facial palsy, "
            "and a cardiologist sees heart block — but it's all one infection."
        ),
        "diagnostic_source": (
            "IDSA/AAN/ACR 2020 Guidelines for Prevention, Diagnosis, and Treatment of Lyme Disease "
            "(Clin Infect Dis 2021;72:e1-e48)"
        ),
        "known_as": ("lyme disease", "lyme borreliosis", "neuroborreliosis"),
        "findings": {
            "rash": ("the ring-shaped rash of Lyme disease (erythema migrans)", says(
                "erythema migrans", "bull's eye rash", "bullseye rash")),
            "test": ("a positive Lyme test", lab(LYME, "positive")),
            "face": ("a drooping face (facial palsy)", says("facial palsy", "bell's palsy")),
            "meningitis": ("meningitis", says("meningitis")),
            "heart": ("heart block", says("heart block")),
            "knee": ("a swollen knee", says("swollen knee", "knee effusion")),
            "nerve_root": ("nerve root pain", says("radiculopathy")),
        },
        # A positive test alone stays positive for years after a cured infection.
        "rule": lambda f: "rash" in f or ("test" in f and len(f) > 1),
        "question": lambda f: (
            "My records name the ring-shaped rash of Lyme disease (erythema migrans). "
            "Have I been treated for Lyme disease?"
            if "rash" in f else
            f"My Lyme test is positive, and my records name {f.rest('test')}. Could Lyme disease be the cause?"
        ),
    },
    "Hypothyroidism": {
        "specialties": ["Endocrinology", "Psychiatry", "Cardiology", "Dermatology"],
        "description": (
            "An underactive thyroid slows everything down — metabolism, heart rate, mood, and skin renewal."
        ),
        "diagnostic_source": (
            "ATA Guidelines for Treatment of Hypothyroidism (Thyroid 2014;24:1670-1751); "
            "Garber JR et al., Clinical Practice Guidelines for Hypothyroidism in Adults "
            "(Endocr Pract 2012;18:988-1028); Hypothyroidism (Lancet 2017)"
        ),
        "known_as": ("hypothyroidism", "hypothyroid", "underactive thyroid"),
        # No single complaint identifies the illness, so only the test opens the question.
        "findings": {"TSH": ("a high TSH", lab(TSH, "high"))},
        "rule": lambda f: "TSH" in f,
        "question": "My TSH is high. Could my thyroid be underactive?",
    },
    "Pheochromocytoma": {
        "specialties": ["Endocrinology", "Cardiology", "Psychiatry", "Genetics"],
        "description": (
            "A rare tumor of the adrenal gland that releases bursts of adrenaline, "
            "causing sudden high blood pressure, racing heart, and panic."
        ),
        "diagnostic_source": (
            "Endocrine Society Clinical Practice Guideline: Pheochromocytoma and Paraganglioma "
            "(J Clin Endocrinol Metab 2014;99:1915-1942); "
            "Genetics, Diagnosis, Management and Future Directions of Research of Phaeochromocytoma and "
            "Paraganglioma: A Position Statement and Consensus of the Working Group on Endocrine Hypertension "
            "of the European Society of Hypertension (J Hypertens 2020)"
        ),
        "known_as": ("pheochromocytoma", "phaeochromocytoma", "paraganglioma"),
        "findings": {"metanephrines": ("high metanephrines", lab(METANEPHRINES, "high"))},
        "rule": lambda f: "metanephrines" in f,
        "question": "My metanephrines are high. What could be the cause, and what is the next test?",
    },
    "Dermatomyositis": {
        "specialties": ["Dermatology", "Rheumatology", "Oncology", "Pulmonology"],
        "description": (
            "An inflammatory disease causing characteristic skin rashes and muscle weakness. "
            "It can also affect the lungs and — critically — is associated with hidden cancers, "
            "especially in adults over 40."
        ),
        "diagnostic_source": (
            "2017 EULAR/ACR Classification Criteria for Idiopathic Inflammatory Myopathies "
            "(Ann Rheum Dis 2017;76:1955-1964); "
            "An Update on Dermatomyositis and Related Inflammatory Myopathies: Cutaneous Clues, Skeletal Muscle "
            "Involvement, and Advances in Pathogenesis and Treatment (Muscles 2025)"
        ),
        "known_as": ("dermatomyositis",),
        "findings": {
            "eyelid_rash": ("a purple rash on the eyelids", says("heliotrope rash", "heliotrope")),
            "knuckle_bumps": ("bumps on the knuckles (Gottron's papules)", says("gottron")),
            "weakness": ("weak upper arms or thighs", says("proximal muscle weakness")),
            "CK": ("a raised CK or aldolase", lab(CK, "high")),
            "antibody": ("a myositis antibody", lab(MYOSITIS_ANTIBODY, "positive")),
            "swallowing": ("trouble swallowing", says("dysphagia", "trouble swallowing", "difficulty swallowing")),
            "lungs": ("scarring of the lungs", LUNG_SCARRING),
        },
        "rule": lambda f: n(f, "eyelid_rash", "knuckle_bumps") >= 1 and len(f) >= 2,
        "question": "My records name {found}. Could this be dermatomyositis, and who should assess it?",
    },
    "Granulomatosis with Polyangiitis (Wegener's)": {
        "specialties": ["ENT", "Pulmonology", "Nephrology", "Rheumatology"],
        "description": (
            "A vasculitis that often affects the nose and sinuses, the lungs and the kidneys. "
            "An ENT doctor, a pulmonologist, and a nephrologist may each see their own piece "
            "of a single blood vessel disease."
        ),
        "diagnostic_source": (
            "2022 ACR/EULAR Classification Criteria for GPA (Ann Rheum Dis 2022;81:315-320); "
            "Revised Chapel Hill Nomenclature (Arthritis Rheum 2013;65:1-11)"
        ),
        "known_as": ("granulomatosis with polyangiitis", "wegener"),
        "findings": {
            "cANCA": ("a positive c-ANCA (PR3) test", lab(C_ANCA, "positive")),
            "nose": ("a bloody or crusted nose", says("nasal crusting", "bloody nasal discharge")),
            "cartilage": ("damaged nose cartilage", says("saddle nose")),
            "hearing": ("hearing loss", says("hearing loss")),
            "sinuses": ("sinus inflammation", says("sinusitis")),
            "kidney": ("kidney inflammation (glomerulonephritis)", says("glomerulonephritis")),
            "granulomas": ("granulomas", GRANULOMAS),
            "lung_nodules": ("lung nodules", says("pulmonary nodule", "lung nodule", "cavitation")),
        },
        # The published scale, made for people who already have vasculitis; here it only decides when to ask.
        "rule": lambda f: len(f) >= 2 and (
            5 * n(f, "cANCA") + 3 * n(f, "nose") + 2 * n(f, "cartilage", "granulomas", "lung_nodules")
            + n(f, "hearing", "sinuses", "kidney") >= 5),
        "question": (
            "My records name {found}. Could this be granulomatosis with polyangiitis, a form of vasculitis, "
            "and who should assess it?"
        ),
    },
    "Complex Regional Pain Syndrome (CRPS)": {
        "specialties": ["Pain Medicine", "Neurology", "Orthopedics", "Psychiatry"],
        "description": (
            "Severe, burning pain — usually in a limb — with skin changes, swelling, "
            "and temperature differences. Often starts after an injury or surgery."
        ),
        "diagnostic_source": (
            "Budapest Criteria for CRPS (Pain 2010;150:268-274); "
            "Complex Regional Pain Syndrome - Autoimmune or Functional Neurologic Syndrome "
            "(J Transl Autoimmun 2021)"
        ),
        "newer_edition": (
            "The Valencia Consensus-Based Adaptation of the IASP Complex Regional Pain Syndrome Diagnostic "
            "Criteria (Pain 2021)"
        ),
        "known_as": ("complex regional pain syndrome", "crps", "reflex sympathetic dystrophy", "causalgia"),
        "findings": {
            "pain": ("ongoing burning pain", says("burning pain")),
            "sensitive": ("over-sensitive skin", says("allodynia", "hyperesthesia")),
            "color_or_temperature": ("changes in skin color or temperature", says(
                "skin color change", "temperature asymmetry")),
            "swelling_or_sweat": ("swelling or sweating", says("swelling", "excessive sweating")),
            "movement_hair_nails": ("changes in movement, hair or nails", says(
                "muscle weakness", "tremor", "hair change", "nail change")),
        },
        # Ongoing pain, and complaints from at least three of the four groups.
        "rule": lambda f: "pain" in f and n(
            f, "sensitive", "color_or_temperature", "swelling_or_sweat", "movement_hair_nails") >= 3,
        "question": "I have {found}. Could this be complex regional pain syndrome?",
    },
    "Medicine review": {
        "specialties": ["Clinical Pharmacology"],
        "description": (
            "Five or more regular medicines is the most common definition of taking many medicines "
            "(polypharmacy). It is not an illness, and each medicine may be needed. Ask your doctor or "
            "pharmacist for a medicine review. Don't stop any medicine on your own."
        ),
        "diagnostic_source": (
            "What Is Polypharmacy? A Systematic Review of Definitions (BMC Geriatr 2017); "
            "Polypharmacy in Older Adults: A Narrative Review of Definitions, Epidemiology and Consequences "
            "(Eur Geriatr Med 2021)"
        ),
        "findings": {"five_or_more_medicines": ("five or more medicines", _many_medicines)},
        "rule": lambda f: "five_or_more_medicines" in f,
        "question": "I take {medicines} medicines. Could you or a pharmacist go through the whole list with me?",
    },
    "Malabsorption Syndrome": {
        "specialties": ["Gastroenterology", "Nutrition", "Hematology", "Endocrinology"],
        "description": (
            "When the gut can't properly absorb nutrients, the effects ripple through the whole body "
            "— weak bones, nerve damage, anemia, and bleeding problems. The underlying cause could be "
            "celiac disease, Crohn's, or pancreatic insufficiency."
        ),
        "diagnostic_source": (
            "European Consensus on Malabsorption-UEG & SIGE, LGA, SPG, SRGH, CGS, ESPCG, EAGEN, ESPEN, and "
            "ESPGHAN. Part 1: Definitions, Clinical Phenotypes, and Diagnostic Testing for Malabsorption "
            "(United European Gastroenterol J 2025); "
            "Medical and Surgical Conditions for the Treatment of Malabsorption (Viszeralmedizin 2014); "
            "Small and Large Intestine (I): Malabsorption of Nutrients (Nutrients 2021)"
        ),
        "known_as": ("malabsorption",),
        "findings": {
            "fatty_stools": ("fatty stools", says("steatorrhea")),
            "diarrhea": ("long-lasting diarrhea", says("chronic diarrhea")),
            "low_nutrient": ("a low nutrient level", either(
                lab(FERRITIN, "low"), lab(B12, "low"), lab(FOLATE, "low"), lab(VITAMIN_D, "low"),
                lab(ALBUMIN, "low"), lab(MAGNESIUM, "low"), says("iron deficiency"))),
            "weight_loss": ("weight loss", WEIGHT_LOSS),
        },
        "rule": lambda f: n(f, "fatty_stools", "diarrhea") >= 1 and n(f, "low_nutrient", "weight_loss") >= 1,
        "question": (
            "My records name {found}. Could my gut be absorbing food poorly, and what would show the cause?"
        ),
    },
    "Polycystic Ovary Syndrome (PCOS)": {
        "specialties": ["Obstetrics/Gynecology", "Endocrinology", "Dermatology", "Psychiatry"],
        "description": (
            "A hormonal condition causing irregular periods, acne, excess hair growth, and insulin resistance. "
            "A gynecologist sees the period problems, a dermatologist treats the acne, "
            "and an endocrinologist manages the metabolic effects — but it's all one syndrome. "
            "Since 2026 it is also called polyendocrine metabolic ovarian syndrome."
        ),
        "diagnostic_source": (
            "International Evidence-Based Guideline for PCOS (2023 Update, Monash University/ESHRE); "
            "Rotterdam Criteria (Fertil Steril 2004;81:19-25); "
            "Polyendocrine Metabolic Ovarian Syndrome, the New Name for Polycystic Ovary Syndrome: A Multistep "
            "Global Consensus Process (Lancet 2026)"
        ),
        "known_as": (
            "polycystic ovary syndrome", "polycystic ovarian syndrome", "pcos",
            "polyendocrine metabolic ovarian syndrome",
        ),
        "findings": {
            "woman_under_50": ("", _woman_before_menopause),
            "periods": ("irregular or missing periods", says(
                "irregular period", "irregular menses", "irregular menstrual", "irregular menstruation",
                "oligomenorrhea", "amenorrhea")),
            "male_hormones": ("unwanted hair growth, acne or a high testosterone", either(
                says("hirsutism", "acne"), lab(TESTOSTERONE, "high"))),
            "ovaries": ("ovaries with many small follicles", either(
                says("polycystic ovary", "polycystic appearing ovary", "polycystic ovarian morphology"),
                lab(AMH, "high"))),
        },
        "not_shown": ("woman_under_50",),
        # A woman before menopause with at least two of the three features.
        "rule": lambda f: "woman_under_50" in f and len(f) >= 3,
        "question": "My records name {found}. Could this be polycystic ovary syndrome (PCOS)?",
    },
    "Hereditary Hemorrhagic Telangiectasia (HHT)": {
        "specialties": ["Vascular Medicine", "Pulmonology", "Gastroenterology", "Genetics"],
        "description": (
            "A genetic disorder causing abnormal blood vessel connections (AVMs) in the nose, lungs, brain, "
            "and liver. Frequent nosebleeds and anemia are the visible part — "
            "but hidden lung AVMs can cause strokes and brain abscesses."
        ),
        "diagnostic_source": (
            "Curacao Criteria for HHT (Am J Med Genet 2000;91:66-67); "
            "Second International Guidelines for HHT (Ann Intern Med 2020;173:989-1001)"
        ),
        "known_as": (
            "hereditary hemorrhagic telangiectasia", "hereditary haemorrhagic telangiectasia", "hht",
            "osler weber rendu",
        ),
        "findings": {
            "nosebleeds": ("repeated nosebleeds", says("nosebleed", "epistaxis", "nose bleed")),
            "red_spots": ("small red spots on the skin or lips (telangiectasia)", says("telangiectasia")),
            "avm": ("abnormal vessels in an organ", says("arteriovenous malformation", "avm", "avms")),
            "family": ("a close relative with HHT", lambda record: record.find_family(
                "hht", "hereditary hemorrhagic telangiectasia", "hereditary haemorrhagic telangiectasia")),
        },
        # Two of the four published criteria make the illness "possible", three "definite".
        "rule": lambda f: len(f) >= 2,
        "question": (
            "My records name {found}. Could this be hereditary hemorrhagic telangiectasia (HHT), and who "
            "could assess it?"
        ),
    },
}


def _listed(phrases) -> str:
    """'a', 'a and b', 'a, b and c'."""
    phrases = list(phrases)
    return " and ".join(filter(None, (", ".join(phrases[:-1]), *phrases[-1:])))


class _Found(dict):
    """The parts of one rule that a record shows: each part's name and the person's line for it."""

    def __init__(self, lines: dict, entry: dict):
        super().__init__(lines)
        self._words = {name: words for name, (words, _) in entry["findings"].items()}

    def say(self, *names) -> str:
        """These parts in plain words, or every part when none is named. A line that carries two
        parts is named once."""
        said, lines = [], set()
        for name in self:
            if (not names or name in names) and self._words[name] and self[name] not in lines:
                said.append(self._words[name])
                lines.add(self[name])
        return _listed(said)

    def rest(self, *names) -> str:
        """Every part but these, in plain words."""
        return self.say(*(name for name in self if name not in names))


def _alert(condition: str, entry: dict, record: Evidence):
    """The alert for one condition, or None when the record doesn't call for one."""
    lines = {}
    for name, (_, find) in entry["findings"].items():
        line = find(record)
        if line:
            lines[name] = line
    found = _Found(lines, entry)
    if not entry["rule"](found):
        return None
    if "unless" in entry and entry["unless"](record):
        return None
    if entry.get("known_as") and record.known(*entry["known_as"], but_not=entry.get("not_meant", ())):
        return None

    question = entry["question"]
    hidden = entry.get("not_shown", ())
    return {
        "type": "systemic_correlation",
        "connection_type": "pattern_database",
        "disease": condition,
        "specialties": list(entry["specialties"]),
        "description": entry["description"],
        # The parts of the rule that were found, by name; the map and the report show the lines.
        "found": list(found),
        "matched_symptoms": list(dict.fromkeys(line for name, line in found.items() if name not in hidden)),
        "matched_labs": [],
        "diagnostic_source": entry["diagnostic_source"],
        "newer_edition": entry.get("newer_edition", ""),
        "evidence_source": PATTERN_SOURCE,
        "recommendation": question(found) if callable(question) else question.format(
            found=found.say(), medicines=len(record.medicines)),
    }


class CrossSpecialtyEngine:
    """
    Looks for conditions that show up across several specialties, by reading
    everything in one person's record together.

    Accepts profile_data dict (vault-based architecture, no SQLite).
    Optionally uses a local LLM for unexpected pattern discovery.
    """

    def __init__(self, api_key: str = None):
        self._api_key = api_key

    def analyze(self, profile_data: dict) -> list[dict]:
        """
        Read the profile for findings that belong together across specialties.

        Returns list of alerts, in the order of the pattern table:
        [
            {
                "type": "systemic_correlation",
                "connection_type": "pattern_database",
                "disease": "Hyperparathyroidism",
                "specialties": ["Endocrinology", "Nephrology", ...],
                "description": "...",
                "found": ["calcium", "no_PTH_test"],
                "matched_symptoms": ["Calcium 11.2 mg/dL (high), March 9, 2026", ...],
                "matched_labs": [],
                "diagnostic_source": "...",
                "newer_edition": "...",
                "evidence_source": "...",
                "recommendation": "My calcium is high. Has my parathyroid hormone been measured?",
            },
        ]
        followed by what the local model suggests, when one is installed.
        """
        # The free-text corpus feeds the local model's prompt. The rules read the record itself.
        corpus = self._build_corpus(profile_data)
        record = build_evidence(profile_data)

        alerts = [
            alert for alert in (
                _alert(condition, entry, record) for condition, entry in SYSTEMIC_DISEASE_TRIADS.items()
            ) if alert
        ]

        # Optional: local-model pattern discovery for unexpected connections
        if corpus:
            alerts.extend(self._local_pattern_discovery(corpus, alerts))

        logger.info(
            "Cross-specialty analysis: %d correlations found from %d conditions checked",
            len(alerts),
            len(SYSTEMIC_DISEASE_TRIADS),
        )

        return alerts

    # ── Corpus Builder ────────────────────────────────────

    def _build_corpus(self, profile_data: dict) -> list[str]:
        """
        Build a searchable corpus from ALL patient data:
        diagnoses, labs, medications, symptoms, imaging, genetics.
        """
        corpus = []
        timeline = (profile_data or {}).get("clinical_timeline")
        if not isinstance(timeline, dict):
            timeline = {}

        def each(key):
            listed = timeline.get(key)
            return [item for item in listed if isinstance(item, dict)] if isinstance(listed, list) else []

        def low(value) -> str:
            # A record can hold a list or a number where a text belongs.
            return str(value or "").lower()

        # Diagnoses
        for dx in each("diagnoses"):
            name = low(dx.get("name"))
            status = low(dx.get("status"))
            if status not in ("resolved", "inactive", "historical"):
                corpus.append(name)

        # Labs — include name + flag info
        for lab in each("labs"):
            name = low(lab.get("name"))
            flag = low(lab.get("flag"))
            # A test listed without a result adds no evidence to search.
            if name and lab_has_result(lab, include_outcome=False):
                corpus.append(name)
                if flag and flag not in ("normal", ""):
                    corpus.append(f"{flag} {name}")
                    corpus.append(f"{name} {flag}")

        # Medications (can hint at conditions)
        for med in each("medications"):
            name = low(med.get("name"))
            status = low(med.get("status"))
            if name and status not in ("discontinued", "stopped"):
                corpus.append(name)

        # Symptom logger — symptom names + episode descriptions
        for symptom in each("symptoms"):
            sname = low(symptom.get("symptom_name"))
            if sname:
                corpus.append(sname)

            for ep in (e for e in symptom.get("episodes") or [] if isinstance(e, dict)):
                desc = low(ep.get("description"))
                if desc:
                    corpus.append(desc)
                triggers = low(ep.get("triggers"))
                if triggers:
                    corpus.append(triggers)

        # Imaging findings
        for img in each("imaging"):
            desc = low(img.get("description"))
            if desc:
                corpus.append(desc)
            for finding in normalize_findings(img.get("findings")):
                description = low(finding.get("description"))
                if description:
                    corpus.append(description)

        # Genetic variants
        for variant in each("genetics"):
            gene = low(variant.get("gene"))
            var_name = low(variant.get("variant"))
            if gene:
                corpus.append(gene)
            if var_name:
                corpus.append(var_name)

        return [c for c in corpus if c.strip()]

    # ── PubMed Client ──────────────────────────────────────

    def _get_pubmed_client(self):
        """Get PubMed client for the article search. Returns None on failure."""
        try:
            from src.validation.pubmed import PubMedClient
            return PubMedClient()
        except Exception:
            logger.debug("PubMed client unavailable")
            return None

    # ── Local Pattern Discovery ───────────────────────────

    def _local_pattern_discovery(
        self, corpus: list[str], existing_alerts: list[dict],
    ) -> list[dict]:
        """
        Use the local assistant model to look for unexpected cross-specialty connections
        beyond the known triads. Returns additional alerts.
        """
        # Don't send to LLM if corpus is too small
        if len(corpus) < 5:
            return []

        # Build a condensed local corpus summary
        corpus_summary = ", ".join(set(corpus))[:3000]
        already_found = [a["disease"] for a in existing_alerts]

        # The model can't look anything up, so it isn't asked for sources: it
        # makes them up. Try a new wording on a long record, with its findings
        # in many orders: some made medgemma:4b answer nothing 1 time in 3.
        prompt = (
            "You are a cross-specialty medical analyst. Below are clinical "
            "findings from a patient's records. Identify any SYSTEMIC diseases "
            "or cross-specialty connections that span multiple specialties \u2014 "
            "conditions where different doctors might each see one piece but "
            "miss the big picture.\n\n"
            "Work only from these findings, and do not name guidelines, "
            "studies, journals or organizations.\n\n"
            f"Patient findings: {corpus_summary}\n\n"
            f"Already identified: {', '.join(already_found) or 'none'}\n\n"
            "Return ONLY conditions NOT already identified. For each, provide:\n"
            "- disease: condition name\n"
            "- specialties: list of relevant specialties\n"
            "- evidence: which patient findings support this (array of strings)\n"
            "- description: plain English explanation written at a 6th grade "
            "reading level. Start with 'Here\u2019s something we found.' and "
            "explain what it means in simple terms.\n\n"
            "Return as JSON array. If nothing new found, return [].\n"
            "CRITICAL: Only suggest conditions with genuine clinical basis "
            "in the patient's data. Every suggestion MUST include at least "
            "one of the patient findings above."
        )

        try:
            system_prompt = (
                "You are a cross-specialty correlation assistant inside a local-first "
                "medical records tool. Use only the findings you are given. Return strict "
                "JSON and do not claim to have searched the web."
            )
            text = call_local_text_model(
                prompt,
                system_prompt=system_prompt,
                num_predict=1400,
                temperature=0.2,
                json_mode=True,
            )
            suggestions = parse_json_array_from_text(text or "")
            if not suggestions:
                return []
            ai_alerts = []
            told = {dismissal_key(name) for name in already_found}
            records = Evidence(labs=[], text_entries=corpus)

            # PubMed search: finds review articles on the condition. It checks
            # neither the suggestion nor whether it fits this patient.
            pubmed = self._get_pubmed_client()

            for s in suggestions[:3]:  # Cap at 3 AI-discovered conditions
                if not isinstance(s, dict):
                    continue
                disease = s.get("disease", "")
                # Told about "Lupus (SLE)", it may answer "lupus". That is a
                # repeat, not a second opinion.
                if not disease or dismissal_key(disease) in told:
                    continue

                # The map shows this list as found in the records, so keep only
                # what is in them. The model can put a source here as well.
                listed = s.get("evidence") or []
                evidence = [
                    item for item in ([listed] if isinstance(listed, str) else listed)
                    if records.match_symptom(str(item).strip(" ."))
                ]

                pubmed_verified = False  # True only means the search found articles
                pubmed_citations = []
                if pubmed:
                    specialties = s.get("specialties", [])
                    primary_spec = specialties[0] if specialties else ""
                    try:
                        citations = pubmed.search_cross_disciplinary(
                            disease, primary_spec,
                        )
                        if citations:
                            pubmed_verified = True
                            pubmed_citations = [
                                {
                                    "title": c.title,
                                    "journal": c.journal,
                                    "year": c.year,
                                    "pmid": c.pubmed_id,
                                }
                                for c in citations[:3]
                            ]
                    except Exception as e:
                        logger.debug(
                            "PubMed search failed (error_type=%s)",
                            type(e).__name__,
                        )

                ai_alerts.append({
                    "type": "ai_discovered_correlation",
                    "connection_type": "local_ai",
                    "disease": disease,
                    "specialties": s.get("specialties", []),
                    "severity": "moderate",
                    "description": s.get("description", ""),
                    "matched_symptoms": evidence,
                    "matched_labs": [],
                    "total_hits": len(evidence),
                    "total_possible": 0,
                    "threshold": 0,
                    "pubmed_verified": pubmed_verified,
                    "pubmed_citations": pubmed_citations,
                    "recommendation": (
                        f"We found a pattern in your records that "
                        f"could be related to {disease}. We\u2019ve noted "
                        f"this so you can bring it up at your next visit."
                    ),
                })

            return ai_alerts

        except Exception as e:
            logger.warning(
                "Local cross-specialty discovery failed (error_type=%s)",
                type(e).__name__,
            )
            return []


# ── Legacy compatibility ──────────────────────────────────
# The old function signature for any code that still calls it

def analyze_cross_specialty_patterns(db_path_or_profile=None):
    """
    Legacy entry point. Now accepts either a db path (ignored) or
    profile_data dict.
    """
    if isinstance(db_path_or_profile, dict):
        engine = CrossSpecialtyEngine()
        return engine.analyze(db_path_or_profile)
    # Can't do anything without profile data
    logger.warning("Cross-specialty called with non-dict input; returning empty.")
    return []
