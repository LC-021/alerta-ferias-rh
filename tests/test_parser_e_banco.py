"""Testes rápidos: `pip install pytest` e rode `pytest -q` na raiz do projeto."""
import importlib
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from pdf_parser import _interpretar_linha_nasajon  # noqa: E402

CTX = "Emp 4044 - STUDIO DO SONO"


def _ler(celulas):
    return _interpretar_linha_nasajon(celulas, " | ".join(celulas), CTX)


def test_remove_depto_colado_no_nome():
    r = _ler(["0001", "Carlos Renato D E Abreu Costa 0001", "01/02/2020", "01/02/2025", "31/01/2026", "31/01/2026", "31/12/2026"])
    assert r["nome"] == "Carlos Renato de Abreu Costa"
    assert r["cargo_setor"].endswith("Depto 0001")


def test_junta_letra_solta_e_preserva_conectivo_e():
    assert _ler(["0016", "Ana Silv A", "0002", "10/03/2021", "10/03/2025", "09/03/2026", "09/02/2027"])["nome"] == "Ana Silva"
    assert _ler(["0005", "Maria E Silva", "01", "05/05/2019", "05/05/2025", "04/05/2026", "04/04/2027"])["nome"] == "Maria e Silva"


def test_codigo_e_nome_na_mesma_celula():
    r = _ler(["TRF0005   Joao Pedro", "01/01/2022", "01/01/2025", "31/12/2025", "31/12/2025", "30/11/2026"])
    assert r["matricula"] == "TRF0005" and r["nome"] == "Joao Pedro"


def test_usa_data_limite_e_ignora_proxima_ferias():
    r = _ler(["0168", "Danielle Barbosa Lima", "0002", "15/07/2019", "07/09/2024", "06/09/2025", "08/08/2026", "0", "1.995,85", "09/03/2026", "30", "10"])
    assert r["data_vencimento"] == "2026-08-08" and r["periodo_aquisitivo_fim"] == "2025-09-06"


def test_chave_unica_separa_empresas_e_inativa_ausentes(tmp_path, monkeypatch):
    monkeypatch.setenv("DB_PATH", str(tmp_path / "t.db"))
    monkeypatch.setenv("BACKUP_DIR", str(tmp_path / "bk"))
    monkeypatch.delenv("DATABASE_URL", raising=False)
    import database
    db = importlib.reload(database)
    regs = [
        {"matricula": "0001", "nome": "A", "cargo_setor": "Emp 4044 - X | Depto 01", "data_vencimento": "2027-01-01"},
        {"matricula": "0001", "nome": "B", "cargo_setor": "Emp 0007 - Y | Depto 01", "data_vencimento": "2027-01-01"},
        {"matricula": "0002", "nome": "C", "cargo_setor": "Emp 4044 - X | Depto 01", "data_vencimento": "2027-01-01"},
    ]
    assert db.upsert_funcionarios_importacao(regs, "a.pdf")["novos"] == 3
    # novo PDF só da empresa 4044, sem o funcionário C -> C inativa, B (outra empresa) fica
    res = db.upsert_funcionarios_importacao([regs[0]], "b.pdf", inativar_ausentes=True)
    assert res["inativados"] == 1
    ativos = {f["nome"] for f in db.listar_funcionarios()}
    assert ativos == {"A", "B"}


def test_varias_empresas_na_mesma_pagina():
    """PDF sintético: 2 empresas na pág. 1 (cabeçalho com letras separadas) e continuação na pág. 2."""
    pytest = __import__("pytest")
    canvas_mod = pytest.importorskip("reportlab.pdfgen.canvas")
    import tempfile
    from pdf_parser import extrair_ferias_pdf
    caminho = os.path.join(tempfile.mkdtemp(), "multi.pdf")
    c = canvas_mod.Canvas(caminho, pagesize=(842, 595))
    linhas_p1 = [
        "Nasajon Persona Sql Controle de Férias", "STUDIO DO SONO LTDA",
        "CNPJ: 12.345.678/0001-90 E m p r e s a : 4044",
        "0001 Carlos Renato D E Abreu Costa 0001 01/02/2020 01/02/2025 a 31/01/2026 31/01/2026 31/12/2026",
        "Quantidade: 1", "GUARDA MOVEIS LTDA", "CNPJ: 98.765.432/0001-10 Empresa: 0007",
        "0001 Maria E Silva 01 05/05/2019 05/05/2025 a 04/05/2026 04/05/2026 04/04/2027",
    ]
    for i, t in enumerate(linhas_p1):
        c.drawString(30, 560 - 16 * i, t)
    c.showPage()
    c.drawString(30, 560, "0016 Ana Silv A 0002 10/03/2021 10/03/2025 a 09/03/2026 09/03/2026 09/02/2027")
    c.save()
    regs, _ = extrair_ferias_pdf(caminho)
    emp = {r["nome"]: r["cargo_setor"].split(" - ")[0] for r in regs}
    assert emp == {"Carlos Renato de Abreu Costa": "Emp 4044", "Maria e Silva": "Emp 0007", "Ana Silva": "Emp 0007"}


def test_importa_planilha_manual_com_titulo_e_datas_em_texto(tmp_path):
    import pandas as pd
    from planilha_parser import extrair_ferias_planilha
    linhas = [
        ["Controle de férias", None, None, None],
        ["Código", "Funcionário", "Empresa", "Data Limite para Férias"],
        [16, "CARLOS RENATO DE ABREU COSTA", "0007 - GUARDA MOVEIS", "01/09/2020"],
        ["TRF0005", "Ana Silva", "4044", pd.Timestamp("2027-02-09")],
    ]
    arq = tmp_path / "manual.xlsx"
    pd.DataFrame(linhas).to_excel(arq, header=False, index=False)
    with open(arq, "rb") as f:
        regs, _ = extrair_ferias_planilha(f, "manual.xlsx")
    assert [(r["matricula"], r["nome"], r["cargo_setor"], r["data_vencimento"]) for r in regs] == [
        ("0016", "Carlos Renato de Abreu Costa", "Emp 0007 - GUARDA MOVEIS", "2020-09-01"),
        ("TRF0005", "Ana Silva", "Emp 4044", "2027-02-09"),
    ]
