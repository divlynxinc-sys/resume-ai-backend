import importlib
import pkgutil
from datetime import datetime, timezone

import pytest
from fastapi import HTTPException

import app.models

for _m in pkgutil.iter_modules(app.models.__path__):
    importlib.import_module(f"app.models.{_m.name}")

from app.utils.export_rate_limit import (
    EXPORT_LIMIT_PER_WINDOW,
    enforce_export_rate_limit,
)


class _FakeQuery:
    def __init__(self, scalar_result):
        self._scalar_result = scalar_result

    def filter(self, *a, **k):
        return self

    def scalar(self):
        return self._scalar_result


class _FakeDb:
    def __init__(self, count):
        self._count = count
        self.added = []
        self.committed = False
        self._call = 0

    def query(self, *a, **k):
        self._call += 1
        # First call in the function is the count(), second is min() (only
        # reached when over the limit).
        if self._call == 1:
            return _FakeQuery(self._count)
        return _FakeQuery(datetime.now(timezone.utc))

    def add(self, *a, **k):
        self.added.append(a)

    def commit(self):
        self.committed = True


class _User:
    def __init__(self, role="user"):
        self.id = 1
        self.role = role


def test_records_an_event_when_under_the_limit():
    db = _FakeDb(count=EXPORT_LIMIT_PER_WINDOW - 1)
    enforce_export_rate_limit(db, _User(), "resume_export_pdf")
    assert db.committed is True
    assert len(db.added) == 1


def test_rejects_with_429_at_the_limit():
    db = _FakeDb(count=EXPORT_LIMIT_PER_WINDOW)
    with pytest.raises(HTTPException) as exc:
        enforce_export_rate_limit(db, _User(), "resume_export_pdf")
    assert exc.value.status_code == 429
    assert exc.value.detail["code"] == "export_rate_limited"
    assert db.committed is False


def test_admin_bypasses_the_limit():
    db = _FakeDb(count=EXPORT_LIMIT_PER_WINDOW + 50)
    enforce_export_rate_limit(db, _User(role="admin"), "resume_export_pdf")
    assert db.committed is False
    assert db.added == []
