# src/infrastructure/omie/client.py
"""
Cliente Omie com:
- Paginação automática
- Retry com backoff exponencial
- Rate-limit handling (429)
- Timeout configurável
- Sanitização de logs (não loga app_secret)
- Cache JSON local com TTL
"""
from __future__ import annotations

import json
import logging
import os
import time
from datetime import datetime, timedelta
from typing import Any, Dict, Iterator, List, Optional

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from src.config import settings
from src.domain.models import Pedido, Vendedor
from src.domain.sanitizer import DataSanitizer

logger = logging.getLogger(__name__)
sanitizer = DataSanitizer()

# Campos que NÃO devem aparecer em logs
_SENSITIVE_FIELDS = {"app_key", "app_secret"}

# Endpoints por recurso
_URL_PEDIDOS    = "https://app.omie.com.br/api/v1/produtos/pedido/"
_URL_VENDEDORES = "https://app.omie.com.br/api/v1/geral/vendedores/"
_URL_CLIENTES   = "https://app.omie.com.br/api/v1/geral/clientes/"


def _safe_payload(payload: dict) -> dict:
    """Remove campos sensíveis para logging seguro."""
    return {k: ("***" if k in _SENSITIVE_FIELDS else v) for k, v in payload.items()}


class OmieApiError(Exception):
    """Erro específico da integração Omie."""
    def __init__(self, message: str, status_code: Optional[int] = None, recoverable: bool = True):
        super().__init__(message)
        self.status_code = status_code
        self.recoverable = recoverable


class OmieClient:
    """
    Cliente de integração com a API Omie.
    Stateless — pode ser instanciado uma vez e reutilizado.
    """

    def __init__(self):
        self._session = self._build_session()
        self._cache_dir = settings.OMIE_CACHE_DIR
        os.makedirs(self._cache_dir, exist_ok=True)
        # Sinaliza se o último download de pedidos foi completo (todas as páginas ok).
        # Consultado pelo SyncService para decidir se executa calcular_deletados.
        self._download_completo: bool = True

    def _build_session(self) -> requests.Session:
        session = requests.Session()
        retry = Retry(
            total=settings.OMIE_MAX_RETRIES,
            backoff_factor=1.5,
            status_forcelist=[429, 500, 502, 503, 504],
            # 425 é tratado no loop manual abaixo com backoff próprio.
            # Não incluir aqui evita double-retry (urllib3 + manual = 9x em vez de 3x).
            allowed_methods=["POST"],
            raise_on_status=False,
        )
        adapter = HTTPAdapter(max_retries=retry)
        session.mount("https://", adapter)
        session.headers.update({"Content-Type": "application/json"})
        return session

    def _post(self, call: str, params: dict, url: Optional[str] = None) -> dict:
        """
        Executa uma chamada à API Omie com retry automático.
        Lança OmieApiError em caso de falha persistente.
        O parâmetro `url` permite sobrescrever o endpoint padrão (ex: vendedores).
        """
        endpoint = url or settings.OMIE_BASE_URL
        payload = {
            "call": call,
            "app_key": settings.OMIE_APP_KEY,
            "app_secret": settings.OMIE_APP_SECRET,
            "param": [params],
        }
        logger.debug(f"[OMIE] POST {call} | endpoint: {endpoint} | params: {_safe_payload(params)}")

        for attempt in range(1, settings.OMIE_MAX_RETRIES + 1):
            try:
                resp = self._session.post(
                    endpoint,
                    json=payload,
                    timeout=settings.OMIE_TIMEOUT,
                )
                if resp.status_code == 429:
                    sleep_time = 2 ** attempt
                    logger.warning(f"[OMIE] Rate limit (429). Aguardando {sleep_time}s...")
                    time.sleep(sleep_time)
                    continue

                if resp.status_code == 425:
                    # HTTP 425 Too Early: rate limit da Omie após rajada de requests.
                    # Backoff longo: 10s → 20s → 40s para dar tempo ao servidor resetar.
                    sleep_time = 10 * (2 ** (attempt - 1))
                    logger.warning(
                        f"[OMIE] HTTP 425 Too Early — rate limit (tentativa {attempt}/{settings.OMIE_MAX_RETRIES}). "
                        f"Aguardando {sleep_time}s..."
                    )
                    time.sleep(sleep_time)
                    continue

                if resp.status_code in (401, 403):
                    raise OmieApiError(
                        f"Erro de cliente não recuperável: {resp.status_code}",
                        status_code=resp.status_code,
                        recoverable=False,
                    )

                resp.raise_for_status()
                data = resp.json()

                # Omie retorna faultcode em respostas 200 com erro
                if "faultcode" in data:
                    msg = data.get("faultstring", "Erro desconhecido Omie")
                    logger.warning(f"[OMIE] faultcode na resposta: {msg}")
                    raise OmieApiError(msg, recoverable=True)

                return data

            except OmieApiError:
                raise
            except requests.exceptions.Timeout:
                logger.warning(f"[OMIE] Timeout (tentativa {attempt}/{settings.OMIE_MAX_RETRIES})")
                if attempt == settings.OMIE_MAX_RETRIES:
                    raise OmieApiError(
                        f"Timeout após {settings.OMIE_MAX_RETRIES} tentativas",
                        recoverable=True,
                    )
                time.sleep(2 ** attempt)
            except requests.exceptions.RequestException as exc:
                logger.warning(f"[OMIE] RequestException: {exc} (tentativa {attempt})")
                if attempt == settings.OMIE_MAX_RETRIES:
                    raise OmieApiError(str(exc), recoverable=True) from exc
                time.sleep(2 ** attempt)

        raise OmieApiError("Máximo de tentativas atingido", recoverable=True)

    # ── Cache ──────────────────────────────────────────────────────────────────

    def _cache_path(self, mes: int, ano: int) -> str:
        return os.path.join(self._cache_dir, f"omie_{ano}_{mes:02d}.json")

    def _cache_valido(self, mes: int, ano: int) -> bool:
        path = self._cache_path(mes, ano)
        if not os.path.exists(path):
            return False
        age = time.time() - os.path.getmtime(path)
        return age < settings.OMIE_CACHE_TTL_SECONDS

    def _salvar_cache(self, mes: int, ano: int, dados: Dict[str, dict]) -> None:
        path = self._cache_path(mes, ano)
        try:
            with open(path, "w", encoding="utf-8") as f:
                json.dump(dados, f, ensure_ascii=False, indent=2)
            logger.info(f"[OMIE CACHE] Salvo: {path} ({len(dados)} pedidos)")
        except OSError as exc:
            logger.error(f"[OMIE CACHE] Falha ao salvar cache: {exc}")

    def _carregar_cache(self, mes: int, ano: int) -> Dict[str, dict]:
        path = self._cache_path(mes, ano)
        if not os.path.exists(path):
            return {}
        try:
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f)
        except (json.JSONDecodeError, OSError) as exc:
            logger.error(f"[OMIE CACHE] Cache corrompido ({path}): {exc}")
            return {}

    # ── API Pública ────────────────────────────────────────────────────────────

    def listar_pedidos_raw(
        self,
        mes: int,
        ano: int,
        force_refresh: bool = False,
    ) -> Dict[str, dict]:
        """
        Retorna dicionário {pv: {valor, cancelado, codigo_vendedor, ...}}.
        Usa cache local se ainda válido, a menos que force_refresh=True.
        """
        if not force_refresh and self._cache_valido(mes, ano):
            dados = self._carregar_cache(mes, ano)
            if dados:
                logger.info(f"[OMIE] Cache válido para {mes:02d}/{ano} ({len(dados)} pedidos)")
                self._download_completo = True  # cache = estado salvo de download anterior completo
                return dados

        logger.info(f"[OMIE] Baixando pedidos {mes:02d}/{ano}...")
        dados = self._baixar_todos_pedidos(mes, ano)

        if dados:
            self._salvar_cache(mes, ano, dados)
        else:
            # Falha no download — usa cache expirado como fallback
            fallback = self._carregar_cache(mes, ano)
            if fallback:
                logger.warning(f"[OMIE] Download falhou. Usando cache expirado ({len(fallback)} pedidos)")
                return fallback

        return dados

    def listar_pedidos(
        self,
        mes: int,
        ano: int,
        mapa_vendedores_omie: Optional[Dict[str, str]] = None,
        mapa_clientes: Optional[Dict[str, str]] = None,
        force_refresh: bool = False,
    ) -> List[Pedido]:
        """
        Retorna lista de objetos Pedido prontos para processamento.
        mapa_vendedores_omie: {codigo_omie → nome_planilha}
        mapa_clientes:        {codigo_cliente_omie → razao_social}
        """
        raw = self.listar_pedidos_raw(mes, ano, force_refresh=force_refresh)
        pedidos: List[Pedido] = []

        for pv_str, dados in raw.items():
            cod_vendedor   = str(dados.get("codigo_vendedor", "")).strip()
            codigo_cliente = str(dados.get("codigo_cliente", "")).strip()

            nome_vendedor = None
            if mapa_vendedores_omie:
                nome_vendedor = mapa_vendedores_omie.get(cod_vendedor)

            # Resolve nome do cliente: lookup no mapa > nome bruto do payload > código
            nome_cliente = (
                (mapa_clientes or {}).get(codigo_cliente)
                or dados.get("cliente")
                or codigo_cliente
                or None
            )

            pedidos.append(Pedido(
                numero_pedido=pv_str,
                codigo_vendedor=cod_vendedor,
                valor_total=float(dados.get("valor", 0.0)),
                cancelado=bool(dados.get("cancelado", False)),
                data_pedido=dados.get("data_pedido"),
                codigo_cliente=codigo_cliente or None,
                cliente=nome_cliente,
                vendedor_nome=nome_vendedor,
            ))

        logger.info(f"[OMIE] {len(pedidos)} pedidos carregados para {mes:02d}/{ano}")
        return pedidos

    def _is_retroativo(self, mes: int, ano: int) -> bool:
        """Retorna True se o período (mes, ano) é anterior ao mês corrente."""
        now = datetime.now()
        return (ano, mes) < (now.year, now.month)

    def _buscar_sequenciais_retroativos(
        self, mes: int, ano: int, pv_ids: set
    ) -> Dict[str, list]:
        """
        Para um mês retroativo, busca sequenciais criados APÓS o período alvo.
        Range da query: primeiro dia de (mes+1) até hoje.
        Filtra em memória apenas os sequenciais cujo numero_pedido está em pv_ids.

        Isso resolve o cenário: pedido criado em janeiro, entrega parcial faturada
        em março → o sequencial de março é incluído no total de janeiro.
        """
        now = datetime.now()
        prox_mes = mes + 1 if mes < 12 else 1
        prox_ano = ano if mes < 12 else ano + 1
        data_inicio = f"01/{prox_mes:02d}/{prox_ano}"
        data_fim    = now.strftime("%d/%m/%Y")

        extra: Dict[str, list] = {}
        pagina = 1
        total_paginas = 1

        logger.info(
            f"[OMIE] Buscando sequenciais retroativos para {mes:02d}/{ano} "
            f"({len(pv_ids)} PVs) de {data_inicio} até {data_fim}"
        )

        while pagina <= total_paginas:
            try:
                data = self._post("ListarPedidos", {
                    "pagina": pagina,
                    "registros_por_pagina": settings.OMIE_PAGE_SIZE,
                    "filtrar_por_data_de": data_inicio,
                    "filtrar_por_data_ate": data_fim,
                    "filtrar_apenas_inclusao": "S",
                    "apenas_resumo": "N",
                })
            except OmieApiError as exc:
                logger.warning(
                    f"[OMIE] Falha ao buscar sequenciais retroativos (pág {pagina}): {exc}"
                )
                break

            total_paginas = data.get("total_de_paginas", 1)
            for p in data.get("pedido_venda_produto", []):
                cabecalho    = p.get("cabecalho", {})
                total_pedido = p.get("total_pedido", {})
                info_cad     = p.get("infoCadastro") or p.get("info_cadastro") or {}
                info_adic    = p.get("informacoes_adicionais", {})

                pv         = sanitizer.clean_pv(cabecalho.get("numero_pedido", ""))
                sequencial = str(cabecalho.get("sequencial", "")).strip()

                # Só interessa: sequenciais de PVs que pertencem ao mês retroativo
                if not pv or pv not in pv_ids or not sequencial:
                    continue

                data_pedido_raw = info_cad.get("dInc")  # única fonte aceita
                registro = {
                    "valor":           float(total_pedido.get("valor_total_pedido", 0.0)),
                    "cancelado":       (info_cad.get("cancelado") == "S"
                                        or cabecalho.get("cancelado") == "S"),
                    "codigo_vendedor": str(info_adic.get("codVend", "")).strip(),
                    "data_pedido":     sanitizer.normalize_date(data_pedido_raw),
                    "codigo_cliente":  str(cabecalho.get("codigo_cliente", "")).strip(),
                    "cliente":         (cabecalho.get("nome_cliente")
                                        or cabecalho.get("razao_social") or ""),
                }
                extra.setdefault(pv, []).append(registro)

            pagina += 1
            time.sleep(settings.OMIE_RATE_LIMIT_SLEEP)

        total_seqs = sum(len(v) for v in extra.values())
        logger.info(
            f"[OMIE] Sequenciais retroativos: {total_seqs} encontrados para {len(extra)} PVs"
        )
        return extra

    def _baixar_todos_pedidos(self, mes: int, ano: int) -> Dict[str, dict]:
        """
        Pagina a API até obter todos os pedidos do período.

        Regras de sequencial:
          - Pedidos com 'sequencial' são entregas parciais do mesmo PV.
          - Original + sequenciais do mesmo período → soma tudo.
          - Período retroativo: busca sequenciais de meses posteriores e soma também.
          - Sequencial sem original no período → ignorado (original já contabilizado
            no mês correto; evita duplicar no mês do sequencial).
        """
        data_inicio = f"01/{mes:02d}/{ano}"
        prox_mes = mes + 1 if mes < 12 else 1
        prox_ano = ano if mes < 12 else ano + 1
        ultimo_dia = (datetime(prox_ano, prox_mes, 1) - timedelta(days=1)).strftime("%d/%m/%Y")

        # Coleta separada de pedidos originais e sequenciais
        originais:    Dict[str, dict]  = {}   # pv → dados do pedido original (sem sequencial)
        sequenciais:  Dict[str, list]  = {}   # pv → lista de dados dos parciais

        pagina = 1
        total_paginas = 1
        download_completo = True   # vira False se qualquer página falhar

        while pagina <= total_paginas:
            try:
                data = self._post("ListarPedidos", {
                    "pagina": pagina,
                    "registros_por_pagina": settings.OMIE_PAGE_SIZE,
                    "filtrar_por_data_de": data_inicio,
                    "filtrar_por_data_ate": ultimo_dia,
                    "filtrar_apenas_inclusao": "S",
                    "apenas_resumo": "N",
                })
            except OmieApiError as exc:
                logger.error(f"[OMIE] Falha na página {pagina}: {exc}")
                if not exc.recoverable:
                    raise
                download_completo = False
                logger.warning(
                    f"[OMIE] Download interrompido na página {pagina}/{total_paginas}. "
                    "calcular_deletados será suspenso neste ciclo para evitar exclusões indevidas."
                )
                break  # Retorna o que já coletou

            total_paginas = data.get("total_de_paginas", 1)
            lista = data.get("pedido_venda_produto", [])

            for p in lista:
                cabecalho    = p.get("cabecalho", {})
                total_pedido = p.get("total_pedido", {})
                info_cad     = p.get("infoCadastro") or p.get("info_cadastro") or {}
                info_adic    = p.get("informacoes_adicionais", {})

                pv = sanitizer.clean_pv(cabecalho.get("numero_pedido", ""))
                if not pv:
                    continue

                # Etapa "00" = orçamento/rascunho — nunca faturado, sempre ignorar
                if str(cabecalho.get("etapa", "")).strip() == "00":
                    continue

                cancelado = (
                    info_cad.get("cancelado") == "S"
                    or cabecalho.get("cancelado") == "S"
                    or p.get("status_pedido") == "CANCELADO"
                )

                # dInc (info_cadastro) = única fonte aceita para data_venda.
                # data_pedido e data_previsao do cabeçalho são deliberadamente
                # ignorados — poderiam ser datas de emissão ou de entrega estimada.
                data_pedido_raw  = info_cad.get("dInc")
                codigo_cliente   = str(cabecalho.get("codigo_cliente", "")).strip()
                nome_cliente_raw = cabecalho.get("nome_cliente") or cabecalho.get("razao_social") or ""

                registro = {
                    "valor":           float(total_pedido.get("valor_total_pedido", 0.0)),
                    "cancelado":       cancelado,
                    "codigo_vendedor": str(info_adic.get("codVend", "")).strip(),
                    "data_pedido":     sanitizer.normalize_date(data_pedido_raw),
                    "codigo_cliente":  codigo_cliente,
                    "cliente":         nome_cliente_raw,  # enriquecido depois em listar_pedidos
                }

                sequencial = str(cabecalho.get("sequencial", "")).strip()
                if sequencial:
                    # Entrega parcial — acumula por PV para uso condicional
                    sequenciais.setdefault(pv, []).append(registro)
                else:
                    # Pedido original
                    originais[pv] = registro

            logger.debug(f"[OMIE] Página {pagina}/{total_paginas} — {len(lista)} pedidos")
            pagina += 1
            time.sleep(settings.OMIE_RATE_LIMIT_SLEEP)

        # ── Sequenciais retroativos (cross-mês) ─────────────────────────────────
        # Para meses retroativos, sequenciais podem ter dInc em meses posteriores
        # (ex: pedido criado em jan, entrega parcial faturada em mar).
        # A query normal (limitada ao mês alvo) não os captura — buscamos aqui.
        if self._is_retroativo(mes, ano) and originais:
            extra_seqs = self._buscar_sequenciais_retroativos(mes, ano, set(originais.keys()))
            for pv, seqs in extra_seqs.items():
                sequenciais.setdefault(pv, []).extend(seqs)

        # ── Merge: originais + sequenciais ──────────────────────────────────────
        resultado: Dict[str, dict] = {}

        for pv, original in originais.items():
            seqs = sequenciais.get(pv, [])

            if seqs:
                # Sempre soma original + sequenciais quando há entregas parciais.
                # Se original=0, a soma dos sequenciais é o valor total.
                # Se original>0, representa o total consolidado + parcelas já faturadas.
                soma = round(original["valor"] + sum(s["valor"] for s in seqs), 2)
                logger.info(
                    f"[OMIE] PV {pv}: original=R$ {original['valor']:,.2f} + "
                    f"{len(seqs)} sequencial(is) → total R$ {soma:,.2f}"
                )
                resultado[pv] = {**original, "valor": soma}
            else:
                # Sem sequenciais → usa o original diretamente
                resultado[pv] = original

        # PVs que chegaram só como sequenciais (sem original no período atual)
        # → o original pertence a outro mês e já foi contabilizado lá.
        #   Estes sequenciais são faturamentos parciais de uma venda já registrada.
        #   Incluí-los aqui duplicaria a venda no mês errado — ignorar.
        for pv, seqs in sequenciais.items():
            if pv not in resultado:
                logger.info(
                    f"[OMIE] PV {pv}: {len(seqs)} sequencial(is) sem original em "
                    f"{mes:02d}/{ano} — venda pertence a outro mês, ignorado."
                )

        status_txt = "completo" if download_completo else "PARCIAL"
        logger.info(f"[OMIE] Download {status_txt}: {len(resultado)} pedidos para {mes:02d}/{ano}")
        self._download_completo = download_completo
        return resultado

    def listar_vendedores(self) -> List[Vendedor]:
        """
        Busca todos os vendedores ativos diretamente da Omie.
        Pagina automaticamente até esgotar os resultados.
        Retorna List[Vendedor] prontos para uso no processamento.
        """
        vendedores: List[Vendedor] = []
        pagina = 1
        total_paginas = 1

        while pagina <= total_paginas:
            try:
                data = self._post(
                    "ListarVendedores",
                    {
                        "pagina": pagina,
                        "registros_por_pagina": settings.OMIE_PAGE_SIZE,
                    },
                    url=_URL_VENDEDORES,
                )
            except OmieApiError as exc:
                logger.error(f"[OMIE] Falha ao buscar vendedores (página {pagina}): {exc}")
                if not exc.recoverable:
                    raise
                break

            total_paginas = data.get("total_de_paginas", 1)
            lista = data.get("cadastro", [])

            for item in lista:
                # Campos reais retornados pela Omie (endpoint /geral/vendedores/)
                codigo = str(item.get("codigo", "")).strip()
                nome_raw = (item.get("nome", "") or "").strip()
                inativo = item.get("inativo", "N")
                email = (item.get("email", "") or "").strip() or None
                comissao_raw = item.get("comissao", 0) or 0

                if not codigo:
                    continue

                nome_normalizado = sanitizer.normalize_name(nome_raw)

                vendedores.append(Vendedor(
                    codigo_omie=codigo,
                    nome_omie=nome_raw,
                    nome_exibicao=nome_raw,
                    nome_planilha=nome_normalizado,
                    email=email,
                    comissao_percentual=float(comissao_raw) / 100.0,
                    # Vendedor marcado como inativo na Omie → será desligado no upsert
                    # O campo data_desligamento é gerenciado pelo repositório
                    data_admissao=None,   # preenchido no upsert (CURRENT_DATE se novo)
                    data_desligamento=None,
                    ativo=(inativo != "S"),
                    avatar_url=None,
                    id=None,
                ))

            logger.debug(f"[OMIE] Vendedores — página {pagina}/{total_paginas}: {len(lista)} registros")
            pagina += 1
            time.sleep(settings.OMIE_RATE_LIMIT_SLEEP)

        logger.info(f"[OMIE] {len(vendedores)} vendedores carregados da Omie")
        return vendedores

    def listar_clientes(self) -> Dict[str, str]:
        """
        Busca todos os clientes da Omie e retorna um mapa {codigo_cliente_omie → razao_social}.
        Resultado cacheado em arquivo JSON com TTL (mesmo TTL dos pedidos).

        Usado para enriquecer pedidos com o nome real do cliente em vez do código numérico.
        """
        cache_path = os.path.join(self._cache_dir, "clientes.json")

        # Tenta carregar do cache
        if os.path.exists(cache_path):
            mtime = os.path.getmtime(cache_path)
            age = time.time() - mtime
            if age < settings.OMIE_CACHE_TTL_SECONDS:
                try:
                    with open(cache_path, encoding="utf-8") as f:
                        mapa = json.load(f)
                    logger.info(f"[OMIE CACHE] Clientes carregados do cache ({len(mapa)} registros)")
                    return mapa
                except Exception:
                    pass  # cache corrompido → rebaixa

        mapa: Dict[str, str] = {}
        pagina = 1
        total_paginas = 1

        while pagina <= total_paginas:
            try:
                data = self._post(
                    "ListarClientes",
                    {
                        "pagina": pagina,
                        "registros_por_pagina": settings.OMIE_PAGE_SIZE,
                        "apenas_importado_api": "N",
                    },
                    url=_URL_CLIENTES,
                )
            except OmieApiError as exc:
                logger.error(f"[OMIE] Falha ao buscar clientes (página {pagina}): {exc}")
                break

            total_paginas = data.get("total_de_paginas", 1)
            # A Omie retorna a lista de clientes na chave "clientes_cadastro"
            lista = data.get("clientes_cadastro", [])

            for item in lista:
                codigo = str(item.get("codigo_cliente_omie", "")).strip()
                nome   = (
                    item.get("razao_social")
                    or item.get("nome_fantasia")
                    or ""
                ).strip()
                if codigo and nome:
                    mapa[codigo] = nome

            logger.debug(f"[OMIE] Clientes — página {pagina}/{total_paginas}: {len(lista)} registros")
            pagina += 1
            time.sleep(settings.OMIE_RATE_LIMIT_SLEEP)

        # Salva cache
        try:
            with open(cache_path, "w", encoding="utf-8") as f:
                json.dump(mapa, f, ensure_ascii=False)
        except Exception as exc:
            logger.warning(f"[OMIE CACHE] Não foi possível salvar cache de clientes: {exc}")

        logger.info(f"[OMIE] {len(mapa)} clientes carregados da Omie")
        return mapa

    def paginar_pedidos(
        self,
        mes: int,
        ano: int,
    ) -> Iterator[List[dict]]:
        """
        Gerador que produz uma página por vez (para processamento incremental).
        Não usa cache — acessa a API diretamente.
        """
        data_inicio = f"01/{mes:02d}/{ano}"
        prox_mes = mes + 1 if mes < 12 else 1
        prox_ano = ano if mes < 12 else ano + 1
        ultimo_dia = (datetime(prox_ano, prox_mes, 1) - timedelta(days=1)).strftime("%d/%m/%Y")

        pagina = 1
        total_paginas = 1

        while pagina <= total_paginas:
            data = self._post("ListarPedidos", {
                "pagina": pagina,
                "registros_por_pagina": settings.OMIE_PAGE_SIZE,
                "filtrar_por_data_de": data_inicio,
                "filtrar_por_data_ate": ultimo_dia,
                "filtrar_apenas_inclusao": "S",
                "apenas_resumo": "N",
            })
            total_paginas = data.get("total_de_paginas", 1)
            yield data.get("pedido_venda_produto", [])
            pagina += 1
            time.sleep(settings.OMIE_RATE_LIMIT_SLEEP)
