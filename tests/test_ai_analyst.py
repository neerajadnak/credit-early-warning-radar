"""Tests for ai_analyst.py: evidence pack, peer anomalies, verifier, rules, mocked Claude call."""
import json
import os
import sys
from types import SimpleNamespace

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import ai_analyst as A  # noqa: E402
import forensics as F  # noqa: E402
from test_forensics import FY25, make_raw  # noqa: E402


@pytest.fixture(scope="module")
def rep():
    return F.analyse(make_raw())


@pytest.fixture(scope="module")
def peer():
    raw = make_raw()
    raw["ticker"] = "PEER.NS"
    raw["cashflow"].loc["Operating Cash Flow", FY25] = 150     # CFO/PAT 150/105 = 1.43x
    return F.analyse(raw)


@pytest.fixture(autouse=True)
def tmp_log(tmp_path, monkeypatch):
    path = tmp_path / "ai_calls.jsonl"
    monkeypatch.setattr(A, "LOG_PATH", str(path))
    return path


# ---------------------------------------------------------------------------
# Evidence pack
# ---------------------------------------------------------------------------
def test_evidence_has_computed_facts(rep):
    f = A.build_evidence(rep)["facts"]
    assert f["r.accrual_ratio.FY2025"]["value"] == pytest.approx(4.4444, abs=1e-4)
    assert f["r.accrual_ratio.FY2025"]["display"] == "4.4%"
    assert f["m.interest_coverage"]["display"] == "9.00x"            # core 225 / 25
    assert f["cews.score"]["value"] == rep["credit"]["latest"]["score"]
    assert f["t.icr_trigger"]["value"] == 1.5
    assert f["a.cfo.FY2025"]["display"] == "₹0 cr"                    # mock units are tiny in crore


def test_evidence_flag_ids_only_for_amber_and_red(rep):
    ev = A.build_evidence(rep)
    statuses = [ev["facts"][fid]["label"].split()[0] for fid in ev["amber_red_flag_ids"]]
    assert set(statuses) <= {"Red", "Amber"}
    assert len(statuses) == rep["counts"]["red"] + rep["counts"]["amber"]


def test_prompt_contains_facts_and_decision(rep):
    ev = A.build_evidence(rep)
    prompt = A.build_prompt(ev)
    payload = json.loads(prompt.split("Evidence JSON:\n", 1)[1])
    assert payload["decision"]["decision"] == "Enhanced due diligence"
    assert set(payload["facts"]) == set(ev["facts"])
    assert len(prompt) < 30000


def test_peer_anomalies_direction_and_gap(rep, peer):
    an = {a["key"]: a for a in A.peer_anomalies(rep, [peer])}
    cp = an["cfo_pat"]
    assert cp["company"] == pytest.approx(45 / 105) and cp["peer_median"] == pytest.approx(150 / 105)
    assert cp["gap"] == pytest.approx(-1.0) and cp["worse"] and cp["anomaly"]
    assert not an["interest_coverage"]["anomaly"]                     # identical to peer
    f = A.build_evidence(rep, [peer])["facts"]
    assert f["peer.cfo_pat.gap"]["display"] == "-1.00x"


def test_no_peers_no_anomalies(rep):
    assert A.peer_anomalies(rep, []) == []


# ---------------------------------------------------------------------------
# Verifier
# ---------------------------------------------------------------------------
def _review(text="", evidence=("r.accrual_ratio.FY2025",)):
    return {"verdict": text, "memo": "", "decision_challenge": {"agrees": True, "comment": "", "evidence": []},
            "linked_signals": [{"title": "t", "severity": "high", "explanation": "", "evidence": list(evidence)}],
            "peer_anomalies": [], "watchlist": [], "due_diligence_questions": []}


def test_verify_accepts_numbers_from_facts(rep):
    ev = A.build_evidence(rep)
    v = A.verify(_review("Accruals of 4.4% and cover of 9.00x in FY2025; CFO/PAT 0.43x, 3 flags."), ev)
    assert v["numbers_unverified"] == [] and v["clean"] and v["score"] == 100.0


def test_verify_catches_invented_numbers(rep):
    v = A.verify(_review("Accruals are 12.34% and debt is ₹9,999 cr."), A.build_evidence(rep))
    assert v["numbers_unverified"] == ["12.34", "9,999"]
    assert not v["clean"] and v["score"] < 100


def test_verify_ignores_years_counts_and_ageing_buckets(rep):
    v = A.verify(_review("Since FY2024, two of 3 years; ageing over 90 and 180 days in 2025."), A.build_evidence(rep))
    assert v["numbers_unverified"] == []


def test_verify_catches_bad_ids_and_unsupported_claims(rep):
    r = _review("x", evidence=("r.accrual_ratio.FY2025", "made.up.id"))
    r["watchlist"] = [{"signal": "s", "trigger": "t", "evidence": []}]
    v = A.verify(r, A.build_evidence(rep))
    assert v["refs_invalid"] == ["made.up.id"]
    assert v["claims_without_evidence"] == 1 and not v["clean"]


def test_verify_matches_negative_values_by_magnitude(rep):
    # gap facts are signed; prose often says "fell 0.5 pp"
    v = A.verify(_review("Core margin fell 0.5 pp."), A.build_evidence(rep))
    assert v["numbers_unverified"] == []


# ---------------------------------------------------------------------------
# Rule-based fallback
# ---------------------------------------------------------------------------
def test_rule_based_review_finds_mock_patterns_and_verifies_clean(rep):
    ev = A.build_evidence(rep)
    r = A.rule_based_review(ev)
    titles = {s["title"] for s in r["linked_signals"]}
    assert "Sales may be booked ahead of cash" in titles          # receivables +56% vs revenue +20%
    assert "Profit is not converting into cash" in titles         # CFO/PAT 0.43x
    assert "Earnings-manipulation profile" in titles              # M -1.38 > -1.78
    assert A.verify(r, ev)["clean"]
    assert "not proof of fraud" in r["memo"]


# ---------------------------------------------------------------------------
# Claude call (mocked)
# ---------------------------------------------------------------------------
def _fake_anthropic(monkeypatch, reply: dict | None = None, stop_reason="end_turn", exc=None):
    sent = {}

    class Messages:
        def create(self, **kw):
            if exc:
                raise exc
            sent.update(kw)
            block = SimpleNamespace(type="text", text=json.dumps(reply))
            return SimpleNamespace(content=[block], stop_reason=stop_reason,
                                   usage=SimpleNamespace(input_tokens=4000, output_tokens=600))

    class Client:
        def __init__(self, api_key):
            sent["api_key"] = api_key
            self.messages = Messages()

    import anthropic
    monkeypatch.setattr(anthropic, "Anthropic", Client)
    return sent


GOOD_REPLY = {
    "verdict": "Hold the loan: receivables grew 56.0% against revenue growth of 20.0%.",
    "memo": "Cash conversion is weak (CFO/PAT 0.43x). Screening signals, not proof of fraud.",
    "decision_challenge": {"agrees": True, "comment": "Supported.", "evidence": ["cews.score"]},
    "linked_signals": [{"title": "Revenue ahead of cash", "severity": "high",
                        "explanation": "Receivables 56.0% vs revenue 20.0%; CFO/PAT 0.43x.",
                        "evidence": ["r.receivables_growth.FY2025", "r.revenue_growth.FY2025", "r.cfo_pat.FY2025"]}],
    "peer_anomalies": [],
    "watchlist": [{"signal": "Cover", "trigger": "Below 1.5x", "evidence": ["t.icr_trigger"]}],
    "due_diligence_questions": [{"question": "Share receivables ageing over 90 days.", "ask": "Management",
                                 "why": "Receivables outgrew revenue.", "evidence": ["r.receivables_growth.FY2025"]}],
}


def test_ai_review_sends_schema_and_verifies(rep, monkeypatch, tmp_log):
    sent = _fake_anthropic(monkeypatch, GOOD_REPLY)
    out = A.ai_review(rep, [], api_key="test-key", model="claude-haiku-5-5")
    assert out["source"] == "AI (claude-haiku-5-5)" and out["error"] is None
    assert sent["model"] == "claude-haiku-5-5" and sent["api_key"] == "test-key"
    fmt = sent["output_config"]["format"]
    assert fmt["type"] == "json_schema" and fmt["schema"] is A.REVIEW_SCHEMA
    assert sent["system"] == A.SYSTEM_PROMPT
    assert "r.receivables_growth.FY2025" in sent["messages"][0]["content"]
    assert out["verification"]["clean"]
    rec = json.loads(tmp_log.read_text(encoding="utf-8").strip().splitlines()[-1])
    assert rec["source"] == out["source"] and rec["input_tokens"] == 4000
    assert "test-key" not in tmp_log.read_text(encoding="utf-8")       # key never logged


def test_ai_review_flags_hallucinated_number(rep, monkeypatch):
    bad = json.loads(json.dumps(GOOD_REPLY))
    bad["memo"] = "Debt rose 47.3% last year."
    _fake_anthropic(monkeypatch, bad)
    out = A.ai_review(rep, [], api_key="k")
    assert out["verification"]["numbers_unverified"] == ["47.3"]


def test_refusal_falls_back_to_rules(rep, monkeypatch):
    _fake_anthropic(monkeypatch, GOOD_REPLY, stop_reason="refusal")
    out = A.ai_review(rep, [], api_key="k")
    assert out["source"] == "rule-based (AI call failed)" and "declined" in out["error"]


def test_api_error_falls_back_to_rules(rep, monkeypatch):
    _fake_anthropic(monkeypatch, exc=RuntimeError("network down"))
    out = A.ai_review(rep, [], api_key="k")
    assert out["source"].startswith("rule-based") and "network down" in out["error"]
    assert out["review"]["linked_signals"]


def test_no_key_uses_rules_and_logs_no_prompt(rep, tmp_log):
    out = A.ai_review(rep, [], api_key=None)
    assert out["source"] == "rule-based"
    rec = json.loads(tmp_log.read_text(encoding="utf-8").strip())
    assert rec["user_prompt"] is None


def test_schema_requires_every_section():
    assert set(A.REVIEW_SCHEMA["required"]) == set(A.REVIEW_SCHEMA["properties"])
    assert A.REVIEW_SCHEMA["additionalProperties"] is False


def test_api_key_resolution_order(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "env-key")
    assert A.resolve_api_key("side-key", "secret-key") == "side-key"
    assert A.resolve_api_key("", "secret-key") == "secret-key"
    assert A.resolve_api_key(None, None) == "env-key"
    monkeypatch.delenv("ANTHROPIC_API_KEY")
    assert A.resolve_api_key(" ", None) is None


def test_comfortable_metrics_are_not_peer_anomalies(rep, peer):
    # Both firms have 9x cover (above the 6x comfort level); make the peer's cover far higher
    import copy
    p2 = copy.deepcopy(peer)
    p2["ratios"].loc["FY2025", "interest_coverage"] = 60.0
    an = {a["key"]: a for a in A.peer_anomalies(rep, [p2])}
    assert an["interest_coverage"]["gap"] == pytest.approx(9.0 - 60.0)
    assert not an["interest_coverage"]["worse"] and not an["interest_coverage"]["anomaly"]


# ---------------------------------------------------------------------------
# Gemini provider (mocked google-genai client)
# ---------------------------------------------------------------------------
def _fake_gemini(monkeypatch, reply: dict | None, finish="STOP", exc=None):
    sent = {}

    class Models:
        def generate_content(self, **kw):
            if exc:
                raise exc
            sent.update(kw)
            return SimpleNamespace(
                text=json.dumps(reply) if reply is not None else None,
                candidates=[SimpleNamespace(finish_reason=finish)],
                usage_metadata=SimpleNamespace(prompt_token_count=4100, candidates_token_count=700))

    class Client:
        def __init__(self, api_key, **kw):
            sent["api_key"] = api_key
            self.models = Models()

    from google import genai
    monkeypatch.setattr(genai, "Client", Client)
    return sent


def test_gemini_review_uses_same_prompt_and_schema(rep, monkeypatch, tmp_log):
    sent = _fake_gemini(monkeypatch, GOOD_REPLY)
    out = A.ai_review(rep, [], api_key="AIza-test", model="gemini-3.5-flash-lite", provider="Gemini")
    assert out["source"] == "AI (gemini-3.5-flash-lite)" and out["error"] is None
    assert sent["model"] == "gemini-3.5-flash-lite" and sent["api_key"] == "AIza-test"
    cfg = sent["config"]
    assert cfg.response_mime_type == "application/json"
    assert cfg.response_json_schema == A.REVIEW_SCHEMA
    assert cfg.system_instruction == A.SYSTEM_PROMPT
    assert sent["contents"] == out["prompt"]
    assert out["verification"]["clean"]
    rec = json.loads(tmp_log.read_text(encoding="utf-8").strip().splitlines()[-1])
    assert rec["provider"] == "Gemini" and rec["input_tokens"] == 4100
    assert "AIza-test" not in tmp_log.read_text(encoding="utf-8")


def test_gemini_empty_reply_falls_back(rep, monkeypatch):
    _fake_gemini(monkeypatch, None, finish="SAFETY")
    out = A.ai_review(rep, [], api_key="k", model="gemini-3.5-flash-lite", provider="Gemini")
    assert out["source"] == "rule-based (AI call failed)" and "SAFETY" in out["error"]


def test_gemini_api_error_falls_back(rep, monkeypatch):
    _fake_gemini(monkeypatch, None, exc=RuntimeError("429 quota exceeded"))
    out = A.ai_review(rep, [], api_key="k", model="gemini-3.5-flash-lite", provider="Gemini")
    assert out["source"].startswith("rule-based") and "quota" in out["error"]


def test_gemini_key_resolution_reads_gemini_env(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setenv("GEMINI_API_KEY", "gem-env")
    assert A.resolve_api_key(None, None, "Gemini") == "gem-env"
    assert A.resolve_api_key(None, None, "Claude") is None          # keys never cross providers
    assert A.resolve_api_key("side", None, "Gemini") == "side"


def test_every_provider_has_a_caller_and_default_model():
    assert set(A.PROVIDERS) == set(A.CALLERS)
    assert all(p["default_model"] for p in A.PROVIDERS.values())


def test_verify_catches_number_cited_against_wrong_fact(rep):
    # 4.4% is the accrual ratio, but the item cites only revenue growth: a right number, wrong citation
    r = _review("x", evidence=("r.revenue_growth.FY2025",))
    r["linked_signals"][0]["explanation"] = "Accruals reached 4.4%."
    v = A.verify(r, A.build_evidence(rep))
    assert v["numbers_unverified"] == []                 # the number exists in the data...
    assert v["numbers_miscited"] == ["4.4 in “t”"]       # ...but not in the cited fact
    assert not v["clean"]


def test_verify_accepts_number_from_cited_fact(rep):
    r = _review("x", evidence=("r.accrual_ratio.FY2025",))
    r["linked_signals"][0]["explanation"] = "Accruals reached 4.4%."
    v = A.verify(r, A.build_evidence(rep))
    assert v["numbers_miscited"] == [] and v["clean"]
