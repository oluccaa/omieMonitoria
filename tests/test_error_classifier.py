# tests/test_error_classifier.py
import pytest
from src.domain.errors import ErrorClassifier, ErrorCategory, ErrorSubcategory


RUN_ID = "test-run"


class TestErrorClassifier:

    def test_timeout_classifica_como_integracao(self):
        exc = Exception("Connection timed out")
        erro = ErrorClassifier.classify(exc, run_id=RUN_ID)
        assert erro.categoria == ErrorCategory.INTEGRACAO
        assert erro.subcategoria == ErrorSubcategory.OMIE_TIMEOUT
        assert erro.recuperavel is True

    def test_rate_limit_429(self):
        exc = Exception("HTTP 429 rate limit exceeded")
        erro = ErrorClassifier.classify(exc, run_id=RUN_ID)
        assert erro.subcategoria == ErrorSubcategory.OMIE_RATE_LIMIT
        assert erro.recuperavel is True

    def test_auth_403_nao_recuperavel(self):
        exc = Exception("403 Forbidden auth failed")
        erro = ErrorClassifier.classify(exc, run_id=RUN_ID)
        assert erro.subcategoria == ErrorSubcategory.OMIE_AUTH_FALHOU
        assert erro.recuperavel is False

    def test_sqlite_classifica_como_infraestrutura(self):
        exc = Exception("sqlite database locked")
        erro = ErrorClassifier.classify(exc, run_id=RUN_ID)
        assert erro.categoria == ErrorCategory.INFRAESTRUTURA
        assert erro.subcategoria == ErrorSubcategory.SQLITE_ERRO

    def test_erro_desconhecido_fallback(self):
        exc = ValueError("algo inesperado")
        erro = ErrorClassifier.classify(exc, run_id=RUN_ID)
        assert erro.categoria == ErrorCategory.DESCONHECIDO
        assert erro.recuperavel is False

    def test_erro_negocio_via_atalho(self):
        erro = ErrorClassifier.negocio(
            run_id=RUN_ID,
            subcategoria=ErrorSubcategory.VENDEDOR_NAO_ENCONTRADO,
            mensagem="Código Omie não mapeado",
            pv="19744",
            vendedor="DESCONHECIDO",
        )
        assert erro.categoria == ErrorCategory.NEGOCIO
        assert erro.pv == "19744"
        assert erro.to_dict()["categoria"] == "NEGOCIO"

    def test_classificacao_preserva_contexto(self):
        exc = Exception("timeout")
        ctx = {"pagina": 3, "mes": 3}
        erro = ErrorClassifier.classify(exc, run_id=RUN_ID, pv="123", contexto=ctx)
        assert erro.contexto["pagina"] == 3
        assert erro.pv == "123"
