"""
===============================================================================
Cliente HTTP mTLS para o Ambiente de Dados Nacional (ADN / SEFIN Nacional)
===============================================================================
Este módulo implementa a camada de transporte seguro (HTTPS com Mutual TLS)
para comunicação direta com os webservices REST da Receita Federal / SEFIN:
  - Emissão de NFS-e a partir de DPS assinada (`POST /nfse`)
  - Consulta de NFS-e pela chave de acesso de 50 dígitos (`GET /nfse/{chave}`)
  - Consulta de DPS pelo identificador de 45 caracteres (`GET /dps/{id}`)
  - Registro de Eventos como Cancelamento e101101 (`POST /nfse/{chave}/eventos`)
===============================================================================
"""

import requests
import gzip
import base64
import time
from typing import Dict, Any
from core.cert_manager import CertificateManager


class ADNClient:
    """
    Cliente HTTP para comunicação com a API do Ambiente de Dados Nacional (ADN)
    da NFS-e Nacional / SEFIN utilizando mTLS com Certificado Digital A1.
    """

    # Endpoints oficiais da SEFIN Nacional para Homologação (Produção Restrita) e Produção
    BASE_URLS = {
        "HOMOLOGACAO": "https://sefin.producaorestrita.nfse.gov.br/SefinNacional",
        "PRODUCAO": "https://sefin.nfse.gov.br/SefinNacional"
    }

    def __init__(self, cert_manager: CertificateManager, ambiente: str = "HOMOLOGACAO"):
        """
        Inicializa a sessão HTTP persistente configurada com o par de chaves mTLS.

        Args:
            cert_manager (CertificateManager): Instância com o certificado A1 carregado.
            ambiente (str): 'HOMOLOGACAO' ou 'PRODUCAO'.
        """
        self.cert_manager = cert_manager
        self.ambiente = ambiente.upper()
        self.base_url = self.BASE_URLS.get(self.ambiente, self.BASE_URLS["HOMOLOGACAO"])

        # Cria sessão HTTP reutilizável (keep-alive) para acelerar emissões em lote
        self.session = requests.Session()

        # Anexa os caminhos temporários PEM (certificado + chave privada) na sessão
        cert_pem, key_pem = self.cert_manager.get_mtls_credentials()
        self.session.cert = (cert_pem, key_pem)

        # Define cabeçalhos padrão exigidos pelos endpoints REST JSON da SEFIN
        self.session.headers.update({
            "Content-Type": "application/json",
            "Accept": "application/json"
        })

    def emitir_dps(self, dps_xml_assinado: str) -> Dict[str, Any]:
        """
        Transmite a DPS assinada para emissão síncrona da NFS-e.
        O padrão da SEFIN Nacional exige o XML da DPS compactado em GZip e codificado
        em Base64 dentro do atributo JSON 'dpsXmlGZipB64'.

        Args:
            dps_xml_assinado (str): String XML da DPS assinada com XMLDSIG (UTF-8).

        Returns:
            dict: Dicionário padronizado contendo `status_code`, `success` e `data`.
        """
        url = f"{self.base_url}/nfse"

        # 1. Converte o XML assinado para bytes UTF-8 e compacta via GZip
        xml_bytes = dps_xml_assinado.encode('utf-8')
        gzip_bytes = gzip.compress(xml_bytes)

        # 2. Codifica os bytes GZip em Base64 ASCII para envio no payload JSON
        b64_payload = base64.b64encode(gzip_bytes).decode('ascii')
        payload = {"dpsXmlGZipB64": b64_payload}

        # 3. Executa o envio com política de retentativa automática (backoff) para erros 5xx/rede
        last_exception = None
        for attempt in range(1, 5):
            try:
                response = self.session.post(url, json=payload, timeout=35)
                # Caso o servidor governamental apresente instabilidade momentânea (500..504), aguarda e tenta novamente
                if response.status_code in (500, 502, 503, 504) and attempt < 4:
                    time.sleep(attempt * 2)
                    continue
                return self._handle_response(response)
            except requests.RequestException as e:
                last_exception = e
                if attempt < 4:
                    time.sleep(attempt * 2)
                    continue

        # Caso todas as 4 tentativas falhem por timeout/rede, retorna estrutura de erro controlada
        return {
            "status_code": 503,
            "success": False,
            "data": {
                "erros": [{
                    "Codigo": "TIMEOUT",
                    "Descricao": f"Falha de comunicação após 4 tentativas: {last_exception}"
                }]
            }
        }

    def consultar_nfse(self, chave_acesso: str) -> Dict[str, Any]:
        """
        Consulta uma NFS-e autorizada pela sua Chave de Acesso de 50 dígitos.

        Args:
            chave_acesso (str): Chave de acesso numérica de 50 posições da NFS-e.
        """
        url = f"{self.base_url}/nfse/{chave_acesso}"
        response = self.session.get(url, timeout=30)
        return self._handle_response(response)

    def consultar_dps(self, id_dps: str) -> Dict[str, Any]:
        """
        Consulta o status de processamento de uma DPS pelo seu ID de 45 caracteres.

        Args:
            id_dps (str): Identificador da DPS (ex: 'DPS3523909...').
        """
        url = f"{self.base_url}/dps/{id_dps}"
        response = self.session.get(url, timeout=30)
        return self._handle_response(response)

    def cancelar_nfse(self, chave_acesso: str, pedido_evento_xml_assinado: str) -> Dict[str, Any]:
        """
        Registra o evento e101101 (Cancelamento de NFS-e) para a chave de acesso informada.
        Envia o XML assinado de <pedRegEvento> compactado em GZip + Base64 no campo
        'pedidoRegistroEventoXmlGZipB64'.

        Args:
            chave_acesso (str): Chave de acesso de 50 dígitos da NFS-e a ser cancelada.
            pedido_evento_xml_assinado (str): XML assinado do evento `<pedRegEvento>`.
        """
        url = f"{self.base_url}/nfse/{chave_acesso}/eventos"

        # Compacta o XML assinado do evento em GZip e converte para Base64
        xml_bytes = pedido_evento_xml_assinado.encode('utf-8')
        gzip_bytes = gzip.compress(xml_bytes)
        b64_payload = base64.b64encode(gzip_bytes).decode('ascii')

        payload = {"pedidoRegistroEventoXmlGZipB64": b64_payload}
        response = self.session.post(url, json=payload, timeout=35)
        return self._handle_response(response)

    def test_connection(self) -> Dict[str, Any]:
        """
        Testa o canal mTLS e a acessibilidade aos servidores da SEFIN Nacional.
        Dispara uma requisição GET ao endpoint `/nfse` e verifica se o certificado
        ICP-Brasil é aceito no handshake TLS (qualquer status diferente de 403 Forbidden).
        """
        url = f"{self.base_url}/nfse"
        try:
            response = self.session.get(url, timeout=15)
            mtls_ok = response.status_code != 403
            return {
                "success": mtls_ok,
                "status_code": response.status_code,
                "ambiente": self.ambiente,
                "endpoint": self.base_url,
                "message": (
                    "Handshake mTLS aceito com sucesso pela SEFIN!"
                    if mtls_ok else "Falha de autenticação mTLS (403 Forbidden)."
                )
            }
        except Exception as e:
            return {
                "success": False,
                "status_code": 0,
                "ambiente": self.ambiente,
                "endpoint": self.base_url,
                "error": str(e),
                "message": f"Erro de conexão com o servidor SEFIN: {e}"
            }

    def _handle_response(self, response: requests.Response) -> Dict[str, Any]:
        """
        Processa a resposta HTTP da SEFIN, decodificando o JSON e descompactando
        automaticamente o XML da NFS-e (`nfseXmlGZipB64`) ou do Evento (`eventoXmlGZipB64`)
        quando presentes no retorno.
        """
        try:
            data = response.json()
        except Exception:
            data = {"raw_text": response.text}

        # Se a resposta contiver o XML compactado da NFS-e autorizada, descompacta para texto UTF-8
        if isinstance(data, dict) and "nfseXmlGZipB64" in data:
            try:
                compressed = base64.b64decode(data["nfseXmlGZipB64"])
                decompressed_xml = gzip.decompress(compressed).decode('utf-8')
                data["nfseXml"] = decompressed_xml
            except Exception:
                pass

        # Se a resposta contiver o XML compactado de um Evento registrado, descompacta para texto UTF-8
        if isinstance(data, dict) and "eventoXmlGZipB64" in data:
            try:
                compressed = base64.b64decode(data["eventoXmlGZipB64"])
                decompressed_xml = gzip.decompress(compressed).decode('utf-8')
                data["eventoXml"] = decompressed_xml
            except Exception:
                pass

        return {
            "status_code": response.status_code,
            "success": response.ok,
            "data": data
        }

    def close(self):
        """Fecha a sessão HTTP e aciona a limpeza segura dos arquivos temporários PEM."""
        self.session.close()
        self.cert_manager.cleanup()
