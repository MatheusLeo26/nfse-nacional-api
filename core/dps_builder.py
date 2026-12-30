"""
===============================================================================
Construtor e Assinador XML da DPS e Eventos (Padrão Nacional NFS-e v1.01)
===============================================================================
Este módulo constrói a árvore XML da Declaração de Prestação de Serviços (DPS)
e de Pedidos de Registro de Evento (`pedRegEvento`), aplicando todas as regras
de negócio e esquemas XSD da SEFIN Nacional / Receita Federal:
  - Identificador `infDPS/@Id` com 45 posições (`DPS` + IBGE + TipoInscr + CNPJ + Série + Número).
  - Ajuste de fuso/relógio (-3 min) para evitar rejeição `E0008` por clock skew.
  - Tributação do Simples Nacional ME/EPP (`opSimpNac=3`, `regApTribSN=1`, `pTotTribSN`).
  - Subitem de tributação municipal (`cTribMun=001` para Itu/SP - regra `E0312`).
  - Código NBS de 9 dígitos (`cNBS=113022100`) e Reforma Tributária IBS/CBS
    (`cIndOp=100301`, `CST=200`, `cClassTrib=200052`) com endereço do tomador (`E0234`).
  - Assinatura digital XMLDSIG (`rsa-sha256`, `C14N 1.0`) sem prefixo `ds:` (`E1228`).
===============================================================================
"""

import datetime
import json
import os
import re
from typing import Optional, List, Dict
from lxml import etree
from signxml import XMLSigner
import signxml


class DPSBuilder:
    """
    Construtor e Assinador da Declaração de Prestação de Serviços (DPS) e Eventos
    conforme padrão estabelecido pelo Comitê Gestor da NFS-e Nacional / SEFIN Nacional (v1.01).
    """
    # Namespace oficial obrigatório de todos os elementos da NFS-e Nacional
    NAMESPACE = "http://www.sped.fazenda.gov.br/nfse"
    NSMAP = {None: NAMESPACE}

    def __init__(self, prestador_config: dict, ambiente: str = "HOMOLOGACAO"):
        """
        Inicializa e sanitiza as configurações fiscais do prestador de serviços.

        Args:
            prestador_config (dict): Dicionário com CNPJ, IBGE, regime, códigos de serviço e IBS/CBS.
            ambiente (str): 'HOMOLOGACAO' (tpAmb=2) ou 'PRODUCAO' (tpAmb=1).
        """
        self.prestador = prestador_config
        self.ambiente_code = "2" if ambiente.upper() == "HOMOLOGACAO" else "1"

        # Sanitizações básicas dos dados cadastrais do prestador
        self.cnpj_prestador = re.sub(r'\D', '', str(self.prestador.get('cnpj', ''))).zfill(14)
        self.im_prestador = str(self.prestador.get('inscricao_municipal', '')).strip()
        self.cod_ibge = re.sub(r'\D', '', str(self.prestador.get('cod_ibge', '3523909')))

        # Mapeamento do regime tributário para o código esperado na tag <opSimpNac>:
        # 1 (Simples ME/EPP) -> opSimpNac = 3
        # 2 (Simples MEI)    -> opSimpNac = 2
        # 3 (Não Optante)    -> opSimpNac = 1
        reg_input = str(self.prestador.get('regime_tributario', '1')).strip()
        if reg_input == '1':
            self.op_simp_nac = "3"  # ME / EPP (Simples Nacional)
        elif reg_input == '2':
            self.op_simp_nac = "2"  # MEI (Microempreendedor Individual)
        elif reg_input == '3':
            self.op_simp_nac = "1"  # Não Optante pelo Simples Nacional
        else:
            self.op_simp_nac = reg_input

        # Código de Tributação Nacional de 6 dígitos (ex: '17.19.01' -> '171901')
        raw_trib = str(self.prestador.get('cod_tributacao_nacional', '17.19.01'))
        self.cod_tributacao_nacional = re.sub(r'\D', '', raw_trib).zfill(6)

        # Código de Tributação Municipal de 3 dígitos (ex: '001' para Itu/SP no item 17.19.01.001)
        raw_trib_mun = str(self.prestador.get('cod_tributacao_municipal', '001')).strip()
        self.cod_tributacao_municipal = re.sub(r'\D', '', raw_trib_mun).zfill(3) if raw_trib_mun else ""

        # Código NBS de 9 dígitos (ex: '1.1302.21.00' -> '113022100')
        raw_nbs = str(self.prestador.get('cod_nbs', os.getenv('SERVICO_NBS', '1.1302.21.00'))).strip()
        self.cod_nbs = re.sub(r'\D', '', raw_nbs).zfill(9) if raw_nbs else ""

        # Parâmetros da Reforma Tributária (IBS / CBS - LC 214/2025)
        raw_cst = str(self.prestador.get('cst_ibscbs', os.getenv('SERVICO_CST_IBSCBS', '200'))).strip()
        self.cst_ibscbs = re.sub(r'\D', '', raw_cst).zfill(3) if raw_cst else "200"

        raw_class_trib = str(self.prestador.get('class_trib_ibscbs', os.getenv('SERVICO_CLASS_TRIB_IBSCBS', '200052'))).strip()
        clean_class_trib = re.sub(r'\D', '', raw_class_trib)
        # Se informado com 5 dígitos (ex: '20052' para CST 200 + 52), normaliza para os 6 dígitos do XSD ('200052')
        if len(clean_class_trib) == 5 and clean_class_trib.startswith(self.cst_ibscbs):
            clean_class_trib = self.cst_ibscbs + clean_class_trib[3:].zfill(3)
        self.class_trib_ibscbs = clean_class_trib.zfill(6) if clean_class_trib else "200052"

        raw_ind_op = str(self.prestador.get('ind_op_ibscbs', os.getenv('SERVICO_IND_OP_IBSCBS', '100301'))).strip()
        self.ind_op_ibscbs = re.sub(r'\D', '', raw_ind_op).zfill(6) if raw_ind_op else "100301"

        # Carrega o cache local de endereços dos tomadores (exigido pelo cIndOp 100301 - Regra E0234)
        self.enderecos_cache = self._load_enderecos_cache()

    def _load_enderecos_cache(self) -> Dict[str, Dict[str, str]]:
        """
        Lê o arquivo `data/enderecos_tomadores.json` contendo os endereços oficiais
        da Receita Federal para cada CNPJ tomador.
        """
        base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        cache_path = os.path.join(base_dir, "data", "enderecos_tomadores.json")
        if os.path.exists(cache_path):
            try:
                with open(cache_path, "r", encoding="utf-8") as f:
                    return json.load(f)
            except Exception:
                pass
        return {}

    def _get_endereco_tomador(self, doc_limpo: str) -> Dict[str, str]:
        """
        Obtém o endereço do tomador a partir do cache ou retorna endereço padrão de Itu/SP
        caso seja um CNPJ novo ainda não mapeado no arquivo JSON.
        """
        if doc_limpo in self.enderecos_cache:
            return self.enderecos_cache[doc_limpo]
        return {
            "cMun": self.cod_ibge,
            "CEP": "13300090",
            "xLgr": "RUA SANTA CRUZ",
            "nro": "S/N",
            "xBairro": "CENTRO",
            "xCpl": ""
        }

    def build_xml(
        self,
        tomador_documento: str,
        tomador_nome: str,
        valor: float,
        discriminacao: str,
        numero_dps: int,
        serie_dps: str = "1",
        aliquota_iss: Optional[float] = None
    ) -> etree._Element:
        """
        Monta a estrutura XML completa da DPS (versão 1.01) segundo o XSD oficial da SEFIN Nacional.
        """
        # Sanitiza o documento do tomador para identificar se é CPF (<=11 dígitos) ou CNPJ (14 dígitos)
        doc_limpo = re.sub(r'\D', '', str(tomador_documento)).strip()
        is_cpf = len(doc_limpo) <= 11

        # O prestador (escritório) é Pessoa Jurídica -> tpInsc = '2' (CNPJ)
        tp_insc_prestador = "2"
        n_insc_prestador = self.cnpj_prestador

        # Monta o atributo Id de 45 caracteres: DPS(3) + cLocEmi(7) + tpInsc(1) + CNPJ(14) + serie(5) + nDPS(15)
        serie_formatada = str(serie_dps).zfill(5)
        numero_formatado = str(numero_dps).zfill(15)
        dps_id = f"DPS{self.cod_ibge}{tp_insc_prestador}{n_insc_prestador}{serie_formatada}{numero_formatado}"

        # Subtrai 3 minutos do relógio local para evitar rejeição E0008 por diferença de segundos com a SEFIN
        now_adjusted = datetime.datetime.now() - datetime.timedelta(minutes=3)
        dh_emi = now_adjusted.strftime("%Y-%m-%dT%H:%M:%S-03:00")
        d_compet = datetime.datetime.now().strftime("%Y-%m-%d")

        # Cria o elemento raiz <DPS versao="1.01"> (versão 1.01 exigida pela regra E0854 para o bloco IBSCBS)
        root = etree.Element(f"{{{self.NAMESPACE}}}DPS", nsmap=self.NSMAP, versao="1.01")
        inf_dps = etree.SubElement(root, f"{{{self.NAMESPACE}}}infDPS", Id=dps_id)

        # 1. Cabeçalho e dados de controle da DPS
        etree.SubElement(inf_dps, f"{{{self.NAMESPACE}}}tpAmb").text = self.ambiente_code
        etree.SubElement(inf_dps, f"{{{self.NAMESPACE}}}dhEmi").text = dh_emi
        etree.SubElement(inf_dps, f"{{{self.NAMESPACE}}}verAplic").text = "1.0.0"
        etree.SubElement(inf_dps, f"{{{self.NAMESPACE}}}serie").text = str(serie_dps)
        etree.SubElement(inf_dps, f"{{{self.NAMESPACE}}}nDPS").text = str(numero_dps)
        etree.SubElement(inf_dps, f"{{{self.NAMESPACE}}}dCompet").text = d_compet
        etree.SubElement(inf_dps, f"{{{self.NAMESPACE}}}tpEmit").text = "1"  # 1 = Emissão pelo próprio Prestador
        if self.ambiente_code == "2":
            # Em Homologação (NT 009), a tag finNFSe fica posicionada antes de cLocEmi
            etree.SubElement(inf_dps, f"{{{self.NAMESPACE}}}finNFSe").text = "0"
        etree.SubElement(inf_dps, f"{{{self.NAMESPACE}}}cLocEmi").text = self.cod_ibge

        # 2. Identificação e Regime Tributário do Prestador
        prest = etree.SubElement(inf_dps, f"{{{self.NAMESPACE}}}prest")
        etree.SubElement(prest, f"{{{self.NAMESPACE}}}CNPJ").text = self.cnpj_prestador
        if self.im_prestador:
            etree.SubElement(prest, f"{{{self.NAMESPACE}}}IM").text = self.im_prestador

        reg_trib = etree.SubElement(prest, f"{{{self.NAMESPACE}}}regTrib")
        etree.SubElement(reg_trib, f"{{{self.NAMESPACE}}}opSimpNac").text = self.op_simp_nac
        # Para empresas ME/EPP optantes pelo Simples Nacional (opSimpNac=3), regApTribSN=1 é obrigatório (E0166)
        if self.op_simp_nac in ["3", "4"]:
            etree.SubElement(reg_trib, f"{{{self.NAMESPACE}}}regApTribSN").text = "1"
        etree.SubElement(reg_trib, f"{{{self.NAMESPACE}}}regEspTrib").text = "0"

        # 3. Identificação e Endereço do Tomador (obrigatório quando cIndOp=100301 - Regra E0234)
        toma = etree.SubElement(inf_dps, f"{{{self.NAMESPACE}}}toma")
        if is_cpf:
            etree.SubElement(toma, f"{{{self.NAMESPACE}}}CPF").text = doc_limpo
        else:
            etree.SubElement(toma, f"{{{self.NAMESPACE}}}CNPJ").text = doc_limpo

        if tomador_nome:
            nome_clean = tomador_nome.strip()[:60]
            etree.SubElement(toma, f"{{{self.NAMESPACE}}}xNome").text = nome_clean

        end_info = self._get_endereco_tomador(doc_limpo)
        end_el = etree.SubElement(toma, f"{{{self.NAMESPACE}}}end")
        end_nac = etree.SubElement(end_el, f"{{{self.NAMESPACE}}}endNac")
        etree.SubElement(end_nac, f"{{{self.NAMESPACE}}}cMun").text = str(end_info.get("cMun", self.cod_ibge)).zfill(7)
        etree.SubElement(end_nac, f"{{{self.NAMESPACE}}}CEP").text = re.sub(r'\D', '', str(end_info.get("CEP", "13300090"))).zfill(8)
        etree.SubElement(end_el, f"{{{self.NAMESPACE}}}xLgr").text = str(end_info.get("xLgr", "RUA CENTRO")).strip()[:60]
        etree.SubElement(end_el, f"{{{self.NAMESPACE}}}nro").text = str(end_info.get("nro", "S/N")).strip()[:15]
        if end_info.get("xCpl"):
            etree.SubElement(end_el, f"{{{self.NAMESPACE}}}xCpl").text = str(end_info["xCpl"]).strip()[:60]
        etree.SubElement(end_el, f"{{{self.NAMESPACE}}}xBairro").text = str(end_info.get("xBairro", "CENTRO")).strip()[:60]

        # 4. Dados do Serviço Prestado (Local, Código Nacional, Subitem Municipal, Descrição e NBS)
        serv = etree.SubElement(inf_dps, f"{{{self.NAMESPACE}}}serv")
        loc_prest = etree.SubElement(serv, f"{{{self.NAMESPACE}}}locPrest")
        etree.SubElement(loc_prest, f"{{{self.NAMESPACE}}}cLocPrestacao").text = self.cod_ibge

        c_serv = etree.SubElement(serv, f"{{{self.NAMESPACE}}}cServ")
        etree.SubElement(c_serv, f"{{{self.NAMESPACE}}}cTribNac").text = self.cod_tributacao_nacional
        if self.cod_tributacao_municipal:
            etree.SubElement(c_serv, f"{{{self.NAMESPACE}}}cTribMun").text = self.cod_tributacao_municipal
        etree.SubElement(c_serv, f"{{{self.NAMESPACE}}}xDescServ").text = discriminacao.strip()
        if self.cod_nbs:
            etree.SubElement(c_serv, f"{{{self.NAMESPACE}}}cNBS").text = self.cod_nbs

        # 5. Valores e Tributação Municipal (ISSQN e Simples Nacional)
        valores = etree.SubElement(inf_dps, f"{{{self.NAMESPACE}}}valores")
        v_serv_prest = etree.SubElement(valores, f"{{{self.NAMESPACE}}}vServPrest")
        etree.SubElement(v_serv_prest, f"{{{self.NAMESPACE}}}vServ").text = f"{valor:.2f}"

        trib = etree.SubElement(valores, f"{{{self.NAMESPACE}}}trib")
        trib_mun = etree.SubElement(trib, f"{{{self.NAMESPACE}}}tribMun")
        etree.SubElement(trib_mun, f"{{{self.NAMESPACE}}}tribISSQN").text = str(self.prestador.get('tributacao_iss', '1'))
        etree.SubElement(trib_mun, f"{{{self.NAMESPACE}}}tpRetISSQN").text = "1"

        # Regra E0625: Para Simples Nacional sem retenção, a alíquota vai em <pTotTribSN> e não em <pAliq>
        if self.op_simp_nac not in ["3", "4"] and aliquota_iss is not None and aliquota_iss > 0:
            etree.SubElement(trib_mun, f"{{{self.NAMESPACE}}}pAliq").text = f"{aliquota_iss:.2f}"

        tot_trib = etree.SubElement(trib, f"{{{self.NAMESPACE}}}totTrib")
        if self.op_simp_nac in ["3", "4"]:
            aliq_sn = aliquota_iss if (aliquota_iss is not None and aliquota_iss >= 0) else 0.0
            etree.SubElement(tot_trib, f"{{{self.NAMESPACE}}}pTotTribSN").text = f"{aliq_sn:.2f}"
        else:
            etree.SubElement(tot_trib, f"{{{self.NAMESPACE}}}indTotTrib").text = "0"

        # 6. Reforma Tributária do Consumo - Grupo IBSCBS (cIndOp, CST e cClassTrib)
        if self.cst_ibscbs and self.class_trib_ibscbs and self.ind_op_ibscbs:
            ibscbs = etree.SubElement(inf_dps, f"{{{self.NAMESPACE}}}IBSCBS")
            if self.ambiente_code == "1":
                etree.SubElement(ibscbs, f"{{{self.NAMESPACE}}}finNFSe").text = "0"
            etree.SubElement(ibscbs, f"{{{self.NAMESPACE}}}indFinal").text = "0"
            etree.SubElement(ibscbs, f"{{{self.NAMESPACE}}}cIndOp").text = self.ind_op_ibscbs
            etree.SubElement(ibscbs, f"{{{self.NAMESPACE}}}indDest").text = "0"
            val_ibs = etree.SubElement(ibscbs, f"{{{self.NAMESPACE}}}valores")
            trib_ibs = etree.SubElement(val_ibs, f"{{{self.NAMESPACE}}}trib")
            g_ibscbs = etree.SubElement(trib_ibs, f"{{{self.NAMESPACE}}}gIBSCBS")
            etree.SubElement(g_ibscbs, f"{{{self.NAMESPACE}}}CST").text = self.cst_ibscbs
            etree.SubElement(g_ibscbs, f"{{{self.NAMESPACE}}}cClassTrib").text = self.class_trib_ibscbs

        return root

    def build_evento_cancelamento(
        self,
        chave_acesso: str,
        cod_motivo: str = "1",
        justificativa: str = "Erro na emissao dos dados da nota fiscal"
    ) -> etree._Element:
        """
        Monta o XML de Pedido de Registro de Evento (`<pedRegEvento versao="1.01">`)
        para o evento `e101101` (Cancelamento de NFS-e pelo emitente).
        """
        chave_limpa = re.sub(r'\D', '', str(chave_acesso)).strip()
        # Formato exigido pelo tipo TSIdPedRegEvt: 'PRE' + ChaveAcesso(50) + CodigoEvento(6)
        pre_id = f"PRE{chave_limpa}101101"
        now_adjusted = datetime.datetime.now() - datetime.timedelta(minutes=2)
        dh_evento = now_adjusted.strftime("%Y-%m-%dT%H:%M:%S-03:00")

        root = etree.Element(f"{{{self.NAMESPACE}}}pedRegEvento", nsmap=self.NSMAP, versao="1.01")
        inf = etree.SubElement(root, f"{{{self.NAMESPACE}}}infPedReg", Id=pre_id)
        etree.SubElement(inf, f"{{{self.NAMESPACE}}}tpAmb").text = self.ambiente_code
        etree.SubElement(inf, f"{{{self.NAMESPACE}}}verAplic").text = "1.0.0"
        etree.SubElement(inf, f"{{{self.NAMESPACE}}}dhEvento").text = dh_evento
        etree.SubElement(inf, f"{{{self.NAMESPACE}}}CNPJAutor").text = self.cnpj_prestador
        etree.SubElement(inf, f"{{{self.NAMESPACE}}}chNFSe").text = chave_limpa

        e101101 = etree.SubElement(inf, f"{{{self.NAMESPACE}}}e101101")
        etree.SubElement(e101101, f"{{{self.NAMESPACE}}}xDesc").text = "Cancelamento de NFS-e"
        etree.SubElement(e101101, f"{{{self.NAMESPACE}}}cMotivo").text = str(cod_motivo)
        etree.SubElement(e101101, f"{{{self.NAMESPACE}}}xMotivo").text = justificativa.strip()[:255]

        return root

    def sign_xml(
        self,
        xml_element: etree._Element,
        private_key,
        certificate,
        additional_certs: Optional[List] = None
    ) -> str:
        """
        Assina digitalmente o elemento `infDPS` ou `infPedReg` com XMLDSIG (RSA-SHA256 + C14N 1.0)
        sem prefixo de namespace (`ds:`), retornando a string XML UTF-8 com declaração no topo.
        """
        target_el = xml_element.find(f".//{{{self.NAMESPACE}}}infDPS")
        if target_el is None:
            target_el = xml_element.find(f".//{{{self.NAMESPACE}}}infPedReg")
        if target_el is None:
            raise ValueError("Elemento infDPS ou infPedReg não encontrado no XML.")

        ref_id = target_el.get("Id")

        signer = XMLSigner(
            method=signxml.methods.enveloped,
            signature_algorithm="rsa-sha256",
            digest_algorithm="sha256",
            c14n_algorithm="http://www.w3.org/TR/2001/REC-xml-c14n-20010315"
        )
        # Remove o prefixo 'ds:' para atender à regra E1228 da SEFIN Nacional
        signer.namespaces = {None: signxml.namespaces.ds}

        cert_chain = [certificate]
        if additional_certs:
            cert_chain.extend(list(additional_certs))

        signed_root = signer.sign(
            xml_element,
            key=private_key,
            cert=cert_chain,
            reference_uri=ref_id
        )

        # Inclui obrigatoriamente <?xml version='1.0' encoding='UTF-8'?> (Regra E1229)
        return etree.tostring(signed_root, xml_declaration=True, encoding="UTF-8").decode("utf-8")
