"""Which result of a test counts as its newest, and what must never hide it.

An independent review found that the pages disagreed: the chart took the day's highest value, the lists the one
stored first, and a result with a misread day still to come passed for the newest. A finding about HbA1c hid a
critical hemoglobin, and an INR far above its goal was missing where the others were listed.
"""

import json
import shutil
import subprocess
from datetime import date, timedelta

import pytest

from src.analysis.flag_questions import CRITICAL, lab_flags, question_for_flag, question_for_gap
from src.analysis.missing_negatives import MissingNegativeDetector
from src.analysis.visit_prep import VisitPrepGenerator
from src.report.lab_charts import series
from src.report.one_axis import medicines_of
from src.standardization.record_categories import against, lab_result_text, mark_text, marked_critical
from src.ui import app as ui
from tests.test_whose_range import LISINOPRIL, STATIC, everything_said, printout, read_from_a_page

pytestmark = pytest.mark.usefixtures("on_december_30")

WARFARIN = {"name": "Warfarin", "dosage": "5mg", "start_date": "2025-06-01", "status": "active"}
EARLIER = (4.1, "2026-02-10"), (4.2, "2026-05-10"), (4.0, "2026-08-10")


def potassium(value, day="2026-12-01", mark="", **more):
    return {**read_from_a_page("Potassium", value, day, "mmol/L", mark), **more}


def titles(labs, known=(), medicines=()):
    return [flag["title"] for flag in lab_flags({"labs": labs, "medications": list(medicines)}, list(known))]


def visit_prep(labs, medicines=()):
    return [(row["name"], row["result"], row["flag"])
            for row in VisitPrepGenerator()._flagged_labs({"labs": labs, "medications": list(medicines)})]


def in_the_page(expression):
    """What the page's own scripts answer."""
    script = f"""
        const fs = require("fs"), vm = require("vm");
        const none = () => null, page = vm.createContext({{console, window: {{}}, addEventListener: none,
            document: {{addEventListener: none, getElementById: none, querySelector: none}}}});
        for (const name of ["js/lab_results.js", "app.js"]) vm.runInContext(fs.readFileSync({json.dumps(str(STATIC))} + "/" + name, "utf8"), page);
        console.log(JSON.stringify(vm.runInContext({json.dumps(expression)}, page)));"""
    return json.loads(subprocess.run(["node", "-e", script], capture_output=True, text=True, check=True).stdout)


needs_node = pytest.mark.skipif(not shutil.which("node"), reason="node runs the page's script")


# ── The newest result ─────────────────────────────────────

SAME_DAY = [([potassium(2.4, mark="LL"), potassium(4.2)], 2.4), ([potassium(4.2), potassium(7.5)], 7.5),
            ([potassium(4.2), potassium(2.4)], 2.4), ([potassium(7.5, mark="Normal"), potassium(4.2, mark="High")], 4.2),
            ([potassium(3.2, mark="L"), potassium(2.4, mark="LL")], 2.4), ([potassium(5.4, mark="A"), potassium(4.6, mark="Critical")], 4.6),
            ([potassium(4.6, mark="A"), potassium(5.4, mark="A")], 5.4)]


@pytest.mark.parametrize("backwards", [False, True])
@pytest.mark.parametrize("labs, counts", SAME_DAY)
def test_of_one_day_the_result_that_is_off_counts_on_every_page(labs, counts, backwards):
    labs = [potassium(value, day) for value, day in EARLIER] + (labs[::-1] if backwards else labs)
    said = everything_said(labs, LISINOPRIL)
    assert said["chart"]["cards"][0]["state"]["kind"] == "bad" and len(said["flags"]) == 1
    assert f"{counts:g} mmol/L" in json.dumps(said["before and now"]["medicines"][0]["question"])
    assert [row[1] for row in visit_prep(labs)] == [f"{counts:g} mmol/L"]
    assert [lab["value"] for lab in ui._get_latest_labs(labs)] == [counts]
    assert ui._get_lab_trends(labs)["Potassium"][-1]["value"] == counts


def test_a_result_dated_ahead_never_passes_for_the_newest():
    labs = [*(potassium(value, day) for value, day in EARLIER), potassium(7.5, mark="HH"), potassium(4.2, "2062-06-10")]
    assert titles(labs) == ["Potassium above the reference range"] and visit_prep(labs)[0][1] == "7.5 mmol/L"
    assert [lab["value"] for lab in ui._get_latest_labs(labs)] == [7.5]
    assert [point["value"] for point in ui._get_lab_trends(labs)["Potassium"]] == [4.1, 4.2, 4.0, 7.5]
    assert len(titles([potassium(7.5, "2062-06-10")])) == 1  # the only one there is, whatever its day


@needs_node
def test_the_labs_page_takes_the_same_one():
    rows = [labs[::way] for labs, _ in SAME_DAY for way in (1, -1)] + [[potassium(4.2, "2062-06-10"), potassium(7.5)], [potassium(4.2, "2062-06-10")]]
    latest = in_the_page(f"{json.dumps(rows)}.map(labs => App._groupLabsByName(labs)[0].latest.value)")
    assert latest == [counts for _, counts in SAME_DAY for _ in range(2)] + [7.5, 4.2]


def test_a_result_without_a_unit_is_read_like_the_others_on_every_page(monkeypatch, tmp_path):
    """The chart does so and says so. The lists said nothing, and the Labs page "Not flagged"."""
    labs = [*(potassium(value, day) for value, day in EARLIER), potassium(7.5, unit="", reference_low=None, reference_high=None)]
    assert series(labs)[0]["points"][-1][2]
    (flag,) = lab_flags({"labs": labs}, [])
    assert flag["title"] == "Potassium is above a typical range, not marked in your records"
    assert flag["evidence"] == ["Potassium: 7.5 on December 1, 2026, above the typical range (3.5 to 5 mmol/L)"]
    assert visit_prep(labs) == [("Potassium", "7.5", "above a typical range, not marked")]
    assert "Potassium: 7.5 on 2026-12-01 (above the typical range, 3.5 to 5 mmol/L)" in printout(labs, tmp_path)
    monkeypatch.setattr(ui, "_profile_data", {"clinical_timeline": {"labs": labs}})
    assert [lab["outside"] for lab in ui.app.test_client().get("/api/labs").get_json()] == ["", "", "", "Above typical range"]
    of_another_size = [*labs[:3], {**labs[3], "value": 43}]
    assert titles(of_another_size) == [] == visit_prep(of_another_size)


@pytest.mark.parametrize("older, newer", [
    ({"name": "eGFR", "value": 52, "unit": "mL/min/1.73m2", "loinc_code": "33914-3"},
     {"name": "eGFR", "value": 88, "unit": "mL/min/1.73m2", "loinc_code": "98979-8"}),
    ({"name": "Glucose", "value": 126, "unit": "mg/dL"}, {"name": "Glucose", "value": 5.1, "unit": "mmol/L"}),
    ({"name": "Glucose", "value": 190, "unit": "mg/dL"}, {"name": "Glucose, fasting", "value": 85, "unit": "mg/dL"}),
    ({"name": "Glucose, fasting", "value": 190, "unit": "mg/dL"}, {"name": "Glucose", "value": 85, "unit": "mg/dL"}),
])
def test_an_old_result_doesnt_pass_for_the_newest_when_code_unit_or_name_changed(older, newer):
    def saved(lab, day):
        return {**read_from_a_page(lab["name"], lab["value"], day, lab["unit"]), **lab}

    assert titles([saved(older, "2019-03-01")]) != []
    assert titles([saved(older, "2019-03-01"), saved(newer, "2026-12-01")]) == []
    assert titles([saved(older, "2026-12-01"), saved(newer, "2019-03-01")]) != []


def test_another_test_that_is_newer_hides_nothing():
    """Hemoglobin and hemoglobin A1c share a word, not a result."""
    labs = [read_from_a_page("Hemoglobin", 8.1, "2026-11-01", "g/dL"), read_from_a_page("Hemoglobin A1c", 5.2, "2026-12-01", "%")]
    assert titles(labs) == ["Hemoglobin is below a typical range, not marked in your records"]


# ── What the analysis wrote ───────────────────────────────

def finding(title, severity="moderate", description=""):
    return {"title": title, "category": "lab_threshold", "severity": severity, "description": description}


HEMOGLOBIN = read_from_a_page("Hemoglobin", 6.5, "2026-12-01", "g/dL", "LL")


@pytest.mark.parametrize("lab, known, listed", [
    (HEMOGLOBIN, finding("Hemoglobin A1c above goal", "high", "Hemoglobin A1c 8.2 %"), True),
    (HEMOGLOBIN, finding("Hemoglobin A1c at 6.5 %", "high"), True),                             # the same number by chance
    (HEMOGLOBIN, finding("Hemoglobin 6.5 g/dL, far below the range", "critical"), False),       # it gets the line itself, see below
    (potassium(7.5, mark="HH"), finding("Potassium slightly low in 2019", "low", "Potassium 3.3 mmol/L"), True),
    (potassium(7.5), finding("Potassium slightly low in 2019", "low", "Potassium 3.3 mmol/L"), True),
    (potassium(7.5), finding("Potassium at 7.5 mmol/L", "high"), False),
    (potassium(150, mark="H"), finding("Elevated potassium", "high", "Potassium 150 mmol/L above the range."), False),
    # A date, a time or a stage is no result
    (potassium(6.0, mark="H"), finding("Potassium above range", "moderate", "Potassium 5.6 mmol/L on 2026-06-06"), True),
    (potassium(3.0), finding("CKD stage 3, potassium 4.9", "high"), True),
    (potassium(3.0), finding("Potassium in CKD stage 3", "moderate", "Potassium 4.9 mmol/L"), True),
    (potassium(6.0, mark="H"), finding("Potassium rising over the last 6 months", "high"), True),
    (read_from_a_page("HbA1c", 7, "2026-12-01", "%", "H"), finding("HbA1c is 7 months old"), True),
    (read_from_a_page("Hemoglobin", 7, "2026-12-01", "g/dL", "L"),
     finding("Hemoglobin falling", "high", "Hemoglobin 10.2 g/dL, down from 13.1 within 7 months"), True),
    (read_from_a_page("eGFR", 28, "2026-12-01", "mL/min/1.73m2"), finding("eGFR declining", "moderate", "eGFR 58 on 2025-02-28"), True),
    (potassium(6.0, mark="H"), finding("Potassium is 6 now", "high"), False),
    (potassium(7.5), finding("Potassium dangerously high at 7.5", "high"), False),
    (read_from_a_page("INR", 6.8, "2026-12-01", ""), finding("INR far too high (6.8)", "high"), False),
    (potassium(6.0, mark="H"), {**finding("Potassium above range", "high"), "evidence": ["2026-12-01: 6.0 mmol/L"]}, False),
    (read_from_a_page("INR", 6.8, "2026-12-01", "", "H"), {**finding("INR above range", "high"), "evidence": ["December 1, 2026: 6.8"]}, False),
])
def test_a_finding_stands_for_a_result_only_when_it_names_that_very_result(lab, known, listed):
    assert bool(titles([lab], [known])) is listed


def test_a_finding_about_a1c_gets_no_question_about_hemoglobin():
    labs = [HEMOGLOBIN, read_from_a_page("Hemoglobin A1c", 8.2, "2026-12-01", "%", "H")]
    assert question_for_flag(finding("Hemoglobin A1c above goal"), {"labs": labs}).startswith("My Hemoglobin A1c result was 8.2 %")


@pytest.mark.parametrize("title", ["Elevated hs-CRP — inflammatory marker", "Elevated high-sensitivity CRP", "CRP (hs) above 3"])
def test_a_longer_name_of_the_same_test_is_the_same_test(title):
    """The record writes "CRP (hs)", the finding "hs-CRP"."""
    labs = [read_from_a_page("CRP (hs)", 3.8, "2026-12-01", "mg/L", "H")]
    assert question_for_flag(finding(title, description="hs-CRP 3.8 mg/L"), {"labs": labs}).startswith("My CRP (hs) result was 3.8 mg/L")
    assert titles(labs, [finding(title, description="hs-CRP 3.8 mg/L")]) == []
    glucose = [read_from_a_page("Glucose", 156, "2026-12-01", "mg/dL", "H")]
    assert titles(glucose, [finding("Fasting glucose at 156 mg/dL")]) == [] != titles(glucose, [finding("Urine glucose at 156 mg/dL")])


# ── An INR on warfarin ────────────────────────────────────

def inr(value, day="2026-12-01", mark="", **more):
    return {**read_from_a_page("INR", value, day, "", mark), **more}


@pytest.mark.parametrize("value, side", [(6.8, "above"), (1.0, "below")])
def test_an_inr_that_misses_its_goals_is_named_on_every_page(value, side, monkeypatch, tmp_path):
    labs, says = [inr(value)], f"{side} the usual goals with Warfarin"
    assert visit_prep(labs, [WARFARIN]) == [("INR", f"{value:g}", f"{side} the usual goals with Warfarin, not marked")]
    assert len(titles(labs, medicines=[WARFARIN])) == 1  # not a second time among the typical ranges
    text = printout(labs, tmp_path, [WARFARIN])
    assert f"INR: {value:g} on 2026-12-01 ({says})" in text and f"{side.capitalize()} usual goals" in text
    monkeypatch.setattr(ui, "_profile_data", {"clinical_timeline": {"labs": labs, "medications": [WARFARIN]}})
    client = ui.app.test_client()
    assert [lab["outside"] for lab in client.get("/api/labs").get_json()] == [f"{side.capitalize()} usual goals"]
    (row,) = client.get("/api/dashboard").get_json()["latest_labs"]
    assert (row["outside"], row["own_goal"]) == (f"{side.capitalize()} usual goals", True)


def test_an_inr_near_its_goal_is_no_alarm(monkeypatch):
    for value in (2.2, 2.6, 3.2):
        assert visit_prep([inr(value)], [WARFARIN]) == []
    assert visit_prep([inr(6.8)]) == [("INR", "6.8", "above a typical range, not marked")]  # nobody takes warfarin


def bar(lab):
    """What the dashboard draws for a result: the words beside it, and the color of its dot if there is one."""
    script = f"""
        const fs = require("fs"), vm = require("vm"), said = {{words: null, dot: null}};
        const row = {{append: () => row, attr: (key, value) => {{ const dot = /background:(.*)/.exec(value); if (dot) said.dot = dot[1]; return row; }},
                      text: value => {{ said.words = value; return row; }}}};
        const page = vm.createContext({{console, window: {{}}, d3: {{select: () => row}}, document: {{getElementById: () => ({{}})}}, lab: {json.dumps(lab)}}});
        for (const name of ["lab_results.js", "dashboard_charts.js"]) vm.runInContext(fs.readFileSync({json.dumps(str(STATIC / "js"))} + "/" + name, "utf8"), page);
        vm.runInContext("DashboardCharts._clear = () => 0; DashboardCharts.renderLabRangeBars('bars', [lab])", page);
        console.log(JSON.stringify([said.words, said.dot && said.dot.trim() === vm.runInContext("DashboardCharts.colors.inRange", page)]));"""
    return json.loads(subprocess.run(["node", "-e", script], capture_output=True, text=True, check=True).stdout)


@needs_node
@pytest.mark.parametrize("lab, words, green", [
    ({**inr(1.0), "own_goal": True, "outside": "Below usual goals"}, "1 (below usual goals)", None),
    ({**inr(2.6, mark="H"), "own_goal": True, "outside": ""}, "2.6 (HIGH)", None),
    (inr(1.0), "1", True),
    (read_from_a_page("Cortisol", 5.5, "2026-12-01", "ug/dL", "High", (6, 23)), "5.5 ug/dL (HIGH)", False),
    (potassium(7.5, mark="HH"), "7.5 mmol/L (CRITICAL HIGH)", False),
    (potassium(4.2, mark="N"), "4.2 mmol/L", True),
    (potassium(7.5), "7.5 mmol/L", False),
])
def test_the_dashboard_says_the_mark_and_judges_no_inr_by_the_wrong_range(lab, words, green):
    assert bar(lab) == [words, green]


# ── How a mark is read ────────────────────────────────────

@pytest.mark.parametrize("text, low, high, side", [
    ("<5", 0, None, "within"), ("<5", None, 10, "within"), ("<5", 0, 3, ""), ("<5", 6, None, "below"), ("<5", 4, None, ""),
    (">5", None, 3, "above"), (">5", 4, None, "within"), (">5", 6, None, ""), (">5", 0, None, "within"),
])
def test_a_result_with_a_sign_is_read_against_any_range(text, low, high, side):
    lab = {"name": "CRP", "value": None, "value_text": text, "unit": "mg/L", "reference_low": low, "reference_high": high}
    assert against(lab, low, high) == side
    lab_flags({"labs": [{**lab, "test_date": "2026-12-01"}]}, [])


@pytest.mark.parametrize("mark, critical", [
    *((mark, True) for mark in ("HH", "LL", "C", "Crit", "AA", "Critical", "Critical High", "Critically low", "Panic low", "panic",
                                "CH", "CL", "Crit High", "crit l", "Alert High", "Low alert", "↑↑", "HH*")),
    *((mark, False) for mark in ("", "H", "L", "A", "*", "High", "Abnormal", "Normal", "Not critical", "Non-critical", "None")),
])
def test_a_critical_mark_is_known_however_a_lab_writes_it(mark, critical):
    lab = potassium(2.4, mark=mark)
    assert marked_critical(lab) is critical
    if mark == "C":  # inside the range it may stand for "corrected"
        assert not marked_critical({**lab, "value": 4.6}) and marked_critical({"flag": "C"})
    assert [flag["severity_label"] == "Marked critical" for flag in lab_flags({"labs": [lab]}, [])] in ([critical], [])


@needs_node
def test_the_pages_dont_soften_a_critical_mark():
    """"HH" read "HIGH" on the Labs page, the dashboard, the timeline and in Visit Prep."""
    said = {"HH": ("Critical High", True), "critical low": ("Critical Low", True), "Critically low": ("Critically low", True),
            "C": ("Critical", True), "CL": ("Critical Low", True), "Crit H": ("Critical High", True), "Alert low": ("Critical Low", True),
            "H": ("High", False), "↓": ("Low", False), "Abnormal": ("Abnormal", False), "Not critical": ("Not critical", False),
            "H*": ("High (H*)", False), "!!": ("Abnormal (!!)", False), "N": ("", False), "constructor": ("constructor", False)}
    sent = [mark_text({"flag": mark}) for mark in said]  # /api/labs, the dashboard and the timeline send it in words
    assert in_the_page(f"{json.dumps(sent)}.map(mark => [App._normalizedFlagLabel(mark), LabResults.isCritical(mark)])") == [
        list(words) for words in said.values()]
    ui._profile_data = {"clinical_timeline": {"labs": [potassium(7.5, mark="CH"), potassium(4.6, "2026-08-10", "C")]}}
    page = ui.app.test_client()
    assert [lab["flag"] for lab in page.get("/api/labs").get_json()] == ["Critical High", "C"]
    assert sorted(event["flag"] for event in page.get("/api/timeline").get_json() if event["type"] == "lab") == ["C", "Critical High"]
    assert page.get("/api/dashboard").get_json()["latest_labs"][0]["flag"] == "Critical High"


def test_a_critical_result_never_reads_like_good_news(tmp_path):
    """8.0, 7.6 and 7.0, each marked critical, was a green "Closer to the range"."""
    labs = [potassium(value, day, "Critical High") for value, day in ((8.0, "2026-01-10"), (7.6, "2026-06-10"), (7.0, "2026-12-01"))]
    said = everything_said(labs, LISINOPRIL)
    card, (trend,), (row,) = said["chart"]["cards"][0], said["trends"]["trajectories"], said["before and now"]["medicines"]
    assert card["state"] == {"text": "Marked Critical High", "kind": "bad"}
    assert ("The records mark the newest result Critical High, and it's above the typical range (3.5 to 5 mmol/L)."
            in card["summary"]["lab"])
    assert "The records mark the newest result Critical High." in trend["about"] and trend["off"] == ", marked Critical High in the records"
    assert "The records mark it Critical High, and it's above the typical range" in row["tests"][0]["text"]
    assert row["question"].startswith("My Potassium was 7 mmol/L (Dec 1, 2026), marked Critical High in the records.")


def test_a_sign_that_is_off_and_marked_normal_says_both():
    labs = [*(potassium(value, day) for value, day in EARLIER), potassium(None, mark="Normal", value_text=">8.0")]
    assert "above the typical range (3.5 to 5 mmol/L), though the records mark it Normal." in series(labs)[0]["newer"]["says"]


def test_a_mark_without_a_direction_isnt_given_one_by_the_apps_own_range():
    (flag,) = lab_flags({"labs": [read_from_a_page("TSH", 4.2, "2026-12-01", "mIU/L", "*")]}, [])
    assert (flag["title"], flag["severity_label"]) == ("TSH marked Abnormal", "Marked in the records")
    assert flag["description"] == "4.2 mIU/L on December 1, 2026. Typical range: 0.4 to 4 mIU/L. The records mark it Abnormal."
    assert flag["question_for_doctor"].startswith("My TSH result was 4.2 mIU/L on December 1, 2026, marked Abnormal in the records.")
    (flag,) = lab_flags({"labs": [read_from_a_page("TSH", 4.2, "2026-12-01", "mIU/L", "*", (0.5, 3.5))]}, [])
    assert flag["title"] == "TSH above the reference range"  # the record's own range says which way


# ── What Visit Prep asks ──────────────────────────────────

def asked(labs, analysis=None, medicines=()):
    timeline = {"labs": labs, "medications": list(medicines)}
    return [row["question"] for row in VisitPrepGenerator()._questions_to_ask(analysis or {}, timeline)]


def test_a_critical_result_stands_first_among_the_questions():
    questions = asked([potassium(7.5, mark="HH")], {"questions_for_doctor": ["Is my diet all right?"]})
    assert questions[0].startswith("My Potassium result was 7.5 mmol/L on December 1, 2026") and len(questions) == 2


def test_results_that_are_off_leave_visit_prep_with_a_question():
    high = read_from_a_page("BUN", 22, "2026-12-01", "mg/dL", "H")
    assert asked([high]) == ["One of my lab results is marked or outside a usual range: BUN. Does it need a closer look, and what could be behind it?"]
    assert asked([high, potassium(5.4)]) == ["Some of my lab results are marked or outside a usual range: BUN and Potassium. "
                                             "Which of them need a closer look, and what could be behind them?"]
    assert asked([potassium(4.2)]) == []


def test_what_the_analysis_asks_about_isnt_asked_twice():
    high = read_from_a_page("BUN", 22, "2026-12-01", "mg/dL", "H")
    written = {**finding("BUN at 22 mg/dL", "high"), "question_for_doctor": "Am I drinking enough?"}
    assert asked([high], {"flags": [written]}) == ["Am I drinking enough?"]


# ── A critical result can't wait for the next visit ───────

def test_a_critical_result_says_to_call_today_wherever_it_stands(tmp_path):
    bun = read_from_a_page("BUN", 22, "2026-12-01", "mg/dL", "H")
    labs = [bun, potassium(4.0, "2025-12-01"), *(potassium(value, day) for value, day in EARLIER), potassium(7.5, mark="HH")]
    said = everything_said(labs, LISINOPRIL)
    assert [CRITICAL in flag["description"] for flag in said["flags"]] == [True, False]  # and stands first
    assert CRITICAL in said["chart"]["cards"][0]["summary"]["lab"] and CRITICAL in said["trends"]["trajectories"][0]["about"]
    assert CRITICAL in said["before and now"]["medicines"][0]["tests"][0]["text"]
    rows = {row["name"]: row for row in VisitPrepGenerator()._flagged_labs({"labs": labs})}
    assert (rows["Potassium"]["flag"], rows["Potassium"]["note"], rows["BUN"]["note"]) == ("Critical High", CRITICAL, "")
    text = printout(labs, tmp_path)
    assert "BUN: 22 mg/dL [High]" in text and text.index("Potassium: 7.5 mmol/L [Critical High]") < text.index(CRITICAL) < text.index("BUN: 22")


def test_the_word_file_of_visit_prep_says_it_too(tmp_path):
    from docx import Document

    def words(labs):
        sections = {"flagged_labs": VisitPrepGenerator()._flagged_labs({"labs": labs})}
        document = Document(str(VisitPrepGenerator().generate_docx(sections, tmp_path / "visit.docx")))
        return [cell.text for cell in document.tables[0].rows[1].cells][2], [p.text for p in document.paragraphs if CRITICAL in p.text]

    assert words([potassium(7.5, mark="HH"), HEMOGLOBIN]) == ("Critical High", [f"⚠ Potassium, Hemoglobin: {CRITICAL}"])
    assert words([potassium(5.4, mark="H")]) == ("High", [])


@needs_node
def test_the_page_of_visit_prep_says_it_once():
    page = """(() => { const made = []; tidyTable = formatDate = () => 0;
        document.createElement = () => { made.push({appendChild() {}}); return made[made.length - 1]; };
        App._vpLabs(%s);
        return made.map(el => el.textContent || "").filter(text => text.includes("call your doctor today")); })()"""
    rows = lambda labs: json.dumps(VisitPrepGenerator()._flagged_labs({"labs": labs}))
    assert in_the_page(page % rows([potassium(7.5, mark="HH"), HEMOGLOBIN])) == [f"⚠ Potassium, Hemoglobin: {CRITICAL}"]
    assert in_the_page(page % rows([potassium(5.4, mark="H")])) == []


def test_the_labs_page_says_it_under_the_newest_result_only():
    ui._profile_data = {"clinical_timeline": {"labs": [potassium(7.5, mark="HH"), potassium(8.0, "2026-08-10", "HH"), HEMOGLOBIN,
                                                       read_from_a_page("TSH", 2.1, "2026-12-01", "mIU/L"), read_from_a_page("TSH", 90, "2019-03-01", "mIU/L", "HH")]}}
    rows = ui.app.test_client().get("/api/labs").get_json()
    assert [bool(row["row_note"]) for row in rows] == [True, False, True, False, False] and rows[0]["row_note"] == CRITICAL


@needs_node
def test_the_labs_page_shows_that_line_without_opening_the_row():
    page = """(() => { const rows = [], node = () => { const el = {kids: [], style: {}, classList: {add() {}, toggle() {}}, setAttribute() {},
                 addEventListener() {}, appendChild(kid) { el.kids.push(kid); return kid; }}; return el; };
        document.createElement = node; formatDate = () => ""; App._populateLabDetail = App._buildSparkline = () => null;
        const words = el => (el.textContent || "") + el.kids.map(words).join(" "), labs = %s.map(App._normalizeLabRecord);
        App._appendGroupedLabRow({appendChild(row) { rows.push(row); }}, App._groupLabsByName(labs)[0], labs);
        return rows.filter(row => row.style.display !== "none").map(row => words(row).includes("call your doctor today")); })()"""
    assert in_the_page(page % json.dumps([{**potassium(7.5, mark="HH"), "row_note": CRITICAL}])) == [False, True]
    assert in_the_page(page % json.dumps([{**potassium(5.4, mark="H"), "row_note": ""}])) == [False]


@needs_node
@pytest.mark.parametrize("mark, name", [("HH", "critical-note"), ("", "visit-prep-warning")])
def test_that_line_has_a_color_of_its_own(mark, name):
    """A table colors its own cells, so on the cell itself the line stayed as white as everything around it."""
    page = """(() => { const made = [], node = tag => { const el = {tag, style: {}, classList: {add() {}, toggle() {}}, setAttribute() {},
                 addEventListener() {}, appendChild(kid) { return kid; }}; made.push(el); return el; };
        document.createElement = node; formatDate = () => ""; App._populateLabDetail = App._buildSparkline = () => null;
        const labs = %s.map(App._normalizeLabRecord);
        App._appendGroupedLabRow({appendChild() {}}, App._groupLabsByName(labs)[0], labs);
        return made.filter(el => (el.textContent || "").includes("below the row")).map(el => [el.tag, el.className]); })()"""
    assert in_the_page(page % json.dumps([{**potassium(7.5, mark=mark), "row_note": "Something below the row"}])) == [["div", name]]


@pytest.mark.parametrize("day, waits", [
    ("2026-12-30", False), ("2025-12-30", False), ("2025-12-29", True), ("2014-03-02", True), ("2014", True), ("2025", False),
    (None, False), ("2062-03-02", False),  # nobody knows when that was
])
def test_a_critical_result_of_years_ago_waits_for_the_visit(day, waits, tmp_path):
    """The newest lactate can be the one of a hospital stay in 2014. "Call your doctor today" under each of those
    buries the one that can't wait."""
    labs = [read_from_a_page("Lactate", 6.2, day, "mmol/L", "HH")]
    timeline = {"labs": labs}
    (flag,), (row,) = lab_flags(timeline, []), VisitPrepGenerator()._flagged_labs(timeline)
    assert (flag["severity"], flag["severity_label"]) == ("moderate" if waits else "critical", "Marked critical")
    ui._profile_data = {"clinical_timeline": timeline}
    page = ui.app.test_client()
    (shown,), board = page.get("/api/labs").get_json(), page.get("/api/dashboard").get_json()
    says = [CRITICAL in flag["description"], CRITICAL in row["note"], CRITICAL in shown["row_note"], "prompt attention" in board["narrative"]]
    assert says == [not waits] * 4 and board["flags_outside_range"] == waits
    assert flag["question_for_doctor"].startswith("My Lactate result was 6.2 mmol/L") and len(asked(labs)) == 1
    if day is None or len(day) == 10:
        assert (CRITICAL in printout(labs, tmp_path)) is not waits


def test_a_finding_that_names_a_critical_result_says_it_and_nothing_is_said_twice():
    written = finding("Critically low hemoglobin", "high", "Hemoglobin 6.5 g/dL.")
    ui._profile_data = {"clinical_timeline": {"labs": [HEMOGLOBIN]}, "analysis": {"flags": [written, finding("Low vitamin D", "high")]}}
    page = ui.app.test_client()
    shown = [flag for flag in page.get("/api/flags").get_json() if flag["category"] != "Monitoring Gap"]
    assert [(flag["title"], flag["severity"]) for flag in shown] == [("Critically low hemoglobin", "critical"), ("Low vitamin D", "high")]
    assert shown[0]["description"] == f"Hemoglobin 6.5 g/dL. {CRITICAL}" and written["description"] == "Hemoglobin 6.5 g/dL."
    assert page.get("/api/dashboard").get_json()["flags_by_severity"]["critical"] == 1
    questions = asked([HEMOGLOBIN], {"flags": [finding("Low vitamin D", "high"), written]})
    assert questions[0].startswith("My Hemoglobin result was 6.5 g/dL") and len(questions) == 2


def test_the_chart_and_the_trends_dont_say_it_of_years_ago_either():
    labs = [read_from_a_page("Lactate", value, day, "mmol/L", mark) for value, day, mark in (
        (1.1, "2014-01-02", ""), (1.4, "2014-02-02", ""), (6.2, "2014-03-02", "HH"))]
    (item,), said = series(labs), everything_said(labs)
    assert CRITICAL not in item["notes"] and CRITICAL not in json.dumps(said)
    assert "Critical High" in said["trends"]["trajectories"][0]["about"]


def test_what_cant_wait_stands_first(tmp_path):
    old = read_from_a_page("Lactate", 6.2, "2014-03-02", "mmol/L", "HH")
    labs = [read_from_a_page("BUN", 22, "2026-12-01", "mg/dL", "H"), old, potassium(7.5, mark="HH")]
    written = [finding("Diabetes risk", "critical"), finding("Low vitamin D", "high")]
    ui._profile_data = {"clinical_timeline": {"labs": labs}, "analysis": {"flags": written}}
    page = ui.app.test_client()
    names = [flag["title"].split()[0] for flag in page.get("/api/flags").get_json() if flag["category"] != "Monitoring Gap"]
    assert names == ["Potassium", "Diabetes", "Low", "Lactate", "BUN"]
    board = page.get("/api/dashboard").get_json()
    assert "Start with: Potassium" in board["narrative"] and board["flags_list"][0]["title"].startswith("Potassium")
    assert [row["name"] for row in VisitPrepGenerator()._flagged_labs({"labs": labs})] == ["Potassium", "BUN", "Lactate"]
    text = printout(labs, tmp_path)
    assert text.index("Potassium: 7.5") < text.index("Lactate: 6.2") < text.index("BUN: 22")
    assert written == ui._profile_data["analysis"]["flags"] and len(written) == 2  # nothing is added to what is saved


@needs_node
def test_the_flags_page_shows_it_in_red():
    """Red is for alerts, and this is one: it had the yellow of "Outside range"."""
    badges = in_the_page("escapeHtml = String, [['critical', 'Marked critical'], ['moderate', 'Outside range'], ['high']].map(is => severityBadge(...is))")
    assert badges == ['<span class="badge badge-critical">MARKED CRITICAL</span>', '<span class="badge badge-moderate">OUTSIDE RANGE</span>',
                      '<span class="badge badge-high">HIGH</span>']


# ── A day still to come compares with nothing ─────────────

@pytest.mark.parametrize("day, trend", [("2026-08-10", "↑"), ("2062-06-10", "—"), (None, "—")])
def test_nothing_changed_since_a_day_still_to_come_or_unknown(day, trend, tmp_path):
    """The printout called a result of 2062 "the earliest dated", and Visit Prep said it rose "since last time"."""
    labs = [potassium(7.5, mark="HH"), potassium(4.2, day)]
    assert [row["trend"] for row in VisitPrepGenerator()._flagged_labs({"labs": labs})] == [trend]
    assert ("the earliest dated result: 4.2 mmol/L" in printout(labs, tmp_path)) is (trend == "↑")


@needs_node
def test_the_labs_page_compares_with_no_day_still_to_come():
    newest, others = potassium(7.5), [potassium(4.2, day) for day in ("2026-08-10", "2062-06-10", None)]
    assert in_the_page(f"{json.dumps(others)}.map(prior => LabResults.comparable({json.dumps(newest)}, prior))") == [True, False, False]
    assert in_the_page(f"App._buildSparkline({json.dumps([newest, *others[1:]])}, {json.dumps(newest)})") is None


def test_a_test_dated_ahead_is_still_missing():
    """A misread year closed the gap for decades."""
    def missing(day):
        labs = [read_from_a_page("HbA1c", 6.1, day, "%")]
        diagnoses = [{"name": "Type 2 Diabetes Mellitus", "status": "active"}]
        return [gap["missing_test"] for gap in MissingNegativeDetector().analyze({"clinical_timeline": {"diagnoses": diagnoses, "labs": labs}})]

    assert "HbA1c" in missing("2062-06-10") and "HbA1c" not in missing("2026-12-01")


def test_no_result_from_before_is_said_with_its_day():
    said = everything_said([potassium(7.5)], LISINOPRIL)["before and now"]["medicines"][0]
    assert said["alone"] == ("Potassium 7.5 mmol/L (Dec 1, 2026), above the typical range. "
                             "The records hold no result from before Feb 1, 2026 to compare with.")


# ── What no page may leave out ────────────────────────────

NO_UNIT = {"unit": "", "reference_low": None, "reference_high": None}
BEFORE = [potassium(value, day) for value, day in EARLIER]


INRS = [inr(value, day) for value, day in ((2.6, "2026-02-10"), (2.7, "2026-05-10"), (2.5, "2026-08-10"))]


def taken_for_the_newest(labs, medicines=()):
    """The result each page takes for the newest: the chart, the trend card, the dashboard and the Labs page."""
    ui._profile_data = {"clinical_timeline": {"labs": labs, "medications": list(medicines)}}
    page = ui.app.test_client()
    (item,), rows = series(labs, 1, medicines_of(ui._profile_data["clinical_timeline"])), page.get("/api/labs").get_json()
    cards = [points[-1] for points in ui._get_lab_trends(labs, medicines).values()]  # none for a newest number without a unit
    found = [item["newer"]["result"] if item["newer"] else f"{item['points'][-1][1]:g}",
             *(card["newer"]["text"] if "newer" in card else f"{card['value']:g}" for card in cards), *map(lab_result_text, page.get("/api/dashboard").get_json()["latest_labs"])]
    if shutil.which("node"):
        found.append(lab_result_text(in_the_page(f"App._groupLabsByName({json.dumps(rows)}.map(App._normalizeLabRecord))[0].latest")))
    return {said.split()[0] for said in found}


@pytest.mark.parametrize("before, of_the_day, medicines, newest", [
    (BEFORE, [potassium(4.2), potassium(7.5, **NO_UNIT)], (), "7.5"),
    (BEFORE, [potassium(7.5, mark="HH"), potassium(4.2), potassium(7.5, **NO_UNIT)], (), "7.5"),
    (BEFORE, [potassium(5.2), potassium(7.5)], (), "7.5"),                                         # both outside: the farthest
    (BEFORE, [potassium(5.2), potassium(None, mark="HH", value_text=">8.0")], (), ">8.0"),
    (BEFORE, [potassium(6.7, mark="HH"), potassium(None, mark="HH", value_text=">8.0")], (), ">8.0"),
    (INRS, [inr(1.0), inr(2.5)], [WARFARIN], "1"),                                                 # its goals count, not the range
    (INRS, [inr(2.5, mark="H"), inr(6.8)], [WARFARIN], "6.8"),
    (INRS, [inr(2.6, mark="H"), inr(1.0, mark="N")], [WARFARIN], "1"),
])
def test_every_page_takes_the_same_result_of_a_day(before, of_the_day, medicines, newest):
    for labs in (of_the_day, of_the_day[::-1]):
        assert taken_for_the_newest(before + labs, medicines) == {newest}
        assert any(newest in flag["description"] + str(flag["evidence"]) for flag in lab_flags(
            {"labs": before + labs, "medications": list(medicines)}, []))


@pytest.mark.parametrize("day, what", [("2062-12-10", "dated December 10, 2062, which can't be right"), (None, "no date in the records")])
def test_a_critical_result_without_a_usable_day_is_named_on_every_page(day, what, tmp_path):
    """With its year misread, a potassium of 7.5 marked critical was on no page, and the chart said "Inside the range"."""
    labs = [*BEFORE, potassium(7.5, day, "HH")]
    assert taken_for_the_newest(labs) == {"4"}  # it is no newest result, and none may hide it
    (flag,) = lab_flags({"labs": labs}, [])
    said = everything_said(labs, LISINOPRIL)
    assert (flag["severity"], flag["severity_label"]) == ("critical", "Marked critical")
    assert flag["description"].startswith(f"7.5 mmol/L ({what}).") and CRITICAL in flag["description"]
    assert f"was 7.5 mmol/L ({what}), marked Critical High" in flag["question_for_doctor"] == asked(labs)[0]
    note = f"The records also hold 7.5 mmol/L ({what}), marked Critical High. {CRITICAL}"
    (card,), (trend,), (row,) = said["chart"]["cards"], said["trends"]["trajectories"], said["before and now"]["medicines"]
    assert note in card["summary"]["lab"] and card["state"] == {"text": "Also 7.5 mmol/L, date unclear", "kind": "bad"}
    assert note in trend["about"] and trend["off"] == ", also 7.5 mmol/L, date unclear" and note in row["alone"]
    ((name, result, mark),) = visit_prep(labs)
    assert (name, result) == ("Potassium", "7.5 mmol/L") and mark.startswith("Critical High")
    page = ui.app.test_client()
    assert [row["row_note"] for row in page.get("/api/labs").get_json()] == ["", "", "", note]
    assert page.get("/api/dashboard").get_json()["flags_by_severity"]["critical"] == 1
    text = printout(labs, tmp_path)
    assert "Potassium: 7.5 mmol/L [Critical High]" in text and CRITICAL in text


@pytest.mark.parametrize("value, mark, named", [(5.9, "H", True), (5.9, "", True), (4.2, "", False), (4.2, "N", False)])
def test_a_misread_day_hides_nothing_that_is_off(value, mark, named, tmp_path):
    labs = [*BEFORE, potassium(value, "2062-12-10", mark)]
    assert bool(lab_flags({"labs": labs}, [])) is named is bool(visit_prep(labs)) is ("2062-12-10, a date that can't be right" in printout(labs, tmp_path))
    assert ("5.9 mmol/L (dated December 10, 2062, which can't be right)" in json.dumps(everything_said(labs, LISINOPRIL))) is named


@pytest.mark.parametrize("before, newest", [(8.0, 5.9), (5.9, 4.2), (4.1, 4.2)])  # closer to the range, back inside, inside
def test_no_chart_looks_well_beside_a_critical_result_without_a_usable_day(before, newest):
    labs = [potassium(before, "2026-03-01"), potassium(before, "2026-06-01"), potassium(newest, "2026-08-10"),
            potassium(7.5, "2062-12-10", "HH")]
    (card,) = everything_said(labs, LISINOPRIL)["chart"]["cards"]
    assert card["state"] == {"text": "Also 7.5 mmol/L, date unclear", "kind": "bad"}


def test_a_misread_result_from_two_documents_is_named_once(tmp_path):
    """The lab's report and a letter about it, the year misread in both."""
    labs = [*BEFORE, potassium(7.5, "2062-12-10", "HH"), potassium(7.5, "2062-12-10")]
    assert len(titles(labs)) == len(visit_prep(labs)) == len(asked(labs)) == 1
    assert json.dumps(everything_said(labs, LISINOPRIL)["chart"]).count("which can't be right") == 1
    assert printout(labs, tmp_path).count("My Potassium result was 7.5 mmol/L") == 1
    assert len(titles([potassium(7.5, "2062-12-10", "HH"), potassium(7.5, "2062-12-10")])) == 1


def test_the_question_about_a_critical_inr_says_that_it_was_marked():
    assert asked([*INRS, inr(6.8, mark="HH")], medicines=[WARFARIN])[0] == (
        "My INR was 6.8 on December 1, 2026, marked Critical High in the records. Is that where it should be for me with Warfarin?")


def test_an_inr_with_a_misread_day_isnt_called_the_newest_result():
    (found,) = lab_flags({"labs": [*INRS, inr(2.6), inr(6.8, "2062-12-10")], "medications": [WARFARIN]}, [])
    assert found["title"] == "INR 6.8 with Warfarin" and "This result is above both." in found["description"]


def test_a_finding_asks_about_the_result_it_names():
    """Of two results with that value, about the one that can't wait."""
    labs = [potassium(5.3, mark="H"), potassium(7.5, "2062-12-10", "HH")]
    about = lambda value: question_for_flag(finding(f"Potassium at {value} mmol/L", "high"), {"labs": labs})
    assert about(5.3).startswith("My Potassium result was 5.3 mmol/L on December 1, 2026")
    assert about(7.5).startswith("My Potassium result was 7.5 mmol/L (dated December 10, 2062")
    labs = [potassium(7.5, mark="H"), potassium(7.5, None, "HH")]
    assert "marked Critical High in the records" in about(7.5)


def test_a_misread_result_under_another_name_has_its_question_too():
    labs = [*BEFORE, potassium(5.9, "2062-12-10", "H", name="Potassium, Serum")]
    assert asked(labs) == ["One of my lab results is marked or outside a usual range: Potassium, Serum. "
                           "Does it need a closer look, and what could be behind it?"]


@pytest.mark.parametrize("labs, says", [
    ([*BEFORE, potassium(7.5)], "Potassium 7.5 mmol/L (above a typical range, not marked)"),
    ([*BEFORE, potassium(7.5, mark="HH")], f"Potassium 7.5 mmol/L (Critical High). {CRITICAL}"),
    ([*BEFORE, potassium(7.5, "2062-12-10", "HH")], "Potassium 7.5 mmol/L (Critical High, its date can't be right)"),
    ([*INRS, inr(1.0, mark="N")], "INR 1 (below the usual goals with Warfarin, marked Normal)"),
    (BEFORE, "None of your most recent lab results are marked high or low in your records, or outside the range beside them."),
])
def test_the_chat_without_a_model_says_what_visit_prep_says(labs, says, monkeypatch):
    """Beside a potassium of 7.5 that nobody marked, "none are marked" read like an all-clear."""
    monkeypatch.setattr(ui, "_profile_data", {"clinical_timeline": {"labs": labs, "medications": [WARFARIN]}})
    assert says in ui._simple_chat_response("What do my lab results show?")
    told = "Flagged labs:" in ui._build_chat_profile_context(ui._profile_data)
    assert told is not says.startswith("None")


NOTHING_BESIDE = "came without a range to compare it with"


@pytest.mark.parametrize("older, newer, why", [
    (("WBC", 45, "K/uL"), {"name": "WBC", "value_text": "0-5", "unit": "/hpf"}, NOTHING_BESIDE),            # the newer one is about urine
    (("Glucose", 400, "mg/dL"), {"name": "Glucose", "value": 22.2, "unit": "mmol/L"}, NOTHING_BESIDE),
    (("Glucose", 400, "mg/dL"), {"name": "Glucose", "value": 5.1, "unit": "mmol/L", "reference_low": 3.9, "reference_high": 5.6}, "is in another unit"),
    (("Glucose", 400, "mg/dL"), {"name": "Glucose", "value": 5.1, "unit": "mmol/L", "flag": "Normal"}, "is in another unit"),
    (("Glucose", 400, "mg/dL"), {"name": "Glucose", "value": 92, "unit": "", "reference_low": 70, "reference_high": 99}, "can't be compared with it, because one of them has no unit"),
    (("Creatinine", 4.0, "mg/dL"), {"name": "Creatinine", "value": 360, "unit": "umol/L"}, NOTHING_BESIDE),
    (("Hemoglobin", 6.5, "g/dL"), {"name": "Plasma Hemoglobin", "value": 3, "unit": "mg/dL"}, NOTHING_BESIDE),
    (("Total Protein", 4.1, "g/dL"), {"name": "Protein", "value_text": "Negative", "unit": ""}, NOTHING_BESIDE),
    (("Glucose", 400, "mg/dL"), {"name": "Glucose, fasting", "value": 92, "unit": "mg/dL", "reference_low": 70, "reference_high": 99}, None),
    (("Glucose", 400, "mg/dL"), {"name": "Glucose, fasting", "value": 92, "unit": "mg/dL", "flag": "Normal"}, None),
    (("Glucose", 400, "mg/dL"), {"name": "Glucose, fasting", "value": 92, "unit": "mg/dL"}, NOTHING_BESIDE),
])
def test_a_newer_result_that_cant_be_judged_hides_nothing(older, newer, why, tmp_path):
    name, value, unit = older
    labs = [read_from_a_page(name, value, "2026-11-30", unit),
            {"flag": "", "test_date": "2026-12-01", "provenance": {"source_file": "lab.pdf"}, **newer}]
    flags = lab_flags({"labs": labs}, [])
    assert [flag["title"].startswith(name) for flag in flags] == ([True] if why else [])
    if why:
        says = f"The newest one, {lab_result_text(labs[1])} on December 1, 2026, {why}."
        assert says in json.dumps(flags) and says in printout(labs, tmp_path)


def test_an_inr_called_normal_is_below_its_goal_on_every_page(tmp_path):
    """"Normal" beside an INR of 1 is meant for people who take no warfarin."""
    labs = [*INRS, inr(1.0, mark="N")]
    assert visit_prep(labs, [WARFARIN]) == [("INR", "1", "below the usual goals with Warfarin, marked Normal")]
    ui._profile_data = {"clinical_timeline": {"labs": labs, "medications": [WARFARIN]}}
    page = ui.app.test_client()
    assert page.get("/api/labs").get_json()[-1]["outside"] == page.get("/api/dashboard").get_json()["latest_labs"][0]["outside"] == "Below usual goals"
    assert "INR: 1 on 2026-12-01 (below the usual goals with Warfarin, marked Normal)" in printout(labs, tmp_path, [WARFARIN])
    assert asked(labs, medicines=[WARFARIN]) == ["My INR was 1 on December 1, 2026. Is that where it should be for me with Warfarin?"]


@needs_node
def test_the_badge_of_that_inr_isnt_a_green_normal():
    page = """(() => { document.createElement = () => ({appendChild() {}});
        return [["Normal", "Below usual goals"], ["Normal", ""], ["", "Above typical range"], ["High (H*)", ""], ["Significantly Low", ""]]
            .map(([flag, outside]) => { const el = App._buildLabFlagBadge(flag, true, outside); return [el.textContent, el.className.split("-")[1]]; }); })()"""
    assert in_the_page(page) == [["Below usual goals", "moderate"], ["Normal", "active"], ["Above typical range", "moderate"],
                                 ["High (H*)", "high"], ["Significantly Low", "moderate"]]


# ── Asked once, and in true words ─────────────────────────

def test_visit_prep_asks_about_an_inr_by_its_goal():
    """"Marked or outside its range" was untrue for an INR of 2.2, which the usual goal allows."""
    labs = [*INRS, inr(2.2), read_from_a_page("BUN", 22, "2026-12-01", "mg/dL", "H")]
    assert asked(labs, medicines=[WARFARIN]) == [
        "My INR was 2.2 on December 1, 2026. Is that where it should be for me with Warfarin?",
        "One of my lab results is marked or outside a usual range: BUN. Does it need a closer look, and what could be behind it?"]


def test_what_a_finding_asks_about_a_test_isnt_asked_again():
    high = read_from_a_page("BUN", 40, "2026-12-01", "mg/dL", "H")
    written = {**finding("Elevated BUN"), "question_for_doctor": "Is my BUN a problem?"}
    assert asked([high], {"flags": [written]}) == ["Is my BUN a problem?"]
    of_another_day = {**finding("Low BUN in 2019"), "question_for_doctor": "Why was my BUN so low?"}
    assert len(asked([high], {"flags": [of_another_day]})) == 2


def test_no_question_stands_there_twice():
    """A finding without its value and the result itself lead to the same question."""
    (question,) = asked([potassium(7.5, mark="HH")], {"flags": [finding("High potassium", "critical")]})
    assert question.startswith("My Potassium result was 7.5 mmol/L on December 1, 2026, marked Critical High")


def test_a_critical_result_has_a_question_of_its_own_in_print(tmp_path):
    text = printout([potassium(7.5, mark="HH"), read_from_a_page("BUN", 40, "2026-12-01", "mg/dL", "H")], tmp_path)
    assert "My Potassium result was 7.5 mmol/L on December 1, 2026, marked Critical High in the records." in text
    assert "Which of the other results need a closer look" in text or "Does this result need a closer look" in text


# ── A test whose day was misread ──────────────────────────

@pytest.mark.parametrize("labs, says, asks", [
    ([("2062-06-10", 6.1)], "The records hold one dated June 10, 2062, which can't be right.", "the only result I find for HbA1c is dated June 10, 2062"),
    ([("2024-06-10", 6.1), ("2062-06-10", 6.1)], "HbA1c was last done 31 months ago.", "My last HbA1c was on June 10, 2024, and another one is dated"),
])
def test_an_overdue_test_doesnt_pass_for_one_never_done(labs, says, asks):
    diagnoses = [{"name": "Type 2 Diabetes Mellitus", "status": "active"}]
    timeline = {"diagnoses": diagnoses, "labs": [read_from_a_page("HbA1c", value, day, "%") for day, value in labs]}
    (gap,) = [gap for gap in MissingNegativeDetector().analyze({"clinical_timeline": timeline}) if gap["missing_test"] == "HbA1c"]
    assert says in gap["recommendation"] and "June 10, 2062, which can't be right" in gap["recommendation"]
    assert "No record of this test" not in gap["recommendation"]
    question = question_for_gap(gap)
    assert asks in question and "June 10, 2062, which can't be right" in question and "I don't see this test" not in question


def test_a_panel_with_a_misread_day_isnt_called_missing():
    labs = [read_from_a_page(name, value, "2062-06-10", "mg/dL") for name, value in (("LDL", 90), ("HDL", 50), ("Triglycerides", 120))]
    timeline = {"diagnoses": [{"name": "Hyperlipidemia", "status": "active"}], "labs": labs}
    gaps = {gap["missing_test"].lower(): gap for gap in MissingNegativeDetector().analyze({"clinical_timeline": timeline})}
    assert "June 10, 2062, which can't be right" in gaps["lipid panel"]["recommendation"]


# ── Your medicines, before and now ────────────────────────

METFORMIN = {"name": "Metformin", "dosage": "1000mg", "start_date": "2026-02-01", "status": "active"}


def test_a_critical_result_with_none_from_before_says_to_call_too():
    (row,) = everything_said([potassium(7.5, mark="HH")], LISINOPRIL)["before and now"]["medicines"]
    assert "Potassium 7.5 mmol/L (Dec 1, 2026), marked Critical High in the records" in row["alone"] and row["alone"].count(CRITICAL) == 1


def test_a_critical_creatinine_says_to_call_beside_the_medicine_it_decides_about():
    labs = [read_from_a_page("Creatinine", 4.0, "2026-12-01", "mg/dL", "HH")]
    (row,) = everything_said(labs, METFORMIN)["before and now"]["medicines"]
    assert "Creatinine: 4 mg/dL (Dec 1, 2026), marked Critical High in the records." in row["kidneys"] and CRITICAL in row["kidneys"]


def test_a_fine_egfr_doesnt_silence_a_creatinine_of_4():
    labs = [read_from_a_page("eGFR", 95, "2026-12-01", "mL/min/1.73m2"), read_from_a_page("Creatinine", 4.0, "2026-12-01", "mg/dL")]
    (row,) = everything_said(labs, METFORMIN)["before and now"]["medicines"]
    assert "eGFR: 95 mL/min/1.73m2 (Dec 1, 2026)." in row["kidneys"]
    assert "Creatinine: 4 mg/dL (Dec 1, 2026), above the typical range." in row["kidneys"]


@pytest.mark.parametrize("value, mark, day, says, asks", [
    (4.0, "HH", "2062-12-10", "Creatinine: 4 mg/dL (dated December 10, 2062, which can't be right), marked Critical High. " + CRITICAL,
     "My Creatinine was 4 mg/dL (dated December 10, 2062, which can't be right), marked Critical High. Is Metformin 1000mg still"),
    (0.9, "", None, "Creatinine: 0.9 mg/dL (no date in the records).", "My records hold no kidney value with a date to go by."),
])
def test_a_kidney_value_without_a_usable_day_isnt_missing(value, mark, day, says, asks):
    """"The records hold no eGFR or creatinine" was untrue then."""
    (row,) = everything_said([read_from_a_page("Creatinine", value, day, "mg/dL", mark)], METFORMIN)["before and now"]["medicines"]
    assert row["kidneys"] == f"Its dose depends on the kidneys. {says}" and row["question"].startswith(asks)


def test_what_can_be_said_once_isnt_said_twice_about_one_medicine():
    labs = [read_from_a_page("Creatinine", value, day, "mg/dL", mark) for value, day, mark in (
        (1.0, "2026-01-10", ""), (4.0, "2026-12-01", "HH"))]
    for medicine in (LISINOPRIL, METFORMIN):
        (row,) = everything_said(labs, medicine)["before and now"]["medicines"]
        assert json.dumps(row).count(CRITICAL) == 1


def test_a_critical_result_just_before_a_medicine_began_says_to_call_too():
    labs = [potassium(4.1, "2026-01-10"), potassium(7.5, "2026-12-01", "HH")]
    (row,) = everything_said(labs, {**LISINOPRIL, "start_date": "2026-12-01"})["before and now"]["medicines"]
    assert row["tests"][0]["text"] == ("7.5 mmol/L (Dec 1, 2026) before, marked Critical High in the records. "
                                       f"The records hold no result since then. {CRITICAL}")


def test_a_critical_inr_on_warfarin_is_called_critical_on_the_chart():
    labs = [*INRS, inr(6.8, mark="HH")]
    said = everything_said(labs, WARFARIN)
    says = f"The records mark the newest result Critical High. {CRITICAL}"
    assert says in said["chart"]["cards"][0]["summary"]["lab"] and says in said["trends"]["trajectories"][0]["about"]


@needs_node
def test_a_trend_toward_a_typical_range_says_whose_it_is():
    page = "[true, false].map(typical => Trajectories._inShort({trend: {direction: 'rising'}, newest: '4.9', off: '', warnings: [1], typical_range: typical}))"
    script = f"""const fs = require("fs"), vm = require("vm"), none = () => null;
        const page = vm.createContext({{console, window: {{}}, document: {{addEventListener: none, getElementById: none}}}});
        vm.runInContext(fs.readFileSync({json.dumps(str(STATIC / "js/trajectories.js"))}, "utf8"), page);
        console.log(JSON.stringify(vm.runInContext({json.dumps(page)}, page)));"""
    said = json.loads(subprocess.run(["node", "-e", script], capture_output=True, text=True, check=True).stdout)
    assert [text.split(", ")[-1] for text in said] == ["moving toward the end of the typical range", "moving toward the end of its range"]
