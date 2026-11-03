"""A damaged vault file costs only itself.

Writes are atomic, but a file can still be damaged afterwards: a disk error, a
sync tool, a torn write from before writes were atomic. A damaged profile index
must not hide the profiles, or be replaced by a list that leaves them out.

Scratch directories and synthetic data only.
"""

import json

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
