"""Whose reference range is stored with a lab result: the record's, or this app's own.

"record" is set only where a new reading brings a range, "app" wherever the
app's table fills one. What was saved before either was written down stays
unknown. All records are synthetic.
"""

import json
from copy import deepcopy
from datetime import date

import pytest

import src.ui.app as ui
from src.extraction.text_extractor import TextExtractor
from src.models import LabResult, PatientProfile, Provenance
from src.standardization.loinc import (
    CODES_VERSION, LOINCDatabase, code_uncoded_labs, repair_saved_lab_codes,
)
from src.ui.pipeline import Pipeline

SOURCE = "reference_range_source"


def _lab(low=None, high=None, source=None, **fields):
    return LabResult(**{"name": "Potassium", "value": 4.1, "unit": "mmol/L", "test_date": "2000-01-02",
                        "reference_low": low, "reference_high": high, SOURCE: source,
                        "provenance": Provenance(source_file="synthetic.pdf"), **fields})


def _run(tmp_path, *readings, saved=()):
    """The labs on file after each reading passes the pipeline's gate."""
    pipeline = Pipeline(tmp_path, "synthetic-test-passphrase")
    pipeline._profile = PatientProfile()
    pipeline._profile.clinical_timeline.labs = list(saved)
    for labs in readings:
        pipeline._append_extraction_results({"labs": labs})
    return pipeline._profile.clinical_timeline.labs


def _range(lab):
    return lab.reference_low, lab.reference_high, lab.reference_range_source


# ── A new reading ─────────────────────────────────────────

@pytest.mark.parametrize("low, high", [(3.4, 5.3), (3.5, 5.0), (None, 5.3), (0, 5.3)])
def test_a_range_that_arrives_with_a_result_is_the_records(tmp_path, low, high):
    # (3.5, 5.0) is the app's own range too: the record still printed it.
    (lab,) = _run(tmp_path, [_lab(low, high)])
    assert _range(lab) == (low, high, "record")


def test_a_range_the_table_fills_is_the_apps(tmp_path):
    (lab,) = _run(tmp_path, [_lab()])
    assert _range(lab) == (3.5, 5.0, "app")


def test_a_result_without_any_range_names_no_source(tmp_path):
    (lab,) = _run(tmp_path, [_lab(name="Synthetic marker", unit="ng/mL")])
    assert _range(lab) == (None, None, None)


def test_the_source_survives_every_later_reading(tmp_path):
    labs = _run(tmp_path, [_lab(3.4, 5.3)], [_lab(test_date="2000-02-03")], [_lab(test_date="2000-03-04")])
    assert [lab.reference_range_source for lab in labs] == ["record", "app", "app"]


def test_a_result_that_passes_the_gate_twice_keeps_the_apps_mark(tmp_path):
    # The first pass filled the range in; the second must not take it for the record's.
    again = _lab()
    assert _range(_run(tmp_path, [again], [again])[0]) == (3.5, 5.0, "app")
    assert _range(_run(tmp_path, [again])[0]) == (3.5, 5.0, "app")


def test_a_fhir_range_is_the_records(tmp_path):
    from src.extraction.fhir_parser import FHIRParser

    def observation(value, **fields):
        return {"resource": {"resourceType": "Observation", "effectiveDateTime": "2000-01-02",
                             "code": {"text": "Potassium", "coding": [
                                 {"system": "http://loinc.org", "code": "2823-3", "display": "Potassium"}]},
                             "valueQuantity": {"value": value, "unit": "mmol/L"}, **fields}}

    bundle = tmp_path / "synthetic.json"
    bundle.write_text(json.dumps({"resourceType": "Bundle", "entry": [
        observation(4.1, referenceRange=[{"low": {"value": 3.5}, "high": {"value": 5.0}}]), observation(4.4)]}))
    labs = _run(tmp_path, FHIRParser("synthetic.json").parse_bundle(bundle)["labs"])
    assert [_range(lab) for lab in labs] == [(3.5, 5.0, "record"), (3.5, 5.0, "app")]


@pytest.mark.parametrize("unit", ["/lpf", None])
def test_a_finding_of_none_stays_a_result_beside_its_printed_range(tmp_path, unit):
    # Read as a page is: the entries are folded once before anything says whose range it is.
    results = TextExtractor._empty_result()
    TextExtractor.__new__(TextExtractor)._merge_results(results, {"labs": [
        {"name": "Crystals", "value": value, "value_text": text, "unit": unit, "test_date": "2000-01-02",
         "reference_low": 0, "reference_high": 1} for value, text in ((None, "None"), (3, None))]},
        "synthetic.pdf", 1, "Crystals None 0-1. Crystals 3 0-1.")
    labs = _run(tmp_path, results["labs"])
    assert [(lab.value, lab.value_text, _range(lab)) for lab in labs] == [
        (None, "None", (0, 1, "record")), (3, None, (0, 1, "record"))]


# ── A second copy of one result ───────────────────────────

@pytest.mark.parametrize("saved, printed, kept", [
    ((3.5, 5.0, "app"), (3.4, 5.3), (3.4, 5.3, "record")),
    ((3.5, 5.0, "app"), (3.5, 5.0), (3.5, 5.0, "record")),
    ((3.0, 6.0, "app"), (3.4, 5.3), (3.4, 5.3, "record")),     # filled from an older table
    ((3.5, 5.0, None), (3.4, 5.3), (3.4, 5.3, "record")),
    ((3.5, 5.0, None), (3.5, 5.0), (3.5, 5.0, "record")),      # now it is known
    ((3.4, 5.3, None), (3.4, 5.3), (3.4, 5.3, "record")),
    ((3.4, 5.3, None), (3.2, 5.5), (3.4, 5.3, None)),          # two ranges, neither the app's
    ((3.5, 5.0, "record"), (3.4, 5.3), (3.5, 5.0, "record")),  # the first record's range stays
    ((3.5, 5.0, None), (None, None), (3.5, 5.0, None)),        # nothing printed says nothing
    ((3.5, 5.0, "record"), (None, None), (3.5, 5.0, "record")),
])
def test_a_second_copy_settles_whose_range_it_is(tmp_path, saved, printed, kept):
    (lab,) = _run(tmp_path, [_lab(*printed)], saved=[_lab(*saved)])
    assert _range(lab) == kept


# ── Records saved before the source was written down ──────

def _profile(version=CODES_VERSION, **lab):
    return {"lab_codes_version": version, "clinical_timeline": {"labs": [
        {"name": "Potassium", "value": 4.1, "unit": "mmol/L", "test_date": "2000-01-02", **lab}]}}


@pytest.mark.parametrize("low, high", [(3.5, 5.0), (3.4, 5.3)])
@pytest.mark.parametrize("version", [None, CODES_VERSION])
def test_opening_older_records_guesses_no_source(monkeypatch, tmp_path, low, high, version):
    monkeypatch.setattr(ui, "DATA_DIR", tmp_path)
    opened = ui._prepare_loaded_profile(_profile(version, reference_low=low, reference_high=high))
    (lab,) = opened["clinical_timeline"]["labs"]
    assert (lab["reference_low"], lab["reference_high"]) == (low, high)
    assert SOURCE not in lab


@pytest.mark.parametrize("version", [None, CODES_VERSION])
def test_a_range_filled_in_on_opening_is_the_apps(monkeypatch, tmp_path, version):
    monkeypatch.setattr(ui, "DATA_DIR", tmp_path)
    (lab,) = ui._prepare_loaded_profile(_profile(version))["clinical_timeline"]["labs"]
    assert (lab["reference_low"], lab["reference_high"], lab[SOURCE]) == (3.5, 5.0, "app")


def _repaired(source=None, **lab):
    profile = _profile(None, **lab, **({SOURCE: source} if source else {}))
    (lab,) = repair_saved_lab_codes(profile, LOINCDatabase())["clinical_timeline"]["labs"]
    return lab["reference_low"], lab["reference_high"], lab.get(SOURCE)


# Ranges an older table gave these two tests. Today's has another for the first and none for the second.
_OLDER_TIBC = {"name": "TIBC", "loinc_code": "2500-7", "unit": "ug/dL", "reference_low": 12.0, "reference_high": 150.0}
_OLDER_RBC = {"name": "RBC", "loinc_code": "789-8", "unit": "10^6/uL", "reference_low": 4.5, "reference_high": 5.5}


@pytest.mark.parametrize("source", [None, "app"])
def test_a_range_the_repair_replaces_is_the_apps_and_one_it_removes_has_no_source(source):
    assert _repaired(source, **_OLDER_TIBC) == (250.0, 370.0, "app")
    assert _repaired(source, **_OLDER_RBC) == (None, None, None)


def test_a_repair_keeps_a_range_the_record_printed():
    assert _repaired("record", **_OLDER_TIBC) == (12.0, 150.0, "record")
    assert _repaired("record", **_OLDER_RBC) == (4.5, 5.5, "record")


def test_the_pipelines_own_repair_keeps_a_range_the_record_printed(tmp_path):
    pipeline = Pipeline(tmp_path, "synthetic-test-passphrase")
    for source, kept in (("record", (12.0, 150.0, "record")), (None, (250.0, 370.0, "app"))):
        lab = _lab(12.0, 150.0, source, name="TIBC", loinc_code="2500-7", unit="ug/dL")
        assert _range(pipeline._standardize_lab(lab, saved_by_old_matcher=True)) == kept


def test_a_lab_that_gets_its_code_later_keeps_the_records_range():
    profile = code_uncoded_labs(_profile(reference_low=3.5, reference_high=5.0, **{SOURCE: "record"}), LOINCDatabase())
    (lab,) = profile["clinical_timeline"]["labs"]
    assert (lab["loinc_code"], lab[SOURCE]) == ("2823-3", "record")


def test_the_source_is_saved_and_read_back():
    profile = PatientProfile()
    profile.clinical_timeline.labs = [_lab(3.4, 5.3, "record")]
    read = PatientProfile.model_validate(json.loads(profile.model_dump_json()))
    assert read.clinical_timeline.labs[0].reference_range_source == "record"


# ── A printed range stands in the text that was read ──────

def _read(text, low, high):
    results = TextExtractor._empty_result()
    TextExtractor.__new__(TextExtractor)._merge_results(results, {"labs": [
        {"name": "Potassium", "value": 4.1, "unit": "mmol/L", "reference_low": low, "reference_high": high}]},
        "synthetic.pdf", 1, text)
    (lab,) = results["labs"]
    return lab.reference_low, lab.reference_high


@pytest.mark.parametrize("text, low, high", [
    ("Potassium 4.1 mmol/L 3.5-5.1", 3.5, 5.1),
    ("Potassium 4.1 mmol/L 3.50 - 5.10", 3.5, 5.1),
    ("Potassium 4.1 [3.5\u20135.1].", 3.5, 5.1),
    ("Potassium 4.1 (3.5 to 5.1 mmol/L)", 3.5, 5.1),
    ("Potassium 4.1, normal 3.5 mmol/L - 5.1 mmol/L", 3.5, 5.1),
    ("Platelets 245,000 150,000-400,000", 150000, 400000),
    ("Kalium 4,1 mmol/l 3,5-5,1", 3.5, 5.1),
    ("Base excess 1 -2 to +3", -2, 3),
    ("Base excess 1 (-2 - 3)", -2, 3),
    ("LDL 118 mg/dL 0-100", 0, 100),
    ("Potassium 4.1 (<5.1)", None, 5.1),
    ("LDL 118 mg/dL < OR = 100", None, 100),
    ("LDL 118 mg/dL less than 100 mg/dL", None, 100),
    ("LDL 118 mg/dL 100 or less", None, 100),
    ("eGFR 78 > OR = 60", 60, None),
    ("eGFR 78 \u226560", 60, None),
    ("Potassium 4.1 (>= .5)", 0.5, None),
    ("HDL 42, 40 or greater", 40, None),
    ('"referenceRange": [{"low": {"value": 3.5, "unit": "mmol/L"}, "high": {"value": 5.1}}]', 3.5, 5.1),
    ('"referenceRange":[{"high":{"value":100,"unit":"mg/dL"}}]', None, 100),
    ('"referenceRange":[{"low":{"value":60}}]', 60, None),
])
def test_a_range_printed_in_the_text_is_kept(text, low, high):
    assert _read(text, low, high) == (low, high)


@pytest.mark.parametrize("text, low, high", [
    ("Potassium 4.1 mmol/L", 3.5, 5.1),
    ("Potassium 4.1 mmol/L 3.5-5.3", 3.5, 5.1),      # one invented bound drops both
    ("Potassium 4.1 mmol/L 13.5 - 15.1", 3.5, 5.1),  # part of a longer number is not the number
    ("Potassium 4.1 mmol/L 3.5-5.15", 3.5, 5.1),
    ("Ht 70 in, call 100. Page 7 of 20.", 70, 100),  # both numbers, and no range
    ("Room 150, suite 400", 150, 400),
    ("Seen 2000-12-20, 12/07-20/00", 7, 20),         # days are no range
    ("Phone 555-70-100", 70, 100),
    ("Aspirin 100 mg", None, 100),
    ("Potassium 4.1 mmol/L 3.5-5.1", None, 5.1),     # half of a printed range misstates it
    ("Potassium 4.1 mmol/L 3.5-5.1", 3.5, None),
    ("WBC 7,200 /uL 4,500-11,000", 4.5, 11),         # printed in another unit
    ("", 3.5, 5.1),
])
def test_a_range_not_printed_in_the_text_is_dropped(text, low, high):
    assert _read(text, low, high) == (None, None)


def test_a_low_of_zero_nobody_printed_is_left_out_only_beside_a_one_sided_range():
    assert _read("LDL 118 mg/dL <100", 0, 100) == (None, 100)
    assert _read("LDL 118 mg/dL 100", 0, 100) == (None, None)
    # Kept as (none, 5.1), a potassium of 2.9 would pass for inside the record's range.
    assert _read("Potassium 2.9 mmol/L 3.5-5.1", 0, 5.1) == (None, None)


def _read_all(text, *labs):
    results = TextExtractor._empty_result()
    TextExtractor.__new__(TextExtractor)._merge_results(
        results, {"labs": [{"name": "eGFR", "unit": "mL/min", **lab} for lab in labs]}, "synthetic.pdf", 1, text)
    return [(lab.reference_low, lab.reference_high) for lab in results["labs"]]


@pytest.mark.parametrize("stated", [{"value": ">60"}, {"value_text": ">60"}, {"value": None, "value_text": "> 60"},
                                    {"value": ">60", "value_text": ">60"}])
def test_a_result_written_as_a_limit_is_not_a_range(stated):
    low = {"reference_low": 60}
    assert _read_all("eGFR >60 mL/min. eGFR 55 mL/min.", {**stated, **low}, {"value": 55, **low}) == [(None, None)] * 2
    # Printed once more, as the range, it is one.
    assert _read_all("eGFR >60 mL/min. eGFR 55 mL/min (>60).", {**stated, **low}, {"value": 55, **low}) == [(60, None)] * 2


def test_a_letter_without_a_printed_range_gives_none_of_the_apps_usual_ranges():
    letter = ("Page 7. Age 62, Ht 70 in, Wt 180 lb, BP 120/80, pulse 60. Seen 12/01/2000 at 10:20, room 150, suite 200. "
              "Aspirin 81 mg, vitamin D 30 mg, atorvastatin 40 mg. Call 100 for help. Glucose 105, BUN 22, LDL 118, "
              "platelets 245, ALT 32, AST 28, vitamin D 28. Return in 4 to 6 weeks, or 2-3 months. Page 8 of 20.")
    kept = [(row["reference_low"], row["reference_high"]) for row in LOINCDatabase()._codes.values()
            if (row["reference_low"], row["reference_high"]) != (None, None)
            and _read(letter, row["reference_low"], row["reference_high"]) != (None, None)]
    assert kept == []


def test_a_cloud_chunk_never_ends_inside_a_number():
    from src.analysis.gemini_fallback import GeminiFallback

    text = "Potassium 4.1 mmol/L 3.5-5.3\n" * 40
    for size in range(40, 70):
        chunks = GeminiFallback.chunk_redacted_text(text, size)
        assert "".join(chunks) == text and all(0 < len(chunk) <= size for chunk in chunks)
        assert all(chunk[-1].isspace() for chunk in chunks)


def test_both_readers_check_against_the_text_they_read(monkeypatch):
    from types import SimpleNamespace

    import src.analysis.gemini_fallback as gemini

    answer = {"labs": [{"name": name, "value": 4.1, "unit": "mmol/L", "reference_low": 3.5, "reference_high": high}
                       for name, high in (("Potassium", 5.1), ("Sodium", 5.7))]}
    text = "Potassium 4.1 mmol/L 3.5-5.1. Sodium 4.1 mmol/L. " + "Synthetic text. " * 5
    expected = [(3.5, 5.1), (None, None)]

    monkeypatch.setattr(TextExtractor, "_check_ollama", lambda self: True)
    monkeypatch.setattr(TextExtractor, "_unload_model", lambda self: None)
    extractor = TextExtractor()
    monkeypatch.setattr(extractor, "_extract_chunk", lambda chunk: deepcopy(answer))
    found = extractor.extract([{"page": 1, "text": text}], "synthetic.pdf")["labs"]
    assert [(lab.reference_low, lab.reference_high) for lab in found] == expected

    monkeypatch.setattr(gemini, "generate_content", lambda *a, **k: SimpleNamespace(text=json.dumps(answer)))
    fallback = gemini.GeminiFallback.__new__(gemini.GeminiFallback)
    fallback._client = object()
    found = fallback.extract(text, "synthetic.pdf")["labs"]
    assert [(lab.reference_low, lab.reference_high) for lab in found] == expected


# ── The sample patient ────────────────────────────────────

def _without_source(sample):
    sample = deepcopy(sample)
    for lab in sample["clinical_timeline"]["labs"]:
        lab.pop(SOURCE, None)
    return sample


def test_the_opened_samples_ranges_are_its_records():
    labs = ui._sample_to_open()["clinical_timeline"]["labs"]
    assert labs and {lab[SOURCE] for lab in labs} == {"record"}


def test_the_sample_an_older_release_saved_carries_no_source():
    assert not any(SOURCE in lab for lab in ui._build_demo_profile()["clinical_timeline"]["labs"])


@pytest.mark.parametrize("saved", [
    ui._build_demo_profile,
    lambda: ui._sample_to_open(),
    lambda: _without_source(ui._sample_to_open()),
    lambda: _without_source(ui._sample_to_open(date(2025, 12, 20))),
    lambda: ui._sample_to_open(date(2025, 12, 20)),
], ids=["older release", "today", "today without the source", "earlier year without it", "earlier year"])
def test_every_saved_copy_of_the_sample_is_recognized(saved):
    copy = saved()
    before = deepcopy(copy)
    assert ui._matches_builtin_demo_profile(copy) is True
    assert copy == before, "looking must not change the copy"


@pytest.mark.parametrize("change", [
    lambda t: t["labs"][0].update(value="8.3"),
    lambda t: t["labs"][0].update(reference_high=5.7),
    lambda t: t["labs"][0].update(note="added"),
    lambda t: t["labs"].append({"name": "Potassium", "value": 4.1, SOURCE: "record"}),
    lambda t: t["labs"].pop(),
    lambda t: t["medications"].pop(),
    lambda t: t.update(labs=None),
    lambda t: t.update(labs=["not a lab"]),
])
def test_a_copy_with_any_other_change_is_not_the_sample(change):
    copy = ui._sample_to_open()
    change(copy["clinical_timeline"])
    assert ui._matches_builtin_demo_profile(copy) is False


@pytest.mark.parametrize("timeline", [None, [], "text", {}])
def test_a_profile_without_a_proper_timeline_is_not_the_sample(timeline):
    profile = {"demographics": ui._build_demo_profile()["demographics"], "clinical_timeline": timeline}
    assert ui._matches_builtin_demo_profile(profile) is False


def test_the_labs_page_does_not_print_the_field_as_an_unnamed_extra():
    # Every key the page does not know is shown under "Additional Details".
    from pathlib import Path

    page = Path(ui.__file__).parent.joinpath("static/app.js").read_text()
    known = page.split("_normalizeLabRecord: function")[1].split("};")[0]
    assert "reference_range_source: true" in known


@pytest.mark.parametrize("text, printed", [
    ("2025-12-01", set()), ("Collected 12/01/2025-12/05/2025", set()), ("10:30-11:45", set()), ("1:40", set()),
    ("<1:80", set()), ("Phone 555-70-100", set()), ("ICD 1.2.3-1.2.4", set()),
    ("12.0-15.5 g/dL 2025-12-01", {(12, 15.5)}), ("<5.7 % of total Hgb", {(None, 5.7)}),
    ("> OR = 60 mL/min/1.73m2", {(60, None)}), ("4.5-11.0 x10E3/uL", {(4.5, 11)}),
    ("150-400 Thousand/uL", {(150, 400)}), ("no less than 40", {(40, None)}), ("no more than 5", {(None, 5)}),
    ("Ref:70-100", {(70, 100)}), ("Ref.70-100", {(70, 100)}), ("(H)70-100", {(70, 100)}),
    ("3.5-\n5.1", {(3.5, 5.1)}), ("0,125-0,5", {(0.125, 0.5)}), ("Negative", set()),
    (">/= 60", {(60, None)}), ("</=100", {(None, 100)}), (">OR=60", {(60, None)}), ("40 and above", {(40, None)}),
    ("greater than/equal to 60", {(60, None)}), ("less than or equal to 5", {(None, 5)}),
    ("4.5 x10E3/uL - 11.0 x10E3/uL", {(4.5, 11)}), ("60 mL/min/1.73m2 or greater", {(60, None)}),
    ("3.5      -      5.1", {(3.5, 5.1)}),
    ('{"high": {"value": 5.1}, "low": {"value": 3.5}}', {(3.5, 5.1)}),
    # Sentences and lists are not ranges.
    ("Ht 70\n- 100 mg aspirin daily", set()), ("Pages 7-20", set()), ("page 7 to 20", set()),
    ("walk at least 40 minutes", set()), ("LDL goal under 100", set()), ("over 60 years old", set()),
])
def test_only_what_is_printed_as_a_range_is_one(text, printed):
    from src.extraction.printed_ranges import printed_ranges

    assert set(printed_ranges(text)) == printed


def test_a_number_that_was_not_read_never_hides_an_older_high_result():
    from src.analysis.biomarker_cascades import BiomarkerCascadeEngine
    older = {"name": "LDL Cholesterol", "value": 118, "unit": "mg/dL", "flag": "High", "test_date": "2025-12-01",
             "reference_high": 100}
    missing = {"name": "LDL Cholesterol", "value": None, "value_text": "None", "test_date": "2026-01-02",
               "reference_high": 100, "reference_range_source": "record"}
    found = BiomarkerCascadeEngine().analyze({"clinical_timeline": {"labs": [older, missing]}})
    assert "Elevated LDL Cholesterol" in [chain["title"] for chain in found["active_cascades"]]


@pytest.mark.parametrize("source", ["record", "app"])
def test_a_critical_result_leads_the_front_sheet_whoever_gave_its_range(source):
    from datetime import date, timedelta
    from src.analysis import since_last_visit as slv
    lab = {"name": "Potassium", "value": 6.9, "unit": "mEq/L", "flag": "Critical",
           "test_date": (date.today() - timedelta(days=30)).isoformat(),
           "reference_low": 3.5, "reference_high": 5.0, "reference_range_source": source}
    sheet = slv.as_text(slv.front_sheet({"clinical_timeline": {"labs": [lab]}},
                                      (date.today() - timedelta(days=60)).isoformat(), date.today()), [])
    first = sheet["sections"][0]
    assert (first["heading"], first["urgent"]) == ("Marked critical in the records", True)
    assert "Marked Critical in the records" in first["lines"][0]["text"]
    # Only a range the record printed is told beside it.
    assert ("3.5 to 5" in first["lines"][0]["text"]) == (source == "record")
