# Golden Dataset v1

Text-based golden fixtures for validating the LLM extraction pipeline.

## Structure

```
golden/
├── fixtures/          # Input transcripts (sanitized, no patient data)
│   ├── consult_real_transcript.txt
│   ├── extraction_26_example.txt
│   └── endo_36_example.txt
├── expected/          # Expected output constraints (not exact JSON)
│   ├── consult_real_expected.json
│   ├── extraction_26_expected.json
│   └── endo_36_expected.json
└── README.md
```

## Running

### Stub mode (no model required)
```bash
python scripts/golden_run.py
```
All cases will show SKIP (stub LLM returns fixed output).

### Real LLM mode
```bash
LLM_PROVIDER=llama_cpp LLM_MODEL_PATH=/path/to/qwen2.5-7b-instruct-q4_k_m.gguf python scripts/golden_run.py
```

### In pytest
```bash
# Stub mode (always runs in CI):
python -m pytest workers/tests/test_golden_dataset.py -v

# Real LLM mode (opt-in):
GOLDEN_REAL_LLM=1 LLM_PROVIDER=llama_cpp python -m pytest workers/tests/test_golden_dataset.py -v
```

## Expected JSON format

Expected files contain **constraints**, not exact output:
- `expected_fdi_set` — all FDI numbers that must appear in `teeth[]`
- `min_teeth_count` — minimum number of teeth entries
- `complaints_contains` — substrings that must appear in complaints
- `diagnosis_fields_expected` — per-tooth diagnosis substrings
- `endo_details_expected` — per-tooth endo constraints (min canals)
- `treatment_plan_min_steps` — minimum plan steps
- `prescriptions_min_count` — minimum prescriptions
- `next_visit_present` — whether next_visit should be non-null
