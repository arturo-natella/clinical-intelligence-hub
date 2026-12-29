"""
Clinical Intelligence Hub — RxNorm Monitoring

Checks for medicines that RxNorm has retired, such as a brand that is
no longer sold. NLM retired its Drug Interaction API in January 2024, so
the monitor no longer checks for new interaction data.

Uses the free NLM RxNorm API.
"""

import logging

from src.models import AlertSeverity, MonitoringAlert, PatientProfile
from src.monitoring.api_monitors import as_recorded
from src.monitoring.search_terms import SearchTerms

logger = logging.getLogger("CIH-Monitor-RxNorm")

# RxNorm's term types for a brand, an ingredient, one of its salts, and several ingredients
NAME_TYPES = ("BN", "IN", "PIN", "MIN")


class RxNormMonitor:
    """Monitors RxNorm for medication-related changes."""

    def __init__(self, search_terms: SearchTerms = None):
        self._search_terms = search_terms or SearchTerms()
        self._client = None
        try:
            from src.validation.rxnorm import RxNormClient
            self._client = RxNormClient()
        except Exception:
            self._search_terms.failed["RxNorm"] += 1
            logger.debug("RxNorm client not available")

    def check(self, profile: PatientProfile) -> list[MonitoringAlert]:
        """
        Check RxNorm for medication updates.

        Args:
            profile: Patient profile with medications

        Returns:
            List of monitoring alerts
        """
        alerts = []
        timeline = profile.clinical_timeline

        if not self._client or not timeline or not timeline.medications:
            return []

        active_meds = [
            m for m in timeline.medications
            if m.status and getattr(m.status, "value", str(m.status)).lower() in ("active", "prn")
        ]

        for med in active_meds:
            med_name = self._search_terms.clean(med.name)
            if not med_name:
                continue

            try:
                resolved = self._client.resolve_medication(med_name)
                # A medicine that is still listed has a term type
                if not resolved or resolved.get("tty"):
                    continue

                concept = self._client.get_status(resolved["rxcui"])
                # The closest match can be another medicine: "Baby Gas" for "baby aspirin".
                # And RxNorm retires entries like "metformin 500 MG", which is no news
                if concept.get("tty") not in NAME_TYPES or (
                    concept["name"].lower() != med_name.lower()
                ):
                    continue

                status = concept["status"]
                if status.lower() in ("obsolete", "remapped"):
                    alerts.append(MonitoringAlert(
                        source="RxNorm",
                        title=f"Medication status change: {med.name}",
                        description=(
                            f"{med.name} has been marked as '{status}' in RxNorm. "
                            f"This may indicate the medication has been "
                            f"discontinued or renamed."
                        ),
                        relevance_explanation=(
                            "Patient is currently prescribed "
                            f"{as_recorded(med.name, details=(med.dosage, med.frequency))}."
                        ),
                        severity=AlertSeverity.HIGH,
                    ))

            except Exception as e:
                self._search_terms.failed["RxNorm"] += 1
                logger.debug(
                    "RxNorm check failed (error_type=%s)",
                    type(e).__name__,
                )

        self._search_terms.failed["RxNorm"] += self._client.failed
        logger.info(f"RxNorm monitor found {len(alerts)} alerts")
        return alerts
