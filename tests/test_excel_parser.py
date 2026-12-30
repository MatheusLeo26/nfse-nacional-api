"""
===============================================================================
Testes Unitários do Módulo `core/excel_parser.py`
===============================================================================
Valida o carregamento da planilha Excel de clientes, preservação de zeros à
esquerda em CNPJs e CPFs, conversão de valores monetários e retomada por
checkpoint (`progresso.json`).
===============================================================================
"""

import pytest
from core.excel_parser import ExcelParser


def test_load_clients_without_resume(temp_excel_file):
    """
    Testa o carregamento completo da planilha de testes sem filtro de checkpoint,
    verificando a recomposição de zeros à esquerda e a conversão de moeda.
    """
    excel_path, checkpoint_path = temp_excel_file
    clients, concluidos = ExcelParser.load_clients(excel_path, checkpoint_path=checkpoint_path, resume=False)

    # A 5ª linha ('---') deve ser ignorada; restam 4 clientes válidos
    assert len(clients) == 4
    assert concluidos == []

    # 1. CNPJ de 13 dígitos deve ganhar o zero à esquerda ('01112223330001')
    assert clients[0]["cnpj"] == "01112223330001"
    assert clients[0]["valor"] == 750.00

    # 2. Valor 'R$ 1.500,50' deve ser convertido para float 1500.50
    assert clients[1]["cnpj"] == "11222333000181"
    assert clients[1]["valor"] == 1500.50
    assert clients[1]["descricao"] == "Descrição Customizada"

    # 3. CPF de 10 dígitos deve ganhar zero à esquerda ('01234567890') e descrição padrão
    assert clients[2]["cnpj"] == "01234567890"
    assert clients[2]["valor"] == 420.75
    assert clients[2]["descricao"] == "Serviços de Contabilidade e Departamento Pessoal"

    # 4. Valor textual inválido deve resultar em 0.0 sem quebrar a execução
    assert clients[3]["cnpj"] == "22333444000195"
    assert clients[3]["valor"] == 0.0


def test_load_clients_with_resume_and_corrupt_checkpoint(temp_excel_file, tmp_path):
    """
    Verifica se o modo `resume=True` filtra corretamente os CNPJs presentes no
    `progresso.json` e lida com arquivos de checkpoint corrompidos.
    """
    excel_path, checkpoint_path = temp_excel_file

    # Com checkpoint válido contendo '01112223330001', deve retornar apenas 3 clientes
    clients, concluidos = ExcelParser.load_clients(excel_path, checkpoint_path=checkpoint_path, resume=True)
    assert len(clients) == 3
    assert "01112223330001" in concluidos

    # Com checkpoint corrompido (JSON inválido), deve assumir lista vazia sem lançar erro
    bad_ckpt = tmp_path / "corrompido.json"
    bad_ckpt.write_text("{json_invalido", encoding="utf-8")
    clients_all, concluidos_empty = ExcelParser.load_clients(excel_path, checkpoint_path=str(bad_ckpt), resume=True)
    assert len(clients_all) == 4
    assert concluidos_empty == []


def test_load_clients_file_not_found(tmp_path):
    """Verifica se `FileNotFoundError` é lançado quando a planilha não existe."""
    with pytest.raises(FileNotFoundError, match="Planilha não encontrada"):
        ExcelParser.load_clients(str(tmp_path / "inexistente.xlsx"))

