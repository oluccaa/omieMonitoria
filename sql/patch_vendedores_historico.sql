-- =============================================================================
-- PATCH: Lógica de vendedores ativos por período
--
-- REGRA:
--   Mês atual  → exibe apenas vendedores com ativo = TRUE (data_desligamento IS NULL)
--   Meses passados → exibe todos que trabalharam naquele período, incluindo
--                    demitidos, usando data_admissao / data_desligamento
--
-- Execute integralmente no SQL Editor do Supabase.
-- =============================================================================


-- -----------------------------------------------------------------------------
-- 1. fn_count_vendedores_ativos
--    Mês atual  → conta ativo = TRUE
--    Mês passado → conta pelo intervalo temporal (admissão/desligamento)
-- -----------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION public.fn_count_vendedores_ativos(
    p_mes INTEGER,
    p_ano INTEGER
) RETURNS INTEGER LANGUAGE plpgsql STABLE AS $$
DECLARE
    v_mes_corrente DATE := date_trunc('month', NOW())::DATE;
    v_inicio_mes   DATE := make_date(p_ano, p_mes, 1);
    v_fim_mes      DATE := (make_date(p_ano, p_mes, 1) + INTERVAL '1 month' - INTERVAL '1 day')::DATE;
    v_count        INTEGER;
BEGIN
    IF v_inicio_mes = v_mes_corrente THEN
        -- Mês atual: somente quem está efetivamente ativo hoje
        SELECT COUNT(*) INTO v_count
        FROM public.vendedores
        WHERE ativo = TRUE;
    ELSE
        -- Meses anteriores: quem estava ativo naquele período
        SELECT COUNT(*) INTO v_count
        FROM public.vendedores v
        WHERE v.data_admissao <= v_fim_mes
          AND (v.data_desligamento IS NULL OR v.data_desligamento >= v_inicio_mes);
    END IF;

    RETURN COALESCE(v_count, 0);
END;
$$;

COMMENT ON FUNCTION public.fn_count_vendedores_ativos IS
    'Mês atual → conta ativo=TRUE. Meses anteriores → conta por data_admissao/data_desligamento.';


-- -----------------------------------------------------------------------------
-- 2. fn_vendedores_do_mes
--    Mês atual  → retorna apenas vendedores com ativo = TRUE
--    Mês passado → retorna todos que estavam ativos no intervalo
--    Campo data_desligamento incluído para exibição no ranking histórico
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
    v_mes_corrente DATE := date_trunc('month', NOW())::DATE;
    v_inicio_mes   DATE := make_date(p_ano, p_mes, 1);
    v_fim_mes      DATE := (make_date(p_ano, p_mes, 1) + INTERVAL '1 month' - INTERVAL '1 day')::DATE;
BEGIN
    IF v_inicio_mes = v_mes_corrente THEN
        -- Mês atual: somente ativos (não demitidos)
        RETURN QUERY
        SELECT v.id, v.codigo_omie, v.nome_omie, v.nome_exibicao,
               v.nome_planilha, v.email, v.avatar_url,
               v.data_admissao, v.data_desligamento
        FROM public.vendedores v
        WHERE v.ativo = TRUE
        ORDER BY v.nome_exibicao;
    ELSE
        -- Meses anteriores: quem estava ativo naquele período
        RETURN QUERY
        SELECT v.id, v.codigo_omie, v.nome_omie, v.nome_exibicao,
               v.nome_planilha, v.email, v.avatar_url,
               v.data_admissao, v.data_desligamento
        FROM public.vendedores v
        WHERE v.data_admissao <= v_fim_mes
          AND (v.data_desligamento IS NULL OR v.data_desligamento >= v_inicio_mes)
        ORDER BY v.nome_exibicao;
    END IF;
END;
$$;

COMMENT ON FUNCTION public.fn_vendedores_do_mes IS
    'Mês atual → ativo=TRUE apenas. Meses anteriores → todos que trabalharam no período, incluindo demitidos.';


-- -----------------------------------------------------------------------------
-- 3. view_kpis_globais_vendas_historico
--    KPI global da EMPRESA — todos os meses com dados (histórico completo).
--    Dashboard React usa esta view para exibir o card consolidado e gráficos
--    de evolução. Para o mês corrente inclui projeção de fim de mês.
--
--    Colunas-chave:
--      mes_referencia       → date (1º dia do mês)
--      mes, ano             → integers
--      meta_global          → valor alvo cadastrado em metas_globais
--      vendedores_ativos    → calculado por fn_count_vendedores_ativos (histórico)
--      meta_individual_calc → meta_global / vendedores_ativos naquele mês
--      total_vendido        → soma das vendas ativas no período
--      total_pedidos        → total de pedidos (ativos + cancelados)
--      total_cancelados     → pedidos cancelados
--      vendedores_com_venda → quantos vendedores fecharam ao menos 1 PV
--      pct_meta_global      → % da meta global empresa atingida
--      projecao_fim_mes     → projeção extrapolada (mês atual) ou NULL (passado)
--      dias_passados        → dias corridos desde o início do mês (mês atual)
--      dias_no_mes          → total de dias do mês
-- -----------------------------------------------------------------------------
DROP VIEW IF EXISTS public.view_kpis_globais_vendas_historico CASCADE;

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

    -- Meta da empresa para o mês
    COALESCE(mg.valor_meta, 0)                                           AS meta_global,

    -- Vendedores calculados historicamente (não os de hoje)
    public.fn_count_vendedores_ativos(rm.mes, rm.ano)                   AS vendedores_ativos,

    -- Meta individual calculada para o período
    public.fn_meta_individual_no_mes(rm.mes, rm.ano)                    AS meta_individual_calc,

    -- Resultados
    COALESCE(rm.total_vendido, 0)                                        AS total_vendido,
    COALESCE(rm.total_pedidos, 0)                                        AS total_pedidos,
    COALESCE(rm.total_cancelados, 0)                                     AS total_cancelados,
    COALESCE(rm.vendedores_com_venda, 0)                                 AS vendedores_com_venda,

    -- % da meta global empresa
    CASE
        WHEN COALESCE(mg.valor_meta, 0) > 0
        THEN ROUND((COALESCE(rm.total_vendido, 0) / mg.valor_meta) * 100, 2)
        ELSE 0
    END                                                                  AS pct_meta_global,

    -- Projeção de fim de mês (só faz sentido para o mês atual; NULL nos passados)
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

    -- Auxiliares de calendário (preenchidos apenas no mês atual)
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
    'KPI global da empresa — histórico completo, mês a mês. Mês atual inclui projeção. '
    'Usada pelo dashboard React (SalesTV) para card consolidado e gráfico de evolução.';


-- -----------------------------------------------------------------------------
-- 5. view_ranking_vendedores_detalhado_historico
-- DROP antes de recriar: necessário pois adicionamos novas colunas
-- (CREATE OR REPLACE não permite mudar posição/nome de colunas existentes)
DROP VIEW IF EXISTS public.view_ranking_vendedores_detalhado_historico CASCADE;

-- -----------------------------------------------------------------------------
-- 5. view_ranking_vendedores_detalhado_historico
--    Para o dashboard React.
--
--    Mês atual  → somente vendedores com ativo = TRUE
--    Meses passados → todos que tiveram venda no mês, incluindo demitidos
--
--    Campo extra: data_desligamento
--      NULL          → ainda na empresa
--      data preenchida → foi demitido; mostra última data de serviço no ranking
-- -----------------------------------------------------------------------------
CREATE OR REPLACE VIEW public.view_ranking_vendedores_detalhado_historico AS
SELECT
    make_date(rv.ano, rv.mes, 1)                                          AS mes_referencia,
    vd.nome_exibicao,
    vd.avatar_url,
    vd.ativo                                                              AS ativo_atual,
    vd.data_desligamento,   -- NULL = ativo; preenchido = demitido (última data de serviço)
    rv.total_pedidos,
    rv.total_vendido                                                      AS total_vendas,
    public.fn_meta_individual_no_mes(rv.mes, rv.ano)                     AS meta_individual,
    CASE
        WHEN public.fn_meta_individual_no_mes(rv.mes, rv.ano) > 0
        THEN ROUND(
            (rv.total_vendido / public.fn_meta_individual_no_mes(rv.mes, rv.ano)) * 100
        , 2)
        ELSE 0
    END                                                                   AS percentual_atingido

FROM public.vw_resumo_vendas rv
JOIN public.vendedores vd ON vd.codigo_omie = rv.codigo_vendedor_omie

WHERE
    -- Mês atual: exclui demitidos do ranking ao vivo
    -- Meses passados: inclui todos que tiveram venda, mesmo hoje demitidos
    (
        make_date(rv.ano, rv.mes, 1) < date_trunc('month', NOW())::DATE
        OR vd.ativo = TRUE
    )

ORDER BY make_date(rv.ano, rv.mes, 1) DESC, rv.total_vendido DESC;

COMMENT ON VIEW public.view_ranking_vendedores_detalhado_historico IS
    'Ranking por mês. Mês atual: só ativos. Meses passados: inclui demitidos com data_desligamento visível.';


-- -----------------------------------------------------------------------------
-- 6. vw_ranking_historico (interna — mesma lógica)
-- DROP antes de recriar pela mesma razão
DROP VIEW IF EXISTS public.vw_ranking_historico CASCADE;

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
    vd.ativo                                                              AS ativo_atual,
    vd.data_desligamento,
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

WHERE
    make_date(rv.ano, rv.mes, 1) < date_trunc('month', NOW())::DATE
    OR vd.ativo = TRUE

ORDER BY rv.ano DESC, rv.mes DESC, rv.total_vendido DESC;
