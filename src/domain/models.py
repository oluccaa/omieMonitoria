# src/domain/models.py
"""
Modelos de domínio com tipagem completa.
Estes são os contratos entre as camadas — nada de dicts soltos circulando.
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from datetime import date, datetime
from enum import Enum
from typing import Optional


# ── Enumerações ───────────────────────────────────────────────────────────────

class StatusPedido(str, Enum):
    ATIVO = "ATIVO"
    CANCELADO = "CANCELADO"
    DELETADO = "DELETADO"

class TipoRegistro(str, Enum):
    NOVO = "NOVO"
    ATUALIZADO = "ATUALIZADO"
    EXCLUSAO_LOGICA = "EXCLUSAO_LOGICA"

class StatusAuditoria(str, Enum):
    APROVADO = "APROVADO"
    DIVERGENTE = "DIVERGENTE"       # Valor difere da Omie
    REPROVADO = "REPROVADO"         # Cancelado na Omie
    NAO_ENCONTRADO = "NAO_ENCONTRADO"

class TipoRegistroVendedor(str, Enum):
    CORRENTE = "CORRENTE"           # Vendedor correto desde o início
    RECUPERADO = "RECUPERADO"       # Redirecionado para vendedor real
    DIVERGENCIA = "DIVERGENCIA"     # Divergência não resolvida

class StatusExecucao(str, Enum):
    INICIADA = "INICIADA"
    EM_PROGRESSO = "EM_PROGRESSO"
    CONCLUIDA = "CONCLUIDA"
    FALHA = "FALHA"
    PARCIAL = "PARCIAL"


# ── Entidades de Domínio ──────────────────────────────────────────────────────

@dataclass
class Vendedor:
    # Identificação
    codigo_omie: str                      # Código Omie — chave de negócio imutável
    nome_omie: str                        # Nome exato como retornado pela Omie
    nome_exibicao: str                    # Customizável para dashboard
    nome_planilha: str                    # Normalizado (uppercase, sem acento) — join com vendas

    # Dados complementares
    email: Optional[str] = None
    comissao_percentual: float = 0.0
    avatar_url: Optional[str] = None

    # Temporal — controla em quais meses o vendedor estava ativo
    data_admissao: Optional[str] = None         # DATE ISO "YYYY-MM-DD"
    data_desligamento: Optional[str] = None     # DATE ISO; None = ainda ativo

    # Supabase
    id: Optional[str] = None             # UUID; None quando não persistido ainda
    ativo: bool = True                   # Derivado por trigger; TRUE quando sem desligamento

    # meta_individual REMOVIDA — calculada no banco: meta_global / qtd_ativos_no_mes


@dataclass
class Pedido:
    """Representa um pedido como vem da Omie (fonte oficial)."""
    numero_pedido: str
    codigo_vendedor: str
    valor_total: float
    cancelado: bool
    data_pedido: Optional[str] = None   # ISO "YYYY-MM-DD"; normalizado pelo OmieClient
    codigo_cliente: Optional[str] = None  # Código numérico Omie
    cliente: Optional[str] = None         # Nome resolvido via mapa_clientes
    # Campos derivados
    vendedor_nome: Optional[str] = None   # Resolvido via lookup


@dataclass
class Venda:
    """
    Representa uma venda processada, pronta para persistência.
    Gerada após aplicar regras de negócio sobre um Pedido.
    """
    pv: str
    vendedor_nome_origem: str        # Vendedor conforme Omie
    vendedor_oficial: str            # Mesmo que origem, ou redirecionado
    mes_referencia: str              # "1" a "12"
    ano_referencia: int
    data_venda: Optional[str]        # ISO 8601
    cliente: Optional[str]
    valor_pedido: float

    # Código Omie do vendedor — chave de join robusta (não depende de nome)
    codigo_vendedor_omie: Optional[str] = None

    # Cliente
    codigo_cliente: Optional[str] = None  # Código numérico Omie (codigo_cliente_omie)

    valor_pendente: float = 0.0
    valor_comissao: float = 0.0
    status: StatusPedido = StatusPedido.ATIVO
    tipo_registro: TipoRegistro = TipoRegistro.NOVO
    tipo_registro_vendedor: TipoRegistroVendedor = TipoRegistroVendedor.CORRENTE
    auditoria_status: StatusAuditoria = StatusAuditoria.APROVADO
    divergencia_detalhe: Optional[str] = None
    run_id: Optional[str] = None

    @property
    def id_unico_linha(self) -> str:
        """
        Chave idempotente.
        Usa codigo_vendedor_omie quando disponível (mais robusto que nome).
        Fallback para vendedor_oficial (compatibilidade com registros sem código).
        Formato: "{CODIGO_OU_NOME}_{ANO}_{MES}_{PV}"
        """
        chave_vendedor = self.codigo_vendedor_omie or self.vendedor_oficial
        chave = f"{chave_vendedor}_{self.ano_referencia}_{self.mes_referencia}_{self.pv}"
        return chave.upper().replace(" ", "_")

    @property
    def hash_linha(self) -> str:
        """MD5 do estado atual para detecção de delta.
        data_venda é incluída para que mudanças de data (ex: dInc vs data_previsao)
        disparem um UPDATE no banco.
        """
        conteudo = (
            f"{self.pv}|{self.codigo_vendedor_omie or self.vendedor_oficial}"
            f"|{self.valor_pedido:.2f}|{self.status.value}|{self.auditoria_status.value}"
            f"|{self.data_venda or ''}"
        )
        return hashlib.md5(conteudo.encode()).hexdigest()

    def to_dict(self) -> dict:
        """Serializa para upsert no Supabase."""
        return {
            "id_unico_linha":         self.id_unico_linha,
            "pv":                     self.pv,
            "codigo_vendedor_omie":   self.codigo_vendedor_omie,
            "codigo_cliente":         self.codigo_cliente,
            "vendedor_nome_origem":   self.vendedor_nome_origem,
            "vendedor_oficial":       self.vendedor_oficial,
            "mes_referencia":         self.mes_referencia,
            "ano_referencia":         self.ano_referencia,
            "data_venda":             self.data_venda,
            "cliente":                self.cliente,
            "valor_pedido":           self.valor_pedido,
            "valor_pendente":         self.valor_pendente,
            "valor_comissao":         self.valor_comissao,
            "status":                 self.status.value,
            "tipo_registro":          self.tipo_registro.value,
            "tipo_registro_vendedor": self.tipo_registro_vendedor.value,
            "auditoria_status":       self.auditoria_status.value,
            "divergencia_detalhe":    self.divergencia_detalhe,
            "run_id":                 self.run_id,
            "_hash":                  self.hash_linha,
        }


@dataclass
class EtapaExecucao:
    """Registra tempo e resultado de uma etapa dentro de uma execução."""
    run_id: str
    nome: str
    inicio: datetime
    fim: Optional[datetime] = None
    status: StatusExecucao = StatusExecucao.EM_PROGRESSO
    detalhe: Optional[str] = None
    registros_processados: int = 0

    @property
    def duracao_segundos(self) -> Optional[float]:
        if self.fim and self.inicio:
            return (self.fim - self.inicio).total_seconds()
        return None


@dataclass
class ErroClassificado:
    """Erro com contexto suficiente para diagnóstico e relatório."""
    run_id: str
    categoria: str          # INTEGRACAO | NEGOCIO | INFRAESTRUTURA | DESCONHECIDO
    subcategoria: str       # ex: OMIE_TIMEOUT, VALOR_DIVERGENTE, VENDEDOR_NAO_ENCONTRADO
    mensagem: str
    contexto: dict = field(default_factory=dict)
    pv: Optional[str] = None
    vendedor: Optional[str] = None
    recuperavel: bool = True
    timestamp: datetime = field(default_factory=datetime.utcnow)

    def to_dict(self) -> dict:
        return {
            "run_id": self.run_id,
            "categoria": self.categoria,
            "subcategoria": self.subcategoria,
            "mensagem": self.mensagem,
            "contexto": self.contexto,
            "pv": self.pv,
            "vendedor": self.vendedor,
            "recuperavel": self.recuperavel,
            "timestamp": self.timestamp.isoformat(),
        }


@dataclass
class SyncResult:
    """Resultado consolidado de uma execução de sync."""
    run_id: str
    mes: int
    ano: int
    inicio: datetime
    fim: Optional[datetime] = None
    status: StatusExecucao = StatusExecucao.INICIADA
    total_pedidos_omie: int = 0
    novos: int = 0
    atualizados: int = 0
    cancelados: int = 0
    descartados: int = 0
    erros: int = 0
    etapas: list[EtapaExecucao] = field(default_factory=list)
    erros_classificados: list[ErroClassificado] = field(default_factory=list)

    @property
    def duracao_total_segundos(self) -> Optional[float]:
        if self.fim:
            return (self.fim - self.inicio).total_seconds()
        return None

    @property
    def taxa_sucesso(self) -> float:
        total = self.novos + self.atualizados + self.cancelados + self.descartados + self.erros
        if total == 0:
            return 1.0
        return (self.novos + self.atualizados + self.cancelados) / total
