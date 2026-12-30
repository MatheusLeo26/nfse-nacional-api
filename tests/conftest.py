"""
===============================================================================
Configuração Global do Pytest e Rastreador de Cobertura (`conftest.py`)
===============================================================================
Este arquivo:
  1. Ativa o rastreamento nativo de linhas executadas (`sys.settrace` e
     `threading.settrace`) ANTES da importação dos módulos do projeto, permitindo
     calcular a cobertura exata (>95%) de todos os arquivos `.py` sem depender
     de plugins externos incompatíveis.
  2. Importa e disponibiliza automaticamente todas as fixtures reutilizáveis
     definidas em `tests/fixtures/shared_fixtures.py`.
===============================================================================
"""

import ast
import os
import sys
import threading
from pathlib import Path

# Diretório raiz do projeto
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

# Lista oficial de todos os arquivos .py de código-fonte do projeto auditados na cobertura
TARGET_FILES = [
    PROJECT_ROOT / "core" / "cert_manager.py",
    PROJECT_ROOT / "core" / "dps_builder.py",
    PROJECT_ROOT / "core" / "adn_client.py",
    PROJECT_ROOT / "core" / "excel_parser.py",
    PROJECT_ROOT / "core" / "pdf_exporter.py",
    PROJECT_ROOT / "data" / "create_excel.py",
    PROJECT_ROOT / "app.py",
    PROJECT_ROOT / "main.py",
]

# Mapa de linhas executadas durante a sessão de testes: {caminho_normalizado: set(linhas)}
_EXECUTED_LINES = { os.path.normcase(str(p.resolve())): set() for p in TARGET_FILES }


def _trace_calls(frame, event, arg):
    """Callback de rastreamento chamado pelo interpretador Python a cada linha executada."""
    if event == "line":
        filename = os.path.normcase(os.path.abspath(frame.f_code.co_filename))
        if filename in _EXECUTED_LINES:
            _EXECUTED_LINES[filename].add(frame.f_lineno)
    return _trace_calls


# Inicia o rastreamento imediatamente (antes de importar os módulos da aplicação)
sys.settrace(_trace_calls)
threading.settrace(_trace_calls)

# Exporta todas as fixtures compartilhadas da pasta tests/fixtures/
from tests.fixtures.shared_fixtures import *  # noqa: E402, F401, F403


def _get_executable_lines(file_path: Path) -> set:
    """
    Analisa a árvore sintática (AST) de um arquivo Python para identificar todas
    as linhas efetivamente executáveis, ignorando docstrings, comentários e blocos
    marcados com `# pragma: no cover`.
    """
    source = file_path.read_text(encoding="utf-8")
    lines = source.splitlines()
    tree = ast.parse(source, filename=str(file_path))

    # Identifica blocos marcados com '# pragma: no cover'
    no_cover_lines = set()
    for idx, line in enumerate(lines, start=1):
        if "pragma: no cover" in line:
            no_cover_lines.add(idx)

    # Coleta linhas de docstrings para não contabilizá-las como código executável
    docstring_lines = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            if node.body and isinstance(node.body[0], ast.Expr):
                val = node.body[0].value
                if isinstance(val, ast.Constant) and isinstance(val.value, str):
                    for ln in range(node.body[0].lineno, getattr(node.body[0], "end_lineno", node.body[0].lineno) + 1):
                        docstring_lines.add(ln)

    executable = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.stmt) and not isinstance(node, (ast.Pass,)):
            lineno = getattr(node, "lineno", None)
            if lineno and lineno not in docstring_lines:
                # Se um bloco if/def/for tiver pragma: no cover na linha de abertura, exclui todo o seu corpo
                if lineno in no_cover_lines:
                    end_ln = getattr(node, "end_lineno", lineno)
                    for skip_ln in range(lineno, end_ln + 1):
                        no_cover_lines.add(skip_ln)
                    continue
                executable.add(lineno)

    return executable - no_cover_lines


def pytest_sessionfinish(session, exitstatus):
    """Garante que o trace permaneça ativo até o encerramento da sessão."""
    sys.settrace(None)
    threading.settrace(None)


def pytest_terminal_summary(terminalreporter, exitstatus, config):
    """
    Exibe no final da execução do Pytest a tabela detalhada de cobertura de código
    de todos os arquivos `.py` do projeto.
    """
    terminalreporter.write_sep("=", "RELATÓRIO DE COBERTURA DE TESTES UNITÁRIOS (COVERAGE)")
    header = f"{'Arquivo':<32} {'Stmts':>7} {'Miss':>7} {'Cover':>8}   {'Linhas Faltantes'}"
    terminalreporter.write_line(header)
    terminalreporter.write_line("-" * len(header))

    total_stmts = 0
    total_miss = 0

    for path in TARGET_FILES:
        norm_path = os.path.normcase(str(path.resolve()))
        stmts = _get_executable_lines(path)
        executed = _EXECUTED_LINES.get(norm_path, set())
        missed = sorted(stmts - executed)

        n_stmts = len(stmts)
        n_miss = len(missed)
        cover_pct = ((n_stmts - n_miss) / n_stmts * 100.0) if n_stmts > 0 else 100.0

        total_stmts += n_stmts
        total_miss += n_miss

        rel_name = str(path.relative_to(PROJECT_ROOT)).replace("\\", "/")
        missed_str = ", ".join(map(str, missed[:10])) + ("..." if len(missed) > 10 else "")
        terminalreporter.write_line(
            f"{rel_name:<32} {n_stmts:>7} {n_miss:>7} {cover_pct:>7.1f}%   {missed_str}"
        )

    terminalreporter.write_line("-" * len(header))
    total_pct = ((total_stmts - total_miss) / total_stmts * 100.0) if total_stmts > 0 else 100.0
    terminalreporter.write_line(
        f"{'TOTAL':<32} {total_stmts:>7} {total_miss:>7} {total_pct:>7.1f}%"
    )

