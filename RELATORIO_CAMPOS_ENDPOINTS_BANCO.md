# RELATÓRIO TÉCNICO COMPLETO
## Campos por Endpoint | Parâmetros | Dados Enviados ao Banco

**Data do Relatório:** 2026-04-02
**Versão do Sistema:** AcosVital Sentinel v2
**Última Atualização:** Conforme código em produção

---

## 📋 SUMÁRIO EXECUTIVO

Este documento detalha:
1. **3 endpoints Omie** com todos os parâmetros e campos extraídos
2. **8 tabelas Supabase** com schema completo
3. **Mapeamento completo** de dados (Omie → Modelo interno → Banco)
4. **Fluxo de sincronização** passo a passo

---

## PARTE 1: ENDPOINTS OMIE

### 1.1. ENDPOINT: `ListarPedidos`

**URL:** `https://app.omie.com.br/api/v1/produtos/pedido/`

**Método:** POST (via `_post()`)

#### Parâmetros Enviados:

```json
{
  "call": "ListarPedidos",
  "app_key": "{{OMIE_APP_KEY}}",
  "app_secret": "{{OMIE_APP_SECRET}}",
  "param": [
    {
      "pagina": 1,
      "registros_por_pagina": 100,
      "filtrar_por_data_de": "01/MM/AAAA",
      "filtrar_por_data_ate": "31/MM/AAAA",
      "filtrar_apenas_inclusao": "S",
      "apenas_resumo": "N"
    }
  ]
}
```

| Parâmetro | Tipo | Obrigatório | Descrição | Valores/Exemplos |
|---|---|---|---|---|
| `pagina` | int | Sim | Número da página para paginação | 1, 2, 3, ... |
| `registros_por_pagina` | int | Sim | Registros por página | 100 (conforme `settings.OMIE_PAGE_SIZE`) |
| `filtrar_por_data_de` | string | Sim | Data inicial (dInc) | "01/03/2026" (DD/MM/YYYY) |
| `filtrar_por_data_ate` | string | Sim | Data final (dInc) | "31/03/2026" (DD/MM/YYYY) |
| `filtrar_apenas_inclusao` | string | Sim | Filtrar por data de inclusão | "S" (sim) |
| `apenas_resumo` | string | Sim | Retornar resumo completo | "N" (não, retorna detalhes) |

#### Estrutura de Resposta (Exemplo):

```json
{
  "total_de_paginas": 5,
  "pagina": 1,
  "pedido_venda_produto": [
    {
      "cabecalho": {
        "numero_pedido": "12345",
        "sequencial": "00",
        "codigo_cliente": "5001",
        "nome_cliente": "Cliente XYZ",
        "razao_social": "Razão Social XYZ Ltda",
        "etapa": "50",
        "cancelado": "N",
        "data_pedido": "2026-03-15",
        "data_previsao": "2026-04-01"
      },
      "infoCadastro": {
        "dInc": "2026-03-20",
        "cancelado": "N",
        "codVend": "10262359893"
      },
      "informacoes_adicionais": {
        "codVend": "10262359893"
      },
      "total_pedido": {
        "valor_total_pedido": 15000.50
      },
      "status_pedido": "ATIVO"
    }
  ]
}
```

#### Campos Extraídos do Payload (para o modelo interno `Pedido`):

| Campo Omie (Localização) | Campo Interno | Tipo | Descrição | Transformação |
|---|---|---|---|---|
| `cabecalho.numero_pedido` | `numero_pedido` | str | Número do pedido (PV) | Limpeza via `sanitizer.clean_pv()` |
| `infoCadastro.dInc` | `data_pedido` | str (ISO) | Data de inclusão — **ÚNICA FONTE OFICIAL** | `sanitizer.normalize_date()` → YYYY-MM-DD |
| `infoCadastro.cancelado` ou `cabecalho.cancelado` ou `status_pedido` | `cancelado` | bool | Pedido cancelado | `== "S"` → True |
| `informacoes_adicionais.codVend` | `codigo_vendedor` | str | Código do vendedor | `.strip()` |
| `cabecalho.codigo_cliente` | `codigo_cliente` | str | Código Omie do cliente | `.strip()` |
| `cabecalho.nome_cliente` ou `razao_social` | `cliente` | str | Nome do cliente | Enriquecido depois em `listar_clientes()` |
| `total_pedido.valor_total_pedido` | `valor_total` | float | Valor total do pedido | `float()` |
| `cabecalho.sequencial` | (controla merge) | str | Indicador de entrega parcial | Se vazio = original; senão = sequencial |

**Pontos Críticos:**
- ⚠️ **dInc é obrigatório e vem de `infoCadastro.dInc`** (nunca de data_pedido ou data_previsao)
- ⚠️ **Validação:** dInc deve pertencer ao mês/ano solicitado (aplicada em `rules.py`)
- ⚠️ **Cancelados:** Qualquer um dos 3 campos (`infoCadastro.cancelado`, `cabecalho.cancelado`, `status_pedido`) pode indicar cancelamento
- ⚠️ **Sequenciais:** Se `cabecalho.sequencial` não vazio, é entrega parcial — agregado com original

---

### 1.2. ENDPOINT: `ListarVendedores`

**URL:** `https://app.omie.com.br/api/v1/geral/vendedores/`

**Método:** POST (via `_post()`)

#### Parâmetros Enviados:

```json
{
  "call": "ListarVendedores",
  "app_key": "{{OMIE_APP_KEY}}",
  "app_secret": "{{OMIE_APP_SECRET}}",
  "param": [
    {
      "pagina": 1,
      "registros_por_pagina": 100
    }
  ]
}
```

| Parâmetro | Tipo | Obrigatório | Descrição | Valores/Exemplos |
|---|---|---|---|---|
| `pagina` | int | Sim | Número da página | 1, 2, 3, ... |
| `registros_por_pagina` | int | Sim | Registros por página | 100 |

#### Estrutura de Resposta (Exemplo):

```json
{
  "total_de_paginas": 1,
  "pagina": 1,
  "cadastro": [
    {
      "codigo": "10262359893",
      "nome": "João da Silva",
      "email": "joao@acosvital.com.br",
      "comissao": 500,
      "inativo": "N"
    }
  ]
}
```

#### Campos Extraídos (para o modelo `Vendedor`):

| Campo Omie (Localização) | Campo Interno | Tipo | Descrição | Transformação |
|---|---|---|---|---|
| `codigo` | `codigo_omie` | str | Código numérico do vendedor | `.strip()` — **chave única imutável** |
| `nome` | `nome_omie` | str | Nome exato da Omie | `.strip()` |
| `nome` | `nome_exibicao` | str | Nome para exibição | Cópia de `nome_omie` (customizável depois) |
| `nome` | `nome_planilha` | str | Nome normalizado | `sanitizer.normalize_name()` → UPPERCASE, sem acento |
| `email` | `email` | str | Email do vendedor | `.strip()` ou None |
| `comissao` | `comissao_percentual` | float | Comissão em centésimos | `/100` → ex: 500 → 5.00 |
| `inativo` | `ativo` | bool | Vendedor ativo | `!= "S"` → True se ativo |

**Pontos Críticos:**
- ⚠️ **codigo_omie é imutável e chave única** — nunca muda mesmo se vendedor sair e voltar
- ⚠️ **inativo:** Se `"S"` no Omie → marcado com data_desligamento no banco
- ⚠️ **comissao:** Vem em centésimos (500 = 5%), convertido para decimal (5.00)
- ✅ **Não sobrescreve dados manuais:** nome_exibicao, avatar_url, email (se já existente)

---

### 1.3. ENDPOINT: `ListarClientes`

**URL:** `https://app.omie.com.br/api/v1/geral/clientes/`

**Método:** POST (via `_post()`)

#### Parâmetros Enviados:

```json
{
  "call": "ListarClientes",
  "app_key": "{{OMIE_APP_KEY}}",
  "app_secret": "{{OMIE_APP_SECRET}}",
  "param": [
    {
      "pagina": 1,
      "registros_por_pagina": 100,
      "apenas_importado_api": "N"
    }
  ]
}
```

| Parâmetro | Tipo | Obrigatório | Descrição | Valores/Exemplos |
|---|---|---|---|---|
| `pagina` | int | Sim | Número da página | 1, 2, 3, ... |
| `registros_por_pagina` | int | Sim | Registros por página | 100 |
| `apenas_importado_api` | string | Sim | Filtrar por importados via API | "N" (não; retorna todos) |

#### Estrutura de Resposta (Exemplo):

```json
{
  "total_de_paginas": 2,
  "pagina": 1,
  "clientes_cadastro": [
    {
      "codigo_cliente_omie": "5001",
      "razao_social": "Empresa XYZ Ltda",
      "nome_fantasia": "Loja XYZ"
    }
  ]
}
```

#### Campos Extraídos (para mapa interno `Dict[str, str]`):

| Campo Omie (Localização) | Chave do Mapa | Tipo | Descrição | Transformação |
|---|---|---|---|---|
| `codigo_cliente_omie` | chave | str | Código único do cliente na Omie | `.strip()` |
| `razao_social` ou `nome_fantasia` | valor | str | Nome do cliente | `.strip()` (preferência: razao_social > nome_fantasia) |

**Pontos Críticos:**
- ✅ **Cache persistido:** Resultado cacheado em `data/omie_cache/clientes.json` com TTL
- ✅ **Usado para enriquecer pedidos:** Ao carregar pedidos, cliente é resolvido: `mapa_clientes[codigo_cliente] → razao_social`
- ✅ **3s delay após listar clientes:** Para evitar HTTP 425 (rate limit)

---

## PARTE 2: TABELAS SUPABASE & SCHEMA COMPLETO

### 2.1. TABELA: `vendas`

**Descrição:** Source of truth do dashboard. Todas as vendas processadas.

**Chave Primária:** `id` (UUID)
**Índice Único:** `id_unico_linha` (idempotência)

#### Campos Completos:

| Coluna | Tipo | Nulo | Padrão | Descrição | Origem |
|---|---|---|---|---|---|
| `id` | UUID | ✗ | gen_random_uuid() | Chave primária | Auto |
| `id_unico_linha` | TEXT | ✗ | — | `{CODIGO_OMIE}_{ANO}_{MES}_{PV}` → para UPSERT idempotente | Calculado em `Venda.id_unico_linha` |
| `_hash` | TEXT | ✓ | — | MD5 do estado (detecção de delta) | Calculado em `Venda.hash_linha` |
| `run_id` | TEXT | ✓ | — | ID da execução que criou/atualizou | De `SyncService.tracker.run_id` |
| `pv` | TEXT | ✗ | — | Número do pedido (PV) | De `Pedido.numero_pedido` |
| `codigo_vendedor_omie` | TEXT | ✓ | — | **Código Omie do vendedor** (join robusto) | De `Vendedor.codigo_omie` |
| `vendedor_nome_origem` | TEXT | ✗ | — | Nome como veio da Omie | De `Pedido.vendedor_nome` ou lookup |
| `vendedor_oficial` | TEXT | ✗ | — | Nome após resolução (igual ou redirecionado) | De `Vendedor.nome_planilha` |
| `mes_referencia` | TEXT | ✗ | — | Mês (1-12) | De parâmetro da sincronização |
| `ano_referencia` | INTEGER | ✗ | — | Ano (ex: 2026) | De parâmetro da sincronização |
| `data_venda` | DATE | ✓ | — | **Data da inclusão (dInc)** — data canonical do pedido | De `Pedido.data_pedido` (que vem de infoCadastro.dInc) |
| `cliente` | TEXT | ✓ | — | Nome do cliente | De `Pedido.cliente` (enriquecido) |
| `codigo_cliente` | TEXT | ✓ | — | Código Omie do cliente | De `Pedido.codigo_cliente` |
| `valor_pedido` | NUMERIC(14,2) | ✗ | 0 | Valor total (original + sequenciais) | De `Pedido.valor_total` (após merge) |
| `valor_pendente` | NUMERIC(14,2) | ✗ | 0 | Valor ainda não faturado | Calculado (por enquanto = 0) |
| `valor_comissao` | NUMERIC(14,2) | ✗ | 0 | Valor de comissão | Calculado (por enquanto = 0) |
| `status` | TEXT | ✗ | 'ATIVO' | ATIVO \| CANCELADO \| DELETADO | De `Venda.status` → `StatusPedido` |
| `tipo_registro` | TEXT | ✗ | 'NOVO' | NOVO \| ATUALIZADO \| EXCLUSAO_LOGICA | Detectado via hash delta |
| `tipo_registro_vendedor` | TEXT | ✗ | 'CORRENTE' | CORRENTE \| RECUPERADO \| DIVERGENCIA | De `Venda.tipo_registro_vendedor` |
| `auditoria_status` | TEXT | ✗ | 'APROVADO' | APROVADO \| DIVERGENTE \| REPROVADO \| NAO_ENCONTRADO | De `Venda.auditoria_status` |
| `divergencia_detalhe` | TEXT | ✓ | — | Detalhes de divergências encontradas | De `Venda.divergencia_detalhe` |
| `criado_em` | TIMESTAMPTZ | ✗ | NOW() | Timestamp de criação | Auto |
| `atualizado_em` | TIMESTAMPTZ | ✗ | NOW() | Timestamp de última atualização | Auto (trigger) |

**Estatísticas:**
- Registros inseridos por ciclo: 50-1000+ (depende do mês)
- Tamanho estimado: ~200 bytes/linha
- Crescimento: ~1-2 KB/mês por vendedor

---

### 2.2. TABELA: `vendedores`

**Descrição:** Catálogo de vendedores (fonte: Omie). Histórico temporal.

**Chave Primária:** `id` (UUID)
**Índice Único:** `codigo_omie` (código Omie é imutável)

#### Campos Completos:

| Coluna | Tipo | Nulo | Padrão | Descrição | Origem |
|---|---|---|---|---|---|
| `id` | UUID | ✗ | gen_random_uuid() | Chave primária | Auto |
| `codigo_omie` | TEXT | ✗ | — | **Código numérico (chave de negócio)** | De `ListarVendedores.codigo` |
| `nome_omie` | TEXT | ✗ | — | Nome exato como Omie retorna | De `ListarVendedores.nome` |
| `nome_exibicao` | TEXT | ✗ | — | Nome customizável para dashboard | Igual a `nome_omie` (pode ser editado manualmente) |
| `nome_planilha` | TEXT | ✓ | — | Nome normalizado (UPPERCASE, sem acento) | `sanitizer.normalize_name(nome_omie)` |
| `email` | TEXT | ✓ | — | Email de contato | De `ListarVendedores.email` |
| `comissao_percentual` | NUMERIC(5,4) | ✗ | 0 | % de comissão (ex: 0.0500 = 5%) | De `ListarVendedores.comissao / 100` |
| `avatar_url` | TEXT | ✓ | — | URL da foto/avatar | Customizável manualmente |
| `data_admissao` | DATE | ✗ | CURRENT_DATE | Data de entrada na empresa | `CURRENT_DATE` na inserção (ou manual) |
| `data_desligamento` | DATE | ✓ | — | Data de saída (NULL = ainda ativo) | Preenchido quando vendedor sai |
| `ativo` | BOOLEAN | ✗ | TRUE | Derivado: `data_desligamento IS NULL` | Trigger: `fn_sync_vendedor_ativo()` |
| `criado_em` | TIMESTAMPTZ | ✗ | NOW() | Timestamp de criação | Auto |
| `atualizado_em` | TIMESTAMPTZ | ✗ | NOW() | Timestamp de última atualização | Auto (trigger) |

**Estatísticas:**
- Registros: ~10-50 vendedores por empresa
- Tamanho: ~500 bytes/registro
- Crescimento: Praticamente zero (INSERT-ONLY para novos)

---

### 2.3. TABELA: `metas_globais`

**Descrição:** Meta mensal global da empresa (não por vendedor).

**Chave Primária:** `id` (UUID)
**Índice Único:** `(mes, ano)` (uma meta por mês)

#### Campos Completos:

| Coluna | Tipo | Nulo | Padrão | Descrição |
|---|---|---|---|---|
| `id` | UUID | ✗ | gen_random_uuid() | Chave primária |
| `mes` | INTEGER | ✗ | — | Mês (1-12) |
| `ano` | INTEGER | ✗ | — | Ano (ex: 2026) |
| `valor_meta` | NUMERIC(15,2) | ✗ | — | Valor total que empresa precisa vender |
| `observacao` | TEXT | ✓ | — | Notas sobre a meta |
| `criado_em` | TIMESTAMPTZ | ✗ | NOW() | Timestamp de criação |
| `atualizado_em` | TIMESTAMPTZ | ✗ | NOW() | Timestamp de última atualização |

**Exemplo:**
```
mes=3, ano=2026, valor_meta=25000000.00, observacao="Meta março 2026"
```

---

### 2.4. TABELA: `logs_importacao`

**Descrição:** Resumo de cada ciclo de sincronização (legado, simplificado).

**Chave Primária:** `id` (UUID)

#### Campos Completos:

| Coluna | Tipo | Nulo | Padrão | Descrição |
|---|---|---|---|---|
| `id` | UUID | ✗ | gen_random_uuid() | Chave primária |
| `run_id` | TEXT | ✓ | — | ID da execução |
| `mes_referencia` | TEXT | ✓ | — | Mês processado |
| `ano_referencia` | INTEGER | ✓ | — | Ano processado |
| `total_pedidos` | INTEGER | ✗ | 0 | Total de pedidos Omie |
| `total_vendas` | INTEGER | ✗ | 0 | Total de vendas criadas |
| `total_erros` | INTEGER | ✗ | 0 | Erros encontrados |
| `status` | TEXT | ✗ | 'PROCESSANDO' | PROCESSANDO \| SUCESSO \| ERRO_PARCIAL \| ERRO |
| `mensagem` | TEXT | ✓ | — | Mensagem detalhada (se erro) |
| `criado_em` | TIMESTAMPTZ | ✗ | NOW() | Timestamp |

---

### 2.5. TABELA: `sync_execucoes`

**Descrição:** Rastreamento de cada ciclo de sincronização (observabilidade).

**Chave Primária:** `id` (UUID)
**Índice Único:** `run_id` (identificador da execução)

#### Campos Completos:

| Coluna | Tipo | Nulo | Padrão | Descrição |
|---|---|---|---|---|
| `id` | UUID | ✗ | gen_random_uuid() | Chave primária |
| `run_id` | TEXT | ✗ | — | **ID único da execução** (UUID v4 gerado) |
| `mes_referencia` | INTEGER | ✗ | — | Mês processado |
| `ano_referencia` | INTEGER | ✗ | — | Ano processado |
| `status` | TEXT | ✗ | 'INICIADA' | INICIADA \| EM_PROGRESSO \| CONCLUIDA \| FALHA \| PARCIAL |
| `inicio` | TIMESTAMPTZ | ✗ | — | Timestamp de início |
| `fim` | TIMESTAMPTZ | ✓ | — | Timestamp de fim |
| `duracao_segundos` | NUMERIC(10,3) | ✓ | — | Tempo total em segundos |
| `total_pedidos_omie` | INTEGER | ✗ | 0 | Total retornado pela Omie |
| `novos` | INTEGER | ✗ | 0 | Registros novos inseridos |
| `atualizados` | INTEGER | ✗ | 0 | Registros atualizados (delta) |
| `cancelados` | INTEGER | ✗ | 0 | Pedidos cancelados |
| `descartados` | INTEGER | ✗ | 0 | Pedidos descartados (erros) |
| `erros` | INTEGER | ✗ | 0 | Erros encontrados |
| `taxa_sucesso` | NUMERIC(5,4) | ✓ | — | Taxa: (total_pedidos - descartados) / total_pedidos |
| `criado_em` | TIMESTAMPTZ | ✗ | NOW() | Timestamp |

---

### 2.6. TABELA: `sync_etapas`

**Descrição:** Rastreamento de cada etapa dentro de uma execução.

**Chave Primária:** `id` (UUID)

#### Campos Completos:

| Coluna | Tipo | Nulo | Padrão | Descrição |
|---|---|---|---|---|
| `id` | UUID | ✗ | gen_random_uuid() | Chave primária |
| `run_id` | TEXT | ✗ | — | Referência à execução pai |
| `nome` | TEXT | ✗ | — | Nome da etapa (ex: "carregar_vendedores", "processar_dados") |
| `inicio` | TIMESTAMPTZ | ✗ | — | Timestamp de início |
| `fim` | TIMESTAMPTZ | ✓ | — | Timestamp de fim |
| `duracao_segundos` | NUMERIC(10,3) | ✓ | — | Tempo em segundos |
| `status` | TEXT | ✗ | 'EM_PROGRESSO' | EM_PROGRESSO \| CONCLUIDA \| FALHA |
| `detalhe` | TEXT | ✓ | — | Mensagem detalhada (se erro) |
| `registros_processados` | INTEGER | ✗ | 0 | Registros processados nesta etapa |
| `criado_em` | TIMESTAMPTZ | ✗ | NOW() | Timestamp |

**Etapas padrão:**
1. `carregar_vendedores` — busca vendedores Omie
2. `buscar_omie` — busca pedidos Omie
3. `carregar_hashes` — carrega estado anterior
4. `processar_dados` — aplica regras de negócio
5. `persistir_supabase` — upsert e deletados
6. `atualizar_cache_local` — atualiza SQLite cache

---

### 2.7. TABELA: `sync_erros`

**Descrição:** Classificação de erros encontrados durante sincronização.

**Chave Primária:** `id` (UUID)

#### Campos Completos:

| Coluna | Tipo | Nulo | Padrão | Descrição |
|---|---|---|---|---|
| `id` | UUID | ✗ | gen_random_uuid() | Chave primária |
| `run_id` | TEXT | ✗ | — | Referência à execução |
| `categoria` | TEXT | ✗ | — | INTEGRACAO \| NEGOCIO \| INFRAESTRUTURA \| DESCONHECIDO |
| `subcategoria` | TEXT | ✗ | — | Ex: OMIE_TIMEOUT, PV_INVALIDO, VENDEDOR_NAO_ENCONTRADO |
| `mensagem` | TEXT | ✗ | — | Descrição do erro |
| `contexto` | JSONB | ✓ | — | Contexto adicional em JSON |
| `pv` | TEXT | ✓ | — | PV afetado (se aplicável) |
| `vendedor` | TEXT | ✓ | — | Vendedor afetado (se aplicável) |
| `recuperavel` | BOOLEAN | ✗ | TRUE | Se o erro é recuperável |
| `timestamp` | TIMESTAMPTZ | ✗ | NOW() | Timestamp do erro |
| `criado_em` | TIMESTAMPTZ | ✗ | NOW() | Timestamp |

**Subcategorias comuns:**
- `PV_INVALIDO` — Número do pedido vazio ou inválido
- `VALOR_ZERO` — Pedido com valor 0 e não cancelado
- `VENDEDOR_NAO_ENCONTRADO` — codigo_omie não encontrado em vendedores
- `DADOS_INSUFICIENTES` — Dados obrigatórios faltando
- `OMIE_TIMEOUT` — Timeout na API Omie
- `OMIE_RATE_LIMIT` — HTTP 425/429

---

### 2.8. TABELA: `sync_checkpoints`

**Descrição:** Checkpoints para retomar em caso de falha (permite paginação interrompida).

**Chave Primária:** `chave` (TEXT)

#### Campos Completos:

| Coluna | Tipo | Nulo | Padrão | Descrição |
|---|---|---|---|---|
| `chave` | TEXT | ✗ | — | `{ano}_{mes:02d}` (ex: "2026_03") |
| `mes` | INTEGER | ✗ | — | Mês |
| `ano` | INTEGER | ✗ | — | Ano |
| `ultimo_run_id` | TEXT | ✓ | — | Último run_id que atualizou este checkpoint |
| `ultima_pagina` | INTEGER | ✗ | 0 | Última página processada com sucesso |
| `atualizado_em` | TIMESTAMPTZ | ✗ | NOW() | Timestamp |

---

## PARTE 3: MAPEAMENTO COMPLETO (FLUXO DE DADOS)

```
┌──────────────────────────────────────────────────────────────────────────┐
│                    FLUXO COMPLETO DE SINCRONIZAÇÃO                        │
└──────────────────────────────────────────────────────────────────────────┘

PASSO 1: CARREGAR VENDEDORES
──────────────────────────────
Omie API: ListarVendedores
    ↓
Parsing: OmieClient.listar_vendedores()
    ├─ codigo → Vendedor.codigo_omie ✓
    ├─ nome → Vendedor.nome_omie ✓
    ├─ nome → Vendedor.nome_planilha (normalizado) ✓
    ├─ email → Vendedor.email ✓
    ├─ comissao/100 → Vendedor.comissao_percentual ✓
    └─ inativo → Vendedor.ativo ✓
    ↓
Supabase: INSERT INTO vendedores (codigo_omie, nome_omie, ...)
    └─ ON CONFLICT (codigo_omie): ignora (preserva dados manuais)

CAMPOS ENVIADOS:
{
  "codigo_omie": "10262359893",
  "nome_omie": "João da Silva",
  "nome_exibicao": "João da Silva",
  "nome_planilha": "JOAO DA SILVA",
  "email": "joao@acosvital.com.br",
  "comissao_percentual": 0.05,
  "data_admissao": "2026-04-02",
  "data_desligamento": null
}


PASSO 2: BUSCAR CLIENTES (com cache TTL)
─────────────────────────────────────────
Omie API: ListarClientes
    ↓
Parsing: OmieClient.listar_clientes()
    ├─ codigo_cliente_omie → chave
    ├─ razao_social/nome_fantasia → valor
    └─ Cacheado em: data/omie_cache/clientes.json
    ↓
Mapa interno: { "5001": "Empresa XYZ Ltda" }


PASSO 3: BUSCAR PEDIDOS (com cache TTL)
────────────────────────────────────────
Omie API: ListarPedidos (mes, ano) + Sequenciais retroativos
    ↓
Parsing: OmieClient._baixar_todos_pedidos()
    ├─ cabecalho.numero_pedido → clean_pv
    ├─ infoCadastro.dInc → normalize_date ✓ (ÚNICA FONTE)
    ├─ infoCadastro.cancelado/cabecalho.cancelado/status_pedido → bool
    ├─ informacoes_adicionais.codVend → codigo_vendedor
    ├─ cabecalho.codigo_cliente → codigo_cliente
    ├─ total_pedido.valor_total_pedido → valor_total
    └─ cabecalho.sequencial → agrupa com original (se existe)
    ↓
Agregação: original + sequenciais
    └─ valor_final = original + Σ(sequenciais)
    ↓
Cacheado em: data/omie_cache/omie_{ano}_{mes:02d}.json


PASSO 4: ENRIQUECER PEDIDOS COM VENDEDORES
────────────────────────────────────────────
Mapa de vendedores: { codigo_omie → Vendedor }
    ├─ codigo_vendedor (do pedido) → lookup vendedor
    ├─ vendedor.nome_planilha → Pedido.vendedor_nome
    └─ Se não encontrado → erro VENDEDOR_NAO_ENCONTRADO (descartado)
    ↓
Enriquecer clientes: { codigo_cliente → razao_social }
    ├─ codigo_cliente (do pedido) → lookup cliente
    └─ Se não encontrado → usa codigo_cliente como fallback


PASSO 5: APLICAR REGRAS DE NEGÓCIO
──────────────────────────────────
BusinessRulesEngine.processar() em cada Pedido:

✓ VALIDAÇÃO dInc:
    └─ dInc deve pertencer a mes/ano solicitado
    └─ Se não: descartado (erro DADOS_INSUFICIENTES)

✓ VALIDAÇÃO VALOR:
    └─ Se valor==0 e não cancelado: descartado
    └─ Se cancelado (qualquer valor): status=CANCELADO, auditoria=REPROVADO

✓ VALIDAÇÃO VENDEDOR:
    └─ Se código_vendedor não encontrado em mapa: descartado

✓ TIPO REGISTRO VENDEDOR:
    └─ Se nome_origem ≠ nome_oficial: tipo=RECUPERADO (redirecionado)
    └─ Senão: tipo=CORRENTE

✓ Resultado: Venda (completa) ou None + ErroClassificado


PASSO 6: DETECTAR DELTA (NOVO vs ATUALIZADO)
─────────────────────────────────────────────
Para cada Venda:
    ├─ Calcular: hash_linha = MD5(pv|codigo_omie|valor|status|auditoria|data_venda)
    ├─ Buscar hash_existente do banco (por id_unico_linha)
    └─ Comparar:
        ├─ hash_existente == null → NOVO
        ├─ hash_existente ≠ hash_atual → ATUALIZADO
        └─ hash_existente == hash_atual → INALTERADO (protegido, não upserta)


PASSO 7: CALCULAR DELETADOS (exclusão lógica)
──────────────────────────────────────────────
⚠️ APENAS SE download_completo=True:
    ├─ IDs no banco que NÃO estão em pvs_processados
    └─ Marca-os com: status=DELETADO, tipo_registro=EXCLUSAO_LOGICA

✓ SE download incompleto:
    └─ Suspenso (evita marcar como deletado o que não foi baixado)


PASSO 8: UPSERT NO SUPABASE
───────────────────────────
Venda.to_dict() com todos os campos:

{
  "id_unico_linha": "10262359893_2026_3_12345",
  "pv": "12345",
  "codigo_vendedor_omie": "10262359893",
  "codigo_cliente": "5001",
  "vendedor_nome_origem": "João da Silva",
  "vendedor_oficial": "JOAO DA SILVA",
  "mes_referencia": "3",
  "ano_referencia": 2026,
  "data_venda": "2026-03-20",
  "cliente": "Empresa XYZ Ltda",
  "valor_pedido": 15000.50,
  "valor_pendente": 0.0,
  "valor_comissao": 0.0,
  "status": "ATIVO",
  "tipo_registro": "NOVO",
  "tipo_registro_vendedor": "CORRENTE",
  "auditoria_status": "APROVADO",
  "divergencia_detalhe": null,
  "run_id": "uuid-da-execucao",
  "_hash": "a3c4e5f9..."
}

Operação: UPSERT ON CONFLICT (id_unico_linha)
    ├─ Lotes de 200 registros
    └─ Retry automático se falha


PASSO 9: REGISTRAR EXECUÇÃO E ETAPAS
──────────────────────────────────────
Supabase:

sync_execucoes
    ├─ run_id, mes, ano, status, duracao_segundos
    ├─ novos, atualizados, cancelados, descartados
    └─ taxa_sucesso

sync_etapas (uma por etapa)
    ├─ run_id, nome, duracao_segundos, registros_processados
    └─ status (CONCLUIDA ou FALHA)

sync_erros (todos os erros encontrados)
    ├─ run_id, categoria, subcategoria, mensagem
    ├─ pv, vendedor (contexto)
    └─ recuperavel
```

---

## PARTE 4: FILTROS E VALIDAÇÕES APLICADOS

### 4.1. Blacklist de Vendedores (Silent Discard)

Aplicado em `DataProcessor.processar_pedidos()`:

```python
_VENDEDORES_BLOQUEADOS = frozenset({
    "EUVERALDO OLIVEIRA DE SOUZA",
    "JOANES OLIVEIRA",
    "ACOS VITAL"
})
```

**Efeito:** Pedidos desses vendedores são descartados SILENCIOSAMENTE (sem entrada em sync_erros).

---

### 4.2. Validações de Descarte (com Erro Registrado)

| Condição | Erro | Recuperável | Ação |
|---|---|---|---|
| PV inválido/vazio | `PV_INVALIDO` | NÃO | Descarta pedido |
| dInc fora do período | `DADOS_INSUFICIENTES` | NÃO | Descarta pedido |
| Valor==0 (não cancelado) | `DADOS_INSUFICIENTES` | NÃO | Descarta pedido |
| Vendedor não encontrado | `VENDEDOR_NAO_ENCONTRADO` | NÃO | Descarta pedido |
| Sequencial sem original | — | — | Ignora (silencioso) |
| Omie timeout | `OMIE_TIMEOUT` | SIM | Retenta; se 3x falha, marca download=incompleto |
| HTTP 425 | `OMIE_RATE_LIMIT` | SIM | Backoff 10/20/40s; retenta |

---

### 4.3. Regras de Sequenciais

**Período Atual (não retroativo):**
- Query: `filtrar_por_data_de/ate` = mês/ano solicitado
- Sequenciais SEM original neste período → ignorados (pertencem a outro mês)
- Sequenciais COM original → somam ao original

**Período Retroativo:**
- Query 1: Original no período alvo
- Query 2 (extra): Sequenciais criados após período alvo (até hoje)
- Sequenciais COM original no período alvo → somam ao original
- Sequenciais de PVs que NÃO estão no período alvo → ignorados

---

## PARTE 5: OBSERVABILIDADE & AUDITORIA

### 5.1. Campos de Rastreamento

Cada Venda carrega:
- `run_id`: Identificador único da execução
- `_hash`: MD5 para detecção de mudanças
- `criado_em`: TIMESTAMPTZ de criação
- `atualizado_em`: TIMESTAMPTZ de última mudança (trigger)

### 5.2. Histórico de Execuções

```sql
-- Últimas 10 execuções
SELECT run_id, mes_referencia, ano_referencia, status, duracao_segundos,
       novos, atualizados, descartados, taxa_sucesso
FROM sync_execucoes
ORDER BY inicio DESC
LIMIT 10;
```

### 5.3. Erros por Execução

```sql
-- Erros da última execução
SELECT categoria, subcategoria, COUNT(*) as qtd, pv, vendedor
FROM sync_erros
WHERE run_id = (SELECT run_id FROM sync_execucoes ORDER BY inicio DESC LIMIT 1)
GROUP BY categoria, subcategoria;
```

---

## PARTE 6: CACHE LOCAL (SQLite)

### 6.1. Estrutura

**Caminho:** `data/sentinel_cache/cache_YYYY_MM.db` (um DB por mês)
**Bloqueio:** `data/sentinel_cache/locks.db`

### 6.2. Schema SQLite

```sql
CREATE TABLE linhas_processadas (
    id_linha        TEXT PRIMARY KEY,
    hash_linha      TEXT,
    vendedor        TEXT,
    run_id          TEXT,
    data_envio      TIMESTAMPTZ
);
```

### 6.3. Propósito

- **Offline resilience:** Se Supabase cair, cache local preserva hashes
- **Delta base:** Usado como fallback se Supabase não responde
- **Sincronização:** Atualizado após upsert bem-sucedido

---

## PARTE 7: CONFIGURAÇÕES & VARIÁVEIS DE AMBIENTE

### 7.1. Omie API

```env
OMIE_APP_KEY=seu-app-key-aqui
OMIE_APP_SECRET=seu-app-secret-aqui
OMIE_BASE_URL=https://app.omie.com.br/api/v1/produtos/pedido/
OMIE_TIMEOUT=30
OMIE_MAX_RETRIES=3
OMIE_PAGE_SIZE=100
OMIE_RATE_LIMIT_SLEEP=1.0
OMIE_CACHE_TTL_SECONDS=3600
```

### 7.2. Supabase

```env
SUPABASE_URL=https://seu-projeto.supabase.co
SUPABASE_KEY=sua-anon-key-aqui
BATCH_SIZE=200
```

### 7.3. SQLite Cache

```env
SENTINEL_CACHE_DIR=data/sentinel_cache
POLL_LOCK_TTL_SECONDS=300
```

---

## PARTE 8: EXEMPLO PRÁTICO COMPLETO

### Cenário: Sincronizar março/2026

```
ENTRADA: mes=3, ano=2026
──────────────────────────────────────────────────────────

ETAPA 1: Carregar vendedores
  ↓ Omie API: ListarVendedores()
  ↓ Resultado: 15 vendedores ativos
  └→ Mapa: { "10262359893": Vendedor(...), ... }

ETAPA 2: Buscar clientes
  ↓ Omie API: ListarClientes()
  ↓ Resultado: 243 clientes
  ├→ Cache atualizado
  └→ Mapa: { "5001": "Empresa XYZ", ... }

ETAPA 3: Buscar pedidos (março)
  ↓ Omie API: ListarPedidos(
        filtrar_por_data_de="01/03/2026",
        filtrar_por_data_ate="31/03/2026"
      )
  ├─ Query 1: Originais em março → 87 pedidos
  ├─ Sequenciais em março → 12 pedidos (somam com originais)
  ├─ Verificação retroativa? (mar < agora?) → SIM, dezembro existe
  ├─ Query 2: Sequenciais após março → 3 extras (somam com jan/fev)
  └─ Total processado: ~87 originais únicos (alguns com sequenciais)

ETAPA 4: Carregar hashes antigos
  ↓ Supabase: SELECT id_unico_linha, _hash FROM vendas WHERE mes=3 AND ano=2026
  ↓ Resultado: 82 registros com hashes conhecidos
  └→ Δ novo potencial: 87 - 82 = 5 novos

ETAPA 5: Processar dados
  ├─ Validar cada pedido:
  │  ├─ PV válido? ✓
  │  ├─ dInc em março? ✓
  │  ├─ Vendedor encontrado? ✓ (se não: descarta)
  │  ├─ Valor > 0 ou cancelado? ✓
  │  └─ Aplicar regras (status, tipo_registro_vendedor)
  │
  ├─ Blacklist:
  │  ├─ PV 12340 (ACOS VITAL) → descartado silenciosamente
  │  └─ Resto segue
  │
  ├─ Detectar delta:
  │  ├─ Hash novo vs hash_antigo
  │  ├─ NOVO: 5 registros
  │  ├─ ATUALIZADO: 2 registros (preço mudou)
  │  └─ INALTERADO: 80 registros (protegidos)
  │
  ├─ Erros encontrados:
  │  ├─ PV 12500: VENDEDOR_NAO_ENCONTRADO
  │  ├─ PV 12501: DADOS_INSUFICIENTES (valor=0, não cancelado)
  │  └─ Total: 2 erros

ETAPA 6: Calcular deletados
  ├─ IDs no banco (março): {uid_1, uid_2, ..., uid_82}
  ├─ IDs processados (Omie): {uid_1, uid_2, ..., uid_85} (menos 2 erros)
  ├─ Download completo? SIM
  ├─ Diferencça: 1 registro (uid_80 não veio → foi deletado na Omie)
  └─ Ação: status=DELETADO

ETAPA 7: Persistir Supabase
  ├─ UPSERT vendas:
  │  ├─ Novos: 5
  │  ├─ Atualizados: 2
  │  ├─ Lotes de 200: [7 registros processados]
  │  └─ Sucesso: 7, Falha: 0
  │
  ├─ Marcar deletados: 1 registro
  │
  └─ Sucesso total: 8/87 operações (delta)

ETAPA 8: Atualizar cache local
  ├─ SQLite: cache_2026_03.db
  ├─ INSERT/UPDATE: 7 registros
  └─ DELETE: 1 registro

ETAPA 9: Salvar checkpoint
  ├─ chave="2026_03"
  ├─ ultima_pagina=5 (se paginado)
  └─ atualizado_em=2026-04-02T15:35:22Z

ETAPA 10: Registrar execução
  ├─ sync_execucoes:
  │  ├─ run_id: "7f8a9c1d-2e3f-4a5b-6c7d-8e9f0a1b2c3d"
  │  ├─ status: CONCLUIDA
  │  ├─ duracao: 45.230 segundos
  │  ├─ total_pedidos_omie: 87
  │  ├─ novos: 5
  │  ├─ atualizados: 2
  │  ├─ cancelados: 0
  │  ├─ descartados: 2
  │  └─ taxa_sucesso: 0.9770
  │
  ├─ sync_etapas: [10 registros, um por etapa]
  │  ├─ carregar_vendedores: 0.150s, 15 registros
  │  ├─ buscar_omie: 12.340s, 87 registros
  │  ├─ carregar_hashes: 0.280s, 82 registros
  │  ├─ processar_dados: 5.120s, 85 válidos
  │  ├─ persistir_supabase: 3.450s, 7 upserts
  │  └─ ... (resto)
  │
  └─ sync_erros: [2 registros]
     ├─ NEGOCIO | VENDEDOR_NAO_ENCONTRADO | pv=12500 | recuperavel=false
     └─ NEGOCIO | DADOS_INSUFICIENTES | pv=12501 | recuperavel=false

SAÍDA:
──────
✓ Sincronização concluída
  ├─ 7 registros afetados (5 novos + 2 atualizados)
  ├─ 1 deletado (exclusão lógica)
  ├─ 2 erros registrados
  └─ Taxa sucesso: 97.7%
```

---

## RESUMO: DADOS ENVIADOS AO BANCO

### Via UPSERT (tabela `vendas`):

**Campos: 20 colunas**
1. id_unico_linha
2. pv
3. codigo_vendedor_omie
4. codigo_cliente
5. vendedor_nome_origem
6. vendedor_oficial
7. mes_referencia
8. ano_referencia
9. data_venda ← **dInc (campo crítico)**
10. cliente
11. valor_pedido ← **original + sequenciais (agregado)**
12. valor_pendente
13. valor_comissao
14. status
15. tipo_registro
16. tipo_registro_vendedor
17. auditoria_status
18. divergencia_detalhe
19. run_id
20. _hash

### Via INSERT/UPDATE (tabelas de observabilidade):

**sync_execucoes:** run_id, mes, ano, status, duracao, totais
**sync_etapas:** run_id, nome, duracao, registros_processados
**sync_erros:** run_id, categoria, subcategoria, mensagem, pv, vendedor
**sync_checkpoints:** chave, mes, ano, ultima_pagina

---

## CONTATO & SUPORTE

Para dúvidas específicas sobre mapeamento de campos ou sincronização, consulte:
- `src/infrastructure/omie/client.py` — Extraction
- `src/domain/rules.py` — Business logic
- `src/application/sync_service.py` — Orchestration
- `sql/schema.sql` — Database schema
