import re
from datetime import datetime, timedelta
from typing import List, Dict, Any, Optional, Tuple
import pdfplumber

REGEX_DATA = re.compile(r"\b(\d{2}/\d{2}/\d{4})\b")
REGEX_PERIODO = re.compile(r"(\d{2}/\d{2}/\d{4})\s*(?:a|ate|até|-|–)\s*(\d{2}/\d{2}/\d{4})", re.IGNORECASE)
REGEX_CODIGO = re.compile(r"^(?:TRF)?\d{1,10}$", re.IGNORECASE)
# tolerante a letras separadas ("E m p r e s a :"), "Emp.:", "Empresa 0007" etc.
REGEX_EMPRESA = re.compile(r"\bE\s*m\s*p(?:\s*r\s*e\s*s\s*a)?\s*\.?\s*:?\s*(\d{1,6})\b", re.IGNORECASE)
REGEX_CNPJ = re.compile(r"(\d{2}\.?\d{3}\.?\d{3}\s*/\s*\d{4}\s*-\s*\d{2})")
REGEX_DEPTO_FIM = re.compile(r"\s+(\d{1,4})\s*$")

PALAVRAS_IGNORAR = (
    "FUNCIONARIO", "FUNCIONÁRIO", "COLABORADOR", "ADMISSAO", "ADMISSÃO",
    "PERIODO", "PERÍODO", "AQUISITIVO", "CONCESSIVO", "VENCIMENTO",
    "DATA LIMITE", "DIAS DE DIREITO", "VALOR DE REFERÊNCIA", "PRÓXIMA FÉRIAS",
    "PAGINA", "PÁGINA", "RELATORIO", "RELATÓRIO", "EMPRESA", "CNPJ", "TOTAL",
    "QUANTIDADE:", "NASAJON", "PERSONA SQL", "CONTROLE DE FÉRIAS", "CONTROLE DE FERIAS"
)

PARTICULAS_MINUSCULAS = {"da", "das", "de", "do", "dos", "e"}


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
    up = re.sub(r"\s+", " ", (texto or "")).strip().upper()
    if len(up) < 4:
        return True
    if up.startswith("QUANTIDADE:"):
        return True
    if "PÁGINA" in up or "PAGINA" in up:
        return True
    hits = sum(1 for p in PALAVRAS_IGNORAR if p in up)
    return hits >= 2


def _extrair_contexto_empresa(texto_pagina: str, contexto_atual: str) -> str:
    if not texto_pagina:
        return contexto_atual
    m_emp = REGEX_EMPRESA.search(texto_pagina)
    m_cnpj = REGEX_CNPJ.search(texto_pagina)
    if not m_emp and not m_cnpj:
        return contexto_atual

    linhas = [re.sub(r"\s+", " ", l).strip() for l in texto_pagina.splitlines() if l.strip()]
    nome_empresa = ""
    for idx, linha in enumerate(linhas):
        if "CNPJ:" in linha and idx > 0:
            candidata = linhas[idx - 1]
            if not any(k in candidata.upper() for k in ("NASAJON", "PERSONA", "CONTROLE DE FÉRIAS", "CONTROLE DE FERIAS")):
                nome_empresa = candidata
                break

    partes = []
    if m_emp:
        partes.append(f"Emp {m_emp.group(1)}")
    if nome_empresa:
        partes.append(nome_empresa)
    elif m_cnpj:
        partes.append(m_cnpj.group(1))

    return " - ".join(partes) if partes else contexto_atual


def _separar_depto_do_nome(texto: str) -> Tuple[str, Optional[str]]:
    """Remove código numérico de departamento colado no fim do nome (ex: 'Carlos Abreu 0001')."""
    texto = (texto or "").strip(" -|;:")
    m = REGEX_DEPTO_FIM.search(texto)
    if m:
        return texto[: m.start()].strip(" -|;:"), m.group(1)
    return texto, None


def _detectar_empresa_na_linha(texto: str, linha_anterior: str) -> Optional[str]:
    """Se a linha é um cabeçalho de empresa (tem CNPJ e/ou 'Empresa: XXXX'), devolve o contexto 'Emp XXXX - RAZÃO'."""
    if not texto or REGEX_DATA.search(texto) and not REGEX_CNPJ.search(texto):
        return None
    m_cnpj = REGEX_CNPJ.search(texto)
    m_emp = REGEX_EMPRESA.search(texto)
    if not m_cnpj and not (m_emp and "EMPRESA" in re.sub(r"\s+", "", texto.upper())):
        return None
    codigo = m_emp.group(1) if m_emp else None
    # razão social: texto da própria linha antes do CNPJ, senão a linha anterior
    limpo = re.sub(r"\s+", " ", texto.replace("|", " ")).strip()
    nome = ""
    if m_cnpj:
        antes = REGEX_CNPJ.split(limpo)[0]
        antes = re.sub(r"(?i)\b(raz[aã]o\s*social|cnpj|empresa)\s*:?", " ", antes)
        antes = REGEX_EMPRESA.sub(" ", antes)
        nome = re.sub(r"\s+", " ", antes).strip(" -:|")
    if len(nome) < 3 and linha_anterior and not _eh_linha_cabecalho(linha_anterior) and not REGEX_DATA.search(linha_anterior):
        nome = re.sub(r"\s+", " ", linha_anterior.replace("|", " ")).strip(" -:|")
    partes = []
    if codigo:
        partes.append(f"Emp {codigo}")
    elif m_cnpj:
        raiz_cnpj = re.sub(r"\D", "", m_cnpj.group(1))[:8]  # raiz do CNPJ como código
        partes.append(f"Emp {raiz_cnpj}")
    if nome and not any(k in nome.upper() for k in ("NASAJON", "PERSONA", "CONTROLE DE F")):
        partes.append(nome[:60])
    return " - ".join(partes) if partes else None


def _formatar_nome_limpo(nome_bruto: str) -> str:
    limpo = re.sub(r"\s+", " ", (nome_bruto or "")).strip(" -|;:")
    limpo = REGEX_DATA.sub("", limpo).strip(" -|;:")

    tokens = limpo.split(" ")
    merged: List[str] = []
    for tok in tokens:
        if not tok:
            continue
        if len(tok) == 1 and tok.isalpha() and merged:
            prev = merged[-1]
            if len(prev) == 1 and prev.isalpha():
                merged[-1] = prev + tok
            elif (
                tok.lower() in ("e", "a")
                and len(prev) >= 3
                and prev[-1].lower() not in "aeiouslrzmnx"
            ):
                merged[-1] = prev + tok
            else:
                merged.append(tok)
        else:
            merged.append(tok)

    palavras_formatadas = []
    for i, p in enumerate(merged):
        p_low = p.lower()
        if i > 0 and p_low in PARTICULAS_MINUSCULAS:
            palavras_formatadas.append("e" if p_low == "e" else p_low)
        else:
            palavras_formatadas.append(p.capitalize())

    return " ".join(palavras_formatadas).strip()


def _interpretar_linha_nasajon(celulas: List[str], texto_completo: str, contexto_empresa: str) -> Optional[Dict[str, Any]]:
    if _eh_linha_cabecalho(texto_completo):
        return None

    itens = [re.sub(r"\s+", " ", (c or "")).strip() for c in celulas if (c or "").strip()]
    if not itens:
        itens = [p.strip() for p in re.split(r"\s{2,}|\|", texto_completo.strip()) if p.strip()]

    datas_encontradas = REGEX_DATA.findall(" ".join(itens))
    if len(datas_encontradas) < 2:
        return None

    # código e nome na mesma célula ("0001   Carlos ...") -> separa
    m_cod = re.match(r"^((?:TRF)?\d{1,10})\s+(.+)$", itens[0], re.IGNORECASE)
    if m_cod and not REGEX_DATA.match(itens[0]):
        itens = [m_cod.group(1), m_cod.group(2)] + itens[1:]

    matricula: Optional[str] = None
    idx_inicio_nome = 0
    if REGEX_CODIGO.match(itens[0]):
        matricula = itens[0].upper()
        idx_inicio_nome = 1

    primeira_data = datas_encontradas[0]
    partes_nome_depto: List[str] = []
    depto: Optional[str] = None

    for item in itens[idx_inicio_nome:]:
        if primeira_data in item:
            antes_data = item.split(primeira_data)[0].strip(" -|;:")
            if antes_data and not REGEX_CODIGO.match(antes_data):
                partes_nome_depto.append(antes_data)
            break
        if re.fullmatch(r"\d{1,4}", item) and depto is None:
            depto = item
        elif REGEX_CODIGO.match(item) and not partes_nome_depto:
            depto = item
        else:
            partes_nome_depto.append(item)

    nome_bruto, depto_colado = _separar_depto_do_nome(" ".join(partes_nome_depto))
    if depto_colado and not depto:
        depto = depto_colado
    nome_formatado = _formatar_nome_limpo(nome_bruto)
    # segurança extra: remove qualquer número que tenha sobrado no fim
    nome_formatado = re.sub(r"\s+\d{1,4}$", "", nome_formatado).strip()
    if len(nome_formatado) < 3:
        return None

    isos = [parse_data_br_para_iso(d) for d in datas_encontradas]
    isos = [d for d in isos if d]
    if not isos:
        return None

    motivos_conf: List[str] = []
    data_admissao = None
    aq_inicio = None
    aq_fim = None
    conc_inicio = None
    data_vencimento = None

    if len(isos) >= 5:
        # Admissão | Aquisitivo início | Aquisitivo fim | Vencimento | Data Limite para Férias | (Próxima Férias)
        # O alerta deve mirar a DATA LIMITE (prazo para conceder sem pagar em dobro).
        data_admissao = isos[0]
        aq_inicio = isos[1]
        aq_fim = isos[2]
        conc_inicio = isos[3]
        data_vencimento = isos[4]
    elif len(isos) == 4:
        data_admissao = isos[0]
        aq_inicio = isos[1]
        aq_fim = isos[2]
        data_vencimento = isos[3]
    elif len(isos) == 3:
        data_admissao = isos[0]
        aq_inicio = isos[1]
        aq_fim = isos[2]
        data_vencimento = isos[2]
        motivos_conf.append("Data limite não informada; usado vencimento do período")
    elif len(isos) == 2:
        data_admissao = isos[0]
        aq_fim = isos[1]
        data_vencimento = calcular_vencimento_estimado(aq_fim) or isos[1]
        motivos_conf.append("Vencimento estimado a partir da data disponível")

    if not data_vencimento:
        motivos_conf.append("Data de vencimento não identificada")

    if data_admissao and data_vencimento and data_vencimento < data_admissao:
        motivos_conf.append("Data de vencimento anterior à admissão")

    setor_info = f"{contexto_empresa} | Depto {depto}" if (contexto_empresa and depto) else (contexto_empresa or (depto or ""))

    return {
        "matricula": matricula,
        "nome": nome_formatado,
        "cargo_setor": setor_info,
        "data_admissao": data_admissao,
        "periodo_aquisitivo_inicio": aq_inicio,
        "periodo_aquisitivo_fim": aq_fim,
        "periodo_concessivo_inicio": conc_inicio,
        "data_vencimento": data_vencimento,
        "conferencia_manual": len(motivos_conf) > 0,
        "motivo_conferencia": "; ".join(motivos_conf),
    }


def _chave_dedup(item: Dict[str, Any]) -> str:
    return (
        f"{item['cargo_setor'].upper()}|{item.get('matricula') or ''}|"
        f"{item['nome'].upper()}|{item.get('data_vencimento')}|{item.get('periodo_aquisitivo_inicio')}"
    )


def extrair_ferias_pdf(caminho_ou_buffer) -> Tuple[List[Dict[str, Any]], List[str]]:
    """
    Lê todas as páginas do PDF do Nasajon (multi-empresa).
    Estratégia principal: texto linha a linha, na ordem da página — assim a troca de empresa
    é detectada exatamente onde o cabeçalho aparece (mesmo com várias empresas por página).
    Reserva: extração em tabela, só para páginas em que o texto não rendeu nenhum registro.
    Retorna (registros_extraidos, avisos_leitura).
    """
    registros: List[Dict[str, Any]] = []
    avisos: List[str] = []
    chaves_vistas = set()
    contexto_empresa = ""
    linhas_sem_empresa = 0

    def _registrar(item: Optional[Dict[str, Any]]) -> bool:
        nonlocal linhas_sem_empresa
        if not item:
            return False
        chave = _chave_dedup(item)
        if chave in chaves_vistas:
            return False
        chaves_vistas.add(chave)
        if not contexto_empresa:
            linhas_sem_empresa += 1
        registros.append(item)
        return True

    with pdfplumber.open(caminho_ou_buffer) as pdf:
        if len(pdf.pages) == 0:
            avisos.append("O arquivo PDF não possui páginas.")
            return registros, avisos

        for idx_pag, page in enumerate(pdf.pages, start=1):
            texto_pag = page.extract_text() or ""
            if not texto_pag.strip():
                avisos.append(f"Página {idx_pag}: sem texto extraível (pode ser imagem escaneada).")
                continue

            extraidos_pagina = 0
            contexto_inicio_pagina = contexto_empresa
            linha_anterior = ""
            for linha in texto_pag.splitlines():
                novo_ctx = _detectar_empresa_na_linha(linha, linha_anterior)
                if linha.strip():
                    linha_anterior = linha
                if novo_ctx:
                    contexto_empresa = novo_ctx
                    continue
                partes = re.split(r"\s{2,}|\|", linha.strip())
                if _registrar(_interpretar_linha_nasajon(partes, linha, contexto_empresa)):
                    extraidos_pagina += 1

            if extraidos_pagina == 0:
                contexto_empresa = contexto_inicio_pagina
                tabelas = page.extract_tables(
                    table_settings={"vertical_strategy": "text", "horizontal_strategy": "text", "snap_tolerance": 4}
                ) or []
                linha_anterior = ""
                for tabela in tabelas:
                    for row in tabela:
                        if not row:
                            continue
                        celulas = [str(c or "").replace("\n", " ").strip() for c in row]
                        texto_linha = " | ".join([c for c in celulas if c])
                        novo_ctx = _detectar_empresa_na_linha(texto_linha, linha_anterior)
                        if texto_linha:
                            linha_anterior = texto_linha
                        if novo_ctx:
                            contexto_empresa = novo_ctx
                            continue
                        _registrar(_interpretar_linha_nasajon(celulas, texto_linha, contexto_empresa))

    if not registros:
        avisos.append("Nenhum registro válido de férias foi identificado no PDF. Verifique o layout do arquivo.")
    elif linhas_sem_empresa:
        avisos.append(
            f"{linhas_sem_empresa} funcionário(s) foram lidos sem identificar a empresa (cabeçalho com CNPJ/Empresa não "
            "reconhecido). Matrículas iguais em empresas diferentes podem se misturar — confira a prévia."
        )

    return registros, avisos
