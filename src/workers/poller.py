# src/workers/poller.py
"""
Worker de polling — executa o SyncService no intervalo configurado.
Features:
- Intervalo configurável via POLL_INTERVAL_MINUTES
- Primeira execução imediata no startup
- Graceful shutdown via SIGTERM/SIGINT
- Mês/ano configurável ou automático (mês atual)
- Suporte a múltiplos períodos (ex: mês atual + mês anterior)
"""
from __future__ import annotations

import logging
import signal
import time
from calendar import monthrange
from datetime import datetime
from typing import Optional

import schedule

from src.application.sync_service import SyncService
from src.config import settings

logger = logging.getLogger(__name__)


class SyncWorker:
    """
    Wrapper de scheduling em torno do SyncService.
    """

    def __init__(self, sync_service: SyncService):
        self._sync = sync_service
        self._running = False
        self._force_refresh_on_start = True

    def _periodos_alvo(self) -> list[tuple[int, int]]:
        """
        Retorna a lista de (mes, ano) a processar conforme configuração:
            POLL_TARGET_MONTH vazio / None → [(mes_atual, ano_atual)]
            POLL_TARGET_MONTH = 1-12      → [(mes, ano)]
            POLL_TARGET_MONTH = 0         → todos os meses de Jan até o mês atual do ano alvo
        """
        now = datetime.now()
        ano = settings.POLL_TARGET_YEAR or now.year
        mes_cfg = settings.POLL_TARGET_MONTH  # None | 0 | 1-12

        if mes_cfg == 0:
            # Todos os meses de janeiro até o mês atual (ou dezembro se ano passado)
            mes_limite = now.month if ano == now.year else 12
            return [(m, ano) for m in range(1, mes_limite + 1)]

        mes = mes_cfg or now.month
        return [(mes, ano)]

    def _executar_ciclo(self, force_refresh: bool = False) -> None:
        periodos = self._periodos_alvo()
        total = len(periodos)
        for i, (mes, ano) in enumerate(periodos, start=1):
            prefixo = f"[{i}/{total}] " if total > 1 else ""
            logger.info(f"[POLLER] {prefixo}Iniciando ciclo | período={mes:02d}/{ano} | force={force_refresh}")
            try:
                sucesso = self._sync.executar(mes, ano, force_refresh=force_refresh)
                status = "OK" if sucesso else "PULADO/FALHA"
                logger.info(f"[POLLER] {prefixo}Ciclo finalizado | status={status}")
            except Exception as exc:
                logger.error(f"[POLLER] Erro não tratado no ciclo {mes:02d}/{ano}: {exc}", exc_info=True)

    def _setup_signal_handlers(self) -> None:
        def _stop(signum, frame):
            logger.info(f"[POLLER] Sinal {signum} recebido. Encerrando...")
            self._running = False

        signal.signal(signal.SIGINT, _stop)
        signal.signal(signal.SIGTERM, _stop)

    def start(self) -> None:
        """
        Inicia o poller em loop bloqueante.
        Executa imediatamente e depois no intervalo definido.
        """
        self._running = True
        self._setup_signal_handlers()

        intervalo = settings.POLL_INTERVAL_MINUTES
        logger.info(f"[POLLER] Iniciando | intervalo={intervalo}min")

        # Execução imediata com force_refresh na primeira vez
        self._executar_ciclo(force_refresh=self._force_refresh_on_start)

        # Agenda execuções periódicas
        schedule.every(intervalo).minutes.do(self._executar_ciclo, force_refresh=False)

        while self._running:
            schedule.run_pending()
            time.sleep(10)

        logger.info("[POLLER] Worker encerrado.")

    def run_once(self, mes: Optional[int] = None, ano: Optional[int] = None, force: bool = True) -> bool:
        """
        Executa uma sincronização pontual (útil para --once na CLI).
        Se mes/ano forem passados explicitamente, usa eles.
        Caso contrário, respeita a configuração do .env (incluindo mes=0).
        """
        if mes is not None:
            # Chamada explícita da CLI (--mes / --ano)
            now = datetime.now()
            a = ano or settings.POLL_TARGET_YEAR or now.year
            logger.info(f"[POLLER] Execução única | {mes:02d}/{a}")
            return self._sync.executar(mes, a, force_refresh=force)

        # Sem argumento explícito → usa a lógica de periodos_alvo (inclui modo 0)
        periodos = self._periodos_alvo()
        sucesso_geral = True
        for m, a in periodos:
            logger.info(f"[POLLER] Execução única | {m:02d}/{a}")
            ok = self._sync.executar(m, a, force_refresh=force)
            sucesso_geral = sucesso_geral and ok
        return sucesso_geral
