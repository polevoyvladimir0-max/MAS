"""Tests for extract_json task — empty transcript guard."""

import json
from unittest.mock import MagicMock, patch, PropertyMock
from uuid import uuid4

import pytest

from workers.tasks.extract_json import MIN_TRANSCRIPT_LENGTH


# ── Helpers ──────────────────────────────────────────────────────────────────


def _make_job(encounter_id=None, transcript_uri="s3://audio/transcripts/test.json"):
    """Create a minimal mock PipelineJob."""
    job = MagicMock()
    job.encounter_id = encounter_id or uuid4()
    job.transcript_uri = transcript_uri
    return job


def _make_note():
    """Create a minimal mock ClinicalNote."""
    note = MagicMock()
    note.draft_json = None
    note.validation_warnings = None
    return note


def _make_transcript_bytes(text: str) -> bytes:
    """Encode transcript text as MinIO-stored JSON bytes."""
    return json.dumps({"text": text}, ensure_ascii=False).encode("utf-8")


def _run_task(transcript_text: str, mock_llm_result=None):
    """Run extract_json task with mocked infrastructure, return (result, mocks).

    Patches DB, MinIO, and optionally LLM. Returns task result + key mocks.
    """
    job = _make_job()
    note = _make_note()

    patches = {
        "session_factory": patch("workers.tasks.extract_json.get_sync_session"),
        "download": patch("workers.tasks.extract_json.sync_download_uri"),
        "upload": patch("workers.tasks.extract_json.sync_upload", return_value="s3://audio/extracts/test.json"),
        "update_status": patch("workers.tasks.extract_json.update_job_status"),
        "update_error": patch("workers.tasks.extract_json.update_job_error"),
    }

    if mock_llm_result is not None:
        patches["get_provider"] = patch("workers.tasks.extract_json.get_llm_provider")
        patches["run_async"] = patch("workers.tasks.extract_json.run_async", return_value=mock_llm_result)

    started = {k: p.start() for k, p in patches.items()}

    try:
        session = MagicMock()
        started["session_factory"].return_value = session
        session.get = MagicMock(side_effect=[job, note])
        started["download"].return_value = _make_transcript_bytes(transcript_text)

        # Import and call the underlying function, bypassing Celery bind
        from workers.tasks.extract_json import task_extract_clinical_json
        # Access the underlying function via .run() which is the raw function
        result = task_extract_clinical_json.run(None, str(uuid4()), str(uuid4()))

        return result, {
            "note": note,
            "run_async": started.get("run_async"),
        }
    finally:
        for p in patches.values():
            p.stop()


# ── Tests ────────────────────────────────────────────────────────────────────


class TestEmptyTranscriptGuard:
    """LLM should be skipped when transcript is empty or too short."""

    def test_empty_transcript_skips_llm(self):
        """LLM should NOT be called when transcript is empty."""
        result, mocks = _run_task("")

        assert result["skipped_llm"] is True
        assert "extract_uri" in result
        # Note got empty draft + warning
        note = mocks["note"]
        assert note.draft_json == {"chief_complaint": None, "teeth": []}
        assert len(note.validation_warnings) == 1
        assert note.validation_warnings[0]["rule"] == "empty_transcript"

    def test_short_transcript_skips_llm(self):
        """Transcript under 30 chars should skip LLM."""
        result, mocks = _run_task("Привет")  # 6 chars

        assert result["skipped_llm"] is True
        assert mocks["note"].draft_json == {"chief_complaint": None, "teeth": []}

    def test_whitespace_only_transcript_skips_llm(self):
        """Whitespace-only transcript should skip LLM."""
        result, mocks = _run_task("   \n\t  ")

        assert result["skipped_llm"] is True

    def test_29_chars_skips_llm(self):
        """29 chars (< MIN_TRANSCRIPT_LENGTH) should skip LLM."""
        transcript = "А" * 29
        assert len(transcript) == 29 < MIN_TRANSCRIPT_LENGTH

        result, mocks = _run_task(transcript)
        assert result["skipped_llm"] is True

    def test_normal_transcript_calls_llm(self):
        """Normal transcript (>30 chars) should call LLM."""
        transcript = "Пациент обратился с жалобами на боль в зубе 3.6. Диагноз острый пульпит."

        mock_llm = MagicMock()
        mock_llm.parsed_json = {"chief_complaint": "боль в зубе 3.6", "teeth": []}

        with patch("workers.tasks.extract_json.DraftJsonSchema", create=True) as mock_schema:
            mock_val = MagicMock()
            mock_val.model_dump.return_value = {"chief_complaint": "боль", "teeth": []}
            mock_schema.model_validate.return_value = mock_val

            result, mocks = _run_task(transcript, mock_llm_result=mock_llm)

        # LLM was called
        assert mocks["run_async"].called
        # No skipped_llm flag
        assert "skipped_llm" not in result
        assert "extract_uri" in result

    def test_exactly_30_chars_calls_llm(self):
        """Transcript of exactly 30 chars should NOT be skipped (boundary)."""
        transcript = "Б" * 30
        assert len(transcript) == MIN_TRANSCRIPT_LENGTH

        mock_llm = MagicMock()
        mock_llm.parsed_json = {"chief_complaint": None, "teeth": []}

        with patch("workers.tasks.extract_json.DraftJsonSchema", create=True) as mock_schema:
            mock_val = MagicMock()
            mock_val.model_dump.return_value = {"chief_complaint": None, "teeth": []}
            mock_schema.model_validate.return_value = mock_val

            result, mocks = _run_task(transcript, mock_llm_result=mock_llm)

        assert mocks["run_async"].called
        assert "skipped_llm" not in result


class TestMinTranscriptLengthConstant:
    """Verify the threshold constant."""

    def test_min_length_is_30(self):
        assert MIN_TRANSCRIPT_LENGTH == 30
