"""
===============================================================================
Testes Unitários do Módulo `core/adn_client.py`
===============================================================================
Valida a comunicação mTLS simulada com a SEFIN Nacional:
  - Emissão de DPS (`emitir_dps`) com compactação GZip + Base64 e retentativas.
  - Descompactação automática do XML de retorno (`nfseXmlGZipB64` e `eventoXmlGZipB64`).
  - Consulta de NFS-e (`consultar_nfse`), consulta de DPS (`consultar_dps`)
    e cancelamento (`cancelar_nfse`).
  - Diagnóstico de handshake mTLS (`test_connection`).
===============================================================================
"""

import gzip
import base64
import requests
from unittest.mock import MagicMock, patch
from core.adn_client import ADNClient


def _make_gzip_b64(xml_text: str) -> str:
    """Auxiliar para compactar um XML em GZip e codificar em Base64 como faz a SEFIN."""
    return base64.b64encode(gzip.compress(xml_text.encode("utf-8"))).decode("ascii")


def test_emitir_dps_success_with_nfse_xml_decompression(cert_manager_instance):
    """
    Verifica se `emitir_dps` envia o payload `dpsXmlGZipB64` corretamente e
    descompacta o campo `nfseXmlGZipB64` retornado pela SEFIN em `data['nfseXml']`.
    """
    client = ADNClient(cert_manager_instance, ambiente="PRODUCAO")
    assert client.base_url == ADNClient.BASE_URLS["PRODUCAO"]

    mock_resp = MagicMock()
    mock_resp.status_code = 201
    mock_resp.ok = True
    mock_resp.json.return_value = {
        "chaveAcesso": "35239090000000000191000000000000022611000000000002",
        "nfseXmlGZipB64": _make_gzip_b64("<NFSe><infNFSe><nNFSe>2</nNFSe></infNFSe></NFSe>")
    }

    with patch.object(client.session, "post", return_value=mock_resp) as mock_post:
        res = client.emitir_dps("<DPS/>")
        assert res["success"] is True
        assert res["status_code"] == 201
        assert "<nNFSe>2</nNFSe>" in res["data"]["nfseXml"]
        mock_post.assert_called_once()

    client.close()


def test_emitir_dps_retries_on_503_and_request_exception(cert_manager_instance):
    """
    Testa a política de retentativas automáticas (4 tentativas) quando o servidor
    da SEFIN retorna erro 503 ou sofre queda de conexão (`RequestException`).
    """
    client = ADNClient(cert_manager_instance, ambiente="HOMOLOGACAO")

    # Cenário 1: Servidor retorna 503 na 1ª tentativa e 201 na 2ª tentativa
    resp_503 = MagicMock(status_code=503, ok=False)
    resp_503.json.return_value = {"erro": "Indisponivel"}
    resp_201 = MagicMock(status_code=201, ok=True)
    resp_201.json.return_value = {"chaveAcesso": "123"}

    with patch("time.sleep"), patch.object(client.session, "post", side_effect=[resp_503, resp_201]):
        res = client.emitir_dps("<DPS/>")
        assert res["success"] is True
        assert res["status_code"] == 201

    # Cenário 2: Falha de rede nas 4 tentativas consecutivas -> retorna TIMEOUT 503
    with patch("time.sleep"), patch.object(
        client.session,
        "post",
        side_effect=requests.RequestException("Conexão recusada")
    ):
        res_fail = client.emitir_dps("<DPS/>")
        assert res_fail["success"] is False
        assert res_fail["status_code"] == 503
        assert res_fail["data"]["erros"][0]["Codigo"] == "TIMEOUT"

    client.close()


def test_consultar_nfse_dps_and_cancelar_nfse(cert_manager_instance):
    """
    Valida os métodos `consultar_nfse`, `consultar_dps` e `cancelar_nfse` (incluindo
    descompactação de `eventoXmlGZipB64` e tratamento de resposta não-JSON).
    """
    client = ADNClient(cert_manager_instance, ambiente="PRODUCAO")

    # 1. consultar_nfse (com resposta texto puro não-JSON e nfseXmlGZipB64 inválido para cobrir exceções)
    resp_non_json = MagicMock(status_code=200, ok=True, text="OK_RAW")
    resp_non_json.json.side_effect = ValueError("No JSON")
    with patch.object(client.session, "get", return_value=resp_non_json):
        r1 = client.consultar_nfse("35239090000000000191000000000000022611000000000002")
        assert r1["data"] == {"raw_text": "OK_RAW"}

    # 2. consultar_dps (com nfseXmlGZipB64 e eventoXmlGZipB64 corrompidos para cobrir blocos except)
    resp_corrupt_b64 = MagicMock(status_code=200, ok=True)
    resp_corrupt_b64.json.return_value = {
        "nfseXmlGZipB64": "BASE64_INVALIDO",
        "eventoXmlGZipB64": "BASE64_INVALIDO"
    }
    with patch.object(client.session, "get", return_value=resp_corrupt_b64):
        r2 = client.consultar_dps("DPS352390920000000000019100001000000000000002")
        assert "nfseXml" not in r2["data"]
        assert "eventoXml" not in r2["data"]

    # 3. cancelar_nfse (com eventoXmlGZipB64 válido)
    resp_cancel = MagicMock(status_code=201, ok=True)
    resp_cancel.json.return_value = {
        "eventoXmlGZipB64": _make_gzip_b64("<evento><e101101/></evento>")
    }
    with patch.object(client.session, "post", return_value=resp_cancel):
        r3 = client.cancelar_nfse("35239090000000000191000000000000012611000000000001", "<pedRegEvento/>")
        assert r3["success"] is True
        assert "<e101101/>" in r3["data"]["eventoXml"]

    client.close()


def test_test_connection_success_forbidden_and_exception(cert_manager_instance):
    """
    Verifica os três resultados possíveis de `test_connection()`:
      1. Handshake mTLS aceito (ex: HTTP 405 ou 200) -> success=True
      2. Certificado recusado (HTTP 403 Forbidden) -> success=False
      3. Exceção de socket/rede -> success=False, status_code=0
    """
    client = ADNClient(cert_manager_instance, ambiente="HOMOLOGACAO")

    with patch.object(client.session, "get", return_value=MagicMock(status_code=405)):
        res_ok = client.test_connection()
        assert res_ok["success"] is True

    with patch.object(client.session, "get", return_value=MagicMock(status_code=403)):
        res_403 = client.test_connection()
        assert res_403["success"] is False
        assert "403 Forbidden" in res_403["message"]

    with patch.object(client.session, "get", side_effect=RuntimeError("Falha TLS")):
        res_err = client.test_connection()
        assert res_err["success"] is False
        assert res_err["status_code"] == 0
        assert "Falha TLS" in res_err["error"]

    client.close()

