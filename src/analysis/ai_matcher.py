"""
Clinical Intelligence Hub — AI-Enhanced Clinical Matcher

Provides semantic matching for clinical findings, resolving synonyms
and abbreviations that literal matching misses. All matching compares
whole tokens (see text_match.mentions), never raw substrings.

Cascade: local Ollama model -> built-in synonym table

Examples of what this catches that literal matching misses:
  - "SOB" matches "dyspnea" / "shortness of breath"
  - "heart failure" matches "cardiac decompensation"
  - "elevated glucose" matches "hyperglycemia"
  - "low platelets" matches "thrombocytopenia"
"""

import logging
import re
from functools import lru_cache
from typing import Optional

from src.analysis.diagnostic_engine.evidence_match import LabNames
from src.analysis.text_match import may_mention, mentions, stated, words_in
from src.local_llm import call_local_text_model, parse_json_array_from_text

logger = logging.getLogger("CIH-AIMatcher")


# ── Built-in word list ──────────────────────────────────────
# A record's word counts for a finding when it means the same (CLINICAL_SYNONYMS) or is a
# kind of it (KINDS_OF): a productive cough is a cough. It never counts the other way round,
# and neither does a sign that only hints at a finding: a cough is not a chronic cough, a TIA
# is not a stroke, high uric acid is not gout. No doctor has checked the list.

# Each finding with other words for the same thing.
CLINICAL_SYNONYMS = {
    # Cardiac
    "heart failure": ["chf", "congestive heart failure", "cardiac decompensation", "hf", "ventricular failure"],
    "cardiomegaly": ["enlarged heart", "cardiac enlargement"],
    "atrial fibrillation": ["afib", "a-fib", "af"],
    "irregular rhythm": ["irregular heartbeat", "irregular heart rhythm"],
    "coronary artery disease": ["cad", "ischemic heart disease", "ihd", "coronary heart disease", "chd"],
    "myocardial infarction": ["mi", "heart attack"],
    "hypertension": ["htn", "high blood pressure", "elevated bp", "elevated blood pressure"],
    "hypotension": ["low blood pressure", "low bp"],
    "tachycardia": ["rapid heart rate", "fast heart rate", "elevated heart rate", "elevated hr"],
    "bradycardia": ["slow heart rate", "low heart rate"],
    "palpitations": ["racing heart", "heart racing", "pounding heart"],
    "syncope": ["fainting", "fainted", "passed out"],
    "ejection fraction reduced": [f"{low} {name}" for low in ("reduced", "low", "decreased")
                                  for name in ("ejection fraction", "left ventricular ejection fraction", "lvef")],
    "murmur": ["heart murmur", "cardiac murmur"],
    "edema": ["fluid retention"],
    "peripheral edema": ["leg swelling", "leg edema", "ankle swelling", "ankle edema", "swollen legs",
                         "swollen ankles", "pitting edema"],

    # Pulmonary
    "dyspnea": ["shortness of breath", "sob", "difficulty breathing", "breathlessness", "air hunger"],
    "copd": ["chronic obstructive pulmonary disease"],
    "pneumonia": ["lung infection", "pulmonary infection", "community acquired pneumonia", "cap"],
    "pulmonary embolism": ["pe", "lung clot", "pulmonary thromboembolism", "pulmonary embolus", "pulmonary emboli"],
    "wheezing": ["wheeze"],
    "cough": [],
    "hemoptysis": ["coughing blood", "coughing up blood", "blood in sputum"],
    "hypoxia": ["low oxygen", "low o2", "oxygen desaturation", "desaturation", "hypoxemia"],
    "pleural effusion": ["fluid around lung", "fluid around the lung"],
    "tuberculosis": ["tb"],

    # Endocrine
    "diabetes": ["dm", "diabetes mellitus"],
    "type 2 diabetes": ["t2dm", "dm2"],
    "hyperglycemia": ["elevated glucose", "high glucose", "high blood sugar"],
    "hypothyroidism": ["underactive thyroid", "low thyroid"],
    "hyperthyroidism": ["overactive thyroid", "high thyroid"],
    "thyroid nodule": ["thyroid mass", "thyroid lump"],
    "polycystic ovary syndrome": ["pcos", "polycystic ovarian syndrome"],
    "polydipsia": ["excessive thirst", "increased thirst"],
    "cold intolerance": ["sensitivity to cold", "cold sensitivity", "feeling cold", "always cold"],
    "heat intolerance": ["sensitivity to heat", "heat sensitivity"],
    "hirsutism": ["excess hair growth", "excessive hair growth"],
    "amenorrhea": ["missed periods", "absent periods", "no periods"],
    "oligomenorrhea": ["infrequent periods", "irregular periods"],

    # Renal
    "kidney disease": ["renal disease"],
    "chronic kidney disease": ["ckd", "renal insufficiency", "chronic renal insufficiency", "renal impairment"],
    "renal failure": ["kidney failure"],
    "proteinuria": ["protein in urine", "protein in the urine", "albuminuria", "microalbuminuria"],
    "hematuria": ["blood in urine", "blood in the urine"],
    "kidney stones": ["kidney stone", "nephrolithiasis", "renal calculus", "renal calculi", "renal stone",
                      "ureteral stone", "urolithiasis"],
    "nocturia": ["urinating at night", "nighttime urination"],

    # Hepatic
    "liver disease": [],
    "cirrhosis": ["hepatic cirrhosis", "liver cirrhosis"],
    "liver fibrosis": ["hepatic fibrosis"],
    "hepatitis": ["liver inflammation"],
    "jaundice": ["icterus", "yellow skin", "yellowing of the skin"],
    "elevated bilirubin": ["high bilirubin", "bilirubin elevated"],
    "ascites": ["abdominal fluid", "peritoneal fluid"],

    # Hematologic
    "anemia": ["low hemoglobin", "low hgb", "low hb", "low red blood cells", "low rbc", "low hematocrit"],
    "thrombocytopenia": ["low platelets", "low platelet count"],
    "leukocytosis": ["elevated wbc", "wbc elevated", "high wbc", "high white blood cells", "elevated white count"],
    "leukopenia": ["low wbc", "low white blood cells", "low white count"],
    "pancytopenia": ["low blood counts", "low all counts"],
    "coagulopathy": ["bleeding disorder"],
    "easy bruising": ["bruising easily", "bruises easily", "bruise easily"],
    "prolonged ptt": ["elevated ptt", "prolonged aptt", "elevated aptt"],
    "dvt": ["deep vein thrombosis", "deep venous thrombosis", "leg clot"],

    # Autoimmune
    "lupus": ["sle", "systemic lupus erythematosus", "systemic lupus"],
    "rheumatoid arthritis": ["ra"],
    "sjogren": ["sjogrens", "sjogren syndrome", "sjogrens syndrome"],
    "vasculitis": ["vessel inflammation", "blood vessel inflammation"],
    "giant cell arteritis": ["temporal arteritis"],
    "malar rash": ["butterfly rash"],
    "photosensitivity": ["sun sensitivity", "sensitivity to sunlight"],
    "urticaria": ["hives"],
    "dry mouth": ["xerostomia"],
    "oral ulcers": ["mouth ulcer", "mouth sore", "canker sore"],
    "raynaud": ["raynauds", "raynaud phenomenon", "raynauds phenomenon"],

    # Neurologic
    "stroke": ["cva", "cerebrovascular accident"],
    "intracranial hemorrhage": ["brain hemorrhage", "cerebral hemorrhage", "intracerebral hemorrhage", "brain bleed"],
    "neuropathy": ["nerve damage"],
    "seizure": ["convulsion"],
    "epilepsy": ["seizure disorder"],
    "headache": ["cephalalgia"],
    "migraine": [],
    "altered mental status": ["confusion"],
    "memory loss": ["memory problem", "forgetfulness"],
    "tingling": ["pins and needles", "paresthesia"],
    "neck stiffness": ["stiff neck", "nuchal rigidity"],
    "diplopia": ["double vision"],
    "ptosis": ["drooping eyelid", "droopy eyelid"],
    "dysarthria": ["slurred speech"],
    "aphasia": ["trouble speaking", "difficulty speaking", "trouble finding words", "word finding difficulty"],
    "facial droop": ["face drooping", "drooping face", "facial weakness"],
    "hemiparesis": ["hemiplegia", "weakness on one side", "one-sided weakness", "left-sided weakness",
                    "right-sided weakness"],
    "anhedonia": ["loss of interest", "loss of pleasure"],
    "depressed mood": ["low mood"],
    "suicidal ideation": ["suicidal thoughts", "thoughts of suicide"],
    "visual loss": ["vision loss", "loss of vision"],
    "insomnia": ["trouble sleeping", "difficulty sleeping", "sleeplessness"],
    "daytime sleepiness": ["daytime drowsiness", "excessive sleepiness"],

    # GI
    "pancreatitis": ["pancreatic inflammation"],
    "gerd": ["gastroesophageal reflux", "reflux disease", "acid reflux"],
    "heartburn": [],
    "ibs": ["irritable bowel syndrome", "irritable bowel"],
    "ibd": ["inflammatory bowel disease"],
    "crohns": ["crohn", "crohn disease", "crohns disease"],
    "ulcerative colitis": [],
    "celiac": ["celiac disease", "coeliac"],
    "dysphagia": ["difficulty swallowing", "trouble swallowing"],
    "hoarseness": ["hoarse voice"],
    "melena": ["black stool", "tarry stool", "black tarry stool"],
    "hematemesis": ["vomiting blood"],
    "rectal bleeding": ["blood in stool", "blood in the stool", "bloody stool", "hematochezia"],
    "colon polyp": ["colonic polyp", "polyp of colon"],

    # Musculoskeletal
    "osteoporosis": [],
    "osteopenia": ["low bone density"],
    "fibromyalgia": ["fibro"],
    "widespread pain": ["chronic widespread pain"],
    "joint pain": ["arthralgia", "achy joints", "aching joints"],
    "muscle pain": ["myalgia", "muscle ache", "aching muscles", "sore muscles", "muscle soreness"],
    "gout": ["gouty arthritis"],
    "hyperuricemia": ["elevated uric acid", "high uric acid"],

    # Infectious
    "sepsis": ["septicemia"],
    "bacteremia": [],
    "uti": ["urinary tract infection"],

    # Metabolic
    "metabolic syndrome": ["syndrome x"],
    "insulin resistance": [],
    "hyperkalemia": ["elevated potassium", "elevated k"],
    "hypokalemia": ["low k", "potassium low"],
    "hypernatremia": ["elevated sodium", "elevated na"],
    "hyponatremia": ["low na", "sodium low"],  # not "low sodium": that is a diet
    "hypercalcemia": ["elevated calcium"],
    "hypoalbuminemia": ["low albumin"],
    "hypoglycemia": ["low glucose", "low blood sugar"],
    "eosinophilia": ["elevated eosinophils"],
    "iron deficiency": ["low ferritin"],
    "vitamin d deficiency": ["low vitamin d"],
    "b12 deficiency": ["low vitamin b12", "low b12", "vitamin b12 deficiency"],
    "hypocalcemia": ["calcium low"],

    # Other
    "obesity": ["obese", "bmi over 30"],
    "fatigue": ["tiredness", "exhaustion", "malaise", "lethargy"],
    "weight loss": ["unintentional weight loss", "unexplained weight loss"],
    "fever": ["febrile", "elevated temperature", "pyrexia"],
    "lymphadenopathy": ["swollen lymph nodes", "enlarged lymph nodes", "swollen glands"],
    "recurrent infections": ["frequent infections", "repeated infections"],
    "breast mass": ["breast lump", "lump in breast", "lump in the breast"],
}

# What people write in the symptom log, for the findings a person can feel or see.
IN_EVERYDAY_WORDS = {
    # Heart, breath and sleep
    "chest pain": ["pain in chest", "chest hurts"],
    "chest tightness": ["tight chest", "tightness in chest"],
    "pleuritic chest pain": ["chest pain when breathing", "chest pain with breathing", "pain when breathing", "hurts to breathe"],
    "tearing chest pain": ["ripping chest pain"],
    "left arm pain": ["pain in left arm", "left arm hurts"],
    "diaphoresis": ["sweating", "cold sweat", "clammy skin"],
    "tachycardia": ["fast heartbeat", "rapid heartbeat", "fast pulse", "rapid pulse", "heart beats fast", "heart beating fast"],
    "palpitations": ["skipped heartbeat", "heart fluttering", "heart flutter", "heart pounding", "heart skips"],
    "syncope": ["passing out", "blacked out", "fainting spell"],
    "lightheadedness": ["lightheaded", "light headed", "feeling faint"],
    "dizziness": ["dizzy", "dizzy spell"],
    "peripheral edema": ["swollen leg", "swollen foot", "swollen feet", "swollen ankle", "swelling in leg", "swelling in ankle",
                         "swelling in feet"],
    "unilateral edema": ["one swollen leg", "one leg swollen", "swelling in one leg"],
    "calf pain": ["pain in calf", "sore calf", "calf hurts"],
    "dyspnea": ["short of breath", "trouble breathing", "hard to breathe", "out of breath", "cant catch my breath",
                "cant breathe", "cannot breathe", "struggling to breathe", "breathing problems", "problems breathing"],
    "exertional dyspnea": ["dyspnea on exertion", *(f"{breath} {doing}" for breath in (
        "short of breath", "shortness of breath", "out of breath") for doing in (
        "on exertion", "with exertion", "when walking", "with exercise", "climbing stairs", "on stairs"))],
    "orthopnea": [f"{breath}{when} lying down" for breath in ("short of breath", "shortness of breath", "trouble breathing")
                  for when in ("", " when")],
    "productive cough": ["cough with phlegm", "cough with mucus", "coughing up phlegm", "coughing up mucus", "wet cough"],
    "hemoptysis": ["coughed up blood", "blood in phlegm", "bloody phlegm"],
    "snoring": ["snore"],
    "witnessed apneas": ["stops breathing at night", "stops breathing during sleep", "gasping at night"],
    "unrefreshing sleep": ["wake up tired", "waking up tired", "wakes up tired"],
    "morning headache": ["headache in morning", "wake up with headache", "waking up with headache"],
    "daytime sleepiness": ["sleepy during day", "falling asleep during day", "dozing off"],
    "insomnia": ["cant sleep", "cannot sleep", "trouble falling asleep", "trouble staying asleep", "poor sleep", "bad sleep"],
    "hypersomnia": ["sleeping too much", "oversleeping"],

    # Head, nerves and mood
    "temporal headache": ["headache at temple", "headache in temple", "temple headache", "pain in temple", "temple pain"],
    "jaw claudication": ["jaw pain when chewing", "jaw pain with chewing", "jaw pain while chewing", "pain when chewing",
                         "jaw hurts when chewing"],
    "scalp tenderness": ["tender scalp", "sore scalp", "scalp hurts", "scalp pain"],
    "unilateral headache": ["headache on one side", "one-sided headache"],
    "pulsating headache": ["throbbing headache", "pounding headache"],
    "photophobia": ["sensitivity to light", "light sensitivity", "sensitive to light"],
    "phonophobia": ["sensitivity to sound", "sound sensitivity", "sensitive to sound", "sensitivity to noise",
                    "sensitive to noise"],
    "photosensitivity": ["sensitive to sun", "sensitive to sunlight", "rash from sun"],
    "visual disturbance": ["visual changes", "vision change", "blurred vision", "blurry vision", "vision problem"],
    "visual loss": ["lost vision", "losing vision", "blind in one eye"],
    "diplopia": ["seeing double"],
    "altered mental status": ["confused"],
    "memory loss": ["forgetful", "poor memory", "trouble remembering"],
    "difficulty concentrating": ["poor concentration", "trouble concentrating", "cant concentrate", "trouble focusing", "cant focus",
                                 "hard to concentrate", "hard to focus"],
    "brain fog": ["foggy", "mental fog"],
    "ataxia": ["balance problem", "loss of balance", "poor balance", "unsteady gait", "unsteady on feet"],
    "fasciculations": ["muscle twitching", "muscle twitch", "muscles twitch"],
    "tremor": ["shaky hands", "trembling hands", "hands shake", "hands are shaking", "hands tremble"],
    "resting tremor": ["tremor at rest", "shaking at rest"],
    "shuffling gait": ["shuffling walk", "shuffling steps"],
    "micrographia": ["smaller handwriting", "handwriting got smaller", "handwriting is getting smaller"],
    "hemiparesis": ["arm weakness", "weak arm", "weak left arm", "weak right arm", "weakness in arm",
                    "weakness in left arm", "weakness in right arm", "weakness in one arm"],
    "numbness": ["numb"],
    "muscle weakness": ["weak muscles", "weak legs", "weak arms", "leg weakness", "weakness in legs",
                        "weakness in arms"],
    "muscle tension": ["tense muscles"],
    "depressed mood": ["sadness", "feeling sad", "feeling down", "feeling low", "feeling depressed", "hopelessness",
                       "feeling hopeless"],
    "anhedonia": ["no interest in anything", "no interest in things", "lost interest"],
    "anxiety": ["anxious", "nervousness"],
    "excessive worry": ["constant worry", "worrying a lot", "worry a lot"],
    "restlessness": ["feeling restless", "cant sit still"],
    "racing thoughts": ["thoughts racing", "mind racing"],
    "suicidal ideation": ["suicidal", "want to die", "wanting to die", "better off dead", "thinking about suicide"],

    # Stomach, bowel and urine
    "abdominal pain": ["belly pain", "stomach pain", "stomach ache", "stomachache", "tummy pain", "belly ache", "pain in belly",
                       "pain in stomach", "abdominal cramp", "stomach cramp", "belly cramp"],
    "epigastric pain": ["upper belly pain", "upper abdominal pain", "upper stomach pain", "pain in upper belly",
                        "pain in upper abdomen"],
    "right upper quadrant pain": [way for side in ("upper right", "right upper") for way in (
        f"{side} belly pain", f"{side} abdominal pain", f"pain in {side} belly", f"pain in {side} abdomen")],
    "left lower quadrant pain": [way for side in ("lower left", "left lower") for way in (
        f"{side} belly pain", f"{side} abdominal pain", f"pain in {side} belly", f"pain in {side} abdomen")],
    "nausea": ["nauseous", "nauseated", "queasy", "queasiness", "upset stomach"],
    "vomiting": ["throwing up", "threw up", "vomited"],
    "hematemesis": ["throwing up blood", "vomited blood", "blood in vomit"],
    "diarrhea": ["loose stool", "watery stool", "loose bowel movement"],
    "bloody diarrhea": ["diarrhea with blood", "blood in diarrhea"],
    "constipation": ["constipated"],
    "bloating": ["bloated"],
    "regurgitation": ["food coming back up"],
    "dysphagia": ["food gets stuck", "food stuck in throat", "hard to swallow", "cant swallow"],
    "melena": ["black poop", "black bowel movement"],
    "rectal bleeding": ["blood in poop", "blood when wiping", "blood on toilet paper", "bloody bowel movement"],
    "steatorrhea": ["greasy stool", "oily stool", "fatty stool", "floating stool"],
    "altered bowel habits": ["change in bowel habits", "changes in bowel habits", "bowel changes"],
    "jaundice": ["yellow eyes", "yellowing of eyes", "yellowish skin"],
    "dark urine": ["brown urine", "tea colored urine", "cola colored urine", "dark colored urine", "dark pee"],
    "hematuria": ["bloody urine", "pink urine", "red urine", "blood in pee"],
    "polyuria": ["frequent urination", "increased urination", "urinating often", "urinating a lot", "peeing often",
                 "peeing a lot"],
    "nocturia": ["peeing at night", "urination at night", "getting up at night to urinate", "getting up at night to pee"],
    "polydipsia": ["thirsty", "extreme thirst"],
    "urinary obstruction": ["weak urine stream", "weak stream", "slow urine stream", "trouble urinating",
                            "difficulty urinating", "trouble peeing"],
    "flank pain": ["pain in flank", "kidney pain"],

    # The body as a whole, skin, joints and muscles
    "fatigue": ["tired", "exhausted", "no energy", "low energy", "lack of energy", "worn out"],
    "fever": ["high temperature"],
    "night sweats": ["night sweating", "sweating at night"],
    "weight loss": ["losing weight", "lost weight"],
    "weight gain": ["gaining weight", "gained weight"],
    "cold intolerance": ["cold all the time", "sensitive to cold"],
    "heat intolerance": ["always hot", "sensitive to heat"],
    "salt craving": ["craving salt", "crave salt"],
    "joint pain": ["sore joints", "painful joints", "joint ache", "joints hurt", "joints ache", "pain in joints"],
    "joint swelling": ["swollen joint", "swollen knuckle", "swollen knee", "swelling in joints"],
    "morning stiffness": ["stiff in morning", "stiffness in morning"],
    "muscle pain": ["body ache", "muscles hurt", "muscles ache", "achy muscles"],
    "back pain": ["backache", "back ache", "back hurts", "sore back", "pain in back"],
    "bone pain": ["aching bones", "bones ache", "bones hurt", "pain in bones"],
    "widespread pain": ["pain all over", "hurts all over", "aching all over", "sore all over"],
    "shoulder girdle pain": ["pain in both shoulders", "both shoulders hurt"],
    "hip girdle pain": ["pain in both hips", "both hips hurt"],
    "podagra": ["big toe pain", "pain in big toe", "swollen big toe", "painful big toe"],
    "easy bruising": ["unexplained bruise", "bruises for no reason"],
    "raynaud": ["fingers turn white", "fingers turning white", "white fingers"],
    "dry eyes": ["eye dryness", "gritty eyes"],
    "dry mouth": ["mouth dryness"],
    "dry skin": ["skin dryness"],
    "oral ulcers": ["sores in mouth", "sore in mouth", "ulcers in mouth"],
    "genital ulcers": ["genital sore"],
    "blistering skin": ["skin blister", "blisters on skin"],
    "hyperpigmentation": ["skin darkening", "darkening of skin"],
    "skin thickening": ["thick skin", "tight skin"],
    "flushing": ["flushed face", "face flushing", "flushed skin"],
    "angioedema": [*(way for part in ("lips", "lip", "tongue", "face", "throat") for way in (
        f"swollen {part}", f"{part} swelling", f"{part} is swollen", f"{part} are swollen", f"swelling of {part}")),
        "facial swelling", "throat closing", "throat is closing", "throat tightness", "tight throat"],
    "pallor": ["pale skin", "paleness", "looking pale"],
    "acne": ["pimple"],
    "lymphadenopathy": ["swollen lymph glands"],
    "cervical lymphadenopathy": ["lump in neck", "swollen glands in neck"],
    "axillary lymphadenopathy": ["lump in armpit", "swollen glands in armpit"],
    "exophthalmos": ["bulging eyes"],
    "hoarseness": ["hoarse"],
    "sore throat": ["throat pain", "throat hurts"],
    "height loss": ["loss of height", "lost height", "getting shorter"],
    "kyphosis": ["hunched back"],
}
for _finding, _ways in IN_EVERYDAY_WORDS.items():
    # "Pain in left arm" is also "pain in my left arm" and "pain in the left arm"
    _ways = [re.sub(r" (in|at|of|on|during) (?!one\b|both\b)", rf" \1 {_small}", _way) for _way in _ways for _small in ("", "my ", "the ")]
    CLINICAL_SYNONYMS.setdefault(_finding, []).extend(way for way in dict.fromkeys(_ways) if way not in CLINICAL_SYNONYMS[_finding])

# Each finding with the kinds of it. A kind that has other words above brings them along.
KINDS_OF = {
    "heart failure": ["hfref", "hfpef"],
    "irregular rhythm": ["atrial fibrillation"],
    "myocardial infarction": ["stemi", "nstemi"],
    "murmur": ["systolic murmur", "diastolic murmur"],
    "edema": ["peripheral edema"],
    "copd": ["emphysema", "chronic bronchitis"],
    "wheezing": ["bronchospasm"],
    "cough": ["chronic cough", "productive cough", "dry cough"],
    "chest pain": ["chest pressure", "chest tightness", "chest discomfort"],
    "diabetes": ["type 2 diabetes"],
    "hyperglycemia": ["diabetes"],
    "hypothyroidism": ["hashimoto", "hashimotos"],
    "hyperthyroidism": ["graves", "graves disease"],
    "kidney disease": ["chronic kidney disease", "renal failure"],
    "liver disease": ["chronic liver disease", "cirrhosis", "hepatitis", "liver fibrosis"],
    "liver fibrosis": ["cirrhosis"],
    "elevated bilirubin": ["jaundice"],
    "stroke": ["cerebral infarction", "ischemic stroke", "hemorrhagic stroke"],
    "intracranial hemorrhage": ["subarachnoid hemorrhage", "hemorrhagic stroke"],
    "neuropathy": ["peripheral neuropathy"],
    "seizure": ["epilepsy"],
    "headache": ["migraine", "tension headache", "cluster headache"],
    "dizziness": ["vertigo"],
    "abdominal pain": ["epigastric pain", "right upper quadrant pain", "left lower quadrant pain"],
    "ibd": ["crohns", "ulcerative colitis"],
    "widespread pain": ["fibromyalgia"],
    "sepsis": ["septic shock"],
    "electrolyte imbalance": ["hyperkalemia", "hypokalemia", "hypernatremia", "hyponatremia", "hypercalcemia",
                              "hypocalcemia"],
    "uti": ["bladder infection", "cystitis", "pyelonephritis"],
}

# Each word of the first table -> the finding it stands for
_REVERSE_SYNONYMS = {}
for canonical, synonyms in CLINICAL_SYNONYMS.items():
    for syn in synonyms:
        _REVERSE_SYNONYMS[syn] = canonical
    _REVERSE_SYNONYMS[canonical] = canonical


def meaning(finding: str) -> str:
    """The word a finding is listed under: "DVT" and "deep vein thrombosis" are one finding."""
    finding = finding.lower().strip()
    return _REVERSE_SYNONYMS.get(finding, finding)


@lru_cache(maxsize=None)
def _words_that_say(finding: str) -> list:
    """Every word of the two tables that says at least as much as ``finding``, itself first."""
    words, waiting = [], [finding]
    while waiting:
        word = waiting.pop(0)
        head = _REVERSE_SYNONYMS.get(word, word)
        for same in (word, head, *CLINICAL_SYNONYMS.get(head, ())):
            if same not in words:
                words.append(same)
        waiting += [kind for kind in KINDS_OF.get(head, ()) if kind not in words]
    return words


# A finding can name a lab result: "TSH elevated", "low platelets", "ANA positive".
_LAB_WAYS = {
    "elevated": "high", "high": "high", "low": "low", "reduced": "low", "suppressed": "low",
    "positive": "positive", "detectable": "positive", "negative": "normal", "normal": "normal",
    "abnormal": "abnormal",
}
# What a lab may print around the name of an antibody.
_ANTIBODY_WORDS = (
    "anti", "antibody", "antibodies", "ab", "abs", "iga", "igg", "igm", "screen", "titer", "ifa",
    "direct", "w", "with", "reflex", "to", "cyclic", "citrullinated", "peptide",
)


@lru_cache(maxsize=None)
def _lab_result(words: str):
    """The test and the way it is off, when a finding names a lab result, else None."""
    parts = words.split()
    for way, test in ((parts[-1], parts[:-1]), (parts[0], parts[1:])) if len(parts) > 1 else ():
        if way in _LAB_WAYS:
            antibody = way in ("positive", "negative")
            name = " ".join(test)
            return LabNames(re.sub(r"^anti-", "", name) if antibody else name,
                            also=_ANTIBODY_WORDS if antibody else ()), _LAB_WAYS[way]
    return None


# ── Demographic Risk Adjustments ──────────────────────────────
# Multipliers for conditions that are significantly more/less common
# in certain demographics. Applied post-scoring to shift confidence.

DEMOGRAPHIC_WEIGHTS = {
    "lupus": {"female": 9.0, "male": 0.11, "age_peak": (20, 45)},
    "rheumatoid_arthritis": {"female": 3.0, "male": 0.33, "age_peak": (30, 60)},
    "osteoporosis": {"female": 4.0, "male": 0.25, "age_peak": (50, 999)},
    "gout": {"female": 0.25, "male": 4.0, "age_peak": (30, 70)},
    "coronary_artery_disease": {"female": 0.5, "male": 2.0, "age_peak": (45, 999)},
    "heart_failure": {"male": 1.5, "female": 0.7, "age_peak": (55, 999)},
    "atrial_fibrillation": {"age_peak": (60, 999)},
    "hypothyroidism": {"female": 5.0, "male": 0.2, "age_peak": (30, 999)},
    "hyperthyroidism": {"female": 5.0, "male": 0.2, "age_peak": (20, 50)},
    "fibromyalgia": {"female": 7.0, "male": 0.14, "age_peak": (30, 60)},
    "dvt": {"age_peak": (40, 999)},
    "pulmonary_embolism": {"age_peak": (40, 999)},
    "type_2_diabetes": {"age_peak": (40, 999)},
    "celiac_disease": {"female": 2.0, "male": 0.5},
    "sjogren_syndrome": {"female": 9.0, "male": 0.11, "age_peak": (40, 60)},
    "ankylosing_spondylitis": {"female": 0.33, "male": 3.0, "age_peak": (17, 45)},
    "multiple_sclerosis": {"female": 3.0, "male": 0.33, "age_peak": (20, 50)},
}


class AIMatcher:
    """AI-enhanced clinical matching with LLM cascade.

    Cascade order:
      1. Built-in synonym table (instant, always available)
      2. Local Ollama assistant model (good quality, on-device)

    The synonym table handles ~80% of cases. The local model is asked
    only through expand_terms(), many terms per call, never once per
    lookup: a Snowball request resolves ~1,000 condition patterns.
    """

    def __init__(self, api_key: str = None):
        self._api_key = api_key
        self._cache = {}  # local-model synonyms by term, from expand_terms()

    def semantic_match(
        self, finding_text: str, patterns: list, corpus: list
    ) -> list:
        """Match a finding against patterns using semantic understanding.

        Returns list of matched pattern strings.
        """
        finding_lower = finding_text.lower().strip()
        matched = []

        for pattern in patterns:
            pattern_lower = pattern.lower().strip()

            # 1. Direct whole-token match (already done by Snowball, but included for completeness)
            if mentions(finding_lower, pattern_lower):
                matched.append(pattern)
                continue

            # 2. Synonym table lookup
            if self._synonym_match(finding_lower, pattern_lower):
                matched.append(pattern)
                continue

        return matched

    def resolve_synonyms(self, term: str) -> list:
        """Return known synonyms for a clinical term.

        Reads the table and what expand_terms() fetched; never calls the
        model itself.
        """
        term_lower = term.lower().strip()

        # Check local-model synonyms
        if term_lower in self._cache:
            return self._cache[term_lower]

        return _words_that_say(term_lower)[1:]

    def unknown_terms(self, terms: list) -> list:
        """Terms that neither the table nor an earlier expand_terms() covers.

        Lowercased and de-duplicated, in the order given.
        """
        unknown, seen = [], set()
        for term in terms:
            term_lower = str(term).lower().strip()
            if (term_lower and term_lower not in seen
                    and term_lower not in _REVERSE_SYNONYMS
                    and term_lower not in self._cache):
                seen.add(term_lower)
                unknown.append(term_lower)
        return unknown

    def expand_terms(self, terms: list) -> bool:
        """Ask the local model for synonyms of many terms in ONE call.

        Only unknown_terms() are sent. Each one sent gets a cache entry,
        empty when the model offered nothing, so no term is sent twice.
        Returns False when the model gave no answer at all (Ollama down or
        the model not installed): don't try it again for the same request.
        """
        batch = self.unknown_terms(terms)
        if not batch:
            return True

        # JSON mode makes models answer with one object, so the list of
        # terms is wrapped in one (a bare array came back as its first
        # entry only).
        prompt = (
            "List clinical synonyms, abbreviations, and alternate names for "
            "each medical term below. Include common abbreviations, ICD-style "
            "names, and patient-facing terms. Maximum 5 synonyms per term.\n"
            'Return ONLY a JSON object of the form {"terms": [{"term": "...", '
            '"synonyms": ["..."]}]} with one entry per term, each term exactly '
            "as written. No explanation.\n\n"
            "Terms:\n" + "\n".join(f"- {term}" for term in batch)
        )
        system_prompt = (
            "You are a clinical terminology assistant inside a local-first medical records tool. "
            "Return strict JSON and do not claim to have searched the web."
        )
        text = call_local_text_model(
            prompt,
            system_prompt=system_prompt,
            num_predict=60 * len(batch),
            temperature=0.1,
            json_mode=True,
        )
        if text is None:
            return False

        # The first "[" through the last "]" is the "terms" array.
        answers = {}
        for entry in parse_json_array_from_text(text) or []:
            if isinstance(entry, dict) and isinstance(entry.get("synonyms"), list):
                answers[str(entry.get("term", "")).lower().strip()] = entry["synonyms"]
        for term in batch:
            cleaned = (s.lower().strip() for s in answers.get(term, []) if isinstance(s, str))
            self._cache[term] = [s for s in dict.fromkeys(cleaned) if s and s != term]
        return True

    def assess_demographic_weight(
        self, condition_id: str, age: int = None, sex: str = None
    ) -> float:
        """Return a multiplier based on demographic fit.

        Returns 1.0 (no adjustment) if no demographic data or no
        known demographic pattern for this condition.
        """
        # Normalize condition ID to match our table keys
        key = condition_id.lower().replace(" ", "_").replace("-", "_")

        weights = DEMOGRAPHIC_WEIGHTS.get(key)
        if not weights:
            return 1.0

        multiplier = 1.0

        # Sex-based adjustment
        if sex:
            sex_lower = sex.lower().strip()
            if sex_lower in ("f", "female"):
                multiplier *= weights.get("female", 1.0)
            elif sex_lower in ("m", "male"):
                multiplier *= weights.get("male", 1.0)

        # Age-based adjustment
        if age is not None and "age_peak" in weights:
            lo, hi = weights["age_peak"]
            if lo <= age <= hi:
                multiplier *= 1.3  # boost when in peak age range
            elif age < lo - 10 or age > hi + 10:
                multiplier *= 0.5  # reduce when far outside range

        # Clamp to reasonable bounds (0.1x to 10x)
        return max(0.1, min(10.0, multiplier))

    # ── Internal Methods ──────────────────────────────────────

    def _synonym_match(self, text: str, pattern: str) -> bool:
        """Check if text mentions the pattern by one of its table synonyms.

        Directional: the text must mention a word that means the pattern or is a
        kind of it, as whole tokens ("ckd stage 3" mentions "ckd", the same as
        chronic kidney disease). A pattern that only contains such a word names
        something narrower, so "pulmonary hypertension" does not inherit the
        words of "hypertension". A text that is only part of a word ("coughing"
        in "coughing blood") does not mention it.
        """
        return any(mentions(text, word) for word in _words_that_say(pattern.lower().strip())[1:])

    def said(self, item: dict, pattern: str) -> str:
        """The sentence of a corpus item that states the pattern, in its own words or others, or "".

        "No gallstones" does not state gallstones. A lab result is read as the pattern alerts
        read it: by every name labs print for the test, and by its mark or the printed range.
        """
        text, lab = item.get("original") or item["text"], item.get("lab")
        if "words" not in item:  # read once: a large record is asked for thousands of findings
            item["words"] = words_in(text)
        for words in (pattern.lower().strip(), *self.resolve_synonyms(pattern)):
            said = stated(text, words) if may_mention(item["words"], words) else ""
            result = _lab_result(words) if lab and not said else None
            if said or result and lab.find_lab(*result):
                return said or text
        return ""

    def corpus_match(self, pattern: str, corpus: list) -> Optional[dict]:
        """The first corpus item that states the pattern, or None."""
        return next((item for item in corpus if self.said(item, pattern)), None)
