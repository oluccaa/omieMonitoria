# tests/test_data_processor.py
"""
Testa o DataProcessor: regras de negócio, delta, cancelamentos.
Sem mocks de I/O — tudo puro.
"""
import pytest
from src.application.data_processor import DataProcessor
from src.domain.models import StatusPedido, TipoRegistro, TipoRegistroVendedor


@pytest.fixture
def processor():
    return DataProcessor(tolerancia_valor=0.10)


RUN_ID = "test-run-001"
MES = 3
ANO = 2026


class TestProcessarPedidos:

    def test_pedido_normal_gera_venda_nova(
        self, processor, pedido_normal, mapa_vendedores, mapa_por_nome
    ):
        vendas, erros, pvs = processor.processar_pedidos(
            pedidos=[pedido_normal],
            mes=MES, ano=ANO, run_id=RUN_ID,
            mapa_vendedores_omie=mapa_vendedores,
            mapa_por_nome=mapa_por_nome,
            hashes_existentes={},
        )
        assert len(vendas) == 1
        assert len(erros) == 0
        venda = vendas[0]
        assert venda.pv == "19744"
        assert venda.status == StatusPedido.ATIVO
        assert venda.tipo_registro == TipoRegistro.NOVO
        assert venda.valor_pedido == 5544.0

    def test_pedido_cancelado_gera_venda_cancelada(
        self, processor, pedido_cancelado, mapa_vendedores, mapa_por_nome
    ):
        vendas, erros, pvs = processor.processar_pedidos(
            pedidos=[pedido_cancelado],
            mes=MES, ano=ANO, run_id=RUN_ID,
            mapa_vendedores_omie=mapa_vendedores,
            mapa_por_nome=mapa_por_nome,
            hashes_existentes={},
        )
        assert len(vendas) == 1
        assert vendas[0].status == StatusPedido.CANCELADO

    def test_vendedor_desconhecido_descarta_pedido(
        self, processor, pedido_vendedor_desconhecido, mapa_vendedores, mapa_por_nome
    ):
        """Pedido sem vendedor mapeado deve ser descartado — não sobe para o banco."""
        vendas, erros, pvs = processor.processar_pedidos(
            pedidos=[pedido_vendedor_desconhecido],
            mes=MES, ano=ANO, run_id=RUN_ID,
            mapa_vendedores_omie=mapa_vendedores,
            mapa_por_nome=mapa_por_nome,
            hashes_existentes={},
        )
        assert len(vendas) == 0                             # nenhuma venda criada
        assert len(erros) == 1                              # erro registrado para auditoria
        assert erros[0].subcategoria == "VENDEDOR_NAO_ENCONTRADO"

    def test_idempotencia_mesmo_hash_nao_gera_delta(
        self, processor, pedido_normal, mapa_vendedores, mapa_por_nome
    ):
        """Processar o mesmo pedido duas vezes não deve gerar alterações na 2ª vez."""
        # Primeira execução
        vendas_1, _, _pvs1 = processor.processar_pedidos(
            pedidos=[pedido_normal],
            mes=MES, ano=ANO, run_id=RUN_ID,
            mapa_vendedores_omie=mapa_vendedores,
            mapa_por_nome=mapa_por_nome,
            hashes_existentes={},
        )
        assert len(vendas_1) == 1
        venda_1 = vendas_1[0]

        # Simula o hash já persistido no banco
        hashes_existentes = {venda_1.id_unico_linha: venda_1.hash_linha}

        # Segunda execução com mesmo pedido
        vendas_2, erros_2, _pvs2 = processor.processar_pedidos(
            pedidos=[pedido_normal],
            mes=MES, ano=ANO, run_id=RUN_ID + "_2",
            mapa_vendedores_omie=mapa_vendedores,
            mapa_por_nome=mapa_por_nome,
            hashes_existentes=hashes_existentes,
        )
        # Sem mudança — nenhuma venda nova
        assert len(vendas_2) == 0
        assert len(erros_2) == 0

    def test_delta_atualiza_quando_valor_muda(
        self, processor, pedido_normal, mapa_vendedores, mapa_por_nome
    ):
        """Quando o valor do pedido muda na Omie, deve gerar update."""
        from src.domain.models import Pedido

        # Hash do pedido original
        vendas_1, _, _pvs1 = processor.processar_pedidos(
            pedidos=[pedido_normal],
            mes=MES, ano=ANO, run_id=RUN_ID,
            mapa_vendedores_omie=mapa_vendedores,
            mapa_por_nome=mapa_por_nome,
            hashes_existentes={},
        )
        hashes = {vendas_1[0].id_unico_linha: vendas_1[0].hash_linha}

        # Pedido com valor diferente
        pedido_atualizado = Pedido(
            numero_pedido=pedido_normal.numero_pedido,
            codigo_vendedor=pedido_normal.codigo_vendedor,
            valor_total=9999.0,  # Valor mudou
            cancelado=False,
        )
        vendas_2, _, _pvs2 = processor.processar_pedidos(
            pedidos=[pedido_atualizado],
            mes=MES, ano=ANO, run_id=RUN_ID + "_2",
            mapa_vendedores_omie=mapa_vendedores,
            mapa_por_nome=mapa_por_nome,
            hashes_existentes=hashes,
        )
        assert len(vendas_2) == 1
        assert vendas_2[0].tipo_registro == TipoRegistro.ATUALIZADO
        assert vendas_2[0].valor_pedido == 9999.0

    def test_pvs_processados_inclui_inalterados(
        self, processor, pedido_normal, mapa_vendedores, mapa_por_nome
    ):
        """
        Pedido inalterado (mesmo hash) não vai para vendas mas DEVE estar em
        pvs_processados — caso contrário seria marcado como deletado na próxima etapa.
        """
        # Processa 1ª vez para obter o hash
        vendas_1, _, pvs_1 = processor.processar_pedidos(
            pedidos=[pedido_normal],
            mes=MES, ano=ANO, run_id=RUN_ID,
            mapa_vendedores_omie=mapa_vendedores,
            mapa_por_nome=mapa_por_nome,
            hashes_existentes={},
        )
        assert len(vendas_1) == 1
        assert len(pvs_1) == 1

        # Simula hash já no banco
        hashes_existentes = {vendas_1[0].id_unico_linha: vendas_1[0].hash_linha}

        # Processa 2ª vez — mesmo pedido, sem mudança
        vendas_2, erros_2, pvs_2 = processor.processar_pedidos(
            pedidos=[pedido_normal],
            mes=MES, ano=ANO, run_id=RUN_ID + "_2",
            mapa_vendedores_omie=mapa_vendedores,
            mapa_por_nome=mapa_por_nome,
            hashes_existentes=hashes_existentes,
        )
        assert len(vendas_2) == 0   # sem mudança → sem upsert
        assert len(erros_2) == 0
        # Mas DEVE estar em pvs_processados — pedido ainda existe no Omie
        assert len(pvs_2) == 1
        assert vendas_1[0].id_unico_linha in pvs_2

    def test_pvs_processados_nao_inclui_descartados(
        self, processor, pedido_vendedor_desconhecido, mapa_vendedores, mapa_por_nome
    ):
        """
        Pedido descartado (vendedor desconhecido) NÃO deve entrar em pvs_processados.
        Se entrasse, protegeria um ID inválido da deleção.
        """
        vendas, erros, pvs = processor.processar_pedidos(
            pedidos=[pedido_vendedor_desconhecido],
            mes=MES, ano=ANO, run_id=RUN_ID,
            mapa_vendedores_omie=mapa_vendedores,
            mapa_por_nome=mapa_por_nome,
            hashes_existentes={},
        )
        assert len(vendas) == 0
        assert len(pvs) == 0   # descartado não protege nenhum ID

    def test_vendedor_bloqueado_descartado_silenciosamente(
        self, processor, mapa_vendedores, mapa_por_nome
    ):
        """
        Pedido de vendedor na blacklist deve ser descartado sem gerar erro —
        não sobe ao banco e não polui o log de erros de negócio.
        """
        from src.domain.models import Pedido
        from src.application.data_processor import _VENDEDORES_BLOQUEADOS

        # Cria um vendedor cujo nome_planilha está na blacklist
        from src.domain.models import Vendedor
        vendedor_bloqueado = Vendedor(
            id="uuid-bloq",
            codigo_omie="BLOQ001",
            nome_omie="JOANES OLIVEIRA",
            nome_exibicao="Joanes Oliveira",
            nome_planilha="JOANES OLIVEIRA",
            data_admissao="2024-01-01",
        )
        assert vendedor_bloqueado.nome_planilha in _VENDEDORES_BLOQUEADOS

        mapa_com_bloqueado = {**mapa_vendedores, "BLOQ001": vendedor_bloqueado}

        pedido = Pedido(
            numero_pedido="55000",
            codigo_vendedor="BLOQ001",
            valor_total=99000.0,
            cancelado=False,
            data_pedido="2026-03-15",
        )

        vendas, erros, pvs = processor.processar_pedidos(
            pedidos=[pedido],
            mes=MES, ano=ANO, run_id=RUN_ID,
            mapa_vendedores_omie=mapa_com_bloqueado,
            mapa_por_nome=mapa_por_nome,
            hashes_existentes={},
        )

        assert len(vendas) == 0   # não sobe ao banco
        assert len(erros) == 0    # silencioso — sem erro registrado
        assert len(pvs) == 0      # não protege o ID

    def test_pedido_com_dinc_fora_do_periodo_descartado(
        self, processor, mapa_vendedores, mapa_por_nome
    ):
        """
        Pedido cujo dInc (data_pedido) pertence a mês diferente do período alvo
        deve ser descartado — camada de segurança extra além do filtro da API.
        """
        from src.domain.models import Pedido

        pedido_mes_errado = Pedido(
            numero_pedido="77001",
            codigo_vendedor="10262359893",
            valor_total=1000.0,
            cancelado=False,
            data_pedido="2026-01-15",   # dInc = janeiro, mas processando março
        )

        vendas, erros, pvs = processor.processar_pedidos(
            pedidos=[pedido_mes_errado],
            mes=MES, ano=ANO, run_id=RUN_ID,   # MES=3, ANO=2026
            mapa_vendedores_omie=mapa_vendedores,
            mapa_por_nome=mapa_por_nome,
            hashes_existentes={},
        )

        assert len(vendas) == 0
        assert len(erros) == 1
        assert "dInc" in erros[0].mensagem or "período" in erros[0].mensagem

    def test_pedido_sem_data_nao_bloqueado_por_periodo(
        self, processor, pedido_cancelado, mapa_vendedores, mapa_por_nome
    ):
        """
        Pedido sem data_pedido (data_pedido=None) não deve ser descartado pela
        validação de período — a data é opcional para pedidos cancelados/sem dInc.
        """
        vendas, erros, pvs = processor.processar_pedidos(
            pedidos=[pedido_cancelado],
            mes=MES, ano=ANO, run_id=RUN_ID,
            mapa_vendedores_omie=mapa_vendedores,
            mapa_por_nome=mapa_por_nome,
            hashes_existentes={},
        )
        # Cancelado sem data → deve ser salvo (status=CANCELADO)
        assert len(vendas) == 1
        assert len(erros) == 0

    def test_calcular_deletados_retorna_ids_ausentes(
        self, processor
    ):
        hashes_existentes = {
            "VENDEDOR_A_19744": "hash1",
            "VENDEDOR_A_19800": "hash2",
            "VENDEDOR_A_20000": "hash3",
        }
        ids_processados = {"VENDEDOR_A_19744"}  # Só este veio da Omie

        deletados = processor.calcular_deletados(ids_processados, hashes_existentes)
        assert "VENDEDOR_A_19800" in deletados
        assert "VENDEDOR_A_20000" in deletados
        assert "VENDEDOR_A_19744" not in deletados
