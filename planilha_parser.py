"""
Importação de planilhas (Excel .xlsx/.xls/.xlsm ou .csv) no mesmo formato de registro do pdf_parser.

Aceita:
- o Excel exportado pelo próprio painel (aba "Todas as empresas");
- planilhas montadas à mão, desde que tenham pelo menos Nome e a data limite/vencimento.
Os cabeçalhos são reconhecidos por sinônimos (sem diferenciar acento/maiúscula).
"""
import io
import re
import unicodedata
from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

import pandas as pd

SINONIMOS = {
    "matricula": ["matricula", "codigo", "cod", "mat", "registro", "chapa", "id funcionario"],
    "nome": ["nome", "funcionario", "colaborador", "nome do funcionario", "nome completo", "empregado"],
    "empresa": ["empresa", "razao social", "filial", "loja", "unidade", "cnpj empresa"],
    "depto": ["depto", "departamento", "setor", "cargo", "cargo setor"],
    "admissao": ["admissao", "data admissao", "data de admissao", "dt admissao"],
    "aq_inicio": ["aquisitivo inicio", "inicio aquisitivo", "periodo aquisitivo", "periodo aquisitivo inicio",
                  "inicio do periodo aquisitivo"],
    "aq_fim": ["aquisitivo fim", "fim aquisitivo", "periodo aquisitivo fim", "fim do periodo aquisitivo"],
    "limite": ["data limite", "data limite para ferias", "limite", "limite ferias", "prazo", "prazo limite",
               "data limite ferias"],
    "vencimento": ["vencimento", "data vencimento", "vencimento ferias", "data de vencimento"],
    "ferias_inicio": ["ferias inicio", "inicio das ferias", "inicio ferias", "ferias de", "saida"],
    "ferias_fim": ["ferias fim", "fim das ferias", "fim ferias", "ferias ate", "ultimo dia ferias"],
    "ferias_dias": ["dias de ferias", "dias ferias", "qtd dias ferias"],
    "abono_dias": ["abono", "abono dias", "dias de abono", "dias vendidos", "abono pecuniario"],
    "status": ["status", "status ferias", "status das ferias", "situacao ferias"],
    "observacoes": ["observacoes", "observacao", "obs"],
}
STATUS_VALIDOS = {"nao programada": "Não Programada", "programada": "Programada",
                  "concedida": "Concedida", "concluida": "Concluída"}
ABA_PREFERIDA = "todas as empresas"


def _norm(texto: Any) -> str:
    t = unicodedata.normalize("NFKD", str(texto or "")).encode("ascii", "ignore").decode().lower()
    t = re.sub(r"[^a-z0-9]+", " ", t)
    return " ".join(t.split())


def _mapear_colunas(colunas: List[Any]) -> Dict[str, str]:
    mapa: Dict[str, str] = {}
    normalizadas = {c: _norm(c) for c in colunas}
    # 1º passo: igualdade exata; 2º passo: sinônimo contido no cabeçalho
    for exato in (True, False):
        for campo, sins in SINONIMOS.items():
            if campo in mapa:
                continue
            for col, n in normalizadas.items():
                if col in mapa.values():
                    continue
                if any((n == s) if exato else (s in n and len(s) >= 4) for s in sins):
                    mapa[campo] = col
                    break
    return mapa


def _para_iso(valor: Any) -> Optional[str]:
    if valor is None or (isinstance(valor, float) and pd.isna(valor)) or valor is pd.NaT:
        return None
    if isinstance(valor, (datetime, pd.Timestamp)):
        return None if pd.isna(valor) else valor.strftime("%Y-%m-%d")
    if isinstance(valor, date):
        return valor.strftime("%Y-%m-%d")
    if isinstance(valor, (int, float)) and 20000 < float(valor) < 80000:  # número de série do Excel
        return (datetime(1899, 12, 30) + timedelta(days=float(valor))).strftime("%Y-%m-%d")
    s = str(valor).strip()
    if not s or s in ("-", "nan", "NaT", "None"):
        return None
    for fmt in ("%d/%m/%Y", "%d/%m/%y", "%Y-%m-%d", "%Y-%m-%d %H:%M:%S", "%d-%m-%Y", "%d.%m.%Y"):
        try:
            return datetime.strptime(s[:19] if "%H" in fmt else s[:10], fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue
    return None


def _texto(valor: Any) -> str:
    if valor is None or (isinstance(valor, float) and pd.isna(valor)):
        return ""
    if isinstance(valor, float) and valor.is_integer():
        valor = int(valor)
    s = str(valor).strip()
    return "" if s in ("-", "nan", "None") else s


def _formatar_empresa(valor: str) -> str:
    """'0007 - GUARDA MOVEIS' / '7' / 'Emp 0007 - X' / 'GUARDA MOVEIS' -> 'Emp ...' (padrão do sistema)."""
    v = _texto(valor)
    if not v:
        return ""
    if re.match(r"(?i)^emp\b", v):
        return re.sub(r"(?i)^emp\.?\s*", "Emp ", v)
    m = re.match(r"^(\d{1,8})\s*(?:[-–|]\s*(.*))?$", v)
    if m:
        codigo = m.group(1).zfill(4)
        return f"Emp {codigo}" + (f" - {m.group(2).strip()}" if m.group(2) else "")
    return f"Emp {v}"


PARTICULAS = {"da", "das", "de", "do", "dos", "e"}


def _formatar_nome(nome: str) -> str:
    nome = " ".join(nome.split())
    if nome.isupper() or nome.islower():
        palavras = nome.lower().split()
        nome = " ".join(p if (i > 0 and p in PARTICULAS) else p.capitalize() for i, p in enumerate(palavras))
    return nome


def _formatar_matricula(valor: Any) -> Optional[str]:
    m = _texto(valor).upper()
    if not m:
        return None
    return m.zfill(4) if m.isdigit() else m


def _ler_tabelas(buffer, nome_arquivo: str) -> List[Tuple[str, pd.DataFrame]]:
    nome = (nome_arquivo or "").lower()
    dados = buffer.read() if hasattr(buffer, "read") else open(buffer, "rb").read()
    if nome.endswith(".csv"):
        for enc in ("utf-8-sig", "latin-1"):
            try:
                df = pd.read_csv(io.BytesIO(dados), sep=None, engine="python", encoding=enc, dtype=str)
                return [("CSV", df)]
            except UnicodeDecodeError:
                continue
        raise ValueError("Não consegui ler o CSV (codificação desconhecida).")
    engine = "xlrd" if nome.endswith(".xls") else "openpyxl"
    abas = pd.read_excel(io.BytesIO(dados), sheet_name=None, engine=engine, header=None)
    resultado = []
    for nome_aba, bruto in abas.items():
        bruto = bruto.dropna(how="all").dropna(axis=1, how="all")
        if bruto.empty:
            continue
        # cabeçalho = primeira das 15 primeiras linhas que tenha "nome" e alguma data limite/vencimento
        linha_cab = None
        for i in range(min(15, len(bruto))):
            mapa = _mapear_colunas(list(bruto.iloc[i].values))
            if "nome" in mapa and ("limite" in mapa or "vencimento" in mapa):
                linha_cab = i
                break
        if linha_cab is None:
            continue
        df = bruto.iloc[linha_cab + 1:].copy()
        df.columns = [_texto(c) or f"col{j}" for j, c in enumerate(bruto.iloc[linha_cab].values)]
        resultado.append((str(nome_aba), df))
    # Excel exportado pelo painel: a aba "Todas as empresas" já contém tudo (as outras são cópias por empresa)
    preferidas = [t for t in resultado if _norm(t[0]) == ABA_PREFERIDA]
    return preferidas or resultado


def extrair_ferias_planilha(buffer, nome_arquivo: str) -> Tuple[List[Dict[str, Any]], List[str]]:
    registros: List[Dict[str, Any]] = []
    avisos: List[str] = []
    vistos = set()

    try:
        tabelas = _ler_tabelas(buffer, nome_arquivo)
    except ImportError:
        return [], ["Para ler .xls antigo é preciso o pacote 'xlrd' (já está no requirements.txt)."]
    except Exception as e:
        return [], [f"Não consegui abrir a planilha: {e}"]

    if not tabelas:
        return [], ["Não encontrei na planilha um cabeçalho com as colunas 'Nome' e 'Data limite' (ou 'Vencimento')."]

    for nome_aba, df in tabelas:
        mapa = _mapear_colunas(list(df.columns))
        # Se existe "Data limite", "Vencimento" é o fim do período aquisitivo (padrão Nasajon).
        col_limite = mapa.get("limite") or mapa.get("vencimento")
        col_aq_fim = mapa.get("aq_fim") or (mapa.get("vencimento") if mapa.get("limite") else None)

        for _, row in df.iterrows():
            nome = _texto(row.get(mapa["nome"]))
            if len(nome) < 3:
                continue
            empresa = _formatar_empresa(row.get(mapa["empresa"])) if "empresa" in mapa else ""
            depto = _texto(row.get(mapa["depto"])) if "depto" in mapa else ""
            if depto.replace(".0", "").isdigit():
                depto = depto.replace(".0", "")
            cargo_setor = " | ".join(p for p in [empresa, f"Depto {depto}" if depto else ""] if p)

            limite = _para_iso(row.get(col_limite))
            motivos = []
            if not limite:
                motivos.append("Data limite não informada na planilha")
            if not empresa:
                motivos.append("Empresa não informada na planilha")

            reg: Dict[str, Any] = {
                "matricula": _formatar_matricula(row.get(mapa["matricula"])) if "matricula" in mapa else None,
                "nome": _formatar_nome(nome),
                "cargo_setor": cargo_setor,
                "data_admissao": _para_iso(row.get(mapa["admissao"])) if "admissao" in mapa else None,
                "periodo_aquisitivo_inicio": _para_iso(row.get(mapa["aq_inicio"])) if "aq_inicio" in mapa else None,
                "periodo_aquisitivo_fim": _para_iso(row.get(col_aq_fim)) if col_aq_fim else None,
                "periodo_concessivo_inicio": None,
                "data_vencimento": limite,
                "conferencia_manual": bool(motivos),
                "motivo_conferencia": "; ".join(motivos),
            }
            if "status" in mapa:
                st_norm = _norm(row.get(mapa["status"]))
                if st_norm in STATUS_VALIDOS:
                    reg["status_ferias"] = STATUS_VALIDOS[st_norm]
            for campo in ("ferias_inicio", "ferias_fim"):
                if campo in mapa:
                    val = _para_iso(row.get(mapa[campo]))
                    if val:
                        reg[campo] = val
            for campo in ("ferias_dias", "abono_dias"):
                if campo in mapa:
                    txt = re.sub(r"\D", "", _texto(row.get(mapa[campo])))
                    if txt:
                        reg[campo] = int(txt)
            if "observacoes" in mapa:
                obs = _texto(row.get(mapa["observacoes"]))
                if obs:
                    reg["observacoes"] = obs

            chave = (cargo_setor.upper(), reg["matricula"], reg["nome"].upper(), limite)
            if chave in vistos:
                continue
            vistos.add(chave)
            registros.append(reg)

    if not registros:
        avisos.append("A planilha foi aberta, mas nenhuma linha tinha Nome preenchido.")
    sem_emp = sum(1 for r in registros if not r["cargo_setor"].startswith("Emp"))
    if sem_emp:
        avisos.append(f"{sem_emp} linha(s) sem coluna/valor de Empresa — matrículas iguais de empresas diferentes podem se misturar.")
    return registros, avisos
