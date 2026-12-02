import importlib
import pkgutil
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import app.models

for _m in pkgutil.iter_modules(app.models.__path__):
    importlib.import_module(f"app.models.{_m.name}")

from app.middleware.session import _record_activity
from app.models.session_tracking import UserSessionLog
from app.models.user import User


class _Query:
    def __init__(self, model, db):
        self.model = model
        self.db = db

    def filter(self, *a, **k):
        return self

    def first(self):
        if self.model is User:
            return self.db.user
        return self.db.existing_session

    def delete(self, **k):
        self.db.deleted = True
        return 0


class _FakeDb:
    def __init__(self, *, user, existing_session=None):
        self.user = user
        self.existing_session = existing_session
        self.added = []
        self.committed = False
        self.deleted = False

    def query(self, model):
        return _Query(model, self)

    def add(self, obj):
        self.added.append(obj)

    def commit(self):
        self.committed = True

    def close(self):
        pass


def _user(token_version=1):
    return SimpleNamespace(id=1, token_version=token_version)


def test_within_idle_threshold_does_not_write(monkeypatch):
    now = datetime.now(timezone.utc)
    existing = UserSessionLog(id=5, user_id=1, last_seen=now - timedelta(seconds=10), last_path="/old/")
    db = _FakeDb(user=_user(), existing_session=existing)
    monkeypatch.setattr("app.middleware.session.SessionLocal", lambda: db)

    _record_activity(1, 1, "127.0.0.1", "pytest", "/new/", timedelta(minutes=1))

    assert db.committed is False
    assert existing.last_path == "/old/"  # unchanged


def test_beyond_idle_threshold_writes_new_activity(monkeypatch):
    now = datetime.now(timezone.utc)
    existing = UserSessionLog(id=5, user_id=1, last_seen=now - timedelta(minutes=5), last_path="/old/")
    db = _FakeDb(user=_user(), existing_session=existing)
    monkeypatch.setattr("app.middleware.session.SessionLocal", lambda: db)

    _record_activity(1, 1, "127.0.0.1", "pytest", "/new/", timedelta(minutes=1))

    assert db.committed is True
    assert existing.last_path == "/new/"


def test_a_db_error_is_swallowed_not_raised(monkeypatch):
    class _BoomDb(_FakeDb):
        def commit(self):
            raise RuntimeError("db is down")

    db = _BoomDb(user=_user(), existing_session=None)
    monkeypatch.setattr("app.middleware.session.SessionLocal", lambda: db)

    _record_activity(1, 1, "127.0.0.1", "pytest", "/new/", timedelta(minutes=1))  # must not raise


def test_mismatched_token_version_is_a_no_op(monkeypatch):
    db = _FakeDb(user=_user(token_version=2), existing_session=None)
    monkeypatch.setattr("app.middleware.session.SessionLocal", lambda: db)

    _record_activity(1, 1, "127.0.0.1", "pytest", "/new/", timedelta(minutes=1))

    assert db.committed is False


def test_new_session_cleans_up_rows_past_retention(monkeypatch):
    db = _FakeDb(user=_user(), existing_session=None)
    monkeypatch.setattr("app.middleware.session.SessionLocal", lambda: db)

    _record_activity(1, 1, "127.0.0.1", "pytest", "/new/", timedelta(minutes=1))

    assert db.deleted is True
    assert db.committed is True
    assert len(db.added) == 1
