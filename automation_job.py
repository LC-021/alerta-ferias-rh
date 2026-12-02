"""
Rotina de execução automática em nuvem (sem necessidade de abrir a interface visual).
Executa diariamente:
1. Backup do banco de dados
2. Verificação de prazos (3 meses, 3 dias, 1 dia) e envio de e-mails sem duplicidade
3. Sincronização de eventos pendentes com o Google Agenda
"""
from dotenv import load_dotenv
from database import init_db, criar_backup
from notifier import processar_notificacoes
from google_calendar_sync import sincronizar_todos_pendentes

load_dotenv()


def main():
    print("=== Iniciando Rotina Automática de Controle de Férias ===")
    init_db()
    bkp = criar_backup("rotina_diaria")
    print(f"[Backup] Gerado: {bkp}")

    res_notif = processar_notificacoes(executar_email=True, executar_popup=False)
    print(f"[Notificações E-mail] {res_notif['email_msg']}")

    res_cal = sincronizar_todos_pendentes()
    print(f"[Google Agenda] Sincronizados: {res_cal['sucessos']}/{res_cal['total']}")
    if res_cal["erros"]:
        print("[Google Agenda - Avisos]:", res_cal["erros"])

    print("=== Rotina Finalizada ===")


if __name__ == "__main__":
    main()
