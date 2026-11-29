"""Tests for forensics.py using a mock company shaped like yfinance output.

Every expected value below was worked out by hand from the mock numbers.
Run:  pytest -q
"""
import math
import os
import sys

import pandas as pd
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import forensics as F  # noqa: E402

FY25, FY24, FY23 = pd.Timestamp("2025-03-31"), pd.Timestamp("2024-03-31"), pd.Timestamp("2023-03-31")

# Mock company (₹, any unit). FY2025 matches the brief; FY2024 is the prior year.
INCOME = {
    "Total Revenue":                       {FY25: 1800, FY24: 1500},
    "Cost Of Revenue":                     {FY25: 1296, FY24: 1050},   # GM 28% vs 30%
    "Gross Profit":                        {FY25: 504,  FY24: 450},
    "Selling General And Administration":  {FY25: 198,  FY24: 150},   # 11% vs 10% of sales
    "Operating Income":                    {FY25: 225,  FY24: 195},   # core margin 12.5% vs 13%
    "EBIT":                                {FY25: 250,  FY24: 210},
    "Pretax Income":                       {FY25: 150,  FY24: 140},
    "Net Income":                          {FY25: 105,  FY24: 100},
    "Total Unusual Items":                 {FY25: -18,  FY24: -5},    # charges 1.0% vs 0.33%
    "Other Non Operating Income Expenses": {FY25: 17,   FY24: 10},   # + interest income = EBIT - op. income
    "Interest Income Non Operating":       {FY25: 8,    FY24: 5},
    "Interest Expense":                    {FY25: 25,   FY24: 20},
    "Reconciled Depreciation":             {FY25: 50,   FY24: 40},
}
BALANCE = {
    "Total Assets":                            {FY25: 1500, FY24: 1200},
    "Current Assets":                          {FY25: 810,  FY24: 700},
    "Current Liabilities":                     {FY25: 450,  FY24: 400},
    "Accounts Receivable":                     {FY25: 390,  FY24: 250},
    "Inventory":                               {FY25: 300,  FY24: 240},
    "Net PPE":                                 {FY25: 500,  FY24: 400},
    "Other Short Term Investments":            {FY25: 40,   FY24: 30},
    "Long Term Equity Investment":             {FY25: 60,   FY24: 50},
    "Cash And Cash Equivalents":               {FY25: 70,   FY24: 90},
    "Long Term Debt":                          {FY25: 300,  FY24: 200},
    "Total Debt":                              {FY25: 420,  FY24: 300},
    "Stockholders Equity":                     {FY25: 700,  FY24: 600},
    "Retained Earnings":                       {FY25: 480,  FY24: 400},
    "Total Liabilities Net Minority Interest": {FY25: 800,  FY24: 600},
    "Ordinary Shares Number":                  {FY25: 100,  FY24: 100},
}
CASHFLOW = {
    "Operating Cash Flow": {FY25: 45, FY24: 110},
    "Capital Expenditure": {FY25: -150, FY24: -60},
}


def _frame(d: dict, drop=()) -> pd.DataFrame:
    """yfinance layout: labels as index, period-end Timestamps as columns,
    newest first, plus a mostly-empty oldest column."""
    rows = {k: v for k, v in d.items() if k not in drop}
    df = pd.DataFrame(rows).T.astype(float)
    df[FY23] = float("nan")
    return df[[FY25, FY24, FY23]]


def make_raw(drop=(), market_cap=1600.0, sector="Consumer Cyclical", fx=None) -> dict:
    return {
        "ticker": "MOCK.NS",
        "income": _frame(INCOME, drop),
        "balance": _frame(BALANCE, drop),
        "cashflow": _frame(CASHFLOW, drop),
        "quarterly": pd.DataFrame(),
        "info": {"longName": "Mock Ltd", "sector": sector, "industry": "Test",
                 "marketCap": market_cap},
        "fx": fx,
    }


@pytest.fixture(scope="module")
def rep():
    return F.analyse(make_raw())


def flag(report, prefix):
    return next(f for f in report["flags"] if f["check"].startswith(prefix))


# ---------------------------------------------------------------------------
# Extraction
# ---------------------------------------------------------------------------
def test_years_sorted_oldest_first_and_empty_column_dropped(rep):
    assert rep["years"] == ["FY2024", "FY2025"]
    assert rep["items"].loc["FY2025", "revenue"] == 1800


def test_fiscal_and_quarter_labels():
    assert F.fiscal_label(pd.Timestamp("2025-03-31")) == "FY2025"
    assert F.quarter_label(pd.Timestamp("2025-06-30")) == "Q1 FY2026"
    assert F.quarter_label(pd.Timestamp("2025-12-31")) == "Q3 FY2026"
    assert F.quarter_label(pd.Timestamp("2026-03-31")) == "Q4 FY2026"


def test_non_operating_income_is_ebit_minus_core_operating_income(rep):
    assert rep["items"].loc["FY2025", "other_income"] == 25      # 250 - 225
    assert rep["items"].loc["FY2025", "core_ebit"] == 225


def test_non_operating_income_falls_back_to_labels_without_operating_income():
    r = F.analyse(make_raw(drop=("Operating Income",)))
    assert r["items"].loc["FY2025", "other_income"] == 25      # 17 + 8


def test_one_off_gain_cannot_inflate_interest_cover():
    # A Vodafone-Idea-style year: a huge one-off gain lifts EBIT while core profit is a loss
    raw = make_raw()
    raw["income"].loc["Operating Income", FY25] = -50
    raw["income"].loc["EBIT", FY25] = 900
    raw["income"].loc["Total Unusual Items", FY25] = 950
    raw["income"].loc["Pretax Income", FY25] = 875
    r = F.analyse(raw)
    assert r["ratios"].loc["FY2025", "interest_coverage"] == pytest.approx(-2.0)   # -50 / 25
    assert r["ratios"].loc["FY2025", "other_income_pct_pbt"] == pytest.approx(950 / 875 * 100)
    assert flag(r, "Non-operating income % of PBT")["status"] == F.RED
    assert any("below 1.5x" in x for x in r["credit"]["decision"]["triggers"])


def test_fallback_label_used_when_primary_missing():
    raw = make_raw(drop=("Long Term Debt",))
    raw["balance"].loc["Long Term Debt And Capital Lease Obligation"] = [300.0, 200.0, float("nan")]
    r = F.analyse(raw)
    assert r["items"].loc["FY2025", "long_term_debt"] == 300
    assert r["sources"]["long_term_debt"] == "Long Term Debt And Capital Lease Obligation"


# ---------------------------------------------------------------------------
# Ratios (FY2025)
# ---------------------------------------------------------------------------
def test_accrual_ratio_matches_brief(rep):
    # (105 - 45) / ((1500 + 1200) / 2) = 60 / 1350 = 4.444%
    assert rep["ratios"].loc["FY2025", "accrual_ratio"] == pytest.approx(4.4444, abs=1e-3)


def test_accrual_ratio_first_year_uses_closing_assets(rep):
    # (100 - 110) / 1200 = -0.833%
    assert rep["ratios"].loc["FY2024", "accrual_ratio"] == pytest.approx(-0.8333, abs=1e-3)


@pytest.mark.parametrize("col,expected", [
    ("revenue_growth", 20.0),                 # 1800/1500 - 1
    ("receivables_growth", 56.0),             # 390/250 - 1
    ("debtor_days", 390 / 1800 * 365),        # 79.08
    ("inventory_days", 300 / 1296 * 365),     # 84.49
    ("gross_margin", 28.0),
    ("core_operating_margin", 12.5),          # 225/1800
    ("net_margin", 105 / 1800 * 100),         # 5.83
    ("unusual_pct_revenue", -1.0),            # -18/1800
    ("cfo_pat", 45 / 105),                    # 0.43x
    ("other_income_pct_pbt", 25 / 150 * 100), # 16.7%
    ("interest_coverage", 9.0),               # core 225 / 25
    ("net_debt_ebitda", 310 / 275),           # (420-70-40) / (225+50)
    ("cfo_to_debt", 45 / 420),
    ("debt_growth", 40.0),                    # 420/300 - 1
    ("asset_growth", 25.0),                   # 1500/1200 - 1
    ("current_ratio", 1.8),                   # 810/450
    ("debt_equity", 0.6),                     # 420/700
])
def test_ratios_fy2025(rep, col, expected):
    assert rep["ratios"].loc["FY2025", col] == pytest.approx(expected, rel=1e-6)


# ---------------------------------------------------------------------------
# Beneish M-Score (FY2025 vs FY2024)
# ---------------------------------------------------------------------------
BENEISH_EXPECTED = {
    "DSRI": 1.3,          # (390/1800) / (250/1500)
    "GMI": 0.30 / 0.28,   # 1.0714
    "AQI": (1 - 1370 / 1500) / (1 - 1150 / 1200),  # 0.08667 / 0.04167 = 2.08 (LT investments, not ST)
    "SGI": 1.2,
    "DEPI": 1.0,          # 40/440 vs 50/550
    "SGAI": 1.1,          # 11% / 10%
    "TATA": 0.04,         # (105 - 45) / 1500
    "LVGI": 1.0,          # (450+300)/1500 vs (400+200)/1200
}
M_EXPECTED = -1.381606    # -4.84 + 0.92*1.3 + 0.528*1.0714 + 0.404*2.08 + 0.892*1.2 + 0.115 - 0.172*1.1 + 4.679*0.04 - 0.327


@pytest.mark.parametrize("var", F.BENEISH_VARS)
def test_beneish_indices(rep, var):
    assert rep["beneish"].loc["FY2025", var] == pytest.approx(BENEISH_EXPECTED[var], rel=1e-6)


def test_m_score_value_and_red_flag(rep):
    assert rep["beneish"].loc["FY2025", "M"] == pytest.approx(M_EXPECTED, abs=1e-5)
    assert rep["beneish"].loc["FY2025", "imputed"] == ""
    assert flag(rep, "Beneish")["status"] == F.RED   # -1.38 > -1.78


# ---------------------------------------------------------------------------
# Altman and Piotroski
# ---------------------------------------------------------------------------
def test_altman_z_and_z2(rep):
    # WC/TA .24, RE/TA .32, EBIT/TA .16667, Sales/TA 1.2, MCap/TL 2.0, BE/TL .875
    assert rep["altman"]["z"] == pytest.approx(3.686, abs=1e-4)
    assert rep["altman"]["z2"] == pytest.approx(4.65635, abs=1e-4)
    assert rep["altman"]["z_zone"] == "Safe" and rep["altman"]["z2_zone"] == "Safe"


def test_piotroski(rep):
    p = rep["piotroski"]
    results = {t["test"]: t["pass"] for t in p["tests"]}
    assert results == {
        "ROA > 0": True, "CFO > 0": True, "ROA improved": False,       # 7.0% vs 8.33%
        "CFO > net income": False, "Long-term debt/TA fell": False,   # .20 vs .167
        "Current ratio improved": True, "No new shares issued": True,  # 1.8 vs 1.75
        "Gross margin improved": False, "Asset turnover improved": False,  # 1.2 vs 1.25
    }
    assert p["score"] == 4 and p["tested"] == 9
    assert flag(rep, "Piotroski")["status"] == F.AMBER


# ---------------------------------------------------------------------------
# Classification shifting and flags
# ---------------------------------------------------------------------------
def test_classification_shifting(rep):
    sh = rep["shifting"]
    assert sh["table"].loc["FY2025", "charges_pct_revenue"] == pytest.approx(1.0)
    assert sh["material_years"] == 1           # only FY2025 >= 0.5%
    assert sh["suspicious_years"] == []        # core margin fell 13.0 -> 12.5


def test_shifting_detects_core_margin_up_with_charges_up():
    raw = make_raw()
    raw["income"].loc["Operating Income", FY25] = 270   # core margin 15% > 13%
    r = F.analyse(raw)
    assert r["shifting"]["suspicious_years"] == ["FY2025"]
    assert flag(r, "Years with core margin up")["status"] == F.AMBER


@pytest.mark.parametrize("prefix,status", [
    ("Accrual ratio", F.GREEN),                       # 4.44% < 5%
    ("CFO/PAT", F.RED),                               # 0.43x < 0.5x
    ("Cumulative CFO/PAT", F.AMBER),                  # 155/205 = 0.76x
    ("Profit up, CFO down", F.RED),                   # PAT 100->105, CFO 110->45
    ("Negative CFO", F.GREEN),
    ("Receivables growth minus revenue growth", F.RED),  # 56 - 20 = 36 pp
    ("Change in inventory days", F.GREEN),            # 83.4 -> 84.5 days (+1.3%)
    ("Years with material one-time charges", F.GREEN),
    ("Non-operating income % of PBT", F.AMBER),       # 25/150 = 16.7%
    ("Altman Z (", F.GREEN),
    ("Altman Z''", F.GREEN),
    ("Debt growth minus asset growth", F.AMBER),      # 40 - 25 = 15 pp
])
def test_flag_statuses(rep, prefix, status):
    assert flag(rep, prefix)["status"] == status


def test_risk_score(rep):
    # 4 red (M, CFO/PAT, divergence, receivables), 4 amber (cum CFO/PAT, non-op income, Piotroski, debt)
    assert rep["counts"] == {"red": 4, "amber": 4, "green": 7, "n/a": 0, "scored": 15}
    assert rep["risk_score"] == pytest.approx((2 * 4 + 4) / (2 * 15) * 100, abs=0.05)  # 40.0
    assert rep["areas"]["Cash quality"] == F.RED


def test_risk_score_excludes_na():
    flags = [{"status": F.RED}, {"status": F.AMBER}, {"status": F.NA}, {"status": F.GREEN}]
    score, counts = F.risk_score(flags)
    assert score == pytest.approx(50.0)          # (2 + 1) / (2 * 3)
    assert counts["n/a"] == 1 and counts["scored"] == 3


# ---------------------------------------------------------------------------
# Missing data: the app must not crash; affected tests show n/a or imputed
# ---------------------------------------------------------------------------
def test_no_unusual_items():
    r = F.analyse(make_raw(drop=("Total Unusual Items",)))
    assert not r["shifting"]["available"]
    assert flag(r, "Years with material")["status"] == F.NA
    assert flag(r, "Years with core margin up")["status"] == F.NA
    assert "Total unusual items" in r["missing_items"]


def test_no_sga_imputes_sgai():
    r = F.analyse(make_raw(drop=("Selling General And Administration",)))
    row = r["beneish"].loc["FY2025"]
    assert row["SGAI"] == 1.0 and row["imputed"] == "SGAI"
    # M moves by -0.172 * (1.0 - 1.1) = +0.0172
    assert row["M"] == pytest.approx(M_EXPECTED + 0.0172, abs=1e-5)
    assert "Imputed: SGAI" in flag(r, "Beneish")["meaning"]


def test_no_retained_earnings_uses_zero_with_note():
    r = F.analyse(make_raw(drop=("Retained Earnings",)))
    assert r["altman"]["z"] == pytest.approx(3.686 - 1.4 * 0.32, abs=1e-4)
    assert r["altman"]["z2"] == pytest.approx(4.65635 - 3.26 * 0.32, abs=1e-4)
    assert any("Retained earnings missing" in n for n in r["notes"])


def test_no_market_cap():
    r = F.analyse(make_raw(market_cap=None))
    assert math.isnan(r["altman"]["z"])
    assert flag(r, "Altman Z (")["status"] == F.NA
    assert r["altman"]["z2"] == pytest.approx(4.65635, abs=1e-4)   # book-based still works
    assert flag(r, "Altman Z''")["status"] == F.GREEN


def test_everything_optional_missing_at_once():
    drop = ("Total Unusual Items", "Selling General And Administration", "Retained Earnings",
            "Inventory", "Long Term Equity Investment", "Other Non Operating Income Expenses",
            "Interest Income Non Operating", "Operating Income")
    r = F.analyse(make_raw(drop=drop, market_cap=None))
    assert r["risk_score"] is not None
    assert flag(r, "Change in inventory days")["status"] == F.NA
    assert flag(r, "Non-operating income % of PBT")["status"] == F.NA
    assert "assumed 0" == r["sources"]["lt_investments"]   # AQI securities treated as 0
    import ai_analyst
    ai_analyst.rule_based_review(ai_analyst.build_evidence(r))  # must not raise


def test_too_many_imputed_m_score_is_na():
    # DSRI (receivables), GMI (COGS), AQI + DEPI (PPE), SGAI (SG&A) -> 5 imputed
    drop = ("Accounts Receivable", "Cost Of Revenue", "Gross Profit", "Net PPE",
            "Selling General And Administration")
    r = F.analyse(make_raw(drop=drop))
    assert r["beneish"].loc["FY2025", "imputed"] == "DSRI, GMI, AQI, DEPI, SGAI"
    assert flag(r, "Beneish")["status"] == F.NA


def test_piotroski_none_when_fewer_than_six_tests():
    # Loses current ratio, gross margin, shares and leverage tests -> 5 of 9 left
    drop = ("Current Assets", "Current Liabilities", "Cost Of Revenue", "Gross Profit",
            "Ordinary Shares Number", "Long Term Debt")
    r = F.analyse(make_raw(drop=drop))
    assert r["piotroski"]["tested"] == 5
    assert r["piotroski"]["score"] is None
    assert flag(r, "Piotroski")["status"] == F.NA


def test_negative_pat_makes_cfo_pat_na():
    raw = make_raw()
    raw["income"].loc["Net Income", FY25] = -20
    r = F.analyse(raw)
    assert flag(r, "CFO/PAT (")["status"] == F.NA


def test_single_period_raises_data_error():
    raw = make_raw()
    for k in ("income", "balance", "cashflow"):
        raw[k] = raw[k][[FY25]]
    with pytest.raises(F.DataError):
        F.analyse(raw)


# ---------------------------------------------------------------------------
# Sector guard, currency, tickers
# ---------------------------------------------------------------------------
def test_financial_sector_excludes_tests():
    r = F.analyse(make_raw(sector="Financial Services"))
    assert r["is_financial"]
    for prefix in ("Beneish", "Altman Z (", "Altman Z''", "Receivables growth",
                   "Change in inventory days", "Non-operating income % of PBT"):
        assert flag(r, prefix)["status"] == F.NA
    assert "not meaningful" in r["notes"][0]


def test_usd_reporter_converted_for_display_and_altman():
    fx = {"currency": "USD", "latest": 80.0,
          "period_rates": {FY25: 80.0, FY24: 75.0, FY23: 70.0}}
    r = F.analyse(make_raw(market_cap=1600 * 80, fx=fx))   # market cap arrives in INR
    assert r["items_crore"].loc["FY2025", "revenue"] == pytest.approx(1800 * 80 / 1e7)
    assert r["items_crore"].loc["FY2024", "revenue"] == pytest.approx(1500 * 75 / 1e7)
    assert r["altman"]["z"] == pytest.approx(3.686, abs=1e-4)   # ratios unchanged by FX
    assert r["ratios"].loc["FY2025", "accrual_ratio"] == pytest.approx(4.4444, abs=1e-3)


def test_unstated_currency_adds_visible_note():
    raw = make_raw()
    raw["info"]["_currency_assumed"] = True
    r = F.analyse(raw)
    assert any("INR was assumed" in n for n in r["notes"])


@pytest.mark.parametrize("raw,exchange,expected", [
    ("infy", "NSE", "INFY.NS"), (" titan ", "NSE", "TITAN.NS"),
    ("TCS", "BSE", "TCS.BO"), ("RELIANCE.BO", "NSE", "RELIANCE.BO"),
])
def test_normalize_ticker(raw, exchange, expected):
    assert F.normalize_ticker(raw, exchange) == expected


@pytest.mark.parametrize("bad", ["", "500209", "532540.BO"])
def test_normalize_ticker_rejects(bad):
    with pytest.raises(F.DataError):
        F.normalize_ticker(bad, "BSE")


# ---------------------------------------------------------------------------
# Credit Early-Warning Score (CEWS) and lending decision, FY2025 by hand
# ---------------------------------------------------------------------------
PILLARS_EXPECTED = {
    # core ICR 225/25=9 -> 0; ND/core EBITDA 310/275=1.127 -> 3.18; CFO/debt 45/420=0.107 -> 98.21
    "Debt-service capacity": (0 + 3.1818 + 98.2143) / 3,
    # cum CFO/PAT 0.756 -> 48.78; accrual 4.44 -> 44.44; FCF +ve 1 of 2 years -> 50; profit up/CFO down -> 100
    "Cash-flow quality": (48.7805 + 44.4444 + 50 + 100) / 4,
    # Z'' 4.66 -> 0; D/E 0.6 -> 5; debt-asset growth 15pp -> 60; current ratio 1.8 -> 0
    "Leverage & distress": (0 + 5 + 60 + 0) / 4,
    # M -1.38 -> 100; receivables gap 36pp -> 100; 1 charge year -> 0; 0 shift years -> 0; non-op 16.7% -> 33.33
    "Earnings integrity": (100 + 100 + 0 + 0 + 33.3333) / 5,
    # revenue +20% -> 0; core margin -0.5pp -> 10; Piotroski 4 -> 75
    "Operating trend": (0 + 10 + 75) / 3,
}


def test_cews_pillars(rep):
    pillars = rep["credit"]["latest"]["pillars"]
    for name, expected in PILLARS_EXPECTED.items():
        assert pillars[name]["score"] == pytest.approx(expected, abs=1e-3), name


def test_cews_score(rep):
    w = {n: p["weight"] for n, p in F.CEWS_CONFIG["pillars"].items()}
    expected = sum(w[n] * PILLARS_EXPECTED[n] for n in w)   # 37.44
    assert rep["credit"]["latest"]["score"] == pytest.approx(expected, abs=0.05)
    assert rep["credit"]["latest"]["coverage"] == 1.0


def test_decision_band_and_trigger_override(rep):
    d = rep["credit"]["decision"]
    assert d["score_level"] == 1                      # 37.4 -> Approve with covenants
    assert d["level"] == 2                            # M-Score red + cum CFO/PAT 0.76 < 0.8
    assert d["decision"] == "Enhanced due diligence"
    assert len(d["triggers"]) == 1 and "M-Score" in d["triggers"][0]


def test_decision_drivers_and_conditions(rep):
    d = rep["credit"]["decision"]
    assert [x["metric"] for x in d["drivers"][:2]] == ["CFO/total debt", "Profit up while CFO down"]
    assert d["drivers"][0]["contribution"] == pytest.approx(0.25 * 98.2143 / 3, abs=0.05)
    assert any("cash sweep" in c for c in d["conditions"])
    assert len(d["conditions"]) == len(set(d["conditions"])) <= 5


def test_interp_direction_and_clipping():
    assert F._interp(6, 6, 1.5) == 0 and F._interp(1.5, 6, 1.5) == 100
    assert F._interp(3.75, 6, 1.5) == pytest.approx(50)
    assert F._interp(20, 6, 1.5) == 0 and F._interp(-3, 6, 1.5) == 100
    assert math.isnan(F._interp(float("nan"), 0, 1))


def test_debt_free_company_scores_zero_debt_risk():
    drop = ("Long Term Debt", "Interest Expense")
    raw = make_raw(drop=drop)
    raw["balance"].loc["Total Debt"] = [0.0, 0.0, float("nan")]
    r = F.analyse(raw)
    ds = r["credit"]["latest"]["pillars"]["Debt-service capacity"]
    assert ds["score"] == 0
    assert {x["display"] for x in ds["metrics"]} == {"No interest cost", "Net cash", "Debt-free"}


def test_low_interest_cover_triggers_due_diligence():
    raw = make_raw()
    raw["income"].loc["Interest Expense", FY25] = 200    # core ICR 225/200 = 1.125x
    r = F.analyse(raw)
    d = r["credit"]["decision"]
    assert any("below 1.5x" in t for t in d["triggers"])
    assert d["level"] >= 2


def test_distress_plus_weak_cover_forces_decline():
    raw = make_raw()
    raw["income"].loc["Interest Expense", FY25] = 140                # core ICR 1.61x
    raw["balance"].loc["Retained Earnings", FY25] = -900            # pushes Z'' into distress
    raw["balance"].loc["Stockholders Equity", FY25] = 100
    r = F.analyse(raw)
    assert r["altman"]["z2"] < 1.1
    assert r["credit"]["decision"]["decision"] == "Decline / refer to committee"


def test_cews_history_and_trend():
    # Add an FY2023 so there are two scored years (FY2024, FY2025)
    raw = make_raw()
    for k, src in (("income", INCOME), ("balance", BALANCE), ("cashflow", CASHFLOW)):
        for lbl in raw[k].index:
            raw[k].loc[lbl, FY23] = src[lbl][FY24] * 0.9
    r = F.analyse(raw)
    h = r["credit"]["history"]
    assert list(h.index) == ["FY2024", "FY2025"]
    assert r["credit"]["trend_change"] == pytest.approx(h["CEWS"].iloc[-1] - h["CEWS"].iloc[0], abs=0.05)
    assert r["credit"]["trend"] in {"Deteriorating", "Stable", "Improving"}


def test_cews_not_applicable_for_financials():
    r = F.analyse(make_raw(sector="Financial Services"))
    assert not r["credit"]["applicable"] and "CAMELS" in r["credit"]["reason"]
    assert F.peer_row(r)["CEWS"] is None


def test_gap_in_periods_keeps_only_consecutive_years():
    # Nestle-style year-end change: an old period 3 years before the two recent ones
    raw = make_raw()
    old = pd.Timestamp("2021-12-31")
    for k in ("income", "balance", "cashflow"):
        raw[k][old] = raw[k][FY24] * 0.8
    r = F.analyse(raw)
    assert r["years"] == ["FY2024", "FY2025"]
    assert any("Gap in annual periods" in n for n in r["notes"])
    # Results are unchanged from the clean two-year mock
    assert r["ratios"].loc["FY2025", "accrual_ratio"] == pytest.approx(4.4444, abs=1e-3)


def test_gap_leaving_one_year_raises():
    raw = make_raw()
    for k in ("income", "balance", "cashflow"):
        raw[k] = raw[k].rename(columns={FY24: pd.Timestamp("2022-03-31")})
    with pytest.raises(F.DataError, match="consecutive"):
        F.analyse(raw)


# ---------------------------------------------------------------------------
# Company-name search (resolve_company) with a fake search function
# ---------------------------------------------------------------------------
def _fake_search(results):
    calls = []

    def search(query, exchange):
        calls.append((query, exchange))
        return results
    search.calls = calls
    return search


def test_name_resolves_to_top_match():
    match = {"ticker": "TATASTEEL.NS", "name": "Tata Steel Limited"}
    s = _fake_search([match])
    assert F.resolve_company("  tata   steel ", "NSE", search=s) == ("TATASTEEL.NS", [match])
    assert s.calls == [("tata steel", "NSE")]          # spaces normalised


def test_exact_ticker_wins_over_first_match():
    s = _fake_search([{"ticker": "HCL-INSYS.NS", "name": "HCL Infosystems"}, {"ticker": "INFY.NS", "name": "Infosys"}])
    ticker, cands = F.resolve_company("infy", "NSE", search=s)
    assert ticker == "INFY.NS" and len(cands) == 2


def test_explicit_tickers_and_aliases_skip_search():
    s = _fake_search([{"ticker": "WRONG.NS", "name": "x"}])
    assert F.resolve_company("TCS.BO", "NSE", search=s) == ("TCS.BO", [])
    assert F.resolve_company("l&t", "NSE", search=s) == ("LT.NS", [])
    assert F.resolve_company("Zomato", "BSE", search=s) == ("ETERNAL.BO", [])
    assert s.calls == []


def test_unknown_name_and_scrip_code_raise():
    with pytest.raises(F.DataError, match="No NSE company found"):
        F.resolve_company("no such company", "NSE", search=_fake_search([]))
    with pytest.raises(F.DataError, match="scrip code"):
        F.resolve_company("500209", "BSE", search=_fake_search([]))
    with pytest.raises(F.DataError):
        F.resolve_company("   ", "NSE", search=_fake_search([]))


def test_single_word_without_search_hit_is_tried_as_ticker():
    assert F.resolve_company("newco", "NSE", search=_fake_search([])) == ("NEWCO.NS", [])
