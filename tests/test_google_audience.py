import importlib
import pkgutil
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException

import app.models

for _m in pkgutil.iter_modules(app.models.__path__):
    importlib.import_module(f"app.models.{_m.name}")

from app.routers import auth as auth_router
from app.schemas.user_schema import GoogleAuthRequest


class _FakeQuery:
    def __init__(self, result):
        self._result = result

    def filter(self, *a, **k):
        return self

    def first(self):
        return self._result

    def delete(self, *, synchronize_session):
        return 0


class _FakeDb:
    def query(self, *a, **k):
        return _FakeQuery(None)

    def add(self, *a, **k):
        pass

    def commit(self):
        pass

    def refresh(self, obj):
        obj.id = 1


def _resp(status_code, body):
    r = MagicMock()
    r.status_code = status_code
    r.json.return_value = body
    return r


def _payload():
    return GoogleAuthRequest(credential="some-access-token", turnstile_token="x")


def test_fails_closed_when_client_id_is_not_configured(monkeypatch):
    monkeypatch.setattr(auth_router, "GOOGLE_CLIENT_ID", "")
    monkeypatch.setattr(auth_router, "verify_turnstile", lambda *a, **k: None)
    calls = []
    monkeypatch.setattr(auth_router.httpx, "get", lambda *a, **k: calls.append(1) or _resp(200, {}))

    with pytest.raises(HTTPException) as exc:
        auth_router.google_auth(_payload(), MagicMock(), _FakeDb())

    assert exc.value.status_code == 401
    assert calls == []  # never even calls Google without a client ID to check against


def test_rejects_a_token_issued_to_a_different_app(monkeypatch):
    monkeypatch.setattr(auth_router, "GOOGLE_CLIENT_ID", "jobsynk-client-id")
    monkeypatch.setattr(auth_router, "verify_turnstile", lambda *a, **k: None)
    monkeypatch.setattr(
        auth_router.httpx, "get",
        lambda url, **k: _resp(200, {"aud": "some-other-app-client-id"}) if "tokeninfo" in url else _resp(200, {}),
    )

    with pytest.raises(HTTPException) as exc:
        auth_router.google_auth(_payload(), MagicMock(), _FakeDb())

    assert exc.value.status_code == 401


def test_accepts_a_token_issued_to_jobsynk(monkeypatch):
    monkeypatch.setattr(auth_router, "GOOGLE_CLIENT_ID", "jobsynk-client-id")
    monkeypatch.setattr(auth_router, "verify_turnstile", lambda *a, **k: None)

    def _get(url, **k):
        if "tokeninfo" in url:
            return _resp(200, {"aud": "jobsynk-client-id"})
        return _resp(200, {"sub": "google-sub-1", "email": "person@example.com", "email_verified": True, "name": "Person"})

    monkeypatch.setattr(auth_router.httpx, "get", _get)

    result = auth_router.google_auth(_payload(), MagicMock(), _FakeDb())

    assert result.access_token
