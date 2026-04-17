# tests/test_sanitizer.py
import pytest
from src.domain.sanitizer import DataSanitizer

s = DataSanitizer()


class TestNormalizeName:
    def test_remove_acentos(self):
        assert s.normalize_name("João Silva") == "JOAO SILVA"

    def test_underscore_vira_espaco(self):
        assert s.normalize_name("DIEGO_ARANTES") == "DIEGO ARANTES"

    def test_espacos_duplos_removidos(self):
        assert s.normalize_name("DIEGO  ARANTES") == "DIEGO ARANTES"

    def test_none_retorna_vazio(self):
        assert s.normalize_name(None) == ""

    def test_numero_retorna_string(self):
        assert s.normalize_name(12345) == "12345"


class TestCleanNumeric:
    def test_formato_br(self):
        assert s.clean_numeric("1.234,56") == 1234.56

    def test_formato_us(self):
        assert s.clean_numeric("1,234.56") == 1234.56

    def test_rs_prefix(self):
        assert s.clean_numeric("R$ 5.500,00") == 5500.0

    def test_none_retorna_zero(self):
        assert s.clean_numeric(None) == 0.0

    def test_vazio_retorna_zero(self):
        assert s.clean_numeric("") == 0.0

    def test_float_direto(self):
        assert s.clean_numeric(3429.8) == 3429.8

    def test_inteiro_direto(self):
        assert s.clean_numeric(1000) == 1000.0


class TestCleanPv:
    def test_remove_letras(self):
        assert s.clean_pv("PV19744") == "19744"

    def test_numero_puro(self):
        assert s.clean_pv("19744") == "19744"

    def test_none(self):
        assert s.clean_pv(None) == ""


class TestNormalizeDate:
    def test_formato_br(self):
        assert s.normalize_date("10/03/2026") == "2026-03-10"

    def test_formato_iso(self):
        assert s.normalize_date("2026-03-10") == "2026-03-10"

    def test_none(self):
        assert s.normalize_date(None) is None

    def test_invalido(self):
        assert s.normalize_date("data-invalida") is None

    def test_formato_br_com_hora(self):
        """dInc da Omie vem como 'DD/MM/YYYY HH:MM:SS' — deve extrair só a data."""
        assert s.normalize_date("25/03/2026 08:30:00") == "2026-03-25"

    def test_formato_br_com_hora_meia_noite(self):
        assert s.normalize_date("01/01/2026 00:00:00") == "2026-01-01"
