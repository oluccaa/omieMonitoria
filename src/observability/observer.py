# src/observability/observer.py
"""
Observabilidade de execução com:
- run_id único por execução (UUID4)
- StepTimer: contextmanager para temporizr etapas
- Counters: novos, atualizados, cancelados, descartados, erros
- Relatório final estruturado
"""
from __future__ import annotations

import logging
import uuid
from contextlib import contextmanager
from datetime import datetime
from typing import Generator, List, Optional

from src.domain.models import (
    ErroClassificado, EtapaExecucao, SyncResult, StatusExecucao,
)
from src.infrastructure.logging_setup import set_run_id

logger = logging.getLogger(__name__)


class RunTracker:
    """
    Rastreia uma execução de ponta a ponta.
    Uso:
        tracker = RunTracker(mes=3, ano=2026)
        with tracker.etapa("buscar_omie") as et:
            ... # faz o trabalho
        tracker.result.novos += N
        tracker.finalizar(StatusExecucao.CONCLUIDA)
    """

    def __init__(self, mes: int, ano: int, run_id: Optional[str] = None):
        self.run_id = run_id or str(uuid.uuid4())
        self.mes = mes
        self.ano = ano
        self.result = SyncResult(
            run_id=self.run_id,
            mes=mes,
            ano=ano,
            inicio=datetime.utcnow(),
        )
        # Injeta run_id no contexto de logging
        set_run_id(self.run_id)
        logger.info(f"[RUN] Execução iniciada | run_id={self.run_id} | período={mes:02d}/{ano}")

    @contextmanager
    def etapa(self, nome: str) -> Generator[EtapaExecucao, None, None]:
        """
        Contextmanager que cronometra uma etapa e a adiciona ao result.
        Exemplo:
            with tracker.etapa("buscar_omie") as et:
                pedidos = omie_client.listar_pedidos(...)
                et.registros_processados = len(pedidos)
        """
        etapa = EtapaExecucao(
            run_id=self.run_id,
            nome=nome,
            inicio=datetime.utcnow(),
        )
        logger.info(f"[ETAPA] Início: {nome}")
        try:
            yield etapa
            etapa.status = StatusExecucao.CONCLUIDA
        except Exception as exc:
            etapa.status = StatusExecucao.FALHA
            etapa.detalhe = str(exc)
            logger.error(f"[ETAPA] Falha em '{nome}': {exc}")
            raise
        finally:
            etapa.fim = datetime.utcnow()
            self.result.etapas.append(etapa)
            logger.info(
                f"[ETAPA] Fim: {nome} | "
                f"status={etapa.status.value} | "
                f"duração={etapa.duracao_segundos:.2f}s | "
                f"registros={etapa.registros_processados}"
            )

    def registrar_erro(self, erro: ErroClassificado) -> None:
        self.result.erros_classificados.append(erro)
        self.result.erros += 1

    def finalizar(self, status: StatusExecucao) -> SyncResult:
        self.result.fim = datetime.utcnow()
        self.result.status = status
        duracao = self.result.duracao_total_segundos or 0

        logger.info(
            f"[RUN] Execução finalizada | run_id={self.run_id} | "
            f"status={status.value} | "
            f"duração={duracao:.1f}s | "
            f"novos={self.result.novos} | "
            f"atualizados={self.result.atualizados} | "
            f"cancelados={self.result.cancelados} | "
            f"descartados={self.result.descartados} | "
            f"erros={self.result.erros} | "
            f"taxa_sucesso={self.result.taxa_sucesso:.1%}"
        )
        return self.result

    def resumo_etapas(self) -> str:
        """Linha de resumo das etapas para log."""
        lines = []
        for et in self.result.etapas:
            dur = f"{et.duracao_segundos:.2f}s" if et.duracao_segundos else "?"
            lines.append(f"  {et.nome}: {et.status.value} ({dur}, {et.registros_processados} reg)")
        return "\n".join(lines)
