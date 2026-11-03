"""The two "delete my data" actions remove every vault file they promise to.

/api/session/clear deletes the patient's records and keeps the API keys.
/api/vault/reset deletes every encrypted file, API keys included. Two kinds
of file in the data folder hold a whole encrypted copy of a patient profile
and are easy to miss:

- patient_profile.enc.migrated, the backup the legacy profile's migration
  leaves behind.
- ".<vault file>.<16 hex>.tmp": vault writes go through a temp file that is
  renamed into place (680a480), so a save cut short by a crash or power cut
  leaves one behind.

Every record here is synthetic.
"""

import os

import pytest

from src.encryption import EncryptedVault, encrypt_data

PASSPHRASE = "purge-leftovers-test"
SYNTHETIC_PROFILE = {
    "demographics": {"name": "Synthetic Patient", "location": "Synthetic Town"},
    "clinical_timeline": {"medications": [{"name": "Synthetic Medication"}]},
}

# Named the way the vault's atomic writes name their temp files
PROFILE_TEMP = ".patient_profile.enc.0123456789abcdef.tmp"
API_KEYS_TEMP = ".api_vault.enc.fedcba9876543210.tmp"


def _write_temp(data_dir, name, plaintext):
    (data_dir / name).write_bytes(encrypt_data(plaintext, PASSPHRASE))


def _vault_with_leftovers(data_dir):
    """A vault in use, with the migration backup an older release left
    and the temp files two interrupted saves left."""
    vault = EncryptedVault(data_dir, PASSPHRASE)
    profile_id = vault.create_profile("Synthetic profile")
    vault.save_profile(SYNTHETIC_PROFILE, profile_id)
    vault.save_profile(SYNTHETIC_PROFILE)  # the legacy single-file profile
    vault.migrate_legacy_profile()  # renames it to patient_profile.enc.migrated
    vault.save_profile(SYNTHETIC_PROFILE)  # and a newer legacy file
    vault.set_api_key("gemini", "synthetic-test-key")
    _write_temp(data_dir, PROFILE_TEMP, b'{"demographics": {"name": "Synthetic Patient"}}')
    _write_temp(data_dir, API_KEYS_TEMP, b'{"gemini": "synthetic-test-key"}')
    return profile_id


def _client_for(monkeypatch, data_dir, profile_id=None):
    import src.ui.app as app_module

    monkeypatch.delenv("MEDPREP_SKIP_PASSPHRASE", raising=False)
    for name, value in (
        ("DATA_DIR", data_dir),
        ("UPLOAD_DIR", data_dir / "uploads"),
        ("REPORTS_DIR", data_dir / "reports"),
        ("_passphrase", PASSPHRASE),
        ("_profile_data", dict(SYNTHETIC_PROFILE)),
        ("_active_profile_id", profile_id),
        ("_pipeline_thread", None),
        ("_demo_mode", False),
        ("_profile_data_before_demo", None),
        ("_demo_was_persisted", False),
    ):
        monkeypatch.setattr(app_module, name, value)
    return app_module.app.test_client()


def test_deleting_local_data_removes_profile_temp_files(monkeypatch, tmp_path):
    profile_id = _vault_with_leftovers(tmp_path)
    client = _client_for(monkeypatch, tmp_path, profile_id)

    response = client.post("/api/session/clear")

    assert response.status_code == 200
    assert not (tmp_path / PROFILE_TEMP).exists()
    assert PROFILE_TEMP in response.get_json()["removed"]


def test_deleting_local_data_keeps_api_keys_and_their_temp_files(monkeypatch, tmp_path):
    profile_id = _vault_with_leftovers(tmp_path)
    keys_before = (tmp_path / "api_vault.enc").read_bytes()
    keys_temp_before = (tmp_path / API_KEYS_TEMP).read_bytes()
    client = _client_for(monkeypatch, tmp_path, profile_id)

    response = client.post("/api/session/clear")

    assert response.status_code == 200
    assert (tmp_path / "api_vault.enc").read_bytes() == keys_before
    assert (tmp_path / API_KEYS_TEMP).read_bytes() == keys_temp_before
    removed = response.get_json()["removed"]
    assert "api_vault.enc" not in removed
    assert API_KEYS_TEMP not in removed


def test_deleting_local_data_leaves_nothing_but_api_keys_and_empty_stores(monkeypatch, tmp_path):
    profile_id = _vault_with_leftovers(tmp_path)
    client = _client_for(monkeypatch, tmp_path, profile_id)

    assert client.post("/api/session/clear").status_code == 200

    assert sorted(path.name for path in tmp_path.iterdir()) == [
        ".api_vault.enc.fedcba9876543210.tmp",
        "api_vault.enc",
        "cih.db",
        "reports",
        "uploads",
    ]
    assert list((tmp_path / "reports").iterdir()) == []
    assert list((tmp_path / "uploads").iterdir()) == []


def test_resetting_the_vault_removes_every_vault_file_and_temp_file(monkeypatch, tmp_path):
    profile_id = _vault_with_leftovers(tmp_path)
    client = _client_for(monkeypatch, tmp_path, profile_id)

    response = client.post("/api/vault/reset")

    assert response.status_code == 200
    assert list(tmp_path.iterdir()) == []
    removed = response.get_json()["removed"]
    assert PROFILE_TEMP in removed
    assert API_KEYS_TEMP in removed


@pytest.mark.parametrize("route", ["/api/session/clear", "/api/vault/reset"])
def test_purges_delete_the_backup_the_legacy_migration_left(monkeypatch, tmp_path, route):
    vault = EncryptedVault(tmp_path, PASSPHRASE)
    vault.save_profile(SYNTHETIC_PROFILE)  # the legacy single-file profile
    profile_id = vault.migrate_legacy_profile()
    assert (tmp_path / "patient_profile.enc.migrated").exists()
    client = _client_for(monkeypatch, tmp_path, profile_id)

    response = client.post(route)

    assert response.status_code == 200
    assert not (tmp_path / "patient_profile.enc.migrated").exists()
    assert "patient_profile.enc.migrated" in response.get_json()["removed"]


@pytest.mark.parametrize("route", ["/api/session/clear", "/api/vault/reset"])
def test_profile_temp_file_is_removed_without_a_saved_profile_beside_it(
    monkeypatch, tmp_path, route,
):
    # The very first legacy save was cut short, so its temp file is all there is
    _write_temp(tmp_path, PROFILE_TEMP, b'{"demographics": {"name": "Synthetic Patient"}}')
    client = _client_for(monkeypatch, tmp_path)

    response = client.post(route)

    assert response.status_code == 200
    assert not (tmp_path / PROFILE_TEMP).exists()
    assert PROFILE_TEMP in response.get_json()["removed"]


@pytest.mark.parametrize(
    "route, keys_temp_kept",
    [("/api/session/clear", True), ("/api/vault/reset", False)],
)
def test_purges_find_the_temp_files_real_vault_writes_leave(
    monkeypatch, tmp_path, route, keys_temp_kept,
):
    """Ties the purges to the temp names the vault's writer really uses."""
    import src.encryption as encryption

    if not hasattr(encryption, "_atomic_write"):
        pytest.skip("vault writes are not atomic on this branch yet (680a480)")

    vault = EncryptedVault(tmp_path, PASSPHRASE)
    # Each save stops after its temp file is flushed, before the rename,
    # which is what a crash at that moment leaves behind.
    with monkeypatch.context() as crash:
        crash.setattr(encryption.os, "replace", lambda src, dst: None)
        vault.save_profile(SYNTHETIC_PROFILE)  # the legacy single-file profile
        profile_temps = set(os.listdir(tmp_path))
        vault.set_api_key("gemini", "synthetic-test-key")
        keys_temps = set(os.listdir(tmp_path)) - profile_temps
    assert len(profile_temps) == 1 and len(keys_temps) == 1
    client = _client_for(monkeypatch, tmp_path)

    assert client.post(route).status_code == 200

    left = set(os.listdir(tmp_path))
    assert not profile_temps & left
    assert bool(keys_temps & left) is keys_temp_kept
