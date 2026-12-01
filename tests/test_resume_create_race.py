import importlib
import pkgutil

import pytest
from sqlalchemy.exc import IntegrityError

import app.models

for _m in pkgutil.iter_modules(app.models.__path__):
    importlib.import_module(f"app.models.{_m.name}")

from app.routers import resumes


class _Db:
    """Fails the first `collisions` commits the way a taken (user_id, user_resume_id) does."""

    def __init__(self, collisions):
        self.collisions, self.last, self.rollbacks = collisions, 0, 0

    def query(self, *_):
        return self

    def filter(self, *_):
        return self

    def with_for_update(self, **_):
        return self

    def first(self):
        return (1,)

    def scalar(self):
        return self.last

    def add(self, instance):
        self.pending = instance

    def commit(self):
        if self.collisions:
            self.collisions -= 1
            self.last += 1  # someone else took that id
            raise IntegrityError("insert", {}, Exception("uq_resumes_user_localid"))

    def rollback(self):
        self.rollbacks += 1

    def refresh(self, _):
        pass


def test_a_taken_id_is_retried_with_the_next_one():
    db = _Db(collisions=3)
    assert resumes._insert_resume(db, 1, title="T", template_id=None, content={}).user_resume_id == 4
    assert db.rollbacks == 3


def test_a_persistent_integrity_error_still_surfaces(monkeypatch):
    monkeypatch.setattr(resumes.time, "sleep", lambda _: None)
    with pytest.raises(IntegrityError):
        resumes._insert_resume(_Db(collisions=10_000), 1, title="T", template_id=None, content={})
