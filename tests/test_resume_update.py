from datetime import datetime, timezone
from types import SimpleNamespace

from app.routers import resumes
from app.schemas.resume_schema import ResumeUpdate


def _update(monkeypatch, content):
    now = datetime.now(timezone.utc)
    stored = SimpleNamespace(
        user_resume_id=1, title="T", template_id=None, status="draft", created_at=now, updated_at=now,
        content={"summary": "old", "skills": ["Python"], "custom": {"social_urls": {"github": []}}},
    )
    monkeypatch.setattr(resumes, "_get_owned_resume", lambda *_, **__: stored)
    db = SimpleNamespace(add=lambda _: None, commit=lambda: None, refresh=lambda _: None)
    resumes.update_resume(1, ResumeUpdate(content=content), db=db, user=SimpleNamespace(id=1))
    return stored.content


def test_content_is_stored_as_plain_json(monkeypatch):
    saved = _update(monkeypatch, {"summary": "new", "experience": [{"role": "Dev", "company": "X", "start_date": "2020", "end_date": "2021"}]})
    assert saved["summary"] == "new"
    assert isinstance(saved["experience"][0], dict)


def test_sections_that_were_not_sent_are_kept(monkeypatch):
    saved = _update(monkeypatch, {"summary": "new"})
    assert saved["skills"] == ["Python"]
    assert saved["custom"] == {"social_urls": {"github": []}}


def test_a_sent_empty_section_clears_it(monkeypatch):
    assert _update(monkeypatch, {"skills": []})["skills"] == []
