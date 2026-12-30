"""The symptom tracker's chart: the page puts everything on the same place as the printout.

The page's own rules (src/ui/static/js/one_axis.js) are run here in node on the data the
server sends, and compared with src/report/one_axis.py, which draws the printed cards.
"""

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from src.report import one_axis
from src.ui import app as ui

STATIC = Path(__file__).resolve().parents[1] / "src/ui/static"


@pytest.fixture(scope="module")
def data():
    sample = ui._sample_to_open()
    return one_axis.sheet(sample["clinical_timeline"], readings=one_axis.readings_of(sample))


def _run(data, code):
    if not shutil.which("node"):
        pytest.skip("node is not installed")
    script = ((STATIC / "js" / "one_axis.js").read_text(encoding="utf-8")
              + 'const data = JSON.parse(require("fs").readFileSync(0, "utf8")), cards = words => OneAxis.matching(data,'
              + ' words.split(" ")).map(card => card.name);'
              + "console.log(JSON.stringify((() => {" + code + "})()));")
    answer = subprocess.run(["node", "-e", script], input=json.dumps(data), capture_output=True, text=True, timeout=30)
    assert answer.returncode == 0, answer.stderr[-800:]
    return json.loads(answer.stdout)


def test_page_and_printout_agree_on_places_and_rows(data):
    page = _run(data, """return data.cards.map(card => {
        const rows = OneAxis.rowsOf(data, card), names = list => list.map(row => [row.name, row.entries.length]);
        return {places: card.points.map(point => Math.round(100 * OneAxis.place(card, point.date)) / 100),
                medicines: rows.medicines.map(row => [row.name, names(row.felt)]), loose: names(rows.loose)}; });""")
    names = lambda rows: [[row["name"], len(row["entries"])] for row in rows]
    for card, drawn in zip(data["cards"], page, strict=True):
        medicines, loose = one_axis.rows_of(data, card)
        assert drawn["places"] == pytest.approx([one_axis.place(card, point["date"]) for point in card["points"]], abs=0.011)
        assert drawn["medicines"] == [[row["name"], names(felt)] for row, felt in medicines] and drawn["loose"] == names(loose)


def test_a_card_can_be_found_by_everything_that_stands_on_it(data):
    everything = [card["name"] for card in data["cards"]]
    found = _run(data, 'return ["", "a1c", "atorvastatin", "shaky", "omeprazole", "fatigue", "zebra"].map(cards);')
    assert found[0] == everything and found[1] == ["HbA1c"]
    assert "LDL Cholesterol" in found[2] and "HbA1c" not in found[2]  # the tests it acts on
    assert found[3] == ["HbA1c", "Fasting Glucose"]                   # linked to insulin
    assert found[4] == everything and "HbA1c" in found[5]             # acts on none of them; linked to nothing
    assert found[6] == []


def test_a_day_can_be_read_in_words(data):
    said = _run(data, """
        const card = data.cards[0], days = OneAxis.days(card, OneAxis.rowsOf(data, card), data.events);
        const last = days[OneAxis.nearest(days, OneAxis.place(card, card.points[card.points.length - 1].date))];
        return [days.length, days.every((day, i) => !i || days[i - 1].date < day.date), last.said.Result];""")
    assert said[0] > 20 and said[1] is True and said[2] == ["HbA1c 8.2 %, outside the range"]


def test_a_label_without_room_never_makes_the_page_wider(data):
    """It is hidden, but it still takes up its place: beyond the edge, the whole page could be moved sideways."""
    nodes = _run(data, """
        const nodes = [90, 92, 95, 97].map(at => ({offsetWidth: 60, dataset: {at}, style: {left: at + "%"}}));
        OneAxis.pack(nodes, 100, 25, 0, 3);
        return nodes.map(node => [node.style.visibility, parseFloat(node.style.left) + 60, node.style.left.endsWith("px")]);""")
    assert [seen for seen, _, _ in nodes] == ["", "", "", "hidden"]
    assert all(right <= 100 and placed for _, right, placed in nodes)


def test_the_sample_shows_all_three_meeting(data):
    """What was missing before: only medicines could be seen, because no symptom was linked to one."""
    card = data["cards"][0]
    medicines, loose = one_axis.rows_of(data, card)
    assert card["name"] == "HbA1c" and len(card["points"]) == 5
    assert {row["name"]: [felt["name"] for felt in linked] for row, linked in medicines} == {
        "Insulin Glargine": ["Shaky before meals"], "Metformin": ["Nausea", "Diarrhea"], "Prednisone": []}
    assert len(loose) >= 5 and any(point["away"] and point["around"]["question"] for point in card["points"])


def test_the_route_answers_for_every_time_range(monkeypatch):
    client = ui.app.test_client()
    monkeypatch.setattr(ui, "_profile_data", None)
    assert client.get("/api/one-axis").get_json()["cards"] == []
    monkeypatch.setattr(ui, "_profile_data", ui._sample_to_open())
    first = client.get("/api/one-axis").get_json()
    assert first["years"] == 2 and len(first["cards"]) == 9
    assert {years: client.get(f"/api/one-axis?years={years}").get_json()["years"] for years in (1, 2, 5, 0)} == {1: 1, 2: 2, 5: 5, 0: 0}
    assert client.get("/api/one-axis?years=77").get_json()["years"] == 2


def test_the_chart_is_a_tab_of_the_symptom_tracker_and_labs_lead_there():
    page = (STATIC / "index.html").read_text(encoding="utf-8")
    tracker = page[page.index('id="view-symptoms"'):page.index('id="view-', page.index('id="view-symptoms"') + 10)]
    assert 'id="one-axis-chart"' in tracker and "With Labs and Medicines" in tracker
    assert len(re.findall(r"openTab\('together'\)", page)) == 2  # from the Labs page and from the dashboard
