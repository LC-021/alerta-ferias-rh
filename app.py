"""Painel Streamlit — Controle e Alerta de Vencimento de Férias."""
import hmac
from datetime import timedelta
import io
import os
from typing import Any, Dict, List, Optional

import pandas as pd
import streamlit as st
import streamlit.components.v1 as components
from dotenv import load_dotenv

load_dotenv()

from database import (  # noqa: E402
    DB_PATH,
    ErroConexaoBanco,
    atualizar_funcionario_manual,
    criar_backup,
    init_db,
    listar_funcionarios,
    listar_historico_alertas,
    listar_historico_alteracoes,
    listar_logs_importacao,
    reativar_funcionario,
    upsert_funcionarios_importacao,
    usando_postgres,
)
from google_calendar_sync import (  # noqa: E402
    google_configurado,
    sincronizar_evento_funcionario,
    sincronizar_todos_pendentes,
    testar_conexao_google,
)
from notifier import (  # noqa: E402
    calcular_dias_restantes,
    classificar_status_visual,
    enviar_email_teste,
    processar_notificacoes,
    smtp_configurado,
)
from pdf_parser import extrair_ferias_pdf  # noqa: E402
from planilha_parser import extrair_ferias_planilha  # noqa: E402
from utils import fmt_br, get_config, hoje_br, iso_para_date  # noqa: E402

STATUS_OPCOES = ["Não Programada", "Programada", "Concedida", "Concluída"]
CORES_FAROL = {"Vermelho": "#fde2e1", "Amarelo": "#fff4cc", "Verde": "#dff5e3"}  # Excel e modo claro
CORES_FAROL_ESCURO = {"Vermelho": "#5a2321", "Amarelo": "#574614", "Verde": "#1f4a2c"}
EMOJI_FAROL = {"Vermelho": "🔴", "Amarelo": "🟡", "Verde": "🟢"}

PASTA_ASSETS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets")
_ICONE = os.path.join(PASTA_ASSETS, "icone.png")
st.set_page_config(page_title="Controle de Férias | Grupo Studio+",
                   page_icon=_ICONE if os.path.exists(_ICONE) else "📅", layout="wide")


def logo_html(largura: int = 170) -> str:
    """Logo Grupo Studio+ em SVG (cor acompanha o tema claro/escuro via currentColor)."""
    try:
        with open(os.path.join(PASTA_ASSETS, "logo_grupo_studio.svg"), encoding="utf-8") as fh:
            svg = fh.read()
    except OSError:
        return "<b>Grupo Studio+</b>"
    svg = svg.replace("<svg ", f'<svg width="{largura}" style="display:block;height:auto" ', 1)
    return f"<div class='logo-empresa'>{svg}</div>"


def tema_escuro() -> bool:
    try:
        return st.context.theme.type == "dark"
    except Exception:
        return False


st.markdown(
    """
    <style>
      .block-container {padding-top: 1.6rem; padding-bottom: 2rem;}
      .logo-empresa {color: inherit; margin: 0 0 .2rem -2px;}
      [data-testid="stHeaderActionElements"], .stMarkdown h1 a, .stMarkdown h2 a, .stMarkdown h3 a {display: none !important;}
      .st-key-lembretes {border-left: 6px solid #d93025 !important; background: rgba(217,48,37,.06);}
      .lista-lembrete {margin: .2rem 0 0 1.1rem; padding: 0;} .lista-lembrete li {margin: .15rem 0;}
      .lemb-titulo {font-weight: 700; margin-top: .2rem;}
      .lemb-titulo.verm {color: #d93025;} .lemb-titulo.amar {color: #c28a00;}
      .logo-empresa svg {max-width: 100%;}
      /* esconde a barra do topo (Share, estrela, editar, GitHub, ⋮, Deploy) — fica só o app */
      /* (mantém só o botão de reabrir a barra lateral, que mora nessa mesma barra) */
      [data-testid="stToolbar"] button, [data-testid="stToolbar"] a,
      [data-testid="stToolbarActions"], [data-testid="stAppDeployButton"],
      [data-testid="stMainMenu"], [data-testid="stDecoration"], [data-testid="stStatusWidget"] {
          display: none !important;
      }
      [data-testid="stToolbar"] [data-testid="stExpandSidebarButton"],
      [data-testid="stToolbar"] [data-testid="stExpandSidebarButton"] button {
          display: inline-flex !important;
      }
      header[data-testid="stHeader"] {background: transparent !important;}
      div[data-testid="stMetric"] {
          background: rgba(128,128,128,.06); border: 1px solid rgba(128,128,128,.25); border-radius: 12px;
          padding: 14px 16px; box-shadow: 0 1px 2px rgba(16,24,40,.06);
      }
      div[data-testid="stMetricLabel"] p {font-size: .85rem; opacity: .75;}
      .st-key-kpi-red div[data-testid="stMetric"] {border-left: 5px solid #d93025;}
      .st-key-kpi-yel div[data-testid="stMetric"] {border-left: 5px solid #f2b705;}
      .st-key-kpi-grn div[data-testid="stMetric"] {border-left: 5px solid #1e8e3e;}
      .subtle {opacity: .72; font-size: .9rem;}
      .pill {display:inline-block; padding:2px 10px; border-radius:999px; font-size:.8rem; font-weight:600;}
      .pill-ok   {background: rgba(30,142,62,.16);  color: #2e9e52;}
      .pill-warn {background: rgba(242,183,5,.18);  color: #b8860b;}
      .pill-err  {background: rgba(217,48,37,.16);  color: #d93025;}
    </style>
    """,
    unsafe_allow_html=True,
)


def botao_tema() -> None:
    """Alterna o tema nativo do Streamlit (vale para tabelas e gráficos também) e recarrega a página."""
    escuro = tema_escuro()
    if st.button("☀️ Modo claro" if escuro else "🌙 Modo escuro", width="stretch", key="btn_tema"):
        novo = "Light" if escuro else "Dark"
        components.html(
            f"""<script>
            const app = window.parent;
            const chave = "stActiveTheme-" + app.location.pathname + "-v2";
            app.localStorage.setItem(chave, JSON.stringify("{novo}"));
            app.location.reload();
            </script>""",
            height=0,
        )



# ---------------------------------------------------------------- login
def exigir_login() -> None:
    """Se APP_PASSWORD estiver nos Secrets, pede a senha antes de mostrar qualquer dado."""
    senha_cfg = str(get_config("APP_PASSWORD", "") or "")
    if not senha_cfg or st.session_state.get("autenticado"):
        return
    _, meio, _ = st.columns([1, 1.2, 1])
    with meio:
        st.markdown(logo_html(220), unsafe_allow_html=True)
        st.markdown("#### Controle de Férias")
        st.caption("Acesso restrito ao RH")
        with st.form("login"):
            senha = st.text_input("Senha", type="password")
            if st.form_submit_button("Entrar", type="primary", width="stretch"):
                if hmac.compare_digest(senha.encode(), senha_cfg.encode()):
                    st.session_state["autenticado"] = True
                    st.rerun()
                st.error("Senha incorreta.")
    st.stop()


exigir_login()


# ---------------------------------------------------------------- dados
def _preparar_banco() -> bool:
    """Cria as tabelas (se faltarem). Se o banco não conectar, mostra o motivo e para a página."""
    if st.session_state.get("banco_ok"):
        return True
    try:
        init_db()
    except ErroConexaoBanco as e:
        st.error(f"**Banco de dados não conectou.** {e}", icon="🔌")
        st.caption("Ajuste em share.streamlit.io → ⋮ do app → Settings → Secrets → DATABASE_URL. "
                   "Depois de salvar, recarregue esta página.")
        st.stop()
    st.session_state["banco_ok"] = True
    return True


@st.cache_data(ttl=300, show_spinner="Carregando dados...")
def carregar_funcionarios(incluir_inativos: bool) -> List[Dict[str, Any]]:
    return listar_funcionarios(apenas_ativos=not incluir_inativos)


def limpar_cache() -> None:
    st.cache_data.clear()


def separar_empresa_depto(cargo_setor: Optional[str]):
    if not cargo_setor:
        return "-", "-"
    partes = [p.strip() for p in cargo_setor.split("|")]
    if not partes[0].upper().startswith("EMP"):
        # registro antigo, gravado só com o código do departamento
        return "Sem empresa", partes[0].replace("Depto", "").strip() or "-"
    empresa = partes[0] or "-"
    depto = next((p.replace("Depto", "").strip() for p in partes[1:] if p.startswith("Depto")), "-")
    return empresa, depto


def montar_dataframe(funcionarios: List[Dict[str, Any]]) -> pd.DataFrame:
    hoje = hoje_br()
    linhas = []
    for f in funcionarios:
        dias = calcular_dias_restantes(f.get("data_vencimento"), hoje)
        cor, situacao = classificar_status_visual(dias, f.get("status_ferias", ""))
        if not f.get("ativo", 1):
            cor, situacao = "Cinza", "Inativo"
        empresa, depto = separar_empresa_depto(f.get("cargo_setor"))
        linhas.append({
            "ID": f["id"],
            "Farol": f"{EMOJI_FAROL.get(cor, '⚪')} {situacao}",
            "Cor": cor,
            "Matrícula": f.get("matricula") or "-",
            "Nome": f["nome"],
            "Empresa": empresa,
            "Depto": depto,
            "Admissão": iso_para_date(f.get("data_admissao")),
            "Aquisitivo início": iso_para_date(f.get("periodo_aquisitivo_inicio")),
            "Aquisitivo fim": iso_para_date(f.get("periodo_aquisitivo_fim")),
            "Vencimento": iso_para_date(f.get("data_vencimento")),
            "Dias": dias,
            "Status": f.get("status_ferias") or "Não Programada",
            "Conferir": bool(f.get("conferencia_manual")),
            "Motivo conferência": f.get("motivo_conferencia") or "",
            "Observações": f.get("observacoes") or "",
            "Férias início": iso_para_date(f.get("ferias_inicio")),
            "Férias fim": iso_para_date(f.get("ferias_fim")),
            "Dias de férias": f.get("ferias_dias"),
            "Abono (dias)": int(f.get("abono_dias") or 0),
            "Ativo": bool(f.get("ativo", 1)),
        })
    df = pd.DataFrame(linhas)
    if not df.empty:
        df["Dias"] = df["Dias"].astype("Int64")
        df = df.sort_values(by="Dias", ascending=True, na_position="last").reset_index(drop=True)
    return df


def colorir_linhas(df: pd.DataFrame):
    def _estilo(row):
        cores = CORES_FAROL_ESCURO if tema_escuro() else CORES_FAROL
        cor = cores.get(row["Cor"], "rgba(128,128,128,.12)")
        return [f"background-color: {cor}" if c in ("Farol", "Dias") else "" for c in row.index]
    return df.style.apply(_estilo, axis=1)


def _nome_aba(texto: str, usados: set) -> str:
    import re as _re
    base = _re.sub(r"[\[\]:*?/\\]", "", texto).replace("Emp ", "")[:31].strip() or "Empresa"
    nome, i = base, 2
    while nome in usados:
        sufixo = f" ({i})"
        nome, i = base[: 31 - len(sufixo)] + sufixo, i + 1
    usados.add(nome)
    return nome


def _escrever_aba(writer, df: pd.DataFrame, nome_aba: str) -> None:
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    export = df.drop(columns=["ID", "Cor", "Ativo", "Motivo conferência"], errors="ignore").copy()
    export["Conferir"] = export["Conferir"].map({True: "Sim", False: "Não"})
    export = export.rename(columns={"Farol": "Situação", "Vencimento": "Data limite", "Dias": "Dias restantes"})
    export.to_excel(writer, index=False, sheet_name=nome_aba)
    ws = writer.sheets[nome_aba]
    cab = PatternFill("solid", fgColor="1F4E78")
    for cell in ws[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = cab
        cell.alignment = Alignment(horizontal="center", vertical="center")
    fills = {k: PatternFill("solid", fgColor=v.lstrip("#").upper()) for k, v in CORES_FAROL.items()}
    for i, cor in enumerate(df["Cor"].tolist(), start=2):
        if cor in fills:
            ws.cell(row=i, column=1).fill = fills[cor]
    for idx, col in enumerate(export.columns, start=1):
        letra = get_column_letter(idx)
        if col in ("Admissão", "Aquisitivo início", "Aquisitivo fim", "Data limite", "Férias início", "Férias fim"):
            for c in ws[letra][1:]:
                c.number_format = "DD/MM/YYYY"
        largura = max([len(str(col))] + [len(str(v)) for v in export[col].head(300)])
        ws.column_dimensions[letra].width = min(max(largura + 2, 10), 45)
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions


def gerar_excel(df: pd.DataFrame, por_empresa: bool = True) -> bytes:
    """Aba 'Todas' + (opcional) uma aba por empresa, já com cores do farol e datas BR."""
    buf = io.BytesIO()
    usados: set = set()
    with pd.ExcelWriter(buf, engine="openpyxl") as writer:
        _escrever_aba(writer, df, _nome_aba("Todas as empresas", usados))
        if por_empresa and not df.empty:
            for emp in ordenar_empresas(df):
                _escrever_aba(writer, df[df["Empresa"] == emp], _nome_aba(emp, usados))
    return buf.getvalue()


def ordenar_empresas(df: pd.DataFrame) -> List[str]:
    """Empresas mais urgentes primeiro (mais vermelhos, depois amarelos), depois por nome."""
    resumo = df.groupby("Empresa")["Cor"].agg(
        verm=lambda c: (c == "Vermelho").sum(), amar=lambda c: (c == "Amarelo").sum()
    ).reset_index()
    resumo = resumo.sort_values(["verm", "amar", "Empresa"], ascending=[False, False, True])
    return resumo["Empresa"].tolist()


COLUNAS_TABELA = {
    "Farol": st.column_config.TextColumn("Farol", width="medium"),
    "Admissão": st.column_config.DateColumn("Admissão", format="DD/MM/YYYY"),
    "Aquisitivo início": st.column_config.DateColumn("Aquisitivo início", format="DD/MM/YYYY"),
    "Aquisitivo fim": st.column_config.DateColumn("Aquisitivo fim", format="DD/MM/YYYY"),
    "Vencimento": st.column_config.DateColumn("Vencimento", format="DD/MM/YYYY"),
    "Dias": st.column_config.NumberColumn("Dias restantes", format="%d d"),
    "Conferir": st.column_config.CheckboxColumn("Conferir?"),
    "Nome": st.column_config.TextColumn("Nome", width="large"),
}


def selo(ok: bool, texto_ok: str, texto_nok: str, aviso: bool = False) -> str:
    if ok:
        return f"<span class='pill pill-ok'>✔ {texto_ok}</span>"
    classe = "pill-warn" if aviso else "pill-err"
    return f"<span class='pill {classe}'>✖ {texto_nok}</span>"


# ---------------------------------------------------------------- carga
_preparar_banco()
mostrar_inativos = bool(st.session_state.get("mostrar_inativos", False))
df_total = montar_dataframe(carregar_funcionarios(mostrar_inativos))
df_ativos = df_total[df_total["Ativo"]] if not df_total.empty else df_total
FEITO = ["Concedida", "Concluída"]


def salvar(func_id: int, dados: Dict[str, Any], aviso: str) -> None:
    atualizar_funcionario_manual(func_id, dados)
    limpar_cache()
    st.toast(aviso, icon="✅")


# ---------------------------------------------------------------- pop-up de alertas
@st.dialog("🔔 Férias que precisam de atenção", width="large")
def popup_alertas(pend: pd.DataFrame) -> None:
    vencidas = pend[pend["Dias"] < 0].sort_values("Dias")
    hoje_amanha = pend[(pend["Dias"] >= 0) & (pend["Dias"] <= 1)]
    tres_dias = pend[(pend["Dias"] >= 2) & (pend["Dias"] <= 3)]
    ate_30 = pend[(pend["Dias"] >= 4) & (pend["Dias"] <= 30)]

    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Vencidas", len(vencidas))
    c2.metric("Hoje / amanhã", len(hoje_amanha))
    c3.metric("Em 2–3 dias", len(tres_dias))
    c4.metric("Em até 30 dias", len(ate_30))

    colunas = ["Nome", "Empresa", "Vencimento", "Dias", "Status"]
    blocos = [
        ("🔴 Vencidas — conceder com urgência (risco de pagamento em dobro)", vencidas, "error"),
        ("⏰ Vencem hoje ou amanhã", hoje_amanha, "error"),
        ("🟠 Vencem em 2 a 3 dias", tres_dias, "warning"),
        ("🟡 Vencem em até 30 dias", ate_30, "info"),
    ]
    for titulo, dados, tipo in blocos:
        if dados.empty:
            continue
        getattr(st, tipo)(f"**{titulo}** ({len(dados)})")
        st.dataframe(dados[colunas], column_config=COLUNAS_TABELA, hide_index=True, width="stretch",
                     height=min(35 * (len(dados) + 1) + 3, 250))

    st.caption("Para tirar alguém desta lista: na tela 📋 Férias, clique em *📅 Agendar* ao lado do nome e informe as datas.")
    if st.button("Entendi, vou ver a lista", type="primary", width="stretch"):
        st.rerun()



# ---------------------------------------------------------------- cabeçalho
c_logo, c_tit = st.columns([1, 5], vertical_alignment="center")
c_logo.markdown(logo_html(150), unsafe_allow_html=True)
c_tit.markdown("## Controle de Férias")
c_tit.caption(f"Hoje é {hoje_br().strftime('%d/%m/%Y')}")

pend_alerta = (
    df_ativos[~df_ativos["Status"].isin(FEITO) & df_ativos["Dias"].notna() & (df_ativos["Dias"] <= 30)]
    if not df_ativos.empty else df_ativos
)
if not pend_alerta.empty and not st.session_state.get("popup_mostrado"):
    st.session_state["popup_mostrado"] = True
    popup_alertas(pend_alerta)

aba_ferias, aba_atualizar, aba_mais = st.tabs(["📋 Férias", "📥 Atualizar dados", "⚙️ Mais"])


# ---------------------------------------------------------------- férias (tela principal)
def texto_prazo(dias) -> str:
    if pd.isna(dias):
        return "sem data limite"
    d = int(dias)
    if d < 0:
        return f"**venceu há {abs(d)} dia{'s' if abs(d) != 1 else ''}**"
    if d == 0:
        return "**vence hoje**"
    if d == 1:
        return "**vence amanhã**"
    return f"vence em {d} dias"


def periodo_txt(ini, fim, abono=0) -> str:
    if ini is None or pd.isna(ini):
        return ""
    if fim is None or pd.isna(fim):
        txt = f"a partir de {ini.strftime('%d/%m/%Y')}"
    else:
        dias = (fim - ini).days + 1
        txt = f"{ini.strftime('%d/%m/%Y')} a {fim.strftime('%d/%m/%Y')} ({dias} dias)"
    try:
        ab = int(abono or 0)
    except (TypeError, ValueError):
        ab = 0
    return txt + (f" + {ab} dias de abono" if ab else " · sem abono")


def _buscar_func(func_id: int) -> Optional[Dict[str, Any]]:
    return next((f for f in carregar_funcionarios(mostrar_inativos) if f["id"] == func_id), None)


@st.dialog("📅 Agendar férias")
def dialogo_agendar(func_id: int) -> None:
    func = _buscar_func(func_id)
    if func is None:
        return
    limite = iso_para_date(func.get("data_vencimento"))
    st.markdown(f"**{func['nome']}**")
    if limite:
        st.caption(f"Data limite para sair de férias (do relatório): **{limite.strftime('%d/%m/%Y')}**")

    abono_atual = int(func.get("abono_dias") or 0)
    tipo = st.radio("Abono pecuniário (vender dias)", ["Sem abono", "Com abono"], horizontal=True,
                    index=1 if abono_atual else 0, key=f"ag_tipo_{func_id}",
                    help="Com abono, a pessoa vende parte das férias (até 1/3, ou seja, até 10 dias) e recebe em dinheiro.")
    com_abono = tipo == "Com abono"

    c1, c2, c3 = st.columns([1.4, 1, 1])
    inicio = c1.date_input("Primeiro dia de férias", value=iso_para_date(func.get("ferias_inicio")) or hoje_br(),
                           format="DD/MM/YYYY", key=f"ag_ini_{func_id}")
    dias_padrao = int(func.get("ferias_dias") or (20 if com_abono else 30))
    dias = c2.number_input("Dias de férias", min_value=5, max_value=30, step=1,
                           value=min(dias_padrao, 20) if com_abono and dias_padrao > 20 else dias_padrao,
                           key=f"ag_dias_{func_id}_{tipo}")
    abono = 0
    if com_abono:
        abono = c3.number_input("Dias vendidos", min_value=1, max_value=10, step=1,
                                value=abono_atual or 10, key=f"ag_abono_{func_id}")
    else:
        c3.markdown("<div style='padding-top:2rem' class='subtle'>sem venda</div>", unsafe_allow_html=True)

    fim = inicio + timedelta(days=int(dias) - 1)
    volta = fim + timedelta(days=1)
    resumo = (f"Férias de **{inicio.strftime('%d/%m/%Y')}** a **{fim.strftime('%d/%m/%Y')}** ({int(dias)} dias)"
              + (f" + **{int(abono)} dias vendidos** (abono)" if abono else " · sem abono")
              + f"  \nVolta ao trabalho em **{volta.strftime('%d/%m/%Y')}**")
    st.info(resumo, icon="🗓️")
    problemas = []
    if int(dias) + int(abono) > 30:
        problemas.append(f"Férias ({int(dias)}) + abono ({int(abono)}) passam de 30 dias.")
    if limite and inicio > limite:
        problemas.append(f"O início é **depois da data limite** ({limite.strftime('%d/%m/%Y')}): risco de pagamento em dobro.")
    if int(dias) < 30 and int(dias) + int(abono) < 30:
        st.caption(f"Sobram {30 - int(dias) - int(abono)} dia(s) para outro período (lembrando: um período precisa ter "
                   "no mínimo 14 dias e os outros no mínimo 5).")
    for pr in problemas:
        st.warning(pr, icon="⚠️")

    obs = st.text_input("Observação (opcional)", value=func.get("observacoes") or "", key=f"ag_obs_{func_id}")
    if st.button("💾 Salvar agendamento", type="primary", width="stretch", key=f"ag_salvar_{func_id}",
                 disabled=int(dias) + int(abono) > 30):
        salvar(func_id, {"status_ferias": "Programada", "ferias_inicio": inicio.isoformat(),
                         "ferias_fim": fim.isoformat(), "ferias_dias": int(dias), "abono_dias": int(abono),
                         "observacoes": obs.strip()},
               f"{func['nome']}: férias agendadas")
        st.rerun()


def editar_detalhes(func_id: int, linha: pd.Series, chave: str) -> None:
    """Conteúdo do botão ✏️: período das férias, observação e situação."""
    func = _buscar_func(func_id)
    if func is None:
        return
    with st.form(f"det_{chave}_{func_id}", border=False):
        status_atual = func.get("status_ferias") if func.get("status_ferias") in STATUS_OPCOES else "Não Programada"
        novo_status = st.selectbox("Situação das férias", STATUS_OPCOES, index=STATUS_OPCOES.index(status_atual),
                                   key=f"st_{chave}_{func_id}")
        p1, p2 = st.columns(2)
        f_ini = p1.date_input("Férias: início", value=iso_para_date(func.get("ferias_inicio")), format="DD/MM/YYYY",
                              key=f"fi_{chave}_{func_id}")
        f_fim = p2.date_input("Férias: último dia", value=iso_para_date(func.get("ferias_fim")), format="DD/MM/YYYY",
                              key=f"ff_{chave}_{func_id}")
        ab = st.number_input("Abono: dias vendidos (0 = sem abono)", min_value=0, max_value=10, step=1,
                             value=int(func.get("abono_dias") or 0), key=f"ab_{chave}_{func_id}")
        obs = st.text_area("Observação", value=func.get("observacoes") or "", height=70,
                           placeholder="Ex.: vai dividir em 2 períodos", key=f"ob_{chave}_{func_id}")
        with st.expander("Corrigir a data limite do relatório (raro)"):
            nova_data = st.date_input("Data limite (como veio do Nasajon)",
                                      value=iso_para_date(func.get("data_vencimento")), format="DD/MM/YYYY",
                                      key=f"dl_{chave}_{func_id}")
        if st.form_submit_button("💾 Salvar", type="primary", width="stretch"):
            if f_ini and f_fim and f_fim < f_ini:
                st.error("O último dia não pode ser antes do início.")
            else:
                dados = {"status_ferias": novo_status, "observacoes": obs.strip(),
                         "ferias_inicio": f_ini.isoformat() if f_ini else None,
                         "ferias_fim": f_fim.isoformat() if f_fim else None,
                         "ferias_dias": ((f_fim - f_ini).days + 1) if (f_ini and f_fim) else None,
                         "abono_dias": int(ab)}
                if f_ini and novo_status == "Não Programada":
                    dados["status_ferias"] = "Programada"
                if nova_data and nova_data.isoformat() != func.get("data_vencimento"):
                    dados["data_vencimento"] = nova_data.isoformat()
                salvar(func_id, dados, "Salvo!")
                if google_configurado() and "data_vencimento" in dados:
                    sincronizar_evento_funcionario({**func, **dados})
                st.rerun()
    if not linha["Ativo"] and st.button("Voltar a ativo", key=f"rat_{chave}_{func_id}"):
        reativar_funcionario(func_id)
        limpar_cache()
        st.rerun()


def linha_funcionario(r: pd.Series, grupo: str) -> None:
    fid = int(r["ID"])
    with st.container(border=True):
        c_info, c_acao, c_edit = st.columns([6, 2.2, 0.8], vertical_alignment="center")
        emoji = EMOJI_FAROL.get(r["Cor"], "⚪") if grupo != "feitas" else "✅"
        venc = r["Vencimento"].strftime("%d/%m/%Y") if pd.notna(r["Vencimento"]) else "-"
        periodo = periodo_txt(r["Férias início"], r["Férias fim"], r["Abono (dias)"])
        linhas = [f"{emoji} **{r['Nome']}**"]
        if grupo == "falta":
            linhas.append(f"<span class='subtle'>{r['Empresa'].replace('Emp ', '')} · data limite {venc} · </span>"
                          f"{texto_prazo(r['Dias'])}")
        elif grupo == "agendadas":
            linhas.append(f"🗓️ <b>Férias: {periodo or 'datas não informadas'}</b>")
            linhas.append(f"<span class='subtle'>{r['Empresa'].replace('Emp ', '')} · data limite {venc}</span>")
        else:
            linhas.append(f"<span class='subtle'>{r['Empresa'].replace('Emp ', '')}"
                          + (f" · férias {periodo}" if periodo else " · férias tiradas") + "</span>")
        if r["Observações"]:
            linhas.append(f"<span class='subtle'>📝 {r['Observações']}</span>")
        c_info.markdown("  \n".join(linhas), unsafe_allow_html=True)

        if grupo == "falta":
            if c_acao.button("📅 Agendar", key=f"ag_{fid}", width="stretch", type="primary"):
                dialogo_agendar(fid)
        elif grupo == "agendadas":
            if c_acao.button("✅ Já tirou", key=f"ok_{fid}", width="stretch", type="primary"):
                salvar(fid, {"status_ferias": "Concedida"}, f"{r['Nome']}: férias concedidas")
                st.rerun()
        else:
            if c_acao.button("↩️ Desfazer", key=f"dz_{fid}", width="stretch"):
                salvar(fid, {"status_ferias": "Programada"}, f"{r['Nome']}: voltou para agendadas")
                st.rerun()
        with c_edit.popover("✏️", help="Editar datas das férias e observação"):
            editar_detalhes(fid, r, grupo)


with aba_ferias:
    if df_total.empty:
        st.info("Ainda não tem ninguém cadastrado. Vá em **📥 Atualizar dados** e envie o relatório do Nasajon.")
    else:
        base = df_total if mostrar_inativos else df_ativos
        grupos = {
            "falta": base[base["Status"] == "Não Programada"],
            "agendadas": base[base["Status"] == "Programada"],
            "feitas": base[base["Status"].isin(FEITO)],
        }
        # ---- LEMBRETES: quem está vencido ou vence em até 30 dias (e ainda não tirou férias)
        pend = base[~base["Status"].isin(FEITO) & base["Dias"].notna()]
        vencidas_l = pend[pend["Dias"] < 0].sort_values("Dias")
        proximas_l = pend[(pend["Dias"] >= 0) & (pend["Dias"] <= 30)].sort_values("Dias")
        if len(vencidas_l) or len(proximas_l):
            with st.container(border=True, key="lembretes"):
                t1, t2 = st.columns([5, 1.3], vertical_alignment="center")
                t1.markdown(f"### 🔔 Lembretes  \n<span class='subtle'>{len(vencidas_l)} com férias vencidas · "
                            f"{len(proximas_l)} vencendo nos próximos 30 dias</span>", unsafe_allow_html=True)
                if t2.button("Ver tudo", key="abrir_popup", width="stretch"):
                    popup_alertas(pd.concat([vencidas_l, proximas_l]))

                def _itens(df_l: pd.DataFrame, limite: int = 8) -> str:
                    linhas = []
                    for _, x in df_l.head(limite).iterrows():
                        d = int(x["Dias"])
                        quando = (f"venceu há {abs(d)} dia{'s' if abs(d) != 1 else ''}" if d < 0
                                  else "vence hoje" if d == 0 else "vence amanhã" if d == 1 else f"vence em {d} dias")
                        per = periodo_txt(x["Férias início"], x["Férias fim"], x["Abono (dias)"])
                        sit = (f" · <i>agendada: {per}</i>" if per else " · <i>agendada</i>") if x["Status"] == "Programada" else ""
                        linhas.append(f"<li><b>{x['Nome']}</b> — {quando}"
                                      f" <span class='subtle'>({x['Empresa'].replace('Emp ', '')}){sit}</span></li>")
                    resto = len(df_l) - limite
                    if resto > 0:
                        linhas.append(f"<li class='subtle'>… e mais {resto}. Clique em <b>Ver tudo</b>.</li>")
                    return "<ul class='lista-lembrete'>" + "".join(linhas) + "</ul>"

                l1, l2 = st.columns(2)
                with l1:
                    st.markdown(f"<div class='lemb-titulo verm'>🔴 Férias vencidas ({len(vencidas_l)})</div>",
                                unsafe_allow_html=True)
                    if len(vencidas_l):
                        st.markdown(_itens(vencidas_l), unsafe_allow_html=True)
                    else:
                        st.caption("Ninguém com férias vencidas. 👏")
                with l2:
                    st.markdown(f"<div class='lemb-titulo amar'>⏰ Vencem em até 30 dias ({len(proximas_l)})</div>",
                                unsafe_allow_html=True)
                    if len(proximas_l):
                        st.markdown(_itens(proximas_l), unsafe_allow_html=True)
                    else:
                        st.caption("Ninguém vencendo nos próximos 30 dias.")
        else:
            st.success("Sem lembretes: ninguém com férias vencidas ou vencendo nos próximos 30 dias. 👏", icon="✅")

        rotulos = {
            "falta": f"⏳ Falta agendar ({len(grupos['falta'])})",
            "agendadas": f"📅 Agendadas ({len(grupos['agendadas'])})",
            "feitas": f"✅ Já tiraram ({len(grupos['feitas'])})",
        }
        escolha = st.segmented_control("Mostrar", list(rotulos), default="falta", format_func=lambda k: rotulos[k],
                                       label_visibility="collapsed", key="grupo_lista") or "falta"

        f1, f2 = st.columns([3, 2])
        busca = f1.text_input("Buscar", placeholder="🔎 Buscar por nome ou matrícula", label_visibility="collapsed")
        empresas = ["Todas as empresas"] + sorted(base["Empresa"].unique().tolist())
        emp = f2.selectbox("Empresa", empresas, label_visibility="collapsed")

        lista = grupos[escolha]
        if busca.strip():
            b = busca.strip()
            lista = lista[lista["Nome"].str.contains(b, case=False, na=False)
                          | lista["Matrícula"].str.contains(b, case=False, na=False)]
        if emp != "Todas as empresas":
            lista = lista[lista["Empresa"] == emp]
        lista = lista.sort_values("Dias", na_position="last")

        if lista.empty:
            st.caption("Ninguém aqui.")
        else:
            limite = st.session_state.get(f"qtd_{escolha}", 20)
            for _, r in lista.head(limite).iterrows():
                linha_funcionario(r, escolha)
            if len(lista) > limite:
                if st.button(f"Mostrar mais ({len(lista) - limite} restantes)", width="stretch"):
                    st.session_state[f"qtd_{escolha}"] = limite + 20
                    st.rerun()

# ---------------------------------------------------------------- atualizar dados
with aba_atualizar:
    st.markdown("#### Atualizar com o relatório do mês")
    st.caption("Envie o **PDF do Nasajon** (Controle de Férias) ou uma **planilha Excel/CSV**. "
               "O sistema lê sozinho, você confere os números e clica em **Salvar**. "
               "Nada se perde: status, observações e histórico continuam, e um backup é feito antes.")
    if st.session_state.get("import_msg"):
        st.success(st.session_state.pop("import_msg"))
        for _m in st.session_state.pop("import_avisos", []):
            st.warning(_m)

    arquivo = st.file_uploader("Arquivo", type=["pdf", "xlsx", "xlsm", "xls", "csv"], label_visibility="collapsed")
    if arquivo is not None:
        assinatura = f"{arquivo.name}|{arquivo.size}"
        if st.session_state.get("arq_assinatura") != assinatura:
            with st.spinner("Lendo o arquivo..."):
                if arquivo.name.lower().endswith(".pdf"):
                    regs, avisos = extrair_ferias_pdf(arquivo)
                else:
                    regs, avisos = extrair_ferias_planilha(arquivo, arquivo.name)
            st.session_state.update(arq_assinatura=assinatura, arq_registros=regs, arq_avisos=avisos,
                                    arq_nome=arquivo.name)

        regs = st.session_state.get("arq_registros") or []
        for av in st.session_state.get("arq_avisos", []):
            st.warning(av)

        if regs:
            prev = pd.DataFrame([{
                "Conferir": bool(r.get("conferencia_manual")),
                "Matrícula": r.get("matricula") or "-",
                "Nome": r["nome"],
                "Empresa": separar_empresa_depto(r.get("cargo_setor"))[0],
                "Depto": separar_empresa_depto(r.get("cargo_setor"))[1],
                "Admissão": iso_para_date(r.get("data_admissao")),
                "Vencimento": iso_para_date(r.get("data_vencimento")),
                "Motivo": r.get("motivo_conferencia") or "",
            } for r in regs])
            m1, m2, m3 = st.columns(3)
            m1.metric("Funcionários no arquivo", len(prev))
            m2.metric("Empresas", prev["Empresa"].nunique())
            m3.metric("Para conferir", int(prev["Conferir"].sum()))
            with st.expander("Ver a lista antes de salvar"):
                st.dataframe(prev, column_config={**COLUNAS_TABELA,
                             "Vencimento": st.column_config.DateColumn("Data limite", format="DD/MM/YYYY")},
                             hide_index=True, width="stretch", height=min(35 * (len(prev) + 1) + 3, 420))
            inativar = st.checkbox(
                "Quem não estiver neste arquivo foi desligado (tirar dos alertas)", value=True,
                help="Vale só para as empresas que vieram no arquivo. Desmarque se o arquivo estiver incompleto.",
            )
            if st.button("💾 Salvar no sistema", type="primary", width="stretch"):
                with st.spinner("Salvando..."):
                    res = upsert_funcionarios_importacao(regs, st.session_state["arq_nome"], inativar_ausentes=inativar)
                limpar_cache()
                msg = (f"Pronto! {res['novos']} novo(s), {res['atualizados']} atualizado(s)"
                       + (f", {res['inativados']} desligado(s)" if res.get("inativados") else "") + ".")
                avisos_imp = []
                if google_configurado() and res["ids_afetados_agenda"]:
                    with st.spinner("Atualizando Google Agenda..."):
                        r_cal = sincronizar_todos_pendentes(res["ids_afetados_agenda"])
                    msg += f" Google Agenda: {r_cal['sucessos']}/{r_cal['total']}."
                    avisos_imp = r_cal["erros"][:5]
                st.session_state["import_msg"] = msg
                st.session_state["import_avisos"] = avisos_imp
                for k in ("arq_registros", "arq_avisos", "arq_nome"):
                    st.session_state.pop(k, None)
                st.rerun()

    logs = listar_logs_importacao(10)
    if logs:
        with st.expander("Últimas atualizações"):
            st.dataframe(pd.DataFrame([{
                "Quando": fmt_br(l["importado_em"], com_hora=True), "Arquivo": l["arquivo_nome"],
                "Lidos": l["total_lidos"], "Novos": l["novos"], "Atualizados": l["atualizados"],
            } for l in logs]), hide_index=True, width="stretch")


# ---------------------------------------------------------------- mais
with aba_mais:
    m1, m2, m3 = st.columns(3, vertical_alignment="center")
    with m1:
        botao_tema()
    m2.download_button(
        "📥 Baixar planilha Excel", data=gerar_excel(df_total, por_empresa=True) if not df_total.empty else b"",
        file_name=f"controle_ferias_{hoje_br().strftime('%Y%m%d')}.xlsx",
        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        width="stretch", disabled=df_total.empty,
        help="Uma aba com todos + uma aba por empresa. Guarda também o status e as observações (serve de backup).",
    )
    m3.toggle("Mostrar desligados", key="mostrar_inativos",
              help="Mostra também quem saiu da empresa (não recebe alertas).")
    st.divider()
    sub_proj, sub_hist, sub_cfg = st.tabs(["📆 Vencimentos por mês", "📜 Histórico", "⚙️ Configurações"])

    with sub_proj:
        base = df_ativos[df_ativos["Vencimento"].notna() & ~df_ativos["Status"].isin(["Concedida", "Concluída"])] \
            if not df_ativos.empty else df_ativos
        if base.empty:
            st.info("Sem vencimentos pendentes para projetar.")
        else:
            meses = st.slider("Meses à frente", 3, 24, 12)
            hoje = hoje_br()
            ini = pd.Timestamp(hoje.year, hoje.month, 1)
            fim = ini + pd.DateOffset(months=meses)
            proj = base.copy()
            proj["Mês"] = pd.to_datetime(proj["Vencimento"]).dt.to_period("M").dt.to_timestamp()
            vencidas_antes = proj[proj["Mês"] < ini]
            proj = proj[(proj["Mês"] >= ini) & (proj["Mês"] < fim)]

            if not vencidas_antes.empty:
                st.error(f"{len(vencidas_antes)} funcionário(s) com vencimento em meses anteriores ainda sem férias concedidas.")

            grade = pd.DataFrame({"Mês": pd.date_range(ini, periods=meses, freq="MS")})
            cont = proj.groupby(["Mês", "Empresa"]).size().reset_index(name="Qtd")
            grafico = grade.merge(cont, on="Mês", how="left")
            grafico["Empresa"] = grafico["Empresa"].fillna(proj["Empresa"].iloc[0] if not proj.empty else "-")
            grafico["Qtd"] = grafico["Qtd"].fillna(0).astype(int)
            grafico["Mês (rótulo)"] = grafico["Mês"].dt.strftime("%Y-%m")  # AAAA-MM mantém a ordem certa
            st.bar_chart(grafico, x="Mês (rótulo)", y="Qtd", color="Empresa" if proj["Empresa"].nunique() > 1 else None,
                         height=320, x_label="Mês de vencimento", y_label="Funcionários")

            for mes, grupo in proj.sort_values("Vencimento").groupby("Mês"):
                with st.expander(f"{mes.strftime('%m/%Y')} — {len(grupo)} funcionário(s)"):
                    st.dataframe(grupo[["Farol", "Nome", "Empresa", "Vencimento", "Dias", "Status"]],
                                 column_config=COLUNAS_TABELA, hide_index=True, width="stretch")


    with sub_hist:
        t1, t2 = st.tabs(["Alertas enviados", "Alterações cadastrais"])
        with t1:
            al = listar_historico_alertas()
            if al:
                st.dataframe(pd.DataFrame([{
                    "Quando": fmt_br(a["enviado_em"], True), "Funcionário": a["nome"], "Alerta": a["detalhes"],
                    "Vencimento": fmt_br(a["data_vencimento_ref"]), "Canal": a["canal"], "Para": a["destinatario"],
                } for a in al]), hide_index=True, width="stretch")
            else:
                st.info("Nenhum alerta enviado até agora.")
        with t2:
            alt = listar_historico_alteracoes()
            if alt:
                st.dataframe(pd.DataFrame([{
                    "Quando": fmt_br(a["alterado_em"], True), "Funcionário": a["nome"], "Campo": a["campo"],
                    "De": a["valor_anterior"], "Para": a["valor_novo"], "Origem": a["origem"],
                } for a in alt]), hide_index=True, width="stretch")
            else:
                st.info("Nenhuma alteração registrada.")


    with sub_cfg:
        st.markdown("#### Status das integrações")
        pg = usando_postgres()
        st.markdown(
            f"**Banco de dados:** {selo(pg, 'Supabase/Postgres (permanente)', 'SQLite local — os dados somem no redeploy do Streamlit Cloud', aviso=True)}<br>"
            f"**E-mail (SMTP):** {selo(smtp_configurado(), 'configurado', 'falta configurar nos Secrets')}<br>"
            f"**Google Agenda:** {selo(google_configurado(), 'credenciais encontradas', 'falta GOOGLE_SERVICE_ACCOUNT_JSON')}<br>"
            f"**Login:** {selo(bool(get_config('APP_PASSWORD', '')), 'protegido por senha', 'sem senha — qualquer um com o link vê os dados', aviso=True)}",
            unsafe_allow_html=True,
        )
        if str(get_config("GOOGLE_CALENDAR_ID", "primary") or "primary") == "primary" and google_configurado():
            st.warning("GOOGLE_CALENDAR_ID está como `primary`: com conta de serviço, isso grava numa agenda que ninguém vê. "
                       "Use o ID da agenda do RH e compartilhe ela com o e-mail da conta de serviço.")

        st.divider()
        st.markdown("#### Testes e ações manuais")
        a1, a2, a3 = st.columns(3)
        if a1.button("✉️ Enviar e-mail de teste", width="stretch"):
            ok, msg = enviar_email_teste()
            (st.success if ok else st.error)(msg)
        if a2.button("🗓️ Testar Google Agenda", width="stretch"):
            ok, msg = testar_conexao_google()
            (st.success if ok else st.error)(msg)
        if a3.button("💾 Gerar backup agora", width="stretch"):
            st.success(f"Backup: `{criar_backup('manual_painel')}`")

        b1, b2, b3 = st.columns(3)
        if b1.button("📧 Disparar alertas por e-mail agora", width="stretch"):
            r = processar_notificacoes(executar_email=True, executar_popup=False)
            (st.success if r["email_ok"] else st.error)(r["email_msg"])
        if b2.button("🔁 Sincronizar todos com a Agenda", width="stretch"):
            with st.spinner("Sincronizando..."):
                r_cal = sincronizar_todos_pendentes()
            st.info(f"Sincronizados: {r_cal['sucessos']}/{r_cal['total']}")
            for e in r_cal["erros"][:5]:
                st.warning(e)
        if not pg and os.path.exists(DB_PATH):
            with open(DB_PATH, "rb") as fh:
                b3.download_button("⬇️ Baixar banco (.db)", fh.read(), file_name="controle_ferias.db",
                                   width="stretch")

        st.caption("Regras de alerta: 1º aviso entre 90 e 4 dias antes · 2º aviso 3–2 dias antes · último aviso 1 dia antes/no dia. "
                   "Cada aviso é enviado uma única vez por funcionário e vencimento. O envio automático roda todo dia às 8h "
                   "pelo GitHub Actions.")
