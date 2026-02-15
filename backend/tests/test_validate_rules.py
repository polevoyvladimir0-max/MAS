"""Tests for validate_clinical_rules — deterministic business rules."""

import sys
import os

import pytest

# Add workers to path so we can import from workers package
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from workers.tasks.validate_rules import validate_clinical_rules


class TestValidateClinicalRules:

    def test_valid_endo_with_diagnosis_no_warnings(self):
        """Tooth with endo + correct diagnosis → no warnings."""
        draft = {
            "chief_complaint": "Боль в зубе 36",
            "teeth": [
                {
                    "fdi_number": 36,
                    "diagnosis": "Острый пульпит",
                    "endo_details": {
                        "canals_found": 3,
                        "irrigation_used": True,
                    },
                    "materials": ["Гипохлорит натрия", "Гуттаперча"],
                }
            ],
        }
        warnings = validate_clinical_rules(draft)
        assert len(warnings) == 0

    def test_endo_without_diagnosis_triggers_warning(self):
        """Tooth with endo but no pulpitis/periodontitis diagnosis → warning."""
        draft = {
            "teeth": [
                {
                    "fdi_number": 36,
                    "diagnosis": "Кариес",
                    "endo_details": {
                        "canals_found": 3,
                        "irrigation_used": False,
                    },
                    "materials": ["Композит"],
                }
            ],
        }
        warnings = validate_clinical_rules(draft)
        assert len(warnings) == 1
        assert warnings[0]["rule"] == "endo_requires_diagnosis"
        assert warnings[0]["severity"] == "warning"
        assert "36" in warnings[0]["message"]

    def test_endo_with_periodontitis_no_warning(self):
        """Tooth with endo + периодонтит diagnosis → no endo_requires_diagnosis warning."""
        draft = {
            "teeth": [
                {
                    "fdi_number": 46,
                    "diagnosis": "Хронический периодонтит",
                    "endo_details": {
                        "canals_found": 4,
                        "irrigation_used": True,
                    },
                    "materials": ["Гипохлорит натрия"],
                }
            ],
        }
        warnings = validate_clinical_rules(draft)
        endo_warnings = [w for w in warnings if w["rule"] == "endo_requires_diagnosis"]
        assert len(endo_warnings) == 0

    def test_irrigation_without_materials_triggers_info(self):
        """Tooth with irrigation but no materials → info warning."""
        draft = {
            "teeth": [
                {
                    "fdi_number": 36,
                    "diagnosis": "Острый пульпит",
                    "endo_details": {
                        "canals_found": 3,
                        "irrigation_used": True,
                    },
                    # materials missing
                }
            ],
        }
        warnings = validate_clinical_rules(draft)
        irrigation_warnings = [w for w in warnings if w["rule"] == "irrigation_needs_material"]
        assert len(irrigation_warnings) == 1
        assert irrigation_warnings[0]["severity"] == "info"

    def test_irrigation_with_materials_no_info(self):
        """Tooth with irrigation and materials → no irrigation_needs_material warning."""
        draft = {
            "teeth": [
                {
                    "fdi_number": 36,
                    "diagnosis": "Острый пульпит",
                    "endo_details": {
                        "canals_found": 3,
                        "irrigation_used": True,
                    },
                    "materials": ["Гипохлорит натрия"],
                }
            ],
        }
        warnings = validate_clinical_rules(draft)
        irrigation_warnings = [w for w in warnings if w["rule"] == "irrigation_needs_material"]
        assert len(irrigation_warnings) == 0

    def test_no_endo_no_warnings(self):
        """Tooth without endo_details → no warnings."""
        draft = {
            "teeth": [
                {
                    "fdi_number": 36,
                    "diagnosis": "Кариес",
                }
            ],
        }
        warnings = validate_clinical_rules(draft)
        assert len(warnings) == 0

    def test_empty_teeth_no_warnings(self):
        """Empty teeth list → no warnings."""
        draft = {"teeth": []}
        warnings = validate_clinical_rules(draft)
        assert len(warnings) == 0

    def test_empty_draft_no_warnings(self):
        """Empty draft → no warnings."""
        warnings = validate_clinical_rules({})
        assert len(warnings) == 0

    def test_endo_zero_canals_no_warning(self):
        """Endo with 0 canals → no endo_requires_diagnosis warning."""
        draft = {
            "teeth": [
                {
                    "fdi_number": 36,
                    "diagnosis": "Кариес",
                    "endo_details": {
                        "canals_found": 0,
                        "irrigation_used": False,
                    },
                }
            ],
        }
        warnings = validate_clinical_rules(draft)
        endo_warnings = [w for w in warnings if w["rule"] == "endo_requires_diagnosis"]
        assert len(endo_warnings) == 0

    def test_multiple_teeth_mixed_warnings(self):
        """Multiple teeth with different issues → multiple warnings."""
        draft = {
            "teeth": [
                {
                    "fdi_number": 36,
                    "diagnosis": "Кариес",  # wrong diagnosis for endo
                    "endo_details": {"canals_found": 3, "irrigation_used": True},
                    # no materials → irrigation warning
                },
                {
                    "fdi_number": 46,
                    "diagnosis": "Острый пульпит",  # correct
                    "endo_details": {"canals_found": 4, "irrigation_used": True},
                    "materials": ["Гипохлорит натрия"],  # materials present
                },
                {
                    "fdi_number": 11,
                    "diagnosis": "Перелом",  # wrong for endo
                    "endo_details": {"canals_found": 1, "irrigation_used": False},
                    "materials": ["Композит"],
                },
            ],
        }
        warnings = validate_clinical_rules(draft)
        # Tooth 36: endo_requires_diagnosis + irrigation_needs_material
        # Tooth 46: OK
        # Tooth 11: endo_requires_diagnosis
        assert len(warnings) == 3
        rules = [w["rule"] for w in warnings]
        assert rules.count("endo_requires_diagnosis") == 2
        assert rules.count("irrigation_needs_material") == 1

    def test_null_diagnosis_triggers_endo_warning(self):
        """Tooth with endo but null diagnosis → warning."""
        draft = {
            "teeth": [
                {
                    "fdi_number": 36,
                    "diagnosis": None,
                    "endo_details": {"canals_found": 2, "irrigation_used": False},
                }
            ],
        }
        warnings = validate_clinical_rules(draft)
        assert len(warnings) == 1
        assert warnings[0]["rule"] == "endo_requires_diagnosis"
