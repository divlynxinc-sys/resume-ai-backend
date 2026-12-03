import importlib
import io
import pkgutil
from types import SimpleNamespace

import pytest
from docx import Document
from fastapi import HTTPException

import app.models

for _m in pkgutil.iter_modules(app.models.__path__):
    importlib.import_module(f"app.models.{_m.name}")

from app.routers import export, interviews, settings
from app.schemas.settings_schema import UserSettingsUpdate
from app.utils import ai_client
from app.utils.pdf_renderer import MAX_HTML_BYTES, PdfRenderError

SECRET = "/srv/internal/path token=abc123"


@pytest.fixture(autouse=True)
def _no_rate_limit(monkeypatch):
    monkeypatch.setattr(export, "enforce_export_rate_limit", lambda *a, **k: None)


def _status(call):
    with pytest.raises(HTTPException) as caught:
        call()
    return caught.value.status_code, str(caught.value.detail)


def pdf(html):
    return export.export_pdf(export.PdfExportRequest(html=html), user=None, db=None)


def docx(content):
    return export.export_docx(export.DocxExportRequest(content=content), user=None, db=None)


@pytest.mark.parametrize("html, code", [("", 422), (" \n ", 422), ("x" * (MAX_HTML_BYTES + 1), 413)], ids=["empty", "blank", "oversized"])
def test_empty_and_oversized_html_are_client_errors_and_never_rendered(monkeypatch, html, code):
    monkeypatch.setattr(export, "render_html_to_pdf", lambda _: pytest.fail("rendered"))
    assert _status(lambda: pdf(html))[0] == code


@pytest.mark.parametrize("error, code", [(PdfRenderError(SECRET), 503), (RuntimeError(SECRET), 500)])
def test_render_failures_do_not_leak(monkeypatch, caplog, error, code):
    def boom(_):
        raise error

    monkeypatch.setattr(export, "render_html_to_pdf", boom)
    status, detail = _status(lambda: pdf("<p>x</p>"))
    assert status == code and SECRET not in detail
    assert SECRET in caplog.text  # still available to operators


@pytest.mark.parametrize("content", [
    {"resume": 5}, {"resume": {"experiences": "abc"}}, {"candidate_info": [1]}, {"resume": {"skills": [5]}},
    {"resume": {"projects": [{"bullets": 7}]}}, {"resume": {"education": [5]}},
])
def test_malformed_docx_content_is_422_without_python_text(content):
    status, detail = _status(lambda: docx(content))
    assert status == 422 and "object" not in detail and "Error" not in detail


def test_control_characters_from_pasted_text_no_longer_break_word_export():
    reply = docx({"candidate_info": {"name": "Jamie\x0bLee"}, "resume": {"summary": "a\x00b\x1fc\ud800 line\nnext\ttab"}})
    text = "\n".join(p.text for p in Document(io.BytesIO(reply.body)).paragraphs)
    assert "Jamie Lee" in text and "a b c" in text and "next" in text


@pytest.mark.parametrize("field", list(UserSettingsUpdate.model_fields))
def test_null_preference_is_422(monkeypatch, field):
    monkeypatch.setattr(settings, "_get_or_create_settings", lambda *a: object())

    class User:
        id = 1

    status, detail = _status(lambda: settings.update_preferences(UserSettingsUpdate(**{field: None}), db=None, user=User()))
    assert status == 422 and field in detail


def test_ai_failures_do_not_leak_the_upstream_body(caplog):
    error = ai_client.ai_gateway_error(RuntimeError(f"AI service HTTPError 500: {SECRET}"))
    assert error.status_code == 502 and SECRET not in error.detail and SECRET in caplog.text


def test_interview_token_failure_keeps_configuration_details_in_logs(monkeypatch, caplog):
    session = SimpleNamespace(id="session", status=interviews.InterviewStatus.in_progress)
    monkeypatch.setattr(interviews, "_get_owned", lambda *args: session)

    def fail_to_mint(**kwargs):
        raise RuntimeError(SECRET)

    monkeypatch.setattr(interviews, "mint_interview_token", fail_to_mint)
    user = SimpleNamespace(id=1, name="Jamie")
    status, detail = _status(lambda: interviews.start_interview(session.id, db=None, user=user))
    assert status == 503 and "interviews_unavailable" in detail and SECRET not in detail
    assert SECRET in caplog.text


@pytest.mark.parametrize("name", ["cover_letter", "hr_email", "qa_answers", "resumes"])
def test_no_router_returns_the_raw_ai_error(name):
    source = open(f"app/routers/{name}.py", encoding="utf-8").read()
    assert "detail=str(e)" not in source and "ai_gateway_error(e)" in source
