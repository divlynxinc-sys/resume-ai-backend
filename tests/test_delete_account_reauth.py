import importlib
import pkgutil
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

import app.models

for _m in pkgutil.iter_modules(app.models.__path__):
    importlib.import_module(f"app.models.{_m.name}")

from app.routers import auth, profile, settings
from app.schemas.settings_schema import DeleteAccountRequest
from app.utils.auth_utils import hash_password

PASSWORD = "Passw0rd!del"
HASH = hash_password(PASSWORD)


def _user(password_hash=HASH, google_sub=None):
    return SimpleNamespace(id=1, email="a@example.com", name="A", role="user", password_hash=password_hash,
                           google_sub=google_sub, is_deleted=False, token_version=1, phone=None, location=None,
                           linkedin_url=None, portfolio_url=None, credits_remaining=0, onboarding_completed=True)


class _Db:
    commits = 0

    def add(self, _):
        pass

    def commit(self):
        self.commits += 1


def _google(monkeypatch, status=200, **info):
    body = {"aud": "our-client", "sub": "g-1", "expires_in": "3590", **info}
    monkeypatch.setattr(auth, "GOOGLE_CLIENT_ID", "our-client")
    monkeypatch.setattr(auth.httpx, "get", lambda *a, **k: SimpleNamespace(status_code=status, json=lambda: body))


def _delete(user, **proof):
    db = _Db()
    settings.delete_my_account(DeleteAccountRequest(**proof) if proof else None, db=db, user=user)
    return db


def _refused(user, **proof):
    with pytest.raises(HTTPException) as caught:
        _delete(user, **proof)
    assert caught.value.status_code == 400  # never 401: the client must not treat it as an expired session
    assert user.is_deleted is False and user.email == "a@example.com" and user.token_version == 1
    return caught.value.detail


@pytest.mark.parametrize("proof", [{}, {"password": ""}, {"password": "wrong-password"}, {"google_credential": "t"}])
def test_password_account_needs_its_password(monkeypatch, proof):
    _google(monkeypatch)
    assert "password" in _refused(_user(), **proof).lower()


def test_correct_password_deletes():
    user = _user()
    assert _delete(user, password=PASSWORD).commits == 1
    assert user.is_deleted and user.token_version == 2 and user.email.endswith("@deleted.invalid")


@pytest.mark.parametrize("proof", [{}, {"password": PASSWORD}])
def test_google_only_account_needs_google(proof):
    assert "Google" in _refused(_user(None, "g-1"), **proof)


def test_fresh_confirmation_from_the_linked_google_account_deletes(monkeypatch):
    _google(monkeypatch)
    for user in (_user(None, "g-1"), _user(HASH, "g-1")):
        assert _delete(user, google_credential="t").commits == 1 and user.is_deleted and user.google_sub is None


@pytest.mark.parametrize("info", [
    {"sub": "someone-else"}, {"sub": None}, {"aud": "another-app", "azp": "another-app"},
    {"expires_in": "2999"}, {"expires_in": None}, {"status": 400},
])
def test_unfit_google_tokens_are_refused(monkeypatch, info):
    _google(monkeypatch, status=info.pop("status", 200), **info)
    _refused(_user(None, "g-1"), google_credential="t")


def test_account_with_no_way_to_confirm_is_told_how_to_get_one():
    assert "Forgot password" in _refused(_user(None, None), password="x")


@pytest.mark.parametrize("password_hash, google_sub, expected", [(HASH, None, (True, False)), (None, "g", (False, True))])
def test_profile_says_how_the_account_can_confirm(password_hash, google_sub, expected):
    public = profile._user_public(_user(password_hash, google_sub))
    assert (public.has_password, public.google_linked) == expected
