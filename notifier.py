import os
import smtplib
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from datetime import datetime, date
from typing import Dict, Any, List, Tuple
from database import (
    listar_funcionarios,
    alerta_ja_enviado,
    registrar_alerta_enviado,
)

# Regras de prazo em dias antes do vencimento
REGRAS_ALERTA = [
    ("3_MESES", 90, "Primeiro Alerta (3 meses antes)"),
    ("3_DIAS", 3, "Segundo Alerta (3 dias antes)"),
    ("1_DIA", 1, "Último Alerta (1 dia antes)"),
]


def calcular_dias_restantes(data_vencimento_iso: Optional[str], hoje: Optional[date] = None) -> Optional[int]:
    if not data_vencimento_iso:
        return None
    hoje = hoje or date.today()
    try:
        dt_venc = datetime.strptime(data_vencimento_iso, "%Y-%m-%d").date()
        return (dt_venc - hoje).days
    except ValueError:
        return None


def classificar_status_visual(dias_restantes: Optional[int], status_ferias: str = "") -> Tuple[str, str]:
    if status_ferias in ("Concedida", "Concluída"):
        return "Verde", "Concedida/Concluída"
    if dias_restantes is None:
        return "Amarelo", "Sem data"
    if dias_restantes < 0 or dias_restantes <= 30:
        return "Vermelho", "Vencida" if dias_restantes < 0 else "Crítico (<=30d)"
    if dias_restantes <= 90:
        return "Amarelo", "Próximo do vencimento"
    return "Verde", "Dentro do prazo"


def avaliar_alertas_do_dia(hoje: Optional[date] = None) -> List[Dict[str, Any]]:
    hoje = hoje or date.today()
    funcionarios = listar_funcionarios(apenas_ativos=True)
    disparos_pendentes: List[Dict[str, Any]] = []

    for f in funcionarios:
        if f.get("status_ferias") in ("Concedida", "Concluída"):
            continue
        data_venc = f.get("data_vencimento")
        dias = calcular_dias_restantes(data_venc, hoje)
        if dias is None:
            continue

        # Verifica cada janela de alerta (dispara quando dias <= limite e >= 0, sem repetir no mesmo ciclo)
        for tipo_alerta, limite_dias, rotulo in REGRAS_ALERTA:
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

    host = os.getenv("SMTP_HOST", "")
    port = int(os.getenv("SMTP_PORT", "587"))
    user = os.getenv("SMTP_USER", "")
    password = os.getenv("SMTP_PASSWORD", "")
    destinatarios = [d.strip() for d in os.getenv("EMAIL_DESTINATARIOS", "").split(",") if d.strip()]

    if not (host and user and password and destinatarios):
        return False, "Credenciais SMTP não configuradas no arquivo .env."

    linhas_html = []
    for item in itens_email:
        f = item["funcionario"]
        dt_br = datetime.strptime(item["data_vencimento"], "%Y-%m-%d").strftime("%d/%m/%Y")
        linhas_html.append(
            f"<tr>"
            f"<td style='padding:8px;border:1px solid #ddd;'>{f['nome']}</td>"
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

    pendentes_email = [
        c for c in candidatos
        if not alerta_ja_enviado(c["funcionario"]["id"], c["data_vencimento"], c["tipo_alerta"], "EMAIL")
    ]
    pendentes_popup = [
        c for c in candidatos
        if not alerta_ja_enviado(c["funcionario"]["id"], c["data_vencimento"], c["tipo_alerta"], "POPUP")
    ]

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
