"""
Clinical Intelligence Hub — Biomarker Cascade Engine

Ten chains of general medical knowledge: what can go along with a lab result
outside its range, such as high glucose, then kidney changes, then high creatinine.

A chain is shown only when a step marked "start" is in the patient's results and
outside its range. From there it looks forward only. What would come before the
result is left out, because a high HbA1c is no sign of iron overload just because
iron overload can raise it.

Only a measured value ("biomarker") counts as being in the records. A step that
interprets ("Iron-Induced Diabetes") never does; a flagged result that doctors
look at for it is shown by its own name instead.

Results feed into:
  - Biomarker Cascades page
  - Doctor visit printout, section 8b
"""

import logging
import re
from typing import Optional

from src.standardization.record_categories import (
    flag_direction,
    is_flagged,
    lab_flag,
    lab_result_text,
    lab_test_key,
    matches_test,
    newest_results,
)

logger = logging.getLogger("CIH-BiomarkerCascades")


# ── Cascade Knowledge Base ────────────────────────────────
#
# Each cascade is a chain of biomarker nodes connected by edges.
# Nodes have:
#   id       — unique across all cascades
#   label    — display name
#   type     — "biomarker", "condition", or "organ_effect"
#   tests    — lab test names that map to this node (for patient matching)
#   flag     — which direction is abnormal: "high", "low", or "any"
#
# Edges have:
#   source   — upstream node id
#   target   — downstream node id
#   mechanism — brief explanation of the causal link

CASCADE_CHAINS = [
    # ── Cortisol / Metabolic ────────────────────────
    {
        "name": "Cortisol-Metabolic Cascade",
        "category": "Endocrine/Metabolic",
        "nodes": [
            {"id": "cortisol_high", "label": "Elevated Cortisol", "type": "biomarker", "start": True,
             "tests": ["cortisol"], "flag": "high"},
            {"id": "insulin_resist", "label": "Insulin Resistance", "type": "condition",
             "tests": ["homa-ir", "fasting insulin"], "flag": "high"},
            {"id": "glucose_high", "label": "Elevated Glucose", "type": "biomarker", "start": True,
             "tests": ["glucose", "fasting glucose", "hba1c"], "flag": "high"},
            {"id": "triglycerides_high", "label": "Elevated Triglycerides", "type": "biomarker",
             "tests": ["triglycerides", "triglyceride"], "flag": "high"},
            {"id": "nephropathy", "label": "Diabetic Nephropathy", "type": "organ_effect",
             "tests": ["microalbumin", "urine albumin", "uacr"], "flag": "high"},
            {"id": "creatinine_high", "label": "Elevated Creatinine", "type": "biomarker",
             "tests": ["creatinine"], "flag": "high"},
        ],
        "edges": [
            {"source": "cortisol_high", "target": "insulin_resist",
             "mechanism": "Cortisol promotes gluconeogenesis and opposes insulin action"},
            {"source": "insulin_resist", "target": "glucose_high",
             "mechanism": "Cells can't absorb glucose efficiently"},
            {"source": "insulin_resist", "target": "triglycerides_high",
             "mechanism": "Liver increases VLDL production under insulin resistance"},
            {"source": "glucose_high", "target": "nephropathy",
             "mechanism": "Chronic hyperglycemia damages glomerular capillaries"},
            {"source": "nephropathy", "target": "creatinine_high",
             "mechanism": "Kidney filtration declines as nephrons are damaged"},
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
             "mechanism": "Excess iron generates free radicals damaging hepatocytes"},
            {"source": "transferrin_high", "target": "ferritin_high",
             "mechanism": "Saturated transferrin leads to iron deposition in tissues"},
            {"source": "liver_damage", "target": "fibrosis",
             "mechanism": "Chronic hepatocyte injury triggers collagen deposition"},
            {"source": "ferritin_high", "target": "cardiac_iron",
             "mechanism": "Iron deposits in cardiac myocytes cause cardiomyopathy"},
            {"source": "ferritin_high", "target": "dm_iron",
             "mechanism": "Iron deposition in pancreatic beta cells impairs insulin secretion"},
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
             "tests": ["free t4", "ft4", "thyroxine"], "flag": "low"},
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
             "mechanism": "Failing thyroid can't produce adequate T4 despite TSH stimulation"},
            {"source": "ft4_low", "target": "cholesterol_high",
             "mechanism": "Thyroid hormone normally clears LDL receptors; deficiency raises LDL"},
            {"source": "ft4_low", "target": "cpk_high",
             "mechanism": "Hypothyroidism causes myopathy with muscle enzyme leak"},
            {"source": "ft4_low", "target": "anemia_hypo",
             "mechanism": "Reduced erythropoietin production and iron absorption"},
            {"source": "cholesterol_high", "target": "cardiac_risk_thyroid",
             "mechanism": "Chronic hyperlipidemia accelerates atherosclerosis"},
        ],
    },
    # ── Kidney-Bone Cascade ─────────────────────────
    {
        "name": "CKD-Mineral Bone Cascade",
        "category": "Nephrology/Endocrine",
        "nodes": [
            # KDIGO 2017 (CKD-MBD), 3.1.1: these are checked from CKD G3a on, an eGFR below 60.
            {"id": "egfr_low", "label": "Low eGFR", "type": "biomarker", "start": True, "below": 60,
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
             "mechanism": "Kidneys can't excrete phosphorus adequately"},
            {"source": "egfr_low", "target": "vitd_low",
             "mechanism": "Kidneys can't convert vitamin D to active form (1,25-OH)"},
            {"source": "vitd_low", "target": "calcium_low",
             "mechanism": "Without active vitamin D, calcium absorption drops"},
            {"source": "calcium_low", "target": "pth_high",
             "mechanism": "Low calcium triggers parathyroid glands to compensate"},
            {"source": "phosphorus_high", "target": "pth_high",
             "mechanism": "High phosphorus stimulates PTH secretion"},
            {"source": "pth_high", "target": "bone_loss",
             "mechanism": "Chronic PTH elevation pulls calcium from bones"},
            {"source": "phosphorus_high", "target": "vascular_calc",
             "mechanism": "Excess phosphorus deposits in blood vessel walls"},
        ],
    },
    # ── Inflammation Cascade ────────────────────────
    {
        "name": "Chronic Inflammation Cascade",
        "category": "Immunology/Cardiology",
        "nodes": [
            {"id": "crp_high", "label": "Elevated CRP", "type": "biomarker", "start": True,
             "tests": ["crp", "c-reactive protein", "hs-crp"], "flag": "high"},
            {"id": "esr_high", "label": "Elevated ESR", "type": "biomarker",
             "tests": ["esr", "sed rate", "sedimentation rate"], "flag": "high"},
            {"id": "il6_high", "label": "Elevated IL-6", "type": "biomarker", "start": True,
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
             "mechanism": "IL-6 drives hepatic CRP production"},
            {"source": "il6_high", "target": "esr_high",
             "mechanism": "IL-6 increases fibrinogen, raising ESR"},
            {"source": "crp_high", "target": "endothelial",
             "mechanism": "CRP directly damages endothelial lining of arteries"},
            {"source": "endothelial", "target": "atherosclerosis",
             "mechanism": "Damaged endothelium attracts lipid deposits and plaque"},
            {"source": "il6_high", "target": "anemia_chronic",
             "mechanism": "IL-6 increases hepcidin, trapping iron in stores"},
        ],
    },
    # ── Liver-Coagulation Cascade ───────────────────
    {
        "name": "Liver-Coagulation Cascade",
        "category": "Hepatology/Hematology",
        "nodes": [
            {"id": "alt_high", "label": "Elevated ALT", "type": "biomarker", "start": True,
             "tests": ["alt", "alanine aminotransferase", "sgpt"], "flag": "high"},
            {"id": "ast_high", "label": "Elevated AST", "type": "biomarker", "start": True,
             "tests": ["ast", "aspartate aminotransferase", "sgot"], "flag": "high"},
            {"id": "albumin_low", "label": "Low Albumin", "type": "biomarker",
             "tests": ["albumin"], "flag": "low"},
            {"id": "inr_high", "label": "Elevated INR", "type": "biomarker",
             "tests": ["inr", "pt", "prothrombin time"], "flag": "high"},
            {"id": "plt_low", "label": "Low Platelets", "type": "biomarker",
             "tests": ["platelet", "plt"], "flag": "low"},
            {"id": "bleed_risk", "label": "Bleeding Risk", "type": "organ_effect",
             "tests": [], "flag": "any"},
        ],
        "edges": [
            {"source": "alt_high", "target": "albumin_low",
             "mechanism": "Damaged hepatocytes reduce albumin synthesis"},
            {"source": "ast_high", "target": "albumin_low",
             "mechanism": "Ongoing liver injury impairs protein production"},
            {"source": "albumin_low", "target": "inr_high",
             "mechanism": "Liver also produces clotting factors; failure raises INR"},
            {"source": "alt_high", "target": "plt_low",
             "mechanism": "Portal hypertension from liver disease causes splenic sequestration"},
            {"source": "inr_high", "target": "bleed_risk",
             "mechanism": "Impaired coagulation increases bleeding tendency"},
            {"source": "plt_low", "target": "bleed_risk",
             "mechanism": "Low platelets reduce primary hemostasis"},
        ],
    },
    # ── Vitamin D Cascade ───────────────────────────
    {
        "name": "Vitamin D Deficiency Cascade",
        "category": "Endocrine/Immunology",
        "nodes": [
            {"id": "vitd_deficient", "label": "Low Vitamin D", "type": "biomarker", "start": True,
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
             "mechanism": "Vitamin D is required for intestinal calcium absorption"},
            {"source": "calcium_low_d", "target": "pth_secondary",
             "mechanism": "Low calcium stimulates PTH to maintain levels"},
            {"source": "pth_secondary", "target": "osteo_d",
             "mechanism": "Chronic PTH elevation mobilizes calcium from bones"},
            {"source": "vitd_deficient", "target": "immune_dysreg",
             "mechanism": "Vitamin D modulates T-cell and macrophage function"},
            {"source": "vitd_deficient", "target": "fatigue_d",
             "mechanism": "Vitamin D receptors in brain affect mood and energy"},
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
             "mechanism": "B12 is a cofactor for homocysteine metabolism"},
            {"source": "b12_low", "target": "mma_high",
             "mechanism": "B12 required for methylmalonyl-CoA to succinyl-CoA conversion"},
            {"source": "b12_low", "target": "megaloblastic",
             "mechanism": "Impaired DNA synthesis produces abnormally large red blood cells"},
            {"source": "mma_high", "target": "neuro_b12",
             "mechanism": "MMA accumulation damages myelin sheaths of nerves"},
            {"source": "homocysteine_high", "target": "cv_risk_b12",
             "mechanism": "Elevated homocysteine damages vascular endothelium"},
        ],
    },
    # ── Renin-Angiotensin Cascade ───────────────────
    {
        "name": "Renin-Angiotensin-Aldosterone Cascade",
        "category": "Cardiology/Nephrology",
        "nodes": [
            {"id": "renin_high", "label": "Elevated Renin", "type": "biomarker", "start": True,
             "tests": ["renin", "plasma renin"], "flag": "high"},
            {"id": "aldosterone_high", "label": "Elevated Aldosterone", "type": "biomarker", "start": True,
             "tests": ["aldosterone"], "flag": "high"},
            {"id": "sodium_retain", "label": "Sodium Retention", "type": "condition",
             "tests": ["sodium"], "flag": "high"},
            {"id": "k_low", "label": "Low Potassium", "type": "biomarker",
             "tests": ["potassium"], "flag": "low"},
            {"id": "htn_raas", "label": "Hypertension", "type": "organ_effect",
             "tests": [], "flag": "any"},
            {"id": "cardiac_remodel", "label": "Cardiac Remodeling", "type": "organ_effect",
             "tests": ["bnp", "nt-probnp", "echocardiogram"], "flag": "high"},
        ],
        "edges": [
            {"source": "renin_high", "target": "aldosterone_high",
             "mechanism": "Renin converts angiotensinogen → angiotensin I → II → aldosterone"},
            {"source": "aldosterone_high", "target": "sodium_retain",
             "mechanism": "Aldosterone promotes sodium reabsorption in kidneys"},
            {"source": "aldosterone_high", "target": "k_low",
             "mechanism": "Aldosterone exchanges sodium for potassium excretion"},
            {"source": "sodium_retain", "target": "htn_raas",
             "mechanism": "Sodium retention expands blood volume, raising pressure"},
            {"source": "htn_raas", "target": "cardiac_remodel",
             "mechanism": "Chronic pressure overload causes ventricular hypertrophy"},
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
            {"id": "ckd_ua", "label": "Urate Nephropathy", "type": "organ_effect",
             "tests": ["creatinine", "egfr"], "flag": "any"},
            {"id": "cv_risk_ua", "label": "Cardiovascular Risk", "type": "organ_effect",
             "tests": [], "flag": "any"},
        ],
        "edges": [
            {"source": "uric_high", "target": "gout_attack",
             "mechanism": "Urate crystals deposit in joints causing acute inflammation"},
            {"source": "uric_high", "target": "kidney_stones_ua",
             "mechanism": "Uric acid supersaturation in urine forms stones"},
            {"source": "uric_high", "target": "ckd_ua",
             "mechanism": "Chronic urate deposition damages renal tubules"},
            {"source": "uric_high", "target": "cv_risk_ua",
             "mechanism": "Hyperuricemia promotes endothelial dysfunction and oxidative stress"},
        ],
    },
]


class BiomarkerCascadeEngine:
    """Analyzes patient labs against cascade knowledge base."""

    def analyze(self, profile_data: dict) -> dict:
        """
        The chains that start from the patient's results, as a directed graph:
        {
            "nodes": [
                {"id": "egfr_low", "label": "Low eGFR", "type": "biomarker",
                 "patient_has": True, "patient_test": "eGFR", "patient_value": "78 mL/min",
                 "patient_flag": "low", "related_test": None, "cascade": "CKD-Mineral Bone Cascade", ...},
            ],
            "edges": [{"source": "egfr_low", "target": "phosphorus_high", "mechanism": "..."}],
            "active_cascades": [
                {"name": "CKD-Mineral Bone Cascade", "title": "Low eGFR", "question": "My eGFR (78 ...",
                 "category": "...", "active_nodes": 2, "total_nodes": 7},
            ],
        }
        """
        lab_lookup = self._build_lab_lookup(profile_data.get("clinical_timeline", {}).get("labs", []))
        all_nodes, all_edges, active_cascades = [], [], []

        for chain in CASCADE_CHAINS:
            matches = {step["id"]: self._match_node(step, lab_lookup) for step in chain["nodes"]}
            begin = [step["id"] for step in chain["nodes"] if self._may_start(step, matches[step["id"]])]
            if not begin:
                continue
            after = self._after(begin, chain["edges"])
            shown = [step for step in chain["nodes"] if step["id"] in begin or step["id"] in after]
            on_top = [step for step in shown if step["id"] not in after]

            nodes = [self._node(chain, step, matches[step["id"]]) for step in shown]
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

        logger.info(
            "Biomarker cascade analysis: %d active cascades, %d nodes, %d edges",
            len(active_cascades), len(all_nodes), len(all_edges),
        )

        return {
            "nodes": all_nodes,
            "edges": all_edges,
            "active_cascades": active_cascades,
        }

    # ── Helpers ───────────────────────────────────────

    @staticmethod
    def _may_start(step: dict, match: Optional[dict]) -> bool:
        """A flagged result starts its chain, unless the step asks for one below a limit."""
        if not step.get("start") or not match:
            return False
        if "below" not in step:
            return True
        number = re.search(r"\d+(?:\.\d+)?", match["display"])
        if not number:
            return False
        value = float(number.group())
        return value < step["below"] or (value == step["below"] and "<" in match["display"])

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
    def _node(chain: dict, step: dict, match: Optional[dict]) -> dict:
        """A measured value is in the records. An interpretation only has a result to look at."""
        measured = step["type"] == "biomarker"
        own, related = (match or {}, {}) if measured else ({}, match or {})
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
        }

    @staticmethod
    def _question(starts: list) -> str:
        """What to ask the doctor, from the patient's own results."""
        results = " and ".join(f"{match['test']} of {match['display']}" for _, match in starts)
        if len(starts) == 1:
            where = f"is {'below' if starts[0][0] == 'low' else 'above'} its range"
        else:
            where = "are outside their ranges"
        return f"My {results} {where}. What else should we check with that in mind, and how often?"

    def _build_lab_lookup(self, labs: list) -> dict:
        """Build lookup: test name key → its newest result."""
        lookup = {}
        for lab in newest_results(labs):
            name = lab_test_key(lab)
            if not name or name in lookup:
                continue
            lookup[name] = {
                "test": lab.get("name") or lab.get("test_name"),
                "value": lab.get("value", lab.get("value_text", "")),
                "unit": lab.get("unit", ""),
                "flag": lab_flag(lab).lower(),
                "direction": flag_direction(lab),
                "date": lab.get("test_date") or lab.get("date", ""),
                "display": lab_result_text(lab),
                "lab": lab,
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

    def _match_node(self, node_def: dict, lab_lookup: dict) -> Optional[dict]:
        """
        Check if a cascade node matches any of the patient's labs.
        Returns match info or None.
        """
        expected_flag = node_def.get("flag", "any")
        test_names = node_def.get("tests", [])

        for test in test_names:
            match = self._find_lab(test, lab_lookup)
            if not match:
                continue
            # A bare "Critical" is high or low only when the range shows which.
            if expected_flag == "any":
                matched = is_flagged(match["flag"])
            else:
                matched = expected_flag in ("high", "low") and match["direction"] == expected_flag
            if matched:
                return {"test": match["test"], "display": match["display"], "flag": match["flag"]}

        return None
