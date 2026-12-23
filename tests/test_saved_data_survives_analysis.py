"""An analysis run must never lose or overwrite the patient's saved data.

The pipeline re-reads the encrypted vault through ``PatientProfile`` and
checkpoints it back. That round trip used to drop app-owned data the model
did not describe (the health tracker log, a symptom's archived flag), reject
the doctor questions the UI saves, and answer any load failure by starting
from an empty profile that its checkpoints then saved over the vault.

Every record here is synthetic and every vault is a scratch vault.
"""

import json
import sys
import threading
from copy import deepcopy
from types import SimpleNamespace

import pytest

from src.models import Medication, PatientProfile, Provenance

PASSPHRASE = "saved-data-survives-analysis"
RECORD = "synthetic_record.pdf"

# A reading as /api/tracker/log stores it.
READING = {
    "id": "a1b2c3d4",
    "vital_type": "heart_rate",
    "value": 72.0,
    "unit": "bpm",
    "timestamp": "2026-11-03T08:30:00",
    "notes": "after a synthetic walk",
}


def _saved_profile() -> dict:
    """A small valid profile, as the vault holds it after an earlier run."""
    return {
        "clinical_timeline": {
            "medications": [{
                "name": "Synthetic Medication",
                "status": "active",
                "provenance": {"source_file": RECORD},
            }],
        },
        "analysis": {},
    }


def _configure_app(monkeypatch, tmp_path, saved: dict):
    """Unlock the app on a scratch vault that holds ``saved``."""
    import src.ui.app as app_module
    from src.encryption import EncryptedVault

    vault = EncryptedVault(tmp_path, PASSPHRASE)
    profile_id = vault.create_profile("Saved data test")
    vault.save_profile(saved, profile_id)

    running = threading.Event()
    running.set()
    monkeypatch.setattr(app_module, "DATA_DIR", tmp_path)
    monkeypatch.setattr(app_module, "UPLOAD_DIR", tmp_path / "uploads")
    monkeypatch.setattr(app_module, "REPORTS_DIR", tmp_path / "reports")
    monkeypatch.setattr(app_module, "_passphrase", PASSPHRASE)
    monkeypatch.setattr(app_module, "_active_profile_id", profile_id)
    monkeypatch.setattr(app_module, "_profile_data", deepcopy(saved))
    monkeypatch.setattr(app_module, "_demo_mode", False)
    monkeypatch.setattr(app_module, "_demo_was_persisted", False)
    monkeypatch.setattr(app_module, "_pipeline_thread", None)
    monkeypatch.setattr(app_module, "_pipeline_paused", running)
    monkeypatch.setattr(app_module, "_pipeline_progress", {
        "pass": None, "message": "", "percent": 0, "timestamp": 0,
        "terminal_log": [],
    })
    return app_module, vault, profile_id


def _stub_slow_passes(monkeypatch, during_extraction=lambda: None,
                      report_pass=lambda self: None):
    """Keep the real Pipeline's vault load, checkpoints and saves.

    Only OCR, the local models, redaction and the report are replaced, as in
    test_phase8. Extraction finds one new medication and publishes a
    snapshot, the way Pass 1a does after every chunk. ``report_pass`` stands
    in for Pass 6.
    """
    from src.ui.pipeline import Pipeline

    def extraction(self, preprocessed):
        during_extraction()
        self._profile.clinical_timeline.medications.append(Medication(
            name="Synthetic New Finding",
            provenance=Provenance(source_file=RECORD),
        ))
        self._publish_profile_snapshot()

    monkeypatch.setattr(Pipeline, "_start_caffeinate", lambda self: None)
    monkeypatch.setattr(Pipeline, "_stop_caffeinate", lambda self: None)
    monkeypatch.setattr(Pipeline, "_pass_0_preprocess", lambda self, files: [])
    monkeypatch.setattr(Pipeline, "_pass_1a_text_extraction", extraction)
    monkeypatch.setattr(Pipeline, "_pass_image_analysis", lambda self, items: None)
    monkeypatch.setattr(Pipeline, "_pass_1_5_redaction", lambda self: True)
    monkeypatch.setattr(Pipeline, "_pass_6_report", report_pass)


def _run_analysis_to_completion(app_module, tmp_path):
    app_module._run_pipeline([tmp_path / RECORD])
    assert app_module._pipeline_progress["pass"] == "complete"


def _as_saved(written: dict, stored: dict) -> dict:
    """``stored`` limited to the keys the app wrote (models may add defaults)."""
    return {key: stored.get(key) for key in written}


def _medication_names(profile: dict) -> list[str]:
    timeline = profile.get("clinical_timeline") or {}
    return [m["name"] for m in timeline.get("medications", [])]


# ── App-owned data survives the pipeline's round trip ─────────


def test_tracker_readings_survive_an_analysis_run(monkeypatch, tmp_path):
    app_module, vault, profile_id = _configure_app(
        monkeypatch, tmp_path, _saved_profile()
    )
    client = app_module.app.test_client()
    logged = client.post("/api/tracker/log", json={
        "vital_type": "heart_rate", "value": 72, "notes": "after a synthetic walk",
    }).get_json()["entry"]
    _stub_slow_passes(monkeypatch)

    _run_analysis_to_completion(app_module, tmp_path)

    shown = client.get("/api/tracker/entries").get_json()
    saved = vault.load_profile(profile_id)["vitals_log"]
    assert [_as_saved(logged, entry) for entry in shown] == [logged]
    assert [_as_saved(logged, entry) for entry in saved] == [logged]


def test_tracker_changes_made_during_a_run_are_kept(monkeypatch, tmp_path):
    app_module, vault, profile_id = _configure_app(
        monkeypatch, tmp_path, _saved_profile()
    )
    client = app_module.app.test_client()
    before_run = client.post("/api/tracker/log", json={
        "vital_type": "heart_rate", "value": 72,
    }).get_json()["entry"]
    during_run = {}

    def patient_updates_the_tracker():
        # Runs take hours, and the tracker stays usable while they do.
        client.post("/api/tracker/delete", json={"id": before_run["id"]})
        during_run.update(client.post("/api/tracker/log", json={
            "vital_type": "weight", "value": 180,
        }).get_json()["entry"])

    _stub_slow_passes(monkeypatch, during_extraction=patient_updates_the_tracker)

    _run_analysis_to_completion(app_module, tmp_path)

    shown = client.get("/api/tracker/entries").get_json()
    saved = vault.load_profile(profile_id)["vitals_log"]
    assert [_as_saved(during_run, entry) for entry in shown] == [during_run]
    assert [_as_saved(during_run, entry) for entry in saved] == [during_run]


def test_archived_symptom_stays_archived_after_a_run(monkeypatch, tmp_path):
    app_module, vault, profile_id = _configure_app(
        monkeypatch, tmp_path, _saved_profile()
    )
    client = app_module.app.test_client()
    symptom = client.post(
        "/api/symptoms", json={"symptom_name": "Synthetic headache"}
    ).get_json()
    client.patch(f"/api/symptoms/{symptom['symptom_id']}/archive")
    app_module._save_profile_to_vault()  # into the saved profile the run reads
    _stub_slow_passes(monkeypatch)

    _run_analysis_to_completion(app_module, tmp_path)

    saved = vault.load_profile(profile_id)["clinical_timeline"]["symptoms"]
    assert [(s["symptom_name"], s.get("archived")) for s in saved] == [
        ("Synthetic headache", True),
    ]


def test_doctor_questions_saved_from_the_ui_survive_a_run(monkeypatch, tmp_path):
    app_module, vault, profile_id = _configure_app(
        monkeypatch, tmp_path, _saved_profile()
    )
    client = app_module.app.test_client()
    question = {
        "question": "Could the synthetic pattern explain my fatigue?",
        "context": "Cross-disciplinary finding: synthetic pattern.",
        "priority": "high",
        "source": "cross_disciplinary",
    }
    assert client.post("/api/questions", json=question).get_json()["added"] == question
    app_module._save_profile_to_vault()  # into the saved profile the run reads
    _stub_slow_passes(monkeypatch)

    _run_analysis_to_completion(app_module, tmp_path)

    saved = vault.load_profile(profile_id)
    questions = saved["analysis"]["questions_for_doctor"]
    assert [_as_saved(question, entry) for entry in questions] == [question]
    assert [m["name"] for m in saved["clinical_timeline"]["medications"]] == [
        "Synthetic Medication",
        "Synthetic New Finding",
    ]


# ── What the patient changes while a run is in progress ───────
#
# Runs take hours and the app stays usable while they do. The pipeline's
# copy of what the patient enters is the one it loaded when the run began.


def _symptom_summary(symptoms: list) -> list[dict]:
    return [
        {
            "name": symptom["symptom_name"],
            "archived": bool(symptom.get("archived")),
            "episodes": [e["description"] for e in symptom.get("episodes", [])],
            "counters": [c["doctor_claim"] for c in symptom.get("counter_definitions", [])],
        }
        for symptom in symptoms
    ]


def test_symptoms_changed_during_a_run_are_kept(monkeypatch, tmp_path):
    app_module, vault, profile_id = _configure_app(
        monkeypatch, tmp_path, _saved_profile()
    )
    client = app_module.app.test_client()
    headache = client.post(
        "/api/symptoms", json={"symptom_name": "Synthetic headache"}
    ).get_json()["symptom_id"]
    nausea = client.post(
        "/api/symptoms", json={"symptom_name": "Synthetic nausea"}
    ).get_json()["symptom_id"]
    earlier = client.post(f"/api/symptoms/{headache}/episodes", json={
        "description": "Synthetic episode before the run",
    }).get_json()["episode_id"]
    app_module._save_profile_to_vault()  # into the saved profile the run reads

    def patient_updates_symptoms():
        client.post("/api/symptoms", json={"symptom_name": "Synthetic dizziness"})
        client.post(f"/api/symptoms/{headache}/episodes", json={
            "description": "Synthetic episode during the run", "intensity": "high",
        })
        client.delete(f"/api/symptoms/{headache}/episodes/{earlier}")
        client.post(f"/api/symptoms/{headache}/counter", json={"doctor_claim": "stress"})
        client.patch(f"/api/symptoms/{headache}/archive")
        client.delete(f"/api/symptoms/{nausea}")

    _stub_slow_passes(monkeypatch, during_extraction=patient_updates_symptoms)

    _run_analysis_to_completion(app_module, tmp_path)

    expected = [
        {
            "name": "Synthetic headache",
            "archived": True,
            "episodes": ["Synthetic episode during the run"],
            "counters": ["stress"],
        },
        {"name": "Synthetic dizziness", "archived": False, "episodes": [], "counters": []},
    ]
    saved = vault.load_profile(profile_id)
    assert _symptom_summary(client.get("/api/symptoms").get_json()) == expected
    assert _symptom_summary(saved["clinical_timeline"]["symptoms"]) == expected
    assert _medication_names(saved) == ["Synthetic Medication", "Synthetic New Finding"]


def test_visit_prep_changed_during_a_run_is_kept(monkeypatch, tmp_path):
    app_module, vault, profile_id = _configure_app(
        monkeypatch, tmp_path, _saved_profile()
    )
    client = app_module.app.test_client()
    client.post("/api/findings/dismiss", json={"title": "Synthetic pattern A"})

    def patient_updates_visit_prep():
        client.post("/api/questions", json={
            "question": "Could the synthetic pattern explain my fatigue?",
        })
        client.post("/api/findings/restore", json={"title": "Synthetic pattern A"})
        client.post("/api/findings/dismiss", json={"title": "Synthetic pattern B"})

    _stub_slow_passes(monkeypatch, during_extraction=patient_updates_visit_prep)

    _run_analysis_to_completion(app_module, tmp_path)

    shown_questions = client.get("/api/questions").get_json()
    shown_dismissed = client.get("/api/findings/dismissed").get_json()["dismissed"]
    saved = vault.load_profile(profile_id)
    assert [q["question"] for q in shown_questions] == [
        "Could the synthetic pattern explain my fatigue?",
    ]
    assert [d["title"] for d in shown_dismissed] == ["Synthetic pattern B"]
    assert [q["question"] for q in saved["analysis"]["questions_for_doctor"]] == [
        "Could the synthetic pattern explain my fatigue?",
    ]
    assert [d["title"] for d in saved["analysis"]["dismissed_findings"]] == [
        "Synthetic pattern B",
    ]
    assert _medication_names(saved) == ["Synthetic Medication", "Synthetic New Finding"]


def test_location_set_during_a_run_is_kept(monkeypatch, tmp_path):
    app_module, vault, profile_id = _configure_app(
        monkeypatch, tmp_path, _saved_profile()
    )
    client = app_module.app.test_client()

    def patient_sets_location():
        client.post("/api/location", json={"location": "Synthetic County, ST"})

    _stub_slow_passes(monkeypatch, during_extraction=patient_sets_location)

    _run_analysis_to_completion(app_module, tmp_path)

    saved = vault.load_profile(profile_id)
    assert client.get("/api/location").get_json() == {"location": "Synthetic County, ST"}
    assert saved["demographics"]["location"] == "Synthetic County, ST"
    assert _medication_names(saved) == ["Synthetic Medication", "Synthetic New Finding"]


def _record_saves(monkeypatch, run_profile_id, saves: list):
    """From now on, keep a copy of each version of the profile written to disk.

    A crash leaves the vault holding whichever version was written last.
    """
    from src.encryption import EncryptedVault

    real_save = EncryptedVault.save_profile

    def save_and_record(self, profile_data, profile_id=None):
        real_save(self, profile_data, profile_id)
        if (profile_id or self.active_profile_id) == run_profile_id:
            saves.append(json.loads(json.dumps(profile_data, default=str)))

    monkeypatch.setattr(EncryptedVault, "save_profile", save_and_record)


class _NoWordFile:
    def generate(self, **kwargs):
        pass


def _report_pass_that_updates_an_insight(monkeypatch):
    """The real Pass 6, minus its local insight engines and the Word file.

    One insight comes back changed, so the pass checkpoints the profile.
    """
    import src.analysis.deep_insights as deep_insights
    from src.ui.pipeline import Pipeline

    def one_insight_changes(profile_data):
        profile_data["analysis"]["lab_trajectories"] = {
            "insight_type": "trajectories",
            "input_fingerprint": "synthetic-fingerprint",
            "data": {"trend": "synthetic"},
        }
        return True, {}

    monkeypatch.setattr(deep_insights, "compute_all_deep_insights", one_insight_changes)
    monkeypatch.setitem(sys.modules, "src.report.builder",
                        SimpleNamespace(ReportBuilder=_NoWordFile))
    return Pipeline._pass_6_report


def _patient_entries(profile: dict) -> dict:
    timeline = profile.get("clinical_timeline") or {}
    analysis = profile.get("analysis") or {}
    return {
        "symptoms": [s["symptom_name"] for s in timeline.get("symptoms", [])],
        "questions": [
            q["question"] if isinstance(q, dict) else q
            for q in analysis.get("questions_for_doctor", [])
        ],
        "dismissed": [d["title"] for d in analysis.get("dismissed_findings", [])],
        "location": (profile.get("demographics") or {}).get("location"),
        "readings": [
            (r["vital_type"], r["value"]) for r in profile.get("vitals_log", [])
        ],
    }


def test_every_save_after_a_change_made_during_a_run_keeps_it(monkeypatch, tmp_path):
    """A crash can come at any point of a run, so no save may undo the change."""
    app_module, vault, profile_id = _configure_app(
        monkeypatch, tmp_path, _saved_profile()
    )
    client = app_module.app.test_client()
    saves = []

    def patient_uses_the_app():
        client.post("/api/symptoms", json={"symptom_name": "Synthetic dizziness"})
        client.post("/api/questions", json={
            "question": "Could the synthetic pattern explain my fatigue?",
        })
        client.post("/api/findings/dismiss", json={"title": "Synthetic pattern"})
        client.post("/api/location", json={"location": "Synthetic County, ST"})
        client.post("/api/tracker/log", json={"vital_type": "heart_rate", "value": 72})
        _record_saves(monkeypatch, profile_id, saves)

    _stub_slow_passes(
        monkeypatch,
        during_extraction=patient_uses_the_app,
        report_pass=_report_pass_that_updates_an_insight(monkeypatch),
    )

    _run_analysis_to_completion(app_module, tmp_path)

    entries = {
        "symptoms": ["Synthetic dizziness"],
        "questions": ["Could the synthetic pattern explain my fatigue?"],
        "dismissed": ["Synthetic pattern"],
        "location": "Synthetic County, ST",
        "readings": [("heart_rate", 72.0)],
    }
    assert saves
    assert [_patient_entries(saved) for saved in saves] == [entries] * len(saves)
    final = vault.load_profile(profile_id)
    assert _medication_names(final) == ["Synthetic Medication", "Synthetic New Finding"]
    assert final["analysis"]["lab_trajectories"]["data"] == {"trend": "synthetic"}


# ── A run belongs to the profile it started on ────────────────
#
# The run's results go into the profile the patient has open, so nothing may
# switch or wipe that profile until the run ends.


def _run_seen_by_the_app(monkeypatch, app_module):
    """Let the app see the run, which these tests drive on their own thread."""
    monkeypatch.setattr(app_module, "_pipeline_thread", threading.current_thread())


def test_a_profile_cannot_be_created_during_a_run(monkeypatch, tmp_path):
    app_module, vault, profile_id = _configure_app(
        monkeypatch, tmp_path, _saved_profile()
    )
    client = app_module.app.test_client()
    responses = []

    def patient_starts_another_profile():
        responses.append(
            client.post("/api/profiles", json={"name": "Another synthetic patient"})
        )

    _stub_slow_passes(monkeypatch, during_extraction=patient_starts_another_profile)
    _run_seen_by_the_app(monkeypatch, app_module)

    app_module._run_pipeline([tmp_path / RECORD])

    assert responses[0].status_code == 409
    assert responses[0].get_json() == {
        "error": "Cannot create a profile while analysis is running"
    }
    assert app_module._pipeline_progress["pass"] == "complete"
    assert [p["id"] for p in vault.list_profiles()] == [profile_id]
    assert app_module._active_profile_id == profile_id
    findings = ["Synthetic Medication", "Synthetic New Finding"]
    assert _medication_names(app_module._profile_data) == findings
    assert _medication_names(vault.load_profile(profile_id)) == findings


def test_the_vault_cannot_be_reset_during_a_run(monkeypatch, tmp_path):
    app_module, vault, profile_id = _configure_app(
        monkeypatch, tmp_path, _saved_profile()
    )
    client = app_module.app.test_client()
    responses = []

    def patient_resets_the_vault():
        responses.append(client.post("/api/vault/reset"))

    _stub_slow_passes(monkeypatch, during_extraction=patient_resets_the_vault)
    _run_seen_by_the_app(monkeypatch, app_module)

    app_module._run_pipeline([tmp_path / RECORD])

    assert responses[0].status_code == 409
    assert responses[0].get_json() == {
        "error": "Cannot reset the vault while analysis is running"
    }
    assert app_module._pipeline_progress["pass"] == "complete"
    assert app_module._passphrase == PASSPHRASE
    assert app_module._active_profile_id == profile_id
    assert [p["id"] for p in vault.list_profiles()] == [profile_id]
    assert _medication_names(vault.load_profile(profile_id)) == [
        "Synthetic Medication", "Synthetic New Finding",
    ]


def test_a_run_keeps_to_the_profile_it_started_on(monkeypatch, tmp_path):
    """Should another profile ever become active mid-run, nothing mixes.

    Every way to switch profiles is refused during a run, so this test
    switches the app's state directly.
    """
    app_module, vault, profile_id = _configure_app(
        monkeypatch, tmp_path, _saved_profile()
    )
    client = app_module.app.test_client()
    other_id = vault.create_profile("Another synthetic patient")

    def another_profile_becomes_active():
        monkeypatch.setattr(app_module, "_active_profile_id", other_id)
        monkeypatch.setattr(app_module, "_profile_data", {})
        client.post("/api/symptoms", json={"symptom_name": "Another patient's symptom"})

    _stub_slow_passes(monkeypatch, during_extraction=another_profile_becomes_active)

    _run_analysis_to_completion(app_module, tmp_path)

    saved = vault.load_profile(profile_id)
    other = app_module._profile_data
    assert saved["clinical_timeline"]["symptoms"] == []
    assert _medication_names(saved) == ["Synthetic Medication", "Synthetic New Finding"]
    assert [s["symptom_name"] for s in other["clinical_timeline"]["symptoms"]] == [
        "Another patient's symptom",
    ]
    assert _medication_names(other) == []
    assert _medication_names(vault.load_profile(other_id) or {}) == []


# ── A saved profile the run cannot read is never overwritten ──


def _make_the_vault_file_undecryptable(tmp_path, profile_id):
    (tmp_path / "profiles" / f"{profile_id}.enc").write_bytes(
        b"not an encrypted profile"
    )


@pytest.mark.parametrize(
    "saved, damage",
    [
        # A crash mid-write or a disk error leaves bytes that will not decrypt.
        (_saved_profile(), _make_the_vault_file_undecryptable),
        # Data another schema version accepted but this one rejects:
        # a lab saved without provenance.
        ({"clinical_timeline": {"labs": [{"name": "Synthetic Lab", "value": "1"}]}},
         None),
    ],
    ids=["file will not decrypt", "data the model rejects"],
)
def test_unreadable_saved_profile_stops_the_run_and_changes_nothing(
    monkeypatch, tmp_path, saved, damage,
):
    app_module, vault, profile_id = _configure_app(monkeypatch, tmp_path, saved)
    if damage:
        damage(tmp_path, profile_id)
    vault_file = tmp_path / "profiles" / f"{profile_id}.enc"
    vault_bytes = vault_file.read_bytes()
    shown = deepcopy(app_module._profile_data)
    extraction_ran = []
    _stub_slow_passes(
        monkeypatch, during_extraction=lambda: extraction_ran.append(True)
    )

    app_module._run_pipeline([tmp_path / RECORD])

    assert extraction_ran == []
    assert vault_file.read_bytes() == vault_bytes
    assert app_module._profile_data == shown
    errors = [
        event["message"]
        for event in app_module._pipeline_progress["terminal_log"]
        if event.get("pass") == "error"
    ]
    assert errors
    assert all("nothing was changed" in message.lower() for message in errors)


# ── Consumers of the newly loadable data ──────────────────────


def test_report_lists_saved_question_objects_and_legacy_strings(tmp_path):
    pytest.importorskip("docx")
    from docx import Document

    from src.report.builder import ReportBuilder

    profile = PatientProfile.model_validate({"analysis": {"questions_for_doctor": [
        {
            "question": "Could the synthetic pattern explain my fatigue?",
            "context": "Cross-disciplinary finding: synthetic pattern.",
            "priority": "high",
            "source": "cross_disciplinary",
        },
        "Is the synthetic legacy question still relevant?",
    ]}})

    output = tmp_path / "questions.docx"
    ReportBuilder().generate(profile, output)
    lines = [paragraph.text for paragraph in Document(str(output)).paragraphs]

    assert "1. Could the synthetic pattern explain my fatigue?" in lines
    assert "2. Is the synthetic legacy question still relevant?" in lines


class _PassThroughRedactor:
    """Presidio has its own tests; these check what is handed to it."""

    _presidio_available = True

    def __init__(self, db=None):
        pass

    def redact_dict(self, data, source_file="unknown"):
        return data

    def redact(self, text, source_file="unknown"):
        return text

    def get_redaction_summary(self):
        return {}


def test_tracker_readings_stay_out_of_the_redacted_cloud_copy(monkeypatch, tmp_path):
    import src.privacy.redactor as redactor_module
    from src.ui.pipeline import Pipeline

    monkeypatch.setattr(redactor_module, "PIIRedactor", _PassThroughRedactor)
    pipeline = Pipeline(tmp_path, PASSPHRASE)
    pipeline._profile = PatientProfile.model_validate(
        {**_saved_profile(), "vitals_log": [READING]}
    )

    assert pipeline._pass_1_5_redaction() is True

    cloud_copy = pipeline._redacted_profile_dict
    assert "vitals_log" not in cloud_copy
    assert [m["name"] for m in cloud_copy["clinical_timeline"]["medications"]] == [
        "Synthetic Medication",
    ]


def test_doctor_questions_stay_out_of_the_redacted_cloud_copy(monkeypatch, tmp_path):
    """Free text the patient types: keeping it must not start sending it."""
    import src.privacy.redactor as redactor_module
    from src.ui.pipeline import Pipeline

    monkeypatch.setattr(redactor_module, "PIIRedactor", _PassThroughRedactor)
    pipeline = Pipeline(tmp_path, PASSPHRASE)
    pipeline._profile = PatientProfile.model_validate({
        **_saved_profile(),
        "analysis": {
            "questions_for_doctor": [
                {"question": "Is the synthetic dose right?", "source": "user"},
                "Is the synthetic legacy question still relevant?",
            ],
            "flags": [{
                "category": "lab_threshold",
                "title": "Synthetic flag",
                "description": "A finding of the analysis, not typed by anyone.",
                "severity": "low",
            }],
        },
    })

    assert pipeline._pass_1_5_redaction() is True

    cloud_copy = pipeline._redacted_profile_dict
    assert "questions_for_doctor" not in cloud_copy["analysis"]
    assert [f["title"] for f in cloud_copy["analysis"]["flags"]] == ["Synthetic flag"]
    assert len(pipeline._profile.analysis.questions_for_doctor) == 2


def test_tracker_readings_stay_out_of_the_refreshed_cloud_copy(monkeypatch, tmp_path):
    """Pass 2 re-redacts the profile; Pass 3-4 must still not see the tracker."""
    from src.ui.pipeline import Pipeline

    sent_to_deep_research = []

    class FakeFallback:
        def __init__(self, api_key):
            pass

        @staticmethod
        def chunk_redacted_text(text, chunk_chars):
            return [text]

        def extract(self, redacted_text, source_file):
            return {"medications": [Medication(
                name="Synthetic New Finding",
                provenance=Provenance(source_file=source_file),
            )]}

    class FakeDeepResearch:
        def __init__(self, api_key):
            pass

        def analyze(self, profile_summary, queries):
            sent_to_deep_research.append(json.loads(profile_summary))
            return {"connections": [], "flags": [], "literature": []}

    class FakeCommunity:
        def __init__(self, api_key):
            pass

        def search(self, medications, diagnoses):
            return []

    monkeypatch.setitem(sys.modules, "src.analysis.gemini_fallback",
                        SimpleNamespace(GeminiFallback=FakeFallback))
    monkeypatch.setitem(sys.modules, "src.analysis.deep_research",
                        SimpleNamespace(DeepResearch=FakeDeepResearch))
    monkeypatch.setitem(sys.modules, "src.analysis.community_insights",
                        SimpleNamespace(CommunityInsights=FakeCommunity))

    pipeline = Pipeline(tmp_path, PASSPHRASE)
    pipeline._profile = PatientProfile.model_validate(
        {**_saved_profile(), "vitals_log": [READING]}
    )
    pipeline._vault = SimpleNamespace(get_api_key=lambda provider: "gemini-key")
    pipeline._redacted_profile_dict = {"clinical_timeline": {}, "analysis": {}}
    pipeline._redacted_fallback_documents = [
        {"source_file": RECORD, "redacted_text": "synthetic text"},
    ]
    pipeline._redactor = _PassThroughRedactor()
    pipeline._publish_profile_snapshot = lambda: None

    pipeline._pass_2_4_cloud_analysis()

    assert len(sent_to_deep_research) == 1
    assert "vitals_log" not in sent_to_deep_research[0]
    assert [
        m["name"] for m in sent_to_deep_research[0]["clinical_timeline"]["medications"]
    ] == ["Synthetic Medication", "Synthetic New Finding"]
