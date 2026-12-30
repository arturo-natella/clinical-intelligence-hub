"""The Environment page and its findings: what is common where a person lives, beside what the records hold.

A topic lines up with the records or it doesn't. Nothing here may read as if the place were the reason.
"""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from src.analysis.environmental import EnvironmentalRiskEngine
from src.ui import app as ui

APP_JS = Path(__file__).resolve().parents[1] / "src/ui/static/app.js"


def _topics(state, **timeline):
    found = EnvironmentalRiskEngine().analyze({"demographics": {"location": state}, "clinical_timeline": timeline})
    return {risk["name"]: risk for risk in found["risks"]}


def _symptoms(*names):
    return [{"symptom_name": name, "episodes": []} for name in names]


def test_a_topic_names_what_the_records_hold_in_their_own_words():
    arsenic = _topics("Portland, OR", diagnoses=[{"name": "Type 2 Diabetes Mellitus", "status": "active"}],
                      symptoms=_symptoms("Numbness in hands", "Fatigue"))["Arsenic in Groundwater"]
    assert arsenic["personalized"] is True
    assert arsenic["relevance_reasons"] == ["In your records: Type 2 Diabetes Mellitus",
                                            "In your symptom log: Numbness in hands, Fatigue"]


def test_what_a_medicine_is_for_is_not_a_condition():
    topics = _topics("Portland, OR", medications=[{"name": "Aspirin", "reason": "Cardiovascular prophylaxis"}])
    assert not any(topic["personalized"] for topic in topics.values())


def test_a_ruled_out_condition_lines_up_with_nothing():
    topics = _topics("Portland, OR", diagnoses=[{"name": "Diabetes", "status": "ruled out"}])
    assert not any(topic["personalized"] for topic in topics.values())


def test_one_everyday_symptom_is_not_enough():
    """Tiredness alone would make a finding of nearly every topic in the list."""
    assert not any(topic["personalized"] or topic["relevance_reasons"]
                   for topic in _topics("Massachusetts", symptoms=_symptoms("Fatigue")).values())
    lyme = _topics("Massachusetts", symptoms=_symptoms("Fatigue", "Joint pain"))["Lyme Disease"]
    assert lyme["personalized"] and lyme["relevance_reasons"] == ["In your symptom log: Joint pain, Fatigue"]


def test_only_a_result_outside_its_range_counts_and_only_once():
    vitamin = {"name": "Vitamin D", "value": "28", "unit": "ng/mL", "test_date": "2026-12-01"}
    fine = _topics("Oregon", labs=[vitamin], symptoms=_symptoms("Fatigue"))["Seasonal Affective Disorder Risk"]
    assert not fine["personalized"]
    low = _topics("Oregon", labs=[{**vitamin, "flag": "L"}], symptoms=_symptoms("Fatigue"))["Seasonal Affective Disorder Risk"]
    assert low["relevance_reasons"] == ["In your symptom log: Fatigue", "Outside the range: Vitamin D 28 ng/mL"]


def test_records_with_holes_are_no_problem():
    topics = _topics("Oregon", diagnoses=[None, {"name": None}, "Diabetes"], symptoms=None,
                     labs=[{"name": None, "value": "3"}, None], medications=None)
    assert topics and not any(topic["personalized"] for topic in topics.values())


def _findings(monkeypatch, profile):
    monkeypatch.setattr(ui, "_profile_data", profile)
    return ui._all_flags()


def test_a_finding_says_that_lining_up_shows_no_reason(monkeypatch):
    findings = [flag for flag in _findings(monkeypatch, ui._sample_to_open()) if flag["category"] == "Environmental Risk"]
    assert [flag["title"] for flag in findings] == [
        "Arsenic in Groundwater", "Seasonal Affective Disorder Risk", "Harmful Algal Blooms"]
    for flag in findings:
        assert flag["description"].endswith("That it lines up with your records doesn't show that one has to do with the other.")
        assert not any("associated" in line or "Your condition" in line for line in flag["evidence"])


def test_a_place_alone_is_no_finding(monkeypatch):
    """Rocky Mountain spotted fever stood among the findings of everybody in Tennessee, rated high."""
    findings = _findings(monkeypatch, {"demographics": {"location": "Tennessee"}, "clinical_timeline": {}, "analysis": {}})
    assert findings == []


def test_a_missing_test_is_listed_once(monkeypatch):
    titles = [flag["title"] for flag in _findings(monkeypatch, ui._sample_to_open()) if flag["category"] == "Monitoring Gap"]
    assert "Urine ACR not tested" in titles and not any(title.startswith("Urine Albumin") for title in titles)


def test_the_dashboard_counts_the_gene_results_the_map_shows(monkeypatch):
    sample = ui._sample_to_open()
    monkeypatch.setattr(ui, "_profile_data", sample)
    from src.analysis.diagnostic_engine.pharmacogenomics import PharmacogenomicEngine
    shown = len(PharmacogenomicEngine().analyze(sample)["collisions"])
    with ui.app.test_request_context():
        assert ui.get_dashboard().get_json()["pgx_collisions"] == shown == 1


@pytest.mark.parametrize("text, said", [
    ("Mild hepatic steatosis on imaging Fatty liver was seen. ALT and AST are watched with it.",
     "ALT, in plain English: A liver enzyme"),
    ("Urinalysis — Hypertension", "Hypertension, in plain English: Blood pressure"),
    ("Comprehensive foot exam needed Testing recommended given peripheral neuropathy diagnosis.",
     "Neuropathy, in plain English: Nerve damage"),
    ("Declining kidney function (eGFR trend)", "eGFR, in plain English: An estimate"),
    ("Elevated hs-CRP", "CRP, in plain English: A marker"),
    ("Ask your doctor about vitamin D levels.", "Vitamin D, in plain English: Helps reflect"),
    ("Nothing the list knows", ""),
])
def test_an_explanation_names_the_word_it_explains(text, said):
    """Under "fatty liver" stood "In plain English: A liver enzyme …": right for ALT, wrong for what it stood under."""
    if not shutil.which("node"):
        pytest.skip("node is not installed")
    script = APP_JS.read_text(encoding="utf-8")
    script = script[script.index("const LAB_GLOSSARY"):script.index("function labelizeKey")]
    answer = subprocess.run(
        ["node", "-e", "const escapeHtml = text => text;" + script
         + "console.log(JSON.stringify(plainLanguageHtml(" + json.dumps(text) + ").replace(/<[^>]*>/g, '')));"],
        capture_output=True, text=True, check=True)
    shown = json.loads(answer.stdout)
    assert shown.startswith(said) if said else shown == ""
