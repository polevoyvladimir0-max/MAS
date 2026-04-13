#!/usr/bin/env python3
"""Golden dataset runner — LLM extraction + validation on text fixtures.

Usage:
    # Stub mode (no model required, skips comparison):
    python scripts/golden_run.py

    # Real LLM mode (requires Qwen GGUF model):
    LLM_PROVIDER=llama_cpp LLM_MODEL_PATH=path/to/model.gguf python scripts/golden_run.py

Environment variables:
    LLM_PROVIDER    - "stub" (default) or "llama_cpp"
    LLM_MODEL_PATH  - path to GGUF model (required for llama_cpp)
"""

import asyncio
import json
import logging
import sys
from pathlib import Path

# Ensure project root is on sys.path
PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "workers"))
sys.path.insert(0, str(PROJECT_ROOT / "backend"))

from workers.providers import get_llm_provider
from workers.providers.transcript_postprocessor import postprocess_dental_transcript
from workers.tasks.validate_rules import validate_clinical_rules

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
logger = logging.getLogger("golden")

GOLDEN_DIR = PROJECT_ROOT / "golden"
FIXTURES_DIR = GOLDEN_DIR / "fixtures"
EXPECTED_DIR = GOLDEN_DIR / "expected"
SCHEMAS_DIR = PROJECT_ROOT / "workers" / "schemas"

# Case registry: (fixture_name_without_ext, expected_name_without_ext)
CASES = [
    ("consult_real_transcript", "consult_real_expected"),
    ("extraction_26_example", "extraction_26_expected"),
    ("endo_36_example", "endo_36_expected"),
]


def load_schema() -> dict:
    schema_path = SCHEMAS_DIR / "dental_exam_schema.json"
    if not schema_path.exists():
        schema_path = SCHEMAS_DIR / "endo_therapy_schema.json"
    with open(schema_path, "r", encoding="utf-8") as f:
        return json.load(f)


def load_system_prompt() -> str:
    prompt_path = SCHEMAS_DIR / "system_prompt.txt"
    with open(prompt_path, "r", encoding="utf-8") as f:
        return f.read().strip()


def load_fixture(name: str) -> str:
    path = FIXTURES_DIR / f"{name}.txt"
    with open(path, "r", encoding="utf-8") as f:
        return f.read().strip()


def load_expected(name: str) -> dict:
    path = EXPECTED_DIR / f"{name}.json"
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def check_expectations(draft: dict, expected: dict, case_name: str) -> list[str]:
    """Compare LLM output against expected constraints. Returns list of failures."""
    failures = []

    # Check required FDI set
    actual_fdi = {t.get("fdi_number") for t in draft.get("teeth", []) if t.get("fdi_number")}
    expected_fdi = set(expected.get("expected_fdi_set", []))
    if expected_fdi:
        missing = expected_fdi - actual_fdi
        if missing:
            failures.append(f"Missing FDI teeth: {sorted(missing)}")
        extra = actual_fdi - expected_fdi
        if extra:
            failures.append(f"Extra FDI teeth (hallucinated?): {sorted(extra)}")

    # Check min teeth count
    min_teeth = expected.get("min_teeth_count", 0)
    if len(draft.get("teeth", [])) < min_teeth:
        failures.append(f"Too few teeth: {len(draft.get('teeth', []))} < {min_teeth}")

    # Check complaints
    complaints_text = draft.get("complaints") or draft.get("chief_complaint") or ""
    for substr in expected.get("complaints_contains", []):
        if substr.lower() not in complaints_text.lower():
            failures.append(f"complaints missing substring '{substr}'")

    # Check missing teeth status
    expected_missing = set(expected.get("expected_missing_teeth", []))
    if expected_missing:
        teeth_by_fdi = {t["fdi_number"]: t for t in draft.get("teeth", []) if "fdi_number" in t}
        for fdi in expected_missing:
            tooth = teeth_by_fdi.get(fdi)
            if not tooth:
                failures.append(f"Missing tooth {fdi} not in draft")
            elif tooth.get("status") and tooth["status"] != "missing":
                failures.append(f"Tooth {fdi} status={tooth['status']}, expected 'missing'")

    # Check diagnosis substrings per tooth (also checks condition as fallback)
    for fdi_str, substr in expected.get("diagnosis_fields_expected", {}).items():
        fdi = int(fdi_str)
        teeth_by_fdi = {t["fdi_number"]: t for t in draft.get("teeth", []) if "fdi_number" in t}
        tooth = teeth_by_fdi.get(fdi)
        if tooth:
            diag = (tooth.get("diagnosis") or "").lower()
            cond = (tooth.get("condition") or "").lower()
            if substr.lower() not in diag and substr.lower() not in cond:
                failures.append(
                    f"Tooth {fdi} diagnosis/condition missing '{substr}', "
                    f"got diagnosis='{tooth.get('diagnosis')}', condition='{tooth.get('condition')}'"
                )

    # Check endo details
    for fdi_str, endo_exp in expected.get("endo_details_expected", {}).items():
        fdi = int(fdi_str)
        teeth_by_fdi = {t["fdi_number"]: t for t in draft.get("teeth", []) if "fdi_number" in t}
        tooth = teeth_by_fdi.get(fdi)
        if tooth and tooth.get("endo_details"):
            min_canals = endo_exp.get("min_canals", 0)
            actual_canals = tooth["endo_details"].get("canals_found", 0) or 0
            if actual_canals < min_canals:
                failures.append(f"Tooth {fdi} canals: {actual_canals} < {min_canals}")
        elif tooth and not tooth.get("endo_details") and endo_exp.get("min_canals", 0) > 0:
            failures.append(f"Tooth {fdi}: expected endo_details but none found")

    # Check treatment plan
    min_steps = expected.get("treatment_plan_min_steps", 0)
    plan = draft.get("treatment_plan") or []
    if len(plan) < min_steps:
        failures.append(f"treatment_plan: {len(plan)} steps < {min_steps}")

    # Check prescriptions
    min_rx = expected.get("prescriptions_min_count", 0)
    rx_list = draft.get("prescriptions") or []
    if len(rx_list) < min_rx:
        failures.append(f"prescriptions: {len(rx_list)} < {min_rx}")

    # Check next_visit
    if expected.get("next_visit_present") and not draft.get("next_visit"):
        failures.append("next_visit expected but missing")

    # Check treatment_performed_summary
    if expected.get("treatment_performed_present") and not draft.get("treatment_performed_summary"):
        # Also check per-tooth treatment_performed
        any_treatment = any(t.get("treatment_performed") for t in draft.get("teeth", []))
        if not any_treatment:
            failures.append("treatment_performed expected but missing")

    return failures


def run_case(case_name: str, expected_name: str, llm_provider, schema: dict, system_prompt: str, is_stub: bool) -> str:
    """Run a single golden case. Returns 'PASS', 'FAIL', or 'SKIP'."""
    logger.info("━━━ Case: %s ━━━", case_name)

    # Load and postprocess fixture
    raw_text = load_fixture(case_name)
    transcript = postprocess_dental_transcript(raw_text)
    logger.info("Transcript: %d chars (postprocessed from %d)", len(transcript), len(raw_text))

    # Load expected
    expected = load_expected(expected_name)

    # Run LLM extraction
    result = asyncio.run(llm_provider.extract_clinical_json(transcript, schema, system_prompt))
    draft = result.parsed_json
    logger.info("LLM model: %s, tokens: %d prompt + %d completion",
                result.model_name, result.prompt_tokens, result.completion_tokens)

    # Run validation
    warnings = validate_clinical_rules(draft, transcript_text=transcript)
    logger.info("Validation warnings: %d", len(warnings))

    # If stub mode, skip comparison
    if is_stub:
        logger.info("SKIP (stub mode — no real comparison)")
        logger.info("Draft keys: %s", list(draft.keys()))
        logger.info("FDI in draft: %s", sorted(t.get("fdi_number") for t in draft.get("teeth", []) if t.get("fdi_number")))
        return "SKIP"

    # Check expectations
    failures = check_expectations(draft, expected, case_name)

    if failures:
        logger.error("FAIL — %d issues:", len(failures))
        for f in failures:
            logger.error("  ✗ %s", f)
        logger.info("Draft JSON:\n%s", json.dumps(draft, ensure_ascii=False, indent=2)[:2000])
        return "FAIL"
    else:
        logger.info("PASS")
        return "PASS"


def main():
    import os
    llm_provider_name = os.environ.get("LLM_PROVIDER", "stub")
    is_stub = llm_provider_name == "stub"

    logger.info("Golden Dataset Runner v1")
    logger.info("LLM provider: %s", llm_provider_name)

    llm_provider = get_llm_provider()
    schema = load_schema()
    system_prompt = load_system_prompt()

    results = {}
    for case_name, expected_name in CASES:
        try:
            status = run_case(case_name, expected_name, llm_provider, schema, system_prompt, is_stub)
        except Exception as e:
            logger.error("ERROR in %s: %s", case_name, e)
            status = "ERROR"
        results[case_name] = status

    # Summary
    print("\n" + "=" * 60)
    print("GOLDEN DATASET SUMMARY")
    print("=" * 60)
    for name, status in results.items():
        icon = {"PASS": "✓", "FAIL": "✗", "SKIP": "⊘", "ERROR": "⚠"}.get(status, "?")
        print(f"  {icon} {name}: {status}")
    print("=" * 60)

    total = len(results)
    passed = sum(1 for s in results.values() if s == "PASS")
    failed = sum(1 for s in results.values() if s == "FAIL")
    skipped = sum(1 for s in results.values() if s == "SKIP")
    errors = sum(1 for s in results.values() if s == "ERROR")

    print(f"Total: {total}  Passed: {passed}  Failed: {failed}  Skipped: {skipped}  Errors: {errors}")

    if failed > 0 or errors > 0:
        sys.exit(1)


if __name__ == "__main__":
    main()
