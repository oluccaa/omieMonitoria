# Análise: Queda do Dashboard de 50% para 4%

## Problema Diagnosticado

O dashboard estava mostrando taxa de sucesso de **50% → 4%** enquanto o banco de dados mantinha **671 registros**.

### Causas Raiz

#### 1. **Fórmula de `taxa_sucesso` incompleta** ❌
**Arquivo**: `src/domain/models.py:237-241`

A fórmula **não incluía `descartados`** no denominador:
```python
# ANTES (INCORRETO)
total = novos + atualizados + cancelados + erros
return (novos + atualizados + cancelados) / total
```

**Exemplo concreto** (logs reais do 24/04/2026):
- omie=84, válidos=83, mudanças=0, erros=1
- `taxa = (0 + 0 + 0) / (0 + 0 + 0 + 1) = 0 / 1 = 0%` ❌

#### 2. **Contador `descartados` incorreto** ❌
**Arquivo**: `src/application/sync_service.py:178`

O contador estava igualado ao número de erros:
```python
# ANTES (INCORRETO)
tracker.result.descartados = len(erros)
```

Mas `descartados` deveria contar pedidos válidos que **não geraram venda** (PV inválido, valor zero, vendedor desconhecido).

---

## Soluções Implementadas ✅

### Correção 1: Fórmula de `taxa_sucesso`
```python
# DEPOIS (CORRETO)
total = novos + atualizados + cancelados + descartados + erros
return (novos + atualizados + cancelados) / total
```

Agora o denominador inclui **todos os registros processados**:
- `novos`: registros inseridos
- `atualizados`: registros modificados
- `cancelados`: pedidos marcados como cancelados
- `descartados`: pedidos válidos que não geraram venda
- `erros`: registros com erro ao processar

### Correção 2: Contagem de `descartados`
```python
# DEPOIS (CORRETO)
# Descartados = pedidos válidos que não geraram venda
tracker.result.descartados = len(pvs_processados) - len(vendas)
```

Onde:
- `pvs_processados`: todos os IDs válidos da Omie neste ciclo (não bloqueados, não inválidos)
- `vendas`: registros que geraram uma venda (novos, atualizados ou cancelados)

---

## Impacto das Mudanças

### Antes vs Depois

| Cenário | Antes | Depois | Status |
|---------|-------|--------|--------|
| **omie=84, válidos=83, mudanças=0, erros=1** | 0% | 0% | Taxa permanece baixa porque sem mudanças |
| **omie=100, novos=30, atualizados=40, cancelados=5, descartados=20, erros=5** | ~88% (incorreto) | 75% | Métrica correta agora |

### O que Melhora

✅ **Semântica correta**: descartados agora conta o que deveria contar
✅ **Denominador completo**: taxa de sucesso agora inclui todos os registros processados
✅ **Rastreabilidade**: é possível diagnosticar onde estão os "não-sucessos"

---

## Próximas Investigações Recomendadas

### 1. **Por que há 1 erro recorrente?**
**Padrão observado** (últimas 10 execuções):
```
omie=84 | válidos=83 | mudanças=0 | erros=1 | descartados=83
```

**Ação sugerida**:
- Identificar qual é o pedido/vendedor que gera o erro
- Buscar no banco de dados: `SELECT * FROM sync_erros WHERE categoria != '' ORDER BY timestamp DESC LIMIT 10`
- Verificar se é um erro recorrente ou transiente

### 2. **Por que "mudanças=0" consistentemente?**
Se o padrão é sempre 83 pedidos válidos mas 0 mudanças:
- Os pedidos estão chegando da Omie (84 total, 83 válidos)
- Mas nenhum está gerando venda
- Pode indicar que todos estão marcados como INALTERADOS (hash igual) ou estão sendo descartados por regra

**Ação sugerida**:
- Verificar se há registros com status='DELETADO' que deveriam estar ATIVO
- Executar: `SELECT status, COUNT(*) FROM vendas WHERE mes_referencia='4' AND ano_referencia=2026 GROUP BY status`

### 3. **Registros "DELETADO" crescendo?**
A view `vw_resumo_vendas` exclui registros deletados:
```sql
WHERE v.status != 'DELETADO'
```

Isso faz os gráficos caírem mesmo sem mudança nos registros ativos.

**Ação sugerida**:
- Monitorar tabela `sync_execucoes`: descartados e erros por execução
- Verificar se exclusões lógicas estão acontecendo corretamente

---

## Commit Realizado

```
1517caf Fix taxa_sucesso calculation and descartados counter
```

**Mudanças**:
- `src/domain/models.py`: Inclui descartados no denominador
- `src/application/sync_service.py`: Corrige contagem de descartados

**Testes**: ✅ Todos 12 testes passaram

---

## Próximos Passos

1. **Investigar o erro recorrente** (qual é o pedido/vendedor?)
2. **Monitorar por 24h** se a taxa de sucesso se normaliza após as correções
3. **Revisar registros DELETADO** se o padrão persistir

