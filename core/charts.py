from __future__ import annotations

from pathlib import Path

import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots

from core.fetch import (
    ensure_dirs,
    get_dividend_history,
    get_profit_report,
    get_stock_name,
    get_valuation_history,
    normalize_symbol,
)
from core.metrics import (
    calc_cagr,
    calc_drawdown,
    calc_normal_quantiles,
    calc_percentile,
    calc_ttm_dividend_yield,
    calc_ttm_from_cumulative,
    calc_volatility,
    normalize_series,
)
from core.theme import (
    BUTTON_FONT_PX,
    PALETTE,
    SUBTITLE_HERO_PX,
    SUBTITLE_NUM_PX,
    SUBTITLE_SPAN_PX,
    TICK_FONT_PX,
    TITLE_FONT_PX,
    append_updatemenu,
    apply_standard_layout,
    build_chart_path,
    hex_to_rgba,
    save_plotly_chart,
)


_Y_STANDOFF = dict(ticks="outside", ticklen=10, tickcolor="rgba(0,0,0,0)")


def _padded_axis_range(series: pd.Series, pad_ratio: float = 0.09) -> list[float]:
    """Compute a padded [low, high] y-axis range so peaks and edge annotations never clip."""
    clean = pd.to_numeric(series, errors="coerce").replace([float("inf"), -float("inf")], float("nan")).dropna()
    if clean.empty:
        return [0.0, 1.0]
    lo = float(clean.min())
    hi = float(clean.max())
    span = hi - lo
    pad = span * pad_ratio if span > 0 else max(abs(hi) * pad_ratio, 1.0)
    lower = max(0.0, lo - pad * 0.85) if lo >= 0 else lo - pad
    return [lower, hi + pad]


def _calc_span_years(dates: pd.Series) -> float | None:
    """Return total calendar span in years for a date series."""
    clean = pd.to_datetime(dates).dropna()
    if len(clean) < 2:
        return None
    return max((clean.max() - clean.min()).days / 365.25, 0.0)


def _line_gap_limits(dates: pd.Series) -> tuple[int, int]:
    gaps = dates.diff().dt.days
    median = gaps[gaps.gt(0)].median()
    typical_days = float(median) if pd.notna(median) else 1
    # Allow regular weekends, holidays, and month lengths before breaking the solid line.
    return max(7, round(typical_days * 1.4)), max(14, round(typical_days * 2.3))


def _mask_sparse_segments(data: pd.DataFrame, columns: tuple[str, ...], min_points: int) -> pd.DataFrame:
    """Mask undersampled segments independently for each plotted series."""
    rows = (
        data.dropna(subset=["数据日期"])
        .sort_values("数据日期", kind="stable")
        .drop_duplicates("数据日期", keep="last")
        .reset_index(drop=True)
    )
    for column in columns:
        dates = rows.loc[rows[column].notna(), "数据日期"]
        _, bridge_days = _line_gap_limits(dates)
        groups = dates.diff().dt.days.gt(bridge_days).cumsum()
        group_sizes = dates.groupby(groups).transform("size")
        rows.loc[group_sizes.index[group_sizes.lt(min_points)], column] = float("nan")
    return rows


def _line_rows(data: pd.DataFrame, date_col: str = "数据日期") -> tuple[pd.DataFrame, int]:
    """Insert null separators for calendar gaps that exceed the normal sample interval."""
    rows = data.drop_duplicates(date_col, keep="last")
    direct_days, bridge_days = _line_gap_limits(rows[date_col])
    gaps = rows[date_col].diff().dt.days
    separators = rows.loc[gaps.gt(direct_days), date_col] - pd.Timedelta(days=1)
    if separators.empty:
        return rows.reset_index(drop=True), bridge_days
    dates = pd.DatetimeIndex(rows[date_col]).union(pd.DatetimeIndex(separators))
    return rows.set_index(date_col).reindex(dates.rename(date_col)).sort_index().reset_index(), bridge_days


def _add_short_gap_lines(
    fig: go.Figure,
    rows: pd.DataFrame,
    column: str,
    bridge_days: int,
    color: str,
    legendgroup: str,
    secondary_y: bool | None = None,
) -> bool:
    points = rows.loc[rows[column].notna(), ["数据日期", column]]
    x, y = [], []
    for left, right in zip(points.index, points.index[1:]):
        if right - left <= 1:
            continue
        start, end = points.loc[left, "数据日期"], points.loc[right, "数据日期"]
        if (end - start).days <= bridge_days:
            x.extend([start.strftime("%Y-%m-%d"), end.strftime("%Y-%m-%d"), None])
            y.extend([points.loc[left, column], points.loc[right, column], None])
    if not x:
        return False
    fig.add_trace(
        go.Scatter(
            x=x, y=y, mode="lines", line=dict(color=color, width=2.0, dash="dash"),
            opacity=0.75, showlegend=False, legendgroup=legendgroup, connectgaps=False,
            hoverinfo="skip", meta="short-gap",
        ),
        secondary_y=secondary_y,
    )
    return True


def _add_isolated_markers(
    fig: go.Figure,
    rows: pd.DataFrame,
    column: str,
    color: str,
    legendgroup: str,
    secondary_y: bool | None = None,
    hovertemplate: str | None = None,
) -> None:
    """Render visible markers only for orphan observations disconnected on both sides."""
    valid = rows[column].notna()
    isolated = valid & ~valid.shift(1, fill_value=False) & ~valid.shift(-1, fill_value=False)
    pts = rows.loc[isolated, ["数据日期", column]]
    if pts.empty:
        return
    fig.add_trace(
        go.Scatter(
            x=pts["数据日期"].dt.strftime("%Y-%m-%d").tolist(),
            y=pts[column].tolist(),
            mode="markers",
            marker=dict(color=color, size=6.5),
            showlegend=False,
            legendgroup=legendgroup,
            hovertemplate=hovertemplate,
            hoverinfo="skip" if hovertemplate is None else None,
        ),
        secondary_y=secondary_y,
    )


def _format_cache_note(*dfs: pd.DataFrame) -> str:
    """Format cache update timestamps attached to fetched DataFrames."""
    stamps = sorted(
        {
            str(df.attrs[key])
            for df in dfs
            for key in ("cache_updated_at", "dividend_cache_updated_at", "fx_cache_updated_at", "quote_cache_updated_at")
            if df is not None and df.attrs.get(key)
        }
    )
    if not stamps:
        return ""
    if len(stamps) == 1:
        return f"  |  缓存时间：{stamps[0]}"
    return f"  |  缓存时间：{stamps[0]} ~ {stamps[-1]}"


def get_financial_ttm(
    symbol: str,
    refresh: bool = False,
    max_age_days: int | None = 1,
) -> pd.DataFrame:
    """Fetch profit report and compute TTM revenue & net profit in 亿元."""
    df = get_profit_report(symbol, refresh=refresh, max_age_days=max_age_days)
    ttm_df = calc_ttm_from_cumulative(
        df,
        date_col="REPORT_DATE",
        value_cols=("TOTAL_OPERATE_INCOME", "PARENT_NETPROFIT"),
        scale=1e8,
        disclosure_col="有效披露日",
    )
    out = ttm_df.rename(
        columns={
            "TOTAL_OPERATE_INCOME_TTM": "TTM营收_亿",
            "PARENT_NETPROFIT_TTM": "TTM归母净利润_亿",
        }
    )
    out.attrs.update(df.attrs)
    return out


def _plot_market_cap_and_fundamental(
    symbol: str,
    metric_col: str,
    metric_label: str,
    ratio_name: str,
    analysis_name: str,
    start_date: str | None = None,
    align_by: str = "report_date",
    refresh: bool = False,
    open_browser: bool = False,
    max_age_days: int | None = 1,
) -> Path:
    """Shared dual-axis chart builder for quarterly TTM bars vs daily market cap."""
    info = normalize_symbol(symbol)
    val_df = get_valuation_history(info["code"], refresh=refresh, max_age_days=max_age_days)
    fin_df = get_financial_ttm(info["code"], refresh=refresh, max_age_days=max_age_days)
    name = get_stock_name(info["code"], fin_raw=fin_df)

    use_notice = align_by == "notice_date"
    available_col = "TTM可用日" if "TTM可用日" in fin_df else "有效披露日"
    date_col = available_col if use_notice else "REPORT_DATE"
    align_label = "阶梯线按TTM可用日" if use_notice else "柱状图按报告期"
    align_label += "，估值从所用财报最晚披露日后的首个交易日生效"

    start_dt = val_df["数据日期"].min() if start_date is None else pd.to_datetime(start_date)
    val_plot = val_df[val_df["数据日期"] >= start_dt].copy()

    missing_notice_count = int(fin_df.attrs.get("missing_notice_count", fin_df["有效披露日"].isna().sum()))
    fin_disclosed = fin_df.dropna(subset=[available_col, metric_col]).sort_values([available_col, "REPORT_DATE"])
    fin_disclosed = fin_disclosed.loc[fin_disclosed["REPORT_DATE"].eq(fin_disclosed["REPORT_DATE"].cummax())]
    fin_disclosed = fin_disclosed.drop_duplicates(available_col, keep="last")
    plotted_financials = fin_disclosed if use_notice else fin_df
    fin_plot = plotted_financials.loc[
        plotted_financials[date_col].ge(start_dt) & plotted_financials[metric_col].notna()
    ].sort_values(date_col, kind="stable")
    merged = pd.merge_asof(
        val_plot[["数据日期", "总市值_亿"]].sort_values("数据日期"),
        fin_disclosed[[available_col, metric_col, "REPORT_DATE_NAME"]],
        left_on="数据日期",
        right_on=available_col,
        direction="backward",
        allow_exact_matches=False,
    )
    merged["估值倍数"] = merged["总市值_亿"] / merged[metric_col].where(merged[metric_col].ne(0))

    if merged.empty:
        raise ValueError("所选区间内没有历史市值数据")
    latest = merged.iloc[-1]
    latest_cap = latest["总市值_亿"]
    latest_metric = f"{latest[metric_col]:,.1f} 亿元" if pd.notna(latest[metric_col]) else "无已披露数据"
    latest_period = f" ({latest['REPORT_DATE_NAME']})" if pd.notna(latest["REPORT_DATE_NAME"]) else ""
    latest_ratio = f"{latest['估值倍数']:.2f}x" if pd.notna(latest["估值倍数"]) else "不适用"

    fig = make_subplots(specs=[[{"secondary_y": True}]])

    if use_notice:
        fin_customdata = [
            [
                "" if pd.isna(r["REPORT_DATE_NAME"]) else str(r["REPORT_DATE_NAME"]),
                r["REPORT_DATE"].strftime("%Y-%m-%d") if pd.notna(r["REPORT_DATE"]) else "",
                r["有效披露日"].strftime("%Y-%m-%d") if pd.notna(r["有效披露日"]) else "",
            ]
            for _, r in fin_plot.iterrows()
        ]
        fig.add_trace(
            go.Scatter(
                x=fin_plot[date_col].dt.strftime("%Y-%m-%d").tolist(),
                y=fin_plot[metric_col].tolist(),
                name=metric_label,
                mode="lines",
                line=dict(color=PALETTE["bar_blue"], width=2.6, shape="hv"),
                fill="tozeroy",
                fillcolor=hex_to_rgba(PALETTE["bar_blue"], 0.22),
                customdata=fin_customdata,
                hovertemplate=(
                    "<b>%{customdata[0]}</b><br>"
                    "TTM可用日: %{x|%Y-%m-%d} | 披露日: %{customdata[2]} | 报告期: %{customdata[1]}<br>"
                    f"{metric_label}: <b>%{{y:,.2f}} 亿元</b><extra></extra>"
                ),
            ),
            secondary_y=False,
        )
    else:
        bar_width_ms = 50 * 24 * 3600 * 1000
        fin_customdata = [
            [
                "" if pd.isna(r["REPORT_DATE_NAME"]) else str(r["REPORT_DATE_NAME"]),
                r["REPORT_DATE"].strftime("%Y-%m-%d") if pd.notna(r["REPORT_DATE"]) else "",
                r["有效披露日"].strftime("%Y-%m-%d") if pd.notna(r["有效披露日"]) else "",
            ]
            for _, r in fin_plot.iterrows()
        ]
        fig.add_trace(
            go.Bar(
                x=fin_plot[date_col].dt.strftime("%Y-%m-%d").tolist(),
                y=fin_plot[metric_col].tolist(),
                name=metric_label,
                legendgroup=metric_col,
                width=bar_width_ms,
                marker=dict(color=PALETTE["bar_blue"], line=dict(width=0)),
                opacity=0.82,
                customdata=fin_customdata,
                hovertemplate=(
                    "<b>%{customdata[0]}</b><br>"
                    "报告期: %{customdata[1]} | 披露日: %{customdata[2]}<br>"
                    f"{metric_label}: <b>%{{y:,.2f}} 亿元</b><extra></extra>"
                ),
            ),
            secondary_y=False,
        )

    cap_customdata = [
        [
            None if pd.isna(r["估值倍数"]) else float(r["估值倍数"]),
            "" if pd.isna(r["REPORT_DATE_NAME"]) else str(r["REPORT_DATE_NAME"]),
            None if pd.isna(r[metric_col]) else float(r[metric_col]),
        ]
        for _, r in merged.iterrows()
    ]
    fig.add_trace(
        go.Scatter(
            x=merged["数据日期"].dt.strftime("%Y-%m-%d").tolist(),
            y=merged["总市值_亿"].tolist(),
            name="总市值",
            mode="lines",
            line=dict(color=PALETTE["line_red"], width=2.8),
            customdata=cap_customdata,
            hovertemplate=(
                "日期: %{x|%Y-%m-%d}<br>"
                "总市值: <b>%{y:,.2f} 亿元</b><br>"
                "当时已披露财报: %{customdata[1]}<br>"
                f"{ratio_name}: %{{customdata[0]:.2f}}x<extra></extra>"
            ),
        ),
        secondary_y=True,
    )
    if not use_notice and len(fin_plot) > 1:
        trend, _ = _line_rows(fin_plot, date_col)
        fig.add_trace(
            go.Scatter(
                x=trend[date_col].dt.strftime("%Y-%m-%d").tolist(),
                y=trend[metric_col].tolist(),
                mode="lines+markers",
                connectgaps=False,
                line=dict(color=PALETTE["bar_axis"], width=2.6),
                marker=dict(color=PALETTE["bar_axis"], size=6),
                legendgroup=metric_col, showlegend=False, hoverinfo="skip",
            ),
            secondary_y=False,
        )

    metric_min = float(fin_plot[metric_col].min()) if not fin_plot.empty else 0.0
    metric_max = float(fin_plot[metric_col].max()) if not fin_plot.empty else 100.0
    cap_max = float(val_plot["总市值_亿"].max()) if not val_plot.empty else 100.0

    start_str = f"{val_plot['数据日期'].min():%Y-%m-%d}"
    end_str = f"{val_plot['数据日期'].max():%Y-%m-%d}"
    date_span = f"{start_str} ~ {end_str}"
    cache_note = _format_cache_note(val_df, fin_df)
    min_bound = (
        min(val_plot["数据日期"].min(), fin_plot[date_col].min())
        if not fin_plot.empty
        else val_plot["数据日期"].min()
    )
    missing_note = (
        f"  |  计算估值时已剔除 {missing_notice_count} 期缺少实际披露日的财报"
        if missing_notice_count > 0
        else ""
    )
    title_text = f"{name} ({info['code']}) 总市值与{metric_label}趋势"
    apply_standard_layout(
        fig,
        title=title_text,
        subtitle=(
            f"<b style='font-size:{SUBTITLE_SPAN_PX}px;color:{PALETTE['text']};'>{date_span}</b>  |  "
            f"{ratio_name}: <b style='font-size:{SUBTITLE_HERO_PX}px;color:{PALETTE['price']};'>{latest_ratio}</b>  |  "
            f"已披露{metric_label}{latest_period}: <b style='font-size:{SUBTITLE_NUM_PX}px;color:{PALETTE['bar_axis']};'>{latest_metric}</b>"
        ),
        left_label=f"左轴：{metric_label} (亿元)",
        right_label="右轴：总市值 (亿元)",
        left_color=PALETTE["bar_axis"],
        right_color=PALETTE["price"],
        footer_note=(
            f"数据来源：东方财富 (AKShare)  ·  区间：{date_span}{cache_note}<br>"
            f"计价货币：CNY  ·  {align_label}{missing_note}"
        ),
        data_span_years=_calc_span_years(val_plot["数据日期"]),
        date_bounds=(min_bound, val_plot["数据日期"].max()),
    )
    fig.update_layout(
        barmode="overlay",
        meta={
            "market_cap_summary": True,
            "title_html": f"<b style='font-size:{TITLE_FONT_PX}px;color:{PALETTE['text']};'>{title_text}</b>",
            "full_title": fig.layout.title.text,
            "metric_label": metric_label,
            "ratio_label": ratio_name,
            "cap_color": PALETTE["price"],
            "metric_color": PALETTE["bar_axis"],
        },
    )
    y_left_lo = min(0.0, metric_min * 1.15)
    y_left_hi = max(metric_max * 1.18, 1.0)
    y_right_hi = cap_max * 1.15
    fig.update_yaxes(
        title_text=None,
        range=[y_left_lo, y_left_hi],
        tickformat=",.0f",
        tickfont=dict(size=TICK_FONT_PX, color=PALETTE["bar_axis"]),
        secondary_y=False,
        gridcolor=PALETTE["grid"],
        zerolinecolor=PALETTE["axis_line"],
        showline=False,
        **_Y_STANDOFF,
    )
    fig.update_yaxes(
        title_text=None,
        range=[0, y_right_hi],
        tickformat=",.0f",
        tickfont=dict(size=TICK_FONT_PX, color=PALETTE["price"]),
        secondary_y=True,
        showgrid=False,
        showline=False,
        **_Y_STANDOFF,
    )

    ensure_dirs()
    tag_parts = []
    if use_notice:
        tag_parts.append("按披露日")
    if start_date:
        tag_parts.append(f"{start_date}起")
    effective_analysis = f"{analysis_name}({'·'.join(tag_parts)})" if tag_parts else analysis_name
    out_path = build_chart_path(name, effective_analysis, code=info["code"])
    return save_plotly_chart(fig, out_path, open_browser=open_browser)


def plot_market_cap_revenue(
    symbol: str,
    start_date: str | None = None,
    align_by: str = "report_date",
    refresh: bool = False,
    open_browser: bool = False,
    max_age_days: int | None = 1,
) -> Path:
    """Plot dual-axis interactive chart of TTM revenue vs total market cap."""
    return _plot_market_cap_and_fundamental(
        symbol=symbol,
        metric_col="TTM营收_亿",
        metric_label="TTM总营收",
        ratio_name="市值/TTM营收(PS)",
        analysis_name="总市值与TTM总营收",
        start_date=start_date,
        align_by=align_by,
        refresh=refresh,
        open_browser=open_browser,
        max_age_days=max_age_days,
    )


def plot_market_cap_net_profit(
    symbol: str,
    start_date: str | None = None,
    align_by: str = "report_date",
    refresh: bool = False,
    open_browser: bool = False,
    max_age_days: int | None = 1,
) -> Path:
    """Plot dual-axis interactive chart of TTM net profit vs total market cap."""
    return _plot_market_cap_and_fundamental(
        symbol=symbol,
        metric_col="TTM归母净利润_亿",
        metric_label="TTM归母净利润",
        ratio_name="市值/TTM归母净利润(PE)",
        analysis_name="总市值与TTM归母净利润",
        start_date=start_date,
        align_by=align_by,
        refresh=refresh,
        open_browser=open_browser,
        max_age_days=max_age_days,
    )


def _compute_outlier_bounds(series: pd.Series, positive_only: bool = False) -> dict:
    """Compute quantiles, percentile, and safe outlier zoom bounds for a valuation series."""
    clean = series.replace([float("inf"), -float("inf")], float("nan")).dropna()
    if clean.empty:
        return {
            "q20": float("nan"),
            "q50": float("nan"),
            "q80": float("nan"),
            "cur": float("nan"),
            "min": float("nan"),
            "max": float("nan"),
            "pct": float("nan"),
            "has_outlier": False,
            "focus_low": 0.0,
            "focus_high": 1.0,
            "valid_quantiles": False,
        }

    cur_val = float(clean.iloc[-1])
    max_val = float(clean.max())
    min_val = float(clean.min())
    stat_series = clean[clean > 0] if positive_only else clean

    if stat_series.empty:
        return {
            "q20": float("nan"),
            "q50": float("nan"),
            "q80": float("nan"),
            "cur": cur_val,
            "min": min_val,
            "max": max_val,
            "pct": float("nan"),
            "has_outlier": False,
            "focus_low": min(0.0, min_val * 1.1),
            "focus_high": max(max_val * 1.1, 1.0),
            "valid_quantiles": False,
        }

    nq = calc_normal_quantiles(stat_series)
    q20, q50, q80 = nq["q20"], nq["q50"], nq["q80"]
    q05, q95 = stat_series.quantile([0.05, 0.95])
    if positive_only and cur_val <= 0:
        pct = float("nan")
    else:
        pct = calc_percentile(stat_series, cur_val) * 100.0

    has_high_outlier = bool(q95 > 0 and max_val > max(q95 * 1.8, 1.0))
    has_low_outlier = bool(
        (q05 < 0 and min_val < q05 * 1.8)
        or (positive_only and min_val < 0 and q95 > 0 and min_val < -q95 * 1.8)
    )
    has_outlier = has_high_outlier or has_low_outlier
    if has_low_outlier:
        focus_low = min(0.0, float(q05 * 1.25)) if q05 < 0 else min(0.0, -float(q20) * 0.5)
    else:
        focus_low = min(0.0, min_val * 1.1)
    focus_high = (
        float(q95 * 1.25)
        if has_high_outlier
        else max(max_val * 1.1, focus_low + 1.0)
    )
    if focus_high <= focus_low:
        has_outlier = False

    return {
        "q20": float(q20),
        "q50": float(q50),
        "q80": float(q80),
        "cur": cur_val,
        "min": min_val,
        "max": max_val,
        "pct": pct,
        "has_outlier": has_outlier,
        "focus_low": focus_low,
        "focus_high": focus_high,
        "valid_quantiles": True,
    }


def _add_percentile_band_and_lines(
    fig: go.Figure,
    stats: dict,
    unit_suffix: str = "",
    secondary_y: bool | None = None,
) -> None:
    """Add 20%~80% shaded quantile band (with legend item) and labeled 20%/50%/80% lines."""
    if not stats.get("valid_quantiles", True) or pd.isna(stats["q20"]) or pd.isna(stats["q50"]) or pd.isna(stats["q80"]):
        return

    band_kwargs: dict = dict(
        y0=stats["q20"],
        y1=stats["q80"],
        fillcolor=hex_to_rgba(PALETTE["band"], 0.72),
        line_width=0,
        layer="below",
        name="20%~80%分位带",
        showlegend=True,
    )
    if secondary_y is not None:
        band_kwargs["secondary_y"] = secondary_y
    fig.add_hrect(**band_kwargs)

    for label, val, color, dash in (
        ("80%分位", stats["q80"], PALETTE["band_edge"], "dot"),
        ("均值", stats["q50"], PALETTE["median"], "dash"),
        ("20%分位", stats["q20"], PALETTE["band_edge"], "dot"),
    ):
        line_kwargs: dict = dict(
            y=val,
            layer="below",
            line_dash=dash,
            line_width=2.2 if label == "均值" else 1.7,
            line_color=color,
            annotation_text=f"{label}: {val:.2f}{unit_suffix}",
            annotation_position="bottom left" if label == "20%分位" else "top left",
            annotation_xshift=6,
            annotation_bgcolor="rgba(255,255,255,0)",
            annotation_borderpad=2,
            annotation_font=dict(
                size=16.5,
                color=PALETTE["median"] if label == "均值" else PALETTE["muted"],
            ),
        )
        if secondary_y is not None:
            line_kwargs["secondary_y"] = secondary_y
        fig.add_hline(**line_kwargs)


def _attach_quantile_controls(
    fig: go.Figure,
    meta: dict,
    has_outlier: bool,
    focus_range: list[float] | None = None,
) -> None:
    """Attach sample scope, outlier zoom, and reference band controls."""
    meta["has_quantile_band"] = bool(fig.layout.shapes)
    if has_outlier and focus_range is not None:
        meta["y_range_mode"] = "all"
        meta["focus_range"] = focus_range
    fig.update_layout(meta=meta)
    append_updatemenu(
        fig,
        dict(
            type="buttons",
            direction="right",
            x=1.0,
            y=1.065,
            xanchor="right",
            yanchor="bottom",
            bgcolor=PALETTE["button_bg"],
            font=dict(size=BUTTON_FONT_PX, color=PALETTE["text"]),
            active=0,
            buttons=[
                dict(label="当前区间分位", method="relayout", args=[{"meta.quantile_mode": "window"}]),
                dict(label="全历史分位", method="relayout", args=[{"meta.quantile_mode": "full"}]),
            ],
        ),
    )
    if has_outlier:
        append_updatemenu(
            fig,
            dict(
                type="buttons",
                direction="right",
                x=0.77,
                y=1.065,
                xanchor="right",
                yanchor="bottom",
                bgcolor=PALETTE["button_bg"],
                font=dict(size=BUTTON_FONT_PX, color=PALETTE["text"]),
                active=0,
                buttons=[
                    dict(
                        label="全部区间",
                        method="relayout",
                        args=[{"meta.y_range_mode": "all"}],
                    ),
                    dict(
                        label="聚焦正常区间",
                        method="relayout",
                        args=[{"meta.y_range_mode": "focus"}],
                    ),
                ],
            ),
        )
    if meta["has_quantile_band"]:
        # Plotly omits grid lines at the range edges. Mirror the frame without adding top ticks.
        fig.update_xaxes(mirror=True)
        _add_band_mode_control(fig)


_REFERENCE_BAND_NOTE = "20%–80% 分位带为均值±0.842σ（正态分布）"


def _add_band_mode_control(fig: go.Figure) -> None:
    """Let readers switch the band width independently of the sample scope."""
    append_updatemenu(
        fig,
        dict(
            type="buttons",
            direction="right",
            x=1.0,
            y=1.15,
            xanchor="right",
            yanchor="bottom",
            bgcolor=PALETTE["button_bg"],
            font=dict(size=BUTTON_FONT_PX, color=PALETTE["text"]),
            active=0,
            buttons=[
                dict(label="20%–80%", method="relayout", args=[{"meta.band_mode": "percentile"}]),
                dict(label="均值 ±1σ", method="relayout", args=[{"meta.band_mode": "sigma"}]),
            ],
        ),
    )


def plot_valuation_history(
    symbol: str,
    metric: str = "PE(TTM)",
    start_date: str | None = None,
    refresh: bool = False,
    open_browser: bool = False,
    max_age_days: int | None = 1,
) -> Path:
    """Plot historical valuation series (`PE(TTM)` or `市净率`) with quantile band, lines, and outlier zoom."""
    info = normalize_symbol(symbol)
    val_df = get_valuation_history(info["code"], refresh=refresh, max_age_days=max_age_days)
    name = get_stock_name(info["code"])

    if start_date is not None:
        val_df = val_df[val_df["数据日期"] >= pd.to_datetime(start_date)].copy()

    if metric not in val_df.columns:
        raise ValueError(f"估值数据中不存在列: {metric}")
    if val_df.empty:
        raise ValueError("所选区间内没有历史估值数据")

    positive_only = metric in {"PE(TTM)", "市净率", "市销率", "市现率"}
    stats = _compute_outlier_bounds(val_df[metric], positive_only=positive_only)
    q20, q50, q80 = stats["q20"], stats["q50"], stats["q80"]
    cur_val, min_val, max_val, pct = stats["cur"], stats["min"], stats["max"], stats["pct"]
    has_outlier = stats["has_outlier"]
    focus_low, focus_high = stats["focus_low"], stats["focus_high"]
    cur_str = f"{cur_val:.2f}" if pd.notna(cur_val) else "无数据"
    pct_str = f"{pct:.1f}%" if pd.notna(pct) else ("不适用(非正值)" if positive_only and cur_val <= 0 else "不适用")
    pos_note = "分位剔除≤0" if positive_only else ""

    fig = go.Figure()
    line_data, bridge_days = _line_rows(val_df)
    fig.add_trace(
        go.Scatter(
            x=line_data["数据日期"].dt.strftime("%Y-%m-%d").tolist(),
            y=line_data[metric].tolist(),
            name=metric,
            mode="lines",
            connectgaps=False,
            legendgroup="valuation",
            line=dict(color=PALETTE["valuation"], width=2.6),
            hovertemplate=f"日期: %{{x|%Y-%m-%d}}<br>{metric}: <b>%{{y:.2f}}</b><extra></extra>",
        )
    )
    _add_isolated_markers(
        fig, line_data, metric, PALETTE["valuation"], "valuation",
        hovertemplate=f"日期: %{{x|%Y-%m-%d}}<br>{metric}: <b>%{{y:.2f}}</b><extra></extra>",
    )
    bridged = _add_short_gap_lines(fig, line_data, metric, bridge_days, PALETTE["valuation"], "valuation")
    bridge_note = "  |  短缺口虚线连接" if bridged else ""
    _add_percentile_band_and_lines(fig, stats)

    date_span = f"{val_df['数据日期'].min():%Y-%m-%d} ~ {val_df['数据日期'].max():%Y-%m-%d}"
    start_str = f"{val_df['数据日期'].min():%Y-%m-%d}"
    end_str = f"{val_df['数据日期'].max():%Y-%m-%d}"
    cache_note = _format_cache_note(val_df)
    outlier_hint = f"  |  极值 {min_val:.1f}~{max_val:.1f}" if has_outlier else ""
    note_items = [item for item in (_REFERENCE_BAND_NOTE, pos_note) if item]
    title_text = f"{name} ({info['code']}) 历史 {metric} 估值分位"
    apply_standard_layout(
        fig,
        title=title_text,
        subtitle=(
            f"<b style='font-size:{SUBTITLE_SPAN_PX}px;color:{PALETTE['text']};'>{start_str} ~ {end_str}</b>  |  "
            f"历史分位: <b style='font-size:{SUBTITLE_HERO_PX}px;color:{PALETTE['valuation']};'>{pct_str}</b>  |  "
            f"{metric} <b style='color:{PALETTE['valuation']};'>{cur_str}</b>"
        ),
        left_label=metric,
        left_color=PALETTE["valuation"],
        footer_note=(
            f"数据来源：东方财富 (AKShare)  ·  区间：{date_span}{cache_note}<br>"
            f"口径：{'  ·  '.join(note_items)}{outlier_hint}{bridge_note}"
        ),
        data_span_years=_calc_span_years(val_df["数据日期"]),
        date_bounds=(val_df["数据日期"].min(), val_df["数据日期"].max()),
    )

    meta = {
        "quantile_mode": "window",
        "min_window_days": 0,
        "positive_only": positive_only,
        "title_html": f"<b style='font-size:{TITLE_FONT_PX}px;color:{PALETTE['text']};'>{title_text}</b>",
        "metric_label": metric,
        "metric_color": PALETTE["valuation"],
        "unit_suffix": "",
        "has_price": False,
        "full_stats": {
            "q20": q20,
            "q50": q50,
            "q80": q80,
            "pct": pct,
            "start": start_str,
            "end": end_str,
        },
    }
    _attach_quantile_controls(fig, meta, has_outlier, focus_range=[focus_low, focus_high])
    y_range = (
        [focus_low, focus_high]
        if (positive_only and not stats["valid_quantiles"])
        else _padded_axis_range(val_df[metric])
    )
    fig.update_yaxes(
        title_text=None,
        range=y_range,
        tickfont=dict(size=TICK_FONT_PX, color=PALETTE["valuation"]),
        gridcolor=PALETTE["band_grid"] if meta["has_quantile_band"] else PALETTE["grid"],
        showline=False,
        **_Y_STANDOFF,
    )

    ensure_dirs()
    metric_analysis_map = {
        "PE(TTM)": "PE(TTM)估值分位",
        "市净率": "PB估值分位",
        "市销率": "PS估值分位",
        "市现率": "PCF估值分位",
    }
    analysis_name = metric_analysis_map.get(metric, f"{metric}估值分位")
    if start_date:
        analysis_name = f"{analysis_name}({start_date}起)"
    out_path = build_chart_path(name, analysis_name, code=info["code"])
    return save_plotly_chart(fig, out_path, open_browser=open_browser)


def plot_pe_history(
    symbol: str,
    start_date: str | None = None,
    refresh: bool = False,
    open_browser: bool = False,
    max_age_days: int | None = 1,
) -> Path:
    """Convenience wrapper for historical PE(TTM) percentile chart."""
    return plot_valuation_history(
        symbol=symbol,
        metric="PE(TTM)",
        start_date=start_date,
        refresh=refresh,
        open_browser=open_browser,
        max_age_days=max_age_days,
    )


def plot_pb_history(
    symbol: str,
    start_date: str | None = None,
    refresh: bool = False,
    open_browser: bool = False,
    max_age_days: int | None = 1,
) -> Path:
    """Convenience wrapper for historical PB percentile chart."""
    return plot_valuation_history(
        symbol=symbol,
        metric="市净率",
        start_date=start_date,
        refresh=refresh,
        open_browser=open_browser,
        max_age_days=max_age_days,
    )


def plot_asset_comparison(
    series_map: dict[str, pd.DataFrame],
    title: str,
    file_name: str | None = None,
    date_col: str = "Date",
    value_col: str = "Close",
    currency_note: str = "计价货币：USD",
    source_note: str = "数据源：Yahoo Finance (yfinance)",
    log_y: bool = False,
    open_browser: bool = False,
    subject: str | None = None,
    analysis_name: str = "净值对比",
    code: str | None = None,
    folder_code: str | None = None,
) -> tuple[Path, pd.DataFrame]:
    """Compare normalized total-return / price curves (base=100) with summary metrics."""
    observations = {}
    common_dates = None
    for name, df in series_map.items():
        sub = df[[date_col, value_col]].copy()
        sub[date_col] = pd.to_datetime(sub[date_col], errors="coerce").dt.normalize()
        sub[value_col] = pd.to_numeric(sub[value_col], errors="coerce")
        sub = sub.loc[sub[value_col].gt(0) & sub[value_col].lt(float("inf"))].dropna(subset=[date_col])
        clean = sub.sort_values(date_col).drop_duplicates(date_col, keep="last").set_index(date_col)[value_col]
        observations[name] = clean
        common_dates = clean.index if common_dates is None else common_dates.intersection(clean.index)

    if common_dates is None or len(common_dates) < 2:
        raise ValueError("至少需要两个所有资产均有有效数据的日期进行对比")
    first, last = common_dates.min(), common_dates.max()
    years = (last - first).days / 365.25

    colors = [
        PALETTE["line_red"],
        PALETTE["line_blue"],
        PALETTE["green"],
        PALETTE["orange"],
        "#755394",
        "#4B667C",
        "#8A5A42",
    ]
    fig = go.Figure()
    stats_rows = []
    subtitle_parts = []

    for idx, (name, values) in enumerate(observations.items()):
        raw_s = values.loc[first:last]
        norm_s = normalize_series(raw_s, base=100.0)
        cagr = calc_cagr(raw_s, dates=raw_s.index.to_series())
        mdd = float(calc_drawdown(raw_s).min())
        vol = calc_volatility(raw_s, periods_per_year=(len(raw_s) - 1) / years)
        total_ret = float(raw_s.iloc[-1] / raw_s.iloc[0] - 1.0)
        stats_rows.append(
            {
                "资产": name,
                "起点": first.strftime("%Y-%m-%d"),
                "终点": last.strftime("%Y-%m-%d"),
                "累计收益": f"{total_ret * 100:,.1f}%",
                "年化收益(CAGR)": f"{cagr * 100:.2f}%",
                "年化波动率": f"{vol * 100:.2f}%",
                "最大回撤": f"{mdd * 100:.2f}%",
            }
        )
        subtitle_parts.append(f"{name}: CAGR <b style='color:{PALETTE['text']};'>{cagr * 100:.2f}%</b> · 回撤 {mdd * 100:.1f}%")

        fig.add_trace(
            go.Scatter(
                x=raw_s.index.strftime("%Y-%m-%d").tolist(),
                y=norm_s.tolist(),
                name=name,
                mode="lines",
                line=dict(color=colors[idx % len(colors)], width=3.0),
                customdata=raw_s.tolist(),
                hovertemplate=(
                    f"<b>{name}</b><br>"
                    "日期: %{x|%Y-%m-%d}<br>"
                    "归一化净值: <b>%{y:,.2f}</b> (起点=100)<br>"
                    "原始点位: %{customdata:,.2f}<extra></extra>"
                ),
            )
        )

    start_str = first.strftime("%Y-%m-%d")
    end_str = last.strftime("%Y-%m-%d")
    cache_note = _format_cache_note(*series_map.values())
    span_badge = f"<b style='font-size:{SUBTITLE_SPAN_PX}px;color:{PALETTE['text']};'>{start_str} ~ {end_str}</b>"
    if len(subtitle_parts) >= 4:
        rows = ["  |  ".join(subtitle_parts[i : i + 3]) for i in range(0, len(subtitle_parts), 3)]
        full_subtitle = f"{span_badge}<br>" + "<br>".join(rows)
    else:
        full_subtitle = f"{span_badge}  |  " + "  |  ".join(subtitle_parts)
    apply_standard_layout(
        fig,
        title=title,
        subtitle=full_subtitle,
        left_label="归一化净值（起点=100）",
        footer_note=(
            f"{source_note}  ·  区间：{start_str} ~ {end_str}{cache_note}<br>"
            f"{currency_note}  ·  口径：等起止日，保留各自交易日"
        ),
        data_span_years=years,
        date_bounds=(first, last),
    )
    append_updatemenu(
        fig,
        dict(
            type="buttons",
            direction="right",
            x=1.0,
            y=1.065,
            xanchor="right",
            yanchor="bottom",
            bgcolor=PALETTE["button_bg"],
            font=dict(size=BUTTON_FONT_PX, color=PALETTE["text"]),
            active=1 if log_y else 0,
            buttons=[
                dict(label="线性坐标", method="relayout", args=[{"yaxis.type": "linear"}]),
                dict(label="对数坐标", method="relayout", args=[{"yaxis.type": "log"}]),
            ],
        ),
    )
    fig.update_yaxes(
        title_text=None,
        type="log" if log_y else "linear",
        tickfont=dict(size=TICK_FONT_PX, color=PALETTE["muted"]),
        gridcolor=PALETTE["grid"],
        showline=False,
        **_Y_STANDOFF,
    )
    extra_top = 56 if len(subtitle_parts) >= 4 else 0
    layout_update: dict = dict(
        meta={
            "has_comparison": True,
            "title_html": f"<b style='font-size:{TITLE_FONT_PX}px;color:{PALETTE['text']};'>{title}</b>",
            "full_subtitle": full_subtitle,
            "full_start": start_str,
        }
    )
    if extra_top:
        layout_update["margin"] = dict(l=98, r=98, t=232 + extra_top, b=96, autoexpand=False)
    fig.update_layout(**layout_update)

    ensure_dirs()
    target_subject = subject or file_name or title
    out_path = build_chart_path(target_subject, analysis_name, code=folder_code or code)
    return save_plotly_chart(fig, out_path, open_browser=open_browser), pd.DataFrame(stats_rows)


def plot_drawdown_history(
    df: pd.DataFrame,
    name: str,
    file_name: str | None = None,
    date_col: str = "Date",
    value_col: str = "Close",
    source_note: str = "数据源：Yahoo Finance (yfinance)",
    open_browser: bool = False,
    code: str | None = None,
    analysis_name: str = "历史回撤",
    subject: str | None = None,
    folder_code: str | None = None,
    *,
    out_path: Path | None = None,
) -> Path:
    """Plot drawdown, optionally writing to an explicit standalone HTML path."""
    sub = df[[date_col, value_col]].copy()
    sub[date_col] = pd.to_datetime(sub[date_col], errors="coerce")
    sub[value_col] = pd.to_numeric(sub[value_col], errors="coerce")
    sub = sub.loc[sub[date_col].notna() & sub[value_col].gt(0) & sub[value_col].lt(float("inf"))]
    sub = sub.sort_values(date_col).drop_duplicates(date_col).reset_index(drop=True)
    if sub.empty:
        raise ValueError("回撤序列为空")

    dd_pct = calc_drawdown(sub[value_col]) * 100.0
    mdd_pos = int(dd_pct.idxmin())
    mdd = float(dd_pct.iloc[mdd_pos])
    mdd_ts = sub.loc[mdd_pos, date_col]
    mdd_date = mdd_ts.strftime("%Y-%m-%d")
    cur_dd = float(dd_pct.iloc[-1])

    fig = go.Figure()
    fig.add_trace(
        go.Scatter(
            x=sub[date_col].dt.strftime("%Y-%m-%d").tolist(),
            y=dd_pct.tolist(),
            name="历史回撤",
            mode="lines",
            line=dict(color=PALETTE["line_red"], width=2.5),
            fill="tozeroy",
            fillcolor=hex_to_rgba(PALETTE["line_red"], 0.16),
            customdata=sub[value_col].tolist(),
            hovertemplate="日期: %{x|%Y-%m-%d}<br>回撤: <b>%{y:.2f}%</b><extra></extra>",
        )
    )
    fig.add_trace(
        go.Scatter(
            x=[mdd_date],
            y=[mdd],
            name="最大回撤极值",
            mode="markers",
            marker=dict(color=PALETTE["price"], size=10, line=dict(color="#FFFFFF", width=2.0)),
            showlegend=False,
            hoverinfo="skip",
        )
    )
    trough_ax = 32 if mdd_pos < len(sub) * 0.25 else (-32 if mdd_pos > len(sub) * 0.75 else 0)
    fig.add_annotation(
        x=mdd_date,
        y=mdd,
        xref="x",
        yref="y",
        text=f"<b>最大回撤 {mdd:.2f}%</b> ({mdd_date})",
        showarrow=True,
        arrowhead=0,
        arrowwidth=1.6,
        arrowcolor=PALETTE["price"],
        ax=trough_ax,
        ay=-32,
        font=dict(size=16, color=PALETTE["price"]),
        bgcolor="rgba(255,255,255,0)",
        borderpad=2,
    )

    start_str = sub[date_col].iloc[0].strftime("%Y-%m-%d")
    end_str = sub[date_col].iloc[-1].strftime("%Y-%m-%d")
    date_span = f"{start_str} ~ {end_str}"
    cache_note = _format_cache_note(df)
    title_text = f"{name} 历史回撤走势"
    apply_standard_layout(
        fig,
        title=title_text,
        subtitle=(
            f"<b style='font-size:{SUBTITLE_SPAN_PX}px;color:{PALETTE['text']};'>{date_span}</b>  |  "
            f"当前回撤 <b style='color:{PALETTE['price']};'>{cur_dd:.2f}%</b>"
        ),
        left_label="回撤幅度 (%)",
        footer_note=(
            f"{source_note}  ·  区间：{date_span}{cache_note}<br>"
            "口径：曲线以历史最高值为基准，标题中的区间最大回撤使用区间内峰值"
        ),
        data_span_years=_calc_span_years(sub[date_col]),
        date_bounds=(sub[date_col].iloc[0], sub[date_col].iloc[-1]),
    )
    fig.update_layout(meta={
        "drawdown_summary": True,
        "title_html": f"<b style='font-size:{TITLE_FONT_PX}px;color:{PALETTE['text']};'>{title_text}</b>",
        "full_title": fig.layout.title.text,
    })
    fig.update_yaxes(
        title_text=None,
        range=[min(mdd * 1.14, -1.0), 0.5],
        ticksuffix="%",
        tickfont=dict(size=TICK_FONT_PX, color=PALETTE["muted"]),
        gridcolor=PALETTE["grid"],
        zerolinecolor=PALETTE["axis_line"],
        showline=False,
        **_Y_STANDOFF,
    )

    if out_path is not None:
        return save_plotly_chart(fig, out_path, open_browser=open_browser, cleanup_old=False)
    ensure_dirs()
    effective_analysis = file_name or analysis_name
    out_path = build_chart_path(subject or name, effective_analysis, code=folder_code or code)
    return save_plotly_chart(fig, out_path, open_browser=open_browser)


def _plot_price_and_valuation_df(
    val_df: pd.DataFrame,
    source_dfs: list[pd.DataFrame],
    name: str,
    code: str | None,
    metric: str = "PE(TTM)",
    price_col: str = "当日收盘价",
    start_date: str | None = None,
    open_browser: bool = False,
    is_index: bool = False,
    source_note: str = "数据来源：东方财富 (AKShare)",
    extra_note: str = "",
    folder_code: str | None = None,
    price_label: str | None = None,
    price_tag: str | None = None,
    price_unit: str | None = None,
    price_return_note: str | None = None,
    subject: str | None = None,
    min_segment_points: int = 1,
) -> Path:
    """Shared dual-axis builder for valuation metric vs stock price or index level."""
    metric_col = "股息率(%)" if metric in ("股息率", "股息率(%)", "TTM股息率") else metric
    for col in (price_col, metric_col):
        if col not in val_df.columns:
            raise ValueError(f"数据中不存在列: {col}")

    if min_segment_points > 1:
        val_df = _mask_sparse_segments(val_df, (metric_col, price_col), min_segment_points)
    if start_date is not None:
        val_df = val_df[val_df["数据日期"] >= pd.to_datetime(start_date)].copy()

    val_df = val_df.dropna(subset=["数据日期", price_col]).sort_values("数据日期").reset_index(drop=True)
    price_series = val_df[price_col].dropna()
    if price_series.empty:
        raise ValueError("价格或市值序列为空，无法绘图")

    is_pct_metric = metric_col in {"股息率(%)", "现金分派率(%)"}
    positive_only = metric_col in {"PE", "PE(TTM)", "市净率", "市销率", "市现率", "席勒CAPE(PE10)"}
    stats = _compute_outlier_bounds(val_df[metric_col], positive_only=positive_only)
    is_cap = price_col == "总市值_亿"
    if is_cap:
        def_unit, def_label, def_tag, def_note = "亿元", "总市值", "市值", "区间市值变化"
    elif price_col == "单位净值":
        def_unit, def_label, def_tag, def_note = "元", "单位净值", "单位净值", "区间单位净值变化"
    elif is_index:
        def_unit, def_label, def_tag, def_note = "点", "指数点位", "指数点位", "区间点位涨跌(不含分红)"
    else:
        def_unit, def_label, def_tag, def_note = "元", "收盘价(未复权)", "股价", "区间价格涨跌(未复权，不含分红)"
    price_unit = price_unit or def_unit
    price_label = price_label or def_label
    price_tag = price_tag or def_tag
    has_reinvested_dividends = price_tag == "全收益指数" or price_tag.startswith("含分红")
    price_return_note = price_return_note or ("区间总收益(含分红)" if has_reinvested_dividends else def_note)

    cur_price = float(price_series.iloc[-1])
    total_chg = (
        (cur_price / float(price_series.iloc[0]) - 1.0) * 100.0
        if float(price_series.iloc[0]) > 0
        else float("nan")
    )

    metric_fmt = ".2f"
    metric_unit_suffix = "%" if is_pct_metric else ""
    metric_display_map = {
        "PE(TTM)": "PE(TTM)",
        "市净率": "市净率(PB)",
        "股息率(%)": "股息率 (%)" if is_index else "报告期TTM股息率 (%)",
        "现金分派率(%)": "TTM现金分派率 (%)",
        "市销率": "市销率(PS)",
        "市现率": "市现率(PCF)",
        "席勒CAPE(PE10)": "席勒CAPE(PE10)",
    }
    metric_label = metric_display_map.get(metric_col, metric_col)
    metric_color = PALETTE["dividend"] if is_pct_metric else PALETTE["valuation"]

    fig = make_subplots(specs=[[{"secondary_y": True}]])
    line_data, bridge_days = _line_rows(val_df)
    x_dates = line_data["数据日期"].dt.strftime("%Y-%m-%d").tolist()
    metric_hover = (
        f"日期: %{{x|%Y-%m-%d}}<br>"
        f"{metric_label}: <b>%{{y:{metric_fmt}}}{metric_unit_suffix}</b><extra></extra>"
    )
    price_hover = (
        f"日期: %{{x|%Y-%m-%d}}<br>"
        f"{price_label}: <b>%{{y:,.2f}} {price_unit}</b><extra></extra>"
    )
    fig.add_trace(
        go.Scatter(
            x=x_dates,
            y=line_data[metric_col].tolist(),
            name=metric_label,
            legendgroup="valuation",
            mode="lines",
            connectgaps=False,
            line=dict(color=metric_color, width=2.6),
            hovertemplate=metric_hover,
        ),
        secondary_y=False,
    )
    fig.add_trace(
        go.Scatter(
            x=x_dates,
            y=line_data[price_col].tolist(),
            name=price_label,
            legendgroup="price",
            mode="lines",
            connectgaps=False,
            line=dict(color=PALETTE["price"], width=2.4),
            opacity=0.88,
            hovertemplate=price_hover,
        ),
        secondary_y=True,
    )
    _add_isolated_markers(fig, line_data, metric_col, metric_color, "valuation", False, hovertemplate=metric_hover)
    _add_isolated_markers(fig, line_data, price_col, PALETTE["price"], "price", True, hovertemplate=price_hover)
    bridged_metric = _add_short_gap_lines(fig, line_data, metric_col, bridge_days, metric_color, "valuation", False)
    bridged_price = _add_short_gap_lines(fig, line_data, price_col, bridge_days, PALETTE["price"], "price", True)
    bridge_note = "  |  短缺口虚线连接" if bridged_metric or bridged_price else ""

    _add_percentile_band_and_lines(
        fig,
        stats,
        unit_suffix=metric_unit_suffix,
        secondary_y=False,
    )

    date_span = f"{val_df['数据日期'].min():%Y-%m-%d} ~ {val_df['数据日期'].max():%Y-%m-%d}"
    start_str = f"{val_df['数据日期'].min():%Y-%m-%d}"
    end_str = f"{val_df['数据日期'].max():%Y-%m-%d}"
    valid_metric = val_df[["数据日期", metric_col]].dropna()
    metric_start = valid_metric["数据日期"].iloc[0].strftime("%Y-%m-%d") if not valid_metric.empty else None
    metric_end = valid_metric["数据日期"].iloc[-1].strftime("%Y-%m-%d") if not valid_metric.empty else None
    cache_note = _format_cache_note(*source_dfs)
    outlier_hint = (
        f"  |  极值 {stats['min']:.1f}~{stats['max']:.1f}"
        if stats["has_outlier"]
        else ""
    )
    short_map = {
        "PE(TTM)": "PE(TTM)",
        "市净率": "PB",
        "股息率(%)": "股息率",
        "现金分派率(%)": "TTM现金分派率",
        "市销率": "PS",
        "市现率": "PCF",
        "席勒CAPE(PE10)": "CAPE(PE10)",
    }
    metric_short = short_map.get(metric_col, metric_col)
    if is_pct_metric and not is_index:
        dividend_note = "  |  报告期TTM股息率(超15个月无分红归零)"
    else:
        dividend_note = ""
    pos_note = "分位剔除≤0" if positive_only else ""
    code_label = f" ({code})" if code else ""
    title_text = f"{name}{code_label} {metric_short}与{price_tag}对照"
    cur_text = f"{stats['cur']:.2f}{metric_unit_suffix}" if pd.notna(stats["cur"]) else "无数据"
    pct_text = f"{stats['pct']:.1f}%" if pd.notna(stats["pct"]) else (
        "不适用(非正值)" if positive_only and stats["cur"] <= 0 else "不适用"
    )
    gap_note = val_df.attrs.get("valuation_gap_note")
    if gap_note:
        extra_note = f"{extra_note}  |  {gap_note}" if extra_note else gap_note
    segment_note = f"每段至少{min_segment_points}个观测" if min_segment_points > 1 else ""
    caliber_parts = [p for p in (extra_note, segment_note, _REFERENCE_BAND_NOTE, pos_note) if p]
    caliber_text = "  |  ".join(caliber_parts)

    metric_end_hint = (
        f"  |  <span style='color:{PALETTE['footer']};'>估值截止 {metric_end}</span>"
        if metric_end and metric_end < end_str
        else ""
    )
    change_summary = (
        f"  |  {price_return_note} {total_chg:+.1f}%"
        if pd.notna(total_chg) and start_str != end_str
        else ""
    )
    apply_standard_layout(
        fig,
        title=title_text,
        subtitle=(
            f"<b style='font-size:{SUBTITLE_SPAN_PX}px;color:{PALETTE['text']};'>{start_str} ~ {end_str}</b>  |  "
            f"历史分位: <b style='font-size:{SUBTITLE_HERO_PX}px;color:{metric_color};'>{pct_text}</b>  |  "
            f"{metric_short} <b style='color:{metric_color};'>{cur_text}</b>{metric_end_hint}  |  "
            f"{price_label} <b style='color:{PALETTE['price']};'>{cur_price:,.2f} {price_unit}</b>{change_summary}"
        ),
        left_label=f"左轴：{metric_label}",
        right_label=f"右轴：{price_label} ({price_unit})",
        left_color=metric_color,
        right_color=PALETTE["price"],
        footer_note=(
            f"{source_note}  ·  区间：{date_span}{cache_note}<br>"
            f"口径：{caliber_text}{dividend_note}{outlier_hint}{bridge_note}"
        ),
        data_span_years=_calc_span_years(val_df["数据日期"]),
        date_bounds=(val_df["数据日期"].min(), val_df["数据日期"].max()),
    )

    meta = {
        "quantile_mode": "window",
        "min_window_days": 0,
        "positive_only": positive_only,
        "title_html": f"<b style='font-size:{TITLE_FONT_PX}px;color:{PALETTE['text']};'>{title_text}</b>",
        "metric_label": metric_short,
        "metric_color": metric_color,
        "unit_suffix": metric_unit_suffix,
        "has_price": True,
        "price_label": price_label,
        "price_unit": price_unit,
        "price_color": PALETTE["price"],
        "price_return_note": price_return_note,
        "is_cap": is_cap,
        "full_stats": {
            "q20": stats["q20"],
            "q50": stats["q50"],
            "q80": stats["q80"],
            "pct": stats["pct"],
            "start": start_str,
            "end": end_str,
            "metric_start": metric_start,
            "metric_end": metric_end,
        },
    }
    _attach_quantile_controls(fig, meta, stats["has_outlier"], focus_range=[stats["focus_low"], stats["focus_high"]])

    left_range = (
        [stats["focus_low"], stats["focus_high"]]
        if (positive_only and not stats["valid_quantiles"])
        else _padded_axis_range(val_df[metric_col], pad_ratio=0.09)
    )
    valid_price = val_df[["数据日期", price_col]]
    right_range = _padded_axis_range(valid_price[price_col], pad_ratio=0.10)
    fig.update_yaxes(
        title_text=None,
        range=left_range,
        tickfont=dict(size=TICK_FONT_PX, color=metric_color),
        gridcolor=PALETTE["band_grid"] if meta["has_quantile_band"] else PALETTE["grid"],
        showline=False,
        ticksuffix=metric_unit_suffix,
        secondary_y=False,
        **_Y_STANDOFF,
    )
    fig.update_yaxes(
        title_text=None,
        range=right_range,
        tickformat=",.0f" if not is_cap and cur_price >= 100 else ",.2f",
        tickfont=dict(size=TICK_FONT_PX, color=PALETTE["price"]),
        showgrid=False,
        showline=False,
        secondary_y=True,
        **_Y_STANDOFF,
    )

    ensure_dirs()
    analysis_name = f"{metric_short}与{price_tag}对照"
    if start_date:
        analysis_name = f"{analysis_name}({start_date}起)"
    out_path = build_chart_path(subject or name, analysis_name, code=folder_code or code)
    return save_plotly_chart(fig, out_path, open_browser=open_browser)


def plot_price_and_valuation(
    symbol: str,
    metric: str = "PE(TTM)",
    price_col: str = "当日收盘价",
    start_date: str | None = None,
    refresh: bool = False,
    open_browser: bool = False,
    max_age_days: int | None = 1,
) -> Path:
    """Plot a full-height dual-axis chart overlaying one valuation metric and stock price."""
    info = normalize_symbol(symbol)
    val_df = get_valuation_history(info["code"], refresh=refresh, max_age_days=max_age_days)
    name = get_stock_name(info["code"])
    source_dfs = [val_df]

    metric_col = "股息率(%)" if metric in ("股息率", "股息率(%)", "TTM股息率") else metric
    if metric_col == "股息率(%)" and "股息率(%)" not in val_df.columns:
        div_df = get_dividend_history(info["code"], refresh=refresh, max_age_days=max_age_days)
        val_df = val_df.copy()
        val_df["股息率(%)"] = calc_ttm_dividend_yield(val_df, div_df)
        source_dfs.append(div_df)

    return _plot_price_and_valuation_df(
        val_df=val_df,
        source_dfs=source_dfs,
        name=name,
        code=info["code"],
        metric=metric_col,
        price_col=price_col,
        start_date=start_date,
        open_browser=open_browser,
        is_index=False,
        source_note="数据来源：东方财富 (AKShare)",
    )


def plot_index_valuation_and_price(
    val_df: pd.DataFrame,
    name: str,
    code: str | None = None,
    metric: str = "PE(TTM)",
    price_col: str = "当日收盘价",
    start_date: str | None = None,
    open_browser: bool = False,
    source_note: str = "数据来源：乐咕乐股",
    extra_note: str = "",
    folder_code: str | None = None,
    price_label: str | None = None,
    price_tag: str | None = None,
    price_unit: str | None = None,
    source_dfs: list[pd.DataFrame] | None = None,
    subject: str | None = None,
    min_segment_points: int = 1,
) -> Path:
    """Plot dual-axis valuation (PE/PB/CAPE/dividend yield) vs index level for a market index."""
    return _plot_price_and_valuation_df(
        val_df=val_df,
        source_dfs=source_dfs if source_dfs is not None else [val_df],
        name=name,
        code=code,
        metric=metric,
        price_col=price_col,
        start_date=start_date,
        open_browser=open_browser,
        is_index=True,
        source_note=source_note,
        extra_note=extra_note,
        folder_code=folder_code,
        price_label=price_label,
        price_tag=price_tag,
        price_unit=price_unit,
        subject=subject,
        min_segment_points=min_segment_points,
    )


def plot_index_earnings(
    df: pd.DataFrame,
    name: str,
    code: str | None = None,
    mv_col: str = "当日收盘价",
    profit_col: str = "隐含TTM盈利_点",
    mv_label: str = "指数点位",
    profit_label: str = "隐含TTM盈利",
    unit: str = "点",
    ratio_label: str = "PE(TTM)",
    source_note: str = "数据来源：乐咕乐股",
    currency_note: str = "CNY",
    extra_note: str = "",
    open_browser: bool = False,
    folder_code: str | None = None,
    min_segment_points: int = 1,
    ratio_col: str | None = None,
) -> Path:
    """Plot price index and implied earnings, retaining dates with unavailable earnings."""
    if min_segment_points > 1:
        df = _mask_sparse_segments(df, (profit_col, mv_col), min_segment_points)
        extra_note = " · ".join(filter(None, (extra_note, f"每段至少{min_segment_points}个观测")))
    sub = df.dropna(subset=["数据日期", mv_col]).sort_values("数据日期").reset_index(drop=True)
    if sub.empty:
        raise ValueError("指数点位或市值序列为空，无法绘图")

    sub = sub.copy()
    if ratio_col is None:
        sub["_ratio"] = sub[mv_col] / sub[profit_col].where(sub[profit_col] != 0)
    else:
        sub["_ratio"] = sub[ratio_col].where(sub[profit_col].notna())

    latest_mv = float(sub[mv_col].iloc[-1])
    latest_profit = sub[profit_col].iloc[-1]
    latest_ratio = float(sub["_ratio"].iloc[-1]) if pd.notna(sub["_ratio"].iloc[-1]) else float("nan")
    ratio_str = f"{latest_ratio:.2f}x" if pd.notna(latest_ratio) else "不适用"

    is_large_unit = unit == "亿元"
    val_fmt = ",.1f" if is_large_unit else ",.2f"
    profit_str = f"{latest_profit:{val_fmt}} {unit}" if pd.notna(latest_profit) else "无数据"

    fig = make_subplots(specs=[[{"secondary_y": True}]])
    line_data, bridge_days = _line_rows(sub)
    x_dates = line_data["数据日期"].dt.strftime("%Y-%m-%d").tolist()
    custom_rows = [
        [
            None if pd.isna(r["_ratio"]) else float(r["_ratio"]),
            "",
            None if pd.isna(r[profit_col]) else float(r[profit_col]),
        ]
        for _, r in line_data.iterrows()
    ]
    earn_hover = (
        "日期: %{x|%Y-%m-%d}<br>"
        f"{profit_label}: <b>%{{y:{val_fmt}}} {unit}</b><extra></extra>"
    )
    fig.add_trace(
        go.Scatter(
            x=x_dates,
            y=line_data[profit_col].tolist(),
            name=profit_label,
            legendgroup="earnings",
            mode="lines",
            connectgaps=False,
            line=dict(color=PALETTE["bar_blue"], width=2.6),
            fill="tozeroy",
            fillcolor=hex_to_rgba(PALETTE["bar_blue"], 0.30),
            hovertemplate=earn_hover,
        ),
        secondary_y=False,
    )
    fig.add_trace(
        go.Scatter(
            x=x_dates,
            y=line_data[mv_col].tolist(),
            name=mv_label,
            legendgroup="price",
            mode="lines",
            connectgaps=False,
            line=dict(color=PALETTE["line_red"], width=2.6),
            customdata=custom_rows,
            hovertemplate=(
                "日期: %{x|%Y-%m-%d}<br>"
                f"{mv_label}: <b>%{{y:{val_fmt}}} {unit}</b><br>"
                f"{ratio_label}: %{{customdata[0]:.2f}}x<extra></extra>"
            ),
        ),
        secondary_y=True,
    )
    _add_isolated_markers(fig, line_data, profit_col, PALETTE["bar_blue"], "earnings", False, hovertemplate=earn_hover)
    _add_isolated_markers(fig, line_data, mv_col, PALETTE["line_red"], "price", True)
    bridged_profit = _add_short_gap_lines(fig, line_data, profit_col, bridge_days, PALETTE["bar_blue"], "earnings", False)
    bridged_price = _add_short_gap_lines(fig, line_data, mv_col, bridge_days, PALETTE["price"], "price", True)
    bridge_note = "  ·  短缺口虚线连接" if bridged_profit or bridged_price else ""

    date_span = f"{sub['数据日期'].min():%Y-%m-%d} ~ {sub['数据日期'].max():%Y-%m-%d}"
    cache_note = _format_cache_note(df)
    code_label = f" ({code})" if code else ""
    title_text = f"{name}{code_label} {mv_label}与{profit_label}趋势"
    extra_seg = f"  ·  {extra_note}" if extra_note else ""

    apply_standard_layout(
        fig,
        title=title_text,
        subtitle=(
            f"<b style='font-size:{SUBTITLE_SPAN_PX}px;color:{PALETTE['text']};'>{date_span}</b>  |  "
            f"{ratio_label}: <b style='font-size:{SUBTITLE_HERO_PX}px;color:{PALETTE['price']};'>{ratio_str}</b>  |  "
            f"{profit_label}: <b style='font-size:{SUBTITLE_NUM_PX}px;color:{PALETTE['bar_axis']};'>{profit_str}</b>"
        ),
        left_label=f"左轴：{profit_label} ({unit})",
        right_label=f"右轴：{mv_label} ({unit})",
        left_color=PALETTE["bar_axis"],
        right_color=PALETTE["price"],
        footer_note=(
            f"{source_note}  ·  区间：{date_span}{cache_note}<br>"
            f"计价货币：{currency_note}{extra_seg}{bridge_note}"
        ),
        data_span_years=_calc_span_years(sub["数据日期"]),
        date_bounds=(sub["数据日期"].min(), sub["数据日期"].max()),
    )
    fig.update_layout(
        meta={
            "market_cap_summary": True,
            "index_earnings": True,
            "right_label": mv_label,
            "summary_unit": unit,
            "metric_prefix": "同期",
            "title_html": f"<b style='font-size:{TITLE_FONT_PX}px;color:{PALETTE['text']};'>{title_text}</b>",
            "full_title": fig.layout.title.text,
            "metric_label": profit_label,
            "ratio_label": ratio_label,
            "cap_color": PALETTE["price"],
            "metric_color": PALETTE["bar_axis"],
        }
    )

    profit_values = sub[profit_col].dropna()
    p_min = float(profit_values.min()) if not profit_values.empty else 0.0
    p_max = float(profit_values.max()) if not profit_values.empty else 0.0
    mv_max = float(sub[mv_col].max())
    fig.update_yaxes(
        title_text=None,
        range=[min(0.0, p_min * 1.15), max(p_max * 1.18, 1.0)],
        tickformat=",.0f" if p_max >= 100 else ",.1f",
        tickfont=dict(size=TICK_FONT_PX, color=PALETTE["bar_axis"]),
        secondary_y=False,
        gridcolor=PALETTE["grid"],
        zerolinecolor=PALETTE["axis_line"],
        showline=False,
        **_Y_STANDOFF,
    )
    fig.update_yaxes(
        title_text=None,
        range=[0, max(mv_max * 1.15, 1.0)],
        tickformat=",.0f" if mv_max >= 100 else ",.1f",
        tickfont=dict(size=TICK_FONT_PX, color=PALETTE["price"]),
        secondary_y=True,
        showgrid=False,
        showline=False,
        **_Y_STANDOFF,
    )

    ensure_dirs()
    out_path = build_chart_path(name, f"{mv_label}与{profit_label}趋势", code=folder_code or code)
    return save_plotly_chart(fig, out_path, open_browser=open_browser)


def plot_price_pe(
    symbol: str,
    start_date: str | None = None,
    refresh: bool = False,
    open_browser: bool = False,
    max_age_days: int | None = 1,
) -> Path:
    """Convenience wrapper for dual-axis PE(TTM) vs stock price chart."""
    return plot_price_and_valuation(
        symbol=symbol,
        metric="PE(TTM)",
        start_date=start_date,
        refresh=refresh,
        open_browser=open_browser,
        max_age_days=max_age_days,
    )


def plot_price_pb(
    symbol: str,
    start_date: str | None = None,
    refresh: bool = False,
    open_browser: bool = False,
    max_age_days: int | None = 1,
) -> Path:
    """Convenience wrapper for dual-axis PB vs stock price chart."""
    return plot_price_and_valuation(
        symbol=symbol,
        metric="市净率",
        start_date=start_date,
        refresh=refresh,
        open_browser=open_browser,
        max_age_days=max_age_days,
    )


def plot_price_dividend_yield(
    symbol: str,
    start_date: str | None = None,
    refresh: bool = False,
    open_browser: bool = False,
    max_age_days: int | None = 1,
) -> Path:
    """Convenience wrapper for dual-axis TTM dividend yield (%) vs stock price chart."""
    return plot_price_and_valuation(
        symbol=symbol,
        metric="股息率(%)",
        start_date=start_date,
        refresh=refresh,
        open_browser=open_browser,
        max_age_days=max_age_days,
    )


def plot_ratio_and_scale(
    df: pd.DataFrame,
    source_dfs: list[pd.DataFrame],
    subject: str,
    code: str | None,
    analysis_name: str,
    title_text: str,
    metric_col: str,
    metric_label: str,
    metric_unit: str,
    right_col: str,
    right_label: str,
    right_unit: str,
    source_note: str,
    caliber_note: str,
    customdata: list[list] | None = None,
    left_hovertemplate: str | None = None,
    right_hovertemplate: str | None = None,
    line_mode: str = "lines",
    min_range_years: float = 0.0,
    open_browser: bool = False,
) -> Path:
    """Shared dual-axis builder pairing a ratio (with 20%/50%/80% bands) against market scale."""
    work = (
        df.reset_index(drop=True)
        .dropna(subset=["数据日期", metric_col, right_col])
        .sort_values("数据日期")
        .drop_duplicates("数据日期", keep="last")
    )
    if work.empty:
        raise ValueError(f"市场序列缺少可用数据: {metric_col} / {right_col}")
    if customdata is not None:
        customdata = [customdata[i] for i in work.index]
    stats = _compute_outlier_bounds(work[metric_col], positive_only=False)

    fig = make_subplots(specs=[[{"secondary_y": True}]])
    x_dates = work["数据日期"].dt.strftime("%Y-%m-%d").tolist()

    fig.add_trace(
        go.Scatter(
            x=x_dates,
            y=work[metric_col].tolist(),
            name=metric_label,
            legendgroup="metric",
            mode=line_mode,
            line=dict(color=PALETTE["valuation"], width=3.0),
            marker=dict(size=5) if "markers" in line_mode else None,
            customdata=customdata,
            hovertemplate=left_hovertemplate
            or f"日期: %{{x|%Y-%m-%d}}<br>{metric_label}: <b>%{{y:,.2f}}{metric_unit}</b><extra></extra>",
        ),
        secondary_y=False,
    )
    fig.add_trace(
        go.Scatter(
            x=x_dates,
            y=work[right_col].tolist(),
            name=right_label,
            legendgroup="right",
            mode=line_mode,
            line=dict(color=PALETTE["price"], width=2.8),
            marker=dict(size=5) if "markers" in line_mode else None,
            opacity=0.90,
            customdata=customdata,
            hovertemplate=right_hovertemplate
            or f"日期: %{{x|%Y-%m-%d}}<br>{right_label}: <b>%{{y:,.2f}} {right_unit}</b><extra></extra>",
        ),
        secondary_y=True,
    )

    _add_percentile_band_and_lines(fig, stats, unit_suffix=metric_unit, secondary_y=False)

    start_str = f"{work['数据日期'].min():%Y-%m-%d}"
    end_str = f"{work['数据日期'].max():%Y-%m-%d}"
    date_span = f"{start_str} ~ {end_str}"
    cache_note = _format_cache_note(*source_dfs)
    pct_text = f"{stats['pct']:.1f}%" if pd.notna(stats["pct"]) else "不适用"

    apply_standard_layout(
        fig,
        title=title_text,
        subtitle=(
            f"<b style='font-size:{SUBTITLE_SPAN_PX}px;color:{PALETTE['text']};'>{date_span}</b>  |  "
            f"历史分位: <b style='font-size:{SUBTITLE_HERO_PX}px;color:{PALETTE['valuation']};'>{pct_text}</b>"
        ),
        left_label=f"左轴：{metric_label} ({metric_unit})",
        right_label=f"右轴：{right_label} ({right_unit})",
        left_color=PALETTE["valuation"],
        right_color=PALETTE["price"],
        footer_note=f"{source_note}  ·  区间：{date_span}{cache_note}<br>口径：{caliber_note}  |  {_REFERENCE_BAND_NOTE}",
        data_span_years=_calc_span_years(work["数据日期"]),
        min_range_years=min_range_years,
        date_bounds=(work["数据日期"].min(), work["数据日期"].max()),
    )

    meta = {
        "quantile_mode": "window",
        "min_window_days": 0,
        "positive_only": False,
        "title_html": f"<b style='font-size:{TITLE_FONT_PX}px;color:{PALETTE['text']};'>{title_text}</b>",
        "metric_label": metric_label,
        "metric_color": PALETTE["valuation"],
        "unit_suffix": metric_unit,
        "has_price": True,
        "price_label": right_label,
        "price_unit": right_unit,
        "price_color": PALETTE["price"],
        "is_cap": False,
        "full_stats": {
            "q20": stats["q20"],
            "q50": stats["q50"],
            "q80": stats["q80"],
            "pct": stats["pct"],
            "start": start_str,
            "end": end_str,
            "metric_start": start_str,
            "metric_end": end_str,
        },
    }
    _attach_quantile_controls(fig, meta, stats["has_outlier"], focus_range=[stats["focus_low"], stats["focus_high"]])

    left_range = _padded_axis_range(work[metric_col], pad_ratio=0.09)
    right_range = _padded_axis_range(work[right_col], pad_ratio=0.10)
    fig.update_yaxes(
        title_text=None,
        range=left_range,
        tickfont=dict(size=TICK_FONT_PX, color=PALETTE["valuation"]),
        gridcolor=PALETTE["band_grid"] if meta["has_quantile_band"] else PALETTE["grid"],
        showline=False,
        ticksuffix=metric_unit,
        secondary_y=False,
        **_Y_STANDOFF,
    )
    fig.update_yaxes(
        title_text=None,
        range=right_range,
        tickformat=",.2f",
        tickfont=dict(size=TICK_FONT_PX, color=PALETTE["price"]),
        showgrid=False,
        showline=False,
        secondary_y=True,
        **_Y_STANDOFF,
    )

    ensure_dirs()
    out_path = build_chart_path(subject, analysis_name, code=code)
    return save_plotly_chart(fig, out_path, open_browser=open_browser)


def plot_turnover_and_index(
    df: pd.DataFrame,
    source_dfs: list[pd.DataFrame],
    subject: str,
    code: str | None,
    analysis_name: str,
    title_text: str,
    amount_col: str,
    amount_unit: str,
    index_col: str,
    index_name: str,
    source_note: str,
    caliber_note: str,
    ma_window: int = 20,
    extra_hover_col: str | None = None,
    extra_hover_label: str = "",
    index_unit: str = "点",
    open_browser: bool = False,
    *,
    amount_label: str = "成交额",
    monthly: bool = False,
) -> Path:
    """Plot daily or month-end amounts and their moving average against an index."""
    required = ["数据日期", amount_col] if monthly else ["数据日期", amount_col, index_col]
    work = (
        df.dropna(subset=required)
        .sort_values("数据日期")
        .drop_duplicates("数据日期", keep="last")
        .reset_index(drop=True)
    )
    if work.empty:
        raise ValueError(f"金额、数量或点位序列为空: {amount_col} / {index_col}")

    period = "月" if monthly else "日"
    observation = f"单{period}{amount_label}"
    average = f"近 {ma_window} 个月平均每月{amount_label}" if monthly else f"{ma_window}日均{amount_label}"
    summary_label = f"当月{amount_label}" if monthly else "单日"
    hover_date = "月份: %{x|%Y-%m}" if monthly else "日期: %{x|%Y-%m-%d}"
    dates = work["数据日期"]
    ma_col = f"_ma{ma_window}_amount"
    if monthly:
        months = dates.dt.to_period("M")
        monthly_amount = work.set_index(months)[amount_col].reindex(pd.period_range(months.min(), months.max(), freq="M"))
        work[ma_col] = monthly_amount.rolling(ma_window).mean().reindex(months).to_numpy()
        plot_dates = months.dt.to_timestamp() + pd.Timedelta(days=14)
        first_bound = months.min().start_time
    else:
        work[ma_col] = work[amount_col].rolling(ma_window).mean()
        plot_dates = dates
        first_bound = dates.min()

    fig = make_subplots(specs=[[{"secondary_y": True}]])
    x_dates = plot_dates.dt.strftime("%Y-%m-%d").tolist()

    has_extra = bool(extra_hover_col and extra_hover_col in work.columns and work[extra_hover_col].notna().any())
    if has_extra:
        custom = [
            [
                None if pd.isna(r[ma_col]) else float(r[ma_col]),
                None if pd.isna(r[extra_hover_col]) else float(r[extra_hover_col]),
            ]
            for _, r in work.iterrows()
        ]
        bar_hover = (
            f"{hover_date}<br>"
            f"{observation}: <b>%{{y:,.2f}} {amount_unit}</b><br>"
            f"{average}: %{{customdata[0]:,.2f}} {amount_unit}<br>"
            f"{extra_hover_label}: %{{customdata[1]:.2f}}%<extra></extra>"
        )
        ma_hover = (
            f"{hover_date}<br>"
            f"{average}: <b>%{{y:,.2f}} {amount_unit}</b><br>"
            f"{extra_hover_label}: %{{customdata[1]:.2f}}%<extra></extra>"
        )
    else:
        custom = [[None if pd.isna(r[ma_col]) else float(r[ma_col])] for _, r in work.iterrows()]
        bar_hover = (
            f"{hover_date}<br>"
            f"{observation}: <b>%{{y:,.2f}} {amount_unit}</b><br>"
            f"{average}: %{{customdata[0]:,.2f}} {amount_unit}<extra></extra>"
        )
        ma_hover = f"{hover_date}<br>{average}: <b>%{{y:,.2f}} {amount_unit}</b><extra></extra>"

    fig.add_trace(
        go.Bar(
            x=x_dates,
            y=work[amount_col].tolist(),
            name=f"{observation} ({amount_unit})",
            width=pd.Timedelta(days=20).total_seconds() * 1000 if monthly else None,
            marker=dict(color=PALETTE["bar_blue"], line=dict(width=0)),
            opacity=0.62,
            customdata=custom,
            hovertemplate=bar_hover,
        ),
        secondary_y=False,
    )
    fig.add_trace(
        go.Scatter(
            x=x_dates,
            y=work[ma_col].tolist(),
            name=f"{average} ({amount_unit})",
            mode="lines",
            line=dict(color=PALETTE["valuation"], width=2.8),
            customdata=custom,
            hovertemplate=ma_hover,
        ),
        secondary_y=False,
    )
    fig.add_trace(
        go.Scatter(
            x=x_dates,
            y=work[index_col].tolist(),
            name=index_name,
            mode="lines",
            line=dict(color=PALETTE["price"], width=2.8),
            opacity=0.92,
            hovertemplate=f"{hover_date}<br>{index_name}: <b>%{{y:,.2f}} {index_unit}</b><extra></extra>",
        ),
        secondary_y=True,
    )

    date_format = "%Y-%m" if monthly else "%Y-%m-%d"
    start_str = dates.min().strftime(date_format)
    end_str = dates.max().strftime(date_format)
    date_span = f"{start_str} ~ {end_str}"
    cache_note = _format_cache_note(*source_dfs)
    cur_amt = float(work[amount_col].iloc[-1])
    cur_ma = work[ma_col].iloc[-1]
    ma_summary = f"{cur_ma:,.2f} {amount_unit}" if pd.notna(cur_ma) else "样本不足"

    extra_sub = ""
    if has_extra:
        cur_turn = float(work[extra_hover_col].dropna().iloc[-1])
        extra_sub = f"  |  {extra_hover_label}: <b style='font-size:{SUBTITLE_NUM_PX}px;color:{PALETTE['dividend']};'>{cur_turn:.2f}%</b>"

    apply_standard_layout(
        fig,
        title=title_text,
        subtitle=(
            f"<b style='font-size:{SUBTITLE_SPAN_PX}px;color:{PALETTE['text']};'>{date_span}</b>  |  "
            f"{average}: <b style='font-size:{SUBTITLE_HERO_PX}px;color:{PALETTE['valuation']};'>{ma_summary}</b>  |  "
            f"{summary_label}: <b style='font-size:{SUBTITLE_NUM_PX}px;color:{PALETTE['bar_axis']};'>{cur_amt:,.2f} {amount_unit}</b>"
            f"{extra_sub}"
        ),
        left_label=f"左轴：{amount_label} ({amount_unit})",
        right_label=f"右轴：{index_name} ({index_unit})",
        left_color=PALETTE["valuation"],
        right_color=PALETTE["price"],
        footer_note=f"{source_note}  ·  区间：{date_span}{cache_note}<br>口径：{caliber_note}",
        data_span_years=_calc_span_years(dates),
        date_bounds=(first_bound, dates.max()),
    )

    amt_max = float(work[amount_col].max())
    left_range = [0.0, max(amt_max * 1.12, 1e-6)]
    right_range = _padded_axis_range(work[index_col], pad_ratio=0.10)
    fig.update_yaxes(
        title_text=None,
        range=left_range,
        tickformat=",.2f" if amount_unit.startswith("万") else ",.0f",
        tickfont=dict(size=TICK_FONT_PX, color=PALETTE["valuation"]),
        gridcolor=PALETTE["grid"],
        showline=False,
        secondary_y=False,
        **_Y_STANDOFF,
    )
    fig.update_yaxes(
        title_text=None,
        range=right_range,
        tickformat=",.0f",
        tickfont=dict(size=TICK_FONT_PX, color=PALETTE["price"]),
        showgrid=False,
        showline=False,
        secondary_y=True,
        **_Y_STANDOFF,
    )

    ensure_dirs()
    out_path = build_chart_path(subject, analysis_name, code=code)
    return save_plotly_chart(fig, out_path, open_browser=open_browser)


def plot_index_turnover(
    df: pd.DataFrame,
    name: str,
    code: str | None = None,
    amount_col: str | None = None,
    price_col: str | None = None,
    date_col: str | None = None,
    ma_window: int = 20,
    start_date: str | None = None,
    source_note: str = "数据来源：指数官方日频序列 (AKShare)",
    caliber_note: str = "CNY计价  |  价格指数点位(不含分红)与成分股日成交额(亿元)",
    open_browser: bool = False,
    folder_code: str | None = None,
) -> Path:
    """Plot an index's daily turnover & rolling MA alongside its index point level."""
    work = df.copy()
    d_col = date_col or next((c for c in ("数据日期", "Date", "日期") if c in work.columns), None)
    p_col = price_col or next((c for c in ("当日收盘价", "Close", "收盘", "收盘价") if c in work.columns), None)
    a_col = amount_col or next((c for c in ("成交额_亿", "成交金额", "成交额") if c in work.columns), None)
    if d_col is None or p_col is None or a_col is None:
        raise ValueError("输入指数数据缺少必要列（日期 / 收盘点位 / 成交额）")

    work["数据日期"] = pd.to_datetime(work[d_col], errors="coerce")
    work["当日收盘价"] = pd.to_numeric(work[p_col], errors="coerce")
    work["成交额_亿"] = pd.to_numeric(work[a_col], errors="coerce")
    if start_date:
        work = work[work["数据日期"] >= pd.to_datetime(start_date)].copy()
    work.attrs.update(df.attrs)

    code_label = f" ({code})" if code else ""
    return plot_turnover_and_index(
        df=work,
        source_dfs=[work],
        subject=name,
        code=folder_code or code,
        analysis_name="指数点位与成交额对照",
        title_text=f"{name}{code_label} 点位与成交额对照",
        amount_col="成交额_亿",
        amount_unit="亿元",
        index_col="当日收盘价",
        index_name="指数点位",
        source_note=source_note,
        caliber_note=caliber_note,
        ma_window=ma_window,
        open_browser=open_browser,
    )
