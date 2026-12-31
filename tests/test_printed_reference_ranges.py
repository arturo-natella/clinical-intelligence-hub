"""A lab's reference range is the one its record prints beside the result.

Pass 1a and Pass 2 ask for that range; the LOINC seed's range is only a
fallback, as one seed range cannot fit every lab, sex or age. All records are
synthetic.
"""

import pytest

from src.extraction.text_extractor import TextExtractor
from src.models import PatientProfile


def _extracted(**fields):
    return {"labs": [{"name": "Potassium", "value": 5.9, "unit": "mmol/L",
                      "test_date": "2000-01-02", **fields}]}


def _merged(extracted):
    results = TextExtractor._empty_result()
    TextExtractor.__new__(TextExtractor)._merge_results(
        results, extracted, "synthetic-results.pdf", 1)
    return results["labs"]


@pytest.mark.parametrize("low, high, expected", [
    (3.5, 5.1, (3.5, 5.1)),          # printed "3.5-5.1"
    (0, 40, (0.0, 40.0)),            # "0-40": a bound of zero is a bound
    ("3.5", " 5.1 ", (3.5, 5.1)),    # numbers the model wrote as text
    (None, 200, (None, 200.0)),      # "<200"
    (60, "", (60.0, None)),          # ">60", with the missing bound left blank
    (-2, 3, (-2.0, 3.0)),            # "-2 to +3"
])
def test_the_extractor_keeps_a_numeric_printed_range(low, high, expected):
    (lab,) = _merged(_extracted(reference_low=low, reference_high=high))
    assert (lab.reference_low, lab.reference_high) == expected


@pytest.mark.parametrize("low, high", [
    ("3.5-5.1", None),               # the whole range in one field
    (None, "<200"),
    ("Negative", "Negative"),
    (3.5, "5.1 mmol/L"),             # one bound alone would misstate the range
    (True, 5.1),
    (float("nan"), 5.1),
    (3.5, float("inf")),
    ({"low": 3.5}, [5.1]),
    (5.1, 3.5),                      # a low above the high is misread
])
def test_the_extractor_drops_a_range_that_is_not_numbers(low, high):
    (lab,) = _merged(_extracted(reference_low=low, reference_high=high))
    assert (lab.reference_low, lab.reference_high) == (None, None)
    assert (lab.name, lab.value) == ("Potassium", 5.9)


def test_a_printed_range_beats_the_seed_range(tmp_path):
    from src.ui.pipeline import Pipeline

    printed, unprinted = _merged({"labs": [
        {"name": "Potassium", "value": 5.9, "unit": "mmol/L", "test_date": "2000-01-02",
         "reference_low": 3.4, "reference_high": 5.3},
        {"name": "Potassium", "value": 4.1, "unit": "mmol/L", "test_date": "2000-02-03"},
    ]})
    pipeline = Pipeline(tmp_path, "synthetic-test-passphrase")
    pipeline._profile = PatientProfile()
    pipeline._append_extraction_results({"labs": [printed, unprinted]})

    stored = {lab.value: (lab.loinc_code, lab.reference_low, lab.reference_high)
              for lab in pipeline._profile.clinical_timeline.labs}
    assert stored == {5.9: ("2823-3", 3.4, 5.3), 4.1: ("2823-3", 3.5, 5.0)}


def test_the_gemini_fallback_keeps_a_printed_range_too():
    from src.analysis.gemini_fallback import MODEL_ID, GeminiFallback

    parsed = GeminiFallback.__new__(GeminiFallback)._parse_results(
        _extracted(reference_low="3.4", reference_high=5.3), "synthetic-results.pdf")
    (lab,) = parsed["labs"]
    assert (lab.reference_low, lab.reference_high) == (3.4, 5.3)
    assert lab.provenance.extraction_model == MODEL_ID


def test_both_prompts_ask_only_for_the_range_the_record_prints():
    from src.analysis.gemini_fallback import GeminiFallback

    prompts = [
        TextExtractor._build_prompt(TextExtractor.__new__(TextExtractor), "sample text"),
        GeminiFallback._build_extraction_prompt(
            GeminiFallback.__new__(GeminiFallback), "sample text", None),
    ]
    for prompt in prompts:
        schema = next(line for line in prompt.splitlines() if line.startswith("2. **labs**"))
        assert "unit, reference_low (numeric), reference_high (numeric), flag" in schema

    rules = [next(line for line in prompt.splitlines()
                  if line.startswith("- For each lab, take reference_low"))
             for prompt in prompts]
    assert rules[0] == rules[1]
    assert "only from a reference range printed beside that result" in rules[0]
    assert "When none is printed, still extract the lab and leave both fields null" in rules[0]
    assert "Never fill them from general medical knowledge" in rules[0]
    # Quoted examples such as "<200" here made medgemma:4b answer {} for whole
    # documents (2026-11-04 synthetic check); re-run that check before adding any.
    assert '"' not in rules[0]
