import html
import smtplib
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from datetime import datetime, date
from typing import Dict, Any, List, Tuple, Optional
from database import (
    listar_funcionarios,
    listar_alertas_enviados_chaves,
    registrar_alerta_enviado,
)
from utils import get_config, hoje_br

# Regras de prazo em dias antes do vencimento
REGRAS_ALERTA = [
    ("3_MESES", 90, "Primeiro Alerta (3 meses antes)"),
    ("3_DIAS", 3, "Segundo Alerta (3 dias antes)"),
    ("1_DIA", 1, "Último Alerta (1 dia antes)"),
]


def _get_secret_or_env(key: str, default: str = "") -> str:
    val = get_config(key, default)
    return default if val is None else str(val)


def smtp_configurado() -> bool:
    return all(_get_secret_or_env(k) for k in ("SMTP_HOST", "SMTP_USER", "SMTP_PASSWORD", "EMAIL_DESTINATARIOS"))


def calcular_dias_restantes(data_vencimento_iso: Optional[str], hoje: Optional[date] = None) -> Optional[int]:
    if not data_vencimento_iso:
        return None
    hoje = hoje or hoje_br()
    try:
        dt_venc = datetime.strptime(data_vencimento_iso, "%Y-%m-%d").date()
        return (dt_venc - hoje).days
    except ValueError:
        return None


def _texto_prazo(dias: int) -> str:
    if dias < 0:
        n = abs(dias)
        return f"Vencida há {n} dia" + ("" if n == 1 else "s")
    if dias == 0:
        return "Vence hoje"
    if dias == 1:
        return "Vence amanhã"
    return f"Vence em {dias} dias"


def classificar_status_visual(dias_restantes: Optional[int], status_ferias: str = "") -> Tuple[str, str]:
    if status_ferias in ("Concedida", "Concluída"):
        return "Verde", f"Férias {status_ferias.lower()}s"
    if dias_restantes is None:
        return "Amarelo", "Sem data limite"
    if dias_restantes <= 30:
        return "Vermelho", _texto_prazo(dias_restantes)
    if dias_restantes <= 90:
        return "Amarelo", _texto_prazo(dias_restantes)
    return "Verde", "No prazo"


def avaliar_alertas_do_dia(
    hoje: Optional[date] = None, funcionarios: Optional[List[Dict[str, Any]]] = None
) -> List[Dict[str, Any]]:
    hoje = hoje or hoje_br()
    if funcionarios is None:
        funcionarios = listar_funcionarios(apenas_ativos=True)
    disparos_pendentes: List[Dict[str, Any]] = []

    for f in funcionarios:
        if f.get("status_ferias") in ("Concedida", "Concluída"):
            continue
        data_venc = f.get("data_vencimento")
        dias = calcular_dias_restantes(data_venc, hoje)
        if dias is None:
            continue

        for tipo_alerta, _limite_dias, rotulo in REGRAS_ALERTA:
            condicao = False
            if tipo_alerta == "3_MESES" and 4 <= dias <= 90:
                condicao = True
            elif tipo_alerta == "3_DIAS" and 2 <= dias <= 3:
                condicao = True
            elif tipo_alerta == "1_DIA" and 0 <= dias <= 1:
                condicao = True

            if condicao:
                disparos_pendentes.append({
                    "funcionario": f,
                    "dias_restantes": dias,
                    "tipo_alerta": tipo_alerta,
                    "rotulo": rotulo,
                    "data_vencimento": data_venc,
                })

    return disparos_pendentes


def enviar_email_alerta(itens_email: List[Dict[str, Any]]) -> Tuple[bool, str]:
    if not itens_email:
        return True, "Nenhum alerta novo para envio por e-mail."

    host = _get_secret_or_env("SMTP_HOST", "")
    port = int(_get_secret_or_env("SMTP_PORT", "587") or "587")
    user = _get_secret_or_env("SMTP_USER", "")
    password = _get_secret_or_env("SMTP_PASSWORD", "")
    destinatarios = [d.strip() for d in _get_secret_or_env("EMAIL_DESTINATARIOS", "").split(",") if d.strip()]

    if not (host and user and password and destinatarios):
        return False, "Credenciais SMTP não configuradas (verifique Secrets no Streamlit Cloud ou .env)."

    linhas_html = []
    for item in sorted(itens_email, key=lambda x: x["dias_restantes"]):
        f = item["funcionario"]
        dt_br = datetime.strptime(item["data_vencimento"], "%Y-%m-%d").strftime("%d/%m/%Y")
        linhas_html.append(
            f"<tr>"
            f"<td style='padding:8px;border:1px solid #ddd;'>{html.escape(f['nome'])}</td>"
            f"<td style='padding:8px;border:1px solid #ddd;'>{html.escape(f.get('cargo_setor') or '-')}</td>"
            f"<td style='padding:8px;border:1px solid #ddd;'>{dt_br}</td>"
            f"<td style='padding:8px;border:1px solid #ddd;'><b>{item['dias_restantes']} dia(s)</b></td>"
            f"<td style='padding:8px;border:1px solid #ddd;'>{item['rotulo']}</td>"
            f"</tr>"
        )

    corpo_html = f"""
    <html>
      <body style="font-family: Arial, sans-serif; color: #222;">
        <h2>Alerta Automático – Vencimento de Férias</h2>
        <p>Os seguintes colaboradores atingiram marcos de alerta de vencimento de férias:</p>
        <table style="border-collapse: collapse; width: 100%;">
          <thead>
            <tr style="background-color: #1f4e78; color: white;">
              <th style="padding:8px;border:1px solid #ddd;text-align:left;">Funcionário</th>
              <th style="padding:8px;border:1px solid #ddd;text-align:left;">Empresa / Setor</th>
              <th style="padding:8px;border:1px solid #ddd;text-align:left;">Vencimento</th>
              <th style="padding:8px;border:1px solid #ddd;text-align:left;">Dias Restantes</th>
              <th style="padding:8px;border:1px solid #ddd;text-align:left;">Tipo de Alerta</th>
            </tr>
          </thead>
          <tbody>
            {''.join(linhas_html)}
          </tbody>
        </table>
        <p style="margin-top:16px;font-size:12px;color:#666;">
          Sistema Automatizado de Controle de Férias.
        </p>
      </body>
    </html>
    """

    msg = MIMEMultipart("alternative")
    msg["Subject"] = f"[RH - Férias] {len(itens_email)} alerta(s) de vencimento de férias"
    msg["From"] = user
    msg["To"] = ", ".join(destinatarios)
    msg.attach(MIMEText(corpo_html, "html", "utf-8"))

    try:
        with smtplib.SMTP(host, port, timeout=20) as server:
            server.starttls()
            server.login(user, password)
            server.sendmail(user, destinatarios, msg.as_string())

        for item in itens_email:
            registrar_alerta_enviado(
                func_id=item["funcionario"]["id"],
                data_vencimento_ref=item["data_vencimento"],
                tipo_alerta=item["tipo_alerta"],
                canal="EMAIL",
                destinatario=", ".join(destinatarios),
                detalhes=item["rotulo"],
            )
        return True, f"E-mail enviado com {len(itens_email)} alerta(s)."
    except Exception as e:
        return False, f"Erro ao enviar e-mail SMTP: {e}"


def disparar_popup_sistema(itens_popup: List[Dict[str, Any]]) -> Tuple[int, List[str]]:
    """Dispara notificação desktop nativa (quando rodando localmente) e registra no histórico."""
    if not itens_popup:
        return 0, []

    mensagens = []
    for item in itens_popup:
        f = item["funcionario"]
        dt_br = datetime.strptime(item["data_vencimento"], "%Y-%m-%d").strftime("%d/%m/%Y")
        mensagens.append(f"{f['nome']} — vence em {dt_br} ({item['dias_restantes']}d) [{item['rotulo']}]")

    texto_resumo = "\n".join(mensagens[:5])
    if len(mensagens) > 5:
        texto_resumo += f"\n... e mais {len(mensagens) - 5} colaborador(es)."

    try:
        from plyer import notification
        notification.notify(
            title="Alerta de Vencimento de Férias",
            message=texto_resumo[:240],
            app_name="Controle de Férias RH",
            timeout=10,
        )
    except Exception:
        pass

    for item in itens_popup:
        registrar_alerta_enviado(
            func_id=item["funcionario"]["id"],
            data_vencimento_ref=item["data_vencimento"],
            tipo_alerta=item["tipo_alerta"],
            canal="POPUP",
            destinatario="Tela Local",
            detalhes=item["rotulo"],
        )

    return len(itens_popup), mensagens


def processar_notificacoes(executar_email: bool = True, executar_popup: bool = False) -> Dict[str, Any]:
    candidatos = avaliar_alertas_do_dia()
    enviados = listar_alertas_enviados_chaves()

    def _pendentes(canal: str) -> List[Dict[str, Any]]:
        return [
            c for c in candidatos
            if (int(c["funcionario"]["id"]), c["data_vencimento"], c["tipo_alerta"], canal) not in enviados
        ]

    pendentes_email = _pendentes("EMAIL")
    pendentes_popup = _pendentes("POPUP")

    res_email = (True, "Ignorado")
    if executar_email:
        res_email = enviar_email_alerta(pendentes_email)

    qtd_popup, msgs_popup = (0, [])
    if executar_popup:
        qtd_popup, msgs_popup = disparar_popup_sistema(pendentes_popup)

    return {
        "email_ok": res_email[0],
        "email_msg": res_email[1],
        "email_qtd": len(pendentes_email),
        "popup_qtd": qtd_popup,
        "popup_mensagens": msgs_popup,
    }


def enviar_email_teste() -> Tuple[bool, str]:
    """Envia um e-mail simples para os destinatários configurados, só para validar o SMTP."""
    if not smtp_configurado():
        return False, "SMTP incompleto: preencha SMTP_HOST, SMTP_USER, SMTP_PASSWORD e EMAIL_DESTINATARIOS."
    host = _get_secret_or_env("SMTP_HOST")
    port = int(_get_secret_or_env("SMTP_PORT", "587") or "587")
    user = _get_secret_or_env("SMTP_USER")
    password = _get_secret_or_env("SMTP_PASSWORD")
    destinatarios = [d.strip() for d in _get_secret_or_env("EMAIL_DESTINATARIOS").split(",") if d.strip()]
    msg = MIMEText("Teste do Sistema de Controle de Férias: o envio de e-mails está funcionando.", "plain", "utf-8")
    msg["Subject"] = "[RH - Férias] Teste de envio"
    msg["From"] = user
    msg["To"] = ", ".join(destinatarios)
    try:
        with smtplib.SMTP(host, port, timeout=20) as server:
            server.starttls()
            server.login(user, password)
            server.sendmail(user, destinatarios, msg.as_string())
        return True, f"E-mail de teste enviado para {', '.join(destinatarios)}."
    except smtplib.SMTPAuthenticationError:
        return False, "Usuário/senha SMTP recusados. No Gmail, use uma *Senha de app* (não a senha normal)."
    except Exception as e:
        return False, f"Falha no envio: {e}"
