# src/domain/sanitizer.py
"""
Normalização e limpeza de dados brutos.
Sem dependências externas além da stdlib — não usa pandas.
"""
from __future__ import annotations

import hashlib
import re
import unicodedata
from datetime import date, datetime
from typing import Any, List, Optional


class DataSanitizer:

    @staticmethod
    def normalize_name(value: Any) -> str:
        """
        Normaliza nome: remove acentos, uppercase, espaços duplos.
        Aceita qualquer tipo — nunca lança exceção.
        Ex: 'João_Silva ' → 'JOAO SILVA'
        """
        if value is None:
            return ""
        text = str(value).strip()
        if not text:
            return ""
        nfkd = unicodedata.normalize("NFKD", text)
        ascii_str = nfkd.encode("ASCII", "ignore").decode("ASCII")
        result = ascii_str.upper().replace("_", " ")
        return re.sub(r"\s+", " ", result).strip()

    @staticmethod
    def clean_numeric(value: Any) -> float:
        """
        Converte valor monetário/numérico para float.
        Lida com: R$, espaços, separadores BR (1.234,56) e US (1,234.56).
        Retorna 0.0 se inválido.
        """
        if value is None:
            return 0.0
        if isinstance(value, (int, float)):
            try:
                v = float(value)
                return 0.0 if v != v else v  # NaN check
            except (ValueError, TypeError):
                return 0.0
        text = str(value).upper().replace("R$", "").replace(" ", "").strip()
        if not text or text in {"-", "NONE", "NAN", "NULL", "N/A"}:
            return 0.0
        try:
            if "," in text and "." in text:
                if text.find(",") > text.find("."):
                    text = text.replace(".", "").replace(",", ".")
                else:
                    text = text.replace(",", "")
            elif "," in text:
                text = text.replace(",", ".")
            clean = re.sub(r"[^\d.-]", "", text)
            return float(clean) if clean else 0.0
        except (ValueError, TypeError):
            return 0.0

    @staticmethod
    def clean_pv(value: Any) -> str:
        """Extrai número limpo do PV (remove prefixos, espaços, letras)."""
        if value is None:
            return ""
        return re.sub(r"\D", "", str(value)).strip()

    @staticmethod
    def normalize_date(value: Any) -> Optional[str]:
        """
        Converte data para ISO 8601 (YYYY-MM-DD).
        Aceita: datetime, date, 'DD/MM/YYYY', 'YYYY-MM-DD'.
        Retorna None se inválido.
        """
        if value is None:
            return None
        if isinstance(value, (date, datetime)):
            return value.strftime("%Y-%m-%d")
        text = str(value).strip()
        m = re.match(r"^(\d{1,2})/(\d{1,2})/(\d{4})(\s.*)?$", text)
        if m:
            d, mo, y = m.group(1), m.group(2), m.group(3)
            return f"{y}-{int(mo):02d}-{int(d):02d}"
        m = re.match(r"^(\d{4})-(\d{2})-(\d{2})", text)
        if m:
            return text[:10]
        return None

    @staticmethod
    def generate_hash(fields: List[Any]) -> str:
        """MD5 de lista de campos para detecção de delta."""
        parts = []
        for f in fields:
            if f is None:
                parts.append("NULL")
            elif isinstance(f, str):
                parts.append(" ".join(f.strip().upper().split()))
            else:
                parts.append(str(f))
        return hashlib.md5("|".join(parts).encode("utf-8")).hexdigest()