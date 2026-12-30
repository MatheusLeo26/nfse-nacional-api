"""
===============================================================================
Testes Unitários do Utilitário CLI (`main.py`)
===============================================================================
Valida todas as funções de diagnóstico e roteamento de argumentos de linha de
comando (`--test-xml`, `--test-conn`, `--web` e modo interativo padrão).
===============================================================================
"""

import sys
from unittest.mock import MagicMock, patch
import main as cli_main


def test_check_env_and_print_header(monkeypatch, capsys):
    """Verifica a leitura de diagnóstico do `.env` e a exibição do cabeçalho."""
    cli_main.print_header()
    captured = capsys.readouterr()
    assert "NFS-e Nacional API" in captured.out

    monkeypatch.setenv("PRESTADOR_CNPJ", "00.000.000/0001-91")
    monkeypatch.setenv("AMBIENTE", "PRODUCAO")
    info = cli_main.check_env()
    assert info["is_configured"] is True
    assert info["ambiente"] == "PRODUCAO"


def test_test_xml_generation_with_and_without_excel(monkeypatch, sample_clients_fixture, capsys):
    """
    Testa `test_xml_generation()` tanto quando a planilha `data/clientes.xlsx`
    existe quanto no fallback em que o arquivo não existe.
    """
    monkeypatch.setenv("PRESTADOR_CNPJ", "00.000.000/0001-91")

    # 1. Com planilha existente
    with patch("os.path.exists", return_value=True), patch(
        "main.ExcelParser.load_clients",
        return_value=(sample_clients_fixture, [])
    ):
        cli_main.test_xml_generation()
        out_1 = capsys.readouterr().out
        assert "Estrutura XML da DPS em total conformidade" in out_1

    # 2. Sem planilha existente (usa sample de fallback interno)
    with patch("os.path.exists", return_value=False):
        cli_main.test_xml_generation()
        out_2 = capsys.readouterr().out
        assert "EMPRESA DE TESTE LTDA" in out_2


def test_test_connection_all_branches(monkeypatch, temp_pfx_file, tmp_path):
    """
    Valida todos os caminhos de `test_connection()` no CLI:
      1. Certificado inexistente -> False
      2. Erro ao abrir certificado (senha inválida) -> False
      3. Conexão mTLS bem-sucedida -> True
      4. Falha na conexão mTLS -> False
    """
    # 1. Certificado não encontrado
    monkeypatch.setenv("CERT_PATH", str(tmp_path / "inexistente.pfx"))
    assert cli_main.test_connection() is False

    # 2. Senha incorreta ao carregar PFX
    pfx_path, password = temp_pfx_file
    monkeypatch.setenv("CERT_PATH", pfx_path)
    monkeypatch.setenv("CERT_PASSWORD", "senha_errada")
    assert cli_main.test_connection() is False

    # 3. Handshake mTLS bem-sucedido
    monkeypatch.setenv("CERT_PASSWORD", password)
    mock_adn = MagicMock()
    mock_adn.base_url = "https://sefin.nfse.gov.br/SefinNacional"
    mock_adn.test_connection.return_value = {
        "success": True,
        "status_code": 200,
        "message": "OK"
    }
    with patch("main.ADNClient", return_value=mock_adn):
        assert cli_main.test_connection() is True

    # 4. Handshake mTLS com falha e detalhe de erro
    mock_adn.test_connection.return_value = {
        "success": False,
        "status_code": 403,
        "message": "Forbidden",
        "error": "Certificado revogado"
    }
    with patch("main.ADNClient", return_value=mock_adn):
        assert cli_main.test_connection() is False


def test_export_latest_pdfs_branches(monkeypatch, temp_pfx_file, tmp_path):
    """Testa `export_latest_pdfs()` com e sem relatório disponível."""
    with patch("glob.glob", return_value=[]):
        assert cli_main.export_latest_pdfs() is False

    pfx_path, password = temp_pfx_file
    monkeypatch.setenv("CERT_PATH", pfx_path)
    monkeypatch.setenv("CERT_PASSWORD", password)

    fake_rel = tmp_path / "relatorio_emissao_2026.json"
    fake_rel.write_text('[{"chave_acesso": "123", "status": "Sucesso"}]', encoding="utf-8")

    mock_exporter = MagicMock()
    mock_exporter.export_batch.return_value = {
        "total_pdfs": 1,
        "zip_path": str(tmp_path / "out.zip"),
    }
    (tmp_path / "out.zip").write_bytes(b"zip")

    with patch("glob.glob", return_value=[str(fake_rel)]), patch(
        "main.NFSePDFExporter", return_value=mock_exporter
    ), patch("shutil.copy2"):
        assert cli_main.export_latest_pdfs() is True


def test_main_cli_argument_routing(monkeypatch):
    """
    Testa o roteamento de `main()` para todas as flags de linha de comando:
    `--test-xml`, `--test-conn`, `--export-pdfs`, `--web` e execução sem argumentos.
    """
    with patch("main.test_xml_generation") as mock_xml, patch(
        "main.test_connection"
    ) as mock_conn, patch("main.export_latest_pdfs") as mock_exp, patch(
        "app.app.run"
    ) as mock_web_run:
        # 1. Flag --test-xml
        monkeypatch.setattr(sys, "argv", ["main.py", "--test-xml"])
        cli_main.main()
        mock_xml.assert_called_once()

        # 2. Flag --test-conn
        monkeypatch.setattr(sys, "argv", ["main.py", "--test-conn"])
        cli_main.main()
        mock_conn.assert_called_once()

        # 3. Flag --export-pdfs
        monkeypatch.setattr(sys, "argv", ["main.py", "--export-pdfs"])
        cli_main.main()
        mock_exp.assert_called_once()

        # 4. Flag --web
        monkeypatch.setattr(sys, "argv", ["main.py", "--web"])
        cli_main.main()
        mock_web_run.assert_called_once()

        # 5. Sem argumentos (modo interativo padrão)
        mock_xml.reset_mock()
        monkeypatch.setattr(sys, "argv", ["main.py"])
        cli_main.main()
        mock_xml.assert_called_once()

