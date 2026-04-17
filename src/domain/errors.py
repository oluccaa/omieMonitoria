# src/domain/errors.py
"""
Taxonomia de erros do sistema.
Três categorias principais:
  - INTEGRACAO: falhas externas (Omie, Supabase) — geralmente recuperáveis
  - NEGOCIO: dados inválidos, regras violadas — requerem atenção humana
  - INFRAESTRUTURA: banco local, sistema de arquivos — bloqueantes
"""
from __future__ import annotations

from enum import Enum
from typing import Optional

from .models import ErroClassificado


class ErrorCategory(str, Enum):
    INTEGRACAO = "INTEGRACAO"
    NEGOCIO = "NEGOCIO"
    INFRAESTRUTURA = "INFRAESTRUTURA"
    DESCONHECIDO = "DESCONHECIDO"


class ErrorSubcategory:
    # Integração
    OMIE_TIMEOUT = "OMIE_TIMEOUT"
    OMIE_RATE_LIMIT = "OMIE_RATE_LIMIT"
    OMIE_AUTH_FALHOU = "OMIE_AUTH_FALHOU"
    OMIE_RESPOSTA_INVALIDA = "OMIE_RESPOSTA_INVALIDA"
    SUPABASE_UPSERT_FALHOU = "SUPABASE_UPSERT_FALHOU"
    SUPABASE_CONEXAO = "SUPABASE_CONEXAO"

    # Negócio
    VENDEDOR_NAO_ENCONTRADO = "VENDEDOR_NAO_ENCONTRADO"
    VALOR_DIVERGENTE = "VALOR_DIVERGENTE"
    PEDIDO_CANCELADO = "PEDIDO_CANCELADO"
    PV_INVALIDO = "PV_INVALIDO"
    MES_INVALIDO = "MES_INVALIDO"
    DADOS_INSUFICIENTES = "DADOS_INSUFICIENTES"

    # Infraestrutura
    SQLITE_ERRO = "SQLITE_ERRO"
    CACHE_CORROMPIDO = "CACHE_CORROMPIDO"
    LOCK_TIMEOUT = "LOCK_TIMEOUT"


class ErrorClassifier:
    """
    Classifica exceções em categorias estruturadas com contexto suficiente
    para diagnóstico, relatório e decisão de reprocessamento.
    """

    @staticmethod
    def classify(
        exc: Exception,
        run_id: str,
        pv: Optional[str] = None,
        vendedor: Optional[str] = None,
        contexto: Optional[dict] = None,
    ) -> ErroClassificado:
        msg = str(exc)
        ctx = contexto or {}

        # ── Integração: Omie ──────────────────────────────────────────────
        if "timeout" in msg.lower() or "timed out" in msg.lower():
            return ErroClassificado(
                run_id=run_id,
                categoria=ErrorCategory.INTEGRACAO,
                subcategoria=ErrorSubcategory.OMIE_TIMEOUT,
                mensagem=f"Timeout na requisição: {msg}",
                contexto=ctx, pv=pv, vendedor=vendedor,
                recuperavel=True,
            )

        if "429" in msg or "rate limit" in msg.lower():
            return ErroClassificado(
                run_id=run_id,
                categoria=ErrorCategory.INTEGRACAO,
                subcategoria=ErrorSubcategory.OMIE_RATE_LIMIT,
                mensagem=f"Rate limit atingido: {msg}",
                contexto=ctx, pv=pv, vendedor=vendedor,
                recuperavel=True,
            )

        if "401" in msg or "403" in msg or "auth" in msg.lower():
            return ErroClassificado(
                run_id=run_id,
                categoria=ErrorCategory.INTEGRACAO,
                subcategoria=ErrorSubcategory.OMIE_AUTH_FALHOU,
                mensagem=f"Falha de autenticação: {msg}",
                contexto=ctx, pv=pv, vendedor=vendedor,
                recuperavel=False,
            )

        if "upsert" in msg.lower() or "21000" in msg or "supabase" in msg.lower():
            return ErroClassificado(
                run_id=run_id,
                categoria=ErrorCategory.INTEGRACAO,
                subcategoria=ErrorSubcategory.SUPABASE_UPSERT_FALHOU,
                mensagem=f"Falha no upsert Supabase: {msg}",
                contexto=ctx, pv=pv, vendedor=vendedor,
                recuperavel=True,
            )

        # ── Infraestrutura ────────────────────────────────────────────────
        if "sqlite" in msg.lower() or "database" in msg.lower():
            return ErroClassificado(
                run_id=run_id,
                categoria=ErrorCategory.INFRAESTRUTURA,
                subcategoria=ErrorSubcategory.SQLITE_ERRO,
                mensagem=f"Erro SQLite: {msg}",
                contexto=ctx, pv=pv, vendedor=vendedor,
                recuperavel=False,
            )

        # ── Fallback ──────────────────────────────────────────────────────
        return ErroClassificado(
            run_id=run_id,
            categoria=ErrorCategory.DESCONHECIDO,
            subcategoria="ERRO_INESPERADO",
            mensagem=msg,
            contexto={**ctx, "exc_type": type(exc).__name__},
            pv=pv, vendedor=vendedor,
            recuperavel=False,
        )

    @staticmethod
    def negocio(
        run_id: str,
        subcategoria: str,
        mensagem: str,
        pv: Optional[str] = None,
        vendedor: Optional[str] = None,
        contexto: Optional[dict] = None,
        recuperavel: bool = False,
    ) -> ErroClassificado:
        """Atalho para erros de negócio (não são exceções Python)."""
        return ErroClassificado(
            run_id=run_id,
            categoria=ErrorCategory.NEGOCIO,
            subcategoria=subcategoria,
            mensagem=mensagem,
            contexto=contexto or {},
            pv=pv,
            vendedor=vendedor,
            recuperavel=recuperavel,
        )
