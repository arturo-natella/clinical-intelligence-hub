"""When a medicine was taken: read from the records, kept, and told as it was.

The readers were never asked for a medicine's dates, so no chart of a real record could
show when one was started, changed or stopped.
"""

import json
from datetime import date

import pytest
from docx import Document

from src.analysis.gemini_fallback import GeminiFallback
from src.analysis.interaction_timeline import InteractionTimelineAnalyzer
from src.extraction.fhir_parser import FHIRParser
from src.extraction.text_extractor import TextExtractor
from src.models import Medication, PatientProfile, Provenance
from src.report.builder import ReportBuilder
from src.report.treatment_response import compare
from src.ui import app as ui


@pytest.fixture(autouse=True)
def no_model(monkeypatch):
    monkeypatch.setattr(TextExtractor, "_check_ollama", lambda self: False)


def _read(*medicines):
    """What the extractor keeps of a model's answer."""
    results = TextExtractor._empty_result()
    TextExtractor()._merge_results(results, {"medications": [{"name": "Metformin", **m} for m in medicines]}, "note.pdf", 2)
    return [(m.dosage, str(m.start_date), str(m.end_date)) for m in results["medications"]]


def test_both_readers_are_asked_for_the_dates():
    for prompt in (TextExtractor()._build_prompt("text"), GeminiFallback("key")._build_extraction_prompt("text", None)):
        assert "start_date, end_date" in prompt


@pytest.mark.parametrize("said, kept", [
    ("2024-03-05", "2024-03-05"), ("2024-03", "2024-03-01"), ("2024", "2024-01-01"),
    ("03/05/2024", "None"),  # March 5 or May 3: not guessed
    (None, "None"), ("", "None"), ("unknown", "None"), ("2024-13", "None"),
])
def test_a_date_is_kept_as_exactly_as_the_record_gives_it(said, kept):
    assert _read({"start_date": said, "end_date": said}) == [(None, kept, kept)]


@pytest.fixture
def stored(tmp_path):
    from src.ui.pipeline import Pipeline
    pipeline = Pipeline(tmp_path, "only for this test")
    pipeline._profile = PatientProfile()

    def add(*medicines):
        for status, start, end in medicines:
            pipeline._append_extraction_results({"medications": [{
                "name": "Prednisone", "dosage": "10 mg", "status": status, "start_date": start, "end_date": end,
                "provenance": {"source_file": "note.pdf"}}]})
        return sorted((m.status.value, str(m.start_date), str(m.end_date)) for m in pipeline._profile.clinical_timeline.medications)
    return add


def test_a_course_that_ended_stays_beside_the_one_that_runs_on(stored):
    assert stored(("active", "2025-02-01", None), ("discontinued", "2023-01-01", "2023-02-01")) == [
        ("active", "2025-02-01", "None"), ("discontinued", "2023-01-01", "2023-02-01")]


def test_two_courses_at_different_times_are_two(stored):
    assert len(stored(("discontinued", "2023-01-01", "2023-02-01"), ("discontinued", "2024-01-01", "2024-02-01"),
                      ("discontinued", "2023-01-01", "2023-02-01"))) == 2


def test_a_second_mention_adds_the_earliest_start_and_the_latest_end(stored):
    assert stored(("active", "2025-02-01", None), ("active", None, None), ("active", "2024-06-01", None)) == [("active", "2024-06-01", "None")]


def test_two_mentions_of_one_course_that_ended_are_one(stored):
    assert stored(("discontinued", "2023-01-10", "2023-02-01"), ("discontinued", "2023-01-01", "2023-02-20")) == [
        ("discontinued", "2023-01-01", "2023-02-20")]


@pytest.mark.parametrize("status, end", [("active", None), ("stopped", date(2024, 9, 1))])
def test_hospital_exports_give_the_name_in_a_reference_and_the_time_of_the_order(tmp_path, status, end):
    """An active order's end is when the prescription runs out, not when the medicine was stopped."""
    bundle = {"resourceType": "Bundle", "entry": [{"resource": {
        "resourceType": "MedicationRequest", "status": status, "authoredOn": "2024-03-15",
        "medicationReference": {"display": "Metformin 500 mg tablet"},
        "dosageInstruction": [{"text": "twice daily", "timing": {"repeat": {
            "boundsPeriod": {"start": "2024-03-01", "end": "2024-09-01"}}}}]}}]}
    (tmp_path / "export.json").write_text(json.dumps(bundle), encoding="utf-8")
    medicine, = FHIRParser("export.json").parse_bundle(tmp_path / "export.json")["medications"]
    assert (medicine.name, medicine.start_date, medicine.end_date) == ("Metformin 500 mg tablet", date(2024, 3, 1), end)


# A changed dose is stored as two courses. No page may call that a stop and a new medicine.

CHANGED = [{"name": "Metformin", "dosage": "500mg", "start_date": "2024-04-01", "end_date": "2026-04-01", "status": "discontinued"},
           {"name": "Metformin", "dosage": "1000mg", "start_date": "2026-04-01", "status": "active"}]


def test_the_timeline_page_and_the_report_call_it_a_change(monkeypatch):
    monkeypatch.setattr(ui, "_profile_data", {"clinical_timeline": {"medications": CHANGED}})
    events = ui.app.test_client().get("/api/timeline").get_json()
    assert sorted((event["title"], event["detail"]) for event in events) == [
        ("Changed Metformin", "1000mg, before that 500mg"), ("Started Metformin", "500mg")]
    builder, profile = ReportBuilder(), PatientProfile()
    profile.clinical_timeline.medications = [Medication(**m, provenance=Provenance(source_file="note.pdf")) for m in CHANGED]
    builder._doc = Document()
    builder._section_2_health_timeline(profile.clinical_timeline)
    said = "\n".join(cell.text for table in builder._doc.tables for row in table.rows for cell in row.cells)
    assert "Changed Metformin 1000mg, before that 500mg" in said and "Started Metformin 500mg" in said


def test_the_timeline_page_and_the_report_say_when_a_medicine_was_stopped(monkeypatch):
    """A week of prednisone stood there as started and never as stopped."""
    course = [*CHANGED, {"name": "Prednisone", "dosage": "40mg", "start_date": "2026-11-08", "end_date": "2026-11-15", "status": "discontinued"}]
    monkeypatch.setattr(ui, "_profile_data", {"clinical_timeline": {"medications": course}})
    events = ui.app.test_client().get("/api/timeline").get_json()
    assert [(event["date"], event["title"], event["detail"]) for event in events if "Prednisone" in event["title"]] == [
        ("2026-11-15", "Stopped Prednisone", "40mg"), ("2026-11-08", "Started Prednisone", "40mg")]
    assert len(events) == 4, "a changed dose is no stop"
    running = {"name": "Lisinopril", "dosage": "20mg", "start_date": "2026-01-05", "end_date": "2026-07-05", "status": "active"}
    builder, profile = ReportBuilder(), PatientProfile()
    profile.clinical_timeline.medications = [
        Medication(**m, provenance=Provenance(source_file="note.pdf")) for m in [*course, running]]
    builder._doc = Document()
    builder._section_2_health_timeline(profile.clinical_timeline)
    rows = [[cell.text for cell in row.cells] for table in builder._doc.tables for row in table.rows]
    assert [row[:3] for row in rows if "Stopped" in row[2]] == [["2026-11-15", "Medication", "Stopped Prednisone 40mg"]]


def test_two_medicines_taken_together_are_one_stretch_whatever_the_dose():
    other = {"name": "Lisinopril", "start_date": "2025-01-01", "status": "active"}
    zones = InteractionTimelineAnalyzer().analyze([*CHANGED, other], [], [], [])["overlap_zones"]
    assert [(zone["overlap_start"], zone["is_active"]) for zone in zones] == [("2025-01-01", True)]


def test_a_medicine_stopped_on_an_unknown_day_is_not_said_to_be_taken_now():
    stopped = {"name": "Lisinopril", "start_date": "2020-01-01", "status": "discontinued"}
    assert InteractionTimelineAnalyzer().analyze([*CHANGED, stopped], [], [], [])["overlap_zones"] == []


def test_the_treatment_section_speaks_of_the_current_dose_and_of_linked_symptoms():
    labs = [{"name": "HbA1c", "value": value, "unit": "%", "test_date": day} for day, value in (("2026-03-01", 9.1), ("2026-12-01", 8.2))]
    symptoms = [{"symptom_name": "Nausea", "episodes": [{"episode_date": "2026-05-01", "intensity": "mid", "linked_medication_id": "Metformin"}]}]
    row, = compare({"medications": CHANGED, "labs": labs, "symptoms": symptoms})["medicines"]
    assert row["dose"] == "1000mg" and row["tests"][0]["text"].startswith("9.1 % (Mar 1, 2026) before")

    builder, profile = ReportBuilder(), PatientProfile.model_validate({"clinical_timeline": {
        "medications": [{**m, "provenance": {"source_file": "note.pdf"}} for m in CHANGED], "symptoms": symptoms,
        "labs": [{**lab, "provenance": {"source_file": "note.pdf"}} for lab in labs]}})
    builder._doc = Document()
    builder._section_4b_treatment_response(profile.clinical_timeline)
    said = "\n".join(paragraph.text for paragraph in builder._doc.paragraphs)
    assert "Metformin 1000mg\nAt this dose since Apr 2026, before that 500mg." in said
    assert "Nausea, linked by you: May 1, 2026, moderate" in said and "working well" not in said
