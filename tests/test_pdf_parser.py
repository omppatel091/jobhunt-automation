"""Tests for Govt/PSU notification circular metadata parser."""

from jobhunt.pdf_parser import extract_circular_metadata


def test_extracts_deadline_gate_age_vacancies_and_degrees() -> None:
    notice = """
    GUJARAT INFORMATICS LIMITED / PSU RECRUITMENT NOTIFICATION
    Post: Junior Process Simulation & Software Engineer (On Contract)
    Total Vacancies: 14
    Essential Qualification: Diploma in Chemical Engineering or B.E./B.Tech in Information Technology.
    Selection: GATE (CH) valid score followed by interview.
    Upper Age Limit: 28 years as on closing date.
    Last date for submission of online application: 25/01/2027.
    """
    meta = extract_circular_metadata(notice)
    assert meta.deadline_date == "2027-01-25"
    assert meta.gate_required == "gate_ch"
    assert meta.age_limit == 28
    assert meta.vacancies == 14
    assert meta.is_contractual is True
    assert "Diploma Chemical" in meta.qualification
    assert "Information Technology" in meta.qualification


def test_detects_non_gate_notice() -> None:
    notice = """
    Walk-in / Written Test (Non-GATE) for QA Automation Assistant.
    Closing Date: 12 February 2027.
    """
    meta = extract_circular_metadata(notice)
    assert meta.deadline_date == "2027-02-12"
    assert meta.gate_required == "none"
