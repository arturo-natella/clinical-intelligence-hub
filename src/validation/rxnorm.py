"""
Clinical Intelligence Hub — Pass 5: RxNorm Medication Validation

Uses the NLM RxNorm REST API to:
  - Standardize medication names (brand → generic mapping)
  - Get RxCUI (RxNorm Concept Unique Identifier)

NLM retired its Drug Interaction API in January 2024, so this client
no longer checks interactions.

Free public API — no API key required.

Salvaged from old deep_research.py RxNorm API call (working code).
"""

import json
import logging
import urllib.parse
import urllib.request
from typing import Optional

logger = logging.getLogger("CIH-RxNorm")

RXNORM_BASE = "https://rxnav.nlm.nih.gov/REST"


class RxNormClient:
    """NLM RxNorm API client for medication standardization."""

    def __init__(self):
        self.failed = 0  # requests without an answer that could be read

    def resolve_medication(self, name: str) -> Optional[dict]:
        """
        Resolve a medication name to its standardized RxNorm entry.

        Approximate matching tolerates misspellings. A brand name resolves to
        its brand concept (e.g., "Coumadin" → RxCUI 202421, tty "BN"), not to
        the generic ingredient.
        """
        try:
            # Try approximate match first (handles misspellings, brand names)
            params = {"term": name, "maxEntries": "1"}
            data = self._api_call(f"{RXNORM_BASE}/approximateTerm.json", params)

            if not data:
                return None

            candidates = data["approximateGroup"].get("candidate", [])
            if not candidates:
                return None

            rxcui = candidates[0].get("rxcui")
            if not rxcui:
                return None

            # Get full properties for the resolved medication
            props = self._get_properties(rxcui)
            if not props:
                return {"rxcui": rxcui, "name": name}

            return {
                "rxcui": rxcui,
                "name": props.get("name", name),
                "synonym": props.get("synonym"),
                "tty": props.get("tty"),  # Term type (e.g., "SBD" for Semantic Branded Drug)
            }

        except Exception as e:
            self.failed += 1
            logger.error("RxNorm resolution failed (error_type=%s)", type(e).__name__)
            return None

    def get_status(self, rxcui: str) -> dict:
        """
        Whether RxNorm still lists a concept. For one that it retired,
        resolve_medication() can't give more than the number.

        Returns its status (such as "Active" or "Obsolete"), name and term
        type (tty), or an empty dict without an answer.
        """
        data = self._api_call(f"{RXNORM_BASE}/rxcui/{rxcui}/historystatus.json", {})
        if not data:
            return {}

        history = data["rxcuiStatusHistory"]
        concept = history["attributes"]
        return {
            "status": history["metaData"]["status"],
            "name": concept["name"],
            "tty": concept["tty"],
        }

    # ── Helpers ──────────────────────────────────────────────

    def _get_properties(self, rxcui: str) -> Optional[dict]:
        """Get properties for an RxCUI."""
        try:
            data = self._api_call(
                f"{RXNORM_BASE}/rxcui/{rxcui}/properties.json",
                {}
            )
            if data:
                return data.get("properties", {})
            return None
        except Exception:
            self.failed += 1
            return None

    def _api_call(self, url: str, params: dict) -> Optional[dict]:
        """Make an API call to RxNorm/NLM."""
        if params:
            query_string = urllib.parse.urlencode(params)
            full_url = f"{url}?{query_string}" if "?" not in url else f"{url}&{query_string}"
        else:
            full_url = url

        try:
            req = urllib.request.Request(
                full_url,
                headers={"User-Agent": "ClinicalIntelligenceHub/1.0"},
            )

            with urllib.request.urlopen(req, timeout=15) as response:
                return json.loads(response.read().decode())

        except urllib.error.HTTPError as e:
            # Not even a 404 means "nothing found": RxNorm says that without an error
            self.failed += 1
            logger.warning("RxNorm HTTP error (status=%s)", e.code)
            return None
        except Exception as e:
            self.failed += 1
            logger.error("RxNorm API call failed (error_type=%s)", type(e).__name__)
            return None
