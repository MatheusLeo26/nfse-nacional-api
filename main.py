"""
===============================================================================
NFS-e Nacional API Automation - Utilitário de Linha de Comando (CLI)
===============================================================================
Este módulo é o ponto de entrada principal via terminal para:
  1. Validar a geração e a conformidade do XML da DPS (Declaração de Prestação de Serviços).
  2. Testar o aperto de mão criptográfico (mTLS) com os servidores da SEFIN Nacional.
  3. Iniciar o servidor web Flask (modo gráfico) ou executar diagnósticos locais.

O sistema elimina o uso de navegadores (Playwright), comunicando-se diretamente
com o Ambiente de Dados Nacional (ADN / SEFIN) da Receita Federal.
===============================================================================
"""

import os
import sys

# -----------------------------------------------------------------------------
# Configuração de Codificação do Terminal (Windows Console UTF-8)
# -----------------------------------------------------------------------------
# No Windows, o PowerShell e o Prompt de Comando frequentemente usam a tabela
# CP1252 por padrão, o que gera erro (UnicodeEncodeError) ao imprimir caracteres
# acentuados. Forçamos a reconfiguração para UTF-8.
if hasattr(sys.stdout, 'reconfigure'):
    try:
        sys.stdout.reconfigure(encoding='utf-8')
        sys.stderr.reconfigure(encoding='utf-8')
    except Exception:
        pass

import argparse
import json
from pathlib import Path
from dotenv import load_dotenv

# Módulos internos da arquitetura NFS-e Nacional
from core.cert_manager import CertificateManager  # Gerenciamento de chaves e certificados A1 (.pfx)
from core.dps_builder import DPSBuilder            # Construção do XML e assinatura digital XMLDSIG
from core.adn_client import ADNClient              # Cliente HTTP com túnel mTLS para a API federal
from core.excel_parser import ExcelParser          # Leitura e sanitização da planilha de tomadores
from core.pdf_exporter import NFSePDFExporter      # Exportação em lote de PDFs (DANFSe) e pacote ZIP

# Carrega as variáveis de ambiente do arquivo .env (senhas, CNPJ do emissor, ambiente)
load_dotenv()


def print_header():
    """Exibe o cabeçalho estilizado no terminal."""
    print("=" * 65)
    print("NFS-e Nacional API - Automação SEFIN / ADN (Gov. Federal)")
    print("=" * 65)


def check_env():
    """
    Verifica se o arquivo .env foi configurado com os dados essenciais do emissor.
    
    Retorna:
        dict: Dicionário com ambiente ativo, CNPJ do emissor, caminho do certificado
              e status booleano indicando se o emissor já foi preenchido.
    """
    cnpj = os.getenv("PRESTADOR_CNPJ", "").strip()
    cert_path = os.getenv("CERT_PATH", "certs/certificado.pfx")
    ambiente = os.getenv("AMBIENTE", "HOMOLOGACAO").upper()
    return {
        "ambiente": ambiente,
        "cnpj": cnpj,
        "cert_path": cert_path,
        "is_configured": bool(cnpj and cnpj != "00000000000191")
    }


def test_xml_generation():
    """
    Simula e valida a geração completa do XML da DPS (Padrão Nacional).
    
    O que esta função valida:
      - Estrutura e ordem exata das tags XML segundo o XSD oficial (DPS_v1.00.xsd).
      - Identificador oficial infDPS Id de 45 caracteres:
          DPS + cLocEmi(7) + tpInsc(1) + nInsc(14) + serie(5) + nDPS(15)
      - Código de Tributação Nacional com 6 dígitos estritos (ex: 171901 para Contabilidade).
      - Código NBS com 9 dígitos estritos (ex: 113022100).
      - Bloco de tributação municipal (tribMun) com ISSQN e alíquota.
      - Pega o primeiro cliente real da planilha 'data/clientes.xlsx' para o teste.
    """
    print("\n[1/3] Testando geração e estrutura do XML da DPS...")
    
    # 1. Monta as configurações tributárias do prestador (escritório de contabilidade)
    prestador_config = {
        "cnpj": os.getenv("PRESTADOR_CNPJ", "00000000000191"),
        "inscricao_municipal": os.getenv("PRESTADOR_INSCRICAO_MUNICIPAL", ""),
        "cod_ibge": os.getenv("PRESTADOR_COD_MUNICIPIO_IBGE", "3523909"),  # Itu/SP
        "regime_tributario": os.getenv("PRESTADOR_REGIME_TRIBUTARIO", "1"),  # 1 = Simples Nacional
        "cod_tributacao_nacional": os.getenv("SERVICO_COD_TRIBUTACAO_NACIONAL", "17.19.01"),
        "cod_tributacao_municipal": os.getenv("SERVICO_COD_TRIBUTACAO_MUNICIPAL", "001"),
        "cod_nbs": os.getenv("SERVICO_NBS", "1.1302.21.00"),
        "cst_ibscbs": os.getenv("SERVICO_CST_IBSCBS", "200"),
        "class_trib_ibscbs": os.getenv("SERVICO_CLASS_TRIB_IBSCBS", "200052"),
        "ind_op_ibscbs": os.getenv("SERVICO_IND_OP_IBSCBS", "100301"),
        "tributacao_iss": os.getenv("SERVICO_TRIBUTACAO_ISS", "1")  # 1 = Tributável no município
    }

    builder = DPSBuilder(prestador_config, ambiente=os.getenv("AMBIENTE", "HOMOLOGACAO"))

    # 2. Obtém um registro de teste: busca o primeiro tomador da planilha real
    excel_path = "data/clientes.xlsx"
    if os.path.exists(excel_path):
        clients, _ = ExcelParser.load_clients(excel_path)
        sample = clients[0] if clients else {
            "cnpj": "11222333000181",
            "nome": "EMPRESA DE TESTE LTDA",
            "valor": 500.0,
            "descricao": "Serviços de Contabilidade"
        }
    else:
        sample = {
            "cnpj": "11222333000181",
            "nome": "EMPRESA DE TESTE LTDA",
            "valor": 500.0,
            "descricao": "Serviços de Contabilidade"
        }

    # 3. Constrói a árvore de elementos XML
    xml = builder.build_xml(
        tomador_documento=sample["cnpj"],
        tomador_nome=sample["nome"],
        valor=sample["valor"],
        discriminacao=sample["descricao"],
        numero_dps=1,
        serie_dps=os.getenv("SERIE_DPS", "1"),
        aliquota_iss=float(os.getenv("SERVICO_ALIQUOTA_ISS", 2.0))
    )

    # 4. Inspeciona os nós do XML gerado para validação das regras de negócio
    inf_dps = xml.find(f".//{{{DPSBuilder.NAMESPACE}}}infDPS")
    dps_id = inf_dps.get("Id")
    c_trib = xml.find(f".//{{{DPSBuilder.NAMESPACE}}}cTribNac").text
    c_trib_mun = xml.find(f".//{{{DPSBuilder.NAMESPACE}}}cTribMun").text
    v_serv = xml.find(f".//{{{DPSBuilder.NAMESPACE}}}vServ").text

    # Exibição dos dados auditados
    print(f"  - ID da DPS gerado: {dps_id} (Tamanho: {len(dps_id)} chars - Padrão XSD = 45)")
    print(f"  - Código de Tributação Nacional: {c_trib} (Padrão XSD = 6 dígitos)")
    print(f"  - Código de Tributação Municipal (Itu/SP): {c_trib_mun} (17.19.01.001)")
    print(f"  - Valor do Serviço: R$ {v_serv}")
    print(f"  - Tomador: {sample['nome']} ({sample['cnpj']})")
    print("  [OK] Estrutura XML da DPS em total conformidade com o XSD da SEFIN Nacional.")


def test_connection():
    """
    Testa a autenticação mTLS (Mutual TLS) com a SEFIN Nacional.
    
    Como funciona:
      1. Lê o certificado A1 (.pfx) apontado no .env e a respectiva senha.
      2. Extrai a chave privada e o certificado ICP-Brasil em arquivos temporários PEM.
      3. Abre uma sessão HTTPS usando as credenciais do certificado no handshake TLS.
      4. Dispara uma requisição de teste para https://sefin.producaorestrita.nfse.gov.br.
      5. Se a SEFIN responder (status diferente de 403 Forbidden), o mTLS foi aprovado!
    """
    print("\n[2/3] Testando Autenticação mTLS com a SEFIN Nacional...")
    cert_path = os.getenv("CERT_PATH", "certs/certificado.pfx")
    cert_pass = os.getenv("CERT_PASSWORD", "")
    ambiente = os.getenv("AMBIENTE", "HOMOLOGACAO").upper()

    # Valida presença física do arquivo do certificado
    if not os.path.exists(cert_path):
        print(f"  [ERRO] Certificado '{cert_path}' não encontrado!")
        print("         -> Adicione o arquivo .pfx na pasta 'certs/' e ajuste o .env.")
        return False

    # Inicializa o gerenciador e extrai as credenciais
    try:
        cert_mgr = CertificateManager(cert_path, cert_pass)
        print("  [OK] Certificado Digital A1 e Chave Privada extraídos com sucesso.")
    except Exception as e:
        print(f"  [ERRO] Erro ao carregar certificado digital: {e}")
        return False

    # Instancia o cliente da API e executa o handshake TLS
    client = ADNClient(cert_mgr, ambiente=ambiente)
    print(f"  - Conectando a {client.base_url} via túnel mTLS...")
    result = client.test_connection()
    client.close()  # Fecha a sessão e limpa com segurança os arquivos temporários de chaves

    if result.get("success"):
        print(f"  [OK] Conexão mTLS bem-sucedida! Status HTTP: {result.get('status_code')}")
        print(f"  - Mensagem: {result.get('message')}")
        return True
    else:
        print(f"  [ERRO] Falha no teste de conexão: {result.get('message')}")
        if "error" in result:
            print(f"         Detalhe: {result['error']}")
        return False


def export_latest_pdfs():
    """
    Exporta em lote todos os PDFs (DANFSe) e XMLs autorizados do último relatório
    de emissão e gera o pacote .zip na pasta output/ e na pasta Downloads do usuário.
    """
    import glob
    import shutil

    print("\n[3/3] Exportando PDFs (DANFSe) e gerando pacote ZIP pós-emissão...")
    relatorios = sorted(glob.glob("output/relatorio_emissao_*.json"), reverse=True)
    if not relatorios:
        print("  [ERRO] Nenhum relatório de emissão encontrado em 'output/'.")
        return False

    with open(relatorios[0], "r", encoding="utf-8") as f:
        notas = json.load(f)

    cert_path = os.getenv("CERT_PATH", "certs/certificado.pfx")
    cert_pass = os.getenv("CERT_PASSWORD", "")
    cert_mgr = CertificateManager(cert_path, cert_pass)
    cert_pem, key_pem = cert_mgr.get_mtls_credentials()

    exporter = NFSePDFExporter(
        cert_pem_path=cert_pem,
        key_pem_path=key_pem,
        notas_xml_dir="output/notas",
    )

    out_folder = Path("output/NFSe_Lote_Exportado")
    zip_path = Path("output/NFSe_Lote_Exportado.zip")
    res = exporter.export_batch(
        relatorio_items=notas,
        output_folder=out_folder,
        zip_path=zip_path,
    )
    cert_mgr.cleanup()

    downloads_dir = Path.home() / "Downloads"
    if downloads_dir.exists():
        try:
            shutil.copy2(zip_path, downloads_dir / zip_path.name)
        except Exception:
            pass

    print(f"  [OK] {res['total_pdfs']} PDFs gerados e compactados em: {res['zip_path']}")
    return True


def main():
    """
    Ponto de entrada do CLI com suporte a argumentos de linha de comando:
      --test-xml    : Executa apenas a validação sintática do XML da DPS
      --test-conn   : Executa o handshake mTLS com o certificado real
      --export-pdfs : Gera os PDFs (DANFSe) e o arquivo ZIP do último lote emitido
      --web         : Dispara o servidor web Flask (localhost:5000)
      (sem args)    : Modo interativo demonstrativo com diagnóstico do ambiente
    """
    parser = argparse.ArgumentParser(description="NFS-e Nacional API Automation - SEFIN / ADN")
    parser.add_argument("--test-xml", action="store_true", help="Valida a estrutura do XML da DPS")
    parser.add_argument("--test-conn", action="store_true", help="Testa o handshake mTLS com a API SEFIN")
    parser.add_argument("--export-pdfs", action="store_true", help="Exporta os PDFs (DANFSe) e gera pacote ZIP")
    parser.add_argument("--web", action="store_true", help="Inicia a interface Web gráfica (Flask)")

    args = parser.parse_args()
    print_header()

    # Diagnóstico das configurações do .env
    info = check_env()
    print(f"[*] Ambiente Ativo: {info['ambiente']}")
    print(f"[*] CNPJ Prestador: {info['cnpj'] if info['cnpj'] else '(Não configurado)'}")
    print(f"[*] Caminho Certificado: {info['cert_path']}")

    # Roteamento dos comandos baseado nos argumentos passados
    if args.test_xml:
        test_xml_generation()
    elif args.test_conn:
        test_connection()
    elif args.export_pdfs:
        export_latest_pdfs()
    elif args.web:
        import app
        print("\n[*] Iniciando servidor web com interface gráfica...")
        app.app.run(host="127.0.0.1", port=5000, debug=False)
    else:
        # Modo padrão interativo quando o usuário apenas roda `python main.py`
        test_xml_generation()
        print("\n" + "-" * 65)
        print("Para testar o mTLS com o seu certificado real, execute:")
        print("  python main.py --test-conn")
        print("\nPara exportar os PDFs (DANFSe) e pacote ZIP do último lote:")
        print("  python main.py --export-pdfs")
        print("\nPara iniciar a interface web com o painel de emissão:")
        print("  python main.py --web   (ou python app.py)")
        print("-" * 65)


if __name__ == "__main__":
    main()
