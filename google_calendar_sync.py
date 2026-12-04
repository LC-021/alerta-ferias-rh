import json
import os
from datetime import datetime, timedelta
from typing import Dict, Any, Optional, Tuple
from google.oauth2 import service_account
from googleapiclient.discovery import build
from database import get_connection
from utils import get_config

_SERVICE_CACHE: Dict[str, Any] = {}

SCOPES = ["https://www.googleapis.com/auth/calendar"]


def _get_config_value(key: str, default: str = "") -> Any:
    return get_config(key, default)


def _load_service_account_info() -> Tuple[Optional[Dict[str, Any]], Optional[str], Optional[str]]:
    raw = _get_config_value("GOOGLE_SERVICE_ACCOUNT_JSON", "credentials/service_account.json")

    if isinstance(raw, dict):
        return dict(raw), None, None

    if isinstance(raw, str) and raw.strip():
        val = raw.strip()
        if val.startswith("{"):
            try:
                return json.loads(val), None, None
            except Exception as e:
                return None, None, f"JSON inválido em GOOGLE_SERVICE_ACCOUNT_JSON: {e}"
        if os.path.exists(val):
            return None, val, None
        return None, None, f"Credenciais Google não encontradas em: {val}"

    return None, None, "GOOGLE_SERVICE_ACCOUNT_JSON não configurado."


def google_configurado() -> bool:
    _info, _path, err = _load_service_account_info()
    return err is None


def _get_calendar_service():
    if "service" in _SERVICE_CACHE:
        return _SERVICE_CACHE["service"], None
    info, cred_path, err = _load_service_account_info()
    if err:
        return None, err
    try:
        if info is not None:
            creds = service_account.Credentials.from_service_account_info(info, scopes=SCOPES)
        else:
            creds = service_account.Credentials.from_service_account_file(cred_path, scopes=SCOPES)
        service = build("calendar", "v3", credentials=creds, cache_discovery=False)
        _SERVICE_CACHE["service"] = service
        return service, None
    except Exception as e:
        return None, f"Erro ao autenticar Google Calendar: {e}"


def sincronizar_evento_funcionario(func: Dict[str, Any]) -> Tuple[bool, str]:
    """Cria ou atualiza o evento de vencimento de férias no Google Agenda."""
    if not func.get("data_vencimento"):
        return False, "Funcionário sem data de vencimento."

    service, err = _get_calendar_service()
    if err:
        return False, err

    calendar_id = str(_get_config_value("GOOGLE_CALENDAR_ID", "primary") or "primary").strip()
    data_venc = func["data_vencimento"]  # YYYY-MM-DD
    dt_end = (datetime.strptime(data_venc, "%Y-%m-%d") + timedelta(days=1)).strftime("%Y-%m-%d")

    descricao = (
        f"Controle Automático de Férias\n"
        f"Funcionário: {func['nome']}\n"
        f"Empresa / Depto: {func.get('cargo_setor') or 'N/I'}\n"
        f"Admissão: {func.get('data_admissao') or 'N/I'}\n"
        f"Período Aquisitivo: {func.get('periodo_aquisitivo_inicio') or 'N/I'} a {func.get('periodo_aquisitivo_fim') or 'N/I'}\n"
        f"Status Férias: {func.get('status_ferias', 'Não Programada')}\n"
        f"Observações: {func.get('observacoes') or '-'}"
    )

    body = {
        "summary": f"Vencimento de Férias - {func['nome']}",
        "description": descricao,
        "start": {"date": data_venc},
        "end": {"date": dt_end},
        "reminders": {
            "useDefault": False,
            "overrides": [
                {"method": "email", "minutes": 3 * 24 * 60},
                {"method": "popup", "minutes": 24 * 60},
            ],
        },
    }

    event_id = func.get("google_event_id")
    try:
        if event_id:
            try:
                updated = service.events().patch(calendarId=calendar_id, eventId=event_id, body=body).execute()
                return True, f"Evento atualizado ({updated.get('id')})"
            except Exception:
                event_id = None

        created = service.events().insert(calendarId=calendar_id, body=body).execute()
        novo_id = created.get("id")
        conn = get_connection()
        conn.execute("UPDATE funcionarios SET google_event_id = ? WHERE id = ?", (novo_id, func["id"]))
        conn.commit()
        conn.close()
        return True, f"Evento criado ({novo_id})"
    except Exception as e:
        return False, f"Falha na API Google Calendar: {e}"


def sincronizar_todos_pendentes(ids_especificos: Optional[list] = None) -> Dict[str, Any]:
    conn = get_connection()
    cur = conn.cursor()
    if ids_especificos:
        placeholders = ",".join("?" for _ in ids_especificos)
        cur.execute(f"SELECT * FROM funcionarios WHERE ativo = 1 AND id IN ({placeholders})", ids_especificos)
    else:
        cur.execute("SELECT * FROM funcionarios WHERE ativo = 1 AND data_vencimento IS NOT NULL")
    rows = [dict(r) for r in cur.fetchall()]
    conn.close()

    sucessos = 0
    erros = []
    if rows:
        _service, err = _get_calendar_service()
        if err:
            return {"total": len(rows), "sucessos": 0, "erros": [f"Google Agenda não configurado: {err}"]}
    for f in rows:
        ok, msg = sincronizar_evento_funcionario(f)
        if ok:
            sucessos += 1
        else:
            erros.append(f"{f['nome']}: {msg}")

    return {"total": len(rows), "sucessos": sucessos, "erros": erros}


def testar_conexao_google() -> Tuple[bool, str]:
    """Confere se a Service Account autentica e enxerga o calendário configurado."""
    service, err = _get_calendar_service()
    if err:
        return False, err
    calendar_id = str(_get_config_value("GOOGLE_CALENDAR_ID", "primary") or "primary").strip()
    try:
        cal = service.calendars().get(calendarId=calendar_id).execute()
        return True, f"Conectado ao calendário: {cal.get('summary', calendar_id)}"
    except Exception as e:
        dica = ""
        if calendar_id == "primary":
            dica = (" — Atenção: com Service Account, 'primary' é a agenda da própria conta de serviço "
                    "(você não vê). Use o ID da sua agenda e compartilhe ela com o e-mail da conta de serviço.")
        return False, f"Erro ao acessar o calendário '{calendar_id}': {e}{dica}"
