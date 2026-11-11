"""A damaged vault file costs only itself.

Writes are atomic, but a file can still be damaged afterwards: a disk error, a
sync tool, a torn write from before writes were atomic. That damage must not
hide the other profiles, turn the right passphrase into "Incorrect passphrase",
or let the app save another profile's records over the damaged file.

Scratch directories and synthetic data only.
"""

import json
from copy import deepcopy

import pytest

from src.encryption import EncryptedVault

PASSPHRASE = "synthetic-damaged-file-passphrase"

PROFILE_A = {"clinical_timeline": {"medications": [{"name": "Synthetic Med A", "dosage": "10 mg"}]}}
PROFILE_B = {"clinical_timeline": {"medications": [{"name": "Synthetic Med B", "dosage": "20 mg"}]}}


def _two_saved_profiles(tmp_path):
    vault = EncryptedVault(tmp_path, PASSPHRASE)
    first = vault.create_profile("Synthetic profile A")
    vault.save_profile(PROFILE_A, first)
    second = vault.create_profile("Synthetic profile B")
    vault.save_profile(PROFILE_B, second)
    return vault, first, second


def _cut_off(path):
    """Keep the first half of a file, the way a torn write leaves it."""
    data = path.read_bytes()
    path.write_bytes(data[: len(data) // 2])


def _profile_files(tmp_path):
    return sorted((tmp_path / "profiles").glob("*.enc"))


def _listed_ids(vault):
    return sorted(p["id"] for p in vault.list_profiles())


# ── A damaged profile index ────────────────────────────────


INDEX_DAMAGE = {
    "cut off mid-write": _cut_off,
    "zeroed by a power cut": lambda path: path.write_bytes(bytes(path.stat().st_size)),
    "not text": lambda path: path.write_bytes(b"\x80\x81\x82" + path.read_bytes()),
    "empty": lambda path: path.write_bytes(b""),
    "not a profile list": lambda path: path.write_bytes(b'{"profiles": []}'),
    "deleted": lambda path: path.unlink(),
}


@pytest.mark.parametrize("damage", INDEX_DAMAGE.values(), ids=INDEX_DAMAGE.keys())
def test_damaged_index_still_lists_every_saved_profile(tmp_path, damage):
    vault, first, second = _two_saved_profiles(tmp_path)
    damage(tmp_path / "profiles" / "index.json")

    assert _listed_ids(vault) == sorted([first, second])


INDEX_REWRITES = {
    "opening a profile": lambda vault, profile_id: vault.load_profile(profile_id),
    "saving a profile": lambda vault, profile_id: vault.save_profile(PROFILE_A, profile_id),
    "renaming a profile": lambda vault, profile_id: vault.rename_profile(profile_id, "Synthetic new name"),
    "creating a profile": lambda vault, profile_id: vault.create_profile("Synthetic profile C"),
}


@pytest.mark.parametrize("rewrite", INDEX_REWRITES.values(), ids=INDEX_REWRITES.keys())
def test_rewriting_a_damaged_index_keeps_every_profile(tmp_path, rewrite):
    vault, first, second = _two_saved_profiles(tmp_path)
    _cut_off(tmp_path / "profiles" / "index.json")

    rewrite(vault, first)

    reopened = EncryptedVault(tmp_path, PASSPHRASE)
    assert {first, second} <= set(_listed_ids(reopened))
    assert reopened.load_profile(second) == PROFILE_B


@pytest.mark.parametrize("rewrite", INDEX_REWRITES.values(), ids=INDEX_REWRITES.keys())
def test_rewriting_a_damaged_index_keeps_a_copy_of_it(tmp_path, rewrite):
    """It may hold profile names that are worth recovering by hand."""
    vault, first, _ = _two_saved_profiles(tmp_path)
    index = tmp_path / "profiles" / "index.json"
    _cut_off(index)
    damaged = index.read_bytes()

    rewrite(vault, first)

    kept = sorted((tmp_path / "profiles" / "recovered").glob("*index.json"))
    assert [path.read_bytes() for path in kept] == [damaged]
    assert isinstance(json.loads(index.read_bytes()), list)


def test_profile_missing_from_the_index_is_listed_as_unnamed(tmp_path):
    vault, first, second = _two_saved_profiles(tmp_path)
    index = tmp_path / "profiles" / "index.json"
    entries = json.loads(index.read_bytes())
    index.write_text(json.dumps([entry for entry in entries if entry["id"] == first]))

    assert [(p["id"], p["name"]) for p in vault.list_profiles()] == [
        (first, "Synthetic profile A"),
        (second, "Unnamed profile"),
    ]


def test_files_that_are_not_profiles_are_not_listed(tmp_path):
    vault, first, second = _two_saved_profiles(tmp_path)
    profiles = tmp_path / "profiles"
    # Finder writes "._" files when it copies to a drive that isn't Mac-formatted
    (profiles / f"._{first}.enc").write_bytes(b"synthetic macOS metadata")
    (profiles / f".{first}.enc.0123456789abcdef.tmp").write_bytes(b"synthetic crash leftover")
    (profiles / "recovered").mkdir()
    (profiles / "recovered" / f"20261103-120000-{second}.enc").write_bytes(b"synthetic retired copy")
    (profiles / "index.json").unlink()

    assert _listed_ids(vault) == sorted([first, second])


# ── A damaged file and the passphrase check ────────────────


def _damaged_api_vault(vault, tmp_path):
    vault.save_api_keys({"gemini": "synthetic-key"})
    _cut_off(tmp_path / "api_vault.enc")


def _damaged_legacy_profile(vault, tmp_path):
    vault.save_profile(PROFILE_B)  # no profile open: the single-file vault
    _cut_off(tmp_path / "patient_profile.enc")


def _damaged_profile(vault, tmp_path):
    damaged = vault.create_profile("Synthetic profile B")
    vault.save_profile(PROFILE_B, damaged)
    _cut_off(tmp_path / "profiles" / f"{damaged}.enc")


DAMAGED_FILES = {
    "api key vault": _damaged_api_vault,
    "legacy profile": _damaged_legacy_profile,
    "profile": _damaged_profile,
}


@pytest.mark.parametrize("damaged", ["api key vault", "legacy profile"])  # a profile: next test
def test_one_damaged_file_does_not_reject_the_right_passphrase(tmp_path, damaged):
    vault = EncryptedVault(tmp_path, PASSPHRASE)
    vault.save_profile(PROFILE_A, vault.create_profile("Synthetic profile A"))
    DAMAGED_FILES[damaged](vault, tmp_path)

    assert EncryptedVault(tmp_path, PASSPHRASE).verify_passphrase() is True


def test_whichever_profile_is_damaged_the_right_passphrase_is_accepted(tmp_path):
    """Each is damaged in turn, so one of them is the file a check reads first.

    The folder lists files in no fixed order (APFS orders them by a hash of
    the name), so damaging just one would only sometimes be the first read.
    """
    _two_saved_profiles(tmp_path)

    for path in _profile_files(tmp_path):
        intact = path.read_bytes()
        _cut_off(path)
        accepted = EncryptedVault(tmp_path, PASSPHRASE).verify_passphrase()
        path.write_bytes(intact)

        assert accepted is True, path.name


@pytest.mark.parametrize("damaged", DAMAGED_FILES)
def test_wrong_passphrase_is_rejected_beside_a_damaged_file(tmp_path, damaged):
    vault = EncryptedVault(tmp_path, PASSPHRASE)
    vault.save_profile(PROFILE_A, vault.create_profile("Synthetic profile A"))
    DAMAGED_FILES[damaged](vault, tmp_path)

    assert EncryptedVault(tmp_path, "synthetic-wrong-passphrase").verify_passphrase() is False


def test_first_run_accepts_any_passphrase(tmp_path):
    assert EncryptedVault(tmp_path, PASSPHRASE).verify_passphrase() is True


# ── The app with a damaged profile ─────────────────────────


@pytest.fixture
def app_module(monkeypatch, tmp_path):
    import src.ui.app as app_module

    monkeypatch.delenv("MEDPREP_SKIP_PASSPHRASE", raising=False)
    monkeypatch.setattr(app_module, "DATA_DIR", tmp_path)
    monkeypatch.setattr(app_module, "UPLOAD_DIR", tmp_path / "uploads")
    monkeypatch.setattr(app_module, "REPORTS_DIR", tmp_path / "reports")
    monkeypatch.setattr(app_module, "_passphrase", None)
    monkeypatch.setattr(app_module, "_active_profile_id", None)
    monkeypatch.setattr(app_module, "_profile_data", None)
    monkeypatch.setattr(app_module, "_demo_mode", False)
    monkeypatch.setattr(app_module, "_profile_data_before_demo", None)
    monkeypatch.setattr(app_module, "_demo_was_persisted", False)
    monkeypatch.setattr(app_module, "_pipeline_thread", None)
    return app_module


def test_unlock_beside_a_damaged_profile_accepts_the_right_passphrase(app_module, tmp_path):
    _, first, second = _two_saved_profiles(tmp_path)

    for path in _profile_files(tmp_path):  # each damaged in turn, as above
        intact = path.read_bytes()
        _cut_off(path)
        with app_module.app.test_client() as client:
            response = client.post("/api/unlock", json={"passphrase": PASSPHRASE})
        path.write_bytes(intact)

        assert response.status_code == 200, (path.name, response.get_json())
        assert sorted(p["id"] for p in response.get_json()["profiles"]) == sorted([first, second])


def _open_first_with_second_damaged(app_module, tmp_path, monkeypatch):
    vault, first, second = _two_saved_profiles(tmp_path)
    damaged_file = tmp_path / "profiles" / f"{second}.enc"
    _cut_off(damaged_file)
    monkeypatch.setattr(app_module, "_passphrase", PASSPHRASE)
    monkeypatch.setattr(app_module, "_active_profile_id", first)
    monkeypatch.setattr(app_module, "_profile_data", deepcopy(PROFILE_A))
    return vault, first, second, damaged_file


def test_opening_a_damaged_profile_leaves_the_open_profile_open(app_module, tmp_path, monkeypatch):
    _, first, second, _ = _open_first_with_second_damaged(app_module, tmp_path, monkeypatch)

    with app_module.app.test_client() as client:
        response = client.post(f"/api/profiles/{second}/activate")

    assert app_module._active_profile_id == first
    assert app_module._profile_data == PROFILE_A
    assert response.status_code == 500
    assert "could not be opened" in response.get_json()["error"]


def test_saving_after_a_failed_open_never_writes_into_the_damaged_file(app_module, tmp_path, monkeypatch):
    vault, first, second, damaged_file = _open_first_with_second_damaged(
        app_module, tmp_path, monkeypatch
    )
    damaged = damaged_file.read_bytes()

    with app_module.app.test_client() as client:
        client.post(f"/api/profiles/{second}/activate")
    assert app_module._save_profile_to_vault() is True

    assert damaged_file.read_bytes() == damaged
    assert vault.load_profile(first) == PROFILE_A


def test_a_failed_update_while_opening_leaves_the_open_profile_open(app_module, tmp_path, monkeypatch):
    # Opening a profile also brings its lab codes up to date. If that fails,
    # the switch must not have happened yet: otherwise the next save writes
    # the open patient's records into the other profile's file.
    vault, first, second = _two_saved_profiles(tmp_path)
    monkeypatch.setattr(app_module, "_passphrase", PASSPHRASE)
    monkeypatch.setattr(app_module, "_active_profile_id", first)
    monkeypatch.setattr(app_module, "_profile_data", deepcopy(PROFILE_A))

    def update_fails(profile):
        raise RuntimeError("synthetic update failure")

    monkeypatch.setattr(app_module, "_prepare_loaded_profile", update_fails)
    monkeypatch.setitem(app_module.app.config, "PROPAGATE_EXCEPTIONS", True)

    with app_module.app.test_client() as client, pytest.raises(RuntimeError):
        client.post(f"/api/profiles/{second}/activate")
    assert app_module._active_profile_id == first
    assert app_module._save_profile_to_vault() is True

    assert vault.load_profile(first) == PROFILE_A
    assert vault.load_profile(second) == PROFILE_B
