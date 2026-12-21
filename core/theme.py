from __future__ import annotations

import json
import os
import re
import webbrowser
from datetime import date, datetime
from pathlib import Path
from uuid import uuid4

import pandas as pd
import plotly.graph_objects as go
from plotly.offline import get_plotlyjs, get_plotlyjs_version

from core.fetch import CHARTS_DIR

FONT_FAMILY = "Microsoft YaHei UI, Microsoft YaHei, PingFang SC, Arial, sans-serif"

TITLE_FONT_PX = 30
SUBTITLE_FONT_PX = 19
SUBTITLE_SPAN_PX = 21
SUBTITLE_HERO_PX = 25
SUBTITLE_NUM_PX = 22
AXIS_TITLE_PX = 17
TICK_FONT_PX = 16.5
LEGEND_FONT_PX = 17
FOOTER_FONT_PX = 15
BUTTON_FONT_PX = 16
HOVER_FONT_PX = 16
BADGE_FONT_PX = 17
TITLE_GAP_HTML = "<br><span style='font-size:12px;'>\u200b</span><br>"

PALETTE = {
    "price": "#C45146",        # 砖红：股价、总市值
    "valuation": "#3565A8",    # 深海蓝：PE、PB、PS
    "bar_blue": "#83A9D4",     # 柔和蓝：净利润、营收柱状图
    "bar_axis": "#4F79A8",     # 柱状图对应左轴文字色
    "dividend": "#278C80",     # 青绿：股息率、分红、现金流
    "median": "#B58B46",       # 暗金：历史均值参考线
    "band": "#E5E9EF",         # 浅蓝灰：20%~80%历史分位带
    "band_edge": "#94A3B8",    # 灰蓝：20%/80%分位线
    "line_red": "#C45146",
    "line_blue": "#3565A8",
    "green": "#278C80",
    "orange": "#B58B46",
    "red": "#B84A42",
    "text": "#1E293B",
    "muted": "#475569",
    "footer": "#64748B",
    "axis_label": "#475569",
    "grid": "#EEF1F5",
    "band_grid": "rgba(71, 93, 121, 0.14)",  # 半透明横网格，在分位带内外均可见
    "axis_line": "#CBD5E1",
    "button_bg": "#F5F7FA",
    "button_active": "#2563EB",
}

DEFAULT_RANGE_BUTTONS = [
    dict(count=6, label="半年", step="month", stepmode="backward"),
    dict(count=1, label="1年", step="year", stepmode="backward"),
    dict(count=2, label="2年", step="year", stepmode="backward"),
    dict(count=3, label="3年", step="year", stepmode="backward"),
    dict(count=5, label="5年", step="year", stepmode="backward"),
    dict(count=10, label="10年", step="year", stepmode="backward"),
    dict(count=20, label="20年", step="year", stepmode="backward"),
    dict(step="all", label="全部"),
]
_DATED_NAME = re.compile(r"^(\d{4}-\d{2}-\d{2})-(.+)$")

def hex_to_rgba(hex_color: str, alpha: float) -> str:
    """Convert a #RRGGBB hex color from PALETTE into a Plotly rgba() fill string."""
    raw = hex_color.lstrip("#")
    if len(raw) != 6:
        raise ValueError(f"Expected #RRGGBB hex color, got: {hex_color}")
    r, g, b = int(raw[0:2], 16), int(raw[2:4], 16), int(raw[4:6], 16)
    return f"rgba({r}, {g}, {b}, {alpha:.2f})"


_INTERACTION_JS_PATH = Path(__file__).resolve().parent / "assets" / "chart_interactions.js"
AUTO_Y_RESCALE_JS = _INTERACTION_JS_PATH.read_text(encoding="utf-8")
_CHARTS_INDEX_HTML = (_INTERACTION_JS_PATH.parent / "charts_index.html").read_text(encoding="utf-8")
DEFAULT_NAVIGATOR_FILENAME = "股票研究图表导航.html"
_SUBJECT_WITH_CODE = re.compile(r"^(.+?)\(([^()]+)\)$")


def build_range_buttons(
    data_span_years: float | None = None,
    min_years: float = 0.0,
    date_bounds: tuple[object, object] | None = None,
) -> list[dict]:
    """Anchor ranges to the latest observation, with a fixed ten-year view when dates are known."""
    buttons = []
    min_ts = pd.Timestamp(date_bounds[0]) if date_bounds is not None else None
    max_ts = pd.Timestamp(date_bounds[1]) if date_bounds is not None else None

    for btn in DEFAULT_RANGE_BUTTONS:
        if btn.get("step") == "all":
            if min_ts is not None and max_ts is not None:
                buttons.append(
                    dict(
                        label="全部",
                        method="relayout",
                        args=[{
                            "xaxis.range": [min_ts.strftime("%Y-%m-%d"), max_ts.strftime("%Y-%m-%d")],
                            "xaxis.autorange": False,
                        }],
                    )
                )
            else:
                buttons.append(btn)
            continue

        cnt = int(btn.get("count", 0))
        req_years = cnt / 12.0 if btn.get("step") == "month" else float(cnt)
        fixed_ten_years = req_years == 10 and date_bounds is not None
        if req_years + 1e-6 < min_years:
            continue
        if not fixed_ten_years and data_span_years is not None and req_years > data_span_years + 0.05:
            continue

        if min_ts is not None and max_ts is not None:
            offset = pd.DateOffset(months=cnt) if btn.get("step") == "month" else pd.DateOffset(years=cnt)
            start_ts = max_ts - offset
            if not fixed_ten_years:
                start_ts = max(min_ts, start_ts)
            buttons.append(
                dict(
                    label=btn["label"],
                    method="relayout",
                    args=[{
                        "xaxis.range": [start_ts.strftime("%Y-%m-%d"), max_ts.strftime("%Y-%m-%d")],
                        "xaxis.autorange": False,
                    }],
                )
            )
        else:
            buttons.append(btn)

    if not buttons:
        return [dict(step="all", label="全部")]
    return buttons


def append_updatemenu(fig: go.Figure, menu: dict) -> None:
    """Append an updatemenu entry without overwriting existing control bars."""
    menus = list(fig.layout.updatemenus or [])
    menus.append({"bordercolor": PALETTE["axis_line"], "borderwidth": 1, **menu})
    fig.update_layout(updatemenus=menus)


def build_plotly_config(filename: str) -> dict:
    """Standard interactive config with responsive sizing and 2x PNG export."""
    return {
        "responsive": True,
        "displaylogo": False,
        "toImageButtonOptions": {
            "format": "png",
            "filename": filename,
            "scale": 2,
        },
    }


def apply_standard_layout(
    fig: go.Figure,
    title: str,
    subtitle: str = "",
    left_label: str | None = None,
    right_label: str | None = None,
    footer_note: str | None = None,
    height: int | None = None,
    show_range_buttons: bool = True,
    data_span_years: float | None = None,
    min_range_years: float = 0.0,
    left_color: str | None = None,
    right_color: str | None = None,
    date_bounds: tuple[object, object] | None = None,
) -> go.Figure:
    """Apply clean institutional financial chart layout across all Plotly figures."""
    full_title = (
        f"<b style='font-size:{TITLE_FONT_PX}px;color:{PALETTE['text']};'>{title}</b>"
        f"{TITLE_GAP_HTML}<span style='font-size:{SUBTITLE_FONT_PX}px;color:{PALETTE['muted']};'>{subtitle}</span>"
        if subtitle
        else f"<b style='font-size:{TITLE_FONT_PX}px;color:{PALETTE['text']};'>{title}</b>"
    )

    annotations = list(fig.layout.annotations or [])
    if left_label:
        annotations.append(
            dict(
                text=left_label,
                x=0.0,
                y=1.012,
                xref="paper",
                yref="paper",
                xanchor="left",
                yanchor="bottom",
                showarrow=False,
                font=dict(size=AXIS_TITLE_PX, color=left_color or PALETTE["axis_label"]),
            )
        )
    if right_label:
        annotations.append(
            dict(
                text=right_label,
                x=1.0,
                y=1.012,
                xref="paper",
                yref="paper",
                xanchor="right",
                yanchor="bottom",
                showarrow=False,
                font=dict(size=AXIS_TITLE_PX, color=right_color or PALETTE["axis_label"]),
            )
        )
    if footer_note:
        annotations.append(
            dict(
                text=footer_note,
                name="chart-footer",
                x=0.0,
                y=-0.095,
                xref="paper",
                yref="paper",
                xanchor="left",
                yanchor="top",
                align="left",
                showarrow=False,
                font=dict(size=FOOTER_FONT_PX, color=PALETTE["footer"]),
            )
        )

    layout_kwargs: dict = dict(
        title=dict(text=full_title, x=0.5, xref="paper", xanchor="center", y=0.968, yanchor="top"),
        font=dict(family=FONT_FAMILY, size=16.5, color=PALETTE["text"]),
        paper_bgcolor="#FFFFFF",
        plot_bgcolor="#FFFFFF",
        autosize=True,
        hovermode="x unified",
        hoverlabel=dict(
            bgcolor="rgba(255, 255, 255, 0.96)",
            bordercolor="#CBD5E1",
            font=dict(family=FONT_FAMILY, size=HOVER_FONT_PX, color=PALETTE["text"]),
        ),
        legend=dict(
            orientation="h",
            yanchor="top",
            y=1.155,
            xanchor="center",
            x=0.5,
            itemwidth=34,
            font=dict(size=LEGEND_FONT_PX),
            bgcolor="rgba(255,255,255,0)",
        ),
        annotations=annotations,
        margin=dict(l=98, r=98, t=232, b=96, autoexpand=False),
    )
    if height is not None:
        layout_kwargs["height"] = height
    fig.update_layout(**layout_kwargs)

    xaxis_cfg: dict = dict(
        domain=[0.0, 1.0],
        showgrid=False,
        showline=True,
        linecolor=PALETTE["axis_line"],
        ticklen=6,
        tickwidth=1.2,
        tickcolor="#94A3B8",
        ticks="outside",
        minor=dict(
            ticks="outside",
            ticklen=3.5,
            tickwidth=1,
            tickcolor=PALETTE["axis_line"],
            showgrid=False,
        ),
        tickformat="%Y-%m",
        tickfont=dict(size=TICK_FONT_PX, color=PALETTE["muted"]),
    )
    if date_bounds is not None:
        min_ts = pd.Timestamp(date_bounds[0])
        max_ts = pd.Timestamp(date_bounds[1])
        xaxis_cfg["range"] = [min_ts.strftime("%Y-%m-%d"), max_ts.strftime("%Y-%m-%d")]
        xaxis_cfg["autorange"] = False
    fig.update_xaxes(**xaxis_cfg)

    if show_range_buttons:
        if date_bounds is not None:
            range_btns = build_range_buttons(
                data_span_years,
                min_years=min_range_years,
                date_bounds=date_bounds,
            )
            append_updatemenu(
                fig,
                dict(
                    type="buttons",
                    direction="right",
                    x=0.0,
                    y=1.065,
                    xanchor="left",
                    yanchor="bottom",
                    bgcolor=PALETTE["button_bg"],
                    font=dict(size=BUTTON_FONT_PX, color=PALETTE["text"]),
                    active=len(range_btns) - 1,
                    buttons=range_btns,
                ),
            )
        else:
            fig.update_layout(
                xaxis_rangeselector=dict(
                    buttons=build_range_buttons(data_span_years, min_years=min_range_years),
                    x=0.0,
                    y=1.065,
                    xanchor="left",
                    yanchor="bottom",
                    bgcolor=PALETTE["button_bg"],
                    activecolor=PALETTE["button_active"],
                    font=dict(size=BUTTON_FONT_PX, color=PALETTE["text"]),
                )
            )
    return fig


def _sanitize_path_part(text: str) -> str:
    """Sanitize a string for safe cross-platform folder and file names."""
    cleaned = re.sub(r'[<>:"/\\|?*\r\n\t]+', "-", text.strip())
    cleaned = re.sub(r"\s+", "", cleaned)
    cleaned = re.sub(r"-{2,}", "-", cleaned).strip(".- ")
    return cleaned or "chart"


def build_chart_path(
    subject: str,
    analysis_name: str,
    code: str | None = None,
    chart_date: str | date | None = None,
    base_dir: Path | None = None,
) -> Path:
    """Build a dated chart file inside a stable subject directory."""
    if chart_date is None:
        date_str = date.today().strftime("%Y-%m-%d")
    elif isinstance(chart_date, date):
        date_str = chart_date.strftime("%Y-%m-%d")
    else:
        date_str = _sanitize_path_part(str(chart_date))

    clean_subject = _sanitize_path_part(subject)
    clean_analysis = _sanitize_path_part(analysis_name)
    if code:
        clean_code = _sanitize_path_part(code.lstrip("^"))
        target_label = f"{clean_subject}({clean_code})" if clean_code else clean_subject
    else:
        target_label = clean_subject

    file_name = f"{date_str}-{target_label}-{clean_analysis}.html"
    root = CHARTS_DIR if base_dir is None else base_dir
    return root / target_label / file_name


def _cleanup_previous_dated_charts(out_path: Path) -> None:
    """Remove older HTML versions of the exact same chart in its subject directory."""
    current = _DATED_NAME.fullmatch(out_path.name)
    if not current or not current[2].startswith(f"{out_path.parent.name}-"):
        return
    for old_html in out_path.parent.glob("*.html"):
        previous = _DATED_NAME.fullmatch(old_html.name)
        if previous and previous[1] < current[1] and previous[2] == current[2]:
            old_html.unlink(missing_ok=True)


def _write_text_atomic(path: Path, content: str) -> None:
    pending = path.with_name(f".{path.name}.{uuid4().hex}.tmp")
    try:
        pending.write_text(content, encoding="utf-8")
        pending.replace(path)
    finally:
        pending.unlink(missing_ok=True)


def _ensure_local_plotly_js(out_path: Path) -> str:
    """Write a shared local plotly.min.js under _assets/ and return relative script path."""
    dated_file = _DATED_NAME.fullmatch(out_path.name)
    in_subject_folder = dated_file and dated_file[2].startswith(f"{out_path.parent.name}-")
    legacy_folder = _DATED_NAME.fullmatch(out_path.parent.name)
    assets_root = out_path.parent.parent if in_subject_folder or legacy_folder else out_path.parent
    assets_dir = assets_root / "_assets"
    assets_dir.mkdir(parents=True, exist_ok=True)
    js_path = assets_dir / "plotly.min.js"
    expected_version = f"plotly.js v{get_plotlyjs_version()}\n"
    current_header = ""
    if js_path.exists():
        with js_path.open(encoding="utf-8") as stream:
            current_header = stream.read(160)
    if expected_version not in current_header:
        _write_text_atomic(js_path, get_plotlyjs())
    return os.path.relpath(js_path, out_path.parent).replace("\\", "/")


def _estimate_legend_entry_width(
    text: str,
    font_px: float = LEGEND_FONT_PX,
    padding_px: float = 76.0,
) -> int:
    """Estimate pixel width (symbol + label + breathing room) for horizontal legend items."""
    width = 0.0
    for ch in text:
        if ord(ch) > 127:
            width += font_px
        elif ch in " .,:;|/()[]%+-":
            width += font_px * 0.36
        else:
            width += font_px * 0.56
    return int(round(width + padding_px))


def _apply_default_legend_widths(fig: go.Figure) -> None:
    """Ensure horizontal legend entries keep comfortable spacing between adjacent items."""
    legend = fig.layout.legend
    if legend is not None and legend.orientation == "v":
        return
    font_px = float(legend.font.size) if legend and legend.font and legend.font.size else LEGEND_FONT_PX
    for tr in fig.data:
        name = getattr(tr, "name", None)
        if name and getattr(tr, "showlegend", None) is not False and getattr(tr, "legendwidth", None) is None:
            tr.legendwidth = _estimate_legend_entry_width(str(name), font_px=font_px)
    for sh in fig.layout.shapes or ():
        name = getattr(sh, "name", None)
        if name and getattr(sh, "showlegend", None) is True and getattr(sh, "legendwidth", None) is None:
            sh.legendwidth = _estimate_legend_entry_width(str(name), font_px=font_px)


def save_plotly_chart(
    fig: go.Figure,
    out_path: Path,
    open_browser: bool = False,
    cleanup_old: bool = True,
) -> Path:
    """Write interactive HTML chart with shared offline JS, responsive sizing, and PNG export."""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    _apply_default_legend_widths(fig)
    config = build_plotly_config(out_path.stem)
    plotly_js_rel = _ensure_local_plotly_js(out_path)
    body = fig.to_html(
        full_html=False,
        include_plotlyjs=plotly_js_rel,
        default_width="100%",
        default_height="94vh",
        config=config,
        post_script=AUTO_Y_RESCALE_JS,
    )
    _write_text_atomic(
        out_path,
        '<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        '<style>html,body{margin:0;padding:0;background:#fff;overflow-x:hidden}</style></head>'
        f'<body>{body}</body></html>',
    )
    if cleanup_old:
        _cleanup_previous_dated_charts(out_path)
    resolved_charts_dir = CHARTS_DIR.resolve()
    if resolved_charts_dir in out_path.resolve().parents:
        build_charts_index(CHARTS_DIR)
    if open_browser:
        webbrowser.open(out_path.resolve().as_uri())
    return out_path


def _split_subject_dir_name(folder_name: str) -> tuple[str, str]:
    """Extract display name and code from a subject folder like `名称(代码)`."""
    matched = _SUBJECT_WITH_CODE.fullmatch(folder_name)
    if matched and not matched[2].endswith("起"):
        return matched[1], matched[2]
    return folder_name, ""


def _classify_subject(folder_name: str, chart_labels: list[str]) -> str:
    """Classify a chart folder into one of the dashboard's top-level categories."""
    if "温度计" in folder_name:
        return "市场温度计"
    if "跨市场" in folder_name:
        return "跨市场对比"
    if "对比" in folder_name:
        return "A股指数对比"
    if any("股价" in lbl or "TTM总营收" in lbl or "归母净利润" in lbl for lbl in chart_labels):
        return "个股研究"
    return "指数研究"


def _classify_chart_entry(label: str, category: str) -> tuple[str, str | None]:
    """Assign sub-group and caliber badge for a chart inside its subject card."""
    if category == "市场温度计":
        group = "市场总览"
    elif any(k in label for k in ("PE", "PB", "PS", "PCF", "CAPE", "股息率", "分派率", "估值分位", "巴菲特")):
        group = "估值分位"
    elif any(k in label for k in ("回撤", "对比", "净值")):
        group = "收益与回撤"
    else:
        group = "盈利、成交额与资金"

    if "全收益" in label:
        badge = "全收益"
    elif "未复权" in label or "不含分红" in label:
        badge = "仅价格"
    elif "含分红" in label or "复权" in label:
        badge = "含分红"
    elif any(k in label for k in ("价格指数", "单位净值")):
        badge = "仅价格"
    elif "股价" in label:
        badge = "股价"
    else:
        badge = None
    return group, badge


def build_charts_index(
    charts_dir: Path | None = None,
    output_path: Path | None = None,
    open_browser: bool = False,
) -> Path:
    """Scan dated chart directories and write an offline navigator HTML next to `charts/`."""
    root = CHARTS_DIR if charts_dir is None else Path(charts_dir)
    root.mkdir(parents=True, exist_ok=True)
    index_path = root.parent / DEFAULT_NAVIGATOR_FILENAME if output_path is None else Path(output_path)
    index_path.parent.mkdir(parents=True, exist_ok=True)
    base_for_links = index_path.parent.resolve()
    cat_priority = {"市场温度计": 0, "指数研究": 1, "跨市场对比": 2, "A股指数对比": 3, "个股研究": 4}

    subjects = []
    for folder in sorted(root.iterdir(), key=lambda p: p.name):
        if not folder.is_dir() or folder.name.startswith("_") or folder.name.startswith("."):
            continue
        html_files = sorted(folder.glob("*.html"))
        if not html_files:
            continue

        by_analysis: dict[str, tuple[str, Path]] = {}
        prefix = f"{folder.name}-"
        for html_path in html_files:
            dated = _DATED_NAME.fullmatch(html_path.stem)
            if dated and dated[2].startswith(prefix):
                dt_str, analysis = dated[1], dated[2][len(prefix):]
            else:
                dt_str, analysis = "", html_path.stem
            prev = by_analysis.get(analysis)
            if prev is None or dt_str >= prev[0]:
                by_analysis[analysis] = (dt_str, html_path)

        labels = list(by_analysis.keys())
        category = _classify_subject(folder.name, labels)
        name, code = _split_subject_dir_name(folder.name)
        charts_list = []
        for label, (dt_str, html_path) in by_analysis.items():
            group, badge = _classify_chart_entry(label, category)
            charts_list.append({
                "label": label,
                "date": dt_str,
                "group": group,
                "badge": badge,
                "path": os.path.relpath(html_path.resolve(), base_for_links).replace("\\", "/"),
            })
        subjects.append({
            "id": folder.name,
            "name": name,
            "code": code,
            "category": category,
            "charts": charts_list,
        })

    subjects.sort(key=lambda item: (cat_priority.get(item["category"], 9), item["name"]))
    payload = json.dumps(subjects, ensure_ascii=False).replace("</", "<\\/")
    out_html = _CHARTS_INDEX_HTML.replace("/*__CATALOG_DATA__*/[]", payload, 1)

    _write_text_atomic(index_path, out_html)
    legacy_index = root / "index.html"
    if legacy_index.resolve() != index_path.resolve():
        legacy_index.unlink(missing_ok=True)
    if open_browser:
        webbrowser.open(index_path.resolve().as_uri())
    return index_path
