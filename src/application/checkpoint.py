# src/application/checkpoint.py
"""
Gerenciamento de checkpoint persistido no Supabase.
Permite que o poller retome de onde parou em caso de falha.
"""
from __future__ import annotations

import logging
from typing import Optional

from src.infrastructure.supabase.repository import SupabaseRepository

logger = logging.getLogger(__name__)


class CheckpointService:
    """
    Persiste e recupera o ponto de retomada de uma sincronização.
    Chave de checkpoint: "{ano}_{mes:02d}"
    """

    def __init__(self, repo: SupabaseRepository):
        self._repo = repo

    def salvar(self, mes: int, ano: int, run_id: str, ultima_pagina: int = 0) -> None:
        """
        Persiste o checkpoint do sync atual.
        Chamado ao final de cada página processada com sucesso.
        """
        self._repo.salvar_checkpoint(mes, ano, run_id, ultima_pagina)
        logger.debug(f"[CHECKPOINT] Salvo: {mes:02d}/{ano} | página={ultima_pagina} | run={run_id}")

    def ler(self, mes: int, ano: int) -> Optional[dict]:
        """
        Recupera o último checkpoint para o período.
        Retorna None se não existir.
        """
        cp = self._repo.get_checkpoint(mes, ano)
        if cp:
            logger.info(
                f"[CHECKPOINT] Encontrado: {mes:02d}/{ano} | "
                f"run_id={cp.get('ultimo_run_id')} | "
                f"página={cp.get('ultima_pagina')}"
            )
        return cp

    def limpar(self, mes: int, ano: int) -> None:
        """Remove checkpoint — forçar reprocessamento completo."""
        self._repo.salvar_checkpoint(mes, ano, run_id="LIMPO", pagina=0)
        logger.info(f"[CHECKPOINT] Limpo para {mes:02d}/{ano}")
