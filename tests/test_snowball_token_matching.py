"""Snowball differential: whole-token matching, not raw substrings (2026-11-03 fix).

The Snowball engine and its synonym matcher tested ``needle in text`` with raw
substrings, and the synonym table holds 2-3 letter abbreviations. "tia" fired
inside "essen-tia-l", "mi" inside "albu-mi-n" and "pe" inside "hy-pe-rtension",
so a patient whose only diagnosis was essential hypertension was shown stroke,
pulmonary embolism, dementia and dozens more, and the Word report printed
"Matching record findings: stroke, CVA, cerebrovascular accident". Condition
patterns had the same defect on their own: "ALS" inside "vitals", "EDS" inside
"meds", and the rule-out "normal EEG" inside "abnormal EEG", which ruled
epilepsy out on an abnormal test.

These tests pin whole-token matching everywhere the engine compares record text
with a condition pattern, plus the frontend glossary lookup that had the same
flaw. All data is synthetic.
"""

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

import src.analysis.ai_matcher as ai_matcher
from src.analysis import deep_insights
from src.analysis.ai_matcher import AIMatcher
from src.analysis.snowball_engine import CONDITION_DB, SnowballEngine
from src.analysis.text_match import mentions

REPO_ROOT = Path(__file__).resolve().parents[1]
APP_JS = REPO_ROOT / "src" / "ui" / "static" / "app.js"


@pytest.fixture(autouse=True)
def _no_local_model(monkeypatch):
    """Hermetic: no Ollama synonym expansion and no LLM condition discovery."""
    monkeypatch.setattr(ai_matcher, "call_local_text_model", lambda *a, **k: None)
    monkeypatch.setattr(
        SnowballEngine, "_discover_conditions", lambda self, corpus, scored: {}
    )


def _item(text, kind="diagnosis", severity="moderate"):
    return {"text": text.lower(), "type": kind, "severity": severity, "original": text}


def _matched(patient):
    """Condition id -> lowercased matched patterns, for conditions with evidence."""
    result = SnowballEngine().analyze(patient)
    return {
        r["id"]: [p.lower() for p in r["matched"]]
        for r in result["ranked_conditions"]
        if r["matched_count"]
    }


# ── Synonym matcher ─────────────────────────────────────────

@pytest.mark.parametrize("text, pattern", [
    ("essential hypertension", "stroke"),              # "tia" in essen-tia-l
    ("albumin", "myocardial infarction"),              # "mi" in albu-mi-n
    ("essential hypertension", "pulmonary embolism"),  # "pe" in hy-pe-rtension
    ("rash", "rheumatoid arthritis"),                  # "ra" in ra-sh
    ("trouble sleeping", "lupus"),                     # "sle" in sle-eping
    ("omeprazole capsule", "pneumonia"),               # "cap" in cap-sule
])
def test_abbreviation_inside_another_word_is_not_a_synonym(text, pattern):
    assert AIMatcher()._synonym_match(text, pattern) is False


@pytest.mark.parametrize("text, pattern", [
    ("essential hypertension", "pulmonary hypertension"),
    ("htn", "portal hypertension"),
    ("type 2 diabetes", "diabetes insipidus"),
])
def test_narrower_pattern_does_not_borrow_its_head_terms_synonyms(text, pattern):
    """Sharing the word 'hypertension' does not make two conditions synonyms."""
    assert AIMatcher()._synonym_match(text, pattern) is False


@pytest.mark.parametrize("text, pattern", [
    ("coughing", "hemoptysis"),  # "coughing" is only part of "coughing blood"
    ("pain", "neuropathy"),      # "pain" is only part of "nerve pain"
])
def test_text_that_is_only_part_of_a_synonym_does_not_match(text, pattern):
    assert AIMatcher()._synonym_match(text, pattern) is False


@pytest.mark.parametrize("text, pattern", [
    ("htn", "hypertension"),
    ("ckd stage 3", "chronic kidney disease"),
    ("t2dm", "type 2 diabetes"),
    ("history of cva", "stroke"),
    ("s/p mi 2019", "myocardial infarction"),
    ("paroxysmal afib", "atrial fibrillation"),
])
def test_abbreviation_standing_alone_still_matches(text, pattern):
    assert AIMatcher()._synonym_match(text, pattern) is True


def test_corpus_match_ignores_abbreviations_inside_record_words():
    corpus = [_item("Essential hypertension"), _item("Albumin low", "lab")]
    matcher = AIMatcher()
    for pattern in ("stroke", "myocardial infarction", "pulmonary embolism", "dementia"):
        assert matcher.corpus_match(pattern, corpus) is None, pattern


@pytest.mark.parametrize("record, pattern", [
    ("HTN", "hypertension"),
    ("CKD stage 3", "kidney disease"),
    ("T2DM", "diabetes"),
])
def test_corpus_match_finds_abbreviated_record_entries(record, pattern):
    item = _item(record)
    assert AIMatcher().corpus_match(pattern, [item]) is item


@pytest.mark.parametrize("text, phrase, expected", [
    ("recurrent seizures", "seizure", True),            # plural of a full word
    ("omeprazole 20 mg caps", "cap", False),            # short abbreviation: exact only
    ("anti-mi-2 positive", "mi", False),                # hyphen keeps the antibody whole
    ("pre-diabetes", "diabetes", False),                # prediabetes is not diabetes
    ("abnormal eeg", "normal eeg", False),
    ("age >50", "age <50", False),
    ("Sjögren's syndrome", "sjogrens syndrome", True),  # accents and apostrophes folded
])
def test_mentions_compares_whole_tokens(text, phrase, expected):
    assert mentions(text, phrase) is expected


# ── Snowball engine ─────────────────────────────────────────

def test_hypertension_only_patient_has_no_unrelated_matches():
    """The reported case, through the deep-insight path the Word report reads."""
    profile = {"clinical_timeline": {"diagnoses": [
        {"name": "Essential hypertension", "status": "active"},
    ]}}
    data, _ = deep_insights.compute_deep_insight(profile, "snowball", force=True)
    matched = {
        r["id"]: {p.lower() for p in r["matched"]}
        for r in data["ranked_conditions"]
        if r["matched_count"]
    }

    assert "stroke" not in matched
    assert "pulmonary_embolism" not in matched
    hypertension_terms = {"hypertension", "high blood pressure", "elevated blood pressure"}
    for condition_id, patterns in matched.items():
        assert patterns <= hypertension_terms, (condition_id, patterns)


@pytest.mark.parametrize("finding, condition_id", [
    ("Vitals stable", "als"),
    ("Meds reviewed", "ehlers_danlos"),
    ("Mild fatigue", "pulmonary_fibrosis"),                       # "ILD"
    ("Trouble sleeping", "lupus"),                                # "SLE"
    ("Symptoms worse at night", "multiple_sclerosis"),            # "MS"
    ("Dark spots on skin", "postural_orthostatic_tachycardia"),   # "POTS"
    ("Osteoarthritis of the knee", "behcet_disease"),             # "arthritis"
])
def test_condition_abbreviation_inside_an_everyday_word_is_not_evidence(finding, condition_id):
    assert condition_id not in _matched({"findings": [{"text": finding}]})


def test_abnormal_eeg_does_not_rule_out_epilepsy():
    """The rule-out 'normal EEG' sits inside 'abnormal EEG' as a substring."""
    result = SnowballEngine()._score_condition(
        "epilepsy", CONDITION_DB["epilepsy"], [_item("Abnormal EEG", "lab", "high")]
    )
    assert result["against"] == []


def test_sarcoid_hallmark_does_not_rule_sarcoidosis_out():
    """The rule-out 'caseating granulomas' sits inside the expected hallmark
    'non-caseating granulomas', so the hallmark used to cancel itself."""
    result = SnowballEngine()._score_condition(
        "sarcoidosis",
        CONDITION_DB["sarcoidosis"],
        [_item("Non-caseating granulomas", "finding")],
    )
    assert "non-caseating granulomas" in [p.lower() for p in result["matched"]]
    assert result["against"] == []


def test_a_normal_lab_is_still_found_for_a_condition():
    """Rule-outs read '<name> normal', which _snowball_input builds from a
    Normal flag. Whole-token matching must keep that path working."""
    profile = {"clinical_timeline": {
        "symptoms": [{"symptom_name": "Fatigue", "episodes": []}],
        "labs": [{"name": "TSH", "value": 2.1, "flag": "Normal"}],
    }}
    data, _ = deep_insights.compute_deep_insight(profile, "snowball", force=True)
    hypothyroidism = next(
        r for r in data["ranked_conditions"] if r["id"] == "hypothyroidism"
    )
    assert hypothyroidism["against"] == ["TSH 2.1 (normal)"]


def test_plural_record_text_still_matches_a_singular_pattern():
    matched = _matched({"findings": [{"text": "Recurrent seizures"}]})
    assert "seizure" in matched.get("epilepsy", [])


@pytest.mark.parametrize("diagnosis, condition_id, pattern", [
    ("HTN", "hypertension", "hypertension"),
    ("CKD stage 3", "renal_insufficiency", "kidney disease"),
    ("T2DM", "diabetes_type_2", "diabetes"),
])
def test_abbreviated_diagnosis_still_reaches_its_condition(diagnosis, condition_id, pattern):
    matched = _matched({"diagnoses": [{"name": diagnosis}]})
    assert pattern in matched.get(condition_id, [])


def test_graph_draws_the_pe_edge_from_the_pe_finding():
    """The graph re-matched patterns by substring, so the 'PE' edge started at
    the first finding containing the letters 'pe': hy-pe-rtension."""
    result = SnowballEngine().analyze({"diagnoses": [
        {"name": "Essential hypertension"},
        {"name": "PE 2019"},
    ]})
    pe_edges = [
        e for e in result["edges"]
        if e["target"] == "condition_pulmonary_embolism" and e["label"] == "PE"
    ]
    assert pe_edges
    assert {e["source"] for e in pe_edges} == {"finding_PE 2019"}


def test_llm_discovered_condition_needs_a_whole_token_match():
    """Discovered conditions are re-verified against the record so the LLM is
    not trusted blindly; a substring check let 'PE' verify on 'hypertension'."""
    discovered = SnowballEngine()._parse_discovered(
        [{"id": "pe_variant", "label": "PE variant", "category": "pulmonary",
          "expected": ["PE"], "matched": ["PE"]}],
        [_item("Essential hypertension")],
    )
    assert discovered == {}


def test_llm_echo_of_a_record_finding_still_verifies():
    discovered = SnowballEngine()._parse_discovered(
        [{"id": "secondary_htn", "label": "Secondary hypertension",
          "category": "cardiac", "expected": ["hypertension", "hypokalemia"],
          "matched": ["History of essential hypertension"]}],
        [_item("Essential hypertension")],
    )
    assert discovered["secondary_htn"]["matched"] == ["History of essential hypertension"]


def test_counter_evidence_wording_does_not_penalize_an_unrelated_condition():
    """A disproven claim 'symptoms of stress' penalized multiple sclerosis,
    because the condition's term 'ms' sits inside 'symptoms'."""
    record = [_item("Multiple sclerosis")]
    counter = {
        "text": "counter_evidence_against_symptoms of stress",
        "type": "counter_evidence",
        "severity": "info",
        "original": "Patient data contradicts: symptoms of stress (avg 1.5)",
    }
    engine = SnowballEngine()
    condition = CONDITION_DB["multiple_sclerosis"]

    with_counter = engine._score_condition("multiple_sclerosis", condition, record + [counter])
    without = engine._score_condition("multiple_sclerosis", condition, record)
    assert with_counter["confidence"] == without["confidence"]


# ── Frontend glossary (app.js) ──────────────────────────────

@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
class TestClinicalGlossaryWholeWords:
    """getClinicalGlossaryEntry substring-matched short lab keys, so 'Asthma'
    received the AST liver-enzyme explanation. Runs the real app.js code."""

    @staticmethod
    def _run(expression):
        source = APP_JS.read_text()
        match = re.search(
            r"const LAB_GLOSSARY = \{.*?\nfunction getClinicalGlossaryEntry\(text\) \{.*?\n\}",
            source,
            re.DOTALL,
        )
        assert match, "glossary block not found in app.js"
        script = (
            match.group(0)
            + f"\nprocess.stdout.write(JSON.stringify({expression}));"
        )
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        assert result.returncode == 0, result.stderr
        return json.loads(result.stdout)

    def _entry(self, text):
        return self._run(f"getClinicalGlossaryEntry({json.dumps(text)})")

    def test_asthma_does_not_get_the_ast_liver_enzyme_text(self):
        assert self._entry("Asthma exacerbation") is None

    def test_bundle_branch_block_does_not_get_the_bun_kidney_text(self):
        assert self._entry("Right bundle branch block") is None

    def test_lab_abbreviation_standing_alone_is_still_explained(self):
        assert self._run(
            'getClinicalGlossaryEntry("AST elevated") === LAB_GLOSSARY["ast"].summary'
        ) is True

    def test_plural_of_a_glossary_term_is_still_explained(self):
        assert self._run(
            'getClinicalGlossaryEntry("Pharmacology/Pharmacogenomics")'
            ' === CLINICAL_GLOSSARY["pharmacogenomic"]'
        ) is True

    def test_clinical_term_inside_a_phrase_is_still_explained(self):
        assert self._run(
            'getClinicalGlossaryEntry("Essential hypertension")'
            ' === CLINICAL_GLOSSARY["hypertension"]'
        ) is True
