# Validation: Credit Early-Warning Score

Sample: 8 stressed and 11 clean companies with data (3 skipped). Latest scored year per company.

## Hits and false alarms

| Rule | Stressed flagged (hit rate) | Clean flagged (false-alarm rate) |
|---|---|---|
| CEWS decision: Enhanced due diligence or Decline | 7/8 (88%) | 1/11 (9%) |
| CEWS decision: anything stricter than Approve | 8/8 (100%) | 1/11 (9%) |
| Altman Z'' in distress zone (< 1.1) | 6/8 (75%) | 0/11 (0%) |
| Beneish M-Score above -1.78 | 0/8 (0%) | 1/11 (9%) |
| Piotroski F-Score 3 or below | 1/8 (12%) | 1/11 (9%) |
| Flag score 25 or above | 7/8 (88%) | 1/11 (9%) |

## Ranking power (AUC: 0.5 = coin toss, 1.0 = perfect separation)

| Measure | AUC |
|---|---|
| CEWS (higher = riskier) | 0.98 |
| Altman Z'' (lower = riskier) | 0.91 |
| Beneish M-Score (higher = riskier) | 0.48 |
| Piotroski F-Score (lower = riskier) | 0.67 |
| Flag score (higher = riskier) | 0.91 |

## Company results

| group | ticker | cews | cews_first | trend | decision | triggers | top_driver | altman_z2 | m_score | piotroski | flag_score |
|---|---|---|---|---|---|---|---|---|---|---|---|
| stressed | GTLINFRA | 64.0 | 63.9 | Stable | Decline / refer to committee | 2.0 | Interest coverage (core EBIT/interest) | -24.1 | -2.6 | 6 | 50.0 |
| stressed | IDEA | 57.9 | 50.8 | Stable | Decline / refer to committee | 2.0 | Interest coverage (core EBIT/interest) | -2.7 | -2.1 | 6 | 39.3 |
| stressed | DISHTV | 52.0 | 37.1 | Deteriorating | Decline / refer to committee | 2.0 | Interest coverage (core EBIT/interest) | -42.4 | -4.8 | 4 | 46.2 |
| stressed | COFFEEDAY | 41.0 | 30.7 | Deteriorating | Enhanced due diligence | 1.0 | Interest coverage (core EBIT/interest) | 6.4 | -2.4 | 6 | 30.0 |
| stressed | RELINFRA | 39.6 | 30.3 | Stable | Decline / refer to committee | 2.0 | Interest coverage (core EBIT/interest) | -1.1 | -2.7 | 3 | 32.1 |
| stressed | RPOWER | 38.8 | 48.3 | Stable | Decline / refer to committee | 2.0 | Interest coverage (core EBIT/interest) | 0.0 | -3.0 | 6 | 23.1 |
| stressed | HCC | 33.6 | 54.5 | Improving | Decline / refer to committee | 2.0 | Interest coverage (core EBIT/interest) | 0.3 | -2.2 | 6 | 40.0 |
| stressed | JPPOWER | 30.9 | 9.6 | Deteriorating | Approve with covenants | 0.0 | Interest coverage (core EBIT/interest) | 3.7 | -2.1 | 7 | 26.7 |
| clean | BAJAJ-AUTO | 36.2 | 9.3 | Deteriorating | Enhanced due diligence | 1.0 | CFO/total debt | 4.9 | -1.4 | 5 | 53.3 |
| clean | TITAN | 24.7 | 40.7 | Improving | Approve | 0.0 | CFO/total debt | 3.1 | -2.3 | 6 | 6.7 |
| clean | ITC | 14.5 | 19.3 | Stable | Approve | 0.0 | Debt growth minus asset growth | 9.8 | -2.5 | 3 | 20.0 |
| clean | HINDUNILVR | 13.3 | 5.7 | Stable | Approve | 0.0 | Profit up while CFO down | 3.5 | -2.3 | 6 | 16.7 |
| clean | TCS | 10.2 | 5.5 | Stable | Approve | 0.0 | Receivables growth minus revenue growth | 8.5 | -2.3 | 5 | 10.7 |
| clean | MARUTI | 8.3 | 11.8 | Stable | Approve | 0.0 | Current ratio | 5.6 | -2.7 | 7 | 10.0 |
| clean | INFY | 8.1 | 11.1 | Stable | Approve | 0.0 | Profit up while CFO down | 8.2 | -2.7 | 7 | 7.1 |
| clean | ULTRACEMCO | 7.5 | 5.5 | Stable | Approve | 0.0 | Current ratio | 1.9 | -2.7 | 7 | 3.3 |
| clean | ASIANPAINT | 5.8 | 6.4 | Stable | Approve | 0.0 | Debt growth minus asset growth | 6.7 | -2.9 | 7 | 6.7 |
| clean | HCLTECH | 4.7 | 4.2 | Stable | Approve | 0.0 | Receivables growth minus revenue growth | 7.1 | -2.5 | 7 | 10.7 |
| clean | PIDILITIND | 2.2 | 3.1 | Stable | Approve | 0.0 | Receivables growth minus revenue growth | 8.1 | -2.5 | 8 | 3.3 |

## Skipped

- SPICEJET: no data: No financial statements found for SPICEJET.NS. Check the ticker and exchange (NSE uses .NS, BSE uses .BO with the symbol, not the scrip code).
- JPASSOCIAT: no data: No financial statements found for JPASSOCIAT.NS. Check the ticker and exchange (NSE uses .NS, BSE uses .BO with the symbol, not the scrip code).
- NESTLEIND: no data: Only 1 consecutive annual period(s) with revenue are available; at least 2 are needed. (A recent year-end change can leave a gap in Yahoo's data.)

## AI review reliability

- AI reviews completed: 19 of 19
- Average fact-check score: 99.5%
- Reviews passing every check: 13 of 19
- Numbers quoted: 386; not found in data: 0; cited against the wrong fact: 5; invalid fact IDs: 2
- AI challenged the rule-based decision in 0 case(s):


Labels are based on widely reported events; confirm each with rating-agency history. Screening signals, not proof of fraud.
