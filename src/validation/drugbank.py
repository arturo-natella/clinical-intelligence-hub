"""
Clinical Intelligence Hub — Pass 5: DrugBank Drug Interaction Checking

Uses OpenFDA drug labels to identify drug-drug interactions, and a curated
pharmacogenomic map for drug-gene interactions. NLM's free Drug Interaction
API, which this module used to ask first, was retired in January 2024.

For deeper interaction data, DrugBank offers a paid API that this module
could add if the user obtains a key.
"""

import logging
from typing import Optional

from src.models import AlertSeverity, DrugInteraction

logger = logging.getLogger("CIH-DrugBank")


class DrugInteractionChecker:
    """
    Checks drug-drug interactions by cross-referencing OpenFDA drug labels.
    """

    def __init__(self):
        self._openfda = None
        self._setup_clients()

    def check_interactions(self, medications: list) -> list[DrugInteraction]:
        """
        Check for interactions among a list of medications.

        Args:
            medications: List of medication dicts or Medication models

        Returns:
            List of DrugInteraction models
        """
        interactions = []

        # Extract medication names
        med_names = []
        for med in medications:
            name = (med.get("name", "") if isinstance(med, dict)
                    else getattr(med, "name", ""))
            status = (med.get("status", "") if isinstance(med, dict)
                      else getattr(med, "status", ""))
            if name and str(status).lower() in ("active", "prn", "unknown", ""):
                med_names.append(name)

        if len(med_names) < 2:
            return []

        logger.info(f"Checking interactions among {len(med_names)} medications")

        # OpenFDA label cross-reference
        if self._openfda:
            interactions.extend(
                self._openfda.validate_drug_interactions(med_names)
            )

        logger.info(f"Found {len(interactions)} drug interactions")
        return interactions

    def check_drug_gene_interactions(self, medications: list,
                                      genetics: list) -> list[DrugInteraction]:
        """
        Check for drug-gene (pharmacogenomic) interactions.

        Uses known pharmacogenomic relationships to flag medications
        that may be affected by the patient's genetic variants.
        """
        interactions = []

        # Known pharmacogenomic relationships
        # This is a curated subset — full PharmGKB integration is in monitoring
        pgx_map = {
            "CYP2D6": {
                "poor_metabolizer": [
                    "codeine", "tramadol", "tamoxifen", "metoprolol",
                    "fluoxetine", "paroxetine", "venlafaxine", "aripiprazole",
                ],
                "ultrarapid_metabolizer": [
                    "codeine", "tramadol",
                ],
            },
            "CYP2C19": {
                "poor_metabolizer": [
                    "clopidogrel", "omeprazole", "pantoprazole",
                    "escitalopram", "citalopram", "voriconazole",
                ],
            },
            "CYP2C9": {
                "poor_metabolizer": [
                    "warfarin", "phenytoin", "celecoxib", "fluvastatin",
                ],
            },
            "VKORC1": {
                "increased_sensitivity": [
                    "warfarin",
                ],
            },
            "HLA-B*5701": {
                "positive": [
                    "abacavir",
                ],
            },
            "SLCO1B1": {
                "decreased_function": [
                    "simvastatin", "atorvastatin", "rosuvastatin",
                ],
            },
        }

        med_names_lower = set()
        for med in medications:
            name = (med.get("name", "") if isinstance(med, dict)
                    else getattr(med, "name", ""))
            if name:
                med_names_lower.add(name.lower())

        for variant in genetics:
            gene = (variant.get("gene", "") if isinstance(variant, dict)
                    else getattr(variant, "gene", ""))
            phenotype = (variant.get("phenotype", "") if isinstance(variant, dict)
                         else getattr(variant, "phenotype", ""))

            if not gene:
                continue

            # Check if this gene has known PGx relationships
            gene_data = pgx_map.get(gene, {})

            for phenotype_key, affected_drugs in gene_data.items():
                # Check if patient's phenotype matches
                if phenotype and phenotype_key.replace("_", " ") in phenotype.lower():
                    for drug in affected_drugs:
                        if drug in med_names_lower:
                            interactions.append(DrugInteraction(
                                drug_a=drug.title(),
                                gene=gene,
                                severity=AlertSeverity.HIGH,
                                description=(
                                    f"Patient has {gene} {phenotype} variant. "
                                    f"{drug.title()} metabolism may be significantly "
                                    f"affected. Dose adjustment may be needed."
                                ),
                                source="PharmGKB (curated)",
                            ))

        return interactions

    # ── Setup ───────────────────────────────────────────────

    def _setup_clients(self):
        """Initialize API clients."""
        try:
            from src.validation.openfda import OpenFDAClient
            self._openfda = OpenFDAClient()
        except Exception:
            logger.debug("OpenFDA client not available")
