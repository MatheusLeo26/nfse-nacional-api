"""
Gerador legado de planilha Excel a partir da variável `CLIENTES_JSON` no `.env`.
"""

import json
import os
import pandas as pd
from dotenv import load_dotenv

load_dotenv()

raw_clientes = os.getenv("CLIENTES_JSON", "").strip()
if not raw_clientes:
    raise ValueError("Configure a variável 'CLIENTES_JSON' no arquivo .env para gerar a planilha.")

clientes = json.loads(raw_clientes)
rows = [
    [
        c["cnpj"],
        c["nome"],
        float(c["valor"]),
        os.getenv("SERVICO_DESCRICAO_PADRAO", "Serviços de Contabilidade e Departamento Pessoal"),
    ]
    for c in clientes
]

df = pd.DataFrame(rows, columns=["CNPJ", "Nome da empresa", "VALOR", "Discriminação dos Serviços"])
current_dir = os.path.dirname(os.path.abspath(__file__))
excel_path = os.path.join(current_dir, "clientes.xlsx")
df.to_excel(excel_path, index=False)
print(f"Arquivo clientes.xlsx criado com sucesso em: {excel_path}")
