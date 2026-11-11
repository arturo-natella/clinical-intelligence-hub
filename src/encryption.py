"""
Clinical Intelligence Hub — AES-256-GCM Encryption + Argon2id Key Derivation

Responsibilities:
  - Derive encryption key from user passphrase (Argon2id)
  - Encrypt/decrypt patient profile data (AES-256-GCM)
  - Multi-profile management (create, load, save, switch, delete)
  - Encrypted vault for API keys (Gemini, OpenFDA, etc.)

Security model:
  - Passphrase entered at startup via start.command
  - Key derived using Argon2id (memory-hard, GPU-resistant)
  - All patient data encrypted at rest with AES-256-GCM
  - Salt stored alongside ciphertext (unique per encryption)
  - API keys stored in an encrypted vault file (shared across profiles)
  - Profile index is unencrypted (contains only names + IDs, no PII)
  - Vault files are replaced atomically, so a crash never leaves a torn file
"""

import errno
import fcntl
import json
import logging
import os
import secrets
import stat
import uuid
from datetime import datetime
from pathlib import Path
from typing import Optional

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

logger = logging.getLogger("CIH-Encryption")

# Argon2id parameters (OWASP recommended minimum)
ARGON2_TIME_COST = 3
ARGON2_MEMORY_COST = 65536  # 64 MiB
ARGON2_PARALLELISM = 4
ARGON2_HASH_LEN = 32  # 256 bits for AES-256

# Salt and nonce sizes
SALT_SIZE = 16    # 128-bit salt
NONCE_SIZE = 12   # 96-bit nonce (GCM standard)


def _derive_key(passphrase: str, salt: bytes) -> bytes:
    """Derive a 256-bit encryption key from a passphrase using Argon2id."""
    try:
        from argon2.low_level import hash_secret_raw, Type
        return hash_secret_raw(
            secret=passphrase.encode('utf-8'),
            salt=salt,
            time_cost=ARGON2_TIME_COST,
            memory_cost=ARGON2_MEMORY_COST,
            parallelism=ARGON2_PARALLELISM,
            hash_len=ARGON2_HASH_LEN,
            type=Type.ID
        )
    except ImportError:
        logger.error("argon2-cffi not installed. Run: pip install argon2-cffi")
        raise


def encrypt_data(data: bytes, passphrase: str) -> bytes:
    """
    Encrypt data using AES-256-GCM with Argon2id key derivation.

    Output format: salt (16 bytes) || nonce (12 bytes) || ciphertext+tag
    """
    salt = secrets.token_bytes(SALT_SIZE)
    key = _derive_key(passphrase, salt)
    nonce = secrets.token_bytes(NONCE_SIZE)

    aesgcm = AESGCM(key)
    ciphertext = aesgcm.encrypt(nonce, data, None)

    return salt + nonce + ciphertext


def decrypt_data(encrypted: bytes, passphrase: str) -> bytes:
    """
    Decrypt data encrypted with encrypt_data().

    Raises cryptography.exceptions.InvalidTag if passphrase is wrong
    or data has been tampered with.
    """
    if len(encrypted) < SALT_SIZE + NONCE_SIZE + 16:  # 16 = minimum GCM tag
        raise ValueError("Encrypted data too short to be valid")

    salt = encrypted[:SALT_SIZE]
    nonce = encrypted[SALT_SIZE:SALT_SIZE + NONCE_SIZE]
    ciphertext = encrypted[SALT_SIZE + NONCE_SIZE:]

    key = _derive_key(passphrase, salt)
    aesgcm = AESGCM(key)

    return aesgcm.decrypt(nonce, ciphertext, None)


def _flush_to_disk(fd: int):
    """Flush written data all the way to stable storage.

    On macOS, fsync() only hands the data to the drive, which can still lose
    or reorder it on power loss; F_FULLFSYNC also flushes the drive's cache.
    Falls back to fsync() where F_FULLFSYNC is unsupported, but never hides
    a real I/O error behind that fallback.
    """
    if hasattr(fcntl, 'F_FULLFSYNC'):
        try:
            fcntl.fcntl(fd, fcntl.F_FULLFSYNC)
            return
        except OSError as e:
            if e.errno not in (errno.ENOTSUP, errno.EOPNOTSUPP, errno.ENOTTY, errno.EINVAL):
                raise
    os.fsync(fd)


def _atomic_write(path: Path, data: bytes):
    """Replace the file at path with data: all of it or none of it.

    The data goes to a temp file in the same directory, is flushed to disk,
    and only then renamed over the target with os.replace(), which is atomic.
    A crash or failed write at any point leaves the previous file intact.
    The target keeps its permissions; a new file gets the mode open() gives.
    The temp name doesn't end in ".enc", so a leftover one is never mistaken
    for a vault file (list_profiles() and verify_passphrase() read
    profiles/*.enc).
    """
    try:
        mode = stat.S_IMODE(os.stat(path).st_mode)
    except FileNotFoundError:
        mode = None

    tmp_path = path.with_name(f".{path.name}.{secrets.token_hex(8)}.tmp")
    tmp_file = open(tmp_path, 'xb')
    try:
        with tmp_file:
            if mode is not None:
                os.fchmod(tmp_file.fileno(), mode)
            tmp_file.write(data)
            tmp_file.flush()
            _flush_to_disk(tmp_file.fileno())
        os.replace(tmp_path, path)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise

    # Make the rename itself durable
    dir_fd = os.open(path.parent, os.O_RDONLY)
    try:
        _flush_to_disk(dir_fd)
    finally:
        os.close(dir_fd)


class EncryptedVault:
    """
    Encrypted storage for patient profiles and API keys.

    Supports multiple named profiles, each stored as a separate
    encrypted file. The profile index (names + IDs) is unencrypted
    and contains no patient data.

    The vault uses a passphrase (entered at startup) to derive
    encryption keys via Argon2id. All data is encrypted at rest
    using AES-256-GCM.
    """

    def __init__(self, data_dir: Path, passphrase: str):
        self.data_dir = data_dir
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self._passphrase = passphrase
        self._profiles_dir = self.data_dir / "profiles"
        self._index_path = self._profiles_dir / "index.json"
        self._vault_path = self.data_dir / "api_vault.enc"
        # Legacy path (single-profile era)
        self._legacy_profile_path = self.data_dir / "patient_profile.enc"
        # Active profile for convenience methods
        self.active_profile_id: Optional[str] = None

    # ── Profile Management ────────────────────────────────

    def list_profiles(self) -> list[dict]:
        """List all profiles. Returns unencrypted metadata only (no PII).

        Every profile file is listed, even one the index has lost (it was
        damaged or deleted); those show as "Unnamed profile" until renamed.
        """
        index = self._read_index() or []
        listed = {entry["id"] for entry in index}
        for path in self._profile_files():
            if path.stem not in listed:
                index.append({
                    "id": path.stem,
                    "name": "Unnamed profile",
                    "created": "",
                    "last_accessed": "",
                })
        return index

    def profile_to_open(self) -> Optional[str]:
        """The profile to open without asking: the only one, if there is one.

        With several, choosing is the patient's call.
        """
        profiles = self.list_profiles()
        return profiles[0]["id"] if len(profiles) == 1 else None

    def create_profile(self, name: str) -> str:
        """Create a new empty profile. Returns the profile_id."""
        profile_id = uuid.uuid4().hex[:8]
        self._profiles_dir.mkdir(parents=True, exist_ok=True)

        index = self.list_profiles()
        today = datetime.now().strftime("%Y-%m-%d")
        index.append({
            "id": profile_id,
            "name": name,
            "created": today,
            "last_accessed": today,
        })
        self._save_index(index)

        logger.info("Created encrypted patient profile")
        return profile_id

    def save_profile(self, profile_data: dict, profile_id: str = None):
        """Encrypt and save a patient profile.

        Uses active_profile_id if profile_id not specified.
        Falls back to legacy single-file format if no profile system is active.
        """
        pid = profile_id or self.active_profile_id

        if not pid:
            # Legacy fallback for code that hasn't been updated
            self._legacy_save(profile_data)
            return

        self._profiles_dir.mkdir(parents=True, exist_ok=True)
        path = self._profiles_dir / f"{pid}.enc"

        json_bytes = json.dumps(profile_data, indent=2, default=str).encode('utf-8')
        encrypted = encrypt_data(json_bytes, self._passphrase)

        _atomic_write(path, encrypted)

        self._update_access_time(pid)
        logger.debug(
            "Encrypted patient profile saved (plain_bytes=%d, encrypted_bytes=%d)",
            len(json_bytes),
            len(encrypted),
        )

    def load_profile(self, profile_id: str = None) -> Optional[dict]:
        """Decrypt and load a patient profile.

        Uses active_profile_id if profile_id not specified.
        Falls back to legacy single-file format if no profile system is active.
        """
        pid = profile_id or self.active_profile_id

        if not pid:
            return self._legacy_load()

        path = self._profiles_dir / f"{pid}.enc"
        if not path.exists():
            return None

        try:
            with open(path, 'rb') as f:
                encrypted = f.read()
            decrypted = decrypt_data(encrypted, self._passphrase)
            self._update_access_time(pid)
            return json.loads(decrypted.decode('utf-8'))
        except Exception as e:
            logger.error(
                "Failed to decrypt patient profile (error_type=%s)",
                type(e).__name__,
            )
            raise

    def delete_profile(self, profile_id: str):
        """Delete a profile and its encrypted data."""
        path = self._profiles_dir / f"{profile_id}.enc"
        if path.exists():
            path.unlink()

        index = [p for p in self.list_profiles() if p["id"] != profile_id]
        self._save_index(index)

        if self.active_profile_id == profile_id:
            self.active_profile_id = None

        logger.info("Deleted encrypted patient profile")

    def rename_profile(self, profile_id: str, new_name: str):
        """Rename a profile."""
        index = self.list_profiles()
        for entry in index:
            if entry["id"] == profile_id:
                entry["name"] = new_name
                break
        self._save_index(index)
        logger.info("Renamed encrypted patient profile")

    def profile_exists(self, profile_id: str = None) -> bool:
        """Check if an encrypted profile exists."""
        pid = profile_id or self.active_profile_id
        if pid:
            return (self._profiles_dir / f"{pid}.enc").exists()
        return self._legacy_profile_path.exists()

    # ── Legacy Migration ──────────────────────────────────

    def migrate_legacy_profile(self) -> Optional[str]:
        """
        Migrate old single-file patient_profile.enc to the new
        multi-profile system. Returns the new profile_id, or None
        if there was nothing to migrate.
        """
        if not self._legacy_profile_path.exists():
            return None

        try:
            profile = self._legacy_load()
            if not profile:
                return None

            profile_id = self.create_profile("My Records")
            self.save_profile(profile, profile_id)

            # Rename legacy file so we don't migrate again
            backup = self._legacy_profile_path.with_suffix(".enc.migrated")
            self._legacy_profile_path.rename(backup)

            logger.info("Migrated legacy profile into encrypted profile store")
            return profile_id

        except Exception as e:
            logger.error(
                "Legacy profile migration failed (error_type=%s)",
                type(e).__name__,
            )
            return None

    # ── Stray Copies ──────────────────────────────────────

    def profile_file(self, profile_id: str) -> Path:
        """The encrypted file that holds one profile."""
        return self._profiles_dir / f"{profile_id}.enc"

    def single_file_copies(self) -> list[Path]:
        """Profile copies saved beside the profile store.

        The single-file vault of the pre-profile era, and the backup that
        its last migration left behind.
        """
        return [
            path
            for path in (
                self._legacy_profile_path,
                self._legacy_profile_path.with_suffix(".enc.migrated"),
            )
            if path.exists()
        ]

    def read_copy(self, path: Path) -> dict:
        """Decrypt one stored copy of a profile."""
        return json.loads(decrypt_data(path.read_bytes(), self._passphrase).decode("utf-8"))

    def retire_copy(self, path: Path, profile_id: str = None) -> Path:
        """Move a copy whose records were folded into a profile out of use.

        It goes to ``profiles/recovered/`` (and out of the profile list) and
        is never deleted; purging local data removes it with the profiles.
        """
        folder = self._profiles_dir / "recovered"
        folder.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        target = folder / f"{stamp}-{path.name}"
        attempt = 1
        while target.exists():
            target = folder / f"{stamp}.{attempt}-{path.name}"
            attempt += 1
        path.rename(target)

        if profile_id:
            self._save_index([p for p in self.list_profiles() if p["id"] != profile_id])
            if self.active_profile_id == profile_id:
                self.active_profile_id = None
        logger.info("Moved a folded profile copy to the recovered folder")
        return target

    # ── API Key Vault ──────────────────────────────────────

    def save_api_keys(self, keys: dict):
        """Encrypt and save API keys (Gemini, OpenFDA, etc.)."""
        json_bytes = json.dumps(keys).encode('utf-8')
        encrypted = encrypt_data(json_bytes, self._passphrase)

        _atomic_write(self._vault_path, encrypted)
        logger.info("API keys encrypted and saved to vault")

    def load_api_keys(self) -> dict:
        """Decrypt and load API keys."""
        if not self._vault_path.exists():
            return {}

        try:
            with open(self._vault_path, 'rb') as f:
                encrypted = f.read()
            decrypted = decrypt_data(encrypted, self._passphrase)
            return json.loads(decrypted.decode('utf-8'))
        except Exception as e:
            logger.error(
                "Failed to decrypt API vault (error_type=%s)",
                type(e).__name__,
            )
            return {}

    def set_api_key(self, service: str, key: str):
        """Add or update a single API key in the vault."""
        keys = self.load_api_keys()
        keys[service] = key
        self.save_api_keys(keys)

    def get_api_key(self, service: str) -> Optional[str]:
        """Get a single API key from the vault."""
        keys = self.load_api_keys()
        return keys.get(service)

    # ── Vault Verification ─────────────────────────────────

    def verify_passphrase(self) -> bool:
        """
        Verify the passphrase is correct by attempting to decrypt existing data.
        Returns True if it decrypts any vault file, or if no data exists yet.

        A wrong passphrase fails on every file, but a damaged file fails on its
        own (decryption can't tell the two apart), so one file that won't
        decrypt doesn't make the passphrase wrong.
        """
        vault_files = [self._vault_path, self._legacy_profile_path, *self._profile_files()]
        found = False
        for path in vault_files:
            if not path.exists():
                continue
            found = True
            try:
                decrypt_data(path.read_bytes(), self._passphrase)
                return True
            except Exception:
                continue

        # Nothing decrypted: the passphrase is wrong, unless there's no data
        # yet (first run), when any passphrase is fine
        return not found

    # ── Session Reset ─────────────────────────────────────

    def clear_patient_profile(self, profile_id: str = None):
        """Delete a patient profile. Keeps API keys intact."""
        pid = profile_id or self.active_profile_id
        if pid:
            self.delete_profile(pid)
        elif self._legacy_profile_path.exists():
            self._legacy_profile_path.unlink()
            logger.info("Legacy profile deleted")

    # ── Private Helpers ────────────────────────────────────

    def _profile_files(self) -> list[Path]:
        """The profile files (profiles/<id>.enc), by name.

        Hidden files are skipped: Finder writes a "._" file beside each file
        it copies to a drive that isn't Mac-formatted.
        """
        return sorted(
            path for path in self._profiles_dir.glob("*.enc")
            if not path.name.startswith(".")
        )

    def _read_index(self) -> Optional[list[dict]]:
        """The profile index on disk, or None if it's missing or unreadable."""
        try:
            index = json.loads(self._index_path.read_bytes())
        except FileNotFoundError:
            return None
        except (OSError, ValueError) as e:
            logger.warning(
                "Profile index could not be read (error_type=%s)",
                type(e).__name__,
            )
            return None
        if isinstance(index, list) and all(
            isinstance(entry, dict) and isinstance(entry.get("id"), str)
            for entry in index
        ):
            return index
        logger.warning("Profile index is not a list of profiles")
        return None

    def _save_index(self, index: list[dict]):
        """Write the profile index to disk.

        An index that can't be read is never overwritten: it may hold profile
        names worth recovering by hand, so it's moved to profiles/recovered/.
        """
        self._profiles_dir.mkdir(parents=True, exist_ok=True)
        if self._index_path.exists() and self._read_index() is None:
            folder = self._profiles_dir / "recovered"
            folder.mkdir(exist_ok=True)
            stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
            target = folder / f"{stamp}-index.json"
            attempt = 1
            while target.exists():
                target = folder / f"{stamp}.{attempt}-index.json"
                attempt += 1
            self._index_path.rename(target)
            logger.warning("Kept the unreadable profile index in the recovered folder")
        _atomic_write(self._index_path, json.dumps(index, indent=2).encode('utf-8'))

    def _update_access_time(self, profile_id: str):
        """Update last_accessed timestamp in the profile index."""
        index = self.list_profiles()
        today = datetime.now().strftime("%Y-%m-%d")
        for entry in index:
            if entry["id"] == profile_id:
                entry["last_accessed"] = today
                break
        self._save_index(index)

    def _legacy_save(self, profile_data: dict):
        """Save to the old single-file format (backward compat)."""
        json_bytes = json.dumps(profile_data, indent=2, default=str).encode('utf-8')
        encrypted = encrypt_data(json_bytes, self._passphrase)
        _atomic_write(self._legacy_profile_path, encrypted)
        logger.debug("Profile saved (legacy format)")

    def _legacy_load(self) -> Optional[dict]:
        """Load from the old single-file format."""
        if not self._legacy_profile_path.exists():
            return None
        try:
            with open(self._legacy_profile_path, 'rb') as f:
                encrypted = f.read()
            decrypted = decrypt_data(encrypted, self._passphrase)
            return json.loads(decrypted.decode('utf-8'))
        except Exception as e:
            # Check for unencrypted legacy profile
            try:
                with open(self._legacy_profile_path, 'r') as f:
                    profile = json.load(f)
                logger.warning("Found unencrypted profile — re-encrypting...")
                self._legacy_save(profile)
                return profile
            except (json.JSONDecodeError, UnicodeDecodeError):
                logger.error(
                    "Failed to decrypt legacy profile (error_type=%s)",
                    type(e).__name__,
                )
                raise
