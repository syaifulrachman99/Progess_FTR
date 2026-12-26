import re
import time
import urllib.parse
from datetime import datetime, timedelta, timezone
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

st.set_page_config(page_title="Dashboard Monitoring FTR", layout="wide")

SHEET_URL = "https://docs.google.com/spreadsheets/d/1qbGJUHhpExzPT8hlajhQbhpN3U8E0f-GQOn4J9Nh7vc/edit?usp=sharing"
SHEET_TABS = ["PLAN_FTR", "PIC reporting"]
# Isi gid tab jika ingin memakai export CSV langsung (lebih aman untuk kolom campuran hasil copy-paste Excel)
SHEET_GIDS = {
    "PLAN_FTR": "919788968",
}

TOTAL_COLOR = "#6366F1"  # Indigo: kontras jelas di Light mode & Dark mode
STATUS_ORDER = ["on plan", "On Cek", "Submit", "Hold", "re DT"]
STATUS_COLORS = {
    "on plan": "#D97706",
    "On Cek": "#3B82F6",
    "Submit": "#059669",
    "Hold": "#64748B",   # Slate abu-abu: kontras jelas di Light/Dark & beda dari status lain
    "re DT": "#EF4444",
}

GRID_COLOR = "rgba(148, 163, 184, 0.25)"
ZERO_LINE_COLOR = "rgba(148, 163, 184, 0.40)"
BAR_SELECT_LINE = "rgba(148, 163, 184, 0.95)"

MONTH_ID_MAP = {
    r"\bjanuari\b|\bjan\b": "Jan",
    r"\bfebruari\b|\bfeb\b|\bpeb\b": "Feb",
    r"\bmaret\b|\bmar\b": "Mar",
    r"\bapril\b|\bapr\b": "Apr",
    r"\bmei\b": "May",
    r"\bjuni\b|\bjun\b": "Jun",
    r"\bjuli\b|\bjul\b": "Jul",
    r"\bagustus\b|\bagu\b|\bagt\b|\baug\b": "Aug",
    r"\bseptember\b|\bsep\b|\bsept\b": "Sep",
    r"\boktober\b|\bokt\b|\boct\b": "Oct",
    r"\bnovember\b|\bnov\b|\bnop\b": "Nov",
    r"\bdesember\b|\bdes\b|\bdec\b": "Dec",
}

DATE_EMPTY_LABEL = "(Tanggal Kosong / Cek Format)"
REMARK_EMPTY_LABEL = "(Kosong)"

# Warna kartu otomatis mengikuti tema Streamlit (Light / Dark / System)
st.markdown("""
<style>
.kpi-card {
    background: var(--secondary-background-color);
    border: 1px solid rgba(148, 163, 184, 0.35);
    border-radius: 10px;
    padding: 12px 12px 10px 12px;
    box-shadow: 0 1px 2px rgba(0, 0, 0, 0.08);
    margin-bottom: 6px;
}
.kpi-label {
    font-size: 0.86rem;
    font-weight: 700;
    color: var(--text-color);
    opacity: 0.90;
    margin-bottom: 2px;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
}
.kpi-value {
    font-size: 1.9rem;
    font-weight: 800;
    line-height: 1.15;
}
.kpi-sub {
    font-size: 0.76rem;
    color: var(--text-color);
    opacity: 0.72;
    margin-top: 4px;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
}
</style>
""", unsafe_allow_html=True)

def hex_to_rgba(hex_color: str, alpha: float = 1.0) -> str:
    h = hex_color.lstrip("#")
    r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    return f"rgba({r}, {g}, {b}, {alpha})"

def clean_text(series: pd.Series) -> pd.Series:
    """Bersihkan spasi tersembunyi (\xa0) & spasi berlebih hasil copy-paste dari Excel."""
    return (
        series.fillna("")
        .astype(str)
        .str.replace("\xa0", " ", regex=False)
        .str.replace(r"[\r\n\t]+", " ", regex=True)
        .str.strip()
    )

def parse_sheet_date(series: pd.Series) -> pd.Series:
    """Mendukung format tanggal bahasa Indonesia, Inggris, maupun campuran (mis. '26-Des-26' & '25-Dec-26')."""
    def replace_id_month(val):
        out = str(val).replace("\xa0", " ").strip()
        if not out or out.lower() in ("nan", "none"):
            return ""
        for pat, eng in MONTH_ID_MAP.items():
            out = re.sub(pat, eng, out, flags=re.IGNORECASE)
        return out

    cleaned = series.apply(replace_id_month)
    try:
        return pd.to_datetime(cleaned, dayfirst=True, format="mixed", errors="coerce").dt.date
    except TypeError:
        return pd.to_datetime(cleaned, dayfirst=True, errors="coerce").dt.date

def normalize_status(val) -> str:
    s = str(val).strip().lower()
    mapping = {
        "on plan": "on plan",
        "on cek": "On Cek",
        "submit": "Submit",
        "hold": "Hold",
        "on hold": "Hold",
        "re dt": "re DT",
    }
    return mapping.get(s, str(val).strip())

def normalize_remark(val) -> str:
    s = str(val).strip()
    if not s:
        return "Kosong"
    low = s.lower()
    if low == "on plan":
        return "On Plan"
    return re.sub(r"\bmc\b", "MC", s.title(), flags=re.IGNORECASE)

def resolve_col_name(df: pd.DataFrame, target: str):
    """Cari nama kolom secara case-insensitive (mis. 'Remark' atau 'remark')."""
    for c in df.columns:
        if c.strip().lower() == target.strip().lower():
            return c
    return None

@st.cache_data(ttl=10, show_spinner="Mengambil data terbaru dari Google Sheets...")
def load_gsheet(sheet_url: str, tab_name: str, cache_buster: int = 0) -> tuple[pd.DataFrame, str]:
    m = re.search(r"/d/([a-zA-Z0-9_-]+)", sheet_url)
    if not m:
        raise ValueError("URL Google Sheets tidak valid.")
    sheet_id = m.group(1)
    gid = SHEET_GIDS.get(tab_name)
    encoded_tab = urllib.parse.quote(tab_name.strip())

    candidates = []
    if gid:
        candidates.append((
            "export CSV",
            f"https://docs.google.com/spreadsheets/d/{sheet_id}/export?format=csv&gid={gid}&_ts={cache_buster}",
        ))
    candidates.append((
        "gviz CSV",
        f"https://docs.google.com/spreadsheets/d/{sheet_id}/gviz/tq?tqx=out:csv&sheet={encoded_tab}&_ts={cache_buster}",
    ))

    last_err = None
    for src_label, csv_url in candidates:
        try:
            df = pd.read_csv(csv_url, dtype=str, keep_default_na=False)
            df.columns = [str(c).replace("\xa0", " ").strip() for c in df.columns]
            df = df.loc[:, ~pd.Index(df.columns).str.startswith("Unnamed")].copy()
            return df, src_label
        except Exception as e:
            last_err = e
    raise last_err

if "selected_status" not in st.session_state:
    st.session_state["selected_status"] = None
if "last_chart_pt" not in st.session_state:
    st.session_state["last_chart_pt"] = None
if "selected_remark" not in st.session_state:
    st.session_state["selected_remark"] = None
if "last_remark_pt" not in st.session_state:
    st.session_state["last_remark_pt"] = None
if "refresh_tick" not in st.session_state:
    st.session_state["refresh_tick"] = 0

def set_status(status_val):
    st.session_state["selected_status"] = status_val

def set_remark(remark_val):
    st.session_state["selected_remark"] = remark_val

def on_tab_change():
    st.session_state["selected_status"] = None
    st.session_state["last_chart_pt"] = None
    st.session_state["selected_remark"] = None
    st.session_state["last_remark_pt"] = None

# --- Header + Dropdown Pilihan Tab Sheet + Tombol Refresh ---
h_left, h_mid, h_right = st.columns([3.2, 1.4, 1.0])
with h_left:
    st.title("Dashboard Monitoring FTR")
with h_mid:
    tab_name = st.selectbox(
        "Nama Tab Sheet",
        options=SHEET_TABS,
        index=0,
        on_change=on_tab_change,
    )
with h_right:
    st.write("")
    st.write("")
    if st.button("Refresh Data", use_container_width=True, type="primary"):
        st.cache_data.clear()
        st.session_state["refresh_tick"] = int(time.time())
        st.rerun()

try:
    df, source_mode = load_gsheet(SHEET_URL, tab_name, st.session_state["refresh_tick"])
except Exception as e:
    st.error(
        "Gagal membaca Google Sheets. Pastikan akses 'Anyone with the link' aktif "
        f"dan nama tab '{tab_name}' sesuai. Detail: {e}"
    )
    st.stop()

now_wib = datetime.now(timezone(timedelta(hours=7))).strftime("%H:%M:%S WIB")

# ==========================================================
# TAMPILAN 1: TAB PLAN_FTR
# ==========================================================
if tab_name == "PLAN_FTR":
    required_cols = ["Plan Report_Date", "SITE ID", "Region", "PIC Reporting", "PIC Review", "Report Status"]
    missing = [c for c in required_cols if c not in df.columns]
    if missing:
        st.error(f"Kolom wajib tidak ditemukan pada tab '{tab_name}': {missing}")
        st.stop()

    # Deteksi kolom Remark tanpa sensitif huruf besar/kecil ('Remark' / 'remark')
    remark_col_raw = resolve_col_name(df, "Remark")
    if remark_col_raw and remark_col_raw != "Remark":
        df = df.rename(columns={remark_col_raw: "Remark"})
    elif remark_col_raw is None:
        df["Remark"] = ""

    for col in [
        "Plan Report_Date", "SITE ID", "SITE NAME", "Region",
        "Band Submit", "PIC Reporting", "PIC Review", "Report Status", "Remark",
    ]:
        if col in df.columns:
            df[col] = clean_text(df[col])

    df = df[df["SITE ID"] != ""].copy()
    df["Tanggal Asli"] = df["Plan Report_Date"]
    df["Plan Report_Date"] = parse_sheet_date(df["Plan Report_Date"])
    df["Tanggal Filter"] = df["Plan Report_Date"].apply(
        lambda d: DATE_EMPTY_LABEL if pd.isna(d) else str(d)
    )
    df["Status Rapi"] = df["Report Status"].apply(normalize_status)
    df["Remark Filter"] = df["Remark"].replace("", REMARK_EMPTY_LABEL)

    date_options = sorted(df["Tanggal Filter"].unique().tolist())
    reviews = sorted([r for r in df["PIC Review"].unique() if r])
    regions = sorted([r for r in df["Region"].unique() if r])
    remark_options = sorted([r for r in df["Remark Filter"].unique() if r])

    st.caption(
        f"Sumber: `{source_mode}` | Tab: `{tab_name}` | Total terbaca: **{len(df)} baris** "
        f"| Tanggal: `{', '.join(date_options)}` | Dicek pukul `{now_wib}`"
    )

    f1, f2, f3, f4 = st.columns(4)
    with f1:
        sel_dates = st.multiselect(
            "Plan Report_Date",
            date_options,
            default=date_options,
            key=f"ms_date_{'|'.join(date_options)}",
        )
    with f2:
        sel_reviews = st.multiselect(
            "PIC Review",
            reviews,
            default=reviews,
            key=f"ms_rev_{'|'.join(reviews)}",
        )
    with f3:
        sel_regions = st.multiselect(
            "Region",
            regions,
            default=regions,
            key=f"ms_reg_{'|'.join(regions)}",
        )
    with f4:
        sel_remarks = st.multiselect(
            "Remark",
            remark_options,
            default=[],
            placeholder="Semua Remark",
            key=f"ms_plan_rem_{'|'.join(remark_options)}",
        )

    df_filt = df.copy()
    if sel_dates:
        df_filt = df_filt[df_filt["Tanggal Filter"].isin(sel_dates)]
    if sel_reviews:
        df_filt = df_filt[df_filt["PIC Review"].isin(sel_reviews)]
    if sel_regions:
        df_filt = df_filt[df_filt["Region"].isin(sel_regions)]
    if sel_remarks:
        df_filt = df_filt[df_filt["Remark Filter"].isin(sel_remarks)]

    total_site = int(df_filt["SITE ID"].nunique())

    def status_stats(st_name: str):
        sub = df_filt[df_filt["Status Rapi"] == st_name]
        cnt_site = int(sub["SITE ID"].nunique())
        cnt_pic = int(sub["PIC Reporting"].nunique())
        pct = (cnt_site / total_site * 100) if total_site > 0 else 0.0
        return cnt_site, cnt_pic, f"{pct:.1f}%".replace(".", ",")

    kpi_defs = [
        ("Jumlah SITE ID", total_site, "100,0% total plan", TOTAL_COLOR, None, "Semua"),
        ("on plan", *status_stats("on plan"), STATUS_COLORS["on plan"], "on plan"),
        ("On Cek", *status_stats("On Cek"), STATUS_COLORS["On Cek"], "On Cek"),
        ("Submit", *status_stats("Submit"), STATUS_COLORS["Submit"], "Submit"),
        ("Hold", *status_stats("Hold"), STATUS_COLORS["Hold"], "Hold"),
        ("re DT", *status_stats("re DT"), STATUS_COLORS["re DT"], "re DT"),
    ]

    cols_kpi = st.columns(6)
    for col, item in zip(cols_kpi, kpi_defs):
        with col:
            if item[0] == "Jumlah SITE ID":
                label, val, sub_txt, color, target, btn_txt = item
                val_color = "var(--text-color)"
            else:
                label, val, cnt_pic, pct_txt, color, target = item
                sub_txt = f"{pct_txt} ({cnt_pic} PIC)" if val > 0 else "0,0% (0 PIC)"
                btn_txt = f"Filter {label}"
                val_color = color

            is_active = (st.session_state["selected_status"] == target)
            border_css = (
                f"border-top: 6px solid {color}; outline: 2px solid {color};"
                if is_active
                else f"border-top: 6px solid {color};"
            )
            st.markdown(
                f'<div class="kpi-card" style="{border_css}">'
                f'<div class="kpi-label">{label}</div>'
                f'<div class="kpi-value" style="color:{val_color};">{val}</div>'
                f'<div class="kpi-sub">{sub_txt}</div>'
                f'</div>',
                unsafe_allow_html=True,
            )
            st.button(
                btn_txt,
                key=f"btn_{target or 'all'}",
                use_container_width=True,
                on_click=set_status,
                args=(target,),
            )

    st.divider()

    selected_status = st.session_state["selected_status"]
    col_left, col_right = st.columns([1.05, 1.2])

    with col_left:
        status_vals = [int(df_filt.loc[df_filt["Status Rapi"] == s, "SITE ID"].nunique()) for s in STATUS_ORDER]
        bar_colors = [
            hex_to_rgba(STATUS_COLORS[s], 1.0 if (selected_status is None or s == selected_status) else 0.32)
            for s in STATUS_ORDER
        ]
        fig_status = go.Figure(
            data=[
                go.Bar(
                    x=STATUS_ORDER,
                    y=status_vals,
                    marker_color=bar_colors,
                    marker_line_color=[
                        BAR_SELECT_LINE if s == selected_status else "rgba(0,0,0,0)"
                        for s in STATUS_ORDER
                    ],
                    marker_line_width=[2.0 if s == selected_status else 0 for s in STATUS_ORDER],
                    text=[
                        f"<b>{v}</b><br>({v/total_site*100:.1f}%)".replace(".", ",") if total_site > 0 else "0"
                        for v in status_vals
                    ],
                    textposition="outside",
                    cliponaxis=False,
                )
            ]
        )
        fig_status.update_layout(
            title="1. Report Status (Klik Batang untuk Filter)",
            yaxis_title="Jumlah SITE ID",
            yaxis=dict(
                range=[0, max(status_vals + [5]) * 1.28],
                gridcolor=GRID_COLOR,
                zerolinecolor=ZERO_LINE_COLOR,
            ),
            plot_bgcolor="rgba(0,0,0,0)",
            paper_bgcolor="rgba(0,0,0,0)",
            margin=dict(l=20, r=20, t=55, b=20),
            height=440,
        )
        event = st.plotly_chart(
            fig_status,
            use_container_width=True,
            theme="streamlit",
            on_select="rerun",
            selection_mode="points",
            key="chart_status",
        )
        pts = getattr(getattr(event, "selection", None), "points", []) if event else []
        curr_pt = pts[0].get("x") if pts else None
        if curr_pt != st.session_state["last_chart_pt"]:
            st.session_state["last_chart_pt"] = curr_pt
            st.session_state["selected_status"] = curr_pt
            st.rerun()

    with col_right:
        sub_df = df_filt[df_filt["Status Rapi"] == selected_status] if selected_status else df_filt
        title_label = selected_status if selected_status else "Semua Status"
        if sub_df.empty:
            st.subheader(f"2. PIC Reporting ({title_label})")
            st.info(f"Belum ada site dengan status **{title_label}** pada filter saat ini.")
        else:
            pic_df = (
                sub_df.groupby("PIC Reporting")["SITE ID"]
                .nunique()
                .reset_index(name="Jumlah")
                .sort_values(["Jumlah", "PIC Reporting"], ascending=[True, False])
            )
            fig_pic = go.Figure(
                data=[
                    go.Bar(
                        x=pic_df["Jumlah"],
                        y=pic_df["PIC Reporting"],
                        orientation="h",
                        marker_color=STATUS_COLORS.get(selected_status, TOTAL_COLOR),
                        text=pic_df["Jumlah"],
                        textposition="outside",
                        cliponaxis=False,
                    )
                ]
            )
            fig_pic.update_layout(
                title=f"2. PIC Reporting ({title_label}) — {len(pic_df)} PIC, {int(pic_df['Jumlah'].sum())} Site",
                xaxis_title="Jumlah SITE ID",
                xaxis=dict(
                    dtick=1,
                    range=[0, max(int(pic_df["Jumlah"].max()), 1) * 1.25],
                    gridcolor=GRID_COLOR,
                    zerolinecolor=ZERO_LINE_COLOR,
                ),
                plot_bgcolor="rgba(0,0,0,0)",
                paper_bgcolor="rgba(0,0,0,0)",
                margin=dict(l=10, r=30, t=55, b=20),
                height=max(440, len(pic_df) * 22 + 110),
            )
            st.plotly_chart(fig_pic, use_container_width=True, theme="streamlit")

    st.subheader(f"Detail Site ({selected_status or 'Semua Status'})")
    detail_cols = [
        c for c in [
            "Plan Report_Date", "Tanggal Asli", "SITE ID", "SITE NAME",
            "Region", "Band Submit", "PIC Reporting", "PIC Review",
            "Report Status", "Remark",
        ]
        if c in sub_df.columns
    ]
    st.dataframe(sub_df[detail_cols].reset_index(drop=True), use_container_width=True, hide_index=True)

# ==========================================================
# TAMPILAN 2: TAB PIC reporting
# ==========================================================
elif tab_name == "PIC reporting":
    required_cols = ["PTNW ID", "Nama", "SOW", "Remark"]
    missing = [c for c in required_cols if c not in df.columns]
    if missing:
        st.error(f"Kolom wajib tidak ditemukan pada tab '{tab_name}': {missing}")
        st.stop()

    for col in ["No", "PTNW ID", "Nama", "SOW", "Remark"]:
        if col in df.columns:
            df[col] = clean_text(df[col])

    df = df[df["PTNW ID"] != ""].copy()
    df["Remark Rapi"] = df["Remark"].apply(normalize_remark)

    sow_opts = sorted([s for s in df["SOW"].unique() if s])
    remark_opts = sorted(df["Remark Rapi"].unique().tolist())

    st.caption(
        f"Sumber: `{source_mode}` | Tab: `{tab_name}` | Total terbaca: **{len(df)} baris** "
        f"| Dicek pukul `{now_wib}`"
    )

    f1, f2 = st.columns(2)
    with f1:
        sel_sow = st.multiselect(
            "SOW",
            sow_opts,
            default=sow_opts,
            key=f"ms_sow_{'|'.join(sow_opts)}",
        )
    with f2:
        sel_remarks = st.multiselect(
            "Remark",
            remark_opts,
            default=remark_opts,
            key=f"ms_rem_{'|'.join(remark_opts)}",
        )

    df_filt = df.copy()
    if sel_sow:
        df_filt = df_filt[df_filt["SOW"].isin(sel_sow)]
    if sel_remarks:
        df_filt = df_filt[df_filt["Remark Rapi"].isin(sel_remarks)]

    total_pic = int(df_filt["PTNW ID"].nunique())
    cnt_on_plan = int(df_filt.loc[df_filt["Remark Rapi"] == "On Plan", "PTNW ID"].nunique())
    cnt_non_plan = total_pic - cnt_on_plan
    pct_on_plan = f"{(cnt_on_plan / total_pic * 100):.1f}%".replace(".", ",") if total_pic > 0 else "0,0%"
    pct_non_plan = f"{(cnt_non_plan / total_pic * 100):.1f}%".replace(".", ",") if total_pic > 0 else "0,0%"

    kpi_pic = [
        ("Total PIC Reporting", total_pic, "100,0% terdaftar", TOTAL_COLOR, "var(--text-color)", None, "Tampilkan Semua"),
        ("On Plan", cnt_on_plan, f"{pct_on_plan} aktif", "#059669", "#059669", "On Plan", "Filter On Plan"),
        ("Tidak On Plan (Ijin / Lainnya)", cnt_non_plan, f"{pct_non_plan} tidak aktif", "#D97706", "#D97706", "__NON_PLAN__", "Filter Ijin / Lainnya"),
    ]

    cols_kpi = st.columns(3)
    for col, (label, val, sub_txt, color, val_color, target, btn_txt) in zip(cols_kpi, kpi_pic):
        with col:
            is_active = (st.session_state["selected_remark"] == target)
            border_css = (
                f"border-top: 6px solid {color}; outline: 2px solid {color};"
                if is_active
                else f"border-top: 6px solid {color};"
            )
            st.markdown(
                f'<div class="kpi-card" style="{border_css}">'
                f'<div class="kpi-label">{label}</div>'
                f'<div class="kpi-value" style="color:{val_color};">{val}</div>'
                f'<div class="kpi-sub">{sub_txt}</div>'
                f'</div>',
                unsafe_allow_html=True,
            )
            st.button(
                btn_txt,
                key=f"btn_pic_{target or 'all'}",
                use_container_width=True,
                on_click=set_remark,
                args=(target,),
            )

    st.divider()

    selected_remark = st.session_state["selected_remark"]
    col_l, col_r = st.columns([1.0, 1.5])

    with col_l:
        rem_df = (
            df_filt.groupby("Remark Rapi")["PTNW ID"]
            .nunique()
            .reset_index(name="Jumlah")
            .sort_values(["Jumlah", "Remark Rapi"], ascending=[False, True])
        )
        bar_colors = []
        for r in rem_df["Remark Rapi"]:
            base_c = "#059669" if r == "On Plan" else "#D97706"
            alpha = 1.0 if (selected_remark is None or (selected_remark == "__NON_PLAN__" and r != "On Plan") or r == selected_remark) else 0.32
            bar_colors.append(hex_to_rgba(base_c, alpha))
        fig_rem = go.Figure(
            data=[
                go.Bar(
                    x=rem_df["Remark Rapi"],
                    y=rem_df["Jumlah"],
                    marker_color=bar_colors,
                    marker_line_color=[
                        BAR_SELECT_LINE if r == selected_remark else "rgba(0,0,0,0)"
                        for r in rem_df["Remark Rapi"]
                    ],
                    marker_line_width=[2.0 if r == selected_remark else 0 for r in rem_df["Remark Rapi"]],
                    text=[
                        f"<b>{v}</b><br>({v/total_pic*100:.1f}%)".replace(".", ",") if total_pic > 0 else "0"
                        for v in rem_df["Jumlah"]
                    ],
                    textposition="outside",
                    cliponaxis=False,
                )
            ]
        )
        fig_rem.update_layout(
            title="Distribusi Remark PIC (Klik Batang untuk Filter)",
            yaxis_title="Jumlah PIC",
            yaxis=dict(
                range=[0, max(int(rem_df["Jumlah"].max()) if not rem_df.empty else 5, 5) * 1.28],
                gridcolor=GRID_COLOR,
                zerolinecolor=ZERO_LINE_COLOR,
            ),
            plot_bgcolor="rgba(0,0,0,0)",
            paper_bgcolor="rgba(0,0,0,0)",
            margin=dict(l=20, r=20, t=55, b=20),
            height=400,
        )
        ev_rem = st.plotly_chart(
            fig_rem,
            use_container_width=True,
            theme="streamlit",
            on_select="rerun",
            selection_mode="points",
            key="chart_remark",
        )
        pts_r = getattr(getattr(ev_rem, "selection", None), "points", []) if ev_rem else []
        curr_r = pts_r[0].get("x") if pts_r else None
        if curr_r != st.session_state["last_remark_pt"]:
            st.session_state["last_remark_pt"] = curr_r
            st.session_state["selected_remark"] = curr_r
            st.rerun()

    with col_r:
        if selected_remark == "__NON_PLAN__":
            sub_pic = df_filt[df_filt["Remark Rapi"] != "On Plan"]
            lbl = "Tidak On Plan (Ijin / Lainnya)"
        elif selected_remark:
            sub_pic = df_filt[df_filt["Remark Rapi"] == selected_remark]
            lbl = selected_remark
        else:
            sub_pic = df_filt
            lbl = "Semua Remark"

        st.subheader(f"Daftar PIC Reporting ({lbl}) — {int(sub_pic['PTNW ID'].nunique())} Orang")
        show_cols = [c for c in ["No", "PTNW ID", "Nama", "SOW", "Remark"] if c in sub_pic.columns]
        st.dataframe(sub_pic[show_cols].reset_index(drop=True), use_container_width=True, hide_index=True, height=390)
