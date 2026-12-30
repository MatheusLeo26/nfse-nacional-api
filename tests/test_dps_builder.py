"""
===============================================================================
Testes Unitários do Módulo `core/dps_builder.py`
===============================================================================
Valida a construção do XML da DPS (v1.01), regras do Simples Nacional, MEI e
Regime Normal, subitem municipal, NBS, Reforma Tributária (IBS/CBS), endereço
do tomador, evento de cancelamento (`e101101`) e assinatura digital XMLDSIG.
===============================================================================
"""

import pytest
from unittest.mock import patch
from lxml import etree
from core.dps_builder import DPSBuilder


def test_build_xml_producao_completo_e_assinatura(
    dps_builder_producao,
    sample_clients_fixture,
    cert_manager_instance
):
    """
    Valida a geração completa do XML da DPS em Produção (tpAmb=1) com NBS,
    IBSCBS (CST 200, cClassTrib 200052, cIndOp 100301) e assinatura XMLDSIG.
    """
    cliente = sample_clients_fixture[0]  # CLIENTE EXEMPLO ALFA LTDA
    xml_el = dps_builder_producao.build_xml(
        tomador_documento=cliente["cnpj"],
        tomador_nome=cliente["nome"],
        valor=cliente["valor"],
        discriminacao=cliente["descricao"],
        numero_dps=2,
        serie_dps="1",
        aliquota_iss=2.35
    )

    ns = {"n": DPSBuilder.NAMESPACE}
    inf_dps = xml_el.find("n:infDPS", namespaces=ns)

    # Verifica ID oficial de 45 caracteres e versão 1.01 no elemento raiz
    assert xml_el.get("versao") == "1.01"
    assert len(inf_dps.get("Id")) == 45
    assert inf_dps.get("Id") == "DPS352390920000000000019100001000000000000002"

    # Verifica tags fiscais do serviço e Reforma Tributária (IBS/CBS)
    assert inf_dps.find("n:serv/n:cServ/n:cTribNac", namespaces=ns).text == "171901"
    assert inf_dps.find("n:serv/n:cServ/n:cTribMun", namespaces=ns).text == "001"
    assert inf_dps.find("n:serv/n:cServ/n:cNBS", namespaces=ns).text == "113022100"
    assert inf_dps.find("n:valores/n:trib/n:totTrib/n:pTotTribSN", namespaces=ns).text == "2.35"
    assert inf_dps.find("n:IBSCBS/n:cIndOp", namespaces=ns).text == "100301"
    assert inf_dps.find("n:IBSCBS/n:valores/n:trib/n:gIBSCBS/n:CST", namespaces=ns).text == "200"
    assert inf_dps.find("n:IBSCBS/n:valores/n:trib/n:gIBSCBS/n:cClassTrib", namespaces=ns).text == "200052"

    # Assina o XML com as credenciais da fixture e verifica declaração UTF-8 e Signature sem prefixo ds:
    priv_key, cert, add_certs = cert_manager_instance.get_signing_credentials()
    signed_str = dps_builder_producao.sign_xml(xml_el, priv_key, cert, add_certs)

    assert signed_str.startswith("<?xml version='1.0' encoding='UTF-8'?>")
    assert '<Signature xmlns="http://www.w3.org/2000/09/xmldsig#">' in signed_str
    assert "ds:Signature" not in signed_str


def test_build_xml_homologacao_cpf_e_regimes_tributarios(
    prestador_config_fixture,
    sample_clients_fixture
):
    """
    Testa a geração da DPS em Homologação (tpAmb=2 com finNFSe na raiz de infDPS),
    tomador Pessoa Física (CPF), Inscrição Municipal preenchida e regimes MEI / Normal.
    """
    # 1. Configura prestador como Regime Normal (regime_tributario = '3' -> opSimpNac = '1') e com IM
    cfg_normal = dict(prestador_config_fixture)
    cfg_normal["regime_tributario"] = "3"
    cfg_normal["inscricao_municipal"] = "987654"
    builder_homol = DPSBuilder(cfg_normal, ambiente="HOMOLOGACAO")

    cliente_pf = sample_clients_fixture[2]  # CPF de 11 dígitos
    xml_el = builder_homol.build_xml(
        tomador_documento=cliente_pf["cnpj"],
        tomador_nome=cliente_pf["nome"],
        valor=cliente_pf["valor"],
        discriminacao=cliente_pf["descricao"],
        numero_dps=10,
        serie_dps="1",
        aliquota_iss=2.00
    )

    ns = {"n": DPSBuilder.NAMESPACE}
    inf_dps = xml_el.find("n:infDPS", namespaces=ns)

    # Verifica finNFSe na raiz de infDPS (Homologação), IM do prestador, CPF do tomador e pAliq/indTotTrib
    assert inf_dps.find("n:tpAmb", namespaces=ns).text == "2"
    assert inf_dps.find("n:finNFSe", namespaces=ns).text == "0"
    assert inf_dps.find("n:prest/n:IM", namespaces=ns).text == "987654"
    assert inf_dps.find("n:toma/n:CPF", namespaces=ns).text == "12345678901"
    assert inf_dps.find("n:valores/n:trib/n:tribMun/n:pAliq", namespaces=ns).text == "2.00"
    assert inf_dps.find("n:valores/n:trib/n:totTrib/n:indTotTrib", namespaces=ns).text == "0"

    # 2. Testa mapeamento de MEI (regime_tributario = '2' -> opSimpNac = '2') e código customizado ('4')
    cfg_mei = dict(prestador_config_fixture, regime_tributario="2")
    assert DPSBuilder(cfg_mei).op_simp_nac == "2"

    cfg_custom = dict(prestador_config_fixture, regime_tributario="4")
    assert DPSBuilder(cfg_custom).op_simp_nac == "4"


def test_build_evento_cancelamento_e_assinatura(dps_builder_producao, cert_manager_instance):
    """
    Valida a construção e assinatura digital do XML `<pedRegEvento>` para o
    evento `e101101` (Cancelamento de NFS-e).
    """
    chave = "35239090000000000191000000000000012611000000000001"
    evento_el = dps_builder_producao.build_evento_cancelamento(
        chave_acesso=chave,
        cod_motivo="1",
        justificativa="Cancelamento por ajuste na descricao"
    )

    ns = {"n": DPSBuilder.NAMESPACE}
    inf_ped = evento_el.find("n:infPedReg", namespaces=ns)
    assert inf_ped.get("Id") == f"PRE{chave}101101"
    assert inf_ped.find("n:chNFSe", namespaces=ns).text == chave
    assert inf_ped.find("n:e101101/n:cMotivo", namespaces=ns).text == "1"

    # Assina o evento sem certificados adicionais para cobrir o ramo additional_certs=None
    priv_key, cert, _ = cert_manager_instance.get_signing_credentials()
    signed_evento = dps_builder_producao.sign_xml(evento_el, priv_key, cert, additional_certs=None)
    assert f'URI="#PRE{chave}101101"' in signed_evento


def test_sign_xml_raises_on_invalid_element(dps_builder_producao, cert_manager_instance):
    """
    Garante que `sign_xml` lança `ValueError` caso o elemento XML não contenha
    `infDPS` nem `infPedReg`.
    """
    invalid_el = etree.Element("ElementoInvalido")
    priv_key, cert, _ = cert_manager_instance.get_signing_credentials()
    with pytest.raises(ValueError, match="Elemento infDPS ou infPedReg não encontrado"):
        dps_builder_producao.sign_xml(invalid_el, priv_key, cert)


def test_load_enderecos_cache_error_and_missing_file(prestador_config_fixture):
    """
    Testa o comportamento resiliente de `_load_enderecos_cache` quando o arquivo
    JSON não existe ou está corrompido.
    """
    with patch("os.path.exists", return_value=False):
        b1 = DPSBuilder(prestador_config_fixture)
        assert b1.enderecos_cache == {}

    with patch("builtins.open", side_effect=OSError("Erro de leitura simulado")):
        b2 = DPSBuilder(prestador_config_fixture)
        assert b2.enderecos_cache == {}
