#!/usr/bin/env python3
# main.py
"""
Entry point do AcosVital Sentinel v2.
Modos de execução:
    python main.py              → poller contínuo
    python main.py --once       → execução única e sai
    python main.py --mes 3 --ano 2026   → período específico
    python main.py --force      → força re-download da Omie
"""
from __future__ import annotations

import argparse
import logging
import os
import sys

# Garante que a raiz do projeto está no PYTHONPATH
sys.path.insert(0, os.path.dirname(__file__))

# Logging deve ser configurado ANTES de qualquer import do src
from src.infrastructure.logging_setup import setup_logging

setup_logging()
logger = logging.getLogger(__name__)


def _build_services():
    """Instancia e conecta todos os serviços (injeção de dependência manual)."""
    from src.infrastructure.omie.client import OmieClient
    from src.infrastructure.supabase.repository import SupabaseRepository
    from src.infrastructure.sqlite.cache import LocalCache
    from src.application.checkpoint import CheckpointService
    from src.application.data_processor import DataProcessor
    from src.application.sync_service import SyncService
    from src.workers.poller import SyncWorker
    from src.config import settings

    omie_client = OmieClient()
    supabase_repo = SupabaseRepository()
    local_cache = LocalCache(cache_dir=settings.SQLITE_CACHE_DIR)
    checkpoint_svc = CheckpointService(supabase_repo)
    data_processor = DataProcessor(tolerancia_valor=settings.VALOR_TOLERANCE)

    sync_service = SyncService(
        omie_client=omie_client,
        supabase_repo=supabase_repo,
        local_cache=local_cache,
        checkpoint_svc=checkpoint_svc,
        data_processor=data_processor,
    )

    worker = SyncWorker(sync_service)
    return worker


def main() -> int:
    parser = argparse.ArgumentParser(description="AcosVital Sentinel v2 - Sync Worker")
    parser.add_argument("--once", action="store_true", help="Executa uma vez e sai")
    parser.add_argument("--mes", type=int, help="Mês alvo (1-12)")
    parser.add_argument("--ano", type=int, help="Ano alvo (ex: 2026)")
    parser.add_argument("--force", action="store_true", help="Força re-download da Omie")
    parser.add_argument("--boot", action="store_true", help="Aguarda 30s antes de iniciar (boot delay)")
    args = parser.parse_args()

    if args.boot:
        import time
        logger.info("[BOOT] Aguardando estabilização do sistema (30s)...")
        time.sleep(30)

    from src.config import settings
    logger.info(f"[MAIN] {settings.APP_NAME} | env={settings.APP_ENV}")

    try:
        worker = _build_services()
    except Exception as exc:
        logger.critical(f"[MAIN] Falha na inicialização dos serviços: {exc}", exc_info=True)
        return 1

    if args.once:
        sucesso = worker.run_once(mes=args.mes, ano=args.ano, force=args.force)
        return 0 if sucesso else 1

    # Modo contínuo
    worker.start()
    return 0


if __name__ == "__main__":
    sys.exit(main())



