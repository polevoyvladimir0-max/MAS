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

    def test_singular_zub(self):
        """Единственное число: 'Зуб 4,6'"""
        result = _fix_fdi_comma_to_dot("Зуб 4,6 кариозный процесс")
        assert "4.6" in result

    def test_zuba_genitive(self):
        """Родительный: 'зуба 3,6'"""
        result = _fix_fdi_comma_to_dot("лечение зуба 3,6")
        assert "3.6" in result

    def test_zube_prepositional(self):
        """Предложный: 'на зубе 2,4'"""
        result = _fix_fdi_comma_to_dot("кариес на зубе 2,4")
        assert "2.4" in result

    def test_zubov_genitive_plural(self):
        """Родительный мн.: 'зубов 1,5,2,5'"""
        result = _fix_fdi_comma_to_dot("удаление зубов 1,5,2,5")
        assert "1.5, 2.5" in result

    def test_new_context_most(self):
        """Контекст: мост"""
        assert "3.5" in _fix_fdi_comma_to_dot("мост 3,5")
        assert "1.6" in _fix_fdi_comma_to_dot("моста 1,6")

    def test_new_context_vinir(self):
        """Контекст: винир/виниры"""
        assert "1.1" in _fix_fdi_comma_to_dot("винир 1,1")
        assert "2.2" in _fix_fdi_comma_to_dot("виниры 2,2")

    def test_new_context_vkladka(self):
        """Контекст: вкладка/вкладки"""
        assert "4.6" in _fix_fdi_comma_to_dot("вкладка 4,6")
        assert "3.7" in _fix_fdi_comma_to_dot("вкладки 3,7")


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


class TestNegativeCases:
    """Паттерны, которые НЕ должны конвертироваться."""

    def test_hours_unchanged(self):
        assert _fix_fdi_comma_to_dot("через 3,5 часа") == "через 3,5 часа"

    def test_temperature_unchanged(self):
        text = "температура 37,5 градусов"
        assert _fix_fdi_comma_to_dot(text) == text

    def test_millimeters_unchanged(self):
        text = "глубина 2,5 мм"
        assert _fix_fdi_comma_to_dot(text) == text

    def test_percentage_unchanged(self):
        text = "раствор 3,5%"
        assert _fix_fdi_comma_to_dot(text) == text

    def test_date_unchanged(self):
        text = "22 января 1926 года"
        assert _fix_fdi_comma_to_dot(text) == text

    def test_large_numbers_unchanged(self):
        text = "стоимость 15,500 рублей"
        assert _fix_fdi_comma_to_dot(text) == text

    def test_no_context_unchanged(self):
        """Без стоматологического контекста — не трогать."""
        text = "взял 3,5 из коробки"
        assert _fix_fdi_comma_to_dot(text) == text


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
