"""Credit committee memo (Word .docx) for the Credit early-warning radar.

build_memo(report, review, stress, sweep) -> bytes. Every number comes from the
engine (forensics.py) or the fact-checked AI review (ai_analyst.py).
"""
from __future__ import annotations

import io
from datetime import date

from docx import Document
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor

import forensics as F

AUTHOR = "Made by Adnak Neeraj Pramod (M62B-25)"
INK = RGBColor(0x1E, 0x2B, 0x3A)
MUTED = RGBColor(0x5B, 0x67, 0x75)
BAND_RGB = [RGBColor(0x2E, 0x7D, 0x4F), RGBColor(0x2F, 0x6F, 0x73), RGBColor(0xB7, 0x79, 0x1F), RGBColor(0xB0, 0x3A, 0x2E)]
HEAD_FILL = "1E2B3A"


def _crore(v: float, fx: float) -> str:
    v = F._num(v)
    if not F._ok(v):
        return "n/a"
    return f"₹{v * fx / 1e7:,.0f} cr"


def _shade(cell, hex_fill: str) -> None:
    tc_pr = cell._tc.get_or_add_tcPr()
    shd = OxmlElement("w:shd")
    shd.set(qn("w:val"), "clear")
    shd.set(qn("w:color"), "auto")
    shd.set(qn("w:fill"), hex_fill)
    tc_pr.append(shd)


def _table(doc, header: list[str], rows: list[list[str]], widths: list[float] | None = None):
    t = doc.add_table(rows=1, cols=len(header))
    t.style = "Table Grid"
    t.alignment = WD_TABLE_ALIGNMENT.LEFT
    for i, h in enumerate(header):
        cell = t.rows[0].cells[i]
        cell.text = ""
        run = cell.paragraphs[0].add_run(h)
        run.bold = True
        run.font.color.rgb = RGBColor(0xFF, 0xFF, 0xFF)
        _shade(cell, HEAD_FILL)
    for r in rows:
        cells = t.add_row().cells
        for i, v in enumerate(r):
            cells[i].text = str(v)
    if widths:
        for row in t.rows:
            for i, w in enumerate(widths):
                row.cells[i].width = Cm(w)
    for row in t.rows:
        for cell in row.cells:
            for p in cell.paragraphs:
                p.paragraph_format.space_after = Pt(0)
                for run in p.runs:
                    run.font.size = Pt(9)
    doc.add_paragraph()
    return t


def _bullets(doc, items: list[str]) -> None:
    if not items:
        doc.add_paragraph("None.")
    for it in items:
        doc.add_paragraph(it, style="List Bullet")


def _heading(doc, text: str) -> None:
    h = doc.add_heading(text, level=2)
    for run in h.runs:
        run.font.color.rgb = INK
        run.font.size = Pt(12)


def build_memo(report: dict, review: dict | None = None, stress: dict | None = None,
               sweep: dict | None = None) -> bytes:
    doc = Document()
    sec = doc.sections[0]
    sec.page_height, sec.page_width = Cm(29.7), Cm(21.0)
    for side in ("left_margin", "right_margin", "top_margin", "bottom_margin"):
        setattr(sec, side, Cm(2))
    normal = doc.styles["Normal"]
    normal.font.name = "Calibri"
    normal.font.size = Pt(10)
    normal.font.color.rgb = INK

    foot = sec.footer.paragraphs[0]
    foot.text = f"{AUTHOR} · Credit early-warning radar · Screening signals from public data, not proof of fraud"
    foot.alignment = WD_ALIGN_PARAGRAPH.CENTER
    for run in foot.runs:
        run.font.size = Pt(8)
        run.font.color.rgb = MUTED

    cr = report["credit"]
    fx = report.get("fx_latest", 1.0)
    it, ratios = report["items"], report["ratios"]
    y = report["years"][-1]
    t = it.iloc[-1]
    rl = ratios.iloc[-1]

    title = doc.add_heading(f"Credit memo: {report['name']}", level=1)
    for run in title.runs:
        run.font.color.rgb = INK
    meta = doc.add_paragraph(f"{report['ticker']} · {report['sector']} / {report['industry']} · "
                             f"Latest year {y} · Prepared {date.today():%d %b %Y}")
    meta.runs[0].font.color.rgb = MUTED

    # Recommendation
    _heading(doc, "Recommendation")
    if cr["applicable"]:
        d = cr["decision"]
        p = doc.add_paragraph()
        r = p.add_run(d["decision"])
        r.bold = True
        r.font.size = Pt(16)
        r.font.color.rgb = BAND_RGB[d["level"]]
        doc.add_paragraph(d["action"])
        override = ""
        if d["level"] > d["score_level"]:
            override = f" The score alone suggests \"{F.CEWS_CONFIG['bands'][d['score_level']][1]}\"; a hard trigger raised it."
        doc.add_paragraph(f"Credit Early-Warning Score (CEWS): {cr['latest']['score']:.1f} / 100 (higher is riskier); "
                          f"trend {cr['trend'].lower()} ({cr['trend_change']:+.1f} points over the scored years).{override}")
        if d["triggers"]:
            doc.add_paragraph("Hard triggers:").runs[0].bold = True
            _bullets(doc, d["triggers"])
    else:
        doc.add_paragraph(f"Not applicable: {cr['reason']}")

    # Snapshot
    _heading(doc, "Financial snapshot")
    _table(doc, ["Measure", y], [
        ["Revenue", _crore(t.revenue, fx)],
        ["Core operating profit (EBIT)", _crore(t.core_ebit, fx)],
        ["Net income (PAT)", _crore(t.net_income, fx)],
        ["Operating cash flow (CFO)", _crore(t.cfo, fx)],
        ["Net debt", _crore(t.net_debt, fx)],
        ["Interest coverage (core EBIT / interest)", F._fmt(rl.interest_coverage, "x")],
        ["Net debt / EBITDA", F._fmt(rl.net_debt_ebitda, "x")],
        ["Debt / equity", F._fmt(rl.debt_equity, "x")],
        ["Current ratio", F._fmt(rl.current_ratio, "x")],
        ["Accrual ratio", F._fmt(rl.accrual_ratio, "pct")],
    ], widths=[9, 5])

    if cr["applicable"]:
        _heading(doc, "CEWS pillars and main risk drivers")
        _table(doc, ["Pillar", "Weight", "Risk (0-100)"],
               [[n, f"{p['weight']:.0%}", f"{p['score']:.0f}" if F._ok(p["score"]) else "n/a"]
                for n, p in cr["latest"]["pillars"].items()], widths=[8, 3, 3])
        _bullets(doc, [f"{x['metric']}: {x['display']} (risk {x['risk']}/100)" for x in d["drivers"]])

    # Forensic flags
    reds = [f for f in report["flags"] if f["status"] in (F.RED, F.AMBER)]
    _heading(doc, "Forensic red flags")
    if reds:
        _table(doc, ["Status", "Check", "Value"], [[f["status"], f["check"], f["value"]] for f in reds],
               widths=[2, 9.5, 3])
    else:
        doc.add_paragraph("No red or amber flags.")

    # Stress test
    if stress and stress.get("applicable"):
        _heading(doc, "Stress test")
        shocks = ", ".join(f"{F.SHOCK_LABELS[k].lower()} {v:+g}" for k, v in stress["shocks"].items() if v) or "none"
        doc.add_paragraph(f"Scenario: {shocks}.")
        b, s_ = stress["base"], stress["stressed"]
        _table(doc, ["Measure", "Base", "Stressed"], [
            ["Decision", b["decision"], s_["decision"]],
            ["CEWS", f"{b['cews']:.1f}", f"{s_['cews']:.1f}"],
            ["Interest coverage", b["metrics"]["interest_coverage"], s_["metrics"]["interest_coverage"]],
            ["Net debt / EBITDA", b["metrics"]["net_debt_ebitda"], s_["metrics"]["net_debt_ebitda"]],
            ["PAT", f"₹{b['pat_cr']:,.0f} cr", f"₹{s_['pat_cr']:,.0f} cr"],
            ["CFO", f"₹{b['cfo_cr']:,.0f} cr", f"₹{s_['cfo_cr']:,.0f} cr"],
        ], widths=[6, 4, 4])
    if sweep and sweep.get("applicable") and sweep.get("rows"):
        bp = sweep["breaking_point"]
        base_dec = F.CEWS_CONFIG["bands"][sweep["base_level"]][1]
        held = sweep.get("held") or {}
        held_txt = (" with " + ", ".join(f"{F.SHOCK_LABELS[k].lower()} {v:+g}" for k, v in held.items()) + " held"
                    if held else "")
        doc.add_paragraph(
            f"Breaking point ({sweep['label'].lower()}{held_txt}): the decision worsens from {base_dec} to "
            f"{bp['decision']} at {bp['value']:g}." if bp else
            f"Breaking point ({sweep['label'].lower()}{held_txt}): none in the tested range; the decision stays "
            f"{base_dec} or better.")

    # Conditions
    if cr["applicable"]:
        _heading(doc, ["Points to monitor", "Suggested conditions", "Suggested conditions",
                       "If the committee still proceeds"][d["level"]])
        _bullets(doc, d["conditions"])

    # AI review
    if review:
        rv, v = review["review"], review["verification"]
        _heading(doc, "Analyst review")
        src = doc.add_paragraph(f"Source: {review['source']} · automatic fact check {v['score']:.0f}% "
                                f"({v['numbers_total'] - len(v['numbers_unverified'])}/{v['numbers_total']} numbers "
                                f"verified against the computed data)")
        src.runs[0].font.color.rgb = MUTED
        doc.add_paragraph(rv["verdict"]).runs[0].bold = True
        doc.add_paragraph(rv["memo"])
        if rv["linked_signals"]:
            doc.add_paragraph("Linked risk signals:").runs[0].bold = True
            _bullets(doc, [f"{s['title']} ({s['severity']}): {s['explanation']}" for s in rv["linked_signals"]])
        if rv["watchlist"]:
            doc.add_paragraph("Early-warning watchlist:").runs[0].bold = True
            _bullets(doc, [f"{w['signal']}: {w['trigger']}" for w in rv["watchlist"]])
        _heading(doc, "Due-diligence questions before sanction")
        for i, q in enumerate(rv["due_diligence_questions"], 1):
            p = doc.add_paragraph(style="List Number")
            p.add_run(q["question"]).bold = True
            p.add_run(f"  (Ask: {q['ask']}. Why: {q['why']})")

    _heading(doc, "Basis and limitations")
    doc.add_paragraph(
        "Based on about four years of annual statements from Yahoo Finance; figures may lag filings and use "
        "Yahoo's line-item definitions. Related-party transactions, auditor opinions, promoter pledges, "
        "contingent liabilities and debt maturities are not covered and must be checked in the annual report. "
        "These are screening signals, not proof of fraud and not a credit rating.")
    end = doc.add_paragraph(AUTHOR)
    end.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    end.runs[0].italic = True
    end.runs[0].font.color.rgb = MUTED

    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()
