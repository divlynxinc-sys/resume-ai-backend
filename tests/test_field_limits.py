from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from app.routers import resumes
from app.schemas.resume_limits import LONG_TEXT_MAX, section_error
from app.schemas.resume_schema import ResumeContent, ResumeCreate, ResumeSection, ResumeUpdate
from app.schemas.settings_schema import UserSettingsUpdate
from app.schemas.user_schema import ProfileUpdate, UserCreate

# Exactly what the builder sends (frontend localToApiSection), empty strings included.
BUILDER = {
    "info": {"full_name": "Jamie Lee", "email": "jamie@example.com", "phone": "+92 300 1234567",
             "location": "", "linkedin_url": "linkedin.com/in/jamie", "portfolio_url": ""},
    "experience": [{"role": "Dev", "company": "Co", "start_date": "Jan 2020", "end_date": "", "location": "",
                    "description": "Line one\nLine two"}],
    "education": [{"school": "NUST", "degree": "BSc", "start_date": "2015", "end_date": "2019", "location": "",
                   "field_of_study": ""}],
    "skills": ["Python", "SQL"],
    "summary": "",
    "job_description": {"job_title": "Dev", "company": "Co", "description": "x" * 8000, "location": ""},
    "custom": {"projects": [{"title": "P", "link": "", "bullets": ["a"]}], "sections": [{"title": "Awards", "content": "x"}],
               "skillCategories": [{"category": "Skills", "skills": ["Python"]}]},
}


@pytest.mark.parametrize("section", BUILDER)
def test_builder_payloads_are_accepted(section):
    assert section_error(section, BUILDER[section]) is None


def test_whole_builder_content_and_defaults_are_accepted():
    assert section_error("info", ResumeContent().info.model_dump()) is None
    assert ResumeUpdate(content=BUILDER).content.skills == ["Python", "SQL"]
    assert ResumeCreate(title="New Resume", content=ResumeContent().model_dump()).content is not None


def test_unknown_keys_and_nulls_are_tolerated():
    assert section_error("experience", [{"role": None, "extra": {"a": 1}}]) is None


def test_legacy_oversized_section_is_preserved_until_edited(monkeypatch):
    long_summary = "s" * (LONG_TEXT_MAX + 1)
    resume = SimpleNamespace(content={"summary": long_summary, "skills": []})
    monkeypatch.setattr(resumes, "_get_owned_resume", lambda *args, **kwargs: resume)
    saved = []
    db = SimpleNamespace(add=saved.append, commit=lambda: None, refresh=lambda _: None)
    user = SimpleNamespace(id=1)

    with pytest.raises(HTTPException) as exc:
        resumes.patch_content(1, ResumeSection.summary, False, long_summary, db=db, user=user)
    assert exc.value.status_code == 422
    assert exc.value.detail.startswith("summary:")
    assert not saved

    result = resumes.patch_content(1, ResumeSection.skills, False, ["Python"], db=db, user=user)
    assert result["content"] == ["Python"]
    assert resume.content == {"summary": long_summary, "skills": ["Python"]}


@pytest.mark.parametrize("section, value, where", [
    ("summary", "s" * (LONG_TEXT_MAX + 1), "summary"),
    ("summary", ["x"], "summary"),
    ("skills", [1], "skills[0]"),
    ("skills", ["a"] * 201, "skills"),
    ("skills", ["a" * 501], "skills[0]"),
    ("experience", ["str"], "experience[0]"),
    ("experience", [{"role": 5}], "experience[0].role"),
    ("experience", [{}] * 51, "experience"),
    ("education", [{"school": "s" * 501}], "education[0].school"),
    ("info", {"email": "nope"}, "info.email"),
    ("info", {"full_name": 5}, "info.full_name"),
    ("info", {"phone": "1" * 51}, "info.phone"),
    ("info", {"portfolio_url": "u" * 513}, "info.portfolio_url"),
    ("job_description", {"description": "x" * (LONG_TEXT_MAX + 1)}, "job_description.description"),
    ("custom", "text", "custom"),
    ("custom", {"blob": "x" * 500_001}, "custom"),
    ("experience", [{"unknown": "x" * 500_001}], "experience"),
])
def test_bad_sections_are_refused_with_the_field_name(section, value, where):
    error = section_error(section, value)
    assert error and error.startswith(where + ":"), error


@pytest.mark.parametrize("model, fields", [
    (ResumeCreate, {"title": "t" * 256}),
    (ResumeCreate, {"title": ""}),
    (ResumeCreate, {"title": "   "}),
    (ResumeCreate, {"title": "ok", "template_id": 0}),
    (ResumeCreate, {"title": "ok", "content": {"summary": "s" * (LONG_TEXT_MAX + 1)}}),
    (ResumeUpdate, {"title": "t" * 256}),
    (ResumeUpdate, {"status": "z"}),
    (ResumeUpdate, {"content": {"skills": ["a"] * 201}}),
    (ProfileUpdate, {"name": "   "}),
    (ProfileUpdate, {"name": "n" * 256}),
    (ProfileUpdate, {"phone": "1" * 51}),
    (ProfileUpdate, {"location": "l" * 256}),
    (ProfileUpdate, {"linkedin_url": "u" * 513}),
    (UserSettingsUpdate, {"accent_color": "a" * 51}),
    (UserSettingsUpdate, {"accent_color": ""}),
    (UserCreate, {"name": "  ", "email": "a@example.com", "password": "Passw0rd!"}),
])
def test_bad_requests_are_refused(model, fields):
    with pytest.raises(ValidationError):
        model(**fields)


def test_limits_are_inclusive_and_blank_optional_profile_fields_still_clear():
    assert ResumeCreate(title="t" * 255).title == "t" * 255
    assert ResumeUpdate(status="completed", title="  Trimmed  ").title == "Trimmed"
    assert section_error("summary", "s" * LONG_TEXT_MAX) is None
    assert ProfileUpdate(phone="", linkedin_url="").phone == ""


class _NoTemplate:
    def query(self, *_):
        return self

    def filter(self, *_):
        return self

    def first(self):
        return None


def test_unknown_template_is_refused_and_none_is_allowed():
    resumes._require_template(_NoTemplate(), None)
    with pytest.raises(HTTPException) as caught:
        resumes._require_template(_NoTemplate(), 999999)
    assert caught.value.status_code == 422
