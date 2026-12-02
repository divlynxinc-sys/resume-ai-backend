import io

import pytest
from docx import Document

from app.utils.docx_builder import _date_range, build_resume_docx


@pytest.mark.parametrize("start, end, expected", [
    ("", "", ""), (None, None, ""), ("  ", " ", ""),
    ("2022-03", "", "March 2022 - Present"), ("Mar 2022", None, "Mar 2022 - Present"),
    ("", "2019-12", "December 2019"), ("2018", "2019", "2018 - 2019"), ("2018", "Present", "2018 - Present"),
])
def test_date_range(start, end, expected):
    assert _date_range(start, end) == expected


def _lines(resume):
    return [p.text for p in Document(io.BytesIO(build_resume_docx({"resume": resume}))).paragraphs if p.text.strip()]


def test_a_document_with_empty_fields_has_no_filler_words():
    lines = _lines({
        "experiences": [
            {"role": "Intern", "company": "NoDates Ltd", "startDate": "", "endDate": "", "bullets": []},
            {"role": "Dev", "company": "", "location": "Lahore", "startDate": "", "endDate": "", "bullets": []},
            {"role": "Solo", "company": "", "startDate": "", "endDate": "", "bullets": []},
        ],
        "education": [{"school": "NUST", "degree": "BSc", "field": "", "endDate": ""},
                      {"school": "Only School", "degree": "", "field": "", "endDate": ""}],
    })
    assert lines == ["Resume", "EXPERIENCE", "Intern", "NoDates Ltd", "Dev", "Lahore", "Solo", "EDUCATION", "BSc", "NUST", "Only School"]


def test_a_current_role_still_reads_present():
    lines = _lines({"experiences": [{"role": "Dev", "company": "Co", "location": "Remote", "startDate": "Mar 2022", "endDate": "", "bullets": []}]})
    assert "Co    Mar 2022 - Present, Remote" in lines
