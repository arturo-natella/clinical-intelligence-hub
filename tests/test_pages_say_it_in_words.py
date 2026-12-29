"""What the pages show is text a person can read: no field codes, no empty columns."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from src.ui import app as app_module
from tests.test_demo_isolation import _configure_real_profile

STATIC = Path(__file__).resolve().parents[1] / "src/ui/static"


@pytest.fixture
def sample(monkeypatch, tmp_path):
    """The app with the sample patient open."""
    _configure_real_profile(monkeypatch, tmp_path)
    with app_module.app.test_client() as client:
        assert client.post("/api/demo-data").status_code == 200
        yield client


def test_visit_prep_questions_are_texts_however_they_were_saved(monkeypatch):
    class Generator:
        def generate(self, _profile):
            return {"questions": [
                {"question": {"question": "Is my dose right?", "context": "eGFR 78", "priority": "high"},
                 "source": "analysis"},
                {"question": "Do I need an eye exam?", "source": "flag"},
            ]}

    monkeypatch.setattr(app_module, "_profile_data", {})
    questions = app_module._visit_prep_sections(Generator())["questions"]
    assert [q["question"] for q in questions] == ["Is my dose right?", "Do I need an eye exam?"]


def test_timeline_titles_and_flags_are_words(sample):
    events = sample.get("/api/timeline").get_json()
    symptoms = [e for e in events if e["type"] == "symptom"]
    assert symptoms and all(e["title"] == e["symptom_name"] for e in symptoms)
    newest = next(e for e in events if e["title"].startswith("HbA1c"))
    assert newest["detail"].endswith("High")


def test_trend_names_are_written_as_the_lab_writes_them():
    names = ["eGFR", "HbA1c", "WBC", "LDL Cholesterol", "vitamin_d", "HEMOGLOBIN"]
    assert [app_module._lab_display_name(n) for n in names] == [
        "eGFR", "HbA1c", "WBC", "LDL Cholesterol", "Vitamin D", "Hemoglobin"]


def test_a_table_hides_only_columns_without_a_single_value():
    if not shutil.which("node"):
        pytest.skip("node is not installed")
    script = (STATIC / "js/tables.js").read_text(encoding="utf-8") + """
        const cell = text => ({textContent: text, hidden: false, label: null,
                               setAttribute(_, value) { this.label = value; }});
        const row = (...texts) => ({cells: texts.map(cell)});
        const heads = row("Test", "Phenotype", "Source");
        const rows = [row("TSH", "\\u2014", ""), row("ALT", "normal", " \\u2014 "), row("a detail across the table")];
        tidyTable({tHead: {rows: [heads]}, tBodies: [{rows}]});
        const empty = row("Test", "Source");
        tidyTable({tHead: {rows: [empty]}, tBodies: [{rows: [row("No results found")]}]});
        console.log(JSON.stringify([
            heads.cells.map(c => c.hidden), rows[0].cells.map(c => c.hidden), rows[0].cells.map(c => c.label),
            rows[2].cells[0].hidden, empty.cells.map(c => c.hidden)]));
    """
    answer = subprocess.run(["node", "-e", script], capture_output=True, text=True, check=True)
    heads, first_row, labels, detail, without_rows = json.loads(answer.stdout)
    assert heads == first_row == [False, False, True]
    assert labels == ["Test", "Phenotype", "Source"]
    assert detail is False and without_rows == [False, False]


def test_every_chart_is_drawn_again_when_its_width_changes():
    charts = [p for p in (STATIC / "js").glob("*.js") if '.append("svg")' in p.read_text(encoding="utf-8")]
    assert len(charts) >= 4
    for chart in charts:
        assert "drawToWidth(" in chart.read_text(encoding="utf-8"), chart.name
