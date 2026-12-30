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


def trend(*labs):
    found = TrajectoryForecaster().analyze({"clinical_timeline": {"labs": list(labs)}})["trajectories"]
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
