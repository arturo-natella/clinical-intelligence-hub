"""Which type a gene result names: the pages must not turn a normal result into a risk."""

import pytest

from src.analysis.diagnostic_engine.pharmacogenomics import PharmacogenomicEngine
from src.analysis.interaction_timeline import InteractionTimelineAnalyzer


def _collisions(gene: dict, *medicines: str) -> list[tuple[str, str]]:
    found = PharmacogenomicEngine().analyze({"clinical_timeline": {
        "genetics": [gene],
        "medications": [{"name": name, "status": "active"} for name in medicines],
    }})
    return [(c["gene"], c["drug"].lower()) for c in found["collisions"]]


def _timeline_flags(gene: dict, medicine: str) -> list[str]:
    engine = InteractionTimelineAnalyzer()
    return [f["gene"] for f in engine._check_pgx(medicine, "Aspirin", engine._build_pgx_map([gene]))]


@pytest.mark.parametrize("gene", [
    # "um" stands for ultra-rapid metabolizer and is also in "serum"; "im" is also in "impact".
    {"gene": "CYP2D6", "phenotype": "Normal metabolizer", "implications": "Serum levels are as expected."},
    {"gene": "CYP2D6", "phenotype": "Normal metabolizer", "implications": "No impact on the dose."},
    {"gene": "CYP2D6", "variant": "*1/*1", "implications": "Serum levels are as expected."},
    {"gene": "CYP2D6", "phenotype": "Normal metabolizer (not a poor metabolizer)"},
    {"gene": "CYP2D6", "phenotype": "Extensive metabolizer", "implications": "Poor pain relief has other causes."},
])
def test_a_normal_result_is_no_risk(gene):
    assert _collisions(gene, "Codeine", "Tramadol") == []
    assert _timeline_flags(gene, "Codeine") == []


@pytest.mark.parametrize("gene", [
    {"gene": "HLA-B", "variant": "*5701", "phenotype": "Negative"},
    {"gene": "HLA-B", "variant": "HLA-B*5701 not detected"},
    {"gene": "HLA-B", "variant": "*5701", "clinical_significance": "Negative"},
])
def test_a_negative_result_is_no_risk(gene):
    assert _collisions(gene, "Abacavir") == []
    assert _timeline_flags(gene, "Abacavir") == []


@pytest.mark.parametrize("gene, medicine", [
    ({"gene": "HLA-B", "variant": "*5701", "phenotype": "Positive"}, "Abacavir"),
    ({"gene": "CYP2D6", "phenotype": "Poor Metabolizer"}, "Codeine"),
    ({"gene": "CYP2D6", "phenotype": "PM"}, "Codeine"),
    ({"gene": "SLCO1B1", "variant": "rs4149056 T/C", "implications": "Intermediate function transporter."}, "Simvastatin"),
])
def test_a_risk_is_still_found_on_both_pages(gene, medicine):
    assert _collisions(gene, medicine) == [(gene["gene"], medicine.lower())]
    assert _timeline_flags(gene, medicine) == [gene["gene"]]


def test_the_stated_type_counts_more_than_the_explanation():
    gene = {"gene": "CYP2D6", "phenotype": "Ultra-rapid metabolizer", "implications": "Poor pain relief from codeine."}
    profiles = PharmacogenomicEngine()._parse_genetic_profiles([gene])
    assert [key for _, key, _ in profiles] == ["ultra_rapid_metabolizer"]


def test_a_type_named_only_in_the_explanation_is_found():
    gene = {"gene": "CYP2D6", "variant": "*4/*4", "implications": "Poor metabolizer. Codeine will not work."}
    assert _collisions(gene, "Codeine") == [("CYP2D6", "codeine")]
