"""
RxNorm medication resolution, tested at the client's transport seam.

RxNav's approximateTerm endpoint takes the drug name as ``term``. Any other
parameter name gets HTTP 400 ("Path or Query Parameter error"), which
``RxNormClient._api_call`` turns into None. The canned answers below are
taken from RxNav's real responses for warfarin (checked 2026-11-03).
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from src.validation.rxnorm import RXNORM_BASE, RxNormClient

# approximateTerm.json?term=Warfarin&maxEntries=1, first two of six candidates.
# Every rank-1 tie comes back, and the first candidate carries no name.
APPROXIMATE_WARFARIN = {
    "approximateGroup": {
        "inputTerm": None,
        "candidate": [
            {
                "rxcui": "11289",
                "rxaui": "10327847",
                "score": "12.060799598693848",
                "rank": "1",
                "source": "GS",
            },
            {
                "rxcui": "11289",
                "rxaui": "12253984",
                "score": "12.060799598693848",
                "rank": "1",
                "name": "warfarin",
                "source": "RXNORM",
            },
        ],
    }
}

# rxcui/11289/properties.json
PROPERTIES_WARFARIN = {
    "properties": {
        "rxcui": "11289",
        "name": "warfarin",
        "synonym": "",
        "tty": "IN",
        "language": "ENG",
        "suppress": "N",
        "umlscui": "",
    }
}


def _rxnav(url, params):
    """Answer like RxNav: approximateTerm reads the name from ``term`` only."""
    if url == f"{RXNORM_BASE}/approximateTerm.json":
        if params.get("term") == "Warfarin":
            return APPROXIMATE_WARFARIN
        return None  # HTTP 400 for a missing or misnamed parameter
    if url == f"{RXNORM_BASE}/rxcui/11289/properties.json":
        return PROPERTIES_WARFARIN
    return None


def test_resolve_medication_returns_rxnorm_concept(monkeypatch):
    monkeypatch.setattr(RxNormClient, "_api_call", staticmethod(_rxnav))

    assert RxNormClient().resolve_medication("Warfarin") == {
        "rxcui": "11289",
        "name": "warfarin",
        "synonym": "",
        "tty": "IN",
    }
