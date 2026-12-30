"""
===============================================================================
Testes Unitários do Exportador de PDFs DANFSe e Compactador ZIP (`pdf_exporter.py`)
===============================================================================
Valida a higienização de nomes de arquivos, formatação de documentos/moeda/datas,
extração XPath do XML autorizado pela SEFIN, construção do HTML A4 do DANFSe e
as 3 camadas de exportação em lote (`NFSePDFExporter.export_batch`).
===============================================================================
"""

import zipfile
from pathlib import Path
from unittest.mock import MagicMock, patch
from core.pdf_exporter import (
    sanitize_filename,
    format_cnpj_cpf,
    format_cep,
    format_brl,
    format_iso_datetime,
    parse_nfse_xml,
    build_danfse_html,
    NFSePDFExporter,
)


def test_formatting_helpers():
    """Testa todas as funções auxiliares de formatação e sanitização."""
    assert sanitize_filename('EMPRESA / TESTE: "LTDA"*?<>|') == "EMPRESA_TESTE_LTDA"
    assert format_cnpj_cpf("00000000000191") == "00.000.000/0001-91"
    assert format_cnpj_cpf("12345678901") == "123.456.789-01"
    assert format_cnpj_cpf("123") == "123"
    assert format_cep("13300090") == "13300-090"
    assert format_cep("133") == "133"
    assert format_brl("1500.5") == "R$ 1.500,50"
    assert format_brl("invalido") == "R$ 0,00"
    assert format_iso_datetime("") == ""
    assert format_iso_datetime("2026-11-04T13:09:36-03:00") == "04/11/2026 13:09:36"
    assert format_iso_datetime("2026-11-04_invalido") == "04/11/2026"
    assert format_iso_datetime("texto_livre") == "texto_livre"


def test_parse_nfse_xml_and_build_html(sample_nfse_xml_file):
    """Testa a leitura do XML autorizado da NFS-e e a geração do HTML A4 do DANFSe."""
    chave, _, xml_file = sample_nfse_xml_file
    dados = parse_nfse_xml(xml_file)

    assert dados["chave_acesso"] == chave
    assert dados["numero_nfse"] == "2"
    assert dados["emit_cnpj"] == "00.000.000/0001-91"
    assert dados["toma_cnpj"] == "11.222.333/0001-81"
    assert dados["v_liq"] == "R$ 630,00"
    assert dados["ibs_cst"] == "200"
    assert dados["ibs_class_trib"] == "200052"

    html_out = build_danfse_html(dados)
    assert "DANFSe - Documento Auxiliar da NFS-e" in html_out
    assert "CLIENTE EXEMPLO ALFA LTDA" in html_out
    assert "R$ 630,00" in html_out
    assert "cClassTrib 200052" in html_out


def test_export_batch_layer1_direct_portal_pdf(tmp_path, sample_nfse_xml_file):
    """
    Testa a Camada 1 do `NFSePDFExporter.export_batch`:
    Quando o portal autentica via mTLS e o botão [PDF] retorna bytes `%PDF` diretamente.
    """
    chave, notas_dir, _ = sample_nfse_xml_file
    out_folder = tmp_path / "out_layer1"
    zip_path = tmp_path / "out_layer1.zip"
    extra_file = tmp_path / "Relatorio.xlsx"
    extra_file.write_bytes(b"excel_dummy")

    relatorio = [
        {
            "chave_acesso": chave,
            "numero_nfse": "2",
            "empresa": "CLIENTE EXEMPLO ALFA LTDA",
            "status": "Sucesso",
        }
    ]

    mock_pw = MagicMock()
    mock_browser = MagicMock()
    mock_context = MagicMock()
    mock_page = MagicMock()

    mock_pw.return_value.__enter__.return_value.chromium.launch.return_value = mock_browser
    mock_browser.new_context.return_value = mock_context
    mock_context.new_page.return_value = mock_page
    mock_page.url = "https://www.nfse.gov.br/EmissorNacional/Notas/Emitidas"

    mock_resp = MagicMock()
    mock_resp.status = 200
    mock_resp.body.return_value = b"%PDF-1.4 mock portal danfse"
    mock_context.request.get.return_value = mock_resp

    with patch("playwright.sync_api.sync_playwright", mock_pw):
        exporter = NFSePDFExporter("cert.pem", "key.pem", notas_dir)
        res = exporter.export_batch(
            relatorio_items=relatorio,
            output_folder=out_folder,
            zip_path=zip_path,
            extra_files=[extra_file],
        )

    assert res["total_pdfs"] == 1
    assert zip_path.exists()
    with zipfile.ZipFile(zip_path, "r") as zf:
        names = zf.namelist()
        assert any(n.endswith(".pdf") for n in names)
        assert "Relatorio.xlsx" in names


def test_export_batch_layer2_print_portal_page(tmp_path, sample_nfse_xml_file):
    """
    Testa a Camada 2 do `NFSePDFExporter.export_batch`:
    Quando o portal autentica, mas o endpoint [PDF] retorna 503, imprimindo a
    página de visualização autenticada via `page.pdf()`.
    """
    chave, notas_dir, _ = sample_nfse_xml_file
    out_folder = tmp_path / "out_layer2"
    zip_path = tmp_path / "out_layer2.zip"

    relatorio = [
        {
            "chave_acesso": chave,
            "numero_nfse": "2",
            "empresa": "CLIENTE EXEMPLO ALFA LTDA",
            "status": "Sucesso",
        }
    ]

    mock_pw = MagicMock()
    mock_browser = MagicMock()
    mock_context = MagicMock()
    mock_page = MagicMock()

    mock_pw.return_value.__enter__.return_value.chromium.launch.return_value = mock_browser
    mock_browser.new_context.return_value = mock_context
    mock_context.new_page.return_value = mock_page
    mock_page.url = "https://www.nfse.gov.br/EmissorNacional/Notas/Emitidas"
    mock_page.content.return_value = f"<html>Nota {chave}</html>"

    # Simula endpoint [PDF] retornando 503
    mock_resp = MagicMock()
    mock_resp.status = 503
    mock_resp.body.return_value = b"Service Unavailable"
    mock_context.request.get.return_value = mock_resp

    def fake_page_pdf(path, **kwargs):
        Path(path).write_bytes(b"%PDF-1.4 layer2 print")
        return b"%PDF-1.4 layer2 print"

    mock_page.pdf.side_effect = fake_page_pdf

    with patch("playwright.sync_api.sync_playwright", mock_pw):
        exporter = NFSePDFExporter("cert.pem", "key.pem", notas_dir)
        res = exporter.export_batch(
            relatorio_items=relatorio,
            output_folder=out_folder,
            zip_path=zip_path,
        )

    assert res["total_pdfs"] == 1
    assert Path(res["arquivos"][0]).read_bytes().startswith(b"%PDF")


def test_export_batch_layer3_xml_fallback(tmp_path, sample_nfse_xml_file):
    """
    Testa a Camada 3 do `NFSePDFExporter.export_batch`:
    Quando o portal redireciona para Login ou falha a conexão, renderizando o
    espelho DANFSe diretamente do XML autorizado pela SEFIN.
    """
    chave, notas_dir, _ = sample_nfse_xml_file
    out_folder = tmp_path / "out_layer3"
    zip_path = tmp_path / "out_layer3.zip"

    relatorio = [
        {
            "chave_acesso": chave,
            "numero_nfse": "2",
            "empresa": "CLIENTE EXEMPLO ALFA LTDA",
            "status": "Sucesso",
        }
    ]

    mock_pw = MagicMock()
    mock_browser = MagicMock()
    mock_context = MagicMock()
    mock_page = MagicMock()

    mock_pw.return_value.__enter__.return_value.chromium.launch.return_value = mock_browser
    mock_browser.new_context.return_value = mock_context
    mock_context.new_page.return_value = mock_page
    mock_page.goto.side_effect = RuntimeError("Portal offline")

    def fake_page_pdf(path, **kwargs):
        Path(path).write_bytes(b"%PDF-1.4 layer3 xml")
        return b"%PDF-1.4 layer3 xml"

    mock_page.pdf.side_effect = fake_page_pdf

    with patch("playwright.sync_api.sync_playwright", mock_pw):
        exporter = NFSePDFExporter("cert.pem", "key.pem", notas_dir)
        res = exporter.export_batch(
            relatorio_items=relatorio,
            output_folder=out_folder,
            zip_path=zip_path,
        )

    assert res["total_pdfs"] == 1
    assert zip_path.exists()

