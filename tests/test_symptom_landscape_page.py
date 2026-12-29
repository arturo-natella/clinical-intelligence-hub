"""The page Symptom Landscape can be read without hitting a single dot.

Medicines taken since 2019 used to squeeze every symptom into the last strip on the
right, where month names and dots lay on top of each other. The page's own rules for
the time shown, the month names and the marks are run here in node.
"""

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

JS = Path(__file__).resolve().parents[1] / "src/ui/static/js"

# 8 pixels for each letter is about what the page's font needs at 14 pixels
SETUP = """
    const page = SymptomLandscape, wide = text => text.length * 8;
    const entry = (day, intensity = "mid") => ({episode_date: day, intensity});
    const load = (episodes, medications = []) => page._read({medications, by_body_system: {
        sleep: [{symptom_name: "Waking up", episodes}], other: [{symptom_name: "Thirst", episodes: []}]}});
    const day = time => localDateText(new Date(time));
    const span = range => { page._range = range; const s = page._span(); return [day(s.from), day(s.to)]; };
    const medicine = {name: "Metformin", start_date: "2019-04-01", status: "active"};
"""


def _run(code: str):
    if not shutil.which("node"):
        pytest.skip("node is not installed")
    script = (
        (JS / "dates.js").read_text(encoding="utf-8")
        + (JS / "symptom_landscape.js").read_text(encoding="utf-8")
        + 'function formatDate(d) { return parseLocalDate(d).toLocaleDateString("en-US",'
          '{year: "numeric", month: "short", day: "numeric"}); }'
        + SETUP + "(async () => {" + code + "})().then(a => console.log(JSON.stringify(a)));"
    )
    answer = subprocess.run(["node", "-e", script], capture_output=True, text=True,
                            env={**os.environ, "TZ": "America/New_York"})
    assert answer.returncode == 0, answer.stderr
    return json.loads(answer.stdout)


def test_the_time_shown_follows_the_symptoms_unless_medicines_are_asked_for():
    shown = _run("""
        load([entry("2025-08-05"), entry("2025-12-12"), entry(null)], [medicine]);
        return ["symptoms", "recent", "medicines"].map(span);
    """)
    assert shown == [["2025-08-01", "2026-01-01"], ["2025-09-12", "2026-01-01"], ["2019-04-01", "2026-01-01"]]


def test_three_months_before_the_31st_is_the_end_of_a_shorter_month():
    assert _run('load([entry("2025-01-01"), entry("2025-05-31")]); return span("recent");')[0] == "2025-02-28"


@pytest.mark.parametrize("first, last", [
    ("2025-12-02", "2025-12-12"), ("2025-08-05", "2025-12-12"), ("2024-11-20", "2025-12-12"),
    ("2019-04-01", "2025-12-12"), ("2019-12-28", "2025-12-12"), ("1994-01-10", "2025-12-12"),
])
def test_month_names_never_touch(first, last):
    for width in (110, 230, 300, 480, 760, 1100):
        labels = _run(f"""
            load([entry("{first}"), entry("{last}")]); page._range = "symptoms";
            return page._monthLabels(page._span(), {width}, wide);
        """)
        assert labels and any(c.isdigit() for c in labels[0]["text"]), "the first name says the year"
        ends = [label["at"] / 100 * width + label["width"] for label in labels]
        starts = [label["at"] / 100 * width for label in labels[1:]] + [width]
        assert all(end <= start for end, start in zip(ends, starts)) or len(labels) == 1, labels


def test_marks_never_touch_and_every_entry_is_in_one():
    for width in (110, 300, 900):
        marks = _run(f"""
            const points = Array.from({{length: 300}}, (_, i) => (i * i * 7) % 1000 / 10)
                .sort((a, b) => a - b).map((at, i) => ({{at, size: [10, 15, 21][i % 3]}}));
            return page._joinMarks(points, {width}).map(m => [m.at / 100 * {width}, m.size, m.points.length]);
        """)
        assert sum(count for _, _, count in marks) == 300
        for (a, size_a, _), (b, size_b, _) in zip(marks, marks[1:]):
            assert b - a >= (size_a + size_b) / 2


def test_a_row_says_how_many_entries_there_are_and_when_the_last_one_was():
    assert _run("""
        load([entry("2025-08-05"), entry("2025-12-01"), entry("2025-12-12")]);
        const says = range => { page._range = range; return page._countText(page._symptoms[0], page._span()); };
        return [says("symptoms"), says("recent"), page._countText(page._symptoms[1], page._span())];
    """) == ["3 entries, last on Dec 12, 2025", "2 of 3 entries shown, last on Dec 12, 2025", "No entries yet"]


def test_a_group_of_nearly_everything_is_described_instead_of_listed():
    few, most = _run("""
        const names = n => Array.from({length: n}, (_, i) => "Symptom " + i);
        return [page._togetherText(names(3), 10), page._togetherText(names(9), 10)];
    """)
    assert few == "Symptom 0, Symptom 1, Symptom 2"
    assert most == "9 of the 10 symptoms came up in this time, so no single group stands out."


def test_a_failed_load_is_said_and_can_be_tried_again():
    assert _run("""
        const said = [];
        globalThis.document = {getElementById: () => ({})};
        globalThis.fetch = async () => ({ok: false, status: 500});
        console.error = () => {};
        page._say = (_, text, button) => said.push([text, button || ""]);
        page.open();
        await new Promise(done => setTimeout(done, 20));
        return said[1];
    """) == ["Your symptoms could not be loaded.", "Try again"]


def test_red_stays_the_color_of_alerts_and_names_stay_text():
    code = (JS / "symptom_landscape.js").read_text(encoding="utf-8")
    assert "#dc2626" not in code
    assert "innerHTML =" not in code and "insertAdjacentHTML" not in code
