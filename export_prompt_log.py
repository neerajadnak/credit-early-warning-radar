"""Export the AI prompt log for the submission.

Writes, from logs/ai_calls.jsonl and ai_analyst.py:
  deliverables/ai_calls_final_validation.jsonl  the AI calls of the latest validation run
  deliverables/ai_prompts.md                    system prompt, task prompt, output schema,
                                                one worked example and the fact-check summary
Run:  python export_prompt_log.py
"""
import json
import os

import ai_analyst as A
import validation as V

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "deliverables")


def main() -> None:
    recs = [json.loads(line) for line in open(A.LOG_PATH, encoding="utf-8") if line.strip()]
    sample = {t + ".NS" for t, _, _ in V.SAMPLE}
    first = V.SAMPLE[0][0] + ".NS"
    # The latest validation run starts at the last call for the sample's first company
    start = max(i for i, r in enumerate(recs) if r["ticker"] == first)
    final = [r for r in recs[start:] if r["ticker"] in sample and str(r.get("source", "")).startswith("AI")]
    os.makedirs(OUT, exist_ok=True)
    with open(os.path.join(OUT, "ai_calls_final_validation.jsonl"), "w", encoding="utf-8") as fh:
        for r in final:
            fh.write(json.dumps(r, ensure_ascii=False) + "\n")

    example = next((r for r in final if r["ticker"] == "IDEA.NS"), final[0] if final else None)
    clean = sum(r["verification"]["clean"] for r in final)
    lines = [
        "# AI prompts and reliability checks",
        "",
        f"Model: {final[0]['model'] if final else 'n/a'} (Google Gemini, free tier). "
        "Same prompt and schema are used for Claude.",
        "",
        "## System prompt",
        "```text", A.SYSTEM_PROMPT, "```",
        "",
        "## Task prompt (followed by the company's evidence JSON)",
        "```text", A.build_prompt({"company": {}, "decision": {}, "amber_red_flag_ids": [], "peer_tickers": [],
                                    "peer_anomalies": [], "facts": {}}).split("Evidence JSON:")[0].strip(), "```",
        "",
        "## Output schema (enforced by the API)",
        "```json", json.dumps(A.REVIEW_SCHEMA, indent=2), "```",
        "",
        "## How reliability is checked",
        "Python checks every review against the evidence pack (ai_analyst.verify):",
        "1. Every number in the text must exist in the computed data.",
        "2. Every number inside an item must match one of the facts that item cites.",
        "3. Every cited fact ID must exist.",
        "4. Every item must cite at least one fact.",
        "",
        f"Latest validation run: {len(final)} reviews, {clean} passed every check, average score "
        f"{(sum(r['verification']['score'] for r in final) / len(final)) if final else 0:.1f}%.",
        "",
        "| Ticker | Fact-check score | Numbers | Not in data | Wrong citation | Invalid IDs |",
        "|---|---|---|---|---|---|",
    ]
    for r in final:
        v = r["verification"]
        lines.append(f"| {r['ticker']} | {v['score']}% | {v['numbers_total']} | {len(v['numbers_unverified'])} | "
                     f"{len(v.get('numbers_miscited', []))} | {len(v['refs_invalid'])} |")
    if example:
        lines += ["", f"## Worked example: {example['ticker']}", "",
                  "Review returned by the model:", "```json",
                  json.dumps(example["response"], indent=2, ensure_ascii=False), "```",
                  "", "Fact-check result:", "```json", json.dumps(example["verification"], indent=2, ensure_ascii=False),
                  "```"]
    with open(os.path.join(OUT, "ai_prompts.md"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    print(f"exported {len(final)} calls; {clean} clean")


if __name__ == "__main__":
    main()
