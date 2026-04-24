# src/application/sync_service.py
"""
Orquestrador principal do ciclo de sincronização.
Fluxo:
  1. Carrega vendedores do Supabase
  2. Busca pedidos da Omie (com cache)
  3. Busca hashes existentes do Supabase (delta base)
  4. Processa com DataProcessor (regras + delta)
  5. Persiste no Supabase (upsert + deletados)
  6. Persiste no cache local SQLite
  7. Atualiza checkpoint
  8. Registra execução, etapas e erros no Supabase
"""
from __future__ import annotations

import logging
import time
from datetime import datetime
from typing import Dict, List, Optional

from src.config import settings
from src.domain.models import (
    StatusExecucao, StatusPedido, TipoRegistro, Vendedor,
)
from src.infrastructure.omie.client import OmieClient
from src.infrastructure.sqlite.cache import LocalCache
from src.infrastructure.supabase.repository import SupabaseRepository
from src.observability.observer import RunTracker
from .checkpoint import CheckpointService
from .data_processor import DataProcessor

logger = logging.getLogger(__name__)


class SyncService:
    """
    Executa um ciclo completo de sincronização para um período (mês/ano).
    Thread-safe: cada chamada cria seu próprio RunTracker com run_id único.
    """

    def __init__(
        self,
        omie_client: OmieClient,
        supabase_repo: SupabaseRepository,
        local_cache: LocalCache,
        checkpoint_svc: CheckpointService,
        data_processor: DataProcessor,
    ):
        self._omie = omie_client
        self._repo = supabase_repo
        self._cache = local_cache
        self._checkpoint = checkpoint_svc
        self._processor = data_processor

    def executar(self, mes: int, ano: int, force_refresh: bool = False) -> bool:
        """
        Executa o ciclo completo. Retorna True se concluído sem falha crítica.
        """
        tracker = RunTracker(mes=mes, ano=ano)
        lock_chave = f"sync_{ano}_{mes:02d}"

        # ── Lock de execução ──────────────────────────────────────────────
        if not self._cache.acquire_lock(lock_chave, tracker.run_id, ttl=settings.POLL_LOCK_TTL_SECONDS):
            logger.warning(f"[SYNC] Execução já em andamento para {mes:02d}/{ano}. Pulando.")
            return False

        # Registra início no Supabase
        self._repo.iniciar_execucao(tracker.result)

        sucesso = False
        try:
            sucesso = self._ciclo(tracker, mes, ano, force_refresh)
        except Exception as exc:
            logger.critical(f"[SYNC] Erro crítico: {exc}", exc_info=True)
            tracker.result.status = StatusExecucao.FALHA
        finally:
            # Sempre finaliza — mesmo em caso de exceção não tratada
            if not tracker.result.fim:
                status_final = StatusExecucao.CONCLUIDA if sucesso else StatusExecucao.FALHA
                result = tracker.finalizar(status_final)
            else:
                result = tracker.result

            self._repo.finalizar_execucao(result)

            # Salva etapas e erros
            for etapa in result.etapas:
                self._repo.salvar_etapa(etapa)
            if result.erros_classificados:
                self._repo.salvar_erros(result.erros_classificados)

            self._cache.release_lock(lock_chave, tracker.run_id)
            logger.info(tracker.resumo_etapas())

        return sucesso

    def _ciclo(self, tracker: RunTracker, mes: int, ano: int, force_refresh: bool) -> bool:
        # ── ETAPA 1: Carregar vendedores (Omie → Supabase) ───────────────
        mapa_omie: Dict[str, Vendedor] = {}
        mapa_nome: Dict[str, Vendedor] = {}

        with tracker.etapa("carregar_vendedores") as et:
            # 1a. Busca direto da Omie — fonte autoritativa
            vendedores = self._omie.listar_vendedores()

            if vendedores:
                # 1b. Sincroniza com Supabase (merge sem sobrescrever meta/avatar)
                self._repo.upsert_vendedores(vendedores)
            else:
                # Omie inacessível — fallback para o que já está no Supabase
                logger.warning("[SYNC] Omie não retornou vendedores. Usando fallback do Supabase.")
                vendedores = self._repo.get_vendedores_ativos()

            et.registros_processados = len(vendedores)
            for v in vendedores:
                if v.codigo_omie:
                    mapa_omie[v.codigo_omie] = v
                mapa_nome[v.nome_planilha] = v
            tracker.result.status = StatusExecucao.EM_PROGRESSO

        if not mapa_omie:
            logger.error("[SYNC] Nenhum vendedor com código Omie encontrado (Omie + Supabase). Abortando.")
            return False

        # ── ETAPA 2: Buscar pedidos Omie ──────────────────────────────────
        with tracker.etapa("buscar_omie") as et:
            # Carrega mapa de clientes (cacheado — não penaliza tempo se já existe)
            mapa_clientes = self._omie.listar_clientes()

            # Pausa após rajada de requests de clientes para evitar HTTP 425
            # (Omie rate-limita quando atacado sem intervalo após sequência longa)
            time.sleep(3)

            pedidos = self._omie.listar_pedidos(
                mes=mes,
                ano=ano,
                mapa_vendedores_omie={v.codigo_omie: v.nome_planilha for v in vendedores if v.codigo_omie},
                mapa_clientes=mapa_clientes,
                force_refresh=force_refresh,
            )
            et.registros_processados = len(pedidos)
            tracker.result.total_pedidos_omie = len(pedidos)

        if not pedidos:
            logger.warning(f"[SYNC] Nenhum pedido encontrado para {mes:02d}/{ano}.")
            tracker.finalizar(StatusExecucao.CONCLUIDA)
            return True

        # ── ETAPA 3: Carregar hashes existentes (delta base) ──────────────
        with tracker.etapa("carregar_hashes") as et:
            hashes_supabase = self._repo.get_hashes_periodo(str(mes), ano)
            # Complementa com cache local (offline resilience)
            hashes_local = self._cache.get_hashes_periodo(mes, ano)
            # Supabase é fonte autoritativa — local só entra onde Supabase não tem
            hashes = {**hashes_local, **hashes_supabase}
            et.registros_processados = len(hashes)

        # ── ETAPA 4: Processar pedidos ────────────────────────────────────
        with tracker.etapa("processar_dados") as et:
            vendas, erros, pvs_processados = self._processor.processar_pedidos(
                pedidos=pedidos,
                mes=mes,
                ano=ano,
                run_id=tracker.run_id,
                mapa_vendedores_omie=mapa_omie,
                mapa_por_nome=mapa_nome,
                hashes_existentes=hashes,
            )
            et.registros_processados = len(pvs_processados)

            for erro in erros:
                tracker.registrar_erro(erro)

            # Contadores para o result
            tracker.result.novos       = sum(1 for v in vendas if v.tipo_registro == TipoRegistro.NOVO)
            tracker.result.atualizados = sum(1 for v in vendas if v.tipo_registro == TipoRegistro.ATUALIZADO)
            tracker.result.cancelados  = sum(1 for v in vendas if v.status == StatusPedido.CANCELADO)
            # Descartados = pedidos válidos que não geraram venda
            # (PV inválido, valor zero, vendedor desconhecido) = totalProcessados - totalVendas
            tracker.result.descartados = len(pvs_processados) - len(vendas)

        # ── ETAPA 5: Calcular deletados ───────────────────────────────────
        # pvs_processados = todos os IDs válidos vindos da Omie neste ciclo
        # (inclui inalterados). Registro no banco ausente daqui → deletar.
        # ATENÇÃO: se o download foi parcial (alguma página falhou), não executa
        # a deleção — evita marcar como DELETADO pedidos que simplesmente não
        # foram baixados devido a falha de rede/rate-limit.
        if not self._omie._download_completo:
            logger.warning(
                f"[SYNC] Download Omie incompleto para {mes:02d}/{ano} — "
                "cálculo de deletados suspenso. Nenhum registro será excluído neste ciclo."
            )
            ids_deletar_final = []
        else:
            ids_deletar_final = self._processor.calcular_deletados(
                ids_processados=pvs_processados,
                hashes_existentes=hashes,
            )

        # ── ETAPA 6: Persistir no Supabase ────────────────────────────────
        with tracker.etapa("persistir_supabase") as et:
            if vendas:
                # Injeta run_id em todas as vendas
                for v in vendas:
                    v.run_id = tracker.run_id

                ok, fail = self._repo.upsert_vendas(vendas)
                et.registros_processados = ok
                if fail:
                    logger.warning(f"[SYNC] {fail} registros falharam no upsert")

            if ids_deletar_final:
                self._repo.marcar_deletados(ids_deletar_final)

        # ── ETAPA 7: Atualizar cache local ────────────────────────────────
        with tracker.etapa("atualizar_cache_local") as et:
            agora = datetime.utcnow().isoformat()
            to_upsert = [
                (v.id_unico_linha, v.hash_linha, v.vendedor_oficial,
                 tracker.run_id, agora)
                for v in vendas
            ]
            self._cache.update_batch(mes, ano, ids_deletar_final, to_upsert)
            et.registros_processados = len(to_upsert)

        # ── ETAPA 8: Checkpoint ───────────────────────────────────────────
        self._checkpoint.salvar(mes, ano, tracker.run_id, ultima_pagina=0)

        tracker.finalizar(StatusExecucao.CONCLUIDA)
        return True
