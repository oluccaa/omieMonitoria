# tests/conftest.py
"""Fixtures compartilhadas entre todos os testes."""
import os
import pytest

# Define variáveis de ambiente mínimas antes de qualquer import do src
os.environ.setdefault("OMIE_APP_KEY", "test_key")
os.environ.setdefault("OMIE_APP_SECRET", "test_secret")
os.environ.setdefault("SUPABASE_URL", "https://test.supabase.co")
os.environ.setdefault("SUPABASE_KEY", "test_key")
os.environ.setdefault("APP_ENV", "development")

from src.domain.models import Pedido, Vendedor


@pytest.fixture
def vendedor_ativo():
    return Vendedor(
        id="uuid-001",
        codigo_omie="10262359893",
        nome_omie="DIEGO ARANTES",
        nome_exibicao="Diego Arantes",
        nome_planilha="DIEGO ARANTES",
        data_admissao="2024-01-01",
    )


@pytest.fixture
def vendedor_secundario():
    return Vendedor(
        id="uuid-002",
        codigo_omie="9877796676",
        nome_omie="LEONARDO MORAES",
        nome_exibicao="Leonardo Moraes",
        nome_planilha="LEONARDO MORAES",
        data_admissao="2024-01-01",
    )


@pytest.fixture
def mapa_vendedores(vendedor_ativo, vendedor_secundario):
    return {
        vendedor_ativo.codigo_omie: vendedor_ativo,
        vendedor_secundario.codigo_omie: vendedor_secundario,
    }


@pytest.fixture
def mapa_por_nome(vendedor_ativo, vendedor_secundario):
    return {
        vendedor_ativo.nome_planilha: vendedor_ativo,
        vendedor_secundario.nome_planilha: vendedor_secundario,
    }


@pytest.fixture
def pedido_normal():
    return Pedido(
        numero_pedido="19744",
        codigo_vendedor="10262359893",
        valor_total=5544.0,
        cancelado=False,
        data_pedido="2026-03-10",
        cliente="Cliente Teste",
    )


@pytest.fixture
def pedido_cancelado():
    return Pedido(
        numero_pedido="19800",
        codigo_vendedor="10262359893",
        valor_total=1200.0,
        cancelado=True,
    )


@pytest.fixture
def pedido_vendedor_desconhecido():
    return Pedido(
        numero_pedido="19900",
        codigo_vendedor="CODIGO_INVALIDO",
        valor_total=3000.0,
        cancelado=False,
    )


@pytest.fixture
def tmp_db(tmp_path):
    """
    Cache local temporário para testes — usa um diretório isolado por test.
    Cada período gerará cache_YYYY_MM.db dentro desse diretório.
    """
    cache_dir = str(tmp_path / "sentinel_cache")
    os.environ["SQLITE_CACHE_DIR"] = cache_dir
    from src.infrastructure.sqlite.cache import LocalCache
    return LocalCache(cache_dir=cache_dir)
