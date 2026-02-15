"""Tests for PDF generation — render HTML, template filters, generate PDF bytes."""

import os
import sys
from datetime import datetime, timezone
from unittest.mock import MagicMock

import pytest

# Ensure workers are on path
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from app.services.pdf_generator import PDFGenerator


# ── Fixtures ──────────────────────────────────────────────────────────────


def _make_mock_objects():
    """Create mock objects for PDF rendering."""
    clinic = MagicMock()
    clinic.name = "Тестовая Клиника"
    clinic.address = "ул. Тестовая, 1"

    patient = MagicMock()
    patient.full_name = "Иванов Иван Иванович"
    patient.birth_date = datetime(1985, 3, 15, tzinfo=timezone.utc)

    doctor = MagicMock()
    doctor.full_name = "Петрова Мария Сергеевна"
    doctor.specialty = "терапевт"

    encounter = MagicMock()
    encounter.id = "enc-001"
    encounter.created_at = datetime(2025, 1, 20, 14, 30, tzinfo=timezone.utc)

    note = MagicMock()
    note.id = "note-001"
    note.encounter_id = "enc-001"
    note.approved_at = datetime(2025, 1, 20, 15, 0, tzinfo=timezone.utc)
    note.draft_json = {
        "chief_complaint": "Боль в зубе 36",
        "teeth": [
            {
                "fdi_number": 36,
                "diagnosis": "Острый пульпит",
                "surfaces_involved": ["O"],
                "endo_details": {
                    "canals_found": 3,
                    "irrigation_used": True,
                    "irrigation_solutions": ["Гипохлорит натрия"],
                },
                "materials": ["Гуттаперча", "AH Plus"],
            }
        ],
    }
    note.validation_warnings = [
        {"message": "Зуб 36: найдены каналы, проверьте диагноз"},
    ]

    return clinic, patient, doctor, encounter, note


# ── Tests ─────────────────────────────────────────────────────────────────


class TestPDFGenerator:

    def test_render_html_contains_patient_name(self):
        """Rendered HTML contains patient full name."""
        clinic, patient, doctor, encounter, note = _make_mock_objects()
        gen = PDFGenerator()
        html = gen.render_html(note, encounter, patient, doctor, clinic)
        assert "Иванов Иван Иванович" in html

    def test_render_html_contains_clinic_name(self):
        """Rendered HTML contains clinic name."""
        clinic, patient, doctor, encounter, note = _make_mock_objects()
        gen = PDFGenerator()
        html = gen.render_html(note, encounter, patient, doctor, clinic)
        assert "Тестовая Клиника" in html

    def test_render_html_contains_tooth_number(self):
        """Rendered HTML contains FDI tooth number."""
        clinic, patient, doctor, encounter, note = _make_mock_objects()
        gen = PDFGenerator()
        html = gen.render_html(note, encounter, patient, doctor, clinic)
        assert "36" in html

    def test_render_html_contains_diagnosis(self):
        """Rendered HTML contains tooth diagnosis."""
        clinic, patient, doctor, encounter, note = _make_mock_objects()
        gen = PDFGenerator()
        html = gen.render_html(note, encounter, patient, doctor, clinic)
        assert "Острый пульпит" in html

    def test_render_html_contains_doctor_name(self):
        """Rendered HTML contains doctor name."""
        clinic, patient, doctor, encounter, note = _make_mock_objects()
        gen = PDFGenerator()
        html = gen.render_html(note, encounter, patient, doctor, clinic)
        assert "Петрова Мария Сергеевна" in html

    def test_render_html_contains_materials(self):
        """Rendered HTML contains materials."""
        clinic, patient, doctor, encounter, note = _make_mock_objects()
        gen = PDFGenerator()
        html = gen.render_html(note, encounter, patient, doctor, clinic)
        assert "Гуттаперча" in html

    def test_render_html_contains_warnings(self):
        """Rendered HTML contains validation warnings."""
        clinic, patient, doctor, encounter, note = _make_mock_objects()
        gen = PDFGenerator()
        html = gen.render_html(note, encounter, patient, doctor, clinic)
        assert "проверьте диагноз" in html

    def test_render_html_missing_complaint_shows_default(self):
        """Missing chief_complaint shows 'Не указана'."""
        clinic, patient, doctor, encounter, note = _make_mock_objects()
        note.draft_json = {"teeth": []}
        gen = PDFGenerator()
        html = gen.render_html(note, encounter, patient, doctor, clinic)
        assert "Не указана" in html

    def test_render_html_none_draft_json(self):
        """None draft_json doesn't crash rendering."""
        clinic, patient, doctor, encounter, note = _make_mock_objects()
        note.draft_json = None
        note.validation_warnings = None
        gen = PDFGenerator()
        html = gen.render_html(note, encounter, patient, doctor, clinic)
        assert "Не указана" in html

    def test_format_date_filter(self):
        """format_date filter produces DD.MM.YYYY format."""
        gen = PDFGenerator()
        result = gen._format_date(datetime(2025, 1, 20, tzinfo=timezone.utc))
        assert result == "20.01.2025"

    def test_format_datetime_filter(self):
        """format_datetime filter produces DD.MM.YYYY HH:MM format."""
        gen = PDFGenerator()
        result = gen._format_datetime(datetime(2025, 1, 20, 15, 30, tzinfo=timezone.utc))
        assert result == "20.01.2025 15:30"

    def test_format_date_none_returns_empty(self):
        """format_date with None returns empty string."""
        gen = PDFGenerator()
        assert gen._format_date(None) == ""

    def test_format_datetime_none_returns_empty(self):
        """format_datetime with None returns empty string."""
        gen = PDFGenerator()
        assert gen._format_datetime(None) == ""

    def test_generate_pdf_returns_bytes(self):
        """generate_pdf returns bytes starting with %PDF."""
        clinic, patient, doctor, encounter, note = _make_mock_objects()
        gen = PDFGenerator()
        html = gen.render_html(note, encounter, patient, doctor, clinic)

        try:
            pdf_bytes = gen.generate_pdf(html)
            assert isinstance(pdf_bytes, bytes)
            assert pdf_bytes[:5] == b"%PDF-"
            assert len(pdf_bytes) > 100  # Non-trivial PDF
        except OSError:
            # WeasyPrint may not be installed or system deps missing
            pytest.skip("WeasyPrint system dependencies not available")

    def test_generate_pdf_minimal_html(self):
        """generate_pdf works with minimal HTML."""
        gen = PDFGenerator()
        try:
            pdf_bytes = gen.generate_pdf("<html><body><p>Test</p></body></html>")
            assert pdf_bytes[:5] == b"%PDF-"
        except OSError:
            pytest.skip("WeasyPrint system dependencies not available")
