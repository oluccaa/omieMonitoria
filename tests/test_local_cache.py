# tests/test_local_cache.py
"""
Testa o LocalCache com banco por período.
Cada mês é um arquivo .db independente dentro do cache_dir.
"""
import os
import time
import pytest


MES  = 3
ANO  = 2026
MES2 = 2    # período diferente para testar isolamento


def _upsert(cache, mes, ano, registros):
    """Atalho: insere lista de (id, hash, vendedor) no cache."""
    agora = "2026-03-10T10:00:00"
    cache.update_batch(
        mes, ano,
        to_delete=[],
        to_upsert=[(id_, hash_, vend, "run-001", agora) for id_, hash_, vend in registros],
    )


class TestLocalCache:

    def test_get_hashes_periodo_inexistente_retorna_vazio(self, tmp_db):
        """Período sem arquivo de cache → retorna {} sem erro."""
        resultado = tmp_db.get_hashes_periodo(MES, ANO)
        assert resultado == {}

    def test_upsert_e_get_hashes(self, tmp_db):
        _upsert(tmp_db, MES, ANO, [("ID_001", "hash_abc", "DIEGO ARANTES")])
        resultado = tmp_db.get_hashes_periodo(MES, ANO)
        assert resultado["ID_001"] == "hash_abc"

    def test_delete_remove_registro(self, tmp_db):
        _upsert(tmp_db, MES, ANO, [("ID_DEL", "hash_x", "VENDEDOR")])
        tmp_db.update_batch(MES, ANO, to_delete=["ID_DEL"], to_upsert=[])
        resultado = tmp_db.get_hashes_periodo(MES, ANO)
        assert "ID_DEL" not in resultado

    def test_isolamento_por_periodo(self, tmp_db):
        """Março e Fevereiro são arquivos separados — não se contaminam."""
        _upsert(tmp_db, MES,  ANO, [("ID_MARCO", "hash_m", "V")])
        _upsert(tmp_db, MES2, ANO, [("ID_FEV",   "hash_f", "V")])

        resultado_marco = tmp_db.get_hashes_periodo(MES,  ANO)
        resultado_fev   = tmp_db.get_hashes_periodo(MES2, ANO)

        assert "ID_MARCO" in  resultado_marco
        assert "ID_FEV"   not in resultado_marco
        assert "ID_FEV"   in  resultado_fev
        assert "ID_MARCO" not in resultado_fev

    def test_clear_periodo_apaga_arquivo(self, tmp_db):
        _upsert(tmp_db, MES, ANO, [("ID_A", "h1", "V"), ("ID_B", "h2", "V")])

        # Garante que o arquivo existe antes
        assert os.path.exists(tmp_db.db_path(MES, ANO))

        removidos = tmp_db.clear_periodo(MES, ANO)
        assert removidos == 2

        # Arquivo deve ter sido apagado
        assert not os.path.exists(tmp_db.db_path(MES, ANO))
        # Consulta subsequente retorna vazio (sem erro)
        assert tmp_db.get_hashes_periodo(MES, ANO) == {}

    def test_clear_periodo_inexistente_retorna_zero(self, tmp_db):
        """Clear em período que não existe não lança exceção."""
        removidos = tmp_db.clear_periodo(99, 1900)
        assert removidos == 0

    def test_listar_periodos(self, tmp_db):
        """listar_periodos detecta arquivos cache_YYYY_MM.db no diretório."""
        _upsert(tmp_db, 1,  2026, [("A", "h", "V")])
        _upsert(tmp_db, 3,  2026, [("B", "h", "V")])
        _upsert(tmp_db, 12, 2025, [("C", "h", "V")])

        periodos = tmp_db.listar_periodos()  # [(mes, ano)] desc
        assert (1,  2026) in periodos
        assert (3,  2026) in periodos
        assert (12, 2025) in periodos
        # Ordem decrescente (mais recente primeiro)
        assert periodos[0][1] >= periodos[-1][1]

    def test_db_path_correto(self, tmp_db):
        """Confere que o caminho gerado tem o formato esperado."""
        path = tmp_db.db_path(3, 2026)
        assert path.endswith("cache_2026_03.db")

    def test_lock_acquire_e_release(self, tmp_db):
        ok = tmp_db.acquire_lock("sync_2026_03", "run-001", ttl=60)
        assert ok is True

        ok2 = tmp_db.acquire_lock("sync_2026_03", "run-002", ttl=60)
        assert ok2 is False

        tmp_db.release_lock("sync_2026_03", "run-001")
        ok3 = tmp_db.acquire_lock("sync_2026_03", "run-002", ttl=60)
        assert ok3 is True

    def test_lock_expirado_e_substituido(self, tmp_db):
        ok = tmp_db.acquire_lock("sync_2026_03", "run-001", ttl=1)
        assert ok is True
        time.sleep(1.5)
        ok2 = tmp_db.acquire_lock("sync_2026_03", "run-002", ttl=60)
        assert ok2 is True

    def test_locks_em_arquivo_separado(self, tmp_db):
        """Locks ficam em locks.db — não no arquivo do período."""
        tmp_db.acquire_lock("sync_2026_03", "run-x", ttl=60)
        assert os.path.exists(tmp_db.locks_path())
        assert "locks.db" in tmp_db.locks_path()
        # O banco de período não precisa existir para os locks funcionarem
        assert not os.path.exists(tmp_db.db_path(MES, ANO))
