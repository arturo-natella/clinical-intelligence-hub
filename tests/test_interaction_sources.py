"""
Where drug-interaction answers come from now that two sources are gone.

NLM retired its Drug Interaction API on or about January 2, 2024, and
DDinter 2.0 publishes no API, so every request to either got a 404 and the
code moved on to its next source. Pass 5 now takes drug-drug interactions
from the OpenFDA label check, and the RxNorm monitor asks for no interaction
data. test_interaction_timeline.py covers the timeline's precomputed results
and static table.

Remote services are stubbed at their transport (``_api_call``) with canned
answers, and the network guard in conftest.py fails any test that gets past
a stub.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from src.models import (
    ClinicalTimeline,
    Medication,
    MedicationStatus,
    PatientProfile,
    Provenance,
)
from src.monitoring.api_monitors.rxnorm_monitor import RxNormMonitor
from src.validation.drugbank import DrugInteractionChecker
from src.validation.openfda import OpenFDAClient
from src.validation.rxnorm import RXNORM_BASE, RxNormClient
from src.validation.validator import ClinicalValidator

# drug/label.json for warfarin, cut to the fields get_drug_label reads.
# The label text is synthetic.
WARFARIN_LABEL = {
    "results": [
        {
            "openfda": {
                "brand_name": ["Coumadin"],
                "generic_name": ["WARFARIN SODIUM"],
            },
            "drug_interactions": [
                "NSAIDs such as ibuprofen raise the risk of serious bleeding."
            ],
        }
    ]
}

# approximateTerm.json?term=Warfarin and rxcui/11289/properties.json, cut
# down (test_rxnorm_resolution.py has the full responses).
APPROXIMATE_WARFARIN = {
    "approximateGroup": {"candidate": [{"rxcui": "11289", "rank": "1"}]}
}
PROPERTIES_WARFARIN = {
    "properties": {"rxcui": "11289", "name": "warfarin", "tty": "IN"}
}


def _openfda(self, endpoint, params):
    """Answer like OpenFDA: warfarin's label, and HTTP 404 for anything else."""
    if endpoint == "/drug/label.json" and '"Warfarin"' in params["search"]:
        return WARFARIN_LABEL
    return None


def _profile(*names):
    prov = Provenance(source_file="synthetic.pdf")
    return PatientProfile(
        clinical_timeline=ClinicalTimeline(
            medications=[
                Medication(
                    name=name, status=MedicationStatus.ACTIVE, provenance=prov
                )
                for name in names
            ]
        )
    )


def test_drug_interactions_come_from_fda_labels(monkeypatch):
    """Pass 5's interaction check reads FDA labels and asks RxNav nothing."""
    asked_rxnav = []

    def rxnav(url, params):
        asked_rxnav.append(url)
        return None

    monkeypatch.setattr(OpenFDAClient, "_api_call", _openfda)
    monkeypatch.setattr(RxNormClient, "_api_call", staticmethod(rxnav))

    interactions = DrugInteractionChecker().check_interactions([
        {"name": "Warfarin", "status": "active"},
        {"name": "Ibuprofen", "status": "active"},
    ])

    assert [(i.drug_a, i.drug_b, i.source) for i in interactions] == [
        ("Warfarin", "Ibuprofen", "OpenFDA Drug Label"),
    ]
    assert asked_rxnav == []


def test_rxnorm_monitor_asks_for_no_interaction_data(monkeypatch):
    """The monitor no longer asks RxNav for interaction data."""
    asked = []

    def rxnav(url, params):
        asked.append(url)
        if url == f"{RXNORM_BASE}/approximateTerm.json":
            return APPROXIMATE_WARFARIN if params.get("term") == "Warfarin" else None
        if url == f"{RXNORM_BASE}/rxcui/11289/properties.json":
            return PROPERTIES_WARFARIN
        return None

    monkeypatch.setattr(RxNormClient, "_api_call", staticmethod(rxnav))

    RxNormMonitor().check(_profile("Warfarin", "Ibuprofen"))

    # Warfarin resolved, so the monitor got as far as the interaction step.
    assert f"{RXNORM_BASE}/rxcui/11289/properties.json" in asked
    assert [url for url in asked if url.startswith(f"{RXNORM_BASE}/interaction")] == []


def test_pass5_has_no_ddinter_step():
    """Pass 5 no longer returns a DDinter severity list."""
    results = ClinicalValidator().validate(PatientProfile())

    assert "interaction_severity" not in results
