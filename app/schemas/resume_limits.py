"""Size and type limits for resume content sent by clients.

These models only *check* a request: the payload is stored exactly as sent, so
unknown keys survive and reads of older rows are never rejected. The shared
``ResumeContent`` model is left alone because the upload parser also uses it.
"""
import json
from typing import Annotated, Any, List, Literal

from pydantic import BaseModel, EmailStr, Field, StringConstraints, TypeAdapter, ValidationError

TITLE_MAX = 255  # resumes.title is varchar(255)
LONG_TEXT_MAX = 20_000
SECTION_MAX_CHARS = 500_000  # serialized size of one section, unknown keys included

Title = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=TITLE_MAX)]
ResumeStatus = Literal["draft", "completed"]

Short = Annotated[str, StringConstraints(max_length=500)]
Long = Annotated[str, StringConstraints(max_length=LONG_TEXT_MAX)]
Date = Annotated[str, StringConstraints(max_length=50)]
# info.* is copied onto the users table by /profile/sync-from-resume: match its columns.
Name = Annotated[str, StringConstraints(max_length=255)]
Phone = Annotated[str, StringConstraints(max_length=50)]
Location = Annotated[str, StringConstraints(max_length=255)]
Url = Annotated[str, StringConstraints(max_length=512)]


class _Info(BaseModel):
    full_name: Name | None = None
    email: EmailStr | Literal[""] | None = None
    phone: Phone | None = None
    location: Location | None = None
    linkedin_url: Url | None = None
    portfolio_url: Url | None = None


class _Experience(BaseModel):
    role: Short | None = None
    company: Short | None = None
    start_date: Date | None = None
    end_date: Date | None = None
    location: Short | None = None
    description: Long | None = None


class _Education(BaseModel):
    school: Short | None = None
    degree: Short | None = None
    start_date: Date | None = None
    end_date: Date | None = None
    location: Short | None = None
    field_of_study: Short | None = None


class _JobDescription(BaseModel):
    job_title: Short | None = None
    company: Short | None = None
    location: Short | None = None
    description: Long | None = None


_SECTIONS: dict[str, TypeAdapter] = {
    "info": TypeAdapter(_Info),
    "experience": TypeAdapter(Annotated[List[_Experience], Field(max_length=50)]),
    "education": TypeAdapter(Annotated[List[_Education], Field(max_length=30)]),
    "skills": TypeAdapter(Annotated[List[Short], Field(max_length=200)]),
    "summary": TypeAdapter(Long),
    "job_description": TypeAdapter(_JobDescription),
    "custom": TypeAdapter(dict[str, Any]),
}


def _path(section: str, loc: tuple) -> str:
    where = section
    for part in loc:
        if isinstance(part, int):
            where += f"[{part}]"
        elif part.isidentifier():
            where += f".{part}"
        else:  # pydantic's internal union-branch label
            break
    return where


def section_error(section: str, value: Any) -> str | None:
    """A readable reason why ``value`` may not be stored in ``section``, or None."""
    try:
        _SECTIONS[section].validate_python(value, strict=False)
    except ValidationError as exc:
        first = exc.errors()[0]
        return f"{_path(section, first['loc'])}: {first['msg']}"
    if len(json.dumps(value, ensure_ascii=False)) > SECTION_MAX_CHARS:
        return f"{section}: content is larger than {SECTION_MAX_CHARS:,} characters"
    return None


def check_content(content: BaseModel | None) -> BaseModel | None:
    """Validator for a whole ``ResumeContent`` sent on create or update."""
    if content is None:
        return None
    sent = content.model_dump(mode="json", include=content.model_fields_set)
    for section, value in sent.items():
        error = section_error(section, value)
        if error:
            raise ValueError(error)
    return content
