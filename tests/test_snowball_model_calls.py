"""
Local-model cost of one Snowball request.

POST /api/snowball-diagnoses asked the local model for synonyms one term at
a time: 851 calls on the demo profile, plus two discovery prompts. Every
call, even one Ollama refused, ran two full gc.collect() passes and an MPS
flush, about 70 s of CPU per request while the assistant model is not
installed. Once it is installed, keep_alive "0" would mean a model load per
term. These tests pin the fix:

  * a missing model costs one failed attempt, then the request moves on;
  * a working model gets one batched synonym call per request, holding only
    the table-unknown terms of conditions that already match a finding;
  * a call that never reached a model skips the memory release.

Synthetic demo data only; no test here reaches Ollama.
"""

import sys

import ollama
import pytest

import src.local_llm as local_llm
from src.analysis import ai_matcher, snowball_engine
from src.analysis.snowball_engine import CONDITION_DB, SnowballEngine
from src.ui import app as app_module


@pytest.fixture
def demo_profile(monkeypatch):
    """The synthetic demo patient as the loaded profile, with no vault write."""
    monkeypatch.setattr(app_module, "_profile_data", app_module._build_demo_profile())
    monkeypatch.setattr(app_module, "_save_profile_to_vault", lambda: True)


def _post_snowball() -> dict:
    """Recompute the Snowball insight (no cached snapshot) and return it."""
    response = app_module.app.test_client().post("/api/snowball-diagnoses?refresh=1")
    assert response.status_code == 200
    payload = response.get_json()
    assert "error" not in payload
    assert payload["ranked_conditions"], "demo data should rank candidate conditions"
    return payload


# ── One request, few model calls ─────────────────────────────────


def test_missing_model_costs_one_attempt_per_request(demo_profile, monkeypatch):
    """The demo request made 853 attempts against a missing model."""
    attempts = []

    def missing_model(prompt, **kwargs):
        attempts.append(prompt)
        return None  # what call_local_text_model returns when Ollama refuses

    monkeypatch.setattr(ai_matcher, "call_local_text_model", missing_model)
    monkeypatch.setattr(snowball_engine, "call_local_text_model", missing_model)

    _post_snowball()

    assert len(attempts) <= 1


def test_demo_request_with_ollama_down_releases_no_memory(demo_profile, monkeypatch):
    """End to end through the real call_local_text_model: no GC passes at all."""
    chats, releases = [], []

    def ollama_down(**kwargs):
        chats.append(kwargs["model"])
        raise ConnectionError("Failed to connect to Ollama")

    monkeypatch.setattr(ollama, "chat", ollama_down)
    monkeypatch.setattr(local_llm, "release_local_model_memory", lambda: releases.append(1))

    _post_snowball()

    assert len(chats) <= 1
    assert releases == []


def test_working_model_gets_one_synonym_call_per_request(demo_profile, monkeypatch):
    synonym_prompts, discovery_prompts = [], []

    def synonyms(prompt, **kwargs):
        synonym_prompts.append(prompt)
        return "{}"

    def discovery(prompt, **kwargs):
        discovery_prompts.append(prompt)
        return "[]"

    monkeypatch.setattr(ai_matcher, "call_local_text_model", synonyms)
    monkeypatch.setattr(snowball_engine, "call_local_text_model", discovery)

    _post_snowball()

    assert len(synonym_prompts) == 1
    assert len(discovery_prompts) == 1


def test_synonym_batch_holds_unknown_terms_of_matched_conditions(demo_profile, monkeypatch):
    """Only conditions with evidence send terms, the table's terms stay home,
    and the batch is capped."""
    sent = []
    real_expand_terms = ai_matcher.AIMatcher.expand_terms

    def recording_expand_terms(self, terms):
        sent.extend(terms)
        return real_expand_terms(self, terms)

    monkeypatch.setattr(ai_matcher.AIMatcher, "expand_terms", recording_expand_terms)
    monkeypatch.setattr(ai_matcher, "call_local_text_model", lambda *a, **k: "{}")
    monkeypatch.setattr(
        SnowballEngine, "_discover_conditions", lambda self, corpus, scored: {}
    )

    payload = _post_snowball()

    matched_ids = {r["id"] for r in payload["ranked_conditions"] if r["matched_count"]}
    their_terms = {
        pattern.lower().strip()
        for cond_id in matched_ids
        for pattern in CONDITION_DB[cond_id]["expected"] + CONDITION_DB[cond_id].get("rules_out", [])
    }
    assert sent
    assert len(sent) == len(set(sent))
    assert len(sent) <= snowball_engine.MAX_SYNONYM_TERMS
    assert set(sent) <= their_terms
    assert not set(sent) & set(ai_matcher._REVERSE_SYNONYMS)


def test_model_synonym_counts_toward_a_matched_condition(monkeypatch):
    """"Constipation" is not in the synonym table; the model's synonym for it
    must still match the record, as the per-term lookup did."""
    monkeypatch.setattr(
        ai_matcher,
        "call_local_text_model",
        lambda *a, **k: (
            '{"terms": [{"term": "constipation", "synonyms": ["infrequent bowel movements"]}]}'
        ),
    )
    monkeypatch.setattr(
        SnowballEngine, "_discover_conditions", lambda self, corpus, scored: {}
    )
    engine = SnowballEngine()
    engine.condition_db = {"hypothyroidism": CONDITION_DB["hypothyroidism"]}

    result = engine.analyze({"findings": [
        {"text": "Cold intolerance"},
        {"text": "Infrequent bowel movements"},
    ]})

    [hypothyroidism] = result["ranked_conditions"]
    assert "constipation" in hypothyroidism["matched"]


def test_capped_batch_takes_the_strongest_candidate_first(monkeypatch):
    """Rule-outs first (they can demote a candidate), then missing findings."""
    sent = []
    real_expand_terms = ai_matcher.AIMatcher.expand_terms

    def recording_expand_terms(self, terms):
        sent.extend(terms)
        return real_expand_terms(self, terms)

    monkeypatch.setattr(ai_matcher.AIMatcher, "expand_terms", recording_expand_terms)
    monkeypatch.setattr(ai_matcher, "call_local_text_model", lambda *a, **k: "[]")
    monkeypatch.setattr(
        SnowballEngine, "_discover_conditions", lambda self, corpus, scored: {}
    )
    monkeypatch.setattr(snowball_engine, "MAX_SYNONYM_TERMS", 3)
    engine = SnowballEngine()
    engine.condition_db = {
        cond_id: CONDITION_DB[cond_id] for cond_id in ("hyperthyroidism", "hypothyroidism")
    }

    engine.analyze({"findings": [
        {"text": "TSH elevated"},
        {"text": "T4 low"},
        {"text": "Cold intolerance"},
        {"text": "Weight loss"},  # one weak hyperthyroidism match
    ]})

    # Hypothyroidism leads: its rule-outs, then its first missing finding
    # the table can't resolve ("hypothyroidism" and "fatigue" are in it).
    assert sent == ["tsh normal", "t4 normal", "weight gain"]


def test_expand_terms_skips_terms_the_table_covers(monkeypatch):
    prompts = []
    monkeypatch.setattr(
        ai_matcher, "call_local_text_model", lambda prompt, **k: prompts.append(prompt) or "{}"
    )

    assert ai_matcher.AIMatcher().expand_terms(["dyspnea", "SOB", "hypertension"]) is True
    assert prompts == []


def test_expand_terms_sends_each_unknown_term_once(monkeypatch):
    prompts = []

    def model(prompt, **kwargs):
        prompts.append(prompt)
        return (
            '{"terms": [{"term": "Goiter", "synonyms": '
            '["Enlarged thyroid", " ", "goiter", "enlarged thyroid"]}]}'
        )

    monkeypatch.setattr(ai_matcher, "call_local_text_model", model)
    matcher = ai_matcher.AIMatcher()

    assert matcher.expand_terms(["goiter", "myxedema", "goiter"]) is True
    # Both are cached now, including the term the model skipped.
    assert matcher.expand_terms(["goiter", "myxedema"]) is True

    assert len(prompts) == 1
    assert matcher.resolve_synonyms("goiter") == ["enlarged thyroid"]
    assert matcher.resolve_synonyms("myxedema") == []


def test_expand_terms_reports_a_model_that_gave_no_answer(monkeypatch):
    monkeypatch.setattr(ai_matcher, "call_local_text_model", lambda *a, **k: None)

    assert ai_matcher.AIMatcher().expand_terms(["goiter"]) is False


# ── Memory release only after a model ran ────────────────────────


@pytest.fixture
def releases(monkeypatch):
    calls = []
    monkeypatch.setattr(local_llm, "release_local_model_memory", lambda: calls.append(1))
    return calls


def _raise(error):
    def chat(**kwargs):
        raise error
    return chat


@pytest.mark.parametrize(
    "error",
    [
        ConnectionError("Failed to connect to Ollama"),
        ollama.ResponseError('model "gpt-oss:20b" not found, try pulling it first', 404),
    ],
    ids=["ollama-down", "model-not-installed"],
)
def test_refused_call_skips_memory_release(monkeypatch, releases, error):
    monkeypatch.setattr(ollama, "chat", _raise(error))

    assert local_llm.call_local_text_model("List synonyms.") is None
    assert releases == []


def test_missing_ollama_library_skips_memory_release(monkeypatch, releases):
    monkeypatch.setitem(sys.modules, "ollama", None)  # import ollama -> ImportError

    assert local_llm.call_local_text_model("List synonyms.") is None
    assert releases == []


def test_answered_call_releases_memory(monkeypatch, releases):
    monkeypatch.setattr(ollama, "chat", lambda **kwargs: {"message": {"content": '["sob"]'}})

    assert local_llm.call_local_text_model("List synonyms.") == '["sob"]'
    assert releases == [1]


def test_call_that_failed_inside_ollama_still_releases_memory(monkeypatch, releases):
    """Ollama took the request, so a model may have loaded before it failed."""
    monkeypatch.setattr(
        ollama, "chat", _raise(ollama.ResponseError("model runner has unexpectedly stopped", 500))
    )

    assert local_llm.call_local_text_model("List synonyms.") is None
    assert releases == [1]
