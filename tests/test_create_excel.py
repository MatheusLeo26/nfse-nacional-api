"""
===============================================================================
Testes Unitários do Módulo `data/create_excel.py`
===============================================================================
Valida a formatação monetária brasileira (`fmt_brl`), o carregamento seguro de
clientes via variável `CLIENTES_JSON` (`.env`), o seletor automático de modo
mensal (`resolver_modo_emissao`), a montagem das descrições com rubricas extras
e a geração da planilha Excel usando apenas dados fictícios de teste.
===============================================================================
"""

import json
import pytest
from data.create_excel import (
    fmt_brl,
    load_clients_from_env,
    resolver_modo_emissao,
    gerar_linha_cliente,
    build_excel,
)


def test_fmt_brl():
    """Verifica a formatação de floats para o padrão monetário brasileiro."""
    assert fmt_brl(420.0) == "420,00"
    assert fmt_brl(1500.0) == "1.500,00"
    assert fmt_brl(262.5) == "262,50"


def test_load_clients_from_env_validation(monkeypatch):
    """
    Testa a leitura de `CLIENTES_JSON` a partir das variáveis de ambiente e
    todas as validações para entrada ausente, JSON inválido ou formato incorreto.
    """
    monkeypatch.setattr("data.create_excel.load_dotenv", lambda: None)

    monkeypatch.setenv("CLIENTES_JSON", "")
    with pytest.raises(ValueError, match="não configurada"):
        load_clients_from_env()

    monkeypatch.setenv("CLIENTES_JSON", "{json_invalido")
    with pytest.raises(ValueError, match="Conteúdo inválido"):
        load_clients_from_env()

    monkeypatch.setenv("CLIENTES_JSON", '{"cnpj": "11222333000181"}')
    with pytest.raises(ValueError, match="array JSON"):
        load_clients_from_env()

    sample_json = json.dumps([
        {"cnpj": "11222333000181", "nome": "CLIENTE EXEMPLO ALFA LTDA", "valor": 450.0}
    ])
    monkeypatch.setenv("CLIENTES_JSON", sample_json)
    loaded = load_clients_from_env()
    assert len(loaded) == 1
    assert loaded[0]["cnpj"] == "11222333000181"


def test_resolver_modo_emissao(monkeypatch):
    """
    Testa a resolução automática do modo de emissão por mês (1..10 -> NORMAL,
    11 -> PARCELA_1_2, 12 -> PARCELA_2_2) e a sobrescrita via variável `MODO_EMISSAO`.
    """
    monkeypatch.setenv("MODO_EMISSAO", "AUTO")
    assert resolver_modo_emissao(mes_referencia=5) == "NORMAL"
    assert resolver_modo_emissao(mes_referencia=11) == "PARCELA_1_2"
    assert resolver_modo_emissao(mes_referencia=12) == "PARCELA_2_2"

    # Testa forçamento explícito via .env
    monkeypatch.setenv("MODO_EMISSAO", "PARCELA_2_2")
    assert resolver_modo_emissao(mes_referencia=3) == "PARCELA_2_2"


def test_gerar_linha_cliente_todos_os_modos():
    """
    Verifica o cálculo de valores e a descrição detalhada (Opção 1) tanto para
    empresas padrão quanto para clientes com rubricas extras nos 3 modos.
    """
    extras_cond = [{"label": "Contagem de Cartão de Ponto", "valor": 300.0}]

    # 1. Empresa padrão em PARCELA_1_2 (Novembro)
    row_p1 = gerar_linha_cliente("11222333000181", "CLIENTE EXEMPLO ALFA LTDA", 420.00, "PARCELA_1_2")
    assert row_p1[2] == 630.00
    assert row_p1[3] == "Serviços de Contabilidade e Departamento Pessoal: R$ 420,00 | Parcela anual 1/2: R$ 210,00"

    # 2. Cliente com rubrica extra em PARCELA_2_2 (Dezembro)
    row_cond_p2 = gerar_linha_cliente(
        "22333444000195",
        "CONDOMINIO EXEMPLO BETA",
        3100.00,
        "PARCELA_2_2",
        extras=extras_cond,
    )
    assert row_cond_p2[2] == 4650.00
    assert row_cond_p2[3] == (
        "Serviços de Contabilidade e Departamento Pessoal: R$ 2.800,00 | "
        "Contagem de Cartão de Ponto: R$ 300,00 | "
        "Parcela anual 2/2: R$ 1.550,00"
    )

    # 3. Empresa padrão e cliente com extra no modo NORMAL (Janeiro a Outubro)
    row_norm = gerar_linha_cliente("11222333000181", "CLIENTE EXEMPLO ALFA LTDA", 450.00, "NORMAL")
    assert row_norm[2] == 450.00
    assert row_norm[3] == "Serviços de Contabilidade e Departamento Pessoal: R$ 450,00"

    row_cond_norm = gerar_linha_cliente(
        "22333444000195",
        "CONDOMINIO EXEMPLO BETA",
        3100.00,
        "NORMAL",
        extras=extras_cond,
    )
    assert row_cond_norm[2] == 3100.00
    assert row_cond_norm[3] == (
        "Serviços de Contabilidade e Departamento Pessoal: R$ 2.800,00 | "
        "Contagem de Cartão de Ponto: R$ 300,00"
    )


def test_build_excel_creates_valid_spreadsheet(tmp_path, monkeypatch):
    """
    Garante que `build_excel` lê `CLIENTES_JSON` do `.env` e gera o arquivo `.xlsx`
    com os cálculos exatos nos modos `NORMAL` e `PARCELA_1_2`.
    """
    monkeypatch.setattr("data.create_excel.load_dotenv", lambda: None)
    clientes_ficticios = [
        {"cnpj": "11222333000181", "nome": "CLIENTE EXEMPLO ALFA LTDA", "valor": 450.0},
        {
            "cnpj": "22333444000195",
            "nome": "CONDOMINIO EXEMPLO BETA",
            "valor": 3100.0,
            "extras": [{"label": "Contagem de Cartão de Ponto", "valor": 300.0}],
        },
    ]
    monkeypatch.setenv("CLIENTES_JSON", json.dumps(clientes_ficticios))

    out_file_norm = tmp_path / "clientes_normal.xlsx"
    df_norm = build_excel(output_path=str(out_file_norm), modo="NORMAL")
    assert out_file_norm.exists()
    assert len(df_norm) == 2
    assert round(df_norm["VALOR"].sum(), 2) == 3550.00

    out_file = tmp_path / "clientes_gerado.xlsx"
    df = build_excel(output_path=str(out_file), modo="PARCELA_1_2", clientes_data=clientes_ficticios)
    assert out_file.exists()
    assert len(df) == 2
    assert round(df["VALOR"].sum(), 2) == 5325.00
