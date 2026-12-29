"""The printed lab charts: measured values, the reference range, and nothing else."""

import io
import json
import zipfile

import pytest
from docx import Document

from src.report import lab_charts
from src.ui import app as ui


def _lab(name, value, day, unit="mg/dL", flag="", low=None, high=None):
    return {"name": name, "value": value, "unit": unit, "flag": flag, "test_date": day,
            "reference_low": low, "reference_high": high}


def _course(name, *values, **more):
    return [_lab(name, value, f"2026-0{i + 1}-01", **more) for i, value in enumerate(values)]


def _text(doc):
    cells = [c.text for t in doc.tables for r in t.rows for c in r.cells]
    return "\n".join([p.text for p in doc.paragraphs] + cells)


def test_a_course_needs_three_days_of_plain_numbers_in_one_unit():
    names = lambda labs: [item["name"] for item in lab_charts.series(labs)]
    assert names(_course("Iron", 50, 60, 70)) == ["Iron"]
    assert names(_course("Iron", 50, 60)) == []
    assert names([_lab("Iron", v, "2026-01-01") for v in (1, 2, 3)]) == []
    assert names(_course("Iron", 50, 60) + [_lab("Iron", "<5", "2026-05-01")]) == []
    assert names(_course("Iron", 50, 60) + [_lab("Iron", 9, "2025-01-01", unit="umol/L")]) == []
    assert names(_course("Iron", 50, 60, 70) + [_lab("Iron", 80, None)]) == ["Iron"]


def test_results_outside_their_range_come_first():
    labs = _course("Steady", 5, 5, 5, high=10) + _course("Rising", 1, 5, 9, high=10) + _course("High", 9, 10, 12, high=10)
    assert [item["name"] for item in lab_charts.series(labs)] == ["High", "Rising", "Steady"]


@pytest.mark.parametrize("values, more", [
    ((5, 5, 5), {}), ((0, 0, 0), {}), ((-3, 0, 4), {}), ((1e-6, 2e-6, 3e-6), {}), ((1e6, 3e6, 2e6), {"high": 5}),
    ((18, 24, 28), {"low": 30, "high": 100}), ((5, 6, 7), {"low": 0, "high": 100}), ((5, 6, 7), {"low": 6}),
])
def test_any_values_can_be_drawn(values, more):
    (item,) = lab_charts.series(_course("X", *values, **more))
    assert lab_charts.draw(item).read(8) == b"\x89PNG\r\n\x1a\n"


def test_the_page_names_what_it_leaves_out():
    doc = Document()
    labs = [lab for i in range(11) for lab in _course(f"Test {chr(65 + i)}", 1, 2, 3 + i)]
    assert lab_charts.add_lab_charts(doc, labs) == 8 == len(doc.inline_shapes)
    assert "3 more tests were measured on three or more days: " in _text(doc)


def test_a_chart_that_cannot_be_drawn_leaves_its_values(monkeypatch):
    monkeypatch.setattr(lab_charts, "draw", lambda item: 1 / 0)
    doc = Document()
    lab_charts.add_lab_charts(doc, _course("Iron", 50, 60, 70, high=65))
    assert "Jan 2026: 50 · Feb 2026: 60 · Mar 2026: 70" in _text(doc) and not doc.inline_shapes


def test_nothing_is_added_without_a_course():
    doc = Document()
    assert lab_charts.add_lab_charts(doc, _course("Iron", 50)) == 0
    assert not doc.paragraphs and not doc.tables


def test_the_visit_prep_file_holds_the_charts(monkeypatch, tmp_path):
    from src.analysis.visit_prep import VisitPrepGenerator

    monkeypatch.setattr(ui, "_profile_data", ui._sample_to_open())
    monkeypatch.setattr(ui, "_passphrase", "only for this test")
    monkeypatch.setattr(ui, "REPORTS_DIR", tmp_path)
    monkeypatch.setattr(VisitPrepGenerator, "_generate_narrative", lambda self, sections: None)
    ui.app.config["TESTING"] = True
    client = ui.app.test_client()
    answer = client.get("/api/visit-prep/download")
    assert answer.status_code == 200, answer.get_data(as_text=True)[:200]
    doc = Document(io.BytesIO(answer.data))
    assert len(doc.inline_shapes) == 9  # four tests with the medicines and symptoms of the time, five by themselves
    text = _text(doc)
    assert "Lab Values, Medicines and Symptoms Together" in text and "Symptoms that were linked to a medicine." in text
    assert "Lab Results Over Time" in text and "Triglycerides (mg/dL)" in text and "Jun 2026: 210" in text
    assert not any(word in text.lower() for word in ("projected", "forecast", "spike", "anomaly"))
    xml = zipfile.ZipFile(io.BytesIO(answer.data)).read("word/document.xml").decode()
    assert 'descr="HbA1c with medicines and symptoms' in xml and 'descr="Triglycerides over time.' in xml
    page = client.post("/api/visit-prep", json={}).get_json()
    assert (page["card_count"], page["chart_count"]) == (4, 5) and "lab_history" not in json.dumps(page)
