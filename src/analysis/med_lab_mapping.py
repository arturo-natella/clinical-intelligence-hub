"""
Clinical Intelligence Hub — Medication ↔ Lab Test Mapping

The app's own list of which medicine acts on which lab test. The chart, the lab trends
and "Your medicines, before and now" use it.
"""

import re
from functools import lru_cache

from src.standardization.record_categories import matches_test, number_text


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
    "prednisone":           {"hba1c", "hemoglobin a1c", "glucose", "fasting glucose", "wbc", "potassium", "calcium"} | _BLOOD_PRESSURE,
    "hydroxychloroquine":   {"crp", "esr", "wbc"},

    # ── Gout ─────────────────────────────────────────────
    "allopurinol":          {"uric acid", "alt", "ast"},
    "febuxostat":           {"uric acid", "alt", "ast"},
    "colchicine":           {"wbc"},
}

# These don't change the kidney values: the kidney values decide how much of them is right.
DOSED_BY_KIDNEYS = ("metformin", "gabapentin", "pregabalin", "apixaban", "rivaroxaban", "allopurinol")


# Warfarin is dosed by the INR. The range a lab prints is for people who don't take it. The usual goals run from
# 2 to 3, with some mechanical heart valves up to 3.5 (ACC/AHA 2020, ACCP 2012).
_DOSED_BY_INR = re.compile(r"\b(?:warfarin|coumadin|jantoven|phenprocoumon|marcou?mar|acenocoumarol|sintrom)\b")
_INR = re.compile(r"\binr\b|international normali[sz]ed ratio")
INR_GOALS = (2, 3.5)


def taken_on(medicine: dict, day) -> bool:
    """Whether a medicine, as the chart reads it, was taken on that day. Without dates: whether it is taken now."""
    if day and medicine["periods"]:
        return any(start <= day and (end is None or day <= end) for start, end, _ in medicine["periods"])
    return medicine["taken"]


def is_inr(test: str) -> bool:
    return bool(_INR.search(str(test or "").lower()))


def dosed_by_inr(test: str, day, medicines) -> str:
    """The medicine taken on that day whose dose the test decides, when the test is an INR."""
    if not is_inr(test):
        return ""
    return next((medicine["name"] for medicine in medicines if taken_on(medicine, day)
                 and _DOSED_BY_INR.search(" ".join([medicine["name"].lower(), *medicine["known_as"]]))), "")


def inr_words(medicine: str, value: float, lab_range: str) -> str:
    low, high = INR_GOALS
    where = "below" if value < low else "above" if value > high else "within"
    return (f"The usual goal with {medicine} is {low} to 3, with some heart valves up to {number_text(high)}: the newest "
            f"result is {where} that." + (f" The lab's range ({lab_range}) is for people who don't take it." if lab_range else ""))


@lru_cache(maxsize=4096)
def acts_on(mapping_key: str, lab_name: str) -> bool:
    """Whether a medicine of the list is known to change this test.

    Names are compared word by word: "ast" is not part of "fasting glucose".
    """
    return lab_name in MED_LAB_EFFECTS[mapping_key] or any(
        matches_test({"name": lab_name}, affected) for affected in MED_LAB_EFFECTS[mapping_key])
