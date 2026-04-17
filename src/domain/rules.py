# src/domain/rules.py
"""
Motor de regras de negócio puras.
Recebe um Pedido (Omie) e um mapa de Vendedores, retorna uma Venda processada.
Sem side-effects — testável de forma unitária sem mocks.
"""
from __future__ import annotations

from typing import Dict, Optional

from .errors import ErrorClassifier, ErrorSubcategory
from .models import (
    ErroClassificado, Pedido, StatusAuditoria, StatusPedido,
    TipoRegistroVendedor, Venda, Vendedor,
)
from .sanitizer import DataSanitizer

sanitizer = DataSanitizer()


class BusinessRulesEngine:
    """
    Aplica regras de negócio sobre um Pedido da Omie e produz uma Venda.
    Regras:
      1. Pedido cancelado → status=CANCELADO, auditoria=REPROVADO
      2. Valor zero → descartado (retorna None + ErroClassificado)
      3. PV inválido → descartado
      4. Vendedor não mapeado → descartado
      5. Vendedor redirecionado → tipo_registro_vendedor=RECUPERADO
    Nota: blacklist de vendedores é aplicada ANTES desta engine, em DataProcessor.
    """

    def __init__(self, tolerancia_valor: float = 0.10):
        self.tolerancia_valor = tolerancia_valor

    def processar(
        self,
        pedido: Pedido,
        mes: int,
        ano: int,
        run_id: str,
        mapa_vendedores: Dict[str, Vendedor],       # codigo_omie → Vendedor
        mapa_por_nome: Dict[str, Vendedor],          # nome_normalizado → Vendedor
    ) -> tuple[Optional[Venda], Optional[ErroClassificado]]:
        """
        Retorna (Venda, None) em caso de sucesso.
        Retorna (None, ErroClassificado) se o pedido deve ser descartado.
        Retorna (Venda, ErroClassificado) se processado com divergência registrável.
        """
        # ── Valida PV ────────────────────────────────────────────────────
        pv = sanitizer.clean_pv(pedido.numero_pedido)
        if not pv:
            erro = ErrorClassifier.negocio(
                run_id=run_id,
                subcategoria=ErrorSubcategory.PV_INVALIDO,
                mensagem=f"PV inválido ou vazio: '{pedido.numero_pedido}'",
                recuperavel=False,
            )
            return None, erro

        # ── Valida data de inclusão (dInc) ───────────────────────────────
        # Garante que apenas pedidos cujo dInc pertence ao período alvo sejam
        # processados. A API Omie já filtra por dInc, mas este check é uma
        # camada de segurança contra registros que escapem do filtro.
        if pedido.data_pedido:
            try:
                partes = pedido.data_pedido.split("-")   # ISO: YYYY-MM-DD
                if (int(partes[0]), int(partes[1])) != (ano, mes):
                    return None, ErrorClassifier.negocio(
                        run_id=run_id,
                        subcategoria=ErrorSubcategory.DADOS_INSUFICIENTES,
                        mensagem=(
                            f"PV {pv}: dInc {pedido.data_pedido} não pertence "
                            f"ao período {mes:02d}/{ano}. Descartado."
                        ),
                        pv=pv,
                        recuperavel=False,
                    )
            except (ValueError, IndexError):
                pass  # data malformada — deixa passar sem bloquear

        # ── Valida valor ──────────────────────────────────────────────────
        valor = pedido.valor_total
        if valor <= 0 and not pedido.cancelado:
            erro = ErrorClassifier.negocio(
                run_id=run_id,
                subcategoria=ErrorSubcategory.DADOS_INSUFICIENTES,
                mensagem=f"PV {pv} com valor zero/negativo e não cancelado",
                pv=pv,
                recuperavel=False,
            )
            return None, erro

        # ── Resolve vendedor via código Omie ──────────────────────────────
        vendedor_obj: Optional[Vendedor] = mapa_vendedores.get(pedido.codigo_vendedor)
        tipo_registro_vendedor = TipoRegistroVendedor.CORRENTE
        divergencia = None

        if vendedor_obj is None:
            # Vendedor não mapeado → pedido descartado (não sobe para o banco)
            return None, ErrorClassifier.negocio(
                run_id=run_id,
                subcategoria=ErrorSubcategory.VENDEDOR_NAO_ENCONTRADO,
                mensagem=f"codigo_omie '{pedido.codigo_vendedor}' não encontrado na tabela de vendedores. Pedido {pv} descartado.",
                pv=pv,
                vendedor=pedido.codigo_vendedor,
                recuperavel=False,
            )
        else:
            vendedor_nome_oficial = vendedor_obj.nome_planilha
            vendedor_nome_origem = vendedor_obj.nome_planilha
            codigo_omie_resolvido = vendedor_obj.codigo_omie
            erro_negocio = None

            # Veio de outro código de vendedor (redirect / correção)
            if pedido.vendedor_nome and pedido.vendedor_nome != vendedor_nome_oficial:
                tipo_registro_vendedor = TipoRegistroVendedor.RECUPERADO
                vendedor_nome_origem = pedido.vendedor_nome

        # ── Status (cancelado?) ───────────────────────────────────────────
        status = StatusPedido.CANCELADO if pedido.cancelado else StatusPedido.ATIVO
        auditoria = StatusAuditoria.REPROVADO if pedido.cancelado else StatusAuditoria.APROVADO

        venda = Venda(
            pv=pv,
            codigo_vendedor_omie=codigo_omie_resolvido,
            vendedor_nome_origem=vendedor_nome_origem,
            vendedor_oficial=vendedor_nome_oficial,
            mes_referencia=str(mes),
            ano_referencia=ano,
            data_venda=pedido.data_pedido,   # já normalizado (ISO) pelo OmieClient
            codigo_cliente=pedido.codigo_cliente,
            cliente=pedido.cliente,
            valor_pedido=valor,
            status=status,
            tipo_registro_vendedor=tipo_registro_vendedor,
            auditoria_status=auditoria,
            divergencia_detalhe=divergencia,
            run_id=run_id,
        )

        return venda, erro_negocio
