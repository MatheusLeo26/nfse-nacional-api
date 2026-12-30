"""
===============================================================================
Módulo de Exportação em Lote de PDFs (DANFSe) e Compactação ZIP Pós-Emissão
===============================================================================
Este módulo implementa a boa prática pós-emissão para:
  1. Autenticar no Portal do Emissor Nacional (https://www.nfse.gov.br/EmissorNacional)
     utilizando as credenciais PEM extraídas do Certificado Digital A1 (mTLS),
     acessar a aba 'NFS-e Emitidas' e baixar/imprimir o PDF de cada nota emitida.
  2. Caso o serviço de DANFSe do portal apresente indisponibilidade (HTTP 503/WAF),
     renderizar automaticamente o Documento Auxiliar da NFS-e (DANFSe - Padrão
     Nacional) em PDF A4 diretamente a partir do XML oficial autorizado e
     assinado pela SEFIN Nacional (`output/notas/nfse_<chave>.xml`).
  3. Organizar todos os PDFs, XMLs autorizados e a planilha resumo de conferência
     dentro de uma pasta dedicada e gerar um pacote `.zip` pronto para envio
     ao escritório contábil (inclusive na pasta `Downloads` do usuário).
===============================================================================
"""

import os
import re
import html
import shutil
import zipfile
from pathlib import Path
from datetime import datetime
from lxml import etree


def sanitize_filename(name: str) -> str:
    """
    Remove caracteres inválidos de nomes de empresas para criação segura de arquivos PDF.

    Args:
        name (str): Nome ou razão social da empresa tomadora.

    Returns:
        str: Nome higienizado com espaços convertidos em underscore e limitado a 50 caracteres.
    """
    # Remove caracteres proibidos no sistema de arquivos do Windows/Linux
    clean = re.sub(r'[\\/*?:"<>|]', "", str(name or "")).strip()
    # Substitui múltiplos espaços em branco por um único underscore
    clean = re.sub(r"\s+", "_", clean)
    return clean[:50]


def format_cnpj_cpf(doc: str) -> str:
    """
    Formata uma string numérica de 14 dígitos como CNPJ ou 11 dígitos como CPF.

    Args:
        doc (str): Documento numérico (CNPJ ou CPF).

    Returns:
        str: Documento formatado com pontuação padrão.
    """
    digits = re.sub(r"\D", "", str(doc or ""))
    if len(digits) == 14:
        return f"{digits[:2]}.{digits[2:5]}.{digits[5:8]}/{digits[8:12]}-{digits[12:]}"
    if len(digits) == 11:
        return f"{digits[:3]}.{digits[3:6]}.{digits[6:9]}-{digits[9:]}"
    return doc or ""


def format_cep(cep: str) -> str:
    """
    Formata uma string de 8 dígitos no padrão de CEP brasileiro (00000-000).
    """
    digits = re.sub(r"\D", "", str(cep or ""))
    if len(digits) == 8:
        return f"{digits[:5]}-{digits[5:]}"
    return cep or ""


def format_brl(value) -> str:
    """
    Formata um valor numérico ou string numérica no padrão monetário brasileiro (R$ 1.234,56).
    """
    try:
        val = float(str(value).replace(",", "."))
    except (ValueError, TypeError):
        val = 0.0
    return f"R$ {val:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def format_iso_datetime(iso_str: str) -> str:
    """
    Converte uma data/hora ISO 8601 (ex: 2026-11-04T13:09:36-03:00) para DD/MM/AAAA HH:MM:SS.
    """
    if not iso_str:
        return ""
    try:
        dt = datetime.fromisoformat(iso_str)
        return dt.strftime("%d/%m/%Y %H:%M:%S")
    except Exception:
        # Fallback caso venha apenas data YYYY-MM-DD
        if len(iso_str) >= 10 and iso_str[4] == "-" and iso_str[7] == "-":
            return f"{iso_str[8:10]}/{iso_str[5:7]}/{iso_str[:4]}"
        return iso_str


def parse_nfse_xml(xml_path: str | Path) -> dict:
    """
    Extrai todos os campos fiscais, cadastrais e tributários do XML autorizado da NFS-e
    (`output/notas/nfse_<chave>.xml`) para construção fiel do espelho DANFSe.

    Args:
        xml_path (str | Path): Caminho para o arquivo XML autorizado pela SEFIN.

    Returns:
        dict: Dicionário estruturado contendo todos os metadados da NFS-e e da DPS.
    """
    xml_bytes = Path(xml_path).read_bytes()
    root = etree.fromstring(xml_bytes)
    ns = {"n": "http://www.sped.fazenda.gov.br/nfse"}

    def get_text(xpath_expr: str, default: str = "") -> str:
        """Função auxiliar interna para extrair texto via XPath com namespace."""
        res = root.xpath(xpath_expr, namespaces=ns)
        if res and res[0].text:
            return res[0].text.strip()
        return default

    # Extrai o atributo Id da tag infNFSe para obter a chave de 50 dígitos
    inf_nfse_nodes = root.xpath("//n:infNFSe", namespaces=ns)
    inf_id = inf_nfse_nodes[0].get("Id", "") if inf_nfse_nodes else ""
    chave_acesso = inf_id[3:] if inf_id.startswith("NFS") else inf_id

    # Dados gerais da NFS-e autorizada pela SEFIN Nacional
    dados = {
        "chave_acesso": chave_acesso,
        "numero_nfse": get_text("//n:infNFSe/n:nNFSe"),
        "numero_dfse": get_text("//n:infNFSe/n:nDFSe"),
        "dh_proc": format_iso_datetime(get_text("//n:infNFSe/n:dhProc")),
        "c_stat": get_text("//n:infNFSe/n:cStat", "100"),
        "ver_aplic": get_text("//n:infNFSe/n:verAplic", "SefinNacional"),
        "loc_emi": get_text("//n:infNFSe/n:xLocEmi", "Itu"),
        "loc_prest": get_text("//n:infNFSe/n:xLocPrestacao", "Itu"),
        "loc_incid": get_text("//n:infNFSe/n:xLocIncid", "Itu"),
        # Dados da DPS
        "numero_dps": get_text("//n:infDPS/n:nDPS"),
        "serie_dps": get_text("//n:infDPS/n:serie", "1"),
        "dh_emi": format_iso_datetime(get_text("//n:infDPS/n:dhEmi")),
        "d_compet": format_iso_datetime(get_text("//n:infDPS/n:dCompet")),
        # Dados do Emitente / Prestador
        "emit_cnpj": format_cnpj_cpf(get_text("//n:infNFSe/n:emit/n:CNPJ")),
        "emit_nome": get_text("//n:infNFSe/n:emit/n:xNome"),
        "emit_lgr": get_text("//n:infNFSe/n:emit/n:enderNac/n:xLgr"),
        "emit_nro": get_text("//n:infNFSe/n:emit/n:enderNac/n:nro"),
        "emit_bairro": get_text("//n:infNFSe/n:emit/n:enderNac/n:xBairro"),
        "emit_uf": get_text("//n:infNFSe/n:emit/n:enderNac/n:UF", "SP"),
        "emit_cep": format_cep(get_text("//n:infNFSe/n:emit/n:enderNac/n:CEP")),
        "emit_fone": get_text("//n:infNFSe/n:emit/n:fone"),
        "emit_email": get_text("//n:infNFSe/n:emit/n:email"),
        # Dados do Tomador
        "toma_cnpj": format_cnpj_cpf(
            get_text("//n:infDPS/n:toma/n:CNPJ") or get_text("//n:infDPS/n:toma/n:CPF")
        ),
        "toma_nome": get_text("//n:infDPS/n:toma/n:xNome"),
        "toma_lgr": get_text("//n:infDPS/n:toma/n:end/n:xLgr"),
        "toma_nro": get_text("//n:infDPS/n:toma/n:end/n:nro"),
        "toma_cpl": get_text("//n:infDPS/n:toma/n:end/n:xCpl"),
        "toma_bairro": get_text("//n:infDPS/n:toma/n:end/n:xBairro"),
        "toma_cep": format_cep(get_text("//n:infDPS/n:toma/n:end/n:endNac/n:CEP")),
        "toma_email": get_text("//n:infDPS/n:toma/n:email"),
        # Dados do Serviço
        "c_trib_nac": get_text("//n:infDPS/n:serv/n:cServ/n:cTribNac"),
        "x_trib_nac": get_text("//n:infNFSe/n:xTribNac"),
        "c_trib_mun": get_text("//n:infDPS/n:serv/n:cServ/n:cTribMun"),
        "x_trib_mun": get_text("//n:infNFSe/n:xTribMun"),
        "c_nbs": get_text("//n:infDPS/n:serv/n:cServ/n:cNBS"),
        "x_nbs": get_text("//n:infNFSe/n:xNBS"),
        "x_desc_serv": get_text("//n:infDPS/n:serv/n:cServ/n:xDescServ"),
        # Valores e Tributação Municipal / Simples Nacional
        "v_serv": format_brl(get_text("//n:infDPS/n:valores/n:vServPrest/n:vServ", "0.00")),
        "v_liq": format_brl(get_text("//n:infNFSe/n:valores/n:vLiq", "0.00")),
        "p_tot_trib_sn": get_text("//n:infDPS/n:valores/n:trib/n:totTrib/n:pTotTribSN", "0.00"),
        # Reforma Tributária (IBS / CBS)
        "ibs_cst": get_text("//n:infDPS/n:IBSCBS/n:valores/n:trib/n:gIBSCBS/n:CST", "200"),
        "ibs_class_trib": get_text("//n:infDPS/n:IBSCBS/n:valores/n:trib/n:gIBSCBS/n:cClassTrib", "200052"),
        "ibs_ind_op": get_text("//n:infDPS/n:IBSCBS/n:cIndOp", "100301"),
        "ibs_v_bc": format_brl(get_text("//n:infNFSe/n:IBSCBS/n:valores/n:vBC", "0.00")),
        "ibs_p_uf": get_text("//n:infNFSe/n:IBSCBS/n:valores/n:uf/n:pAliqEfetUF", "0.07"),
        "ibs_v_uf": format_brl(get_text("//n:infNFSe/n:IBSCBS/n:totCIBS/n:gIBS/n:gIBSUFTot/n:vIBSUF", "0.00")),
        "ibs_p_mun": get_text("//n:infNFSe/n:IBSCBS/n:valores/n:mun/n:pAliqEfetMun", "0.00"),
        "ibs_v_mun": format_brl(get_text("//n:infNFSe/n:IBSCBS/n:totCIBS/n:gIBS/n:gIBSMunTot/n:vIBSMun", "0.00")),
        "ibs_v_tot": format_brl(get_text("//n:infNFSe/n:IBSCBS/n:totCIBS/n:gIBS/n:vIBSTot", "0.00")),
        "cbs_p": get_text("//n:infNFSe/n:IBSCBS/n:valores/n:fed/n:pAliqEfetCBS", "0.63"),
        "cbs_v": format_brl(get_text("//n:infNFSe/n:IBSCBS/n:totCIBS/n:gCBS/n:vCBS", "0.00")),
    }
    return dados


def build_danfse_html(dados: dict) -> str:
    """
    Constrói o documento HTML/CSS (padrão A4) fiel ao espelho da NFS-e Nacional (DANFSe)
    a partir do dicionário de dados extraídos do XML autorizado pela SEFIN.

    Args:
        dados (dict): Dicionário retornado por `parse_nfse_xml()`.

    Returns:
        str: Código HTML completo pronto para impressão em PDF A4.
    """
    e = {k: html.escape(str(v or "")) for k, v in dados.items()}
    url_consulta = f"https://www.nfse.gov.br/ConsultaPublica/?tpc=1&chave={e['chave_acesso']}"

    # Formata a chave em blocos de 4 dígitos para leitura visual fácil
    chave_blocos = " ".join(
        [e["chave_acesso"][i:i + 4] for i in range(0, len(e["chave_acesso"]), 4)]
    )

    endereco_emit = f"{e['emit_lgr']}, {e['emit_nro']} - {e['emit_bairro']} - {e['loc_emi']}/{e['emit_uf']} - CEP: {e['emit_cep']}"
    cpl_part = f" ({e['toma_cpl']})" if e["toma_cpl"] else ""
    endereco_toma = f"{e['toma_lgr']}, {e['toma_nro']}{cpl_part} - {e['toma_bairro']} - CEP: {e['toma_cep']}"

    return f"""<!DOCTYPE html>
<html lang="pt-BR">
<head>
<meta charset="utf-8">
<title>DANFSe - NFS-e Nº {e['numero_nfse']}</title>
<style>
  @page {{
    size: A4 portrait;
    margin: 10mm;
  }}
  * {{
    box-sizing: border-box;
    font-family: 'Segoe UI', Arial, Helvetica, sans-serif;
  }}
  body {{
    margin: 0;
    padding: 0;
    color: #1f2937;
    font-size: 11px;
    background: #ffffff;
  }}
  .container {{
    border: 1.5px solid #1e3a8a;
    border-radius: 4px;
    padding: 10px 12px;
  }}
  .header {{
    display: flex;
    justify-content: space-between;
    align-items: center;
    border-bottom: 2px solid #1e3a8a;
    padding-bottom: 8px;
    margin-bottom: 8px;
  }}
  .header-left h1 {{
    margin: 0;
    font-size: 15px;
    color: #1e3a8a;
    text-transform: uppercase;
    letter-spacing: 0.4px;
  }}
  .header-left p {{
    margin: 2px 0 0 0;
    font-size: 10px;
    color: #4b5563;
  }}
  .badge-autorizada {{
    background: #dcfce7;
    color: #166534;
    border: 1px solid #86efac;
    padding: 4px 10px;
    border-radius: 4px;
    font-weight: 700;
    font-size: 11px;
    text-align: right;
  }}
  .section-title {{
    background: #eff6ff;
    color: #1e3a8a;
    font-weight: 700;
    font-size: 10.5px;
    text-transform: uppercase;
    padding: 4px 8px;
    border-left: 3px solid #1e3a8a;
    margin: 8px 0 5px 0;
  }}
  .grid-row {{
    display: flex;
    gap: 8px;
    margin-bottom: 5px;
  }}
  .field {{
    flex: 1;
    border: 1px solid #d1d5db;
    border-radius: 3px;
    padding: 4px 7px;
    background: #f9fafb;
  }}
  .field-label {{
    font-size: 8.5px;
    color: #6b7280;
    text-transform: uppercase;
    font-weight: 600;
    margin-bottom: 2px;
  }}
  .field-value {{
    font-size: 11px;
    font-weight: 600;
    color: #111827;
    word-break: break-word;
  }}
  .chave-box {{
    font-family: 'Consolas', 'Courier New', monospace;
    font-size: 11.5px;
    letter-spacing: 0.6px;
    color: #1e3a8a;
  }}
  .desc-box {{
    border: 1px solid #9ca3af;
    border-radius: 3px;
    padding: 8px 10px;
    background: #ffffff;
    font-size: 11.5px;
    line-height: 1.45;
    min-height: 48px;
    font-weight: 600;
    color: #111827;
  }}
  .valores-highlight {{
    background: #f0fdf4;
    border: 1.5px solid #16a34a;
  }}
  .valores-highlight .field-value {{
    font-size: 14px;
    color: #15803d;
    font-weight: 800;
  }}
  .footer {{
    margin-top: 10px;
    padding-top: 6px;
    border-top: 1px dashed #9ca3af;
    display: flex;
    justify-content: space-between;
    font-size: 9.5px;
    color: #4b5563;
  }}
  a {{
    color: #1d4ed8;
    text-decoration: none;
  }}
</style>
</head>
<body>
<div class="container">
  <div class="header">
    <div class="header-left">
      <h1>DANFSe - Documento Auxiliar da NFS-e (Padrão Nacional)</h1>
      <p>Secretaria Executiva do Comitê Gestor da Nota Fiscal de Serviço Eletrônica de Padrão Nacional (SEFIN / ADN)</p>
    </div>
    <div class="badge-autorizada">
      NFS-e Nº {e['numero_nfse']}<br>
      <span style="font-size:9px;font-weight:600;">cStat {e['c_stat']} - Autorizada</span>
    </div>
  </div>

  <div class="grid-row">
    <div class="field" style="flex: 3;">
      <div class="field-label">Chave de Acesso da NFS-e (50 Dígitos)</div>
      <div class="field-value chave-box">{chave_blocos}</div>
    </div>
    <div class="field" style="flex: 1;">
      <div class="field-label">Data/Hora Processamento</div>
      <div class="field-value">{e['dh_proc']}</div>
    </div>
  </div>

  <div class="grid-row">
    <div class="field">
      <div class="field-label">Número da NFS-e</div>
      <div class="field-value">{e['numero_nfse']}</div>
    </div>
    <div class="field">
      <div class="field-label">Número / Série DPS</div>
      <div class="field-value">DPS Nº {e['numero_dps']} / Série {e['serie_dps']}</div>
    </div>
    <div class="field">
      <div class="field-label">Competência</div>
      <div class="field-value">{e['d_compet']}</div>
    </div>
    <div class="field">
      <div class="field-label">Município de Incidência / Prestação</div>
      <div class="field-value">{e['loc_incid']} / {e['emit_uf']}</div>
    </div>
    <div class="field">
      <div class="field-label">Nº DFSe Nacional</div>
      <div class="field-value">{e['numero_dfse']}</div>
    </div>
  </div>

  <div class="section-title">Emitente / Prestador do Serviço</div>
  <div class="grid-row">
    <div class="field" style="flex: 2.2;">
      <div class="field-label">Nome / Razão Social</div>
      <div class="field-value">{e['emit_nome']}</div>
    </div>
    <div class="field" style="flex: 1;">
      <div class="field-label">CNPJ</div>
      <div class="field-value">{e['emit_cnpj']}</div>
    </div>
    <div class="field" style="flex: 1.3;">
      <div class="field-label">E-mail / Telefone</div>
      <div class="field-value">{e['emit_email']} | {e['emit_fone']}</div>
    </div>
  </div>
  <div class="grid-row">
    <div class="field">
      <div class="field-label">Endereço do Prestador</div>
      <div class="field-value">{endereco_emit}</div>
    </div>
    <div class="field" style="flex: 0.45;">
      <div class="field-label">Regime Tributário</div>
      <div class="field-value">Simples Nacional (ME/EPP)</div>
    </div>
  </div>

  <div class="section-title">Tomador do Serviço</div>
  <div class="grid-row">
    <div class="field" style="flex: 2.2;">
      <div class="field-label">Nome / Razão Social</div>
      <div class="field-value">{e['toma_nome']}</div>
    </div>
    <div class="field" style="flex: 1;">
      <div class="field-label">CNPJ / CPF</div>
      <div class="field-value">{e['toma_cnpj']}</div>
    </div>
  </div>
  <div class="grid-row">
    <div class="field">
      <div class="field-label">Endereço do Tomador</div>
      <div class="field-value">{endereco_toma}</div>
    </div>
  </div>

  <div class="section-title">Identificação e Discriminação do Serviço Prestado</div>
  <div class="grid-row">
    <div class="field" style="flex: 1.5;">
      <div class="field-label">Código de Tributação Nacional (LC 116)</div>
      <div class="field-value">{e['c_trib_nac']} - {e['x_trib_nac']}</div>
    </div>
    <div class="field" style="flex: 1;">
      <div class="field-label">Código Tributação Municipal</div>
      <div class="field-value">{e['c_trib_mun']} - {e['x_trib_mun']}</div>
    </div>
    <div class="field" style="flex: 1;">
      <div class="field-label">Código NBS</div>
      <div class="field-value">{e['c_nbs']} - {e['x_nbs']}</div>
    </div>
  </div>
  <div class="field-label" style="margin-top:4px;">Descrição / Discriminação dos Serviços</div>
  <div class="desc-box">{e['x_desc_serv']}</div>

  <div class="section-title">Valores da NFS-e e Tributação Municipal (ISSQN / Simples Nacional)</div>
  <div class="grid-row">
    <div class="field">
      <div class="field-label">Valor Bruto do Serviço</div>
      <div class="field-value">{e['v_serv']}</div>
    </div>
    <div class="field">
      <div class="field-label">Retenção de ISSQN</div>
      <div class="field-value">Não Retido</div>
    </div>
    <div class="field">
      <div class="field-label">Tributos Aprox. Simples Nacional</div>
      <div class="field-value">{e['p_tot_trib_sn']}%</div>
    </div>
    <div class="field valores-highlight">
      <div class="field-label">Valor Líquido da NFS-e</div>
      <div class="field-value">{e['v_liq']}</div>
    </div>
  </div>

  <div class="section-title">Tributação sobre o Consumo - Reforma Tributária (IBS / CBS - LC 214/2025)</div>
  <div class="grid-row">
    <div class="field">
      <div class="field-label">CST / Class. Tributária</div>
      <div class="field-value">CST {e['ibs_cst']} - cClassTrib {e['ibs_class_trib']}</div>
    </div>
    <div class="field">
      <div class="field-label">Indicador da Operação</div>
      <div class="field-value">cIndOp {e['ibs_ind_op']}</div>
    </div>
    <div class="field">
      <div class="field-label">Base de Cálculo IBS/CBS</div>
      <div class="field-value">{e['ibs_v_bc']}</div>
    </div>
    <div class="field">
      <div class="field-label">IBS Estadual ({e['ibs_p_uf']}%)</div>
      <div class="field-value">{e['ibs_v_uf']}</div>
    </div>
    <div class="field">
      <div class="field-label">IBS Municipal ({e['ibs_p_mun']}%)</div>
      <div class="field-value">{e['ibs_v_mun']}</div>
    </div>
    <div class="field">
      <div class="field-label">CBS Federal ({e['cbs_p']}%)</div>
      <div class="field-value">{e['cbs_v']}</div>
    </div>
  </div>

  <div class="footer">
    <div>
      <strong>Consulta de Autenticidade no Portal Nacional:</strong><br>
      <a href="{url_consulta}">{url_consulta}</a>
    </div>
    <div style="text-align:right;">
      Documento emitido por <strong>{e['ver_aplic']}</strong><br>
      Assinado digitalmente via Certificado ICP-Brasil (Padrão XMLDSIG)
    </div>
  </div>
</div>
</body>
</html>"""


class NFSePDFExporter:
    """
    Exportador automatizado de PDFs (DANFSe) e empacotador ZIP pós-emissão.
    Integra-se ao Portal Emissor Nacional via mTLS (arquivos PEM extraídos pelo
    CertificateManager) e possui fallback resiliente para renderização direta
    do espelho DANFSe a partir dos XMLs autorizados pela SEFIN Nacional.
    """

    def __init__(self, cert_pem_path: str, key_pem_path: str, notas_xml_dir: str | Path):
        """
        Inicializa o exportador com os caminhos PEM do certificado A1 e pasta de XMLs.
        """
        self.cert_pem_path = str(cert_pem_path)
        self.key_pem_path = str(key_pem_path)
        self.notas_xml_dir = Path(notas_xml_dir)

    def export_batch(
        self,
        relatorio_items: list[dict],
        output_folder: str | Path,
        zip_path: str | Path,
        extra_files: list[str | Path] | None = None,
    ) -> dict:
        """
        Executa a geração/download em lote dos PDFs das notas autorizadas, copia os
        XMLs e relatórios complementares, e compacta tudo em um arquivo `.zip`.

        Args:
            relatorio_items (list[dict]): Lista de notas emitidas com `chave_acesso`, `numero_nfse`, `empresa`.
            output_folder (str | Path): Pasta onde os PDFs serão salvos.
            zip_path (str | Path): Caminho final do arquivo `.zip`.
            extra_files (list[str | Path] | None): Arquivos extras (ex: planilha Excel) para incluir no ZIP.

        Returns:
            dict: Resumo contendo `total_pdfs`, `output_folder`, `zip_path` e `arquivos`.
        """
        out_dir = Path(output_folder)
        out_dir.mkdir(parents=True, exist_ok=True)
        xml_subdir = out_dir / "xml_autorizados"
        xml_subdir.mkdir(parents=True, exist_ok=True)
        zip_target = Path(zip_path)

        # Filtra apenas as notas com status Sucesso e chave_acesso válida
        valid_items = [
            it for it in relatorio_items
            if it.get("chave_acesso") and str(it.get("status", "")).lower() == "sucesso"
        ]

        generated_files = []
        from playwright.sync_api import sync_playwright

        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            origins = [
                "https://www.nfse.gov.br",
                "https://certificado.nfse.gov.br",
                "https://sefin.nfse.gov.br",
                "https://adn.nfse.gov.br",
            ]
            # Usa certPath e keyPath em formato PEM moderno para compatibilidade total com BoringSSL
            client_certs = [
                {
                    "origin": orig,
                    "certPath": self.cert_pem_path,
                    "keyPath": self.key_pem_path,
                }
                for orig in origins
            ]

            context = browser.new_context(
                client_certificates=client_certs,
                accept_downloads=True,
                viewport={"width": 1280, "height": 900},
                user_agent=(
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
                ),
            )
            page = context.new_page()

            # 1. Autentica no Portal do Emissor Nacional via certificado.nfse.gov.br (mTLS)
            portal_authenticated = False
            portal_direct_pdf = False
            try:
                page.goto(
                    "https://certificado.nfse.gov.br/EmissorNacional/Certificado",
                    wait_until="domcontentloaded",
                    timeout=25000,
                )
                if "/Login" not in page.url and "EmissorNacional" in page.url:
                    portal_authenticated = True
                    # Verifica se o endpoint direto de DANFSe responde com %PDF (sem captcha)
                    if valid_items:
                        test_chave = valid_items[0]["chave_acesso"]
                        resp = context.request.get(
                            f"https://www.nfse.gov.br/EmissorNacional/Notas/Download/DANFSe/{test_chave}",
                            timeout=6000,
                        )
                        if resp.status == 200 and resp.body().startswith(b"%PDF"):
                            portal_direct_pdf = True
            except Exception:
                portal_authenticated = False

            # 2. Gera o PDF de cada nota emitida
            for idx, item in enumerate(valid_items, start=1):
                chave = item["chave_acesso"]
                n_nfse = int(item.get("numero_nfse") or idx)
                empresa_clean = sanitize_filename(item.get("empresa", f"Nota_{n_nfse}"))
                pdf_filename = f"NFSe_{n_nfse:02d}_{empresa_clean}.pdf"
                pdf_filepath = out_dir / pdf_filename

                saved = False
                # Camada 1: Download oficial [PDF] do portal se disponível sem captcha
                if portal_authenticated and portal_direct_pdf:
                    try:
                        dl_url = f"https://www.nfse.gov.br/EmissorNacional/Notas/Download/DANFSe/{chave}"
                        resp = context.request.get(dl_url, timeout=8000)
                        body = resp.body()
                        if resp.status == 200 and body.startswith(b"%PDF"):
                            pdf_filepath.write_bytes(body)
                            saved = True
                    except Exception:
                        saved = False

                # Camada 2: Botão oficial "Imprimir" (/Notas/Visualizar/Impressao) direto do portal do governo
                if not saved and portal_authenticated:
                    try:
                        vis_url = f"https://www.nfse.gov.br/EmissorNacional/Notas/Visualizar/Index/{chave}"
                        page.goto(vis_url, wait_until="domcontentloaded", timeout=20000)
                        if "/Login" not in page.url and chave[:15] in page.content():
                            imp_loc = page.locator("a[href*='/Notas/Visualizar/Impressao']")
                            if imp_loc.count() > 0:
                                imp_href = imp_loc.first.get_attribute("href")
                                if imp_href:
                                    page.goto(
                                        f"https://www.nfse.gov.br{imp_href}",
                                        wait_until="networkidle",
                                        timeout=20000,
                                    )
                            page.emulate_media(media="print")
                            page.pdf(
                                path=str(pdf_filepath),
                                format="A4",
                                print_background=True,
                                margin={"top": "8mm", "bottom": "8mm", "left": "8mm", "right": "8mm"},
                            )
                            page.emulate_media(media="screen")
                            saved = True
                    except Exception:
                        saved = False

                # Camada 3: Renderização oficial DANFSe a partir do XML autorizado pela SEFIN
                xml_source = self.notas_xml_dir / f"nfse_{chave}.xml"
                if not saved and xml_source.exists():
                    dados_xml = parse_nfse_xml(xml_source)
                    html_content = build_danfse_html(dados_xml)
                    page.set_content(html_content, wait_until="domcontentloaded")
                    page.pdf(
                        path=str(pdf_filepath),
                        format="A4",
                        print_background=True,
                        margin={"top": "8mm", "bottom": "8mm", "left": "8mm", "right": "8mm"},
                    )
                    saved = True

                if saved and pdf_filepath.exists():
                    generated_files.append(pdf_filepath)

                # Copia também o XML autorizado correspondente para a subpasta xml_autorizados/
                if xml_source.exists():
                    xml_dest = xml_subdir / f"NFSe_{n_nfse:02d}_{empresa_clean}.xml"
                    shutil.copy2(xml_source, xml_dest)

            browser.close()

        # Inclui arquivos extras (como a planilha Excel de relatório)
        if extra_files:
            for ext in extra_files:
                ext_p = Path(ext)
                if ext_p.exists():
                    dest_ext = out_dir / ext_p.name
                    if ext_p.resolve() != dest_ext.resolve():
                        shutil.copy2(ext_p, dest_ext)

        # Cria o arquivo compactado .zip contendo todos os PDFs, relatório Excel e subpasta de XMLs
        zip_target.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(zip_target, "w", zipfile.ZIP_DEFLATED) as zf:
            for item_path in sorted(out_dir.rglob("*")):
                if item_path.is_file():
                    rel_arc = item_path.relative_to(out_dir)
                    zf.write(item_path, arcname=str(rel_arc))

        return {
            "total_pdfs": len(generated_files),
            "output_folder": str(out_dir),
            "zip_path": str(zip_target),
            "arquivos": [str(f) for f in generated_files],
        }

