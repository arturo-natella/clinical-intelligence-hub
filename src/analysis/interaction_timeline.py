"""
Clinical Intelligence Hub — Drug-Drug Interaction Timeline Analyzer

For each pair of medications with overlapping time periods, or on the list now without a start date:
  1. Calculate overlap window (start_date, end_date), if the records give both starts
  2. Map overlap against known drug interactions (pipeline results + static fallback)
  3. Correlate symptoms that occurred during the overlap period
  4. Integrate pharmacogenomic flags for the interacting medications

Returns interaction overlap zones, a summary, and pharmacogenomic flags
for rendering on the treatment bar timeline and in the clinical report.
"""

import itertools
import logging
import re
from datetime import date, timedelta
from typing import Optional

from src.report.one_axis import _key
from src.report.treatment_response import logged_with
from src.standardization.rxnorm_db import generic_name

logger = logging.getLogger("CIH-InteractionTimeline")

# ── Static Fallback Interaction Table ─────────────────────────
#
# Used when the pipeline's precomputed interactions don't cover a
# pair. Covers ~30 of the most clinically important drug-drug
# interactions.

STATIC_INTERACTIONS: list[dict] = [
    # Statins + Fibrates
    {
        "pair": ("simvastatin", "gemfibrozil"),
        "severity": "critical",
        "description": "Greatly increased risk of rhabdomyolysis (muscle breakdown). Gemfibrozil inhibits statin metabolism via CYP2C8/OATP1B1.",
        "mechanism": "CYP2C8 / OATP1B1 inhibition",
        "management": "Avoid combination. Use fenofibrate if fibrate needed with statin.",
    },
    {
        "pair": ("atorvastatin", "gemfibrozil"),
        "severity": "high",
        "description": "Increased risk of rhabdomyolysis. Gemfibrozil raises statin plasma levels.",
        "mechanism": "CYP2C8 / OATP1B1 inhibition",
        "management": "Avoid combination or use lowest statin dose with close CK monitoring.",
    },
    # Warfarin + NSAIDs
    {
        "pair": ("warfarin", "ibuprofen"),
        "severity": "critical",
        "description": "Significantly increased risk of GI bleeding and hemorrhage. NSAIDs inhibit platelet function and may displace warfarin from protein binding.",
        "mechanism": "Platelet inhibition + protein binding displacement",
        "management": "Avoid combination. If needed, use acetaminophen for pain and monitor INR closely.",
    },
    {
        "pair": ("warfarin", "naproxen"),
        "severity": "critical",
        "description": "Significantly increased risk of GI bleeding. Naproxen inhibits platelet aggregation and has long half-life.",
        "mechanism": "Platelet inhibition + protein binding displacement",
        "management": "Avoid combination. Consider acetaminophen alternative.",
    },
    {
        "pair": ("warfarin", "aspirin"),
        "severity": "high",
        "description": "Increased bleeding risk from additive anticoagulant and antiplatelet effects.",
        "mechanism": "Additive anticoagulant + antiplatelet effects",
        "management": "Use only when specifically indicated (e.g., mechanical valve). Monitor INR closely.",
    },
    # Metformin + Contrast agents
    {
        "pair": ("metformin", "iodinated contrast"),
        "severity": "high",
        "description": "Risk of lactic acidosis if renal function declines after contrast exposure.",
        "mechanism": "Contrast-induced nephropathy reduces metformin clearance",
        "management": "Hold metformin before and for 48h after contrast. Check renal function before restarting.",
    },
    # ACE inhibitors + Potassium-sparing diuretics
    {
        "pair": ("lisinopril", "spironolactone"),
        "severity": "high",
        "description": "Risk of dangerous hyperkalemia. Both medications increase potassium retention.",
        "mechanism": "Additive potassium retention via RAAS blockade + ENaC blockade",
        "management": "Monitor potassium closely. Start spironolactone at low dose. Check K+ within 1 week.",
    },
    {
        "pair": ("enalapril", "spironolactone"),
        "severity": "high",
        "description": "Risk of dangerous hyperkalemia from additive potassium retention.",
        "mechanism": "Additive potassium retention",
        "management": "Monitor potassium closely. Reduce doses if K+ rises above 5.0 mEq/L.",
    },
    {
        "pair": ("lisinopril", "triamterene"),
        "severity": "high",
        "description": "Risk of hyperkalemia. Both agents increase serum potassium.",
        "mechanism": "Additive potassium retention",
        "management": "Monitor serum potassium regularly.",
    },
    # SSRIs + MAOIs
    {
        "pair": ("fluoxetine", "phenelzine"),
        "severity": "critical",
        "description": "Life-threatening serotonin syndrome: hyperthermia, rigidity, autonomic instability, coma, death.",
        "mechanism": "Massive serotonin excess from combined reuptake inhibition and MAO inhibition",
        "management": "NEVER combine. Wait 5 weeks after fluoxetine before starting MAOI (due to long half-life).",
    },
    {
        "pair": ("sertraline", "phenelzine"),
        "severity": "critical",
        "description": "Life-threatening serotonin syndrome.",
        "mechanism": "Serotonin excess from dual mechanism",
        "management": "NEVER combine. Wait 2 weeks between agents.",
    },
    {
        "pair": ("sertraline", "tranylcypromine"),
        "severity": "critical",
        "description": "Life-threatening serotonin syndrome.",
        "mechanism": "Serotonin excess",
        "management": "Absolute contraindication. Wait 2 weeks between agents.",
    },
    # SSRIs + Triptans
    {
        "pair": ("sertraline", "sumatriptan"),
        "severity": "moderate",
        "description": "Potential serotonin syndrome risk, though clinical significance debated. Monitor for symptoms.",
        "mechanism": "Additive serotonergic activity",
        "management": "Monitor for serotonin syndrome symptoms. Many patients use this combination safely.",
    },
    # Methotrexate + NSAIDs
    {
        "pair": ("methotrexate", "ibuprofen"),
        "severity": "high",
        "description": "NSAIDs reduce methotrexate renal clearance, increasing toxicity risk (pancytopenia, mucositis).",
        "mechanism": "Reduced renal clearance of methotrexate",
        "management": "Avoid NSAIDs with high-dose methotrexate. Monitor CBC and renal function.",
    },
    {
        "pair": ("methotrexate", "naproxen"),
        "severity": "high",
        "description": "Naproxen reduces methotrexate clearance, increasing toxicity risk.",
        "mechanism": "Reduced renal clearance of methotrexate",
        "management": "Avoid combination. Use acetaminophen for pain if possible.",
    },
    # Digoxin interactions
    {
        "pair": ("digoxin", "amiodarone"),
        "severity": "high",
        "description": "Amiodarone increases digoxin levels by 70-100%, risking toxicity (arrhythmias, visual disturbances, nausea).",
        "mechanism": "P-glycoprotein inhibition + renal clearance reduction",
        "management": "Reduce digoxin dose by 50% when starting amiodarone. Monitor digoxin levels.",
    },
    {
        "pair": ("digoxin", "verapamil"),
        "severity": "high",
        "description": "Verapamil increases digoxin levels by 50-75% and adds AV nodal blockade.",
        "mechanism": "P-glycoprotein inhibition + additive AV block",
        "management": "Reduce digoxin dose by 30-50%. Monitor HR and digoxin levels.",
    },
    # Potassium + ACE/ARB
    {
        "pair": ("potassium chloride", "lisinopril"),
        "severity": "moderate",
        "description": "Increased risk of hyperkalemia when potassium supplements given with ACE inhibitors.",
        "mechanism": "ACE inhibitor reduces aldosterone, retaining potassium",
        "management": "Monitor serum potassium. Avoid unless hypokalemia documented.",
    },
    {
        "pair": ("potassium chloride", "losartan"),
        "severity": "moderate",
        "description": "Increased hyperkalemia risk from potassium supplementation with ARB.",
        "mechanism": "ARB reduces aldosterone, retaining potassium",
        "management": "Monitor serum potassium regularly.",
    },
    # Lithium interactions
    {
        "pair": ("lithium", "ibuprofen"),
        "severity": "high",
        "description": "NSAIDs increase lithium levels by 15-30%, risking toxicity (tremor, confusion, renal damage).",
        "mechanism": "Reduced renal lithium clearance via prostaglandin inhibition",
        "management": "Avoid if possible. If used, check lithium level within 5 days.",
    },
    {
        "pair": ("lithium", "lisinopril"),
        "severity": "moderate",
        "description": "ACE inhibitors may increase lithium levels through reduced renal clearance.",
        "mechanism": "Reduced renal clearance of lithium",
        "management": "Monitor lithium levels when starting or adjusting ACE inhibitor dose.",
    },
    # QT prolongation combinations
    {
        "pair": ("amiodarone", "sotalol"),
        "severity": "critical",
        "description": "Additive QT prolongation risking torsades de pointes and sudden cardiac death.",
        "mechanism": "Additive potassium channel blockade (IKr)",
        "management": "Generally contraindicated. If used, continuous cardiac monitoring required.",
    },
    {
        "pair": ("methadone", "ondansetron"),
        "severity": "moderate",
        "description": "Additive QT prolongation risk, especially at higher doses.",
        "mechanism": "Additive hERG channel blockade",
        "management": "Use lowest effective doses. Monitor ECG if high doses or other risk factors.",
    },
    # Clopidogrel + PPI
    {
        "pair": ("clopidogrel", "omeprazole"),
        "severity": "moderate",
        "description": "Omeprazole inhibits CYP2C19, reducing conversion of clopidogrel to its active metabolite and decreasing antiplatelet effect.",
        "mechanism": "CYP2C19 inhibition reduces prodrug activation",
        "management": "Use pantoprazole instead (less CYP2C19 inhibition). FDA warns against omeprazole + clopidogrel.",
    },
    # Thyroid + Calcium/Iron
    {
        "pair": ("levothyroxine", "calcium carbonate"),
        "severity": "moderate",
        "description": "Calcium reduces levothyroxine absorption by forming insoluble complexes in the gut.",
        "mechanism": "Chelation reduces GI absorption",
        "management": "Separate doses by at least 4 hours. Take levothyroxine on empty stomach.",
    },
    {
        "pair": ("levothyroxine", "ferrous sulfate"),
        "severity": "moderate",
        "description": "Iron reduces levothyroxine absorption through chelation in the gut.",
        "mechanism": "Chelation reduces GI absorption",
        "management": "Separate doses by at least 4 hours.",
    },
    # Fluoroquinolone + NSAIDs
    {
        "pair": ("ciprofloxacin", "ibuprofen"),
        "severity": "moderate",
        "description": "Increased seizure risk. NSAIDs may inhibit GABA binding in the presence of fluoroquinolones.",
        "mechanism": "GABA receptor antagonism",
        "management": "Monitor for CNS symptoms. Avoid in patients with seizure history.",
    },
    # Diabetes — sulfonylurea + beta-blocker
    {
        "pair": ("glipizide", "metoprolol"),
        "severity": "moderate",
        "description": "Beta-blockers may mask hypoglycemia symptoms (tachycardia, tremor) and prolong hypoglycemic episodes.",
        "mechanism": "Beta-blockade masks adrenergic hypoglycemia warning signs",
        "management": "Educate patient to monitor blood glucose frequently. Recognize non-adrenergic hypoglycemia symptoms (sweating, hunger).",
    },
    # Metformin + ACE inhibitor (common combo, low severity)
    {
        "pair": ("metformin", "lisinopril"),
        "severity": "low",
        "description": "Generally safe and commonly co-prescribed. Minor risk of lactic acidosis if ACE inhibitor causes renal impairment.",
        "mechanism": "Potential renal function changes affecting metformin clearance",
        "management": "Monitor renal function periodically. Standard of care for diabetic patients with hypertension.",
    },
    # Statin + Amlodipine
    {
        "pair": ("simvastatin", "amlodipine"),
        "severity": "moderate",
        "description": "Amlodipine inhibits CYP3A4, increasing simvastatin levels and myopathy risk.",
        "mechanism": "CYP3A4 inhibition",
        "management": "Limit simvastatin to 20mg/day with amlodipine. Consider atorvastatin as alternative.",
    },
]


# ── Severity Normalization ────────────────────────────────────

_SEVERITY_NORMALIZE = {
    "contraindicated": "critical",
    "severe": "critical",
    "major": "critical",
    "critical": "critical",
    "high": "high",
    "significant": "high",
    "moderate": "moderate",
    "minor": "low",
    "low": "low",
}


def _normalize_severity(raw: str) -> str:
    """Map external severity labels to our 4-tier system. What nobody rated stays unrated."""
    return _SEVERITY_NORMALIZE.get(str(raw or "").lower().strip(), "unrated")


def _drug_name_key(name: str) -> str:
    """Normalize a drug name for comparison."""
    return name.lower().strip()


def _drug_matches(name_a: str, name_b: str) -> bool:
    """Whether two names mean the same medicine: one holds the other as a whole word.

    A long name may stand inside a word too, like "omeprazole" in "esomeprazole".
    A short one may not: "iron" is in "spironolactone".
    """
    short, long = sorted((_drug_name_key(name_a), _drug_name_key(name_b)), key=len)
    if not short:
        return False
    return (len(short) >= 8 and short in long) or bool(re.search(rf"(?<![a-z0-9]){re.escape(short)}(?![a-z0-9])", long))


# ── Static Fallback Lookup ────────────────────────────────────

def _static_lookup(drug_a: str, drug_b: str) -> Optional[dict]:
    """
    Search the static interaction table for a matching pair.
    Returns interaction dict or None.
    """
    a_key = _drug_name_key(drug_a)
    b_key = _drug_name_key(drug_b)

    for entry in STATIC_INTERACTIONS:
        p0 = _drug_name_key(entry["pair"][0])
        p1 = _drug_name_key(entry["pair"][1])

        if (_drug_matches(a_key, p0) and _drug_matches(b_key, p1)) or \
           (_drug_matches(a_key, p1) and _drug_matches(b_key, p0)):
            return {
                "description": entry["description"],
                "severity": entry["severity"],
                "mechanism": entry["mechanism"],
                "management": entry.get("management", ""),
                "source": "Static Clinical Knowledge Base",
            }

    return None


def medicine_pairs(timeline: dict, analysis: dict) -> list:
    """The pairs of medicines with something known about taking them together, for the printout and Visit Prep."""
    return InteractionTimelineAnalyzer().analyze(
        timeline.get("medications") or [], analysis.get("drug_interactions") or [],
        timeline.get("symptoms") or [], timeline.get("genetics") or [])["overlap_zones"]


def question_for_pair(pair: dict) -> str:
    both = f"{pair['med_a']} and {pair['med_b']}"
    if pair["overlap_start"]:
        return f"I take {both} together. Is there anything we should watch for?"
    return f"{both} are both on my list of medicines. Should I take them together, and is there anything we should watch for?"


class InteractionTimelineAnalyzer:
    """
    Analyzes medication overlap windows for drug-drug interactions,
    correlates symptoms during overlap periods, and integrates
    pharmacogenomic context.
    """

    def analyze(
        self,
        medications: list[dict],
        interactions: list[dict],
        symptoms: list[dict],
        genetics: list[dict],
    ) -> dict:
        """
        Analyze drug interaction timeline.

        Args:
            medications: List of medication dicts with name, start_date, end_date, status
            interactions: Pre-computed drug interactions (from analysis pipeline)
            symptoms: List of symptom dicts with episodes
            genetics: List of genetic variant dicts

        Returns:
            {
                overlap_zones: [{
                    med_a, med_b,
                    overlap_start, overlap_end,
                    duration_days,
                    interaction: {description, severity, mechanism, source},
                    symptoms_during: [{symptom_name, why, when}],
                    pgx_flags: [{gene, variant, impact, source}],
                }],
                interaction_summary: str,
                pharmacogenomic_flags: [{gene, drug, variant, impact}],
            }
        """
        today = date.today()

        # Parse medications into a normalized form
        parsed_meds = self._parse_medications(medications, today)

        if len(parsed_meds) < 2:
            logger.info("InteractionTimeline: fewer than 2 medications, no pairs to check")
            return {
                "overlap_zones": [],
                "interaction_summary": "Fewer than 2 medications on file. No interaction analysis needed.",
                "pharmacogenomic_flags": [],
            }

        # Parse genetic variants
        pgx_map = self._build_pgx_map(genetics)

        # Build pre-computed interaction lookup from pipeline data
        precomputed = self._index_precomputed_interactions(interactions)

        # Check every medication pair
        overlap_zones = []
        all_pgx_flags = []

        for med_a, med_b in itertools.combinations(parsed_meds, 2):
            if med_a["start"] and med_b["start"]:
                # Calculate overlap
                overlap = self._calculate_overlap(med_a, med_b)
                if overlap is None:
                    continue

                overlap_start, overlap_end = overlap
                duration_days = (overlap_end - overlap_start).days
                if duration_days < 1:
                    continue
            elif min(med_a["end"], med_b["end"]) >= today:
                # Both are on the list now. Since when they are taken together, nobody wrote down.
                overlap_start, overlap_end, duration_days = None, today, None
            else:
                continue

            # Look up interaction, under every name of the two medicines
            interaction = next(filter(None, (
                self._find_interaction(one, other, precomputed)
                for one in med_a["names"] for other in med_b["names"]
            )), None)
            if interaction is None:
                continue

            symptoms_during = logged_with(
                symptoms, (med_a["display_name"], med_b["display_name"]), overlap_start, overlap_end
            ) if overlap_start else []

            # Check PGx flags for both medications
            pgx_flags = self._check_pgx(med_a["name"], med_b["name"], pgx_map)
            all_pgx_flags.extend(pgx_flags)

            overlap_zones.append({
                "med_a": med_a["display_name"],
                "med_b": med_b["display_name"],
                "med_a_start": med_a["start"] and str(med_a["start"]),
                "med_a_end": str(med_a["end"]),
                "med_b_start": med_b["start"] and str(med_b["start"]),
                "med_b_end": str(med_b["end"]),
                "overlap_start": overlap_start and str(overlap_start),
                "overlap_end": str(overlap_end),
                "duration_days": duration_days,
                "is_active": overlap_end >= today,
                "interaction": interaction,
                "symptoms_during": symptoms_during,
                "pgx_flags": pgx_flags,
            })

        # Sort by severity (critical first), then by duration descending
        severity_rank = {"critical": 0, "high": 1, "moderate": 2, "low": 3}
        overlap_zones.sort(key=lambda z: (
            severity_rank.get(z["interaction"]["severity"], 4),
            -(z["duration_days"] or 0),
        ))

        # Deduplicate pgx flags
        seen_pgx = set()
        unique_pgx = []
        for flag in all_pgx_flags:
            key = (flag["gene"], flag["drug"])
            if key not in seen_pgx:
                seen_pgx.add(key)
                unique_pgx.append(flag)

        # Build summary
        summary = self._build_summary(overlap_zones)

        logger.info(
            "InteractionTimeline: %d overlap zones found among %d medications "
            "(%d active overlaps)",
            len(overlap_zones),
            len(parsed_meds),
            sum(1 for z in overlap_zones if z["is_active"]),
        )

        return {
            "overlap_zones": overlap_zones,
            "interaction_summary": summary,
            "pharmacogenomic_flags": unique_pgx,
        }

    # ── Medication Parsing ────────────────────────────────────

    def _parse_medications(self, medications: list[dict], today: date) -> list[dict]:
        """Parse medications into a normalized form with date objects.

        "start" is None for a medicine that is on the list now without a start date.
        """
        parsed = []
        for med in medications:
            name = (med.get("name") or "").strip()
            if not name:
                continue

            status = (med.get("status") or "").lower()

            start = self._parse_date(med.get("start_date"))
            end = self._parse_date(med.get("end_date"))

            # A start that is still to come says nothing about now
            if start and start > today:
                start = None
            # Without a start, only a medicine that is still taken can stand beside another
            if start is None and end and end < today:
                continue

            # Stopped on a day nobody wrote down: how long it was taken with others is not known
            if end is None and status in ("discontinued", "stopped", "completed"):
                continue

            # If no end_date, treat as still active (use today)
            if end is None:
                end = today

            names = [name, str(med.get("generic_name") or "").strip()]
            names += [generic_name(_key(one)) for one in names]
            parsed.append({
                "name": name,
                "display_name": name,
                "names": list(dict.fromkeys(filter(None, names))),
                "name_key": names[3] or names[2] or _key(names[1]) or _key(name) or _drug_name_key(name),
                "start": start,
                "end": end,
                "status": status,
            })

        # A changed dose is stored as a course of its own. The medicine was taken all the while,
        # so courses that follow each other without a gap are one here.
        joined = {}
        for med in sorted((med for med in parsed if med["start"]), key=lambda m: m["start"]):
            courses = joined.setdefault(med["name_key"], [])
            if courses and (med["start"] - courses[-1]["end"]).days <= 1:
                if med["end"] >= courses[-1]["end"]:
                    courses[-1].update(end=med["end"], status=med["status"])
            else:
                courses.append(med)
        # A second mention without a date adds nothing to a course that still runs, or to another such mention
        running = {key for key, courses in joined.items() if courses[-1]["end"] >= today}
        for med in parsed:
            if not med["start"] and med["name_key"] not in running:
                running.add(med["name_key"])
                joined.setdefault(med["name_key"], []).append(med)
        return [med for med in parsed if any(med is course for course in joined.get(med["name_key"], ()))]

    @staticmethod
    def _parse_date(value) -> Optional[date]:
        """Parse a date from various formats."""
        if value is None:
            return None
        if isinstance(value, date):
            return value
        if isinstance(value, str):
            value = value.strip()
            if not value:
                return None
            # Try ISO format
            for fmt in ("%Y-%m-%d", "%m/%d/%Y", "%Y-%m-%dT%H:%M:%S"):
                try:
                    from datetime import datetime
                    return datetime.strptime(value, fmt).date()
                except ValueError:
                    continue
        return None

    # ── Overlap Calculation ───────────────────────────────────

    @staticmethod
    def _calculate_overlap(
        med_a: dict, med_b: dict
    ) -> Optional[tuple[date, date]]:
        """
        Calculate the temporal overlap between two medications.

        Returns (overlap_start, overlap_end) or None if no overlap.
        """
        overlap_start = max(med_a["start"], med_b["start"])
        overlap_end = min(med_a["end"], med_b["end"])

        if overlap_start < overlap_end:
            return (overlap_start, overlap_end)
        return None

    # ── Interaction Lookup ────────────────────────────────────

    def _find_interaction(
        self,
        drug_a: str,
        drug_b: str,
        precomputed: dict,
    ) -> Optional[dict]:
        """
        Find a known interaction between two drugs.

        Lookup order:
          1. Pre-computed interactions from the pipeline
          2. Static fallback table

        Nothing is looked up remotely: DDinter has no public API, and NLM
        retired its Drug Interaction API in January 2024.
        """
        # 1. Check pre-computed interactions
        result = self._check_precomputed(drug_a, drug_b, precomputed)
        if result:
            return result

        # 2. Static fallback
        result = _static_lookup(drug_a, drug_b)
        if result:
            logger.info(
                "InteractionTimeline: using static fallback for a medication pair"
            )
            return result

        return None

    def _check_precomputed(
        self, drug_a: str, drug_b: str, precomputed: dict
    ) -> Optional[dict]:
        """Check pre-computed interactions from the pipeline."""
        a_key = _drug_name_key(drug_a)
        b_key = _drug_name_key(drug_b)
        pair_key = tuple(sorted([a_key, b_key]))

        if pair_key in precomputed:
            return precomputed[pair_key]

        # Try substring matching against precomputed keys
        for key, interaction in precomputed.items():
            if (_drug_matches(a_key, key[0]) and _drug_matches(b_key, key[1])) or \
               (_drug_matches(a_key, key[1]) and _drug_matches(b_key, key[0])):
                return interaction

        return None

    def _index_precomputed_interactions(
        self, interactions: list[dict]
    ) -> dict:
        """
        Build a lookup dict from pre-computed pipeline interactions.
        Key: tuple of sorted lowercase drug names.
        """
        index = {}
        for ix in interactions:
            drug_a = (ix.get("drug_a") or "").strip()
            drug_b = (ix.get("drug_b") or ix.get("interacting_drug") or "").strip()
            if not drug_a or not drug_b:
                continue

            pair_key = tuple(sorted([
                _drug_name_key(drug_a),
                _drug_name_key(drug_b),
            ]))

            index[pair_key] = {
                "description": ix.get("description", ""),
                "severity": _normalize_severity(
                    ix.get("severity", "unknown")
                ),
                "mechanism": ix.get("mechanism", ""),
                "management": ix.get("management_strategy", ix.get("management", "")),
                "source": ix.get("source", "Pipeline Analysis"),
            }

        return index

    # ── Pharmacogenomic Context ───────────────────────────────

    def _build_pgx_map(self, genetics: list[dict]) -> dict:
        """
        Build a map of gene -> variant info from patient genetics.
        """
        pgx_map = {}
        for variant in genetics:
            gene = (variant.get("gene") or "").strip().upper()
            if not gene:
                continue

            pgx_map[gene] = {
                "gene": gene,
                "variant": variant.get("variant", ""),
                "phenotype": variant.get("phenotype", ""),
                "clinical_significance": variant.get("clinical_significance", ""),
            }

        return pgx_map

    def _check_pgx(
        self, drug_a: str, drug_b: str, pgx_map: dict
    ) -> list[dict]:
        """
        Check if either medication in the pair has known gene-drug
        interactions with the patient's genetic profile.
        """
        flags = []

        try:
            from src.analysis.diagnostic_engine.pharmacogenomics import (
                PGX_INTERACTIONS,
                advice_for,
                gene_result_types,
            )
        except ImportError:
            logger.warning("InteractionTimeline: pharmacogenomics module not available")
            return flags

        for drug_name in [drug_a, drug_b]:
            drug_lower = drug_name.lower()

            for gene, profiles in PGX_INTERACTIONS.items():
                # Check if patient has this gene tested
                if gene not in pgx_map:
                    continue

                patient_gene = pgx_map[gene]
                patient_types = gene_result_types(patient_gene)

                for phenotype_key, profile in profiles.items():
                    listed = next((d for d in profile["drugs_affected"] if _drug_matches(drug_lower, d.lower())), None)

                    if listed:
                        if phenotype_key in patient_types:
                            flags.append({
                                "gene": gene,
                                "drug": drug_name,
                                "variant": patient_gene.get("variant", ""),
                                "phenotype": patient_gene.get("phenotype", ""),
                                "impact": profile["impact"],
                                "severity": profile["severity"],
                                "action": advice_for(profile, listed),
                                "source": "Pharmacogenomic Knowledge Base",
                            })

        return flags

    # ── Summary Generation ────────────────────────────────────

    def _build_summary(self, overlap_zones: list[dict]) -> str:
        """Build a human-readable summary of the interaction timeline."""
        if not overlap_zones:
            return "No overlapping medication periods with known interactions were found."

        total = len(overlap_zones)
        active = sum(1 for z in overlap_zones if z["is_active"])
        critical = sum(1 for z in overlap_zones
                       if z["interaction"]["severity"] == "critical")
        high = sum(1 for z in overlap_zones
                   if z["interaction"]["severity"] == "high")

        parts = [f"{total} drug interaction overlap"]
        if total > 1:
            parts[0] += "s"
        parts[0] += " found"

        severity_parts = []
        if critical:
            severity_parts.append(f"{critical} critical")
        if high:
            severity_parts.append(f"{high} high-severity")
        if severity_parts:
            parts.append(f"({', '.join(severity_parts)})")

        if active:
            parts.append(
                f"-- {active} currently active"
            )

        parts.append(
            ". Discuss with your doctor before making any medication changes."
        )

        return " ".join(parts)
