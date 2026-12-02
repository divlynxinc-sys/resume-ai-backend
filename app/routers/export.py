"""
Resume export endpoints.

`/resumes/export/pdf`  - renders template HTML (built on the frontend) to a real,
                          text + clickable-link PDF via headless Chromium.
`/resumes/export/docx` - builds a genuine Word document from structured content.

Both require an authenticated user. They are stateless (no DB write) and operate
on the payload the client sends, so they work for both saved and unsaved drafts.
"""
from __future__ import annotations

import logging
import re
from urllib.parse import quote
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.security import get_current_user
from app.database.connection import get_db
from app.models.user import User
from app.utils.pdf_renderer import MAX_HTML_BYTES, render_html_to_pdf, PdfRenderError
from app.utils.docx_builder import build_resume_docx
from app.utils.export_rate_limit import enforce_export_rate_limit

router = APIRouter(prefix="/resumes/export", tags=["Resume Export"])

logger = logging.getLogger(__name__)

# Control characters that XML (and so .docx) cannot hold; text pasted from PDFs often has them.
_XML_ILLEGAL = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]")


def _xml_safe(value: Any) -> Any:
    if isinstance(value, str):
        return _XML_ILLEGAL.sub(" ", value)
    if isinstance(value, list):
        return [_xml_safe(v) for v in value]
    if isinstance(value, dict):
        return {k: _xml_safe(v) for k, v in value.items()}
    return value


def _safe_filename(name: Optional[str], default: str, ext: str) -> str:
    base = (name or default).strip() or default
    # Strip path separators / control chars; keep it simple and safe.
    base = "".join(c for c in base if c.isalnum() or c in " ._-()").strip() or default
    if base.lower().endswith(f".{ext}"):
        base = base[: -(len(ext) + 1)]
    return f"{base}.{ext}"


def _content_disposition(filename: str) -> str:
    # RFC 5987 so non-ASCII names survive.
    return f"attachment; filename=\"{filename}\"; filename*=UTF-8''{quote(filename)}"


class PdfExportRequest(BaseModel):
    html: str = Field(..., description="Fully-rendered resume template HTML")
    filename: Optional[str] = Field(default=None, description="Desired download filename")


class DocxExportRequest(BaseModel):
    content: dict = Field(..., description="Structured resume content (TemplateInput shape)")
    filename: Optional[str] = Field(default=None)


@router.post("/pdf")
def export_pdf(payload: PdfExportRequest, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    enforce_export_rate_limit(db, user, "resume_export_pdf")
    if not payload.html.strip():
        raise HTTPException(status_code=422, detail="There is nothing to export: the document is empty.")
    if len(payload.html.encode("utf-8", errors="replace")) > MAX_HTML_BYTES:
        raise HTTPException(status_code=413, detail="This resume is too large to export. Shorten it and try again.")
    try:
        pdf_bytes = render_html_to_pdf(payload.html)
    except PdfRenderError:
        logger.exception("PDF renderer unavailable")
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="PDF export is temporarily unavailable. Please try again.")
    except Exception:  # noqa: BLE001 - log it, send a clean error to the client
        logger.exception("PDF render failed")
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="PDF export failed. Please try again.")

    filename = _safe_filename(payload.filename, "Resume", "pdf")
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": _content_disposition(filename)},
    )


@router.post("/docx")
def export_docx(payload: DocxExportRequest, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    enforce_export_rate_limit(db, user, "resume_export_docx")
    try:
        docx_bytes = build_resume_docx(_xml_safe(payload.content))
    except (AttributeError, TypeError, KeyError, IndexError, ValueError):
        # What the builder raises when a field has the wrong shape.
        logger.warning("DOCX export refused malformed content", exc_info=True)
        raise HTTPException(status_code=422, detail="The resume content is not in the expected format.")
    except Exception:  # noqa: BLE001
        logger.exception("DOCX build failed")
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Word export failed. Please try again.")

    filename = _safe_filename(payload.filename, "Resume", "docx")
    return Response(
        content=docx_bytes,
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        headers={"Content-Disposition": _content_disposition(filename)},
    )
