"""A saved record can hold null where a list is expected. Every analysis reads it as an empty list."""

import copy

import pytest

from src.analysis.anomaly_investigator import AnomalyInvestigator
from src.analysis.biomarker_cascades import BiomarkerCascadeEngine
from src.analysis.diagnostic_engine.pharmacogenomics import PharmacogenomicEngine
from src.analysis.environmental import EnvironmentalRiskEngine
from src.analysis.symptom_analytics import SymptomAnalytics, symptoms_together
from src.analysis.trajectory import TrajectoryForecaster
from src.report.one_axis import sheet
from src.report.treatment_response import compare

LISTS = ("diagnoses", "medications", "labs", "symptoms", "procedures", "imaging", "notes", "genetics", "vitals", "allergies")
EMPTY = {"clinical_timeline": {key: None for key in LISTS}, "analysis": None, "demographics": None}
HOLLOW = {"clinical_timeline": {**EMPTY["clinical_timeline"], "symptoms": [
    {"symptom_id": "s1", "symptom_name": "Cough", "episodes": None, "counter_definitions": None}]}}

ANALYSES = {
    "chains": lambda profile: BiomarkerCascadeEngine().analyze(profile),
    "genes": lambda profile: PharmacogenomicEngine().analyze(profile),
    "trends": lambda profile: TrajectoryForecaster().analyze(profile),
    "look back": lambda profile: AnomalyInvestigator().investigate("2026-11-20", "HbA1c", profile),
    "symptoms": lambda profile: SymptomAnalytics().analyze(profile["clinical_timeline"]["symptoms"]),
    "pairs of symptoms": lambda profile: symptoms_together(profile["clinical_timeline"]["symptoms"]),
    "places": lambda profile: EnvironmentalRiskEngine().analyze(profile),
    "chart": lambda profile: sheet(profile["clinical_timeline"]),
    "medicines": lambda profile: compare(profile["clinical_timeline"]),
}


@pytest.mark.parametrize("profile", [EMPTY, HOLLOW], ids=["no lists", "a symptom without entries"])
@pytest.mark.parametrize("name", ANALYSES)
def test_null_is_read_as_an_empty_list(name, profile):
    ANALYSES[name](copy.deepcopy(profile))
