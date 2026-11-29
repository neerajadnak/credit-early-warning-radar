"""Run the engine against real tickers and report mapping gaps.

For each company: years found, line items missing, items filled from a
fallback label, imputed Beneish indices, n/a flags and the risk score.
Run:  python live_check.py [TICKER ...]
"""
import sys

import forensics as F

DEFAULT = ["INFY.NS", "TITAN.NS", "ASIANPAINT.NS", "TATASTEEL.NS", "MARUTI.NS",
           "TCS.BO", "RELIANCE.BO", "500209.BO"]


def main(tickers: list[str]) -> None:
    for t in tickers:
        print("=" * 90)
        try:
            r = F.analyse(F.fetch_raw(F.normalize_ticker(t)))
        except F.DataError as e:
            print(f"{t}: DataError -> {e}")
            continue
        fallbacks = {k: v for k, v in r["sources"].items()
                     if v and k in F.LINE_ITEMS and F.LINE_ITEMS[k] and v != F.LINE_ITEMS[k][0]}
        imputed = r["beneish"]["imputed"].iloc[-1] if not r["beneish"].empty else "n/a"
        na = [f["check"] for f in r["flags"] if f["status"] == F.NA]
        print(f"{r['ticker']} | {r['name']} | {r['sector']} | reports in {r['currency']}")
        print(f"  years:            {', '.join(r['years'])}")
        print(f"  missing items:    {', '.join(r['missing_items']) or 'none'}")
        print(f"  fallback labels:  {fallbacks or 'none'}")
        print(f"  Beneish imputed:  {imputed or 'none'} (latest year)")
        print(f"  n/a flags:        {', '.join(na) or 'none'}")
        print(f"  risk score:       {r['risk_score']}  {r['counts']}")


if __name__ == "__main__":
    main(sys.argv[1:] or DEFAULT)
