"""Painel Streamlit — Controle e Alerta de Vencimento de Férias."""
import hmac
import io
import os
from datetime import date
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
    historico_funcionario,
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
        if col in ("Admissão", "Aquisitivo início", "Aquisitivo fim", "Data limite"):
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

with st.sidebar:
    st.markdown(logo_html(170), unsafe_allow_html=True)
    st.markdown("**Controle de Férias**")
    st.caption(f"Hoje: {hoje_br().strftime('%d/%m/%Y')}")
    botao_tema()
    mostrar_inativos = st.toggle("Mostrar desligados", value=False,
                                 help="Mostra também quem saiu da empresa (não recebe alertas).")
    if st.button("🔄 Recarregar dados", width="stretch"):
        limpar_cache()
        st.rerun()
    if st.session_state.get("autenticado") and st.button("Sair", width="stretch"):
        st.session_state.clear()
        st.rerun()
    st.divider()
    st.caption("**Como usar**\n\n"
               "1. Todo mês, em **📥 Atualizar dados**, envie o relatório do Nasajon (PDF) ou a planilha.\n"
               "2. Em **🏠 Início**, veja quem está vencendo.\n"
               "3. Clique no funcionário e marque as férias como **Programada** ou **Concedida**.")

df_total = montar_dataframe(carregar_funcionarios(mostrar_inativos))
df_ativos = df_total[df_total["Ativo"]] if not df_total.empty else df_total


def salvar_status(func_id: int, status: str) -> None:
    atualizar_funcionario_manual(func_id, {"status_ferias": status})
    limpar_cache()
    st.toast(f"Status salvo: {status}", icon="✅")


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

    st.caption("Para tirar alguém desta lista: em 🏠 Início, clique no nome e use o botão *✅ Férias concedidas*.")
    if st.button("Entendi", type="primary", width="stretch"):
        st.rerun()


# ---------------------------------------------------------------- cabeçalho
st.markdown("## Controle de Férias")

pend_alerta = (
    df_ativos[~df_ativos["Status"].isin(["Concedida", "Concluída"]) & df_ativos["Dias"].notna() & (df_ativos["Dias"] <= 30)]
    if not df_ativos.empty else df_ativos
)
if not pend_alerta.empty:
    vencidas = int((pend_alerta["Dias"] < 0).sum())
    criticas = len(pend_alerta) - vencidas
    partes = []
    if vencidas:
        partes.append(f"**{vencidas}** com férias **vencidas**")
    if criticas:
        partes.append(f"**{criticas}** vencendo nos próximos **30 dias**")
    b1, b2 = st.columns([5, 1], vertical_alignment="center")
    b1.error("Atenção: " + " e ".join(partes) + ".", icon="⚠️")
    abrir = b2.button("🔔 Ver lista", width="stretch")
    # abre sozinho uma vez por sessão (ao entrar no sistema) e sempre que clicar no botão
    if abrir or not st.session_state.get("popup_mostrado"):
        st.session_state["popup_mostrado"] = True
        popup_alertas(pend_alerta)

if not df_ativos.empty and (df_ativos["Empresa"] == "Sem empresa").any():
    st.warning("Alguns funcionários estão sem empresa (vieram da versão antiga). "
               "Envie o relatório de novo em **📥 Atualizar dados** que o sistema corrige sozinho.")

total = len(df_ativos)
n_verm = int((df_ativos["Cor"] == "Vermelho").sum()) if total else 0
n_amar = int((df_ativos["Cor"] == "Amarelo").sum()) if total else 0
n_verd = int((df_ativos["Cor"] == "Verde").sum()) if total else 0
k1, k2, k3, k4 = st.columns(4)
with k1.container(key="kpi-red"):
    st.metric("🔴 Urgente (até 30 dias)", n_verm, help="Vencidas ou vencendo nos próximos 30 dias")
with k2.container(key="kpi-yel"):
    st.metric("🟡 Atenção (31 a 90 dias)", n_amar)
with k3.container(key="kpi-grn"):
    st.metric("🟢 No prazo", n_verd)
k4.metric("👥 Funcionários", total)

aba_inicio, aba_atualizar, aba_func, aba_mais = st.tabs(
    ["🏠 Início", "📥 Atualizar dados", "👤 Funcionário", "⚙️ Mais"]
)


# ---------------------------------------------------------------- início
def cartao_funcionario(linha: pd.Series, chave: str) -> None:
    """Detalhe + ações de um clique, logo abaixo da tabela."""
    fid = int(linha["ID"])
    st.session_state["func_selecionado"] = fid
    with st.container(border=True):
        venc_txt = linha["Vencimento"].strftime("%d/%m/%Y") if pd.notna(linha["Vencimento"]) else "-"
        st.markdown(f"#### {linha['Nome']}")
        st.markdown(f"**{linha['Farol']}** &nbsp;·&nbsp; Data limite: **{venc_txt}** &nbsp;·&nbsp; "
                    f"Férias: **{linha['Status']}**")
        st.caption(f"{linha['Empresa']} · Depto {linha['Depto']} · Matrícula {linha['Matrícula']}")
        x1, x2, x3 = st.columns(3)
        if x1.button("📅 Férias programadas", key=f"prog_{chave}", width="stretch",
                     disabled=linha["Status"] == "Programada"):
            salvar_status(fid, "Programada")
            st.rerun()
        if x2.button("✅ Férias concedidas", key=f"conc_{chave}", type="primary", width="stretch",
                     disabled=linha["Status"] in ("Concedida", "Concluída")):
            salvar_status(fid, "Concedida")
            st.rerun()
        if x3.button("↩️ Ainda não programadas", key=f"nao_{chave}", width="stretch",
                     disabled=linha["Status"] == "Não Programada"):
            salvar_status(fid, "Não Programada")
            st.rerun()
        st.caption("Para corrigir datas ou escrever observações, use a aba **👤 Funcionário** "
                   "(ele já vai estar selecionado lá).")


with aba_inicio:
    if df_total.empty:
        st.info("Ainda não tem ninguém cadastrado. Vá em **📥 Atualizar dados** e envie o relatório do Nasajon.")
    else:
        f1, f2, f3 = st.columns([1.6, 1.6, 2.2], vertical_alignment="bottom")
        busca = f1.text_input("🔎 Buscar", placeholder="Nome ou matrícula")
        empresas = ordenar_empresas(df_total)
        filtro_emp = f2.selectbox("🏢 Empresa", ["Todas"] + empresas)
        mostrar = f3.segmented_control(
            "Mostrar", ["Todos", "🔴 Urgentes", "🟡 Atenção", "🟢 No prazo"], default="Todos",
        ) or "Todos"

        with st.expander("Mais filtros"):
            g1, g2, g3 = st.columns(3)
            filtro_status = g1.multiselect("Status das férias", STATUS_OPCOES, placeholder="Todos")
            janela = g2.selectbox("Vencendo em até", ["Qualquer prazo", "30 dias", "60 dias", "90 dias", "180 dias", "1 ano"])
            so_conferir = g3.checkbox("Só quem precisa conferir", help="Linhas que o leitor não conseguiu ler 100%.")

        v = df_total
        if busca.strip():
            b = busca.strip()
            v = v[v["Nome"].str.contains(b, case=False, na=False) | v["Matrícula"].str.contains(b, case=False, na=False)]
        if filtro_emp != "Todas":
            v = v[v["Empresa"] == filtro_emp]
        cor_sel = {"🔴 Urgentes": "Vermelho", "🟡 Atenção": "Amarelo", "🟢 No prazo": "Verde"}.get(mostrar)
        if cor_sel:
            v = v[v["Cor"] == cor_sel]
        if filtro_status:
            v = v[v["Status"].isin(filtro_status)]
        if so_conferir:
            v = v[v["Conferir"]]
        if janela != "Qualquer prazo":
            limite = {"30 dias": 30, "60 dias": 60, "90 dias": 90, "180 dias": 180, "1 ano": 365}[janela]
            v = v[v["Dias"].notna() & (v["Dias"] <= limite)]
        df_view = v

        c1, c2, c3 = st.columns([3, 1.3, 1], vertical_alignment="center")
        c1.caption(f"{len(df_view)} funcionário(s) · clique em um nome para ver as opções")
        agrupar = c2.toggle("Separar por empresa", value=filtro_emp == "Todas")
        c3.download_button(
            "📥 Baixar Excel", data=gerar_excel(df_view, por_empresa=agrupar),
            file_name=f"controle_ferias_{hoje_br().strftime('%Y%m%d')}.xlsx",
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            width="stretch", disabled=df_view.empty,
        )

        colunas = ["Farol", "Nome", "Matrícula", "Depto", "Vencimento", "Status", "Admissão", "Observações", "Empresa", "Cor"]
        cfg = {**COLUNAS_TABELA, "Cor": None, "Farol": st.column_config.TextColumn("Situação", width="medium"),
               "Vencimento": st.column_config.DateColumn("Data limite", format="DD/MM/YYYY")}

        if df_view.empty:
            st.info("Ninguém encontrado com esses filtros.")
        elif not agrupar:
            ev = st.dataframe(
                colorir_linhas(df_view[colunas]), column_config=cfg, hide_index=True, width="stretch",
                height=min(35 * (len(df_view) + 1) + 3, 620),
                on_select="rerun", selection_mode="single-row", key="tabela_inicio",
            )
            if ev.selection.rows:
                cartao_funcionario(df_view.iloc[ev.selection.rows[0]], "unica")
        else:
            cfg_emp = {**cfg, "Empresa": None}
            varias = df_view["Empresa"].nunique() > 1
            for emp in ordenar_empresas(df_view):
                g = df_view[df_view["Empresa"] == emp].reset_index(drop=True)
                vm = int((g["Cor"] == "Vermelho").sum())
                am = int((g["Cor"] == "Amarelo").sum())
                vd = int((g["Cor"] == "Verde").sum())
                selos = " · ".join(x for x in [f"🔴 {vm}" if vm else "", f"🟡 {am}" if am else "", f"🟢 {vd}" if vd else ""] if x)
                with st.expander(f"**{emp}** — {len(g)} pessoa(s)  ·  {selos}", expanded=(vm > 0) or not varias):
                    ev = st.dataframe(
                        colorir_linhas(g[colunas]), column_config=cfg_emp, hide_index=True, width="stretch",
                        height=min(35 * (len(g) + 1) + 3, 520),
                        on_select="rerun", selection_mode="single-row", key=f"tabela_emp_{emp}",
                    )
                    if ev.selection.rows:
                        cartao_funcionario(g.iloc[ev.selection.rows[0]], emp)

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

# ---------------------------------------------------------------- funcionário
with aba_func:
    if df_total.empty:
        st.info("Atualize os dados primeiro.")
    else:
        # ---- listas por situação das férias (só ativos)
        ativos = df_total[df_total["Ativo"]]
        grupos = {
            "falta": ("⏳ Falta agendar", ativos[ativos["Status"] == "Não Programada"]),
            "agendadas": ("📅 Agendadas", ativos[ativos["Status"] == "Programada"]),
            "concedidas": ("✅ Concedidas", ativos[ativos["Status"].isin(["Concedida", "Concluída"])]),
        }
        abas_lista = st.tabs([f"{rot} ({len(g)})" for rot, g in grupos.values()])
        cols_lista = ["Farol", "Nome", "Empresa", "Vencimento", "Observações", "Cor"]
        cfg_lista = {**COLUNAS_TABELA, "Cor": None,
                     "Farol": st.column_config.TextColumn("Situação", width="medium"),
                     "Vencimento": st.column_config.DateColumn("Data limite", format="DD/MM/YYYY"),
                     "Empresa": st.column_config.TextColumn("Empresa", width="medium")}
        for aba_l, (chave_l, (rot_l, g_l)) in zip(abas_lista, grupos.items()):
            with aba_l:
                if g_l.empty:
                    st.caption("Ninguém aqui.")
                    continue
                g_l = g_l.sort_values("Dias", na_position="last").reset_index(drop=True)
                g_mostrar = g_l[cols_lista].copy()
                g_mostrar["Empresa"] = g_mostrar["Empresa"].str.replace("Emp ", "", regex=False)
                ev_l = st.dataframe(
                    colorir_linhas(g_mostrar), column_config=cfg_lista, hide_index=True, width="stretch",
                    height=min(35 * (len(g_l) + 1) + 3, 280),
                    on_select="rerun", selection_mode="single-row", key=f"lista_{chave_l}",
                )
                if ev_l.selection.rows:
                    escolhido = int(g_l.iloc[ev_l.selection.rows[0]]["ID"])
                    marca = (chave_l, escolhido)
                    if st.session_state.get("ultima_sel_lista") != marca:
                        st.session_state["ultima_sel_lista"] = marca
                        st.session_state["func_selecionado"] = escolhido
                        st.rerun()
        st.caption("Clique num nome para abrir logo abaixo.")
        st.divider()

        ids = df_total.sort_values("Nome")["ID"].tolist()
        rotulos = {int(r.ID): f"{r.Nome} — {r.Empresa} (mat. {r.Matrícula})" for r in df_total.itertuples()}
        padrao = st.session_state.get("func_selecionado")
        func_id = st.selectbox("Escolha o funcionário (dá pra digitar o nome)", ids,
                               index=ids.index(padrao) if padrao in ids else 0,
                               format_func=lambda i: rotulos[int(i)])
        func = next(f for f in carregar_funcionarios(mostrar_inativos) if f["id"] == func_id)
        linha = df_total[df_total["ID"] == func_id].iloc[0]

        venc_txt = linha["Vencimento"].strftime("%d/%m/%Y") if pd.notna(linha["Vencimento"]) else "-"
        st.markdown(f"**{linha['Farol']}** &nbsp;·&nbsp; Data limite: **{venc_txt}** &nbsp;·&nbsp; "
                    f"{linha['Empresa'].replace('Emp ', 'Empresa ')} &nbsp;·&nbsp; Depto {linha['Depto']}")
        if not linha["Ativo"]:
            st.warning("Este funcionário está marcado como desligado.")
            if st.button("Voltar a ativo"):
                reativar_funcionario(func_id)
                limpar_cache()
                st.rerun()

        with st.form("form_func"):
            status_atual = func.get("status_ferias") if func.get("status_ferias") in STATUS_OPCOES else "Não Programada"
            novo_status = st.radio("Férias", STATUS_OPCOES, index=STATUS_OPCOES.index(status_atual), horizontal=True)
            obs = st.text_area("Observações", value=func.get("observacoes") or "", height=80,
                               placeholder="Ex.: férias marcadas de 05/01 a 03/02")
            with st.expander("Corrigir datas (só se o relatório veio errado)"):
                d1, d2 = st.columns(2)
                novo_venc = d1.date_input("Data limite das férias", value=iso_para_date(func.get("data_vencimento")),
                                          format="DD/MM/YYYY")
                nova_adm = d2.date_input("Admissão", value=iso_para_date(func.get("data_admissao")), format="DD/MM/YYYY")
                d3, d4 = st.columns(2)
                novo_aq_ini = d3.date_input("Período aquisitivo — início",
                                            value=iso_para_date(func.get("periodo_aquisitivo_inicio")), format="DD/MM/YYYY")
                novo_aq_fim = d4.date_input("Período aquisitivo — fim",
                                            value=iso_para_date(func.get("periodo_aquisitivo_fim")), format="DD/MM/YYYY")
                conf_ok = st.checkbox("Dados conferidos", value=not bool(func.get("conferencia_manual")),
                                      help=func.get("motivo_conferencia") or None)
            salvar = st.form_submit_button("💾 Salvar", type="primary", width="stretch")

        if salvar:
            def _iso(d: Optional[date]) -> Optional[str]:
                return d.isoformat() if d else None
            atualizar_funcionario_manual(func_id, {
                "status_ferias": novo_status,
                "data_admissao": _iso(nova_adm),
                "data_vencimento": _iso(novo_venc),
                "periodo_aquisitivo_inicio": _iso(novo_aq_ini),
                "periodo_aquisitivo_fim": _iso(novo_aq_fim),
                "conferencia_manual": 0 if conf_ok else 1,
                "motivo_conferencia": "" if conf_ok else (func.get("motivo_conferencia") or "Marcado manualmente"),
                "observacoes": obs.strip(),
            })
            limpar_cache()
            if google_configurado() and _iso(novo_venc) != func.get("data_vencimento"):
                ok, msg = sincronizar_evento_funcionario({**func, "data_vencimento": _iso(novo_venc),
                                                          "status_ferias": novo_status})
                (st.toast if ok else st.warning)(f"Agenda: {msg}")
            st.toast("Salvo!", icon="✅")
            st.rerun()

        hist = historico_funcionario(func_id)
        with st.expander(f"Histórico ({len(hist['alteracoes'])} alteração(ões), {len(hist['alertas'])} alerta(s))"):
            if hist["alteracoes"]:
                st.markdown("**Alterações**")
                st.dataframe(pd.DataFrame([{
                    "Quando": fmt_br(a["alterado_em"], True), "Campo": a["campo"],
                    "De": a["valor_anterior"], "Para": a["valor_novo"], "Origem": a["origem"],
                } for a in hist["alteracoes"]]), hide_index=True, width="stretch")
            if hist["alertas"]:
                st.markdown("**Alertas enviados**")
                st.dataframe(pd.DataFrame([{
                    "Quando": fmt_br(a["enviado_em"], True), "Alerta": a["detalhes"], "Canal": a["canal"],
                } for a in hist["alertas"]]), hide_index=True, width="stretch")
            if not hist["alteracoes"] and not hist["alertas"]:
                st.caption("Nada registrado ainda.")

# ---------------------------------------------------------------- mais
with aba_mais:
    sub_proj, sub_hist, sub_cfg = st.tabs(["📆 Projeção por mês", "📜 Histórico geral", "⚙️ Configurações"])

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
