"""
===============================================================================
NFS-e Nacional API Automation - Servidor Web & Painel de Controle (Flask)
===============================================================================
Este módulo fornece a interface gráfica web e a API REST local para controle
da emissão em lote de Notas Fiscais de Serviço Eletrônicas (NFS-e Nacional).

Arquitetura e Fluxo de Execução:
  1. Frontend: HTML5/CSS3/Vanilla JS (templates/index.html) com painel visual moderno.
  2. Backend: Flask em localhost:5000 servindo endpoints REST protegidos por token de sessão.
  3. Processamento em Segundo Plano: A emissão das notas roda em uma Thread separada
     (threading.Thread), evitando que o navegador trave durante a comunicação com a SEFIN.
  4. Controle de Fluxo: Suporte a Pausar (pause), Retomar (resume) e Editar dados
     em tempo real utilizando primitivas de sincronização (threading.Event).
  5. Comunicação Segura: Todas as chamadas para a API Federal utilizam mTLS com Certificado A1.
===============================================================================
"""

import sys

# -----------------------------------------------------------------------------
# Configuração de Codificação do Terminal (Windows Console UTF-8)
# -----------------------------------------------------------------------------
if hasattr(sys.stdout, 'reconfigure'):
    try:
        sys.stdout.reconfigure(encoding='utf-8')
        sys.stderr.reconfigure(encoding='utf-8')
    except Exception:
        pass

import threading
import time
import webbrowser
import os
import re
import json
import glob
import secrets
import logging
from pathlib import Path
from datetime import datetime
from flask import Flask, render_template, request, jsonify
from dotenv import load_dotenv
import pandas as pd

# Módulos do núcleo da automação
from core.cert_manager import CertificateManager  # Criptografia e extração de chaves do .pfx
from core.dps_builder import DPSBuilder            # Construção e assinatura XMLDSIG da DPS
from core.adn_client import ADNClient              # Conexão mTLS com o Ambiente de Dados Nacional (ADN)
from core.excel_parser import ExcelParser          # Processamento resiliente da planilha Excel

# Carrega variáveis de ambiente do arquivo .env
load_dotenv()

# -----------------------------------------------------------------------------
# Configuração de Logs e Diretórios de Saída
# -----------------------------------------------------------------------------
# Os arquivos gerados ficam na pasta 'output/':
#   - output/notas/          -> XMLs das DPSs assinadas e das NFS-e autorizadas
#   - output/progresso.json  -> Checkpoint de CNPJs já emitidos
#   - output/nfse_api.log    -> Log de auditoria e erros técnicos
os.makedirs('output', exist_ok=True)
os.makedirs('output/notas', exist_ok=True)

logger = logging.getLogger('nfse_security')
logger.setLevel(logging.INFO)
fh = logging.FileHandler('output/nfse_api.log', encoding='utf-8')
formatter = logging.Formatter('%(asctime)s - %(name)s - %(levelname)s - %(message)s')
fh.setFormatter(formatter)
logger.addHandler(fh)

# Token aleatório gerado a cada inicialização para proteger chamadas internas da API contra CSRF
SESSION_TOKEN = secrets.token_hex(32)

# Inicialização da aplicação Flask
app = Flask(__name__)
app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SECURE=True,
    SESSION_COOKIE_SAMESITE='Lax'
)

# -----------------------------------------------------------------------------
# Estado Global da Automação (Thread-Safe Status)
# -----------------------------------------------------------------------------
# Este dicionário é consumido periodicamente pelo frontend (/api/status)
# para atualizar a barra de progresso, contador de notas e mensagens em tempo real.
automation_status = {
    "is_running": False,       # Se o lote está sendo processado no momento
    "is_paused": False,        # Se o usuário clicou no botão "Pausar"
    "message": "Sistema pronto para emissão via API Nacional.",
    "error": None,             # Mensagem de erro caso ocorra falha crítica
    "total": 0,                # Total de clientes a processar
    "processed": 0,            # Quantidade de notas já processadas no lote atual
    "current_client": ""       # Nome do cliente que está sendo emitido no segundo atual
}

# Evento de sincronização entre Threads para pausar e continuar o loop sem matar o processo
pause_event = threading.Event()
pause_event.set()  # Inicia desimpedido (set = rodando, clear = pausado)

# Armazena em memória a lista de clientes revisada pelo usuário no modal da tela
active_clients = []


# -----------------------------------------------------------------------------
# Worker de Emissão em Lote (Executado em Segundo Plano via Thread)
# -----------------------------------------------------------------------------
def run_api_batch(aliquota_iss: float, serie_dps: str = "1", numero_inicial_dps: int = 1):
    """
    Função principal executada em segundo plano para emitir notas de todo o lote.
    
    Passo a passo da rotina:
      1. Lê credenciais e configurações do .env (CNPJ, certificado, alíquota).
      2. Abre o certificado A1 (.pfx) e configura o túnel seguro mTLS.
      3. Lê a planilha 'data/clientes.xlsx' e recupera o progresso anterior (checkpoint).
      4. Para cada tomador de serviço:
         a. Verifica se o usuário pediu pausa (pause_event.wait()).
         b. Gera o XML oficial da DPS com os 45 caracteres de ID e códigos fiscais (171901/113022100).
         c. Assina o XML digitalmente via XMLDSIG (C14N 1.0).
         d. Compacta em GZip + Base64 e transmite via POST /nfse para a SEFIN Nacional.
         e. Se autorizada: salva o XML da NFS-e e grava o CNPJ no 'progresso.json'.
         f. Se rejeitada: registra os códigos de erro retornados pelo Fisco.
      5. Gera o relatório consolidado de encerramento em 'output/relatorio_emissao_*.json'.
    """
    global automation_status, active_clients
    automation_status["is_running"] = True
    automation_status["is_paused"] = False
    automation_status["error"] = None
    automation_status["message"] = "Carregando certificado e preparando lote..."

    cert_mgr = None
    adn_client = None

    try:
        # 1. Carrega configurações do ambiente
        ambiente = os.getenv("AMBIENTE", "HOMOLOGACAO").upper()
        cert_path = os.getenv("CERT_PATH", "certs/certificado.pfx")
        cert_pass = os.getenv("CERT_PASSWORD", "")
        prestador_cnpj = os.getenv("PRESTADOR_CNPJ", "").strip()

        if not prestador_cnpj:
            raise ValueError("PRESTADOR_CNPJ não configurado no arquivo .env!")

        if not os.path.exists(cert_path):
            raise FileNotFoundError(
                f"Certificado não encontrado em: '{cert_path}'. "
                "Por favor, insira o seu certificado digital A1 (.pfx) na pasta 'certs/' e revise o .env."
            )

        # 2. Inicializa o Certificado e o Cliente HTTP com mTLS
        cert_mgr = CertificateManager(cert_path, cert_pass)
        adn_client = ADNClient(cert_mgr, ambiente=ambiente)
        
        # 3. Prepara os dados tributários padrão do prestador (Contabilidade Itu)
        prestador_config = {
            "cnpj": prestador_cnpj,
            "inscricao_municipal": os.getenv("PRESTADOR_INSCRICAO_MUNICIPAL", ""),
            "cod_ibge": os.getenv("PRESTADOR_COD_MUNICIPIO_IBGE", "3523909"),  # Itu/SP
            "regime_tributario": os.getenv("PRESTADOR_REGIME_TRIBUTARIO", "1"),  # 1 = Simples Nacional
            "cod_tributacao_nacional": os.getenv("SERVICO_COD_TRIBUTACAO_NACIONAL", "17.19.01"),
            "cod_tributacao_municipal": os.getenv("SERVICO_COD_TRIBUTACAO_MUNICIPAL", "001"),
            "cod_nbs": os.getenv("SERVICO_NBS", "1.1302.21.00"),
            "cst_ibscbs": os.getenv("SERVICO_CST_IBSCBS", "200"),
            "class_trib_ibscbs": os.getenv("SERVICO_CLASS_TRIB_IBSCBS", "200052"),
            "ind_op_ibscbs": os.getenv("SERVICO_IND_OP_IBSCBS", "100301"),
            "tributacao_iss": os.getenv("SERVICO_TRIBUTACAO_ISS", "1")
        }
        dps_builder = DPSBuilder(prestador_config, ambiente=ambiente)
        private_key, certificate, additional_certs = cert_mgr.get_signing_credentials()

        # 4. Carrega a planilha de clientes e o checkpoint de notas já emitidas
        excel_path = "data/clientes.xlsx"
        checkpoint_path = "output/progresso.json"

        if not active_clients:
            clients, concluidos = ExcelParser.load_clients(excel_path, checkpoint_path=checkpoint_path, resume=True)
            active_clients = clients
        else:
            concluidos = []
            if os.path.exists(checkpoint_path):
                try:
                    with open(checkpoint_path, 'r', encoding='utf-8') as f:
                        concluidos = json.load(f)
                except Exception:
                    concluidos = []

        automation_status["total"] = len(active_clients)
        automation_status["processed"] = 0

        current_n_dps = int(os.getenv("PROXIMO_NUMERO_DPS", numero_inicial_dps))
        serie = os.getenv("SERIE_DPS", serie_dps)

        relatorio_notas = []
        notas_dir = Path("output/notas")
        notas_dir.mkdir(parents=True, exist_ok=True)

        # 5. Loop principal de emissão nota por nota
        for i, client in enumerate(active_clients):
            # Suporte ao botão Pausar da interface
            if not pause_event.is_set():
                automation_status["is_paused"] = True
                automation_status["message"] = "Automação pausada pelo usuário."
            
            # Bloqueia a execução aqui se o pause_event foi limpo (pause)
            pause_event.wait()
            automation_status["is_paused"] = False

            cnpj_atual = client["cnpj"]
            nome_atual = client["nome"]
            valor_atual = client["valor"]
            desc_atual = client.get("descricao", "Serviços de Contabilidade e Departamento Pessoal")

            automation_status["current_client"] = nome_atual
            automation_status["message"] = f"Emitindo {i+1}/{len(active_clients)}: {nome_atual} (R$ {valor_atual:.2f})"

            # Passo A: Monta a estrutura da DPS no padrão XSD nacional
            xml_dps = dps_builder.build_xml(
                tomador_documento=cnpj_atual,
                tomador_nome=nome_atual,
                valor=valor_atual,
                discriminacao=desc_atual,
                numero_dps=current_n_dps,
                serie_dps=serie,
                aliquota_iss=aliquota_iss
            )

            # Passo B: Assina digitalmente com a chave privada ICP-Brasil (XMLDSIG C14N 1.0)
            xml_assinado = dps_builder.sign_xml(
                xml_dps,
                private_key=private_key,
                certificate=certificate,
                additional_certs=additional_certs
            )

            # Grava em disco o XML da DPS assinada antes de transmitir (backup de segurança)
            dps_file = notas_dir / f"dps_{serie}_{current_n_dps}_{cnpj_atual}.xml"
            with open(dps_file, "w", encoding="utf-8") as f:
                f.write(xml_assinado)

            # Passo C: Transmite via mTLS para o endpoint POST /nfse da SEFIN
            res = adn_client.emitir_dps(xml_assinado)

            # Passo D: Processa o retorno da Receita Federal
            if res.get("success"):
                data = res.get("data", {})
                chave_acesso = data.get("chaveAcesso", f"DPS_{current_n_dps}")
                numero_nfse = data.get("numeroNfse", "Processada")

                # Se a SEFIN retornou o XML oficial da NFS-e descompactado, salvamos em disco
                if "nfseXml" in data:
                    nfse_file = notas_dir / f"nfse_{chave_acesso}.xml"
                    with open(nfse_file, "w", encoding="utf-8") as f:
                        f.write(data["nfseXml"])

                # Atualiza o checkpoint para não reemitir essa nota caso o lote seja reiniciado
                concluidos.append(cnpj_atual)
                with open(checkpoint_path, 'w', encoding='utf-8') as f:
                    json.dump(concluidos, f, indent=2)

                relatorio_notas.append({
                    "cnpj": cnpj_atual,
                    "empresa": nome_atual,
                    "valor": valor_atual,
                    "status": "Sucesso",
                    "numero_dps": current_n_dps,
                    "chave_acesso": chave_acesso,
                    "numero_nfse": numero_nfse
                })
                logger.info(f"NFS-e emitida com sucesso: {nome_atual} ({cnpj_atual}) - Chave: {chave_acesso}")
            else:
                erros = res.get("data", {}).get("erros", res.get("data"))
                msg_erro = f"Rejeição ADN: {erros}"
                logger.error(f"Erro ao emitir DPS para {nome_atual} ({cnpj_atual}): {msg_erro}")
                relatorio_notas.append({
                    "cnpj": cnpj_atual,
                    "empresa": nome_atual,
                    "valor": valor_atual,
                    "status": "Erro",
                    "erro": str(erros)
                })

            current_n_dps += 1
            automation_status["processed"] = i + 1

        # 6. Salva relatório consolidado da execução com data e hora
        timestamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
        relatorio_path = f"output/relatorio_emissao_{timestamp}.json"
        with open(relatorio_path, 'w', encoding='utf-8') as f:
            json.dump(relatorio_notas, f, indent=2, ensure_ascii=False)

        automation_status["message"] = f"Lote finalizado! {automation_status['processed']} notas processadas."

    except Exception as e:
        logger.exception("Erro crítico durante emissão em lote via API")
        automation_status["error"] = str(e)
        automation_status["message"] = f"Erro: {str(e)}"
    finally:
        # Garante que o estado seja resetado e os arquivos temporários de certificados sejam limpos
        automation_status["is_running"] = False
        automation_status["is_paused"] = False
        if adn_client:
            adn_client.close()


# -----------------------------------------------------------------------------
# Filtros de Segurança Web (Middlewares)
# -----------------------------------------------------------------------------
@app.before_request
def security_checks():
    """
    Bloqueia acessos indevidos antes que cheguem aos controladores:
      - Impede leitura direta de arquivos de código (.py, .env, .git).
      - Exige cabeçalho 'X-Access-Token' válido em todas as chamadas /api/*.
    """
    path = request.path.lower()
    blocked_extensions = ['.map', '.tsx', '.ts', '.jsx', '.env', '.py', '.yml', '.yaml', '.git']
    if any(path.endswith(ext) for ext in blocked_extensions) or '/.git' in path:
        return jsonify({"error": "Acesso proibido."}), 403

    if path.startswith('/api/'):
        client_token = request.headers.get('X-Access-Token')
        if not client_token or client_token != SESSION_TOKEN:
            return jsonify({"success": False, "message": "Acesso não autorizado."}), 401


@app.after_request
def add_security_headers(response):
    """Aplica cabeçalhos HTTP de segurança recomendados (CSP, Anti-Clickjacking, etc.)."""
    response.headers['Content-Security-Policy'] = (
        "default-src 'self'; "
        "script-src 'self' 'unsafe-inline'; "
        "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
        "font-src 'self' https://fonts.gstatic.com; "
        "img-src 'self' data: https://via.placeholder.com; "
        "connect-src 'self';"
    )
    response.headers['X-Frame-Options'] = 'DENY'
    response.headers['X-Content-Type-Options'] = 'nosniff'
    response.headers['Referrer-Policy'] = 'strict-origin-when-cross-origin'
    return response


# -----------------------------------------------------------------------------
# Rotas e Endpoints da Aplicação (HTTP Controller)
# -----------------------------------------------------------------------------

@app.route('/')
def index():
    """Serve a página HTML do painel visual injetando o token de segurança da sessão."""
    return render_template('index.html', token=SESSION_TOKEN)


@app.route('/api/data', methods=['GET'])
def get_data():
    """
    Lê a planilha 'data/clientes.xlsx' via Pandas e retorna a lista em JSON.
    Alimenta a tabela interativa do modal de revisão de dados no frontend.
    """
    try:
        excel_path = "data/clientes.xlsx"
        checkpoint_path = "output/progresso.json"
        clients, concluidos = ExcelParser.load_clients(excel_path, checkpoint_path=checkpoint_path, resume=False)
        return jsonify({
            "success": True,
            "data": clients,
            "concluidos": concluidos
        })
    except Exception as e:
        return jsonify({"success": False, "message": str(e)}), 500


@app.route('/api/status', methods=['GET'])
def get_status():
    """
    Endpoint de sondagem (polling) chamado a cada 1 segundo pelo navegador
    para mover a barra de progresso e exibir o cliente que está sendo emitido.
    """
    return jsonify(automation_status)


@app.route('/api/start', methods=['POST'])
def start_automation():
    """
    Inicia a execução do lote de notas em segundo plano.
    Recebe a alíquota de ISS configurada e a lista opcional de clientes revisados.
    """
    global active_clients
    if automation_status["is_running"]:
        return jsonify({"success": False, "message": "Automação já está em andamento."})

    data = request.get_json() or {}
    try:
        aliquota = float(data.get("aliquota", 2.0))
    except (ValueError, TypeError):
        aliquota = 2.0

    # Se o usuário fez alterações de valores/descrições no modal da tela
    if "clientes" in data and isinstance(data["clientes"], list):
        active_clients = data["clientes"]
    else:
        active_clients = []

    # Libera a execução e dispara o worker em uma Thread independente
    pause_event.set()
    thread = threading.Thread(target=run_api_batch, args=(aliquota,))
    thread.daemon = True
    thread.start()

    return jsonify({"success": True, "message": "Emissão via API iniciada!"})


@app.route('/api/pause', methods=['POST'])
def pause_automation():
    """Pausa a execução do lote de notas no próximo intervalo seguro."""
    if not automation_status["is_running"]:
        return jsonify({"success": False, "message": "Automação não está em execução."})
    pause_event.clear()  # Bloqueia a Thread de background na próxima chamada pause_event.wait()
    automation_status["is_paused"] = True
    return jsonify({"success": True, "message": "Pausa solicitada com sucesso."})


@app.route('/api/resume', methods=['POST'])
def resume_automation():
    """Retoma a execução de onde parou, permitindo atualizar os dados dos clientes pendentes."""
    global active_clients
    if not automation_status["is_running"]:
        return jsonify({"success": False, "message": "Automação não está em execução."})

    data = request.get_json() or {}
    if data and "clientes" in data and isinstance(data["clientes"], list):
        active_clients = data["clientes"]

    pause_event.set()  # Destrava a Thread de background
    automation_status["is_paused"] = False
    return jsonify({"success": True, "message": "Execução retomada!"})


@app.route('/api/report', methods=['GET'])
def get_report():
    """Retorna os dados do relatório de emissão mais recente salvo em disco."""
    try:
        relatorios = sorted(glob.glob("output/relatorio_emissao_*.json"), reverse=True)
        if not relatorios:
            return jsonify({"success": False, "message": "Nenhum relatório encontrado ainda."})

        with open(relatorios[0], 'r', encoding='utf-8') as f:
            data = json.load(f)
        return jsonify({"success": True, "data": data})
    except Exception as e:
        return jsonify({"success": False, "message": str(e)}), 500


@app.route('/api/test-connection', methods=['GET', 'POST'])
def test_connection():
    """
    Testa o carregamento do Certificado Digital A1 e valida o handshake mTLS
    com a SEFIN Nacional diretamente pela interface web (ou via chamada AJAX).
    """
    try:
        ambiente = os.getenv("AMBIENTE", "HOMOLOGACAO").upper()
        cert_path = os.getenv("CERT_PATH", "certs/certificado.pfx")
        cert_pass = os.getenv("CERT_PASSWORD", "")

        if not os.path.exists(cert_path):
            return jsonify({
                "success": False,
                "message": f"Certificado digital não encontrado no caminho: '{cert_path}'. Adicione o arquivo .pfx na pasta 'certs/'."
            }), 400

        cert_mgr = CertificateManager(cert_path, cert_pass)
        adn_client = ADNClient(cert_mgr, ambiente=ambiente)
        result = adn_client.test_connection()
        adn_client.close()

        return jsonify(result)
    except Exception as e:
        return jsonify({"success": False, "message": f"Erro ao testar conexão: {str(e)}"}), 500


# -----------------------------------------------------------------------------
# Inicialização Direta do Servidor
# -----------------------------------------------------------------------------
if __name__ == '__main__':
    print(f"[*] Servidor Web iniciado em http://localhost:5000")
    print(f"[*] Token de sessão gerado com sucesso.")
    app.run(host='127.0.0.1', port=5000, debug=False)
