"""AI credit-review layer for the Credit early-warning radar.

Division of labour:
1. Python builds an *evidence pack*: every computed number gets a fact ID
   (ratios by year, CEWS metrics, flags, peer gaps, thresholds).
2. An LLM (Claude or Gemini) reads the pack and returns structured JSON: a verdict and memo,
   linked risk signals, peer anomalies, a watchlist and due-diligence
   questions. Every item must cite fact IDs. The model never computes figures
   and cannot change the rule-based lending decision.
3. Python verifies the reply: every cited fact ID must exist and every number
   in the text must match a number in the pack. Each call is logged.

Without an API key the same structure is produced by deterministic rules, so
the dashboard always works and the two can be compared.
"""
from __future__ import annotations

import json
import math
import os
import re
import statistics
from datetime import datetime, timezone
from typing import Any

import forensics as F

# AI providers. Both receive the same system prompt, evidence pack and JSON schema;
# only the API call differs. Gemini's free tier makes the app usable without billing.
PROVIDERS = {
    "Gemini": {"label": "Google Gemini (free tier)", "default_model": "gemini-3.5-flash-lite",
               "env": ("GEMINI_API_KEY", "GOOGLE_API_KEY"), "key_hint": "AI Studio key from aistudio.google.com/api-keys"},
    "Claude": {"label": "Anthropic Claude", "default_model": "claude-haiku-5-5",
               "env": ("ANTHROPIC_API_KEY",), "key_hint": "Anthropic key (starts with sk-ant-)"},
}
DEFAULT_PROVIDER = "Gemini"
GEMINI_TIMEOUT_MS = 90_000
DEFAULT_MODEL = PROVIDERS["Claude"]["default_model"]
LOG_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "logs", "ai_calls.jsonl")

# Ratios sent for every year (trend context for pattern finding)
TREND_RATIOS = ["revenue_growth", "receivables_growth", "debtor_days", "inventory_days",
                "core_operating_margin", "net_margin", "cfo_pat", "accrual_ratio",
                "other_income_pct_pbt", "debt_growth", "asset_growth", "interest_coverage",
                "net_debt_ebitda", "debt_equity", "current_ratio"]
AMOUNTS = ["revenue", "core_ebit", "net_income", "cfo", "fcf", "total_debt", "net_debt", "unusual_items"]

# Peer anomaly rules: (ratio key or "cews", label, higher_is_worse, minimum gap that matters,
# comfort level). Values better than the comfort level (the CEWS "good" anchor) are treated as
# equal, so 12x cover is not "worse" than a peer's 60x and two net-cash firms are not compared.
PEER_METRICS = [
    ("cews", "Credit early-warning score", True, 10.0, None),
    ("interest_coverage", "Interest coverage (x)", False, 1.0, 6.0),
    ("net_debt_ebitda", "Net debt/EBITDA (x)", True, 0.5, 1.0),
    ("debt_equity", "Debt/equity (x)", True, 0.25, 0.5),
    ("accrual_ratio", "Accrual ratio %", True, 3.0, 0.0),
    ("cfo_pat", "CFO/PAT (x)", False, 0.2, 1.0),
    ("debtor_days", "Debtor days", True, 15.0, None),
    ("core_operating_margin", "Core operating margin %", False, 3.0, None),
    ("revenue_growth", "Revenue growth %", False, 5.0, 8.0),
]
PEER_RELATIVE_GAP = 0.25   # and at least 25% of the peer median

UNIT = {"revenue_growth": "%", "receivables_growth": "%", "debtor_days": " days", "inventory_days": " days",
        "core_operating_margin": "%", "net_margin": "%", "cfo_pat": "x", "accrual_ratio": "%",
        "other_income_pct_pbt": "%", "debt_growth": "%", "asset_growth": "%", "interest_coverage": "x",
        "net_debt_ebitda": "x", "debt_equity": "x", "current_ratio": "x", "cews": ""}


# ---------------------------------------------------------------------------
# Evidence pack
# ---------------------------------------------------------------------------
def _fmt(v: float, unit: str) -> str:
    if unit == "x":
        return f"{v:.2f}x"
    if unit == "%":
        return f"{v:.1f}%"
    if unit == " days":
        return f"{v:.0f} days"
    return f"{v:.1f}"


def _add(facts: dict, fid: str, label: str, value, display: str | None = None) -> None:
    v = F._num(value)
    if not F._ok(v):
        return
    facts[fid] = {"label": label, "value": round(v, 4), "display": display or f"{v:.2f}"}


def peer_anomalies(report: dict, peers: list[dict]) -> list[dict]:
    """Company vs peer median for each PEER_METRICS entry; flags gaps in the risky direction."""
    if not peers:
        return []

    def val(rep, key):
        if key == "cews":
            cr = rep["credit"]
            return cr["latest"]["score"] if cr["applicable"] else math.nan
        return F._num(rep["ratios"][key].iloc[-1])

    def comfort(v, level, higher_worse):
        if level is None:
            return v
        return max(v, level) if higher_worse else min(v, level)

    out = []
    for key, label, higher_worse, floor, level in PEER_METRICS:
        c = val(report, key)
        pv = [v for v in (val(p, key) for p in peers) if F._ok(v)]
        if not F._ok(c) or not pv:
            continue
        med = float(statistics.median(pv))
        gap = c - med
        # Judge the gap only inside the risk-relevant range
        rgap = comfort(c, level, higher_worse) - comfort(med, level, higher_worse)
        worse = rgap > 0 if higher_worse else rgap < 0
        material = abs(rgap) >= max(floor, PEER_RELATIVE_GAP * abs(comfort(med, level, higher_worse)))
        out.append({"key": key, "metric": label, "company": c, "peer_median": med, "gap": gap,
                    "n_peers": len(pv), "worse": worse, "anomaly": worse and material})
    return out


def build_evidence(report: dict, peers: list[dict] | None = None) -> dict:
    """All computed numbers the AI may use, each with a fact ID."""
    peers = peers or []
    facts: dict[str, dict] = {}
    years = report["years"]
    ratios, items = report["ratios"], report["items_crore"]

    for key in TREND_RATIOS:
        for y in years:
            _add(facts, f"r.{key}.{y}", f"{F.RATIO_LABELS[key]} {y}", ratios.loc[y, key],
                 _fmt(ratios.loc[y, key], UNIT[key]) if F._ok(F._num(ratios.loc[y, key])) else None)
    for key in AMOUNTS:
        for y in years:
            v = F._num(items.loc[y, key])
            _add(facts, f"a.{key}.{y}", f"{F.ITEM_LABELS[key]} {y} (₹ crore)", v,
                 f"₹{v:,.0f} cr" if F._ok(v) else None)

    for y, row in report["beneish"].iterrows():
        _add(facts, f"beneish.M.{y}", f"Beneish M-Score {y}", row["M"])
    alt, pio = report["altman"], report["piotroski"]
    _add(facts, "altman.z", f"Altman Z {alt['year']}", alt["z"])
    _add(facts, "altman.z2", f"Altman Z'' {alt['year']}", alt["z2"])
    if pio["score"] is not None:
        _add(facts, "piotroski.score", f"Piotroski F-Score {pio['year']} (of 9)", pio["score"], f"{pio['score']}/9")
    sh = report["shifting"]
    if sh["available"]:
        _add(facts, "shift.material_years", "Years with material one-time charges", sh["material_years"],
             str(sh["material_years"]))
        _add(facts, "shift.suspicious_years", "Years with core margin up while charges up", sh["n_suspicious"],
             str(sh["n_suspicious"]))

    flags = []
    for i, f in enumerate(report["flags"], 1):
        if f["status"] in (F.RED, F.AMBER):
            fid = f"flag.{i}"
            facts[fid] = {"label": f"{f['status']} flag: {f['check']}", "value": None, "display": f["value"]}
            flags.append(fid)

    cr = report["credit"]
    decision = {"applicable": cr["applicable"]}
    if cr["applicable"]:
        latest = cr["latest"]
        _add(facts, "cews.score", f"CEWS {latest['year']} (0-100, higher is riskier)", latest["score"],
             f"{latest['score']:.1f}")
        for y, v in cr["history"]["CEWS"].items():
            _add(facts, f"cews.{y}", f"CEWS {y}", v, f"{v:.1f}")
        _add(facts, "cews.trend_change", "CEWS change over the scored years (points)", cr["trend_change"],
             f"{cr['trend_change']:+.1f}")
        for pname, p in latest["pillars"].items():
            slug = re.sub(r"[^a-z]+", "_", pname.lower()).strip("_")
            _add(facts, f"pillar.{slug}", f"CEWS pillar: {pname} (0-100)", p["score"],
                 f"{p['score']:.1f}" if F._ok(p["score"]) else None)
            for x in p["metrics"]:
                if F._ok(x["risk"]):
                    facts[f"m.{x['key']}"] = {"label": f"{x['metric']} {latest['year']} (risk {x['risk']:.0f}/100)",
                                              "value": round(x["value"], 4) if F._ok(x["value"]) else None,
                                              "display": x["display"]}
        d = cr["decision"]
        decision.update({"decision": d["decision"], "action": d["action"], "trend": cr["trend"],
                         "hard_triggers": d["triggers"], "suggested_conditions": d["conditions"]})
        # The model cites the decision too, so it gets fact IDs like everything else
        facts["decision.decision"] = {"label": "Rule-based lending decision", "value": None, "display": d["decision"]}
        facts["decision.action"] = {"label": "Action for the decision", "value": None, "display": d["action"]}
        for i, t in enumerate(d["triggers"], 1):
            facts[f"decision.trigger.{i}"] = {"label": "Hard trigger", "value": None, "display": t}
        for i, c in enumerate(d["conditions"], 1):
            facts[f"decision.condition.{i}"] = {"label": "Suggested condition", "value": None, "display": c}
    else:
        decision["reason"] = cr["reason"]

    anomalies = peer_anomalies(report, peers)
    for a in anomalies:
        u = UNIT[a["key"]]
        _add(facts, f"peer.{a['key']}.company", f"{a['metric']}: company", a["company"], _fmt(a["company"], u))
        _add(facts, f"peer.{a['key']}.median", f"{a['metric']}: peer median ({a['n_peers']} peers)",
             a["peer_median"], _fmt(a["peer_median"], u))
        _add(facts, f"peer.{a['key']}.gap", f"{a['metric']}: company minus peer median"
             + (" (worse than peers)" if a["worse"] else " (better than peers)"), a["gap"],
             ("+" if a["gap"] >= 0 else "") + _fmt(a["gap"], u))

    # Thresholds the AI may quote
    T, C = F.THRESHOLDS, F.CEWS_CONFIG
    for fid, label, v in [
        ("t.m_red", "M-Score likely-manipulator threshold", T["m_score"]["red"]),
        ("t.m_amber", "M-Score watch-zone threshold", T["m_score"]["amber"]),
        ("t.z2_distress", "Altman Z'' distress threshold", T["altman_z2"]["distress"]),
        ("t.z2_grey", "Altman Z'' safe-zone threshold", T["altman_z2"]["grey"]),
        ("t.icr_trigger", "Interest-coverage hard trigger (x)", C["triggers"]["icr_min"]),
        ("t.cfo_pat_red", "CFO/PAT red threshold (x)", T["cfo_pat"]["red"]),
        ("t.accrual_red", "Accrual ratio red threshold %", T["accrual_ratio_pct"]["red"]),
        ("t.band_approve", "CEWS upper bound for Approve", C["bands"][0][0]),
        ("t.band_covenants", "CEWS upper bound for Approve with covenants", C["bands"][1][0]),
        ("t.band_edd", "CEWS upper bound for Enhanced due diligence", C["bands"][2][0]),
    ]:
        _add(facts, fid, label, v, f"{v:g}")

    return {
        "company": {"name": report["name"], "ticker": report["ticker"], "sector": report["sector"],
                    "industry": report["industry"], "years": years, "latest_year": years[-1],
                    "financial_sector": report["is_financial"]},
        "decision": decision,
        "amber_red_flag_ids": flags,
        "peer_tickers": [p["ticker"] for p in peers],
        "peer_anomalies": [{k: a[k] for k in ("key", "metric", "worse", "anomaly")} for a in anomalies],
        "facts": facts,
    }


def _facts_for_prompt(evidence: dict) -> dict:
    """Compact view sent to the model: id -> 'label: display'."""
    return {fid: f"{f['label']}: {f['display']}" for fid, f in evidence["facts"].items()}


# ---------------------------------------------------------------------------
# Structured output schema and prompt
# ---------------------------------------------------------------------------
def _items(props: dict, required: list[str]) -> dict:
    return {"type": "array", "items": {"type": "object", "properties": props, "required": required,
                                       "additionalProperties": False}}


EVIDENCE = {"type": "array", "items": {"type": "string"}}
REVIEW_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["verdict", "memo", "decision_challenge", "linked_signals", "peer_anomalies",
                 "watchlist", "due_diligence_questions"],
    "properties": {
        "verdict": {"type": "string"},
        "memo": {"type": "string"},
        "decision_challenge": {
            "type": "object", "additionalProperties": False, "required": ["agrees", "comment", "evidence"],
            "properties": {"agrees": {"type": "boolean"}, "comment": {"type": "string"}, "evidence": EVIDENCE},
        },
        "linked_signals": _items({"title": {"type": "string"},
                                  "severity": {"type": "string", "enum": ["high", "medium", "low"]},
                                  "explanation": {"type": "string"}, "evidence": EVIDENCE},
                                 ["title", "severity", "explanation", "evidence"]),
        "peer_anomalies": _items({"metric": {"type": "string"}, "explanation": {"type": "string"},
                                  "evidence": EVIDENCE}, ["metric", "explanation", "evidence"]),
        "watchlist": _items({"signal": {"type": "string"}, "trigger": {"type": "string"}, "evidence": EVIDENCE},
                            ["signal", "trigger", "evidence"]),
        "due_diligence_questions": _items({"question": {"type": "string"},
                                           "ask": {"type": "string", "enum": ["Management", "Auditor", "Annual report"]},
                                           "why": {"type": "string"}, "evidence": EVIDENCE},
                                          ["question", "ask", "why", "evidence"]),
    },
}

SYSTEM_PROMPT = """You are a senior credit analyst at an Indian bank reviewing a corporate borrower. \
A Python engine has already computed every figure and a rule-based lending decision. Your job is the \
judgement layer that rules cannot do well: connect several signals into a coherent risk story, spot \
what is unusual against peers, say what to watch next quarter, and say exactly what to ask before lending.

Rules:
- Use only the facts in the evidence JSON. Every item you write must cite the fact IDs it relies on in \
its "evidence" array, using IDs exactly as given.
- Never calculate, estimate or invent a number. When you mention a number, copy its display value from \
a cited fact exactly (for example "0.43x", "56.0%", "₹35,064 cr"). Prefer words ("rose", "below the \
trigger") over numbers when a number is not in the facts.
- The lending decision is set by the bank's rules. Do not change it. In decision_challenge, say whether \
the evidence supports it; if something in the evidence suggests the rules over- or under-state the risk \
(for example a sector where Altman Z'' is structurally low, or one-off income flattering profit), explain \
that so a human can review it.
- These are screening signals from public data, not proof of fraud. Say so in the memo.
- Be specific to this company. No generic advice."""


def build_prompt(evidence: dict) -> str:
    payload = {k: evidence[k] for k in ("company", "decision", "amber_red_flag_ids", "peer_tickers",
                                        "peer_anomalies")}
    payload["facts"] = _facts_for_prompt(evidence)
    return (
        "Review this borrower for a credit analyst.\n\n"
        "Return:\n"
        "- verdict: one sentence a credit committee can act on.\n"
        "- memo: under 200 words; the credit story in plain English, ending with the screening-signal caveat.\n"
        "- decision_challenge: do you agree the evidence supports the rule-based decision?\n"
        "- linked_signals: 2 to 4 patterns, each connecting at least two different facts (for example "
        "receivables outgrowing revenue while cash conversion weakens). Severity high/medium/low.\n"
        "- peer_anomalies: explain each peer anomaly flagged true (empty list if no peers).\n"
        "- watchlist: 2 to 4 early-warning items to monitor quarterly. Each trigger is an alarm level, not "
        "today's value: use a threshold fact (IDs starting t.) or say a direction from the current value "
        "(for example \"debtor days rising above the current 138 days\"). Cite both the current-value fact "
        "and any threshold fact.\n"
        "- Cite precisely: every number in an item must come from a fact listed in that item's evidence.\n"
        "- due_diligence_questions: 3 to 6 precise questions, each addressed to Management, the Auditor, "
        "or to check in the Annual report (receivables ageing, related-party note, exceptional-items "
        "note, auditor's report, debt maturity).\n\n"
        f"Evidence JSON:\n{json.dumps(payload, ensure_ascii=False)}"
    )


# ---------------------------------------------------------------------------
# Verification
# ---------------------------------------------------------------------------
# Reference numbers the review may use without a fact: standard receivable-ageing buckets
ALLOWED_CONSTANTS = {30.0, 60.0, 90.0, 180.0, 365.0}
NUM_RE = re.compile(r"(?<![A-Za-z0-9.])[-−+]?\d[\d,]*(?:\.\d+)?")


def _text_fields(review: dict) -> list[str]:
    out = [review.get("verdict", ""), review.get("memo", ""), review.get("decision_challenge", {}).get("comment", "")]
    for sec in ("linked_signals", "peer_anomalies", "watchlist", "due_diligence_questions"):
        for it in review.get(sec, []):
            out += [str(v) for k, v in it.items() if k not in ("evidence", "severity", "ask")]
    return out


def _evidence_lists(review: dict) -> list[list[str]]:
    lists = [review.get("decision_challenge", {}).get("evidence", [])]
    for sec in ("linked_signals", "peer_anomalies", "watchlist", "due_diligence_questions"):
        lists += [it.get("evidence", []) for it in review.get(sec, [])]
    return lists


def _numbers(text: str):
    """Yield (as written, absolute value, decimals) for each number that needs a source."""
    for m in NUM_RE.findall(text):
        raw = m.replace(",", "").replace("−", "-").lstrip("+")
        try:
            n = abs(float(raw))
        except ValueError:
            continue
        if n.is_integer() and (n <= 10 or 1990 <= n <= 2100 or n in ALLOWED_CONSTANTS):
            continue  # counts, years, ageing buckets
        yield m, n, (len(raw.split(".")[1]) if "." in raw else 0)


def _known(fact_list) -> list[float]:
    known = []
    for f in fact_list:
        if isinstance(f.get("value"), (int, float)):
            known.append(abs(f["value"]))
        # Display strings and labels carry numbers too ("+36.0 pp", "1 of 4", "risk 100/100")
        for m in NUM_RE.findall(f"{f.get('display', '')} {f.get('label', '')}"):
            try:
                known.append(abs(float(m.replace(",", "").replace("−", "-"))))
            except ValueError:
                pass
    return known


def _matches(n: float, decimals: int, known: list[float]) -> bool:
    tol = 0.5 * 10 ** (-decimals) + 1e-9   # rounding to the precision written
    return any(abs(n - k) <= tol for k in known)


def _cited_items(review: dict):
    """(name, text, evidence ids) for every item that carries an evidence list."""
    dc = review.get("decision_challenge", {})
    yield "Decision challenge", dc.get("comment", ""), dc.get("evidence", [])
    for sec in ("linked_signals", "peer_anomalies", "watchlist", "due_diligence_questions"):
        for it in review.get(sec, []):
            name = it.get("title") or it.get("metric") or it.get("signal") or it.get("question", "")[:40]
            text = " ".join(str(v) for k, v in it.items() if k not in ("evidence", "severity", "ask"))
            yield name, text, it.get("evidence", [])


def verify(review: dict, evidence: dict) -> dict:
    """Four checks on an AI review against the evidence pack.

    1. Every number in the text exists somewhere in the computed data.
    2. Every number inside a cited item matches one of the facts that item cites
       (catches a right number attached to the wrong fact).
    3. Every cited fact ID exists.
    4. Every item cites at least one fact.
    """
    facts = evidence["facts"]
    known_all = _known(facts.values())

    unverified, n_total = [], 0
    for text in _text_fields(review):
        for m, n, d in _numbers(text):
            n_total += 1
            if not _matches(n, d, known_all):
                unverified.append(m)

    miscited, n_cited_numbers = [], 0
    for name, text, ids in _cited_items(review):
        known_cited = _known(facts[i] for i in ids if i in facts)
        for m, n, d in _numbers(text):
            if not _matches(n, d, known_all):
                continue  # already counted as unverified
            n_cited_numbers += 1
            if not _matches(n, d, known_cited):
                miscited.append(f"{m} in “{name}”")

    refs = [r for lst in _evidence_lists(review) for r in lst]
    invalid = sorted({r for r in refs if r not in facts})
    unsupported = sum(1 for lst in _evidence_lists(review)[1:] if not lst)
    n_claims = len(_evidence_lists(review)) - 1
    checks = n_total + n_cited_numbers + len(refs) + n_claims
    passed = ((n_total - len(unverified)) + (n_cited_numbers - len(miscited))
              + (len(refs) - sum(r not in facts for r in refs)) + (n_claims - unsupported))
    return {
        "numbers_total": n_total, "numbers_unverified": unverified,
        "cited_numbers_total": n_cited_numbers, "numbers_miscited": miscited,
        "refs_total": len(refs), "refs_invalid": invalid,
        "claims_total": n_claims, "claims_without_evidence": unsupported,
        "score": round(100 * passed / checks, 1) if checks else 100.0,
        "clean": not unverified and not miscited and not invalid and unsupported == 0,
    }


# ---------------------------------------------------------------------------
# Rule-based fallback (same structure, no API key needed)
# ---------------------------------------------------------------------------
def rule_based_review(evidence: dict) -> dict:
    f = evidence["facts"]
    y = evidence["company"]["latest_year"]
    d = evidence["decision"]

    def has(*ids):
        return all(i in f for i in ids)

    def v(i):
        return f[i]["value"] if i in f else math.nan

    def show(i):
        return f[i]["display"]

    signals, watch, questions = [], [], []
    # 1. Revenue quality: receivables outrunning sales while cash conversion is weak
    gap = v(f"r.receivables_growth.{y}") - v(f"r.revenue_growth.{y}")
    if has(f"r.receivables_growth.{y}", f"r.revenue_growth.{y}", "m.cum_cfo_pat") and gap > 5 and v("m.cum_cfo_pat") < 1:
        signals.append({"title": "Sales may be booked ahead of cash", "severity": "high",
                        "explanation": f"Receivables grew {show(f'r.receivables_growth.{y}')} against revenue "
                                       f"growth of {show(f'r.revenue_growth.{y}')}, while cumulative CFO/PAT is "
                                       f"{show('m.cum_cfo_pat')}.",
                        "evidence": [f"r.receivables_growth.{y}", f"r.revenue_growth.{y}", "m.cum_cfo_pat"]})
        questions.append({"question": "Provide receivables ageing by customer, with amounts over 90 and 180 days.",
                          "ask": "Management", "why": "Receivables are outgrowing revenue.",
                          "evidence": [f"r.receivables_growth.{y}", f"r.revenue_growth.{y}"]})
    # 2. Profit not turning into cash
    if has(f"r.accrual_ratio.{y}", f"r.cfo_pat.{y}") and (v(f"r.accrual_ratio.{y}") > 5 or v(f"r.cfo_pat.{y}") < 0.8):
        signals.append({"title": "Profit is not converting into cash", "severity": "medium",
                        "explanation": f"Accrual ratio is {show(f'r.accrual_ratio.{y}')} and CFO/PAT is "
                                       f"{show(f'r.cfo_pat.{y}')}.",
                        "evidence": [f"r.accrual_ratio.{y}", f"r.cfo_pat.{y}"]})
        watch.append({"signal": "Cash conversion", "trigger": f"CFO/PAT below {show('t.cfo_pat_red')}x in any quarter",
                      "evidence": [f"r.cfo_pat.{y}", "t.cfo_pat_red"]})
    # 3. Non-operating or one-off profit
    if has(f"r.other_income_pct_pbt.{y}") and v(f"r.other_income_pct_pbt.{y}") > 15:
        signals.append({"title": "Profit leans on non-operating or one-off income", "severity":
                        "high" if v(f"r.other_income_pct_pbt.{y}") > 30 else "medium",
                        "explanation": f"Non-operating income is {show(f'r.other_income_pct_pbt.{y}')} of PBT, so "
                                       f"core operations carry less of the debt-service load than reported profit suggests.",
                        "evidence": [f"r.other_income_pct_pbt.{y}"] + ([f"a.unusual_items.{y}"] if f"a.unusual_items.{y}" in f else [])})
        questions.append({"question": "Break down other income and exceptional items, and say which will recur.",
                          "ask": "Annual report", "why": "A large share of profit is non-operating.",
                          "evidence": [f"r.other_income_pct_pbt.{y}"]})
    # 4. Leverage rising faster than capacity
    dg = v(f"r.debt_growth.{y}") - v(f"r.asset_growth.{y}")
    if has(f"r.debt_growth.{y}", f"r.asset_growth.{y}") and dg > 10:
        signals.append({"title": "Borrowing is growing faster than the asset base", "severity": "medium",
                        "explanation": f"Debt grew {show(f'r.debt_growth.{y}')} while assets grew "
                                       f"{show(f'r.asset_growth.{y}')}.",
                        "evidence": [f"r.debt_growth.{y}", f"r.asset_growth.{y}"]})
        questions.append({"question": "What did the new borrowing fund, and what is the repayment schedule?",
                          "ask": "Management", "why": "Debt is outgrowing assets.",
                          "evidence": [f"r.debt_growth.{y}", f"r.asset_growth.{y}"]})
    # 5. Distress
    if has("altman.z2") and v("altman.z2") < v("t.z2_distress"):
        sev = "high" if has("m.interest_coverage") and v("m.interest_coverage") < 2 else "medium"
        signals.append({"title": "Balance-sheet distress signal", "severity": sev,
                        "explanation": f"Altman Z'' is {show('altman.z2')}, below the distress line of "
                                       f"{show('t.z2_distress')}" + (f", with interest coverage at {show('m.interest_coverage')}."
                                                                      if has("m.interest_coverage") else "."),
                        "evidence": ["altman.z2", "t.z2_distress"] + (["m.interest_coverage"] if has("m.interest_coverage") else [])})
    # 6. Manipulation profile
    if has(f"beneish.M.{y}") and v(f"beneish.M.{y}") > v("t.m_red"):
        signals.append({"title": "Earnings-manipulation profile", "severity": "high",
                        "explanation": f"The Beneish M-Score of {show(f'beneish.M.{y}')} is above {show('t.m_red')}.",
                        "evidence": [f"beneish.M.{y}", "t.m_red"]})
        questions.append({"question": "Has the auditor reported any qualification, emphasis of matter or key "
                                      "audit matter on revenue recognition?",
                          "ask": "Auditor", "why": "The M-Score profile resembles past manipulators.",
                          "evidence": [f"beneish.M.{y}"]})
    if has("m.interest_coverage"):
        watch.append({"signal": "Debt-service capacity",
                      "trigger": f"Interest coverage below {show('t.icr_trigger')}x (now {show('m.interest_coverage')})",
                      "evidence": ["m.interest_coverage", "t.icr_trigger"]})
    if has("cews.score"):
        watch.append({"signal": "CEWS trend", "trigger": f"CEWS rising 10 points or crossing {show('t.band_covenants')}",
                      "evidence": ["cews.score", "t.band_covenants"]})
    questions.append({"question": "List related-party transactions and guarantees given to group companies.",
                      "ask": "Annual report", "why": "Standard check before lending; not visible in Yahoo data.",
                      "evidence": [fid for fid in ("cews.score",) if fid in f]})

    anomalies = []
    for a in evidence["peer_anomalies"]:
        if a["anomaly"]:
            k = a["key"]
            anomalies.append({"metric": a["metric"],
                              "explanation": f"{show(f'peer.{k}.company')} against a peer median of "
                                             f"{show(f'peer.{k}.median')}.",
                              "evidence": [f"peer.{k}.company", f"peer.{k}.median"]})

    rank = {"high": 0, "medium": 1, "low": 2}
    signals.sort(key=lambda s: rank[s["severity"]])  # keep the most severe when capping at four
    decision = d.get("decision", "Not applicable")
    verdict = (f"{evidence['company']['name']}: {decision}" +
               (f" (CEWS {show('cews.score')})." if has("cews.score") else "."))
    top = ", ".join(s["title"].lower() for s in signals[:2]) or "no major linked risk patterns"
    memo = (f"Rule-based review. The main patterns are: {top}. "
            "Verify the points below in the annual report before sanction. "
            "These are screening signals from public data, not proof of fraud.")
    return {"verdict": verdict, "memo": memo,
            "decision_challenge": {"agrees": True, "comment": "Rule-based review: no independent judgement applied.",
                                   "evidence": [fid for fid in ("cews.score",) if fid in f]},
            "linked_signals": signals[:4], "peer_anomalies": anomalies, "watchlist": watch[:4],
            "due_diligence_questions": questions[:6]}


# ---------------------------------------------------------------------------
# Claude call, logging and the public entry point
# ---------------------------------------------------------------------------
def resolve_api_key(sidebar_key: str | None, secrets_key: str | None = None,
                    provider: str = "Claude") -> str | None:
    """Sidebar field first, then Streamlit secrets, then the provider's environment variables."""
    env = [os.environ.get(n) for n in PROVIDERS[provider]["env"]]
    for k in (sidebar_key, secrets_key, *env):
        if k and k.strip():
            return k.strip()
    return None


def _log(record: dict) -> None:
    try:
        os.makedirs(os.path.dirname(LOG_PATH), exist_ok=True)
        with open(LOG_PATH, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=False, default=str) + "\n")
    except OSError:
        pass  # read-only hosting: logging is best-effort


def call_claude(prompt: str, api_key: str, model: str) -> tuple[dict, dict]:
    """Return (parsed review, metadata). Raises on API errors or unusable output."""
    import anthropic

    client = anthropic.Anthropic(api_key=api_key)
    response = client.messages.create(
        model=model,
        max_tokens=16000,
        system=SYSTEM_PROMPT,
        messages=[{"role": "user", "content": prompt}],
        output_config={"effort": "medium", "format": {"type": "json_schema", "schema": REVIEW_SCHEMA}},
    )
    if response.stop_reason == "refusal":
        raise RuntimeError("The model declined to answer.")
    if response.stop_reason == "max_tokens":
        raise RuntimeError("The model ran out of output tokens.")
    text = next(b.text for b in response.content if b.type == "text")
    usage = getattr(response, "usage", None)
    meta = {"raw": text, "stop_reason": response.stop_reason,
            "input_tokens": getattr(usage, "input_tokens", None),
            "output_tokens": getattr(usage, "output_tokens", None)}
    return json.loads(text), meta


def call_gemini(prompt: str, api_key: str, model: str) -> tuple[dict, dict]:
    """Same contract as call_claude, using Google's google-genai SDK and JSON-schema output."""
    from google import genai
    from google.genai import types

    # Without a timeout a free-tier request on a busy model can hang indefinitely
    client = genai.Client(api_key=api_key, http_options=types.HttpOptions(timeout=GEMINI_TIMEOUT_MS))
    response = client.models.generate_content(
        model=model,
        contents=prompt,
        config=types.GenerateContentConfig(
            system_instruction=SYSTEM_PROMPT,
            response_mime_type="application/json",
            response_json_schema=REVIEW_SCHEMA,
        ),
    )
    text = response.text
    if not text:
        reason = response.candidates[0].finish_reason if response.candidates else "no candidates"
        raise RuntimeError(f"The model returned no text (finish reason: {reason}).")
    usage = getattr(response, "usage_metadata", None)
    meta = {"raw": text, "stop_reason": str(response.candidates[0].finish_reason) if response.candidates else None,
            "input_tokens": getattr(usage, "prompt_token_count", None),
            "output_tokens": getattr(usage, "candidates_token_count", None)}
    return json.loads(text), meta


CALLERS = {"Claude": call_claude, "Gemini": call_gemini}


def ai_review(report: dict, peers: list[dict] | None, api_key: str | None,
              model: str = DEFAULT_MODEL, provider: str = "Claude") -> dict:
    """Evidence pack -> AI provider (or rules) -> verification. Never raises."""
    evidence = build_evidence(report, peers)
    prompt = build_prompt(evidence)
    error, meta = None, {}
    if api_key:
        try:
            review, meta = CALLERS[provider](prompt, api_key, model)
            source = f"AI ({model})"
        except Exception as e:  # auth, network, model name, schema ...
            error = f"{type(e).__name__}: {e}"
            review, source = rule_based_review(evidence), "rule-based (AI call failed)"
    else:
        review, source = rule_based_review(evidence), "rule-based"
    check = verify(review, evidence)
    _log({"time": datetime.now(timezone.utc).isoformat(timespec="seconds"), "ticker": report["ticker"],
          "source": source, "provider": provider if api_key else None,
          "model": model if api_key else None, "error": error,
          "system_prompt": SYSTEM_PROMPT if api_key else None, "user_prompt": prompt if api_key else None,
          "response": review, "verification": check, **{k: v for k, v in meta.items() if k != "raw"}})
    return {"review": review, "source": source, "evidence": evidence, "prompt": prompt,
            "system": SYSTEM_PROMPT, "verification": check, "error": error, "meta": meta}
