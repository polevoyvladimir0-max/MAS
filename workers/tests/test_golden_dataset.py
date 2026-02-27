"""Golden dataset tests — structural validation of the harness.

Stub mode (default): verifies the harness runs without errors and produces
valid structure. Does NOT compare LLM output quality.

Real LLM mode (opt-in via GOLDEN_REAL_LLM=1): runs with llama_cpp provider
and checks expected constraints against actual LLM output.
"""

import asyncio
import json
import os
import sys
from pathlib import Path

import pytest

# Ensure project paths are available
PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "workers"))
sys.path.insert(0, str(PROJECT_ROOT / "backend"))

from workers.providers.stub_llm import StubLLMProvider
from workers.providers.transcript_postprocessor import postprocess_dental_transcript
from workers.tasks.validate_rules import validate_clinical_rules

GOLDEN_DIR = PROJECT_ROOT / "golden"
FIXTURES_DIR = GOLDEN_DIR / "fixtures"
EXPECTED_DIR = GOLDEN_DIR / "expected"
SCHEMAS_DIR = PROJECT_ROOT / "workers" / "schemas"

CASES = [
    ("consult_real_transcript", "consult_real_expected"),
    ("extraction_26_example", "extraction_26_expected"),
    ("endo_36_example", "endo_36_expected"),
]


def _load_schema() -> dict:
    path = SCHEMAS_DIR / "dental_exam_schema.json"
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def _load_prompt() -> str:
    path = SCHEMAS_DIR / "system_prompt.txt"
    with open(path, "r", encoding="utf-8") as f:
        return f.read().strip()


def _load_fixture(name: str) -> str:
    path = FIXTURES_DIR / f"{name}.txt"
    with open(path, "r", encoding="utf-8") as f:
        return f.read().strip()


def _load_expected(name: str) -> dict:
    path = EXPECTED_DIR / f"{name}.json"
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


# ── Stub mode tests — always run ───────────────────────────────────────────


class TestGoldenFixturesExist:
    """Verify all fixture and expected files exist."""

    @pytest.mark.parametrize("case_name,expected_name", CASES)
    def test_fixture_exists(self, case_name, expected_name):
        assert (FIXTURES_DIR / f"{case_name}.txt").exists()

    @pytest.mark.parametrize("case_name,expected_name", CASES)
    def test_expected_exists(self, case_name, expected_name):
        assert (EXPECTED_DIR / f"{expected_name}.json").exists()

    @pytest.mark.parametrize("case_name,expected_name", CASES)
    def test_expected_is_valid_json(self, case_name, expected_name):
        data = _load_expected(expected_name)
        assert "expected_fdi_set" in data


class TestGoldenHarnessStub:
    """Run golden harness in stub mode — validates structure, not quality."""

    @pytest.mark.parametrize("case_name,expected_name", CASES)
    def test_stub_pipeline_runs(self, case_name, expected_name):
        """Stub LLM + postprocessor + validate_rules completes without error."""
        raw_text = _load_fixture(case_name)
        transcript = postprocess_dental_transcript(raw_text)
        assert len(transcript) > 30

        schema = _load_schema()
        prompt = _load_prompt()
        provider = StubLLMProvider()
        result = asyncio.run(provider.extract_clinical_json(transcript, schema, prompt))

        assert result.parsed_json is not None
        assert "teeth" in result.parsed_json

        # Validate rules should not crash
        warnings = validate_clinical_rules(result.parsed_json, transcript_text=transcript)
        assert isinstance(warnings, list)

    @pytest.mark.parametrize("case_name,expected_name", CASES)
    def test_postprocessor_preserves_fdi(self, case_name, expected_name):
        """Postprocessor should not destroy existing dot-notation FDI numbers."""
        raw_text = _load_fixture(case_name)
        transcript = postprocess_dental_transcript(raw_text)
        expected = _load_expected(expected_name)

        import re
        fdi_pattern = r"(?<!\d)([1-4])\.([1-8])(?!\d)"
        found_fdi = {int(m[0]) * 10 + int(m[1]) for m in re.findall(fdi_pattern, transcript)}
        expected_fdi = set(expected.get("expected_fdi_set", []))

        # All expected FDI should be present in postprocessed transcript
        missing = expected_fdi - found_fdi
        assert not missing, f"FDI missing from transcript after postprocessing: {missing}"


class TestGoldenExpectedStructure:
    """Validate expected JSON files have consistent structure."""

    @pytest.mark.parametrize("case_name,expected_name", CASES)
    def test_expected_has_required_keys(self, case_name, expected_name):
        data = _load_expected(expected_name)
        assert "expected_fdi_set" in data
        assert "min_teeth_count" in data
        assert isinstance(data["expected_fdi_set"], list)
        assert isinstance(data["min_teeth_count"], int)


# ── Real LLM tests — opt-in via GOLDEN_REAL_LLM=1 ─────────────────────────


REAL_LLM = os.environ.get("GOLDEN_REAL_LLM", "0") == "1"


@pytest.mark.skipif(not REAL_LLM, reason="GOLDEN_REAL_LLM=1 not set")
class TestGoldenRealLLM:
    """Run golden dataset with real LLM — checks expected constraints."""

    @pytest.fixture(scope="class")
    def llm_provider(self):
        os.environ["LLM_PROVIDER"] = "llama_cpp"
        from workers.providers import get_llm_provider
        return get_llm_provider()

    @pytest.fixture(scope="class")
    def schema_and_prompt(self):
        return _load_schema(), _load_prompt()

    @pytest.mark.parametrize("case_name,expected_name", CASES)
    def test_real_llm_extraction(self, case_name, expected_name, llm_provider, schema_and_prompt):
        schema, prompt = schema_and_prompt
        raw_text = _load_fixture(case_name)
        transcript = postprocess_dental_transcript(raw_text)
        expected = _load_expected(expected_name)

        result = asyncio.run(llm_provider.extract_clinical_json(transcript, schema, prompt))
        draft = result.parsed_json

        # Check FDI coverage
        actual_fdi = {t.get("fdi_number") for t in draft.get("teeth", []) if t.get("fdi_number")}
        expected_fdi = set(expected.get("expected_fdi_set", []))
        missing = expected_fdi - actual_fdi
        assert not missing, f"Missing FDI: {sorted(missing)}, got: {sorted(actual_fdi)}"

        # Check min teeth count
        assert len(draft.get("teeth", [])) >= expected["min_teeth_count"]

        # Validate rules
        warnings = validate_clinical_rules(draft, transcript_text=transcript)
        fdi_gap_warnings = [w for w in warnings if w.get("rule") == "fdi_coverage"]
        assert len(fdi_gap_warnings) == 0, f"FDI coverage gaps: {fdi_gap_warnings}"
