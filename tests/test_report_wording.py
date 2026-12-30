"""The Word report of the sample patient, read as a person reads it."""

import re
from datetime import date

import docx
import pytest

from src.analysis.diagnostic_engine.pharmacogenomics import PharmacogenomicEngine
from src.models import PatientProfile
from src.report.builder import ReportBuilder
from src.ui import app as ui


@pytest.fixture(scope="module")
def report(tmp_path_factory):
    path = tmp_path_factory.mktemp("report") / "sample.docx"
    profile = PatientProfile.model_validate(ui._prepare_demo_for_model(ui._sample_to_open(date(2025, 12, 20))))
    ReportBuilder().generate(profile, path)
    document = docx.Document(path)
    lines = [p.text for p in document.paragraphs]
    return lines + [" | ".join(c.text for c in row.cells) for table in document.tables for row in table.rows]


def test_every_lab_value_has_its_date(report):
    assert not [line for line in report if "date not recorded" in line or "Unknown" in line]


def test_a_flag_explains_itself_instead_of_repeating_its_title(report):
    at = next(i for i, line in enumerate(report) if line.endswith("Declining kidney function (eGFR trend)"))
    assert report[at + 1].strip().startswith("eGFR dropped from 92 to 78")


def test_a_pair_of_medicines_shows_only_what_has_to_do_with_it(report):
    pairs = report[report.index("7c. Medicines Taken Together"):report.index("8. Cross-Disciplinary Insights")]
    assert not [line for line in pairs if "Muscle aches" in line], "nothing links them to one of these medicines"
    pair = pairs[next(i for i, line in enumerate(pairs) if line.startswith("Metoprolol Succinate + Insulin Glargine")):][:8]
    assert "Taken together since Jun 2023." in pair
    assert next(line for line in pair if line.startswith("Logged in that time: ")).startswith(
        "Logged in that time: Shaky before meals (linked by you to Insulin Glargine); "
        "Dizziness on standing (your note names Metoprolol Succinate); ")
    asked = [line for line in pairs if line.startswith("Ask your doctor: I take ")]
    assert len(asked) == len([line for line in pairs if line.startswith("Taken together since")]) == 4
    assert not [line for line in pairs if "should review whether" in line]


def test_a_column_nobody_filled_is_left_out(report):
    header = next(line for line in report if line.startswith("Gene | Variant"))
    assert header == "Gene | Variant | Clinical Significance | Implications"


def test_studies_and_guidelines_are_not_passed_off_as_reddit_posts(report):
    assert not [line for line in report if line.startswith("r/")]


def test_one_episode_is_not_one_episodes(report):
    assert not [line for line in report if "1 episodes" in line]


def test_the_methods_name_what_is_used(report):
    assert not [line for line in report if "Deep Research" in line]


def test_one_copy_of_the_statin_gene_variant_is_not_called_poor():
    found = PharmacogenomicEngine().analyze({"clinical_timeline": {
        "genetics": [{"gene": "SLCO1B1", "variant": "rs4149056 T/C"}],
        "medications": [{"name": "Atorvastatin", "status": "active"}]}})
    assert "poor" not in str(found).lower()
    assert "Decreased function" in str(found)


def test_a_lab_found_under_two_names_is_listed_once_per_medicine(report):
    """"Glucose" and "fasting glucose" both find Fasting Glucose."""
    section = report[report.index("Metformin 1000mg"):report.index("Lisinopril 20mg")]
    labs = [line.split(":")[0] for line in section if re.match(r"[\w ]+: [\d.]+ .+ before, ", line)]
    assert labs == ["Fasting Glucose", "HbA1c"], "each once, and no kidney value: metformin doesn't change it"


def test_the_near_fall_is_in_the_printout(report):
    """Its note blames metoprolol, but nobody set a link; it stood nowhere."""
    section = report[report.index("Metoprolol Succinate 50mg"):]
    said = next(line for line in section if line.startswith("Dizziness on standing"))
    assert "had to grab wall" in said and "orthostatic from metoprolol" in said


def test_no_medicine_is_rated_in_the_printout(report):
    section = report[report.index("4b. Your Medicines, Before and Now"):report.index("5. Imaging Analysis")]
    own_words = re.sub("“[^”]*”", "", " ".join(section))
    assert not re.search("tolerab|Improved|worsened|worth discussing|side effect|work well", own_words, re.I)

def test_no_allergy_on_file_is_not_said_to_be_no_allergy(report):
    """"Allergies: 0" reads as "none" to a doctor. The sample's records never mention any."""
    said = "\n".join(report)
    assert "Allergies: 0" not in said
    assert "Allergies: nothing about allergies was found in these records. That doesn't mean there are none." in said


def test_allergies_are_named_where_the_doctor_looks_first():
    profile = PatientProfile.model_validate({"clinical_timeline": {"allergies": [
        {"allergen": "Penicillin", "reaction": "Hives", "provenance": {"source_file": "note.pdf"}},
        {"allergen": "Latex", "provenance": {"source_file": "note.pdf"}}]}})
    builder = ReportBuilder()
    builder._doc = docx.Document()
    builder._section_1_patient_summary(profile.demographics, profile.clinical_timeline)
    assert "Allergies: Penicillin (Hives), Latex" in "\n".join(p.text for p in builder._doc.paragraphs)


def test_a_missing_test_is_named_by_its_name(report):
    """Not "I don't see this in my records: Urine ACR not tested"."""
    asked = [line for line in report if "I don't see this in my records" in line]
    assert any("Urine Albumin-to-Creatinine Ratio" in line for line in asked)
    assert not [line for line in asked if "not tested" in line or "needed" in line]


def test_the_report_names_no_source_it_didnt_ask(report):
    assert not [line for line in report if "DrugBank" in line or "Clinical database" in line]
