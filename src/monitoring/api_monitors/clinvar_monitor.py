"""
Clinical Intelligence Hub — ClinVar Monitoring

Checks for updated variant classifications that may affect
the patient's genetic test results.

Uses NCBI E-utilities (free API).
"""

import json
import logging
import re
import urllib.parse
import urllib.request
from datetime import date, timedelta

from src.models import AlertSeverity, MonitoringAlert, PatientProfile
from src.monitoring.api_monitors import as_recorded
from src.monitoring.search_terms import SearchTerms
from src.validation._http import urlopen_in_turn

logger = logging.getLogger("CIH-Monitor-ClinVar")

EUTILS_BASE = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"


class ClinVarMonitor:
    """Monitors ClinVar for reclassified genetic variants."""

    def __init__(self, api_key: str = None, email: str = None,
                 search_terms: SearchTerms = None):
        self._api_key = api_key
        self._email = email or "clinicalintelligencehub@example.com"
        self._search_terms = search_terms or SearchTerms()

    def check(self, profile: PatientProfile,
              days_back: int = 30) -> list[MonitoringAlert]:
        """
        Check ClinVar for reclassified variants relevant to the patient.

        Args:
            profile: Patient profile with genetic data
            days_back: Days to look back for changes

        Returns:
            List of monitoring alerts
        """
        alerts = []
        timeline = profile.clinical_timeline

        if not timeline or not timeline.genetics:
            return []

        cutoff = date.today() - timedelta(days=days_back)
        date_str = cutoff.strftime("%Y/%m/%d")

        for variant in timeline.genetics:
            gene = self._search_terms.clean(variant.gene)
            if not gene:
                continue
            stored = as_recorded(variant.gene, variant.variant, details=[variant.phenotype])

            try:
                query = f"{gene}[gene] AND {date_str}:3000[MDAT]"
                results = self._search_clinvar(query, max_results=5)

                for result in results:
                    title = result.get("title", "")
                    significance = result.get("clinical_significance", "")

                    # Alert if significance changed or new entry. The labs disagree on one
                    # with "Conflicting classifications of pathogenicity"
                    if re.search(r"\bpathogenic\b", significance, re.IGNORECASE):
                        alerts.append(MonitoringAlert(
                            source="ClinVar",
                            title=f"Variant update: {variant.gene}",
                            description=(
                                f"ClinVar updated classification for "
                                f"{variant.gene}: {title}. "
                                f"Current significance: {significance}."
                            ),
                            relevance_explanation=(
                                f"Patient has {stored}. "
                                f"Updated classification may affect clinical guidance."
                            ),
                            severity=AlertSeverity.HIGH,
                            finding_id=f"{variant.gene} {result['uid']}",
                            state=significance,
                        ))
                    elif significance:
                        alerts.append(MonitoringAlert(
                            source="ClinVar",
                            title=f"Variant update: {variant.gene}",
                            description=(
                                f"New ClinVar entry for {variant.gene}: {title}. "
                                f"Significance: {significance}."
                            ),
                            relevance_explanation=(
                                f"Patient has {as_recorded(variant.gene, variant.variant)}."
                            ),
                            severity=AlertSeverity.LOW,
                            finding_id=f"{variant.gene} {result['uid']}",
                            state=significance,
                        ))

            except Exception as e:
                self._search_terms.failed["ClinVar"] += 1
                logger.debug(
                    "ClinVar check failed (error_type=%s)",
                    type(e).__name__,
                )

        logger.info(f"ClinVar monitor found {len(alerts)} alerts")
        return alerts

    def _search_clinvar(self, query: str, max_results: int = 5) -> list[dict]:
        """Search ClinVar via E-utilities. Raises when its answer can't be read."""
        # Step 1: esearch for IDs
        params = {
            "db": "clinvar",
            "term": query,
            "retmax": str(max_results),
            "retmode": "json",
            "email": self._email,
        }
        if self._api_key:
            params["api_key"] = self._api_key

        url = f"{EUTILS_BASE}/esearch.fcgi?{urllib.parse.urlencode(params)}"

        req = urllib.request.Request(
            url, headers={"User-Agent": "ClinicalIntelligenceHub/1.0"}
        )
        with urlopen_in_turn(req) as response:
            data = json.loads(response.read().decode())

        ids = data["esearchresult"]["idlist"]
        if not ids:
            return []

        # Step 2: esummary for details
        params2 = {
            "db": "clinvar",
            "id": ",".join(ids),
            "retmode": "json",
            "email": self._email,
        }
        if self._api_key:
            params2["api_key"] = self._api_key

        url2 = f"{EUTILS_BASE}/esummary.fcgi?{urllib.parse.urlencode(params2)}"
        req2 = urllib.request.Request(
            url2, headers={"User-Agent": "ClinicalIntelligenceHub/1.0"}
        )
        with urlopen_in_turn(req2) as response2:
            summary = json.loads(response2.read().decode())

        results = []
        for uid in ids:
            entry = summary["result"].get(uid, {})
            # It was called clinical_significance until 2024
            classification = (
                entry.get("germline_classification") or entry.get("clinical_significance")
            )
            if classification:
                results.append({
                    "uid": uid,
                    "title": entry.get("title", ""),
                    "clinical_significance": classification["description"],
                })

        # The others were withdrawn, or ClinVar has changed its answer again
        if len(results) < len(ids):
            self._search_terms.failed["ClinVar"] += 1

        return results
