# AI prompts and reliability checks

Model: gemini-3.5-flash-lite (Google Gemini, free tier). Same prompt and schema are used for Claude.

## System prompt
```text
You are a senior credit analyst at an Indian bank reviewing a corporate borrower. A Python engine has already computed every figure and a rule-based lending decision. Your job is the judgement layer that rules cannot do well: connect several signals into a coherent risk story, spot what is unusual against peers, say what to watch next quarter, and say exactly what to ask before lending.

Rules:
- Use only the facts in the evidence JSON. Every item you write must cite the fact IDs it relies on in its "evidence" array, using IDs exactly as given.
- Never calculate, estimate or invent a number. When you mention a number, copy its display value from a cited fact exactly (for example "0.43x", "56.0%", "₹35,064 cr"). Prefer words ("rose", "below the trigger") over numbers when a number is not in the facts.
- The lending decision is set by the bank's rules. Do not change it. In decision_challenge, say whether the evidence supports it; if something in the evidence suggests the rules over- or under-state the risk (for example a sector where Altman Z'' is structurally low, or one-off income flattering profit), explain that so a human can review it.
- These are screening signals from public data, not proof of fraud. Say so in the memo.
- Be specific to this company. No generic advice.
```

## Task prompt (followed by the company's evidence JSON)
```text
Review this borrower for a credit analyst.

Return:
- verdict: one sentence a credit committee can act on.
- memo: under 200 words; the credit story in plain English, ending with the screening-signal caveat.
- decision_challenge: do you agree the evidence supports the rule-based decision?
- linked_signals: 2 to 4 patterns, each connecting at least two different facts (for example receivables outgrowing revenue while cash conversion weakens). Severity high/medium/low.
- peer_anomalies: explain each peer anomaly flagged true (empty list if no peers).
- watchlist: 2 to 4 early-warning items to monitor quarterly. Each trigger is an alarm level, not today's value: use a threshold fact (IDs starting t.) or say a direction from the current value (for example "debtor days rising above the current 138 days"). Cite both the current-value fact and any threshold fact.
- Cite precisely: every number in an item must come from a fact listed in that item's evidence.
- due_diligence_questions: 3 to 6 precise questions, each addressed to Management, the Auditor, or to check in the Annual report (receivables ageing, related-party note, exceptional-items note, auditor's report, debt maturity).
```

## Output schema (enforced by the API)
```json
{
  "type": "object",
  "additionalProperties": false,
  "required": [
    "verdict",
    "memo",
    "decision_challenge",
    "linked_signals",
    "peer_anomalies",
    "watchlist",
    "due_diligence_questions"
  ],
  "properties": {
    "verdict": {
      "type": "string"
    },
    "memo": {
      "type": "string"
    },
    "decision_challenge": {
      "type": "object",
      "additionalProperties": false,
      "required": [
        "agrees",
        "comment",
        "evidence"
      ],
      "properties": {
        "agrees": {
          "type": "boolean"
        },
        "comment": {
          "type": "string"
        },
        "evidence": {
          "type": "array",
          "items": {
            "type": "string"
          }
        }
      }
    },
    "linked_signals": {
      "type": "array",
      "items": {
        "type": "object",
        "properties": {
          "title": {
            "type": "string"
          },
          "severity": {
            "type": "string",
            "enum": [
              "high",
              "medium",
              "low"
            ]
          },
          "explanation": {
            "type": "string"
          },
          "evidence": {
            "type": "array",
            "items": {
              "type": "string"
            }
          }
        },
        "required": [
          "title",
          "severity",
          "explanation",
          "evidence"
        ],
        "additionalProperties": false
      }
    },
    "peer_anomalies": {
      "type": "array",
      "items": {
        "type": "object",
        "properties": {
          "metric": {
            "type": "string"
          },
          "explanation": {
            "type": "string"
          },
          "evidence": {
            "type": "array",
            "items": {
              "type": "string"
            }
          }
        },
        "required": [
          "metric",
          "explanation",
          "evidence"
        ],
        "additionalProperties": false
      }
    },
    "watchlist": {
      "type": "array",
      "items": {
        "type": "object",
        "properties": {
          "signal": {
            "type": "string"
          },
          "trigger": {
            "type": "string"
          },
          "evidence": {
            "type": "array",
            "items": {
              "type": "string"
            }
          }
        },
        "required": [
          "signal",
          "trigger",
          "evidence"
        ],
        "additionalProperties": false
      }
    },
    "due_diligence_questions": {
      "type": "array",
      "items": {
        "type": "object",
        "properties": {
          "question": {
            "type": "string"
          },
          "ask": {
            "type": "string",
            "enum": [
              "Management",
              "Auditor",
              "Annual report"
            ]
          },
          "why": {
            "type": "string"
          },
          "evidence": {
            "type": "array",
            "items": {
              "type": "string"
            }
          }
        },
        "required": [
          "question",
          "ask",
          "why",
          "evidence"
        ],
        "additionalProperties": false
      }
    }
  }
}
```

## How reliability is checked
Python checks every review against the evidence pack (ai_analyst.verify):
1. Every number in the text must exist in the computed data.
2. Every number inside an item must match one of the facts that item cites.
3. Every cited fact ID must exist.
4. Every item must cite at least one fact.

Latest validation run: 19 reviews, 13 passed every check, average score 99.5%.

| Ticker | Fact-check score | Numbers | Not in data | Wrong citation | Invalid IDs |
|---|---|---|---|---|---|
| IDEA.NS | 100.0% | 31 | 0 | 0 | 0 |
| RPOWER.NS | 98.8% | 31 | 0 | 1 | 0 |
| RELINFRA.NS | 98.5% | 22 | 0 | 1 | 0 |
| HCC.NS | 98.2% | 19 | 0 | 1 | 0 |
| GTLINFRA.NS | 100.0% | 24 | 0 | 0 | 0 |
| COFFEEDAY.NS | 98.5% | 21 | 0 | 1 | 0 |
| JPPOWER.NS | 100.0% | 27 | 0 | 0 | 0 |
| DISHTV.NS | 100.0% | 3 | 0 | 0 | 0 |
| INFY.NS | 100.0% | 18 | 0 | 0 | 0 |
| TCS.NS | 100.0% | 8 | 0 | 0 | 0 |
| HCLTECH.NS | 100.0% | 12 | 0 | 0 | 0 |
| HINDUNILVR.NS | 100.0% | 13 | 0 | 0 | 0 |
| ITC.NS | 100.0% | 11 | 0 | 0 | 0 |
| ASIANPAINT.NS | 98.7% | 28 | 0 | 0 | 1 |
| PIDILITIND.NS | 100.0% | 22 | 0 | 0 | 0 |
| MARUTI.NS | 100.0% | 7 | 0 | 0 | 0 |
| BAJAJ-AUTO.NS | 100.0% | 31 | 0 | 0 | 0 |
| ULTRACEMCO.NS | 98.0% | 34 | 0 | 1 | 1 |
| TITAN.NS | 100.0% | 24 | 0 | 0 | 0 |

## Worked example: IDEA.NS

Review returned by the model:
```json
{
  "verdict": "Decline the loan application due to deep financial distress, negative interest coverage, and extreme leverage.",
  "memo": "Vodafone Idea Limited displays severe credit risks characterised by deep insolvency indicators. Although FY2026 net income (PAT) reached ₹34,552 cr due to a massive unusual item of ₹58,660 cr, the core operations remain loss-making with a core EBIT of ₹-3,123 cr and a negative interest coverage of -0.15x. Total debt stands at a staggering ₹192,528 cr against negative equity, driving the debt-to-equity ratio to -5.38x. The Altman Z'' score of -2.68 signals acute financial distress. Furthermore, non-operating income accounts for 171.4% of PBT, heavily inflating the reported profit while core operating margins remain negative at -7.0%. The CEWS score has worsened over the years to 57.9, pointing to an escalating overall risk profile. Note that these are screening signals from public data, not proof of fraud.",
  "decision_challenge": {
    "agrees": true,
    "comment": "The rule-based decision to decline is fully supported by the evidence. The company suffers from structural unprofitability, highly negative interest coverage, and extreme debt distress, rendering standard credit approval impossible.",
    "evidence": [
      "decision.trigger.1",
      "decision.trigger.2",
      "r.interest_coverage.FY2026",
      "altman.z2"
    ]
  },
  "linked_signals": [
    {
      "title": "Exceptional Profit Masking Core Losses",
      "severity": "high",
      "explanation": "While net income turned positive at ₹34,552 cr due to ₹58,660 cr in unusual items, the core operating margin remains in deep distress at -7.0% and core EBIT is ₹-3,123 cr.",
      "evidence": [
        "a.net_income.FY2026",
        "a.unusual_items.FY2026",
        "r.core_operating_margin.FY2026",
        "a.core_ebit.FY2026"
      ]
    },
    {
      "title": "Severe Solvency and Interest Coverage Deficit",
      "severity": "high",
      "explanation": "The interest coverage ratio is deeply negative at -0.15x, failing far below the hard trigger, while the Altman Z'' score of -2.68 confirms severe distress.",
      "evidence": [
        "r.interest_coverage.FY2026",
        "altman.z2",
        "decision.trigger.1",
        "decision.trigger.2"
      ]
    },
    {
      "title": "Massive Debt Burden Against Depressed Liquidity",
      "severity": "high",
      "explanation": "Total debt remains massive at ₹192,528 cr alongside a negative debt/equity ratio of -5.38x, complemented by a weak current ratio of 0.55x.",
      "evidence": [
        "a.total_debt.FY2026",
        "r.debt_equity.FY2026",
        "r.current_ratio.FY2026"
      ]
    }
  ],
  "peer_anomalies": [],
  "watchlist": [
    {
      "signal": "Interest coverage ratio dropping further or failing to recover",
      "trigger": "Interest coverage falling below the current -0.15x level or moving away from the 1.5x interest-coverage hard trigger",
      "evidence": [
        "r.interest_coverage.FY2026",
        "t.icr_trigger"
      ]
    },
    {
      "signal": "Altman Z'' distress level worsening",
      "trigger": "Altman Z'' dropping below the current -2.68 reading towards the 1.1 distress threshold",
      "evidence": [
        "altman.z2",
        "t.z2_distress"
      ]
    },
    {
      "signal": "Beneish M-Score entering manipulation territory",
      "trigger": "Beneish M-Score rising from the current -2.06 level to breach the -1.78 likely-manipulator threshold",
      "evidence": [
        "beneish.M.FY2026",
        "t.m_red"
      ]
    }
  ],
  "due_diligence_questions": [
    {
      "question": "What is the exact nature and cash realization timeline of the ₹58,660 cr unusual items booked in FY2026?",
      "ask": "Auditor",
      "why": "To verify if the one-time item that drove the ₹34,552 cr net income is non-recurring and how it impacts actual liquidity.",
      "evidence": [
        "a.unusual_items.FY2026",
        "a.net_income.FY2026"
      ]
    },
    {
      "question": "Given the total debt of ₹192,528 cr and negative operating income, what is the refinancing and debt servicing plan for the upcoming quarters?",
      "ask": "Management",
      "why": "To assess how the company plans to meet upcoming obligations when core EBIT is ₹-3,123 cr and interest coverage is -0.15x.",
      "evidence": [
        "a.total_debt.FY2026",
        "a.core_ebit.FY2026",
        "r.interest_coverage.FY2026"
      ]
    },
    {
      "question": "How does management justify the non-operating income constituting 171.4% of PBT in FY2026?",
      "ask": "Management",
      "why": "To understand the sustainability and quality of earnings supporting the reported profitability.",
      "evidence": [
        "r.other_income_pct_pbt.FY2026"
      ]
    },
    {
      "question": "What specific factors contributed to the shift in the Beneish M-Score to -2.06 in FY2026?",
      "ask": "Auditor",
      "why": "To rule out aggressive accounting practices amid deteriorating underlying operational metrics.",
      "evidence": [
        "beneish.M.FY2026"
      ]
    },
    {
      "question": "What is the breakdown of current liabilities causing the current ratio to remain depressed at 0.55x?",
      "ask": "Annual report",
      "why": "To evaluate short-term liquidity pressures and immediate debt repayment obligations.",
      "evidence": [
        "r.current_ratio.FY2026"
      ]
    }
  ]
}
```

Fact-check result:
```json
{
  "numbers_total": 31,
  "numbers_unverified": [],
  "cited_numbers_total": 22,
  "numbers_miscited": [],
  "refs_total": 29,
  "refs_invalid": [],
  "claims_total": 11,
  "claims_without_evidence": 0,
  "score": 100.0,
  "clean": true
}
```
