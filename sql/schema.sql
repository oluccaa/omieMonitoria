-- =============================================================================
-- AcosVital Sentinel v2 — Schema Completo
-- Arquitetura: Omie-first, histórico temporal, meta global rateada
--
-- MODELO CENTRAL:
--   • vendedores.data_admissao / data_desligamento → ativo_no_mes calculado
--   • metas_globais → meta da empresa por mês (não por vendedor)
--   • meta_individual = meta_global / fn_count_vendedores_ativos(mes, ano)
--   • vendas.codigo_vendedor_omie → join robusto por código Omie (não nome)
--
-- ORDEM DE EXECUÇÃO:
--   1. Extensões
--   2. Limpeza
--   3. Tabelas core
--   4. Tabelas de observabilidade
--   5. Funções SQL
--   6. Triggers
--   7. Índices
--   8. Views
--   9. RLS
-- =============================================================================


-- =============================================================================
-- 1. EXTENSÕES
-- =============================================================================
CREATE EXTENSION IF NOT EXISTS "pgcrypto";


-- =============================================================================
-- 2. LIMPEZA
-- Derruba na ordem correta (dependentes primeiro)
-- =============================================================================

-- Views (não têm dependentes de FK, mas referência indireta)
DROP VIEW IF EXISTS public.view_kpis_globais_vendas_historico          CASCADE;
DROP VIEW IF EXISTS public.view_ranking_vendedores_detalhado_historico CASCADE;
DROP VIEW IF EXISTS public.vw_comparativo_mensal                       CASCADE;
DROP VIEW IF EXISTS public.vw_saude_sistema                            CASCADE;
DROP VIEW IF EXISTS public.vw_ultima_execucao                          CASCADE;
DROP VIEW IF EXISTS public.vw_historico_vendedor                       CASCADE;
DROP VIEW IF EXISTS public.vw_historico_empresa                        CASCADE;
DROP VIEW IF EXISTS public.vw_ranking_historico                        CASCADE;
DROP VIEW IF EXISTS public.vw_ranking_vendedores                       CASCADE;
DROP VIEW IF EXISTS public.vw_kpi_global                               CASCADE;
DROP VIEW IF EXISTS public.vw_totais_empresa                           CASCADE;
DROP VIEW IF EXISTS public.vw_progresso_meta                           CASCADE;
DROP VIEW IF EXISTS public.vw_erros_resumo                             CASCADE;
DROP VIEW IF EXISTS public.vw_mes_anterior                             CASCADE;
DROP VIEW IF EXISTS public.vw_resumo_vendas                            CASCADE;

-- Funções (antes das tabelas que dependem delas)
DROP FUNCTION IF EXISTS public.fn_set_atualizado_em()                              CASCADE;
DROP FUNCTION IF EXISTS public.fn_sync_vendedor_ativo()                            CASCADE;
DROP FUNCTION IF EXISTS public.fn_vendedor_ativo_no_mes(UUID, INTEGER, INTEGER)    CASCADE;
DROP FUNCTION IF EXISTS public.fn_count_vendedores_ativos(INTEGER, INTEGER)        CASCADE;
DROP FUNCTION IF EXISTS public.fn_meta_individual_no_mes(INTEGER, INTEGER)         CASCADE;
DROP FUNCTION IF EXISTS public.fn_vendedores_do_mes(INTEGER, INTEGER)              CASCADE;

-- Tabelas core (dependentes primeiro)
DROP TABLE IF EXISTS public.vendas              CASCADE;
DROP TABLE IF EXISTS public.metas_globais       CASCADE;
DROP TABLE IF EXISTS public.metas_mensais       CASCADE;  -- tabela legada removida
DROP TABLE IF EXISTS public.logs_importacao     CASCADE;
DROP TABLE IF EXISTS public.vendedores          CASCADE;

-- Tabelas de observabilidade
DROP TABLE IF EXISTS public.sync_erros          CASCADE;
DROP TABLE IF EXISTS public.sync_etapas         CASCADE;
DROP TABLE IF EXISTS public.sync_execucoes      CASCADE;
DROP TABLE IF EXISTS public.sync_checkpoints    CASCADE;

-- Tabelas legadas de v1
DROP TABLE IF EXISTS public.process_errors      CASCADE;
DROP TABLE IF EXISTS public.process_logs        CASCADE;
DROP TABLE IF EXISTS public.process_steps       CASCADE;
DROP TABLE IF EXISTS public.process_runs        CASCADE;


-- =============================================================================
-- 3. TABELAS CORE
-- =============================================================================

-- -----------------------------------------------------------------------------
-- 3.1 VENDEDORES
--
-- Modelo temporal: data_admissao + data_desligamento define em quais meses
-- o vendedor estava ativo. Queries históricas respeitam esse período.
--
-- codigo_omie: chave de negócio imutável (vem da Omie, nunca muda)
-- nome_omie:   nome exato como a Omie retorna
-- nome_exibicao: customizável para dashboard
-- nome_planilha: nome normalizado (uppercase, sem acento) — mantido para
--               compatibilidade de join com vendas.vendedor_oficial
-- ativo: mantido por trigger; TRUE enquanto data_desligamento IS NULL
-- -----------------------------------------------------------------------------
CREATE TABLE public.vendedores (
    id                   UUID          PRIMARY KEY DEFAULT gen_random_uuid(),

    -- Chave de negócio — imutável, vem do Omie
    codigo_omie          TEXT          NOT NULL UNIQUE,

    -- Nomes
    nome_omie            TEXT          NOT NULL,               -- exato da Omie
    nome_exibicao        TEXT          NOT NULL,               -- customizável
    nome_planilha        TEXT,                                 -- normalizado (sem acento, uppercase)

    -- Dados complementares do endpoint /geral/vendedores/
    email                TEXT,
    comissao_percentual  NUMERIC(5,4)  NOT NULL DEFAULT 0,
    avatar_url           TEXT,

    -- Temporal: define em quais meses o vendedor estava ativo
    -- data_desligamento NULL = ainda na empresa (ativo)
    data_admissao        DATE          NOT NULL DEFAULT CURRENT_DATE,
    data_desligamento    DATE,

    -- Mantido sincronizado via trigger fn_sync_vendedor_ativo
    -- TRUE enquanto data_desligamento IS NULL
    ativo                BOOLEAN       NOT NULL DEFAULT TRUE,

    -- Auditoria
    criado_em            TIMESTAMPTZ   NOT NULL DEFAULT NOW(),
    atualizado_em        TIMESTAMPTZ   NOT NULL DEFAULT NOW(),

    -- data_desligamento nunca pode ser anterior à admissão
    CONSTRAINT chk_datas_validas
        CHECK (data_desligamento IS NULL OR data_desligamento >= data_admissao)
);

COMMENT ON TABLE  public.vendedores                  IS 'Catálogo de vendedores. Fonte oficial: Omie /api/v1/geral/vendedores/. Histórico por data_admissao/data_desligamento.';
COMMENT ON COLUMN public.vendedores.codigo_omie      IS 'Código numérico do vendedor no Omie. Chave de negócio imutável. Ex: "10262359893".';
COMMENT ON COLUMN public.vendedores.data_admissao    IS 'Data de entrada na empresa (ou primeira data de sync conhecida).';
COMMENT ON COLUMN public.vendedores.data_desligamento IS 'Data de saída. NULL = ativo. Define historicamente em quais meses compõe o rateio de meta.';
COMMENT ON COLUMN public.vendedores.ativo            IS 'Derivado de data_desligamento via trigger. Não editar diretamente.';


-- -----------------------------------------------------------------------------
-- 3.2 METAS GLOBAIS MENSAIS
--
-- Uma linha por mês. A meta é da empresa, não do vendedor.
-- Meta individual = valor_meta / fn_count_vendedores_ativos(mes, ano)
--
-- Isso garante que:
--   - Meses com menos vendedores → meta individual maior
--   - Meses com mais vendedores → meta individual menor
--   - O rateio usa apenas os vendedores que estavam ativos NAQUELE mês
-- -----------------------------------------------------------------------------
CREATE TABLE public.metas_globais (
    id            UUID          PRIMARY KEY DEFAULT gen_random_uuid(),
    mes           INTEGER       NOT NULL CHECK (mes BETWEEN 1 AND 12),
    ano           INTEGER       NOT NULL CHECK (ano >= 2020),
    valor_meta    NUMERIC(15,2) NOT NULL CHECK (valor_meta > 0),
    observacao    TEXT,
    criado_em     TIMESTAMPTZ   NOT NULL DEFAULT NOW(),
    atualizado_em TIMESTAMPTZ   NOT NULL DEFAULT NOW(),

    UNIQUE (mes, ano)
);

COMMENT ON TABLE  public.metas_globais            IS 'Meta mensal global da empresa. UMA linha por mês. Meta individual = valor_meta / qtd_vendedores_ativos_no_mes.';
COMMENT ON COLUMN public.metas_globais.valor_meta IS 'Valor total que a empresa precisa vender. Ex: 25000000.00 para março/2026.';

-- Seed inicial — ajuste conforme necessário
INSERT INTO public.metas_globais (mes, ano, valor_meta, observacao)
VALUES (3, 2026, 25000000.00, 'Meta março 2026 — inserida na migração')
ON CONFLICT (mes, ano) DO NOTHING;


-- -----------------------------------------------------------------------------
-- 3.3 VENDAS (principal tabela de dados — source of truth do dashboard)
--
-- Mudanças em relação ao schema anterior:
--   + codigo_vendedor_omie: FK-like via código Omie (join robusto, sem depender de nome)
--   + id_unico_linha usa "{CODIGO_OMIE}_{ANO}_{MES}_{PV}" (código, não nome)
--   - logs_importacao FK removida (simplifica upsert; auditoria via run_id)
-- -----------------------------------------------------------------------------
CREATE TABLE public.vendas (
    id                      UUID          PRIMARY KEY DEFAULT gen_random_uuid(),

    -- Idempotência e rastreabilidade
    id_unico_linha          TEXT          NOT NULL UNIQUE,  -- "{CODIGO_OMIE}_{ANO}_{MES}_{PV}"
    _hash                   TEXT,                           -- MD5 para delta detection
    run_id                  TEXT,                           -- run_id da execução que criou/atualizou

    -- Identificação do pedido
    pv                      TEXT          NOT NULL,

    -- Vendedor — código Omie como referência primária de join
    codigo_vendedor_omie    TEXT,                           -- código Omie; join com vendedores.codigo_omie
    vendedor_nome_origem    TEXT          NOT NULL,         -- nome como veio da Omie
    vendedor_oficial        TEXT          NOT NULL,         -- após resolução; igual ou redirecionado

    -- Período
    mes_referencia          TEXT          NOT NULL CHECK (mes_referencia ~ '^([1-9]|1[0-2])$'),
    ano_referencia          INTEGER       NOT NULL CHECK (ano_referencia >= 2020),

    -- Dados do pedido
    data_venda              DATE,
    cliente                 TEXT,
    valor_pedido            NUMERIC(14,2) NOT NULL DEFAULT 0 CHECK (valor_pedido >= 0),
    valor_pendente          NUMERIC(14,2) NOT NULL DEFAULT 0,
    valor_comissao          NUMERIC(14,2) NOT NULL DEFAULT 0,

    -- Status do registro
    status                  TEXT          NOT NULL DEFAULT 'ATIVO'
                                CHECK (status IN ('ATIVO', 'CANCELADO', 'DELETADO')),

    -- Tipo de operação
    tipo_registro           TEXT          NOT NULL DEFAULT 'NOVO'
                                CHECK (tipo_registro IN ('NOVO', 'ATUALIZADO', 'EXCLUSAO_LOGICA')),

    -- Classificação de vínculo com vendedor
    tipo_registro_vendedor  TEXT          NOT NULL DEFAULT 'CORRENTE'
                                CHECK (tipo_registro_vendedor IN ('CORRENTE', 'RECUPERADO', 'DIVERGENCIA')),

    -- Resultado da auditoria Omie
    auditoria_status        TEXT          NOT NULL DEFAULT 'APROVADO'
                                CHECK (auditoria_status IN ('APROVADO', 'DIVERGENTE', 'REPROVADO', 'NAO_ENCONTRADO')),
    divergencia_detalhe     TEXT,

    -- Timestamps
    criado_em               TIMESTAMPTZ   NOT NULL DEFAULT NOW(),
    atualizado_em           TIMESTAMPTZ   NOT NULL DEFAULT NOW()
);

COMMENT ON COLUMN public.vendas.id_unico_linha       IS 'Idempotência: "{CODIGO_OMIE}_{ANO}_{MES}_{PV}". Permite upsert repetível.';
COMMENT ON COLUMN public.vendas.codigo_vendedor_omie IS 'Código Omie do vendedor. Join com vendedores.codigo_omie. Preferir este ao invés de join por nome.';
COMMENT ON COLUMN public.vendas._hash                IS 'MD5 do estado. Detecção de mudança sem comparar todos os campos.';


-- -----------------------------------------------------------------------------
-- 3.4 LOGS DE IMPORTAÇÃO (simplificado — sem referência a planilhas)
-- -----------------------------------------------------------------------------
CREATE TABLE public.logs_importacao (
    id                  UUID        PRIMARY KEY DEFAULT gen_random_uuid(),
    run_id              TEXT,
    mes_referencia      TEXT,
    ano_referencia      INTEGER,
    total_pedidos       INTEGER     NOT NULL DEFAULT 0,
    total_vendas        INTEGER     NOT NULL DEFAULT 0,
    total_erros         INTEGER     NOT NULL DEFAULT 0,
    status              TEXT        NOT NULL DEFAULT 'PROCESSANDO'
                            CHECK (status IN ('PROCESSANDO', 'SUCESSO', 'ERRO_PARCIAL', 'ERRO')),
    mensagem            TEXT,
    criado_em           TIMESTAMPTZ NOT NULL DEFAULT NOW()
);


-- -----------------------------------------------------------------------------
-- 3.5 CONFIGURAÇÕES
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS public.configuracoes (
    chave       TEXT        PRIMARY KEY,
    valor       TEXT        NOT NULL,
    descricao   TEXT,
    updated_at  TIMESTAMPTZ DEFAULT NOW()
);

INSERT INTO public.configuracoes (chave, valor, descricao) VALUES
    ('intervalo_atualizacao', '15',    'Intervalo em minutos entre sincronizações com a Omie'),
    ('exibir_valores',        'true',  'Exibir valores monetários no dashboard'),
    ('mes_referencia_ativo',  '',      'Mês de referência forçado (vazio = mês atual)')
ON CONFLICT (chave) DO NOTHING;


-- -----------------------------------------------------------------------------
-- 3.6 FRASES MOTIVACIONAIS
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS public.frases_motivacionais (
    id         INTEGER     GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    frase      TEXT        NOT NULL,
    autor      TEXT        DEFAULT 'Desconhecido',
    ativo      BOOLEAN     DEFAULT TRUE,
    criado_em  TIMESTAMPTZ DEFAULT NOW()
);


-- =============================================================================
-- 4. TABELAS DE OBSERVABILIDADE (sync_*)
-- =============================================================================

CREATE TABLE public.sync_execucoes (
    id                  UUID        PRIMARY KEY DEFAULT gen_random_uuid(),
    run_id              TEXT        NOT NULL UNIQUE,
    mes_referencia      INTEGER     NOT NULL,
    ano_referencia      INTEGER     NOT NULL,
    status              TEXT        NOT NULL DEFAULT 'INICIADA'
                            CHECK (status IN ('INICIADA', 'EM_PROGRESSO', 'CONCLUIDA', 'FALHA', 'PARCIAL')),
    inicio              TIMESTAMPTZ NOT NULL,
    fim                 TIMESTAMPTZ,
    duracao_segundos    NUMERIC(10,3),
    total_pedidos_omie  INTEGER     NOT NULL DEFAULT 0,
    novos               INTEGER     NOT NULL DEFAULT 0,
    atualizados         INTEGER     NOT NULL DEFAULT 0,
    cancelados          INTEGER     NOT NULL DEFAULT 0,
    descartados         INTEGER     NOT NULL DEFAULT 0,
    erros               INTEGER     NOT NULL DEFAULT 0,
    taxa_sucesso        NUMERIC(5,4),
    criado_em           TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE public.sync_etapas (
    id                    UUID        PRIMARY KEY DEFAULT gen_random_uuid(),
    run_id                TEXT        NOT NULL,
    nome                  TEXT        NOT NULL,
    inicio                TIMESTAMPTZ NOT NULL,
    fim                   TIMESTAMPTZ,
    duracao_segundos      NUMERIC(10,3),
    status                TEXT        NOT NULL DEFAULT 'EM_PROGRESSO'
                              CHECK (status IN ('EM_PROGRESSO', 'CONCLUIDA', 'FALHA')),
    detalhe               TEXT,
    registros_processados INTEGER     NOT NULL DEFAULT 0,
    criado_em             TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE public.sync_erros (
    id           UUID        PRIMARY KEY DEFAULT gen_random_uuid(),
    run_id       TEXT        NOT NULL,
    categoria    TEXT        NOT NULL
                     CHECK (categoria IN ('INTEGRACAO', 'NEGOCIO', 'INFRAESTRUTURA', 'DESCONHECIDO')),
    subcategoria TEXT        NOT NULL,
    mensagem     TEXT        NOT NULL,
    contexto     JSONB,
    pv           TEXT,
    vendedor     TEXT,
    recuperavel  BOOLEAN     NOT NULL DEFAULT TRUE,
    timestamp    TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    criado_em    TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE public.sync_checkpoints (
    chave         TEXT        PRIMARY KEY,   -- ex: "2026_03"
    mes           INTEGER     NOT NULL,
    ano           INTEGER     NOT NULL,
    ultimo_run_id TEXT,
    ultima_pagina INTEGER     NOT NULL DEFAULT 0,
    atualizado_em TIMESTAMPTZ NOT NULL DEFAULT NOW()
);


-- =============================================================================
-- 5. FUNÇÕES SQL
-- =============================================================================

-- -----------------------------------------------------------------------------
-- 5.1 Trigger: atualiza atualizado_em automaticamente
-- -----------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION public.fn_set_atualizado_em()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
BEGIN
    NEW.atualizado_em = NOW();
    RETURN NEW;
END;
$$;


-- -----------------------------------------------------------------------------
-- 5.2 Trigger: mantém vendedores.ativo sincronizado com data_desligamento
-- ativo = TRUE  → sem data de desligamento (ainda na empresa)
-- ativo = FALSE → tem data de desligamento (saiu)
-- -----------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION public.fn_sync_vendedor_ativo()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
BEGIN
    NEW.ativo := (NEW.data_desligamento IS NULL);
    RETURN NEW;
END;
$$;


-- -----------------------------------------------------------------------------
-- 5.3 Verifica se vendedor estava ativo em um mês/ano específico
--
-- Lógica: o vendedor estava ativo no mês se:
--   - Entrou (data_admissao) antes ou durante o mês  AND
--   - Saiu (data_desligamento) depois do início do mês  OR  ainda está na empresa
--
-- Exemplo:
--   admissao=2026-01-15, desligamento=2026-03-10
--   → ativo em jan=TRUE, fev=TRUE, mar=TRUE (saiu dia 10, que é >=01/03)
--   → ativo em abr=FALSE
-- -----------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION public.fn_vendedor_ativo_no_mes(
    p_vendedor_id UUID,
    p_mes         INTEGER,
    p_ano         INTEGER
) RETURNS BOOLEAN LANGUAGE plpgsql STABLE AS $$
DECLARE
    v_inicio_mes DATE := make_date(p_ano, p_mes, 1);
    v_fim_mes    DATE := (make_date(p_ano, p_mes, 1) + INTERVAL '1 month' - INTERVAL '1 day')::DATE;
BEGIN
    RETURN EXISTS (
        SELECT 1
        FROM public.vendedores v
        WHERE v.id = p_vendedor_id
          AND v.data_admissao <= v_fim_mes
          AND (v.data_desligamento IS NULL OR v.data_desligamento >= v_inicio_mes)
    );
END;
$$;

COMMENT ON FUNCTION public.fn_vendedor_ativo_no_mes IS
    'Retorna TRUE se o vendedor estava ativo durante o mês/ano informado. Respeita data_admissao e data_desligamento.';


-- -----------------------------------------------------------------------------
-- 5.4 Conta quantos vendedores estavam ativos em um mês/ano
-- Usado para dividir a meta global
-- -----------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION public.fn_count_vendedores_ativos(
    p_mes INTEGER,
    p_ano INTEGER
) RETURNS INTEGER LANGUAGE plpgsql STABLE AS $$
DECLARE
    v_inicio_mes DATE := make_date(p_ano, p_mes, 1);
    v_fim_mes    DATE := (make_date(p_ano, p_mes, 1) + INTERVAL '1 month' - INTERVAL '1 day')::DATE;
    v_count      INTEGER;
BEGIN
    SELECT COUNT(*)
    INTO v_count
    FROM public.vendedores v
    WHERE v.data_admissao <= v_fim_mes
      AND (v.data_desligamento IS NULL OR v.data_desligamento >= v_inicio_mes);

    RETURN COALESCE(v_count, 0);
END;
$$;

COMMENT ON FUNCTION public.fn_count_vendedores_ativos IS
    'Conta vendedores ativos no período. Considera data_admissao e data_desligamento historicamente.';


-- -----------------------------------------------------------------------------
-- 5.5 Calcula a meta individual do mês
-- Formula: meta_global / qtd_vendedores_ativos_no_mes
-- Retorna 0 se não houver meta cadastrada ou nenhum vendedor ativo
-- -----------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION public.fn_meta_individual_no_mes(
    p_mes INTEGER,
    p_ano INTEGER
) RETURNS NUMERIC LANGUAGE plpgsql STABLE AS $$
DECLARE
    v_meta_global NUMERIC;
    v_ativos      INTEGER;
BEGIN
    SELECT valor_meta
    INTO v_meta_global
    FROM public.metas_globais
    WHERE mes = p_mes AND ano = p_ano;

    IF v_meta_global IS NULL OR v_meta_global = 0 THEN
        RETURN 0;
    END IF;

    v_ativos := public.fn_count_vendedores_ativos(p_mes, p_ano);

    IF v_ativos = 0 THEN
        RETURN 0;
    END IF;

    RETURN ROUND(v_meta_global / v_ativos, 2);
END;
$$;

COMMENT ON FUNCTION public.fn_meta_individual_no_mes IS
    'Meta individual = meta_global_mes / qtd_ativos_no_mes. Historicamente correto: usa vendedores de CADA mês, não os de hoje.';


-- -----------------------------------------------------------------------------
-- 5.6 Retorna todos os vendedores ativos em um mês/ano (TABLE FUNCTION)
-- Usada pelas views para filtrar o conjunto correto sem depender de ativo=TRUE
-- -----------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION public.fn_vendedores_do_mes(
    p_mes INTEGER,
    p_ano INTEGER
) RETURNS TABLE (
    id                UUID,
    codigo_omie       TEXT,
    nome_omie         TEXT,
    nome_exibicao     TEXT,
    nome_planilha     TEXT,
    email             TEXT,
    avatar_url        TEXT,
    data_admissao     DATE,
    data_desligamento DATE
) LANGUAGE plpgsql STABLE AS $$
DECLARE
    v_inicio_mes DATE := make_date(p_ano, p_mes, 1);
    v_fim_mes    DATE := (make_date(p_ano, p_mes, 1) + INTERVAL '1 month' - INTERVAL '1 day')::DATE;
BEGIN
    RETURN QUERY
    SELECT
        v.id,
        v.codigo_omie,
        v.nome_omie,
        v.nome_exibicao,
        v.nome_planilha,
        v.email,
        v.avatar_url,
        v.data_admissao,
        v.data_desligamento
    FROM public.vendedores v
    WHERE v.data_admissao <= v_fim_mes
      AND (v.data_desligamento IS NULL OR v.data_desligamento >= v_inicio_mes)
    ORDER BY v.nome_exibicao;
END;
$$;

COMMENT ON FUNCTION public.fn_vendedores_do_mes IS
    'Retorna os vendedores que estavam ativos no mês/ano informado. Use no FROM das queries históricas.';


-- =============================================================================
-- 6. TRIGGERS
-- =============================================================================

-- Atualiza atualizado_em automaticamente
CREATE TRIGGER trg_vendas_atualizado_em
    BEFORE UPDATE ON public.vendas
    FOR EACH ROW EXECUTE FUNCTION public.fn_set_atualizado_em();

CREATE TRIGGER trg_vendedores_atualizado_em
    BEFORE UPDATE ON public.vendedores
    FOR EACH ROW EXECUTE FUNCTION public.fn_set_atualizado_em();

CREATE TRIGGER trg_metas_globais_atualizado_em
    BEFORE UPDATE ON public.metas_globais
    FOR EACH ROW EXECUTE FUNCTION public.fn_set_atualizado_em();

-- Mantém ativo em sincronia com data_desligamento
-- BEFORE INSERT OR UPDATE: garante que toda gravação seja consistente
CREATE TRIGGER trg_vendedores_sync_ativo
    BEFORE INSERT OR UPDATE ON public.vendedores
    FOR EACH ROW EXECUTE FUNCTION public.fn_sync_vendedor_ativo();


-- =============================================================================
-- 7. ÍNDICES
-- =============================================================================

-- vendedores
CREATE INDEX idx_vendedores_codigo_omie
    ON public.vendedores (codigo_omie);

CREATE INDEX idx_vendedores_ativo
    ON public.vendedores (ativo)
    WHERE ativo = TRUE;

-- Índice composto para consultas temporais (fn_vendedores_do_mes, fn_count_*)
CREATE INDEX idx_vendedores_periodo
    ON public.vendedores (data_admissao, data_desligamento);

CREATE INDEX idx_vendedores_nome_planilha
    ON public.vendedores (nome_planilha)
    WHERE nome_planilha IS NOT NULL;

-- vendas — críticos para o dashboard
CREATE INDEX idx_vendas_periodo
    ON public.vendas (mes_referencia, ano_referencia);

CREATE INDEX idx_vendas_codigo_omie_periodo
    ON public.vendas (codigo_vendedor_omie, mes_referencia, ano_referencia)
    WHERE codigo_vendedor_omie IS NOT NULL;

CREATE INDEX idx_vendas_vendedor_periodo
    ON public.vendas (vendedor_oficial, mes_referencia, ano_referencia);

CREATE INDEX idx_vendas_status_ativo
    ON public.vendas (status)
    WHERE status = 'ATIVO';

CREATE INDEX idx_vendas_pv
    ON public.vendas (pv);

CREATE INDEX idx_vendas_run_id
    ON public.vendas (run_id)
    WHERE run_id IS NOT NULL;

-- metas_globais
CREATE INDEX idx_metas_globais_periodo
    ON public.metas_globais (mes, ano);

-- observabilidade
CREATE INDEX idx_execucoes_periodo
    ON public.sync_execucoes (mes_referencia, ano_referencia, inicio DESC);

CREATE INDEX idx_execucoes_status
    ON public.sync_execucoes (status);

CREATE INDEX idx_etapas_run_id
    ON public.sync_etapas (run_id);

CREATE INDEX idx_erros_run_id
    ON public.sync_erros (run_id);

CREATE INDEX idx_erros_categoria
    ON public.sync_erros (categoria, subcategoria);

CREATE INDEX idx_erros_timestamp
    ON public.sync_erros (timestamp DESC);

CREATE INDEX idx_erros_vendedor
    ON public.sync_erros (vendedor)
    WHERE vendedor IS NOT NULL;


-- =============================================================================
-- 8. VIEWS
-- =============================================================================

-- -----------------------------------------------------------------------------
-- V1: Resumo de vendas por vendedor/período (base agregada)
-- Usada pelas demais views como CTE/subquery
-- -----------------------------------------------------------------------------
CREATE OR REPLACE VIEW public.vw_resumo_vendas AS
SELECT
    v.codigo_vendedor_omie,
    v.vendedor_oficial,
    v.mes_referencia::INTEGER                                             AS mes,
    v.ano_referencia                                                      AS ano,
    COUNT(*)                                                              AS total_pedidos,
    COUNT(*) FILTER (WHERE v.status = 'ATIVO')                           AS pedidos_ativos,
    COUNT(*) FILTER (WHERE v.status = 'CANCELADO')                       AS pedidos_cancelados,
    COALESCE(SUM(v.valor_pedido)   FILTER (WHERE v.status = 'ATIVO'), 0) AS total_vendido,
    COALESCE(SUM(v.valor_pendente) FILTER (WHERE v.status = 'ATIVO'), 0) AS total_pendente,
    COUNT(*) FILTER (WHERE v.tipo_registro_vendedor = 'RECUPERADO')      AS pedidos_recuperados,
    COUNT(*) FILTER (WHERE v.tipo_registro_vendedor = 'DIVERGENCIA')     AS pedidos_divergentes
FROM public.vendas v
WHERE v.status != 'DELETADO'
GROUP BY v.codigo_vendedor_omie, v.vendedor_oficial, v.mes_referencia, v.ano_referencia;

COMMENT ON VIEW public.vw_resumo_vendas IS
    'Agregação base: total vendido e contadores por vendedor/período. Source para todas as views de KPI.';


-- -----------------------------------------------------------------------------
-- V2: Progresso de meta — mês atual
--
-- Usa fn_vendedores_do_mes para garantir que apenas vendedores ativos
-- NO MÊS ATUAL entrem no cálculo (não os ativos hoje).
-- Meta individual = fn_meta_individual_no_mes (calculada, não fixa).
-- -----------------------------------------------------------------------------
CREATE OR REPLACE VIEW public.vw_progresso_meta AS
WITH
    mes_ano AS (
        SELECT
            EXTRACT(MONTH FROM NOW())::INTEGER AS mes,
            EXTRACT(YEAR  FROM NOW())::INTEGER AS ano
    ),
    contexto AS (
        SELECT
            ma.mes,
            ma.ano,
            public.fn_meta_individual_no_mes(ma.mes, ma.ano) AS meta_individual,
            public.fn_count_vendedores_ativos(ma.mes, ma.ano) AS total_ativos,
            mg.valor_meta                                      AS meta_global
        FROM mes_ano ma
        LEFT JOIN public.metas_globais mg ON mg.mes = ma.mes AND mg.ano = ma.ano
    ),
    dias AS (
        SELECT
            EXTRACT(DAY FROM NOW())::NUMERIC AS passados,
            EXTRACT(DAY FROM (
                DATE_TRUNC('MONTH', NOW()) + INTERVAL '1 MONTH - 1 day'
            ))::NUMERIC AS totais
        FROM mes_ano
    )
SELECT
    vd.id                                                                 AS vendedor_id,
    vd.codigo_omie,
    vd.nome_exibicao                                                      AS vendedor_display,
    vd.nome_planilha                                                      AS vendedor,
    vd.avatar_url,
    ctx.mes,
    ctx.ano,
    ctx.meta_global,
    ctx.meta_individual,
    ctx.total_ativos                                                      AS vendedores_ativos_no_mes,

    COALESCE(rv.total_vendido,     0)                                     AS total_vendido,
    COALESCE(rv.total_pedidos,     0)                                     AS total_pedidos,
    COALESCE(rv.pedidos_cancelados, 0)                                    AS pedidos_cancelados,

    -- % da meta individual atingida
    CASE
        WHEN ctx.meta_individual > 0
        THEN ROUND((COALESCE(rv.total_vendido, 0) / ctx.meta_individual) * 100, 2)
        ELSE 0
    END                                                                   AS pct_meta_atingida,

    -- Projeção fim do mês com base na média diária
    CASE
        WHEN COALESCE(rv.total_vendido, 0) > 0 AND d.passados > 0
        THEN ROUND((COALESCE(rv.total_vendido, 0) / d.passados) * d.totais, 2)
        ELSE 0
    END                                                                   AS projecao_fim_mes,

    -- Média de vendas por dia útil (dias corridos)
    CASE
        WHEN d.passados > 0
        THEN ROUND(COALESCE(rv.total_vendido, 0) / d.passados, 2)
        ELSE 0
    END                                                                   AS media_diaria

FROM public.fn_vendedores_do_mes(
    (SELECT mes FROM mes_ano),
    (SELECT ano FROM mes_ano)
) vd
CROSS JOIN contexto ctx
CROSS JOIN dias d
LEFT JOIN public.vw_resumo_vendas rv
    ON  rv.codigo_vendedor_omie = vd.codigo_omie
    AND rv.mes = ctx.mes
    AND rv.ano = ctx.ano;

COMMENT ON VIEW public.vw_progresso_meta IS
    'KPI individual do mês atual. Meta = global / ativos_no_mes. Usa fn_vendedores_do_mes para precisão histórica.';


-- -----------------------------------------------------------------------------
-- V3: Ranking de vendedores — mês atual
-- -----------------------------------------------------------------------------
CREATE OR REPLACE VIEW public.vw_ranking_vendedores AS
SELECT
    ROW_NUMBER() OVER (ORDER BY pm.total_vendido DESC)   AS posicao,
    pm.vendedor_display,
    pm.vendedor,
    pm.codigo_omie,
    pm.avatar_url,
    pm.mes,
    pm.ano,
    pm.total_vendido,
    pm.total_pedidos,
    pm.pedidos_cancelados,
    pm.meta_individual,
    pm.meta_global,
    pm.pct_meta_atingida,
    pm.projecao_fim_mes,
    pm.media_diaria,
    pm.vendedores_ativos_no_mes,
    CASE
        WHEN pm.pct_meta_atingida >= 100 THEN 'META_BATIDA'
        WHEN pm.pct_meta_atingida >= 75  THEN 'NO_CAMINHO'
        WHEN pm.pct_meta_atingida >= 50  THEN 'ATENCAO'
        ELSE                                  'CRITICO'
    END                                                  AS status_meta
FROM public.vw_progresso_meta pm
ORDER BY pm.total_vendido DESC;


-- -----------------------------------------------------------------------------
-- V4: KPI global da empresa — mês atual
-- Para o card consolidado do dashboard (meta empresa, % atingido, projeção)
-- -----------------------------------------------------------------------------
CREATE OR REPLACE VIEW public.vw_kpi_global AS
WITH
    mes_ano AS (
        SELECT
            EXTRACT(MONTH FROM NOW())::INTEGER AS mes,
            EXTRACT(YEAR  FROM NOW())::INTEGER AS ano
    ),
    resumo AS (
        SELECT
            SUM(rv.total_vendido)                          AS total_vendido,
            SUM(rv.total_pedidos)                          AS total_pedidos,
            SUM(rv.pedidos_cancelados)                     AS total_cancelados,
            COUNT(DISTINCT rv.codigo_vendedor_omie)        AS vendedores_com_venda
        FROM public.vw_resumo_vendas rv, mes_ano
        WHERE rv.mes = mes_ano.mes AND rv.ano = mes_ano.ano
    ),
    dias AS (
        SELECT
            EXTRACT(DAY FROM NOW())::NUMERIC AS passados,
            EXTRACT(DAY FROM (
                DATE_TRUNC('MONTH', NOW()) + INTERVAL '1 MONTH - 1 day'
            ))::NUMERIC AS totais
    )
SELECT
    ma.mes,
    ma.ano,
    COALESCE(mg.valor_meta, 0)                                           AS meta_global,
    public.fn_count_vendedores_ativos(ma.mes, ma.ano)                    AS vendedores_ativos,
    public.fn_meta_individual_no_mes(ma.mes, ma.ano)                     AS meta_individual_calculada,
    COALESCE(r.total_vendido,    0)                                      AS total_vendido_empresa,
    COALESCE(r.total_pedidos,    0)                                      AS total_pedidos_empresa,
    COALESCE(r.total_cancelados, 0)                                      AS total_cancelados_empresa,
    COALESCE(r.vendedores_com_venda, 0)                                  AS vendedores_com_venda,

    -- % da meta global atingida
    CASE
        WHEN COALESCE(mg.valor_meta, 0) > 0
        THEN ROUND((COALESCE(r.total_vendido, 0) / mg.valor_meta) * 100, 2)
        ELSE 0
    END                                                                  AS pct_meta_global,

    -- Projeção da empresa para fim do mês
    CASE
        WHEN COALESCE(r.total_vendido, 0) > 0 AND d.passados > 0
        THEN ROUND((COALESCE(r.total_vendido, 0) / d.passados) * d.totais, 2)
        ELSE 0
    END                                                                  AS projecao_empresa_fim_mes,

    d.passados::INTEGER                                                  AS dias_passados,
    d.totais::INTEGER                                                    AS dias_no_mes

FROM mes_ano ma
CROSS JOIN dias d
LEFT JOIN public.metas_globais mg ON mg.mes = ma.mes AND mg.ano = ma.ano
LEFT JOIN resumo r ON true;

COMMENT ON VIEW public.vw_kpi_global IS
    'Card principal do dashboard: meta global, % atingido, projeção. Mês corrente.';


-- -----------------------------------------------------------------------------
-- V5: Histórico consolidado da empresa (mês a mês)
-- Para gráficos de evolução mensal e comparativos anuais
-- Nota: fn_count_vendedores_ativos e fn_meta_individual_no_mes são chamadas
-- por linha — se houver muitos meses, considere materializar para performance
-- -----------------------------------------------------------------------------
CREATE OR REPLACE VIEW public.vw_historico_empresa AS
SELECT
    rv.ano,
    rv.mes,
    make_date(rv.ano, rv.mes, 1)                                          AS data_referencia,
    SUM(rv.total_vendido)                                                 AS total_vendido,
    SUM(rv.total_pedidos)                                                 AS total_pedidos,
    SUM(rv.pedidos_cancelados)                                            AS total_cancelados,
    COUNT(DISTINCT rv.codigo_vendedor_omie)                               AS vendedores_com_venda,
    public.fn_count_vendedores_ativos(rv.mes, rv.ano)                    AS vendedores_ativos,
    COALESCE(mg.valor_meta, 0)                                           AS meta_global,
    public.fn_meta_individual_no_mes(rv.mes, rv.ano)                     AS meta_individual_calculada,
    CASE
        WHEN COALESCE(mg.valor_meta, 0) > 0
        THEN ROUND((SUM(rv.total_vendido) / mg.valor_meta) * 100, 2)
        ELSE NULL
    END                                                                   AS pct_meta_global_atingida
FROM public.vw_resumo_vendas rv
LEFT JOIN public.metas_globais mg ON mg.mes = rv.mes AND mg.ano = rv.ano
GROUP BY rv.ano, rv.mes, mg.valor_meta
ORDER BY rv.ano DESC, rv.mes DESC;

COMMENT ON VIEW public.vw_historico_empresa IS
    'Evolução mensal da empresa. Cada linha = um mês. Meta e vendedores ativos respeitam o período histórico.';


-- -----------------------------------------------------------------------------
-- V6: Histórico individual por vendedor (todos os meses com venda)
-- Para drill-down e análise de trajetória
-- -----------------------------------------------------------------------------
CREATE OR REPLACE VIEW public.vw_historico_vendedor AS
SELECT
    vd.codigo_omie,
    vd.nome_exibicao,
    vd.avatar_url,
    vd.data_admissao,
    vd.data_desligamento,
    vd.ativo                                                              AS ativo_hoje,
    rv.ano,
    rv.mes,
    make_date(rv.ano, rv.mes, 1)                                          AS data_referencia,
    rv.total_vendido,
    rv.total_pedidos,
    rv.pedidos_cancelados,
    rv.pedidos_recuperados,
    public.fn_meta_individual_no_mes(rv.mes, rv.ano)                     AS meta_individual_do_mes,
    CASE
        WHEN public.fn_meta_individual_no_mes(rv.mes, rv.ano) > 0
        THEN ROUND(
            (rv.total_vendido / public.fn_meta_individual_no_mes(rv.mes, rv.ano)) * 100
        , 2)
        ELSE NULL
    END                                                                   AS pct_meta_atingida,
    -- Estava ativo NAQUELE mês — respeita histórico mesmo que hoje inativo
    public.fn_vendedor_ativo_no_mes(vd.id, rv.mes, rv.ano)              AS ativo_no_mes
FROM public.vw_resumo_vendas rv
JOIN public.vendedores vd
    ON vd.codigo_omie = rv.codigo_vendedor_omie
ORDER BY vd.nome_exibicao, rv.ano DESC, rv.mes DESC;

COMMENT ON VIEW public.vw_historico_vendedor IS
    'Trajetória individual. ativo_no_mes=TRUE mesmo para vendedores hoje inativos se tiveram venda naquele mês.';


-- -----------------------------------------------------------------------------
-- V7: Ranking histórico (filtrável no dashboard por mes/ano via WHERE)
-- Exemplo: SELECT * FROM vw_ranking_historico WHERE mes=3 AND ano=2026
-- -----------------------------------------------------------------------------
CREATE OR REPLACE VIEW public.vw_ranking_historico AS
SELECT
    rv.ano,
    rv.mes,
    ROW_NUMBER() OVER (
        PARTITION BY rv.mes, rv.ano
        ORDER BY rv.total_vendido DESC
    )                                                                     AS posicao,
    vd.nome_exibicao                                                      AS vendedor_display,
    vd.codigo_omie,
    vd.avatar_url,
    rv.total_vendido,
    rv.total_pedidos,
    rv.pedidos_cancelados,
    public.fn_meta_individual_no_mes(rv.mes, rv.ano)                     AS meta_individual,
    CASE
        WHEN public.fn_meta_individual_no_mes(rv.mes, rv.ano) > 0
        THEN ROUND(
            (rv.total_vendido / public.fn_meta_individual_no_mes(rv.mes, rv.ano)) * 100
        , 2)
        ELSE 0
    END                                                                   AS pct_meta_atingida,
    CASE
        WHEN public.fn_meta_individual_no_mes(rv.mes, rv.ano) > 0 AND
             (rv.total_vendido / public.fn_meta_individual_no_mes(rv.mes, rv.ano)) >= 1
            THEN 'META_BATIDA'
        WHEN public.fn_meta_individual_no_mes(rv.mes, rv.ano) > 0 AND
             (rv.total_vendido / public.fn_meta_individual_no_mes(rv.mes, rv.ano)) >= 0.75
            THEN 'NO_CAMINHO'
        WHEN public.fn_meta_individual_no_mes(rv.mes, rv.ano) > 0 AND
             (rv.total_vendido / public.fn_meta_individual_no_mes(rv.mes, rv.ano)) >= 0.50
            THEN 'ATENCAO'
        ELSE 'CRITICO'
    END                                                                   AS status_meta
FROM public.vw_resumo_vendas rv
JOIN public.vendedores vd ON vd.codigo_omie = rv.codigo_vendedor_omie
ORDER BY rv.ano DESC, rv.mes DESC, rv.total_vendido DESC;

COMMENT ON VIEW public.vw_ranking_historico IS
    'Ranking por mês/ano. Filtre com WHERE mes=X AND ano=Y. Meta calculada para o período histórico.';


-- -----------------------------------------------------------------------------
-- V8: Comparativo mês atual vs mês anterior
-- -----------------------------------------------------------------------------
CREATE OR REPLACE VIEW public.vw_comparativo_mensal AS
WITH
    atual AS (
        SELECT
            codigo_vendedor_omie,
            vendedor_oficial,
            total_vendido,
            total_pedidos,
            mes,
            ano
        FROM public.vw_resumo_vendas
        WHERE mes = EXTRACT(MONTH FROM NOW())::INTEGER
          AND ano = EXTRACT(YEAR  FROM NOW())::INTEGER
    ),
    anterior AS (
        SELECT
            codigo_vendedor_omie,
            total_vendido  AS total_vendido_anterior,
            total_pedidos  AS total_pedidos_anterior
        FROM public.vw_resumo_vendas
        WHERE mes = EXTRACT(MONTH FROM (NOW() - INTERVAL '1 month'))::INTEGER
          AND ano = EXTRACT(YEAR  FROM (NOW() - INTERVAL '1 month'))::INTEGER
    )
SELECT
    a.codigo_vendedor_omie,
    a.vendedor_oficial,
    a.mes,
    a.ano,
    a.total_vendido,
    a.total_pedidos,
    COALESCE(p.total_vendido_anterior,  0)                               AS total_vendido_anterior,
    COALESCE(p.total_pedidos_anterior,  0)                               AS total_pedidos_anterior,
    CASE
        WHEN COALESCE(p.total_vendido_anterior, 0) > 0
        THEN ROUND(
            ((a.total_vendido - p.total_vendido_anterior) / p.total_vendido_anterior) * 100
        , 2)
        ELSE NULL
    END                                                                   AS variacao_pct
FROM atual a
LEFT JOIN anterior p USING (codigo_vendedor_omie);


-- -----------------------------------------------------------------------------
-- V9: Última execução por período (monitoramento do poller)
-- -----------------------------------------------------------------------------
CREATE OR REPLACE VIEW public.vw_ultima_execucao AS
SELECT DISTINCT ON (mes_referencia, ano_referencia)
    mes_referencia,
    ano_referencia,
    run_id,
    status,
    inicio,
    fim,
    duracao_segundos,
    total_pedidos_omie,
    novos,
    atualizados,
    cancelados,
    erros,
    taxa_sucesso
FROM public.sync_execucoes
ORDER BY mes_referencia, ano_referencia, inicio DESC;


-- -----------------------------------------------------------------------------
-- V10: Saúde do sistema (painel TI)
-- -----------------------------------------------------------------------------
CREATE OR REPLACE VIEW public.vw_saude_sistema AS
SELECT
    ue.mes_referencia,
    ue.ano_referencia,
    ue.run_id                                                            AS ultimo_run_id,
    ue.status                                                            AS ultimo_status,
    ue.inicio                                                            AS ultima_execucao,
    ue.duracao_segundos                                                  AS ultima_duracao_s,
    ue.total_pedidos_omie,
    ue.novos + ue.atualizados                                           AS registros_processados,
    ue.erros,
    ue.taxa_sucesso,
    ROUND(EXTRACT(EPOCH FROM (NOW() - ue.inicio)) / 60)                AS minutos_desde_ultima_exec,
    (SELECT COUNT(*) FROM public.sync_erros se
     WHERE se.run_id = ue.run_id)                                       AS erros_ultimo_run,
    (SELECT COUNT(*) FROM public.sync_erros se
     WHERE se.timestamp > NOW() - INTERVAL '24 hours'
       AND se.categoria = 'INTEGRACAO')                                 AS erros_integracao_24h,
    (SELECT COUNT(*) FROM public.sync_erros se
     WHERE se.timestamp > NOW() - INTERVAL '24 hours'
       AND se.categoria = 'NEGOCIO')                                    AS erros_negocio_24h
FROM public.vw_ultima_execucao ue;


-- -----------------------------------------------------------------------------
-- V11: KPI global histórico — para o dashboard React (SalesTV)
--      Cobre todos os meses com dados, não apenas o mês atual.
--      Mês corrente inclui projeção de fim de mês; meses passados retornam NULL.
-- -----------------------------------------------------------------------------
CREATE OR REPLACE VIEW public.view_kpis_globais_vendas_historico AS
WITH
    resumo_mensal AS (
        SELECT
            rv.ano,
            rv.mes,
            SUM(rv.total_vendido)                         AS total_vendido,
            SUM(rv.total_pedidos)                         AS total_pedidos,
            SUM(rv.pedidos_cancelados)                    AS total_cancelados,
            COUNT(DISTINCT rv.codigo_vendedor_omie)       AS vendedores_com_venda
        FROM public.vw_resumo_vendas rv
        GROUP BY rv.ano, rv.mes
    ),
    mes_atual AS (
        SELECT
            EXTRACT(MONTH FROM NOW())::INTEGER AS mes,
            EXTRACT(YEAR  FROM NOW())::INTEGER AS ano
    )
SELECT
    make_date(rm.ano, rm.mes, 1)                                         AS mes_referencia,
    rm.mes,
    rm.ano,
    COALESCE(mg.valor_meta, 0)                                           AS meta_global,
    public.fn_count_vendedores_ativos(rm.mes, rm.ano)                   AS vendedores_ativos,
    public.fn_meta_individual_no_mes(rm.mes, rm.ano)                    AS meta_individual_calc,
    COALESCE(rm.total_vendido, 0)                                        AS total_vendido,
    COALESCE(rm.total_pedidos, 0)                                        AS total_pedidos,
    COALESCE(rm.total_cancelados, 0)                                     AS total_cancelados,
    COALESCE(rm.vendedores_com_venda, 0)                                 AS vendedores_com_venda,
    CASE
        WHEN COALESCE(mg.valor_meta, 0) > 0
        THEN ROUND((COALESCE(rm.total_vendido, 0) / mg.valor_meta) * 100, 2)
        ELSE 0
    END                                                                  AS pct_meta_global,
    -- Projeção apenas para o mês atual
    CASE
        WHEN rm.mes = ma.mes AND rm.ano = ma.ano
             AND COALESCE(rm.total_vendido, 0) > 0
             AND EXTRACT(DAY FROM NOW()) > 0
        THEN ROUND(
            (COALESCE(rm.total_vendido, 0) / EXTRACT(DAY FROM NOW())) *
            EXTRACT(DAY FROM (DATE_TRUNC('MONTH', NOW()) + INTERVAL '1 MONTH - 1 day'))
        , 2)
        ELSE NULL
    END                                                                  AS projecao_fim_mes,
    CASE
        WHEN rm.mes = ma.mes AND rm.ano = ma.ano
        THEN EXTRACT(DAY FROM NOW())::INTEGER
        ELSE NULL
    END                                                                  AS dias_passados,
    EXTRACT(DAY FROM (
        make_date(rm.ano, rm.mes, 1) + INTERVAL '1 month' - INTERVAL '1 day'
    ))::INTEGER                                                          AS dias_no_mes
FROM resumo_mensal rm
CROSS JOIN mes_atual ma
LEFT JOIN public.metas_globais mg ON mg.mes = rm.mes AND mg.ano = rm.ano
ORDER BY rm.ano DESC, rm.mes DESC;

COMMENT ON VIEW public.view_kpis_globais_vendas_historico IS
    'KPI global da empresa — histórico completo mês a mês. Mês atual inclui projeção. '
    'Dashboard React (SalesTV): card consolidado + gráfico de evolução.';


-- -----------------------------------------------------------------------------
-- V12: Ranking histórico com demitidos — para o dashboard React (SalesTV)
--      Mês atual → só ativo=TRUE. Meses passados → inclui demitidos.
-- -----------------------------------------------------------------------------
CREATE OR REPLACE VIEW public.view_ranking_vendedores_detalhado_historico AS
SELECT
    make_date(rv.ano, rv.mes, 1)                                          AS mes_referencia,
    rv.mes,
    rv.ano,
    vd.nome_exibicao,
    vd.codigo_omie,
    vd.avatar_url,
    vd.ativo                                                              AS ativo_atual,
    vd.data_desligamento,   -- NULL = ainda ativo; data = última data de serviço
    rv.total_pedidos,
    rv.total_vendido                                                      AS total_vendas,
    public.fn_meta_individual_no_mes(rv.mes, rv.ano)                     AS meta_individual,
    CASE
        WHEN public.fn_meta_individual_no_mes(rv.mes, rv.ano) > 0
        THEN ROUND(
            (rv.total_vendido / public.fn_meta_individual_no_mes(rv.mes, rv.ano)) * 100
        , 2)
        ELSE 0
    END                                                                   AS percentual_atingido,
    CASE
        WHEN public.fn_meta_individual_no_mes(rv.mes, rv.ano) > 0 AND
             (rv.total_vendido / public.fn_meta_individual_no_mes(rv.mes, rv.ano)) >= 1
            THEN 'META_BATIDA'
        WHEN public.fn_meta_individual_no_mes(rv.mes, rv.ano) > 0 AND
             (rv.total_vendido / public.fn_meta_individual_no_mes(rv.mes, rv.ano)) >= 0.75
            THEN 'NO_CAMINHO'
        WHEN public.fn_meta_individual_no_mes(rv.mes, rv.ano) > 0 AND
             (rv.total_vendido / public.fn_meta_individual_no_mes(rv.mes, rv.ano)) >= 0.50
            THEN 'ATENCAO'
        ELSE 'CRITICO'
    END                                                                   AS status_meta
FROM public.vw_resumo_vendas rv
JOIN public.vendedores vd ON vd.codigo_omie = rv.codigo_vendedor_omie
WHERE
    -- Meses passados: inclui demitidos (todos que tiveram venda)
    -- Mês atual: só ativos
    (
        make_date(rv.ano, rv.mes, 1) < date_trunc('month', NOW())::DATE
        OR vd.ativo = TRUE
    )
ORDER BY make_date(rv.ano, rv.mes, 1) DESC, rv.total_vendido DESC;

COMMENT ON VIEW public.view_ranking_vendedores_detalhado_historico IS
    'Ranking por mês. Mês atual: só ativos. Meses passados: inclui demitidos com data_desligamento. '
    'Dashboard React (SalesTV): tela de ranking e histórico.';


-- =============================================================================
-- 9. ROW LEVEL SECURITY
-- =============================================================================

ALTER TABLE public.vendedores       ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.vendas           ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.metas_globais    ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.logs_importacao  ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.sync_execucoes   ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.sync_etapas      ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.sync_erros       ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.sync_checkpoints ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.configuracoes    ENABLE ROW LEVEL SECURITY;

-- service_role: acesso total (backend Python usa service_role key)
CREATE POLICY "srole_vendedores"    ON public.vendedores       FOR ALL TO service_role USING (true) WITH CHECK (true);
CREATE POLICY "srole_vendas"        ON public.vendas            FOR ALL TO service_role USING (true) WITH CHECK (true);
CREATE POLICY "srole_metas"         ON public.metas_globais     FOR ALL TO service_role USING (true) WITH CHECK (true);
CREATE POLICY "srole_logs"          ON public.logs_importacao   FOR ALL TO service_role USING (true) WITH CHECK (true);
CREATE POLICY "srole_execucoes"     ON public.sync_execucoes    FOR ALL TO service_role USING (true) WITH CHECK (true);
CREATE POLICY "srole_etapas"        ON public.sync_etapas       FOR ALL TO service_role USING (true) WITH CHECK (true);
CREATE POLICY "srole_erros"         ON public.sync_erros        FOR ALL TO service_role USING (true) WITH CHECK (true);
CREATE POLICY "srole_checkpoints"   ON public.sync_checkpoints  FOR ALL TO service_role USING (true) WITH CHECK (true);
CREATE POLICY "srole_config"        ON public.configuracoes     FOR ALL TO service_role USING (true) WITH CHECK (true);

-- anon: leitura pública — dashboard de TV sem login
CREATE POLICY "anon_vendedores"     ON public.vendedores    FOR SELECT TO anon USING (ativo = TRUE);
CREATE POLICY "anon_vendas"         ON public.vendas        FOR SELECT TO anon USING (status != 'DELETADO');
CREATE POLICY "anon_metas"          ON public.metas_globais FOR SELECT TO anon USING (true);
CREATE POLICY "anon_config"         ON public.configuracoes FOR SELECT TO anon USING (true);
CREATE POLICY "anon_execucoes"      ON public.sync_execucoes FOR SELECT TO anon USING (true);
-- sync_erros, sync_etapas, logs_importacao, sync_checkpoints: anon NÃO lê

-- authenticated: acesso mais amplo, inclusive inativos
CREATE POLICY "auth_vendedores"     ON public.vendedores    FOR SELECT TO authenticated USING (true);
CREATE POLICY "auth_vendas"         ON public.vendas        FOR SELECT TO authenticated USING (status != 'DELETADO');
CREATE POLICY "auth_metas"          ON public.metas_globais FOR SELECT TO authenticated USING (true);
CREATE POLICY "auth_execucoes"      ON public.sync_execucoes FOR SELECT TO authenticated USING (true);
CREATE POLICY "auth_erros"          ON public.sync_erros   FOR SELECT TO authenticated USING (true);
CREATE POLICY "auth_etapas"         ON public.sync_etapas  FOR SELECT TO authenticated USING (true);


-- =============================================================================
-- QUERIES DE MIGRAÇÃO (executar APÓS a primeira sincronização com Omie)
-- =============================================================================
-- Após o primeiro sync, os vendedores terão data_admissao = hoje.
-- Este script retroage a data_admissao para o mês mais antigo com venda:
--
-- UPDATE public.vendedores vd
-- SET data_admissao = COALESCE(
--     (SELECT make_date(MIN(v.ano_referencia), MIN(v.mes_referencia::INTEGER), 1)
--      FROM public.vendas v
--      WHERE v.codigo_vendedor_omie = vd.codigo_omie
--        AND v.status != 'DELETADO'),
--     vd.data_admissao
-- )
-- WHERE EXISTS (
--     SELECT 1 FROM public.vendas v2
--     WHERE v2.codigo_vendedor_omie = vd.codigo_omie
-- );
--
-- Inserir meta global de cada mês histórico (ajuste os valores):
-- INSERT INTO public.metas_globais (mes, ano, valor_meta) VALUES
--     (1, 2026, 25000000.00),
--     (2, 2026, 25000000.00),
--     (3, 2026, 25000000.00)
-- ON CONFLICT (mes, ano) DO UPDATE SET valor_meta = EXCLUDED.valor_meta;
-- =============================================================================
