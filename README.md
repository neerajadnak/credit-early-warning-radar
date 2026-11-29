# Credit early-warning radar

An AI-assisted decision-support tool for **credit analysts at banks and NBFCs** assessing a listed
Indian corporate borrower (NSE/BSE).

| | |
|---|---|
| **Who uses it** | A credit analyst preparing a lending proposal or annual review |
| **Their problem** | Reported profits can look healthy while cash, leverage or accounting quality are deteriorating; the warning signs are spread across many ratios and models |
| **The decision it supports** | Approve · Approve with covenants · Enhanced due diligence · Decline / refer to committee, plus the covenants to ask for and what to verify before sanction |

The analyst types a company name (e.g. "Tata Steel") or an NSE/BSE ticker; names are matched with
Yahoo Finance search, and if several companies match, the analyst can switch between them. The app fetches about four years of statements from Yahoo Finance, runs the
forensic and credit tests, computes the **Credit Early-Warning Score (CEWS)**, our own composite metric,
and maps it to a lending recommendation. An AI layer then links the signals, compares the company with
its peers and drafts due-diligence questions, and every number it uses is fact-checked against the
computed data.

**All numbers are computed in Python. The AI only interprets them, and the app checks that it did.**

---

## Quick start (local)

```bash
python -m venv .venv
.venv\Scripts\activate            # Windows  (macOS/Linux: source .venv/bin/activate)
pip install -r requirements.txt
streamlit run app.py
```

Python 3.10 or later. The app opens at http://localhost:8501.

### AI key (optional)

Without a key the app shows a rule-based review, so everything still works. For the AI review, create
`.streamlit/secrets.toml` (it is git-ignored, so never commit it):

```toml
GEMINI_API_KEY = "your key"        # free tier: aistudio.google.com/api-keys
# ANTHROPIC_API_KEY = "sk-ant-..." # optional, if you choose Claude in the sidebar
```

You can also paste a key into the sidebar (it is used for that session only and never logged).
The default model is `gemini-3.5-flash-lite`; change it in the sidebar.

### Tests

```bash
python -m pytest
```

136 tests: a hand-calculated mock company (every expected value is worked out in the test comments),
missing-data cases, CEWS and the decision rules, the AI evidence pack and fact-checker (with mocked
Claude and Gemini clients), the Excel workbook, the stress test (hand-checked shocks) and the credit memo.

---

## Deploy free on Streamlit Community Cloud

1. Push the project to a GitHub repository. `.gitignore` already excludes `.venv/`, `.streamlit/secrets.toml` and caches.
2. Go to **share.streamlit.io**, sign in with GitHub, and click **Create app**.
3. Choose the repository and branch, set **Main file path** to `app.py`, and pick Python 3.11 under Advanced settings.
4. In **Advanced settings → Secrets**, paste the same lines as your local `secrets.toml`:
   ```toml
   GEMINI_API_KEY = "your key"
   ```
5. Deploy. The public URL works for anyone; your key stays in Streamlit's secret store.

On Streamlit Cloud the file system is temporary, so `logs/ai_calls.jsonl` is not kept between restarts
(the app handles this silently).

---

## Project structure

| File | What it does |
|---|---|
| `app.py` | Streamlit dashboard (UI only) |
| `forensics.py` | Data fetch, line-item mapping, ratios, Beneish, Altman, Piotroski, McVay tests, flags, CEWS and the lending decision. Every threshold is in `THRESHOLDS` and `CEWS_CONFIG` at the top |
| `ai_analyst.py` | Evidence pack, AI review (Gemini or Claude, structured JSON), fact-checker, rule-based fallback, call log |
| `workbook.py` | Data and calculation workbook: ratios and the full CEWS as live Excel formulas |
| `render.py` | Network-proof display: charts drawn server-side as small PNGs (matplotlib) and tables as plain HTML, so the app works on networks that cut off Streamlit's large chart and data-grid scripts |
| `memo.py` | Credit committee memo (Word): recommendation, snapshot, CEWS drivers, red flags, stress scenario, conditions, AI review, due-diligence questions |
| `validation.py` | Validation study: stressed vs clean companies, hit rates and AUC |
| `explore_data.py` | Step 1 data exploration (which Yahoo labels exist per company) |
| `live_check.py` | Mapping-gap report on real tickers |
| `tests/` | pytest suite |
| `deliverables/credit_radar_workbook.xlsx` | Workbook for the validation sample (recalculated in Excel) |
| `validation/summary.md`, `results.csv` | Validation results (`*_run1.*` = first run, before the AI-citation fixes) |
| `logs/ai_calls.jsonl` | Every AI call: prompt, response, token counts, fact-check result (never the key) |
| `export_prompt_log.py` | Writes `deliverables/ai_prompts.md` (prompts, schema, worked example, fact-check table) and `deliverables/ai_calls_final_validation.jsonl` |

---

## The Credit Early-Warning Score (CEWS)

Each metric is scored on a **sliding scale**: 0 at its *good* anchor, 100 at its *bad* anchor, linear in
between and capped at both ends, so 1.49x and 1.51x interest cover are treated almost the same. A pillar
is the average of its available metrics; CEWS is the weighted average of the available pillars (weights
re-scaled if a pillar is missing; at least half the metrics must be available). It is computed for every
year with a prior year, so a **rising trend** (+10 points) shows before the level crosses a band.

| Pillar (weight) | Metric | Good (0) | Bad (100) |
|---|---|---|---|
| Debt-service capacity (25%) | Interest coverage, core EBIT / interest | 6.0x | 1.5x |
| | Net debt / core EBITDA | 1.0x | 5.0x |
| | CFO / total debt | 0.5x | 0.1x |
| Cash-flow quality (20%) | Cumulative CFO / PAT | 1.0x | 0.5x |
| | Accrual ratio, (PAT − CFO) / average assets | 0% | 10% |
| | Years with positive free cash flow | 100% | 0% |
| | Profit up while CFO down (latest year) | No | Yes |
| Leverage & distress (20%) | Altman Z'' | 2.6 | 1.1 |
| | Debt / equity | 0.5x | 2.5x |
| | Debt growth minus asset growth | 0 pp | 25 pp |
| | Current ratio | 1.5x | 0.8x |
| Earnings integrity (20%) | Beneish M-Score | −2.50 | −1.78 |
| | Receivables growth minus revenue growth | 0 pp | 15 pp |
| | Years with material one-time charges | 1 | 3 |
| | Years with core margin up while charges up (McVay) | 0 | 2 |
| | Non-operating income % of PBT | 10% | 30% |
| Operating trend (15%) | Revenue growth | 8% | −10% |
| | Core margin change | 0 pp | −5 pp |
| | Piotroski F-Score | 7 | 3 |

Core EBIT is Yahoo's *Operating Income*, which excludes other income and one-offs. Non-operating income is
EBIT minus core EBIT, which also catches large one-off gains filed under unusual items (Vodafone Idea, FY2026).

### Decision bands and hard triggers

| CEWS | Decision |
|---|---|
| below 30 | Approve |
| 30 to 50 | Approve with covenants |
| 50 to 70 | Enhanced due diligence |
| 70 and above | Decline / refer to committee |

Hard triggers raise the decision regardless of the score:

| Trigger | Minimum decision |
|---|---|
| Interest coverage below 1.5x | Enhanced due diligence |
| Negative CFO and no year with positive FCF | Enhanced due diligence |
| M-Score above −1.78 and cumulative CFO/PAT below 0.8x | Enhanced due diligence |
| Altman Z'' below 1.1 and interest coverage below 2.0x | Decline / refer to committee |

Weak metrics (risk 50 or more) map to suggested covenants and conditions, for example a minimum
interest-cover covenant or drawing power based on receivables under 90 days.

---

## Forensic red-flag checks and thresholds

| Area | Check | Red | Amber |
|---|---|---|---|
| Earnings manipulation | Beneish M-Score (8-variable, Beneish 1999) | > −1.78 | > −2.22 |
| Cash quality | Accrual ratio | > 10% | > 5% |
| | CFO/PAT, latest year (only when PAT > 0) | < 0.5x | < 0.8x |
| | Cumulative CFO/PAT | < 0.5x | < 0.8x (or cumulative PAT ≤ 0) |
| | Profit up, CFO down (latest year) | Yes | |
| | Negative CFO (latest year) | Yes | |
| Working capital | Receivables growth minus revenue growth | > 15 pp | > 5 pp |
| | Change in inventory days (n/a under 5 days) | > 20% | > 10% |
| Classification shifting (McVay 2006) | Years with charges ≥ 0.5% of revenue | ≥ 3 | 2 |
| | Years with core margin up while charges up > 0.5 pp | ≥ 2 | 1 |
| | Non-operating income % of PBT | > 30% | > 15% |
| Distress & leverage | Altman Z (market-based) | < 1.81 | < 2.99 |
| | Altman Z'' (book-based, emerging markets) | < 1.1 | < 2.6 |
| | Piotroski F-Score | ≤ 3 | 4 to 6 |
| | Debt growth minus asset growth | > 25 pp | > 10 pp |

Flag score = (2 × reds + ambers) / (2 × tests scored) × 100. Tests that cannot be computed show n/a and
are excluded. Missing Beneish inputs are set to the neutral value (1, or 0 for TATA) and listed; more than
4 imputed makes the M-Score n/a.

**Financial companies** (banks, NBFCs, insurers): Beneish, Altman, debtor/inventory days and non-operating
income are excluded and CEWS is not computed, since lenders need a CAMELS-style review instead.

---

## Stress test and credit memo

**Stress test tab.** Sliders shock the latest year: revenue change, core-margin change, an interest-rate rise
on all debt, and extra debtor days. Costs scale with revenue so the core margin holds before the margin
shock; profit changes reach PAT and CFO after a 25% tax rate; extra debtor days tie up revenue ÷ 365 × days
of cash. The full CEWS, hard triggers and decision are then re-run on the shocked numbers, side by side
with the base case. A sweep of one shock (the others held) finds the **breaking point**: the first value at
which the lending decision gets stricter. For example, with rates +4 pp, Tata Steel's decision moves from
Approve to Decline at a revenue fall of only 4%, because its Altman Z'' is already in the distress zone and
cover drops below 2x.

**Credit memo.** "Download credit memo (Word)" produces a committee-ready memo with the recommendation, a
financial snapshot, CEWS pillars and drivers, red flags, the stress scenario currently set, suggested
conditions, the fact-checked AI review and the due-diligence questions.

---

## The AI layer

1. **Evidence pack.** Python gives every computed number a fact ID: about 160 facts per company (ratios by
   year, amounts, CEWS metrics, flags, peer gaps, thresholds, the decision).
2. **Structured review.** The model (Gemini by default, or Claude) must return JSON that fits a fixed
   schema: verdict, memo, a *decision challenge* (it may argue the rules over- or under-state risk but
   cannot change the decision), linked risk signals, peer anomalies, a watchlist with trigger levels, and
   due-diligence questions. Every item must cite fact IDs.
3. **Fact check.** Python then verifies that every number in the text exists in the computed data, that
   every number in an item matches one of the facts that item cites, that every cited fact ID exists,
   and that every item cites evidence. The score and any failures are shown in the app.
4. **Fallback and log.** With no key, an API error or a refusal, the same structure comes from fixed
   rules. Every call is logged to `logs/ai_calls.jsonl`.

Peer anomalies are computed in Python against the peer median, only inside the risk-relevant range: 12x
interest cover is not "worse" than a peer's 60x.

---

## Validation (pilot)

`python validation.py --ai` scores a labelled sample of companies with widely reported credit stress and
well-rated large caps. The latest run (19 companies with data; see `validation/summary.md`):

| Measure | Stressed flagged | Clean flagged | AUC |
|---|---|---|---|
| CEWS: Enhanced due diligence or Decline | 7/8 | 1/11 | **0.98** |
| Altman Z'' distress zone | 6/8 | 0/11 | 0.91 |
| Flag score ≥ 25 | 7/8 | 1/11 | 0.91 |
| Piotroski ≤ 3 | 1/8 | 1/11 | 0.67 |
| Beneish M-Score > −1.78 | 0/8 | 1/11 | 0.48 |

AI fact check across 19 live reviews: 99.5% average score and no invented numbers. 5 numbers were
attached to the wrong fact and 2 fact IDs were invalid, which the checker flagged.

**Suggested validation plan for a fuller study:** take every company downgraded to sub-investment grade
or into default by CRISIL, ICRA or CARE in a given year as the stressed group, and 2 to 3 clean sector
peers for each (matched on industry and size). Score each company on the statements available *one
year before* the event, then count hits, misses and false alarms at each decision band and report the
AUC. Repeat across years to check stability.

---

## Limitations

- **About four years of data**, from Yahoo Finance. Figures can lag filings, use Yahoo's own line-item
  definitions (for example how other income and unusual items are split), and sometimes have gaps.
  Verify material figures in the annual report.
- **Year-end changes** leave gaps (Nestlé India: Dec-2022 then Mar-2025); only consecutive years are used.
- **No data** on related-party transactions, auditor opinions, promoter pledges, contingent liabilities,
  debt maturities or covenants. The app tells the analyst to check these.
- **Consolidated statements**: groups with captive finance arms (e.g. a two-wheeler maker funding its
  customers) look more leveraged and cash-hungry than the industrial business alone.
- **Not suitable for banks, NBFCs and insurers.**
- **Numeric BSE scrip codes** are not served by Yahoo; use symbols (`TCS.BO`).
- **Free-tier AI**: Google may use prompts to improve its products (only public financial data is sent);
  rate limits can cause a fallback to the rule-based review.
- **The validation sample is small** (pilot). Treat AUCs as indicative.
- **Screening signals, not proof of fraud**, and not a credit rating.

---

Made by Adnak Neeraj Pramod (M62B-25)
