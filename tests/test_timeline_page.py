"""The Health Timeline can be read: a line for each day and kind, no dot to hit."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from src.ui import app as ui

STATIC = Path(__file__).resolve().parents[1] / "src/ui/static"


def _run(code):
    if not shutil.which("node"):
        pytest.skip("node is not installed")
    script = "".join((STATIC / "js" / name).read_text(encoding="utf-8")
                     for name in ("dates.js", "lab_results.js", "timeline.js"))
    script += """
        const lab = (name, value, flag, date = "2026-12-01") => ({type: "lab", date, name, value, unit: "mg/dL", flag});
        const lines = events => TimelineLines.byYear(events).flatMap(y => y.lines.map(l => TimelineLines.lineText(l, e => e.how)));
        console.log(JSON.stringify((() => {""" + code + "})()));"
    answer = subprocess.run(["node", "-e", script], capture_output=True, text=True, timeout=30)
    assert answer.returncode == 0, answer.stderr[-800:]
    return json.loads(answer.stdout)


def test_a_day_is_told_in_one_line_for_each_kind_newest_first():
    years = _run("""
        const events = [lab("A", "1", ""), {type: "symptom", date: "2026-12-01", name: "Fatigue"}, lab("B", "2", ""),
            {type: "procedure", date: "2026-12-01", title: "Checkup"}, {type: "diagnosis", date: "2027-01-05", title: "Gout"},
            {type: "imaging", date: "2024-02-02", title: "X-ray"}];
        return TimelineLines.byYear(events).map(y => [y.year, y.lines.map(l => [l.date, l.kind.type, l.events.length])]);""")
    assert years == [["2027", [["2027-01-05", "diagnosis", 1]]],
                     ["2026", [["2026-12-01", "procedure", 1], ["2026-12-01", "lab", 2], ["2026-12-01", "symptom", 1]]],
                     ["2024", [["2024-02-02", "imaging", 1]]]]


def test_labs_say_how_many_are_marked_and_claim_nothing_about_the_rest():
    many, none, one = _run("""
        return [lines([lab("A", "9", "H"), lab("B", "1", "L"), lab("C", "7", "High"), lab("D", "8", "Critical"), lab("E", "5", "")]),
                lines([lab("A", "9", ""), lab("B", "1", "")]), lines([lab("A", "9", "H")])].map(l => l[0]);""")
    assert many.startswith("5 lab results, 4 marked outside the range: A 9 mg/dL, B 1 mg/dL, C 7 mg/dL and 1 more")
    assert none == "2 lab results, none marked outside the range"
    assert one == "A 9 mg/dL, marked outside the range"


def test_other_kinds_read_as_sentences():
    texts = _run("""
        return lines([
            {type: "symptom", date: "2026-05-05", name: "Headache", how: "Moderate, 4:00 PM"},
            {type: "symptom", date: "2026-05-04", name: "Headache"}, {type: "symptom", date: "2026-05-04", name: "Headache"},
            {type: "symptom", date: "2026-05-04", name: "Thirst"},
            {type: "medication", date: "2026-05-03", title: "Stopped Glipizide", detail: "5 mg"},
            {type: "diagnosis", date: "2026-05-02", title: "Gout", detail: "active"}]);""")
    assert texts == ["Headache (Moderate, 4:00 PM)", "Headache, Thirst", "Stopped Glipizide. 5 mg", "Gout (active)"]


def test_a_folded_year_says_what_it_holds():
    assert _run("""return TimelineLines.yearText(TimelineLines.byYear([lab("A", "1", ""), lab("B", "1", ""),
        {type: "symptom", date: "2026-01-01", name: "X"}])[0]);""") == "2 lab results · 1 symptom entry"


def test_the_page_offers_every_kind_the_server_sends(monkeypatch):
    monkeypatch.setattr(ui, "_profile_data", ui._sample_to_open())
    events = ui.app.test_client().get("/api/timeline").get_json()
    page = (STATIC / "index.html").read_text(encoding="utf-8")
    kinds = _run("return TimelineLines.KINDS.map(k => k.type);")
    assert {event["type"] for event in events} <= set(kinds)
    assert all(f'data-type="{kind}"' in page for kind in kinds)
    assert "timeline_flow" not in page and "Press a dot" not in page


def test_a_stopped_medicine_is_on_the_timeline_and_an_active_one_is_not_called_stopped(monkeypatch):
    def med(name, status):
        return {"name": name, "start_date": "2020-01-01", "end_date": "2024-05-15", "status": status}
    monkeypatch.setattr(ui, "_profile_data", {"clinical_timeline": {
        "medications": [med("Glipizide", "discontinued"), med("Metformin", "active")]}})
    titles = sorted(e["title"] for e in ui.app.test_client().get("/api/timeline").get_json())
    assert titles == ["Started Glipizide", "Started Metformin", "Stopped Glipizide"]
