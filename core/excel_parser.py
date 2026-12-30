"""
===============================================================================
Leitor e Sanitizador da Planilha de Clientes Tomadores (ExcelParser)
===============================================================================
Este módulo carrega a relação de clientes a partir do arquivo Excel (`clientes.xlsx`),
aplicando regras defensivas para:
  - Identificar colunas dinamicamente mesmo com variações de acentuação/maiúsculas.
  - Preservar zeros à esquerda em CNPJs (14 dígitos) e CPFs (11 dígitos) que o
    Excel frequentemente remove ao formatar células como número.
  - Converter valores monetários em formatos variados (`R$ 1.500,00`, `1200.50`, `450`).
  - Filtrar clientes já processados com base no arquivo de checkpoint (`progresso.json`).
===============================================================================
"""

import os
import json
import re
import pandas as pd
from typing import List, Dict, Any, Tuple


class ExcelParser:
    """
    Parser resiliente para a planilha de clientes tomadores de serviço.
    """

    @staticmethod
    def load_clients(
        excel_path: str,
        checkpoint_path: str = None,
        resume: bool = False
    ) -> Tuple[List[Dict[str, Any]], List[str]]:
        """
        Carrega e higieniza os registros da planilha Excel de faturamento.

        Args:
            excel_path (str): Caminho para o arquivo `.xlsx`.
            checkpoint_path (str, optional): Caminho para o JSON de progresso (`progresso.json`).
            resume (bool): Se True, ignora os CNPJs que já constam como concluídos no checkpoint.

        Returns:
            Tuple[List[Dict[str, Any]], List[str]]: Lista de dicionários de clientes pendentes
            e lista de CNPJs já concluídos.
        """
        # Verifica existência física da planilha antes de invocar o pandas
        if not os.path.exists(excel_path):
            raise FileNotFoundError(f"Planilha não encontrada: {excel_path}")

        df = pd.read_excel(excel_path)

        # Mapeamento dinâmico de colunas para contornar variações de cabeçalho e acentuação
        col_cnpj = [c for c in df.columns if 'CNPJ' in str(c).upper()][0]
        col_empresa = [c for c in df.columns if any(k in str(c).upper() for k in ['EMPRESA', 'RAZAO', 'NOME'])][0]
        col_valor = [c for c in df.columns if 'VALOR' in str(c).upper()][0]

        desc_cols = [c for c in df.columns if any(k in str(c).upper() for k in ['DISCRIMINA', 'SERVIC', 'DESC'])]
        col_descricao = desc_cols[0] if desc_cols else None

        # Carrega a lista de CNPJs já emitidos anteriormente caso o modo resume esteja ativo
        cnpjs_concluidos = []
        if resume and checkpoint_path and os.path.exists(checkpoint_path):
            try:
                with open(checkpoint_path, 'r', encoding='utf-8') as f:
                    cnpjs_concluidos = json.load(f)
            except Exception:
                cnpjs_concluidos = []

        clients = []
        for _, row in df.iterrows():
            # Extrai apenas os dígitos numéricos do documento (CNPJ ou CPF)
            cnpj_raw = str(row[col_cnpj]).strip() if pd.notna(row[col_cnpj]) else ""
            cnpj_clean = re.sub(r'\D', '', cnpj_raw)

            # Ignora linhas em branco ou sem documento válido
            if not cnpj_clean:
                continue

            # Recompõe zeros à esquerda suprimidos pela formatação numérica do Excel
            if len(cnpj_clean) <= 11:
                cnpj_clean = cnpj_clean.zfill(11)  # CPF (11 dígitos)
            elif len(cnpj_clean) <= 14:
                cnpj_clean = cnpj_clean.zfill(14)  # CNPJ (14 dígitos)

            # Pula o cliente se estivermos retomando um lote e o CNPJ já tiver sido emitido
            if resume and cnpj_clean in cnpjs_concluidos:
                continue

            # Sanitização do valor monetário (suporta float/int nativo ou strings no formato brasileiro)
            raw_valor = row[col_valor]
            valor_float = 0.0
            if isinstance(raw_valor, (int, float)) and pd.notna(raw_valor):
                valor_float = float(raw_valor)
            else:
                raw_str = str(raw_valor).replace('R$', '').replace(' ', '').strip()
                if ',' in raw_str and '.' in raw_str:
                    # Formato '1.500,00' -> remove separador de milhar '.' e troca ',' decimal por '.'
                    raw_str = raw_str.replace('.', '').replace(',', '.')
                elif ',' in raw_str:
                    # Formato '420,50' -> troca ',' decimal por '.'
                    raw_str = raw_str.replace(',', '.')
                try:
                    valor_float = float(raw_str)
                except ValueError:
                    valor_float = 0.0

            # Extrai razão social e discriminação do serviço (com fallback padrão se vazio)
            nome = str(row[col_empresa]).strip() if pd.notna(row[col_empresa]) else ""
            descricao = (
                str(row[col_descricao]).strip()
                if col_descricao and pd.notna(row[col_descricao])
                else "Serviços de Contabilidade e Departamento Pessoal"
            )

            clients.append({
                "cnpj": cnpj_clean,
                "nome": nome,
                "valor": valor_float,
                "descricao": descricao
            })

        return clients, cnpjs_concluidos
