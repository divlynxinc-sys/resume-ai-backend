"""Session rotation against a real (in-memory SQLite) database."""
import importlib
import pkgutil
from datetime import timedelta

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

import app.models

for _m in pkgutil.iter_modules(app.models.__path__):
    importlib.import_module(f"app.models.{_m.name}")

from app.core.security import get_current_user
from app.models.auth_session import AuthSession
from app.models.user import User
from app.models.user_settings import UserSettings
from app.routers.auth import logout, refresh_tokens
from app.schemas.user_schema import TokenRefresh
from app.utils import auth_sessions
from app.utils.auth_utils import create_access_token, create_refresh_token


@pytest.fixture
def db():
    engine = create_engine("sqlite://")
    User.metadata.create_all(engine, tables=[User.__table__, UserSettings.__table__, AuthSession.__table__])
    with Session(engine) as session:
        yield session


@pytest.fixture
def user(db):
    row = User(name="A", email="a@example.com", password_hash="x", role="user", token_version=1,
               onboarding_completed=True)
    db.add(row)
    db.commit()
    return row


def _refresh(db, token):
    return refresh_tokens(TokenRefresh(refresh_token=token), db)


def _rejected(call):
    with pytest.raises(HTTPException) as error:
        call()
    assert error.value.status_code == 401


def test_refreshing_one_session_leaves_the_other_signed_in(db, user):
    first, second = auth_sessions.start_session(db, user), auth_sessions.start_session(db, user)
    renewed = _refresh(db, first.refresh_token)
    assert get_current_user(second.access_token, db).id == user.id
    assert get_current_user(renewed.access_token, db).id == user.id
    assert _refresh(db, second.refresh_token).access_token


def test_a_just_replaced_token_is_accepted_and_leads_to_the_same_token(db, user):
    first = auth_sessions.start_session(db, user)
    winner = _refresh(db, first.refresh_token)
    racer = _refresh(db, first.refresh_token)
    assert _refresh(db, racer.refresh_token).access_token
    assert get_current_user(winner.access_token, db).id == user.id


def test_a_late_replay_ends_only_that_session(db, user, monkeypatch):
    first, second = auth_sessions.start_session(db, user), auth_sessions.start_session(db, user)
    renewed = _refresh(db, first.refresh_token)
    monkeypatch.setattr(auth_sessions, "REUSE_GRACE", timedelta(seconds=-1))
    _rejected(lambda: _refresh(db, first.refresh_token))
    _rejected(lambda: get_current_user(renewed.access_token, db))
    _rejected(lambda: _refresh(db, renewed.refresh_token))
    assert get_current_user(second.access_token, db).id == user.id


def test_a_pre_session_refresh_token_is_adopted_once(db, user, monkeypatch):
    legacy = create_refresh_token(subject=str(user.id), token_version=1)
    assert _refresh(db, legacy).access_token
    monkeypatch.setattr(auth_sessions, "REUSE_GRACE", timedelta(seconds=-1))
    _rejected(lambda: _refresh(db, legacy))


def test_logout_ends_only_the_current_session(db, user):
    here, elsewhere = auth_sessions.start_session(db, user), auth_sessions.start_session(db, user)
    logout(here.access_token, db, user)
    _rejected(lambda: get_current_user(here.access_token, db))
    _rejected(lambda: _refresh(db, here.refresh_token))
    assert get_current_user(elsewhere.access_token, db).id == user.id


def test_logout_with_a_pre_session_token_signs_out_everywhere(db, user):
    pair = auth_sessions.start_session(db, user)
    logout(create_access_token(subject=str(user.id), token_version=1), db, user)
    _rejected(lambda: get_current_user(pair.access_token, db))


def test_bumping_token_version_still_ends_every_session(db, user):
    pair = auth_sessions.start_session(db, user)
    user.token_version += 1
    db.commit()
    _rejected(lambda: get_current_user(pair.access_token, db))
    _rejected(lambda: _refresh(db, pair.refresh_token))
