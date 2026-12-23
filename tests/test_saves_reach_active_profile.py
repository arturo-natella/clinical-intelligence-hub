"""Symptom, doctor-question and location saves reach the open profile.

These routes built a vault without the active profile id, so they wrote the
single-file ``patient_profile.enc`` of the pre-profile era. The open profile
never received the edit: an analysis run dropped it, and the next unlock
migrated the file into a second profile called "My Records".

Every record here is synthetic and every vault is a scratch vault.
"""

import pytest

from test_saved_data_survives_analysis import (
    PASSPHRASE,
    _configure_app,
    _run_analysis_to_completion,
    _saved_profile,
    _stub_slow_passes,
)

LEGACY_FILE = "patient_profile.enc"

QUESTION = {
    "question": "Could the synthetic pattern explain my fatigue?",
    "context": "Cross-disciplinary finding: synthetic pattern.",
    "priority": "high",
    "source": "cross_disciplinary",
}


def _ok(response):
    assert response.status_code < 300, response.get_json()
    return response.get_json()


def _restart_and_unlock(monkeypatch, app_module):
    """A new server process: nothing is open until the patient unlocks."""
    monkeypatch.delenv("MEDPREP_SKIP_PASSPHRASE", raising=False)
    for name, value in (
        ("_passphrase", None),
        ("_profile_data", None),
        ("_active_profile_id", None),
        ("_demo_mode", False),
        ("_profile_data_before_demo", None),
        ("_demo_was_persisted", False),
    ):
        monkeypatch.setattr(app_module, name, value)
    return _ok(app_module.app.test_client().post(
        "/api/unlock", json={"passphrase": PASSPHRASE},
    ))


# ── What the patient does ─────────────────────────────────────


def _new_symptom(client, name="Synthetic headache"):
    return _ok(client.post("/api/symptoms", json={"symptom_name": name}))["symptom_id"]


def add_symptom(client):
    _new_symptom(client)


def archive_symptom(client):
    _ok(client.patch(f"/api/symptoms/{_new_symptom(client)}/archive"))


def restore_archived_symptom(client):
    archive_symptom(client)
    _new_symptom(client)  # the same name brings the archived symptom back


def delete_symptom(client):
    _new_symptom(client, "Synthetic kept symptom")
    _ok(client.delete(f"/api/symptoms/{_new_symptom(client)}"))


def log_episode(client):
    _ok(client.post(
        f"/api/symptoms/{_new_symptom(client)}/episodes",
        json={"episode_date": "2026-11-02", "description": "Synthetic episode"},
    ))


def delete_episode(client):
    episodes = f"/api/symptoms/{_new_symptom(client)}/episodes"
    _ok(client.post(episodes, json={"description": "Synthetic kept episode"}))
    deleted = _ok(client.post(episodes, json={"description": "Synthetic deleted episode"}))
    _ok(client.delete(f"{episodes}/{deleted['episode_id']}"))


def _new_counter(client, symptom_id):
    return _ok(client.post(
        f"/api/symptoms/{symptom_id}/counter",
        json={"doctor_claim": "stress", "measure_type": "scale"},
    ))["counter_id"]


def add_counter(client):
    _new_counter(client, _new_symptom(client))


def archive_counter(client):
    symptom_id = _new_symptom(client)
    counter_id = _new_counter(client, symptom_id)
    _ok(client.put(f"/api/symptoms/{symptom_id}/counter/{counter_id}"))


def add_doctor_question(client):
    _ok(client.post("/api/questions", json=QUESTION))


def set_location(client):
    _ok(client.post("/api/location", json={"location": "Synthetic County, ZZ"}))


# ── What the saved profile holds afterwards ──────────────────


def _symptoms(profile):
    return [
        (
            symptom["symptom_name"],
            symptom.get("archived", False),
            [episode.get("description") for episode in symptom.get("episodes", [])],
            [
                (counter["doctor_claim"], counter.get("archived", False))
                for counter in symptom.get("counter_definitions", [])
            ],
        )
        for symptom in (profile.get("clinical_timeline") or {}).get("symptoms", [])
    ]


def _questions(profile):
    return [
        entry["question"] if isinstance(entry, dict) else entry
        for entry in (profile.get("analysis") or {}).get("questions_for_doctor", [])
    ]


def _location(profile):
    return (profile.get("demographics") or {}).get("location")


EDITS = [
    pytest.param(add_symptom, _symptoms,
                 [("Synthetic headache", False, [], [])],
                 id="add a symptom"),
    pytest.param(archive_symptom, _symptoms,
                 [("Synthetic headache", True, [], [])],
                 id="archive a symptom"),
    pytest.param(restore_archived_symptom, _symptoms,
                 [("Synthetic headache", False, [], [])],
                 id="restore an archived symptom"),
    pytest.param(delete_symptom, _symptoms,
                 [("Synthetic kept symptom", False, [], [])],
                 id="delete a symptom"),
    pytest.param(log_episode, _symptoms,
                 [("Synthetic headache", False, ["Synthetic episode"], [])],
                 id="log an episode"),
    pytest.param(delete_episode, _symptoms,
                 [("Synthetic headache", False, ["Synthetic kept episode"], [])],
                 id="delete an episode"),
    pytest.param(add_counter, _symptoms,
                 [("Synthetic headache", False, [], [("stress", False)])],
                 id="add a counter"),
    pytest.param(archive_counter, _symptoms,
                 [("Synthetic headache", False, [], [("stress", True)])],
                 id="archive a counter"),
    pytest.param(add_doctor_question, _questions,
                 ["Could the synthetic pattern explain my fatigue?"],
                 id="add a doctor question"),
    pytest.param(set_location, _location,
                 "Synthetic County, ZZ",
                 id="set the location"),
]


# ── The edit lands in the open profile and stays there ───────


@pytest.mark.parametrize("edit, view, expected", EDITS)
def test_edit_is_saved_into_the_open_profile(
    monkeypatch, tmp_path, edit, view, expected,
):
    app_module, vault, profile_id = _configure_app(
        monkeypatch, tmp_path, _saved_profile()
    )

    edit(app_module.app.test_client())

    assert view(vault.load_profile(profile_id)) == expected
    assert not (tmp_path / LEGACY_FILE).exists()


@pytest.mark.parametrize("edit, view, expected", EDITS)
def test_edit_is_shown_after_a_restart_and_unlock(
    monkeypatch, tmp_path, edit, view, expected,
):
    app_module, vault, profile_id = _configure_app(
        monkeypatch, tmp_path, _saved_profile()
    )
    edit(app_module.app.test_client())

    unlocked = _restart_and_unlock(monkeypatch, app_module)

    # One profile, opened automatically: no second "My Records" copy.
    assert [profile["id"] for profile in unlocked["profiles"]] == [profile_id]
    assert unlocked["active_profile_id"] == profile_id
    assert view(app_module._profile_data) == expected


@pytest.mark.parametrize("edit, view, expected", EDITS)
def test_edit_survives_an_analysis_run(monkeypatch, tmp_path, edit, view, expected):
    app_module, vault, profile_id = _configure_app(
        monkeypatch, tmp_path, _saved_profile()
    )
    edit(app_module.app.test_client())
    _stub_slow_passes(monkeypatch)

    _run_analysis_to_completion(app_module, tmp_path)

    assert view(app_module._profile_data) == expected
    assert view(vault.load_profile(profile_id)) == expected


@pytest.mark.parametrize(
    "edit", [pytest.param(param.values[0], id=param.id) for param in EDITS]
)
def test_sample_patient_edits_are_never_saved(monkeypatch, tmp_path, edit):
    app_module, vault, profile_id = _configure_app(
        monkeypatch, tmp_path, _saved_profile()
    )
    monkeypatch.setattr(app_module, "_profile_data_before_demo", None)
    client = app_module.app.test_client()
    saved_file = tmp_path / "profiles" / f"{profile_id}.enc"
    saved_bytes = saved_file.read_bytes()
    _ok(client.post("/api/demo-data"))

    edit(client)

    assert saved_file.read_bytes() == saved_bytes
    assert not (tmp_path / LEGACY_FILE).exists()


# ── Monitoring reads the profile the app opens ───────────────


def _monitored_medications(data_dir):
    from src.monitoring.scheduler import MonitoringScheduler

    scheduler = MonitoringScheduler(data_dir, PASSPHRASE)
    scheduler._load_profile()
    if scheduler._profile is None:
        return None
    return [m.name for m in scheduler._profile.clinical_timeline.medications]


def _vault_with_profiles(data_dir, *names):
    from src.encryption import EncryptedVault

    vault = EncryptedVault(data_dir, PASSPHRASE)
    for name in names:
        vault.save_profile(_saved_profile(), vault.create_profile(name))
    return vault


def test_monitoring_reads_the_patient_profile(tmp_path):
    _vault_with_profiles(tmp_path, "Monitoring test")

    assert _monitored_medications(tmp_path) == ["Synthetic Medication"]


def test_monitoring_never_guesses_between_profiles(tmp_path):
    # The app opens neither of two profiles on its own; neither does monitoring.
    _vault_with_profiles(tmp_path, "Synthetic patient A", "Synthetic patient B")

    assert _monitored_medications(tmp_path) is None


def test_monitoring_still_reads_a_vault_saved_before_profiles(tmp_path):
    # A vault nobody has unlocked since the multi-profile update.
    _vault_with_profiles(tmp_path).save_profile(_saved_profile())

    assert _monitored_medications(tmp_path) == ["Synthetic Medication"]
