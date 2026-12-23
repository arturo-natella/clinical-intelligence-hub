"""Opening the vault never opens a profile whose file can't be read.

Unlock made the only profile the open one before loading it. When its file
could not be read, the server stayed unlocked with that profile open and
nothing loaded: the unlock screen reported "Vault unlock failed" and the
launcher reported nothing. The next symptom or location save then replaced
the file, though most of it may still have been recoverable.

Every record here is synthetic and every vault is a scratch vault.
"""

from pathlib import Path

import pytest

from test_profile_recovery import PASSPHRASE, SAVED, _app, _launcher, _vault

NOTE = "Your profile could not be opened: its file can't be read. Nothing was changed."
LEGACY_FILE = "patient_profile.enc"


def _vault_with_unreadable_profile(tmp_path):
    """The patient's only profile, damaged on disk, beside their key vault.

    The key vault still decrypts, so the passphrase checks out and opening
    the vault goes on to load the profile.
    """
    vault = _vault(tmp_path)
    vault.save_api_keys({"gemini": "synthetic-key"})
    profile_id = vault.create_profile("Synthetic patient")
    vault.save_profile(SAVED, profile_id)
    damaged = bytearray(vault.profile_file(profile_id).read_bytes())
    damaged[-1] ^= 0xFF  # the authentication tag no longer matches
    vault.profile_file(profile_id).write_bytes(bytes(damaged))
    return profile_id, bytes(damaged)


def _unlock_screen(monkeypatch, app_module):
    return app_module.app.test_client().post(
        "/api/unlock", json={"passphrase": PASSPHRASE},
    )


OPENERS = [
    pytest.param(_unlock_screen, id="unlock screen"),
    pytest.param(_launcher, id="start.command"),
]


def _picker(app_module):
    """What the profile picker loads."""
    return app_module.app.test_client().get("/api/profiles").get_json()


@pytest.mark.parametrize("open_vault", OPENERS)
def test_nothing_opens_and_the_picker_says_why(monkeypatch, tmp_path, open_vault):
    app_module = _app(monkeypatch, tmp_path)
    profile_id, _ = _vault_with_unreadable_profile(tmp_path)

    open_vault(monkeypatch, app_module)

    picker = _picker(app_module)
    assert [p["id"] for p in picker["profiles"]] == [profile_id]
    assert picker["active_profile_id"] is None
    assert picker["profile_error"] == NOTE


def test_the_unlock_screen_unlocks_instead_of_failing(monkeypatch, tmp_path):
    app_module = _app(monkeypatch, tmp_path)
    _vault_with_unreadable_profile(tmp_path)

    response = _unlock_screen(monkeypatch, app_module)

    assert response.status_code == 200
    assert response.get_json()["active_profile_id"] is None


SAVES = [
    pytest.param("/api/symptoms", {"symptom_name": "Synthetic headache"}, id="add a symptom"),
    pytest.param("/api/location", {"location": "Synthetic County, ZZ"}, id="set the location"),
]


@pytest.mark.parametrize("route, body", SAVES)
@pytest.mark.parametrize("open_vault", OPENERS)
def test_no_save_replaces_the_unreadable_file(
    monkeypatch, tmp_path, open_vault, route, body,
):
    app_module = _app(monkeypatch, tmp_path)
    profile_id, damaged = _vault_with_unreadable_profile(tmp_path)
    open_vault(monkeypatch, app_module)

    app_module.app.test_client().post(route, json=body)

    assert _vault(tmp_path).profile_file(profile_id).read_bytes() == damaged
    # Nor does it start a stray copy, which the next unlock lists as "My Records"
    assert not (tmp_path / LEGACY_FILE).exists()


def test_with_no_profile_open_a_save_starts_no_stray_copy(monkeypatch, tmp_path):
    # Of two profiles, unlock opens neither: the patient picks one.
    app_module = _app(monkeypatch, tmp_path)
    vault = _vault(tmp_path)
    saved = {}
    for name in ("Synthetic patient A", "Synthetic patient B"):
        profile_id = vault.create_profile(name)
        vault.save_profile(SAVED, profile_id)
        saved[profile_id] = vault.profile_file(profile_id).read_bytes()
    _unlock_screen(monkeypatch, app_module)

    app_module.app.test_client().post(
        "/api/location", json={"location": "Synthetic County, ZZ"},
    )

    assert not (tmp_path / LEGACY_FILE).exists()
    assert {pid: vault.profile_file(pid).read_bytes() for pid in saved} == saved


def _delete_it_keeping_another(client, unreadable_id):
    client.post("/api/profiles", json={"name": "Synthetic kept profile"})
    extra = client.post("/api/profiles", json={"name": "Synthetic extra profile"}).get_json()
    client.delete(f"/api/profiles/{unreadable_id}")
    # Deleting the open profile leaves none open, as at unlock.
    return client.delete(f"/api/profiles/{extra['profile_id']}")


@pytest.mark.parametrize(
    "move",
    [
        pytest.param(
            lambda client, unreadable_id: client.post(
                "/api/profiles", json={"name": "Synthetic new profile"},
            ),
            id="a new profile is created",
        ),
        pytest.param(
            lambda client, unreadable_id: client.delete(f"/api/profiles/{unreadable_id}"),
            id="the unreadable profile is deleted",
        ),
        pytest.param(
            _delete_it_keeping_another,
            id="it is deleted while another profile is kept",
        ),
    ],
)
def test_the_picker_note_goes_once_it_no_longer_applies(monkeypatch, tmp_path, move):
    app_module = _app(monkeypatch, tmp_path)
    profile_id, _ = _vault_with_unreadable_profile(tmp_path)
    _unlock_screen(monkeypatch, app_module)

    assert move(app_module.app.test_client(), profile_id).status_code == 200

    assert _picker(app_module)["profile_error"] is None


def test_a_new_profile_keeps_saves_and_the_unreadable_file_is_kept(monkeypatch, tmp_path):
    app_module = _app(monkeypatch, tmp_path)
    profile_id, damaged = _vault_with_unreadable_profile(tmp_path)
    _unlock_screen(monkeypatch, app_module)
    client = app_module.app.test_client()

    created = client.post("/api/profiles", json={"name": "Synthetic new profile"}).get_json()
    assert client.post(
        "/api/location", json={"location": "Synthetic County, ZZ"},
    ).status_code == 200

    vault = _vault(tmp_path)
    assert vault.load_profile(created["profile_id"])["demographics"] == {
        "location": "Synthetic County, ZZ",
    }
    assert vault.profile_file(profile_id).read_bytes() == damaged


def test_the_page_opens_the_picker_whenever_no_profile_is_open():
    app_js = (
        Path(__file__).parents[1] / "src" / "ui" / "static" / "app.js"
    ).read_text(encoding="utf-8")
    unlock = app_js[app_js.index("unlock: async function"):app_js.index("_showMainUI: function")]

    # After unlock the records show only once a profile is open...
    assert unlock.count("App._showMainUI()") == 1
    # ...and a page load (the launcher's path) makes the same choice.
    assert "if (!App._activeProfileId && !App._demoMode) {" in app_js
    # The picker shows why nothing opened.
    assert "data.profile_error" in app_js
