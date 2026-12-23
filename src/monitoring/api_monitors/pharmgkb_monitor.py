"""
Clinical Intelligence Hub — PharmGKB Monitoring

Checks for updated pharmacogenomic guidelines and drug-gene
annotations relevant to the patient's genetic profile.

Uses the REST API of ClinPGx, as PharmGKB is called now (free, public).
API: https://api.clinpgx.org/
"""

import json
import logging
import urllib.error
import urllib.parse
import urllib.request

from src.models import AlertSeverity, MonitoringAlert, PatientProfile
from src.monitoring.search_terms import SearchTerms
from src.validation._http import urlopen_in_turn

logger = logging.getLogger("CIH-Monitor-PharmGKB")

API_BASE = "https://api.clinpgx.org/v1/data"


class PharmGKBMonitor:
    """Monitors PharmGKB for pharmacogenomic updates."""

    def __init__(self, search_terms: SearchTerms = None):
        self._search_terms = search_terms or SearchTerms()

    def check(self, profile: PatientProfile) -> list[MonitoringAlert]:
        """
        Check PharmGKB for updated drug-gene guidelines.

        Args:
            profile: Patient profile with genetic and medication data

        Returns:
            List of monitoring alerts
        """
        alerts = []
        timeline = profile.clinical_timeline

        if not timeline:
            return []

        # Without remarks such as "(blood thinner)", as PharmGKB names them
        patient_meds = {
            self._search_terms.clean(m.name).lower()
            for m in (timeline.medications or [])
            if m.status and getattr(m.status, "value", str(m.status)).lower() in ("active", "prn")
        }

        # Check gene-based clinical annotations
        for variant in (timeline.genetics or []):
            gene = self._search_terms.clean(variant.gene)
            if not gene:
                continue

            try:
                annotations = self._get_clinical_annotations(gene)

                for ann in annotations:
                    # Check if any of patient's medications appear
                    ann_drugs = ann.get("drugs", [])
                    matching_drugs = [
                        d for d in ann_drugs
                        if d.lower() in patient_meds
                    ]

                    if matching_drugs:
                        for drug in matching_drugs:
                            alerts.append(MonitoringAlert(
                                source="PharmGKB",
                                title=f"PGx update: {variant.gene} + {drug}",
                                description=(
                                    f"PharmGKB clinical annotation for "
                                    f"{variant.gene} and {drug}: "
                                    f"{ann.get('summary', 'Updated guidance available.')}."
                                ),
                                relevance_explanation=(
                                    f"Patient has {variant.gene} {variant.variant} "
                                    f"({variant.phenotype}) and takes {drug}."
                                ),
                                severity=AlertSeverity.HIGH,
                                url=ann.get("url"),
                                finding_id=ann["id"] and f"{variant.gene} {drug} {ann['id']}",
                                state=str(ann.get("summary")),
                            ))

            except Exception as e:
                self._search_terms.failed["PharmGKB"] += 1
                logger.debug(
                    "PharmGKB check failed (error_type=%s)",
                    type(e).__name__,
                )

        # Check for guideline updates on patient's medications
        for med in (timeline.medications or []):
            if not med.status or getattr(med.status, "value", str(med.status)).lower() not in ("active", "prn"):
                continue
            med_name = self._search_terms.clean(med.name)
            if not med_name:
                continue

            try:
                guidelines = self._get_drug_guidelines(med_name)
                for gl in guidelines[:1]:  # Limit per medication
                    alerts.append(MonitoringAlert(
                        source="PharmGKB",
                        title=f"PGx guideline: {med.name}",
                        description=(
                            f"Pharmacogenomic guideline for {med.name}: "
                            f"{gl.get('name', '')}. "
                            f"Source: {gl.get('source', 'CPIC/DPWG')}."
                        ),
                        relevance_explanation=(
                            f"Patient takes {med.name}. Guideline may "
                            f"recommend dose adjustments based on genetic profile."
                        ),
                        severity=AlertSeverity.MODERATE,
                        url=gl.get("url"),
                        finding_id=gl["id"] and f"{med.name} {gl['id']}",
                        state=str(gl.get("name")),
                    ))
            except Exception as e:
                self._search_terms.failed["PharmGKB"] += 1
                logger.debug(
                    "PharmGKB guideline check failed (error_type=%s)",
                    type(e).__name__,
                )

        logger.info(f"PharmGKB monitor found {len(alerts)} alerts")
        return alerts

    def _get_clinical_annotations(self, gene: str) -> list[dict]:
        """Get clinical annotations for a gene from PharmGKB."""
        results = []
        symbol = urllib.parse.quote(gene)
        for item in self._ask(f"summaryAnnotation?view=min&location.genes.symbol={symbol}"):
            results.append({
                "id": item["id"],
                "drugs": [chemical["name"] for chemical in item["relatedChemicals"]],
                # Such as "CYP2C19*1, CYP2C19*2; clopidogrel (level 1A Efficacy)"
                "summary": item["name"],
                "url": f"https://www.clinpgx.org/summaryAnnotation/{item['id']}",
            })

        return results

    def _get_drug_guidelines(self, drug_name: str) -> list[dict]:
        """Get pharmacogenomic guidelines for a drug."""
        results = []
        name = urllib.parse.quote(drug_name.lower())  # It knows no "Clopidogrel"
        for item in self._ask(f"guidelineAnnotation?relatedChemicals.name={name}"):
            results.append({
                "id": item["id"],
                "name": item["name"],
                "source": item["source"],
                "url": f"https://www.clinpgx.org/guidelineAnnotation/{item['id']}",
            })

        return results

    @staticmethod
    def _ask(question: str) -> list[dict]:
        """The records that PharmGKB finds. Raises when its answer can't be read."""
        req = urllib.request.Request(
            f"{API_BASE}/{question}", headers={"User-Agent": "ClinicalIntelligenceHub/1.0"}
        )
        try:
            with urlopen_in_turn(req) as response:
                return json.loads(response.read().decode())["data"]
        except urllib.error.HTTPError as e:
            # An address that is gone gives a 404 too, but not with this message
            if e.code == 404 and b"No results" in e.read():
                return []
            raise
