"""Tests for workbook.py: sheets, formulas and engine values are written where expected.

Formula results themselves were verified by recalculating the full workbook in Excel
(0 errors, every Match cell = ✓); openpyxl cannot evaluate formulas.
"""
import io
import os
import sys

from openpyxl import load_workbook

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import forensics as F  # noqa: E402
import workbook as W  # noqa: E402
from test_forensics import make_raw  # noqa: E402


def _wb():
    rep = F.analyse(make_raw())
    return rep, load_workbook(io.BytesIO(W.build_workbook([rep])))


def test_sheets():
    _, wb = _wb()
    assert wb.sheetnames == ["Read me", "Assumptions", "Line items", "Ratios", "CEWS", "Flags"]


def test_line_items_in_crore_and_derived_as_formulas():
    _, wb = _wb()
    ws = wb["Line items"]
    rows = {ws.cell(r, 3).value: r for r in range(5, ws.max_row + 1)}
    assert ws.cell(rows["revenue"], 6).value == 1800 / 1e7          # FY2025 column, crore
    assert ws.cell(rows["ebitda"], 6).value.startswith("=")
    assert ws.cell(rows["net_debt"], 6).value.startswith("=IF(ISNUMBER(")


def test_ratios_are_formulas_with_engine_check():
    rep, wb = _wb()
    ws = wb["Ratios"]
    row = next(r for r in range(5, ws.max_row + 1) if ws.cell(r, 2).value == "accrual_ratio")
    assert ws.cell(row, 5).value.startswith("=IF(COUNT(")                     # FY2025 formula
    assert ws.cell(row, 6).value == rep["ratios"].loc["FY2025", "accrual_ratio"]  # engine value
    assert "✓" in ws.cell(row, 7).value                                       # Match formula


def test_cews_block_has_score_decision_and_engine_values():
    rep, wb = _wb()
    ws = wb["CEWS"]
    labels = {ws.cell(r, 2).value: r for r in range(5, ws.max_row + 1)}
    r = labels["CEWS (0-100, higher = riskier)"]
    assert ws.cell(r, 3).value.startswith("=SUM(") and ws.cell(r, 8).value == rep["credit"]["latest"]["score"]
    d = labels["Lending decision"]
    assert ws.cell(d, 3).value.startswith("=INDEX(Assumptions!")
    assert ws.cell(d, 8).value == "Enhanced due diligence"
    lvl = labels["Final level after hard triggers"]
    assert "Assumptions!" in ws.cell(lvl, 3).value and ws.cell(lvl, 8).value == 2


def test_financial_company_gets_a_note_not_a_score():
    rep = F.analyse(make_raw(sector="Financial Services"))
    wb = load_workbook(io.BytesIO(W.build_workbook([rep])))
    assert "CAMELS" in wb["CEWS"].cell(5, 3).value
