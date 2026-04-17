# src/infrastructure/logging_setup.py
"""
Logging estruturado com contexto de run_id injetável via contextvars.
Console colorido + arquivo rotativo.
"""
from __future__ import annotations

import logging
import logging.handlers
import sys
from contextvars import ContextVar

from src.config import settings

# ContextVar para injetar run_id no log sem passar explicitamente
_run_id_var: ContextVar[str] = ContextVar("run_id", default="-")


def set_run_id(run_id: str) -> None:
    _run_id_var.set(run_id)


def get_run_id() -> str:
    return _run_id_var.get()


# Cores ANSI para console
_COLORS = {
    "DEBUG": "\033[36m",     # Ciano
    "INFO": "\033[32m",      # Verde
    "WARNING": "\033[33m",   # Amarelo
    "ERROR": "\033[31m",     # Vermelho
    "CRITICAL": "\033[35m",  # Magenta
    "RESET": "\033[0m",
}


class RunIdFilter(logging.Filter):
    """Injeta run_id em cada LogRecord."""
    def filter(self, record: logging.LogRecord) -> bool:
        record.run_id = get_run_id()
        return True


class ColoredFormatter(logging.Formatter):
    FMT = "%(asctime)s | %(levelname)-8s | [%(run_id)s] | %(name)s:%(lineno)d | %(message)s"
    DATE = "%Y-%m-%d %H:%M:%S"

    def format(self, record: logging.LogRecord) -> str:
        color = _COLORS.get(record.levelname, "")
        reset = _COLORS["RESET"]
        formatter = logging.Formatter(f"{color}{self.FMT}{reset}", datefmt=self.DATE)
        return formatter.format(record)


class PlainFormatter(logging.Formatter):
    FMT = "%(asctime)s | %(levelname)-8s | [%(run_id)s] | %(name)s:%(lineno)d | %(message)s"
    DATE = "%Y-%m-%d %H:%M:%S"

    def __init__(self):
        super().__init__(fmt=self.FMT, datefmt=self.DATE)


def setup_logging() -> None:
    """
    Configura logging global. Chamar uma vez no início do programa.
    """
    root = logging.getLogger()
    root.setLevel(getattr(logging, settings.LOG_LEVEL, logging.INFO))

    # Evita handlers duplicados em chamadas repetidas (ex: testes)
    if root.handlers:
        root.handlers.clear()

    run_id_filter = RunIdFilter()

    # Console
    console = logging.StreamHandler(sys.stdout)
    console.setLevel(logging.DEBUG)
    console.setFormatter(ColoredFormatter())
    console.addFilter(run_id_filter)

    # Arquivo rotativo
    file_handler = logging.handlers.RotatingFileHandler(
        "logs/sentinel.log",
        maxBytes=20 * 1024 * 1024,  # 20 MB
        backupCount=10,
        encoding="utf-8",
    )
    file_handler.setLevel(logging.INFO)
    file_handler.setFormatter(PlainFormatter())
    file_handler.addFilter(run_id_filter)

    root.addHandler(console)
    root.addHandler(file_handler)

    # Silencia loggers barulhentos de bibliotecas
    logging.getLogger("urllib3").setLevel(logging.WARNING)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("postgrest").setLevel(logging.WARNING)
