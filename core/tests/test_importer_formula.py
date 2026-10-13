from __future__ import annotations

import pytest

from evalcore.importers.formula import evaluate, ident, is_simple, rename


def test_arithmetic_and_calls() -> None:
    assert evaluate("(name + email) / 2", {"name": 0.5, "email": 1}) == 0.75
    assert evaluate("a - b * c", {"a": 10, "b": 3, "c": 2}) == 4
    assert evaluate("-abs(a) + max(b, 2)", {"a": -3, "b": 1}) == -1
    assert evaluate("min(a, b, 0.25)", {"a": 1, "b": 0.5}) == 0.25
    assert evaluate("+(a)", {"a": 1.5}) == 1.5


def test_is_simple_whitelist() -> None:
    names = ["a", "b"]
    assert is_simple("(a + b) / 2", names)
    assert is_simple("min(abs(a), max(b, 1))", names)
    assert is_simple("-a", names)
    assert not is_simple("a ** 2", names)
    assert not is_simple("a ^ b", names)
    assert not is_simple("floor(a)", names)
    assert not is_simple("sqrt(a)", names)
    assert not is_simple("a.b", names)
    assert not is_simple("a and b", names)
    assert not is_simple("min(a, key=b)", ["a", "b"])
    assert not is_simple("min(*a)", names)
    assert not is_simple("unknown", names)
    assert not is_simple("a[0]", names)
    assert not is_simple("'x'", names)
    assert not is_simple("True", names)
    assert not is_simple("abs(a, b)", names)
    assert not is_simple("", names)


def test_rename_dots_stays_parseable() -> None:
    out = rename("(name + email) / 2", {"name": "field_match.name", "email": "field_match.email"})
    assert out == "(field_match__name + field_match__email) / 2"
    assert is_simple(out, ["field_match__name", "field_match__email"])
    assert evaluate(out, {"field_match__name": 0.5, "field_match__email": 1.0}) == 0.75


def test_rename_keeps_function_names() -> None:
    out = rename("min(name, email)", {"name": "a.name", "email": "a.email"})
    assert out == "min(a__name, a__email)"
    assert evaluate(out, {"a__name": 0.2, "a__email": 0.8}) == 0.2


def test_ident_keywords_digits_and_dots() -> None:
    assert ident("class") == "class_"
    assert ident("1st") == "_1st"
    assert ident("combo.eq") == "combo__eq"
    assert ident("combo__eq") == "combo__eq"
    assert ident("a b") == "a__b"


def test_evaluate_rejects_complex_and_division_by_zero() -> None:
    with pytest.raises(ValueError, match="Pow"):
        evaluate("a ** 2", {"a": 2})
    with pytest.raises(ValueError, match="division by zero"):
        evaluate("a / b", {"a": 1, "b": 0})
