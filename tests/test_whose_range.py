"""Whose range stands beside a result: the record's, or a typical one from the app's own table.

Reading a page keeps no printed range, and loinc.standardize then fills in a typical one. Nothing in a
saved result says where its range came from, so one that equals the table's is called "typical": that is
true for both. The pages and the printout called every one of them "your lab's range".
"""

import json
import re
import shutil
import subprocess
from datetime import date
from pathlib import Path

import pytest

import src.analysis.ai_matcher as ai_matcher
from src.analysis import deep_insights
from src.analysis.flag_questions import TYPICAL, lab_flags
from src.analysis.trajectory import TrajectoryForecaster
from src.analysis.visit_prep import VisitPrepGenerator
from src.models import ClinicalTimeline, PatientProfile
from src.report.builder import ReportBuilder
from src.report.lab_charts import series
from src.report.one_axis import sheet
from src.report.treatment_response import compare
from src.standardization.loinc import LOINCDatabase, is_typical_range
from src.standardization.record_categories import mark_text
from src.ui import app as ui

STATIC = Path(__file__).resolve().parents[1] / "src/ui/static"
METFORMIN = {"name": "Metformin", "dosage": "1000mg", "start_date": "2026-02-01", "status": "active"}


def read_from_a_page(name, value, day, unit, flag="", printed=None):
    """A result as the app saves it. A page brings no range, so the table fills one in; a FHIR file brings its own."""
    low, high = printed or (None, None)
    code, low, high = LOINCDatabase().standardize(name, unit=unit, reference_low=low, reference_high=high)
    return {"name": name, "value": value, "unit": unit, "flag": flag, "test_date": day, "loinc_code": code,
            "reference_low": low, "reference_high": high, "provenance": {"source_file": "lab.pdf", "source_page": 1}}


def hba1c(printed=None):
    return [read_from_a_page("HbA1c", value, day, "%", "High", printed)
            for value, day in ((9.4, "2026-01-10"), (8.6, "2026-06-10"), (8.2, "2026-12-01"))]


@pytest.mark.parametrize("lab, typical", [
    (read_from_a_page("HbA1c", 8.2, "2026-12-01", "%"), True),
    ({"name": "HbA1c", "unit": "%", "reference_low": 4, "reference_high": 5.6}, True),                # no code saved
    ({"test_name": "Ferritin", "unit": "ng/mL", "reference_low": 1, "reference_high": 2}, False),
    (read_from_a_page("HbA1c", 8.2, "2026-12-01", "%", printed=(4, 6)), False),                       # the record's own
    ({"name": "HbA1c", "unit": "mmol/mol", "reference_low": 4, "reference_high": 5.6}, False),        # never filled in there
    ({"name": "HbA1c", "unit": "%"}, False),
    ({"name": "Mystery marker", "unit": "%", "reference_low": 4, "reference_high": 5.6}, False),
])
def test_a_range_like_the_tables_may_be_the_apps_own(lab, typical):
    assert is_typical_range(lab) is typical


def everything_said(labs, medicine=METFORMIN):
    timeline = {"labs": labs, "medications": [medicine], "symptoms": []}
    today = date(2026, 12, 30)
    return {"chart": sheet(timeline, 2, today), "trends": TrajectoryForecaster().analyze({"clinical_timeline": timeline}),
            "before and now": compare(timeline, today), "flags": lab_flags(timeline, [])}


def test_a_typical_range_is_never_called_the_labs():
    said = everything_said(hba1c())
    assert "lab's range" not in json.dumps(said)
    card, (trend,) = said["chart"]["cards"][0], said["trends"]["trajectories"]
    assert card["typical"] and "The newest result is above the typical range (4 to 5.6 %)." in card["summary"]["lab"]
    assert trend["typical_range"] and TYPICAL in said["trends"]["left_out"]
    (row,) = said["before and now"]["medicines"]
    assert "the typical range (4 to 5.6 %)" in row["tests"][0]["text"]
    assert row["question"] == ("My HbA1c was 8.2 % (Dec 1, 2026), above the typical range. "
                               "Is that where we want it with Metformin 1000mg?")
    assert "Typical range: 4 to 5.6 %." in said["flags"][0]["description"]


@pytest.mark.parametrize("printed, words", [(None, "below the typical range"), ((90, 120), "below its range")])
def test_a_possible_condition_says_which_range_it_is(printed, words, monkeypatch):
    monkeypatch.setattr(ai_matcher, "call_local_text_model", lambda *a, **k: None)
    egfr = read_from_a_page("eGFR", 41, "2026-12-01", "mL/min/1.73", printed=printed)
    found, _ = deep_insights.compute_deep_insight({"clinical_timeline": {"labs": [egfr]}}, "snowball", force=True)
    said = {entry["text"] for condition in found["ranked_conditions"] for entry in condition["evidence"]}
    assert said == {f"eGFR 41 mL/min/1.73 ({words}), December 1, 2026"}


def test_no_sentence_of_the_app_speaks_of_the_labs_range():
    source = Path(__file__).resolve().parents[1] / "src"
    named = [f"{path.name}: {line.strip()[:90]}" for path in source.rglob("*") if path.suffix in (".py", ".js", ".html")
             for line in path.read_text(encoding="utf-8").splitlines() if re.search("lab['\u2019]s range", line)]
    assert not named


def test_a_range_of_the_record_keeps_its_name():
    said = everything_said(hba1c(printed=(4, 6)))
    assert "typical range" not in json.dumps(said)
    card, (trend,) = said["chart"]["cards"][0], said["trends"]["trajectories"]
    assert not card["typical"] and "The newest result is above the range (4 to 6 %)." in card["summary"]["lab"]
    assert not trend["typical_range"] and TYPICAL not in said["trends"]["left_out"]
    assert "above its range. Is that where we want it" in said["before and now"]["medicines"][0]["question"]
    assert "Reference range: 4 to 6 %." in said["flags"][0]["description"]


def test_a_result_with_a_sign_names_the_typical_range_too():
    labs = [read_from_a_page("Potassium", value, day, "mmol/L") for value, day in ((4.1, "2026-03-01"), (4.2, "2026-06-01"), (4.3, "2026-09-01"))]
    newest = {**read_from_a_page("Potassium", None, "2026-12-01", "mmol/L"), "value_text": ">8.0"}
    (item,) = series([*labs, newest])
    assert ", above the typical range (" in item["newer"]["says"]


def printout(labs, folder, medicines=()) -> str:
    from docx import Document

    medicines = [{**medicine, "provenance": {"source_file": "list.pdf"}} for medicine in medicines]
    profile = PatientProfile(clinical_timeline=ClinicalTimeline.model_validate({"labs": labs, "medications": medicines}))
    document = Document(str(ReportBuilder().generate(profile, folder / "report.docx")))
    return "\n".join([p.text for p in document.paragraphs]
                     + [cell.text for table in document.tables for row in table.rows for cell in row.cells])


@pytest.mark.parametrize("printed, words", [(None, "(Typical range: 4 to 5.6 %)"), ((4, 6), "(Reference: 4 to 6 %)")])
def test_the_printout_says_which_range_it_is(printed, words, tmp_path):
    text = printout(hba1c(printed), tmp_path)
    assert words in text and (TYPICAL in text) is (printed is None) and "lab's range" not in text


def test_the_pages_are_told_which_range_it_is(monkeypatch):
    timeline = {"labs": [*hba1c(), read_from_a_page("Creatinine", 1.1, "2026-12-01", "mg/dL", printed=(0.7, 1.3))]}
    monkeypatch.setattr(ui, "_profile_data", {"clinical_timeline": timeline})
    monkeypatch.setenv("MEDPREP_SKIP_PASSPHRASE", "1")
    ui._activate_dev_passphrase_bypass()
    client = ui.app.test_client()
    assert [lab["typical_range"] for lab in client.get("/api/labs").get_json()] == [True, True, True, False]
    events = [event for event in client.get("/api/timeline").get_json() if event["type"] == "lab"]
    assert {(event["name"], event["typical_range"]) for event in events} == {("HbA1c", True), ("Creatinine", False)}
    assert "typical_range" not in timeline["labs"][0]  # never saved
    assert all(point["typical"] for point in ui._get_lab_trends(timeline["labs"])["HbA1c"])


def test_the_chart_page_writes_it():
    if not shutil.which("node"):
        pytest.skip("node is not installed")
    script = ((STATIC / "js/one_axis.js").read_text(encoding="utf-8")
              + 'console.log(JSON.stringify([true, false].map(typical => OneAxis.rangeText({range: "4 to 5.6 %", typical}))));')
    answer = subprocess.run(["node", "-e", script], capture_output=True, text=True, timeout=30, check=True)
    assert json.loads(answer.stdout) == ["Typical range 4 to 5.6 %", "Range 4 to 5.6 %"]


def test_the_labs_page_says_where_a_typical_range_comes_from():
    if not shutil.which("node"):
        pytest.skip("node is not installed")
    labs = [{"reference_low": 4, "reference_high": 5.6, "unit": "%", "typical_range": typical} for typical in (True, False)]
    script = f"""const vm = require("vm"), fs = require("fs"), page = {{document: {{addEventListener() {{}}}}, window: {{}}}};
        vm.createContext(page);
        vm.runInContext(fs.readFileSync({json.dumps(str(STATIC / "app.js"))}, "utf8"), page);
        console.log(vm.runInContext('JSON.stringify({json.dumps([*labs, {"typical_range": True}, {"reference_high": 100}, {"reference_low": 60, "unit": "U/L"}])}.map(App._labRange))', page));"""
    answer = subprocess.run(["node", "-e", script], capture_output=True, text=True, timeout=30)
    assert answer.returncode == 0, answer.stderr[-800:]
    assert json.loads(answer.stdout) == [
        "4 to 5.6 % (from this app's own table; the range your lab uses can differ)", "4 to 5.6 %", "", "up to 100", "60 U/L or more"]


def test_no_page_calls_every_range_the_labs():
    for name in ("app.js", "js/trajectories.js", "js/dashboard_charts.js"):
        text = (STATIC / name).read_text(encoding="utf-8")
        assert ("ypical range" in text or "Typical Range" in text) and "lab\\u2019s range" not in text, name


# ── When the mark in the records and the app's own range disagree ──────

LISINOPRIL = {"name": "Lisinopril", "dosage": "20mg", "start_date": "2026-02-01", "status": "active"}
DAYS = ("2026-01-10", "2026-06-10", "2026-12-01")


def course(name, unit, values, mark, printed=None):
    """Three results; only the newest one has a mark."""
    return [read_from_a_page(name, value, day, unit, mark if day == DAYS[-1] else "", printed) for value, day in zip(values, DAYS)]


def test_a_result_the_records_mark_is_never_just_inside_the_range():
    """Glucose of 100, marked High by a lab whose range ends at 99, was "Inside the range": the app's own ends at 100."""
    said = everything_said(course("Creatinine", "mg/dL", (0.8, 0.9, 1.1), "H"), LISINOPRIL)
    card = said["chart"]["cards"][0]
    assert card["state"] == {"text": "Marked High", "kind": "bad"}
    assert "The records mark the newest result High, though it's inside the typical range (0.6 to 1.2 mg/dL)." in card["summary"]["lab"]
    (trend,) = said["trends"]["trajectories"]
    assert trend["about"].endswith("The records mark the newest result High.") and trend["warnings"] == []
    assert trend["question"] == ("My Creatinine went from 0.8 to 1.1 mg/dL, marked High in the records. "
                                 "What does that mean for me, and what should we do about it?")
    (row,) = said["before and now"]["medicines"]
    assert row["tests"][0]["text"].endswith("The records mark it High, though it's inside the typical range (0.6 to 1.2 mg/dL).")
    assert row["question"] == ("My Creatinine was 1.1 mg/dL (Dec 1, 2026), marked High in the records. "
                               "Is that where we want it with Lisinopril 20mg?")
    (flag,) = said["flags"]
    assert flag["title"] == "Creatinine marked High" and flag["severity_label"] == "Marked in the records"
    assert flag["description"] == ("1.1 mg/dL on December 1, 2026. Typical range: 0.6 to 1.2 mg/dL. "
                                   "The records mark it High, though it's inside that range.")
    assert flag["question_for_doctor"].startswith("My Creatinine result was 1.1 mg/dL on December 1, 2026, marked High in the records. ")


def test_a_mark_counts_without_any_range():
    labs = [{**lab, "reference_low": None, "reference_high": None} for lab in course("Creatinine", "mg/dL", (0.8, 0.9, 1.1), "High")]
    said = everything_said(labs, LISINOPRIL)
    card = said["chart"]["cards"][0]
    assert card["state"] == {"text": "Marked High", "kind": "bad"}
    assert "The records mark the newest result High." in card["summary"]["lab"]
    assert said["before and now"]["medicines"][0]["tests"][0]["text"].endswith("The records mark it High.")


def test_the_mark_of_an_older_result_isnt_taken_for_the_newest_ones():
    """The newest result, ">15.0", is no point on the line. The last point is an older one, with a mark of its own."""
    newest = {**read_from_a_page("Creatinine", None, "2026-12-15", "mg/dL", "Critical High"), "value_text": ">15.0"}
    (trend,) = everything_said([*course("Creatinine", "mg/dL", (0.8, 0.9, 1.1), "High"), newest])["trends"]["trajectories"]
    assert trend["about"].startswith("The newest result is >15.0 mg/dL (Dec 15, 2026), marked Critical High in the records.")
    assert "newest result High" not in trend["about"] and trend["question"].startswith("My Creatinine was >15.0 mg/dL")


def test_an_inr_on_warfarin_keeps_its_own_words():
    """A clinic prints "1.0 L" for its goal of 2 to 3. The app fills in the range of people who take no warfarin."""
    warfarin = {"name": "Warfarin", "dosage": "5mg", "start_date": "2025-06-01", "status": "active"}
    card = everything_said(course("INR", "", (2.5, 2.2, 1.0), "L"), warfarin)["chart"]["cards"][0]
    assert card["state"] is None and "The newest result is below both." in card["summary"]["lab"][1]
    assert "The records mark" not in " ".join(card["summary"]["lab"])


def test_a_result_the_records_call_normal_is_no_alarm_and_no_all_clear():
    """Potassium of 5.2 is normal at a lab whose range ends there. The app's own ends at 5."""
    said = everything_said(course("Potassium", "mmol/L", (4.1, 4.4, 5.2), "Normal"), LISINOPRIL)
    card = said["chart"]["cards"][0]
    assert card["state"] == {"text": "Outside the typical range", "kind": "watch"}
    assert "The newest result is above the typical range (3.5 to 5 mmol/L), though the records mark it Normal." in card["summary"]["lab"]
    assert said["flags"] == []
    # A range of the record's own wins over the word, as before
    printed = everything_said(course("Potassium", "mmol/L", (4.1, 4.4, 5.2), "Normal", printed=(3.4, 5.1)), LISINOPRIL)
    assert printed["chart"]["cards"][0]["state"] == {"text": "Moved out of the range", "kind": "bad"}


@pytest.mark.parametrize("mark, words", [
    ("H", "High"), ("LL", "Critical Low"), ("*", "Abnormal"), ("AA", "Critically Abnormal"), ("Critical", "Critical"),
    ("Critical High", "Critical High"), ("WNL", "Normal"), (None, ""), ("None", "")])
def test_a_mark_is_written_in_words(mark, words):
    assert mark_text({"flag": mark}) == words


def test_the_dashboard_gets_the_mark(monkeypatch):
    labs = course("Glucose", "mg/dL", (88, 92, 100), "H")
    assert [point["marked"] for point in ui._get_lab_trends(labs)["Glucose"]] == ["", "", "High"]
    monkeypatch.setattr(ui, "_profile_data", {"clinical_timeline": {"labs": labs}})
    monkeypatch.setenv("MEDPREP_SKIP_PASSPHRASE", "1")
    ui._activate_dev_passphrase_bypass()
    # Counted on its own, like a result outside its range: nobody has rated it
    assert ui.app.test_client().get("/api/dashboard").get_json()["flags_outside_range"] == 1


def test_a_marked_result_gets_no_green_dot_on_the_dashboard():
    """The bar drew a green dot for 1.1 marked High, because it lies inside the range the app filled in."""
    if not shutil.which("node"):
        pytest.skip("node is not installed")
    labs = [{"test_name": "Creatinine", "value": value, "unit": "mg/dL", "flag": mark, "reference_low": 0.6, "reference_high": 1.2}
            for value, mark in ((0.9, ""), (1.1, "High"), (1.4, "High"), (1.3, "Normal"))]
    script = f"""const fs = require("fs"), vm = require("vm"), node = () => ({{kids: [], attrs: {{}}, words: "",
            append() {{ const kid = node(); this.kids.push(kid); return kid; }},
            attr(key, value) {{ this.attrs[key] = value; return this; }}, text(value) {{ this.words = value; return this; }}}});
        const root = node(), page = {{document: {{getElementById: () => root}}, d3: {{select: () => root}}, labs: {json.dumps(labs)}}};
        vm.createContext(page);
        for (const name of ["lab_results.js", "dashboard_charts.js"])
            vm.runInContext(fs.readFileSync({json.dumps(str(STATIC / "js"))} + "/" + name, "utf8"), page);
        vm.runInContext("DashboardCharts._clear = () => 0; DashboardCharts.renderLabRangeBars('bars', labs)", page);
        console.log(JSON.stringify(root.kids[0].kids.map(row => [row.kids[2].words, row.kids[1].kids[1].attrs.style.includes("#48A878")])));"""
    answer = subprocess.run(["node", "-e", script], capture_output=True, text=True, timeout=30)
    assert answer.returncode == 0, answer.stderr[-800:]
    assert json.loads(answer.stdout) == [["0.9 mg/dL", True], ["1.1 mg/dL (HIGH)", False], ["1.4 mg/dL (HIGH)", False], ["1.3 mg/dL (Normal)", False]]


def test_the_kidney_question_says_what_is_off():
    """Creatinine of 1.1, marked High, was "outside its range" in the question about a medicine's dose."""
    def asked(*labs):
        return everything_said(list(labs))["before and now"]["medicines"][0]["question"]
    assert asked(*course("Creatinine", "mg/dL", (1.05, 1.08, 1.1), "High")) == (
        "My Creatinine was 1.1 mg/dL (Dec 1, 2026), marked High in the records. Is Metformin 1000mg still the right dose for me?")
    assert asked(*course("Creatinine", "mg/dL", (1.28, 1.29, 1.3), "")) == (
        "My Creatinine was 1.3 mg/dL (Dec 1, 2026), above the typical range. Is Metformin 1000mg still the right dose for me?")


def test_an_older_creatinine_doesnt_hide_a_newer_egfr_below_measure():
    """An eGFR of "<15" is kidney failure. The creatinine of the year before was fine, and nothing was asked."""
    old = [read_from_a_page("Creatinine", 1.0, day, "mg/dL") for day in ("2025-01-10", "2025-09-10")]
    egfr = {**read_from_a_page("eGFR", None, "2026-12-01", "mL/min", "Low"), "value_text": "<15"}
    (row,) = everything_said([*old, egfr])["before and now"]["medicines"]
    assert row["kidneys"] == "Its dose depends on the kidneys. eGFR: <15 mL/min (Dec 1, 2026), marked Low in the records."
    assert row["question"] == ("My eGFR was <15 mL/min (Dec 1, 2026), marked Low in the records. "
                               "Is Metformin 1000mg still the right dose for me?")
    # Of one day both are named, and the one that moved is asked about
    today = read_from_a_page("Creatinine", 6.5, "2026-12-01", "mg/dL", "High")
    (row,) = everything_said([*old, today, egfr])["before and now"]["medicines"]
    assert "eGFR: <15 mL/min" in row["kidneys"] and "6.5 mg/dL (Dec 1, 2026) now" in row["kidneys"]
    assert row["question"].startswith("My Creatinine went from 1 to 6.5 mg/dL.")
    # One that hasn't moved doesn't hide it either
    (row,) = everything_said([*old, {**today, "value": 1.0, "flag": ""}, egfr])["before and now"]["medicines"]
    assert row["question"].startswith("My eGFR was <15 mL/min")


@pytest.mark.parametrize("beside", [{"value": None, "value_text": ">60"}, {"value": 75}])
def test_of_one_day_the_kidney_value_that_is_off_is_asked_about(beside):
    """A creatinine of ">2.4", marked critical, stood behind an eGFR of the same day that looked fine."""
    creatinine = {**read_from_a_page("Creatinine", None, "2026-12-01", "mg/dL", "Critical High"), "value_text": ">2.4"}
    egfr = {**read_from_a_page("eGFR", None, "2026-12-01", "mL/min"), **beside}
    (row,) = everything_said([read_from_a_page("Creatinine", 0.9, "2025-06-10", "mg/dL"), creatinine, egfr])["before and now"]["medicines"]
    assert "Creatinine: >2.4 mg/dL (Dec 1, 2026), marked Critical High in the records." in row["kidneys"]
    assert row["question"] == ("My Creatinine was >2.4 mg/dL (Dec 1, 2026), marked Critical High in the records. "
                               "Is Metformin 1000mg still the right dose for me?")


def test_a_mark_that_points_the_other_way_counts():
    """An evening cortisol of 5.5 is marked High. The app only knows the morning's range and said "below"."""
    said = everything_said(course("Cortisol", "ug/dL", (4.1, 4.8, 5.5), "High"), {"name": "Prednisone", "start_date": "2026-02-01", "status": "active"})
    card = said["chart"]["cards"][0]
    assert card["state"] == {"text": "Marked High", "kind": "bad"}
    assert "The records mark the newest result High, though it's below the typical range (6 to 23 ug/dL)." in card["summary"]["lab"]
    assert ", marked High in the records. " in said["trends"]["trajectories"][0]["question"]
    (flag,) = said["flags"]
    assert flag["title"] == "Cortisol marked High" and flag["description"].endswith("The records mark it High, though it's below that range.")
    assert ", marked High in the records. " in flag["question_for_doctor"]


def test_a_creatinine_marked_on_the_day_of_a_fine_egfr_is_asked_about():
    labs = [read_from_a_page("Creatinine", 1.28, "2026-12-01", "mg/dL", "H"), read_from_a_page("eGFR", 66, "2026-12-01", "mL/min/1.73")]
    (row,) = everything_said(labs)["before and now"]["medicines"]
    assert row["kidneys"] == ("Its dose depends on the kidneys. eGFR: 66 mL/min/1.73 (Dec 1, 2026). "
                              "Creatinine: 1.28 mg/dL (Dec 1, 2026), above the typical range.")
    assert row["question"] == ("My Creatinine was 1.28 mg/dL (Dec 1, 2026), above the typical range. "
                               "Is Metformin 1000mg still the right dose for me?")


def test_the_end_of_a_typical_range_is_called_typical():
    (trend,) = everything_said(course("Potassium", "mmol/L", (4.1, 4.4, 4.8), ""))["trends"]["trajectories"]
    assert "it would pass the upper end of the typical range (5 mmol/L) around" in trend["warnings"][0]["message"]


def test_before_and_now_names_a_mark_of_normal_too():
    (row,) = everything_said(course("Potassium", "mmol/L", (4.1, 4.4, 5.2), "Normal"), LISINOPRIL)["before and now"]["medicines"]
    assert row["tests"][0]["text"].endswith("Now outside the typical range (3.5 to 5 mmol/L). The records mark it Normal.")


def test_a_value_that_stayed_the_same_went_nowhere():
    """ "My Creatinine went from 1.1 to 1.1 mg/dL ... Could any of this have to do with it?" """
    said = everything_said(course("Creatinine", "mg/dL", (1.1, 1.1, 1.1), "High"), {**LISINOPRIL, "start_date": "2026-05-20"})
    assert said["trends"]["trajectories"][0]["question"].startswith("My Creatinine stayed at 1.1 mg/dL, marked High in the records. ")
    text = json.dumps(said["chart"])
    assert "1.1 both times (Jan 2026 and Jun 2026), with this in between: Lisinopril started." in text
    assert ("My Creatinine stayed at 1.1 mg/dL between Jan 2026 and Jun 2026. In that time: Lisinopril started, 20mg "
            "(May 2026). Is that what you'd expect?") in text and "from 1.1 to 1.1" not in text
    wobbly = everything_said(course("Creatinine", "mg/dL", (1.1, 1.12, 1.1), ""))["trends"]["trajectories"][0]
    assert wobbly["question"].startswith("My Creatinine stayed between 1.1 and 1.12 mg/dL. ")


# ── Results outside a range that nobody marked ─────────────────────────

@pytest.mark.parametrize("name, unit", [
    ("eGFR", "mL/min/1.73"), ("eGFR", "mL/min/1.73m²"), ("eGFR", "mL/min/1.73 m²"), ("eGFR", "mL/min"), ("HbA1c", "% of total Hgb"),
    ("WBC", "Thousand/uL"), ("WBC", "x10³/µL"), ("Platelets", "×10³/µL"), ("WBC", "10⁹/L"), ("LDL Cholesterol", "mg/dL (calc)"),
])
def test_units_as_labs_print_them_are_recognized(name, unit):
    """Labcorp prints the eGFR in "mL/min/1.73", Quest the HbA1c in "% of total Hgb": neither got a range."""
    lab = read_from_a_page(name, 1, "2026-12-01", unit)
    assert (lab["reference_low"], lab["reference_high"]) != (None, None) and is_typical_range(lab)


def test_a_failing_kidney_is_asked_about_without_mark_range_or_unit():
    for unit in ("mL/min", ""):
        (row,) = everything_said([read_from_a_page("eGFR", 9, "2026-12-01", unit)])["before and now"]["medicines"]
        assert row["question"].startswith("My eGFR was 9") and row["question"].endswith("Is Metformin 1000mg still the right dose for me?")
    (row,) = everything_said([read_from_a_page("eGFR", 85, "2026-12-01", "mL/min")])["before and now"]["medicines"]
    assert row["question"] == ""


def test_results_outside_a_typical_range_that_nobody_marked_are_one_entry():
    """A potassium of 7.5 without a mark was red on the chart, and the Flags page didn't name it."""
    labs = [read_from_a_page("TSH", 4.2, "2026-11-01", "mIU/L"), read_from_a_page("Potassium", 7.5, "2026-12-01", "mmol/L"),
            read_from_a_page("Sodium", 140, "2026-12-01", "mmol/L"), read_from_a_page("Calcium", 10.6, "2026-12-01", "mg/dL", "Normal")]
    (flag,) = everything_said(labs)["flags"]
    assert flag["title"] == "Potassium and TSH are outside a typical range, not marked in your records"
    assert flag["severity_label"] == "Outside range" and TYPICAL in flag["description"]
    assert flag["evidence"] == ["Potassium: 7.5 mmol/L on December 1, 2026, above the typical range (3.5 to 5 mmol/L)",
                                "TSH: 4.2 mIU/L on November 1, 2026, above the typical range (0.4 to 4 mIU/L)"]
    assert flag["question_for_doctor"] == (
        "These results are outside a typical range, and nothing in my records marks them: Potassium 7.5 mmol/L (December 1, 2026) "
        "and TSH 4.2 mIU/L (November 1, 2026). Does one of them need a closer look?")
    (flag,) = everything_said(labs[1:])["flags"]
    assert flag["title"] == "Potassium is above a typical range, not marked in your records"
    assert flag["question_for_doctor"] == ("My Potassium was 7.5 mmol/L on December 1, 2026. That is above a typical range, and nothing "
                                           "in my records marks it. Does it need a closer look?")


def test_one_outside_the_range_the_record_brings_is_an_entry_of_its_own():
    (flag,) = everything_said([read_from_a_page("Potassium", 5.6, "2026-12-01", "mmol/L", printed=(3.4, 5.1))])["flags"]
    assert flag["title"] == "Potassium above the reference range"
    assert flag["description"] == "5.6 mmol/L on December 1, 2026. Reference range: 3.4 to 5.1 mmol/L. Nothing in your records marks it."
    assert flag["question_for_doctor"].startswith("My Potassium result was 5.6 mmol/L on December 1, 2026, above the reference range. ")


def test_an_inr_on_warfarin_is_not_called_outside_a_typical_range():
    warfarin = {"name": "Warfarin", "dosage": "5mg", "start_date": "2025-06-01", "status": "active"}
    labs = [read_from_a_page("INR", 2.5, "2026-12-01", ""), read_from_a_page("Prothrombin Time", 28, "2026-12-01", "seconds")]
    assert everything_said(labs, warfarin)["flags"] == []


def test_visit_prep_and_the_printout_name_them_too(tmp_path):
    labs = [read_from_a_page("Potassium", 7.5, "2026-12-01", "mmol/L"), read_from_a_page("Sodium", 140, "2026-12-01", "mmol/L"),
            read_from_a_page("Total Cholesterol", 180, "2026-12-01", "mg/dL", "H")]
    row, _ = VisitPrepGenerator()._flagged_labs({"labs": labs, "medications": []})
    assert (row["name"], row["flag"]) == ("Potassium", "above a typical range, not marked")
    text = printout(labs, tmp_path)
    assert "Total Cholesterol: 180 mg/dL [High] on 2026-12-01 (Typical range: up to 200 mg/dL)" in text
    assert "Potassium: 7.5 mmol/L on 2026-12-01 (above the typical range, 3.5 to 5 mmol/L)  [lab.pdf, p.1]" in text and TYPICAL in text


def test_the_trend_of_a_result_that_is_off_asks_what_to_do():
    """ "My Potassium went from 4.1 to 7.5 mmol/L. Should we keep an eye on it, and how often should it be checked?" """
    (trend,) = everything_said(course("Potassium", "mmol/L", (4.1, 4.4, 7.5), ""))["trends"]["trajectories"]
    assert trend["question"] == ("My Potassium went from 4.1 to 7.5 mmol/L, above the typical range. "
                                 "What does that mean for me, and what should we do about it?")


@pytest.mark.parametrize("name, unit, values, mark, printed, ends, listed", [
    ("Hemoglobin A1c", "%", (9.4, 8.8, 8.2), "", None, " The newest result is above the typical range.", "↓ falling, now 8.2 %, above the typical range"),
    ("LDL Cholesterol", "mg/dL", (158, 138, 118), "", (0, 99), " The newest result is above its range.", "↓ falling, now 118 mg/dL, above its range"),
    ("Creatinine", "mg/dL", (0.8, 0.95, 1.1), "High", None, " The records mark the newest result High.",
     "↑ rising, now 1.1 mg/dL, marked High in the records"),
    ("Creatinine", "mg/dL", (0.8, 0.95, 1.1), "", None, " The results lie close to one line.",
     "↑ rising, now 1.1 mg/dL, moving toward the end of the typical range"),
    ("Hemoglobin A1c", "%", (9.4, 7.8, 7.9), "", None, " from 7.8 to 7.9 %. It is above the typical range.",
     "↓ falling, now 7.9 %, above the typical range"),
])
def test_a_trend_says_when_its_newest_result_is_off(name, unit, values, mark, printed, ends, listed):
    """In the list only a creatinine still inside its range had a sign, and an HbA1c of 8.2 beside it had none."""
    (trend,) = everything_said(course(name, unit, values, mark, printed))["trends"]["trajectories"]
    assert trend["about"].endswith(ends)
    if not shutil.which("node"):
        pytest.skip("node is not installed")
    page = Path(__file__).parent.parent / "src/ui/static/js/trajectories.js"
    script = f"""const page = {{document: {{addEventListener() {{}}}}, window: {{}}}};
        require("vm").runInNewContext(require("fs").readFileSync({json.dumps(str(page))}, "utf8"), page);
        console.log(page.Trajectories._inShort({json.dumps(trend)}));"""
    answer = subprocess.run(["node", "-e", script], capture_output=True, text=True, timeout=30)
    assert answer.stdout.strip() == listed, answer.stderr[-400:]


def test_the_labs_page_doesnt_just_say_not_flagged(monkeypatch, tmp_path):
    """ "7.5, Not flagged" stood on the Labs page and in the printout's table, for a potassium that the Flags page lists."""
    warfarin = {"name": "Warfarin", "dosage": "5mg", "start_date": "2025-06-01", "status": "active"}
    labs = [read_from_a_page("Potassium", 7.5, "2026-12-01", "mmol/L"), read_from_a_page("Sodium", 147, "2026-12-01", "mmol/L", printed=(135, 146)),
            read_from_a_page("Calcium", 9.5, "2026-12-01", "mg/dL"), read_from_a_page("Creatinine", 1.4, "2026-12-01", "mg/dL", "H"),
            read_from_a_page("INR", 2.5, "2026-12-01", "")]
    monkeypatch.setattr(ui, "_profile_data", {"clinical_timeline": {"labs": labs, "medications": [warfarin]}})
    monkeypatch.setenv("MEDPREP_SKIP_PASSPHRASE", "1")
    ui._activate_dev_passphrase_bypass()
    assert [lab["outside"] for lab in ui.app.test_client().get("/api/labs").get_json()] == ["Above typical range", "Above its range", "", "", ""]

    table = printout(labs, tmp_path).split("All Lab Results")[1].split("\n")
    assert [table[table.index(name) + 3] for name in ("Potassium", "Sodium", "Calcium", "Creatinine")] == [
        "Above typical range", "Above its range", "Not flagged", "High"]
    if not shutil.which("node"):
        pytest.skip("node is not installed")
    script = f"""const vm = require("vm"), fs = require("fs"), page = {{document: {{addEventListener() {{}}, createElement: () => ({{}})}}, window: {{}}}};
        vm.createContext(page);
        for (const name of ["js/lab_results.js", "app.js"]) vm.runInContext(fs.readFileSync({json.dumps(str(STATIC))} + "/" + name, "utf8"), page);
        console.log(vm.runInContext('JSON.stringify([["", "Above typical range"], ["", ""], ["H", ""]]'
            + '.map(([flag, outside]) => App._buildLabFlagBadge(flag, true, outside)).map(one => [one.textContent, one.className]))', page));"""
    answer = subprocess.run(["node", "-e", script], capture_output=True, text=True, timeout=30)
    assert answer.returncode == 0, answer.stderr[-800:]
    assert json.loads(answer.stdout) == [["Above typical range", "badge badge-moderate"], ["Not flagged", "badge badge-info"], ["HIGH", "badge badge-high"]]


@pytest.mark.parametrize("creatinine, mark, printed, egfr, asked", [
    (0.5, "", None, 85, None), (0.5, "L", None, 85, None), (0.5, "Low", None, None, None), ("<0.2", "L", None, None, None),
    (1.28, "", None, 85, None),  # only the app's own range says so, and the eGFR of that day is fine
    (1.28, "H", None, 85, "My Creatinine was 1.28 mg/dL"), (1.4, "", (0.7, 1.3), 85, "My Creatinine was 1.4 mg/dL"),
    (1.28, "", None, None, "My Creatinine was 1.28 mg/dL"),  # no eGFR that says otherwise
    (1.1, "*", None, None, "My Creatinine was 1.1 mg/dL"), (0.5, "", None, 52, "My eGFR was 52 mL/min/1.73"),
])
def test_only_a_low_egfr_or_a_high_creatinine_asks_about_the_dose(creatinine, mark, printed, egfr, asked):
    """A creatinine of 0.5, as many small or older people have it, asked "Is Metformin still the right dose for me?" """
    labs = [read_from_a_page("Creatinine", creatinine, "2026-12-01", "mg/dL", mark, printed)]
    if egfr:
        labs.append(read_from_a_page("eGFR", egfr, "2026-12-01", "mL/min/1.73"))
    (row,) = everything_said(labs)["before and now"]["medicines"]
    if asked:
        assert row["question"].startswith(asked) and row["question"].endswith("Is Metformin 1000mg still the right dose for me?")
    else:
        assert row["question"] == ""


def test_in_print_these_results_have_a_question(tmp_path):
    """ "The app has no question from these records" stood below a potassium of 7.5 and a creatinine marked high."""
    potassium, sodium = (read_from_a_page(name, value, "2026-12-01", "mmol/L") for name, value in (("Potassium", 7.5), ("Sodium", 150)))
    creatinine, urea = (read_from_a_page(name, value, "2026-12-01", "mg/dL", "H") for name, value in (("Creatinine", 1.4), ("BUN", 41)))
    none = "The app has no question from these records."
    for labs, asked in (
        ([creatinine], "Does this result need a closer look, and what could be behind it?"),
        ([creatinine, urea], "Which of these results need a closer look, and what could be behind them?"),
        ([potassium], "Nothing in my records marks this result. Does it need a closer look?"),
        ([potassium, sodium], "Nothing in my records marks these results. Does one of them need a closer look?"),
    ):
        text = printout(labs, tmp_path)
        assert f"Ask your doctor: {asked}" in text and none not in text
    assert none in printout([read_from_a_page("Calcium", 9.5, "2026-12-01", "mg/dL")], tmp_path)
