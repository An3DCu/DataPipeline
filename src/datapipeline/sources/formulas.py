"""A small evaluator for spreadsheet formulas the saved file has no value for.

It knows AVERAGE, SUM, MIN and MAX, the four operators, brackets, numbers, cells and
ranges on one sheet. Anything else raises Unsupported.
"""

import re
from collections.abc import Callable
from typing import Any

from openpyxl.utils.cell import column_index_from_string, get_column_letter

_TOKEN = re.compile(
    r"\s*(?:(?P<number>\d+(?:\.\d+)?)|(?P<range>\$?[A-Z]{1,3}\$?\d+:\$?[A-Z]{1,3}\$?\d+)"
    r"|(?P<cell>\$?[A-Z]{1,3}\$?\d+)|(?P<name>[A-Z]+)(?=\()|(?P<op>[-+*/(),]))"
)
_CELL = re.compile(r"\$?([A-Z]{1,3})\$?(\d+)")
MAX_DEPTH = 20


class Unsupported(Exception):
    """A formula this evaluator can't work out."""


def _needs_values(function: Callable[[list[float]], float]) -> Callable[[list[float]], float]:
    """The function. It refuses an empty list instead of failing on it."""

    def checked(values: list[float]) -> float:
        if not values:
            raise Unsupported("a function of nothing")
        return function(values)

    return checked


FUNCTIONS: dict[str, Callable[[list[float]], float]] = {
    "AVERAGE": _needs_values(lambda values: sum(values) / len(values)),
    "SUM": sum,
    "MIN": _needs_values(min),
    "MAX": _needs_values(max),
}


def _tokens(formula: str) -> list[tuple[str, str]]:
    text = formula.strip()
    if not text.startswith("="):
        raise Unsupported(formula)
    text = text[1:].upper()
    tokens, position = [], 0
    while position < len(text):
        match = _TOKEN.match(text, position)
        if not match or match.end() == position:
            raise Unsupported(formula)
        kind = match.lastgroup
        tokens.append((kind, match.group(kind)))
        position = match.end()
        while position < len(text) and text[position] == " ":
            position += 1
    return tokens


def _cells_in(span: str) -> list[str]:
    first, last = span.split(":")
    col_a, row_a = _CELL.fullmatch(first).groups()
    col_b, row_b = _CELL.fullmatch(last).groups()
    cols = sorted((column_index_from_string(col_a), column_index_from_string(col_b)))
    rows = sorted((int(row_a), int(row_b)))
    return [
        f"{get_column_letter(col)}{row}"
        for row in range(rows[0], rows[1] + 1)
        for col in range(cols[0], cols[1] + 1)
    ]


class _Parser:
    def __init__(self, tokens: list[tuple[str, str]], cell: Callable[[str], float | None]):
        self.tokens = tokens
        self.at = 0
        self.cell = cell

    def peek(self) -> tuple[str, str] | None:
        return self.tokens[self.at] if self.at < len(self.tokens) else None

    def take(self) -> tuple[str, str]:
        token = self.peek()
        if token is None:
            raise Unsupported("unexpected end")
        self.at += 1
        return token

    def expect(self, op: str) -> None:
        if self.take() != ("op", op):
            raise Unsupported(f"expected {op}")

    def expression(self) -> float:
        value = self.term()
        while self.peek() in (("op", "+"), ("op", "-")):
            op = self.take()[1]
            other = self.term()
            value = value + other if op == "+" else value - other
        return value

    def term(self) -> float:
        value = self.factor()
        while self.peek() in (("op", "*"), ("op", "/")):
            op = self.take()[1]
            other = self.factor()
            if op == "/" and other == 0:
                raise Unsupported("division by zero")
            value = value * other if op == "*" else value / other
        return value

    def factor(self) -> float:
        kind, text = self.take()
        if kind == "number":
            return float(text)
        if kind == "cell":
            value = self.cell(text.replace("$", ""))
            return 0.0 if value is None else value
        if (kind, text) == ("op", "-"):
            return -self.factor()
        if (kind, text) == ("op", "("):
            value = self.expression()
            self.expect(")")
            return value
        if kind == "name" and text in FUNCTIONS:
            return FUNCTIONS[text](self.arguments())
        raise Unsupported(text)

    def arguments(self) -> list[float]:
        self.expect("(")
        values: list[float] = []
        while True:
            token = self.peek()
            if token and token[0] == "range":
                self.take()
                for name in _cells_in(token[1].replace("$", "")):
                    value = self.cell(name)
                    if value is not None:
                        values.append(value)
            else:
                values.append(self.expression())
            if self.peek() == ("op", ","):
                self.take()
                continue
            self.expect(")")
            return values


def evaluate(formula: str, cell: Callable[[str], float | None]) -> float:
    """The formula's value. `cell` gives a cell's number. It gives None for an empty cell."""
    parser = _Parser(_tokens(formula), cell)
    value = parser.expression()
    if parser.peek() is not None:
        raise Unsupported(formula)
    return value


def sheet_value(sheet: Any, name: str, depth: int = 0) -> float | None:
    """A cell's number on an openpyxl sheet opened with its formulas. Formulas are worked out."""
    if depth > MAX_DEPTH:
        raise Unsupported("formulas refer to each other too deeply")
    raw = sheet[name].value
    if raw is None or raw == "":
        return None
    if isinstance(raw, bool):
        raise Unsupported(name)
    if isinstance(raw, (int, float)):
        return float(raw)
    if isinstance(raw, str) and raw.startswith("="):
        return evaluate(raw, lambda other: sheet_value(sheet, other, depth + 1))
    raise Unsupported(f"{name} holds text")
