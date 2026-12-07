# Sistema Automatizado – Controle e Alerta de Vencimento de Férias

Sistema completo em Python para leitura multipágina de PDFs de férias, banco de dados estruturado com backup e auditoria, painel visual interativo, integração automática com Google Agenda e disparos de alertas (E-mail em nuvem + Pop-up local) em **3 meses**, **3 dias** e **1 dia** antes do vencimento.

## Como usar (dia a dia)

1. **📥 Atualizar dados** — todo mês, envie o relatório do Nasajon (PDF) ou uma planilha (.xlsx/.xls/.csv).
   O sistema lê sozinho; confira os números e clique em **Salvar no sistema**.
2. **🏠 Início** — veja quem está vencendo (busca, empresa e botões *Urgentes / Atenção / No prazo*).
   Clique no funcionário para marcar **Férias programadas** ou **Férias concedidas** com um clique.
3. **👤 Funcionário** — observações, correção de datas e histórico individual.
4. **⚙️ Mais** — projeção por mês, histórico geral e configurações (testes de e-mail/agenda, backup).

Extras: pop-up de alertas ao entrar, botão **Modo escuro/claro**, Excel com uma aba por empresa,
login opcional com `APP_PASSWORD`.

## Estrutura do Projeto

- `app.py`: Painel de controle visual (Streamlit) com faróis Verde/Amarelo/Vermelho, filtros, importação de PDF, projeção mensal, histórico e exportação para Excel.
- `pdf_parser.py`: Leitura multipágina de PDFs (tabelas e texto) com sinalização automática para conferência manual.
- `database.py`: Banco SQLite estruturado (`funcionarios`, `historico_alertas`, `historico_alteracoes`, `logs_importacao`), atualização incremental sem duplicidade e backup automático.
- `google_calendar_sync.py`: Criação e atualização automática de eventos no Google Agenda.
- `notifier.py`: Motor de regras de prazo (90 dias, 3 dias, 1 dia), bloqueio de reenvio duplicado, envio de e-mail HTML e pop-up nativo.
- `planilha_parser.py`: importação de Excel/CSV com reconhecimento automático das colunas.
- `utils.py`: configuração (Secrets/.env), fuso de Brasília e formatação de datas.
- `tests/`: testes automáticos (`pip install pytest && pytest -q`).
- `automation_job.py`: Script headless para execução diária agendada em nuvem.
- `.github/workflows/diario_ferias.yml`: Pipeline GitHub Actions para execução automática diária às 08:00 (Brasília).

## Instalação e Execução Local

1. Instale as dependências:
   ```bash
   pip install -r requirements.txt
   ```
2. Copie `.env.example` para `.env` e preencha seus dados de SMTP e Google Calendar:
   ```bash
   cp .env.example .env
   ```
3. Coloque o arquivo JSON da Conta de Serviço do Google em `credentials/service_account.json` e compartilhe o calendário alvo com o e-mail da conta de serviço (permissão *Fazer alterações nos eventos*).
4. Inicie o painel:
   ```bash
   streamlit run app.py
   ```

## Banco de dados na nuvem (Supabase)

O app usa **SQLite local** quando `DATABASE_URL` está vazio e **Postgres/Supabase** quando preenchido.
Em produção (Streamlit Cloud + GitHub Actions) use o Supabase, senão os dados somem a cada redeploy e o job diário roda com banco vazio.

1. Crie um projeto grátis em supabase.com (região São Paulo).
2. Em *Connect* → *Transaction pooler*, copie a URI (porta 6543) e troque `[YOUR-PASSWORD]` pela senha do banco.
3. Cole em `DATABASE_URL` nos Secrets do Streamlit Cloud **e** nos Secrets do GitHub Actions.
4. As tabelas são criadas sozinhas no primeiro acesso. Reimporte o PDF pelo painel.

## Secrets do GitHub Actions

Em *Settings → Secrets and variables → Actions*: `DATABASE_URL`, `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`,
`SMTP_PASSWORD`, `EMAIL_DESTINATARIOS`, `GOOGLE_CALENDAR_ID` e `GOOGLE_SERVICE_ACCOUNT_JSON` (o JSON inteiro da conta de serviço).
