"""Forensic engine for the Credit early-warning radar.

Data fetch (yfinance), line-item mapping, ratios, Beneish M-Score, Altman Z /
Z'', Piotroski F-Score, classification-shifting tests, flags, the Credit
Early-Warning Score (CEWS) and the lending decision. No Streamlit code lives here.

All numbers are computed in this module. The AI layer (ai_analyst.py) only
explains results that were already computed.
"""
from __future__ import annotations

import math
import re
import time
from typing import Any, Callable

import numpy as np
import pandas as pd

# ---------------------------------------------------------------------------
# Configuration: every threshold used by the flags lives here.
# ---------------------------------------------------------------------------
THRESHOLDS: dict[str, Any] = {
    # Earnings manipulation
    "m_score": {"red": -1.78, "amber": -2.22},          # higher is worse
    "m_score_max_imputed": 4,                           # more imputed -> n/a
    # Cash quality
    "accrual_ratio_pct": {"red": 10.0, "amber": 5.0},   # higher is worse
    "cfo_pat": {"red": 0.5, "amber": 0.8},              # lower is worse
    # Working capital
    "rec_minus_rev_growth_pp": {"red": 15.0, "amber": 5.0},
    "inventory_days_change_pct": {"red": 20.0, "amber": 10.0},
    "inventory_days_min": 5.0,                          # below this, inventory is immaterial
    # Classification shifting (McVay 2006)
    "material_charge_pct_rev": 0.5,                     # charge >= 0.5% of revenue
    "material_charge_years": {"red": 3, "amber": 2},
    "charges_rise_pp": 0.5,                             # charges % up by > 0.5 pp
    "shift_years": {"red": 2, "amber": 1},
    "other_income_pct_pbt": {"red": 30.0, "amber": 15.0},
    # Distress & leverage
    "altman_z": {"distress": 1.81, "grey": 2.99},
    "altman_z2": {"distress": 1.1, "grey": 2.6},
    "piotroski": {"red": 3, "amber": 6},                # <=3 red, 4-6 amber
    "piotroski_min_tests": 6,
    "debt_minus_asset_growth_pp": {"red": 25.0, "amber": 10.0},
}

# Credit Early-Warning Score (CEWS): our own composite for the credit analyst.
# Each metric is mapped linearly from `good` (risk 0) to `bad` (risk 100) and
# clipped. Pillar = mean of its available metrics; CEWS = weighted mean of the
# available pillars (weights re-normalised). Higher = riskier.
CEWS_CONFIG: dict[str, Any] = {
    "pillars": {
        "Debt-service capacity": {"weight": 0.25, "metrics": {
            "interest_coverage": {"label": "Interest coverage (core EBIT/interest)", "good": 6.0, "bad": 1.5, "fmt": "x"},
            "net_debt_ebitda": {"label": "Net debt/EBITDA", "good": 1.0, "bad": 5.0, "fmt": "x"},
            "cfo_to_debt": {"label": "CFO/total debt", "good": 0.5, "bad": 0.1, "fmt": "x"},
        }},
        "Cash-flow quality": {"weight": 0.20, "metrics": {
            "cum_cfo_pat": {"label": "Cumulative CFO/PAT", "good": 1.0, "bad": 0.5, "fmt": "x"},
            "accrual_ratio": {"label": "Accrual ratio", "good": 0.0, "bad": 10.0, "fmt": "pct"},
            "fcf_positive_share": {"label": "Years with positive FCF", "good": 100.0, "bad": 0.0, "fmt": "pct0"},
            "profit_up_cfo_down": {"label": "Profit up while CFO down", "good": 0.0, "bad": 1.0, "fmt": "yesno"},
        }},
        "Leverage & distress": {"weight": 0.20, "metrics": {
            "altman_z2": {"label": "Altman Z''", "good": 2.6, "bad": 1.1, "fmt": "num"},
            "debt_equity": {"label": "Debt/equity", "good": 0.5, "bad": 2.5, "fmt": "x"},
            "debt_minus_asset_growth": {"label": "Debt growth minus asset growth", "good": 0.0, "bad": 25.0, "fmt": "pp"},
            "current_ratio": {"label": "Current ratio", "good": 1.5, "bad": 0.8, "fmt": "x"},
        }},
        "Earnings integrity": {"weight": 0.20, "metrics": {
            "m_score": {"label": "Beneish M-Score", "good": -2.5, "bad": -1.78, "fmt": "num"},
            "rec_minus_rev_growth": {"label": "Receivables growth minus revenue growth", "good": 0.0, "bad": 15.0, "fmt": "pp"},
            "material_charge_years": {"label": "Years with material one-time charges", "good": 1.0, "bad": 3.0, "fmt": "int"},
            "shift_years": {"label": "Years with core margin up while charges up", "good": 0.0, "bad": 2.0, "fmt": "int"},
            "other_income_pct_pbt": {"label": "Non-operating income % of PBT", "good": 10.0, "bad": 30.0, "fmt": "pct"},
        }},
        "Operating trend": {"weight": 0.15, "metrics": {
            "revenue_growth": {"label": "Revenue growth", "good": 8.0, "bad": -10.0, "fmt": "pct"},
            "core_margin_change": {"label": "Core margin change", "good": 0.0, "bad": -5.0, "fmt": "pp"},
            "piotroski": {"label": "Piotroski F-Score", "good": 7.0, "bad": 3.0, "fmt": "int"},
        }},
    },
    "min_coverage": 0.5,          # need at least half the metrics, else no score
    "cum_pat_nonpositive_risk": 75.0,
    "trend_points": 10.0,         # CEWS change that counts as deteriorating / improving
    # Decision bands on CEWS: (upper bound, decision, action)
    "bands": [
        (30.0, "Approve", "Standard terms and annual review."),
        (50.0, "Approve with covenants", "Lend with tighter covenants and quarterly monitoring."),
        (70.0, "Enhanced due diligence", "Hold the decision until the issues below are verified."),
        (math.inf, "Decline / refer to committee", "Risk too high for standard approval; refer to the credit committee."),
    ],
    # Hard triggers set a minimum decision level (0-3) regardless of the score
    "triggers": {
        "icr_min": 1.5,               # interest coverage below -> level 2
        "z2_distress": 1.1,           # Z'' distress AND coverage below icr_distress -> level 3
        "icr_distress": 2.0,
        "m_red": -1.78,               # M-Score red AND cumulative CFO/PAT below -> level 2
        "cum_cfo_pat_min": 0.8,
    },
}

BENEISH_COEF = {
    "const": -4.84, "DSRI": 0.920, "GMI": 0.528, "AQI": 0.404, "SGI": 0.892,
    "DEPI": 0.115, "SGAI": -0.172, "TATA": 4.679, "LVGI": -0.327,
}
BENEISH_VARS = ["DSRI", "GMI", "AQI", "SGI", "DEPI", "SGAI", "TATA", "LVGI"]

GREEN, AMBER, RED, NA = "Green", "Amber", "Red", "n/a"
STATUS_RANK = {NA: -1, GREEN: 0, AMBER: 1, RED: 2}
AREAS = [
    "Earnings manipulation", "Cash quality", "Working capital",
    "Classification shifting", "Distress & leverage",
]
FINANCIAL_SECTORS = {"Financial Services"}

# ---------------------------------------------------------------------------
# Line-item mapping. Labels are searched across income statement, balance
# sheet and cash flow; for each period the first non-empty label wins.
# Built from explore_data.py runs on INFY, TITAN, ASIANPAINT, TATASTEEL, MARUTI.
# ---------------------------------------------------------------------------
LINE_ITEMS: dict[str, list[str]] = {
    "revenue": ["Total Revenue", "Operating Revenue"],
    "cogs": ["Cost Of Revenue", "Reconciled Cost Of Revenue"],
    "gross_profit": ["Gross Profit"],
    "sga": ["Selling General And Administration", "General And Administrative Expense"],
    "operating_income": ["Operating Income", "Total Operating Income As Reported"],
    "ebit": ["EBIT"],
    "pretax_income": ["Pretax Income"],
    "net_income": ["Net Income", "Net Income Common Stockholders",
                   "Net Income From Continuing Operation Net Minority Interest"],
    "unusual_items": ["Total Unusual Items", "Total Unusual Items Excluding Goodwill",
                      "Special Income Charges"],
    "other_non_op_income": ["Other Non Operating Income Expenses"],
    "interest_income": ["Interest Income Non Operating", "Interest Income"],
    "interest_expense": ["Interest Expense", "Interest Expense Non Operating"],
    "depreciation": ["Reconciled Depreciation",
                     "Depreciation And Amortization In Income Statement",
                     "Depreciation And Amortization", "Depreciation Amortization Depletion"],
    "total_assets": ["Total Assets"],
    "current_assets": ["Current Assets"],
    "current_liabilities": ["Current Liabilities"],
    "receivables": ["Accounts Receivable", "Receivables", "Gross Accounts Receivable"],
    "inventory": ["Inventory"],
    "net_ppe": ["Net PPE"],
    "st_investments": ["Other Short Term Investments", "Short Term Investments"],
    # Beneish AQI "securities" = long-term investments. Short-term investments
    # are already inside current assets on Yahoo, so they must not be added again.
    # Filled below from Long Term Equity Investment + Investmentin Financial Assets.
    "lt_investments": ["Investments And Advances"],
    "cash": ["Cash And Cash Equivalents", "Cash Financial"],
    "long_term_debt": ["Long Term Debt", "Long Term Debt And Capital Lease Obligation"],
    "total_debt": ["Total Debt"],
    "equity": ["Stockholders Equity", "Common Stock Equity"],
    "retained_earnings": ["Retained Earnings"],
    "total_liabilities": ["Total Liabilities Net Minority Interest"],
    "shares": ["Ordinary Shares Number", "Share Issued"],
    "cfo": ["Operating Cash Flow", "Cash Flow From Continuing Operating Activities"],
    "capex": ["Capital Expenditure", "Purchase Of PPE"],
}

ITEM_LABELS = {
    "revenue": "Revenue", "cogs": "Cost of revenue", "gross_profit": "Gross profit",
    "sga": "SG&A", "operating_income": "Operating income (core)", "ebit": "EBIT",
    "pretax_income": "Profit before tax", "net_income": "Net income (PAT)",
    "unusual_items": "Total unusual items", "other_non_op_income": "Other non-operating income",
    "interest_income": "Interest income",
    "other_income": "Non-operating income incl. one-offs (EBIT − core operating income)",
    "interest_expense": "Interest expense", "depreciation": "Depreciation",
    "total_assets": "Total assets", "current_assets": "Current assets",
    "current_liabilities": "Current liabilities", "receivables": "Receivables",
    "inventory": "Inventory", "net_ppe": "Net PPE", "st_investments": "Short-term investments",
    "lt_investments": "Long-term investments",
    "cash": "Cash", "long_term_debt": "Long-term debt", "total_debt": "Total debt",
    "equity": "Shareholders' equity", "retained_earnings": "Retained earnings",
    "total_liabilities": "Total liabilities", "shares": "Shares outstanding (crore)",
    "cfo": "Operating cash flow (CFO)", "capex": "Capex",
    "core_ebit": "Core EBIT (operating income)", "ebitda": "Core EBITDA (derived)", "net_debt": "Net debt (derived)", "fcf": "Free cash flow (derived)",
}

RATIO_LABELS = {
    "revenue_growth": "Revenue growth %",
    "receivables_growth": "Receivables growth %",
    "debtor_days": "Debtor days",
    "inventory_days": "Inventory days",
    "gross_margin": "Gross margin %",
    "core_operating_margin": "Core operating margin %",
    "net_margin": "Net margin %",
    "unusual_pct_revenue": "Unusual items % of revenue",
    "cfo_pat": "CFO/PAT (x)",
    "accrual_ratio": "Accrual ratio %",
    "other_income_pct_pbt": "Non-operating income % of PBT",
    "debt_growth": "Debt growth %",
    "asset_growth": "Asset growth %",
    "current_ratio": "Current ratio (x)",
    "debt_equity": "Debt/equity (x)",
    "interest_coverage": "Interest coverage (x)",
    "net_debt_ebitda": "Net debt/EBITDA (x)",
    "cfo_to_debt": "CFO/total debt (x)",
}


class DataError(Exception):
    """Raised when a ticker has no usable data. The message is user-facing."""


# ---------------------------------------------------------------------------
# Ticker handling and data fetch
# ---------------------------------------------------------------------------
def normalize_ticker(raw: str, exchange: str = "NSE") -> str:
    """Upper-case the ticker and append .NS / .BO if no suffix was given."""
    t = (raw or "").strip().upper()
    if not t:
        raise DataError("Please enter a ticker.")
    if t.endswith(".NS") or t.endswith(".BO"):
        base = t[:-3]
    else:
        base = t
        t = t + (".BO" if exchange.upper() == "BSE" else ".NS")
    if base.isdigit():
        raise DataError(
            f"'{base}' looks like a numeric BSE scrip code. Yahoo Finance does not serve "
            f"data for scrip codes; use the BSE symbol instead (for example INFY.BO, TCS.BO)."
        )
    return t


# Common short forms and renamed companies that Yahoo's name search does not find
TICKER_ALIASES = {
    "L&T": "LT", "LNT": "LT", "HUL": "HINDUNILVR", "SBI": "SBIN", "RIL": "RELIANCE",
    "AIRTEL": "BHARTIARTL", "BHARTI AIRTEL": "BHARTIARTL", "M&M": "M&M", "MAHINDRA": "M&M",
    "ZOMATO": "ETERNAL", "KOTAK": "KOTAKBANK", "ICICI": "ICICIBANK", "AXIS": "AXISBANK",
}


def search_companies(query: str, exchange: str = "NSE", limit: int = 6) -> list[dict]:
    """Yahoo name search, filtered to equities on the chosen exchange: [{ticker, name}]."""
    import yfinance as yf

    suffix = ".BO" if exchange.upper() == "BSE" else ".NS"
    try:
        quotes = yf.Search(query, max_results=15, news_count=0).quotes
    except Exception:
        return []
    out, seen = [], set()
    for q in quotes:
        sym = str(q.get("symbol") or "")
        if q.get("quoteType") != "EQUITY" or not sym.endswith(suffix) or sym in seen:
            continue
        seen.add(sym)
        out.append({"ticker": sym, "name": q.get("longname") or q.get("shortname") or sym})
    # Drop extra trading-series listings (e.g. TMCV-BL.NS) when the main listing (TMCV.NS) is present
    main = {c["ticker"] for c in out}
    out = [c for c in out if not (re.search(r"-[A-Z0-9]{2}\.(NS|BO)$", c["ticker"])
                                  and re.sub(r"-[A-Z0-9]{2}(\.(NS|BO))$", r"\1", c["ticker"]) in main)]
    return out[:limit]


def resolve_company(query: str, exchange: str = "NSE",
                    search=search_companies) -> tuple[str, list[dict]]:
    """Turn a company name or a ticker into a ticker. Returns (ticker, candidate matches).

    "Tata Steel" -> TATASTEEL.NS; "TITAN" and "TITAN.NS" still work as tickers.
    Raises DataError with a user-facing message when nothing matches.
    """
    q = " ".join((query or "").split())
    if not q:
        raise DataError("Please enter a company name or ticker.")
    up = q.upper()
    if up.endswith((".NS", ".BO")) or up.replace(" ", "").isdigit():
        return normalize_ticker(q, exchange), []          # explicit ticker or scrip code
    if up in TICKER_ALIASES:
        return normalize_ticker(TICKER_ALIASES[up], exchange), []
    candidates = search(q, exchange)
    if candidates:
        as_ticker = normalize_ticker(q, exchange) if " " not in q else None
        exact = next((c for c in candidates if c["ticker"] == as_ticker), None)
        return (exact or candidates[0])["ticker"], candidates
    if " " in q:
        raise DataError(f"No {exchange.upper()} company found for '{q}'. Try a shorter name "
                        f"(e.g. 'Tata Steel') or the ticker symbol.")
    return normalize_ticker(q, exchange), []              # unknown to search: try it as a ticker


def _fx_series(currency: str, dates: list[pd.Timestamp]) -> dict:
    """Rates converting `currency` into INR at each date, plus the latest rate."""
    import yfinance as yf

    pair = yf.Ticker(f"{currency}INR=X")
    start = min(dates) - pd.Timedelta(days=15)
    hist = pair.history(start=start.strftime("%Y-%m-%d"))["Close"]
    if hist.empty:
        raise DataError(f"Could not fetch the {currency}/INR exchange rate.")
    hist.index = hist.index.tz_localize(None)
    period_rates = {}
    for d in dates:
        upto = hist[hist.index <= d + pd.Timedelta(days=1)]
        period_rates[pd.Timestamp(d)] = float(upto.iloc[-1] if not upto.empty else hist.iloc[0])
    return {"currency": currency, "period_rates": period_rates, "latest": float(hist.iloc[-1])}


def fetch_raw(ticker: str) -> dict:
    """Fetch statements and company info for a normalized ticker."""
    import yfinance as yf

    tk = yf.Ticker(ticker)
    income, balance, cashflow = tk.income_stmt, tk.balance_sheet, tk.cashflow
    try:
        quarterly = tk.quarterly_income_stmt
    except Exception:
        quarterly = pd.DataFrame()
    if (income is None or income.empty) and (balance is None or balance.empty):
        raise DataError(
            f"No financial statements found for {ticker}. Check the ticker and exchange "
            f"(NSE uses .NS, BSE uses .BO with the symbol, not the scrip code)."
        )
    # Yahoo's profile call fails intermittently. Without it we would not know the
    # reporting currency (Infosys reports in USD), so retry, then refuse to guess.
    info = {}
    for attempt in range(3):
        try:
            info = tk.info or {}
        except Exception:
            info = {}
        if info.get("longName") or info.get("shortName"):
            break
        time.sleep(1.5 * (attempt + 1))
    if not (info.get("longName") or info.get("shortName")):
        raise DataError(
            f"Yahoo Finance returned statements for {ticker} but not its company profile "
            f"(reporting currency, sector, market cap). Please try again in a minute."
        )
    if not info.get("financialCurrency"):
        info["_currency_assumed"] = True
    if not info.get("marketCap"):
        try:
            info["marketCap"] = tk.fast_info.get("marketCap")
        except Exception:
            pass

    fin_ccy = (info.get("financialCurrency") or "INR").upper()
    fx = None
    if fin_ccy != "INR":
        dates = sorted(set(income.columns) | set(balance.columns) | set(cashflow.columns))
        fx = _fx_series(fin_ccy, [pd.Timestamp(d) for d in dates])
    return {
        "ticker": ticker, "income": income, "balance": balance, "cashflow": cashflow,
        "quarterly": quarterly, "info": info, "fx": fx,
    }


# ---------------------------------------------------------------------------
# Small numeric helpers
# ---------------------------------------------------------------------------
def _num(x) -> float:
    try:
        v = float(x)
    except (TypeError, ValueError):
        return math.nan
    return v if math.isfinite(v) else math.nan


def _ok(*vals) -> bool:
    return all(isinstance(v, (int, float, np.floating)) and math.isfinite(v) for v in vals)


def _div(a, b):
    """Element-wise a / b with NaN where b is 0 or missing."""
    if isinstance(b, pd.Series):
        return a / b.where(b != 0)
    return a / b if _ok(b) and b != 0 else math.nan


def _growth(s: pd.Series) -> pd.Series:
    """Year-on-year growth in %, NaN when the prior value is zero or negative."""
    prev = s.shift(1)
    return (s / prev.where(prev > 0) - 1) * 100


def fiscal_label(ts: pd.Timestamp) -> str:
    """Annual label: the year in which the fiscal year ends (Mar 2025 -> FY2025)."""
    return f"FY{pd.Timestamp(ts).year}"


def quarter_label(ts: pd.Timestamp) -> str:
    """Indian fiscal quarter label (Apr-Mar year): Jun 2025 -> Q1 FY2026."""
    ts = pd.Timestamp(ts)
    fy = ts.year + 1 if ts.month > 3 else ts.year
    q = {6: 1, 9: 2, 12: 3, 3: 4}.get(ts.month, (ts.month - 4) % 12 // 3 + 1)
    return f"Q{q} FY{fy}"


# ---------------------------------------------------------------------------
# Line-item extraction
# ---------------------------------------------------------------------------
def _combine(*frames: pd.DataFrame) -> pd.DataFrame:
    frames = [f for f in frames if f is not None and not f.empty]
    if not frames:
        return pd.DataFrame()
    df = pd.concat(frames)
    return df[~df.index.duplicated(keep="first")]


def _coalesce(df: pd.DataFrame, labels: list[str]) -> tuple[pd.Series, str | None]:
    """Per-period first non-null value across fallback labels."""
    out = pd.Series(np.nan, index=df.columns, dtype=float)
    source = None
    for lbl in labels:
        if lbl not in df.index:
            continue
        row = df.loc[lbl]
        if isinstance(row, pd.DataFrame):
            row = row.iloc[0]
        row = pd.to_numeric(row, errors="coerce")
        fill = out.isna() & row.notna()
        if fill.any():
            source = source or lbl
            out[fill] = row[fill]
    return out, source


MAX_PERIOD_GAP_DAYS = 400  # about 13 months; a longer gap breaks year-on-year comparisons


def extract_items(income: pd.DataFrame, balance: pd.DataFrame,
                  cashflow: pd.DataFrame) -> tuple[pd.DataFrame, dict, list[str]]:
    """Return (items by fiscal year oldest-first, source label per item, notes)."""
    df = _combine(income, balance, cashflow)
    if df.empty:
        raise DataError("The financial statements are empty.")
    df = df[sorted(df.columns)]  # yfinance gives newest-first; we want oldest-first
    items, sources, notes = {}, {}, []
    for item, labels in LINE_ITEMS.items():
        items[item], sources[item] = _coalesce(df, labels)
    it = pd.DataFrame(items)

    # Derived fallbacks
    if it["gross_profit"].isna().any():
        it["gross_profit"] = it["gross_profit"].fillna(it["revenue"] - it["cogs"])
    if it["cogs"].isna().any():
        it["cogs"] = it["cogs"].fillna(it["revenue"] - it["gross_profit"])
    if it["ebit"].isna().any():
        it["ebit"] = it["ebit"].fillna(it["pretax_income"] + it["interest_expense"].abs())
    if it["total_liabilities"].isna().any() and "Total Equity Gross Minority Interest" in df.index:
        teq = pd.to_numeric(df.loc["Total Equity Gross Minority Interest"], errors="coerce")
        it["total_liabilities"] = it["total_liabilities"].fillna(it["total_assets"] - teq)
    parts = [pd.to_numeric(df.loc[lbl], errors="coerce") for lbl in
             ("Long Term Equity Investment", "Investmentin Financial Assets") if lbl in df.index]
    if parts:
        lt_sum = sum(p.fillna(0) for p in parts).where(~pd.concat(parts, axis=1).isna().all(axis=1))
        if sources["lt_investments"] is None and lt_sum.notna().any():
            sources["lt_investments"] = "Long Term Equity Investment + Investmentin Financial Assets"
        it["lt_investments"] = it["lt_investments"].fillna(lt_sum)
    if it["lt_investments"].isna().all() and it["current_assets"].notna().any():
        notes.append("No long-term investments reported; Beneish AQI treats securities as 0.")
        sources["lt_investments"] = "assumed 0"
        it["lt_investments"] = 0.0
    it["interest_expense"] = it["interest_expense"].abs()
    it["depreciation"] = it["depreciation"].abs()
    both_na = it["other_non_op_income"].isna() & it["interest_income"].isna()
    label_oi = (it["other_non_op_income"].fillna(0) + it["interest_income"].fillna(0)).where(~both_na)
    # Non-operating income = everything between core operating income and EBIT: other income
    # plus one-off gains/losses. Yahoo often files large one-offs (e.g. a dues waiver) under
    # unusual items, which the "other income" labels alone would miss.
    it["other_income"] = (it["ebit"] - it["operating_income"]).fillna(label_oi)
    # Credit items use core profit so one-off gains cannot inflate debt-service capacity
    it["core_ebit"] = it["operating_income"].fillna(it["ebit"])
    it["ebitda"] = it["core_ebit"] + it["depreciation"]
    it["net_debt"] = it["total_debt"] - it["cash"].fillna(0) - it["st_investments"].fillna(0)
    it["fcf"] = it["cfo"] + it["capex"]  # capex is reported negative

    # Keep periods that have revenue (drops yfinance's mostly-empty oldest column)
    it = it[it["revenue"].notna()]
    # Year-on-year tests need consecutive years. A year-end change can leave a gap (Nestle India:
    # Dec-2022 then Mar-2025), so keep only the latest run with no gap above MAX_PERIOD_GAP_DAYS.
    ends = [pd.Timestamp(d) for d in it.index]
    start = len(ends) - 1
    while start > 0 and (ends[start] - ends[start - 1]).days <= MAX_PERIOD_GAP_DAYS:
        start -= 1
    if start > 0:
        notes.append(f"Gap in annual periods (year-end change or missing year): periods up to "
                     f"{ends[start - 1]:%b %Y} are excluded; only consecutive years from {ends[start]:%b %Y} are used.")
        it = it.iloc[start:]
    if len(it) < 2:
        raise DataError(f"Only {len(it)} consecutive annual period(s) with revenue are available; at least 2 are "
                        f"needed. (A recent year-end change can leave a gap in Yahoo's data.)")
    dates = list(it.index)
    labels = [fiscal_label(d) for d in dates]
    if len(set(labels)) != len(labels):  # year-end change: keep labels unique
        labels = [f"{fiscal_label(d)}-{pd.Timestamp(d).month:02d}" for d in dates]
    it.index = labels
    it.attrs["period_ends"] = [pd.Timestamp(d).strftime("%Y-%m-%d") for d in dates]  # JSON-safe
    for item in LINE_ITEMS:
        if it[item].isna().all() and sources.get(item) != "assumed 0":
            sources[item] = None
    return it, sources, notes


def items_in_crore(items: pd.DataFrame, fx: dict | None) -> pd.DataFrame:
    """Convert monetary items to INR crore (each year at its year-end FX rate)."""
    out = items.copy()
    if fx:
        rates = [fx["period_rates"].get(pd.Timestamp(d), fx["latest"]) for d in items.attrs["period_ends"]]
        out.attrs = {}
        rate = pd.Series(rates, index=items.index)
    else:
        rate = pd.Series(1.0, index=items.index)
    for col in out.columns:
        out[col] = out[col] / 1e7 if col == "shares" else out[col] * rate / 1e7
    return out


# ---------------------------------------------------------------------------
# Ratios
# ---------------------------------------------------------------------------
def compute_ratios(it: pd.DataFrame) -> pd.DataFrame:
    r = pd.DataFrame(index=it.index)
    rev, pat, cfo, ta = it["revenue"], it["net_income"], it["cfo"], it["total_assets"]
    r["revenue_growth"] = _growth(rev)
    r["receivables_growth"] = _growth(it["receivables"])
    r["debtor_days"] = _div(it["receivables"], rev) * 365
    r["inventory_days"] = _div(it["inventory"], it["cogs"]) * 365
    r["gross_margin"] = _div(it["gross_profit"], rev) * 100
    r["core_operating_margin"] = _div(it["operating_income"], rev) * 100
    r["net_margin"] = _div(pat, rev) * 100
    r["unusual_pct_revenue"] = _div(it["unusual_items"], rev) * 100
    r["cfo_pat"] = _div(cfo, pat.where(pat > 0))
    avg_ta = ((ta + ta.shift(1)) / 2).fillna(ta)  # first year falls back to closing assets
    r["accrual_ratio"] = _div(pat - cfo, avg_ta) * 100
    pbt = it["pretax_income"]
    r["other_income_pct_pbt"] = _div(it["other_income"], pbt.where(pbt > 0)) * 100
    r["debt_growth"] = _growth(it["total_debt"])
    r["asset_growth"] = _growth(ta)
    r["current_ratio"] = _div(it["current_assets"], it["current_liabilities"])
    r["debt_equity"] = _div(it["total_debt"], it["equity"])
    r["interest_coverage"] = _div(it["core_ebit"], it["interest_expense"])
    r["net_debt_ebitda"] = _div(it["net_debt"], it["ebitda"].where(it["ebitda"] > 0))
    r["cfo_to_debt"] = _div(cfo, it["total_debt"])
    return r


# ---------------------------------------------------------------------------
# Beneish M-Score
# ---------------------------------------------------------------------------
def _safe(fn: Callable[[], float]) -> float:
    with np.errstate(all="ignore"):
        try:
            v = float(fn())
        except (TypeError, ValueError, ZeroDivisionError):
            return math.nan
    return v if math.isfinite(v) else math.nan


def beneish(it: pd.DataFrame) -> pd.DataFrame:
    """8-variable M-Score for each year that has a prior year.

    Missing indices are set to the neutral value (1, or 0 for TATA) and
    listed in the `imputed` column.
    """
    rows = []
    for i in range(1, len(it)):
        t, p = it.iloc[i], it.iloc[i - 1]

        def aq(x):
            return 1 - (x.current_assets + x.net_ppe + x.lt_investments) / x.total_assets

        def dep_rate(x):
            return x.depreciation / (x.depreciation + x.net_ppe)

        raw = {
            "DSRI": _safe(lambda: (t.receivables / t.revenue) / (p.receivables / p.revenue)),
            "GMI": _safe(lambda: (p.gross_profit / p.revenue) / (t.gross_profit / t.revenue)),
            "AQI": _safe(lambda: aq(t) / aq(p)),
            "SGI": _safe(lambda: t.revenue / p.revenue),
            "DEPI": _safe(lambda: dep_rate(p) / dep_rate(t)),
            "SGAI": _safe(lambda: (t.sga / t.revenue) / (p.sga / p.revenue)),
            "TATA": _safe(lambda: (t.net_income - t.cfo) / t.total_assets),
            "LVGI": _safe(lambda: ((t.current_liabilities + t.long_term_debt) / t.total_assets)
                          / ((p.current_liabilities + p.long_term_debt) / p.total_assets)),
        }
        imputed = [k for k, v in raw.items() if math.isnan(v)]
        vals = {k: (v if not math.isnan(v) else (0.0 if k == "TATA" else 1.0)) for k, v in raw.items()}
        m = BENEISH_COEF["const"] + sum(BENEISH_COEF[k] * vals[k] for k in BENEISH_VARS)
        rows.append({"year": it.index[i], **vals, "M": m,
                     "imputed": ", ".join(imputed), "n_imputed": len(imputed)})
    return pd.DataFrame(rows).set_index("year") if rows else pd.DataFrame()


# ---------------------------------------------------------------------------
# Altman Z and Z''
# ---------------------------------------------------------------------------
def _zone(z: float, cut: dict) -> str:
    if not _ok(z):
        return NA
    return "Distress" if z < cut["distress"] else "Grey" if z < cut["grey"] else "Safe"


def altman(it: pd.DataFrame, market_cap: float, i: int = -1) -> dict:
    """Original market-based Z and book-based Z'' for year position `i` (default latest).

    `market_cap` must be in the same currency as the statements.
    """
    L = it.iloc[i]
    notes = []
    ta, tl = _num(L.total_assets), _num(L.total_liabilities)
    re = _num(L.retained_earnings)
    if not _ok(re):
        re = 0.0
        notes.append("Retained earnings missing; set to 0 in Altman Z and Z''.")
    parts = {
        "WC/TA": _safe(lambda: (L.current_assets - L.current_liabilities) / ta),
        "RE/TA": _safe(lambda: re / ta),
        "EBIT/TA": _safe(lambda: L.ebit / ta),
        "Sales/TA": _safe(lambda: L.revenue / ta),
        "MarketCap/TL": _safe(lambda: market_cap / tl),
        "BookEquity/TL": _safe(lambda: L.equity / tl),
    }
    core = [parts["WC/TA"], parts["RE/TA"], parts["EBIT/TA"]]
    z = z2 = math.nan
    if _ok(*core, parts["Sales/TA"], parts["MarketCap/TL"]):
        z = (1.2 * parts["WC/TA"] + 1.4 * parts["RE/TA"] + 3.3 * parts["EBIT/TA"]
             + 0.6 * parts["MarketCap/TL"] + 1.0 * parts["Sales/TA"])
    elif not _ok(_num(market_cap)):
        notes.append("Market cap unavailable; original Altman Z not computed.")
    if _ok(*core, parts["BookEquity/TL"]):
        z2 = (6.56 * parts["WC/TA"] + 3.26 * parts["RE/TA"] + 6.72 * parts["EBIT/TA"]
              + 1.05 * parts["BookEquity/TL"])
    return {
        "year": it.index[i], "z": z, "z_zone": _zone(z, THRESHOLDS["altman_z"]),
        "z2": z2, "z2_zone": _zone(z2, THRESHOLDS["altman_z2"]),
        "components": parts, "notes": notes,
    }


# ---------------------------------------------------------------------------
# Piotroski F-Score
# ---------------------------------------------------------------------------
def piotroski(it: pd.DataFrame, i: int = -1) -> dict:
    """Nine pass/fail tests, year `i` versus the year before. ROA uses year-end assets."""
    i = i % len(it)
    t, p = it.iloc[i], it.iloc[i - 1]

    def roa(x):
        return _safe(lambda: x.net_income / x.total_assets)

    def lev(x):
        return _safe(lambda: x.long_term_debt / x.total_assets)

    def cr(x):
        return _safe(lambda: x.current_assets / x.current_liabilities)

    def gm(x):
        return _safe(lambda: x.gross_profit / x.revenue)

    def at(x):
        return _safe(lambda: x.revenue / x.total_assets)

    def test(name, cur, prev, rule):
        ok = _ok(cur) and (prev is None or _ok(prev))
        return {"test": name, "latest": cur, "prior": prev, "pass": bool(rule()) if ok else None}

    cfo_t, ni_t = _num(t.cfo), _num(t.net_income)
    lev_t, lev_p = lev(t), lev(p)
    tests = [
        test("ROA > 0", roa(t), None, lambda: roa(t) > 0),
        test("CFO > 0", cfo_t, None, lambda: cfo_t > 0),
        test("ROA improved", roa(t), roa(p), lambda: roa(t) > roa(p)),
        test("CFO > net income", cfo_t, ni_t if _ok(ni_t) else math.nan, lambda: cfo_t > ni_t),
        test("Long-term debt/TA fell", lev_t, lev_p,
             lambda: lev_t < lev_p or (lev_t == 0 and lev_p == 0)),
        test("Current ratio improved", cr(t), cr(p), lambda: cr(t) > cr(p)),
        test("No new shares issued", _num(t.shares), _num(p.shares), lambda: t.shares <= p.shares),
        test("Gross margin improved", gm(t), gm(p), lambda: gm(t) > gm(p)),
        test("Asset turnover improved", at(t), at(p), lambda: at(t) > at(p)),
    ]
    tested = sum(1 for x in tests if x["pass"] is not None)
    passed = sum(1 for x in tests if x["pass"])
    score = passed if tested >= THRESHOLDS["piotroski_min_tests"] else None
    return {"year": it.index[i], "score": score, "tested": tested, "tests": tests}


# ---------------------------------------------------------------------------
# Classification shifting (McVay 2006)
# ---------------------------------------------------------------------------
def classification_shifting(it: pd.DataFrame, ratios: pd.DataFrame) -> dict:
    charges = (-it["unusual_items"]).clip(lower=0)
    charges_pct = _div(charges, it["revenue"]) * 100
    core = ratios["core_operating_margin"]
    table = pd.DataFrame({
        "charges_pct_revenue": charges_pct,
        "core_operating_margin": core,
        "core_margin_change_pp": core.diff(),
        "charges_change_pp": charges_pct.diff(),
    })
    available = charges_pct.notna().any()
    material = table["charges_pct_revenue"] >= THRESHOLDS["material_charge_pct_rev"]
    suspicious = (table["core_margin_change_pp"] > 0) & (
        table["charges_change_pp"] > THRESHOLDS["charges_rise_pp"])
    table["material_charge"] = material
    table["suspicious"] = suspicious
    return {
        "table": table,
        "available": bool(available),
        "material_years": int(material.sum()) if available else None,
        "suspicious_years": list(table.index[suspicious]) if available else [],
        "n_suspicious": int(suspicious.sum()) if available else None,
    }


# ---------------------------------------------------------------------------
# Flags and risk score
# ---------------------------------------------------------------------------
def _higher_worse(v: float, t: dict) -> str:
    if not _ok(v):
        return NA
    return RED if v > t["red"] else AMBER if v > t["amber"] else GREEN


def _lower_worse(v: float, t: dict) -> str:
    if not _ok(v):
        return NA
    return RED if v < t["red"] else AMBER if v < t["amber"] else GREEN


def _fmt(v, kind: str = "num") -> str:
    if v is None or (isinstance(v, float) and not math.isfinite(v)):
        return "n/a"
    return {"pct": f"{v:.1f}%", "pp": f"{v:+.1f} pp", "x": f"{v:.2f}x",
            "int": f"{int(v)}", "num": f"{v:.2f}"}[kind]


def _flag(area, check, value, status, meaning):
    return {"area": area, "check": check, "value": value, "status": status, "meaning": meaning}


def build_flags(it, ratios, m_df, alt, pio, shift, is_financial) -> list[dict]:
    T = THRESHOLDS
    flags = []
    last, prev = it.iloc[-1], it.iloc[-2]
    rl = ratios.iloc[-1]
    yr = it.index[-1]

    # Earnings manipulation
    if not m_df.empty:
        m_last = m_df.iloc[-1]
        m = m_last["M"]
        status = _higher_worse(m, T["m_score"])
        meaning = "Above -1.78 resembles past manipulators; -2.22 to -1.78 is a watch zone."
        if m_last["n_imputed"] > T["m_score_max_imputed"]:
            status, meaning = NA, f"Too many inputs missing ({m_last['imputed']})."
        elif m_last["n_imputed"]:
            meaning += f" Imputed: {m_last['imputed']}."
        flags.append(_flag("Earnings manipulation", f"Beneish M-Score ({m_df.index[-1]})",
                           _fmt(m), status, meaning))
    else:
        flags.append(_flag("Earnings manipulation", "Beneish M-Score", "n/a", NA, "Needs two years."))

    # Cash quality
    flags.append(_flag("Cash quality", f"Accrual ratio ({yr})", _fmt(rl.accrual_ratio, "pct"),
                       _higher_worse(rl.accrual_ratio, T["accrual_ratio_pct"]),
                       "Profit not backed by cash, scaled by average assets; high accruals tend to reverse."))
    pat_last = _num(last.net_income)
    cp = rl.cfo_pat if _ok(pat_last) and pat_last > 0 else math.nan
    flags.append(_flag("Cash quality", f"CFO/PAT ({yr})", _fmt(cp, "x"),
                       _lower_worse(cp, T["cfo_pat"]),
                       "Share of profit converted into operating cash." if _ok(cp)
                       else "Not meaningful when PAT is zero or negative."))
    cum_pat, cum_cfo = it["net_income"].sum(min_count=1), it["cfo"].sum(min_count=1)
    if _ok(cum_pat, cum_cfo) and cum_pat > 0:
        ccp = cum_cfo / cum_pat
        flags.append(_flag("Cash quality", f"Cumulative CFO/PAT ({it.index[0]}-{yr})", _fmt(ccp, "x"),
                           _lower_worse(ccp, T["cfo_pat"]),
                           "Multi-year cash conversion smooths out one-off timing effects."))
    elif _ok(cum_pat, cum_cfo):
        flags.append(_flag("Cash quality", f"Cumulative CFO/PAT ({it.index[0]}-{yr})", "PAT ≤ 0", AMBER,
                           "Cumulative profit is zero or negative over the period."))
    else:
        flags.append(_flag("Cash quality", "Cumulative CFO/PAT", "n/a", NA, "PAT or CFO missing."))
    if _ok(last.net_income, prev.net_income, last.cfo, prev.cfo):
        diverge = last.net_income > prev.net_income and last.cfo < prev.cfo
        flags.append(_flag("Cash quality", f"Profit up, CFO down ({yr})",
                           "Yes" if diverge else "No", RED if diverge else GREEN,
                           "Rising profit with falling cash flow is a classic accrual warning."))
    else:
        flags.append(_flag("Cash quality", "Profit up, CFO down", "n/a", NA, "PAT or CFO missing."))
    if _ok(last.cfo):
        flags.append(_flag("Cash quality", f"Negative CFO ({yr})", "Yes" if last.cfo < 0 else "No",
                           RED if last.cfo < 0 else GREEN, "Operations consumed cash in the latest year."))
    else:
        flags.append(_flag("Cash quality", "Negative CFO", "n/a", NA, "CFO missing."))

    # Working capital
    gap = rl.receivables_growth - rl.revenue_growth
    flags.append(_flag("Working capital", f"Receivables growth minus revenue growth ({yr})", _fmt(gap, "pp"),
                       _higher_worse(gap, T["rec_minus_rev_growth_pp"]),
                       "Receivables outpacing sales can signal aggressive revenue recognition."))
    d_t, d_p = ratios["inventory_days"].iloc[-1], ratios["inventory_days"].iloc[-2]
    inv_chg = _safe(lambda: (d_t / d_p - 1) * 100)
    inv_meaning = "Inventory building faster than sales can hide cost or obsolescence."
    if not _ok(inv_chg):
        inv_meaning = "Inventory not reported (common for services firms)."
    elif min(d_t, d_p) < T["inventory_days_min"]:
        inv_chg, inv_meaning = math.nan, f"Inventory is immaterial (under {T['inventory_days_min']:.0f} days)."
    flags.append(_flag("Working capital", f"Change in inventory days ({yr})", _fmt(inv_chg, "pct"),
                       _higher_worse(inv_chg, T["inventory_days_change_pct"]), inv_meaning))

    # Classification shifting
    if shift["available"]:
        n = shift["material_years"]
        t = T["material_charge_years"]
        flags.append(_flag("Classification shifting", "Years with material one-time charges", f"{n} of {len(it)}",
                           RED if n >= t["red"] else AMBER if n >= t["amber"] else GREEN,
                           "Recurring 'one-time' charges (≥0.5% of revenue) may hide core costs."))
        n = shift["n_suspicious"]
        t = T["shift_years"]
        flags.append(_flag("Classification shifting", "Years with core margin up while charges up", str(n),
                           RED if n >= t["red"] else AMBER if n >= t["amber"] else GREEN,
                           "McVay (2006): core costs moved into special items inflate core margin."))
    else:
        for c in ["Years with material one-time charges", "Years with core margin up while charges up"]:
            flags.append(_flag("Classification shifting", c, "n/a", NA, "Unusual items not reported."))
    oi = rl.other_income_pct_pbt
    flags.append(_flag("Classification shifting", f"Non-operating income % of PBT ({yr})", _fmt(oi, "pct"),
                       _higher_worse(oi, T["other_income_pct_pbt"]),
                       "Profit that comes from other income or one-off gains (EBIT above core operating income) cannot be relied on to service debt."
                       if _ok(oi) else "Not meaningful when PBT is zero or negative, or other income missing."))

    # Distress & leverage
    za = T["altman_z"]
    flags.append(_flag("Distress & leverage", f"Altman Z ({alt['year']})", _fmt(alt["z"]),
                       _lower_worse(alt["z"], {"red": za["distress"], "amber": za["grey"]}),
                       "Market-based Z: below 1.81 distress, 1.81-2.99 grey zone."))
    zb = T["altman_z2"]
    flags.append(_flag("Distress & leverage", f"Altman Z'' ({alt['year']})", _fmt(alt["z2"]),
                       _lower_worse(alt["z2"], {"red": zb["distress"], "amber": zb["grey"]}),
                       "Book-based Z'' for non-manufacturers/emerging markets: below 1.1 distress, 1.1-2.6 grey."))
    s = pio["score"]
    pt = T["piotroski"]
    flags.append(_flag("Distress & leverage", f"Piotroski F-Score ({pio['year']})",
                       f"{s}/9" if s is not None else "n/a",
                       NA if s is None else RED if s <= pt["red"] else AMBER if s <= pt["amber"] else GREEN,
                       ("Nine tests of profitability, funding and efficiency; higher is stronger."
                        + (f" Only {pio['tested']} of 9 could be computed." if pio["tested"] < 9 else ""))
                       if s is not None else "Fewer than 6 of 9 tests could be computed."))
    dg = rl.debt_growth - rl.asset_growth
    flags.append(_flag("Distress & leverage", f"Debt growth minus asset growth ({yr})", _fmt(dg, "pp"),
                       _higher_worse(dg, T["debt_minus_asset_growth_pp"]),
                       "Borrowing faster than the asset base grows raises leverage risk."
                       if _ok(dg) else "Not computable (no prior debt or debt missing)."))

    if is_financial:
        # Interest income is core revenue for lenders, so other income % of PBT is skipped too.
        skip = ("Beneish M-Score", "Altman Z", "Receivables growth", "Change in inventory days",
                "Non-operating income % of PBT")
        for f in flags:
            if f["check"].startswith(skip):
                f["status"] = NA
                f["meaning"] = "Not meaningful for banks, NBFCs and insurers; excluded from score."
    return flags


def risk_score(flags: list[dict]) -> tuple[float | None, dict]:
    scored = [f for f in flags if f["status"] != NA]
    reds = sum(f["status"] == RED for f in scored)
    ambers = sum(f["status"] == AMBER for f in scored)
    counts = {"red": reds, "amber": ambers, "green": len(scored) - reds - ambers,
              "n/a": len(flags) - len(scored), "scored": len(scored)}
    if not scored:
        return None, counts
    return round((2 * reds + ambers) / (2 * len(scored)) * 100, 1), counts


def area_status(flags: list[dict]) -> dict:
    out = {}
    for a in AREAS:
        st = [f["status"] for f in flags if f["area"] == a]
        out[a] = max(st, key=lambda s: STATUS_RANK[s]) if st else NA
    return out


# ---------------------------------------------------------------------------
# Credit Early-Warning Score (CEWS) and lending decision
# ---------------------------------------------------------------------------
def _interp(v: float, good: float, bad: float) -> float:
    """Linear risk from 0 at `good` to 100 at `bad`, clipped. Works in either direction."""
    if not _ok(v):
        return math.nan
    return float(np.clip((v - good) / (bad - good), 0.0, 1.0) * 100) + 0.0  # + 0.0 turns -0.0 into 0.0


def _fmt_metric(v, kind: str) -> str:
    if kind == "yesno":
        return "n/a" if not _ok(v) else ("Yes" if v else "No")
    if kind == "pct0":
        return "n/a" if not _ok(v) else f"{v:.0f}%"
    return _fmt(v, kind)


def credit_metrics(it, ratios, m_df, shift, i) -> dict:
    """Value, risk (0-100) and display text for every CEWS metric in year position i."""
    i = i % len(it)
    t, rr, year = it.iloc[i], ratios.iloc[i], it.index[i]
    p = it.iloc[i - 1] if i >= 1 else None
    out: dict[str, dict] = {}

    def put(key, value, risk=None, display=None):
        spec = next(m for pl in CEWS_CONFIG["pillars"].values() for k, m in pl["metrics"].items() if k == key)
        r = _interp(value, spec["good"], spec["bad"]) if risk is None else risk
        out[key] = {"value": value, "risk": r,
                    "display": display if display is not None else _fmt_metric(value, spec["fmt"])}

    debt, interest, cash_flow = _num(t.total_debt), _num(t.interest_expense), _num(t.cfo)
    debt_free = _ok(debt) and debt <= 0
    # Debt-service capacity
    if debt_free or (_ok(interest) and interest == 0):
        put("interest_coverage", math.nan, 0.0, "No interest cost")
    else:
        put("interest_coverage", _safe(lambda: t.core_ebit / interest))
    nd, ebitda = _num(t.net_debt), _num(t.ebitda)
    if _ok(nd, ebitda) and ebitda <= 0:
        put("net_debt_ebitda", math.nan, 100.0 if nd > 0 else 0.0, "EBITDA ≤ 0" if nd > 0 else "Net cash")
    elif _ok(nd) and nd <= 0:
        put("net_debt_ebitda", _safe(lambda: nd / ebitda), 0.0, "Net cash")
    else:
        put("net_debt_ebitda", _safe(lambda: nd / ebitda))
    if debt_free:
        put("cfo_to_debt", math.nan, 0.0, "Debt-free")
    else:
        put("cfo_to_debt", _safe(lambda: cash_flow / debt))

    # Cash-flow quality (cumulative measures use all years up to i)
    hist = it.iloc[: i + 1]
    cum_pat, cum_cfo = hist["net_income"].sum(min_count=1), hist["cfo"].sum(min_count=1)
    if _ok(cum_pat, cum_cfo) and cum_pat <= 0:
        put("cum_cfo_pat", math.nan, CEWS_CONFIG["cum_pat_nonpositive_risk"], "PAT ≤ 0")
    else:
        put("cum_cfo_pat", _safe(lambda: cum_cfo / cum_pat))
    put("accrual_ratio", _num(rr.accrual_ratio))
    fcf = hist["fcf"].dropna()
    put("fcf_positive_share", float((fcf > 0).mean() * 100) if len(fcf) else math.nan)
    if p is not None and _ok(t.net_income, p.net_income, t.cfo, p.cfo):
        put("profit_up_cfo_down", float(t.net_income > p.net_income and t.cfo < p.cfo))
    else:
        put("profit_up_cfo_down", math.nan)

    # Leverage & distress
    put("altman_z2", altman(it, math.nan, i)["z2"])
    eq = _num(t.equity)
    if _ok(eq) and eq <= 0:
        put("debt_equity", math.nan, 100.0, "Negative equity")
    else:
        put("debt_equity", _num(rr.debt_equity))
    put("debt_minus_asset_growth", _num(rr.debt_growth - rr.asset_growth))
    put("current_ratio", _num(rr.current_ratio))

    # Earnings integrity
    m_val = math.nan
    if not m_df.empty and year in m_df.index and m_df.loc[year, "n_imputed"] <= THRESHOLDS["m_score_max_imputed"]:
        m_val = float(m_df.loc[year, "M"])
    put("m_score", m_val)
    put("rec_minus_rev_growth", _num(rr.receivables_growth - rr.revenue_growth))
    if shift["available"]:
        tbl = shift["table"].iloc[: i + 1]
        put("material_charge_years", float(tbl["material_charge"].sum()))
        put("shift_years", float(tbl["suspicious"].sum()))
    else:
        put("material_charge_years", math.nan)
        put("shift_years", math.nan)
    put("other_income_pct_pbt", _num(rr.other_income_pct_pbt))

    # Operating trend
    put("revenue_growth", _num(rr.revenue_growth))
    put("core_margin_change", _num(ratios["core_operating_margin"].diff().iloc[i]))
    put("piotroski", _num(piotroski(it, i)["score"]) if i >= 1 else math.nan)
    return out


def cews_at(it, ratios, m_df, shift, i) -> dict:
    """CEWS for year position i: score, pillar scores and per-metric contributions."""
    metrics = credit_metrics(it, ratios, m_df, shift, i)
    pillars, total_w, n_avail, n_all = {}, 0.0, 0, 0
    for name, spec in CEWS_CONFIG["pillars"].items():
        rows = []
        for key, m in spec["metrics"].items():
            n_all += 1
            r = metrics[key]["risk"]
            rows.append({"key": key, "metric": m["label"], "value": metrics[key]["value"],
                         "display": metrics[key]["display"], "risk": r, "good": m["good"], "bad": m["bad"]})
        avail = [x for x in rows if _ok(x["risk"])]
        n_avail += len(avail)
        score = float(np.mean([x["risk"] for x in avail])) if avail else math.nan
        pillars[name] = {"score": score, "weight": spec["weight"], "metrics": rows, "n_avail": len(avail)}
        if avail:
            total_w += spec["weight"]
    coverage = n_avail / n_all
    base = {"year": it.index[i % len(it)], "coverage": coverage, "pillars": pillars,
            "cfo": _num(it.iloc[i].cfo)}
    if total_w == 0 or coverage < CEWS_CONFIG["min_coverage"]:
        return {**base, "score": None}
    score = 0.0
    for p in pillars.values():
        p["eff_weight"] = p["weight"] / total_w if _ok(p["score"]) else 0.0
        for x in p["metrics"]:
            x["contribution"] = (p["eff_weight"] * x["risk"] / p["n_avail"]) if _ok(x["risk"]) else math.nan
        if _ok(p["score"]):
            score += p["eff_weight"] * p["score"]
    return {**base, "score": round(score, 1)}


# Lending conditions suggested when a metric's risk is 50 or more.
CONDITIONS = {
    "interest_coverage": "Minimum interest-coverage covenant (e.g. 2.5x), tested quarterly.",
    "net_debt_ebitda": "Cap net debt/EBITDA (e.g. 3.0x) with step-downs; tested half-yearly.",
    "cfo_to_debt": "Amortising repayment or cash sweep linked to operating cash flow.",
    "cum_cfo_pat": "Quarterly cash-flow statements and receivables ageing as conditions precedent.",
    "accrual_ratio": "Quarterly cash-flow statements and receivables ageing as conditions precedent.",
    "profit_up_cfo_down": "Quarterly cash-flow statements and receivables ageing as conditions precedent.",
    "fcf_positive_share": "Capex beyond the agreed plan needs lender consent.",
    "altman_z2": "Maximum debt/equity covenant; no further borrowing without consent.",
    "debt_equity": "Maximum debt/equity covenant; no further borrowing without consent.",
    "debt_minus_asset_growth": "Restrict incremental debt to funded asset growth.",
    "current_ratio": "Minimum current ratio (e.g. 1.1x); working-capital limits against a drawing-power statement.",
    "m_score": "Independent receivables and revenue-recognition review before disbursement.",
    "rec_minus_rev_growth": "Drawing power based only on receivables under 90 days.",
    "material_charge_years": "Define covenants on EBITDA before exceptional items; review the exceptional-items note.",
    "shift_years": "Define covenants on EBITDA before exceptional items; review the exceptional-items note.",
    "other_income_pct_pbt": "Test coverage covenants on core operating EBITDA, excluding other income and one-offs.",
    "revenue_growth": "Quarterly performance review with a revenue/margin trigger event.",
    "core_margin_change": "Quarterly performance review with a revenue/margin trigger event.",
    "piotroski": "Quarterly performance review with a revenue/margin trigger event.",
}


def credit_decision(latest: dict) -> dict:
    """Map the latest CEWS to a decision, apply hard triggers, list drivers and conditions."""
    bands, trg = CEWS_CONFIG["bands"], CEWS_CONFIG["triggers"]
    score = latest["score"]
    level = next(k for k, (ub, _, _) in enumerate(bands) if score < ub)
    by_key = {x["key"]: x for p in latest["pillars"].values() for x in p["metrics"]}

    def val(k):
        return by_key[k]["value"]

    triggers = []
    icr = val("interest_coverage")
    if _ok(icr) and icr < trg["icr_min"]:
        triggers.append((2, f"Interest coverage {icr:.2f}x is below {trg['icr_min']}x."))
    if _ok(latest["cfo"]) and latest["cfo"] < 0 and by_key["fcf_positive_share"]["risk"] == 100:
        triggers.append((2, "Operating cash flow is negative and free cash flow has never been positive."))
    z2 = val("altman_z2")
    if _ok(z2) and z2 < trg["z2_distress"] and _ok(icr) and icr < trg["icr_distress"]:
        triggers.append((3, f"Altman Z'' {z2:.2f} is in distress and interest coverage is only {icr:.2f}x."))
    m, ccp = val("m_score"), val("cum_cfo_pat")
    if _ok(m) and m > trg["m_red"] and _ok(ccp) and ccp < trg["cum_cfo_pat_min"]:
        triggers.append((2, f"M-Score {m:.2f} signals manipulation risk and cumulative CFO/PAT is {ccp:.2f}x."))
    final = max([level] + [lv for lv, _ in triggers])

    drivers = sorted([x for x in by_key.values() if _ok(x.get("contribution", math.nan)) and x["risk"] >= 50],
                     key=lambda x: -x["contribution"])[:3]
    strengths = sorted([x for x in by_key.values() if _ok(x["risk"]) and x["risk"] == 0],
                       key=lambda x: x["key"])[:3]
    conditions = []
    for x in sorted([x for x in by_key.values() if _ok(x["risk"]) and x["risk"] >= 50], key=lambda x: -x["risk"]):
        c = CONDITIONS[x["key"]]
        if c not in conditions:
            conditions.append(c)
    _, decision, action = bands[final]
    return {
        "level": final, "score_level": level, "decision": decision, "action": action,
        "triggers": [msg for _, msg in triggers],
        "drivers": [{"metric": x["metric"], "display": x["display"], "risk": round(x["risk"]),
                     "contribution": round(x["contribution"], 1)} for x in drivers],
        "strengths": [{"metric": x["metric"], "display": x["display"]} for x in strengths],
        "conditions": conditions[:5],
    }


def credit_assessment(it, ratios, m_df, shift, is_financial) -> dict:
    if is_financial:
        return {"applicable": False,
                "reason": "CEWS is built for operating companies. Banks, NBFCs and insurers need a "
                          "CAMELS-style review (capital, asset quality, liquidity) instead."}
    history = [cews_at(it, ratios, m_df, shift, i) for i in range(1, len(it))]
    latest = history[-1]
    if latest["score"] is None:
        return {"applicable": False, "reason": f"Too little data: only {latest['coverage']:.0%} of CEWS inputs available."}
    scored = [h for h in history if h["score"] is not None]
    hist_df = pd.DataFrame([{"year": h["year"], "CEWS": h["score"],
                             **{n: p["score"] for n, p in h["pillars"].items()}} for h in scored]).set_index("year")
    change = scored[-1]["score"] - scored[0]["score"] if len(scored) > 1 else 0.0
    tp = CEWS_CONFIG["trend_points"]
    trend = "Deteriorating" if change >= tp else "Improving" if change <= -tp else "Stable"
    return {"applicable": True, "latest": latest, "history": hist_df, "trend": trend,
            "trend_change": round(change, 1), "decision": credit_decision(latest)}


# ---------------------------------------------------------------------------
# Stress test: shock the latest year and re-run CEWS and the decision
# ---------------------------------------------------------------------------
STRESS_CONFIG: dict[str, Any] = {
    "tax_rate": 0.25,                      # flat rate on the change in pre-tax profit (Indian corporate rate)
    "sweeps": {                            # shock values tried when searching for a breaking point
        "revenue_pct": [-x for x in range(0, 62, 2)],
        "margin_pp": [-x * 0.5 for x in range(0, 41)],
        "rate_pp": [x * 0.25 for x in range(0, 41)],
        "debtor_days": list(range(0, 185, 5)),
    },
}
SHOCK_LABELS = {
    "revenue_pct": "Revenue change (%)",
    "margin_pp": "Core operating margin change (pp)",
    "rate_pp": "Interest rate rise on all debt (pp)",
    "debtor_days": "Extra debtor days",
}


def apply_shocks(it: pd.DataFrame, revenue_pct: float = 0.0, margin_pp: float = 0.0,
                 rate_pp: float = 0.0, debtor_days: float = 0.0) -> pd.DataFrame:
    """Copy of the line items with the latest year shocked.

    Revenue moves by revenue_pct with costs scaling so the core margin holds, then the core
    margin moves by margin_pp. Interest rises by rate_pp on total debt. Extra debtor days tie
    up cash in receivables. The change in pre-tax profit flows to PAT and CFO after tax.
    Prior years and the rest of the balance sheet are unchanged.
    """
    s = it.copy()
    y = s.index[-1]
    t = s.loc[y]
    tax = STRESS_CONFIG["tax_rate"]
    rev = _num(t.revenue)
    if not _ok(rev) or rev <= 0:
        return s
    rev2 = rev * (1 + revenue_pct / 100)
    core = _num(t.core_ebit)
    margin = core / rev if _ok(core) else 0.0
    core2 = rev2 * (margin + margin_pp / 100)
    d_op = core2 - (core if _ok(core) else 0.0)
    debt = _num(t.total_debt)
    d_int = (debt if _ok(debt) and debt > 0 else 0.0) * rate_pp / 100
    d_rec = rev2 / 365 * debtor_days
    d_after_tax = (d_op - d_int) * (1 - tax)

    def bump(col, delta):
        if _ok(_num(s.loc[y, col])):
            s.loc[y, col] = s.loc[y, col] + delta

    s.loc[y, "revenue"] = rev2
    for col in ("cogs", "sga"):
        if _ok(_num(t[col])):
            s.loc[y, col] = t[col] * (1 + revenue_pct / 100)
    if _ok(_num(s.loc[y, "cogs"])):
        s.loc[y, "gross_profit"] = rev2 - s.loc[y, "cogs"]
    if _ok(_num(t.operating_income)):
        s.loc[y, "operating_income"] = core2
    s.loc[y, "core_ebit"] = core2
    bump("ebit", d_op)
    s.loc[y, "interest_expense"] = (_num(t.interest_expense) if _ok(_num(t.interest_expense)) else 0.0) + d_int
    bump("pretax_income", d_op - d_int)
    bump("net_income", d_after_tax)
    if _ok(_num(t.receivables)):
        s.loc[y, "receivables"] = t.receivables * (1 + revenue_pct / 100) + d_rec
    bump("cfo", d_after_tax - d_rec)
    if _ok(_num(s.loc[y, "cfo"])) and _ok(_num(t.capex)):
        s.loc[y, "fcf"] = s.loc[y, "cfo"] + t.capex
    if _ok(_num(t.depreciation)):
        s.loc[y, "ebitda"] = core2 + t.depreciation
    return s


def _stressed_latest(it: pd.DataFrame) -> dict:
    ratios = compute_ratios(it)
    m_df = beneish(it)
    shift = classification_shifting(it, ratios)
    latest = cews_at(it, ratios, m_df, shift, len(it) - 1)
    return {"latest": latest, "ratios": ratios,
            "decision": credit_decision(latest) if latest["score"] is not None else None}


def _snapshot(it: pd.DataFrame, latest: dict, decision: dict | None, fx: float) -> dict:
    t = it.iloc[-1]
    metrics = {x["key"]: x for p in latest["pillars"].values() for x in p["metrics"]}
    crore = lambda v: _num(v) * fx / 1e7 if _ok(_num(v)) else math.nan  # noqa: E731
    return {
        "cews": latest["score"],
        "decision": decision["decision"] if decision else "n/a",
        "level": decision["level"] if decision else None,
        "triggers": decision["triggers"] if decision else [],
        "pillars": {n: p["score"] for n, p in latest["pillars"].items()},
        "metrics": {k: metrics[k]["display"] for k in ("interest_coverage", "net_debt_ebitda", "cfo_to_debt",
                                                        "accrual_ratio", "revenue_growth")},
        "revenue_cr": crore(t.revenue), "core_ebit_cr": crore(t.core_ebit), "pat_cr": crore(t.net_income),
        "cfo_cr": crore(t.cfo), "interest_cr": crore(t.interest_expense),
    }


def stress_test(report: dict, **shocks) -> dict:
    """Base vs stressed CEWS, decision and key metrics for the latest year."""
    cr = report["credit"]
    if not cr["applicable"]:
        return {"applicable": False, "reason": cr["reason"]}
    shocks = {k: float(shocks.get(k, 0.0)) for k in SHOCK_LABELS}
    it = report["items"]
    fx = report.get("fx_latest", 1.0)
    stressed = _stressed_latest(apply_shocks(it, **shocks))
    if stressed["latest"]["score"] is None:
        return {"applicable": False, "reason": "Too little data to score the stressed case."}
    return {
        "applicable": True, "year": it.index[-1], "shocks": shocks,
        "base": _snapshot(it, cr["latest"], cr["decision"], fx),
        "stressed": _snapshot(apply_shocks(it, **shocks), stressed["latest"], stressed["decision"], fx),
    }


def stress_sweep(report: dict, shock: str, **others) -> dict:
    """CEWS and decision level across a range of one shock (others held), and the breaking point:
    the first value at which the decision is stricter than the unshocked base case."""
    cr = report["credit"]
    if not cr["applicable"]:
        return {"applicable": False}
    base_level = cr["decision"]["level"]
    others = {k: float(v) for k, v in others.items() if k != shock}
    rows, breaking = [], None
    for v in STRESS_CONFIG["sweeps"][shock]:
        res = _stressed_latest(apply_shocks(report["items"], **{**others, shock: v}))
        if res["latest"]["score"] is None:
            continue
        lvl = res["decision"]["level"]
        rows.append({"value": v, "cews": res["latest"]["score"], "level": lvl,
                     "decision": res["decision"]["decision"]})
        if breaking is None and lvl > base_level:
            breaking = rows[-1]
    return {"applicable": True, "shock": shock, "label": SHOCK_LABELS[shock], "rows": rows,
            "base_level": base_level, "breaking_point": breaking,
            "held": {k: v for k, v in others.items() if v}}


# ---------------------------------------------------------------------------
# Quarterly
# ---------------------------------------------------------------------------
def quarterly_table(q: pd.DataFrame) -> tuple[pd.DataFrame, list[str]]:
    if q is None or q.empty:
        return pd.DataFrame(), ["No quarterly data available."]
    q = q[sorted(q.columns)]
    rows = {}
    for item in ["revenue", "cogs", "operating_income", "unusual_items", "net_income"]:
        rows[item], _ = _coalesce(q, LINE_ITEMS[item])
    df = pd.DataFrame(rows)
    df = df[df["revenue"].notna()]
    notes = []
    if df.empty:
        return df, ["Quarterly revenue not reported."]
    gaps = pd.Series(df.index).diff().dt.days.dropna()
    if (gaps > 100).any():
        notes.append("Some quarters are missing from Yahoo's quarterly feed.")
    if (df["cogs"] > df["revenue"]).any():
        notes.append("Cost of revenue exceeds revenue in some quarters; Yahoo quarterly data may be unreliable.")
    df["operating_margin"] = _div(df["operating_income"], df["revenue"]) * 100
    df.index = [quarter_label(d) for d in df.index]
    return df, notes


# ---------------------------------------------------------------------------
# Full analysis
# ---------------------------------------------------------------------------
def analyse(raw: dict) -> dict:
    """Run every test on fetched (or mock) data and return the report dict."""
    info = raw.get("info") or {}
    fx = raw.get("fx")
    it, sources, notes = extract_items(raw.get("income"), raw.get("balance"), raw.get("cashflow"))
    ratios = compute_ratios(it)
    m_df = beneish(it)

    rep_ccy = fx["currency"] if fx else "INR"
    mcap_inr = _num(info.get("marketCap"))
    mcap_rep = mcap_inr / fx["latest"] if fx and _ok(mcap_inr) else mcap_inr
    alt = altman(it, mcap_rep)
    pio = piotroski(it)
    shift = classification_shifting(it, ratios)

    sector = info.get("sector") or "Unknown"
    is_financial = sector in FINANCIAL_SECTORS
    flags = build_flags(it, ratios, m_df, alt, pio, shift, is_financial)
    score, counts = risk_score(flags)
    q_df, q_notes = quarterly_table(raw.get("quarterly"))

    missing = [ITEM_LABELS.get(k, k) for k, v in sources.items() if v is None]
    if fx:
        notes.append(f"Statements are reported in {rep_ccy}. Ratios use reported figures; ₹ crore amounts "
                     f"are converted at each year-end {rep_ccy}/INR rate, and market cap at the latest rate "
                     f"({fx['latest']:.2f}).")
    if info.get("_currency_assumed"):
        notes.append("Yahoo did not state the reporting currency; INR was assumed. Check the annual report "
                     "if amounts look off by a large factor.")
    notes.append(f"Accrual ratio for {it.index[0]} uses closing total assets (no prior year for the average).")
    notes += alt["notes"]
    if is_financial:
        notes.insert(0, "Financial-sector company: Beneish M-Score, Altman Z and debtor/inventory-day tests are "
                        "not meaningful for banks, NBFCs and insurers and are excluded from the risk score.")

    return {
        "ticker": raw.get("ticker", ""),
        "name": info.get("longName") or info.get("shortName") or raw.get("ticker", ""),
        "sector": sector,
        "industry": info.get("industry") or "Unknown",
        "currency": rep_ccy,
        "fx_latest": fx["latest"] if fx else 1.0,
        "market_cap_inr": mcap_inr,
        "market_cap_crore": mcap_inr / 1e7 if _ok(mcap_inr) else math.nan,
        "years": list(it.index),
        "items": it,
        "items_crore": items_in_crore(it, fx),
        "sources": sources,
        "missing_items": missing,
        "ratios": ratios,
        "beneish": m_df,
        "altman": alt,
        "piotroski": pio,
        "shifting": shift,
        "flags": flags,
        "risk_score": score,
        "counts": counts,
        "areas": area_status(flags),
        "is_financial": is_financial,
        "quarterly": q_df,
        "quarterly_notes": q_notes,
        "notes": notes,
        "credit": credit_assessment(it, ratios, m_df, shift, is_financial),
    }


def analyse_ticker(ticker: str, exchange: str = "NSE") -> dict:
    return analyse(fetch_raw(normalize_ticker(ticker, exchange)))


def peer_row(report: dict) -> dict:
    r = report["ratios"].iloc[-1]
    m = report["beneish"]["M"].iloc[-1] if not report["beneish"].empty else math.nan
    cr = report["credit"]
    return {
        "Company": report["name"], "Ticker": report["ticker"],
        "CEWS": cr["latest"]["score"] if cr["applicable"] else None,
        "Decision": cr["decision"]["decision"] if cr["applicable"] else "n/a (financial)",
        "Trend": cr["trend"] if cr["applicable"] else "n/a",
        "Interest cover": r.interest_coverage, "Net debt/EBITDA": r.net_debt_ebitda,
        "Flag score": report["risk_score"], "M-Score": m,
        "Accrual %": r.accrual_ratio, "CFO/PAT": r.cfo_pat, "Debtor days": r.debtor_days,
        "Piotroski": report["piotroski"]["score"], "Red flags": report["counts"]["red"],
    }
