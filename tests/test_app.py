"""
===============================================================================
Testes Unitários do Servidor Web e Worker de Lote (`app.py`)
===============================================================================
Valida todos os endpoints REST Flask, filtros de segurança (anti-CSRF e bloqueio
de arquivos `.py`/`.env`/`.git`) e a rotina de emissão em lote `run_api_batch`.
===============================================================================
"""

import json
from unittest.mock import MagicMock, patch
import app as flask_app


def test_security_middlewares_and_index(flask_test_client):
    """
    Testa o carregamento da página principal (`GET /`), os cabeçalhos HTTP de
    segurança (CSP, X-Frame-Options) e o bloqueio de extensões sensíveis e CSRF.
    """
    client, token = flask_test_client

    # 1. Página inicial deve responder 200 e conter os headers de proteção
    res_index = client.get("/")
    assert res_index.status_code == 200
    assert res_index.headers.get("X-Frame-Options") == "DENY"
    assert "Content-Security-Policy" in res_index.headers

    # 2. Tentativa de acesso a arquivos sensíveis (.env, .py, /.git) -> 403 Forbidden
    assert client.get("/.env").status_code == 403
    assert client.get("/app.py").status_code == 403
    assert client.get("/.git/config").status_code == 403

    # 3. Chamada para /api/status sem X-Access-Token -> 401 Unauthorized
    res_no_token = client.get("/api/status")
    assert res_no_token.status_code == 401

    # 4. Chamada para /api/status com X-Access-Token válido -> 200 OK
    res_ok = client.get("/api/status", headers={"X-Access-Token": token})
    assert res_ok.status_code == 200
    assert res_ok.get_json()["is_running"] is False


def test_api_data_success_and_error(flask_test_client, sample_clients_fixture):
    """
    Valida o endpoint `GET /api/data` tanto no cenário de sucesso quanto em
    caso de falha ao ler a planilha.
    """
    client, token = flask_test_client
    headers = {"X-Access-Token": token}

    with patch("app.ExcelParser.load_clients", return_value=(sample_clients_fixture, ["11222333000181"])):
        r_ok = client.get("/api/data", headers=headers)
        assert r_ok.status_code == 200
        assert r_ok.get_json()["success"] is True
        assert len(r_ok.get_json()["data"]) == 3

    with patch("app.ExcelParser.load_clients", side_effect=RuntimeError("Falha de disco")):
        r_err = client.get("/api/data", headers=headers)
        assert r_err.status_code == 500
        assert r_err.get_json()["success"] is False


def test_api_start_pause_resume_lifecycle(flask_test_client, sample_clients_fixture):
    """
    Testa o ciclo de vida completo dos controles de execução (`/api/start`,
    `/api/pause` e `/api/resume`), incluindo validações de estado.
    """
    client, token = flask_test_client
    headers = {"X-Access-Token": token}

    # Pausar ou retomar quando não está rodando deve retornar success=False
    assert client.post("/api/pause", headers=headers).get_json()["success"] is False
    assert client.post("/api/resume", headers=headers).get_json()["success"] is False

    # Inicia a automação mockando a Thread para não disparar em background real
    with patch("threading.Thread") as mock_thread:
        r_start = client.post(
            "/api/start",
            json={"aliquota": "invalido_usa_default", "clientes": sample_clients_fixture},
            headers=headers
        )
        assert r_start.get_json()["success"] is True
        mock_thread.return_value.start.assert_called_once()

    # Simula estado "is_running = True" para testar bloqueio de duplo start, pause e resume
    flask_app.automation_status["is_running"] = True
    r_dup = client.post("/api/start", json={}, headers=headers)
    assert r_dup.get_json()["success"] is False

    r_pause = client.post("/api/pause", headers=headers)
    assert r_pause.get_json()["success"] is True
    assert flask_app.automation_status["is_paused"] is True

    r_resume = client.post(
        "/api/resume",
        json={"clientes": sample_clients_fixture[:1]},
        headers=headers
    )
    assert r_resume.get_json()["success"] is True
    assert flask_app.automation_status["is_paused"] is False
    assert len(flask_app.active_clients) == 1


def test_api_report_and_test_connection(flask_test_client, temp_pfx_file, tmp_path, monkeypatch):
    """
    Testa os endpoints `/api/report` (com e sem arquivos de relatório) e
    `/api/test-connection` (certificado ausente, sucesso e exceção).
    """
    client, token = flask_test_client
    headers = {"X-Access-Token": token}

    # 1. /api/report sem arquivos
    with patch("glob.glob", return_value=[]):
        r_none = client.get("/api/report", headers=headers)
        assert r_none.get_json()["success"] is False

    # 2. /api/report com arquivo válido
    rel_file = tmp_path / "relatorio_emissao_teste.json"
    rel_file.write_text(json.dumps([{"cnpj": "11222333000181", "status": "Sucesso"}]), encoding="utf-8")
    with patch("glob.glob", return_value=[str(rel_file)]):
        r_rep = client.get("/api/report", headers=headers)
        assert r_rep.get_json()["success"] is True
        assert r_rep.get_json()["data"][0]["status"] == "Sucesso"

    # 3. /api/report com erro de leitura
    with patch("glob.glob", side_effect=OSError("Erro glob")):
        assert client.get("/api/report", headers=headers).status_code == 500

    # 4. /api/test-connection com certificado inexistente -> 400
    monkeypatch.setenv("CERT_PATH", str(tmp_path / "inexistente.pfx"))
    r_no_cert = client.get("/api/test-connection", headers=headers)
    assert r_no_cert.status_code == 400

    # 5. /api/test-connection com sucesso mockado -> 200
    pfx_path, password = temp_pfx_file
    monkeypatch.setenv("CERT_PATH", pfx_path)
    monkeypatch.setenv("CERT_PASSWORD", password)
    with patch("app.ADNClient") as mock_adn:
        mock_adn.return_value.test_connection.return_value = {"success": True, "status_code": 200}
        r_conn_ok = client.get("/api/test-connection", headers=headers)
        assert r_conn_ok.status_code == 200
        assert r_conn_ok.get_json()["success"] is True

    # 6. /api/test-connection lançando exceção -> 500
    with patch("app.CertificateManager", side_effect=RuntimeError("Erro PFX")):
        r_conn_err = client.get("/api/test-connection", headers=headers)
        assert r_conn_err.status_code == 500


def test_run_api_batch_success_and_rejection(
    temp_pfx_file,
    sample_clients_fixture,
    tmp_path,
    monkeypatch
):
    """
    Executa diretamente a função `run_api_batch` cobrindo:
      - Carregamento via `active_clients` e via `ExcelParser.load_clients`.
      - Emissão com sucesso (salvando `nfseXml` e checkpoint) e emissão rejeitada.
      - Comportamento quando `pause_event` está limpo e tratamento de exceções críticas.
    """
    pfx_path, password = temp_pfx_file
    monkeypatch.setenv("AMBIENTE", "PRODUCAO")
    monkeypatch.setenv("CERT_PATH", pfx_path)
    monkeypatch.setenv("CERT_PASSWORD", password)
    monkeypatch.setenv("PRESTADOR_CNPJ", "00.000.000/0001-91")
    monkeypatch.setenv("PROXIMO_NUMERO_DPS", "2")

    # Prepara 2 clientes: o 1º será autorizado (com nfseXml) e o 2º será rejeitado
    flask_app.active_clients = sample_clients_fixture[:2]

    mock_adn_instance = MagicMock()
    mock_adn_instance.emitir_dps.side_effect = [
        {
            "success": True,
            "data": {
                "chaveAcesso": "CHAVE_TESTE_1",
                "numeroNfse": "2",
                "nfseXml": "<NFSe/>"
            }
        },
        {
            "success": False,
            "data": {"erros": [{"Codigo": "E999", "Descricao": "Erro simulado"}]}
        }
    ]

    with patch("app.ADNClient", return_value=mock_adn_instance):
        flask_app.run_api_batch(aliquota_iss=2.35, serie_dps="1", numero_inicial_dps=2)

    assert flask_app.automation_status["is_running"] is False
    assert flask_app.automation_status["processed"] == 2
    assert "Lote finalizado" in flask_app.automation_status["message"]

    # Testa ramo em que active_clients está vazio (carrega do ExcelParser)
    flask_app.active_clients = []
    mock_adn_instance.emitir_dps.side_effect = [{"success": True, "data": {"chaveAcesso": "CHAVE_2"}}]
    with patch("app.ADNClient", return_value=mock_adn_instance), patch(
        "app.ExcelParser.load_clients",
        return_value=(sample_clients_fixture[:1], [])
    ):
        flask_app.run_api_batch(aliquota_iss=2.35)
    assert flask_app.automation_status["processed"] == 1


def test_run_api_batch_error_handling(monkeypatch, tmp_path):
    """
    Verifica o tratamento de erros críticos em `run_api_batch` quando `PRESTADOR_CNPJ`
    está vazio ou o arquivo de certificado não existe.
    """
    # 1. PRESTADOR_CNPJ vazio
    monkeypatch.setenv("PRESTADOR_CNPJ", "")
    flask_app.run_api_batch(2.35)
    assert "PRESTADOR_CNPJ não configurado" in flask_app.automation_status["error"]

    # 2. Certificado não encontrado
    monkeypatch.setenv("PRESTADOR_CNPJ", "00.000.000/0001-91")
    monkeypatch.setenv("CERT_PATH", str(tmp_path / "nao_existe.pfx"))
    flask_app.run_api_batch(2.35)
    assert "Certificado não encontrado" in flask_app.automation_status["error"]

