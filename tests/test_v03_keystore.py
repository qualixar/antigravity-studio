"""keystore: keychain first, private-file fallback, env vars win, never a full key in output."""

from __future__ import annotations

import sys

import pytest
from keyring.errors import NoKeyringError

from antigravity_studio import keystore
from antigravity_studio.errors import ErrorClass, StudioError
from tests.access_helpers import FAKE_KEY, OTHER_KEY, FakeKeyring, make_isolated


@pytest.fixture()
def isolated(tmp_path, monkeypatch):
    return make_isolated(tmp_path, monkeypatch)


posix_only = pytest.mark.skipif(sys.platform.startswith("win"), reason="POSIX file modes")


def test_mask_shows_last_four_only():
    assert keystore.mask(FAKE_KEY) == "...WXYZ"
    assert FAKE_KEY not in keystore.mask(FAKE_KEY)
    assert keystore.mask("short") == "..."
    assert keystore.mask("") == "..."


def test_store_in_keychain_and_read_back(tmp_path):
    kr = FakeKeyring()
    result = keystore.store_key(FAKE_KEY, keyring_module=kr, data_dir=tmp_path)
    assert result.stored_in == "keychain"
    assert result.masked == "...WXYZ"
    assert result.warnings == ()
    assert kr.store[(keystore.SERVICE, keystore.USERNAME)] == FAKE_KEY
    got = keystore.resolve_key(env={}, keyring_module=kr, data_dir=tmp_path)
    assert got.value == FAKE_KEY and got.source == "keychain" and got.masked == "...WXYZ"
    assert FAKE_KEY not in repr(got)


@pytest.mark.parametrize("fake", [
    FakeKeyring(priority=0), FakeKeyring(priority=-1), FakeKeyring(fail_with=NoKeyringError("none")),
])
def test_unusable_keychain_falls_back_to_private_file(fake, tmp_path):
    result = keystore.store_key(FAKE_KEY, keyring_module=fake, data_dir=tmp_path)
    assert result.stored_in == "file"
    assert any("no keychain" in w for w in result.warnings)
    path = tmp_path / "secrets" / "google_api_key"
    assert path.read_text(encoding="utf-8").strip() == FAKE_KEY
    got = keystore.resolve_key(env={}, keyring_module=fake, data_dir=tmp_path)
    assert got.source == "file" and got.value == FAKE_KEY


@posix_only
def test_fallback_file_is_mode_0600(tmp_path):
    keystore.store_key(FAKE_KEY, keyring_module=FakeKeyring(priority=0), data_dir=tmp_path)
    assert (tmp_path / "secrets" / "google_api_key").stat().st_mode & 0o777 == 0o600
    assert (tmp_path / "secrets").stat().st_mode & 0o777 == 0o700


def test_keychain_write_error_falls_back_to_file_with_warning(tmp_path):
    class Locked(FakeKeyring):
        def set_password(self, *a):
            raise keystore.KeyringError("locked")

    result = keystore.store_key(FAKE_KEY, keyring_module=Locked(), data_dir=tmp_path)
    assert result.stored_in == "file" and result.warnings


def test_storing_in_keychain_removes_stale_fallback_file(tmp_path):
    keystore.store_key(FAKE_KEY, keyring_module=FakeKeyring(priority=0), data_dir=tmp_path)
    keystore.store_key(OTHER_KEY, keyring_module=FakeKeyring(), data_dir=tmp_path)
    assert not (tmp_path / "secrets" / "google_api_key").exists()


def test_env_wins_and_google_beats_gemini(tmp_path):
    kr = FakeKeyring()
    keystore.store_key(FAKE_KEY, keyring_module=kr, data_dir=tmp_path)
    only_gemini = keystore.resolve_key(env={"GEMINI_API_KEY": OTHER_KEY}, keyring_module=kr, data_dir=tmp_path)
    assert only_gemini.source == "env:GEMINI_API_KEY" and only_gemini.value == OTHER_KEY
    both = keystore.resolve_key(
        env={"GOOGLE_API_KEY": FAKE_KEY, "GEMINI_API_KEY": OTHER_KEY}, keyring_module=kr, data_dir=tmp_path)
    assert both.source == "env:GOOGLE_API_KEY" and both.value == FAKE_KEY
    assert any("GEMINI_API_KEY" in w for w in both.warnings)
    assert FAKE_KEY not in " ".join(both.warnings) and OTHER_KEY not in " ".join(both.warnings)


def test_same_value_in_both_env_vars_has_no_warning(tmp_path):
    got = keystore.resolve_key(
        env={"GOOGLE_API_KEY": FAKE_KEY, "GEMINI_API_KEY": FAKE_KEY}, keyring_module=FakeKeyring(),
        data_dir=tmp_path)
    assert got.warnings == ()


def test_blank_env_values_are_ignored(tmp_path):
    got = keystore.resolve_key(env={"GOOGLE_API_KEY": "  "}, keyring_module=FakeKeyring(), data_dir=tmp_path)
    assert got is None


def test_resolve_none_when_nothing_stored(tmp_path):
    assert keystore.resolve_key(env={}, keyring_module=FakeKeyring(), data_dir=tmp_path) is None


def test_keychain_read_error_still_checks_file(tmp_path):
    keystore.store_key(FAKE_KEY, keyring_module=FakeKeyring(priority=0), data_dir=tmp_path)
    broken = FakeKeyring(fail_with=keystore.KeyringError("boom"))
    got = keystore.resolve_key(env={}, keyring_module=broken, data_dir=tmp_path)
    assert got.source == "file"


@pytest.mark.parametrize("bad", ["", "   ", "a b c", "key\nline2"])
def test_store_rejects_empty_or_whitespace_keys(bad, tmp_path):
    with pytest.raises(StudioError) as exc:
        keystore.store_key(bad, keyring_module=FakeKeyring(), data_dir=tmp_path)
    assert exc.value.failure.error_class is ErrorClass.FIX_INPUT


def test_store_trims_surrounding_whitespace(tmp_path):
    kr = FakeKeyring()
    keystore.store_key(f"  {FAKE_KEY}\n", keyring_module=kr, data_dir=tmp_path)
    assert kr.store[(keystore.SERVICE, keystore.USERNAME)] == FAKE_KEY


def test_delete_removes_from_keychain_and_file(tmp_path):
    kr = FakeKeyring()
    keystore.store_key(FAKE_KEY, keyring_module=kr, data_dir=tmp_path)
    secrets = tmp_path / "secrets"
    secrets.mkdir(exist_ok=True)
    (secrets / "google_api_key").write_text(OTHER_KEY, encoding="utf-8")
    removed = keystore.delete_key(keyring_module=kr, data_dir=tmp_path)
    assert sorted(removed) == ["file", "keychain"]
    assert keystore.resolve_key(env={}, keyring_module=kr, data_dir=tmp_path) is None
    assert keystore.delete_key(keyring_module=kr, data_dir=tmp_path) == ()


def test_delete_ignores_unusable_keychain(tmp_path):
    kr = FakeKeyring(fail_with=NoKeyringError("none"))
    assert keystore.delete_key(keyring_module=kr, data_dir=tmp_path) == ()


def test_require_key_raises_auth_when_missing(tmp_path):
    with pytest.raises(StudioError) as exc:
        keystore.require_key(env={}, keyring_module=FakeKeyring(), data_dir=tmp_path)
    assert exc.value.failure.error_class is ErrorClass.AUTH
    assert exc.value.failure.fix["command"] == "agstudio connect google"


def test_default_keyring_is_the_real_module():
    import keyring

    assert keystore._default_keyring() is keyring


def test_data_dir_defaults_to_user_data_dir(isolated, tmp_path):
    keystore.store_key(FAKE_KEY, keyring_module=FakeKeyring(priority=0))
    assert (tmp_path / "data" / "secrets" / "google_api_key").is_file()


def test_keychain_with_garbage_priority_counts_as_unusable(tmp_path):
    class Weird(FakeKeyring):
        def get_keyring(self):
            return type("B", (), {"priority": "high"})()

    assert keystore.store_key(FAKE_KEY, keyring_module=Weird(), data_dir=tmp_path).stored_in == "file"


def test_failed_file_write_leaves_no_temp_files(tmp_path, monkeypatch):
    monkeypatch.setattr(keystore.os, "replace", lambda *a: (_ for _ in ()).throw(OSError("disk full")))
    with pytest.raises(OSError):
        keystore.store_key(FAKE_KEY, keyring_module=FakeKeyring(priority=0), data_dir=tmp_path)
    assert list((tmp_path / "secrets").iterdir()) == []


def test_delete_when_keychain_has_nothing_stored(tmp_path):
    assert keystore.delete_key(keyring_module=FakeKeyring(), data_dir=tmp_path) == ()


def test_require_key_returns_the_resolved_key(tmp_path):
    got = keystore.require_key(env={"GOOGLE_API_KEY": FAKE_KEY}, keyring_module=FakeKeyring(), data_dir=tmp_path)
    assert got.value == FAKE_KEY
