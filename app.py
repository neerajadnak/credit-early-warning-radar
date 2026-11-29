"""Streamlit UI for the Earnings Quality & Forensic Risk Radar.

All numbers come from forensics.py; this file only lays them out.
Run:  streamlit run app.py
"""
from __future__ import annotations

import math

import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from plotly.subplots import make_subplots

import ai_analyst as A
import forensics as F
import memo as M
import workbook as W

INK, TEAL, MUTED, GRID = "#1E2B3A", "#2F6F73", "#8A96A3", "#E6E9ED"
STATUS_COLOR = {F.GREEN: "#2E7D4F", F.AMBER: "#B7791F", F.RED: "#B03A2E", F.NA: "#8A96A3"}
STATUS_TINT = {F.GREEN: "#E8F3EC", F.AMBER: "#FBF1E1", F.RED: "#F7E6E4", F.NA: "#F1F3F5"}
FONT = "IBM Plex Sans, -apple-system, Segoe UI, sans-serif"

st.set_page_config(page_title="Credit early-warning radar", page_icon="🔎", layout="wide")
ROLE = "Credit analyst"  # the one primary stakeholder this product is built for
AUTHOR = M.AUTHOR  # "Made by Adnak Neeraj Pramod (M62B-25)"
st.markdown(
    """
    <style>
    @import url('https://fonts.googleapis.com/css2?family=IBM+Plex+Sans:wght@400;500;600&display=swap');
    html, body, [class*="css"], .stMarkdown, .stDataFrame, button, input, textarea, select {
        font-family: 'IBM Plex Sans', sans-serif !important; }
    h1, h2, h3 { color: #1E2B3A; font-weight: 600; letter-spacing: -0.01em; }
    .block-container { padding-top: 2rem; }
    .tiles { display: grid; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr)); gap: 0.6rem; }
    .tile { border: 1px solid #E6E9ED; border-left: 5px solid var(--c); border-radius: 6px;
            padding: 0.7rem 0.8rem; background: #FFFFFF; }
    .tile .area { font-size: 0.8rem; color: #5B6775; }
    .tile .status { font-size: 1.1rem; font-weight: 600; color: var(--c); margin-top: 0.15rem; }
    .meta { color: #5B6775; font-size: 0.95rem; }
    .decision { border: 1px solid #E6E9ED; border-left: 8px solid var(--c); border-radius: 8px;
                padding: 1.1rem 1.3rem; background: #FFFFFF; margin: 0.8rem 0 0.4rem 0; }
    .decision .lbl { font-size: 0.78rem; text-transform: uppercase; letter-spacing: 0.06em; color: #5B6775; }
    .decision .verdict { font-size: 1.7rem; font-weight: 600; color: var(--c); line-height: 1.2; }
    .decision .action { color: #1E2B3A; margin-top: 0.2rem; }
    .decision .grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(240px, 1fr));
                      gap: 1rem 1.6rem; margin-top: 0.9rem; }
    .decision h4 { font-size: 0.85rem; font-weight: 600; color: #1E2B3A; margin: 0 0 0.3rem 0; padding: 0; }
    .decision ul { margin: 0; padding-left: 1.1rem; font-size: 0.9rem; color: #1E2B3A; }
    .decision li { margin-bottom: 0.2rem; }
    .decision .score { font-size: 1.7rem; font-weight: 600; color: #1E2B3A; }
    .decision .trigger { color: #B03A2E; }
    .tile .num { font-size: 1.35rem; font-weight: 600; color: var(--c); }
    .tile .w { font-size: 0.75rem; color: #8A96A3; }
    </style>
    """,
    unsafe_allow_html=True,
)


# ---------------------------------------------------------------------------
# Data access (cached)
# ---------------------------------------------------------------------------
@st.cache_data(ttl=3600, show_spinner=False)
def load_raw(ticker: str) -> dict:
    return F.fetch_raw(ticker)


@st.cache_data(ttl=86400, show_spinner=False)
def resolve(query: str, exchange: str) -> tuple[str, list[dict]]:
    """Company name or ticker -> (ticker, candidate matches). Errors are not cached."""
    return F.resolve_company(query, exchange)


def run_analysis(ticker: str) -> dict:
    return F.analyse(load_raw(ticker))


def secrets_key(provider: str) -> str | None:
    try:
        return next((st.secrets[n] for n in A.PROVIDERS[provider]["env"] if n in st.secrets), None)
    except Exception:  # no secrets.toml
        return None


# ---------------------------------------------------------------------------
# Formatting and chart helpers
# ---------------------------------------------------------------------------
def inr(v: float, unit: str = " cr") -> str:
    """Indian digit grouping, e.g. 1234567 -> 12,34,567."""
    if v is None or not math.isfinite(v):
        return "n/a"
    neg, s = v < 0, f"{abs(v):.0f}"
    if len(s) > 3:
        head, tail = s[:-3], s[-3:]
        groups = []
        while len(head) > 2:
            groups.insert(0, head[-2:])
            head = head[:-2]
        if head:
            groups.insert(0, head)
        s = ",".join(groups) + "," + tail
    return f"{'-' if neg else ''}₹{s}{unit}"


def style_fig(fig: go.Figure, height: int = 340, y_title: str = "", y2_title: str | None = None) -> go.Figure:
    fig.update_layout(
        height=height, margin=dict(l=10, r=10, t=45, b=10),
        font=dict(family=FONT, color=INK, size=13),
        paper_bgcolor="white", plot_bgcolor="white",
        title_font=dict(size=15),
        legend=dict(orientation="h", yanchor="top", y=-0.12, x=0),
        hoverlabel=dict(font_family=FONT),
    )
    fig.update_xaxes(showgrid=False, linecolor=GRID, type="category")
    if y2_title is None:
        fig.update_yaxes(gridcolor=GRID, zerolinecolor="#C9CFD6", title_text=y_title)
    else:  # figure built with make_subplots(secondary_y=True)
        fig.update_yaxes(gridcolor=GRID, zerolinecolor="#C9CFD6", title_text=y_title, secondary_y=False)
        fig.update_yaxes(showgrid=False, title_text=y2_title, tickformat=".1f", secondary_y=True)
    return fig


def ref_line(fig: go.Figure, y: float, color: str, label: str) -> None:
    fig.add_hline(y=y, line_dash="dash", line_color=color, line_width=1.3,
                  annotation_text=label, annotation_position="top left",
                  annotation_font=dict(color=color, size=11))


def chart(fig: go.Figure) -> None:
    st.plotly_chart(fig, width="stretch", config={"displayModeBar": False})


def number_table(df: pd.DataFrame, fmt: str, cols=None, **kwargs) -> None:
    """Show numbers as pre-formatted, right-aligned text so empty cells read "—", not "None"."""
    cols = list(df.columns if cols is None else cols)
    shown = df.copy().astype(object)
    for c in cols:
        shown[c] = df[c].map(lambda v: fmt.format(v) if isinstance(v, (int, float)) and math.isfinite(v) else "—")
    config = {c: st.column_config.TextColumn(alignment="right") for c in cols}
    st.dataframe(shown, width="stretch", column_config=config, **kwargs)


def status_styler(df: pd.DataFrame, col: str = "Status"):
    def cell(v):
        c = STATUS_COLOR.get(v)
        return f"background-color: {STATUS_TINT[v]}; color: {c}; font-weight: 600" if c else ""
    return df.style.map(cell, subset=[col])


BAND_COLORS = ["#2E7D4F", "#2F6F73", "#B7791F", "#B03A2E"]   # approve, covenants, EDD, decline


def band_color(score: float | None) -> str:
    if score is None or not math.isfinite(score):
        return MUTED
    return BAND_COLORS[next(k for k, (ub, _, _) in enumerate(F.CEWS_CONFIG["bands"]) if score < ub)]


def gauge(score: float | None, title: str = "Credit early-warning score") -> go.Figure:
    fig = go.Figure(go.Indicator(
        mode="gauge", value=score if score is not None else 0, domain=dict(x=[0, 1], y=[0.28, 1]),
        title=dict(text=title, font=dict(size=14, color="#5B6775")),
        gauge=dict(
            axis=dict(range=[0, 100], tickcolor=MUTED, tickwidth=1),
            bar=dict(color=INK, thickness=0.28),
            steps=[dict(range=[0, 30], color=STATUS_TINT[F.GREEN]),
                   dict(range=[30, 50], color="#E6F0F0"),
                   dict(range=[50, 70], color=STATUS_TINT[F.AMBER]),
                   dict(range=[70, 100], color=STATUS_TINT[F.RED])],
            borderwidth=0,
        ),
    ))
    # Number sits below the arc so it never collides with it in narrow columns.
    fig.add_annotation(x=0.5, y=0.0, xref="paper", yref="paper", showarrow=False,
                       text=(f"<b>{score:.1f}</b><span style='font-size:14px;color:{MUTED}'> / 100</span>"
                             if score is not None else "n/a"),
                       font=dict(size=30, color=INK, family=FONT))
    fig.update_layout(height=250, margin=dict(l=30, r=30, t=50, b=10),
                      font=dict(family=FONT, color=INK), paper_bgcolor="white")
    return fig


def pillar_tile(name: str, p: dict) -> str:
    sc = p["score"]
    num = f"{sc:.0f}" if F._ok(sc) else "n/a"
    return (f'<div class="tile" style="--c:{band_color(sc if F._ok(sc) else None)}">'
            f'<div class="area">{name}</div><div class="num">{num}</div>'
            f'<div class="w">weight {p["weight"]:.0%} · {p["n_avail"]}/{len(p["metrics"])} metrics</div></div>')


def decision_card(cr: dict) -> str:
    if not cr["applicable"]:
        return (f'<div class="decision" style="--c:{MUTED}"><div class="lbl">Lending recommendation</div>'
                f'<div class="verdict">Not applicable</div><div class="action">{cr["reason"]}</div></div>')
    d, latest = cr["decision"], cr["latest"]
    c = BAND_COLORS[d["level"]]
    hist = cr["history"]
    trend = (f'{cr["trend"]} ({cr["trend_change"]:+.1f} pts since {hist.index[0]})'
             if len(hist) > 1 else "One scored year only")

    def ul(items, cls=""):
        if not items:
            return "<ul><li>None</li></ul>"
        return "<ul>" + "".join(f'<li class="{cls}">{x}</li>' for x in items) + "</ul>"

    drivers = [f'{x["metric"]}: <b>{x["display"]}</b> (risk {x["risk"]})' for x in d["drivers"]]
    strengths = [f'{x["metric"]}: <b>{x["display"]}</b>' for x in d["strengths"]]
    override = ""
    if d["level"] > d["score_level"]:
        override = (f' The score alone suggests "{F.CEWS_CONFIG["bands"][d["score_level"]][1]}"; '
                    f'a hard trigger raised it.')
    return (
        f'<div class="decision" style="--c:{c}">'
        f'<div class="lbl">Lending recommendation · {latest["year"]}</div>'
        f'<div class="verdict">{d["decision"]}</div>'
        f'<div class="action">{d["action"]}{override}</div>'
        f'<div class="grid">'
        f'<div><h4>Credit early-warning score</h4><div class="score">{latest["score"]:.1f}'
        f'<span style="font-size:0.9rem;color:{MUTED}"> / 100</span></div>'
        f'<div style="font-size:0.88rem">{trend} · higher is riskier</div></div>'
        f'<div><h4>Main risk drivers</h4>{ul(drivers)}</div>'
        + (f'<div><h4>Hard triggers</h4>{ul(d["triggers"], "trigger")}</div>' if d["triggers"] else "")
        + f'<div><h4>{["Points to monitor", "Suggested conditions", "Suggested conditions", "If the committee still proceeds"][d["level"]]}</h4>'
          f'{ul(d["conditions"])}</div>'
        f'<div><h4>Strengths</h4>{ul(strengths)}</div>'
        f'</div></div>'
    )


def tile(area: str, status: str) -> str:
    return (f'<div class="tile" style="--c:{STATUS_COLOR[status]}">'
            f'<div class="area">{area}</div><div class="status">{status}</div></div>')


# ---------------------------------------------------------------------------
# Sidebar
# ---------------------------------------------------------------------------
with st.sidebar:
    st.header("Credit early-warning radar")
    st.caption("For credit analysts at banks and NBFCs: should we lend to this company, "
               "on what terms, and what must we verify first?")
    with st.form("inputs"):
        exchange = st.radio("Exchange", ["NSE", "BSE"], horizontal=True)
        ticker_in = st.text_input("Company name or ticker", value="Infosys",
                                  help="Type a company name (e.g. Tata Steel, Asian Paints) or an NSE/BSE "
                                       "symbol (e.g. TITAN). The best match is analysed; you can switch if "
                                       "another company was meant.")
        peers_in = st.text_input("Peer companies (optional)", placeholder="TCS, Wipro, HCL Technologies",
                                 help="Comma-separated names or tickers, same exchange as above.")
        with st.expander("AI credit review (optional)"):
            provider = st.selectbox("AI provider", list(A.PROVIDERS),
                                    index=list(A.PROVIDERS).index(A.DEFAULT_PROVIDER),
                                    format_func=lambda k: A.PROVIDERS[k]["label"])
            api_key_in = st.text_input("API key", type="password",
                                       help="Gemini: key from aistudio.google.com/api-keys. Claude: Anthropic key (sk-ant-...). "
                                            "Leave blank to use Streamlit secrets or the environment. "
                                            "Without a key, a rule-based review is shown instead.")
            model = st.text_input("Model (blank = provider default)", value="",
                                  placeholder=" / ".join(p["default_model"] for p in A.PROVIDERS.values()))
        submitted = st.form_submit_button("Analyse", type="primary", width="stretch")

    # When a name matched several companies, let the analyst switch to another match
    cands = st.session_state.get("candidates") or []
    current = st.session_state["report"]["ticker"] if st.session_state.get("report") else None
    if len(cands) > 1 and current in [c["ticker"] for c in cands]:
        options = [c["ticker"] for c in cands]
        names = {c["ticker"]: c["name"] for c in cands}
        choice = st.selectbox(f"Not the right company? Matches for “{st.session_state.get('query', '')}”",
                              options, index=options.index(current),
                              format_func=lambda t: f"{names[t]} ({t})")
        if choice != current:
            st.session_state["switch_to"] = choice
    st.caption("Data: Yahoo Finance annual statements (about 4 years). Screening signals, not proof of fraud.")
    st.markdown(f"<div class=\"meta\" style=\"margin-top:0.6rem\"><b>{AUTHOR}</b></div>", unsafe_allow_html=True)


def analyse_and_store(ticker: str, candidates: list[dict], query: str) -> None:
    """Run the engine for the company and its peers, then the AI review; keep results in session."""
    try:
        with st.spinner(f"Fetching {ticker} from Yahoo Finance..."):
            report = run_analysis(ticker)
        peers, peer_errors = [], []
        for p in [x for x in (s.strip() for s in peers_in.split(",")) if x]:
            try:
                pt, _ = resolve(p, exchange)
                if pt != ticker:
                    with st.spinner(f"Fetching peer {pt}..."):
                        peers.append(run_analysis(pt))
            except F.DataError as e:
                peer_errors.append(f"{p}: {e}")
            except Exception as e:
                peer_errors.append(f"{p}: unexpected error ({e})")
        key = A.resolve_api_key(api_key_in, secrets_key(provider), provider)
        model_id = model.strip() or A.PROVIDERS[provider]["default_model"]
        with st.spinner("Running the AI credit review..." if key else "Building the rule-based review..."):
            review = A.ai_review(report, peers, key, model_id, provider)
        st.session_state.update(report=report, review=review, peers=peers, peer_errors=peer_errors,
                                candidates=candidates, query=query, error=None)
    except F.DataError as e:
        st.session_state.update(report=None, error=str(e))
    except Exception as e:
        st.session_state.update(report=None, error=f"Could not analyse this company: {e}")


if submitted:
    try:
        with st.spinner(f"Looking up “{ticker_in.strip()}”..."):
            ticker, candidates = resolve(ticker_in, exchange)
        analyse_and_store(ticker, candidates, ticker_in.strip())
    except F.DataError as e:
        st.session_state.update(report=None, error=str(e))
    st.rerun()  # redraw the sidebar so the "Not the right company?" list matches the new result
elif switch_to := st.session_state.pop("switch_to", None):
    analyse_and_store(switch_to, st.session_state.get("candidates", []), st.session_state.get("query", ""))
    st.rerun()

if st.session_state.get("error"):
    st.error(st.session_state["error"])
report = st.session_state.get("report")
if not report:
    if not st.session_state.get("error"):
        st.title("Credit early-warning radar")
        st.markdown(
            "**Who it is for:** credit analysts at banks and NBFCs assessing a corporate borrower.\n\n"
            "**What it answers:** can this company service its debt, are its reported profits backed by "
            "cash, and are there accounting red flags that should change the terms or stop the loan?\n\n"
            "**What you get:** a lending recommendation (approve, approve with covenants, enhanced due "
            "diligence, or decline) driven by the Credit Early-Warning Score, a composite of debt-service "
            "capacity, cash-flow quality, leverage and distress, earnings integrity and operating trend, "
            "plus the forensic evidence behind it.\n\n"
            "Type a **company name** (e.g. Tata Steel) or an NSE/BSE ticker in the sidebar and press "
            "**Analyse**.\n\n"
            "_Screening signals from public data, not proof of fraud._")
        st.divider()
        st.caption(AUTHOR)
    st.stop()

review = st.session_state["review"]
items, ratios, years = report["items_crore"], report["ratios"], report["years"]

# ---------------------------------------------------------------------------
# Header
# ---------------------------------------------------------------------------
st.title(report["name"])
query = st.session_state.get("query", "")
if query and query.upper() not in (report["ticker"], report["ticker"].rsplit(".", 1)[0]):
    n_other = len(st.session_state.get("candidates") or []) - 1
    st.caption(f"Matched “{query}” to {report['name']} ({report['ticker']})."
               + (f" {n_other} other match{'es' if n_other > 1 else ''} in the sidebar." if n_other > 0 else ""))
st.markdown(
    f'<div class="meta">{report["ticker"]} · {report["sector"]} / {report["industry"]} · '
    f'Market cap {inr(report["market_cap_crore"])} · Years analysed: {years[0]}–{years[-1]} '
    f'({len(years)})</div>',
    unsafe_allow_html=True,
)
if report["is_financial"]:
    st.warning(report["notes"][0], icon="⚠️")
other_notes = [n for n in report["notes"] if not n.startswith("Financial-sector")]
if report["missing_items"]:
    other_notes.append("Line items not reported by Yahoo: " + ", ".join(report["missing_items"]) + ".")
if other_notes:
    with st.expander("Data notes", expanded=False):
        for n in other_notes:
            st.markdown(f"- {n}")

credit = report["credit"]
st.markdown(decision_card(credit), unsafe_allow_html=True)
v = review["verification"]
st.markdown(
    f'<div class="meta"><b>{"AI" if review["source"].startswith("AI") else "Rule-based"} analyst view:</b> '
    f'{review["review"]["verdict"]} <span style="color:{STATUS_COLOR[F.GREEN] if v["clean"] else STATUS_COLOR[F.AMBER]}">'
    f'· fact check {v["score"]:.0f}%</span> · details in the AI credit review tab</div>',
    unsafe_allow_html=True)
memo_slot = st.empty()

if credit["applicable"]:
    g_col, t_col = st.columns([1, 1.8], vertical_alignment="center")
    with g_col:
        chart(gauge(credit["latest"]["score"]))
        st.caption("0–30 approve · 30–50 covenants · 50–70 due diligence · 70+ decline")
    with t_col:
        st.markdown("**CEWS pillars** (0 = no concern, 100 = maximum concern)")
        st.markdown('<div class="tiles">' + "".join(pillar_tile(n, p) for n, p in
                                                    credit["latest"]["pillars"].items()) + "</div>",
                    unsafe_allow_html=True)

st.subheader("Forensic red-flag checks")
c = report["counts"]
st.caption(f"The evidence behind the score: {c['red']} red · {c['amber']} amber · {c['green']} green · "
           f"{c['n/a']} n/a. Flag score {report['risk_score']}/100 = (2×red + amber) / (2×tests scored).")
st.markdown('<div class="tiles">' + "".join(tile(a, report["areas"][a]) for a in F.AREAS) + "</div>",
            unsafe_allow_html=True)
st.write("")
flags_df = pd.DataFrame(report["flags"]).rename(columns={
    "area": "Area", "check": "Check", "value": "Value", "status": "Status", "meaning": "What it means"})
st.dataframe(status_styler(flags_df), width="stretch", hide_index=True, height=35 * (len(flags_df) + 1) + 3,
             column_config={"What it means": st.column_config.TextColumn(width="large")})

TAB_NAMES = ["Credit score", "Stress test", "Earnings manipulation", "Cash quality", "Working capital",
             "Classification shifting", "Leverage & debt service", "Quarterly", "Peer comparison",
             "AI credit review", "Data"]
tabs = st.tabs(TAB_NAMES)

# 0. Credit score -------------------------------------------------------------
with tabs[0]:
    if not credit["applicable"]:
        st.info(credit["reason"])
    else:
        h = credit["history"]
        fig = go.Figure()
        for (lo, hi), col in zip([(0, 30), (30, 50), (50, 70), (70, 100)],
                                 [STATUS_TINT[F.GREEN], "#E6F0F0", STATUS_TINT[F.AMBER], STATUS_TINT[F.RED]]):
            fig.add_hrect(y0=lo, y1=hi, fillcolor=col, line_width=0, layer="below")
        for name, col in zip(F.CEWS_CONFIG["pillars"], ["#5B6775", "#8A96A3", "#A9B3BD", "#6F8FA0", "#B9C4CC"]):
            fig.add_trace(go.Scatter(x=h.index, y=h[name], name=name, mode="lines",
                                     line=dict(color=col, width=1.3, dash="dot")))
        fig.add_trace(go.Scatter(x=h.index, y=h["CEWS"], name="CEWS", mode="lines+markers+text",
                                 line=dict(color=INK, width=3), marker=dict(size=10),
                                 text=[f"{v:.0f}" for v in h["CEWS"]], textposition="top center"))
        fig.update_yaxes(range=[0, 100])
        fig.update_layout(title="CEWS over time, with pillar scores")
        style_fig(fig, height=400, y_title="risk 0–100")
        fig.update_layout(legend=dict(y=-0.16))  # six entries wrap to two rows; keep x labels clear
        chart(fig)
        st.caption(f"Trend: **{credit['trend']}** ({credit['trend_change']:+.1f} points). A rise of "
                   f"{F.CEWS_CONFIG['trend_points']:.0f}+ points is treated as an early warning even if the "
                   f"current level is acceptable. Background bands: approve / covenants / due diligence / decline.")

        rows = []
        for pname, p in credit["latest"]["pillars"].items():
            for x in p["metrics"]:
                rows.append({"Pillar": pname, "Metric": x["metric"], "Value": x["display"],
                             "Good (0)": x["good"], "Bad (100)": x["bad"],
                             "Risk 0–100": x["risk"], "Contribution": x.get("contribution", math.nan)})
        bd = pd.DataFrame(rows)
        st.markdown(f"**How the {credit['latest']['year']} score is built** "
                    f"(contributions add up to {credit['latest']['score']:.1f})")
        st.dataframe(bd.style.format({"Good (0)": "{:g}", "Bad (100)": "{:g}", "Risk 0–100": "{:.0f}",
                                      "Contribution": "{:.1f}"}, na_rep="n/a")
                     .map(lambda v: (f"color: {band_color(v)}; font-weight: 600" if F._ok(v) else ""),
                          subset=["Risk 0–100"]),
                     width="stretch", hide_index=True, height=35 * (len(bd) + 1) + 3)
        with st.expander("How the Credit Early-Warning Score works"):
            st.markdown(
                "- Each metric is scored on a **sliding scale**: 0 at its *good* anchor, 100 at its *bad* "
                "anchor, linear in between and capped at both ends. This avoids cliff edges where 1.49x and "
                "1.51x interest cover get completely different treatment.\n"
                "- A **pillar** is the average of its available metrics. **CEWS** is the weighted average of "
                "the pillars: debt-service capacity 25%, cash-flow quality 20%, leverage & distress 20%, "
                "earnings integrity 20%, operating trend 15%. Missing pillars are dropped and the weights "
                "re-scaled; at least half the metrics must be available.\n"
                "- **Decision bands:** below 30 approve; 30–50 approve with covenants; 50–70 enhanced due "
                "diligence; 70+ decline / refer to committee.\n"
                "- **Hard triggers** override the band upwards: interest cover below 1.5x; negative CFO with "
                "no positive-FCF year; Altman Z'' in distress with cover below 2x; M-Score above −1.78 with "
                "cumulative CFO/PAT below 0.8x.\n"
                "- The score is computed for every year that has a prior year, so a **rising trend** shows "
                "before the level itself crosses a band.\n"
                "- All anchors and weights live in `CEWS_CONFIG` in `forensics.py`.")

# 1. Stress test --------------------------------------------------------------
with tabs[1]:
    if not credit["applicable"]:
        st.info(credit["reason"])
    else:
        st.markdown("**What if the business weakens?** Shock the latest year and see how the score and the "
                    "lending decision respond. The full CEWS and its hard triggers are re-run on the shocked numbers.")
        tk = report["ticker"]
        c1, c2, c3, c4 = st.columns(4)
        shocks = {
            "revenue_pct": c1.slider("Revenue change (%)", -60, 20, 0, 1, key=f"s_rev_{tk}"),
            "margin_pp": c2.slider("Core margin change (pp)", -10.0, 5.0, 0.0, 0.5, key=f"s_mar_{tk}"),
            "rate_pp": c3.slider("Interest rate rise (pp)", 0.0, 10.0, 0.0, 0.25, key=f"s_rate_{tk}"),
            "debtor_days": c4.slider("Extra debtor days", 0, 180, 0, 5, key=f"s_dd_{tk}"),
        }
        stress = F.stress_test(report, **shocks)
        st.session_state["stress"] = stress if any(shocks.values()) else None
        if not stress["applicable"]:
            st.warning(stress["reason"])
        else:
            b, s_ = stress["base"], stress["stressed"]

            def mini(title, snap):
                c = BAND_COLORS[snap["level"]] if snap["level"] is not None else MUTED
                return (f'<div class="tile" style="--c:{c}"><div class="area">{title}</div>'
                        f'<div class="num">{snap["decision"]}</div>'
                        f'<div class="w">CEWS {snap["cews"]:.1f}</div></div>')

            st.markdown('<div class="tiles">' + mini("Base case", b) + mini("Stressed case", s_) + "</div>",
                        unsafe_allow_html=True)
            if s_["level"] is not None and b["level"] is not None and s_["level"] > b["level"]:
                st.error(f"Under this scenario the decision worsens from **{b['decision']}** to **{s_['decision']}**.")
            elif any(shocks.values()):
                st.success("Under this scenario the lending decision does not change.")
            for t in s_["triggers"]:
                if t not in b["triggers"]:
                    st.caption(f"New hard trigger: {t}")

            rows = [
                ("CEWS (0-100)", f"{b['cews']:.1f}", f"{s_['cews']:.1f}"),
                ("Interest coverage (core)", b["metrics"]["interest_coverage"], s_["metrics"]["interest_coverage"]),
                ("Net debt/EBITDA", b["metrics"]["net_debt_ebitda"], s_["metrics"]["net_debt_ebitda"]),
                ("CFO/total debt", b["metrics"]["cfo_to_debt"], s_["metrics"]["cfo_to_debt"]),
                ("Revenue (₹ cr)", inr(b["revenue_cr"], ""), inr(s_["revenue_cr"], "")),
                ("Core EBIT (₹ cr)", inr(b["core_ebit_cr"], ""), inr(s_["core_ebit_cr"], "")),
                ("Interest (₹ cr)", inr(b["interest_cr"], ""), inr(s_["interest_cr"], "")),
                ("PAT (₹ cr)", inr(b["pat_cr"], ""), inr(s_["pat_cr"], "")),
                ("CFO (₹ cr)", inr(b["cfo_cr"], ""), inr(s_["cfo_cr"], "")),
            ]
            cl, cr_ = st.columns([1, 1.2])
            with cl:
                st.dataframe(pd.DataFrame(rows, columns=["Measure", f"Base {stress['year']}", "Stressed"]),
                             width="stretch", hide_index=True)
            with cr_:
                names = list(b["pillars"])
                fig = go.Figure([
                    go.Bar(y=names, x=[b["pillars"][n] for n in names], name="Base", orientation="h", marker_color=MUTED),
                    go.Bar(y=names, x=[s_["pillars"][n] for n in names], name="Stressed", orientation="h",
                           marker_color=INK),
                ])
                fig.update_layout(barmode="group", title="Pillar risk, base vs stressed (0-100)")
                fig.update_xaxes(range=[0, 100], type="linear", showgrid=True, gridcolor=GRID)
                fig.update_yaxes(type="category", autorange="reversed")
                chart(style_fig(fig, height=320))

            st.markdown("##### Breaking point")
            label = {k: v for k, v in F.SHOCK_LABELS.items()}
            pick = st.selectbox("Sweep one shock (the others stay at the slider values)", list(label),
                                format_func=lambda k: label[k], key=f"sweep_pick_{tk}")
            cache = st.session_state.setdefault("sweeps", {})
            ck = (tk, pick, tuple(sorted((k, v) for k, v in shocks.items() if k != pick)))
            if ck not in cache:
                with st.spinner("Re-scoring the company across the range..."):
                    cache[ck] = F.stress_sweep(report, pick, **shocks)
            sw = cache[ck]
            st.session_state["sweep"] = sw
            if sw["rows"]:
                xs = [r["value"] for r in sw["rows"]]
                fig = go.Figure()
                for (lo, hi), col in zip([(0, 30), (30, 50), (50, 70), (70, 100)],
                                         [STATUS_TINT[F.GREEN], "#E6F0F0", STATUS_TINT[F.AMBER], STATUS_TINT[F.RED]]):
                    fig.add_hrect(y0=lo, y1=hi, fillcolor=col, line_width=0, layer="below")
                fig.add_trace(go.Scatter(x=xs, y=[r["cews"] for r in sw["rows"]], mode="lines+markers",
                                         line=dict(color=INK, width=2.5), marker=dict(size=6),
                                         text=[r["decision"] for r in sw["rows"]],
                                         hovertemplate="%{x}: CEWS %{y:.1f}<br>%{text}<extra></extra>"))
                bp = sw["breaking_point"]
                if bp:
                    fig.add_vline(x=bp["value"], line_dash="dash", line_color=STATUS_COLOR[F.RED],
                                  annotation_text="decision worsens", annotation_font_color=STATUS_COLOR[F.RED])
                fig.update_xaxes(type="linear", title_text=label[pick])
                fig.update_yaxes(range=[0, 100])
                fig.update_layout(title=f"CEWS across {label[pick].lower()}", showlegend=False)
                chart(style_fig(fig, height=340, y_title="CEWS"))
                base_dec = F.CEWS_CONFIG["bands"][sw["base_level"]][1]
                held = [f"{label[k].lower()} {v:+g}" for k, v in shocks.items() if k != pick and v]
                held_txt = f", with {', '.join(held)} held as set above" if held else ""
                if bp:
                    st.markdown(f"**Breaking point:** the decision worsens from **{base_dec}** to "
                                f"**{bp['decision']}** at **{label[pick].lower()} = {bp['value']:g}**{held_txt} "
                                f"(CEWS {bp['cews']:.1f}).")
                else:
                    st.markdown(f"**No breaking point in the tested range** "
                                f"({xs[0]:g} to {xs[-1]:g}): the decision stays **{base_dec}** or better.")
            with st.expander("Stress-test assumptions"):
                st.markdown(
                    "- Only the latest year is shocked; earlier years are unchanged, so trends and growth react too.\n"
                    "- Revenue change: costs scale with revenue, so the core margin holds; then the margin shock applies.\n"
                    "- Interest rate rise applies to all reported debt.\n"
                    "- Extra debtor days tie up revenue ÷ 365 × days in receivables, reducing CFO one-for-one.\n"
                    f"- Changes in pre-tax profit reach PAT and CFO after tax at {F.STRESS_CONFIG['tax_rate']:.0%}.\n"
                    "- Balance sheet otherwise held constant; Altman Z'' uses the shocked EBIT.")

# 2. Earnings manipulation ---------------------------------------------------
FIN_CAVEAT = "Shown for reference only: not meaningful for financial companies and excluded from the score."

with tabs[2]:
    if report["is_financial"]:
        st.warning(FIN_CAVEAT, icon="⚠️")
    m = report["beneish"]
    if m.empty:
        st.info("The M-Score needs at least two years of data.")
    else:
        fig = go.Figure(go.Scatter(x=m.index, y=m["M"], mode="lines+markers", name="M-Score",
                                   line=dict(color=INK, width=2.5), marker=dict(size=9),
                                   hovertemplate="%{x}: %{y:.2f}<extra></extra>"))
        ref_line(fig, F.THRESHOLDS["m_score"]["red"], STATUS_COLOR[F.RED], "-1.78 likely manipulator")
        ref_line(fig, F.THRESHOLDS["m_score"]["amber"], STATUS_COLOR[F.AMBER], "-2.22 watch zone")
        lo = min(m["M"].min(), -2.6) - 0.3
        hi = max(m["M"].max(), -1.5) + 0.3
        fig.update_yaxes(range=[lo, hi])
        chart(style_fig(fig, y_title="Beneish M-Score"))
        tbl = m[F.BENEISH_VARS + ["M"]].round(3).copy()
        tbl["Imputed"] = m["imputed"].replace("", "—")
        st.dataframe(tbl, width="stretch")
        st.caption("Beneish (1999) 8-variable model. Imputed indices are set to the neutral value "
                   "(1, or 0 for TATA) because an input was missing. AQI 'securities' uses long-term "
                   "investments, since Yahoo already includes short-term investments in current assets.")

# 2. Cash quality ------------------------------------------------------------
with tabs[3]:
    c1, c2 = st.columns(2)
    with c1:
        fig = go.Figure([
            go.Bar(x=years, y=items["net_income"], name="PAT", marker_color=INK),
            go.Bar(x=years, y=items["cfo"], name="CFO", marker_color=TEAL),
        ])
        fig.update_layout(barmode="group", title="PAT vs operating cash flow (₹ crore)")
        chart(style_fig(fig))
    with c2:
        fig = go.Figure(go.Bar(x=years, y=ratios["cfo_pat"], marker_color=TEAL, name="CFO/PAT",
                               text=[f"{v:.2f}x" if pd.notna(v) else "" for v in ratios["cfo_pat"]],
                               textposition="outside"))
        ref_line(fig, 1.0, INK, "1.0x")
        fig.update_layout(title="CFO/PAT", showlegend=False)
        chart(style_fig(fig, y_title="x"))
    fig = go.Figure(go.Scatter(x=years, y=ratios["accrual_ratio"], mode="lines+markers", name="Accrual ratio",
                               line=dict(color=INK, width=2.5), marker=dict(size=8)))
    ref_line(fig, 10, STATUS_COLOR[F.RED], "10% red")
    ref_line(fig, 5, STATUS_COLOR[F.AMBER], "5% amber")
    fig.update_layout(title="Accrual ratio % = (PAT − CFO) / average total assets", showlegend=False)
    chart(style_fig(fig, y_title="%"))

# 3. Working capital ---------------------------------------------------------
with tabs[4]:
    c1, c2 = st.columns(2)
    with c1:
        fig = go.Figure([
            go.Bar(x=years[1:], y=ratios["revenue_growth"].iloc[1:], name="Revenue growth %", marker_color=INK),
            go.Bar(x=years[1:], y=ratios["receivables_growth"].iloc[1:], name="Receivables growth %",
                   marker_color=TEAL),
        ])
        fig.update_layout(barmode="group", title="Revenue vs receivables growth")
        chart(style_fig(fig, y_title="%"))
    with c2:
        fig = go.Figure([
            go.Scatter(x=years, y=ratios["debtor_days"], name="Debtor days", mode="lines+markers",
                       line=dict(color=INK, width=2.5)),
            go.Scatter(x=years, y=ratios["inventory_days"], name="Inventory days", mode="lines+markers",
                       line=dict(color=TEAL, width=2.5)),
        ])
        fig.update_layout(title="Debtor days and inventory days")
        chart(style_fig(fig, y_title="days"))
    if ratios["inventory_days"].isna().all():
        st.caption("Inventory is not reported for this company, so inventory days are not shown.")

# 4. Classification shifting -------------------------------------------------
with tabs[5]:
    sh = report["shifting"]
    if not sh["available"]:
        st.info("Unusual items are not reported for this company, so the classification-shifting tests are n/a.")
    else:
        t = sh["table"]
        bar_colors = [STATUS_COLOR[F.RED] if s else (MUTED if not m_ else TEAL)
                      for s, m_ in zip(t["suspicious"], t["material_charge"])]
        fig = make_subplots(specs=[[{"secondary_y": True}]])
        fig.add_trace(go.Bar(x=t.index, y=t["charges_pct_revenue"], name="One-time charges % of revenue",
                             marker_color=bar_colors), secondary_y=False)
        fig.add_trace(go.Scatter(x=t.index, y=t["core_operating_margin"], name="Core operating margin %",
                                 mode="lines+markers", line=dict(color=INK, width=2.5)), secondary_y=True)
        fig.add_hline(y=F.THRESHOLDS["material_charge_pct_rev"], line_dash="dot", line_color=MUTED,
                      annotation_text="0.5% material", annotation_position="top left",
                      annotation_font=dict(color=MUTED, size=11), secondary_y=False)
        fig.update_layout(title="Charges vs core margin (red bars = suspicious years)")
        chart(style_fig(fig, y_title="charges % of revenue", y2_title="core margin %"))
        shown = t[["charges_pct_revenue", "core_operating_margin", "core_margin_change_pp",
                   "charges_change_pp", "material_charge", "suspicious"]].round(2)
        shown.columns = ["Charges % revenue", "Core margin %", "Core margin Δ pp", "Charges Δ pp",
                         "Material (≥0.5%)", "Suspicious"]
        number_table(shown, "{:.2f}", cols=shown.columns[:4])
        st.markdown(
            f"**Suspicious years:** {', '.join(sh['suspicious_years']) or 'none'} · "
            f"**Years with material charges:** {sh['material_years']} of {len(years)}")
    st.caption(
        "McVay (2006) shows that some managers move ordinary operating expenses into 'special' or "
        "one-time items. This inflates core earnings, which analysts value most, while net income is "
        "unchanged. Warning signs: charges that recur every year, and core margin rising in the same "
        "year that special charges rise. Charges = negative 'Total Unusual Items' on Yahoo.")

# 5. Distress & leverage -----------------------------------------------------
with tabs[6]:
    alt, pio = report["altman"], report["piotroski"]
    if report["is_financial"]:
        st.warning("Altman Z and Z'' are " + FIN_CAVEAT[len("Shown for reference only: "):], icon="⚠️")
    c1, c2, c3 = st.columns(3)
    c1.metric(f"Altman Z ({alt['year']})", "n/a" if not F._ok(alt["z"]) else f"{alt['z']:.2f}",
              help="Original market-based Z (manufacturers). Distress < 1.81, grey 1.81–2.99, safe > 2.99.",
              border=True)
    c1.caption(f"Zone: **{alt['z_zone']}**")
    c2.metric(f"Altman Z'' ({alt['year']})", "n/a" if not F._ok(alt["z2"]) else f"{alt['z2']:.2f}",
              help="Book-based Z'' for non-manufacturers and emerging markets. "
                   "Distress < 1.1, grey 1.1–2.6, safe > 2.6.", border=True)
    c2.caption(f"Zone: **{alt['z2_zone']}**")
    c3.metric(f"Piotroski F-Score ({pio['year']})",
              "n/a" if pio["score"] is None else f"{pio['score']} / 9",
              help="Nine pass/fail tests. 0–3 weak, 4–6 average, 7–9 strong.", border=True)
    c3.caption(f"{pio['tested']} of 9 tests computable")
    for n in alt["notes"]:
        st.caption(n)

    c1, c2 = st.columns([1.1, 1])
    with c1:
        def pio_fmt(test: str, v) -> str:
            if v is None or not F._ok(v):
                return "—"
            if test.startswith(("CFO", "ROA > 0")) and abs(v) >= 1e5:
                return inr(v * report["fx_latest"] / 1e7)
            if test.startswith("No new shares"):
                return f"{v / 1e7:,.2f} cr shares"
            return f"{v:.3f}"

        pt = pd.DataFrame({
            "Test": [x["test"] for x in pio["tests"]],
            "Latest": [pio_fmt(x["test"], x["latest"]) for x in pio["tests"]],
            "Prior": [pio_fmt(x["test"], x["prior"]) for x in pio["tests"]],
            "Result": [{True: "Pass", False: "Fail", None: "n/a"}[x["pass"]] for x in pio["tests"]],
        })
        st.dataframe(pt.style
                     .map(lambda v: f"color: {STATUS_COLOR[F.GREEN] if v == 'Pass' else STATUS_COLOR[F.RED] if v == 'Fail' else MUTED}; font-weight: 600",
                          subset=["Result"]),
                     width="stretch", hide_index=True)
    with c2:
        fig = go.Figure([
            go.Bar(x=years[1:], y=ratios["debt_growth"].iloc[1:], name="Debt growth %", marker_color=INK),
            go.Bar(x=years[1:], y=ratios["asset_growth"].iloc[1:], name="Asset growth %", marker_color=TEAL),
        ])
        fig.update_layout(barmode="group", title="Debt growth vs asset growth")
        chart(style_fig(fig, y_title="%"))

    st.markdown("**Debt-service capacity**")
    c1, c2 = st.columns(2)
    with c1:
        icr = ratios["interest_coverage"]
        fig = go.Figure(go.Bar(x=years, y=icr, marker_color=TEAL,
                               text=[f"{v:.1f}x" if pd.notna(v) else "n/a" for v in icr], textposition="outside"))
        ref_line(fig, F.CEWS_CONFIG["triggers"]["icr_min"], STATUS_COLOR[F.RED], "1.5x trigger")
        fig.update_layout(title="Interest coverage (EBIT / interest)", showlegend=False)
        chart(style_fig(fig, y_title="x"))
    with c2:
        fig = go.Figure([
            go.Bar(x=years, y=items["net_debt"], name="Net debt (₹ cr)", marker_color=INK),
            go.Bar(x=years, y=items["fcf"], name="Free cash flow (₹ cr)", marker_color=TEAL),
        ])
        fig.update_layout(barmode="group", title="Net debt vs free cash flow (₹ crore)")
        chart(style_fig(fig))
    nde = ratios["net_debt_ebitda"].iloc[-1]
    st.caption(f"Latest net debt/EBITDA: **{'net cash' if items['net_debt'].iloc[-1] <= 0 else F._fmt(nde, 'x')}** · "
               f"CFO/total debt: **{F._fmt(ratios['cfo_to_debt'].iloc[-1], 'x')}**. Net debt = total debt − cash − "
               f"short-term investments; FCF = CFO − capex.")

# 6. Quarterly ---------------------------------------------------------------
with tabs[7]:
    q = report["quarterly"]
    for n in report["quarterly_notes"]:
        st.caption(n)
    if not q.empty:
        conv = report["fx_latest"] / 1e7
        fig = make_subplots(specs=[[{"secondary_y": True}]])
        fig.add_trace(go.Bar(x=q.index, y=q["revenue"] * conv, name="Revenue (₹ crore)", marker_color=TEAL),
                      secondary_y=False)
        fig.add_trace(go.Scatter(x=q.index, y=q["operating_margin"], name="Operating margin %",
                                 mode="lines+markers", line=dict(color=INK, width=2.5)), secondary_y=True)
        fig.update_layout(title="Quarterly revenue and operating margin")
        chart(style_fig(fig, y_title="₹ crore", y2_title="%"))
        qt = pd.DataFrame({
            "Revenue (₹ cr)": q["revenue"] * conv,
            "Operating income (₹ cr)": q["operating_income"] * conv,
            "Operating margin %": q["operating_margin"],
            "Unusual items (₹ cr)": q["unusual_items"] * conv,
            "Net income (₹ cr)": q["net_income"] * conv,
        }).round(1)
        st.dataframe(qt, width="stretch")
        if report["currency"] != "INR":
            st.caption(f"Converted from {report['currency']} at the latest rate ({report['fx_latest']:.2f}).")
        st.caption("Quarterly data is shown for context only and is not used in any flag.")

# 7. Peer comparison ---------------------------------------------------------
with tabs[8]:
    rows = [F.peer_row(report)] + [F.peer_row(p) for p in st.session_state.get("peers", [])]
    pdf = pd.DataFrame(rows)
    st.dataframe(pdf.style.format({"CEWS": "{:.1f}", "Interest cover": "{:.1f}x", "Net debt/EBITDA": "{:.2f}x",
                                   "Flag score": "{:.1f}", "M-Score": "{:.2f}", "Accrual %": "{:.1f}",
                                   "CFO/PAT": "{:.2f}", "Debtor days": "{:.0f}", "Piotroski": "{:.0f}"},
                                  na_rep="n/a"),
                 width="stretch", hide_index=True)
    st.caption("Net debt/EBITDA shows n/a for net-cash companies.")
    if len(rows) > 1:
        fig = go.Figure(go.Bar(x=pdf["Ticker"], y=pdf["CEWS"],
                               marker_color=[band_color(v) for v in pdf["CEWS"]],
                               marker_line=dict(color=[INK] + ["white"] * (len(rows) - 1), width=2),
                               text=[f"{v:.0f}" if pd.notna(v) else "n/a" for v in pdf["CEWS"]],
                               textposition="outside"))
        fig.update_yaxes(range=[0, 100])
        fig.update_layout(title="Credit early-warning score by company (outlined = company analysed)",
                          showlegend=False)
        chart(style_fig(fig, height=320, y_title="CEWS"))
    else:
        st.caption("Add peer tickers in the sidebar to compare.")
    for e in st.session_state.get("peer_errors", []):
        st.warning(e)

# 8. AI credit review --------------------------------------------------------
SEV_COLOR = {"high": STATUS_COLOR[F.RED], "medium": STATUS_COLOR[F.AMBER], "low": TEAL}


def evidence_chips(ids: list[str]) -> str:
    facts = review["evidence"]["facts"]
    out = []
    for fid in ids:
        if fid in facts:
            f = facts[fid]
            out.append(f'<span style="background:#F1F3F5;border-radius:4px;padding:1px 6px;margin-right:4px;'
                       f'font-size:0.8rem;white-space:nowrap" title="{fid}">{f["label"]}: <b>{f["display"]}</b></span>')
        else:
            out.append(f'<span style="background:{STATUS_TINT[F.RED]};color:{STATUS_COLOR[F.RED]};border-radius:4px;'
                       f'padding:1px 6px;font-size:0.8rem">unknown fact "{fid}"</span>')
    return " ".join(out) or f'<span style="color:{STATUS_COLOR[F.RED]};font-size:0.8rem">no evidence cited</span>'


with tabs[9]:
    rv, v = review["review"], review["verification"]
    st.caption(f"Source: **{review['source']}** · written for a {ROLE.lower()}")
    if review.get("error"):
        st.warning(f"AI call failed, so the rule-based review is shown instead: {review['error']}")
    elif review["source"] == "rule-based":
        st.info("No API key provided, so this review comes from fixed rules. Add a key in the sidebar for the "
                "AI review, which links signals, explains peer gaps and challenges the decision.")

    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Fact-check score", f"{v['score']:.0f}%", border=True,
              help="Share of numbers, fact citations and claims that passed the automatic checks.")
    c2.metric("Numbers verified", f"{v['numbers_total'] - len(v['numbers_unverified'])}/{v['numbers_total']}",
              border=True, help="Every number in the text must match a number computed in Python.")
    c3.metric("Valid fact citations", f"{v['refs_total'] - len(v['refs_invalid'])}/{v['refs_total']}", border=True)
    c4.metric("Claims with evidence", f"{v['claims_total'] - v['claims_without_evidence']}/{v['claims_total']}",
              border=True)
    if v["numbers_unverified"]:
        st.error("Numbers not found in the computed data, so treat them as unreliable: "
                 + ", ".join(v["numbers_unverified"]))
    if v["refs_invalid"]:
        st.error("Cited fact IDs that do not exist: " + ", ".join(v["refs_invalid"]))
    if v["numbers_miscited"]:
        st.warning("Numbers that exist in the data but not in the facts their item cites (right number, "
                   "wrong citation): " + "; ".join(v["numbers_miscited"]))

    st.markdown(f"#### {rv['verdict']}")
    dc = rv["decision_challenge"]
    (st.success if dc["agrees"] else st.warning)(
        ("Agrees with the rule-based decision. " if dc["agrees"] else "Challenges the rule-based decision "
         "(for human review; the decision itself is unchanged). ") + dc["comment"])
    st.markdown(rv["memo"])

    st.markdown("##### Linked risk signals")
    if not rv["linked_signals"]:
        st.caption("No linked patterns found.")
    for sig in rv["linked_signals"]:
        st.markdown(
            f'<div style="border-left:4px solid {SEV_COLOR[sig["severity"]]};padding:0.4rem 0.8rem;margin:0.5rem 0;'
            f'background:#FFFFFF;border-radius:4px"><b>{sig["title"]}</b> '
            f'<span style="color:{SEV_COLOR[sig["severity"]]};font-size:0.8rem;text-transform:uppercase">'
            f'{sig["severity"]}</span><div style="margin:0.2rem 0 0.35rem 0">{sig["explanation"]}</div>'
            f'{evidence_chips(sig["evidence"])}</div>', unsafe_allow_html=True)

    c1, c2 = st.columns(2)
    with c1:
        st.markdown("##### Against peers")
        if rv["peer_anomalies"]:
            for a in rv["peer_anomalies"]:
                st.markdown(f"**{a['metric']}**: {a['explanation']}<br>{evidence_chips(a['evidence'])}",
                            unsafe_allow_html=True)
        else:
            st.caption("No material gaps against peers, or no peers given.")
    with c2:
        st.markdown("##### Early-warning watchlist")
        for w in rv["watchlist"]:
            st.markdown(f"**{w['signal']}**: {w['trigger']}<br>{evidence_chips(w['evidence'])}",
                        unsafe_allow_html=True)

    st.markdown("##### Due-diligence questions before sanction")
    for i, q in enumerate(rv["due_diligence_questions"], 1):
        st.markdown(f"{i}. **{q['question']}**<br><span style='color:#5B6775;font-size:0.88rem'>"
                    f"Ask: {q['ask']} · Why: {q['why']}</span>", unsafe_allow_html=True)

    with st.expander("Evidence pack sent to the AI (every number it may use)"):
        ev = review["evidence"]
        st.dataframe(pd.DataFrame([{"Fact ID": k, "Fact": f["label"], "Value": f["display"]}
                                   for k, f in ev["facts"].items()]),
                     width="stretch", hide_index=True, height=360)
    with st.expander("Prompt and raw response"):
        st.markdown("**System prompt**")
        st.code(review["system"], language="text")
        st.markdown("**User prompt** (decision, peer anomalies and the fact list)")
        st.code(review["prompt"], language="json")
        if review["meta"].get("raw"):
            st.markdown(f"**Raw model response** · {review['meta'].get('input_tokens')} input / "
                        f"{review['meta'].get('output_tokens')} output tokens")
            st.code(review["meta"]["raw"], language="json")
    st.caption("All figures are computed in Python. The AI may only cite them; the fact check above confirms it "
               "did. Every call is logged to logs/ai_calls.jsonl. Screening signals, not proof of fraud.")

# 9. Data --------------------------------------------------------------------
with tabs[10]:
    st.markdown("**Extracted line items (₹ crore)**")
    li = items.T.rename(index=F.ITEM_LABELS)
    src = pd.Series({F.ITEM_LABELS.get(k, k): (v or "missing") for k, v in report["sources"].items()})
    li["Yahoo label"] = src.reindex(li.index).fillna("derived")
    number_table(li, "{:,.0f}", cols=years)
    st.markdown("**Ratios**")
    rt = ratios.T.rename(index=F.RATIO_LABELS)
    number_table(rt, "{:.2f}")
    csv = pd.concat([li.drop(columns="Yahoo label"), rt]).to_csv().encode("utf-8")
    c1, c2 = st.columns(2)
    c1.download_button("Download calculation workbook (Excel)",
                       W.build_workbook([report] + st.session_state.get("peers", [])),
                       file_name=f"{report['ticker']}_credit_radar.xlsx", type="primary",
                       mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                       help="Ratios and the full CEWS rebuilt as live Excel formulas, with a check against "
                            "this app's values. Excel calculates them when the file is opened.")
    c2.download_button("Download CSV", csv, file_name=f"{report['ticker']}_forensics.csv", mime="text/csv")

# Credit memo (filled here so it carries the stress scenario set in the Stress test tab) and footer
memo_slot.download_button(
    "Download credit memo (Word)",
    M.build_memo(report, review, st.session_state.get("stress"), st.session_state.get("sweep")),
    file_name=f"{report['ticker']}_credit_memo.docx",
    mime="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    help="Committee-ready memo: recommendation, key numbers, CEWS drivers, red flags, the stress scenario "
         "currently set, suggested conditions, the AI review and due-diligence questions.")
st.divider()
st.caption(f"{AUTHOR} · Credit early-warning radar · Screening signals from public data, not proof of fraud.")
