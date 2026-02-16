import pytest
from workers.providers.transcript_postprocessor import (
    postprocess_dental_transcript,
    fdi_dot_to_int,
    fdi_int_to_dot,
    _fix_fdi_comma_to_dot,
)


class TestFDICommaToDot:
    def test_simple_pair(self):
        assert _fix_fdi_comma_to_dot("зубы 3,5") == "зубы 3.5"

    def test_multiple_pairs(self):
        result = _fix_fdi_comma_to_dot("зубы 3,5,3,7")
        assert result == "зубы 3.5, 3.7"

    def test_four_pairs(self):
        result = _fix_fdi_comma_to_dot("зубах 1,7,1,6,2,5,2,7")
        assert result == "зубах 1.7, 1.6, 2.5, 2.7"

    def test_different_context_words(self):
        assert "3.5" in _fix_fdi_comma_to_dot("позиции 3,5")
        assert "2.8" in _fix_fdi_comma_to_dot("удаление 2,8")
        assert "1.6" in _fix_fdi_comma_to_dot("реставрации 1,6")

    def test_no_dental_context_unchanged(self):
        # "3,5 часа" — нет стоматологического контекста
        assert _fix_fdi_comma_to_dot("через 3,5 часа") == "через 3,5 часа"

    def test_dates_unchanged(self):
        assert _fix_fdi_comma_to_dot("22 января 1926 года") == "22 января 1926 года"

    def test_invalid_quadrant_unchanged(self):
        # Квадрант 5+ не существует
        assert _fix_fdi_comma_to_dot("зубы 5,3") == "зубы 5,3"

    def test_invalid_tooth_unchanged(self):
        # Зуб 9+ не существует
        assert _fix_fdi_comma_to_dot("зубы 3,9") == "зубы 3,9"


class TestDentalTermsFix:
    def test_koreosniy_to_kariosniy(self):
        result = postprocess_dental_transcript("кореозный процесс")
        assert "кариозный" in result

    def test_koreoz_to_karioz(self):
        result = postprocess_dental_transcript("признаки кореоза")
        assert "кариоз" in result


class TestFDIConversion:
    def test_dot_to_int(self):
        assert fdi_dot_to_int("3.5") == 35
        assert fdi_dot_to_int("1.7") == 17
        assert fdi_dot_to_int("4.8") == 48

    def test_int_to_dot(self):
        assert fdi_int_to_dot(35) == "3.5"
        assert fdi_int_to_dot(17) == "1.7"
        assert fdi_int_to_dot(48) == "4.8"

    def test_roundtrip(self):
        for fdi in [11, 18, 21, 28, 31, 38, 41, 48]:
            assert fdi_dot_to_int(fdi_int_to_dot(fdi)) == fdi


class TestFullPostprocessing:
    def test_real_transcript(self):
        """Test with real ASR output from smoke test."""
        text = (
            "Пациент обратился с жалобами на частичное отсутствие зубов. "
            "Объективно зубы 3,5,3,7 отсутствуют. "
            "На зубах 1,7,1,6,2,5,2,7 определяются композитные реставрации "
            "зубы 2,8,3,8 признаки кореозного процесса."
        )
        result = postprocess_dental_transcript(text)
        assert "3.5, 3.7" in result
        assert "1.7, 1.6, 2.5, 2.7" in result
        assert "2.8, 3.8" in result
        assert "кариозного" in result
