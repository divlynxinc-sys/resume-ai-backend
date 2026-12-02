from urllib.parse import unquote

import pytest
from fastapi.responses import Response

from app.routers.export import MAX_FILENAME_STEM, _content_disposition, _safe_filename

NAMES = [
    ("سيرة ذاتية", "Resume"),   # Arabic
    ("简历", "Resume"),                                              # Chinese
    ("रेज़्यूमे", "Resume"),    # Hindi, with combining marks
    ("José Résumé", "Jose Resume"),
    ("简历 2026", "2026"),
    ("My CV (final)", "My CV (final)"),
]


@pytest.mark.parametrize("name, fallback", NAMES)
@pytest.mark.parametrize("ext", ["pdf", "docx"])
def test_any_script_builds_a_valid_header_and_keeps_the_real_name(name, fallback, ext):
    filename = _safe_filename(name, "Resume", ext)
    assert filename == f"{name}.{ext}"
    header = _content_disposition(filename)
    Response(headers={"Content-Disposition": header})  # raised UnicodeEncodeError before
    assert f'filename="{fallback}.{ext}"' in header
    assert unquote(header.split("filename*=UTF-8''")[1]) == filename


@pytest.mark.parametrize("name, expected", [
    (None, "Resume.pdf"), ("", "Resume.pdf"), ("   ", "Resume.pdf"), ("...", "Resume.pdf"), (".pdf", "Resume.pdf"),
    ("\U0001F600", "Resume.pdf"), ("cv.PDF", "cv.pdf"), ("../../etc/passwd", "etcpasswd.pdf"),
    ('a"; filename="evil.exe', "a filenameevil.exe.pdf"), ("line\r\nSet-Cookie: x", "lineSet-Cookie x.pdf"),
])
def test_unsafe_and_empty_names(name, expected):
    assert _safe_filename(name, "Resume", "pdf") == expected


def test_very_long_names_are_cut():
    assert _safe_filename("简" * 5000, "Resume", "pdf") == "简" * MAX_FILENAME_STEM + ".pdf"
