"""
Clinical Intelligence Hub — Medication ↔ Lab Test Mapping

The app's own list of which medicine acts on which lab test. The chart, the lab trends
and "Your medicines, before and now" use it.
"""

from functools import lru_cache

from src.standardization.record_categories import matches_test


# ── Medication → Lab Test Mapping Table ──────────────────
#
# Keys: lowercase generic medication name
# Values: set of lowercase lab test names this drug affects
#
# Grouped by therapeutic class for maintainability.

# The tablets for blood pressure lower it, prednisone can raise it
_BLOOD_PRESSURE = {"blood pressure", "systolic blood pressure", "diastolic blood pressure"}

MED_LAB_EFFECTS = {
    # ── Diabetes ──────────────────────────────────────────
    "metformin":            {"hba1c", "hemoglobin a1c", "glucose", "fasting glucose", "vitamin b12"},
    "glipizide":            {"hba1c", "hemoglobin a1c", "glucose", "fasting glucose"},
    "glyburide":            {"hba1c", "hemoglobin a1c", "glucose", "fasting glucose"},
    "glimepiride":          {"hba1c", "hemoglobin a1c", "glucose", "fasting glucose"},
    "insulin glargine":     {"hba1c", "hemoglobin a1c", "glucose", "fasting glucose"},
    "insulin lispro":       {"hba1c", "hemoglobin a1c", "glucose", "fasting glucose"},
    "insulin aspart":       {"hba1c", "hemoglobin a1c", "glucose", "fasting glucose"},
    "insulin detemir":      {"hba1c", "hemoglobin a1c", "glucose", "fasting glucose"},
    "insulin nph":          {"hba1c", "hemoglobin a1c", "glucose", "fasting glucose"},
    "semaglutide":          {"hba1c", "hemoglobin a1c", "glucose", "fasting glucose", "triglycerides", "total cholesterol"},
    "liraglutide":          {"hba1c", "hemoglobin a1c", "glucose", "fasting glucose"},
    "dulaglutide":          {"hba1c", "hemoglobin a1c", "glucose", "fasting glucose"},
    "tirzepatide":          {"hba1c", "hemoglobin a1c", "glucose", "fasting glucose", "triglycerides"},
    "empagliflozin":        {"hba1c", "hemoglobin a1c", "glucose", "fasting glucose", "egfr", "creatinine", "potassium"},
    "dapagliflozin":        {"hba1c", "hemoglobin a1c", "glucose", "fasting glucose", "egfr", "creatinine"},
    "canagliflozin":        {"hba1c", "hemoglobin a1c", "glucose", "fasting glucose", "egfr", "creatinine"},
    "pioglitazone":         {"hba1c", "hemoglobin a1c", "glucose", "fasting glucose", "alt", "ast"},
    "sitagliptin":          {"hba1c", "hemoglobin a1c", "glucose", "fasting glucose"},

    # ── Cardiovascular: Statins ──────────────────────────
    "atorvastatin":         {"ldl", "hdl", "total cholesterol", "triglycerides", "alt", "ast", "crp"},
    "rosuvastatin":         {"ldl", "hdl", "total cholesterol", "triglycerides", "alt", "ast", "crp"},
    "simvastatin":          {"ldl", "hdl", "total cholesterol", "triglycerides", "alt", "ast"},
    "pravastatin":          {"ldl", "hdl", "total cholesterol", "triglycerides", "alt", "ast"},
    "lovastatin":           {"ldl", "hdl", "total cholesterol", "triglycerides", "alt", "ast"},

    # ── Cardiovascular: ACE Inhibitors / ARBs ────────────
    "lisinopril":           {"creatinine", "egfr", "potassium", "bun"} | _BLOOD_PRESSURE,
    "enalapril":            {"creatinine", "egfr", "potassium", "bun"} | _BLOOD_PRESSURE,
    "ramipril":             {"creatinine", "egfr", "potassium", "bun"} | _BLOOD_PRESSURE,
    "losartan":             {"creatinine", "egfr", "potassium", "bun", "uric acid"} | _BLOOD_PRESSURE,
    "valsartan":            {"creatinine", "egfr", "potassium", "bun"} | _BLOOD_PRESSURE,
    "irbesartan":           {"creatinine", "egfr", "potassium", "bun"} | _BLOOD_PRESSURE,
    "olmesartan":           {"creatinine", "egfr", "potassium", "bun"} | _BLOOD_PRESSURE,

    # ── Cardiovascular: Beta Blockers ────────────────────
    "metoprolol succinate": {"glucose", "fasting glucose", "triglycerides"} | _BLOOD_PRESSURE,
    "metoprolol tartrate":  {"glucose", "fasting glucose", "triglycerides"} | _BLOOD_PRESSURE,
    "atenolol":             {"glucose", "fasting glucose", "triglycerides"} | _BLOOD_PRESSURE,
    "carvedilol":           {"glucose", "fasting glucose"} | _BLOOD_PRESSURE,
    "propranolol":          {"glucose", "fasting glucose", "triglycerides", "tsh"} | _BLOOD_PRESSURE,

    # ── Cardiovascular: Other ────────────────────────────
    "amlodipine":           set(_BLOOD_PRESSURE),
    "hydrochlorothiazide":  {"potassium", "sodium", "glucose", "fasting glucose", "uric acid", "calcium", "creatinine"} | _BLOOD_PRESSURE,
    "furosemide":           {"potassium", "sodium", "creatinine", "egfr", "bun", "calcium"} | _BLOOD_PRESSURE,
    "spironolactone":       {"potassium", "sodium", "creatinine", "egfr"} | _BLOOD_PRESSURE,
    "warfarin":             {"inr"},
    "clopidogrel":          {"platelets"},

    # ── Thyroid ──────────────────────────────────────────
    "levothyroxine":        {"tsh", "free t4", "free t3", "total cholesterol", "ldl"},
    "methimazole":          {"tsh", "free t4", "free t3", "wbc", "alt", "ast"},
    "propylthiouracil":     {"tsh", "free t4", "free t3", "wbc", "alt", "ast"},

    # ── GI / Acid Suppression ────────────────────────────
    "omeprazole":           {"vitamin b12", "calcium", "iron", "ferritin"},
    "pantoprazole":         {"vitamin b12", "calcium", "iron", "ferritin"},
    "esomeprazole":         {"vitamin b12", "calcium", "iron", "ferritin"},
    "lansoprazole":         {"vitamin b12", "calcium", "iron", "ferritin"},

    # ── Neurological / Pain ──────────────────────────────
    "carbamazepine":        {"sodium", "wbc", "platelets", "alt", "ast"},
    "valproic acid":        {"alt", "ast", "platelets", "ammonia"},
    "phenytoin":            {"albumin", "calcium", "folate", "vitamin d", "25-hydroxy vitamin d"},

    # ── Supplements ──────────────────────────────────────
    "vitamin d3":           {"vitamin d", "25-hydroxy vitamin d", "calcium"},
    "cholecalciferol":      {"vitamin d", "25-hydroxy vitamin d", "calcium"},
    "iron supplement":      {"iron", "ferritin", "hemoglobin", "hematocrit"},
    "ferrous sulfate":      {"iron", "ferritin", "hemoglobin", "hematocrit"},

    # ── Immunosuppressants / Rheumatology ────────────────
    "methotrexate":         {"alt", "ast", "wbc", "rbc", "platelets", "creatinine", "albumin"},
    "prednisone":           {"glucose", "fasting glucose", "wbc", "potassium", "calcium"} | _BLOOD_PRESSURE,
    "hydroxychloroquine":   {"crp", "esr", "wbc"},

    # ── Gout ─────────────────────────────────────────────
    "allopurinol":          {"uric acid", "alt", "ast"},
    "febuxostat":           {"uric acid", "alt", "ast"},
    "colchicine":           {"wbc"},
}

# These don't change the kidney values: the kidney values decide how much of them is right.
DOSED_BY_KIDNEYS = ("metformin", "gabapentin", "pregabalin", "apixaban", "rivaroxaban", "allopurinol")


@lru_cache(maxsize=4096)
def acts_on(mapping_key: str, lab_name: str) -> bool:
    """Whether a medicine of the list is known to change this test.

    Names are compared word by word: "ast" is not part of "fasting glucose".
    """
    return lab_name in MED_LAB_EFFECTS[mapping_key] or any(
        matches_test({"name": lab_name}, affected) for affected in MED_LAB_EFFECTS[mapping_key])
