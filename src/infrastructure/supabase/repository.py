# src/infrastructure/supabase/repository.py
"""
Repositório Supabase — única camada que fala com o banco em nuvem.
Sem lógica de negócio aqui. Só persistência.
"""
from __future__ import annotations

import logging
import time
from typing import Any, Dict, List, Optional

from supabase import create_client, Client, ClientOptions

from src.config import settings
from src.domain.models import (
    ErroClassificado, EtapaExecucao, SyncResult, StatusExecucao, Venda, Vendedor,
)

logger = logging.getLogger(__name__)


class SupabaseRepository:
    # Nomes de tabela centralizados — fácil de alterar
    T_VENDAS = "vendas"
    T_VENDEDORES = "vendedores"
    T_EXECUCOES = "sync_execucoes"
    T_ETAPAS = "sync_etapas"
    T_ERROS = "sync_erros"
    T_CHECKPOINTS = "sync_checkpoints"
    T_LOGS_IMPORTACAO = "logs_importacao"

    def __init__(self):
        if not settings.SUPABASE_URL or not settings.SUPABASE_KEY:
            raise ValueError("SUPABASE_URL e SUPABASE_KEY são obrigatórios")
        try:
            self.client: Client = create_client(
                settings.SUPABASE_URL,
                settings.SUPABASE_KEY,
                options=ClientOptions(schema=settings.SUPABASE_SCHEMA),
            )

            self.client.postgrest.schema(settings.SUPABASE_SCHEMA)
            # DEBUG TEMPORÁRIO — remover depois
            print(">>> schema no postgrest:", self.client.postgrest.schema)
            print(">>> schema no options:", self.client.options.schema)
        except Exception as exc:
            logger.critical(f"[SUPABASE] Falha ao inicializar: {exc}")
            raise

    # ── Vendedores ─────────────────────────────────────────────────────────────

    def get_vendedores_ativos(self) -> List[Vendedor]:
        """
        Fallback: retorna vendedores ativos do Supabase.
        Usado apenas quando a Omie está inacessível.
        """
        try:
            res = (
                self.client.table(self.T_VENDEDORES)
                .select("id, codigo_omie, nome_omie, nome_exibicao, nome_planilha, "
                        "email, comissao_percentual, avatar_url, "
                        "data_admissao, data_desligamento, ativo")
                .eq("ativo", True)
                .execute()
            )
            vendedores = []
            for row in res.data:
                vendedores.append(Vendedor(
                    id=row["id"],
                    codigo_omie=str(row.get("codigo_omie", "")).strip(),
                    nome_omie=str(row.get("nome_omie", "")).strip(),
                    nome_exibicao=str(row.get("nome_exibicao", "")).strip(),
                    nome_planilha=str(row.get("nome_planilha", "")).strip(),
                    email=row.get("email"),
                    comissao_percentual=float(row.get("comissao_percentual") or 0.0),
                    avatar_url=row.get("avatar_url"),
                    data_admissao=row.get("data_admissao"),
                    data_desligamento=row.get("data_desligamento"),
                    ativo=bool(row.get("ativo", True)),
                ))
            logger.info(f"[SUPABASE] {len(vendedores)} vendedores ativos carregados (fallback)")
            return vendedores
        except Exception as exc:
            logger.error(f"[SUPABASE] Falha ao carregar vendedores: {exc}")
            return []

    def upsert_vendedores(self, vendedores: List[Vendedor]) -> int:
        """
        Sincroniza vendedores da Omie com o Supabase.

        Estratégia: INSERT-ONLY para vendedores já existentes.
          - Se o codigo_omie JÁ existe no banco → não toca (preserva todos os dados manuais)
          - Se o codigo_omie é NOVO → insere com os dados da Omie
          - Inativos novos (nunca vistos) → inseridos já com data_desligamento = hoje

        Dados manuais preservados integralmente:
          data_admissao, data_desligamento, nome_exibicao, avatar_url, email, etc.

        Retorna quantidade de registros inseridos.
        """
        if not vendedores:
            return 0

        from datetime import date
        hoje = date.today().isoformat()

        # Busca todos os codigos_omie já existentes no banco
        try:
            res = (
                self.client.table(self.T_VENDEDORES)
                .select("codigo_omie")
                .execute()
            )
            codigos_existentes = {row["codigo_omie"] for row in res.data}
        except Exception as exc:
            logger.warning(f"[SUPABASE] Não foi possível checar existentes: {exc}. Abortando sync de vendedores.")
            return 0

        novos = []
        ignorados = 0

        for v in vendedores:
            if v.codigo_omie in codigos_existentes:
                ignorados += 1
                continue  # já existe → não sobrescreve nada

            # Novo vendedor — insere pela primeira vez
            novos.append({
                "codigo_omie":          v.codigo_omie,
                "nome_omie":            v.nome_omie,
                "nome_exibicao":        v.nome_exibicao,
                "nome_planilha":        v.nome_planilha,
                "email":                v.email,
                "comissao_percentual":  v.comissao_percentual,
                "data_admissao":        hoje,
                # Inativo na Omie já na primeira vez → entra desligado
                "data_desligamento":    hoje if not v.ativo else None,
            })

        if ignorados:
            logger.info(f"[SUPABASE] {ignorados} vendedores já existentes — mantidos sem alteração")

        if not novos:
            return 0

        ok = 0
        try:
            self.client.table(self.T_VENDEDORES).insert(novos).execute()
            ok = len(novos)
            logger.info(f"[SUPABASE] {ok} novos vendedores inseridos")
        except Exception as exc:
            logger.error(f"[SUPABASE] Falha ao inserir novos vendedores: {exc}")

        return ok

    # ── Vendas ─────────────────────────────────────────────────────────────────

    def upsert_vendas(self, vendas: List[Venda]) -> tuple[int, int]:
        """
        Upsert em lotes. Retorna (sucessos, falhas).
        Deduplication intra-lote por id_unico_linha.
        """
        if not vendas:
            return 0, 0

        batch_size = settings.BATCH_SIZE
        total_ok = 0
        total_fail = 0

        # Deduplica por id_unico_linha antes de enviar
        seen: dict[str, Venda] = {}
        for v in vendas:
            seen[v.id_unico_linha] = v  # Última ocorrência vence

        registros = [v.to_dict() for v in seen.values()]

        for i in range(0, len(registros), batch_size):
            lote = registros[i : i + batch_size]
            try:
                self.client.table(self.T_VENDAS).upsert(
                    lote, on_conflict="id_unico_linha"
                ).execute()
                total_ok += len(lote)
                logger.debug(f"[SUPABASE] Lote {i//batch_size + 1}: {len(lote)} vendas")
                time.sleep(0.3)  # rate-limit gentil
            except Exception as exc:
                logger.error(f"[SUPABASE] Falha no lote {i//batch_size + 1}: {exc}")
                total_fail += len(lote)

        return total_ok, total_fail

    def get_hashes_periodo(self, mes: str, ano: int) -> Dict[str, str]:
        """
        Retorna {id_unico_linha: hash} para o período — base do delta check.
        Exclui linhas DELETADO: se um registro deletado reaparecer na Omie, ele
        deve ser re-upsertado como NOVO (não tratado como inalterado).
        """
        try:
            res = (
                self.client.table(self.T_VENDAS)
                .select("id_unico_linha, _hash")
                .eq("mes_referencia", mes)
                .eq("ano_referencia", ano)
                .neq("status", "DELETADO")
                .execute()
            )
            return {row["id_unico_linha"]: row.get("_hash", "") for row in res.data}
        except Exception as exc:
            logger.error(f"[SUPABASE] Falha ao carregar hashes: {exc}")
            return {}

    def marcar_deletados(self, ids: List[str]) -> None:
        """Exclusão lógica — marca status=DELETADO sem apagar o registro."""
        if not ids:
            return
        try:
            self.client.table(self.T_VENDAS).update(
                {"status": "DELETADO", "tipo_registro": "EXCLUSAO_LOGICA"}
            ).in_("id_unico_linha", ids).execute()
            logger.debug(f"[SUPABASE] {len(ids)} registros marcados como DELETADO")
        except Exception as exc:
            logger.error(f"[SUPABASE] Falha ao marcar deletados: {exc}")

    # ── Execuções (Observabilidade) ────────────────────────────────────────────

    def iniciar_execucao(self, result: SyncResult) -> Optional[str]:
        """Cria registro de execução e retorna o ID gerado."""
        try:
            res = self.client.table(self.T_EXECUCOES).insert({
                "run_id": result.run_id,
                "mes_referencia": result.mes,
                "ano_referencia": result.ano,
                "status": StatusExecucao.INICIADA.value,
                "inicio": result.inicio.isoformat(),
            }).execute()
            return res.data[0]["id"] if res.data else None
        except Exception as exc:
            logger.error(f"[SUPABASE] Falha ao iniciar execução: {exc}")
            return None

    def finalizar_execucao(self, result: SyncResult) -> None:
        """Atualiza execução com métricas finais."""
        try:
            self.client.table(self.T_EXECUCOES).update({
                "status": result.status.value,
                "fim": result.fim.isoformat() if result.fim else None,
                "duracao_segundos": result.duracao_total_segundos,
                "total_pedidos_omie": result.total_pedidos_omie,
                "novos": result.novos,
                "atualizados": result.atualizados,
                "cancelados": result.cancelados,
                "descartados": result.descartados,
                "erros": result.erros,
                "taxa_sucesso": result.taxa_sucesso,
            }).eq("run_id", result.run_id).execute()
        except Exception as exc:
            logger.error(f"[SUPABASE] Falha ao finalizar execução: {exc}")

    def salvar_etapa(self, etapa: EtapaExecucao) -> None:
        try:
            self.client.table(self.T_ETAPAS).insert({
                "run_id": etapa.run_id,
                "nome": etapa.nome,
                "inicio": etapa.inicio.isoformat(),
                "fim": etapa.fim.isoformat() if etapa.fim else None,
                "duracao_segundos": etapa.duracao_segundos,
                "status": etapa.status.value,
                "detalhe": etapa.detalhe,
                "registros_processados": etapa.registros_processados,
            }).execute()
        except Exception as exc:
            logger.error(f"[SUPABASE] Falha ao salvar etapa '{etapa.nome}': {exc}")

    def salvar_erros(self, erros: List[ErroClassificado]) -> None:
        if not erros:
            return
        try:
            registros = [e.to_dict() for e in erros]
            self.client.table(self.T_ERROS).insert(registros).execute()
        except Exception as exc:
            logger.error(f"[SUPABASE] Falha ao salvar erros: {exc}")

    # ── Checkpoints ────────────────────────────────────────────────────────────

    def salvar_checkpoint(self, mes: int, ano: int, run_id: str, pagina: int) -> None:
        """Upsert do checkpoint — permite retomar de onde parou."""
        try:
            self.client.table(self.T_CHECKPOINTS).upsert({
                "chave": f"{ano}_{mes:02d}",
                "mes": mes,
                "ano": ano,
                "ultimo_run_id": run_id,
                "ultima_pagina": pagina,
                "atualizado_em": time.strftime("%Y-%m-%dT%H:%M:%S"),
            }, on_conflict="chave").execute()
        except Exception as exc:
            logger.error(f"[SUPABASE] Falha ao salvar checkpoint: {exc}")

    def get_checkpoint(self, mes: int, ano: int) -> Optional[Dict[str, Any]]:
        try:
            res = (
                self.client.table(self.T_CHECKPOINTS)
                .select("*")
                .eq("chave", f"{ano}_{mes:02d}")
                .limit(1)
                .execute()
            )
            return res.data[0] if res.data else None
        except Exception as exc:
            logger.error(f"[SUPABASE] Falha ao ler checkpoint: {exc}")
            return None
