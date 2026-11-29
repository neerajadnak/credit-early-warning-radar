"""Tests for the stress test (forensics.apply_shocks / stress_test / stress_sweep) and the credit memo.

Mock FY2025: revenue 1800, core EBIT 225 (12.5% margin), interest 25, total debt 420,
PAT 105, CFO 45, depreciation 50, net debt 310. Tax on profit changes: 25%.
"""
import io
import os
import sys

import pytest
from docx import Document

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import ai_analyst as A  # noqa: E402
import forensics as F  # noqa: E402
import memo as M  # noqa: E402
from test_forensics import FY25, make_raw  # noqa: E402


@pytest.fixture(scope="module")
def rep():
    return F.analyse(make_raw())


def test_zero_shock_reproduces_base(rep):
    s = F.stress_test(rep)
    assert s["stressed"]["cews"] == s["base"]["cews"] == rep["credit"]["latest"]["score"]
    assert s["stressed"]["decision"] == s["base"]["decision"]


def test_revenue_and_rate_shock_by_hand(rep):
    # Revenue 1440 at 12.5% -> core EBIT 180 (-45); interest 25 + 420 x 2% = 33.4
    # PAT 105 + (-45 - 8.4) x 0.75 = 64.95; CFO 45 - 40.05 = 4.95; ND/EBITDA 310 / (180 + 50)
    s = F.stress_test(rep, revenue_pct=-20, rate_pp=2)["stressed"]
    assert s["metrics"]["interest_coverage"] == "5.39x"           # 180 / 33.4
    assert s["metrics"]["net_debt_ebitda"] == "1.35x"
    assert s["pat_cr"] * 1e7 == pytest.approx(64.95)
    assert s["cfo_cr"] * 1e7 == pytest.approx(4.95)
    assert s["interest_cr"] * 1e7 == pytest.approx(33.4)
    assert s["metrics"]["revenue_growth"] == "-4.0%"               # 1440 / 1500 - 1


def test_margin_shock(rep):
    s = F.stress_test(rep, margin_pp=-5)["stressed"]                # core EBIT 1800 x 7.5% = 135
    assert s["core_ebit_cr"] * 1e7 == pytest.approx(135)
    assert s["metrics"]["interest_coverage"] == "5.40x"            # 135 / 25


def test_debtor_days_reduce_cfo(rep):
    s = F.stress_test(rep, debtor_days=30)["stressed"]              # 1800 / 365 x 30 = 147.95 tied up
    assert s["cfo_cr"] * 1e7 == pytest.approx(45 - 1800 / 365 * 30)
    assert s["pat_cr"] * 1e7 == pytest.approx(105)                 # profit unchanged


def test_shocks_leave_prior_years_untouched(rep):
    shocked = F.apply_shocks(rep["items"], revenue_pct=-30, rate_pp=3)
    assert shocked.loc["FY2024"].equals(rep["items"].loc["FY2024"])
    assert rep["items"].loc["FY2025", "revenue"] == 1800            # original not mutated


def test_sweep_breaking_point_is_first_worse_level():
    raw = make_raw()
    raw["cashflow"].loc["Operating Cash Flow", FY25] = 150         # a healthier base case
    r = F.analyse(raw)
    sw = F.stress_sweep(r, "revenue_pct")
    base = sw["base_level"]
    bp = sw["breaking_point"]
    assert sw["rows"][0]["value"] == 0 and sw["rows"][0]["level"] == base
    if bp:
        assert bp["level"] > base
        assert all(row["level"] <= base for row in sw["rows"] if row["value"] > bp["value"])


def test_stress_not_applicable_for_financials():
    r = F.analyse(make_raw(sector="Financial Services"))
    assert F.stress_test(r, revenue_pct=-10)["applicable"] is False
    assert F.stress_sweep(r, "rate_pp")["applicable"] is False


def _memo_text(data: bytes) -> tuple[str, str]:
    d = Document(io.BytesIO(data))
    body = "\n".join(p.text for p in d.paragraphs)
    body += "\n" + "\n".join(c.text for t in d.tables for row in t.rows for c in row.cells)
    return body, d.sections[0].footer.paragraphs[0].text


def test_memo_contains_decision_stress_review_and_author(rep, tmp_path, monkeypatch):
    monkeypatch.setattr(A, "LOG_PATH", str(tmp_path / "log.jsonl"))
    review = A.ai_review(rep, [], None)
    stress = F.stress_test(rep, revenue_pct=-20, rate_pp=2)
    body, footer = _memo_text(M.build_memo(rep, review, stress, F.stress_sweep(rep, "revenue_pct")))
    assert "Credit memo: Mock Ltd" in body and "Enhanced due diligence" in body
    assert "Stress test" in body and "5.39x" in body
    assert "Due-diligence questions before sanction" in body
    assert "Made by Adnak Neeraj Pramod (M62B-25)" in footer and M.AUTHOR in body


def test_memo_without_review_or_stress_and_for_financials():
    body, _ = _memo_text(M.build_memo(F.analyse(make_raw())))
    assert "Stress test" not in body and "Analyst review" not in body
    body, _ = _memo_text(M.build_memo(F.analyse(make_raw(sector="Financial Services"))))
    assert "Not applicable" in body


def test_sweep_records_held_shocks_and_memo_mentions_them(rep):
    sw = F.stress_sweep(rep, "revenue_pct", rate_pp=4, margin_pp=0)
    assert sw["held"] == {"rate_pp": 4.0}
    body, _ = _memo_text(M.build_memo(rep, None, None, sw))
    assert "interest rate rise on all debt (pp) +4 held" in body
