import io
from datetime import datetime, date
import pandas as pd
import streamlit as st
from dotenv import load_dotenv

from database import (
    init_db,
    upsert_funcionarios_importacao,
    listar_funcionarios,
    atualizar_funcionario_manual,
    listar_historico_alertas,
    listar_historico_alteracoes,
    criar_backup,
)
from pdf_parser import extrair_ferias_pdf
from notifier import (
    calcular_dias_restantes,
    classificar_status_visual,
    processar_notificacoes,
)
from google_calendar_sync import sincronizar_todos_pendentes, sincronizar_evento_funcionario

load_dotenv()
init_db()

st.set_page_config(
    page_title="Controle e Alerta de Vencimento de Férias",
    page_icon="📅",
    layout="wide",
)

# Dispara verificação de pop-up automático ao abrir o sistema
if "popup_verificado" not in st.session_state:
    st.session_state["popup_verificado"] = True
    res_auto = processar_notificacoes(executar_email=False, executar_popup=True)
    st.session_state["alertas_popup_sessao"] = res_auto.get("popup_mensagens", [])

st.title("📅 Controle e Alerta de Vencimento de Férias")

if st.session_state.get("alertas_popup_sessao"):
    with st.container(border=True):
        st.warning("🔔 **Alertas de Vencimento Detectados Hoje:**")
        for msg in st.session_state["alertas_popup_sessao"]:
            st.write(f"- {msg}")

# Carregar dados
funcionarios_raw = listar_funcionarios(apenas_ativos=True)
linhas_df = []
for f in funcionarios_raw:
    dias = calcular_dias_restantes(f.get("data_vencimento"))
    cor, desc_status = classificar_status_visual(dias, f.get("status_ferias", ""))
    emoji = {"Verde": "🟢", "Amarelo": "🟡", "Vermelho": "🔴"}.get(cor, "⚪")
    aq_ini = f.get("periodo_aquisitivo_inicio") or ""
    aq_fim = f.get("periodo_aquisitivo_fim") or ""
    periodo_aq = f"{aq_ini} a {aq_fim}".strip(" a") if (aq_ini or aq_fim) else "-"

    linhas_df.append({
        "ID": f["id"],
        "Farol": f"{emoji} {cor}",
        "Cor": cor,
        "Situação Prazo": desc_status,
        "Nome": f["nome"],
        "Empresa / Setor": f.get("cargo_setor") or "-",
        "Admissão": f.get("data_admissao") or "-",
        "Período Aquisitivo": periodo_aq,
        "Vencimento": f.get("data_vencimento") or "-",
        "Dias Restantes": dias if dias is not None else 99999,
        "Status Férias": f.get("status_ferias") or "Não Programada",
        "Conferência": "⚠️ Sim" if f.get("conferencia_manual") else "OK",
        "Observações": f.get("observacoes") or "",
    })

df = pd.DataFrame(linhas_df)

# KPIs superiores
col1, col2, col3, col4, col5 = st.columns(5)
total = len(df)
vermelhos = len(df[df["Cor"] == "Vermelho"]) if not df.empty else 0
amarelos = len(df[df["Cor"] == "Amarelo"]) if not df.empty else 0
verdes = len(df[df["Cor"] == "Verde"]) if not df.empty else 0
sem_prog = len(df[df["Status Férias"] == "Não Programada"]) if not df.empty else 0

col1.metric("Total Funcionários", total)
col2.metric("🔴 Vencidas / Críticas", vermelhos)
col3.metric("🟡 Próximas (<=90d)", amarelos)
col4.metric("🟢 No Prazo", verdes)
col5.metric("Sem Programação", sem_prog)

aba_painel, aba_importar, aba_editar, aba_relatorios, aba_historico = st.tabs([
    "📊 Painel de Controle",
    "📥 Importar PDF",
    "✏️ Gerenciar Funcionário",
    "📆 Projeção Mensal & Ações",
    "📜 Histórico & Auditoria",
])

with aba_painel:
    c_filt1, c_filt2, c_filt3 = st.columns([2, 2, 1])
    filtro_visao = c_filt1.selectbox(
        "Filtro de Visualização",
        [
            "Todos os funcionários",
            "Funcionários com férias próximas do vencimento",
            "Funcionários com férias vencidas",
            "Por ordem de vencimento (mais urgentes primeiro)",
            "Sem programação de férias",
            "Pendentes de conferência manual",
        ],
    )
    busca_nome = c_filt2.text_input("Buscar por nome", placeholder="Digite o nome do colaborador...")

    if df.empty:
        st.info("Nenhum funcionário cadastrado. Vá para a aba **Importar PDF** para carregar o controle.")
    else:
        df_view = df.copy()
        if filtro_visao == "Funcionários com férias próximas do vencimento":
            df_view = df_view[df_view["Cor"] == "Amarelo"]
        elif filtro_visao == "Funcionários com férias vencidas":
            df_view = df_view[df_view["Dias Restantes"] < 0]
        elif filtro_visao == "Sem programação de férias":
            df_view = df_view[df_view["Status Férias"] == "Não Programada"]
        elif filtro_visao == "Pendentes de conferência manual":
            df_view = df_view[df_view["Conferência"] != "OK"]

        if busca_nome.strip():
            df_view = df_view[df_view["Nome"].str.contains(busca_nome.strip(), case=False, na=False)]

        df_view = df_view.sort_values(by="Dias Restantes", ascending=True)

        buffer_xlsx = io.BytesIO()
        df_export = df_view.drop(columns=["Cor"])
        with pd.ExcelWriter(buffer_xlsx, engine="openpyxl") as writer:
            df_export.to_excel(writer, index=False, sheet_name="Controle_Ferias")
        c_filt3.download_button(
            label="📥 Exportar Excel",
            data=buffer_xlsx.getvalue(),
            file_name=f"controle_ferias_{date.today().strftime('%Y%m%d')}.xlsx",
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )

        st.dataframe(
            df_view.drop(columns=["Cor"]),
            use_container_width=True,
            hide_index=True,
        )

with aba_importar:
    st.subheader("Importar ou Atualizar Controle via PDF")
    st.write("O sistema lê todas as páginas, identifica novos colaboradores, atualiza datas alteradas, preserva o histórico de alertas e gera backup automático antes de gravar.")
    arquivo_pdf = st.file_uploader("Selecione o arquivo PDF de controle de férias", type=["pdf"])

    if arquivo_pdf is not None:
        if st.button("Processar e Atualizar Base de Dados", type="primary"):
            with st.spinner("Lendo PDF e atualizando base de dados..."):
                registros, avisos = extrair_ferias_pdf(arquivo_pdf)
                for av in avisos:
                    st.warning(av)
                if registros:
                    res = upsert_funcionarios_importacao(registros, arquivo_pdf.name)
                    st.success(
                        f"Importação concluída! Lidos: {res['total_lidos']} | "
                        f"Novos: {res['novos']} | Atualizados: {res['atualizados']} | "
                        f"Conferência manual: {res['pendentes_conferencia']}"
                    )
                    if res["backup_gerado"]:
                        st.caption(f"Backup de segurança criado em: `{res['backup_gerado']}`")

                    if res["ids_afetados_agenda"]:
                        res_cal = sincronizar_todos_pendentes(res["ids_afetados_agenda"])
                        st.info(f"Google Agenda: {res_cal['sucessos']}/{res_cal['total']} eventos sincronizados.")
                        for err in res_cal["erros"]:
                            st.warning(f"Agenda: {err}")

with aba_editar:
    st.subheader("Atualizar Status, Datas ou Observações")
    if not funcionarios_raw:
        st.info("Importe um PDF primeiro.")
    else:
        opcoes = {f"{f['nome']} - {f.get('cargo_setor') or 'S/E'} (Venc: {f.get('data_vencimento') or 'N/I'})": f for f in funcionarios_raw}
        selecionado_label = st.selectbox("Selecione o funcionário", list(opcoes.keys()))
        func_sel = opcoes[selecionado_label]

        with st.form("form_edicao_func"):
            c1, c2 = st.columns(2)
            novo_status = c1.selectbox(
                "Status das Férias",
                ["Não Programada", "Programada", "Concedida", "Concluída"],
                index=["Não Programada", "Programada", "Concedida", "Concluída"].index(
                    func_sel.get("status_ferias") if func_sel.get("status_ferias") in ["Não Programada", "Programada", "Concedida", "Concluída"] else "Não Programada"
                ),
            )
            nova_data_venc = c2.text_input("Data de Vencimento (AAAA-MM-DD)", value=func_sel.get("data_vencimento") or "")
            novo_aq_ini = c1.text_input("Período Aquisitivo Início (AAAA-MM-DD)", value=func_sel.get("periodo_aquisitivo_inicio") or "")
            novo_aq_fim = c2.text_input("Período Aquisitivo Fim (AAAA-MM-DD)", value=func_sel.get("periodo_aquisitivo_fim") or "")
            conf_ok = st.checkbox("Conferência manual concluída (remover pendência)", value=not bool(func_sel.get("conferencia_manual")))
            obs = st.text_area("Observações", value=func_sel.get("observacoes") or "")

            if st.form_submit_button("Salvar Alterações"):
                atualizar_funcionario_manual(
                    func_sel["id"],
                    {
                        "status_ferias": novo_status,
                        "data_vencimento": nova_data_venc.strip() or None,
                        "periodo_aquisitivo_inicio": novo_aq_ini.strip() or None,
                        "periodo_aquisitivo_fim": novo_aq_fim.strip() or None,
                        "conferencia_manual": 0 if conf_ok else 1,
                        "motivo_conferencia": "" if conf_ok else func_sel.get("motivo_conferencia", ""),
                        "observacoes": obs.strip(),
                    },
                )
                st.success("Cadastro atualizado com sucesso!")
                st.rerun()

with aba_relatorios:
    st.subheader("Relatório Mensal de Vencimentos")
    if not df.empty:
        df_valid = df[df["Vencimento"] != "-"].copy()
        df_valid["Mês/Ano Vencimento"] = pd.to_datetime(df_valid["Vencimento"], errors="coerce").dt.to_period("M").astype(str)
        resumo_mensal = (
            df_valid.groupby("Mês/Ano Vencimento")
            .agg(
                Qtd_Funcionarios=("Nome", "count"),
                Colaboradores=("Nome", lambda x: ", ".join(x)),
            )
            .reset_index()
        )
        st.dataframe(resumo_mensal, use_container_width=True, hide_index=True)

    st.divider()
    st.subheader("Ações Manuais de Sincronização e Alerta")
    ca1, ca2, ca3 = st.columns(3)
    if ca1.button("📧 Disparar Verificação de E-mails Agora"):
        r = processar_notificacoes(executar_email=True, executar_popup=False)
        if r["email_ok"]:
            st.success(r["email_msg"])
        else:
            st.error(r["email_msg"])

    if ca2.button("🗓️ Sincronizar Todos com Google Agenda"):
        r_cal = sincronizar_todos_pendentes()
        st.info(f"Sincronizados: {r_cal['sucessos']}/{r_cal['total']}")
        for e in r_cal["erros"]:
            st.warning(e)

    if ca3.button("💾 Gerar Backup Manual Agora"):
        b = criar_backup("manual_painel")
        st.success(f"Backup gerado: `{b}`")

with aba_historico:
    st.subheader("Histórico de Alertas Enviados")
    hist_al = listar_historico_alertas()
    if hist_al:
        st.dataframe(pd.DataFrame(hist_al), use_container_width=True, hide_index=True)
    else:
        st.info("Nenhum alerta enviado até o momento.")

    st.subheader("Histórico de Alterações Cadastrais")
    hist_alt = listar_historico_alteracoes()
    if hist_alt:
        st.dataframe(pd.DataFrame(hist_alt), use_container_width=True, hide_index=True)
    else:
        st.info("Nenhuma alteração registrada.")
