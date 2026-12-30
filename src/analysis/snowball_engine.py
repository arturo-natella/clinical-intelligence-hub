"""
Snowball Differential
=====================
Clinical Intelligence Hub

Names the conditions that several findings in the records can go along with and that
the records don't mention yet: a reason to ask the doctor, not a diagnosis.

Algorithm:
    1. Seed  - list the entries of the records (diagnoses, symptoms, labs, scans)
    2. Match - for each condition, find the entries that state one of its typical findings
    3. Judge - worth asking about: three findings, each in an entry of its own, close enough in
               time and not all of them everyday ones, and not named in the records already
    4. Return - the conditions, each with the person's own lines, and the map that joins them
"""

import re
from datetime import date, timedelta

from src.analysis.ai_matcher import AIMatcher, meaning
from src.analysis.diagnostic_engine.evidence_match import Evidence, LabNames, _day_text
from src.analysis.imaging_findings import normalize_findings
from src.analysis.med_lab_mapping import raised_by_dose
from src.analysis.text_match import SOMETHING_ELSE, mentions, stated, stated_of_a_relative, tells_of_family
from src.local_llm import call_local_text_model, parse_json_array_from_text
from src.models import is_negated_status
from src.standardization.record_categories import lab_has_result, lab_result_text

# ---------------------------------------------------------------
#  CONDITION KNOWLEDGE BASE
# ---------------------------------------------------------------
# Each condition defines:
#   expected  - findings/symptoms/labs that support this diagnosis
#   rules_out - findings that make this diagnosis less likely. They are shown beside it and never
#               take it off the list: an early head scan is normal in many strokes
#   related   - commonly co-occurring conditions
#   category  - organ system grouping
#
# Pattern matching is case-insensitive substring/regex.

CONDITION_DB = {
    "congestive_heart_failure": {
        "label": "Congestive Heart Failure",
        "category": "cardiac",
        "expected": [
            "cardiomegaly", "ejection fraction reduced", "BNP elevated",
            "pulmonary edema", "pleural effusion", "peripheral edema",
            "shortness of breath", "dyspnea", "orthopnea",
            "jugular venous distension", "S3 gallop", "fatigue", "weight gain",
            "hepatomegaly",
        ],
        "rules_out": [
            "normal ejection fraction", "BNP normal",
        ],
        "related": [
            "coronary_artery_disease", "hypertension",
            "atrial_fibrillation", "renal_insufficiency",
        ],
    },
    "coronary_artery_disease": {
        "label": "Coronary Artery Disease",
        "category": "cardiac",
        "expected": [
            "chest pain", "angina", "ST depression", "ST elevation",
            "troponin elevated", "coronary stenosis", "atherosclerosis",
            "exertional dyspnea", "dyspnea", "diaphoresis", "nausea", "left arm pain",
            "jaw pain", "EKG abnormal",
        ],
        "rules_out": [
            "normal coronary angiography", "troponin normal",
        ],
        "related": [
            "congestive_heart_failure", "hypertension",
            "hyperlipidemia", "diabetes_type_2",
        ],
    },
    "atrial_fibrillation": {
        "label": "Atrial Fibrillation",
        "category": "cardiac",
        "expected": [
            "irregular rhythm", "palpitations", "atrial fibrillation",
            "rapid ventricular rate", "absent P waves",
            "irregularly irregular", "dizziness", "syncope",
        ],
        "rules_out": [
            "normal sinus rhythm",
        ],
        "related": [
            "congestive_heart_failure", "stroke",
            "hypertension", "hyperthyroidism",
        ],
    },
    "hypertension": {
        "label": "Hypertension",
        "category": "cardiac",
        "expected": [
            "elevated blood pressure", "hypertension", "high blood pressure",
            "headache", "left ventricular hypertrophy", "retinopathy",
            "proteinuria", "renal artery stenosis",
        ],
        "rules_out": [],
        "related": [
            "coronary_artery_disease", "congestive_heart_failure",
            "renal_insufficiency", "stroke",
        ],
    },
    "copd": {
        "label": "COPD",
        "category": "pulmonary",
        "expected": [
            "COPD", "emphysema", "chronic bronchitis", "FEV1 reduced",
            "hyperinflation", "barrel chest", "wheezing",
            "chronic cough", "sputum production", "dyspnea on exertion",
            "air trapping", "flattened diaphragm",
        ],
        "rules_out": [
            "normal spirometry", "FEV1 normal",
        ],
        "related": [
            "pulmonary_hypertension", "lung_cancer",
            "pneumonia",
        ],
    },
    "pneumonia": {
        "label": "Pneumonia",
        "category": "pulmonary",
        "expected": [
            "pneumonia", "consolidation", "infiltrate", "fever",
            "productive cough", "crackles", "leukocytosis",
            "pleuritic chest pain", "tachypnea", "hypoxia",
            "sputum culture positive",
        ],
        "rules_out": [
            "clear lung fields", "WBC normal",
        ],
        "related": [
            "copd", "sepsis", "pleural_effusion",
        ],
    },
    "pulmonary_embolism": {
        "label": "Pulmonary Embolism",
        "category": "pulmonary",
        "expected": [
            "pulmonary embolism", "PE", "D-dimer elevated",
            "tachycardia", "hypoxia", "pleuritic chest pain",
            "DVT", "deep vein thrombosis", "hemoptysis",
            "right heart strain", "saddle embolus",
        ],
        "rules_out": [
            "D-dimer normal", "negative CT angiography",
        ],
        "related": [
            "deep_vein_thrombosis", "atrial_fibrillation",
        ],
    },
    "cirrhosis": {
        "label": "Cirrhosis",
        "category": "hepatic",
        "expected": [
            "cirrhosis", "hepatic fibrosis", "ascites",
            "jaundice", "elevated bilirubin", "ALT elevated",
            "AST elevated", "portal hypertension", "varices",
            "spider angiomata", "coagulopathy", "INR elevated",
            "thrombocytopenia", "hepatomegaly", "splenomegaly",
        ],
        "rules_out": [
            "normal liver enzymes", "normal bilirubin",
        ],
        "related": [
            "hepatocellular_carcinoma", "portal_hypertension",
            "hepatic_encephalopathy",
        ],
    },
    "diabetes_type_2": {
        "label": "Type 2 Diabetes",
        "category": "endocrine",
        "expected": [
            "diabetes", "hyperglycemia", "HbA1c elevated",
            "glucose elevated", "polyuria", "polydipsia",
            "neuropathy", "retinopathy", "nephropathy",
            "insulin resistance", "metabolic syndrome",
        ],
        "rules_out": [
            "HbA1c normal", "fasting glucose normal",
        ],
        "related": [
            "hypertension", "hyperlipidemia",
            "coronary_artery_disease", "renal_insufficiency",
        ],
    },
    "renal_insufficiency": {
        "label": "Chronic Kidney Disease",
        "category": "renal",
        "expected": [
            "creatinine elevated", "BUN elevated", "GFR reduced",
            "proteinuria", "hematuria", "kidney disease",
            "renal insufficiency", "edema", "hypertension",
            "anemia", "electrolyte imbalance", "metabolic acidosis",
        ],
        "rules_out": [
            "creatinine normal", "GFR normal",
        ],
        "related": [
            "diabetes_type_2", "hypertension",
            "congestive_heart_failure",
        ],
    },
    "hypothyroidism": {
        "label": "Hypothyroidism",
        "category": "endocrine",
        "expected": [
            "TSH elevated", "T4 low", "hypothyroidism",
            "fatigue", "weight gain", "cold intolerance",
            "constipation", "dry skin", "bradycardia",
            "myxedema", "goiter",
        ],
        "rules_out": [
            "TSH normal", "T4 normal",
        ],
        "related": [
            "hyperlipidemia", "depression",
        ],
    },
    "hyperthyroidism": {
        "label": "Hyperthyroidism",
        "category": "endocrine",
        "expected": [
            "TSH suppressed", "T4 elevated", "T3 elevated",
            "hyperthyroidism", "tachycardia", "weight loss",
            "tremor", "heat intolerance", "exophthalmos",
            "goiter", "palpitations", "anxiety",
        ],
        "rules_out": [
            "TSH normal",
        ],
        "related": [
            "atrial_fibrillation", "osteoporosis",
        ],
    },
    "anemia": {
        "label": "Anemia",
        "category": "hematologic",
        "expected": [
            "anemia", "hemoglobin low", "hematocrit low", "fatigue", "pallor",
            "tachycardia", "dyspnea", "iron deficiency", "B12 deficiency",
            "MCV low", "MCV high",
        ],
        "rules_out": [
            "hemoglobin normal", "hematocrit normal",
        ],
        "related": [
            "renal_insufficiency", "cirrhosis",
            "gastrointestinal_bleeding",
        ],
    },
    "deep_vein_thrombosis": {
        "label": "Deep Vein Thrombosis",
        "category": "vascular",
        "expected": [
            "DVT", "deep vein thrombosis", "leg swelling",
            "calf pain", "D-dimer elevated", "Homan sign",
            "venous duplex positive", "unilateral edema",
        ],
        "rules_out": [
            "D-dimer normal", "negative venous duplex",
        ],
        "related": [
            "pulmonary_embolism",
        ],
    },
    "stroke": {
        "label": "Stroke / CVA",
        "category": "neurologic",
        "expected": [
            "stroke", "CVA", "cerebrovascular accident", "hemiparesis",
            "aphasia", "facial droop", "acute infarct",
            "intracranial hemorrhage", "ataxia", "dysarthria",
            "visual field deficit",
        ],
        "rules_out": [
            "normal MRI brain", "normal CT head",
        ],
        "related": [
            "atrial_fibrillation", "hypertension",
            "carotid_stenosis",
        ],
    },
    "lupus": {
        "label": "Systemic Lupus Erythematosus",
        "category": "autoimmune",
        "expected": [
            "lupus", "SLE", "ANA positive", "anti-dsDNA", "malar rash",
            "butterfly rash", "photosensitivity", "joint pain", "pleuritis",
            "pericarditis", "nephritis", "proteinuria", "leukopenia",
            "complement low", "C3 low", "C4 low",
        ],
        "rules_out": [
            "ANA negative",
        ],
        "related": [
            "renal_insufficiency", "anemia",
        ],
    },
    "rheumatoid_arthritis": {
        "label": "Rheumatoid Arthritis",
        "category": "autoimmune",
        "expected": [
            "rheumatoid arthritis", "RF positive",
            "anti-CCP positive", "joint swelling",
            "morning stiffness", "symmetric arthritis",
            "erosive changes", "ESR elevated", "CRP elevated",
            "rheumatoid nodules",
        ],
        "rules_out": [
            "RF negative", "anti-CCP negative",
        ],
        "related": [
            "osteoporosis", "anemia",
        ],
    },
    "sepsis": {
        "label": "Sepsis",
        "category": "infectious",
        "expected": [
            "sepsis", "bacteremia", "fever", "tachycardia", "hypotension",
            "leukocytosis", "lactic acid elevated", "blood culture positive",
            "altered mental status", "procalcitonin elevated",
        ],
        "rules_out": [
            "afebrile", "hemodynamically stable",
            "procalcitonin normal",
        ],
        "related": [
            "pneumonia", "urinary_tract_infection",
        ],
    },
    "pancreatitis": {
        "label": "Pancreatitis",
        "category": "gastrointestinal",
        "expected": [
            "pancreatitis", "lipase elevated", "amylase elevated",
            "epigastric pain", "nausea", "vomiting",
            "pancreatic inflammation", "peripancreatic fluid",
            "gallstones",
        ],
        "rules_out": [
            "lipase normal", "amylase normal",
        ],
        "related": [
            "cirrhosis", "gallstone_disease",
        ],
    },
    "osteoporosis": {
        "label": "Osteoporosis",
        "category": "musculoskeletal",
        "expected": [
            "osteoporosis", "osteopenia", "T-score low",
            "bone density decreased", "compression fracture",
            "vertebral fracture", "DEXA abnormal",
            "kyphosis", "height loss",
        ],
        "rules_out": [
            "T-score normal", "normal bone density",
        ],
        "related": [
            "hypothyroidism", "hyperthyroidism",
            "rheumatoid_arthritis",
        ],
    },

    # ── Expanded Conditions (v2.0) ────────────────────────────

    "sjogren_syndrome": {
        "label": "Sjogren's Syndrome",
        "category": "autoimmune",
        "expected": [
            "sjogren", "dry eyes", "dry mouth", "xerostomia",
            "keratoconjunctivitis sicca", "ANA positive", "anti-SSA",
            "anti-SSB", "Ro antibody", "La antibody", "parotid swelling",
            "fatigue", "joint pain",
        ],
        "rules_out": ["ANA negative", "anti-SSA negative"],
        "related": ["lupus", "rheumatoid_arthritis"],
    },
    "celiac_disease": {
        "label": "Celiac Disease",
        "category": "gastrointestinal",
        "expected": [
            "celiac", "anti-tTG positive", "anti-endomysial positive",
            "villous atrophy", "diarrhea", "bloating",
            "iron deficiency", "weight loss", "malabsorption",
            "dermatitis herpetiformis", "osteoporosis",
        ],
        "rules_out": ["anti-tTG negative", "normal duodenal biopsy"],
        "related": ["anemia", "osteoporosis", "hypothyroidism"],
    },
    "mast_cell_activation": {
        "label": "Mast Cell Activation Syndrome",
        "category": "autoimmune",
        "expected": [
            "MCAS", "mast cell", "tryptase elevated", "flushing",
            "urticaria", "hives", "anaphylaxis", "abdominal pain",
            "diarrhea", "tachycardia", "hypotension", "brain fog",
            "histamine intolerance", "angioedema", "wheezing", "dyspnea",
        ],
        "rules_out": ["tryptase normal"],
        "related": ["postural_orthostatic_tachycardia", "ehlers_danlos"],
    },
    "postural_orthostatic_tachycardia": {
        "label": "POTS",
        "category": "cardiac",
        "expected": [
            "POTS", "postural orthostatic tachycardia", "orthostatic intolerance",
            "tachycardia on standing", "dizziness", "lightheadedness",
            "syncope", "fatigue", "exercise intolerance",
            "blood pooling", "tilt table positive",
        ],
        "rules_out": ["normal tilt table"],
        "related": ["mast_cell_activation", "ehlers_danlos"],
    },
    "ehlers_danlos": {
        "label": "Ehlers-Danlos Syndrome",
        "category": "musculoskeletal",
        "expected": [
            "ehlers danlos", "EDS", "hypermobility", "joint laxity",
            "skin hyperextensibility", "easy bruising", "joint subluxation",
            "chronic pain", "fatigue",
        ],
        "rules_out": [],
        "related": ["postural_orthostatic_tachycardia", "mast_cell_activation"],
    },
    "fibromyalgia": {
        "label": "Fibromyalgia",
        "category": "musculoskeletal",
        "expected": [
            "fibromyalgia", "widespread pain", "tender points",
            "fatigue", "sleep disturbance", "cognitive dysfunction",
            "brain fog", "morning stiffness", "headache",
            "irritable bowel", "depression", "anxiety",
        ],
        "rules_out": [],
        "related": ["hypothyroidism", "depression", "chronic_fatigue_syndrome"],
    },
    "chronic_fatigue_syndrome": {
        "label": "Chronic Fatigue Syndrome / ME",
        "category": "autoimmune",
        "expected": [
            "chronic fatigue", "ME/CFS", "post-exertional malaise",
            "unrefreshing sleep", "cognitive impairment", "brain fog",
            "orthostatic intolerance", "sore throat",
            "lymph node tenderness", "muscle pain", "joint pain",
        ],
        "rules_out": [],
        "related": ["fibromyalgia", "postural_orthostatic_tachycardia"],
    },
    "multiple_sclerosis": {
        "label": "Multiple Sclerosis",
        "category": "neurologic",
        "expected": [
            "multiple sclerosis", "MS", "demyelination",
            "optic neuritis", "visual changes", "numbness",
            "tingling", "weakness", "spasticity", "fatigue",
            "oligoclonal bands", "white matter lesions",
            "MRI brain lesions", "Uhthoff phenomenon",
        ],
        "rules_out": ["normal MRI brain", "normal CSF"],
        "related": ["lupus"],
    },
    "ankylosing_spondylitis": {
        "label": "Ankylosing Spondylitis",
        "category": "musculoskeletal",
        "expected": [
            "ankylosing spondylitis", "HLA-B27 positive",
            "sacroiliitis", "back pain", "morning stiffness",
            "reduced spinal mobility", "uveitis", "enthesitis",
            "ESR elevated", "CRP elevated",
        ],
        "rules_out": ["HLA-B27 negative", "normal sacroiliac joints"],
        "related": ["ibd", "psoriatic_arthritis"],
    },
    "psoriatic_arthritis": {
        "label": "Psoriatic Arthritis",
        "category": "musculoskeletal",
        "expected": [
            "psoriatic arthritis", "psoriasis", "dactylitis",
            "sausage digits", "nail pitting", "enthesitis",
            "joint swelling", "asymmetric arthritis",
            "distal joint involvement", "ESR elevated",
        ],
        "rules_out": ["RF positive"],
        "related": ["ankylosing_spondylitis", "rheumatoid_arthritis"],
    },
    "gout": {
        "label": "Gout",
        "category": "musculoskeletal",
        "expected": [
            "gout", "uric acid elevated", "hyperuricemia",
            "podagra", "tophi", "joint swelling",
            "monosodium urate crystals", "acute monoarthritis",
            "red hot swollen joint", "first MTP joint",
        ],
        "rules_out": ["uric acid normal", "no crystals on aspiration"],
        "related": ["renal_insufficiency", "hypertension"],
    },
    "addison_disease": {
        "label": "Addison's Disease",
        "category": "endocrine",
        "expected": [
            "addison", "adrenal insufficiency", "cortisol low",
            "ACTH elevated", "hyperpigmentation", "fatigue",
            "weight loss", "hypotension", "hyponatremia",
            "hyperkalemia", "salt craving",
        ],
        "rules_out": ["cortisol normal", "normal ACTH stimulation test"],
        "related": ["hypothyroidism"],
    },
    "cushing_syndrome": {
        "label": "Cushing's Syndrome",
        "category": "endocrine",
        "expected": [
            "cushing", "cortisol elevated", "moon face",
            "buffalo hump", "central obesity", "striae",
            "hypertension", "hyperglycemia", "osteoporosis",
            "easy bruising", "muscle weakness",
        ],
        "rules_out": ["cortisol normal", "normal dexamethasone suppression"],
        "related": ["diabetes_type_2", "hypertension", "osteoporosis"],
    },
    "wilson_disease": {
        "label": "Wilson's Disease",
        "category": "hepatic",
        "expected": [
            "wilson", "ceruloplasmin low", "copper elevated",
            "Kayser-Fleischer rings", "liver disease", "tremor", "dysarthria",
            "hepatitis", "cirrhosis", "hemolytic anemia",
        ],
        "rules_out": ["ceruloplasmin normal", "copper normal"],
        "related": ["cirrhosis"],
    },
    "hemochromatosis": {
        "label": "Hemochromatosis",
        "category": "hepatic",
        "expected": [
            "hemochromatosis", "iron overload", "ferritin elevated",
            "transferrin saturation elevated", "bronze skin",
            "diabetes", "liver disease", "cirrhosis",
            "arthropathy", "cardiomyopathy", "HFE gene mutation",
        ],
        "rules_out": ["ferritin normal", "transferrin saturation normal"],
        "related": ["cirrhosis", "diabetes_type_2"],
    },
    "antiphospholipid_syndrome": {
        "label": "Antiphospholipid Syndrome",
        "category": "autoimmune",
        "expected": [
            "antiphospholipid", "lupus anticoagulant",
            "anticardiolipin antibody", "anti-beta2 glycoprotein",
            "recurrent thrombosis", "DVT", "PE",
            "pregnancy loss", "thrombocytopenia", "livedo reticularis",
        ],
        "rules_out": [],
        "related": ["lupus", "deep_vein_thrombosis", "pulmonary_embolism"],
    },
    "ibd": {
        "label": "Inflammatory Bowel Disease",
        "category": "gastrointestinal",
        "expected": [
            "crohn", "ulcerative colitis", "inflammatory bowel",
            "bloody diarrhea", "abdominal pain", "weight loss",
            "fistula", "stricture", "perianal disease",
            "ESR elevated", "CRP elevated", "anemia",
            "calprotectin elevated",
        ],
        "rules_out": ["normal colonoscopy", "calprotectin normal"],
        "related": ["ankylosing_spondylitis", "anemia", "celiac_disease"],
    },
    "irritable_bowel_syndrome": {
        "label": "Irritable Bowel Syndrome",
        "category": "gastrointestinal",
        "expected": [
            "IBS", "irritable bowel", "abdominal pain",
            "bloating", "altered bowel habits", "constipation",
            "diarrhea", "mucus in stool",
        ],
        "rules_out": ["bloody diarrhea", "calprotectin elevated", "weight loss"],
        "related": ["fibromyalgia", "celiac_disease"],
    },
    "gerd": {
        "label": "GERD",
        "category": "gastrointestinal",
        "expected": [
            "GERD", "acid reflux", "heartburn", "regurgitation",
            "esophagitis", "Barrett esophagus", "dysphagia",
            "chronic cough", "hoarseness", "chest pain",
        ],
        "rules_out": ["normal upper endoscopy", "normal pH study"],
        "related": ["asthma"],
    },
    "asthma": {
        "label": "Asthma",
        "category": "pulmonary",
        "expected": [
            "asthma", "wheezing", "bronchospasm",
            "cough", "dyspnea", "chest tightness",
            "reversible airway obstruction", "peak flow reduced",
            "eosinophilia", "allergic rhinitis",
        ],
        "rules_out": ["normal spirometry", "irreversible obstruction"],
        "related": ["copd", "gerd"],
    },
    "sleep_apnea": {
        "label": "Obstructive Sleep Apnea",
        "category": "pulmonary",
        "expected": [
            "sleep apnea", "OSA", "snoring", "daytime sleepiness",
            "witnessed apneas", "AHI elevated", "obesity",
            "hypertension", "morning headache", "fatigue",
            "nocturia",
        ],
        "rules_out": ["normal sleep study", "AHI normal"],
        "related": ["hypertension", "atrial_fibrillation", "diabetes_type_2"],
    },
    "depression": {
        "label": "Major Depression",
        "category": "psychiatric",
        "expected": [
            "depression", "depressed mood", "anhedonia",
            "insomnia", "hypersomnia", "weight change",
            "fatigue", "poor concentration", "suicidal ideation",
            "PHQ-9 elevated", "psychomotor retardation",
        ],
        "rules_out": [],
        "related": ["hypothyroidism", "fibromyalgia", "chronic_fatigue_syndrome"],
    },
    "vitamin_d_deficiency": {
        "label": "Vitamin D Deficiency",
        "category": "endocrine",
        "expected": [
            "vitamin D low", "vitamin D deficiency", "25-OH vitamin D low",
            "bone pain", "muscle weakness", "fatigue",
            "osteoporosis", "osteomalacia", "frequent infections",
        ],
        "rules_out": ["vitamin D normal"],
        "related": ["osteoporosis", "depression", "fibromyalgia"],
    },

    # ── Expanded v2.0b: Oncologic ─────────────────────────────

    "breast_cancer": {
        "label": "Breast Cancer",
        "category": "oncologic",
        "expected": [
            "breast mass", "breast lump", "mammogram abnormal",
            "breast biopsy positive", "BRCA positive",
            "axillary lymphadenopathy", "nipple discharge", "skin retraction",
            "peau d'orange",
        ],
        "rules_out": ["benign breast biopsy", "mammogram normal"],
        "related": ["ovarian_cancer"],
    },
    "lung_cancer": {
        "label": "Lung Cancer",
        "category": "oncologic",
        "expected": [
            "lung mass", "lung nodule", "lung cancer", "NSCLC", "SCLC",
            "hemoptysis", "chronic cough", "weight loss", "chest pain",
            "pleural effusion", "mediastinal lymphadenopathy", "PET positive",
        ],
        "rules_out": ["benign lung nodule", "stable nodule"],
        "related": ["copd", "pulmonary_embolism"],
    },
    "colorectal_cancer": {
        "label": "Colorectal Cancer",
        "category": "oncologic",
        "expected": [
            "colorectal cancer", "colon cancer", "rectal mass",
            "rectal bleeding", "CEA elevated", "iron deficiency anemia",
            "change in bowel habits", "weight loss", "colon polyp",
        ],
        "rules_out": ["normal colonoscopy", "CEA normal"],
        "related": ["ibd", "anemia"],
    },
    "prostate_cancer": {
        "label": "Prostate Cancer",
        "category": "oncologic",
        "expected": [
            "prostate cancer", "PSA elevated", "Gleason score",
            "prostate nodule", "urinary obstruction", "bone metastases",
            "hematuria", "elevated alkaline phosphatase",
        ],
        "rules_out": ["PSA normal", "benign prostate biopsy"],
        "related": ["renal_insufficiency"],
    },
    "pancreatic_cancer": {
        "label": "Pancreatic Cancer",
        "category": "oncologic",
        "expected": [
            "pancreatic mass", "pancreatic cancer", "CA 19-9 elevated",
            "painless jaundice", "weight loss", "new onset diabetes",
            "Courvoisier sign", "back pain", "steatorrhea",
        ],
        "rules_out": [],
        "related": ["pancreatitis", "diabetes_type_2"],
    },
    "lymphoma": {
        "label": "Lymphoma",
        "category": "oncologic",
        "expected": [
            "lymphoma", "lymphadenopathy", "night sweats", "weight loss",
            "fever", "splenomegaly", "LDH elevated", "PET avid nodes",
            "Reed-Sternberg cells",
        ],
        "rules_out": ["benign lymph node biopsy"],
        "related": ["anemia", "sepsis"],
    },
    "leukemia": {
        "label": "Leukemia",
        "category": "oncologic",
        "expected": [
            "leukemia", "WBC elevated", "blast cells", "pancytopenia",
            "bone marrow biopsy abnormal", "splenomegaly", "fatigue",
            "easy bruising", "recurrent infections", "Philadelphia chromosome",
            "flow cytometry abnormal",
        ],
        "rules_out": ["normal bone marrow biopsy"],
        "related": ["anemia", "sepsis"],
    },
    "multiple_myeloma": {
        "label": "Multiple Myeloma",
        "category": "oncologic",
        "expected": [
            "multiple myeloma", "M protein", "SPEP abnormal",
            "lytic bone lesions", "hypercalcemia", "anemia",
            "renal insufficiency", "Bence Jones protein",
            "bone marrow plasma cells", "elevated beta-2 microglobulin",
        ],
        "rules_out": ["normal SPEP", "normal bone marrow"],
        "related": ["renal_insufficiency", "anemia", "osteoporosis"],
    },
    "melanoma": {
        "label": "Melanoma",
        "category": "oncologic",
        "expected": [
            "melanoma", "atypical mole", "asymmetric lesion",
            "irregular borders", "color variation", "diameter >6mm",
            "sentinel lymph node positive", "Breslow depth", "LDH elevated",
        ],
        "rules_out": ["benign skin biopsy"],
        "related": [],
    },
    "thyroid_cancer": {
        "label": "Thyroid Cancer",
        "category": "oncologic",
        "expected": [
            "thyroid cancer", "thyroid nodule", "FNA suspicious",
            "thyroglobulin elevated", "cervical lymphadenopathy", "hoarseness",
            "calcitonin elevated",
        ],
        "rules_out": ["benign FNA", "benign thyroid nodule"],
        "related": ["hypothyroidism", "hyperthyroidism"],
    },

    # ── Expanded v2.0b: More Neurologic ───────────────────────

    "parkinsons_disease": {
        "label": "Parkinson's Disease",
        "category": "neurologic",
        "expected": [
            "parkinson", "tremor", "resting tremor", "bradykinesia",
            "rigidity", "cogwheel rigidity", "shuffling gait",
            "postural instability", "masked facies", "micrographia",
        ],
        "rules_out": ["normal DaTscan"],
        "related": ["depression", "dementia"],
    },
    "dementia": {
        "label": "Dementia / Alzheimer's",
        "category": "neurologic",
        "expected": [
            "dementia", "alzheimer", "memory loss", "cognitive decline",
            "MMSE low", "MoCA low", "hippocampal atrophy",
            "amyloid PET positive", "disorientation", "aphasia",
        ],
        "rules_out": ["normal cognitive testing", "MMSE normal"],
        "related": ["parkinsons_disease", "depression"],
    },
    "als": {
        "label": "Amyotrophic Lateral Sclerosis",
        "category": "neurologic",
        "expected": [
            "ALS", "motor neuron disease", "upper motor neuron signs",
            "lower motor neuron signs", "fasciculations", "muscle wasting",
            "bulbar symptoms", "dysphagia", "dysarthria",
            "EMG denervation", "progressive weakness",
        ],
        "rules_out": ["normal EMG"],
        "related": [],
    },
    "myasthenia_gravis": {
        "label": "Myasthenia Gravis",
        "category": "neurologic",
        "expected": [
            "myasthenia gravis", "acetylcholine receptor antibodies",
            "ptosis", "diplopia", "fatigable weakness",
            "bulbar weakness", "dysphagia", "positive edrophonium test",
            "thymoma", "decremental response on EMG",
        ],
        "rules_out": ["AChR antibodies negative", "normal EMG"],
        "related": [],
    },
    "guillain_barre": {
        "label": "Guillain-Barre Syndrome",
        "category": "neurologic",
        "expected": [
            "guillain barre", "ascending weakness", "areflexia",
            "albuminocytologic dissociation", "CSF protein elevated",
            "nerve conduction abnormal", "respiratory failure",
            "preceding infection", "symmetric weakness",
        ],
        "rules_out": ["normal nerve conduction", "normal CSF"],
        "related": [],
    },
    "epilepsy": {
        "label": "Epilepsy",
        "category": "neurologic",
        "expected": [
            "epilepsy", "seizure", "convulsion", "EEG abnormal",
            "epileptiform discharges", "tonic-clonic", "absence seizure",
            "postictal state", "aura",
        ],
        "rules_out": ["normal EEG", "single provoked seizure"],
        "related": ["stroke"],
    },
    "migraine": {
        "label": "Migraine",
        "category": "neurologic",
        "expected": [
            "migraine", "unilateral headache", "pulsating headache",
            "photophobia", "phonophobia", "nausea with headache", "aura",
            "visual disturbance",
        ],
        "rules_out": ["normal MRI brain", "thunderclap headache"],
        "related": ["depression"],
    },
    "meningitis": {
        "label": "Meningitis",
        "category": "infectious",
        "expected": [
            "meningitis", "neck stiffness", "nuchal rigidity",
            "Kernig sign", "Brudzinski sign", "photophobia",
            "fever", "headache", "altered mental status",
            "CSF pleocytosis", "CSF glucose low",
        ],
        "rules_out": ["normal CSF", "normal lumbar puncture"],
        "related": ["sepsis"],
    },

    # ── Expanded v2.0b: More Cardiac ──────────────────────────

    "aortic_stenosis": {
        "label": "Aortic Stenosis",
        "category": "cardiac",
        "expected": [
            "aortic stenosis", "systolic murmur", "crescendo-decrescendo",
            "syncope", "angina", "heart failure", "reduced valve area",
            "aortic valve calcification", "pressure gradient elevated",
        ],
        "rules_out": ["normal echocardiogram", "normal valve area"],
        "related": ["congestive_heart_failure"],
    },
    "pericarditis": {
        "label": "Pericarditis",
        "category": "cardiac",
        "expected": [
            "pericarditis", "pleuritic chest pain", "friction rub",
            "diffuse ST elevation", "PR depression", "pericardial effusion",
            "tamponade", "Beck triad", "troponin elevated",
        ],
        "rules_out": ["normal echocardiogram"],
        "related": ["lupus"],
    },
    "endocarditis": {
        "label": "Endocarditis",
        "category": "infectious",
        "expected": [
            "endocarditis", "vegetation", "blood culture positive",
            "new murmur", "fever", "Osler nodes", "Janeway lesions",
            "splinter hemorrhages",
        ],
        "rules_out": ["negative blood cultures", "normal echocardiogram"],
        "related": ["sepsis"],
    },
    "cardiomyopathy": {
        "label": "Cardiomyopathy",
        "category": "cardiac",
        "expected": [
            "cardiomyopathy", "ejection fraction reduced",
            "ventricular dilation", "heart failure", "arrhythmia", "dyspnea",
            "BNP elevated", "cardiac MRI abnormal",
        ],
        "rules_out": ["normal echocardiogram", "normal ejection fraction"],
        "related": ["congestive_heart_failure", "atrial_fibrillation"],
    },
    "aortic_dissection": {
        "label": "Aortic Dissection",
        "category": "vascular",
        "expected": [
            "aortic dissection", "tearing chest pain", "back pain",
            "blood pressure differential", "widened mediastinum",
            "intimal flap", "aortic regurgitation", "D-dimer elevated",
        ],
        "rules_out": ["normal CT angiography", "normal aorta"],
        "related": ["hypertension"],
    },

    # ── Expanded v2.0b: More Pulmonary ────────────────────────

    "pulmonary_fibrosis": {
        "label": "Pulmonary Fibrosis / ILD",
        "category": "pulmonary",
        "expected": [
            "pulmonary fibrosis", "interstitial lung disease", "ILD",
            "honeycombing", "ground glass opacities", "restrictive pattern",
            "FVC reduced", "DLCO reduced", "velcro crackles",
            "progressive dyspnea", "clubbing",
        ],
        "rules_out": ["normal HRCT", "normal spirometry"],
        "related": ["rheumatoid_arthritis", "scleroderma"],
    },
    "sarcoidosis": {
        "label": "Sarcoidosis",
        "category": "autoimmune",
        "expected": [
            "sarcoidosis", "bilateral hilar lymphadenopathy",
            "non-caseating granulomas", "ACE elevated", "erythema nodosum",
            "uveitis", "hypercalcemia", "pulmonary infiltrates", "fatigue",
            "joint pain",
        ],
        "rules_out": ["caseating granulomas", "positive AFB"],
        "related": ["hypercalcemia", "pulmonary_fibrosis"],
    },
    "tuberculosis": {
        "label": "Tuberculosis",
        "category": "infectious",
        "expected": [
            "tuberculosis", "TB", "cavitary lesion", "positive PPD",
            "positive QuantiFERON", "night sweats", "weight loss",
            "chronic cough", "hemoptysis", "AFB positive",
            "apical infiltrate",
        ],
        "rules_out": ["negative PPD", "negative QuantiFERON", "AFB negative"],
        "related": ["pneumonia"],
    },
    "pulmonary_hypertension": {
        "label": "Pulmonary Hypertension",
        "category": "pulmonary",
        "expected": [
            "pulmonary hypertension", "PASP elevated", "dyspnea on exertion",
            "right ventricular hypertrophy", "tricuspid regurgitation",
            "peripheral edema", "BNP elevated", "exercise intolerance",
        ],
        "rules_out": ["normal PASP", "normal right heart cath"],
        "related": ["copd", "congestive_heart_failure", "scleroderma"],
    },

    # ── Expanded v2.0b: More Renal ────────────────────────────

    "nephrotic_syndrome": {
        "label": "Nephrotic Syndrome",
        "category": "renal",
        "expected": [
            "nephrotic syndrome", "proteinuria >3.5g", "hypoalbuminemia",
            "edema", "hyperlipidemia", "lipiduria", "oval fat bodies",
            "albumin low", "protein/creatinine ratio elevated",
        ],
        "rules_out": ["proteinuria absent", "albumin normal"],
        "related": ["renal_insufficiency", "deep_vein_thrombosis"],
    },
    "nephrolithiasis": {
        "label": "Kidney Stones",
        "category": "renal",
        "expected": [
            "kidney stone", "nephrolithiasis", "renal calculus", "flank pain",
            "hematuria", "hydronephrosis", "ureteral obstruction",
            "colicky pain",
        ],
        "rules_out": ["no hydronephrosis", "no stone on CT"],
        "related": ["gout", "renal_insufficiency"],
    },
    "polycystic_kidney": {
        "label": "Polycystic Kidney Disease",
        "category": "renal",
        "expected": [
            "polycystic kidney", "PKD", "bilateral renal cysts",
            "enlarged kidneys", "flank pain", "hematuria", "hypertension",
            "liver cysts",
        ],
        "rules_out": ["normal renal ultrasound"],
        "related": ["renal_insufficiency", "hypertension"],
    },

    # ── Expanded v2.0b: More Autoimmune ───────────────────────

    "scleroderma": {
        "label": "Systemic Sclerosis / Scleroderma",
        "category": "autoimmune",
        "expected": [
            "scleroderma", "systemic sclerosis", "skin thickening",
            "Raynaud phenomenon", "sclerodactyly", "anti-Scl-70",
            "anti-centromere", "GERD", "pulmonary fibrosis",
            "digital ulcers", "calcinosis",
        ],
        "rules_out": ["ANA negative"],
        "related": ["pulmonary_fibrosis", "pulmonary_hypertension"],
    },
    "dermatomyositis": {
        "label": "Dermatomyositis / Polymyositis",
        "category": "autoimmune",
        "expected": [
            "dermatomyositis", "polymyositis", "proximal muscle weakness",
            "CK elevated", "heliotrope rash", "Gottron papules",
            "shawl sign", "anti-Jo-1", "anti-Mi-2",
            "EMG myopathic", "dysphagia",
        ],
        "rules_out": ["CK normal", "normal EMG"],
        "related": ["lung_cancer", "scleroderma"],
    },
    "vasculitis_anca": {
        "label": "ANCA Vasculitis",
        "category": "autoimmune",
        "expected": [
            "vasculitis", "ANCA positive", "c-ANCA", "p-ANCA", "sinusitis",
            "pulmonary hemorrhage", "glomerulonephritis", "skin purpura",
            "mononeuritis multiplex",
        ],
        "rules_out": ["ANCA negative"],
        "related": ["renal_insufficiency"],
    },
    "behcet_disease": {
        "label": "Behcet's Disease",
        "category": "autoimmune",
        "expected": [
            "behcet", "oral ulcers", "genital ulcers", "uveitis", "pathergy",
            "erythema nodosum", "arthritis", "deep vein thrombosis",
        ],
        "rules_out": [],
        "related": ["deep_vein_thrombosis", "lupus"],
    },

    # ── Expanded v2.0b: More Hematologic ──────────────────────

    "polycythemia_vera": {
        "label": "Polycythemia Vera",
        "category": "hematologic",
        "expected": [
            "polycythemia vera", "hemoglobin elevated", "hematocrit elevated",
            "JAK2 positive", "erythrocytosis", "splenomegaly",
            "pruritus after bathing", "thrombosis", "headache",
        ],
        "rules_out": ["JAK2 negative", "hemoglobin normal"],
        "related": ["deep_vein_thrombosis"],
    },
    "sickle_cell": {
        "label": "Sickle Cell Disease",
        "category": "hematologic",
        "expected": [
            "sickle cell", "hemoglobin S", "vaso-occlusive crisis",
            "chronic hemolytic anemia", "splenic sequestration",
            "acute chest syndrome", "dactylitis", "avascular necrosis",
            "reticulocyte elevated", "sickle cells on smear",
        ],
        "rules_out": ["normal hemoglobin electrophoresis"],
        "related": ["anemia", "pulmonary_embolism"],
    },
    "ttp": {
        "label": "Thrombotic Thrombocytopenic Purpura",
        "category": "hematologic",
        "expected": [
            "TTP", "thrombocytopenia", "microangiopathic hemolytic anemia",
            "schistocytes", "LDH elevated", "renal impairment",
            "altered mental status", "fever", "ADAMTS13 deficient",
        ],
        "rules_out": ["ADAMTS13 normal", "no schistocytes"],
        "related": ["anemia", "renal_insufficiency"],
    },
    "hemophilia": {
        "label": "Hemophilia",
        "category": "hematologic",
        "expected": [
            "hemophilia", "factor VIII deficiency", "factor IX deficiency",
            "prolonged PTT", "hemarthrosis", "easy bruising",
            "bleeding episodes",
        ],
        "rules_out": ["normal PTT", "normal factor levels"],
        "related": ["deep_vein_thrombosis"],
    },

    # ── Expanded v2.0b: More Infectious ───────────────────────

    "hiv": {
        "label": "HIV / AIDS",
        "category": "infectious",
        "expected": [
            "HIV", "AIDS", "CD4 low", "viral load detectable", "weight loss",
            "lymphadenopathy", "oral candidiasis", "Kaposi sarcoma",
            "PCP pneumonia",
        ],
        "rules_out": ["HIV negative", "undetectable viral load"],
        "related": ["tuberculosis", "lymphoma"],
    },
    "hepatitis_b": {
        "label": "Hepatitis B",
        "category": "infectious",
        "expected": [
            "hepatitis B", "HBsAg positive", "HBV DNA detectable",
            "ALT elevated", "AST elevated", "jaundice", "cirrhosis",
        ],
        "rules_out": ["HBsAg negative", "HBV DNA undetectable"],
        "related": ["cirrhosis"],
    },
    "hepatitis_c": {
        "label": "Hepatitis C",
        "category": "infectious",
        "expected": [
            "hepatitis C", "HCV antibody positive", "HCV RNA detectable",
            "ALT elevated", "cirrhosis", "cryoglobulinemia", "liver fibrosis",
        ],
        "rules_out": ["HCV antibody negative", "HCV RNA undetectable"],
        "related": ["cirrhosis"],
    },
    "lyme_disease": {
        "label": "Lyme Disease",
        "category": "infectious",
        "expected": [
            "lyme disease", "erythema migrans", "bull's eye rash", "tick bite",
            "arthritis", "facial palsy", "Lyme antibody positive",
            "Western blot positive", "fatigue", "muscle pain",
        ],
        "rules_out": ["Lyme antibody negative"],
        "related": ["rheumatoid_arthritis", "fibromyalgia"],
    },

    # ── Expanded v2.0b: More GI ───────────────────────────────

    "diverticulitis": {
        "label": "Diverticulitis",
        "category": "gastrointestinal",
        "expected": [
            "diverticulitis", "left lower quadrant pain", "fever",
            "leukocytosis", "pericolic fat stranding", "diverticulosis",
            "change in bowel habits",
        ],
        "rules_out": ["normal CT abdomen"],
        "related": ["colorectal_cancer"],
    },
    "peptic_ulcer": {
        "label": "Peptic Ulcer Disease",
        "category": "gastrointestinal",
        "expected": [
            "peptic ulcer", "gastric ulcer", "duodenal ulcer",
            "epigastric pain", "H. pylori positive", "GI bleeding",
            "melena", "hematemesis", "NSAID use",
        ],
        "rules_out": ["normal endoscopy", "H. pylori negative"],
        "related": ["gerd"],
    },
    "cholecystitis": {
        "label": "Cholecystitis",
        "category": "gastrointestinal",
        "expected": [
            "cholecystitis", "gallstones", "right upper quadrant pain",
            "Murphy sign", "gallbladder wall thickening",
            "pericholecystic fluid", "fever", "leukocytosis",
        ],
        "rules_out": ["normal gallbladder ultrasound"],
        "related": ["pancreatitis"],
    },

    # ── Expanded v2.0b: More Endocrine ────────────────────────

    "pheochromocytoma": {
        "label": "Pheochromocytoma",
        "category": "endocrine",
        "expected": [
            "pheochromocytoma", "catecholamines elevated",
            "metanephrines elevated", "adrenal mass",
            "episodic hypertension", "headache", "diaphoresis",
            "palpitations", "tachycardia",
        ],
        "rules_out": ["metanephrines normal", "no adrenal mass"],
        "related": ["hypertension"],
    },
    "hyperparathyroidism": {
        "label": "Hyperparathyroidism",
        "category": "endocrine",
        "expected": [
            "hyperparathyroidism", "calcium elevated", "PTH elevated",
            "kidney stones", "bone pain", "osteoporosis", "abdominal pain",
            "parathyroid adenoma",
        ],
        "rules_out": ["calcium normal", "PTH normal"],
        "related": ["osteoporosis", "nephrolithiasis"],
    },
    "pcos": {
        "label": "Polycystic Ovary Syndrome",
        "category": "endocrine",
        "expected": [
            "PCOS", "polycystic ovaries", "oligomenorrhea",
            "amenorrhea", "hirsutism", "acne", "insulin resistance",
            "testosterone elevated", "LH/FSH ratio elevated", "obesity",
        ],
        "rules_out": ["normal testosterone", "regular menses"],
        "related": ["diabetes_type_2", "metabolic_syndrome"],
    },
    "acromegaly": {
        "label": "Acromegaly",
        "category": "endocrine",
        "expected": [
            "acromegaly", "growth hormone elevated", "IGF-1 elevated",
            "pituitary adenoma", "coarsened features",
            "enlarged hands and feet", "jaw enlargement",
            "visual field defect", "carpal tunnel", "sleep apnea",
        ],
        "rules_out": ["IGF-1 normal", "normal pituitary MRI"],
        "related": ["diabetes_type_2", "sleep_apnea"],
    },
    "diabetes_insipidus": {
        "label": "Diabetes Insipidus",
        "category": "endocrine",
        "expected": [
            "diabetes insipidus", "polyuria", "polydipsia",
            "urine specific gravity low", "urine osmolality low",
            "serum osmolality elevated", "hypernatremia",
            "water deprivation test abnormal",
        ],
        "rules_out": ["normal urine osmolality", "normal serum sodium"],
        "related": [],
    },

    # ── Expanded v2.0b: More Musculoskeletal ──────────────────

    "osteoarthritis": {
        "label": "Osteoarthritis",
        "category": "musculoskeletal",
        "expected": [
            "osteoarthritis", "joint space narrowing", "osteophytes",
            "crepitus", "morning stiffness", "joint pain", "Heberden nodes",
            "Bouchard nodes", "weight bearing pain",
        ],
        "rules_out": ["RF positive", "inflammatory markers elevated"],
        "related": ["obesity"],
    },
    "polymyalgia_rheumatica": {
        "label": "Polymyalgia Rheumatica",
        "category": "musculoskeletal",
        "expected": [
            "polymyalgia rheumatica", "shoulder girdle pain", "hip girdle pain",
            "morning stiffness", "ESR elevated", "CRP elevated", "age >50",
            "rapid response to steroids",
        ],
        "rules_out": ["ESR normal", "age <50"],
        "related": ["giant_cell_arteritis"],
    },
    "giant_cell_arteritis": {
        "label": "Giant Cell Arteritis",
        "category": "vascular",
        "expected": [
            "giant cell arteritis", "temporal arteritis", "temporal headache",
            "jaw claudication", "visual loss", "ESR elevated",
            "temporal artery biopsy positive", "scalp tenderness",
        ],
        "rules_out": ["ESR normal", "negative temporal biopsy"],
        "related": ["polymyalgia_rheumatica", "stroke"],
    },

    # ── Expanded v2.0b: Psychiatric ───────────────────────────

    "bipolar_disorder": {
        "label": "Bipolar Disorder",
        "category": "psychiatric",
        "expected": [
            "bipolar", "mania", "hypomania", "mood episodes", "grandiosity",
            "decreased sleep", "pressured speech", "racing thoughts",
            "depressive episodes",
        ],
        "rules_out": [],
        "related": ["depression"],
    },
    "anxiety_disorder": {
        "label": "Generalized Anxiety Disorder",
        "category": "psychiatric",
        "expected": [
            "anxiety", "generalized anxiety", "GAD-7 elevated",
            "excessive worry", "restlessness", "muscle tension",
            "insomnia", "difficulty concentrating", "palpitations",
        ],
        "rules_out": [],
        "related": ["depression", "hyperthyroidism"],
    },

    # ── Expanded v2.0b: Rare but Important ────────────────────

    "amyloidosis": {
        "label": "Amyloidosis",
        "category": "autoimmune",
        "expected": [
            "amyloidosis", "amyloid deposits", "Congo red positive",
            "nephrotic syndrome", "restrictive cardiomyopathy",
            "macroglossia", "hepatomegaly", "neuropathy",
            "proteinuria", "SPEP abnormal",
        ],
        "rules_out": ["negative Congo red stain"],
        "related": ["multiple_myeloma", "congestive_heart_failure"],
    },
    "porphyria": {
        "label": "Porphyria",
        "category": "genetic",
        "expected": [
            "porphyria", "porphobilinogen elevated", "ALA elevated",
            "abdominal pain", "neuropathy", "photosensitivity",
            "blistering skin", "dark urine", "port-wine urine",
        ],
        "rules_out": ["porphyrins normal"],
        "related": [],
    },
    "marfan_syndrome": {
        "label": "Marfan Syndrome",
        "category": "genetic",
        "expected": [
            "marfan", "tall stature", "arachnodactyly",
            "lens subluxation", "aortic root dilation",
            "mitral valve prolapse", "pectus excavatum",
            "scoliosis", "FBN1 mutation", "joint hypermobility",
        ],
        "rules_out": ["normal aortic root", "FBN1 negative"],
        "related": ["ehlers_danlos", "aortic_dissection"],
    },
    "hemolytic_uremic_syndrome": {
        "label": "Hemolytic Uremic Syndrome",
        "category": "hematologic",
        "expected": [
            "HUS", "hemolytic uremic syndrome", "hemolytic anemia",
            "thrombocytopenia", "renal failure", "schistocytes",
            "bloody diarrhea", "E. coli O157:H7", "LDH elevated",
        ],
        "rules_out": ["no schistocytes", "normal renal function"],
        "related": ["ttp", "renal_insufficiency"],
    },
    "mastocytosis": {
        "label": "Systemic Mastocytosis",
        "category": "hematologic",
        "expected": [
            "mastocytosis", "tryptase elevated", "urticaria pigmentosa",
            "mast cell infiltration", "anaphylaxis", "bone marrow mast cells",
            "KIT D816V mutation", "hepatosplenomegaly",
        ],
        "rules_out": ["tryptase normal", "no mast cell infiltration"],
        "related": ["mast_cell_activation"],
    },
}

# Severity weight multipliers for scoring
SEVERITY_WEIGHTS = {
    "critical": 3.0,
    "high": 2.0,
    "moderate": 1.5,
    "low": 1.0,
    "info": 0.5,
}

# Category colors for frontend rendering
CATEGORY_COLORS = {
    "cardiac": "#e74c3c",
    "pulmonary": "#3498db",
    "hepatic": "#f39c12",
    "endocrine": "#9b59b6",
    "renal": "#1abc9c",
    "hematologic": "#e67e22",
    "vascular": "#c0392b",
    "neurologic": "#8e44ad",
    "autoimmune": "#2ecc71",
    "infectious": "#d35400",
    "gastrointestinal": "#f1c40f",
    "musculoskeletal": "#7f8c8d",
    "oncologic": "#c0392b",
    "psychiatric": "#a29bfe",
    "genetic": "#fd79a8",
    "dermatologic": "#fdcb6e",
    "ophthalmologic": "#74b9ff",
    "other": "#95a5a6",
}

# A condition is worth asking about from this many findings on, each in an entry of its own,
# and only when one of them is not an everyday one. Both rules are the app's own: no doctor
# has checked them.
ENOUGH_FINDINGS = 3

# So many people have these, for so many reasons, that they point at nothing by themselves.
EVERYDAY = {meaning(finding) for finding in (
    "fatigue", "weakness", "muscle weakness", "fever", "weight gain", "weight loss", "weight change",
    "headache", "migraine", "nausea with headache", "dizziness", "lightheadedness", "ataxia", "visual disturbance",
    "back pain", "joint pain", "arthralgia", "muscle pain", "myalgia", "muscle tension", "chronic pain",
    "numbness", "tingling", "cough", "sore throat", "dyspnea", "palpitations", "tachycardia", "diaphoresis", "polyuria",
    "abdominal pain", "nausea", "vomiting", "heartburn", "bloating", "diarrhea", "constipation",
    "insomnia", "sleep disturbance", "decreased sleep", "restlessness", "brain fog",
    "difficulty concentrating", "poor concentration", "anxiety", "depression",
    "dry skin", "dry eyes", "dry mouth",
    "hypertension", "obesity", "diabetes", "hyperglycemia", "glucose elevated", "hyperlipidemia",
    "CRP elevated", "ESR elevated", "WBC elevated", "recurrent infections",
)}

# Conditions whose findings can be an emergency: "ask at your next visit" would be the wrong advice.
# 911 or the emergency room: CDC on stroke, heart attack, a first seizure, sepsis and hemolytic uremic
# syndrome; MedlinePlus on lung clots, aortic dissection, meningitis, Guillain-Barre and anaphylaxis; Cleveland Clinic on
# TTP. A doctor at once: NHLBI on leg clots; NIDDK on pancreatitis and gallbladder attacks; MedlinePlus on
# endocarditis, pericarditis, diverticulitis, pneumonia, heart failure, atrial fibrillation, bleeding ulcers,
# asthma and myasthenia gravis; RNIB on giant cell arteritis. SAMHSA: 988.
_NEW = "If any of this is new or came on suddenly, don't wait for an appointment. "
RIGHT_AWAY = {
    **dict.fromkeys(("stroke", "coronary_artery_disease", "pulmonary_embolism", "aortic_dissection", "sepsis",
                     "meningitis", "epilepsy", "guillain_barre", "ttp", "hemolytic_uremic_syndrome",
                     "mast_cell_activation"),
                    _NEW + "Call 911."),
    **dict.fromkeys(("deep_vein_thrombosis", "giant_cell_arteritis", "endocarditis", "pericarditis", "pancreatitis",
                     "cholecystitis", "diverticulitis", "pneumonia", "congestive_heart_failure",
                     "atrial_fibrillation", "peptic_ulcer", "asthma", "myasthenia_gravis"),
                    _NEW + "Call a doctor the same day, or 911 if it is severe."),
    **dict.fromkeys(("depression", "bipolar_disorder"),
                    "If you think about harming yourself, call or text 988 now, at any hour."),
}

# These come on within days or weeks, so their findings have to lie close together: a drooping face in 2016
# and slurred speech in 2020 are no stroke. The others last, but the symptom log counts one year for them.
SUDDEN = {"stroke", "pulmonary_embolism", "aortic_dissection", "sepsis", "meningitis", "guillain_barre", "ttp",
          "hemolytic_uremic_syndrome", "deep_vein_thrombosis", "giant_cell_arteritis", "endocarditis", "pericarditis",
          "pancreatitis", "cholecystitis", "diverticulitis", "pneumonia"}
_CLOSE, _ONE_YEAR = timedelta(days=90), timedelta(days=365)

# A diagnosis with one of these names, or with a word of ai_matcher's list for the condition,
# leaves nothing to ask: the records know the condition, a kind of it, or what it comes from.
ALSO_CALLED = {
    "addison_disease": ("adrenal insufficiency", "adrenocortical insufficiency"),
    "als": ("motor neuron disease",),
    "anemia": ("anaemia",),
    "ankylosing_spondylitis": ("axial spondyloarthritis",),
    "antiphospholipid_syndrome": ("aps",),
    "aortic_dissection": ("dissection of aorta",),
    "bipolar_disorder": ("bipolar",),
    "celiac_disease": ("gluten enteropathy", "gluten-sensitive enteropathy"),
    "breast_cancer": ("idc", "ilc", "dcis"),
    "colorectal_cancer": ("colon cancer", "rectal cancer", "rectum cancer", "rectosigmoid cancer", "cecum cancer",
                          "bowel cancer"),
    "copd": ("chronic obstructive lung disease",),
    "coronary_artery_disease": ("myocardial infarction", "coronary atherosclerosis", "coronary stent", "coronary bypass",
                                "cabg", "pci", "acute coronary syndrome", "angina pectoris"),
    "cushing_syndrome": ("cushing disease", "cushings disease", "hypercortisolism"),
    "dementia": ("alzheimer disease", "neurocognitive disorder"),
    "depression": ("depressive disorder", "mdd"),
    "dermatomyositis": ("dermatopolymyositis",),
    "diabetes_type_2": ("diabetes", "t1dm", "type 1 dm", "type 2 dm", "type i dm", "type ii dm", "niddm", "iddm"),
    "ehlers_danlos": ("ehlers-danlos", "eds", "heds"),
    "guillain_barre": ("gbs", "acute inflammatory demyelinating polyneuropathy"),
    "hemolytic_uremic_syndrome": ("hemolytic-uremic syndrome",),
    "hemophilia": ("factor viii deficiency", "factor ix deficiency"),
    "hepatitis_b": ("hbv",),
    "hepatitis_c": ("hcv",),
    "hypertension": ("hypertensive",),
    "hyperthyroidism": ("thyrotoxicosis",),
    "hypothyroidism": ("autoimmune thyroiditis",),
    "leukemia": ("cll", "cml", "aml"),
    "lung_cancer": ("bronchus cancer", "nsclc", "sclc"),
    "lymphoma": ("hodgkin disease", "hodgkins disease"),
    "marfan_syndrome": ("marfans syndrome",),
    "multiple_myeloma": ("myeloma",),
    "multiple_sclerosis": ("relapsing-remitting ms", "relapsing remitting ms", "progressive ms", "rrms", "ppms", "spms"),
    "nephrolithiasis": ("calculus of kidney", "calculus of ureter"),
    "osteoarthritis": ("degenerative joint disease", "djd", "arthrosis"),
    "pancreatic_cancer": ("pancreas cancer",),
    "parkinsons_disease": ("parkinson disease", "parkinsonism"),
    "peptic_ulcer": ("gastric ulcer", "duodenal ulcer", "stomach ulcer"),
    "pneumonia": ("bronchopneumonia",),
    "polycystic_kidney": ("polycystic kidney", "adpkd"),
    "polymyalgia_rheumatica": ("pmr",),
    "postural_orthostatic_tachycardia": ("postural tachycardia syndrome",),
    "prostate_cancer": ("prostatic cancer",),
    "psoriatic_arthritis": ("psoriatic arthropathy",),
    "pulmonary_fibrosis": ("interstitial lung disease", "interstitial pulmonary disease", "ipf"),
    "pulmonary_hypertension": ("pah",),
    "renal_insufficiency": ("chronic renal disease", "chronic renal failure", "chronic kidney failure",
                            "end stage renal disease", "end-stage renal disease", "end stage kidney disease",
                            "end-stage kidney disease", "esrd", "eskd", "kidney failure", "renal failure",
                            "kidney transplant", "renal transplant", "dialysis"),
    "scleroderma": ("crest syndrome",),
    "sickle_cell": ("sickle-cell disease", "sickle cell anemia", "sickle-cell anemia", "hb-ss disease"),
    "sjogren_syndrome": ("sicca syndrome",),
    "sleep_apnea": ("sleep apnoea", "sleep disordered breathing", "sleep-disordered breathing"),
    "vasculitis_anca": ("granulomatosis with polyangiitis", "wegeners granulomatosis", "wegener granulomatosis",
                        "microscopic polyangiitis"),
    "vitamin_d_deficiency": ("vitamin d insufficiency", "hypovitaminosis d"),
    "wilson_disease": ("hepatolenticular degeneration",),
}

# How lists of diagnoses say "cancer", and the words after which they speak of something else.
_CANCER = re.compile(r"\bmalignant\W+(?:\w+\W+)?neoplasm\b|\b(?:adeno)?carcinoma\b|(?<![-\w])ca(?![-\w])")
_AND = re.compile(r"\b(?:and|with|due to|secondary to)\b|[;/]")


def _is_called(diagnosis: str, name: str) -> bool:
    """True when a diagnosis gives a condition this name, with a few words between or in another
    order: "Nonrheumatic aortic (valve) stenosis", "Diabetes mellitus, type 2"."""
    wanted = re.findall(r"[\w-]+", name)
    for part in _AND.split(diagnosis):
        words = re.findall(r"[\w-]+", part)
        reach = len(words) if "cancer" in wanted else len(wanted) + 3
        if any(all(mentions(" ".join(words[at:at + reach]), word) for word in wanted) for at in range(len(words))):
            return True
    return False


# Medicines that count as "NSAID use".
_NSAIDS = ("ibuprofen", "advil", "motrin", "naproxen", "aleve", "diclofenac", "meloxicam", "celecoxib", "celebrex",
           "ketorolac", "indomethacin", "etodolac", "nabumetone", "aspirin")
_OVER = ("discontinued", "stopped", "completed")

# Conditions only one sex can have.
_ONE_SEX = {"pcos": "f", "prostate_cancer": "m"}

# Where the records name a condition: what a doctor wrote, what a medicine is for, and what the person calls a symptom.
_MENTIONS = {"diagnosis", "imaging", "symptom", "doctor_claim", "reason"}

# "Encounter for screening for malignant neoplasm of prostate", "Need for hepatitis B vaccination"
_NOT_HAD = re.compile(r"\b(?:screening|vaccin\w*|immuni[sz]ation|prevent\w*|prophyla\w+)\b", re.I)

_PAST = re.compile(r"\b(resolved|inactive|historical|remission)\b", re.I)

# Most table-unknown condition terms sent to the local model for synonyms
# in one analysis. They all go in a single call, strongest candidates
# first; the top five candidates on the demo profile hold 25 to 36 of them.
MAX_SYNONYM_TERMS = 40


# The printout and the page say it in the same words.
ABOUT = (
    "Conditions that at least three separate findings in your records can go along with, and that "
    "your records don't list as yours. That is a reason to ask, not a diagnosis. The list of typical "
    "findings is this app's own, and no doctor has checked it."
)
NOTHING_TO_ASK = (
    "This app's list holds no further condition that enough of your findings go along with. "
    "That is no all-clear."
)

# Always shown: a line about 911 beside some conditions must not make its absence an all-clear.
NO_WATCH = (
    "This app doesn't watch for emergencies. If something is sudden or severe, call 911. "
    "If you think about harming yourself, call or text 988, at any hour."
)


def _left_out_text(left_out: dict) -> str:
    parts = [text for count, text in (
        (left_out["mentioned"], f"{left_out['mentioned']} that your records already mention"),
        (left_out["few"], f"{left_out['few']} that fewer than three of your findings go along with, "
                          "or only everyday ones such as tiredness or high blood pressure"),
    ) if count]
    return f"Conditions left out: {'; '.join(parts)}."


def _listed(words: list) -> str:
    """"obesity, fatigue and nocturia"."""
    shown = words[:6] + ([f"{len(words) - 6} more"] if len(words) > 6 else [])
    return " and ".join(filter(None, (", ".join(shown[:-1]), shown[-1])))


def _days(*values) -> frozenset:
    """The days among these dates; nothing for one the records don't give."""
    found = set()
    for value in values:
        try:
            found.add(date.fromisoformat(str(value)[:10]))
        except ValueError:
            pass
    return frozenset(found)


class SnowballEngine:
    """Finds the conditions several entries of the records can go along with."""

    def __init__(self, api_key: str = None, demographics: dict = None):
        self.condition_db = CONDITION_DB
        self._demographics = demographics or {}
        self._matcher = AIMatcher(api_key=api_key)
        # Set when a local-model call gets no answer (Ollama down, model not
        # installed); the model isn't tried again during this analysis.
        self._local_model_down = False

    def analyze(self, patient_data: dict) -> dict:
        """
        Run snowball analysis on patient data.

        Args:
            patient_data: dict with keys like 'diagnoses', 'medications',
                         'labs', 'findings' - each a list of
                         dicts with at least a 'text' or 'name' field.

        Returns:
            dict with 'nodes' and 'edges' for the map, 'ranked_conditions' (those with a
            match, the ones worth asking about first), 'left_out', how many conditions of the
            list are not worth asking about and why, and the sentences around them.
        """
        corpus = self._build_corpus(patient_data)
        scored = {
            cond_id: self._score_condition(cond_id, cond, corpus)
            for cond_id, cond in self.condition_db.items() if self._can_have(cond_id)
        }

        # Synonyms: one local-model call for the terms that could still change
        # these results, then their conditions are looked at again.
        scored.update(self._rescore_with_model_synonyms(
            {cond_id: result for cond_id, result in scored.items() if result["matched"]}, corpus))

        rest = [result for result in scored.values() if not result["worth_asking"]]
        mentioned = sum(result["named"] for result in rest)
        left_out = {"mentioned": mentioned, "few": len(rest) - mentioned}

        scored = {cond_id: result for cond_id, result in scored.items() if result["matched"]}
        if not self._local_model_down:
            scored.update(self._discover_conditions(corpus, scored))

        ranked = sorted(scored.values(), key=lambda result: (
            not result["worth_asking"], not result.get("right_away"), -result["found_count"],
            -result["found_count"] / max(result["signs_count"], 1), -result["confidence"], result["label"]))
        return {
            **self._build_graph(ranked), "ranked_conditions": ranked, "left_out": left_out,
            "about": ABOUT if any(result["worth_asking"] for result in ranked) else NOTHING_TO_ASK,
            "left_out_text": _left_out_text(left_out), "emergencies": NO_WATCH,
        }

    def _can_have(self, cond_id: str) -> bool:
        sex = str(self._demographics.get("sex") or "").strip().lower()[:1]
        return sex not in ("f", "m") or _ONE_SEX.get(cond_id, sex) == sex

    def _build_corpus(self, patient_data: dict) -> list:
        """
        List the entries of the records, each with the 'text' it is matched by, its 'type',
        its 'severity' and the 'original' text.

        'title' is how the entry is shown. Entries with the same 'entry' are one entry: a symptom
        and the notes under it. An entry that isn't 'present' (ruled out, only suspected, over, or
        a measurement the app made on a picture) is no finding of the person. 'days': when a symptom,
        a lab result or a scan is from. A diagnosis and a medicine that still count have none.
        The app's own flags stay out for the same reason: they are its conclusions, not the records.
        """
        corpus = []

        def add(text, kind, severity, **more):
            if text:
                corpus.append({"text": text.lower(), "type": kind, "severity": severity,
                               "original": text, **more})

        for dx in patient_data.get("diagnoses", []):
            name, status = dx.get("text", dx.get("name", "")), str(dx.get("status") or "")
            # The status is read by the rules any sentence is read by: "Suspected" states nothing.
            add(name, "diagnosis", dx.get("severity", "moderate"), present=bool(
                stated(f"{status} illness", "illness")
                and not _PAST.search(status) and not is_negated_status(status, name)))

        from src.report.one_axis import medicines_of  # it imports from this package

        taken = medicines_of(patient_data.get("clinical_timeline"))
        for lab in patient_data.get("labs", []):
            text, name, reader = lab.get("text", lab.get("name", "")), lab.get("name"), Evidence(labs=[lab])
            days = _days(lab.get("test_date") or lab.get("date") or lab.get("collected_date"))
            line = text
            if name and lab_has_result(lab):  # "Ferritin 900 ng/mL (high), October 1, 2026"
                line = reader.find_lab(LabNames(name), "any") or f"{name} {lab_result_text(lab)}"
            # Warfarin raises an INR on purpose: that is no sign of an illness.
            add(text, "lab", lab.get("severity", "info"), title=line, lab=reader, days=days,
                present=not raised_by_dose(lab, next(iter(days), None), taken))

        for finding in patient_data.get("findings", []):
            add(finding.get("text", finding.get("name", "")), finding.get("type", "finding"),
                finding.get("severity", "moderate"))

        for med in patient_data.get("medications", []):
            name = med.get("text", med.get("name", "")) or ""
            nsaid = any(mentions(name, word) for word in _NSAIDS)
            add(f"{name}: NSAID use" if nsaid else name, "medication", "info", title=name,
                present=str(med.get("status") or "").lower() not in _OVER)
            add(str(med.get("reason") or ""), "reason", "info", present=False)

        age = getattr(self, "_demographics", {}).get("age")
        if age:
            add("age <50" if age < 50 else "age >50", "age", "info")

        timeline = patient_data.get("clinical_timeline", {})
        sev_map = {"high": "high", "mid": "moderate", "low": "low"}

        for number, symptom in enumerate(timeline.get("symptoms", [])):
            name = symptom.get("symptom_name", "")
            episodes = symptom.get("episodes", [])
            if not name:
                continue
            entry = f"symptom {number}"
            sev = "high" if len(episodes) >= 10 else "low" if 1 <= len(episodes) < 5 else "moderate"
            add(name, "symptom", sev, entry=entry, days=_days(*(ep.get("episode_date") for ep in episodes)))

            # Episode descriptions may contain additional clinical terms
            for ep in episodes:
                desc = (ep.get("description") or "").strip()
                if len(desc) > 10:
                    add(desc, "symptom_detail", sev_map.get(ep.get("intensity"), "info"),
                        entry=entry, title=name, days=_days(ep.get("episode_date")))

        # Imaging findings are normally list[ImagingFinding], but legacy/demo records stored
        # a single string, and iterating that walks it character by character.
        for study in timeline.get("imaging", []):
            title = study.get("modality") or "Scan"
            if study.get("body_region") and not mentions(title, study["body_region"]):
                title += f", {study['body_region']}"
            day = study.get("study_date") or study.get("date")
            if days := _days(day):
                title += f", {_day_text(day)}"
            for finding in normalize_findings(study.get("findings")):
                add(str(finding.get("description") or ""), "imaging", "moderate", title=title, days=days,
                    present=not finding.get("monai_model"))
                for flag in (finding.get("radiomic_features") or {}).get("threshold_flags", []):
                    add(flag.get("message", ""), "radiomic_flag", flag.get("level", "moderate"), present=False)

        return corpus

    # ── What the records state ───────────────────────────────────

    def _evidence(self, patterns: list, corpus: list, echoes: bool = False) -> list:
        """The entries that state one of the patterns, in the order of the records and each once.

        Each holds its 'title', the 'text' to show (the person's own words) and the 'signs',
        the patterns it states, and 'days', when it was. In a scan's report every sentence is an
        entry of its own.
        With ``echoes`` a pattern may also repeat a whole entry, as the local model does.
        """
        found = {}
        for item in corpus:
            if not item.get("present", True) or item["type"] == "age":
                continue
            note, scan = item["type"] == "symptom_detail", item["type"] == "imaging"
            for pattern in patterns:
                said = self._matcher.said(item, pattern)
                if not said and echoes and not note and not scan and mentions(pattern, item["text"]):
                    said = item["original"]
                if not said:
                    continue
                title = f"{item['title']}: {said}" if scan and item.get("title") else (
                    said if scan else item.get("title") or item["original"])
                entry = found.setdefault(title if scan else item.get("entry") or id(item), {
                    "title": title, "type": "symptom" if note else item["type"],
                    "severity": item["severity"], "notes": [], "signs": [], "days": set()})
                entry["days"].update(item.get("days", ()))
                if note and said not in entry["notes"]:
                    entry["notes"].append(said)
                if pattern not in entry["signs"]:
                    entry["signs"].append(pattern)
        for entry in found.values():
            entry["text"] = ": ".join(filter(None, (entry["title"], "; ".join(entry.pop("notes")))))
        return list(found.values())

    @staticmethod
    def _separate(evidence: list, signs: list) -> set:
        """The signs that are found when every entry may stand for one of them only.

        "Fatigue" and "Chronic fatigue" are two entries for one sign, and "Type 2 diabetes
        with neuropathy" is one entry for two: both count as one finding. Where an entry fits two,
        the first of the list counts, so that the same records always give the same sentence.
        """
        taken, meant = {}, [{meaning(sign) for sign in entry["signs"]} for entry in evidence]

        def place(number, tried):
            for sign in signs:
                if sign not in meant[number] or sign in tried:
                    continue
                tried.add(sign)
                if sign not in taken or place(taken[sign], tried):
                    taken[sign] = number
                    return True
            return False

        for number in range(len(evidence)):
            place(number, set())
        return set(taken)

    def _of_one_time(self, cond_id: str, evidence: list, signs: list) -> list:
        """The entries that can belong to one illness: for a sudden one those of three months, for a
        lasting one the symptoms of a year with everything else. Of all such times the one with the
        most findings counts, and the newest of those. An entry without a day always fits."""
        sudden = cond_id in SUDDEN
        dated = [entry for entry in evidence if entry["days"] and (sudden or entry["type"] == "symptom")]
        days, reach = sorted({day for entry in dated for day in entry["days"]}, reverse=True), _CLOSE if sudden else _ONE_YEAR
        if not days or days[0] - days[-1] <= reach:
            return evidence
        times = {}
        for last in days:
            left_out = frozenset(id(entry) for entry in dated if not any(last - reach <= day <= last for day in entry["days"]))
            times.setdefault(left_out, [entry for entry in evidence if id(entry) not in left_out])
        return max(times.values(), key=lambda entries: len(self._separate(entries, signs)))

    # ── What the records call it ─────────────────────────────────

    def _names(self, cond_id: str, label: str) -> set:
        """Everything a condition is called: its label, each side of a "/", its initials, its
        id in words, its other names, and what the word list says means the same or is a kind of it."""
        parts = [part.strip().lower() for part in re.split(r"[/()]", label) if part.strip()]
        names = parts + [cond_id.replace("_", " "), *ALSO_CALLED.get(cond_id, ())]
        names += ["".join(word[0] for word in part.split()) for part in parts if " " in part]
        return {word for name in names for word in (name, *self._matcher.resolve_synonyms(name))}

    @staticmethod
    def _only_a_name(pattern: str, names: set) -> bool:
        """True for an "expected finding" that only repeats the condition's name ("diabetes")."""
        initials = "".join(word[0] for word in pattern.lower().split())
        return (len(initials) > 2 and initials in names) or any(
            part in names or any(mentions(name, part) for name in names)
            for part in pattern.lower().split("/"))

    @staticmethod
    def _is_mentioned(names: set, corpus: list) -> bool:
        """True when a diagnosis of any status names the condition, or a scan, a symptom's name, a
        doctor's explanation or the reason for a medicine states it, unless it is a relative's.

        "No evidence of acute stroke" names no stroke of the person, and neither does a screening.
        Diagnoses are read more freely, because each is a name and no sentence. Two letters count
        only in capitals at the start of one: "PE 2019" is an embolism, "10 mg" is not myasthenia
        gravis, and "As described" is not aortic stenosis."""
        others = [other.lower() for name in names for other in SOMETHING_ELSE.get(name, ())]
        for item in corpus:
            if item["type"] not in _MENTIONS or not item["text"].strip():
                continue
            if item["type"] in ("diagnosis", "reason") and _NOT_HAD.search(item["text"]):
                continue
            text, diagnosis = item["text"], item["type"] == "diagnosis"
            for other in others:
                text = text.replace(other, " ")
            if diagnosis:
                if tells_of_family(item["original"]):
                    continue
                text = _CANCER.sub("cancer", text.split(" without ")[0])
            for name in names:
                if len(name) < 3:
                    called = diagnosis and re.match(rf"\W*{re.escape(name.upper())}\b", item["original"])
                elif diagnosis:
                    called = (mentions(text, name) or _is_called(text, name)) and not is_negated_status(item["original"], name)
                else:
                    called = stated(text, name)
                if called and not stated_of_a_relative(item["original"], name):
                    return True
        return False

    def _score_condition(
        self, cond_id: str, cond: dict, corpus: list, echoes: bool = False
    ) -> dict:
        """What the records state of a condition's typical findings, and whether to ask about it."""
        expected = cond["expected"]
        names = self._names(cond_id, cond["label"])
        evidence = self._evidence(expected, corpus, echoes)
        matched = [pattern for pattern in expected if any(pattern in entry["signs"] for entry in evidence)]

        # Typical findings, each meaning once; the condition's own name and an age are none.
        signs = {}
        for pattern in expected:
            if not self._only_a_name(pattern, names) and not pattern.startswith("age "):
                signs.setdefault(meaning(pattern), pattern)
        evidence = self._of_one_time(cond_id, evidence, list(signs))
        matched = [pattern for pattern in expected if any(pattern in entry["signs"] for entry in evidence)]
        for entry in evidence:
            del entry["days"]
        found = self._separate(evidence, list(signs))
        stated_signs = {meaning(pattern) for pattern in matched}
        unlikely = cond.get("rules_out", [])
        against = []
        for entry in self._evidence(unlikely, corpus):
            mark = next((word for word in ("normal", "negative") if word not in entry["text"].lower()
                         and any(word in sign.split() for sign in entry["signs"])), "")
            against.append(entry["text"] + (f" ({mark})" if mark else ""))
        if any(item["type"] == "age" and item["text"] in unlikely for item in corpus):
            against.append(f"your age ({self._demographics['age']})")
        named = self._is_mentioned(names, corpus)
        enough = len(found) >= ENOUGH_FINDINGS and not stated_signs & set(signs) <= EVERYDAY
        worth_asking = enough and not named

        result = {
            "id": cond_id,
            "label": cond["label"],
            "category": cond["category"],
            "color": CATEGORY_COLORS.get(cond["category"], "#95a5a6"),
            "confidence": self._weight(cond_id, cond, evidence, matched, against),
            "matched": matched,
            "matched_count": len(matched),
            "expected_count": len(expected),
            "missing": [pattern for sense, pattern in signs.items() if sense not in stated_signs],
            "evidence": evidence,
            "found_count": len(found),
            "signs_count": len(signs),
            "enough": enough,
            "against": against,
            "named": named,
            "worth_asking": worth_asking,
        }
        if worth_asking:
            # In the words of the symptom log where it has some: "butterfly rash", not "malar rash"
            logged = {}
            for entry in evidence:
                for pattern in entry["signs"] if entry["type"] == "symptom" else ():
                    if self._matcher.said({"text": entry["title"]}, pattern):
                        logged.setdefault(meaning(pattern), entry["title"].lower())
            shown = list(dict.fromkeys(logged.get(sense, pattern) for sense, pattern in signs.items() if sense in found))
            result["question"] = (
                f"My records show {_listed(shown)}. Is {cond['label']} worth checking?")
            result["right_away"] = RIGHT_AWAY.get(cond_id, "")
        return result

    def _weight(self, cond_id, cond, evidence, matched, against) -> float:
        """Orders conditions with equally many findings and the terms sent to the local model.

        Never shown: nobody has checked this formula, and a reader takes "39%" for a chance.
        """
        if not matched:
            return 0.0
        weight = len(matched) / len(cond["expected"])
        weight *= sum(SEVERITY_WEIGHTS.get(entry["severity"], 1.0) for entry in evidence) / len(evidence)
        if against:
            weight *= 0.2
        return round(weight * self._matcher.assess_demographic_weight(
            cond_id, age=self._demographics.get("age"), sex=self._demographics.get("sex")), 3)

    def _rescore_with_model_synonyms(self, scored: dict, corpus: list) -> dict:
        """Fetch local-model synonyms in one call; re-score what they reach.

        Terms come only from conditions that already match a finding: their
        missing findings and rule-outs that the synonym table can't resolve,
        strongest candidates first, at most MAX_SYNONYM_TERMS. A condition
        with no evidence of its own would rest on a model-made synonym alone,
        and LLM discovery looks past the curated list anyway. Asking per term
        instead cost 851 model calls on the demo profile.

        Returns fresh results for the conditions whose terms gained synonyms.
        """
        candidates = sorted(
            scored.values(), key=lambda r: (-r["confidence"], r["id"])
        )
        wanted = []
        for result in candidates:
            wanted += result["missing"] + self.condition_db[result["id"]].get("rules_out", [])

        terms = self._matcher.unknown_terms(wanted)[:MAX_SYNONYM_TERMS]
        if not terms:
            return {}
        if not self._matcher.expand_terms(terms):
            self._local_model_down = True
            return {}

        gained = {term for term in terms if self._matcher.resolve_synonyms(term)}
        rescored = {}
        for result in candidates:
            cond = self.condition_db[result["id"]]
            patterns = cond["expected"] + cond.get("rules_out", [])
            if any(p.lower().strip() in gained for p in patterns):
                rescored[result["id"]] = self._score_condition(
                    result["id"], cond, corpus
                )
        return rescored

    def _build_graph(self, conditions: list) -> dict:
        """The map: the entries that state a finding on one side, the conditions on the other."""
        nodes, edges = {}, []
        for cond in conditions:
            for entry in cond["evidence"]:
                finding_id = f"finding_{entry['title']}"
                nodes.setdefault(finding_id, {
                    "id": finding_id,
                    "label": entry["title"],
                    "type": "finding",
                    "subtype": entry["type"],
                    "severity": entry["severity"],
                })
                edges += [{"source": finding_id, "target": f"condition_{cond['id']}", "label": sign}
                          for sign in entry["signs"]]
        for cond in conditions:
            nodes[f"condition_{cond['id']}"] = {
                "id": f"condition_{cond['id']}",
                "label": cond["label"],
                "type": "condition",
                "category": cond["category"],
                "color": cond["color"],
            }
        return {"nodes": list(nodes.values()), "edges": edges}

    # ── LLM Condition Discovery ──────────────────────────────────

    def _discover_conditions(self, corpus: list, already_scored: dict) -> dict:
        """Use LLM to discover conditions not in the curated database.

        Sends the patient's finding corpus to the local model and asks for
        additional differential diagnoses beyond what the
        curated CONDITION_DB already covers.

        Returns a dict of condition_id -> scored result dicts in the same
        format as _score_condition() output, ready to merge.
        """
        if not self._matcher:
            return self._discover_via_ollama(corpus, already_scored)

        # Build a summary of patient findings for the prompt
        finding_texts = [item["original"] for item in corpus]

        if not finding_texts:
            return {}

        # Build list of already-identified conditions to exclude
        already_labels = [r["label"] for r in already_scored.values()]

        prompt = (
            "You are a clinical decision support system. Given these patient "
            "findings, suggest additional differential diagnoses that a "
            "clinician should consider.\n\n"
            f"Patient findings:\n"
            + "\n".join(f"- {f}" for f in finding_texts[:50])
            + "\n\n"
            f"Already considered: {', '.join(already_labels[:20])}\n\n"
            "Return a JSON array of objects. Each object must have:\n"
            '  "id": snake_case unique identifier,\n'
            '  "label": human-readable condition name,\n'
            '  "category": one of (cardiac, pulmonary, hepatic, endocrine, '
            "renal, hematologic, vascular, neurologic, autoimmune, "
            "infectious, gastrointestinal, musculoskeletal, oncologic, "
            "psychiatric, dermatologic, ophthalmologic, genetic, other),\n"
            '  "expected": array of 5-15 findings/symptoms/labs for this condition,\n'
            '  "rules_out": array of 1-3 findings that make it unlikely,\n'
            '  "matched": array of which patient findings match (from the list above),\n'
            '  "confidence_reason": brief explanation of why this condition fits\n\n'
            "IMPORTANT:\n"
            "- Only suggest conditions NOT already in the considered list\n"
            "- Include rare and uncommon conditions if the findings support them\n"
            "- Include conditions from ALL specialties\n"
            "- Rank by clinical relevance to the patient's specific findings\n"
            "- Return 5-15 conditions, prioritizing quality over quantity\n"
            "- Return ONLY valid JSON, no explanation outside the array"
        )

        try:
            system_prompt = (
                "You are a differential-diagnosis assistant inside a local-first medical "
                "records tool. Use only the findings you are given. Return strict JSON and "
                "do not claim to have searched the web."
            )
            response = call_local_text_model(
                prompt,
                system_prompt=system_prompt,
                num_predict=1400,
                temperature=0.3,
                json_mode=True,
            )
            if response is None:
                # No answer (Ollama down, model not installed): the
                # fallback prompt below would fail the same way.
                self._local_model_down = True
                return {}
            conditions = parse_json_array_from_text(response)
            if isinstance(conditions, list):
                return self._parse_discovered(conditions, corpus)

        except Exception as e:
            import logging
            logging.getLogger("CIH-Snowball").debug(
                "Local condition discovery failed (error_type=%s)",
                type(e).__name__,
            )

        return self._discover_via_ollama(corpus, already_scored)

    def _discover_via_ollama(self, corpus: list, already_scored: dict) -> dict:
        """Fallback: discover conditions via the local assistant model."""
        finding_texts = [item["original"] for item in corpus]
        if not finding_texts:
            return {}

        already_labels = [r["label"] for r in already_scored.values()]

        prompt = (
            "Given these findings, suggest 5-10 additional differential "
            "diagnoses not in this list: "
            f"{', '.join(already_labels[:15])}.\n"
            f"Findings: {', '.join(finding_texts[:30])}\n"
            "Return JSON array with objects having: id, label, category, "
            "expected (array), rules_out (array), matched (array)."
        )

        try:
            system_prompt = (
                "You are a differential-diagnosis assistant inside a local-first medical "
                "records tool. Use only the findings you are given. Return strict JSON and "
                "do not claim to have searched the web."
            )
            text = call_local_text_model(
                prompt,
                system_prompt=system_prompt,
                num_predict=1200,
                temperature=0.3,
                json_mode=True,
            )
            raw = parse_json_array_from_text(text or "")
            if isinstance(raw, list):
                return self._parse_discovered(raw, corpus)
        except Exception:
            pass

        return {}

    def _parse_discovered(self, conditions: list, corpus: list) -> dict:
        """Parse LLM-discovered conditions into scored result format.

        Takes the raw LLM output and converts it to the same dict format
        that _score_condition() produces, so it can merge seamlessly.
        """
        discovered = {}

        for cond in conditions:
            if not isinstance(cond, dict):
                continue

            cond_id = cond.get("id", "")
            label = cond.get("label", "")
            if not cond_id or not label:
                continue

            # Sanitize ID
            cond_id = re.sub(r"[^a-z0-9_]", "_", cond_id.lower().strip())

            # Skip if already in curated DB
            if cond_id in self.condition_db:
                continue

            def words(key):
                listed = cond.get(key)
                return [word.strip() for word in listed if isinstance(word, str) and word.strip()] \
                    if isinstance(listed, list) else []

            # The model names the lines it sees a match in; each is looked up in the records.
            expected, seen = words("expected"), words("matched")
            result = self._score_condition(cond_id, {
                "label": label,
                "category": str(cond.get("category") or "other").lower(),
                "expected": seen or expected,
                "rules_out": words("rules_out"),
            }, corpus, echoes=True)
            if not result["matched"]:
                continue
            result["is_discovered"] = True
            if seen and expected:
                result["expected_count"] = len(expected)
                result["signs_count"] = max(len(expected), result["found_count"])
                result["missing"] = [
                    word for word in expected if word not in result["matched"]
                    and not self._matcher.corpus_match(word, corpus)]
            discovered[cond_id] = result

        return discovered
