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


def test_a_symptom_says_how_strong_it_was(report):
    during = [line for line in report if re.search(r"• .+ — (mild|moderate|strong) — \d{4}-\d\d-\d\d$", line)]
    assert any("Muscle aches — mild" in line for line in during)
    assert not [line for line in report if "— ? —" in line]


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
    assert "Poor Transporter" not in str(found)
    assert "Decreased or poor function" in str(found)


def test_a_lab_found_under_two_names_is_listed_once_per_medicine(report):
    """"Glucose" and "fasting glucose" both find Fasting Glucose."""
    section = report[report.index("Metformin 1000mg"):report.index("Lisinopril 20mg")]
    labs = [line.split(":")[0] for line in section if re.search(": (Currently at|Changed from|Improved from|Stable at) ", line)]
    assert labs == ["Creatinine", "eGFR", "Fasting Glucose", "HbA1c"], "each once, in the same order every time"
