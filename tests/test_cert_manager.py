"""
===============================================================================
Testes Unitários do Módulo `core/cert_manager.py`
===============================================================================
Valida todos os fluxos de carregamento, extração e limpeza de Certificados A1
utilizando as fixtures reutilizáveis definidas em `tests/fixtures/shared_fixtures.py`.
===============================================================================
"""

import os
import pytest
from unittest.mock import patch
from core.cert_manager import CertificateManager


def test_load_pfx_success_and_signing_credentials(cert_manager_instance):
    """
    Verifica se o CertificateManager carrega corretamente o arquivo .pfx da fixture
    e retorna a chave privada, o certificado titular e a cadeia certificadora.
    """
    # Obtém a tupla de credenciais para assinatura digital
    priv_key, cert, add_certs = cert_manager_instance.get_signing_credentials()

    # Confirma que todos os objetos criptográficos foram extraídos com sucesso
    assert priv_key is not None
    assert cert is not None
    assert add_certs is not None and len(add_certs) == 1


def test_get_mtls_credentials_creates_and_reuses_temp_files(cert_manager_instance):
    """
    Garante que `get_mtls_credentials()` cria os arquivos temporários `.pem` e `.key`
    em disco contendo a cadeia completa e os reutiliza em chamadas subsequentes.
    """
    # Primeira chamada: cria os arquivos físicos temporários
    cert_path_1, key_path_1 = cert_manager_instance.get_mtls_credentials()
    assert os.path.exists(cert_path_1)
    assert os.path.exists(key_path_1)

    # Verifica se o arquivo PEM contém os dois blocos CERTIFICATE (titular + AC)
    with open(cert_path_1, "r", encoding="utf-8") as f:
        pem_content = f.read()
    assert pem_content.count("-----BEGIN CERTIFICATE-----") == 2

    # Segunda chamada: deve retornar exatamente os mesmos arquivos em cache
    cert_path_2, key_path_2 = cert_manager_instance.get_mtls_credentials()
    assert cert_path_1 == cert_path_2
    assert key_path_1 == key_path_2

    # Executa cleanup e verifica remoção física imediata do disco
    cert_manager_instance.cleanup()
    assert not os.path.exists(cert_path_1)
    assert not os.path.exists(key_path_1)


def test_mtls_without_additional_certs(temp_pfx_no_chain_file):
    """
    Testa a geração do arquivo PEM quando o certificado .pfx não possui cadeia
    intermediária (`additional_certs` vazio/None).
    """
    pfx_path, password = temp_pfx_no_chain_file
    mgr = CertificateManager(pfx_path, password)
    cert_pem_path, key_pem_path = mgr.get_mtls_credentials()

    with open(cert_pem_path, "r", encoding="utf-8") as f:
        content = f.read()
    assert content.count("-----BEGIN CERTIFICATE-----") == 1

    mgr.cleanup()


def test_load_pfx_file_not_found(tmp_path):
    """
    Verifica se `FileNotFoundError` é lançado com mensagem clara quando o
    caminho configurado para o arquivo `.pfx` não existe.
    """
    caminho_inexistente = tmp_path / "nao_existe.pfx"
    with pytest.raises(FileNotFoundError, match="Certificado não encontrado"):
        CertificateManager(str(caminho_inexistente), "qualquer_senha")


def test_load_pfx_wrong_password(temp_pfx_file):
    """
    Verifica se `ValueError` é lançado quando a senha do arquivo `.pfx` está incorreta.
    """
    pfx_path, _ = temp_pfx_file
    with pytest.raises(ValueError, match="Falha ao abrir arquivo PFX"):
        CertificateManager(pfx_path, "senha_incorreta_999")


def test_load_pfx_missing_key_or_cert(temp_pfx_file):
    """
    Testa a validação defensiva caso o pacote PKCS#12 não contenha chave privada
    ou certificado principal (retornando `(None, None, None)`).
    """
    pfx_path, password = temp_pfx_file
    with patch("core.cert_manager.pkcs12.load_key_and_certificates", return_value=(None, None, None)):
        with pytest.raises(ValueError, match="Não foi possível extrair a chave privada"):
            CertificateManager(pfx_path, password)


def test_cleanup_handles_os_error_gracefully(cert_manager_instance):
    """
    Garante que `cleanup()` não propaga exceções caso `os.remove` falhe por
    bloqueio de sistema operacional.
    """
    cert_manager_instance.get_mtls_credentials()
    with patch("os.remove", side_effect=OSError("Permissão negada simulada")):
        cert_manager_instance.cleanup()

    assert cert_manager_instance._temp_cert_file is None
    assert cert_manager_instance._temp_key_file is None

