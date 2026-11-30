from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException

from app.routers import auth as auth_router
from app.schemas.user_schema import UserLogin


class _FakeQuery:
    def __init__(self, result):
        self._result = result

    def filter(self, *a, **k):
        return self

    def first(self):
        return self._result


class _FakeDb:
    def __init__(self, result):
        self._result = result

    def query(self, *a, **k):
        return _FakeQuery(self._result)


class _FakeUser:
    def __init__(self, password_hash):
        self.id = 1
        self.email = "real@example.com"
        self.password_hash = password_hash
        self.token_version = 1
        self.role = "user"


def _login(db, email, password, monkeypatch, calls):
    monkeypatch.setattr(auth_router, "verify_turnstile", lambda *a, **k: None)

    def _recording_verify(plain, hashed):
        calls.append(hashed)
        return False

    monkeypatch.setattr(auth_router, "verify_password", _recording_verify)
    payload = UserLogin(email=email, password=password, turnstile_token="x")
    request = MagicMock()
    request.client.host = "127.0.0.1"
    with pytest.raises(HTTPException) as exc:
        auth_router.login(payload, request, db)
    assert exc.value.status_code == 401
    assert exc.value.detail == "Invalid email or password"


def test_unknown_email_still_hashes_against_a_dummy_value(monkeypatch):
    calls: list[str] = []
    _login(_FakeDb(None), "nobody@example.com", "wrong", monkeypatch, calls)
    assert calls == [auth_router._DUMMY_PASSWORD_HASH]


def test_google_only_account_still_hashes_against_a_dummy_value(monkeypatch):
    calls: list[str] = []
    _login(_FakeDb(_FakeUser(None)), "real@example.com", "wrong", monkeypatch, calls)
    assert calls == [auth_router._DUMMY_PASSWORD_HASH]


def test_real_account_hashes_against_its_own_password(monkeypatch):
    calls: list[str] = []
    _login(_FakeDb(_FakeUser("real-hash")), "real@example.com", "wrong", monkeypatch, calls)
    assert calls == ["real-hash"]
