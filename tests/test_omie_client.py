# tests/test_omie_client.py
"""
Testa o OmieClient com respostas mockadas (sem chamadas reais de rede).
"""
import json
import os
import pytest
import responses as rsps_lib

from src.infrastructure.omie.client import OmieClient, OmieApiError


FAKE_RESPONSE_PAGE1 = {
    "total_de_paginas": 2,
    "total_de_registros": 2,
    "pedido_venda_produto": [
        {
            "cabecalho": {"numero_pedido": 19744, "cancelado": "N"},
            "total_pedido": {"valor_total_pedido": 5544.0},
            "informacoes_adicionais": {"codVend": "10262359893"},
            "infoCadastro": {},
        }
    ]
}

FAKE_RESPONSE_PAGE2 = {
    "total_de_paginas": 2,
    "total_de_registros": 2,
    "pedido_venda_produto": [
        {
            "cabecalho": {"numero_pedido": 19800, "cancelado": "S"},
            "total_pedido": {"valor_total_pedido": 1200.0},
            "informacoes_adicionais": {"codVend": "9877796676"},
            "infoCadastro": {"cancelado": "S"},
        }
    ]
}


@pytest.fixture
def client(tmp_path):
    os.environ["OMIE_CACHE_DIR"] = str(tmp_path / "omie_cache")
    os.environ["OMIE_CACHE_TTL_SECONDS"] = "0"  # Sem cache para testes
    return OmieClient()


@rsps_lib.activate
def test_listar_pedidos_raw_pagina_multipla(client):
    """Deve paginar e retornar todos os pedidos das duas páginas."""
    rsps_lib.add(
        rsps_lib.POST,
        "https://app.omie.com.br/api/v1/produtos/pedido/",
        json=FAKE_RESPONSE_PAGE1,
        status=200,
    )
    rsps_lib.add(
        rsps_lib.POST,
        "https://app.omie.com.br/api/v1/produtos/pedido/",
        json=FAKE_RESPONSE_PAGE2,
        status=200,
    )

    resultado = client.listar_pedidos_raw(mes=3, ano=2026, force_refresh=True)

    assert "19744" in resultado
    assert "19800" in resultado
    assert resultado["19744"]["valor"] == 5544.0
    assert resultado["19800"]["cancelado"] is True


@rsps_lib.activate
def test_listar_pedidos_retorna_objetos_pedido(client):
    rsps_lib.add(
        rsps_lib.POST,
        "https://app.omie.com.br/api/v1/produtos/pedido/",
        json={**FAKE_RESPONSE_PAGE1, "total_de_paginas": 1},
        status=200,
    )

    pedidos = client.listar_pedidos(mes=3, ano=2026, force_refresh=True)

    assert len(pedidos) == 1
    assert pedidos[0].numero_pedido == "19744"
    assert pedidos[0].cancelado is False
    assert pedidos[0].codigo_vendedor == "10262359893"


@rsps_lib.activate
def test_timeout_retorna_dict_vazio(client, monkeypatch):
    """
    Timeout recuperável: _baixar_todos_pedidos absorve o erro e retorna {}
    em vez de explodir — comportamento de graceful degradation.
    """
    import requests.exceptions
    from src.infrastructure.omie import client as omie_module

    # Reduz retries para o teste ser rápido
    monkeypatch.setattr(omie_module.settings, "OMIE_MAX_RETRIES", 1)

    rsps_lib.add(
        rsps_lib.POST,
        "https://app.omie.com.br/api/v1/produtos/pedido/",
        body=requests.exceptions.Timeout("simulated timeout"),
    )

    resultado = client._baixar_todos_pedidos(mes=3, ano=2026)
    # Timeout recuperável → retorna dict vazio, não levanta
    assert resultado == {}


@rsps_lib.activate
def test_cache_usado_quando_valido(tmp_path, monkeypatch):
    """Quando cache ainda é válido, não deve chamar a API."""
    from src.infrastructure.omie import client as omie_module

    # Cria client com cache_dir isolado (não usa settings.OMIE_CACHE_DIR)
    cache_dir = tmp_path / "omie_cache_isolado"
    cache_dir.mkdir(parents=True, exist_ok=True)

    cli = OmieClient()
    cli._cache_dir = str(cache_dir)  # Redireciona para dir temporário

    # TTL longo para que o cache seja considerado válido
    monkeypatch.setattr(omie_module.settings, "OMIE_CACHE_TTL_SECONDS", 3600)

    # Cria o arquivo de cache
    cache_path = cache_dir / "omie_2026_03.json"
    dados = {"19999": {"valor": 100.0, "cancelado": False, "codigo_vendedor": "X"}}
    cache_path.write_text(json.dumps(dados))

    resultado = cli.listar_pedidos_raw(mes=3, ano=2026, force_refresh=False)

    assert "19999" in resultado
    assert len(rsps_lib.calls) == 0  # Sem chamadas de rede


FAKE_VENDEDORES_PAGE1 = {
    "total_de_paginas": 1,
    "total_de_registros": 2,
    "cadastro": [
        {"codigo": "10262359893", "nome": "JOAO SILVA",  "inativo": "N"},
        {"codigo": "9877796676",  "nome": "MARIA SOUZA", "inativo": "N"},
        {"codigo": "1111111111",  "nome": "INATIVO",     "inativo": "S"},  # deve ser ignorado
    ],
}


@rsps_lib.activate
def test_listar_vendedores_traz_todos_e_marca_inativos(client):
    """
    Deve retornar TODOS os vendedores (ativos e inativos).
    Inativos chegam com ativo=False para que o repositório possa
    registrar o desligamento no banco (data_desligamento).
    """
    rsps_lib.add(
        rsps_lib.POST,
        "https://app.omie.com.br/api/v1/geral/vendedores/",
        json=FAKE_VENDEDORES_PAGE1,
        status=200,
    )

    vendedores = client.listar_vendedores()

    # Retorna os 3 — incluindo o inativo
    assert len(vendedores) == 3

    ativos   = [v for v in vendedores if v.ativo]
    inativos = [v for v in vendedores if not v.ativo]

    assert len(ativos)   == 2
    assert len(inativos) == 1
    assert inativos[0].codigo_omie == "1111111111"

    # Campos mapeados corretamente
    joao = next(v for v in vendedores if v.codigo_omie == "10262359893")
    assert joao.nome_omie     == "JOAO SILVA"
    assert joao.nome_planilha == "JOAO SILVA"   # já maiúsculo, sem acento
    assert joao.ativo is True


@rsps_lib.activate
def test_sequencial_somado_quando_original_tem_valor(client, monkeypatch):
    """
    PV com original (valor > 0) + sequenciais do mesmo período → soma tudo.
    monkeypatch suprime a query retroativa para o teste não depender da data atual.
    """
    # Suprime query retroativa — foca no comportamento do mesmo período
    monkeypatch.setattr(client, "_buscar_sequenciais_retroativos", lambda *a, **kw: {})

    resp = {
        "total_de_paginas": 1,
        "total_de_registros": 3,
        "pedido_venda_produto": [
            {
                "cabecalho": {"numero_pedido": 21378, "etapa": "80"},
                "total_pedido": {"valor_total_pedido": 546637.32},
                "informacoes_adicionais": {"codVend": "10262359893"},
                "infoCadastro": {},
            },
            {
                "cabecalho": {"numero_pedido": 21378, "etapa": "80", "sequencial": "1"},
                "total_pedido": {"valor_total_pedido": 200000.0},
                "informacoes_adicionais": {"codVend": "10262359893"},
                "infoCadastro": {},
            },
            {
                "cabecalho": {"numero_pedido": 21378, "etapa": "80", "sequencial": "2"},
                "total_pedido": {"valor_total_pedido": 346637.32},
                "informacoes_adicionais": {"codVend": "10262359893"},
                "infoCadastro": {},
            },
        ],
    }
    rsps_lib.add(rsps_lib.POST, "https://app.omie.com.br/api/v1/produtos/pedido/", json=resp)

    resultado = client.listar_pedidos_raw(mes=3, ano=2026, force_refresh=True)

    assert "21378" in resultado
    # 546637.32 (original) + 200000.0 + 346637.32 (sequenciais) = 1093274.64
    assert resultado["21378"]["valor"] == round(546637.32 + 200000.0 + 346637.32, 2)


@rsps_lib.activate
def test_sequencial_somado_quando_original_tem_valor_zero(client, monkeypatch):
    """
    PV com original (valor = 0) + sequenciais → somatório dos sequenciais.
    monkeypatch suprime a query retroativa para o teste não depender da data atual.
    """
    monkeypatch.setattr(client, "_buscar_sequenciais_retroativos", lambda *a, **kw: {})

    resp = {
        "total_de_paginas": 1,
        "total_de_registros": 3,
        "pedido_venda_produto": [
            {
                "cabecalho": {"numero_pedido": 55555, "etapa": "80"},
                "total_pedido": {"valor_total_pedido": 0.0},  # valor zerado no original
                "informacoes_adicionais": {"codVend": "10262359893"},
                "infoCadastro": {},
            },
            {
                "cabecalho": {"numero_pedido": 55555, "etapa": "80", "sequencial": "1"},
                "total_pedido": {"valor_total_pedido": 120000.0},
                "informacoes_adicionais": {"codVend": "10262359893"},
                "infoCadastro": {},
            },
            {
                "cabecalho": {"numero_pedido": 55555, "etapa": "80", "sequencial": "2"},
                "total_pedido": {"valor_total_pedido": 80000.0},
                "informacoes_adicionais": {"codVend": "10262359893"},
                "infoCadastro": {},
            },
        ],
    }
    rsps_lib.add(rsps_lib.POST, "https://app.omie.com.br/api/v1/produtos/pedido/", json=resp)

    resultado = client.listar_pedidos_raw(mes=3, ano=2026, force_refresh=True)

    assert "55555" in resultado
    # original (0) + sequenciais: 120000 + 80000 = 200000
    assert resultado["55555"]["valor"] == 200000.0


@rsps_lib.activate
def test_sequencial_sem_original_ignorado(client):
    """
    Sequenciais sem original no período → faturamento parcial de venda de outro mês.
    Deve ser ignorado para não duplicar a venda no mês errado.

    Caso real: PV 19694 criado em janeiro (R$139k), faturamento parcial em março.
    A query de março retorna só o sequencial; o original não está no período.
    Resultado correto: março não exibe esse PV.
    """
    resp = {
        "total_de_paginas": 1,
        "total_de_registros": 2,
        "pedido_venda_produto": [
            {
                "cabecalho": {"numero_pedido": 77777, "etapa": "80", "sequencial": "1"},
                "total_pedido": {"valor_total_pedido": 50000.0},
                "informacoes_adicionais": {"codVend": "9877796676"},
                "infoCadastro": {},
            },
            {
                "cabecalho": {"numero_pedido": 77777, "etapa": "80", "sequencial": "2"},
                "total_pedido": {"valor_total_pedido": 30000.0},
                "informacoes_adicionais": {"codVend": "9877796676"},
                "infoCadastro": {},
            },
        ],
    }
    rsps_lib.add(rsps_lib.POST, "https://app.omie.com.br/api/v1/produtos/pedido/", json=resp)

    resultado = client.listar_pedidos_raw(mes=3, ano=2026, force_refresh=True)

    # PV não deve aparecer no resultado de março — pertence a outro mês
    assert "77777" not in resultado


@rsps_lib.activate
def test_data_venda_vem_do_dInc(client):
    """
    dInc (info_cadastro) é a fonte canônica da data da venda.
    Quando presente, deve ser o valor de data_pedido no resultado.
    """
    resp = {
        "total_de_paginas": 1,
        "total_de_registros": 1,
        "pedido_venda_produto": [
            {
                "cabecalho": {
                    "numero_pedido": 88001,
                    "data_pedido":   "15/02/2026",   # data do cabeçalho (não deve ser usada)
                    "data_previsao": "20/03/2026",   # estimativa de entrega (nunca deve ser usada)
                },
                "total_pedido": {"valor_total_pedido": 9999.0},
                "informacoes_adicionais": {"codVend": "10262359893"},
                "infoCadastro": {"dInc": "05/03/2026"},  # ← fonte canônica
            }
        ],
    }
    rsps_lib.add(rsps_lib.POST, "https://app.omie.com.br/api/v1/produtos/pedido/", json=resp)

    resultado = client.listar_pedidos_raw(mes=3, ano=2026, force_refresh=True)

    assert "88001" in resultado
    # dInc = 05/03/2026 normalizado para ISO
    assert resultado["88001"]["data_pedido"] == "2026-03-05"


@rsps_lib.activate
def test_data_venda_dInc_com_hora(client):
    """
    dInc da Omie frequentemente vem com hora: 'DD/MM/YYYY HH:MM:SS'.
    normalize_date deve extrair apenas a parte da data.
    """
    resp = {
        "total_de_paginas": 1,
        "total_de_registros": 1,
        "pedido_venda_produto": [
            {
                "cabecalho": {"numero_pedido": 88003},
                "total_pedido": {"valor_total_pedido": 500.0},
                "informacoes_adicionais": {"codVend": "10262359893"},
                "infoCadastro": {"dInc": "25/03/2026 08:30:00"},  # com hora
            }
        ],
    }
    rsps_lib.add(rsps_lib.POST, "https://app.omie.com.br/api/v1/produtos/pedido/", json=resp)

    resultado = client.listar_pedidos_raw(mes=3, ano=2026, force_refresh=True)

    assert "88003" in resultado
    assert resultado["88003"]["data_pedido"] == "2026-03-25"


@rsps_lib.activate
def test_download_incompleto_sinaliza_flag(client, monkeypatch):
    """
    Quando uma página falha com erro recuperável, _download_completo deve ser False.
    """
    import requests.exceptions
    from src.infrastructure.omie import client as omie_module

    monkeypatch.setattr(omie_module.settings, "OMIE_MAX_RETRIES", 1)

    # Página 1 OK, página 2 falha
    page1 = {
        "total_de_paginas": 2,
        "total_de_registros": 2,
        "pedido_venda_produto": [
            {
                "cabecalho": {"numero_pedido": 99001},
                "total_pedido": {"valor_total_pedido": 100.0},
                "informacoes_adicionais": {"codVend": "X"},
                "infoCadastro": {},
            }
        ],
    }
    rsps_lib.add(rsps_lib.POST, "https://app.omie.com.br/api/v1/produtos/pedido/", json=page1)
    rsps_lib.add(
        rsps_lib.POST,
        "https://app.omie.com.br/api/v1/produtos/pedido/",
        body=requests.exceptions.Timeout("fail p2"),
    )

    client._baixar_todos_pedidos(mes=3, ano=2026)

    assert client._download_completo is False


@rsps_lib.activate
def test_download_completo_sinaliza_flag(client):
    """Download sem erros → _download_completo deve ser True."""
    resp = {
        "total_de_paginas": 1,
        "total_de_registros": 1,
        "pedido_venda_produto": [
            {
                "cabecalho": {"numero_pedido": 99002},
                "total_pedido": {"valor_total_pedido": 200.0},
                "informacoes_adicionais": {"codVend": "X"},
                "infoCadastro": {},
            }
        ],
    }
    rsps_lib.add(rsps_lib.POST, "https://app.omie.com.br/api/v1/produtos/pedido/", json=resp)

    client._baixar_todos_pedidos(mes=3, ano=2026)

    assert client._download_completo is True


@rsps_lib.activate
def test_data_venda_none_quando_dInc_ausente(client):
    """
    Quando dInc não está em info_cadastro, data_pedido deve ser None.
    data_pedido e data_previsao do cabeçalho são ignorados propositalmente —
    poderiam ser datas de emissão ou estimativas de entrega.
    """
    resp = {
        "total_de_paginas": 1,
        "total_de_registros": 1,
        "pedido_venda_produto": [
            {
                "cabecalho": {
                    "numero_pedido": 88002,
                    "data_pedido":   "10/01/2026",   # ignorado
                    "data_previsao": "20/02/2026",   # ignorado
                },
                "total_pedido": {"valor_total_pedido": 1234.0},
                "informacoes_adicionais": {"codVend": "10262359893"},
                "infoCadastro": {},  # dInc ausente → data_pedido = None
            }
        ],
    }
    rsps_lib.add(rsps_lib.POST, "https://app.omie.com.br/api/v1/produtos/pedido/", json=resp)

    resultado = client.listar_pedidos_raw(mes=1, ano=2026, force_refresh=True)

    assert "88002" in resultado
    assert resultado["88002"]["data_pedido"] is None


@rsps_lib.activate
def test_sequencial_retroativo_somado_ao_original(client):
    """
    Período retroativo (janeiro/2026): sequencial criado em fevereiro deve ser
    somado ao original de janeiro — independente do mês do dInc do sequencial.
    """
    # Query 1: janeiro → original PV 12345
    resp_jan = {
        "total_de_paginas": 1,
        "total_de_registros": 1,
        "pedido_venda_produto": [
            {
                "cabecalho": {"numero_pedido": 12345, "etapa": "80"},
                "total_pedido": {"valor_total_pedido": 100000.0},
                "informacoes_adicionais": {"codVend": "10262359893"},
                "infoCadastro": {"dInc": "10/01/2026"},
            }
        ],
    }
    # Query 2: fev→hoje (busca retroativa) → sequencial PV 12345
    resp_retro = {
        "total_de_paginas": 1,
        "total_de_registros": 1,
        "pedido_venda_produto": [
            {
                "cabecalho": {"numero_pedido": 12345, "etapa": "80", "sequencial": "1"},
                "total_pedido": {"valor_total_pedido": 50000.0},
                "informacoes_adicionais": {"codVend": "10262359893"},
                "infoCadastro": {"dInc": "15/02/2026"},
            }
        ],
    }
    rsps_lib.add(rsps_lib.POST, "https://app.omie.com.br/api/v1/produtos/pedido/", json=resp_jan)
    rsps_lib.add(rsps_lib.POST, "https://app.omie.com.br/api/v1/produtos/pedido/", json=resp_retro)

    resultado = client._baixar_todos_pedidos(mes=1, ano=2026)

    assert "12345" in resultado
    # original R$100k + sequencial R$50k = R$150k
    assert resultado["12345"]["valor"] == 150000.0


@rsps_lib.activate
def test_sequencial_retroativo_apenas_pvs_do_periodo(client):
    """
    Na busca retroativa, sequenciais de PVs que NÃO pertencem ao período alvo
    devem ser ignorados — não contaminam o resultado.
    """
    # Query 1: janeiro → original PV 11111 apenas
    resp_jan = {
        "total_de_paginas": 1,
        "total_de_registros": 1,
        "pedido_venda_produto": [
            {
                "cabecalho": {"numero_pedido": 11111, "etapa": "80"},
                "total_pedido": {"valor_total_pedido": 80000.0},
                "informacoes_adicionais": {"codVend": "10262359893"},
                "infoCadastro": {"dInc": "05/01/2026"},
            }
        ],
    }
    # Query 2: busca retroativa → sequencial de PV 22222 (NÃO está nos originais de jan)
    resp_retro = {
        "total_de_paginas": 1,
        "total_de_registros": 1,
        "pedido_venda_produto": [
            {
                "cabecalho": {"numero_pedido": 22222, "etapa": "80", "sequencial": "1"},
                "total_pedido": {"valor_total_pedido": 30000.0},
                "informacoes_adicionais": {"codVend": "9877796676"},
                "infoCadastro": {"dInc": "20/02/2026"},
            }
        ],
    }
    rsps_lib.add(rsps_lib.POST, "https://app.omie.com.br/api/v1/produtos/pedido/", json=resp_jan)
    rsps_lib.add(rsps_lib.POST, "https://app.omie.com.br/api/v1/produtos/pedido/", json=resp_retro)

    resultado = client._baixar_todos_pedidos(mes=1, ano=2026)

    # PV 11111 existe com seu valor original
    assert "11111" in resultado
    assert resultado["11111"]["valor"] == 80000.0
    # PV 22222 NÃO deve aparecer — não é original de janeiro
    assert "22222" not in resultado


@rsps_lib.activate
def test_mes_atual_nao_faz_query_retroativa(client):
    """
    Para o mês atual, a query retroativa NÃO deve ser executada —
    sequenciais futuros são impossíveis.
    Verifica que apenas 1 chamada à API é feita (não 2).
    """
    from datetime import datetime
    now = datetime.now()

    resp = {
        "total_de_paginas": 1,
        "total_de_registros": 1,
        "pedido_venda_produto": [
            {
                "cabecalho": {"numero_pedido": 99999, "etapa": "80"},
                "total_pedido": {"valor_total_pedido": 5000.0},
                "informacoes_adicionais": {"codVend": "10262359893"},
                "infoCadastro": {},
            }
        ],
    }
    rsps_lib.add(rsps_lib.POST, "https://app.omie.com.br/api/v1/produtos/pedido/", json=resp)

    client._baixar_todos_pedidos(mes=now.month, ano=now.year)

    # Apenas 1 chamada (query principal) — sem query retroativa
    assert len(rsps_lib.calls) == 1


@rsps_lib.activate
def test_listar_vendedores_omie_falha_retorna_lista_vazia(client, monkeypatch):
    """Timeout na API de vendedores deve retornar lista vazia (graceful degradation)."""
    import requests.exceptions
    from src.infrastructure.omie import client as omie_module

    monkeypatch.setattr(omie_module.settings, "OMIE_MAX_RETRIES", 1)

    rsps_lib.add(
        rsps_lib.POST,
        "https://app.omie.com.br/api/v1/geral/vendedores/",
        body=requests.exceptions.Timeout("simulated"),
    )

    resultado = client.listar_vendedores()
    assert resultado == []
