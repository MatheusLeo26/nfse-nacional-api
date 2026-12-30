"""
===============================================================================
Módulo de Gerenciamento de Certificados Digitais ICP-Brasil (Padrão A1)
===============================================================================
Este módulo é responsável por carregar, desencriptar e extrair as credenciais
criptográficas de arquivos PKCS#12 (.pfx / .p12), fornecendo:
  1. Arquivos PEM temporários contendo a cadeia completa de certificação e a
     chave privada para autenticação mútua TLS (mTLS) na API da SEFIN Nacional.
  2. Objetos nativos (chave RSA e certificados X.509) para assinatura digital
     XMLDSIG (Enveloped + C14N 1.0) dos documentos fiscais (DPS e Eventos).
===============================================================================
"""

import os
import tempfile
from pathlib import Path
from cryptography.hazmat.primitives.serialization import (
    pkcs12,
    Encoding,
    PrivateFormat,
    NoEncryption
)


class CertificateManager:
    """
    Gerenciador seguro de Certificado Digital A1 (.pfx / .p12).
    Mantém o ciclo de vida dos arquivos temporários exigidos pela biblioteca
    `requests` durante o túnel mTLS e garante sua remoção segura ao final.
    """

    def __init__(self, pfx_path: str, password: str):
        """
        Inicializa o gerenciador e carrega imediatamente o arquivo PFX.

        Args:
            pfx_path (str): Caminho para o arquivo de certificado digital (.pfx ou .p12).
            password (str): Senha de proteção do certificado digital A1.
        """
        # Converte o caminho recebido para objeto Path para manipulação multiplataforma
        self.pfx_path = Path(pfx_path)
        self.password = password

        # Atributos internos que armazenarão a chave privada e os certificados X.509
        self.private_key = None
        self.certificate = None
        self.additional_certs = None

        # Referências para os arquivos temporários PEM gerados para o mTLS
        self._temp_cert_file = None
        self._temp_key_file = None

        # Executa a leitura e validação do certificado no momento da instanciação
        self._load_pfx()

    def _load_pfx(self):
        """
        Lê os bytes do arquivo .pfx em disco e desencripta a chave privada,
        o certificado principal do contribuinte e a cadeia de autoridades (AC).
        """
        # Verifica se o arquivo físico do certificado existe no caminho configurado
        if not self.pfx_path.exists():
            raise FileNotFoundError(
                f"Certificado não encontrado em: '{self.pfx_path}'. "
                "Por favor, coloque o seu arquivo .pfx na pasta 'certs/' e atualize o arquivo .env."
            )

        # Lê o conteúdo binário do arquivo PKCS#12
        with open(self.pfx_path, "rb") as f:
            pfx_data = f.read()

        # Codifica a senha em bytes UTF-8 (ou None caso o certificado não possua senha)
        password_bytes = self.password.encode("utf-8") if self.password else None

        try:
            # Desempacota a chave privada, o certificado titular e a cadeia ICP-Brasil
            self.private_key, self.certificate, self.additional_certs = (
                pkcs12.load_key_and_certificates(pfx_data, password_bytes)
            )
        except Exception as e:
            raise ValueError(f"Falha ao abrir arquivo PFX (verifique se a senha está correta): {e}")

        # Garante que tanto a chave privada quanto o certificado público foram extraídos
        if not self.private_key or not self.certificate:
            raise ValueError("Não foi possível extrair a chave privada ou certificado do arquivo PFX.")

    def get_mtls_credentials(self):
        """
        Gera arquivos temporários no formato PEM (certificado + cadeia e chave privada)
        para utilização no atributo `session.cert` da biblioteca `requests` (mTLS).

        Returns:
            tuple[str, str]: Caminhos absolutos de `(cert_pem_path, key_pem_path)`.
        """
        # Se os arquivos temporários já foram criados nesta sessão, reutiliza os mesmos
        if self._temp_cert_file and self._temp_key_file:
            return (self._temp_cert_file.name, self._temp_key_file.name)

        # Serializa o certificado principal do titular em formato PEM (Base64 ASCII)
        cert_pem = self.certificate.public_bytes(Encoding.PEM)

        # Anexa os certificados intermediários/raiz da cadeia ICP-Brasil, se presentes
        if self.additional_certs:
            for ca_cert in self.additional_certs:
                cert_pem += ca_cert.public_bytes(Encoding.PEM)

        # Cria o arquivo temporário para o certificado público e descarrega o buffer em disco
        self._temp_cert_file = tempfile.NamedTemporaryFile(delete=False, suffix=".pem")
        self._temp_cert_file.write(cert_pem)
        self._temp_cert_file.flush()

        # Serializa a chave privada no formato PKCS#8 PEM sem senha para leitura pelo OpenSSL
        key_pem = self.private_key.private_bytes(
            encoding=Encoding.PEM,
            format=PrivateFormat.PKCS8,
            encryption_algorithm=NoEncryption()
        )

        # Cria o arquivo temporário para a chave privada e descarrega o buffer em disco
        self._temp_key_file = tempfile.NamedTemporaryFile(delete=False, suffix=".key")
        self._temp_key_file.write(key_pem)
        self._temp_key_file.flush()

        return (self._temp_cert_file.name, self._temp_key_file.name)

    def get_signing_credentials(self):
        """
        Retorna as credenciais em memória para assinatura digital XMLDSIG na classe DPSBuilder.

        Returns:
            tuple: `(private_key, certificate, additional_certs)`
        """
        return (self.private_key, self.certificate, self.additional_certs)

    def cleanup(self):
        """
        Fecha e remove fisicamente do disco todos os arquivos temporários PEM (.pem e .key)
        para evitar exposição residual da chave privada após o término da comunicação.
        """
        for temp_f in [self._temp_cert_file, self._temp_key_file]:
            if temp_f:
                try:
                    # Fecha o descritor de arquivo antes de remover no Windows
                    temp_f.close()
                    if os.path.exists(temp_f.name):
                        os.remove(temp_f.name)
                except Exception:
                    pass
        # Reseta os ponteiros internos para garantir estado limpo
        self._temp_cert_file = None
        self._temp_key_file = None
