"""
Clinical Intelligence Hub: known side effects, and genes that matter for a medicine

Two lists of the app's own. The chart and "Your medicines, before and now" look up in them
whether a logged symptom is a known side effect; they don't say how likely it is that a
medicine is the reason, because nothing here can know that.
"""


# ── Static Side Effect Lookup ──────────────────────────────
#
# Maps lowercase medication names to known side effects with
# relative frequency (common / uncommon / rare).
# Covers the same medications as med_lab_mapping.py.

COMMON_SIDE_EFFECTS: dict[str, dict[str, str]] = {
    # ── Diabetes ──────────────────────────────────────────
    "metformin": {
        "nausea": "common",
        "diarrhea": "common",
        "abdominal pain": "common",
        "bloating": "common",
        "gas": "common",
        "metallic taste": "common",
        "vitamin b12 deficiency": "uncommon",
        "lactic acidosis": "rare",
        "fatigue": "uncommon",
        "headache": "uncommon",
    },
    "glipizide": {
        "hypoglycemia": "common",
        "weight gain": "common",
        "dizziness": "uncommon",
        "nausea": "uncommon",
        "headache": "uncommon",
    },
    "glyburide": {
        "hypoglycemia": "common",
        "weight gain": "common",
        "nausea": "uncommon",
        "dizziness": "uncommon",
    },
    "glimepiride": {
        "hypoglycemia": "common",
        "weight gain": "common",
        "dizziness": "uncommon",
        "nausea": "uncommon",
    },
    "insulin glargine": {
        "hypoglycemia": "common",
        "injection site reaction": "common",
        "weight gain": "common",
        "edema": "uncommon",
    },
    "insulin lispro": {
        "hypoglycemia": "common",
        "injection site reaction": "common",
        "weight gain": "common",
    },
    "insulin aspart": {
        "hypoglycemia": "common",
        "injection site reaction": "common",
        "weight gain": "common",
    },
    "insulin detemir": {
        "hypoglycemia": "common",
        "injection site reaction": "common",
        "weight gain": "common",
    },
    "insulin nph": {
        "hypoglycemia": "common",
        "injection site reaction": "common",
        "weight gain": "common",
    },
    "semaglutide": {
        "nausea": "common",
        "vomiting": "common",
        "diarrhea": "common",
        "abdominal pain": "common",
        "constipation": "common",
        "headache": "uncommon",
        "fatigue": "uncommon",
        "pancreatitis": "rare",
    },
    "liraglutide": {
        "nausea": "common",
        "diarrhea": "common",
        "vomiting": "common",
        "headache": "uncommon",
        "pancreatitis": "rare",
    },
    "dulaglutide": {
        "nausea": "common",
        "diarrhea": "common",
        "vomiting": "common",
        "abdominal pain": "common",
        "fatigue": "uncommon",
    },
    "tirzepatide": {
        "nausea": "common",
        "diarrhea": "common",
        "vomiting": "common",
        "constipation": "common",
        "abdominal pain": "common",
        "heartburn": "uncommon",
    },
    "empagliflozin": {
        "urinary tract infection": "common",
        "genital yeast infection": "common",
        "increased urination": "common",
        "dehydration": "uncommon",
        "dizziness": "uncommon",
        "hypotension": "uncommon",
    },
    "dapagliflozin": {
        "urinary tract infection": "common",
        "genital yeast infection": "common",
        "increased urination": "common",
        "back pain": "uncommon",
    },
    "canagliflozin": {
        "urinary tract infection": "common",
        "genital yeast infection": "common",
        "increased urination": "common",
        "dizziness": "uncommon",
    },
    "pioglitazone": {
        "weight gain": "common",
        "edema": "common",
        "headache": "uncommon",
        "fractures": "uncommon",
        "heart failure": "rare",
    },
    "sitagliptin": {
        "headache": "uncommon",
        "upper respiratory infection": "uncommon",
        "joint pain": "uncommon",
        "pancreatitis": "rare",
    },

    # ── Cardiovascular: Statins ──────────────────────────
    "atorvastatin": {
        "muscle pain": "common",
        "muscle weakness": "uncommon",
        "joint pain": "uncommon",
        "nausea": "uncommon",
        "diarrhea": "uncommon",
        "headache": "uncommon",
        "insomnia": "uncommon",
        "rhabdomyolysis": "rare",
        "liver damage": "rare",
        "memory problems": "uncommon",
    },
    "rosuvastatin": {
        "muscle pain": "common",
        "headache": "uncommon",
        "nausea": "uncommon",
        "abdominal pain": "uncommon",
        "muscle weakness": "uncommon",
        "rhabdomyolysis": "rare",
    },
    "simvastatin": {
        "muscle pain": "common",
        "nausea": "uncommon",
        "headache": "uncommon",
        "constipation": "uncommon",
        "rhabdomyolysis": "rare",
    },
    "pravastatin": {
        "muscle pain": "common",
        "headache": "uncommon",
        "nausea": "uncommon",
        "rhabdomyolysis": "rare",
    },
    "lovastatin": {
        "muscle pain": "common",
        "headache": "uncommon",
        "constipation": "uncommon",
        "rhabdomyolysis": "rare",
    },

    # ── Cardiovascular: ACE Inhibitors / ARBs ────────────
    "lisinopril": {
        "dry cough": "common",
        "dizziness": "common",
        "headache": "uncommon",
        "fatigue": "uncommon",
        "hyperkalemia": "uncommon",
        "angioedema": "rare",
    },
    "enalapril": {
        "dry cough": "common",
        "dizziness": "common",
        "fatigue": "uncommon",
        "headache": "uncommon",
        "angioedema": "rare",
    },
    "ramipril": {
        "dry cough": "common",
        "dizziness": "common",
        "fatigue": "uncommon",
        "angioedema": "rare",
    },
    "losartan": {
        "dizziness": "common",
        "fatigue": "uncommon",
        "nasal congestion": "uncommon",
        "back pain": "uncommon",
        "diarrhea": "uncommon",
    },
    "valsartan": {
        "dizziness": "common",
        "fatigue": "uncommon",
        "headache": "uncommon",
        "abdominal pain": "uncommon",
    },
    "irbesartan": {
        "dizziness": "common",
        "fatigue": "uncommon",
        "diarrhea": "uncommon",
    },
    "olmesartan": {
        "dizziness": "common",
        "diarrhea": "uncommon",
        "sprue-like enteropathy": "rare",
    },

    # ── Cardiovascular: Beta Blockers ────────────────────
    "metoprolol succinate": {
        "fatigue": "common",
        "dizziness": "common",
        "bradycardia": "common",
        "cold extremities": "uncommon",
        "depression": "uncommon",
        "insomnia": "uncommon",
        "weight gain": "uncommon",
        "erectile dysfunction": "uncommon",
    },
    "metoprolol tartrate": {
        "fatigue": "common",
        "dizziness": "common",
        "bradycardia": "common",
        "cold extremities": "uncommon",
        "depression": "uncommon",
    },
    "atenolol": {
        "fatigue": "common",
        "dizziness": "common",
        "cold extremities": "common",
        "bradycardia": "uncommon",
        "depression": "uncommon",
    },
    "carvedilol": {
        "dizziness": "common",
        "fatigue": "common",
        "weight gain": "uncommon",
        "hypotension": "uncommon",
        "diarrhea": "uncommon",
    },
    "propranolol": {
        "fatigue": "common",
        "dizziness": "common",
        "cold extremities": "common",
        "bradycardia": "uncommon",
        "depression": "uncommon",
        "insomnia": "uncommon",
    },

    # ── Cardiovascular: Other ────────────────────────────
    "amlodipine": {
        "edema": "common",
        "dizziness": "common",
        "flushing": "common",
        "headache": "uncommon",
        "fatigue": "uncommon",
        "palpitations": "uncommon",
    },
    "hydrochlorothiazide": {
        "increased urination": "common",
        "dizziness": "common",
        "electrolyte imbalance": "common",
        "muscle cramps": "uncommon",
        "photosensitivity": "uncommon",
        "gout": "uncommon",
    },
    "furosemide": {
        "increased urination": "common",
        "dizziness": "common",
        "electrolyte imbalance": "common",
        "dehydration": "common",
        "muscle cramps": "uncommon",
        "hearing loss": "rare",
    },
    "spironolactone": {
        "hyperkalemia": "common",
        "gynecomastia": "uncommon",
        "dizziness": "uncommon",
        "nausea": "uncommon",
        "menstrual irregularity": "uncommon",
    },
    "warfarin": {
        "bleeding": "common",
        "bruising": "common",
        "nausea": "uncommon",
        "hair loss": "uncommon",
    },
    "apixaban": {
        "bleeding": "common",
        "bruising": "common",
        "nausea": "uncommon",
    },
    "rivaroxaban": {
        "bleeding": "common",
        "bruising": "common",
        "dizziness": "uncommon",
    },
    "clopidogrel": {
        "bleeding": "common",
        "bruising": "common",
        "rash": "uncommon",
        "diarrhea": "uncommon",
    },
    "aspirin": {
        "gi bleeding": "common",
        "heartburn": "common",
        "nausea": "uncommon",
        "bruising": "uncommon",
        "tinnitus": "uncommon",
    },

    # ── Thyroid ──────────────────────────────────────────
    "levothyroxine": {
        "palpitations": "uncommon",
        "tremor": "uncommon",
        "insomnia": "uncommon",
        "weight loss": "uncommon",
        "anxiety": "uncommon",
        "headache": "uncommon",
        "hair loss": "uncommon",
    },
    "methimazole": {
        "rash": "common",
        "joint pain": "uncommon",
        "nausea": "uncommon",
        "headache": "uncommon",
        "agranulocytosis": "rare",
    },
    "propylthiouracil": {
        "rash": "common",
        "joint pain": "uncommon",
        "nausea": "uncommon",
        "liver toxicity": "rare",
        "agranulocytosis": "rare",
    },

    # ── GI / Acid Suppression ────────────────────────────
    "omeprazole": {
        "headache": "common",
        "nausea": "uncommon",
        "diarrhea": "uncommon",
        "abdominal pain": "uncommon",
        "vitamin b12 deficiency": "uncommon",
        "bone fractures": "uncommon",
        "magnesium deficiency": "uncommon",
    },
    "pantoprazole": {
        "headache": "common",
        "diarrhea": "uncommon",
        "nausea": "uncommon",
        "abdominal pain": "uncommon",
    },
    "esomeprazole": {
        "headache": "common",
        "diarrhea": "uncommon",
        "nausea": "uncommon",
        "abdominal pain": "uncommon",
    },
    "lansoprazole": {
        "headache": "common",
        "diarrhea": "uncommon",
        "nausea": "uncommon",
        "abdominal pain": "uncommon",
    },

    # ── Neurological / Pain ──────────────────────────────
    "gabapentin": {
        "dizziness": "common",
        "drowsiness": "common",
        "fatigue": "common",
        "ataxia": "common",
        "peripheral edema": "uncommon",
        "weight gain": "uncommon",
        "blurred vision": "uncommon",
        "nausea": "uncommon",
        "tremor": "uncommon",
        "memory problems": "uncommon",
    },
    "pregabalin": {
        "dizziness": "common",
        "drowsiness": "common",
        "weight gain": "common",
        "peripheral edema": "uncommon",
        "blurred vision": "uncommon",
        "dry mouth": "uncommon",
    },
    "carbamazepine": {
        "dizziness": "common",
        "drowsiness": "common",
        "nausea": "common",
        "ataxia": "uncommon",
        "blurred vision": "uncommon",
        "rash": "uncommon",
        "hyponatremia": "uncommon",
        "aplastic anemia": "rare",
    },
    "valproic acid": {
        "nausea": "common",
        "weight gain": "common",
        "tremor": "common",
        "hair loss": "uncommon",
        "drowsiness": "uncommon",
        "liver toxicity": "rare",
        "pancreatitis": "rare",
    },
    "phenytoin": {
        "dizziness": "common",
        "drowsiness": "common",
        "nausea": "common",
        "gum overgrowth": "common",
        "rash": "uncommon",
        "ataxia": "uncommon",
        "nystagmus": "uncommon",
    },

    # ── Supplements ──────────────────────────────────────
    "vitamin d3": {
        "nausea": "rare",
        "constipation": "rare",
        "hypercalcemia": "rare",
    },
    "cholecalciferol": {
        "nausea": "rare",
        "constipation": "rare",
        "hypercalcemia": "rare",
    },
    "iron supplement": {
        "constipation": "common",
        "nausea": "common",
        "abdominal pain": "common",
        "dark stools": "common",
        "diarrhea": "uncommon",
    },
    "ferrous sulfate": {
        "constipation": "common",
        "nausea": "common",
        "abdominal pain": "common",
        "dark stools": "common",
        "diarrhea": "uncommon",
    },

    # ── Immunosuppressants / Rheumatology ────────────────
    "methotrexate": {
        "nausea": "common",
        "fatigue": "common",
        "mouth sores": "common",
        "hair loss": "uncommon",
        "liver toxicity": "uncommon",
        "bone marrow suppression": "uncommon",
        "pneumonitis": "rare",
    },
    "prednisone": {
        "weight gain": "common",
        "mood changes": "common",
        "insomnia": "common",
        "increased appetite": "common",
        "elevated blood sugar": "common",
        "edema": "uncommon",
        "osteoporosis": "uncommon",
        "cataracts": "uncommon",
        "adrenal suppression": "uncommon",
    },
    "hydroxychloroquine": {
        "nausea": "common",
        "diarrhea": "uncommon",
        "headache": "uncommon",
        "rash": "uncommon",
        "retinal toxicity": "rare",
    },

    # ── Gout ─────────────────────────────────────────────
    "allopurinol": {
        "rash": "common",
        "gout flare": "common",
        "nausea": "uncommon",
        "diarrhea": "uncommon",
        "hypersensitivity syndrome": "rare",
    },
    "febuxostat": {
        "gout flare": "common",
        "nausea": "uncommon",
        "liver enzyme elevation": "uncommon",
        "rash": "uncommon",
    },
    "colchicine": {
        "diarrhea": "common",
        "nausea": "common",
        "abdominal pain": "common",
        "vomiting": "uncommon",
        "bone marrow suppression": "rare",
    },
}


# ── Known Gene-Drug Pairs for PGx Side Effect Risk ────────
#
# Maps (gene, medication_class_or_name) → risk description.
# Used by factor 4 (genetic factors).

GENE_DRUG_RISK: dict[tuple[str, str], str] = {
    # Statins + SLCO1B1
    ("SLCO1B1", "atorvastatin"): "SLCO1B1 variants increase risk of statin-related myopathy",
    ("SLCO1B1", "rosuvastatin"): "SLCO1B1 variants increase risk of statin-related myopathy",
    ("SLCO1B1", "simvastatin"): "SLCO1B1 variants increase risk of statin-related myopathy (FDA warning for simvastatin)",
    ("SLCO1B1", "pravastatin"): "SLCO1B1 variants increase risk of statin-related myopathy",
    ("SLCO1B1", "lovastatin"): "SLCO1B1 variants increase risk of statin-related myopathy",

    # Codeine + CYP2D6
    ("CYP2D6", "codeine"): "CYP2D6 poor metabolizers get reduced pain relief; ultra-rapid metabolizers risk respiratory depression",
    ("CYP2D6", "tramadol"): "CYP2D6 variants affect tramadol activation and toxicity risk",

    # Clopidogrel + CYP2C19
    ("CYP2C19", "clopidogrel"): "CYP2C19 poor metabolizers have reduced clopidogrel activation (FDA boxed warning)",

    # Warfarin + CYP2C9 / VKORC1
    ("CYP2C9", "warfarin"): "CYP2C9 variants reduce warfarin metabolism — increased bleeding risk",
    ("VKORC1", "warfarin"): "VKORC1 variants increase warfarin sensitivity — lower dose needed",

    # HLA-B + Carbamazepine / Allopurinol
    ("HLA-B", "carbamazepine"): "HLA-B*15:02 increases risk of Stevens-Johnson syndrome with carbamazepine (FDA warning)",
    ("HLA-B", "allopurinol"): "HLA-B*58:01 increases risk of severe hypersensitivity reaction with allopurinol",

    # Metoprolol + CYP2D6
    ("CYP2D6", "metoprolol succinate"): "CYP2D6 poor metabolizers may experience exaggerated beta-blocker effects",
    ("CYP2D6", "metoprolol tartrate"): "CYP2D6 poor metabolizers may experience exaggerated beta-blocker effects",

    # PPIs + CYP2C19
    ("CYP2C19", "omeprazole"): "CYP2C19 ultra-rapid metabolizers may have reduced PPI efficacy",
    ("CYP2C19", "pantoprazole"): "CYP2C19 ultra-rapid metabolizers may have reduced PPI efficacy",
    ("CYP2C19", "esomeprazole"): "CYP2C19 ultra-rapid metabolizers may have reduced PPI efficacy",
    ("CYP2C19", "lansoprazole"): "CYP2C19 ultra-rapid metabolizers may have reduced PPI efficacy",

    # Fluoropyrimidines + DPYD
    ("DPYD", "fluorouracil"): "DPYD deficiency increases risk of severe/fatal toxicity with fluoropyrimidines",
    ("DPYD", "capecitabine"): "DPYD deficiency increases risk of severe/fatal toxicity with fluoropyrimidines",
}
