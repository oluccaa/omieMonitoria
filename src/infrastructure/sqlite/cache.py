# src/infrastructure/sqlite/cache.py
"""
Cache local — um banco SQLite por mês.

Estrutura de arquivos:
    {SQLITE_CACHE_DIR}/
        locks.db              ← execution_locks (compartilhado entre períodos)
        cache_2026_01.db      ← hashes de Janeiro/2026
        cache_2026_02.db      ← hashes de Fevereiro/2026
        ...

Vantagens vs banco único:
    · Apagar um mês = apagar um arquivo (sem DELETE por período)
    · Sem coluna mes_ref/ano_ref — o arquivo já é o escopo
    · Zero risco de apagar dados de outro mês por acidente
    · Cada DB é menor e mais rápido
"""
from __future__ import annotations

import logging
import os
import re
import sqlite3
from contextlib import contextmanager
from typing import Dict, Generator, List, Optional, Tuple

from src.config import settings

logger = logging.getLogger(__name__)


class LocalCache:

    def __init__(self, cache_dir: Optional[str] = None):
        self.cache_dir = cache_dir or settings.SQLITE_CACHE_DIR
        os.makedirs(self.cache_dir, exist_ok=True)
        self._init_locks_db()

    # ── Caminhos ───────────────────────────────────────────────────────────────

    def db_path(self, mes: int, ano: int) -> str:
        """Caminho do arquivo de cache para o período."""
        return os.path.join(self.cache_dir, f"cache_{ano}_{mes:02d}.db")

    def locks_path(self) -> str:
        """Arquivo compartilhado de execution_locks."""
        return os.path.join(self.cache_dir, "locks.db")

    # ── Conexão ────────────────────────────────────────────────────────────────

    @contextmanager
    def _conn(self, path: str) -> Generator[sqlite3.Connection, None, None]:
        conn = sqlite3.connect(path, check_same_thread=False)
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    # ── Inicialização dos bancos ────────────────────────────────────────────────

    def _init_period_db(self, mes: int, ano: int) -> None:
        """Cria a tabela de hashes no banco do período (idempotente)."""
        with self._conn(self.db_path(mes, ano)) as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS linhas_processadas (
                    id_linha    TEXT PRIMARY KEY,
                    hash_linha  TEXT NOT NULL,
                    vendedor    TEXT NOT NULL,
                    run_id      TEXT,
                    data_envio  TEXT NOT NULL
                )
            """)
            conn.execute("""
                CREATE INDEX IF NOT EXISTS idx_vendedor
                ON linhas_processadas (vendedor)
            """)

    def _init_locks_db(self) -> None:
        """Cria a tabela de locks no banco compartilhado (idempotente)."""
        with self._conn(self.locks_path()) as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS execution_locks (
                    chave        TEXT PRIMARY KEY,
                    run_id       TEXT NOT NULL,
                    iniciado_em  TEXT NOT NULL,
                    ttl_segundos INTEGER NOT NULL DEFAULT 600
                )
            """)

    # ── Hashes / Delta ─────────────────────────────────────────────────────────

    def get_hashes_periodo(self, mes: int, ano: int) -> Dict[str, str]:
        """
        Retorna {id_linha: hash} para o período.
        Se o arquivo do período não existe, retorna {} sem erro.
        """
        path = self.db_path(mes, ano)
        if not os.path.exists(path):
            return {}
        self._init_period_db(mes, ano)
        with self._conn(path) as conn:
            rows = conn.execute(
                "SELECT id_linha, hash_linha FROM linhas_processadas"
            ).fetchall()
        return {row[0]: row[1] for row in rows}

    def update_batch(
        self,
        mes: int,
        ano: int,
        to_delete: List[str],
        to_upsert: List[Tuple[str, str, str, str, str]],
    ) -> None:
        """
        Atualização atômica do banco do período: deletes + upserts.
        to_upsert: [(id_linha, hash_linha, vendedor, run_id, data_envio)]
        """
        self._init_period_db(mes, ano)
        with self._conn(self.db_path(mes, ano)) as conn:
            if to_delete:
                conn.executemany(
                    "DELETE FROM linhas_processadas WHERE id_linha = ?",
                    [(d,) for d in to_delete],
                )
            if to_upsert:
                conn.executemany(
                    """
                    INSERT OR REPLACE INTO linhas_processadas
                        (id_linha, hash_linha, vendedor, run_id, data_envio)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    to_upsert,
                )

    def clear_periodo(self, mes: int, ano: int) -> int:
        """
        Remove o arquivo de cache do período inteiro.
        Retorna a quantidade de registros que existiam antes da remoção.
        Muito mais rápido e seguro que DELETE por período.
        """
        path = self.db_path(mes, ano)
        if not os.path.exists(path):
            return 0
        with self._conn(path) as conn:
            count = conn.execute(
                "SELECT COUNT(*) FROM linhas_processadas"
            ).fetchone()[0]
        os.remove(path)
        logger.info(f"[CACHE] Arquivo {os.path.basename(path)} removido ({count} registros)")
        return count

    def listar_periodos(self) -> List[Tuple[int, int]]:
        """
        Retorna lista de (mes, ano) com base nos arquivos cache_YYYY_MM.db
        existentes no diretório, em ordem decrescente.
        """
        periodos = []
        padrao = re.compile(r"^cache_(\d{4})_(\d{2})\.db$")
        for nome in os.listdir(self.cache_dir):
            m = padrao.match(nome)
            if m:
                ano, mes = int(m.group(1)), int(m.group(2))
                periodos.append((mes, ano))
        periodos.sort(key=lambda x: (x[1], x[0]), reverse=True)
        return periodos

    # ── Execution Locks ────────────────────────────────────────────────────────

    def acquire_lock(self, chave: str, run_id: str, ttl: int = 600) -> bool:
        """
        Tenta adquirir lock exclusivo. Retorna True se conseguiu.
        Locks expirados (TTL ultrapassado) são substituídos automaticamente.
        """
        from datetime import datetime
        agora = datetime.now().isoformat(timespec="seconds")
        try:
            with self._conn(self.locks_path()) as conn:
                row = conn.execute(
                    "SELECT run_id, iniciado_em, ttl_segundos FROM execution_locks WHERE chave = ?",
                    (chave,),
                ).fetchone()

                if row:
                    existing_run_id, iniciado_em_str, ttl_existente = row
                    iniciado_em = datetime.fromisoformat(iniciado_em_str)
                    idade = (datetime.now() - iniciado_em).total_seconds()
                    if idade < ttl_existente:
                        logger.warning(
                            f"[LOCK] Lock ativo para '{chave}' "
                            f"(run={existing_run_id}, {idade:.0f}s atrás)"
                        )
                        return False

                conn.execute(
                    """
                    INSERT OR REPLACE INTO execution_locks
                        (chave, run_id, iniciado_em, ttl_segundos)
                    VALUES (?, ?, ?, ?)
                    """,
                    (chave, run_id, agora, ttl),
                )
                return True
        except Exception as exc:
            logger.error(f"[LOCK] Erro ao adquirir lock: {exc}")
            return False

    def release_lock(self, chave: str, run_id: str) -> None:
        """Libera o lock apenas se pertencer ao run_id atual."""
        try:
            with self._conn(self.locks_path()) as conn:
                conn.execute(
                    "DELETE FROM execution_locks WHERE chave = ? AND run_id = ?",
                    (chave, run_id),
                )
        except Exception as exc:
            logger.error(f"[LOCK] Erro ao liberar lock: {exc}")
