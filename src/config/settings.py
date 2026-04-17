# src/config/settings.py
"""
Configurações centrais via pydantic-settings.
Valida tipos no boot — falha rápido se faltarem variáveis obrigatórias.
"""
from __future__ import annotations

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # ── Aplicação ────────────────────────────────────────────────────────────
    APP_NAME: str = "AcosVital Sentinel v2"
    APP_ENV: str = Field(default="production")  # production | staging | development
    LOG_LEVEL: str = Field(default="INFO")

    # ── Omie ─────────────────────────────────────────────────────────────────
    OMIE_APP_KEY: str
    OMIE_APP_SECRET: str
    OMIE_BASE_URL: str = "https://app.omie.com.br/api/v1/produtos/pedido/"
    OMIE_TIMEOUT: int = Field(default=30, ge=5, le=120)
    OMIE_MAX_RETRIES: int = Field(default=3, ge=1, le=10)
    OMIE_PAGE_SIZE: int = Field(default=100, ge=20, le=500)
    OMIE_RATE_LIMIT_SLEEP: float = Field(default=0.3, ge=0.0)

    # ── Supabase ─────────────────────────────────────────────────────────────
    SUPABASE_URL: str
    SUPABASE_KEY: str
    SUPABASE_SCHEMA: str = Field(default="vendas")   # ← ADICIONAR ESTA LINHA

    # ── Poller ───────────────────────────────────────────────────────────────
    POLL_INTERVAL_MINUTES: int = Field(default=15, ge=1, le=1440)
    POLL_TARGET_MONTH: int | None = Field(default=None)
    # None  → mês atual
    # 0     → todos os meses do ano (1 a mês atual)
    # 1-12  → mês específico
    POLL_TARGET_YEAR: int | None = Field(default=None)    # None = ano atual
    POLL_LOCK_TTL_SECONDS: int = Field(default=600, ge=60)

    @field_validator("POLL_TARGET_MONTH", "POLL_TARGET_YEAR", mode="before")
    @classmethod
    def _empty_str_para_none(cls, v: object) -> object:
        """String vazia no .env (ex: POLL_TARGET_MONTH=) vira None em vez de erro."""
        if isinstance(v, str) and v.strip() == "":
            return None
        return v

    # ── Cache local ──────────────────────────────────────────────────────────
    OMIE_CACHE_DIR: str = "data/omie_cache"
    OMIE_CACHE_TTL_SECONDS: int = Field(default=3600, ge=60)
    # Diretório do cache SQLite. Um arquivo .db por mês é criado automaticamente.
    # Ex: data/sentinel_cache/cache_2026_03.db, data/sentinel_cache/locks.db
    SQLITE_CACHE_DIR: str = "data/sentinel_cache"

    # ── Negócio ──────────────────────────────────────────────────────────────
    VALOR_TOLERANCE: float = Field(default=0.10, ge=0.0)
    BATCH_SIZE: int = Field(default=200, ge=10, le=500)

    # ── Blacklist ─────────────────────────────────────────────────────────────
    # Nomes separados por vírgula (case-insensitive, sem acento).
    # Vendas cujo vendedor OU cliente bater com a lista são descartadas silenciosamente.
    BLACKLIST_VENDEDORES: str = ""
    BLACKLIST_CLIENTES: str = ""
    # IDs de pedidos (PVs) separados por vírgula que devem ser ignorados.
    # Exemplo: "23180,23182,23183"
    BLACKLIST_PEDIDOS: str = ""

    @field_validator("APP_ENV")
    @classmethod
    def validate_env(cls, v: str) -> str:
        allowed = {"production", "staging", "development"}
        if v not in allowed:
            raise ValueError(f"APP_ENV deve ser um de {allowed}")
        return v

    @field_validator("LOG_LEVEL")
    @classmethod
    def validate_log_level(cls, v: str) -> str:
        allowed = {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}
        if v.upper() not in allowed:
            raise ValueError(f"LOG_LEVEL inválido: {v}")
        return v.upper()


# Instância global — importar de qualquer módulo com `from src.config import settings`
settings = Settings()
