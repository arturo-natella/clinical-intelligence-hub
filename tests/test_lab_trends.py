"""The lab trends (page and printout "Lab Trajectories").

Unit and range are the lab's own. Where a line through the results would go next is arithmetic:
it is never called a forecast, a confidence or a warning, and a steady value is never called fine.
"""
from pathlib import Path

import pytest

from src.analysis.trajectory import TrajectoryForecaster

ROOT = Path(__file__).parents[1]
DAYS = ("2025-01-10", "2025-06-10", "2025-12-10", "2026-06-10", "2026-12-10")


def results(name, values, unit="mg/dL", low=None, high=None):
    return [{"name": name, "value": value, "unit": unit, "reference_low": low, "reference_high": high,
             "test_date": day} for value, day in zip(values, DAYS)]


def trend(*labs, **timeline):
    found = TrajectoryForecaster().analyze({"clinical_timeline": {"labs": list(labs), **timeline}})["trajectories"]
    return found[0] if found else None


def test_unit_and_range_are_the_labs_own():
    """An HbA1c of 48 mmol/mol was shown as 48 % beside a range of 4 to 5.6 %."""
    hba1c = trend(*results("HbA1c", (44, 48, 53), "mmol/mol", 20, 42))
    assert (hba1c["unit"], hba1c["reference_range"]) == ("mmol/mol", {"low": 20, "high": 42, "from": "lab"})
    # His lab draws the line at 1.3, the app's table at 1.2.
    creatinine = trend(*results("Creatinine", (0.9, 1.0, 1.1), "mg/dL", 0.7, 1.3))
    assert creatinine["reference_range"]["high"] == 1.3
    assert "(1.3 mg/dL)" in creatinine["warnings"][0]["message"]


@pytest.mark.parametrize("name, unit, high", [
    ("Creatinine", "mg/dL", 1.2), ("LDL Cholesterol", "mg/dL", 100), ("Creatinine", "umol/L", None),
    ("VLDL Cholesterol", "mg/dL", None), ("Non-HDL Cholesterol", "mg/dL", None), ("Glucose, Urine", "mg/dL", None),
    ("Iron Binding Capacity", "mcg/dL", None), ("Microalbumin, Urine", "mg/L", None),
])
def test_a_typical_range_is_only_for_exactly_this_test_in_this_unit(name, unit, high):
    """VLDL got the range of LDL, and the iron binding capacity that of iron."""
    found = trend(*results(name, (10, 20, 30), unit))
    assert found["reference_range"] == ({"low": pytest.approx(found["reference_range"]["low"]), "high": high,
                                         "from": "typical"} if high else None)


def test_the_sentences_say_what_was_measured_and_that_the_rest_is_arithmetic():
    found = trend(*results("Creatinine", (0.9, 1.0, 1.1), "mg/dL", 0.7, 1.3))
    assert found["about"] == ("Rising from 0.9 to 1.1 mg/dL between January 2025 and December 2025 (3 results). "
                              "The results lie close to one line.")
    assert found["ahead"] == "If it went on in a straight line: 1.2 mg/dL in 6 months, 1.3 mg/dL in 12 months."
    assert found["warnings"][0]["message"].startswith(
        "If it went on in a straight line, it would pass the upper end of its range (1.3 mg/dL) around ")
    assert found["question"] == ("My Creatinine went from 0.9 to 1.1 mg/dL. Should we keep an eye on it, "
                                 "and how often should it be checked?")


def test_a_steady_value_is_not_called_fine():
    """An HbA1c that stays at 9 was "stable. No concerns."."""
    steady = trend(*results("HbA1c", (9.0, 9.1, 9.0, 9.1, 9.0), "%", 4, 5.6))
    assert steady["about"] == "Hardly changed: 9 to 9.1 % between January 2025 and December 2026 (5 results)."
    assert steady["ahead"] == "" and steady["projection_12mo"] is None and steady["warnings"] == []
    page = (ROOT / "src/ui/static/js/trajectories.js").read_text()
    assert "No concerns" not in page and "certainty of this trend" not in page and "Normal up to" not in page


def test_results_that_go_up_and_down_get_no_line_ahead():
    found = trend(*results("Glucose", (100, 180, 95, 170, 118), "mg/dL", 70, 99))
    assert "The results go up and down, so a line through them says little." in found["about"]
    assert found["ahead"] == "" and found["projection_6mo"] is None and found["warnings"] == []
    assert found["trend_line"][-1]["date"] == DAYS[-1]


def test_a_newest_result_that_went_the_other_way_is_named():
    """An HbA1c of 9.4, 9.1, 8.5, 7.8 and then 8.2 was "falling", and nothing said that it had just risen."""
    turned = trend(*results("HbA1c", (9.4, 9.1, 8.5, 7.8, 8.2), "%", 4, 5.6))
    assert turned["about"].endswith("The newest result went the other way: from 7.8 to 8.2 %.")
    assert "the other way" not in trend(*results("HbA1c", (9.4, 9.1, 8.5, 7.8, 7.8), "%", 4, 5.6))["about"]


@pytest.mark.parametrize("values, low, high, told", [
    ((0.9, 1.0, 1.1), 0.7, 1.3, True),
    ((1.1, 1.0, 0.9), 0.7, 1.3, True),
    ((1.5, 1.6, 1.7), 0.7, 1.3, False),   # outside already
    ((185, 168, 150), 70, 99, False),     # on its way back, not "falling below 70"
    ((158, 145, 132), 0, 100, False),
    ((158, 145, 90), 0, 100, False),      # an LDL can't fall below zero
    ((0.80, 0.83, 0.86), 0.7, 5000, False),
])
def test_only_a_value_inside_its_range_can_be_on_its_way_out(values, low, high, told):
    assert bool(trend(*results("Marker", values, "mg/dL", low, high))["warnings"]) is told


MEDICINES = [
    {"name": "Metformin", "dosage": "1000mg", "start_date": "2020-04-01", "end_date": "2025-06-01", "status": "discontinued"},
    {"name": "Metformin", "dosage": "500mg", "start_date": "2025-06-01", "status": "active"},
    {"name": "Glipizide", "dosage": "5mg", "status": "active"},
    {"name": "Glyburide", "dosage": "5mg", "start_date": "2010-01-01", "end_date": "2012-01-01", "status": "discontinued"},
    {"name": "Omeprazole", "dosage": "20mg", "start_date": "2021-01-01", "status": "active"},
]
LOG = [{"symptom_name": "Nausea", "episodes": [
    {"episode_date": "2025-07-01", "intensity": "high", "linked_medication_id": "Metformin", "description": "Queasy after breakfast"},
    {"episode_date": "2025-08-01", "intensity": "low", "linked_medication_id": "Metformin"}]}]


def test_a_medicine_is_one_row_with_its_doses():
    """A lower dose stood there as "Stopped Metformin", "Started Metformin" and an arrow up."""
    found = trend(*results("HbA1c", (9, 8.5, 8), "%", 4, 5.6), medications=MEDICINES, symptoms=LOG)["medicines"]
    # Glyburide ended years before the first result, and Omeprazole doesn't act on sugar.
    assert [(med["name"], med["dose"]) for med in found] == [("Metformin", "500mg"), ("Glipizide", "5mg")]
    assert found[0]["doses"] == [{"start": "2020-04-01", "end": "2025-06-01", "dose": "1000mg"},
                                 {"start": "2025-06-01", "end": None, "dose": "500mg"}]
    assert found[0]["since"] == "At this dose since Jun 2025, before that 1000mg."
    assert found[1]["doses"] == [] and found[1]["since"] == "The records don't say since when it's taken."


def test_a_linked_symptom_is_something_logged_and_not_a_rated_side_effect():
    """The page called it a side effect and rated it "VERY HIGH" by counting; five years after the start was a point."""
    found = trend(*results("HbA1c", (9, 8.5, 8), "%", 4, 5.6), medications=MEDICINES, symptoms=LOG)["medicines"]
    assert found[0]["logged"] == [{"name": "Nausea", "text": (
        "linked by you: twice, Jul 1, 2025 to Aug 1, 2025, the newest mild. “Queasy after breakfast”")}]
    assert found[1]["logged"] == []
    page = (ROOT / "src/ui/static/js/trajectories.js").read_text()
    for claim in ("side effects", "likelihood", "Side effect", "dose_changes"):
        assert claim not in page


def test_no_medicine_on_the_list_is_said_and_not_left_open():
    """With only medicines the list doesn't know, all of them stood under the test as if they acted on it."""
    unknown = trend(*results("HbA1c", (9, 8.5, 8), "%", 4, 5.6), medications=[{"name": "Mystery Pill", "start_date": "2025-01-01"}])
    assert unknown["medicines"] == []
    assert unknown["medicine_notes"] == ["The app's list names none of the medicines in your records for this test."]
    assert trend(*results("HbA1c", (9, 8.5, 8), "%", 4, 5.6))["medicine_notes"] == []


def test_a_kidney_value_names_the_medicines_it_decides_about():
    creatinine = trend(*results("Creatinine", (0.9, 1.0, 1.1), "mg/dL", 0.7, 1.3), medications=MEDICINES)
    assert creatinine["medicines"] == []
    assert creatinine["medicine_notes"][-1] == "The right dose of Metformin depends on this value."
    assert trend(*results("HbA1c", (9, 8.5, 8), "%", 4, 5.6), medications=MEDICINES)["medicine_notes"] == [
        "That things happen at the same time doesn't mean one led to the other."]


def test_what_came_before_a_result_is_told_in_the_same_words():
    """A change from 1000 to 500 mg was "Stopped Metformin" and "Started Metformin", the result "unexpected (drop, major)"."""
    from src.analysis.anomaly_investigator import AnomalyInvestigator

    labs = results("HbA1c", (9, 8.5, 8), "%", 4, 5.6)
    found = AnomalyInvestigator().investigate("2025-06-10", "HbA1c", {"clinical_timeline": {
        "labs": labs, "medications": MEDICINES, "symptoms": []}})
    assert [(change["date"], change["detail"]) for change in found["events_by_source"]["medication_changes"]] == [
        ("2025-06-01", "Metformin changed from 1000mg to 500mg")]
    summary = found["correlation_summary"]
    assert summary["discuss_because"] == (
        "Your HbA1c of 8.5 % on Jun 10, 2025 lies away from the line through your results. In the 90 days before, the app "
        "finds 1 change of medicine. That it came first doesn't mean that it is the reason. You were taking Metformin then, "
        "which the app's list names for this test. When Glipizide was started or changed isn't in your records.")
    assert summary["how_to_bring_up"] == (
        "I noticed that my HbA1c of 8.5 % (Jun 10, 2025) is away from my other results. "
        "Could anything in the 90 days before have to do with it?")
    page = (ROOT / "src/ui/static/js/trajectories.js").read_text()
    assert "Expected ~" not in page and "may explain this result" not in page


def before_a_high_sugar(**timeline):
    from src.analysis.anomaly_investigator import AnomalyInvestigator

    labs = [{"name": "Glucose", "value": 310, "unit": "mg/dL", "test_date": "2025-12-01"}]
    return AnomalyInvestigator().investigate("2025-12-01", "Glucose", {"clinical_timeline": {"labs": labs, **timeline}})


def test_a_ruled_out_diagnosis_is_no_diagnosis_and_a_suspected_one_is_called_that():
    """"Pancreatic cancer", ruled out, stood beside the result as "Diagnosis: Pancreatic cancer"."""
    source = {"source_file": "er.pdf", "source_page": 4}
    found = before_a_high_sugar(diagnoses=[
        {"name": "Pancreatic cancer", "status": "Ruled out", "date_diagnosed": "2025-11-28", "provenance": source},
        {"name": "Heart attack", "status": "Suspected", "date_diagnosed": "2025-11-28", "provenance": source},
        {"name": "Type 2 diabetes", "status": "Active", "date_diagnosed": "2025-11-29", "provenance": source}])
    entries = found["events_by_source"]["medical_records"]
    assert [(entry["description"], entry["provenance"]) for entry in entries] == [
        ("Heart attack (suspected)", source), ("Type 2 diabetes", source)]
    assert "the app finds 2 diagnoses or procedures." in found["correlation_summary"]["discuss_because"]


def test_a_medicine_that_was_being_taken_is_named_though_it_began_earlier():
    """Prednisone, taken since twelve days before: "your records and your log hold nothing"."""
    prednisone = {"name": "Prednisone", "dosage": "40 mg", "start_date": "2025-11-19"}
    summary = before_a_high_sugar(medications=[prednisone])["correlation_summary"]
    assert summary["discuss_because"] == (
        "Your Glucose of 310 mg/dL on Dec 1, 2025 lies away from the line through your results. In the 7 days before, the app "
        "finds no diagnosis, no procedure, no change of medicine and no entry in your symptom log. You were taking Prednisone "
        "then, which the app's list names for this test. What isn't in your records, like a missed dose, a change of diet or an "
        "infection, is worth telling your doctor.")
    assert summary["how_to_bring_up"] == (
        "I noticed that my Glucose of 310 mg/dL (Dec 1, 2025) is away from my other results. I was taking Prednisone then. "
        "Could that have to do with it, and should it be checked again?")
    for other in ({**prednisone, "end_date": "2025-11-23"}, {**prednisone, "start_date": "2025-12-05"}, {"name": "Aspirin", "start_date": "2025-11-01"}):
        assert "You were taking" not in before_a_high_sugar(medications=[other])["correlation_summary"]["discuss_because"]


def test_a_medicine_without_a_day_is_not_passed_over():
    summary = before_a_high_sugar(medications=[{"name": "Prednisone", "dosage": "40 mg"}])["correlation_summary"]
    assert "When Prednisone was started or changed isn't in your records." in summary["discuss_because"]


@pytest.mark.parametrize("test, days", [
    ("Glucose, random", 7), ("Fasting blood sugar", 7), ("A1c", 90), ("Estimated average glucose", 90), ("Alkaline phosphatase", 60),
    ("Cobalt", 60), ("AST (SGOT)", 30)])
def test_how_far_back_the_app_looks_goes_by_whole_words(test, days):
    """"Fasting" and "Cobalt" hold the letters of the liver tests AST and ALT."""
    from src.analysis.anomaly_investigator import AnomalyInvestigator

    assert AnomalyInvestigator()._get_window_days(test) == days


def _printed(labs, tmp_path):
    from docx import Document

    from src.models import AnalysisResults, DeepInsightSnapshot, PatientProfile
    from src.report.builder import ReportBuilder

    data = TrajectoryForecaster().analyze({"clinical_timeline": {"labs": labs}})
    snapshot = DeepInsightSnapshot(insight_type="trajectories", generated_at="2026-12-30T00:00:00",
                                   input_fingerprint="x", provenance=[], data=data)
    output = tmp_path / "report.docx"
    ReportBuilder().generate(PatientProfile(analysis=AnalysisResults(lab_trajectories=snapshot)), output)
    text = [paragraph.text for paragraph in Document(str(output)).paragraphs]
    start = text.index("Lab Trajectories")
    end = next(i for i in range(start, len(text)) if text[i].startswith("9. "))
    return "\n".join(text[start:end])


def test_the_printout_rates_nothing_and_asks_one_question(tmp_path):
    text = _printed(results("Creatinine", (0.9, 1.0, 1.1), "mg/dL", 0.7, 1.3)
                    + results("HbA1c", (9.0, 9.1, 9.0, 9.1, 9.0), "%", 4, 5.6), tmp_path)
    assert "Creatinine — Rising from 0.9 to 1.1 mg/dL between January 2025 and December 2025 (3 results)." in text
    assert "HbA1c — Hardly changed: 9 to 9.1 %" in text
    assert "That is arithmetic, not a forecast: values rarely move in a straight line." in text
    assert text.count("Ask your doctor: ") == 1
    for claim in ("confidence", "projection", "Projected", "Watch point", "critical", "normal"):
        assert claim not in text


def test_no_question_doesnt_mean_that_all_is_well(tmp_path):
    """"Your records appear well-documented and consistent" stood where the app had found no question."""
    from docx import Document

    from src.models import PatientProfile
    from src.report.builder import ReportBuilder

    output = tmp_path / "report.docx"
    ReportBuilder().generate(PatientProfile(), output)
    text = "\n".join(paragraph.text for paragraph in Document(str(output)).paragraphs)
    assert "consistent" not in text and "well-documented" not in text
    assert "The app has no question from these records. That doesn't mean there is nothing to ask." in text
