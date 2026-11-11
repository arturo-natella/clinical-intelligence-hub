"""Vault writes are all-or-nothing: a failed or interrupted write keeps the old file.

Every vault file (active profile, legacy single-file profile, API-key vault,
profile index) used to be rewritten in place, so a crash or a full disk partway
through a write left a truncated file that no longer decrypts. Unlock then
reported "Incorrect passphrase" and there was no backup to fall back on.

Scratch directories and synthetic data only.
"""

import errno
import fcntl
import os
import resource
import signal
import stat
import subprocess
import sys
import textwrap
from contextlib import contextmanager
from pathlib import Path

import pytest

from src.encryption import EncryptedVault

PROJECT_ROOT = Path(__file__).resolve().parents[1]
PASSPHRASE = "synthetic-atomic-write-passphrase"

# Writes are cut off after this many bytes; every second write below is larger.
WRITE_LIMIT = 512

V1 = {"clinical_timeline": {"medications": [{"name": "Synthetic Med A", "dosage": "10 mg"}]}}
V2 = {
    "clinical_timeline": {"medications": [{"name": "Synthetic Med B", "dosage": "20 mg"}]},
    "notes": "Synthetic follow-up note. " * 400,
}


@contextmanager
def _disk_full_after(limit_bytes):
    """Cut off any write that would grow a file past limit_bytes.

    RLIMIT_FSIZE makes the kernel do a real short write: the first limit_bytes
    reach the file, then write() fails with EFBIG, the way a full disk fails.
    Nothing in the code under test is mocked. SIGXFSZ is ignored (Python's
    default) so the write raises OSError instead of killing pytest.
    """
    soft, hard = resource.getrlimit(resource.RLIMIT_FSIZE)
    previous_handler = signal.signal(signal.SIGXFSZ, signal.SIG_IGN)
    resource.setrlimit(resource.RLIMIT_FSIZE, (limit_bytes, hard))
    try:
        yield
    finally:
        resource.setrlimit(resource.RLIMIT_FSIZE, (soft, hard))
        signal.signal(signal.SIGXFSZ, previous_handler)


def _files(directory):
    return sorted(path.name for path in directory.iterdir())


def _mode(path):
    return stat.S_IMODE(path.stat().st_mode)


# ── A write that fails partway keeps the previous file ─────


def test_failed_profile_save_keeps_previous_profile(tmp_path):
    vault = EncryptedVault(tmp_path, PASSPHRASE)
    profile_id = vault.create_profile("Synthetic profile")
    vault.save_profile(V1, profile_id)
    before = _files(tmp_path / "profiles")

    with _disk_full_after(WRITE_LIMIT), pytest.raises(OSError):
        vault.save_profile(V2, profile_id)

    assert vault.load_profile(profile_id) == V1
    assert _files(tmp_path / "profiles") == before


def test_failed_legacy_save_keeps_previous_profile(tmp_path):
    vault = EncryptedVault(tmp_path, PASSPHRASE)  # no active profile: legacy single file
    vault.save_profile(V1)
    before = _files(tmp_path)

    with _disk_full_after(WRITE_LIMIT), pytest.raises(OSError):
        vault.save_profile(V2)

    assert vault.load_profile() == V1
    assert _files(tmp_path) == before


def test_failed_api_key_save_keeps_previous_keys(tmp_path):
    vault = EncryptedVault(tmp_path, PASSPHRASE)
    vault.save_api_keys({"gemini": "synthetic-key-1"})
    before = _files(tmp_path)

    with _disk_full_after(WRITE_LIMIT), pytest.raises(OSError):
        vault.save_api_keys({"gemini": "synthetic-key-2" * 100})

    assert vault.load_api_keys() == {"gemini": "synthetic-key-1"}
    assert _files(tmp_path) == before


def test_failed_index_save_keeps_profile_list(tmp_path):
    vault = EncryptedVault(tmp_path, PASSPHRASE)
    first = vault.create_profile("Synthetic profile A")
    second = vault.create_profile("Synthetic profile B")
    before = _files(tmp_path / "profiles")

    with _disk_full_after(WRITE_LIMIT), pytest.raises(OSError):
        vault.rename_profile(first, "Synthetic renamed profile " * 40)

    assert [(p["id"], p["name"]) for p in vault.list_profiles()] == [
        (first, "Synthetic profile A"),
        (second, "Synthetic profile B"),
    ]
    assert _files(tmp_path / "profiles") == before


def test_failed_flush_to_disk_keeps_previous_profile(tmp_path, monkeypatch):
    """If the data can't be made durable, it must not replace the good file."""
    vault = EncryptedVault(tmp_path, PASSPHRASE)
    profile_id = vault.create_profile("Synthetic profile")
    vault.save_profile(V1, profile_id)
    before = _files(tmp_path / "profiles")

    def flush_fails(*args, **kwargs):
        raise OSError(errno.EIO, "synthetic I/O error")

    monkeypatch.setattr(os, "fsync", flush_fails)
    monkeypatch.setattr(fcntl, "fcntl", flush_fails)  # F_FULLFSYNC on macOS
    with pytest.raises(OSError):
        vault.save_profile(V2, profile_id)
    monkeypatch.undo()

    assert vault.load_profile(profile_id) == V1
    assert _files(tmp_path / "profiles") == before


def _full_flush_fails_with(monkeypatch, error_number):
    real_fcntl = fcntl.fcntl

    def fake_fcntl(fd, cmd, *args):
        if cmd == fcntl.F_FULLFSYNC:
            raise OSError(error_number, os.strerror(error_number))
        return real_fcntl(fd, cmd, *args)

    monkeypatch.setattr(fcntl, "fcntl", fake_fcntl)


@pytest.mark.skipif(not hasattr(fcntl, "F_FULLFSYNC"), reason="F_FULLFSYNC is macOS-only")
def test_full_flush_io_error_is_not_masked_by_fsync_fallback(tmp_path, monkeypatch):
    vault = EncryptedVault(tmp_path, PASSPHRASE)
    profile_id = vault.create_profile("Synthetic profile")
    vault.save_profile(V1, profile_id)

    _full_flush_fails_with(monkeypatch, errno.EIO)
    with pytest.raises(OSError):
        vault.save_profile(V2, profile_id)
    monkeypatch.undo()

    assert vault.load_profile(profile_id) == V1


@pytest.mark.skipif(not hasattr(fcntl, "F_FULLFSYNC"), reason="F_FULLFSYNC is macOS-only")
def test_saves_work_where_full_flush_is_unsupported(tmp_path, monkeypatch):
    """Some volumes (network shares, some USB drives) don't support F_FULLFSYNC."""
    vault = EncryptedVault(tmp_path, PASSPHRASE)
    profile_id = vault.create_profile("Synthetic profile")

    _full_flush_fails_with(monkeypatch, errno.ENOTSUP)
    vault.save_profile(V2, profile_id)
    monkeypatch.undo()

    assert vault.load_profile(profile_id) == V2


# ── A process that dies mid-write keeps the previous file ──


CRASH_MID_WRITE = textwrap.dedent(
    """
    import os, resource, sys
    from pathlib import Path

    project_root, data_dir, passphrase, profile_id, limit = sys.argv[1:]
    sys.path.insert(0, project_root)
    from src.encryption import EncryptedVault

    vault = EncryptedVault(Path(data_dir), passphrase)
    payload = {"notes": "Synthetic follow-up note. " * 400}

    def die_when_the_write_is_cut_short(frame, event, arg):
        # Exit the instant the C-level write fails: no except/finally runs,
        # as if the power went out with a partial write on disk.
        if event == "c_exception" and getattr(arg, "__name__", "") in {
            "write", "flush", "close", "__exit__",
        }:
            os._exit(17)

    hard = resource.getrlimit(resource.RLIMIT_FSIZE)[1]
    resource.setrlimit(resource.RLIMIT_FSIZE, (int(limit), hard))
    sys.setprofile(die_when_the_write_is_cut_short)
    vault.save_profile(payload, profile_id)
    """
)


def test_crash_mid_write_keeps_previous_profile_and_unlock(tmp_path):
    vault = EncryptedVault(tmp_path, PASSPHRASE)
    profile_id = vault.create_profile("Synthetic profile")
    vault.save_profile(V1, profile_id)

    result = subprocess.run(
        [
            sys.executable, "-c", CRASH_MID_WRITE,
            str(PROJECT_ROOT), str(tmp_path), PASSPHRASE, profile_id, str(WRITE_LIMIT),
        ],
        capture_output=True,
        timeout=120,
    )
    assert result.returncode == 17, result.stderr.decode(errors="replace")

    # No API vault or legacy file exists, so unlock checks the profile files.
    reopened = EncryptedVault(tmp_path, PASSPHRASE)
    assert reopened.verify_passphrase() is True
    assert reopened.load_profile(profile_id) == V1
    assert [p["id"] for p in reopened.list_profiles()] == [profile_id]
    # Nothing left behind looks like a profile to unlock's profiles/*.enc check
    assert [p.name for p in (tmp_path / "profiles").glob("*.enc")] == [f"{profile_id}.enc"]

    # Whatever the crash left behind doesn't block later saves
    reopened.save_profile(V2, profile_id)
    assert reopened.load_profile(profile_id) == V2


# ── Successful writes behave as before ─────────────────────


VAULT_WRITES = {
    "profile": (lambda vault: vault.save_profile(V1, "a1b2c3d4"), "profiles/a1b2c3d4.enc"),
    "legacy profile": (lambda vault: vault.save_profile(V1), "patient_profile.enc"),
    "api keys": (lambda vault: vault.save_api_keys({"gemini": "synthetic-key"}), "api_vault.enc"),
    "profile index": (lambda vault: vault.create_profile("Synthetic profile"), "profiles/index.json"),
}


@pytest.mark.parametrize("write, relative_path", VAULT_WRITES.values(), ids=VAULT_WRITES.keys())
def test_rewrite_keeps_file_permissions(tmp_path, write, relative_path):
    vault = EncryptedVault(tmp_path, PASSPHRASE)
    write(vault)
    target = tmp_path / relative_path
    target.chmod(0o640)  # neither the umask default (0644) nor a temp file's (0600)

    write(vault)

    assert _mode(target) == 0o640


@pytest.mark.parametrize("write, relative_path", VAULT_WRITES.values(), ids=VAULT_WRITES.keys())
def test_new_file_gets_the_permissions_open_gives(tmp_path, write, relative_path):
    umask = os.umask(0o022)
    os.umask(umask)
    vault = EncryptedVault(tmp_path, PASSPHRASE)

    write(vault)

    assert _mode(tmp_path / relative_path) == 0o666 & ~umask


@pytest.mark.parametrize("write, relative_path", VAULT_WRITES.values(), ids=VAULT_WRITES.keys())
def test_successful_write_leaves_no_temp_file(tmp_path, write, relative_path):
    vault = EncryptedVault(tmp_path, PASSPHRASE)
    write(vault)
    directory = (tmp_path / relative_path).parent
    after_first_write = _files(directory)

    write(vault)

    assert _files(directory) == after_first_write
