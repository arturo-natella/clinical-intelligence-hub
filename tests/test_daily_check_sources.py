"""
The daily check asks six services. One that it can't reach or can't read must not look like
one that found nothing: the person would take that for good news.

The answers here have the shape of the real ones of 2026-12-23. The person and the findings
are invented.
"""

import pytest

from src.validation.clinvar import ClinVarClient
from test_monitoring_alerts import answers, from_source  # noqa: F401
from test_outbound_privacy import articles, network, run_daily_check, services  # noqa: F401

HAS_CYP2C19 = {"genetics": [{"gene": "CYP2C19", "variant": "*2/*2"}]}


# ── ClinVar ─────────────────────────────────────────────────


def classified_as(text: str, review: str = "", *conditions: str) -> dict:
    return {
        "description": text, "last_evaluated": "2026/11/30 00:00", "review_status": review,
        "fda_recognized_database": "",
        "trait_set": [{"trait_xrefs": [], "trait_name": name} for name in conditions],
    }


def variants(*classifications: dict) -> dict:
    """ClinVar's records 1, 2, 3 and so on. Each has three classifications."""
    records = {str(number): {
        "uid": str(number), "obj_type": "single nucleotide variant",
        "accession": f"VCV00000000{number}", "title": f"NM_000769.4(CYP2C19):c.{number}A>G",
        "germline_classification": classification,
        "clinical_impact_classification": classified_as(""),
        "oncogenicity_classification": classified_as(""),
        "genes": [{"symbol": "CYP2C19", "geneid": "1557", "strand": "+", "source": "submitted"}],
        "molecular_consequence_list": ["missense variant", "initiator_codon_variant"],
        "protein_change": "M1V",
    } for number, classification in enumerate(classifications, 1)}
    return {"result": {"uids": [*records], **records}}


@pytest.fixture
def clinvar_has(answers):  # noqa: F811
    def clinvar_has(*classifications: dict):
        answers["esummary.fcgi?db=clinvar"] = found = variants(*classifications)
        answers["esearch.fcgi?db=clinvar"] = {"esearchresult": {"idlist": found["result"]["uids"]}}

    return clinvar_has


def test_the_daily_check_tells_how_clinvar_classifies_a_variant(run_daily_check, clinvar_has):
    clinvar_has(classified_as("Pathogenic"), classified_as("Uncertain significance"))

    found = from_source(run_daily_check(**HAS_CYP2C19), "ClinVar")
    assert sorted((alert["severity"], alert["description"]) for alert in found) == [
        ("high", "ClinVar updated classification for CYP2C19: NM_000769.4(CYP2C19):c.1A>G. "
                 "Current significance: Pathogenic."),
        ("low", "New ClinVar entry for CYP2C19: NM_000769.4(CYP2C19):c.2A>G. "
                "Significance: Uncertain significance."),
    ]


def test_a_variant_that_nobody_classified_yet_is_no_news(run_daily_check, clinvar_has):
    """Most of the records that ClinVar changes for some genes are like this."""
    clinvar_has(classified_as(""))

    assert from_source(run_daily_check(**HAS_CYP2C19), "ClinVar") == []


def test_a_record_that_clinvar_withdrew_costs_no_other(run_daily_check, clinvar_has, answers):
    clinvar_has(classified_as("Pathogenic"), classified_as("Pathogenic"))
    records = answers["esummary.fcgi?db=clinvar"]["result"]
    records["1"] = {"uid": "1", "error": "cannot get document summary"}

    [alert] = from_source(run_daily_check(**HAS_CYP2C19), "ClinVar")
    assert "c.2A>G" in alert["description"]


def test_the_analysis_reads_the_same_classification(clinvar_has):
    clinvar_has(classified_as("Pathogenic", "practice guideline", "Invented condition", "Another"))

    [variant] = ClinVarClient().search_gene_variants("CYP2C19")
    assert variant == {
        "uid": "1", "title": "NM_000769.4(CYP2C19):c.1A>G", "gene": "CYP2C19",
        "clinical_significance": "Pathogenic", "review_status": "practice guideline",
        "condition": "Invented condition; Another", "variation_type": "single nucleotide variant",
        "accession": "VCV000000001", "url": "https://www.ncbi.nlm.nih.gov/clinvar/variation/1/",
        "source": "ClinVar (NCBI)",
    }


def test_the_analysis_reads_the_details_of_a_variant(clinvar_has):
    clinvar_has(classified_as("Pathogenic", "practice guideline", "Invented condition", "Another"))

    variant = ClinVarClient().get_variant("1")
    assert variant["condition_names"] == ["Invented condition", "Another"]
    assert variant["molecular_consequence"] == "missense variant; initiator_codon_variant"
