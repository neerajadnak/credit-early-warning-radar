"""Tests for render.py: Plotly figures drawn as PNGs, the gauge, and HTML tables."""
import os
import sys

import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import render as RD  # noqa: E402

PNG = b"\x89PNG"
YEARS = ["FY2023", "FY2024", "FY2025", "FY2026"]


def test_grouped_bars_with_labels_reference_line_and_nan():
    fig = go.Figure([go.Bar(x=YEARS, y=[1, None, 3, 4], name="A", text=["1", "", "3", "4"], textposition="outside"),
                     go.Bar(x=YEARS, y=[2, 2, float("nan"), 1], name="B", marker_color=["red"] * 4)])
    fig.add_hline(y=1.5, line_dash="dash", line_color="#B03A2E", annotation_text="trigger")
    fig.update_layout(barmode="group", title="t", height=300)
    assert RD.figure_png(fig)[:4] == PNG


def test_lines_bands_vline_and_numeric_x():
    fig = go.Figure(go.Scatter(x=[0, -10, -20], y=[20, 35, 55], mode="lines+markers+text", text=["a", "b", "c"]))
    fig.add_hrect(y0=0, y1=30, fillcolor="#E8F3EC", line_width=0)
    fig.add_vline(x=-10, line_dash="dash", annotation_text="decision worsens")
    fig.update_xaxes(type="linear")
    fig.update_yaxes(range=[0, 100])
    assert RD.figure_png(fig)[:4] == PNG


def test_secondary_axis_and_horizontal_bars():
    fig = make_subplots(specs=[[{"secondary_y": True}]])
    fig.add_trace(go.Bar(x=YEARS, y=[1, 2, 3, 4], name="bars"), secondary_y=False)
    fig.add_trace(go.Scatter(x=YEARS, y=[10, 9, 8, 12], name="line"), secondary_y=True)
    fig.update_yaxes(title_text="right", secondary_y=True)
    assert RD.figure_png(fig)[:4] == PNG
    h = go.Figure([go.Bar(y=["p1", "p2"], x=[10, 80], orientation="h", name="Base"),
                   go.Bar(y=["p1", "p2"], x=[20, 90], orientation="h", name="Stressed")])
    h.update_yaxes(autorange="reversed")
    h.update_xaxes(range=[0, 100])
    assert RD.figure_png(h)[:4] == PNG


def test_gauge_handles_score_and_missing():
    bands = [(0, 30, "#E8F3EC"), (30, 100, "#F7E6E4")]
    assert RD.gauge_png(22.1, bands, "CEWS")[:4] == PNG
    assert RD.gauge_png(None, bands, "CEWS")[:4] == PNG


def test_img_html_embeds_base64():
    out = RD.img_html(b"\x89PNGdata", alt='a "quoted" title')
    assert out.startswith('<img src="data:image/png;base64,') and "&quot;quoted&quot;" in out


def test_table_html_formats_escapes_and_styles():
    df = pd.DataFrame({"Name": ["<b>x</b>", "y"], "Value": [1.234, float("nan")], "Status": ["Red", "Green"]})
    out = RD.table_html(df, {"Value": "{:.1f}"}, num_cols=["Value"],
                        styles={"Status": lambda v: "color:red" if v == "Red" else ""}, max_height=200)
    assert "&lt;b&gt;x&lt;/b&gt;" in out and "<b>x</b>" not in out      # text is escaped
    assert ">1.2<" in out and ">—<" in out                                # format and missing value
    assert 'class="n"' in out and 'style="color:red"' in out and "max-height:200px" in out


def test_table_html_index_and_callable_format():
    df = pd.DataFrame({"v": [1, 2]}, index=["FY2024", "FY2025"])
    out = RD.table_html(df, {"v": lambda x: f"<{x}>"}, index=True)
    assert "<td>FY2024</td>" in out and "&lt;1&gt;" in out
