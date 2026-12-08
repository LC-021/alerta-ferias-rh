import os
import re
import shutil
import sqlite3
import unicodedata
from datetime import datetime
from typing import Optional, Dict, Any, List, Set, Tuple

from utils import get_config, agora_br

DB_PATH = os.getenv("DB_PATH", "data/controle_ferias.db")
BACKUP_DIR = os.getenv("BACKUP_DIR", "backups")


def _get_database_url() -> str:
    """DATABASE_URL (Postgres/Supabase) via st.secrets ou variável de ambiente. Vazio = SQLite local."""
    return str(get_config("DATABASE_URL", "") or "").strip()


def usando_postgres() -> bool:
    return _get_database_url().startswith(("postgres://", "postgresql://"))


def _traduzir_sql_pg(sql: str) -> str:
    """Converte o SQL escrito no dialeto SQLite para Postgres."""
    sql = sql.replace("INTEGER PRIMARY KEY AUTOINCREMENT", "SERIAL PRIMARY KEY")
    ignorar = bool(re.search(r"INSERT\s+OR\s+IGNORE", sql, re.I))
    sql = re.sub(r"INSERT\s+OR\s+IGNORE\s+INTO", "INSERT INTO", sql, flags=re.I)
    sql = sql.replace("?", "%s")
    eh_insert = bool(re.match(r"\s*INSERT\s+INTO", sql, re.I))
    if ignorar:
        sql = sql.rstrip().rstrip(";") + " ON CONFLICT DO NOTHING"
    if eh_insert and "RETURNING" not in sql.upper():
        sql = sql.rstrip().rstrip(";") + " RETURNING id"
    return sql


class _PgCursor:
    def __init__(self, cur):
        self._cur = cur
        self.lastrowid = None

    def execute(self, sql, params=()):
        sql_pg = _traduzir_sql_pg(sql)
        self._cur.execute(sql_pg, tuple(params) if params else None)
        if "RETURNING id" in sql_pg:
            row = self._cur.fetchone()
            self.lastrowid = row["id"] if row else None
        return self

    def fetchone(self):
        return self._cur.fetchone()

    def fetchall(self):
        return self._cur.fetchall()


class ErroConexaoBanco(Exception):
    """Falha ao conectar no Postgres/Supabase, com mensagem amigável (sem expor a senha)."""


def _partes_da_url(url: str) -> Dict[str, Any]:
    """
    Separa o DATABASE_URL em usuário/senha/host/porta/banco SEM depender de a senha estar
    'codificada': aceita senha com @ # / ? % : e também colchetes esquecidos em volta dela.
    A senha vai de depois do 1º ':' do usuário até o ÚLTIMO '@' antes do host.
    """
    u = url.strip().strip('"').strip("'").strip()
    m = re.match(r"^postgres(?:ql)?://(?P<user>[^:@/]+)(?::(?P<senha>.*))?@(?P<host>[^@:/?#]+)"
                 r"(?::(?P<porta>\d+))?(?:/(?P<banco>[^?#]*))?(?:\?.*)?$", u, re.DOTALL)
    if not m:
        raise ErroConexaoBanco(
            "O DATABASE_URL nos Secrets não está no formato esperado "
            "(postgresql://usuario:senha@host:6543/postgres)."
        )
    senha = m.group("senha") or ""
    if senha.startswith("[") and senha.endswith("]"):
        senha = senha[1:-1]
    if senha.upper() in ("YOUR-PASSWORD", "YOUR-DATABASE-PASSWORD", "TROQUE_PELA_SENHA", "SUASENHA", ""):
        raise ErroConexaoBanco("A senha do banco ainda não foi colocada no DATABASE_URL (está o texto de exemplo).")
    from urllib.parse import unquote
    if re.search(r"%[0-9A-Fa-f]{2}", senha):
        senha = unquote(senha)  # quem já codificou a senha também funciona
    return {
        "user": m.group("user"),
        "password": senha,
        "host": m.group("host"),
        "port": int(m.group("porta") or 5432),
        "dbname": (m.group("banco") or "postgres") or "postgres",
    }


class _PgConnection:
    def __init__(self, url: str):
        import psycopg
        from psycopg.rows import dict_row
        partes = _partes_da_url(url)
        try:
            # prepare_threshold=None: compatível com o pooler do Supabase (porta 6543)
            self._conn = psycopg.connect(**partes, row_factory=dict_row, prepare_threshold=None,
                                         connect_timeout=15,
                                         sslmode="disable" if partes["host"] in ("localhost", "127.0.0.1") else "require")
        except psycopg.OperationalError as e:
            msg = str(e).lower()
            if "password authentication failed" in msg or "authentication" in msg:
                raise ErroConexaoBanco("O Supabase recusou a senha do DATABASE_URL. Confira se é a senha do banco "
                                       "(Database Password) ou redefina em Supabase → Connect → Redefinir senha.") from None
            if "tenant or user not found" in msg:
                raise ErroConexaoBanco("O usuário/host do DATABASE_URL não confere com o projeto. Copie de novo o "
                                       "endereço em Supabase → Connect → Direto → Agrupador de transações.") from None
            raise ErroConexaoBanco(f"Não consegui conectar no Supabase ({type(e).__name__}). "
                                   "Confira o DATABASE_URL e se o projeto está ativo (Healthy).") from None

    def cursor(self):
        return _PgCursor(self._conn.cursor())

    def execute(self, sql, params=()):
        cur = self.cursor()
        cur.execute(sql, params)
        return cur

    def commit(self):
        self._conn.commit()

    def close(self):
        self._conn.close()


def get_connection():
    url = _get_database_url()
    if url.startswith(("postgres://", "postgresql://")):
        return _PgConnection(url)
    os.makedirs(os.path.dirname(DB_PATH) or ".", exist_ok=True)
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


COLUNAS_FERIAS = {"ferias_inicio": "TEXT", "ferias_fim": "TEXT", "ferias_dias": "INTEGER", "abono_dias": "INTEGER"}


def _garantir_colunas_ferias(cur) -> None:
    """Migração: bancos criados antes ganham as colunas do agendamento (período, dias e abono)."""
    if usando_postgres():
        for col, tipo in COLUNAS_FERIAS.items():
            cur.execute(f"ALTER TABLE funcionarios ADD COLUMN IF NOT EXISTS {col} {tipo}")
        return
    cur.execute("PRAGMA table_info(funcionarios)")
    existentes = {r["name"] for r in cur.fetchall()}
    for col, tipo in COLUNAS_FERIAS.items():
        if col not in existentes:
            cur.execute(f"ALTER TABLE funcionarios ADD COLUMN {col} {tipo}")


def init_db() -> None:
    conn = get_connection()
    cur = conn.cursor()

    cur.execute("""
    CREATE TABLE IF NOT EXISTS funcionarios (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        chave_unica TEXT UNIQUE NOT NULL,
        matricula TEXT,
        nome TEXT NOT NULL,
        cargo_setor TEXT,
        data_admissao TEXT,
        periodo_aquisitivo_inicio TEXT,
        periodo_aquisitivo_fim TEXT,
        periodo_concessivo_inicio TEXT,
        data_vencimento TEXT,
        status_ferias TEXT DEFAULT 'Não Programada',
        observacoes TEXT DEFAULT '',
        ferias_inicio TEXT,
        ferias_fim TEXT,
        ferias_dias INTEGER,
        abono_dias INTEGER DEFAULT 0,
        conferencia_manual INTEGER DEFAULT 0,
        motivo_conferencia TEXT DEFAULT '',
        google_event_id TEXT,
        ativo INTEGER DEFAULT 1,
        criado_em TEXT NOT NULL,
        atualizado_em TEXT NOT NULL
    )
    """)

    cur.execute("""
    CREATE TABLE IF NOT EXISTS historico_alertas (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        funcionario_id INTEGER NOT NULL,
        data_vencimento_ref TEXT NOT NULL,
        tipo_alerta TEXT NOT NULL,
        canal TEXT NOT NULL,
        destinatario TEXT,
        enviado_em TEXT NOT NULL,
        detalhes TEXT,
        UNIQUE(funcionario_id, data_vencimento_ref, tipo_alerta, canal),
        FOREIGN KEY(funcionario_id) REFERENCES funcionarios(id)
    )
    """)

    cur.execute("""
    CREATE TABLE IF NOT EXISTS historico_alteracoes (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        funcionario_id INTEGER NOT NULL,
        campo TEXT NOT NULL,
        valor_anterior TEXT,
        valor_novo TEXT,
        origem TEXT NOT NULL,
        alterado_em TEXT NOT NULL,
        FOREIGN KEY(funcionario_id) REFERENCES funcionarios(id)
    )
    """)

    cur.execute("""
    CREATE TABLE IF NOT EXISTS logs_importacao (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        arquivo_nome TEXT NOT NULL,
        total_lidos INTEGER DEFAULT 0,
        novos INTEGER DEFAULT 0,
        atualizados INTEGER DEFAULT 0,
        pendentes_conferencia INTEGER DEFAULT 0,
        backup_gerado TEXT,
        importado_em TEXT NOT NULL
    )
    """)

    cur.execute("""
    CREATE TABLE IF NOT EXISTS backups_json (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        nome TEXT NOT NULL,
        conteudo TEXT NOT NULL,
        criado_em TEXT NOT NULL
    )
    """)

    _garantir_colunas_ferias(cur)

    conn.commit()
    conn.close()


def criar_backup(motivo: str = "manual") -> Optional[str]:
    if usando_postgres():
        init_db()
        return _backup_postgres_json(motivo)
    if not os.path.exists(DB_PATH):
        return None
    os.makedirs(BACKUP_DIR, exist_ok=True)
    ts = agora_br().strftime("%Y%m%d_%H%M%S")
    dest = os.path.join(BACKUP_DIR, f"backup_{motivo}_{ts}.db")
    shutil.copy2(DB_PATH, dest)
    return dest


def _backup_postgres_json(motivo: str) -> Optional[str]:
    """No Postgres, guarda um snapshot JSON das tabelas na própria base (tabela backups_json)."""
    import json
    conn = get_connection()
    cur = conn.cursor()
    snapshot = {}
    for t in ("funcionarios", "historico_alertas", "historico_alteracoes", "logs_importacao"):
        cur.execute(f"SELECT * FROM {t}")
        snapshot[t] = [dict(r) for r in cur.fetchall()]
    ts = agora_br().strftime("%Y%m%d_%H%M%S")
    nome = f"backup_{motivo}_{ts}"
    cur.execute(
        "INSERT INTO backups_json (nome, conteudo, criado_em) VALUES (?, ?, ?)",
        (nome, json.dumps(snapshot, default=str, ensure_ascii=False), agora_br().isoformat(timespec='seconds')),
    )
    # mantém só os 30 backups mais recentes
    cur.execute("DELETE FROM backups_json WHERE id NOT IN (SELECT id FROM backups_json ORDER BY id DESC LIMIT 30)")
    conn.commit()
    conn.close()
    return f"Supabase: {nome}"


def normalizar_texto(texto: str) -> str:
    if not texto:
        return ""
    nfkd = unicodedata.normalize("NFKD", texto.strip().upper())
    sem_acento = "".join(c for c in nfkd if not unicodedata.combining(c))
    return " ".join(sem_acento.split())


def _extrair_prefixo_empresa(cargo_setor: Optional[str]) -> str:
    """Usa só o código da empresa (ex: 'EMP 4044') para a chave não depender da razão social lida."""
    if not cargo_setor:
        return ""
    parte_emp = normalizar_texto(cargo_setor.split("|")[0])
    m = re.match(r"EMP\s*(\d+)\b", parte_emp)
    if m:
        return f"EMP {m.group(1)}"
    # empresa só pelo nome (planilha sem código): usa o nome inteiro
    return parte_emp


def _chave_legada(nome, data_admissao, matricula, cargo_setor) -> str:
    """Formato antigo (empresa + razão social) — usado só para migrar registros já gravados."""
    emp = normalizar_texto((cargo_setor or "").split("|")[0])
    if matricula and matricula.strip():
        mat = matricula.strip().upper()
        return f"EMP:{emp}|MAT:{mat}" if emp else f"MAT:{mat}"
    adm = (data_admissao or "SEM_ADM").strip()
    return f"EMP:{emp}|NOME:{normalizar_texto(nome)}|ADM:{adm}" if emp else f"NOME:{normalizar_texto(nome)}|ADM:{adm}"


def gerar_chave_unica(
    nome: str,
    data_admissao: Optional[str],
    matricula: Optional[str] = None,
    cargo_setor: Optional[str] = None,
) -> str:
    emp_norm = _extrair_prefixo_empresa(cargo_setor)
    if matricula and matricula.strip():
        mat = matricula.strip().upper()
        return f"EMP:{emp_norm}|MAT:{mat}" if emp_norm else f"MAT:{mat}"
    nome_norm = normalizar_texto(nome)
    adm = (data_admissao or "SEM_ADM").strip()
    return f"EMP:{emp_norm}|NOME:{nome_norm}|ADM:{adm}" if emp_norm else f"NOME:{nome_norm}|ADM:{adm}"


def registrar_alteracao(cur: sqlite3.Cursor, func_id: int, campo: str, ant: Any, novo: Any, origem: str) -> None:
    if str(ant or "") != str(novo or ""):
        cur.execute("""
            INSERT INTO historico_alteracoes (funcionario_id, campo, valor_anterior, valor_novo, origem, alterado_em)
            VALUES (?, ?, ?, ?, ?, ?)
        """, (func_id, campo, str(ant or ""), str(novo or ""), origem, agora_br().isoformat(timespec='seconds')))


def upsert_funcionarios_importacao(
    registros: List[Dict[str, Any]], arquivo_nome: str, inativar_ausentes: bool = False
) -> Dict[str, Any]:
    """
    Grava/atualiza os registros lidos do PDF.
    inativar_ausentes=True: quem está ativo numa empresa presente no PDF mas não aparece mais nele
    é marcado como inativo (desligado). Empresas que não vieram no arquivo não são tocadas.
    """
    init_db()
    backup_path = criar_backup("pre_importacao")
    conn = get_connection()
    cur = conn.cursor()
    agora = agora_br().isoformat(timespec='seconds')

    novos = 0
    atualizados = 0
    pendentes = 0
    ids_afetados_agenda: List[int] = []
    chaves_processadas: Set[str] = set()
    empresas_no_arquivo: Set[str] = set()

    for reg in registros:
        nome = reg.get("nome", "").strip()
        if not nome:
            continue
        matricula = reg.get("matricula")
        data_adm = reg.get("data_admissao")
        cargo_setor = reg.get("cargo_setor")
        chave = gerar_chave_unica(nome, data_adm, matricula, cargo_setor)
        chaves_processadas.add(chave)
        emp = _extrair_prefixo_empresa(cargo_setor)
        if emp:
            empresas_no_arquivo.add(emp)

        if reg.get("conferencia_manual"):
            pendentes += 1

        cur.execute("SELECT * FROM funcionarios WHERE chave_unica = ?", (chave,))
        existente = cur.fetchone()
        if not existente:
            # registro antigo gravado sem empresa (parser anterior): mesma matrícula + mesmo nome
            if matricula and str(cargo_setor or "").upper().startswith("EMP"):
                cur.execute(
                    "SELECT * FROM funcionarios WHERE matricula = ? AND (cargo_setor IS NULL OR UPPER(cargo_setor) NOT LIKE 'EMP%%')",
                    (matricula,),
                )
                for cand in cur.fetchall():
                    if normalizar_texto(cand["nome"]) == normalizar_texto(nome):
                        existente = cand
                        cur.execute("UPDATE funcionarios SET chave_unica = ? WHERE id = ?", (chave, cand["id"]))
                        break
        if not existente:
            legada = _chave_legada(nome, data_adm, matricula, cargo_setor)
            if legada != chave:
                cur.execute("SELECT * FROM funcionarios WHERE chave_unica = ?", (legada,))
                existente = cur.fetchone()
                if existente:
                    cur.execute("UPDATE funcionarios SET chave_unica = ? WHERE id = ?", (chave, existente["id"]))

        if not existente:
            cur.execute("""
                INSERT INTO funcionarios (
                    chave_unica, matricula, nome, cargo_setor, data_admissao,
                    periodo_aquisitivo_inicio, periodo_aquisitivo_fim,
                    periodo_concessivo_inicio, data_vencimento,
                    conferencia_manual, motivo_conferencia, status_ferias, observacoes,
                    ferias_inicio, ferias_fim, ferias_dias, abono_dias, ativo, criado_em, atualizado_em
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?)
            """, (
                chave,
                matricula,
                nome,
                cargo_setor,
                data_adm,
                reg.get("periodo_aquisitivo_inicio"),
                reg.get("periodo_aquisitivo_fim"),
                reg.get("periodo_concessivo_inicio"),
                reg.get("data_vencimento"),
                1 if reg.get("conferencia_manual") else 0,
                reg.get("motivo_conferencia", ""),
                reg.get("status_ferias") or "Não Programada",
                reg.get("observacoes") or "",
                reg.get("ferias_inicio"),
                reg.get("ferias_fim"),
                reg.get("ferias_dias"),
                reg.get("abono_dias") or 0,
                agora,
                agora,
            ))
            func_id = cur.lastrowid
            novos += 1
            if reg.get("data_vencimento"):
                ids_afetados_agenda.append(func_id)
        else:
            func_id = existente["id"]
            campos_monitorados = [
                "nome", "matricula", "cargo_setor", "data_admissao",
                "periodo_aquisitivo_inicio", "periodo_aquisitivo_fim",
                "periodo_concessivo_inicio", "data_vencimento"
            ]
            houve_mudanca = False
            mudou_vencimento = False

            for campo in campos_monitorados:
                novo_val = reg.get(campo)
                ant_val = existente[campo]
                if novo_val and str(novo_val) != str(ant_val or ""):
                    registrar_alteracao(cur, func_id, campo, ant_val, novo_val, f"PDF: {arquivo_nome}")
                    houve_mudanca = True
                    if campo == "data_vencimento":
                        mudou_vencimento = True

            cur.execute("""
                UPDATE funcionarios SET
                    nome = COALESCE(?, nome),
                    matricula = COALESCE(?, matricula),
                    cargo_setor = COALESCE(?, cargo_setor),
                    data_admissao = COALESCE(?, data_admissao),
                    periodo_aquisitivo_inicio = COALESCE(?, periodo_aquisitivo_inicio),
                    periodo_aquisitivo_fim = COALESCE(?, periodo_aquisitivo_fim),
                    periodo_concessivo_inicio = COALESCE(?, periodo_concessivo_inicio),
                    data_vencimento = COALESCE(?, data_vencimento),
                    conferencia_manual = ?,
                    motivo_conferencia = ?,
                    ativo = 1,
                    atualizado_em = ?
                WHERE id = ?
            """, (
                reg.get("nome"),
                matricula,
                cargo_setor,
                data_adm,
                reg.get("periodo_aquisitivo_inicio"),
                reg.get("periodo_aquisitivo_fim"),
                reg.get("periodo_concessivo_inicio"),
                reg.get("data_vencimento"),
                1 if reg.get("conferencia_manual") else 0,
                reg.get("motivo_conferencia", ""),
                agora,
                func_id,
            ))

            for campo_extra in ("status_ferias", "observacoes", "ferias_inicio", "ferias_fim",
                                "ferias_dias", "abono_dias"):
                novo_val = reg.get(campo_extra)
                if novo_val and str(novo_val) != str(existente[campo_extra] or ""):
                    registrar_alteracao(cur, func_id, campo_extra, existente[campo_extra], novo_val, f"Planilha: {arquivo_nome}")
                    cur.execute(f"UPDATE funcionarios SET {campo_extra} = ? WHERE id = ?", (novo_val, func_id))
                    houve_mudanca = True

            if houve_mudanca:
                atualizados += 1
            if mudou_vencimento or (reg.get("data_vencimento") and not existente["google_event_id"]):
                ids_afetados_agenda.append(func_id)

    inativados = 0
    if inativar_ausentes and empresas_no_arquivo:
        cur.execute("SELECT id, chave_unica, cargo_setor FROM funcionarios WHERE ativo = 1")
        for row in cur.fetchall():
            if row["chave_unica"] in chaves_processadas:
                continue
            sem_empresa = not str(row["cargo_setor"] or "").upper().startswith("EMP")
            if not sem_empresa and _extrair_prefixo_empresa(row["cargo_setor"]) not in empresas_no_arquivo:
                continue
            registrar_alteracao(cur, row["id"], "ativo", "1", "0", f"Ausente no PDF: {arquivo_nome}")
            cur.execute("UPDATE funcionarios SET ativo = 0, atualizado_em = ? WHERE id = ?", (agora, row["id"]))
            inativados += 1

    cur.execute("""
        INSERT INTO logs_importacao (
            arquivo_nome, total_lidos, novos, atualizados, pendentes_conferencia, backup_gerado, importado_em
        ) VALUES (?, ?, ?, ?, ?, ?, ?)
    """, (arquivo_nome, len(registros), novos, atualizados, pendentes, backup_path or "", agora))

    conn.commit()
    conn.close()

    return {
        "total_lidos": len(registros),
        "novos": novos,
        "atualizados": atualizados,
        "pendentes_conferencia": pendentes,
        "inativados": inativados,
        "backup_gerado": backup_path,
        "ids_afetados_agenda": list(set(ids_afetados_agenda)),
    }


def listar_funcionarios(apenas_ativos: bool = True) -> List[Dict[str, Any]]:
    init_db()
    conn = get_connection()
    cur = conn.cursor()
    if apenas_ativos:
        cur.execute("SELECT * FROM funcionarios WHERE ativo = 1 ORDER BY data_vencimento ASC")
    else:
        cur.execute("SELECT * FROM funcionarios ORDER BY data_vencimento ASC")
    rows = [dict(r) for r in cur.fetchall()]
    conn.close()
    return rows


CAMPOS_EDITAVEIS = {
    "status_ferias", "ferias_inicio", "ferias_fim", "ferias_dias", "abono_dias", "data_vencimento", "data_admissao", "periodo_aquisitivo_inicio",
    "periodo_aquisitivo_fim", "conferencia_manual", "motivo_conferencia", "observacoes", "ativo",
}


def atualizar_funcionario_manual(func_id: int, dados: Dict[str, Any]) -> None:
    dados = {k: v for k, v in dados.items() if k in CAMPOS_EDITAVEIS}
    if not dados:
        return
    conn = get_connection()
    cur = conn.cursor()
    cur.execute("SELECT * FROM funcionarios WHERE id = ?", (func_id,))
    ant = cur.fetchone()
    if not ant:
        conn.close()
        return

    for k, v in dados.items():
        if k in ant.keys():
            registrar_alteracao(cur, func_id, k, ant[k], v, "Edição Manual Painel")

    campos_sql = ", ".join([f"{k} = ?" for k in dados.keys()])
    valores = list(dados.values()) + [agora_br().isoformat(timespec='seconds'), func_id]
    cur.execute(f"UPDATE funcionarios SET {campos_sql}, atualizado_em = ? WHERE id = ?", valores)
    conn.commit()
    conn.close()


def alerta_ja_enviado(func_id: int, data_vencimento_ref: str, tipo_alerta: str, canal: str) -> bool:
    conn = get_connection()
    cur = conn.cursor()
    cur.execute("""
        SELECT 1 FROM historico_alertas
        WHERE funcionario_id = ? AND data_vencimento_ref = ? AND tipo_alerta = ? AND canal = ?
    """, (func_id, data_vencimento_ref, tipo_alerta, canal))
    existe = cur.fetchone() is not None
    conn.close()
    return existe


def registrar_alerta_enviado(
    func_id: int, data_vencimento_ref: str, tipo_alerta: str, canal: str, destinatario: str, detalhes: str = ""
) -> None:
    conn = get_connection()
    cur = conn.cursor()
    cur.execute("""
        INSERT OR IGNORE INTO historico_alertas (
            funcionario_id, data_vencimento_ref, tipo_alerta, canal, destinatario, enviado_em, detalhes
        ) VALUES (?, ?, ?, ?, ?, ?, ?)
    """, (func_id, data_vencimento_ref, tipo_alerta, canal, destinatario, agora_br().isoformat(timespec='seconds'), detalhes))
    conn.commit()
    conn.close()


def listar_historico_alertas() -> List[Dict[str, Any]]:
    init_db()
    conn = get_connection()
    cur = conn.cursor()
    cur.execute("""
        SELECT h.*, f.nome
        FROM historico_alertas h
        JOIN funcionarios f ON f.id = h.funcionario_id
        ORDER BY h.enviado_em DESC
    """)
    rows = [dict(r) for r in cur.fetchall()]
    conn.close()
    return rows


def listar_historico_alteracoes() -> List[Dict[str, Any]]:
    init_db()
    conn = get_connection()
    cur = conn.cursor()
    cur.execute("""
        SELECT a.*, f.nome
        FROM historico_alteracoes a
        JOIN funcionarios f ON f.id = a.funcionario_id
        ORDER BY a.alterado_em DESC
    """)
    rows = [dict(r) for r in cur.fetchall()]
    conn.close()
    return rows


def listar_alertas_enviados_chaves() -> Set[Tuple[int, str, str, str]]:
    """Todas as chaves (funcionario_id, vencimento, tipo, canal) já enviadas, numa única consulta."""
    init_db()
    conn = get_connection()
    cur = conn.cursor()
    cur.execute("SELECT funcionario_id, data_vencimento_ref, tipo_alerta, canal FROM historico_alertas")
    chaves = {(int(r["funcionario_id"]), r["data_vencimento_ref"], r["tipo_alerta"], r["canal"]) for r in cur.fetchall()}
    conn.close()
    return chaves


def listar_logs_importacao(limite: int = 50) -> List[Dict[str, Any]]:
    init_db()
    conn = get_connection()
    cur = conn.cursor()
    cur.execute("SELECT * FROM logs_importacao ORDER BY id DESC LIMIT ?", (int(limite),))
    rows = [dict(r) for r in cur.fetchall()]
    conn.close()
    return rows


def historico_funcionario(func_id: int) -> Dict[str, List[Dict[str, Any]]]:
    conn = get_connection()
    cur = conn.cursor()
    cur.execute("SELECT * FROM historico_alteracoes WHERE funcionario_id = ? ORDER BY id DESC", (func_id,))
    alteracoes = [dict(r) for r in cur.fetchall()]
    cur.execute("SELECT * FROM historico_alertas WHERE funcionario_id = ? ORDER BY id DESC", (func_id,))
    alertas = [dict(r) for r in cur.fetchall()]
    conn.close()
    return {"alteracoes": alteracoes, "alertas": alertas}


def reativar_funcionario(func_id: int) -> None:
    atualizar_funcionario_manual(func_id, {"ativo": 1})
