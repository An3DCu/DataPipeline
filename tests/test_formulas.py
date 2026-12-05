"""The small formula evaluator. Every answer was worked out by hand."""

import openpyxl
import pytest

from datapipeline.sources.formulas import Unsupported, evaluate, sheet_value

CELLS = {"G2": 60000.0, "H2": 75000.0, "A1": 2.0, "B1": 3.0, "C1": None}


def value(formula):
    return evaluate(formula, CELLS.get)


def test_average_of_a_range():
    assert value("=AVERAGE(G2:H2)") == 67500.0


def test_sum_min_and_max():
    assert value("=SUM(A1:B1)") == 5.0
    assert value("=MIN(G2:H2)") == 60000.0
    assert value("=MAX(G2, H2, 1)") == 75000.0


def test_multiplication_comes_before_addition():
    assert value("=1+2*3") == 7.0
    assert value("=(1+2)*3") == 9.0
    assert value("=10-4/2") == 8.0


def test_a_minus_in_front_and_absolute_cells():
    assert value("=-A1+5") == 3.0
    assert value("=$G$2/1000") == 60.0


def test_an_empty_cell_is_left_out_of_an_average_and_counts_as_zero_alone():
    assert value("=AVERAGE(A1:C1)") == 2.5
    assert value("=C1+1") == 1.0


@pytest.mark.parametrize(
    "formula",
    [
        "=VLOOKUP(A1, B1:C1, 2)",
        "=A1/0",
        "=AVERAGE(C1:C1)",
        "=MIN(C1:C1)",
        "=MAX(C1:C1)",
        "=A1 &",
        "A1+1",
        '="text"',
    ],
)
def test_anything_else_is_unsupported(formula):
    with pytest.raises(Unsupported):
        value(formula)


def test_a_formula_can_use_another_formula():
    sheet = openpyxl.Workbook().active
    sheet["A1"], sheet["A2"], sheet["A3"] = 4, "=A1*2", "=A2+A1"
    assert sheet_value(sheet, "A3") == 12.0


def test_text_in_a_cell_a_formula_needs_is_unsupported():
    sheet = openpyxl.Workbook().active
    sheet["A1"], sheet["A2"] = "Full time", "=A1+1"
    with pytest.raises(Unsupported):
        sheet_value(sheet, "A2")


def test_formulas_that_go_in_circles_stop():
    sheet = openpyxl.Workbook().active
    sheet["A1"], sheet["A2"] = "=A2+1", "=A1+1"
    with pytest.raises(Unsupported):
        sheet_value(sheet, "A1")
