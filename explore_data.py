"""Step 1: explore what yfinance returns for Indian listed companies.

Prints the row labels of each statement, how many periods each label is
populated for, and a coverage matrix for the candidate labels we care about.
Run:  python explore_data.py [TICKER ...]
"""
import sys

import pandas as pd
import yfinance as yf

TICKERS = sys.argv[1:] or ["INFY.NS", "TITAN.NS", "ASIANPAINT.NS", "TATASTEEL.NS", "MARUTI.NS"]
STATEMENTS = ["income_stmt", "balance_sheet", "cashflow", "quarterly_income_stmt"]

# Candidate labels per item (first match wins in the engine). Used here to
# check coverage across companies.
CANDIDATES = {
    "revenue": ["Total Revenue", "Operating Revenue"],
    "cogs": ["Cost Of Revenue", "Reconciled Cost Of Revenue"],
    "gross_profit": ["Gross Profit"],
    "sga": ["Selling General And Administration", "General And Administrative Expense",
            "Selling And Marketing Expense", "Salaries And Wages", "Other Gand A"],
    "operating_income": ["Operating Income", "Total Operating Income As Reported"],
    "ebit": ["EBIT"],
    "pretax_income": ["Pretax Income"],
    "net_income": ["Net Income", "Net Income Common Stockholders",
                   "Net Income From Continuing Operation Net Minority Interest"],
    "unusual_items": ["Total Unusual Items", "Total Unusual Items Excluding Goodwill",
                      "Special Income Charges", "Other Special Charges"],
    "other_income": ["Other Non Operating Income Expenses", "Other Income Expense",
                     "Net Non Operating Interest Income Expense", "Interest Income"],
    "interest_expense": ["Interest Expense", "Interest Expense Non Operating"],
    "depreciation": ["Reconciled Depreciation", "Depreciation And Amortization In Income Statement",
                     "Depreciation And Amortization", "Depreciation Amortization Depletion"],
    "total_assets": ["Total Assets"],
    "current_assets": ["Current Assets"],
    "current_liabilities": ["Current Liabilities"],
    "receivables": ["Accounts Receivable", "Receivables", "Gross Accounts Receivable"],
    "inventory": ["Inventory"],
    "net_ppe": ["Net PPE"],
    "st_investments": ["Other Short Term Investments", "Short Term Investments",
                       "Cash Cash Equivalents And Short Term Investments"],
    "cash": ["Cash And Cash Equivalents", "Cash Financial"],
    "long_term_debt": ["Long Term Debt", "Long Term Debt And Capital Lease Obligation"],
    "total_debt": ["Total Debt"],
    "equity": ["Stockholders Equity", "Common Stock Equity",
               "Total Equity Gross Minority Interest"],
    "retained_earnings": ["Retained Earnings"],
    "total_liabilities": ["Total Liabilities Net Minority Interest"],
    "shares": ["Ordinary Shares Number", "Share Issued"],
    "cfo": ["Operating Cash Flow", "Cash Flow From Continuing Operating Activities"],
    "capex": ["Capital Expenditure", "Purchase Of PPE"],
}


def coverage(df: pd.DataFrame, label: str) -> str:
    if df is None or df.empty or label not in df.index:
        return "--"
    row = df.loc[label]
    return f"{int(row.notna().sum())}/{len(row)}"


def main() -> None:
    data = {}
    for t in TICKERS:
        tk = yf.Ticker(t)
        data[t] = {s: getattr(tk, s) for s in STATEMENTS}
        info = tk.info or {}
        print("=" * 100)
        print(t, "|", info.get("longName"), "|", info.get("sector"), "/", info.get("industry"),
              "| mcap:", info.get("marketCap"))
        for s in STATEMENTS:
            df = data[t][s]
            if df is None or df.empty:
                print(f"  {s}: EMPTY")
                continue
            cols = [c.strftime("%Y-%m-%d") for c in df.columns]
            print(f"\n  {s}: {df.shape[0]} rows, periods {cols}")
            for lbl in df.index:
                print(f"    {lbl:<60} {coverage(df, lbl)}")

    # Coverage matrix of candidate labels
    print("\n" + "=" * 100)
    print("CANDIDATE LABEL COVERAGE (non-NaN periods / total periods) in annual statements")
    short = [t.split(".")[0][:10] for t in TICKERS]
    print(f"{'item':<20}{'label':<58}" + "".join(f"{s:>12}" for s in short))
    for item, labels in CANDIDATES.items():
        for lbl in labels:
            cells = []
            for t in TICKERS:
                found = "--"
                for s in ["income_stmt", "balance_sheet", "cashflow"]:
                    c = coverage(data[t][s], lbl)
                    if c != "--":
                        found = c
                        break
                cells.append(found)
            print(f"{item:<20}{lbl:<58}" + "".join(f"{c:>12}" for c in cells))


if __name__ == "__main__":
    main()
