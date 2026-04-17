#!/usr/bin/env python3
"""
cache_manager.py — Gerenciador do cache local SQLite do Sentinel v2
====================================================================
Script TOTALMENTE INDEPENDENTE — usa apenas stdlib Python.
Não importa nada do src/. Pode ser executado diretamente.

Estrutura de arquivos:
    {SQLITE_CACHE_DIR}/
        locks.db              ← execution_locks (compartilhado)
        cache_2026_01.db      ← Janeiro/2026
        cache_2026_02.db      ← Fevereiro/2026
        cache_2026_03.db      ← Março/2026
        ...

Uso:
    python cache_manager.py                  → menu interativo
    python cache_manager.py --dir caminho    → diretório explícito
    python cache_manager.py --resumo         → só exibe resumo e sai
    python cache_manager.py --apagar-mes 3 2026
    python cache_manager.py --apagar-ano 2026
    python cache_manager.py --apagar-tudo
    python cache_manager.py --unlock
"""
from __future__ import annotations

import argparse
import io
import os
import re
import sqlite3
import sys
from contextlib import contextmanager
from datetime import datetime
from typing import Generator, List, Optional, Tuple

# Força UTF-8 no terminal Windows
if sys.platform == "win32":
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
    sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding="utf-8", errors="replace")

# ── Constantes ────────────────────────────────────────────────────────────────

DEFAULT_CACHE_DIR = "data/sentinel_cache"
ENV_FILE          = ".env"
PADRAO_PERIODO    = re.compile(r"^cache_(\d{4})_(\d{2})\.db$")

MESES = {
    1: "Janeiro", 2: "Fevereiro",  3: "Março",    4: "Abril",
    5: "Maio",    6: "Junho",      7: "Julho",     8: "Agosto",
    9: "Setembro",10: "Outubro",  11: "Novembro", 12: "Dezembro",
}

# ── Cores ANSI ────────────────────────────────────────────────────────────────

class C:
    RESET  = "\033[0m"
    BOLD   = "\033[1m"
    RED    = "\033[91m"
    GREEN  = "\033[92m"
    YELLOW = "\033[93m"
    CYAN   = "\033[96m"
    WHITE  = "\033[97m"
    DIM    = "\033[2m"

def _habilitar_ansi_windows() -> None:
    if sys.platform == "win32":
        import ctypes
        kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
        kernel32.SetConsoleMode(kernel32.GetStdHandle(-11), 7)

# ── Leitura do .env sem dependências externas ─────────────────────────────────

def _ler_env(chave: str, padrao: str = "") -> str:
    env_path = os.path.join(os.path.dirname(__file__), ENV_FILE)
    if not os.path.exists(env_path):
        return padrao
    with open(env_path, encoding="utf-8") as f:
        for linha in f:
            linha = linha.strip()
            if linha.startswith("#") or "=" not in linha:
                continue
            k, _, v = linha.partition("=")
            if k.strip() == chave:
                return v.strip().strip('"').strip("'")
    return padrao

# ── Helpers de arquivo/banco ──────────────────────────────────────────────────

def _db_path(cache_dir: str, mes: int, ano: int) -> str:
    return os.path.join(cache_dir, f"cache_{ano}_{mes:02d}.db")

def _locks_path(cache_dir: str) -> str:
    return os.path.join(cache_dir, "locks.db")

def _listar_periodos(cache_dir: str) -> List[Tuple[int, int]]:
    """Retorna [(mes, ano)] dos arquivos cache_YYYY_MM.db encontrados, desc."""
    periodos = []
    for nome in os.listdir(cache_dir):
        m = PADRAO_PERIODO.match(nome)
        if m:
            periodos.append((int(m.group(2)), int(m.group(1))))  # (mes, ano)
    periodos.sort(key=lambda x: (x[1], x[0]), reverse=True)
    return periodos

@contextmanager
def _conn(db_path: str) -> Generator[sqlite3.Connection, None, None]:
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

def _contar_registros(db_path: str) -> int:
    if not os.path.exists(db_path):
        return 0
    with _conn(db_path) as c:
        return c.execute("SELECT COUNT(*) FROM linhas_processadas").fetchone()[0]

def _tamanho_kb(path: str) -> float:
    return os.path.getsize(path) / 1024 if os.path.exists(path) else 0.0

# ── Exibição ──────────────────────────────────────────────────────────────────

def _sep(char: str = "─", largura: int = 66) -> None:
    print(C.DIM + char * largura + C.RESET)

def _titulo(texto: str) -> None:
    print()
    _sep("═")
    print(f"{C.BOLD}{C.CYAN}  {texto}{C.RESET}")
    _sep("═")

def _ok(msg: str)   -> None: print(f"{C.GREEN}  ✓ {msg}{C.RESET}")
def _warn(msg: str) -> None: print(f"{C.YELLOW}  ⚠ {msg}{C.RESET}")
def _err(msg: str)  -> None: print(f"{C.RED}  ✗ {msg}{C.RESET}")

def _confirmar(mensagem: str) -> bool:
    resp = input(f"\n{C.YELLOW}  {mensagem} [s/N]: {C.RESET}").strip().lower()
    return resp in ("s", "sim", "y", "yes")

def _entrada_int(prompt: str, minv: int, maxv: int) -> Optional[int]:
    try:
        v = int(input(f"  {prompt}: ").strip())
        if minv <= v <= maxv:
            return v
        _err(f"Valor fora do intervalo ({minv}–{maxv})")
    except (ValueError, EOFError):
        _err("Entrada inválida")
    return None

# ── Operações de leitura ──────────────────────────────────────────────────────

def _resumo_geral(cache_dir: str) -> None:
    _titulo("Visão Geral do Cache")

    periodos = _listar_periodos(cache_dir)
    locks_p  = _locks_path(cache_dir)

    # Locks
    n_locks = 0
    if os.path.exists(locks_p):
        with _conn(locks_p) as c:
            n_locks = c.execute("SELECT COUNT(*) FROM execution_locks").fetchone()[0]

    total_reg  = sum(_contar_registros(_db_path(cache_dir, m, a)) for m, a in periodos)
    total_size = sum(_tamanho_kb(_db_path(cache_dir, m, a)) for m, a in periodos)
    total_size += _tamanho_kb(locks_p)

    print(f"\n  {C.BOLD}Diretório:{C.RESET}          {C.DIM}{cache_dir}{C.RESET}")
    print(f"  {C.BOLD}Arquivos de período:{C.RESET} {C.CYAN}{len(periodos)}{C.RESET}")
    print(f"  {C.BOLD}Total de registros:{C.RESET}  {C.CYAN}{total_reg:,}{C.RESET}")
    print(f"  {C.BOLD}Tamanho total:{C.RESET}       {C.DIM}{total_size:.1f} KB{C.RESET}")
    print(f"  {C.BOLD}Locks ativos:{C.RESET}        {C.YELLOW}{n_locks}{C.RESET}")

    if not periodos:
        _warn("Nenhum arquivo de período encontrado")
        return

    print()
    _sep()
    print(f"  {'ARQUIVO':<24} {'MÊS/ANO':<16} {'REGISTROS':>10}  {'TAMANHO':>8}")
    _sep()

    for mes, ano in periodos:
        path    = _db_path(cache_dir, mes, ano)
        arquivo = os.path.basename(path)
        nome    = f"{MESES.get(mes, str(mes))}/{ano}"
        qtd     = _contar_registros(path)
        kb      = _tamanho_kb(path)
        print(
            f"  {C.DIM}{arquivo:<24}{C.RESET}"
            f"{nome:<16}"
            f"{C.CYAN}{qtd:>10,}{C.RESET}  "
            f"{C.DIM}{kb:>7.1f} KB{C.RESET}"
        )
    _sep()

def _detalhe_periodo(cache_dir: str, mes: int, ano: int) -> None:
    nome = f"{MESES.get(mes, str(mes))}/{ano}"
    _titulo(f"Detalhe — {nome}")
    path = _db_path(cache_dir, mes, ano)

    if not os.path.exists(path):
        _warn(f"Arquivo não encontrado: {os.path.basename(path)}")
        return

    with _conn(path) as c:
        rows = c.execute("""
            SELECT vendedor, COUNT(*) AS qtd,
                   MIN(data_envio) AS primeiro, MAX(data_envio) AS ultimo
            FROM linhas_processadas
            GROUP BY vendedor
            ORDER BY qtd DESC
        """).fetchall()
        total = c.execute("SELECT COUNT(*) FROM linhas_processadas").fetchone()[0]

    if not rows:
        _warn("Arquivo existe mas está vazio")
        return

    print(f"\n  Total: {C.CYAN}{total:,}{C.RESET} registros   "
          f"{C.DIM}({_tamanho_kb(path):.1f} KB){C.RESET}\n")
    _sep()
    print(f"  {'VENDEDOR':<35} {'REGISTROS':>10}  {'ÚLTIMO ENVIO'}")
    _sep()
    for row in rows:
        print(
            f"  {row['vendedor']:<35} "
            f"{C.CYAN}{row['qtd']:>10,}{C.RESET}  "
            f"{C.DIM}{str(row['ultimo'])[:19]}{C.RESET}"
        )
    _sep()

def _listar_locks(cache_dir: str) -> None:
    _titulo("Locks de Execução (locks.db)")
    path = _locks_path(cache_dir)
    if not os.path.exists(path):
        _ok("Arquivo locks.db não existe — nenhum lock registrado")
        return

    with _conn(path) as c:
        rows = c.execute(
            "SELECT chave, run_id, iniciado_em, ttl_segundos FROM execution_locks ORDER BY iniciado_em DESC"
        ).fetchall()

    if not rows:
        _ok("Nenhum lock ativo")
        return

    agora = datetime.now()
    _sep()
    print(f"  {'CHAVE':<22} {'INICIADO EM':<22} {'IDADE':>7}  STATUS")
    _sep()
    for row in rows:
        try:
            inicio   = datetime.fromisoformat(row["iniciado_em"])
            idade    = int((agora - inicio).total_seconds())
            expirado = idade >= row["ttl_segundos"]
            status   = f"{C.RED}EXPIRADO{C.RESET}" if expirado else f"{C.GREEN}ATIVO{C.RESET}"
        except Exception:
            idade  = -1
            status = f"{C.YELLOW}?{C.RESET}"
        print(
            f"  {C.BOLD}{row['chave']:<22}{C.RESET}"
            f"{str(row['iniciado_em'])[:19]:<22} "
            f"{idade:>7}s  {status}"
        )
    _sep()

# ── Operações de escrita ──────────────────────────────────────────────────────

def _apagar_periodo(cache_dir: str, mes: int, ano: int) -> None:
    nome = f"{MESES.get(mes, str(mes))}/{ano}"
    path = _db_path(cache_dir, mes, ano)

    if not os.path.exists(path):
        _warn(f"Arquivo {os.path.basename(path)} não existe")
        return

    qtd = _contar_registros(path)
    kb  = _tamanho_kb(path)
    print(f"\n  {C.BOLD}{nome}{C.RESET} → {C.CYAN}{qtd:,} registros{C.RESET}  ({kb:.1f} KB)")

    if not _confirmar(f"Apagar cache de {nome}?"):
        _warn("Cancelado")
        return

    os.remove(path)
    _ok(f"cache_{ano}_{mes:02d}.db removido ({qtd:,} registros)")

def _apagar_ano(cache_dir: str, ano: int) -> None:
    periodos_ano = [(m, a) for m, a in _listar_periodos(cache_dir) if a == ano]

    if not periodos_ano:
        _warn(f"Nenhum arquivo encontrado para {ano}")
        return

    total = sum(_contar_registros(_db_path(cache_dir, m, a)) for m, a in periodos_ano)
    print(f"\n  Arquivos do ano {C.BOLD}{ano}{C.RESET}: {len(periodos_ano)} arquivo(s), {C.CYAN}{total:,} registros{C.RESET}")
    for mes, _ in periodos_ano:
        print(f"    · cache_{ano}_{mes:02d}.db")

    if not _confirmar(f"Apagar TODO o ano {ano}?"):
        _warn("Cancelado")
        return

    for mes, _ in periodos_ano:
        path = _db_path(cache_dir, mes, ano)
        os.remove(path)
    _ok(f"{len(periodos_ano)} arquivo(s) removido(s) — {total:,} registros apagados")

def _apagar_tudo(cache_dir: str) -> None:
    periodos = _listar_periodos(cache_dir)
    if not periodos:
        _warn("Cache já está vazio")
        return

    total = sum(_contar_registros(_db_path(cache_dir, m, a)) for m, a in periodos)
    _warn(f"ATENÇÃO: {len(periodos)} arquivo(s), {total:,} registros no total")
    _warn("O próximo sync re-importará tudo da Omie e do Supabase")

    if not _confirmar("Tem CERTEZA que deseja apagar o cache inteiro?"):
        _warn("Cancelado")
        return
    if not _confirmar("Segunda confirmação — apagar TUDO mesmo?"):
        _warn("Cancelado")
        return

    for mes, ano in periodos:
        os.remove(_db_path(cache_dir, mes, ano))
    _ok(f"{len(periodos)} arquivo(s) removido(s) — cache zerado")

def _limpar_locks(cache_dir: str) -> None:
    path = _locks_path(cache_dir)
    if not os.path.exists(path):
        _ok("locks.db não existe — nada a limpar")
        return

    with _conn(path) as c:
        qtd = c.execute("SELECT COUNT(*) FROM execution_locks").fetchone()[0]

    if qtd == 0:
        _ok("Nenhum lock para limpar")
        return

    if not _confirmar(f"Remover {qtd} lock(s)?"):
        _warn("Cancelado")
        return

    with _conn(path) as c:
        c.execute("DELETE FROM execution_locks")
    _ok(f"{qtd} lock(s) removido(s)")

def _limpar_locks_expirados(cache_dir: str) -> None:
    path = _locks_path(cache_dir)
    if not os.path.exists(path):
        _ok("locks.db não existe")
        return

    with _conn(path) as c:
        rows = c.execute(
            "SELECT chave, iniciado_em, ttl_segundos FROM execution_locks"
        ).fetchall()

    agora     = datetime.now()
    expirados = []
    for row in rows:
        try:
            inicio = datetime.fromisoformat(row["iniciado_em"])
            if (agora - inicio).total_seconds() >= row["ttl_segundos"]:
                expirados.append(row["chave"])
        except Exception:
            expirados.append(row["chave"])

    if not expirados:
        _ok("Nenhum lock expirado")
        return

    print(f"\n  Locks expirados: {', '.join(expirados)}")
    if not _confirmar("Remover?"):
        _warn("Cancelado")
        return

    with _conn(path) as c:
        c.executemany("DELETE FROM execution_locks WHERE chave = ?", [(ch,) for ch in expirados])
    _ok(f"{len(expirados)} lock(s) expirado(s) removido(s)")

# ── Seletores interativos ─────────────────────────────────────────────────────

def _selecionar_periodo(cache_dir: str) -> Optional[Tuple[int, int]]:
    periodos = _listar_periodos(cache_dir)
    if not periodos:
        _warn("Nenhum arquivo de período no cache")
        return None

    print(f"\n  {C.BOLD}Períodos disponíveis:{C.RESET}")
    for i, (mes, ano) in enumerate(periodos, 1):
        qtd  = _contar_registros(_db_path(cache_dir, mes, ano))
        nome = MESES.get(mes, str(mes))
        print(f"    {C.CYAN}{i:>3}.{C.RESET} {nome}/{ano}  {C.DIM}({qtd:,} reg){C.RESET}")

    print()
    idx = _entrada_int(f"Escolha (1–{len(periodos)})", 1, len(periodos))
    return periodos[idx - 1] if idx is not None else None

def _selecionar_ano(cache_dir: str) -> Optional[int]:
    anos = sorted({ano for _, ano in _listar_periodos(cache_dir)}, reverse=True)
    if not anos:
        _warn("Cache vazio")
        return None

    print(f"\n  {C.BOLD}Anos disponíveis:{C.RESET}")
    for i, ano in enumerate(anos, 1):
        n = sum(1 for _, a in _listar_periodos(cache_dir) if a == ano)
        print(f"    {C.CYAN}{i:>3}.{C.RESET} {ano}  {C.DIM}({n} arquivo(s)){C.RESET}")

    print()
    idx = _entrada_int(f"Escolha (1–{len(anos)})", 1, len(anos))
    return anos[idx - 1] if idx is not None else None

# ── Menu principal ────────────────────────────────────────────────────────────

_MENU = """
  {b}┌──────────────────────────────────────────────────┐{r}
  {b}│     CACHE MANAGER — AcosVital Sentinel v2       │{r}
  {b}└──────────────────────────────────────────────────┘{r}
  {d}Dir: {cache_dir}{r}

  {c}1.{r} Visão geral dos arquivos de cache
  {c}2.{r} Ver detalhe de um período
  {c}3.{r} Apagar cache de um mês/ano  {d}(remove o arquivo .db){r}
  {c}4.{r} Apagar cache de um ano inteiro
  {c}5.{r} Apagar TODO o cache
  {d}──────────────────────────────────────────────────{r}
  {c}6.{r} Ver locks de execução
  {c}7.{r} Limpar locks expirados
  {c}8.{r} Limpar TODOS os locks  {d}(force unlock){r}
  {d}──────────────────────────────────────────────────{r}
  {c}0.{r} Sair
"""

def _menu(cache_dir: str) -> None:
    while True:
        print(_MENU.format(b=C.BOLD, r=C.RESET, d=C.DIM, c=C.CYAN, cache_dir=cache_dir))
        escolha = input(f"  {C.BOLD}Opção: {C.RESET}").strip()

        if escolha == "0":
            print(f"\n{C.DIM}  Encerrando.{C.RESET}\n")
            break
        elif escolha == "1":
            _resumo_geral(cache_dir)
        elif escolha == "2":
            p = _selecionar_periodo(cache_dir)
            if p:
                _detalhe_periodo(cache_dir, *p)
        elif escolha == "3":
            p = _selecionar_periodo(cache_dir)
            if p:
                _apagar_periodo(cache_dir, *p)
        elif escolha == "4":
            a = _selecionar_ano(cache_dir)
            if a:
                _apagar_ano(cache_dir, a)
        elif escolha == "5":
            _apagar_tudo(cache_dir)
        elif escolha == "6":
            _listar_locks(cache_dir)
        elif escolha == "7":
            _limpar_locks_expirados(cache_dir)
        elif escolha == "8":
            _limpar_locks(cache_dir)
        else:
            _err("Opção inválida")

        input(f"\n{C.DIM}  [Enter para continuar]{C.RESET}")

# ── Entry point ───────────────────────────────────────────────────────────────

def main() -> int:
    _habilitar_ansi_windows()

    parser = argparse.ArgumentParser(
        description="Gerenciador do cache local SQLite (um .db por mês)",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Exemplos:
  python cache_manager.py                      → menu interativo
  python cache_manager.py --resumo             → resumo e sai
  python cache_manager.py --dir data/meu_cache → diretório explícito
  python cache_manager.py --apagar-mes 3 2026  → remove cache_2026_03.db
  python cache_manager.py --apagar-ano 2026    → remove todos os .db de 2026
  python cache_manager.py --apagar-tudo        → remove todos os .db
  python cache_manager.py --unlock             → limpa todos os locks
        """,
    )
    parser.add_argument("--dir",         help="Diretório do cache (padrão: lido do .env)")
    parser.add_argument("--resumo",      action="store_true",  help="Exibe resumo e sai")
    parser.add_argument("--apagar-mes",  nargs=2, metavar=("MES", "ANO"), type=int)
    parser.add_argument("--apagar-ano",  type=int, metavar="ANO")
    parser.add_argument("--apagar-tudo", action="store_true")
    parser.add_argument("--unlock",      action="store_true",  help="Remove todos os locks")
    args = parser.parse_args()

    cache_dir = args.dir or _ler_env("SQLITE_CACHE_DIR", DEFAULT_CACHE_DIR)
    cache_dir = os.path.abspath(cache_dir)

    if not os.path.isdir(cache_dir):
        print(f"{C.RED}Diretório não encontrado: {cache_dir}{C.RESET}")
        print(f"{C.DIM}  Verifique SQLITE_CACHE_DIR no .env ou use --dir{C.RESET}")
        return 1

    if args.resumo:
        _resumo_geral(cache_dir)
    elif args.apagar_mes:
        _apagar_periodo(cache_dir, *args.apagar_mes)
    elif args.apagar_ano:
        _apagar_ano(cache_dir, args.apagar_ano)
    elif args.apagar_tudo:
        _apagar_tudo(cache_dir)
    elif args.unlock:
        _limpar_locks(cache_dir)
    else:
        _menu(cache_dir)

    return 0


if __name__ == "__main__":
    sys.exit(main())
