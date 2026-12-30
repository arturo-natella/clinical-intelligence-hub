"""
Clinical Intelligence Hub — Biomarker Cascade Engine

Ten chains of general medical knowledge: what can go along with a lab result
outside its range, such as high glucose, then kidney changes, then high creatinine.

A chain is shown only when a step marked "start" is in the patient's results,
outside its range, and passes what that step asks for: a guideline's limit, or
staying out of range for two weeks. From there it looks forward only. What would
come before the result is left out, because a high HbA1c is no sign of iron
overload just because iron overload can raise it.

Only a measured value ("biomarker") counts as being in the records. A step that
interprets ("Iron-Induced Diabetes") never does; a flagged result that doctors
look at for it is shown by its own name instead.

Results feed into:
  - Biomarker Cascades page
  - Doctor visit printout, section 8b
"""

import logging
import math
import re
from datetime import date, timedelta
from typing import Optional

from src.analysis.med_lab_mapping import clotting, dosed_by_inr, taken_on
from src.standardization.record_categories import (
    FLAG_ONLY_TEXT,
    flag_direction,
    is_flagged,
    lab_flag,
    lab_result_text,
    lab_test_key,
    matches_test,
    newest_results,
    plain_number,
    unit_key,
)

logger = logging.getLogger("CIH-BiomarkerCascades")

# Where a guideline draws a line, a result starts its chain only from there on.
# ADA Standards of Care 2026, table 2.1. A glucose not marked as fasting has the limit for any time of day.
_SUGAR = {"hba1c": {"%": 6.5, "mmol/mol": 48}, "fasting glucose": {"mg/dL": 126, "mmol/L": 7},
          "glucose": {"mg/dL": 200, "mmol/L": 11.1}}
# National Academies 2011: 20 ng/mL covers the needs of 97.5 % of people.
_VITAMIN_D = {"ng/mL": 20, "nmol/L": 50}
# KDIGO 2017 (CKD-MBD), 3.1.1: bones and minerals are checked from CKD G3a on, an eGFR below 60 in any unit.
_KIDNEYS = {"": 60}

# CRP, IL-6, cortisol and liver values rise and fall with every cold or strain. CDC/AHA 2003 asks for a second
# CRP two weeks later, ACG 2017 for a second liver panel. A result of many years ago is no second one.
_STAYS, _TOO_LONG_AGO = timedelta(days=14), timedelta(days=730)

# The lab's range is for people who don't take these. That a medicine can change a value doesn't say that it
# did, or that the value is as it should be, so such a result is named with a question and never called expected.
_THINNERS = ("warfarin|coumadin|jantoven|phenprocoumon|acenocoumarol|rivaroxaban|xarelto|apixaban|eliquis|"
             "edoxaban|savaysa|dabigatran|pradaxa")
# Endocrine Society on primary aldosteronism: diuretics raise renin and aldosterone, ACE inhibitors and ARBs renin.
_WATER_TABLETS = (r"\w*thiazide|hctz|chlorthalidone|indapamide|metolazone|furosemide|lasix|torsemide|bumetanide|"
                  "spironolactone|aldactone|eplerenone|finerenone|triamterene|amiloride")
_RAISE_RENIN = (_WATER_TABLETS + r"|\w+pril|\w+sartan|zestril|prinivil|vasotec|altace|lotensin|accupril|"
                "diovan|cozaar|hyzaar|micardis|benicar|avapro|atacand")


# ── Cascade Knowledge Base ────────────────────────────────
#
# Each cascade is a chain of biomarker nodes connected by edges.
# Nodes have:
#   id       — unique across all cascades
#   label    — display name
#   type     — "biomarker", "condition", or "organ_effect"
#   tests    — lab test names that map to this node (for patient matching)
#   flag     — which direction is abnormal: "high", "low", "any", or one for each test
#   start    — whether a chain may start here
#   limits   — for a start: the limit of each test, by unit
#   stays    — for a start: whether the result must have been out of range for two weeks
#   raised_by — medicines that raise the test, so that the lab's range doesn't fit
#
# Edges have:
#   source   — upstream node id
#   target   — downstream node id
#   mechanism — why the second can go along with the first, in plain words. Where studies only
#               show that two things are seen together, it says so.

CASCADE_CHAINS = [
    # ── Cortisol / Metabolic ────────────────────────
    {
        "name": "Cortisol-Metabolic Cascade",
        "category": "Endocrine/Metabolic",
        "nodes": [
            {"id": "cortisol_high", "label": "Elevated Cortisol", "type": "biomarker", "start": True, "stays": True,
             "tests": ["cortisol"], "flag": "high"},
            {"id": "insulin_resist", "label": "Insulin Resistance", "type": "condition",
             "tests": ["homa-ir", "fasting insulin"], "flag": "high"},
            {"id": "glucose_high", "label": "Elevated Glucose", "type": "biomarker", "start": True, "limits": _SUGAR,
             "tests": ["hba1c", "fasting glucose", "glucose"], "flag": "high"},
            {"id": "triglycerides_high", "label": "Elevated Triglycerides", "type": "biomarker",
             "tests": ["triglycerides", "triglyceride"], "flag": "high"},
            {"id": "nephropathy", "label": "Diabetic Nephropathy", "type": "organ_effect",
             "tests": ["microalbumin", "urine albumin", "uacr"], "flag": "high"},
            {"id": "creatinine_high", "label": "Elevated Creatinine", "type": "biomarker",
             "tests": ["creatinine"], "flag": "high"},
        ],
        "edges": [
            {"source": "cortisol_high", "target": "insulin_resist",
             "mechanism": "Cortisol makes the liver release more sugar and works against insulin."},
            {"source": "insulin_resist", "target": "glucose_high",
             "mechanism": "When cells respond less to insulin, more sugar stays in the blood."},
            {"source": "insulin_resist", "target": "triglycerides_high",
             "mechanism": "With insulin resistance, the liver sends more fat into the blood."},
            {"source": "glucose_high", "target": "nephropathy",
             "mechanism": "High blood sugar over years can damage the small blood vessels in the kidneys."},
            {"source": "nephropathy", "target": "creatinine_high",
             "mechanism": "When the kidneys filter less, creatinine builds up in the blood."},
        ],
    },
    # ── Iron Overload ───────────────────────────────
    {
        "name": "Iron Overload Cascade",
        "category": "Hematology/Hepatology",
        "nodes": [
            {"id": "ferritin_high", "label": "Elevated Ferritin", "type": "biomarker",
             "tests": ["ferritin"], "flag": "high"},
            {"id": "transferrin_high", "label": "High Transferrin Sat.", "type": "biomarker", "start": True,
             "tests": ["transferrin saturation", "transferrin sat"], "flag": "high"},
            {"id": "liver_damage", "label": "Hepatocellular Damage", "type": "organ_effect",
             "tests": ["alt", "ast", "liver function"], "flag": "high"},
            {"id": "fibrosis", "label": "Hepatic Fibrosis", "type": "condition",
             "tests": ["fib-4", "fibroscan"], "flag": "high"},
            {"id": "cardiac_iron", "label": "Cardiac Iron Deposition", "type": "organ_effect",
             "tests": ["cardiac mri", "t2*"], "flag": "any"},
            {"id": "dm_iron", "label": "Iron-Induced Diabetes", "type": "condition",
             "tests": ["hba1c", "glucose"], "flag": "high"},
        ],
        "edges": [
            {"source": "ferritin_high", "target": "liver_damage",
             "mechanism": "Extra iron is stored in the liver and can damage it."},
            {"source": "transferrin_high", "target": "ferritin_high",
             "mechanism": "When the iron carriers in the blood are nearly full, more iron goes into storage. "
                          "Ferritin shows how much is stored."},
            {"source": "liver_damage", "target": "fibrosis",
             "mechanism": "A liver that is damaged for a long time can scar."},
            {"source": "ferritin_high", "target": "cardiac_iron",
             "mechanism": "Extra iron can also be stored in the heart muscle and weaken it."},
            {"source": "ferritin_high", "target": "dm_iron",
             "mechanism": "Extra iron stored in the pancreas can lower how much insulin it makes."},
        ],
    },
    # ── Thyroid Cascade ─────────────────────────────
    {
        "name": "Thyroid-Metabolic Cascade",
        "category": "Endocrine",
        "nodes": [
            {"id": "tsh_high", "label": "Elevated TSH", "type": "biomarker", "start": True,
             "tests": ["tsh"], "flag": "high"},
            {"id": "ft4_low", "label": "Low Free T4", "type": "biomarker", "start": True,
             "tests": ["free t4", "ft4", "free thyroxine"], "flag": "low"},
            {"id": "cholesterol_high", "label": "Elevated LDL Cholesterol", "type": "biomarker", "start": True,
             "tests": ["ldl", "ldl cholesterol"], "flag": "high"},
            {"id": "cpk_high", "label": "Elevated CPK", "type": "biomarker",
             "tests": ["cpk", "creatine kinase", "ck"], "flag": "high"},
            {"id": "anemia_hypo", "label": "Anemia of Hypothyroidism", "type": "condition",
             "tests": ["hemoglobin", "hematocrit"], "flag": "low"},
            {"id": "cardiac_risk_thyroid", "label": "Increased Cardiac Risk", "type": "organ_effect",
             "tests": ["lipid panel"], "flag": "high"},
        ],
        "edges": [
            {"source": "tsh_high", "target": "ft4_low",
             "mechanism": "TSH tells the thyroid to make more hormone. When the thyroid can't keep up, free T4 falls."},
            {"source": "ft4_low", "target": "cholesterol_high",
             "mechanism": "Thyroid hormone helps the liver take LDL out of the blood. "
                          "With less of it, LDL tends to rise."},
            {"source": "ft4_low", "target": "cpk_high",
             "mechanism": "With too little thyroid hormone, muscles can release more of this enzyme."},
            {"source": "ft4_low", "target": "anemia_hypo",
             "mechanism": "With too little thyroid hormone, the body can make fewer red blood cells."},
            {"source": "cholesterol_high", "target": "cardiac_risk_thyroid",
             "mechanism": "High LDL over years adds to plaque in the arteries."},
        ],
    },
    # ── Kidney-Bone Cascade ─────────────────────────
    {
        "name": "CKD-Mineral Bone Cascade",
        "category": "Nephrology/Endocrine",
        "nodes": [
            {"id": "egfr_low", "label": "Low eGFR", "type": "biomarker", "start": True,
             "limits": {"egfr": _KIDNEYS, "gfr": _KIDNEYS, "estimated gfr": _KIDNEYS},
             "tests": ["egfr", "gfr", "estimated gfr"], "flag": "low"},
            {"id": "phosphorus_high", "label": "Elevated Phosphorus", "type": "biomarker",
             "tests": ["phosphorus", "phosphate"], "flag": "high"},
            {"id": "vitd_low", "label": "Low Vitamin D", "type": "biomarker",
             "tests": ["vitamin d", "25-hydroxy", "25-oh vitamin d"], "flag": "low"},
            {"id": "pth_high", "label": "Elevated PTH", "type": "biomarker",
             "tests": ["pth", "parathyroid hormone"], "flag": "high"},
            {"id": "calcium_low", "label": "Low Calcium", "type": "biomarker",
             "tests": ["calcium"], "flag": "low"},
            {"id": "bone_loss", "label": "Renal Osteodystrophy", "type": "organ_effect",
             "tests": ["dexa", "bone density"], "flag": "any"},
            {"id": "vascular_calc", "label": "Vascular Calcification", "type": "organ_effect",
             "tests": ["coronary calcium", "cac score"], "flag": "high"},
        ],
        "edges": [
            {"source": "egfr_low", "target": "phosphorus_high",
             "mechanism": "Kidneys that filter less get rid of less phosphorus."},
            {"source": "egfr_low", "target": "vitd_low",
             "mechanism": "Low vitamin D is common when the kidneys filter less, "
                          "and they also make less of its active form."},
            {"source": "vitd_low", "target": "calcium_low",
             "mechanism": "With less vitamin D, the body takes up less calcium from food."},
            {"source": "calcium_low", "target": "pth_high",
             "mechanism": "When calcium falls, the parathyroid glands make more of this hormone to bring it back up."},
            {"source": "phosphorus_high", "target": "pth_high",
             "mechanism": "High phosphorus also raises this hormone."},
            {"source": "pth_high", "target": "bone_loss",
             "mechanism": "When this hormone stays high, it takes calcium out of the bones."},
            {"source": "phosphorus_high", "target": "vascular_calc",
             "mechanism": "With high phosphorus, calcium can settle in the walls of blood vessels."},
        ],
    },
    # ── Inflammation Cascade ────────────────────────
    {
        "name": "Chronic Inflammation Cascade",
        "category": "Immunology/Cardiology",
        "nodes": [
            {"id": "crp_high", "label": "Elevated CRP", "type": "biomarker", "start": True, "stays": True,
             "tests": ["crp", "c-reactive protein", "hs-crp"], "flag": "high"},
            {"id": "esr_high", "label": "Elevated ESR", "type": "biomarker",
             "tests": ["esr", "sed rate", "sedimentation rate"], "flag": "high"},
            {"id": "il6_high", "label": "Elevated IL-6", "type": "biomarker", "start": True, "stays": True,
             "tests": ["il-6", "interleukin-6", "interleukin 6"], "flag": "high"},
            {"id": "endothelial", "label": "Endothelial Dysfunction", "type": "condition",
             "tests": [], "flag": "any"},
            {"id": "atherosclerosis", "label": "Accelerated Atherosclerosis", "type": "organ_effect",
             "tests": ["carotid imt", "coronary calcium"], "flag": "high"},
            {"id": "anemia_chronic", "label": "Anemia of Chronic Disease", "type": "condition",
             "tests": ["hemoglobin", "hematocrit"], "flag": "low"},
        ],
        "edges": [
            {"source": "il6_high", "target": "crp_high",
             "mechanism": "IL-6 tells the liver to make CRP."},
            {"source": "il6_high", "target": "esr_high",
             "mechanism": "IL-6 raises a protein that makes red blood cells sink faster, which this test measures."},
            # BMJ 2011;342:d548: people whose genes give them more CRP don't have more heart disease.
            {"source": "crp_high", "target": "endothelial",
             "mechanism": "Arteries with a lining that works less well are seen more often in people whose CRP stays high. "
                          "CRP is a sign of inflammation and doesn't seem to do the harm itself."},
            {"source": "endothelial", "target": "atherosclerosis",
             "mechanism": "Plaque builds up more easily where the lining of an artery is damaged."},
            {"source": "il6_high", "target": "anemia_chronic",
             "mechanism": "With long-lasting inflammation, the body holds iron back in its stores, "
                          "so less is left for new red blood cells."},
        ],
    },
    # ── Liver-Coagulation Cascade ───────────────────
    {
        "name": "Liver-Coagulation Cascade",
        "category": "Hepatology/Hematology",
        "nodes": [
            {"id": "alt_high", "label": "Elevated ALT", "type": "biomarker", "start": True, "stays": True,
             "tests": ["alt", "alanine aminotransferase", "sgpt"], "flag": "high"},
            {"id": "ast_high", "label": "Elevated AST", "type": "biomarker", "start": True, "stays": True,
             "tests": ["ast", "aspartate aminotransferase", "sgot"], "flag": "high"},
            {"id": "albumin_low", "label": "Low Albumin", "type": "biomarker",
             "tests": ["albumin"], "flag": "low"},
            {"id": "inr_high", "label": "Elevated INR", "type": "biomarker", "raised_by": _THINNERS,
             "tests": ["inr", "pt", "prothrombin time"], "flag": "high"},
            {"id": "plt_low", "label": "Low Platelets", "type": "biomarker",
             "tests": ["platelet", "plt"], "flag": "low"},
            {"id": "bleed_risk", "label": "Bleeding Risk", "type": "organ_effect",
             "tests": [], "flag": "any"},
        ],
        "edges": [
            {"source": "alt_high", "target": "albumin_low",
             "mechanism": "The liver makes albumin. When it is badly damaged, it makes less."},
            {"source": "ast_high", "target": "albumin_low",
             "mechanism": "AST comes from the liver and from muscles. When it is the liver and the damage is serious, "
                          "albumin can fall."},
            {"source": "albumin_low", "target": "inr_high",
             "mechanism": "The liver also makes the proteins that help blood clot. With less of them, the INR rises."},
            {"source": "alt_high", "target": "plt_low",
             "mechanism": "When a liver is badly scarred, blood backs up into the spleen, "
                          "which then holds platelets back."},
            # AASLD 2021 and others: neither INR nor platelet count predicts bleeding well in cirrhosis.
            {"source": "inr_high", "target": "bleed_risk",
             "mechanism": "A high INR means that blood takes longer to clot in the test. "
                          "With liver disease, it doesn't tell the risk of bleeding well."},
            {"source": "plt_low", "target": "bleed_risk",
             "mechanism": "Platelets help stop bleeding. With liver disease, "
                          "their number alone doesn't tell the risk well."},
        ],
    },
    # ── Vitamin D Cascade ───────────────────────────
    {
        "name": "Vitamin D Deficiency Cascade",
        "category": "Endocrine/Immunology",
        "nodes": [
            {"id": "vitd_deficient", "label": "Low Vitamin D", "type": "biomarker", "start": True,
             "limits": {"vitamin d": _VITAMIN_D, "25-hydroxy": _VITAMIN_D, "25-oh vitamin d": _VITAMIN_D,
                        "cholecalciferol": _VITAMIN_D},
             "tests": ["vitamin d", "25-hydroxy", "25-oh vitamin d", "cholecalciferol"],
             "flag": "low"},
            {"id": "calcium_low_d", "label": "Low Calcium", "type": "biomarker",
             "tests": ["calcium"], "flag": "low"},
            {"id": "pth_secondary", "label": "Secondary Hyperparathyroidism", "type": "condition",
             "tests": ["pth", "parathyroid hormone"], "flag": "high"},
            {"id": "osteo_d", "label": "Osteoporosis / Osteomalacia", "type": "organ_effect",
             "tests": ["dexa", "bone density"], "flag": "any"},
            {"id": "immune_dysreg", "label": "Immune Dysregulation", "type": "condition",
             "tests": [], "flag": "any"},
            {"id": "fatigue_d", "label": "Fatigue / Mood Changes", "type": "condition",
             "tests": [], "flag": "any"},
        ],
        "edges": [
            {"source": "vitd_deficient", "target": "calcium_low_d",
             "mechanism": "The body needs vitamin D to take up calcium from food."},
            {"source": "calcium_low_d", "target": "pth_secondary",
             "mechanism": "When calcium falls, the parathyroid glands make more hormone to bring it back up."},
            {"source": "pth_secondary", "target": "osteo_d",
             "mechanism": "When that hormone stays high, it takes calcium out of the bones."},
            {"source": "vitd_deficient", "target": "immune_dysreg",
             "mechanism": "Some infections and autoimmune diseases are seen more often in people with low vitamin D. "
                          "Whether the vitamin has a part in them isn't settled."},
            # VITAL-DEP, JAMA 2020: 18,353 adults, no fewer depressions and no better mood with vitamin D.
            {"source": "vitd_deficient", "target": "fatigue_d",
             "mechanism": "Tiredness and low mood are reported more often by people with low vitamin D. "
                          "In a large study, taking the vitamin didn't prevent depression."},
        ],
    },
    # ── B12 Deficiency Cascade ──────────────────────
    {
        "name": "B12 Deficiency Cascade",
        "category": "Hematology/Neurology",
        "nodes": [
            {"id": "b12_low", "label": "Low Vitamin B12", "type": "biomarker", "start": True,
             "tests": ["vitamin b12", "b12", "cobalamin"], "flag": "low"},
            {"id": "homocysteine_high", "label": "Elevated Homocysteine", "type": "biomarker",
             "tests": ["homocysteine"], "flag": "high"},
            {"id": "mma_high", "label": "Elevated Methylmalonic Acid", "type": "biomarker",
             "tests": ["methylmalonic acid", "mma"], "flag": "high"},
            {"id": "megaloblastic", "label": "Megaloblastic Anemia", "type": "condition",
             "tests": ["mcv"], "flag": "high"},
            {"id": "neuro_b12", "label": "Peripheral Neuropathy", "type": "organ_effect",
             "tests": [], "flag": "any"},
            {"id": "cv_risk_b12", "label": "Cardiovascular Risk", "type": "organ_effect",
             "tests": [], "flag": "any"},
        ],
        "edges": [
            {"source": "b12_low", "target": "homocysteine_high",
             "mechanism": "The body needs B12 to use up homocysteine. With too little, it builds up."},
            {"source": "b12_low", "target": "mma_high",
             "mechanism": "The body needs B12 to use up this acid too. With too little, it builds up."},
            {"source": "b12_low", "target": "megaloblastic",
             "mechanism": "Without enough B12, red blood cells grow too large and there are fewer of them."},
            {"source": "b12_low", "target": "neuro_b12",
             "mechanism": "B12 helps keep the covering of nerves healthy. Too little of it for a long time can bring "
                          "numbness or tingling."},
            # Cochrane 2017 (CD006612): no fewer heart attacks, slightly fewer strokes.
            {"source": "homocysteine_high", "target": "cv_risk_b12",
             "mechanism": "Heart disease is seen more often in people with high homocysteine. In studies, lowering it with "
                          "B vitamins didn't prevent heart attacks and lowered strokes only a little."},
        ],
    },
    # ── Renin-Angiotensin Cascade ───────────────────
    {
        "name": "Renin-Angiotensin-Aldosterone Cascade",
        "category": "Cardiology/Nephrology",
        "nodes": [
            {"id": "renin_high", "label": "Elevated Renin", "type": "biomarker", "start": True,
             "raised_by": _RAISE_RENIN, "tests": ["renin", "plasma renin"], "flag": "high"},
            {"id": "aldosterone_high", "label": "Elevated Aldosterone", "type": "biomarker", "start": True,
             "raised_by": _WATER_TABLETS, "tests": ["aldosterone"], "flag": "high"},
            # The salt draws water with it, so the sodium in the blood says little about this.
            {"id": "sodium_retain", "label": "Sodium Retention", "type": "condition",
             "tests": [], "flag": "any"},
            {"id": "k_low", "label": "Low Potassium", "type": "biomarker",
             "tests": ["potassium"], "flag": "low"},
            {"id": "htn_raas", "label": "Hypertension", "type": "organ_effect",
             "tests": [], "flag": "any"},
            {"id": "cardiac_remodel", "label": "Cardiac Remodeling", "type": "organ_effect",
             "tests": ["bnp", "nt-probnp", "echocardiogram"], "flag": "high"},
        ],
        "edges": [
            {"source": "renin_high", "target": "aldosterone_high",
             "mechanism": "Renin starts the steps that make the body release aldosterone."},
            {"source": "aldosterone_high", "target": "sodium_retain",
             "mechanism": "Aldosterone tells the kidneys to keep salt. Water stays with it, "
                          "so the sodium in the blood often looks normal."},
            {"source": "aldosterone_high", "target": "k_low",
             "mechanism": "Aldosterone makes the kidneys give off more potassium."},
            {"source": "sodium_retain", "target": "htn_raas",
             "mechanism": "More salt and water in the body can raise the blood pressure."},
            {"source": "htn_raas", "target": "cardiac_remodel",
             "mechanism": "High blood pressure over years can thicken the heart muscle."},
        ],
    },
    # ── Uric Acid Cascade ───────────────────────────
    {
        "name": "Uric Acid Cascade",
        "category": "Rheumatology/Nephrology",
        "nodes": [
            {"id": "uric_high", "label": "Elevated Uric Acid", "type": "biomarker", "start": True,
             "tests": ["uric acid", "urate"], "flag": "high"},
            {"id": "gout_attack", "label": "Gout / Crystal Arthropathy", "type": "condition",
             "tests": [], "flag": "any"},
            {"id": "kidney_stones_ua", "label": "Uric Acid Kidney Stones", "type": "organ_effect",
             "tests": [], "flag": "any"},
            {"id": "ckd_ua", "label": "Chronic Kidney Disease", "type": "organ_effect",
             "tests": ["egfr", "creatinine"], "flag": {"egfr": "low", "creatinine": "high"}},
            {"id": "cv_risk_ua", "label": "Cardiovascular Risk", "type": "organ_effect",
             "tests": [], "flag": "any"},
        ],
        "edges": [
            {"source": "uric_high", "target": "gout_attack",
             "mechanism": "Uric acid can form crystals in a joint, which then swells and hurts."},
            {"source": "uric_high", "target": "kidney_stones_ua",
             "mechanism": "Uric acid can also form stones in the kidneys."},
            # CKD-FIX, NEJM 2020
            {"source": "uric_high", "target": "ckd_ua",
             "mechanism": "The two often come together, because weaker kidneys get rid of less uric acid. "
                          "In a study, lowering it didn't slow the loss of kidney function."},
            # ALL-HEART, Lancet 2022
            {"source": "uric_high", "target": "cv_risk_ua",
             "mechanism": "Heart disease is seen more often in people with high uric acid. In a large study of people with "
                          "heart disease, a medicine that lowers it didn't prevent heart attacks or strokes."},
        ],
    },
]


def _day(lab) -> Optional[date]:
    try:
        return date.fromisoformat(str(lab.get("test_date") or lab.get("date") or lab.get("collected_date"))[:10])
    except ValueError:
        return None


def _side(lab) -> tuple:
    """('high', 'low' or '', whether the records say): by the flag or, without one, by the value beside its range."""
    if lab_flag(lab):
        return flag_direction(lab), bool(flag_direction(lab)) or not is_flagged(lab_flag(lab))
    value, low, high = plain_number(lab), lab.get("reference_low"), lab.get("reference_high")
    if value is None or (low is None and high is None):
        return "", False
    return "low" if low is not None and value < low else "high" if high is not None and value > high else "", True


class BiomarkerCascadeEngine:
    """Analyzes patient labs against cascade knowledge base."""

    def analyze(self, profile_data: dict) -> dict:
        """
        The chains that start from the patient's results, as a directed graph:
        {
            "nodes": [
                {"id": "egfr_low", "label": "Low eGFR", "type": "biomarker",
                 "patient_has": True, "patient_test": "eGFR", "patient_value": "45 mL/min",
                 "patient_flag": "low", "related_test": None, "date": "Dec 1, 2026",
                 "measured": None, "cascade": "CKD-Mineral Bone Cascade", ...},
            ],
            "edges": [{"source": "egfr_low", "target": "phosphorus_high", "mechanism": "..."}],
            "active_cascades": [
                {"name": "CKD-Mineral Bone Cascade", "title": "Low eGFR", "question": "My eGFR of 45 ...",
                 "category": "...", "active_nodes": 2, "total_nodes": 7},
            ],
            "left_out": ["Vitamin D 28 ng/mL on Dec 1, 2026 (a chain starts below 20 ng/mL)"],
            "unsure": ["CRP 48 mg/L on Dec 1, 2026"],
            "about": "",
        }
        measured: what the records hold for a step that they don't show.
        left_out: results outside their range that no chain starts from, and why.
        unsure: results a chain could start from, when the records don't say whether they are high or low.
        about: what to say when no chain starts.
        """
        from src.report.one_axis import medicines_of  # names and dates as the chart reads them

        timeline = profile_data.get("clinical_timeline") or {}
        lab_lookup = self._build_lab_lookup(timeline.get("labs") or [])
        medicines = medicines_of(timeline)
        all_nodes, all_edges, active_cascades, held_back = [], [], [], []

        for chain in CASCADE_CHAINS:
            matches = {step["id"]: self._match_node(step, lab_lookup, medicines) for step in chain["nodes"]}
            begin = []
            for step in chain["nodes"]:
                if step.get("start"):
                    first, why_not = self._start(step, lab_lookup, medicines)
                    held_back.extend(why_not)
                    if first:
                        begin.append(step["id"])
                        matches[step["id"]] = first
            if not begin:
                continue
            after = self._after(begin, chain["edges"])
            shown = [step for step in chain["nodes"] if step["id"] in begin or step["id"] in after]
            on_top = [step for step in shown if step["id"] not in after]

            nodes = [
                self._node(chain, step, matches[step["id"]],
                           None if matches[step["id"]] else self._measured(step, lab_lookup, medicines))
                for step in shown
            ]
            ids = {step["id"] for step in shown}
            all_nodes.extend(nodes)
            all_edges.extend(
                {**edge, "cascade": chain["name"]}
                for edge in chain["edges"] if edge["source"] in ids and edge["target"] in ids
            )
            active_cascades.append({
                "name": chain["name"],
                "title": " and ".join(step["label"] for step in on_top),
                "question": self._question([(step["flag"], matches[step["id"]]) for step in on_top]),
                "category": chain["category"],
                "active_nodes": sum(node["patient_has"] for node in nodes),
                "total_nodes": len(nodes),
            })

        # The chains with the most of the patient's own results come first
        active_cascades.sort(key=lambda c: -c["active_nodes"])
        in_a_chain = {(node["patient_test"], node["patient_value"]) for node in all_nodes}
        starts = {id(lab): lab for chain in CASCADE_CHAINS for step in chain["nodes"] if step.get("start")
                  for test in step["tests"] if (lab := self._find_lab(test, lab_lookup))}.values()
        unsure = [self._said(lab) + (f" (flagged {lab_flag(lab['lab'])})" if is_flagged(lab["flag"]) else "") for lab in starts
                  if not lab["known"] and (lab["test"], lab["display"]) not in in_a_chain]

        logger.info(
            "Biomarker cascade analysis: %d active cascades, %d nodes, %d edges",
            len(active_cascades), len(all_nodes), len(all_edges),
        )

        return {
            "nodes": all_nodes,
            "edges": all_edges,
            "active_cascades": active_cascades,
            "left_out": [f"{self._said(lab)} ({why})" for lab, why in held_back
                         if (lab["test"], lab["display"]) not in in_a_chain],
            "unsure": unsure,
            "about": "" if active_cascades
                     else "Your records hold none of the lab tests these chains start from." if not starts
                     else "No chain starts from your lab results." if unsure or held_back
                     else "None of the results these chains start from is outside its range in your records.",
        }

    # ── Where a chain starts ──────────────────────────

    def _start(self, step: dict, lab_lookup: dict, medicines: list) -> tuple:
        """The result a chain starts from, or the results outside their range that don't start it, and why."""
        why_not = []
        for test, lab in self._outside(step, lab_lookup):
            medicine = self._raised_by(step, lab, medicines)
            if medicine:
                why = f"{medicine} can raise it"
            elif "limits" in step:
                why = self._before_the_limit(lab, step["flag"], step["limits"][test])
            elif step.get("stays") and not self._stays(test, step["flag"], lab_lookup):
                why = "a chain starts when it stays raised for at least two weeks"
            else:
                why = ""
            if not why:
                return self._found(lab), []
            why_not.append((lab, why))
        return None, why_not

    @staticmethod
    def _before_the_limit(lab: dict, direction: str, limits: dict) -> str:
        """Why a result doesn't pass the limit, or '' when it does.

        A number without a unit is read in the unit whose limit is closest to it: an HbA1c of 8 is
        in percent, and one of 45 isn't. A unit that isn't listed can't be compared.
        """
        number = re.search(r"\d[\d,]*(?:\.\d+)?", lab["display"])
        value = float(number.group().replace(",", "")) if number else 0
        if not value:
            return "a chain starts from a number"
        written = re.match(r"\s*([a-zµμ]*[/%][a-z]*)", lab["display"][number.end():].lower())
        unit = unit_key(lab["lab"]) or (written[1] if written else "")
        unit = "%" if unit.startswith("%") else unit.replace("ug/l", "ng/ml").replace("mcg/l", "ng/ml")
        if "" in limits:
            name = ""
        elif unit:
            name = next((name for name in limits if name.lower() == unit), None)
        else:
            name = min(limits, key=lambda one: abs(math.log(value / limits[one])))
        if name is None:
            return "the app can't compare this unit"
        limit = limits[name]
        if direction == "low":
            passed = value < limit or (value == limit and "<" in lab["display"])
        else:
            passed = value >= limit
        return "" if passed else f"a chain starts {'below' if direction == 'low' else 'at'} {limit} {name}".rstrip()

    @staticmethod
    def _stays(test: str, direction: str, lab_lookup: dict) -> bool:
        """Whether every result of the last weeks was out of range, for two weeks at least."""
        days = {}
        for lab in newest_results(lab for entry in lab_lookup.values() if matches_test(entry["lab"], test)
                                  for lab in entry["results"]):
            days.setdefault(_day(lab), lab)
        dated = [(day, lab) for day, lab in days.items() if day]
        for day, lab in dated[1:]:
            if _side(lab)[0] != direction or dated[0][0] - day > _TOO_LONG_AGO:
                return False
            if dated[0][0] - day >= _STAYS:
                return True
        return False

    @staticmethod
    def _raised_by(step: dict, lab: dict, medicines: list) -> str:
        """The medicine taken on the day of the test that is known to raise it, if the step names one."""
        if "raised_by" not in step:
            return ""
        return next((medicine["name"] for medicine in medicines if taken_on(medicine, _day(lab["lab"])) and re.search(
            rf"\b(?:{step['raised_by']})\b", " ".join([medicine["name"].lower(), *medicine["known_as"]]))), "")

    # ── Helpers ───────────────────────────────────────

    @staticmethod
    def _after(begin: list, edges: list) -> set:
        """Every step that follows the given ones."""
        after, waiting = set(), list(begin)
        while waiting:
            step = waiting.pop()
            following = {edge["target"] for edge in edges if edge["source"] == step} - after
            after |= following
            waiting.extend(following)
        return after

    @staticmethod
    def _node(chain: dict, step: dict, match: Optional[dict], measured: Optional[str]) -> dict:
        """A measured value is in the records. An interpretation only has a result to look at."""
        own, related = (match or {}, {}) if step["type"] == "biomarker" else ({}, match or {})
        return {
            "id": step["id"],
            "label": step["label"],
            "type": step["type"],
            "cascade": chain["name"],
            "category": chain["category"],
            "patient_has": bool(own),
            "patient_test": own.get("test"),
            "patient_value": own.get("display"),
            "patient_flag": own.get("flag"),
            "related_test": related.get("test"),
            "related_value": related.get("display"),
            "related_flag": related.get("flag"),
            "date": (match or {}).get("date"),
            "measured": measured,
        }

    @staticmethod
    def _question(starts: list) -> str:
        """What to ask the doctor, from the patient's own results, with their days: some are years old."""
        days = [match["date"] for _, match in starts]
        same = len(set(days)) == 1
        results = " and ".join(f"{match['test']} of {match['display']}" + (f" ({match['date']})" if match["date"] and not same else "")
                               for _, match in starts) + (f" ({days[0]})" if same and days[0] else "")
        known = all(match["known"] for _, match in starts)
        if len(starts) == 1:
            where = f"was {'below' if starts[0][0] == 'low' else 'above'} {'its' if known else 'the usual'} range"
        else:
            where = f"were outside {'their' if known else 'the usual'} ranges"
        return f"My {results} {where}. What else should we check with that in mind, and how often?"

    def _build_lab_lookup(self, labs: list) -> dict:
        """Build lookup: test name key → its newest result, and all its results, newest first."""
        lookup = {}
        for lab in newest_results(labs):
            name = lab_test_key(lab)
            if not name:
                continue
            if name in lookup:
                lookup[name]["results"].append(lab)
                continue
            direction, known = _side(lab)
            lookup[name] = {
                "test": lab.get("name") or lab.get("test_name"),
                "value": lab.get("value", lab.get("value_text", "")),
                "unit": lab.get("unit", ""),
                "flag": lab_flag(lab).lower(),
                "direction": direction,
                "known": known,
                "date": lab.get("test_date") or lab.get("date", ""),
                "display": lab_result_text(lab),
                "lab": lab,
                "results": [lab],
            }
        return lookup

    @staticmethod
    def _find_lab(test: str, lab_lookup: dict) -> Optional[dict]:
        """The patient's newest result for a node's test: the same LOINC code or
        whole name, so 'Hemoglobin' never reads 'Hemoglobin A1c'."""
        for lab_entry in lab_lookup.values():
            if matches_test(lab_entry["lab"], test):
                return lab_entry
        return None

    def _outside(self, step: dict, lab_lookup: dict) -> list:
        """(test, newest result) for each of the step's tests outside its range in the step's direction."""
        outside = []
        for test in step.get("tests", []):
            lab = self._find_lab(test, lab_lookup)
            if lab and not any(lab is other for _, other in outside) and (
                    self._points_there(step, test, lab) or self._past_the_limit(step, test, lab)):
                outside.append((test, lab))
        return outside

    def _past_the_limit(self, step: dict, test: str, lab: dict) -> bool:
        """Whether a result the records give no range for is past the line a guideline draws."""
        return not lab["known"] and "limits" in step and not self._before_the_limit(lab, step["flag"], step["limits"][test])

    @staticmethod
    def _points_there(step: dict, test: str, lab: dict) -> bool:
        """Whether a result is outside its range in the direction the step asks for."""
        direction = step.get("flag", "any")
        if isinstance(direction, dict):
            direction = direction[test]
        # A bare "Critical" is high or low only when the range shows which.
        return is_flagged(lab["flag"]) if direction == "any" else bool(direction) and lab["direction"] == direction

    def _match_node(self, node_def: dict, lab_lookup: dict, medicines: list = ()) -> Optional[dict]:
        """
        Check if a cascade node matches any of the patient's labs.
        Returns match info or None.
        """
        return next((self._found(lab) for _, lab in self._outside(node_def, lab_lookup)
                     if not self._raised_by(node_def, lab, medicines)), None)

    @staticmethod
    def _found(lab: dict) -> dict:
        day = _day(lab["lab"])
        return {"test": lab["test"], "display": lab["display"], "flag": lab["flag"], "known": lab["known"],
                "date": f"{day:%b} {day.day}, {day.year}" if day else None}

    def _said(self, lab: dict) -> str:
        """A result with its day: "Free T4 1.1 ng/dL on Dec 1, 2026"."""
        found = self._found(lab)
        value = "(value not recorded)" if found["display"] == FLAG_ONLY_TEXT else found["display"]
        return f"{found['test']} {value}" + (f" on {found['date']}" if found["date"] else "")

    def _measured(self, step: dict, lab_lookup: dict, medicines: list) -> Optional[str]:
        """What the records hold for a step they don't show, so that it doesn't look like a test nobody did."""
        for test in step["tests"]:
            lab = self._find_lab(test, lab_lookup)
            if lab:
                how = lab["direction"] or (lab["flag"] if is_flagged(lab["flag"]) else "not flagged")
                if warfarin := dosed_by_inr(lab["lab"], _day(lab["lab"]), medicines):
                    raises = (f"{warfarin['name']} raises it on purpose" if warfarin["periods"] else
                              f"The records don't say since when you take {warfarin['name']}, which raises it on purpose")
                    usual = ", usually to 2 to 3" if clotting(lab["lab"]) == "inr" else ""
                    how += f". {raises}{usual}: ask whether yours is where it should be"
                elif medicine := self._points_there(step, test, lab) and self._raised_by(step, lab, medicines):
                    how += f". {medicine} can raise it"
                return f"{self._said(lab)}, {how}"
        return None
