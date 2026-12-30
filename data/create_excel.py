"""
===============================================================================
Gerador da Planilha de Faturamento Mensal (`data/clientes.xlsx`)
===============================================================================
Este script carrega a relação oficial de clientes configurada na variável
`CLIENTES_JSON` do arquivo `.env` (fora do controle de versão Git) e gera
a planilha local `data/clientes.xlsx` aplicando o seletor automático de modo
de emissão mensal:
  - `NORMAL`      (Janeiro a Outubro): Valor base mensal (1.0x).
  - `PARCELA_1_2` (Novembro): Valor base + 50% referente à Parcela anual 1/2.
  - `PARCELA_2_2` (Dezembro): Valor base + 50% referente à Parcela anual 2/2.

Também oferece suporte genérico a rubricas adicionais declaradas no campo
opcional `extras` de cada cliente no `.env` (ex: taxa fixa de departamento
ou serviço específico discriminada dentro do valor base mensal).
===============================================================================
"""

import json
import os
from datetime import datetime
import pandas as pd
from dotenv import load_dotenv


def fmt_brl(valor: float) -> str:
    """
    Formata um valor numérico float no padrão monetário brasileiro (ex: 1500.0 -> '1.500,00').
    """
    return f"{valor:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def load_clients_from_env() -> list[dict]:
    """
    Lê a lista de clientes a partir da variável de ambiente `CLIENTES_JSON` (`.env`).

    Returns:
        list[dict]: Lista de dicionários no formato `{"cnpj": ..., "nome": ..., "valor": ..., "extras": [...]}`.

    Raises:
        ValueError: Se `CLIENTES_JSON` não estiver definida ou contiver JSON inválido.
    """
    load_dotenv()
    raw_json = os.getenv("CLIENTES_JSON", "").strip()
    if not raw_json:
        raise ValueError(
            "Variável 'CLIENTES_JSON' não configurada no arquivo .env. "
            "Configure a lista de clientes no .env usando .env.example como modelo."
        )

    try:
        clients = json.loads(raw_json)
    except json.JSONDecodeError as e:
        raise ValueError(f"Conteúdo inválido em 'CLIENTES_JSON' no .env: {e}")

    if not isinstance(clients, list):
        raise ValueError("A variável 'CLIENTES_JSON' deve ser um array JSON de objetos.")

    return clients


def resolver_modo_emissao(mes_referencia: int = None) -> str:
    """
    Define o modo de emissão com base na variável `MODO_EMISSAO` do `.env` ou no mês atual:
      - 'NORMAL'      : Janeiro a Outubro (1.0x)
      - 'PARCELA_1_2' : Novembro (1.5x -> +50% Parcela anual 1/2)
      - 'PARCELA_2_2' : Dezembro (1.5x -> +50% Parcela anual 2/2)
    """
    modo_env = os.getenv("MODO_EMISSAO", "AUTO").strip().upper()
    if modo_env in ("NORMAL", "PARCELA_1_2", "PARCELA_2_2"):
        return modo_env

    mes_atual = mes_referencia if mes_referencia is not None else datetime.now().month
    if mes_atual == 11:
        return "PARCELA_1_2"
    elif mes_atual == 12:
        return "PARCELA_2_2"
    return "NORMAL"


def gerar_linha_cliente(
    cnpj: str,
    nome: str,
    valor_base: float,
    modo: str,
    extras: list[dict] = None,
):
    """
    Calcula o valor final da nota fiscal e monta a string de discriminação dos serviços
    no layout visual padronizado (Opção 1), suportando rubricas adicionais (`extras`).
    """
    extras_list = extras or []
    total_extras = round(sum(float(item.get("valor", 0.0)) for item in extras_list), 2)
    valor_principal = round(float(valor_base) - total_extras, 2)

    partes_desc = [f"Serviços de Contabilidade e Departamento Pessoal: R$ {fmt_brl(valor_principal)}"]
    for item in extras_list:
        label = str(item.get("label", "Adicional")).strip()
        val_extra = round(float(item.get("valor", 0.0)), 2)
        partes_desc.append(f"{label}: R$ {fmt_brl(val_extra)}")

    if modo in ("PARCELA_1_2", "PARCELA_2_2"):
        label_parcela = "1/2" if modo == "PARCELA_1_2" else "2/2"
        valor_parcela = round(float(valor_base) * 0.5, 2)
        valor_total = round(float(valor_base) + valor_parcela, 2)
        partes_desc.append(f"Parcela anual {label_parcela}: R$ {fmt_brl(valor_parcela)}")
    else:
        valor_total = round(float(valor_base), 2)

    descricao = " | ".join(partes_desc)
    return [cnpj, nome, valor_total, descricao]


def build_excel(
    output_path: str = None,
    modo: str = None,
    clientes_data: list[dict] = None,
) -> pd.DataFrame:
    """
    Constrói o DataFrame completo dos clientes e salva o arquivo Excel local em disco.
    """
    clientes = clientes_data if clientes_data is not None else load_clients_from_env()
    modo_ativo = modo if modo else resolver_modo_emissao()

    rows = [
        gerar_linha_cliente(
            cnpj=str(c["cnpj"]),
            nome=str(c["nome"]),
            valor_base=float(c["valor"]),
            modo=modo_ativo,
            extras=c.get("extras"),
        )
        for c in clientes
    ]

    df = pd.DataFrame(rows, columns=["CNPJ", "Nome da empresa", "VALOR", "Discriminação dos Serviços"])
    if output_path is None:
        current_dir = os.path.dirname(os.path.abspath(__file__))
        output_path = os.path.join(current_dir, "clientes.xlsx")

    df.to_excel(output_path, index=False)
    return df


if __name__ == "__main__":  # pragma: no cover
    modo_ativo = resolver_modo_emissao()
    df_gerado = build_excel(modo=modo_ativo)
    print(f"Modo ativo: {modo_ativo}")
    print(f"Total de clientes: {len(df_gerado)} | Soma Total: R$ {df_gerado['VALOR'].sum():.2f}")
