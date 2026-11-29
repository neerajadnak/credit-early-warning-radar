"""Step 8: does the Credit Early-Warning Score separate stressed borrowers from clean ones?

Runs the engine on a labelled sample of listed Indian companies and compares
CEWS with the single textbook models (Altman Z'', Beneish M, Piotroski, the
flag score) on hits, false alarms and AUC. With --ai it also runs the AI
credit review on every company and reports the fact-check statistics.

Run:  python validation.py          (engine only)
      python validation.py --ai     (plus AI reviews; needs GEMINI_API_KEY in .streamlit/secrets.toml)

Writes validation/results.csv and validation/summary.md.

The labels are screening-study labels based on widely reported events. Confirm
each against the company's credit-rating history (CRISIL, ICRA, CARE, India
Ratings) before quoting them in the report.
"""
from __future__ import annotations

import argparse
import math
import os
import time

import pandas as pd

import forensics as F

OUT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "validation")

# group: "stressed" = reported credit stress during roughly FY2023-FY2026;
#        "clean"    = large, highly rated non-financial companies.
SAMPLE = [
    ("IDEA", "stressed", "Negative net worth, heavy losses and large government dues (AGR, spectrum)."),
    ("SPICEJET", "stressed", "Negative net worth; unpaid lessor and vendor dues; insolvency petitions filed."),
    ("JPASSOCIAT", "stressed", "Admitted to corporate insolvency (IBC) after loan defaults."),
    ("RPOWER", "stressed", "History of loan defaults and debt restructuring."),
    ("RELINFRA", "stressed", "History of loan defaults; ratings in default category."),
    ("HCC", "stressed", "Long-running debt restructuring and accumulated losses."),
    ("GTLINFRA", "stressed", "Debt restructuring and large accumulated losses."),
    ("COFFEEDAY", "stressed", "Loan defaults and insolvency proceedings."),
    ("JPPOWER", "stressed", "Debt restructuring of a Jaypee group company."),
    ("DISHTV", "stressed", "Sustained losses, impairments and shrinking business."),
    ("INFY", "clean", "AAA-rated IT services, net cash."),
    ("TCS", "clean", "AAA-rated IT services, net cash."),
    ("HCLTECH", "clean", "Highly rated IT services, net cash."),
    ("HINDUNILVR", "clean", "AAA-rated FMCG."),
    ("NESTLEIND", "clean", "AAA-rated FMCG."),
    ("ITC", "clean", "AAA-rated, net cash."),
    ("ASIANPAINT", "clean", "AAA-rated consumer company."),
    ("PIDILITIND", "clean", "AAA-rated specialty chemicals."),
    ("MARUTI", "clean", "AAA-rated, net cash automaker."),
    ("BAJAJ-AUTO", "clean", "AAA-rated, net cash automaker."),
    ("ULTRACEMCO", "clean", "AAA-rated cement leader."),
    ("TITAN", "clean", "AAA-rated consumer company."),
]

DECISION_FLAG_LEVEL = 2   # "flagged" = Enhanced due diligence or Decline


def auc(scores_pos: list[float], scores_neg: list[float]) -> float:
    """Probability a random stressed firm scores riskier than a random clean one (Mann-Whitney)."""
    pairs = [(p, n) for p in scores_pos for n in scores_neg if F._ok(p) and F._ok(n)]
    if not pairs:
        return math.nan
    return sum(1.0 if p > n else 0.5 if p == n else 0.0 for p, n in pairs) / len(pairs)


def row_for(ticker: str, group: str, basis: str, ai_key: str | None, ai_model: str) -> dict:
    row = {"ticker": ticker, "group": group, "basis": basis}
    try:
        r = F.analyse_ticker(ticker)
    except F.DataError as e:
        row["status"] = f"no data: {e}"
        return row
    except Exception as e:  # network hiccup etc.
        row["status"] = f"error: {e}"
        return row
    cr = r["credit"]
    row.update({"status": "ok", "name": r["name"], "sector": r["sector"], "years": f"{r['years'][0]}-{r['years'][-1]}"})
    if cr["applicable"]:
        d, h = cr["decision"], cr["history"]["CEWS"]
        row.update({
            "cews": cr["latest"]["score"], "cews_first": float(h.iloc[0]), "trend": cr["trend"],
            "decision": d["decision"], "level": d["level"], "score_level": d["score_level"],
            "triggers": len(d["triggers"]),
            "top_driver": d["drivers"][0]["metric"] if d["drivers"] else "",
        })
    alt, pio = r["altman"], r["piotroski"]
    m = r["beneish"]["M"].iloc[-1] if not r["beneish"].empty else math.nan
    row.update({
        "altman_z2": alt["z2"], "z2_distress": F._ok(alt["z2"]) and alt["z2"] < F.THRESHOLDS["altman_z2"]["distress"],
        "m_score": m, "m_red": F._ok(m) and m > F.THRESHOLDS["m_score"]["red"],
        "piotroski": pio["score"], "flag_score": r["risk_score"], "red_flags": r["counts"]["red"],
        "interest_cover": F._num(r["ratios"]["interest_coverage"].iloc[-1]),
    })
    if ai_key:
        import ai_analyst as A
        out = A.ai_review(r, [], ai_key, ai_model, "Gemini")
        v = out["verification"]
        row.update({"ai_source": out["source"], "ai_fact_check": v["score"], "ai_clean": v["clean"],
                    "ai_numbers": v["numbers_total"], "ai_unverified": len(v["numbers_unverified"]),
                    "ai_miscited": len(v["numbers_miscited"]), "ai_invalid_refs": len(v["refs_invalid"]),
                    "ai_agrees": out["review"]["decision_challenge"]["agrees"],
                    "ai_challenge": out["review"]["decision_challenge"]["comment"]})
        time.sleep(4)  # stay well inside free-tier rate limits
    return row


def summarise(df: pd.DataFrame) -> str:
    ok = df[(df["status"] == "ok") & df["cews"].notna()]
    st, cl = ok[ok["group"] == "stressed"], ok[ok["group"] == "clean"]

    def rate(sub, col, cond):
        hits = int(cond(sub[col]).sum()) if len(sub) else 0
        return hits, len(sub)

    rules = {
        "CEWS decision: Enhanced due diligence or Decline": ("level", lambda s: s >= DECISION_FLAG_LEVEL),
        "CEWS decision: anything stricter than Approve": ("level", lambda s: s >= 1),
        "Altman Z'' in distress zone (< 1.1)": ("z2_distress", lambda s: s.astype(bool)),
        "Beneish M-Score above -1.78": ("m_red", lambda s: s.astype(bool)),
        "Piotroski F-Score 3 or below": ("piotroski", lambda s: s.fillna(99) <= 3),
        "Flag score 25 or above": ("flag_score", lambda s: s.fillna(0) >= 25),
    }
    lines = ["| Rule | Stressed flagged (hit rate) | Clean flagged (false-alarm rate) |", "|---|---|---|"]
    for name, (col, cond) in rules.items():
        h, n = rate(st, col, cond)
        f, m = rate(cl, col, cond)
        lines.append(f"| {name} | {h}/{n} ({h / n:.0%}) | {f}/{m} ({f / m:.0%}) |" if n and m else f"| {name} | n/a | n/a |")

    aucs = {
        "CEWS (higher = riskier)": auc(list(st["cews"]), list(cl["cews"])),
        "Altman Z'' (lower = riskier)": auc(list(-st["altman_z2"]), list(-cl["altman_z2"])),
        "Beneish M-Score (higher = riskier)": auc(list(st["m_score"]), list(cl["m_score"])),
        "Piotroski F-Score (lower = riskier)": auc([-x for x in st["piotroski"].fillna(math.nan)],
                                                   [-x for x in cl["piotroski"].fillna(math.nan)]),
        "Flag score (higher = riskier)": auc(list(st["flag_score"]), list(cl["flag_score"])),
    }
    auc_lines = ["| Measure | AUC |", "|---|---|"] + [f"| {k} | {v:.2f} |" for k, v in aucs.items()]

    table = ok.sort_values(["group", "cews"], ascending=[False, False])[
        ["group", "ticker", "cews", "cews_first", "trend", "decision", "triggers", "top_driver",
         "altman_z2", "m_score", "piotroski", "flag_score"]]
    fmt = table.copy()
    for c in ("cews", "cews_first", "altman_z2", "m_score", "flag_score"):
        fmt[c] = fmt[c].map(lambda v: f"{v:.1f}" if F._ok(F._num(v)) else "n/a")
    fmt["piotroski"] = fmt["piotroski"].map(lambda v: "n/a" if pd.isna(v) else f"{int(v)}")
    company_lines = ["| " + " | ".join(fmt.columns) + " |", "|" + "---|" * len(fmt.columns)]
    company_lines += ["| " + " | ".join(str(x) for x in r) + " |" for r in fmt.itertuples(index=False)]

    missing = df[df["status"] != "ok"]
    parts = [
        "# Validation: Credit Early-Warning Score",
        f"Sample: {len(st)} stressed and {len(cl)} clean companies with data "
        f"({len(missing)} skipped). Latest scored year per company.",
        "## Hits and false alarms", "\n".join(lines),
        "## Ranking power (AUC: 0.5 = coin toss, 1.0 = perfect separation)", "\n".join(auc_lines),
        "## Company results", "\n".join(company_lines),
    ]
    if len(missing):
        parts += ["## Skipped", "\n".join(f"- {r.ticker}: {r.status}" for r in missing.itertuples())]
    if "ai_fact_check" in df:
        ai = df[df["ai_source"].astype(str).str.startswith("AI")]
        if len(ai):
            parts += ["## AI review reliability", "\n".join([
                f"- AI reviews completed: {len(ai)} of {int(df['ai_source'].notna().sum())}",
                f"- Average fact-check score: {ai['ai_fact_check'].mean():.1f}%",
                f"- Reviews passing every check: {int(ai['ai_clean'].sum())} of {len(ai)}",
                f"- Numbers quoted: {int(ai['ai_numbers'].sum())}; not found in data: {int(ai['ai_unverified'].sum())}; "
                f"cited against the wrong fact: {int(ai['ai_miscited'].sum())}; invalid fact IDs: {int(ai['ai_invalid_refs'].sum())}",
                f"- AI challenged the rule-based decision in {int((~ai['ai_agrees'].astype(bool)).sum())} case(s):",
                *[f"  - {r.ticker}: {r.ai_challenge}" for r in ai.itertuples() if not r.ai_agrees],
            ])]
    parts.append("\nLabels are based on widely reported events; confirm each with rating-agency history. "
                 "Screening signals, not proof of fraud.")
    return "\n\n".join(parts) + "\n"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--ai", action="store_true", help="also run the Gemini AI review per company")
    ap.add_argument("--model", default="gemini-3.5-flash-lite")
    args = ap.parse_args()
    key = None
    if args.ai:
        import toml
        import ai_analyst as A
        try:
            key = toml.load(os.path.join(".streamlit", "secrets.toml")).get("GEMINI_API_KEY")
        except OSError:
            key = None
        key = A.resolve_api_key(None, key, "Gemini")
        if not key:
            raise SystemExit("--ai needs GEMINI_API_KEY in .streamlit/secrets.toml or the environment")

    rows = []
    for t, g, basis in SAMPLE:
        print(f"{t:<12} ...", end=" ", flush=True)
        row = row_for(t, g, basis, key, args.model)
        rows.append(row)
        print(row["status"] if row["status"] != "ok" else
              f"CEWS {row.get('cews', 'n/a')} -> {row.get('decision', 'n/a')}"
              + (f" | AI fact check {row.get('ai_fact_check')}%" if key else ""))
    df = pd.DataFrame(rows)
    os.makedirs(OUT_DIR, exist_ok=True)
    df.to_csv(os.path.join(OUT_DIR, "results.csv"), index=False)
    summary = summarise(df)
    with open(os.path.join(OUT_DIR, "summary.md"), "w", encoding="utf-8") as fh:
        fh.write(summary)
    print("\n" + summary)


if __name__ == "__main__":
    main()
