"""Whose range stands beside a result: the record's, or a typical one from the app's own table.

Reading a page keeps no printed range, and loinc.standardize then fills in a typical one. Nothing in a
saved result says where its range came from, so one that equals the table's is called "typical": that is
true for both. The pages and the printout called every one of them "your lab's range".
"""

import json
import shutil
import subprocess
from datetime import date
from pathlib import Path

import pytest

from src.analysis.flag_questions import TYPICAL, lab_flags
from src.analysis.trajectory import TrajectoryForecaster
from src.models import ClinicalTimeline, PatientProfile
from src.report.builder import ReportBuilder
from src.report.lab_charts import series
from src.report.one_axis import sheet
from src.report.treatment_response import compare
from src.standardization.loinc import LOINCDatabase, is_typical_range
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


def everything_said(labs):
    timeline = {"labs": labs, "medications": [METFORMIN], "symptoms": []}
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


@pytest.mark.parametrize("printed, words", [(None, "(Typical range: 4 to 5.6 %)"), ((4, 6), "(Reference: 4 to 6 %)")])
def test_the_printout_says_which_range_it_is(printed, words, tmp_path):
    from docx import Document

    profile = PatientProfile(clinical_timeline=ClinicalTimeline.model_validate({"labs": hba1c(printed)}))
    document = Document(str(ReportBuilder().generate(profile, tmp_path / "report.docx")))
    text = "\n".join([p.text for p in document.paragraphs]
                     + [cell.text for table in document.tables for row in table.rows for cell in row.cells])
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
        console.log(vm.runInContext('JSON.stringify({json.dumps([*labs, {"typical_range": True}])}.map(App._labRange))', page));"""
    answer = subprocess.run(["node", "-e", script], capture_output=True, text=True, timeout=30)
    assert answer.returncode == 0, answer.stderr[-800:]
    assert json.loads(answer.stdout) == [
        "4 to 5.6 % (from this app's own table; the range your lab uses can differ)", "4 to 5.6 %", ""]


def test_no_page_calls_every_range_the_labs():
    for name in ("app.js", "js/trajectories.js", "js/dashboard_charts.js"):
        text = (STATIC / name).read_text(encoding="utf-8")
        assert ("ypical range" in text or "Typical Range" in text) and "lab\\u2019s range" not in text, name
