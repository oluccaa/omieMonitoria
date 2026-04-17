# src/application/data_processor.py
"""
Processa a lista bruta de Pedidos (Omie) em Vendas prontas para persistência.
Aplica regras de negócio, calcula delta, classifica erros.
Puro — sem side-effects de I/O.
"""
from __future__ import annotations

import logging
from typing import Dict, List, Optional, Tuple

from src.config import settings
from src.domain.errors import ErrorClassifier, ErrorSubcategory
from src.domain.models import (
    ErroClassificado, Pedido, StatusPedido, TipoRegistro, Venda, Vendedor,
)
from src.domain.rules import BusinessRulesEngine

logger = logging.getLogger(__name__)

# Vendedores cujas vendas nunca devem ser enviadas ao banco.
# Usar nomes normalizados: maiúsculo, sem acento (igual ao campo nome_planilha).
_VENDEDORES_BLOQUEADOS: frozenset[str] = frozenset({
    # "EUVERALDO OLIVEIRA DE SOUZA",
    "JOANES OLIVEIRA",
    "ACOS VITAL"           # "Aços Vital" normalizado
    # "LEONARDO MARQUES DIAS",
})

def _build_pvs_bloqueados() -> frozenset[str]:
    """Constrói a lista de PVs bloqueados combinando valores hardcoded e configuração."""
    pvs_hardcoded = {
        "22618",
        "22802",
    }
    # Parse da configuração BLACKLIST_PEDIDOS (separados por vírgula)
    pvs_config = set()
    if settings.BLACKLIST_PEDIDOS.strip():
        pvs_config = {pv.strip() for pv in settings.BLACKLIST_PEDIDOS.split(",") if pv.strip()}

    return frozenset(pvs_hardcoded | pvs_config)


# Pedidos (PVs) bloqueados individualmente — nunca sobem ao banco.
_PVS_BLOQUEADOS: frozenset[str] = _build_pvs_bloqueados()


class DataProcessor:
    """
    Orquestra:
    1. Aplicar regras de negócio (BusinessRulesEngine)
    2. Calcular delta (novo / atualizado / deletado) via hashes
    3. Marcar tipo_registro em cada Venda
    """

    def __init__(self, tolerancia_valor: float = 0.10):
        self._rules = BusinessRulesEngine(tolerancia_valor=tolerancia_valor)

    def processar_pedidos(
        self,
        pedidos: List[Pedido],
        mes: int,
        ano: int,
        run_id: str,
        mapa_vendedores_omie: Dict[str, Vendedor],   # codigo_omie → Vendedor
        mapa_por_nome: Dict[str, Vendedor],           # nome_normalizado → Vendedor
        hashes_existentes: Dict[str, str],            # id_unico → hash (do banco)
    ) -> Tuple[List[Venda], List[ErroClassificado], set[str]]:
        """
        Processa todos os pedidos e retorna:
        - vendas:          lista de Venda com tipo_registro NOVO ou ATUALIZADO
        - erros:           lista de ErroClassificado (negócio + descartados)
        - pvs_processados: conjunto de todos os id_unico_linha que vieram da Omie
                           neste ciclo (inclusive os inalterados). Usado pelo
                           SyncService para identificar registros a deletar.

        Pedidos cancelados são incluídos com status=CANCELADO.
        Pedidos com PV inválido, valor zero ou vendedor desconhecido são descartados
        (não entram em vendas nem em pvs_processados).
        """
        vendas: List[Venda] = []
        erros: List[ErroClassificado] = []
        pvs_processados: set[str] = set()   # todos os IDs válidos da Omie neste ciclo

        for pedido in pedidos:
            # ── Blacklist de PVs ──────────────────────────────────────────────
            if pedido.numero_pedido in _PVS_BLOQUEADOS:
                logger.debug(
                    f"[PROCESSOR] PV {pedido.numero_pedido}: pedido bloqueado "
                    f"— descartado sem registro de erro."
                )
                continue  # silencioso

            # ── Blacklist de vendedores ───────────────────────────────────────
            vendedor_obj = mapa_vendedores_omie.get(pedido.codigo_vendedor)
            if vendedor_obj and vendedor_obj.nome_planilha in _VENDEDORES_BLOQUEADOS:
                logger.debug(
                    f"[PROCESSOR] PV {pedido.numero_pedido}: vendedor bloqueado "
                    f"'{vendedor_obj.nome_planilha}' — descartado sem registro de erro."
                )
                continue  # silencioso — não polui o log de erros

            try:
                venda, erro_negocio = self._rules.processar(
                    pedido=pedido,
                    mes=mes,
                    ano=ano,
                    run_id=run_id,
                    mapa_vendedores=mapa_vendedores_omie,
                    mapa_por_nome=mapa_por_nome,
                )
            except Exception as exc:
                erro = ErrorClassifier.classify(
                    exc, run_id=run_id, pv=pedido.numero_pedido
                )
                erros.append(erro)
                logger.error(f"[PROCESSOR] Exceção ao processar PV {pedido.numero_pedido}: {exc}")
                continue

            # Pedido descartado (PV inválido, valor zero, vendedor desconhecido)
            if venda is None:
                if erro_negocio:
                    erros.append(erro_negocio)
                continue  # não marca como processado — não afeta deleção

            # Erro de negócio registrável mas venda é salva mesmo assim
            if erro_negocio:
                erros.append(erro_negocio)

            # Registra como "visto neste ciclo" — protege o registro da deleção
            id_unico = venda.id_unico_linha
            pvs_processados.add(id_unico)

            # Delta check — só inclui no upsert se houve mudança
            hash_atual = venda.hash_linha
            hash_existente = hashes_existentes.get(id_unico)

            if hash_existente is None:
                venda.tipo_registro = TipoRegistro.NOVO
            elif hash_existente != hash_atual:
                venda.tipo_registro = TipoRegistro.ATUALIZADO
            else:
                continue  # inalterado — protegido da deleção mas sem upsert

            vendas.append(venda)

        logger.info(
            f"[PROCESSOR] {mes:02d}/{ano} | "
            f"omie={len(pedidos)} | válidos={len(pvs_processados)} | "
            f"mudanças={len(vendas)} | erros={len(erros)}"
        )
        return vendas, erros, pvs_processados

    def calcular_deletados(
        self,
        ids_processados: set[str],
        hashes_existentes: Dict[str, str],
    ) -> List[str]:
        """
        Retorna IDs que existem no banco mas não vieram da Omie nesta execução.
        Esses registros devem ser marcados como DELETADO (exclusão lógica).
        """
        ids_a_deletar = set(hashes_existentes.keys()) - ids_processados
        if ids_a_deletar:
            logger.info(f"[PROCESSOR] {len(ids_a_deletar)} registros para exclusão lógica")
        return list(ids_a_deletar)