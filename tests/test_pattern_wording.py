"""
What a reader sees of a pattern alert: on the connection map, in the Word report, on the Flags page.

An alert shows the person's own lines, one question and its source. Nothing beside it rates how
serious or how likely an illness is, and the number that tells how surely a page was read is
called that. Every record here is invented, and nothing touches the network.
"""

import copy
import json
import re
import shutil
import subprocess

import pytest

import src.ui.app as app_module
from src.analysis import deep_insights
from src.analysis.crossdisc_merge import merge_connections
from src.analysis.diagnostic_engine import cross_specialty
from src.analysis.diagnostic_engine.cross_specialty import PATTERN_SOURCE, SYSTEMIC_DISEASE_TRIADS
from test_checked_sources import MAP_JS, PAGE, report_lines
from test_pattern_rules import lab, medicines, person, record

APP_JS = MAP_JS.parents[1] / "app.js"
# What app.js gives every page: where a record came from, and how surely it was read.
PAGE_WORDS = "const escapeHtml = String;\n" + re.search(
    r"^function provenanceText\(.*?(?=^const LAB_GLOSSARY)", APP_JS.read_text(), re.S | re.M).group(0)

RATINGS = ("severity", "confidence", "total_hits", "total_possible")
READ = {"source_file": "labs.pdf", "source_page": 2, "confidence": 0.98}
LOW_IRON = person(labs=[lab("Ferritin", 6, "Low", unit="ng/mL", provenance=READ)])
LINE = "Ferritin 6 ng/mL (low), October 1, 2026"
MS = "Multiple Sclerosis (MS)"
NEWER_MS = "Diagnosis of Multiple Sclerosis: 2024 Revisions of the McDonald Criteria (Lancet Neurol 2025)"


@pytest.fixture(autouse=True)
def no_local_model(monkeypatch):
    monkeypatch.setattr(cross_specialty, "call_local_text_model", lambda *args, **kwargs: None)


def low_iron() -> dict:
    return copy.deepcopy(LOW_IRON)


def multiple_sclerosis(**analysis) -> dict:
    return {**record("Textbook case: Multiple Sclerosis"), "analysis": analysis}


def found_for(profile) -> dict:
    """What the map and the report are given for a profile, by title."""
    found, _ = deep_insights.compute_deep_insight(profile, "cross_specialty")
    stored = profile.get("analysis", {}).get("cross_disciplinary", [])
    return {finding["title"]: finding for finding in merge_connections(stored, found["connections"])}


@pytest.fixture
def asked(monkeypatch):
    """The app's answer about an opened profile. The app takes it for the sample patient and saves nothing."""
    def asked(profile, path="/api/cross-disciplinary"):
        monkeypatch.setattr(app_module, "_demo_mode", True)
        monkeypatch.setattr(app_module, "_profile_data", profile)
        return app_module.app.test_client().get(path).get_json()

    return asked


def in_node(script):
    if not shutil.which("node"):
        pytest.skip("Node unavailable")
    result = subprocess.run(["node"], input=script, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def on_the_map(findings) -> dict:
    """The map's words before a press and for each finding, its two columns, its dots, and the colors that mean a severity."""
    return in_node(PAGE + PAGE_WORDS + MAP_JS.read_text() + f"""
let drawn;
function drawLinkMap(pane, map) {{ drawn = map; }}  // js/link_map.js, draws the dots and lines
const findings = {json.dumps(list(findings))};
CrossDiscGraph.render("map", findings);
const shown = {{
    "": page.textContent,
    columns: [drawn.leftTitle, drawn.rightTitle],
    dots: drawn.left.map((dot) => [dot.name, dot.color, dot.size]),
    "severity colors": Object.values(CrossDiscGraph._sevColor),
}};
for (const finding of findings) {{
    CrossDiscGraph._showDetail(finding);
    shown[finding.title] = find(page, "crossdisc-detail").textContent;
}}
process.stdout.write(JSON.stringify(shown));
""")


def on_the_flags_page(item) -> list:
    """The line of small print under a finding there, piece by piece."""
    html = in_node(PAGE_WORDS + f"process.stdout.write(JSON.stringify(findingMetadataHtml({json.dumps(item)})));")
    return re.findall(r">([^<]+)<", html)


def in_the_report(patient, title, tmp_path) -> list:
    """The report's lines about one finding."""
    found_for(patient)  # saved in the profile, as before every report
    report = report_lines(patient, tmp_path)
    start = next(number for number, line in enumerate(report) if line.endswith(f" {title}") and len(line) < len(title) + 4)
    return report[start:report.index("", start)]


# ── No rating ───────────────────────────────────────────────

def test_a_pattern_alert_reaches_the_reader_without_a_rating(asked):
    [alert] = asked(low_iron())

    assert alert["title"] == "Iron Deficiency" and alert["connection_type"] == "pattern_database"
    assert not set(RATINGS) & set(alert)
    assert alert["patient_data_points"] == [LINE]


def test_a_count_of_matches_is_not_turned_into_confidence(asked):
    """From the rule that counted a third of a list: 3 of 12 was shown as "25% confidence"."""
    counted = {
        "title": "Invented finding", "description": "Invented.", "specialties": [], "patient_data_points": [],
        "severity": "moderate", "total_hits": 3, "total_possible": 12,
    }

    [finding] = asked({"analysis": {"cross_disciplinary": [counted]}}, "/api/cross-disciplinary?stored=1")

    assert "confidence" not in finding


def test_how_surely_a_page_was_read_is_not_confidence_in_a_finding(asked):
    [alert] = asked(low_iron())

    assert alert["page_read_certainty"] == 0.98
    assert [(source["source_file"], source["source_page"]) for source in alert["provenance"]] == [("labs.pdf", 2)]


def test_a_flag_is_not_given_that_number_as_its_confidence_either(asked):
    patient = low_iron()
    patient["analysis"] = {"flags": [{
        "title": "Invented flag about ferritin", "description": "Invented.", "severity": "moderate",
        "category": "Lab Finding", "evidence": [],
    }]}

    flag = next(flag for flag in asked(patient, "/api/flags") if flag["title"] == "Invented flag about ferritin")

    assert "confidence" not in flag
    assert flag["page_read_certainty"] == 0.98


def test_a_finding_without_a_record_source_has_no_such_number(asked):
    [alert] = asked(person(labs=[lab("Ferritin", 6, "Low")]))

    assert "page_read_certainty" not in alert


# ── What the cloud analysis found too ───────────────────────

CLOUD = {
    "title": "Multiple Sclerosis", "description": "Found by the cloud analysis.", "severity": "high",
    "specialties": ["Neurology"], "patient_data_points": ["Invented data point"], "connection_type": "cloud_analysis",
}


def test_the_newer_edition_reaches_the_reader():
    assert found_for(multiple_sclerosis())[MS]["newer_edition"] == NEWER_MS


def test_a_finding_the_cloud_rated_keeps_its_rating_and_gains_the_persons_lines():
    [finding] = found_for(multiple_sclerosis(cross_disciplinary=[dict(CLOUD)])).values()

    assert finding["severity"] == "high"
    assert finding["also_matched_by"] == ["pattern_database"]
    assert finding["patient_data_points"][0] == "Invented data point" and len(finding["patient_data_points"]) > 1
    assert finding["diagnostic_source"] == SYSTEMIC_DISEASE_TRIADS[MS]["diagnostic_source"]
    assert finding["newer_edition"] == NEWER_MS


def test_a_newer_edition_stays_with_the_source_it_replaces():
    own = {**CLOUD, "diagnostic_source": "The cloud analysis's own source"}

    [finding] = found_for(multiple_sclerosis(cross_disciplinary=[own])).values()

    assert finding["diagnostic_source"] == "The cloud analysis's own source"
    assert not finding.get("newer_edition")


# ── The connection map ──────────────────────────────────────

def test_the_map_gives_a_pattern_alert_no_rating():
    shown = on_the_map(found_for(low_iron()).values())

    for rating in ("MODERATE", "HIGH", "confidence", "indicators"):
        assert rating not in shown["Iron Deficiency"]
    assert "Moderate" not in shown[""]
    assert shown[""].count("Not rated") == 2  # to filter by, and in the legend


def test_the_dot_of_a_pattern_alert_has_no_severity_color():
    shown = on_the_map([dict(CLOUD), *found_for(low_iron()).values()])

    colors = {name: color for name, color, _ in shown["dots"]}
    assert colors["Multiple Sclerosis"] in shown["severity colors"]
    assert colors["Iron Deficiency"] not in shown["severity colors"]


def test_a_finding_the_cloud_rated_still_shows_its_rating():
    shown = on_the_map([dict(CLOUD), *found_for(low_iron()).values()])

    assert "HIGH" in shown["Multiple Sclerosis"]
    assert "High\nNot rated\nAll specialties" in shown[""]
    assert "Severity\nHigh\nNot rated" in shown[""]


def test_the_map_shows_the_persons_own_lines_under_because_of():
    details = on_the_map(found_for(low_iron()).values())["Iron Deficiency"]

    assert f"Because of\n{LINE}\nWhy this might matter" in details
    assert "What we found in your records" not in details


def test_one_specialty_is_not_called_specialties():
    review = found_for(person(medications=medicines("Aa", "Bb", "Cc", "Dd", "Ee")))

    details = on_the_map(review.values())["Medicine review"]

    assert details.startswith("Medicine review\n1 specialty\n")
    assert "\nBecause of\nMedicines you take now (5): Aa, Bb, Cc, Dd, Ee\n" in details


def test_the_map_names_the_source_and_a_newer_edition():
    details = on_the_map(found_for(multiple_sclerosis()).values())[MS]

    assert f"Based on: {PATTERN_SOURCE}" in details
    assert f"Source: {SYSTEMIC_DISEASE_TRIADS[MS]['diagnostic_source']}" in details
    assert f"Newer edition, not yet compared: {NEWER_MS}" in details
    assert "Diagnostic criteria" not in details


def test_the_map_names_no_newer_edition_where_none_is_known():
    assert "Newer edition" not in on_the_map(found_for(low_iron()).values())["Iron Deficiency"]


def test_the_map_says_how_surely_the_page_was_read(asked):
    details = on_the_map(asked(low_iron()))["Iron Deficiency"]

    assert "Record source: labs.pdf, p.2\nPage read with 98% certainty" in details
    assert "confidence" not in details


# ── Who to ask, and about what ──────────────────────────────
# The map is a conversation starter. It says who it may help to talk to, about what, and what in the
# records brings it up. Nothing on it reads as a diagnosis, or as one thing causing another.

STARTER = "A conversation starter for your doctor, not a diagnosis."


def test_the_map_says_what_a_line_means():
    shown = on_the_map(found_for(low_iron()).values())

    assert shown["columns"] == ["What to ask about", "Who to ask"]
    assert "Each line shows who it may help to talk to, and about what." in shown[""]
    assert "That is a reason to ask, not a diagnosis." in shown[""]
    assert "1 topic\n4 specialties\n1 visit question\n" in shown[""]


def test_one_specialty_on_the_whole_map_is_not_called_specialties():
    review = found_for(person(medications=medicines("Aa", "Bb", "Cc", "Dd", "Ee")))

    assert "1 topic\n1 specialty\n" in on_the_map(review.values())[""]


def test_a_finding_opens_with_what_it_is_and_is_not():
    details = on_the_map(found_for(low_iron()).values())["Iron Deficiency"]

    assert details.startswith(f"Iron Deficiency\n4 specialties\n{STARTER}\nBecause of\n{LINE}\n")


def test_a_finding_ends_by_leaving_the_meaning_to_the_doctor():
    details = on_the_map(found_for(low_iron()).values())["Iron Deficiency"]

    assert details.endswith(
        "These things line up in your records. Whether one has to do with the other, and whether it "
        "changes testing, monitoring, or treatment, is for your doctor to decide."
    )
    assert "pattern worth exploring" not in details


def test_the_map_names_who_to_ask():
    details = on_the_map(found_for(low_iron()).values())["Iron Deficiency"]

    assert "\nWho to ask\nIt may help to talk about this with:\n" in details
    assert "The connection" not in details and "do not always communicate" not in details


def test_one_specialty_is_named_the_same_way():
    review = found_for(person(medications=medicines("Aa", "Bb", "Cc", "Dd", "Ee")))

    details = on_the_map(review.values())["Medicine review"]

    assert "\nWho to ask\nIt may help to talk about this with:\nClinical Pharmacology\n" in details
    assert "broader implications" not in details


def test_a_finding_of_the_cloud_analysis_is_framed_the_same_way():
    details = on_the_map([CLOUD])[CLOUD["title"]]

    assert f"\n{STARTER}\n" in details
    assert "\nWho to ask\nIt may help to talk about this with:\n" in details


def test_no_description_speaks_as_if_the_reader_had_the_illness():
    """A description tells about an illness. "Your gut can't absorb" or "they point to" reads as a verdict."""
    about_the_reader = re.compile(r"\byou(r)?\b|\bpoints? to\b", re.I)
    advice = {"Medicine review"}  # "Ask your doctor or pharmacist", "on your own"

    spoken = {name: entry["description"] for name, entry in SYSTEMIC_DISEASE_TRIADS.items()
              if name not in advice and about_the_reader.search(entry["description"])}

    assert spoken == {}


# ── The Flags page ──────────────────────────────────────────

def test_the_flags_page_says_how_surely_the_page_was_read():
    one_page = {"page_read_certainty": 0.98, "provenance": [READ]}
    two_pages = {"page_read_certainty": 0.905, "provenance": [READ, {"source_file": "scan.pdf", "source_page": 1}]}

    assert on_the_flags_page(one_page) == ["Page read with 98% certainty", "Source: labs.pdf, p.2"]
    assert on_the_flags_page(two_pages) == [
        "Pages read with 91% certainty on average", "Source: labs.pdf, p.2; scan.pdf, p.1",
    ]


def test_a_community_report_keeps_its_own_label_there():
    assert on_the_flags_page({"confidence_label": "Unverified community signal"}) == ["Unverified community signal"]


# ── The Word report ─────────────────────────────────────────

def test_the_report_prints_the_persons_lines_and_the_source(tmp_path):
    lines = in_the_report(low_iron(), "Iron Deficiency", tmp_path)

    assert lines[:2] == ["• Iron Deficiency", "Identified by: Pattern database"]
    assert f"Because of: {LINE}" in lines
    assert f"Based on: {PATTERN_SOURCE}" in lines
    assert f"Source: {SYSTEMIC_DISEASE_TRIADS['Iron Deficiency']['diagnostic_source']}" in lines
    assert lines[-1] == (
        "→ Ask your doctor: My ferritin is low, which means too little iron. Has the cause been looked for?"
    )


def test_the_report_gives_a_pattern_alert_no_rating_and_no_count(tmp_path):
    lines = in_the_report(low_iron(), "Iron Deficiency", tmp_path)

    for gone in ("Diagnostic criteria", "Match strength", "Lab findings involved", "confidence", "🟡"):
        assert not [line for line in lines if gone in line]


def test_the_report_names_a_newer_edition(tmp_path):
    lines = in_the_report(multiple_sclerosis(), MS, tmp_path)

    assert f"Newer edition, not yet compared: {NEWER_MS}" in lines
    assert lines.index(f"Newer edition, not yet compared: {NEWER_MS}") == 1 + lines.index(
        f"Source: {SYSTEMIC_DISEASE_TRIADS[MS]['diagnostic_source']}"
    )


def test_several_lines_are_printed_one_after_the_other(tmp_path):
    patient = multiple_sclerosis()
    because = found_for(patient)[MS]["patient_data_points"]
    assert len(because) > 1

    assert "Because of: " + "; ".join(because) in in_the_report(patient, MS, tmp_path)


def test_the_report_says_who_to_ask(tmp_path):
    finding = in_the_report(low_iron(), "Iron Deficiency", tmp_path)

    assert [line for line in finding if line.startswith("Who to ask: ")]
    assert not [line for line in finding if line.startswith("Specialties: ")]


def test_the_reports_section_says_it_is_no_diagnosis(tmp_path):
    patient = low_iron()
    found_for(patient)

    report = report_lines(patient, tmp_path)
    opening = report[report.index("8. Cross-Disciplinary Insights") + 1]

    assert opening.endswith(
        "Nothing in this section is a diagnosis. Each entry lists things in your records that line up "
        "with a topic, and a question to start a conversation with your doctor."
    )


def test_the_report_calls_no_source_diagnostic_criteria(tmp_path, monkeypatch):
    """Most of the sources are guidelines, reviews or criteria for studies. The sample patient has both kinds
    of finding: three from the cloud analysis, which rated them, and two from the pattern table."""
    patient = app_module._build_demo_profile()
    found_for(patient)

    report = report_lines(patient, tmp_path)
    section = report[report.index("8. Cross-Disciplinary Insights"):report.index("8b. Deep Clinical Insight Maps")]

    assert not [line for line in section if "Diagnostic criteria" in line]
    assert len([line for line in section if line.startswith("Source: ")]) == 5
    assert [line for line in section if line and line[0] in "🔴🟠🟡🟢•"] == [
        "🟠 Diabetes-Cardiovascular-Renal axis", "🟡 Metabolic syndrome cluster",
        "🟡 Microvascular damage correlation", "• Vitamin B12 Deficiency", "• Medicine review",
    ]
