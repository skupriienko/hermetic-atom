"""Tier 1 unit tests for @invariant_contract, @rule_contract, acyclic imports, and CC <= 10."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from hermetic_atom.contracts import ContractError, invariant_contract, rule_contract

SRC_DIR = Path(__file__).resolve().parents[2] / "src" / "hermetic_atom"


def test_contract_decorators_enforce_conditions() -> None:
    @rule_contract("positive_arg", precondition=lambda x: x > 0)
    @invariant_contract("even_result", predicate=lambda res: res % 2 == 0)
    def double(x: int) -> int:
        return x * 2

    assert double(3) == 6
    with pytest.raises(ContractError):
        double(-1)


def test_zero_circular_imports_between_green_and_blue() -> None:
    bisect_src = (SRC_DIR / "hermetic_bisect.py").read_text(encoding="utf-8")
    crash_src = (SRC_DIR / "crash_atom.py").read_text(encoding="utf-8")
    bisect_tree = ast.parse(bisect_src)
    crash_tree = ast.parse(crash_src)

    bisect_imports = {
        node.module
        for node in ast.walk(bisect_tree)
        if isinstance(node, ast.ImportFrom) and node.module is not None
    }
    crash_imports = {
        node.module
        for node in ast.walk(crash_tree)
        if isinstance(node, ast.ImportFrom) and node.module is not None
    }
    assert "hermetic_atom.crash_atom" not in bisect_imports
    assert "hermetic_atom.pipeline" not in bisect_imports
    assert "hermetic_atom.hermetic_bisect" not in crash_imports
    assert "hermetic_atom.pipeline" not in crash_imports


def _mccabe_complexity(node: ast.AST) -> int:
    branches = (ast.If, ast.While, ast.For, ast.AsyncFor, ast.ExceptHandler, ast.With, ast.Assert)
    cc = 1
    for child in ast.walk(node):
        if isinstance(child, branches):
            cc += 1
        elif isinstance(child, ast.BoolOp):
            cc += len(child.values) - 1
        elif isinstance(child, ast.IfExp):
            cc += 1
    return cc


def test_python_cyclomatic_complexity_le_10() -> None:
    offenders: list[tuple[str, str, int]] = []
    for py_file in sorted(SRC_DIR.glob("*.py")):
        tree = ast.parse(py_file.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                cc = _mccabe_complexity(node)
                if cc > 10:
                    offenders.append((py_file.name, node.name, cc))
    assert offenders == []
