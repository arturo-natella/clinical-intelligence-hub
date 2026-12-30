"""Nothing the app writes may read as an all-clear when it isn't one (December 30, 2026).

An INR of 6.8 was "expected with Warfarin", a glucose that had fallen from 260 to 48 was
"closer to its range", and warfarin with ibuprofen went unnamed because one start was missing.
"""

from datetime import date

import pytest

from src.analysis.biomarker_cascades import BiomarkerCascadeEngine
from src.report.one_axis import medicines_of, sheet
from src.report.treatment_response import compare

TODAY = date(2026, 12, 20)
WARFARIN = {"name": "Warfarin 5mg", "dosage": "5mg", "start_date": "2026-03-01", "status": "active"}


def lab(name, value, day, unit="", low=None, high=None, flag=None):
    return {"name": name, "value": value, "unit": unit, "test_date": day, "reference_low": low, "reference_high": high,
            "flag": flag}


def inr(*values, flag="High"):
    return [lab("INR", value, day, "", 0.8, 1.1, flag) for day, value in values]


def before_and_now(meds, labs):
    return compare({"medications": meds, "labs": labs}, TODAY)["medicines"][0]


def card(labs, *meds):
    return next(card for card in sheet({"medications": list(meds), "labs": labs}, 0, TODAY)["cards"])


# ── A blood thinner and the INR ─────────────────────────────

@pytest.mark.parametrize("before, now, where", [
    (2.6, 1.4, "below that"), (1.0, 2.4, "within that"), (2.4, 6.8, "above that")])
def test_an_inr_on_warfarin_is_never_judged_by_the_range_of_people_who_dont_take_it(before, now, where):
    row = before_and_now([WARFARIN], inr(("2026-02-20", before), ("2026-11-30", now)))
    (test,) = row["tests"]
    assert test["text"].startswith(f"{before:g} (Feb 20, 2026) before, {now:g} (Nov 30, 2026) now.")
    assert "loser to its range" not in test["text"] and "outside its range" not in test["text"]
    assert ("The usual goal with Warfarin is 2 to 3, with some heart valves up to 3.5: the newest result is "
            f"{where}. The lab's range (0.8 to 1.1) is for people who don't take it.") in test["text"]
    assert row["question"] == f"My INR is {now:g}. Is that where it should be for me with Warfarin 5mg?"


def test_the_inr_question_comes_before_what_was_logged_with_warfarin():
    symptoms = [{"symptom_name": "Tiredness", "episodes": [
        {"episode_date": "2026-12-01", "intensity": "high", "linked_medication_id": "Warfarin 5mg"}]}]
    rows = compare({"medications": [WARFARIN], "symptoms": symptoms,
                    "labs": inr(("2026-02-20", 1.0), ("2026-11-30", 6.8))}, TODAY)["medicines"]
    assert rows[0]["question"].startswith("My INR is 6.8.")


def test_the_chart_draws_no_band_for_an_inr_on_warfarin_and_marks_what_is_beyond_the_usual_goals():
    shown = card(inr(("2026-01-10", 1.0), ("2026-04-10", 2.5), ("2026-07-10", 3.2), ("2026-09-10", 1.4), ("2026-11-30", 6.8)),
                 WARFARIN)
    assert shown["band"] is None and shown["state"] is None and shown["range"] == ""
    assert shown["unfit"] == "The lab's range doesn't fit with Warfarin"
    # The first one is from before Warfarin: there the lab's own mark counts.
    assert [point["outside"] for point in shown["points"]] == [True, False, False, True, True]
    assert any("the newest result is above that" in line for line in shown["summary"]["lab"])


def test_without_warfarin_on_that_day_the_labs_range_counts():
    stopped = {**WARFARIN, "end_date": "2026-05-01", "status": "discontinued"}
    shown = card(inr(("2026-04-10", 2.5), ("2026-07-10", 1.0), ("2026-11-30", 1.6)), stopped)
    assert shown["band"] and shown["range"] == "0.8 to 1.1" and shown["points"][-1]["outside"]


def test_warfarin_without_a_start_date_counts_as_taken():
    shown = card(inr(("2026-04-10", 2.5), ("2026-07-10", 2.2), ("2026-11-30", 1.4)), {"name": "Coumadin", "status": "active"})
    assert shown["band"] is None and "Coumadin" in shown["unfit"]


def test_the_small_charts_and_the_trends_follow_the_same_rule(tmp_path):
    from docx import Document

    from src.analysis.trajectory import TrajectoryForecaster
    from src.report.lab_charts import add_lab_charts

    timeline = {"medications": [WARFARIN], "labs": inr(("2026-04-10", 2.5), ("2026-07-10", 2.2), ("2026-11-30", 1.4))}
    doc = Document()
    add_lab_charts(doc, timeline["labs"], medicines=medicines_of(timeline))
    text = "\n".join(cell.text for row in doc.tables[0].rows for cell in row.cells)
    assert "The lab's range doesn't fit with Warfarin" in text and "Reference range" not in text
    (trend,) = TrajectoryForecaster().analyze({"clinical_timeline": timeline})["trajectories"]
    assert trend["reference_range"] is None and trend["warnings"] == []
    assert "the newest result is below that" in trend["about"]


def test_a_medicine_can_raise_a_value_and_never_explains_it_away():
    result = BiomarkerCascadeEngine().analyze({"clinical_timeline": {
        "labs": [lab("INR", 6.8, "2026-12-01", "", 0.8, 1.1, "High"), lab("Renin", 9, "2026-12-01", "ng/mL/h", None, None, "High"),
                 lab("ALT", 80, "2026-12-01", "U/L", None, 40, "High"), lab("ALT", 82, "2026-11-01", "U/L", None, 40, "High")],
        "medications": [WARFARIN, {"name": "Lisinopril 20mg"}]}})
    step = next(node for node in result["nodes"] if node["label"] == "Elevated INR")
    assert step["measured"] == ("INR 6.8 on Dec 1, 2026, high. Warfarin raises it on purpose, usually to 2 to 3: "
                                "ask whether yours is where it should be")
    assert result["left_out"] == ["Renin 9 ng/mL/h on Dec 1, 2026 (Lisinopril can raise it)"]
    assert "expected" not in str(result)


# ── Past the other end of the range ─────────────────────────

@pytest.mark.parametrize("name, before, now, low, high, said, state", [
    ("Glucose", 260, 48, 70, 99, "Was above its range (70 to 99), is now below it.", "From above to below the range"),
    ("TSH", 9.8, 0.01, 0.4, 4.0, "Was above its range (0.4 to 4), is now below it.", "From above to below the range"),
    ("Potassium", 3.0, 5.6, 3.5, 5.1, "Was below its range (3.5 to 5.1), is now above it.", "From below to above the range"),
])
def test_a_result_that_shot_past_its_range_is_not_closer_to_it(name, before, now, low, high, said, state):
    medicine = {"Glucose": "Glipizide", "TSH": "Levothyroxine", "Potassium": "Lisinopril"}[name]
    labs = [lab(name, before, "2026-02-20", "", low, high), lab(name, now, "2026-11-30", "", low, high)]
    med = {"name": medicine, "start_date": "2026-03-01", "status": "active"}
    assert before_and_now([med], labs)["tests"][0]["text"].endswith(said)
    between = lab(name, (low + high) / 2, "2026-06-01", "", low, high)
    assert card([*labs, between], med)["state"] == {"text": state, "kind": "bad"}


def test_a_treated_value_out_of_range_is_asked_about_as_a_goal():
    labs = [lab("HbA1c", 9.1, "2026-02-20", "%", 4, 5.6), lab("HbA1c", 7.0, "2026-11-30", "%", 4, 5.6)]
    metformin = {"name": "Metformin", "dosage": "1000mg", "start_date": "2026-03-01", "status": "active"}
    assert before_and_now([metformin], labs)["question"] == (
        "My HbA1c is 7 %, above the lab's range. Is that where we want it with Metformin 1000mg?")
