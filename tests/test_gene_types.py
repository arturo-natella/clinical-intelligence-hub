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


# The statin gene: one copy of the variant and two copies aren't the same, and neither are the statins.
# CPIC 2022, Table 2: https://pmc.ncbi.nlm.nih.gov/articles/PMC9035072

def _found(gene: dict, *medicines: str) -> list[dict]:
    return PharmacogenomicEngine().analyze({"clinical_timeline": {
        "genetics": [gene], "medications": [{"name": name, "status": "active"} for name in medicines]}})["collisions"]


ONE_COPY = [{"gene": "SLCO1B1", "variant": "rs4149056 T/C"}, {"gene": "SLCO1B1", "variant": "c.521 C/T"},
            {"gene": "SLCO1B1", "variant": "*1/*5"}, {"gene": "SLCO1B1", "phenotype": "Decreased Function"},
            {"gene": "SLCO1B1", "phenotype": "Possible Decreased Function"},
            {"gene": "SLCO1B1", "phenotype": "Intermediate function"}]
TWO_COPIES = [{"gene": "SLCO1B1", "variant": "rs4149056 C/C"}, {"gene": "SLCO1B1", "variant": "*5/*5"},
              {"gene": "SLCO1B1", "variant": "*5/*15"}, {"gene": "SLCO1B1", "phenotype": "Poor Function"},
              {"gene": "SLCO1B1", "phenotype": "Low function"}, {"gene": "SLCO1B1", "phenotype": "Poor Transporter"}]


@pytest.mark.parametrize("gene", ONE_COPY)
def test_one_copy_of_the_statin_variant_is_a_decreased_function(gene):
    found, = _found(gene, "Atorvastatin")
    assert found["severity"] == "moderate" and "40 mg or less" in found["action"]
    assert "poor" not in str(found).lower()


@pytest.mark.parametrize("gene", TWO_COPIES)
def test_two_copies_are_found_and_weigh_more(gene):
    """"Poor Function" is how labs write it, and it used to give no warning at all."""
    found, = _found(gene, "Atorvastatin")
    assert found["severity"] == "high" and "20 mg or less" in found["action"]
    assert "decreased" not in str(found).lower()


@pytest.mark.parametrize("gene", [{"gene": "SLCO1B1", "phenotype": "Normal Function"}, {"gene": "SLCO1B1", "variant": "*1/*1"},
                                  {"gene": "SLCO1B1", "variant": "rs4149056 T/T"}])
def test_a_normal_statin_gene_gives_no_warning(gene):
    assert _found(gene, "Atorvastatin", "Simvastatin") == []


@pytest.mark.parametrize("medicine, one, two", [
    ("Simvastatin", "another statin, or less than 20 mg", "another statin."),
    ("Rosuvastatin", "above 20 mg", "20 mg or less"),
    ("Pravastatin", "above 40 mg", "40 mg or less"),
    ("Lovastatin", "another statin, or 20 mg a day or less", "another statin."),
    ("Pitavastatin", "2 mg or less", "1 mg or less"),
    ("Fluvastatin", "above 40 mg", "40 mg a day or less"),
])
def test_every_statin_has_its_own_advice(medicine, one, two):
    for gene, words in ((ONE_COPY[0], one), (TWO_COPIES[0], two)):
        found, = _found(gene, medicine)
        assert words in found["action"]
        others = {"atorva", "simva", "rosuva", "prava", "lova", "pitava", "fluva"} - {medicine.lower().removesuffix("statin")}
        assert not any(f"{other}statin" in str(found).lower() for other in others), "only what is about this medicine"


@pytest.mark.parametrize("gene", [ONE_COPY[0], TWO_COPIES[0]])
def test_the_gene_alone_is_no_reason_to_stop_a_statin(gene):
    for medicine in ("Atorvastatin", "Simvastatin", "Rosuvastatin"):
        found, = _found(gene, medicine)
        assert "shouldn't be stopped or avoided because of the gene alone" in found["action"]
        assert "CPIC" in found["action"]
        assert not any(word in str(found) for word in ("rhabdomyolysis", "CK levels", "Significantly"))


def test_a_medicine_with_two_names_is_listed_once():
    assert len(_found(ONE_COPY[0], "Lipitor (atorvastatin)")) == 1


def test_both_pages_give_the_same_advice_and_a_question():
    found, = _found(ONE_COPY[0], "Atorvastatin")
    engine = InteractionTimelineAnalyzer()
    flag, = engine._check_pgx("Atorvastatin", "Aspirin", engine._build_pgx_map([ONE_COPY[0]]))
    assert (flag["action"], flag["impact"], flag["severity"]) == (found["action"], found["impact"], found["severity"])
    assert found["question"] == "Does my SLCO1B1 result matter for Atorvastatin and its dose?"


POOR = {"gene": "CYP2D6", "phenotype": "Poor Metabolizer"}


def _about(genetics, *medicines) -> str:
    return PharmacogenomicEngine().analyze({"clinical_timeline": {"genetics": genetics, "medications": list(medicines)}})["about"]


def test_without_a_gene_result_or_a_medicine_nothing_is_called_fine():
    codeine = {"name": "Codeine", "status": "active"}
    assert _about([POOR], codeine) == ""
    assert _about([], codeine) == "Your records hold no genetic test results to compare your medicines with."
    assert _about([POOR]) == "Your records hold no medicines taken now to compare your genetic test results with."
    assert _about([POOR], {**codeine, "status": "discontinued"}) == _about([POOR])
    nothing = _about([POOR], {"name": "Lisinopril", "status": "active"})
    assert nothing == ("This app's list holds nothing for your gene results together with your medicines. "
                       "It covers only some genes and medicines, so ask your doctor or pharmacist too.")


@pytest.mark.parametrize("status", ["prn", "unknown", "", None])
def test_a_medicine_taken_now_and_then_counts(status):
    """Codeine is mostly taken only when needed, and most records name no status."""
    found = PharmacogenomicEngine().analyze({"clinical_timeline": {
        "genetics": [POOR], "medications": [{"name": "Codeine", "status": status}]}})
    assert [c["drug"] for c in found["collisions"]] == ["Codeine"]
