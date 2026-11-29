from datetime import timedelta

import pytest

from telegram_knowledge_base.application import auth as auth_use_cases
from telegram_knowledge_base.application.auth import (
    authenticate,
    login,
    logout,
    setup_password,
)


class Store:
    def __init__(self) -> None:
        self.verifier: str | None = None
        self.sessions: set[str] = set()

    def has_password_verifier(self) -> bool:
        return self.verifier is not None

    def save_password_verifier(self, verifier: str) -> None:
        if self.verifier is not None:
            raise ValueError("The local password is already configured.")
        self.verifier = verifier

    def get_password_verifier(self) -> str | None:
        return self.verifier

    def create_session(
        self, token_hash: str, *, expires_in: timedelta = timedelta(hours=12)
    ) -> None:
        del expires_in
        self.sessions.add(token_hash)

    def delete_session(self, token_hash: str) -> None:
        self.sessions.discard(token_hash)

    def session_exists(self, token_hash: str) -> bool:
        return token_hash in self.sessions


class TimedStore(Store):
    def __init__(self) -> None:
        super().__init__()
        self.session_lifetimes: list[timedelta] = []

    def create_session(
        self, token_hash: str, *, expires_in: timedelta = timedelta(hours=12)
    ) -> None:
        self.session_lifetimes.append(expires_in)
        super().create_session(token_hash, expires_in=expires_in)


class ResettableStore(Store):
    def replace_password_verifier_and_revoke_sessions(self, verifier: str) -> None:
        self.verifier = verifier
        self.sessions.clear()


def test_first_setup_creates_verifier_but_never_stores_password() -> None:
    store = Store()
    password = "local-only-password"

    setup_password(store, password)

    assert store.verifier is not None
    assert password not in store.verifier
    assert store.sessions == set()


def test_setup_is_allowed_only_once() -> None:
    store = Store()
    setup_password(store, "local-only-password")

    with pytest.raises(ValueError):
        setup_password(store, "different-local-password")


def test_login_requires_the_configured_password_and_returns_random_token() -> None:
    store = Store()
    setup_password(store, "local-only-password")

    first = login(store, "local-only-password")
    second = login(store, "local-only-password")

    assert first != second
    assert authenticate(store, first) is True
    assert authenticate(store, second) is True
    with pytest.raises(ValueError):
        login(store, "wrong-password")


def test_logout_revokes_only_the_selected_opaque_session() -> None:
    store = Store()
    setup_password(store, "local-only-password")
    token = login(store, "local-only-password")
    other = login(store, "local-only-password")

    logout(store, token)

    assert authenticate(store, token) is False
    assert authenticate(store, other) is True


@pytest.mark.parametrize("token", [None, "", "forged-token"])
def test_missing_or_forged_session_is_unauthenticated(token: str | None) -> None:
    store = Store()
    assert authenticate(store, token) is False


@pytest.mark.parametrize(
    ("remember_browser", "expected_lifetime"),
    [
        (False, timedelta(hours=12)),
        (True, timedelta(days=30)),
    ],
)
def test_login_uses_the_selected_session_lifetime(
    remember_browser: bool, expected_lifetime: timedelta
) -> None:
    store = TimedStore()
    setup_password(store, "local-only-password")

    login(store, "local-only-password", remember_browser=remember_browser)

    assert store.session_lifetimes == [expected_lifetime]


def test_password_reset_replaces_verifier_and_revokes_every_session() -> None:
    store = ResettableStore()
    setup_password(store, "old-local-password")
    old_tokens = [
        login(store, "old-local-password"),
        login(store, "old-local-password"),
    ]
    reset_password = getattr(auth_use_cases, "reset_password", None)
    assert callable(reset_password), "A local password-reset use case is required."

    reset_password(store, "new-local-password")

    assert all(not authenticate(store, token) for token in old_tokens)
    with pytest.raises(ValueError):
        login(store, "old-local-password")
    assert authenticate(store, login(store, "new-local-password"))


@pytest.mark.parametrize("invalid_password", ["", "short"])
def test_invalid_reset_password_does_not_change_verifier_or_sessions(
    invalid_password: str,
) -> None:
    store = ResettableStore()
    setup_password(store, "old-local-password")
    token = login(store, "old-local-password")
    verifier = store.verifier
    reset_password = getattr(auth_use_cases, "reset_password", None)
    assert callable(reset_password), "A local password-reset use case is required."

    with pytest.raises(ValueError):
        reset_password(store, invalid_password)

    assert store.verifier == verifier
    assert authenticate(store, token)
