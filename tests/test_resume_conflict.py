from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.routers import resumes
from app.schemas.resume_schema import ResumeSection, ResumeUpdate

LOADED = datetime(2026, 12, 1, 10, 0, 0, 123456, tzinfo=timezone.utc)


def _save(monkeypatch, stored_at, base):
    resume = SimpleNamespace(content={"summary": "saved"}, updated_at=stored_at)
    monkeypatch.setattr(resumes, "_get_owned_resume", lambda *a, **k: resume)
    db = SimpleNamespace(add=lambda _: None, commit=lambda: None, refresh=lambda _: None)
    result = resumes.patch_content(
        resume_id=1, section=ResumeSection.summary, merge_custom=False, payload="mine",
        base_updated_at=base, db=db, user=SimpleNamespace(id=1),
    )
    return resume, result


def test_a_save_based_on_the_current_version_succeeds_and_returns_the_new_one(monkeypatch):
    resume, result = _save(monkeypatch, LOADED, LOADED)
    assert resume.content["summary"] == "mine"
    assert result["updated_at"] == resume.updated_at != LOADED


def test_a_save_based_on_an_older_version_is_rejected_and_changes_nothing(monkeypatch):
    with pytest.raises(HTTPException) as error:
        _save(monkeypatch, LOADED + timedelta(seconds=1), LOADED)
    assert error.value.status_code == 409
    assert error.value.detail["code"] == "resume_conflict"


def test_a_naive_database_timestamp_still_matches(monkeypatch):
    assert _save(monkeypatch, LOADED.replace(tzinfo=None), LOADED)[0].content["summary"] == "mine"


def test_clients_that_send_no_version_keep_the_old_behaviour(monkeypatch):
    assert _save(monkeypatch, LOADED, None)[0].content["summary"] == "mine"


def test_a_stale_rename_is_rejected_too(monkeypatch):
    resume = SimpleNamespace(title="Old", updated_at=LOADED + timedelta(seconds=1))
    monkeypatch.setattr(resumes, "_get_owned_resume", lambda *a, **k: resume)
    with pytest.raises(HTTPException) as error:
        resumes.update_resume(1, ResumeUpdate(title="New"), base_updated_at=LOADED,
                              db=SimpleNamespace(), user=SimpleNamespace(id=1))
    assert error.value.status_code == 409
    assert resume.title == "Old"
