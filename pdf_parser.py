import re
from datetime import datetime, timedelta
from typing import List, Dict, Any, Optional, Tuple
import pdfplumber

REGEX_DATA = re.compile(r"\b(\d{2}/\d{2}/\d{4})\b")
REGEX_PERIODO = re.compile(r"(\d{2}/\d{2}/\d{4})\s*(?:a|ate|até|-|–)\s*(\d{2}/\d{2}/\d{4})", re.IGNORECASE)
PALAVRAS_IGNORAR = (
    "FUNCIONARIO", "FUNCIONÁRIO", "COLABORADOR", "ADMISSAO", "ADMISSÃO",
    "PERIODO", "PERÍODO", "AQUISITIVO", "CONCESSIVO", "VENCIMENTO",
    "PAGINA", "PÁGINA", "RELATORIO", "RELATÓRIO", "EMPRESA", "CNPJ", "TOTAL"
)


def parse_data_br_para_iso(data_str: Optional[str]) -> Optional[str]:
    if not data_str:
        return None
    data_str = data_str.strip()
    for fmt in ("%d/%m/%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(data_str, fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue
    return None


def calcular_vencimento_estimado(aq_fim_iso: Optional[str]) -> Optional[str]:
    """Na CLT, o limite concessivo vence 12 meses após o fim do período aquisitivo."""
    if not aq_fim_iso:
        return None
    try:
        dt = datetime.strptime(aq_fim_iso, "%Y-%m-%d")
        try:
            venc = dt.replace(year=dt.year + 1)
        except ValueError:
            venc = dt + timedelta(days=365)
        return venc.strftime("%Y-%m-%d")
    except ValueError:
        return None


def _eh_linha_cabecalho(texto: str) -> bool:
    up = texto.strip().upper()
    if len(up) < 4:
        return True
    hits = sum(1 for p in PALAVRAS_IGNORAR if p in up)
    return hits >= 2


def _limpar_nome(texto: str) -> Tuple[Optional[str], str]:
    texto = re.sub(r"\s+", " ", texto).strip(" -|;:")
    m_mat = re.match(r"^(\d{1,10})\s*[-–]?\s*(.+)$", texto)
    matricula = None
    if m_mat:
        matricula = m_mat.group(1)
        texto = m_mat.group(2).strip()
    # Remove eventuais datas ou números soltos residuais no nome
    texto = REGEX_DATA.sub("", texto).strip(" -|;:")
    return matricula, texto


def _interpretar_linha_ou_celulas(celulas: List[str], texto_completo: str) -> Optional[Dict[str, Any]]:
    if _eh_linha_cabecalho(texto_completo):
        return None

    datas_encontradas = REGEX_DATA.findall(texto_completo)
    periodos_encontrados = REGEX_PERIODO.findall(texto_completo)

    if not datas_encontradas:
        return None

    # Extrair nome da primeira célula textual relevante
    candidato_nome = ""
    cargo_setor = ""
    for c in celulas:
        c_clean = re.sub(r"\s+", " ", (c or "")).strip()
        if not c_clean:
            continue
        if not REGEX_DATA.search(c_clean) and not c_clean.isdigit() and len(c_clean) >= 4:
            if not candidato_nome:
                candidato_nome = c_clean
            elif not cargo_setor and len(c_clean) >= 3:
                cargo_setor = c_clean

    if not candidato_nome:
        # Fallback: texto antes da primeira data
        primeira_data = datas_encontradas[0]
        candidato_nome = texto_completo.split(primeira_data)[0]

    matricula, nome = _limpar_nome(candidato_nome)
    if not nome or len(nome) < 3 or any(char.isdigit() for char in nome):
        return None

    data_admissao = None
    aq_inicio = None
    aq_fim = None
    conc_inicio = None
    data_vencimento = None
    motivos_conf: List[str] = []

    if len(periodos_encontrados) >= 2:
        aq_inicio = parse_data_br_para_iso(periodos_encontrados[0][0])
        aq_fim = parse_data_br_para_iso(periodos_encontrados[0][1])
        conc_inicio = parse_data_br_para_iso(periodos_encontrados[1][0])
        data_vencimento = parse_data_br_para_iso(periodos_encontrados[1][1])
        # Busca admissão fora dos períodos
        datas_periodos = {d for par in periodos_encontrados[:2] for d in par}
        extras = [d for d in datas_encontradas if d not in datas_periodos]
        if extras:
            data_admissao = parse_data_br_para_iso(extras[0])
    elif len(periodos_encontrados) == 1:
        aq_inicio = parse_data_br_para_iso(periodos_encontrados[0][0])
        aq_fim = parse_data_br_para_iso(periodos_encontrados[0][1])
        datas_p = set(periodos_encontrados[0])
        extras = [parse_data_br_para_iso(d) for d in datas_encontradas if d not in datas_p]
        extras = [d for d in extras if d]
        if len(extras) >= 2:
            data_admissao = min(extras)
            data_vencimento = max(extras)
        elif len(extras) == 1:
            if aq_inicio and extras[0] <= aq_inicio:
                data_admissao = extras[0]
                data_vencimento = calcular_vencimento_estimado(aq_fim)
                motivos_conf.append("Vencimento calculado (+12m do aq.)")
            else:
                data_vencimento = extras[0]
        else:
            data_vencimento = calcular_vencimento_estimado(aq_fim)
            motivos_conf.append("Vencimento calculado (+12m do aq.)")
    else:
        isos = [parse_data_br_para_iso(d) for d in datas_encontradas]
        isos = [d for d in isos if d]
        if len(isos) >= 4:
            data_admissao = isos[0]
            aq_inicio = isos[1]
            aq_fim = isos[2]
            data_vencimento = isos[-1]
        elif len(isos) == 3:
            data_admissao = isos[0]
            aq_fim = isos[1]
            data_vencimento = isos[2]
        elif len(isos) == 2:
            data_admissao = isos[0]
            data_vencimento = isos[1]
        elif len(isos) == 1:
            data_vencimento = isos[0]
            motivos_conf.append("Apenas 1 data encontrada no registro")

    if not data_vencimento:
        motivos_conf.append("Data de vencimento não identificada")

    if data_admissao and data_vencimento and data_vencimento < data_admissao:
        motivos_conf.append("Data de vencimento anterior à admissão")

    return {
        "matricula": matricula,
        "nome": nome.title(),
        "cargo_setor": cargo_setor,
        "data_admissao": data_admissao,
        "periodo_aquisitivo_inicio": aq_inicio,
        "periodo_aquisitivo_fim": aq_fim,
        "periodo_concessivo_inicio": conc_inicio,
        "data_vencimento": data_vencimento,
        "conferencia_manual": len(motivos_conf) > 0,
        "motivo_conferencia": "; ".join(motivos_conf),
    }


def extrair_ferias_pdf(caminho_ou_buffer) -> Tuple[List[Dict[str, Any]], List[str]]:
    """
    Lê todas as páginas do PDF usando extração de tabelas e fallback linha a linha.
    Retorna (registros_extraidos, avisos_leitura).
    """
    registros: List[Dict[str, Any]] = []
    avisos: List[str] = []
    chaves_vistas = set()

    with pdfplumber.open(caminho_ou_buffer) as pdf:
        if len(pdf.pages) == 0:
            avisos.append("O arquivo PDF não possui páginas.")
            return registros, avisos

        for idx_pag, page in enumerate(pdf.pages, start=1):
            extraidos_pagina = 0
            tabelas = page.extract_tables() or []

            for tabela in tabelas:
                for row in tabela:
                    if not row:
                        continue
                    celulas = [str(c or "").replace("\n", " ").strip() for c in row]
                    texto_linha = " | ".join([c for c in celulas if c])
                    item = _interpretar_linha_ou_celulas(celulas, texto_linha)
                    if item:
                        chave_tmp = f"{item['nome'].upper()}|{item.get('data_vencimento')}|{item.get('periodo_aquisitivo_fim')}"
                        if chave_tmp not in chaves_vistas:
                            chaves_vistas.add(chave_tmp)
                            registros.append(item)
                            extraidos_pagina += 1

            # Fallback por texto se nenhuma tabela rendeu dados na página
            if extraidos_pagina == 0:
                texto = page.extract_text() or ""
                if not texto.strip():
                    avisos.append(f"Página {idx_pag}: sem texto extraível (pode ser imagem escaneada).")
                    continue
                for linha in texto.splitlines():
                    partes = re.split(r"\s{2,}|\|", linha.strip())
                    item = _interpretar_linha_ou_celulas(partes, linha)
                    if item:
                        chave_tmp = f"{item['nome'].upper()}|{item.get('data_vencimento')}|{item.get('periodo_aquisitivo_fim')}"
                        if chave_tmp not in chaves_vistas:
                            chaves_vistas.add(chave_tmp)
                            registros.append(item)
                            extraidos_pagina += 1

    if not registros:
        avisos.append("Nenhum registro válido de férias foi identificado no PDF. Verifique o layout do arquivo.")

    return registros, avisos
