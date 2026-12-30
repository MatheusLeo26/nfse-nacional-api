"""
===============================================================================
Fixtures Centralizadas e Reutilizáveis da Suíte de Testes (`shared_fixtures.py`)
===============================================================================
Este módulo concentra todas as fixtures compartilhadas entre os testes unitários
do projeto (`core/`, `data/`, `app.py` e `main.py`), promovendo reutilização de
código e evitando duplicação na criação de:
  - Chaves RSA de 2048 bits e Certificados X.509 ICP-Brasil simulados em memória.
  - Arquivos físicos temporários `.pfx` (com e sem cadeia certificadora).
  - Instâncias pré-configuradas de `CertificateManager` e `DPSBuilder`.
  - Planilhas Excel (`.xlsx`) e arquivos de checkpoint (`progresso.json`).
  - Cliente de testes do servidor Flask (`app.py`) com token CSRF válido.
===============================================================================
"""

import datetime
import json
import pytest
import pandas as pd
from cryptography import x509
from cryptography.x509.oid import NameOID
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.serialization import pkcs12, BestAvailableEncryption

import app as flask_app_module
from core.cert_manager import CertificateManager
from core.dps_builder import DPSBuilder


# -----------------------------------------------------------------------------
# 1. Fixtures Criptográficas (Chaves RSA, Certificados X.509 e Arquivos .PFX)
# -----------------------------------------------------------------------------

@pytest.fixture(scope="session")
def rsa_key_and_cert():
    """
    Gera uma única vez por sessão de testes um par de chaves RSA (2048 bits),
    um certificado X.509 titular e um certificado intermediário (AC) para
    simular fielmente um Certificado Digital A1 ICP-Brasil em memória.
    """
    # Gera a chave privada RSA de 2048 bits para assinatura XMLDSIG e mTLS
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)

    # Define o titular (Subject) e emissor (Issuer) do certificado de testes
    subject = issuer = x509.Name([
        x509.NameAttribute(NameOID.COUNTRY_NAME, "BR"),
        x509.NameAttribute(NameOID.STATE_OR_PROVINCE_NAME, "SP"),
        x509.NameAttribute(NameOID.LOCALITY_NAME, "ITU"),
        x509.NameAttribute(NameOID.ORGANIZATION_NAME, "ICP-Brasil"),
        x509.NameAttribute(NameOID.COMMON_NAME, "EMPRESA PRESTADORA MODELO LTDA:00000000000191"),
    ])

    now = datetime.datetime.now(datetime.timezone.utc)

    # Constrói e assina o certificado principal do contribuinte
    certificate = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(issuer)
        .public_key(private_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(days=1))
        .not_valid_after(now + datetime.timedelta(days=365))
        .sign(private_key, hashes.SHA256())
    )

    # Constrói um certificado de Autoridade Certificadora (AC) para testar a cadeia completa
    ca_name = x509.Name([
        x509.NameAttribute(NameOID.COUNTRY_NAME, "BR"),
        x509.NameAttribute(NameOID.ORGANIZATION_NAME, "ICP-Brasil"),
        x509.NameAttribute(NameOID.COMMON_NAME, "AC SAFEWEB RFB v5"),
    ])
    ca_cert = (
        x509.CertificateBuilder()
        .subject_name(ca_name)
        .issuer_name(ca_name)
        .public_key(private_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(days=1))
        .not_valid_after(now + datetime.timedelta(days=365))
        .sign(private_key, hashes.SHA256())
    )

    return {
        "private_key": private_key,
        "certificate": certificate,
        "additional_certs": [ca_cert],
        "password": "senha_teste_123"
    }


@pytest.fixture
def temp_pfx_file(tmp_path, rsa_key_and_cert):
    """
    Cria um arquivo `.pfx` temporário em disco contendo a chave privada,
    o certificado principal e a cadeia intermediária (`additional_certs`).
    """
    pfx_bytes = pkcs12.serialize_key_and_certificates(
        name=b"PRESTADORA_MODELO_TEST",
        key=rsa_key_and_cert["private_key"],
        cert=rsa_key_and_cert["certificate"],
        cas=rsa_key_and_cert["additional_certs"],
        encryption_algorithm=BestAvailableEncryption(rsa_key_and_cert["password"].encode("utf-8"))
    )
    pfx_path = tmp_path / "certificado_teste.pfx"
    pfx_path.write_bytes(pfx_bytes)
    return str(pfx_path), rsa_key_and_cert["password"]


@pytest.fixture
def temp_pfx_no_chain_file(tmp_path, rsa_key_and_cert):
    """
    Cria um arquivo `.pfx` temporário sem certificados adicionais (`cas=None`),
    útil para exercitar o ramo em que `additional_certs` é vazio.
    """
    pfx_bytes = pkcs12.serialize_key_and_certificates(
        name=b"NO_CHAIN_TEST",
        key=rsa_key_and_cert["private_key"],
        cert=rsa_key_and_cert["certificate"],
        cas=None,
        encryption_algorithm=BestAvailableEncryption(rsa_key_and_cert["password"].encode("utf-8"))
    )
    pfx_path = tmp_path / "certificado_sem_cadeia.pfx"
    pfx_path.write_bytes(pfx_bytes)
    return str(pfx_path), rsa_key_and_cert["password"]


@pytest.fixture
def cert_manager_instance(temp_pfx_file):
    """
    Fornece uma instância pronta de `CertificateManager` e garante a limpeza
    dos arquivos PEM temporários ao final do teste (teardown).
    """
    pfx_path, password = temp_pfx_file
    mgr = CertificateManager(pfx_path, password)
    yield mgr
    mgr.cleanup()


# -----------------------------------------------------------------------------
# 2. Fixtures de Configuração Fiscal e Construtor XML (`DPSBuilder`)
# -----------------------------------------------------------------------------

@pytest.fixture
def prestador_config_fixture():
    """
    Retorna o dicionário padrão de configuração tributária do escritório
    em Itu/SP com todos os parâmetros do Simples Nacional e Reforma Tributária.
    """
    return {
        "cnpj": "00.000.000/0001-91",
        "inscricao_municipal": "",
        "cod_ibge": "3523909",
        "regime_tributario": "1",
        "cod_tributacao_nacional": "17.19.01",
        "cod_tributacao_municipal": "001",
        "cod_nbs": "1.1302.21.00",
        "cst_ibscbs": "200",
        "class_trib_ibscbs": "20052",
        "ind_op_ibscbs": "100301",
        "tributacao_iss": "1"
    }


@pytest.fixture
def dps_builder_producao(prestador_config_fixture):
    """Instância reutilizável do `DPSBuilder` configurada para o ambiente de PRODUCAO."""
    return DPSBuilder(prestador_config_fixture, ambiente="PRODUCAO")


@pytest.fixture
def dps_builder_homologacao(prestador_config_fixture):
    """Instância reutilizável do `DPSBuilder` configurada para o ambiente de HOMOLOGACAO."""
    return DPSBuilder(prestador_config_fixture, ambiente="HOMOLOGACAO")


# -----------------------------------------------------------------------------
# 3. Fixtures de Planilhas e Dados de Clientes (`ExcelParser` / `create_excel`)
# -----------------------------------------------------------------------------

@pytest.fixture
def sample_clients_fixture():
    """
    Lista de clientes de exemplo (PJ padrão, Condomínio especial e PF com CPF)
    para reuso nos testes de geração de XML, parser e execução de lote.
    """
    return [
        {
            "cnpj": "11222333000181",
            "nome": "CLIENTE EXEMPLO ALFA LTDA",
            "valor": 630.00,
            "descricao": "Serviços de Contabilidade e Departamento Pessoal: R$ 420,00 | Parcela anual 1/2: R$ 210,00"
        },
        {
            "cnpj": "22333444000195",
            "nome": "CONDOMINIO EXEMPLO BETA",
            "valor": 4500.00,
            "descricao": "Serviços de Contabilidade e Departamento Pessoal: R$ 2.700,00 | Taxa Adicional: R$ 300,00 | Parcela anual 1/2: R$ 1.500,00"
        },
        {
            "cnpj": "12345678901",
            "nome": "CLIENTE PESSOA FISICA TESTE",
            "valor": 300.00,
            "descricao": "Serviços de Contabilidade: R$ 300,00"
        }
    ]


@pytest.fixture
def temp_excel_file(tmp_path):
    """
    Gera uma planilha Excel (`.xlsx`) temporária contendo cenários variados de
    sanitização: CNPJ sem zero à esquerda, CPF, valores em string com 'R$',
    pontos de milhar, vírgula decimal, valor inválido e linha em branco.
    """
    excel_path = tmp_path / "clientes_teste.xlsx"
    rows = [
        # 1. CNPJ com 13 dígitos (perdeu o zero inicial no Excel) e valor float nativo
        ["1112223330001", "EMPRESA EXEMPLO GAMA LTDA", 750.00, "Serviços de Contabilidade"],
        # 2. CNPJ completo com máscara e valor formatado em moeda brasileira ('R$ 1.500,50')
        ["11.222.333/0001-81", "CLIENTE EXEMPLO ALFA LTDA", "R$ 1.500,50", "Descrição Customizada"],
        # 3. CPF com 10 dígitos (perdeu zero inicial) e valor string simples com vírgula ('420,75')
        ["1234567890", "CONTRIBUINTE CPF TESTE", "420,75", None],
        # 4. CNPJ com valor textual inválido (deve converter para 0.0 com segurança)
        ["22333444000195", "CONDOMINIO EXEMPLO BETA", "VALOR_INVALIDO", "Desc Condomínio"],
        # 5. Linha vazia/inválida sem dígitos no CNPJ (deve ser ignorada pelo parser)
        ["---", "EMPRESA VAZIA", 100.0, "Ignorar"]
    ]
    df = pd.DataFrame(rows, columns=["CNPJ", "Nome da empresa", "VALOR", "Discriminação dos Serviços"])
    df.to_excel(excel_path, index=False)

    checkpoint_path = tmp_path / "progresso_teste.json"
    checkpoint_path.write_text(json.dumps(["01112223330001"]), encoding="utf-8")

    return str(excel_path), str(checkpoint_path)


# -----------------------------------------------------------------------------
# 4. Fixture da Aplicação Web Flask (`app.py`)
# -----------------------------------------------------------------------------

@pytest.fixture
def flask_test_client():
    """
    Configura e fornece o `test_client` do Flask juntamente com o `SESSION_TOKEN`
    de segurança, garantindo o reset completo do estado global antes e após cada teste.
    """
    flask_app_module.app.config["TESTING"] = True
    flask_app_module.automation_status.update({
        "is_running": False,
        "is_paused": False,
        "message": "Sistema pronto para emissão via API Nacional.",
        "error": None,
        "total": 0,
        "processed": 0,
        "current_client": ""
    })
    flask_app_module.active_clients = []
    flask_app_module.pause_event.set()

    with flask_app_module.app.test_client() as client:
        yield client, flask_app_module.SESSION_TOKEN

    flask_app_module.automation_status["is_running"] = False
    flask_app_module.automation_status["is_paused"] = False
    flask_app_module.active_clients = []
    flask_app_module.pause_event.set()


@pytest.fixture
def sample_nfse_xml_file(tmp_path):
    """
    Gera um arquivo XML temporário de NFS-e autorizada pela SEFIN Nacional
    (`nfse_<chave>.xml`) para testes de extração e geração de espelho DANFSe.
    """
    chave = "35239090000000000191000000000000022611000000000002"
    xml_content = f"""<?xml version="1.0" encoding="utf-8"?>
<NFSe versao="1.01" xmlns="http://www.sped.fazenda.gov.br/nfse">
  <infNFSe Id="NFS{chave}">
    <xLocEmi>Itu</xLocEmi>
    <xLocPrestacao>Itu</xLocPrestacao>
    <nNFSe>2</nNFSe>
    <cLocIncid>3523909</cLocIncid>
    <xLocIncid>Itu</xLocIncid>
    <xTribNac>Contabilidade, inclusive serviços técnicos e auxiliares.</xTribNac>
    <xTribMun>Atividades De Contabilidade</xTribMun>
    <xNBS>Serviços de contabilidade</xNBS>
    <verAplic>SefinNacional_1.6.0</verAplic>
    <cStat>100</cStat>
    <dhProc>2026-11-04T13:09:36-03:00</dhProc>
    <nDFSe>225039</nDFSe>
    <emit>
      <CNPJ>00000000000191</CNPJ>
      <xNome>EMPRESA PRESTADORA MODELO LTDA</xNome>
      <enderNac>
        <xLgr>RUA EXEMPLO</xLgr>
        <nro>100</nro>
        <xBairro>CENTRO</xBairro>
        <cMun>3523909</cMun>
        <UF>SP</UF>
        <CEP>13300000</CEP>
      </enderNac>
      <fone>1100000000</fone>
      <email>contato@modelo.example.com</email>
    </emit>
    <valores><vLiq>630.00</vLiq></valores>
    <IBSCBS>
      <valores>
        <vBC>630.00</vBC>
        <uf><pAliqEfetUF>0.07</pAliqEfetUF></uf>
        <mun><pAliqEfetMun>0.00</pAliqEfetMun></mun>
        <fed><pAliqEfetCBS>0.63</pAliqEfetCBS></fed>
      </valores>
      <totCIBS>
        <gIBS>
          <vIBSTot>0.44</vIBSTot>
          <gIBSUFTot><vIBSUF>0.44</vIBSUF></gIBSUFTot>
          <gIBSMunTot><vIBSMun>0.00</vIBSMun></gIBSMunTot>
        </gIBS>
        <gCBS><vCBS>3.97</vCBS></gCBS>
      </totCIBS>
    </IBSCBS>
    <DPS xmlns="http://www.sped.fazenda.gov.br/nfse" versao="1.01">
      <infDPS Id="DPS352390920000000000019100001000000000000002">
        <dhEmi>2026-11-04T13:08:48-03:00</dhEmi>
        <serie>1</serie>
        <nDPS>2</nDPS>
        <dCompet>2026-11-04</dCompet>
        <toma>
          <CNPJ>11222333000181</CNPJ>
          <xNome>CLIENTE EXEMPLO ALFA LTDA</xNome>
          <end>
            <endNac><cMun>3523909</cMun><CEP>13300000</CEP></endNac>
            <xLgr>AVENIDA MODELO</xLgr>
            <nro>200</nro>
            <xCpl>SALA 1</xCpl>
            <xBairro>CENTRO</xBairro>
          </end>
        </toma>
        <serv>
          <cServ>
            <cTribNac>171901</cTribNac>
            <cTribMun>001</cTribMun>
            <xDescServ>Serviços de Contabilidade: R$ 420,00 | Parcela anual 1/2: R$ 210,00</xDescServ>
            <cNBS>113022100</cNBS>
          </cServ>
        </serv>
        <valores>
          <vServPrest><vServ>630.00</vServ></vServPrest>
          <trib><totTrib><pTotTribSN>2.35</pTotTribSN></totTrib></trib>
        </valores>
        <IBSCBS>
          <cIndOp>100301</cIndOp>
          <valores><trib><gIBSCBS><CST>200</CST><cClassTrib>200052</cClassTrib></gIBSCBS></trib></valores>
        </IBSCBS>
      </infDPS>
    </DPS>
  </infNFSe>
</NFSe>"""
    notas_dir = tmp_path / "notas"
    notas_dir.mkdir(parents=True, exist_ok=True)
    xml_file = notas_dir / f"nfse_{chave}.xml"
    xml_file.write_text(xml_content, encoding="utf-8")
    return chave, notas_dir, xml_file

