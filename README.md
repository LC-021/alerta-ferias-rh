# Sistema Automatizado – Controle e Alerta de Vencimento de Férias

Sistema completo em Python para leitura multipágina de PDFs de férias, banco de dados estruturado com backup e auditoria, painel visual interativo, integração automática com Google Agenda e disparos de alertas (E-mail em nuvem + Pop-up local) em **3 meses**, **3 dias** e **1 dia** antes do vencimento.

## Estrutura do Projeto

- `app.py`: Painel de controle visual (Streamlit) com faróis Verde/Amarelo/Vermelho, filtros, importação de PDF, projeção mensal, histórico e exportação para Excel.
- `pdf_parser.py`: Leitura multipágina de PDFs (tabelas e texto) com sinalização automática para conferência manual.
- `database.py`: Banco SQLite estruturado (`funcionarios`, `historico_alertas`, `historico_alteracoes`, `logs_importacao`), atualização incremental sem duplicidade e backup automático.
- `google_calendar_sync.py`: Criação e atualização automática de eventos no Google Agenda.
- `notifier.py`: Motor de regras de prazo (90 dias, 3 dias, 1 dia), bloqueio de reenvio duplicado, envio de e-mail HTML e pop-up nativo.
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
