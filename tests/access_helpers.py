"""Fakes and fixtures shared by the access-lane tests. No real keychain, no network."""

from __future__ import annotations

from antigravity_studio import keystore

FAKE_KEY = "AIzaSyFAKEFAKEFAKEFAKEFAKEFAKE0123WXYZ"
OTHER_KEY = "AIzaSyOTHEROTHEROTHEROTHEROTHER456QRST"


class FakeBackend:
    def __init__(self, priority: float = 5) -> None:
        self.priority = priority


class FakeKeyring:
    """Stands in for the ``keyring`` module: in-memory, with a selectable backend priority."""

    def __init__(self, priority: float = 5, fail_with: Exception | None = None) -> None:
        self.backend = FakeBackend(priority)
        self.fail_with = fail_with
        self.store: dict[tuple[str, str], str] = {}

    def get_keyring(self):
        return self.backend

    def get_password(self, service, username):
        if self.fail_with:
            raise self.fail_with
        return self.store.get((service, username))

    def set_password(self, service, username, password):
        if self.fail_with:
            raise self.fail_with
        self.store[(service, username)] = password

    def delete_password(self, service, username):
        if self.fail_with:
            raise self.fail_with
        if (service, username) not in self.store:
            raise keystore.PasswordDeleteError("not found")
        del self.store[(service, username)]


def make_isolated(tmp_path, monkeypatch) -> FakeKeyring:
    """Private data dir, no Google env vars, and a fake keychain instead of the real one."""
    monkeypatch.setenv("AGSTUDIO_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    fake = FakeKeyring()
    monkeypatch.setattr(keystore, "_default_keyring", lambda: fake)
    return fake
