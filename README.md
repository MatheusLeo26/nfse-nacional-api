# NFS-e Nacional API Automation (ADN / SEFIN Nacional v1.01)

Sistema completo em Python para emissão e gerenciamento em lote de Notas Fiscais de Serviço Eletrônicas (**NFS-e Padrão Nacional**) diretamente via **API REST oficial da SEFIN Nacional / Ambiente de Dados Nacional (ADN)** utilizando autenticação mútua por Certificado Digital A1 (**mTLS**) e assinatura digital **XMLDSIG (RSA-SHA256 + C14N 1.0)**.

---

## Principais Recursos

1. **Comunicação Direta mTLS (100% Sem Navegador / Sem CAPTCHA):**
   - Conexão direta com `https://sefin.nfse.gov.br/SefinNacional` (Produção) e `https://sefin.producaorestrita.nfse.gov.br/SefinNacional` (Homologação) apresentando a cadeia completa ICP-Brasil extraída do arquivo `.pfx`.
2. **Conformidade Integral com o Esquema XSD v1.01 e Reforma Tributária (IBS/CBS):**
   - **Tributação de Serviços (Itu/SP - IBGE `3523909`)**: `<cTribNac>171901</cTribNac>`, subitem municipal `<cTribMun>001</cTribMun>` (`17.19.01.001`) e `<cNBS>113022100</cNBS>` (`1.1302.21.00` - *Serviços de contabilidade*).
   - **Simples Nacional ME/EPP**: `<opSimpNac>3</opSimpNac>`, `<regApTribSN>1</regApTribSN>` e alíquota mensal configurável em `<pTotTribSN>`.
   - **Reforma Tributária (`<IBSCBS>`)**: Indicador da operação `<cIndOp>100301</cIndOp>`, `<CST>200</CST>` (*Alíquota Reduzida*) e `<cClassTrib>200052</cClassTrib>` (*Profissões intelectuais com redução de 30%*), incluindo preenchimento automático do endereço oficial do tomador (`<end>`).
3. **Seletor Automático de Modo de Emissão Mensal (`data/create_excel.py`):**
   - Lê os dados sensíveis dos clientes exclusivamente da variável `CLIENTES_JSON` no `.env` (nunca versionados no Git).
   - **`NORMAL` (Janeiro a Outubro)**: Valor mensal padrão (`1.0x`).
   - **`PARCELA_1_2` (Novembro)**: Acréscimo automático de `+50%` discriminando `| Parcela anual 1/2: R$ ...`.
   - **`PARCELA_2_2` (Dezembro)**: Acréscimo automático de `+50%` discriminando `| Parcela anual 2/2: R$ ...`.
   - Suporte genérico a rubricas adicionais (`extras`) dentro da configuração do cliente no `.env`.
4. **Cancelamento Eletrônico via API (`e101101`):**
   - Geração e assinatura de `<pedRegEvento versao="1.01">` e transmissão para `POST /nfse/{chaveAcesso}/eventos`.
5. **Exportação Pós-Emissão de PDFs (DANFSe) e Compactação ZIP (`core/pdf_exporter.py`):**
   - Geração/download automatizado dos PDFs (DANFSe A4) de todas as notas emitidas, organização conjunta com os XMLs autorizados e planilha de conferência, e compactação em arquivo `.zip` direto para envio ao escritório contábil (`python main.py --export-pdfs`).
6. **Suíte Completa de Testes Unitários (>95% de Cobertura):**
   - Pasta dedicada `tests/` com fixtures reutilizáveis centralizadas em `tests/fixtures/shared_fixtures.py` (usando apenas dados fictícios) e relatório automático de cobertura linha a linha.

---

## Estrutura do Projeto

```text
nfse-nacional-api/
|-- certs/                         # Certificados digitais A1 (.pfx) - ignorados no Git
|-- core/
|   |-- __init__.py
|   |-- cert_manager.py            # Extração de chaves PKCS#12 e túnel mTLS com cadeia ICP-Brasil
|   |-- dps_builder.py             # Construtor XML v1.01 (DPS e Eventos) e assinador XMLDSIG
|   |-- adn_client.py              # Cliente HTTP mTLS (emissão, consulta e cancelamento e101101)
|   |-- excel_parser.py            # Leitura e sanitização da planilha Excel e checkpoint
|   '-- pdf_exporter.py            # Exportação em lote de PDFs (DANFSe A4) e empacotamento ZIP
|-- data/
|   |-- create_excel.py            # Gerador automático da planilha a partir de CLIENTES_JSON (.env)
|   |-- clientes.xlsx              # Planilha gerada localmente (ignorada no Git)
|   '-- enderecos_tomadores.json   # Cache local dos endereços dos tomadores (ignorado no Git)
|-- tests/                         # Suíte de testes unitários (>95% de cobertura)
|   |-- conftest.py                # Rastreador de cobertura AST/settrace e registro de fixtures
|   |-- fixtures/
|   |   '-- shared_fixtures.py     # Fixtures reutilizáveis (chaves RSA, PFX, clientes fictícios, Flask)
|   |-- test_cert_manager.py
|   |-- test_dps_builder.py
|   |-- test_adn_client.py
|   |-- test_excel_parser.py
|   |-- test_pdf_exporter.py
|   |-- test_create_excel.py
|   |-- test_app.py
|   '-- test_main.py
|-- output/                        # XMLs emitidos, relatórios JSON e logs (ignorados no Git)
|-- templates/                     # Interface web visual (HTML5/CSS3)
|-- static/                        # Assets estáticos
|-- .env.example                   # Modelo de variáveis de ambiente
|-- pytest.ini                     # Configuração padrão do Pytest
|-- requirements.txt               # Dependências do projeto
|-- main.py                        # Utilitário CLI de diagnóstico e execução
'-- app.py                         # Servidor Web Flask e worker de emissão em lote
```

---

## Configuração (`.env`)

Copie o arquivo `.env.example` para `.env` e preencha os dados sensíveis da sua empresa e carteira de clientes (o `.env` é ignorado pelo Git):

```ini
AMBIENTE=HOMOLOGACAO
MODO_EMISSAO=AUTO # AUTO (Nov=PARCELA_1_2, Dez=PARCELA_2_2, Outros=NORMAL), NORMAL, PARCELA_1_2, PARCELA_2_2

PRESTADOR_CNPJ=00000000000191
PRESTADOR_INSCRICAO_MUNICIPAL=
PRESTADOR_COD_MUNICIPIO_IBGE=3523909
PRESTADOR_REGIME_TRIBUTARIO=1

CERT_PATH=certs/seu_certificado.pfx
CERT_PASSWORD=sua_senha

SERVICO_COD_TRIBUTACAO_NACIONAL=17.19.01
SERVICO_COD_TRIBUTACAO_MUNICIPAL=001
SERVICO_NBS=1.1302.21.00
SERVICO_CST_IBSCBS=200
SERVICO_CLASS_TRIB_IBSCBS=200052
SERVICO_IND_OP_IBSCBS=100301
SERVICO_DESCRICAO_PADRAO=Serviços de Contabilidade e Departamento Pessoal
SERVICO_ALIQUOTA_ISS=2.35
SERVICO_TRIBUTACAO_ISS=1

SERIE_DPS=1
PROXIMO_NUMERO_DPS=1

CLIENTES_JSON='[{"cnpj": "11222333000181", "nome": "CLIENTE EXEMPLO ALFA LTDA", "valor": 500.0}]'
```

---

## Como Executar

### 1. Gerar/atualizar a planilha `data/clientes.xlsx` a partir do `.env`:
```bash
python data/create_excel.py
```

### 2. Validar o XML da DPS ou testar a conexão mTLS via CLI:
```bash
python main.py --test-xml
python main.py --test-conn
```

### 3. Iniciar o Painel Web Gráfico (Flask):
```bash
python app.py
```

### 4. Executar a Suíte de Testes Unitários e Relatório de Cobertura:
```bash
python -m pytest
```
