"""Utilitários compartilhados: configuração, fuso horário de Brasília e formatação de datas."""
import os
from datetime import datetime, date
from typing import Any, Optional
from zoneinfo import ZoneInfo


def get_config(key: str, default: Any = "") -> Any:
    """Lê configuração de st.secrets (Streamlit Cloud) ou variável de ambiente (.env / GitHub Actions)."""
    try:
        import streamlit as st
        if key in st.secrets:
            return st.secrets[key]
    except Exception:
        pass
    return os.getenv(key, default)


def _tz() -> ZoneInfo:
    try:
        return ZoneInfo(str(get_config("TIMEZONE", "America/Sao_Paulo") or "America/Sao_Paulo"))
    except Exception:
        return ZoneInfo("America/Sao_Paulo")


def agora_br() -> datetime:
    """Data/hora atual no fuso configurado (o servidor do Streamlit Cloud roda em UTC)."""
    return datetime.now(_tz()).replace(tzinfo=None)


def hoje_br() -> date:
    return agora_br().date()


def iso_para_date(valor: Optional[str]) -> Optional[date]:
    if not valor:
        return None
    try:
        return datetime.strptime(str(valor)[:10], "%Y-%m-%d").date()
    except ValueError:
        return None


def fmt_br(valor: Optional[str], com_hora: bool = False) -> str:
    """'2026-12-04' -> '04/12/2026'; '2026-12-04T08:30:00' -> '04/12/2026 08:30' (com_hora)."""
    if not valor:
        return "-"
    s = str(valor)
    try:
        if com_hora and len(s) >= 16:
            return datetime.fromisoformat(s[:19]).strftime("%d/%m/%Y %H:%M")
        return datetime.strptime(s[:10], "%Y-%m-%d").strftime("%d/%m/%Y")
    except ValueError:
        return s
