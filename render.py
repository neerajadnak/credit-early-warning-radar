"""Network-proof rendering for the dashboard: charts as PNG images, tables as plain HTML.

Streamlit's interactive chart and data-grid components load multi-megabyte JavaScript
files in the browser. Some networks (campus or office firewalls that inspect TLS) cut
those downloads off, leaving "Failed to fetch dynamically imported module" errors. Here
the charts are still built as Plotly figures (pure Python on the server) and drawn with
matplotlib into small PNGs; tables are plain HTML. Nothing large has to reach the browser.

Supported Plotly features (all that app.py uses): vertical and horizontal grouped bars
with per-bar colours, outlines and text labels; lines and markers with dash styles and
point labels; a secondary y-axis; horizontal and vertical reference lines with labels;
shaded horizontal bands; titles, axis titles, ranges and legends.
"""
from __future__ import annotations

import base64
import html
import io
import math

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.patches import Wedge  # noqa: E402

INK, MUTED, GRID = "#1E2B3A", "#8A96A3", "#E6E9ED"
DASH = {"dash": (0, (5, 3)), "dot": (0, (1, 2)), "dashdot": "-.", None: "-", "solid": "-"}
WIDTH_IN, DPI = 8.0, 110
LABEL_BOX = dict(boxstyle="round,pad=0.15", fc="white", ec="none", alpha=0.85)  # keeps line labels legible

plt.rcParams.update({
    "font.family": "DejaVu Sans", "font.size": 9.5, "text.color": INK, "axes.labelcolor": INK,
    "axes.edgecolor": GRID, "xtick.color": INK, "ytick.color": INK, "axes.titlesize": 11,
    "axes.titleweight": "bold", "axes.titlelocation": "left", "axes.titlepad": 10,
})


def _num(v) -> float:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return math.nan
    return f if math.isfinite(f) else math.nan


def _seq(v) -> list:
    return [] if v is None else list(v)


def _png(fig) -> bytes:
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=DPI, bbox_inches="tight", facecolor="white")
    plt.close(fig)
    return buf.getvalue()


def img_html(png: bytes, alt: str = "chart") -> str:
    b64 = base64.b64encode(png).decode("ascii")
    return f'<img src="data:image/png;base64,{b64}" alt="{html.escape(alt)}" style="width:100%;height:auto">'


def _text(obj) -> str | None:
    t = getattr(obj, "text", None) if obj is not None else None
    return t or None


# ---------------------------------------------------------------------------
# Plotly figure -> matplotlib PNG
# ---------------------------------------------------------------------------
def figure_png(pfig) -> bytes:
    lay = pfig.layout
    height_in = (lay.height or 340) / 100
    fig, ax = plt.subplots(figsize=(WIDTH_IN, height_in * 0.95))
    ax.set_facecolor("white")
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    ax2 = None

    traces = list(pfig.data)
    horizontal = any(getattr(t, "orientation", None) == "h" for t in traces)
    linear_x = (lay.xaxis.type == "linear") or (not horizontal and traces and all(
        isinstance(v, (int, float)) for t in traces for v in _seq(t.x)))

    # Category positions (keep first-seen order across traces)
    cats: list = []
    for t in traces:
        for v in _seq(t.y if horizontal else t.x):
            if v not in cats:
                cats.append(v)
    pos = {c: i for i, c in enumerate(cats)}

    bars = [t for t in traces if t.type == "bar"]
    nb = max(len(bars), 1)
    bw = 0.8 / nb
    handles = []

    for i, t in enumerate(bars):
        cat_vals = _seq(t.y if horizontal else t.x)
        vals = [_num(v) for v in _seq(t.x if horizontal else t.y)]
        offs = [pos[c] - 0.4 + bw * (i + 0.5) for c in cat_vals]
        color = t.marker.color if t.marker and t.marker.color is not None else INK
        colors = list(color) if isinstance(color, (list, tuple)) else [color] * len(vals)
        line = t.marker.line if t.marker else None
        edge = list(line.color) if line is not None and isinstance(line.color, (list, tuple)) else None
        kw = {"height": bw} if horizontal else {"width": bw}
        target = ax2 if (t.yaxis == "y2" and not horizontal) else ax
        if t.yaxis == "y2" and ax2 is None and not horizontal:
            ax2 = target = ax.twinx()
        artists = (target.barh if horizontal else target.bar)(
            offs, [0 if math.isnan(v) else v for v in vals], color=colors, zorder=2,
            edgecolor=edge if edge else "none", linewidth=(line.width or 0) if edge else 0, **kw)
        for a, v in zip(artists, vals):
            if math.isnan(v):
                a.set_visible(False)
        if t.name:
            handles.append((artists[0] if len(artists) else None, t.name))
        labels = _seq(t.text)
        if labels:
            for o, v, lab in zip(offs, vals, labels):
                if lab in (None, "") or math.isnan(v):
                    continue
                if horizontal:
                    target.annotate(str(lab), (v, o), xytext=(3, 0), textcoords="offset points",
                                    va="center", fontsize=8.5)
                else:
                    target.annotate(str(lab), (o, v), xytext=(0, 3 if v >= 0 else -10),
                                    textcoords="offset points", ha="center", fontsize=8.5)

    for t in traces:
        if t.type != "scatter":
            continue
        xs = [_num(v) for v in _seq(t.x)] if linear_x else [pos[v] for v in _seq(t.x)]
        ys = [_num(v) for v in _seq(t.y)]
        target = ax
        if t.yaxis == "y2":
            if ax2 is None:
                ax2 = ax.twinx()
            target = ax2
        mode = t.mode or "lines+markers"
        color = (t.line.color if t.line and t.line.color else None) or INK
        lw = (t.line.width if t.line and t.line.width else 2) * 0.8
        ls = DASH.get(t.line.dash if t.line else None, "-")
        marker = "o" if "markers" in mode else None
        msize = ((t.marker.size if t.marker and t.marker.size else 7) * 0.6) if marker else 0
        (ln,) = target.plot(xs, ys, color=color, linewidth=lw if "lines" in mode else 0, linestyle=ls,
                            marker=marker, markersize=msize, zorder=3)
        if t.name:
            handles.append((ln, t.name))
        if "text" in mode:
            for x, y, lab in zip(xs, ys, _seq(t.text)):
                if lab not in (None, "") and not math.isnan(y):
                    target.annotate(str(lab), (x, y), xytext=(0, 6), textcoords="offset points",
                                    ha="center", fontsize=8.5, color=color)

    # Shapes: bands, horizontal and vertical reference lines
    for s in lay.shapes or ():
        if s.type == "rect":
            ax.axhspan(s.y0, s.y1, color=s.fillcolor or GRID, zorder=0, linewidth=0)
        elif s.type == "line":
            ls = DASH.get(s.line.dash if s.line else None, "-")
            col = (s.line.color if s.line and s.line.color else MUTED)
            spans_x = "domain" in str(s.xref) or s.xref == "paper"   # add_hline
            spans_y = "domain" in str(s.yref) or s.yref == "paper"   # add_vline
            if s.y0 == s.y1 and spans_x:
                tgt = ax2 if (str(s.yref) == "y2" and ax2 is not None) else ax
                tgt.axhline(s.y0, color=col, linestyle=ls, linewidth=1.1, zorder=4)
            elif s.x0 == s.x1 and spans_y:
                ax.axvline(_num(s.x0), color=col, linestyle=ls, linewidth=1.1, zorder=4)
    for a in lay.annotations or ():
        if not a.text:
            continue
        col = a.font.color if a.font and a.font.color else MUTED
        txt = str(a.text).replace("<b>", "").replace("</b>", "")
        if a.y is not None and "domain" in str(a.xref):
            ax.annotate(txt, (0.005, a.y), xycoords=("axes fraction", "data"), xytext=(0, 2),
                        textcoords="offset points", fontsize=8, color=col, va="bottom", zorder=6, bbox=LABEL_BOX)
        elif a.x is not None and "domain" in str(a.yref):
            ax.annotate(txt, (_num(a.x), 0.98), xycoords=("data", "axes fraction"), xytext=(4, 0),
                        textcoords="offset points", fontsize=8, color=col, va="top", zorder=6, bbox=LABEL_BOX)

    # Axes, ranges and titles
    if horizontal:
        ax.set_yticks(range(len(cats)), [str(c) for c in cats])
        if lay.yaxis.autorange == "reversed":
            ax.invert_yaxis()
        if lay.xaxis.range:
            ax.set_xlim(*lay.xaxis.range)
        ax.grid(axis="x", color=GRID, zorder=0)
    else:
        if not linear_x:
            ax.set_xticks(range(len(cats)), [str(c) for c in cats])
            ax.set_xlim(-0.6, len(cats) - 0.4)
        if lay.yaxis.range:
            ax.set_ylim(*lay.yaxis.range)
        ax.grid(axis="y", color=GRID, zorder=0)
        if bars:
            ax.axhline(0, color="#C9CFD6", linewidth=0.8, zorder=1)
    ax.set_axisbelow(True)
    if ax2 is not None:
        for side in ("top",):
            ax2.spines[side].set_visible(False)
        ax2.set_ylabel(_text(lay.yaxis2.title) or "")
    ax.set_ylabel(_text(lay.yaxis.title) or "")
    ax.set_xlabel(_text(lay.xaxis.title) or "")
    ax.set_title(_text(lay.title) or "", color=INK)
    show_legend = lay.showlegend is not False and len([h for h in handles if h[0] is not None]) > 1
    if show_legend:
        hs = [h for h in handles if h[0] is not None]
        ax.legend([h[0] for h in hs], [h[1] for h in hs], loc="upper left", bbox_to_anchor=(0, -0.12),
                  ncol=min(len(hs), 3), frameon=False, fontsize=8.5)
    return _png(fig)


# ---------------------------------------------------------------------------
# Gauge
# ---------------------------------------------------------------------------
def gauge_png(score: float | None, bands: list[tuple[float, float, str]], title: str) -> bytes:
    """Half-circle gauge 0-100 with coloured bands and the score below the arc."""
    fig, ax = plt.subplots(figsize=(4.2, 2.7))
    ax.set_xlim(-1.15, 1.15)
    ax.set_ylim(-0.55, 1.2)
    ax.axis("off")
    for lo, hi, col in bands:
        ax.add_patch(Wedge((0, 0), 1.0, 180 - hi * 1.8, 180 - lo * 1.8, width=0.28, color=col, lw=0))
    if score is not None and math.isfinite(score):
        s = max(0.0, min(100.0, score))
        ax.add_patch(Wedge((0, 0), 0.94, 180 - s * 1.8, 180, width=0.16, color=INK, lw=0))
        ax.text(0, -0.28, f"{score:.1f}", ha="center", va="center", fontsize=24, fontweight="bold", color=INK)
        ax.text(0.42, -0.30, "/ 100", ha="left", va="center", fontsize=10, color=MUTED)
    else:
        ax.text(0, -0.28, "n/a", ha="center", fontsize=20, color=MUTED)
    for v in (0, 50, 100):
        a = math.radians(180 - v * 1.8)
        ax.text(1.12 * math.cos(a), 1.12 * math.sin(a), str(v), ha="center", va="center", fontsize=8, color=MUTED)
    ax.set_title(title, fontsize=10, color="#5B6775", fontweight="normal", loc="center")
    return _png(fig)


# ---------------------------------------------------------------------------
# HTML tables
# ---------------------------------------------------------------------------
TABLE_CSS = """
.tbl-wrap { overflow: auto; border: 1px solid #E6E9ED; border-radius: 6px; margin: 0.4rem 0 0.8rem 0; }
.tbl { border-collapse: collapse; width: 100%; font-size: 0.85rem; }
.tbl th, .tbl td { padding: 0.4rem 0.6rem; border-bottom: 1px solid #E6E9ED; text-align: left; vertical-align: top; }
.tbl th { background: #F4F6F8; font-weight: 600; position: sticky; top: 0; white-space: nowrap; }
.tbl td.n, .tbl th.n { text-align: right; font-variant-numeric: tabular-nums; white-space: nowrap; }
.tbl tr:last-child td { border-bottom: 0; }
"""


def table_html(df, formats: dict | None = None, num_cols=(), styles: dict | None = None,
               index: bool = False, max_height: int | None = None) -> str:
    """Plain HTML table. formats: {col: format string or callable}; styles: {col: value -> CSS}."""
    formats, styles = formats or {}, styles or {}
    cols = list(df.columns)
    num = set(num_cols)

    def cell(col, v):
        f = formats.get(col)
        if v is None or (isinstance(v, float) and not math.isfinite(v)):
            return "—"
        if callable(f):
            return f(v)
        if isinstance(f, str):
            try:
                return f.format(v)
            except (ValueError, TypeError):
                return str(v)
        return str(v)

    head = ("<th></th>" if index else "") + "".join(
        f'<th class="{"n" if c in num else ""}">{html.escape(str(c))}</th>' for c in cols)
    body = []
    for idx, row in df.iterrows():
        tds = [f"<td>{html.escape(str(idx))}</td>"] if index else []
        for c in cols:
            v = row[c]
            css = styles[c](v) if c in styles else ""
            tds.append(f'<td class="{"n" if c in num else ""}" style="{css}">{html.escape(cell(c, v))}</td>')
        body.append("<tr>" + "".join(tds) + "</tr>")
    style = f' style="max-height:{max_height}px"' if max_height else ""
    return (f'<div class="tbl-wrap"{style}><table class="tbl"><thead><tr>{head}</tr></thead>'
            f'<tbody>{"".join(body)}</tbody></table></div>')
