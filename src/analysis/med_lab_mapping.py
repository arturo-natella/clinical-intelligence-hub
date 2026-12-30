"""
Clinical Intelligence Hub — Medication ↔ Lab Test Mapping

The app's own list of which medicine acts on which lab test. The chart, the lab trends
and "Your medicines, before and now" use it.
"""

import re
from functools import lru_cache

from src.standardization.record_categories import against, matches_test, number_text, result_day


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
    "warfarin":             {"inr", "pt", "prothrombin time", "pt/inr"},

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


# Warfarin is dosed by the INR. The range a lab prints is mostly for people who don't take it. The usual goal is
# 2 to 3, with some mechanical heart valves 2.5 to 3.5 (ACC/AHA 2020, ACCP 2012).
_DOSED_BY_INR = re.compile(r"\b(?:warfarin|coumadin|jantoven|phenprocoumon|marcou?mar|acenocoumarol|sintrom)\b")
_INR = re.compile(r"\binr\b|international normali[sz]ed ratio")
_CLOTTING = re.compile(_INR.pattern + r"|\bpt\b|\bpro[- ]?thrombin time\b|\bpro[- ]?time\b")
_SECONDS = re.compile(r"\s*s(?:ec(?:ond)?s?)?\.?\s*", re.I)
INR_GOALS = ((2, 3), (2.5, 3.5))
BEYOND_BOTH = (("below", "below"), ("above", "above"))
_INR_WHERE = {
    ("below", "below"): "below both", ("within", "below"): "within the usual goal and below the one for those heart valves",
    ("within", "within"): "within both", ("above", "above"): "above both",
    ("above", "within"): "above the usual goal and within the one for those heart valves"}


def taken_on(medicine: dict, day) -> bool:
    """Whether a medicine, as the chart reads it, was taken on that day. Without dates: whether it is taken now."""
    if day and medicine["periods"]:
        return any(start <= day and (end is None or day <= end) for start, end, _ in medicine["periods"])
    return medicine["taken"]


def _test_name(lab) -> str:
    return str(lab.get("name") or lab.get("test_name") or "").lower()


def clotting(lab) -> str:
    """'inr' or 'seconds' for a clotting test beside the range of people who take no warfarin, which raises it on
    purpose. '' for any other test, and for an INR whose printed range is the goal itself, like 2 to 3."""
    name, unit = _test_name(lab), str(lab.get("unit") or "")
    if not _CLOTTING.search(name) or "%" in unit:
        return ""
    starts = lab.get("reference_low")
    if starts is None:
        written = re.findall(r"\d+(?:\.\d+)?", str(lab.get("reference_range") or ""))
        starts = min(map(float, written)) if len(written) > 1 else 0
    if _SECONDS.fullmatch(unit) or starts >= 5 or not _INR.search(name):
        return "seconds"
    return "inr" if starts < 1.5 else ""


def raised_by_dose(lab, day, medicines) -> dict | None:
    """The warfarin taken on the day of a clotting test, whatever range is printed beside it. One with dates comes first."""
    return min((medicine for medicine in medicines if taken_on(medicine, day)
                and _DOSED_BY_INR.search(" ".join([medicine["name"].lower(), *medicine["known_as"]]))),
               key=lambda medicine: not medicine["periods"], default=None) if _CLOTTING.search(_test_name(lab)) else None


def dosed_by_inr(lab, day, medicines) -> dict | None:
    """The same, when the range beside the result is for people who don't take it."""
    return raised_by_dose(lab, day, medicines) if clotting(lab) else None


def inr_goals(lab) -> tuple:
    """Where an INR lies against the usual goal, and against the one for some heart valves."""
    return tuple(against(lab, low, high) if clotting(lab) == "inr" else "" for low, high in INR_GOALS)


def inr_words(medicine: dict, lab, lab_range: str) -> str:
    where = _INR_WHERE.get(inr_goals(lab))
    (low, high), (valves_low, valves_high) = INR_GOALS
    if clotting(lab) == "seconds":
        return ((f"{medicine['name']} raises this on purpose." if medicine["periods"] else
                 f"The records don't say since when you take {medicine['name']}, which raises this on purpose.")
                + (f" The range ({lab_range}) is for people who don't take it." if lab_range else "")
                + " The INR says whether the dose is right, and your goal is the one your doctor set.")
    lead = (f"The usual goal with {medicine['name']} is" if medicine["periods"] else
            f"The records don't say since when you take {medicine['name']}. With it, the usual goal is")
    return (f"{lead} {low} to {high}, with some heart valves {number_text(valves_low)} to {number_text(valves_high)}."
            + (f" {'The newest' if result_day(lab) else 'This'} result is {where}." if where else "") + " Your own goal is the one your doctor set."
            + (f" The range ({lab_range}) is for people who don't take it." if lab_range else ""))


@lru_cache(maxsize=4096)
def acts_on(mapping_key: str, lab_name: str) -> bool:
    """Whether a medicine of the list is known to change this test.

    Names are compared word by word: "ast" is not part of "fasting glucose".
    """
    return lab_name in MED_LAB_EFFECTS[mapping_key] or any(
        matches_test({"name": lab_name}, affected) for affected in MED_LAB_EFFECTS[mapping_key])
