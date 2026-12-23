"""Stray copies of a profile are folded back into it, never deleted.

Older saves wrote the whole open profile to the single-file vault of the
pre-profile era, and every unlock migrated that file into a new profile
called "My Records". These copies hold real edits the open profile lacks.
Folding adds what is missing; it never removes or rewrites what is there.

Every record here is synthetic.
"""

import json
import sqlite3

import pytest

from src.profile_recovery import (
    fold_stray_copies,
    fold_stray_copy,
    holds_sample_records,
    holds_same_records,
    results_stay_visible,
)

PASSPHRASE = "profile-recovery-test"


def _symptom(symptom_id, *, episodes=(), counters=(), archived=False):
    return {
        "symptom_id": symptom_id,
        "symptom_name": f"Synthetic symptom {symptom_id}",
        "episodes": [{"episode_id": e, "description": f"episode {e}"} for e in episodes],
        "counter_definitions": [
            {"counter_id": c, "doctor_claim": f"claim {c}", "measure_type": "scale"}
            for c in counters
        ],
        "archived": archived,
    }


def _reading(reading_id):
    return {"id": reading_id, "vital_type": "heart_rate", "value": 70.0}


def _profile(*, symptoms=(), readings=(), questions=(), location=None,
             medications=(), dismissed=(), updated_at=None, model_id=None,
             processed=()):
    profile = {
        "demographics": {"location": location},
        "clinical_timeline": {
            "symptoms": list(symptoms),
            "medications": [
                {"name": name, "provenance": {"source_file": "synthetic.pdf"}}
                for name in medications
            ],
        },
        "analysis": {
            "questions_for_doctor": list(questions),
            "dismissed_findings": [
                {"key": key, "kind": "cross_disciplinary", "title": key}
                for key in dismissed
            ],
        },
        "vitals_log": list(readings),
        "processed_files": [{"sha256_hash": digest} for digest in processed],
    }
    if updated_at:
        profile["updated_at"] = updated_at
    if model_id:
        profile["profile_id"] = model_id
    return profile


def _symptom_ids(profile):
    return [s["symptom_id"] for s in profile["clinical_timeline"]["symptoms"]]


# ── What folding adds ─────────────────────────────────────────


def test_symptoms_missing_from_the_profile_are_added():
    profile = _profile(symptoms=[_symptom("s1")])
    stray = _profile(symptoms=[_symptom("s1"), _symptom("s2")])

    merged, added = fold_stray_copy(profile, stray)

    assert _symptom_ids(merged) == ["s1", "s2"]
    assert added["symptoms"] == 1


def test_episodes_and_counters_missing_from_a_shared_symptom_are_added():
    profile = _profile(symptoms=[_symptom("s1", episodes=["e1"])])
    stray = _profile(symptoms=[_symptom("s1", episodes=["e1", "e2"], counters=["c1"])])

    merged, added = fold_stray_copy(profile, stray)

    (symptom,) = merged["clinical_timeline"]["symptoms"]
    assert [e["episode_id"] for e in symptom["episodes"]] == ["e1", "e2"]
    assert [c["counter_id"] for c in symptom["counter_definitions"]] == ["c1"]
    assert (added["episodes"], added["counters"]) == (1, 1)


def test_readings_and_doctor_questions_missing_from_the_profile_are_added():
    profile = _profile(
        readings=[_reading("r1")],
        questions=["Is the synthetic legacy question still relevant?"],
    )
    stray = _profile(
        readings=[_reading("r1"), _reading("r2")],
        questions=[
            "is the synthetic legacy question still relevant? ",
            {"question": "Could the synthetic pattern explain my fatigue?",
             "priority": "high"},
        ],
    )

    merged, added = fold_stray_copy(profile, stray)

    assert [r["id"] for r in merged["vitals_log"]] == ["r1", "r2"]
    assert merged["analysis"]["questions_for_doctor"] == [
        "Is the synthetic legacy question still relevant?",
        {"question": "Could the synthetic pattern explain my fatigue?",
         "priority": "high"},
    ]
    assert (added["readings"], added["questions"]) == (1, 1)


def test_location_fills_a_gap_but_never_replaces_one():
    stray = _profile(location="Synthetic County, ZZ")

    filled, added = fold_stray_copy(_profile(), stray)
    kept, not_added = fold_stray_copy(_profile(location="Other County, ZZ"), stray)

    assert filled["demographics"]["location"] == "Synthetic County, ZZ"
    assert kept["demographics"]["location"] == "Other County, ZZ"
    assert (added["location"], not_added["location"]) == (1, 0)


def test_nothing_in_the_profile_is_removed_or_rewritten():
    profile = _profile(
        symptoms=[_symptom("s1", episodes=["e1"], archived=True)],
        readings=[_reading("r1")],
        questions=["Synthetic question only in the profile?"],
    )
    stray = _profile(symptoms=[_symptom("s1", archived=False)])

    merged, added = fold_stray_copy(profile, stray)

    assert merged == profile
    assert sum(added.values()) == 0


def test_the_inputs_are_left_unchanged():
    profile = _profile(symptoms=[_symptom("s1")])
    stray = _profile(symptoms=[_symptom("s1", episodes=["e1"]), _symptom("s2")])
    before = (repr(profile), repr(stray))

    fold_stray_copy(profile, stray)

    assert (repr(profile), repr(stray)) == before


# ── Which copy's analysis results are shown ───────────────────


def test_results_come_from_the_copy_analysed_last():
    profile = _profile(
        symptoms=[_symptom("s1")], medications=["Synthetic Older Result"],
        updated_at="2026-10-01T09:00:00",
    )
    stray = _profile(
        symptoms=[_symptom("s2")], medications=["Synthetic Newer Result"],
        updated_at="2026-10-05T09:00:00",
    )

    merged, _ = fold_stray_copy(profile, stray)

    assert [m["name"] for m in merged["clinical_timeline"]["medications"]] == [
        "Synthetic Newer Result",
    ]
    assert sorted(_symptom_ids(merged)) == ["s1", "s2"]


def test_the_profile_keeps_its_results_when_the_copy_is_not_newer():
    profile = _profile(medications=["Synthetic Profile Result"],
                       updated_at="2026-10-05T09:00:00")
    stray = _profile(medications=["Synthetic Copy Result"],
                     updated_at="2026-10-05T09:00:00")

    merged, _ = fold_stray_copy(profile, stray)

    assert [m["name"] for m in merged["clinical_timeline"]["medications"]] == [
        "Synthetic Profile Result",
    ]


def test_findings_set_aside_only_in_the_copy_are_shown_again():
    # Union would hide a finding the patient may have brought back.
    profile = _profile(dismissed=["kept aside"], updated_at="2026-10-01T09:00:00")
    stray = _profile(dismissed=["kept aside", "only in copy"],
                     updated_at="2026-10-05T09:00:00")

    merged, _ = fold_stray_copy(profile, stray)

    assert [d["key"] for d in merged["analysis"]["dismissed_findings"]] == [
        "kept aside",
    ]


def test_results_stay_visible_only_if_the_shown_copy_analysed_every_file():
    older = dict(updated_at="2026-10-01T09:00:00")
    newer = dict(updated_at="2026-10-05T09:00:00")

    # The newer copy re-analysed everything the older one had, and more.
    assert results_stay_visible(
        _profile(processed=["hash-1"], **older),
        _profile(processed=["hash-1", "hash-2"], **newer),
    )
    # The older copy analysed a file the newer one never saw.
    assert not results_stay_visible(
        _profile(processed=["hash-1", "hash-3"], **older),
        _profile(processed=["hash-1", "hash-2"], **newer),
    )
    assert not results_stay_visible(
        _profile(processed=["hash-1", "hash-2"], **newer),
        _profile(processed=["hash-3"], **older),
    )


# ── When a copy is known to hold the same records ─────────────


def test_shared_record_ids_show_the_copy_holds_the_same_records():
    base = _profile(symptoms=[_symptom("s1", episodes=["e1"])],
                    readings=[_reading("r1")], model_id="model-1",
                    processed=["hash-1"])

    assert holds_same_records(base, _profile(symptoms=[_symptom("s1")]))
    assert holds_same_records(base, _profile(symptoms=[_symptom("s9", episodes=["e1"])]))
    assert holds_same_records(base, _profile(readings=[_reading("r1")]))
    assert holds_same_records(base, _profile(model_id="model-1"))
    assert holds_same_records(base, _profile(processed=["hash-1"]))


def test_without_a_shared_record_id_the_copy_is_not_assumed_to_match():
    base = _profile(symptoms=[_symptom("s1")], readings=[_reading("r1")],
                    questions=["Synthetic shared question?"], location="Synthetic County, ZZ",
                    medications=["Synthetic Medication"])
    other = _profile(symptoms=[_symptom("s2")], readings=[_reading("r2")],
                     questions=["Synthetic shared question?"], location="Synthetic County, ZZ",
                     medications=["Synthetic Medication"])

    assert not holds_same_records(base, other)
    # An empty profile proves nothing either: it may belong to someone else.
    assert not holds_same_records(_profile(), other)


def test_a_copy_holding_sample_patient_records_is_recognised():
    sample = _profile(symptoms=[_symptom("sym-sample")], medications=["Sample Medication"])
    sample["clinical_timeline"]["medications"][0].pop("provenance")

    with_sample_symptom = _profile(symptoms=[_symptom("s1"), _symptom("sym-sample")])
    with_sample_medication = _profile(medications=["Synthetic Medication"])
    with_sample_medication["clinical_timeline"]["medications"].append(
        {"name": "Sample Medication"}
    )

    assert holds_sample_records(with_sample_symptom, sample)
    assert holds_sample_records(with_sample_medication, sample)
    assert not holds_sample_records(_profile(symptoms=[_symptom("s1")]), sample)


# ── Folding the copies an older release left in the vault ─────


SAMPLE = _profile(symptoms=[_symptom("sym-sample")])


def _vault(tmp_path):
    from src.encryption import EncryptedVault

    return EncryptedVault(tmp_path, PASSPHRASE)


def _patient_vault(tmp_path, saved, copy):
    """The patient's profile, plus the copy the old symptom saver wrote."""
    vault = _vault(tmp_path)
    profile_id = vault.create_profile("Synthetic patient")
    vault.save_profile(saved, profile_id)
    vault.save_profile(copy)  # no active profile id: the single-file vault
    return vault, profile_id


def _backups(tmp_path):
    folder = tmp_path / "profiles" / "recovered"
    return sorted(p.name.split("-", 2)[-1] for p in folder.iterdir()) if folder.exists() else []


SAVED = _profile(symptoms=[_symptom("s1")])
COPY = _profile(symptoms=[_symptom("s1"), _symptom("s2")])


def test_a_leftover_single_file_copy_is_folded_into_the_profile(tmp_path):
    vault, profile_id = _patient_vault(tmp_path, SAVED, COPY)

    assert fold_stray_copies(vault, SAMPLE) == 1

    assert [p["id"] for p in vault.list_profiles()] == [profile_id]
    assert _symptom_ids(vault.load_profile(profile_id)) == ["s1", "s2"]
    assert not (tmp_path / "patient_profile.enc").exists()
    assert _backups(tmp_path) == ["patient_profile.enc"]


def test_a_my_records_copy_and_its_migration_backup_are_folded(tmp_path):
    vault, profile_id = _patient_vault(tmp_path, SAVED, COPY)
    copy_id = vault.migrate_legacy_profile()  # what each unlock used to do
    assert {p["name"] for p in vault.list_profiles()} == {"Synthetic patient", "My Records"}

    assert fold_stray_copies(vault, SAMPLE) == 2

    assert [p["id"] for p in vault.list_profiles()] == [profile_id]
    assert _symptom_ids(vault.load_profile(profile_id)) == ["s1", "s2"]
    assert not (tmp_path / "patient_profile.enc.migrated").exists()
    assert _backups(tmp_path) == [f"{copy_id}.enc", "patient_profile.enc.migrated"]


def test_nothing_is_folded_while_the_alerts_cannot_move_along(tmp_path):
    """Nobody would see them any more. The next unlock tries again."""
    vault, profile_id = _patient_vault(tmp_path, SAVED, COPY)
    copy_id = vault.migrate_legacy_profile()
    (tmp_path / "cih.db").write_text("not a database")

    with pytest.raises(sqlite3.DatabaseError):
        fold_stray_copies(vault, SAMPLE)
    assert [p["id"] for p in vault.list_profiles()] == [profile_id, copy_id]
    assert _symptom_ids(vault.load_profile(profile_id)) == ["s1"]

    (tmp_path / "cih.db").unlink()
    assert fold_stray_copies(vault, SAMPLE) == 2


def test_backups_still_open_with_the_passphrase(tmp_path):
    from src.encryption import decrypt_data

    vault, _ = _patient_vault(tmp_path, SAVED, COPY)
    fold_stray_copies(vault, SAMPLE)

    (backup,) = (tmp_path / "profiles" / "recovered").iterdir()
    assert json.loads(decrypt_data(backup.read_bytes(), PASSPHRASE)) == COPY


def test_a_folded_copy_is_not_folded_again(tmp_path):
    vault, profile_id = _patient_vault(tmp_path, SAVED, COPY)
    fold_stray_copies(vault, SAMPLE)
    vault.save_profile(SAVED, profile_id)  # the patient deletes s2 again

    assert fold_stray_copies(vault, SAMPLE) == 0
    assert _symptom_ids(vault.load_profile(profile_id)) == ["s1"]


@pytest.mark.parametrize(
    "copy",
    [
        pytest.param(_profile(symptoms=[_symptom("s9")]), id="no shared record id"),
        pytest.param(_profile(symptoms=[_symptom("s1"), _symptom("sym-sample")]),
                     id="holds sample patient records"),
        pytest.param(_profile(symptoms=[_symptom("s1"), _symptom("s2")], processed=["hash-2"]),
                     id="its results cover a file the profile never analysed"),
    ],
)
def test_a_copy_that_may_not_be_the_patients_is_left_alone(tmp_path, copy):
    vault, profile_id = _patient_vault(tmp_path, SAVED, copy)
    legacy_bytes = (tmp_path / "patient_profile.enc").read_bytes()

    assert fold_stray_copies(vault, SAMPLE) == 0

    assert _symptom_ids(vault.load_profile(profile_id)) == ["s1"]
    assert (tmp_path / "patient_profile.enc").read_bytes() == legacy_bytes


def test_nothing_is_folded_while_several_profiles_could_own_the_copy(tmp_path):
    vault, profile_id = _patient_vault(tmp_path, SAVED, COPY)
    vault.save_profile(SAVED, vault.create_profile("Synthetic second patient"))

    assert fold_stray_copies(vault, SAMPLE) == 0
    assert (tmp_path / "patient_profile.enc").exists()


def test_a_copy_that_will_not_decrypt_is_left_in_place(tmp_path):
    vault, profile_id = _patient_vault(tmp_path, SAVED, COPY)
    (tmp_path / "patient_profile.enc").write_bytes(b"not an encrypted profile")

    assert fold_stray_copies(vault, SAMPLE) == 0
    assert (tmp_path / "patient_profile.enc").read_bytes() == b"not an encrypted profile"
    assert _symptom_ids(vault.load_profile(profile_id)) == ["s1"]


def test_with_only_my_records_profiles_the_oldest_one_is_kept(tmp_path):
    vault = _vault(tmp_path)
    vault.save_profile(SAVED)
    first_id = vault.migrate_legacy_profile()  # the designed pre-profile migration
    vault.save_profile(COPY)
    second_id = vault.migrate_legacy_profile()  # a stray copy, migrated again

    assert fold_stray_copies(vault, SAMPLE) == 2

    assert [p["id"] for p in vault.list_profiles()] == [first_id]
    assert _symptom_ids(vault.load_profile(first_id)) == ["s1", "s2"]
    assert _backups(tmp_path) == [f"{second_id}.enc", "patient_profile.enc.migrated"]


def _app(monkeypatch, tmp_path, passphrase=None):
    """The app on a scratch vault, as a freshly started server holds it."""
    import src.ui.app as app_module

    monkeypatch.delenv("MEDPREP_SKIP_PASSPHRASE", raising=False)
    monkeypatch.delenv("VAULT_PASSPHRASE", raising=False)
    for name, value in (
        ("DATA_DIR", tmp_path),
        ("UPLOAD_DIR", tmp_path / "uploads"),
        ("REPORTS_DIR", tmp_path / "reports"),
        ("_passphrase", passphrase),
        ("_profile_data", None),
        ("_active_profile_id", None),
        ("_pipeline_thread", None),
        ("_demo_mode", False),
        ("_profile_data_before_demo", None),
        ("_demo_was_persisted", False),
    ):
        monkeypatch.setattr(app_module, name, value)
    return app_module


# ── Opening the vault reunites the copies ─────────────────────


def _unlock_screen(monkeypatch, app_module):
    response = app_module.app.test_client().post(
        "/api/unlock", json={"passphrase": PASSPHRASE},
    )
    assert response.status_code == 200


def _launcher(monkeypatch, app_module):
    """What start.command does: export the passphrase, then start the server."""
    monkeypatch.setenv("VAULT_PASSPHRASE", PASSPHRASE)
    monkeypatch.setattr(app_module, "_recover_orphaned_pipeline_runs", lambda: None)
    monkeypatch.setattr(app_module, "_start_environmental_sync_worker", lambda: None)
    monkeypatch.setattr(app_module.app, "run", lambda **kwargs: None)
    app_module.run()


OPENERS = [
    pytest.param(_unlock_screen, id="unlock screen"),
    pytest.param(_launcher, id="start.command"),
]


def _listed(app_module):
    listed = app_module.app.test_client().get("/api/profiles").get_json()
    return sorted(p["name"] for p in listed["profiles"]), listed["active_profile_id"]


@pytest.mark.parametrize("open_vault", OPENERS)
def test_opening_the_vault_reunites_a_stray_copy_with_the_profile(
    monkeypatch, tmp_path, open_vault,
):
    app_module = _app(monkeypatch, tmp_path)
    vault, profile_id = _patient_vault(tmp_path, SAVED, COPY)

    open_vault(monkeypatch, app_module)

    assert _listed(app_module) == (["Synthetic patient"], profile_id)
    assert _symptom_ids(app_module._profile_data) == ["s1", "s2"]


@pytest.mark.parametrize("open_vault", OPENERS)
def test_after_opening_the_vault_saves_reach_the_profile(
    monkeypatch, tmp_path, open_vault,
):
    app_module = _app(monkeypatch, tmp_path)
    vault = _vault(tmp_path)
    profile_id = vault.create_profile("Synthetic patient")
    vault.save_profile(SAVED, profile_id)

    open_vault(monkeypatch, app_module)
    response = app_module.app.test_client().post(
        "/api/symptoms", json={"symptom_name": "Synthetic new symptom"},
    )

    assert response.status_code == 201
    assert [
        s["symptom_name"]
        for s in vault.load_profile(profile_id)["clinical_timeline"]["symptoms"]
    ] == ["Synthetic symptom s1", "Synthetic new symptom"]
    assert not (tmp_path / "patient_profile.enc").exists()


@pytest.mark.parametrize("open_vault", OPENERS)
def test_a_vault_saved_before_profiles_opens_as_my_records(
    monkeypatch, tmp_path, open_vault,
):
    app_module = _app(monkeypatch, tmp_path)
    _vault(tmp_path).save_profile(SAVED)

    open_vault(monkeypatch, app_module)

    names, active = _listed(app_module)
    assert names == ["My Records"] and active is not None
    assert _symptom_ids(app_module._profile_data) == ["s1"]


@pytest.mark.parametrize("open_vault", OPENERS)
def test_a_copy_that_may_not_be_the_patients_stays_its_own_profile(
    monkeypatch, tmp_path, open_vault,
):
    # Nothing proves it is the same person: shown separately, opened by choice.
    app_module = _app(monkeypatch, tmp_path)
    _patient_vault(tmp_path, SAVED, _profile(symptoms=[_symptom("s9")]))

    open_vault(monkeypatch, app_module)

    assert _listed(app_module) == (["My Records", "Synthetic patient"], None)


def test_sample_patient_records_never_join_the_profile(monkeypatch, tmp_path):
    app_module = _app(monkeypatch, tmp_path)
    sample_symptom = app_module._build_demo_profile()["clinical_timeline"]["symptoms"][0]
    copy = _profile(symptoms=[_symptom("s1"), _symptom("s2"), sample_symptom])
    vault, profile_id = _patient_vault(tmp_path, SAVED, copy)

    _unlock_screen(monkeypatch, app_module)

    assert _symptom_ids(vault.load_profile(profile_id)) == ["s1"]


def test_a_recovery_failure_never_blocks_unlock(monkeypatch, tmp_path):
    import src.profile_recovery as recovery

    def disk_failure(vault, sample):
        raise OSError("synthetic disk failure")

    monkeypatch.setattr(recovery, "fold_stray_copies", disk_failure)
    app_module = _app(monkeypatch, tmp_path)
    _patient_vault(tmp_path, SAVED, COPY)

    _unlock_screen(monkeypatch, app_module)

    assert app_module._passphrase == PASSPHRASE


# ── Deleting local data deletes every copy ───────────────────


@pytest.mark.parametrize("route", ["/api/session/clear", "/api/vault/reset"])
def test_deleting_local_data_leaves_no_copy_of_the_profile(monkeypatch, tmp_path, route):
    vault, _ = _patient_vault(tmp_path, SAVED, COPY)
    vault.migrate_legacy_profile()  # a "My Records" copy and its migration backup
    vault.save_profile(COPY)        # and a newer single-file copy
    app_module = _app(monkeypatch, tmp_path, passphrase=PASSPHRASE)

    assert app_module.app.test_client().post(route).status_code == 200

    leftovers = sorted(
        str(path.relative_to(tmp_path)) for path in tmp_path.rglob("*")
        if "patient_profile" in path.name or "profiles" in path.parts
    )
    assert leftovers == []
