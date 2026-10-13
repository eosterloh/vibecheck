"""Tiny arithmetic for OpenAI ``multi`` grader formulas.

The whitelist matches what evalcore will actually run: ``+ - * /``, unary ``+``/``-``,
numeric constants, names, and ``min`` / ``max`` / ``abs`` with positional arguments.
OpenAI also documents ``^`` and ``floor`` / ``ceil`` / ``exp`` / ``sqrt`` / ``log``;
those stay unsupported so a formula that needs them is reported instead of guessed.
"""

from __future__ import annotations

import ast
import keyword
from collections.abc import Collection, Mapping

_BINOPS: dict[type[ast.operator], str] = {
    ast.Add: "+",
    ast.Sub: "-",
    ast.Mult: "*",
    ast.Div: "/",
}
_UNARY: set[type[ast.unaryop]] = {ast.UAdd, ast.USub}
_FUNCS = frozenset({"min", "max", "abs"})


def ident(name: str) -> str:
    """Make ``name`` a Python identifier. Non-identifier characters become ``__``."""
    chars: list[str] = []
    for ch in name:
        if ch.isascii() and (ch.isalnum() or ch == "_"):
            chars.append(ch)
        else:
            chars.append("__")
    out = "".join(chars)
    if not out or out[0].isdigit():
        out = f"_{out}" if out else "_"
    if keyword.iskeyword(out):
        out = f"{out}_"
    if not out.isidentifier():
        out = "g_" + "".join(c if c.isascii() and (c.isalnum() or c == "_") else "_" for c in out)
    return out


def is_simple(expr: str, names: Collection[str]) -> bool:
    return _reject(expr, set(names)) is None


def reject_reason(expr: str, names: Collection[str]) -> str | None:
    """``None`` when ``expr`` is simple, otherwise a short reason."""
    return _reject(expr, set(names))


def evaluate(expr: str, values: Mapping[str, float]) -> float:
    reason = _reject(expr, set(values))
    if reason:
        raise ValueError(reason)
    tree = ast.parse(expr, mode="eval")
    try:
        return float(_compute(tree.body, values))
    except ZeroDivisionError as exc:
        raise ValueError("division by zero") from exc


def rename(expr: str, mapping: Mapping[str, str]) -> str:
    """Rewrite names. Replacements are passed through :func:`ident` so the result parses."""
    tree = ast.parse(expr, mode="eval")
    new = _Rename(mapping).visit(tree)
    ast.fix_missing_locations(new)
    return ast.unparse(new)


class _Rename(ast.NodeTransformer):
    def __init__(self, mapping: Mapping[str, str]) -> None:
        self._mapping = mapping

    def visit_Name(self, node: ast.Name) -> ast.Name:
        if node.id in self._mapping:
            node.id = ident(self._mapping[node.id])
        return node


def _reject(expr: str, names: set[str]) -> str | None:
    try:
        tree = ast.parse(expr, mode="eval")
    except SyntaxError as exc:
        detail = exc.msg or "invalid syntax"
        return f"invalid syntax: {detail}"
    return _check(tree.body, names)


def _check(node: ast.AST, names: set[str]) -> str | None:
    if isinstance(node, ast.Constant):
        if isinstance(node.value, bool) or not isinstance(node.value, (int, float)):
            return "unsupported constant"
        return None
    if isinstance(node, ast.Name):
        if node.id not in names:
            return f"unknown name '{node.id}'"
        return None
    if isinstance(node, ast.UnaryOp):
        if type(node.op) not in _UNARY:
            return f"unsupported operator '{type(node.op).__name__}'"
        return _check(node.operand, names)
    if isinstance(node, ast.BinOp):
        if type(node.op) not in _BINOPS:
            return f"unsupported operator '{type(node.op).__name__}'"
        return _check(node.left, names) or _check(node.right, names)
    if isinstance(node, ast.Call):
        return _check_call(node, names)
    return f"unsupported syntax: {type(node).__name__}"


def _check_call(node: ast.Call, names: set[str]) -> str | None:
    if node.keywords:
        return "keyword arguments are not allowed"
    for arg in node.args:
        if isinstance(arg, ast.Starred):
            return "starred arguments are not allowed"
    if not isinstance(node.func, ast.Name):
        return "unsupported syntax: Call"
    fn = node.func.id
    if fn not in _FUNCS:
        return f"call '{fn}' is not allowed"
    if fn == "abs" and len(node.args) != 1:
        return "abs() expects 1 argument"
    if fn in {"min", "max"} and len(node.args) < 1:
        return f"{fn}() expects at least 1 argument"
    for arg in node.args:
        reason = _check(arg, names)
        if reason:
            return reason
    return None


def _compute(node: ast.AST, values: Mapping[str, float]) -> float:
    if (
        isinstance(node, ast.Constant)
        and not isinstance(node.value, bool)
        and isinstance(node.value, (int, float))
    ):
        return float(node.value)
    if isinstance(node, ast.Name):
        return float(values[node.id])
    if isinstance(node, ast.UnaryOp):
        val = _compute(node.operand, values)
        if isinstance(node.op, ast.USub):
            return -val
        return +val
    if isinstance(node, ast.BinOp):
        left = _compute(node.left, values)
        right = _compute(node.right, values)
        if isinstance(node.op, ast.Add):
            return left + right
        if isinstance(node.op, ast.Sub):
            return left - right
        if isinstance(node.op, ast.Mult):
            return left * right
        return left / right
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
        args = [_compute(arg, values) for arg in node.args]
        fn = node.func.id
        if fn == "abs":
            return abs(args[0])
        if fn == "min":
            return float(min(args))
        if fn == "max":
            return float(max(args))
    raise ValueError("unsupported expression")
