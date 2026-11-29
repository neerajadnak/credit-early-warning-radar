"""Data and calculation workbook (Excel) for the Credit early-warning radar.

Rebuilds the important calculations as live Excel formulas so they can be
verified independently of the Python code:

  Read me      purpose, sources, colour legend, sheet guide
  Assumptions  CEWS anchors and weights, decision bands, hard-trigger thresholds
  Line items   statement data in crore of the reporting currency (inputs)
  Ratios       credit and forensic ratios as formulas on Line items, with a
               check against the Python engine's value
  CEWS         every metric's 0-100 risk, pillar scores, the weighted CEWS, the
               score band, hard triggers and the final decision, all as formulas
  Flags        the 15 forensic red-flag checks per company (engine output)
  Validation   the Step 8 validation sample (validation/results.csv)

Run:  python workbook.py [TICKER ...]   (default: the validation sample)
      -> deliverables/credit_radar_workbook.xlsx
The dashboard uses build_workbook() for its download button.
"""
from __future__ import annotations

import io
import math
import os
import sys
from datetime import date

import pandas as pd
from openpyxl import Workbook
from openpyxl.comments import Comment
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

import forensics as F

FONT = "Arial"
BLUE, BLACK, GREEN = "0000FF", "000000", "008000"
HEAD_FILL = PatternFill("solid", fgColor="1E2B3A")
BAND_FILL = PatternFill("solid", fgColor="F4F6F8")
KEY_FILL = PatternFill("solid", fgColor="FFFF00")
THIN = Border(bottom=Side(style="thin", color="D0D5DB"))
CRORE = "#,##0.0;(#,##0.0);-"
RATIO = "0.00;(0.00);-"
SCORE = "0.0;(0.0);0.0"

# Line items written to the sheet (engine key, label). Derived rows are formulas.
INPUT_ITEMS = [
    ("revenue", "Revenue"), ("cogs", "Cost of revenue"), ("gross_profit", "Gross profit"),
    ("operating_income", "Operating income (core)"), ("ebit", "EBIT"), ("pretax_income", "Profit before tax"),
    ("net_income", "Net income (PAT)"), ("unusual_items", "Total unusual items"),
    ("interest_expense", "Interest expense"), ("depreciation", "Depreciation"),
    ("total_assets", "Total assets"), ("current_assets", "Current assets"),
    ("current_liabilities", "Current liabilities"), ("receivables", "Receivables"), ("inventory", "Inventory"),
    ("cash", "Cash"), ("st_investments", "Short-term investments"), ("total_debt", "Total debt"),
    ("long_term_debt", "Long-term debt"), ("equity", "Shareholders' equity"),
    ("retained_earnings", "Retained earnings"), ("total_liabilities", "Total liabilities"),
    ("cfo", "Operating cash flow (CFO)"), ("capex", "Capex (negative = spend)"),
]
DERIVED_ITEMS = [
    ("core_ebit", "Core EBIT", "IF(ISNUMBER({operating_income}),{operating_income},{ebit})"),
    ("ebitda", "Core EBITDA", "IF(COUNT({core_ebit},{depreciation})<2,\"\",{core_ebit}+{depreciation})"),
    ("net_debt", "Net debt", "IF(ISNUMBER({total_debt}),{total_debt}-N({cash})-N({st_investments}),\"\")"),
    ("fcf", "Free cash flow", "IF(COUNT({cfo},{capex})<2,\"\",{cfo}+{capex})"),
    ("other_income", "Non-operating income (EBIT - core)",
     "IF(COUNT({ebit},{operating_income})<2,\"\",{ebit}-{operating_income})"),
]

# Ratios as Excel formulas. {x} = this year's line item, {x_p} = prior year's.
RATIO_FORMULAS = [
    ("revenue_growth", "Revenue growth (%)", "IF(AND(ISNUMBER({revenue}),N({revenue_p})>0),({revenue}/{revenue_p}-1)*100,\"\")", True),
    ("receivables_growth", "Receivables growth (%)",
     "IF(AND(ISNUMBER({receivables}),N({receivables_p})>0),({receivables}/{receivables_p}-1)*100,\"\")", True),
    ("debtor_days", "Debtor days", "IF(COUNT({receivables},{revenue})<2,\"\",{receivables}/{revenue}*365)", False),
    ("core_operating_margin", "Core operating margin (%)",
     "IF(COUNT({operating_income},{revenue})<2,\"\",{operating_income}/{revenue}*100)", False),
    ("cfo_pat", "CFO/PAT (x)", "IF(N({net_income})>0,{cfo}/{net_income},\"\")", False),
    ("accrual_ratio", "Accrual ratio (%)",
     "IF(COUNT({net_income},{cfo},{total_assets})<3,\"\",({net_income}-{cfo})/IF(ISNUMBER({total_assets_p}),"
     "AVERAGE({total_assets},{total_assets_p}),{total_assets})*100)", False),
    ("other_income_pct_pbt", "Non-operating income % of PBT",
     "IF(AND(ISNUMBER({other_income}),N({pretax_income})>0),{other_income}/{pretax_income}*100,\"\")", False),
    ("debt_growth", "Debt growth (%)", "IF(AND(ISNUMBER({total_debt}),N({total_debt_p})>0),({total_debt}/{total_debt_p}-1)*100,\"\")", True),
    ("asset_growth", "Asset growth (%)", "IF(AND(ISNUMBER({total_assets}),N({total_assets_p})>0),({total_assets}/{total_assets_p}-1)*100,\"\")", True),
    ("current_ratio", "Current ratio (x)",
     "IF(OR(COUNT({current_assets},{current_liabilities})<2,N({current_liabilities})=0),\"\",{current_assets}/{current_liabilities})", False),
    ("debt_equity", "Debt/equity (x)", "IF(OR(COUNT({total_debt},{equity})<2,N({equity})=0),\"\",{total_debt}/{equity})", False),
    ("interest_coverage", "Interest coverage, core (x)",
     "IF(OR(COUNT({core_ebit},{interest_expense})<2,N({interest_expense})=0),\"\",{core_ebit}/{interest_expense})", False),
    ("net_debt_ebitda", "Net debt/EBITDA (x)",
     "IF(AND(ISNUMBER({net_debt}),N({ebitda})>0),{net_debt}/{ebitda},\"\")", False),
    ("cfo_to_debt", "CFO/total debt (x)", "IF(OR(COUNT({cfo},{total_debt})<2,N({total_debt})=0),\"\",{cfo}/{total_debt})", False),
]
# CEWS metrics whose value links to a Ratios cell for the latest year
RATIO_LINKED = {"interest_coverage", "net_debt_ebitda", "cfo_to_debt", "accrual_ratio", "debt_equity",
                "current_ratio", "other_income_pct_pbt", "revenue_growth"}


def _font(color=BLACK, bold=False, size=10, italic=False):
    return Font(name=FONT, color=color, bold=bold, size=size, italic=italic)


def _num(v):
    v = F._num(v)
    return v if F._ok(v) else None


def _header(ws, row, labels, widths=None):
    for c, lab in enumerate(labels, 1):
        cell = ws.cell(row=row, column=c, value=lab)
        cell.font = Font(name=FONT, color="FFFFFF", bold=True, size=10)
        cell.fill = HEAD_FILL
        cell.alignment = Alignment(vertical="center", wrap_text=True)
    if widths:
        for c, w in enumerate(widths, 1):
            ws.column_dimensions[get_column_letter(c)].width = w


def _title(ws, text, note):
    ws["A1"] = text
    ws["A1"].font = _font(bold=True, size=14)
    ws["A2"] = note
    ws["A2"].font = _font(italic=True, color="5B6775")


# ---------------------------------------------------------------------------
def _assumptions(wb) -> dict:
    """Write anchors, bands and triggers; return cell addresses for formulas."""
    ws = wb.create_sheet("Assumptions")
    _title(ws, "Assumptions", "Blue cells are inputs. Change an anchor, weight, band or trigger and the CEWS sheet "
                              "recalculates. Values mirror CEWS_CONFIG in forensics.py.")
    _header(ws, 4, ["Pillar", "Metric key", "Metric", "Good (risk 0)", "Bad (risk 100)", "Pillar weight"],
            [26, 26, 44, 14, 14, 14])
    ref, r = {"metric": {}, "weight": {}}, 5
    for pname, p in F.CEWS_CONFIG["pillars"].items():
        first = True
        for key, m in p["metrics"].items():
            ws.cell(r, 1, pname).font = _font()
            ws.cell(r, 2, key).font = _font()
            ws.cell(r, 3, m["label"]).font = _font()
            for c, v in ((4, m["good"]), (5, m["bad"])):
                cell = ws.cell(r, c, v)
                cell.font = _font(BLUE)
                cell.number_format = "0.00"
            if first:
                cell = ws.cell(r, 6, p["weight"])
                cell.font = _font(BLUE)
                cell.number_format = "0%"
                cell.fill = KEY_FILL
                ref["weight"][pname] = f"Assumptions!$F${r}"
                first = False
            ref["metric"][key] = (f"Assumptions!$D${r}", f"Assumptions!$E${r}")
            r += 1
    ws.cell(r, 5, "Weights total").font = _font(bold=True)
    c = ws.cell(r, 6, f"=SUM(F5:F{r - 1})")
    c.font = _font(bold=True)
    c.number_format = "0%"

    r += 2
    _header(ws, r, ["Decision band", "CEWS below", "Level", "Decision", "Action"])
    ws.column_dimensions["D"].width = 30
    ref["band"] = []
    for i, (ub, dec, act) in enumerate(F.CEWS_CONFIG["bands"]):
        r += 1
        ws.cell(r, 1, f"Band {i}").font = _font()
        cell = ws.cell(r, 2, ub if math.isfinite(ub) else 999)
        cell.font = _font(BLUE)
        ws.cell(r, 3, i).font = _font()
        ws.cell(r, 4, dec).font = _font()
        ws.cell(r, 5, act).font = _font()
        ref["band"].append(f"Assumptions!$B${r}")
    ref["decisions"] = f"Assumptions!$D${r - 3}:$D${r}"
    ws.cell(r, 2).comment = Comment("Open-ended top band; 999 stands for 'no upper limit'.", "workbook.py")

    r += 2
    _header(ws, r, ["Hard trigger", "Threshold", "Sets level at least", "Rule"])
    trg = F.CEWS_CONFIG["triggers"]
    rows = [
        ("icr_min", trg["icr_min"], 2, "Interest coverage below threshold"),
        ("z2_distress", trg["z2_distress"], 3, "Altman Z'' below threshold AND coverage below icr_distress"),
        ("icr_distress", trg["icr_distress"], 3, "(used with z2_distress)"),
        ("m_red", trg["m_red"], 2, "M-Score above threshold AND cumulative CFO/PAT below cum_cfo_pat_min"),
        ("cum_cfo_pat_min", trg["cum_cfo_pat_min"], 2, "(used with m_red)"),
        ("cfo_negative", 0, 2, "Latest CFO below 0 AND no year with positive FCF"),
    ]
    ref["trigger"] = {}
    for key, v, lvl, rule in rows:
        r += 1
        ws.cell(r, 1, key).font = _font()
        cell = ws.cell(r, 2, v)
        cell.font = _font(BLUE)
        ws.cell(r, 3, lvl).font = _font()
        ws.cell(r, 4, rule).font = _font()
        ref["trigger"][key] = f"Assumptions!$B${r}"
    ws.freeze_panes = "A5"
    return ref


def _line_items(wb, reports, years) -> dict:
    ws = wb.create_sheet("Line items")
    _title(ws, "Line items", "Crore of each company's reporting currency (INR; Infosys reports in USD). Source: Yahoo "
                             "Finance annual statements via yfinance, mapped by forensics.py. Blue = data; black = formula.")
    _header(ws, 4, ["Ticker", "Currency", "Item key", "Item"] + years, [14, 9, 18, 34] + [13] * len(years))
    pos, r = {}, 5
    ycol = {y: get_column_letter(5 + i) for i, y in enumerate(years)}
    for rep in reports:
        it = rep["items"]
        rows = {}
        for key, label in INPUT_ITEMS + [(k, lab) for k, lab, _ in DERIVED_ITEMS]:
            rows[key] = r
            r += 1
        for key, label in INPUT_ITEMS:
            row = rows[key]
            for c, v in enumerate((rep["ticker"], rep["currency"], key, label), 1):
                ws.cell(row, c, v).font = _font()
            for y in years:
                if y in it.index:
                    v = _num(it.loc[y, key])
                    if v is not None:
                        cell = ws[f"{ycol[y]}{row}"]
                        cell.value = v / 1e7
                        cell.font = _font(BLUE)
                        cell.number_format = CRORE
        for key, label, tmpl in DERIVED_ITEMS:
            row = rows[key]
            for c, v in enumerate((rep["ticker"], rep["currency"], key, label), 1):
                ws.cell(row, c, v).font = _font(bold=True)
            for y in years:
                if y not in it.index:
                    continue
                refs = {k: f"{ycol[y]}{rows[k]}" for k in rows}
                cell = ws[f"{ycol[y]}{row}"]
                cell.value = "=" + tmpl.format(**refs)
                cell.font = _font()
                cell.number_format = CRORE
        for c in range(1, 5 + len(years)):
            ws.cell(r - 1, c).border = THIN
        pos[rep["ticker"]] = rows
        r += 1  # blank row between companies
    ws.freeze_panes = "E5"
    return {"rows": pos, "ycol": ycol}


def _ratios(wb, reports, years, li) -> dict:
    ws = wb.create_sheet("Ratios")
    _title(ws, "Ratios", "Every cell is a formula on 'Line items' (green references). 'Engine' is the Python value for "
                         "the latest year; 'Match' confirms the two agree.")
    _header(ws, 4, ["Ticker", "Ratio key", "Ratio"] + years + ["Engine (latest)", "Match"],
            [14, 22, 32] + [12] * len(years) + [14, 9])
    ycol = {y: get_column_letter(4 + i) for i, y in enumerate(years)}
    eng_col, match_col = get_column_letter(4 + len(years)), get_column_letter(5 + len(years))
    pos, r = {}, 5
    for rep in reports:
        rows_li, its = li["rows"][rep["ticker"]], rep["items"]
        latest = rep["years"][-1]
        pos[rep["ticker"]] = {}
        for key, label, tmpl, needs_prior in RATIO_FORMULAS:
            ws.cell(r, 1, rep["ticker"]).font = _font()
            ws.cell(r, 2, key).font = _font()
            ws.cell(r, 3, label).font = _font()
            for i, y in enumerate(years):
                if y not in its.index:
                    continue
                prior = years[i - 1] if i > 0 and years[i - 1] in its.index else None
                if needs_prior and prior is None:
                    continue
                refs = {}
                for k, row in rows_li.items():
                    refs[k] = f"'Line items'!{li['ycol'][y]}{row}"
                    refs[k + "_p"] = f"'Line items'!{li['ycol'][prior]}{row}" if prior else '""'
                cell = ws[f"{ycol[y]}{r}"]
                cell.value = "=" + tmpl.format(**refs)
                cell.font = _font(GREEN)
                cell.number_format = RATIO
            ev = _num(rep["ratios"].loc[latest, key])
            ec = ws[f"{eng_col}{r}"]
            ec.value = ev
            ec.font = _font(BLUE)
            ec.number_format = RATIO
            f_ref = f"{ycol[latest]}{r}"
            mc = ws[f"{match_col}{r}"]
            mc.value = (f'=IF(AND(ISNUMBER({f_ref}),ISNUMBER({eng_col}{r})),IF(ABS({f_ref}-{eng_col}{r})<0.01,"✓","check"),'
                        f'IF(AND(NOT(ISNUMBER({f_ref})),NOT(ISNUMBER({eng_col}{r}))),"✓","check"))')
            mc.font = _font()
            pos[rep["ticker"]][key] = f"Ratios!{f_ref}"
            r += 1
        r += 1
    ws.freeze_panes = "D5"
    return pos


def _cews(wb, reports, asm, li, ratio_pos):
    ws = wb.create_sheet("CEWS")
    _title(ws, "Credit Early-Warning Score", "Risk = MAX(0, MIN(1, (value - good) / (bad - good))) x 100. A blue "
                                             "'Risk override' covers special cases (debt-free, net cash, negative equity, PAT <= 0). "
                                             "Pillar = average of its metrics; CEWS = weighted average of available pillars.")
    _header(ws, 4, ["Ticker", "Pillar", "Metric", "Value", "Risk override", "Good", "Bad", "Risk 0-100",
                    "Engine risk", "Match", "Note"], [14, 24, 40, 12, 12, 10, 10, 12, 12, 9, 40])
    r = 5
    for rep in reports:
        cr = rep["credit"]
        if not cr["applicable"]:
            ws.cell(r, 1, rep["ticker"]).font = _font()
            ws.cell(r, 3, cr["reason"]).font = _font(italic=True)
            r += 2
            continue
        latest = cr["latest"]
        tk = rep["ticker"]
        ycol = li["ycol"][rep["years"][-1]]
        metric_row, pillar_rows = {}, {}
        for pname, p in latest["pillars"].items():
            first = r
            for x in p["metrics"]:
                key = x["key"]
                good, bad = asm["metric"][key]
                ws.cell(r, 1, tk).font = _font()
                ws.cell(r, 2, pname).font = _font()
                ws.cell(r, 3, x["metric"]).font = _font()
                special = not F._ok(x["value"]) or x["display"] in (
                    "Debt-free", "Net cash", "No interest cost", "Negative equity", "EBITDA ≤ 0", "PAT ≤ 0")
                vc = ws.cell(r, 4)
                if special:
                    vc.value = x["display"]
                    vc.font = _font(BLUE)
                    if F._ok(x["risk"]):
                        oc = ws.cell(r, 5, round(x["risk"], 4))
                        oc.font = _font(BLUE)
                        oc.number_format = SCORE
                        ws.cell(r, 11, f"Special case from engine: {x['display']}").font = _font(italic=True)
                elif key in RATIO_LINKED:
                    vc.value = f"={ratio_pos[tk][key]}"
                    vc.font = _font(GREEN)
                elif key == "debt_minus_asset_growth":
                    vc.value = f"={ratio_pos[tk]['debt_growth']}-{ratio_pos[tk]['asset_growth']}"
                    vc.font = _font(GREEN)
                elif key == "rec_minus_rev_growth":
                    vc.value = f"={ratio_pos[tk]['receivables_growth']}-{ratio_pos[tk]['revenue_growth']}"
                    vc.font = _font(GREEN)
                else:
                    vc.value = round(float(x["value"]), 6)
                    vc.font = _font(BLUE)
                    ws.cell(r, 11, "From forensics.py (multi-year or model output)").font = _font(italic=True)
                if not special or not isinstance(vc.value, str) or vc.value.startswith("="):
                    vc.number_format = RATIO
                for c, v in ((6, f"={good}"), (7, f"={bad}")):
                    cell = ws.cell(r, c, v)
                    cell.font = _font(GREEN)
                    cell.number_format = "0.00"
                rc = ws.cell(r, 8, f"=IF(ISNUMBER(E{r}),E{r},IF(ISNUMBER(D{r}),MAX(0,MIN(1,(D{r}-F{r})/(G{r}-F{r})))*100,\"\"))")
                rc.font = _font(bold=True)
                rc.number_format = SCORE
                ec = ws.cell(r, 9, round(x["risk"], 4) if F._ok(x["risk"]) else None)
                ec.font = _font(BLUE)
                ec.number_format = SCORE
                ws.cell(r, 10, f'=IF(AND(ISNUMBER(H{r}),ISNUMBER(I{r})),IF(ABS(H{r}-I{r})<0.05,"✓","check"),'
                               f'IF(AND(NOT(ISNUMBER(H{r})),NOT(ISNUMBER(I{r}))),"✓","check"))').font = _font()
                metric_row[key] = r
                r += 1
            pillar_rows[pname] = (first, r - 1)

        # Pillars and the weighted score
        r += 1
        for c, lab in {1: tk, 2: "Pillar", 3: "Score", 4: "Weight", 5: "Available", 6: "Weighted",
                       8: "Engine score", 9: "Match"}.items():
            ws.cell(r, c, lab)
        for c in range(1, 11):
            ws.cell(r, c).font = _font(bold=True)
            ws.cell(r, c).fill = BAND_FILL
        r += 1
        p_first = r
        for pname, (a, b) in pillar_rows.items():
            ws.cell(r, 2, pname).font = _font()
            sc = ws.cell(r, 3, f'=IFERROR(AVERAGE(H{a}:H{b}),"")')
            sc.number_format = SCORE
            wc = ws.cell(r, 4, f"={asm['weight'][pname]}")
            wc.font = _font(GREEN)
            wc.number_format = "0%"
            ws.cell(r, 5, f'=IF(ISNUMBER(C{r}),1,0)').font = _font()
            wt = ws.cell(r, 6, f'=IF(ISNUMBER(C{r}),C{r}*D{r},0)')
            wt.number_format = SCORE
            eng = latest["pillars"][pname]["score"]
            ec = ws.cell(r, 8, round(eng, 4) if F._ok(eng) else None)
            ec.font = _font(BLUE)
            ec.number_format = SCORE
            ws.cell(r, 9, f'=IF(AND(ISNUMBER(C{r}),ISNUMBER(H{r})),IF(ABS(C{r}-H{r})<0.05,"✓","check"),'
                          f'IF(AND(NOT(ISNUMBER(C{r})),NOT(ISNUMBER(H{r}))),"✓","check"))')
            r += 1
        p_last = r - 1
        ws.cell(r, 2, "CEWS (0-100, higher = riskier)").font = _font(bold=True)
        cews = ws.cell(r, 3, f"=SUM(F{p_first}:F{p_last})/SUMPRODUCT(D{p_first}:D{p_last},E{p_first}:E{p_last})")
        cews.font = _font(bold=True)
        cews.number_format = SCORE
        cews.fill = KEY_FILL
        ec = ws.cell(r, 8, latest["score"])
        ec.font = _font(BLUE)
        ec.number_format = SCORE
        ws.cell(r, 9, f'=IF(ABS(ROUND(C{r},1)-H{r})<0.05,"✓","check")')
        cews_cell = f"C{r}"
        r += 1

        # Decision: score band, hard triggers, final level
        b = asm["band"]
        ws.cell(r, 2, "Score band level (0-3)").font = _font()
        ws.cell(r, 3, f"=IF({cews_cell}<{b[0]},0,IF({cews_cell}<{b[1]},1,IF({cews_cell}<{b[2]},2,3)))")
        ws.cell(r, 8, cr["decision"]["score_level"]).font = _font(BLUE)
        ws.cell(r, 9, f'=IF(C{r}=H{r},"✓","check")')
        band_cell = f"C{r}"
        r += 1
        t = asm["trigger"]
        icr = f"D{metric_row['interest_coverage']}"
        z2 = f"D{metric_row['altman_z2']}"
        m = f"D{metric_row['m_score']}"
        ccp = f"D{metric_row['cum_cfo_pat']}"
        fcfs = f"D{metric_row['fcf_positive_share']}"
        cfo = f"'Line items'!{ycol}{li['rows'][tk]['cfo']}"
        trig = (f"MAX({band_cell},"
                f"IF(AND(ISNUMBER({icr}),{icr}<{t['icr_min']}),2,0),"
                f"IF(AND(ISNUMBER({z2}),{z2}<{t['z2_distress']},ISNUMBER({icr}),{icr}<{t['icr_distress']}),3,0),"
                f"IF(AND(ISNUMBER({m}),{m}>{t['m_red']},ISNUMBER({ccp}),{ccp}<{t['cum_cfo_pat_min']}),2,0),"
                f"IF(AND(ISNUMBER({cfo}),{cfo}<{t['cfo_negative']},ISNUMBER({fcfs}),{fcfs}=0),2,0))")
        ws.cell(r, 2, "Final level after hard triggers").font = _font()
        ws.cell(r, 3, "=" + trig)
        ws.cell(r, 8, cr["decision"]["level"]).font = _font(BLUE)
        ws.cell(r, 9, f'=IF(C{r}=H{r},"✓","check")')
        level_cell = f"C{r}"
        r += 1
        ws.cell(r, 2, "Lending decision").font = _font(bold=True)
        dc = ws.cell(r, 3, f"=INDEX({asm['decisions']},{level_cell}+1)")
        dc.font = _font(bold=True)
        dc.fill = KEY_FILL
        ws.cell(r, 8, cr["decision"]["decision"]).font = _font(BLUE)
        ws.cell(r, 9, f'=IF(C{r}=H{r},"✓","check")')
        if cr["decision"]["triggers"]:
            ws.cell(r, 11, "Triggers: " + " | ".join(cr["decision"]["triggers"])).font = _font(italic=True)
        for c in range(1, 12):
            ws.cell(r, c).border = THIN
        r += 3
    ws.freeze_panes = "D5"


def _flags(wb, reports):
    ws = wb.create_sheet("Flags")
    _title(ws, "Forensic red-flag checks", "Engine output (forensics.build_flags); thresholds in THRESHOLDS in forensics.py.")
    _header(ws, 4, ["Ticker", "Area", "Check", "Value", "Status", "What it means"], [14, 22, 46, 14, 9, 80])
    r = 5
    for rep in reports:
        for f in rep["flags"]:
            for c, k in enumerate(("area", "check", "value", "status", "meaning"), 2):
                ws.cell(r, c, f[k]).font = _font()
            ws.cell(r, 1, rep["ticker"]).font = _font()
            r += 1
        r += 1
    ws.freeze_panes = "A5"


def _validation(wb, path):
    if not os.path.exists(path):
        return
    df = pd.read_csv(path)
    ws = wb.create_sheet("Validation")
    _title(ws, "Validation sample (Step 8)", "From validation.py; labels are based on widely reported events and should "
                                              "be confirmed against rating-agency history. See validation/summary.md for AUCs.")
    cols = [c for c in ["group", "ticker", "name", "basis", "cews", "cews_first", "trend", "decision", "triggers",
                        "top_driver", "altman_z2", "m_score", "piotroski", "flag_score", "interest_cover",
                        "ai_fact_check", "ai_clean", "status"] if c in df.columns]
    _header(ws, 4, cols, [12 if c not in ("name", "basis", "decision", "top_driver", "status") else 30 for c in cols])
    for i, row in enumerate(df[cols].itertuples(index=False), 5):
        for c, v in enumerate(row, 1):
            v = None if (isinstance(v, float) and math.isnan(v)) else v
            cell = ws.cell(i, c, v)
            cell.font = _font()
            if isinstance(v, float):
                cell.number_format = "0.00"
    ws.freeze_panes = "C5"


def _readme(wb, reports):
    ws = wb.active
    ws.title = "Read me"
    ws.column_dimensions["A"].width = 26
    ws.column_dimensions["B"].width = 110
    rows = [
        ("Credit early-warning radar: data and calculation workbook", None),
        ("Built", date.today().isoformat()),
        ("Companies", ", ".join(r["ticker"] for r in reports)),
        ("Data source", "Yahoo Finance annual statements (about 4 years) fetched with yfinance; line items mapped "
                        "with fallback labels in forensics.py. Amounts in crore of the reporting currency."),
        ("Purpose", "Lets anyone re-check the key calculations without running Python: ratios and the whole Credit "
                    "Early-Warning Score are live Excel formulas, each next to the Python engine's value and a Match column."),
        ("", ""),
        ("Colour legend", "Blue text = input data or engine output · Black = formula · Green = formula linking another "
                          "sheet · Yellow fill = key result or key assumption"),
        ("Units", "Percent ratios are stored in percentage points (4.4 means 4.4%) to match the CEWS anchors."),
        ("", ""),
        ("Assumptions", "CEWS anchors (good = risk 0, bad = risk 100), pillar weights, decision bands, hard triggers."),
        ("Line items", "Statement data (blue) and derived items as formulas: core EBIT, core EBITDA, net debt, FCF, "
                       "non-operating income."),
        ("Ratios", "Credit and forensic ratios as formulas on Line items, checked against the engine."),
        ("CEWS", "Per metric: value, 0-100 risk, engine risk, Match. Then pillar scores, CEWS, score band, hard "
                 "triggers and the final lending decision, all as formulas."),
        ("Flags", "The 15 forensic red-flag checks per company (engine output)."),
        ("Validation", "Step 8 sample: stressed vs clean companies (if validation/results.csv exists)."),
        ("", ""),
        ("Not in this workbook", "Beneish M-Score, Altman Z'' and Piotroski are entered as engine values (their formulas "
                                 "are in forensics.py and the report); AI reviews are in logs/ai_calls.jsonl."),
        ("Caveat", "Screening signals from public data, not proof of fraud or a credit rating."),
    ]
    for i, (a, b) in enumerate(rows, 1):
        ws.cell(i, 1, a).font = _font(bold=True, size=14 if i == 1 else 10)
        if b is not None:
            c = ws.cell(i, 2, b)
            c.font = _font()
            c.alignment = Alignment(wrap_text=True, vertical="top")


def build_workbook(reports: list[dict], validation_csv: str | None = None) -> bytes:
    """Return the .xlsx bytes for the given analysed reports."""
    years = sorted({y for r in reports for y in r["years"]})
    wb = Workbook()
    _readme(wb, reports)
    asm = _assumptions(wb)
    li = _line_items(wb, reports, years)
    ratio_pos = _ratios(wb, reports, years, li)
    _cews(wb, reports, asm, li, ratio_pos)
    _flags(wb, reports)
    if validation_csv:
        _validation(wb, validation_csv)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def main(tickers: list[str]) -> None:
    if not tickers:
        import validation
        tickers = [t for t, _, _ in validation.SAMPLE]
    reports = []
    for t in tickers:
        try:
            reports.append(F.analyse_ticker(t))
            print("ok  ", t)
        except F.DataError as e:
            print("skip", t, "-", str(e)[:60])
    here = os.path.dirname(os.path.abspath(__file__))
    out_dir = os.path.join(here, "deliverables")
    os.makedirs(out_dir, exist_ok=True)
    path = os.path.join(out_dir, "credit_radar_workbook.xlsx")
    with open(path, "wb") as fh:
        fh.write(build_workbook(reports, os.path.join(here, "validation", "results.csv")))
    print("wrote", path)


if __name__ == "__main__":
    main(sys.argv[1:])
