from __future__ import annotations

from statistics import NormalDist

import numpy as np
import pandas as pd

_STD_NORMAL = NormalDist()
_Z_80 = _STD_NORMAL.inv_cdf(0.8)


def calc_index_earnings_points(index_level: pd.Series, pe: pd.Series) -> pd.Series:
    """Derive signed earnings in points using the earnings basis of the same-date PE."""
    level = pd.to_numeric(index_level, errors="coerce")
    pe = pd.to_numeric(pe, errors="coerce")
    earnings = level.where(np.isfinite(level) & level.gt(0)).div(pe.where(np.isfinite(pe) & pe.ne(0)))
    return earnings.where(np.isfinite(earnings))


def calc_ttm_from_cumulative(
    df: pd.DataFrame,
    date_col: str = "REPORT_DATE",
    value_cols: tuple[str, ...] = ("TOTAL_OPERATE_INCOME", "PARENT_NETPROFIT"),
    scale: float = 1e8,
    disclosure_col: str | None = None,
) -> pd.DataFrame:
    """Compute TTM from YTD reports and optionally attach when all inputs were disclosed."""
    out = df.copy()
    out[date_col] = pd.to_datetime(out[date_col], errors="coerce")
    out = out.dropna(subset=[date_col]).sort_values(date_col, kind="stable")
    dates = out[date_col]
    years = dates.dt.year
    quarters = dates.dt.quarter
    if disclosure_col is not None:
        disclosure_dates = pd.to_datetime(out[disclosure_col], errors="coerce")
        notices = dict(zip(zip(years, quarters), disclosure_dates.where(disclosure_dates.ge(dates))))
        available = []
        for year, quarter in zip(years, quarters):
            required = [notices[(year, quarter)]]
            if quarter != 4:
                required += [notices.get((year - 1, 4), pd.NaT), notices.get((year - 1, quarter), pd.NaT)]
            available.append(max(required) if all(pd.notna(d) for d in required) else pd.NaT)
        out["TTM可用日"] = pd.to_datetime(available)

    for col in value_cols:
        lookup = {
            (int(y), int(q)): val
            for y, q, val in zip(years, quarters, out[col])
        }
        ttm_vals: list[float | None] = []
        for y, q, cur in zip(years, quarters, out[col]):
            y_int, q_int = int(y), int(q)
            if pd.isna(cur):
                ttm_vals.append(None)
                continue
            if q_int == 4:
                ttm_vals.append(float(cur) / scale)
                continue

            prev_annual = lookup.get((y_int - 1, 4))
            prev_same_q = lookup.get((y_int - 1, q_int))
            if prev_annual is None or prev_same_q is None or pd.isna(prev_annual) or pd.isna(prev_same_q):
                ttm_vals.append(None)
            else:
                ttm_vals.append((float(cur) + float(prev_annual) - float(prev_same_q)) / scale)

        out[f"{col}_TTM"] = ttm_vals
    return out


def calc_cagr(series: pd.Series, dates: pd.Series | None = None, periods_per_year: int = 252) -> float:
    """Calculate compound annual growth rate (CAGR) from a price or NAV series."""
    clean = series.dropna()
    if len(clean) < 2 or clean.iloc[0] <= 0 or clean.iloc[-1] <= 0:
        return float("nan")

    if dates is not None:
        valid_dates = pd.to_datetime(dates.loc[clean.index])
        years = (valid_dates.iloc[-1] - valid_dates.iloc[0]).days / 365.25
    else:
        years = (len(clean) - 1) / periods_per_year

    if years <= 0:
        return float("nan")
    return float((clean.iloc[-1] / clean.iloc[0]) ** (1.0 / years) - 1.0)


def calc_drawdown(series: pd.Series) -> pd.Series:
    """Compute running drawdown series (0 to negative values, e.g. -0.35 for -35%)."""
    running_max = series.cummax()
    return series / running_max - 1.0


def calc_volatility(series: pd.Series, periods_per_year: float = 252) -> float:
    """Calculate annualized volatility from a price or NAV series."""
    returns = series.pct_change(fill_method=None).dropna()
    if len(returns) < 2:
        return float("nan")
    return float(returns.std(ddof=1) * np.sqrt(periods_per_year))


def calc_normal_quantiles(series: pd.Series) -> dict[str, float]:
    """Return mean, sample std, and normal-distribution 20%/50%/80% reference levels."""
    clean = pd.to_numeric(series, errors="coerce").replace([float("inf"), -float("inf")], float("nan")).dropna()
    if clean.empty:
        return {"mean": float("nan"), "std": float("nan"), "q20": float("nan"), "q50": float("nan"), "q80": float("nan")}
    mu = float(clean.mean())
    std = float(clean.std(ddof=1)) if len(clean) >= 2 else 0.0
    if not np.isfinite(std):
        std = 0.0
    return {
        "mean": mu,
        "std": std,
        "q20": mu - _Z_80 * std,
        "q50": mu,
        "q80": mu + _Z_80 * std,
    }


def calc_percentile(series: pd.Series, value: float | None = None) -> float:
    """Return normal-distribution CDF percentile rank (0.0 to 1.0) relative to sample mean and std."""
    stats = calc_normal_quantiles(series)
    mu, std = stats["mean"], stats["std"]
    if not np.isfinite(mu):
        return float("nan")
    clean = pd.to_numeric(series, errors="coerce").replace([float("inf"), -float("inf")], float("nan")).dropna()
    target = float(clean.iloc[-1]) if value is None else float(value)
    if std <= 0:
        return 0.5 if target == mu else (1.0 if target > mu else 0.0)
    return float(_STD_NORMAL.cdf((target - mu) / std))


def normalize_series(series: pd.Series, base: float = 100.0) -> pd.Series:
    """Rebase a price or NAV series so its first non-null observation equals `base`."""
    clean = series.dropna()
    if clean.empty or clean.iloc[0] == 0:
        return series * float("nan")
    return series / float(clean.iloc[0]) * base


def convert_currency_series(
    df: pd.DataFrame,
    fx_df: pd.DataFrame,
    date_col: str = "Date",
    value_col: str = "Close",
    fx_date_col: str = "Date",
    fx_col: str = "Close",
    max_gap_days: int = 7,
) -> pd.DataFrame:
    """Convert asset series using the nearest same-date or earlier FX quote within `max_gap_days`."""
    asset = df[[date_col, value_col]].dropna().copy()
    asset[date_col] = pd.to_datetime(asset[date_col], errors="coerce")
    asset[value_col] = pd.to_numeric(asset[value_col], errors="coerce")
    asset = (
        asset.dropna(subset=[date_col, value_col])
        .sort_values(date_col)
        .drop_duplicates(date_col, keep="last")
    )

    fx = fx_df[[fx_date_col, fx_col]].dropna().copy()
    fx[fx_date_col] = pd.to_datetime(fx[fx_date_col], errors="coerce")
    fx[fx_col] = pd.to_numeric(fx[fx_col], errors="coerce")
    fx = (
        fx.loc[fx[fx_date_col].notna() & np.isfinite(fx[fx_col]) & fx[fx_col].gt(0)]
        .sort_values(fx_date_col)
        .drop_duplicates(fx_date_col, keep="last")
        .rename(columns={fx_date_col: date_col, fx_col: "_fx"})
    )

    merged = pd.merge_asof(
        asset,
        fx,
        on=date_col,
        direction="backward",
        tolerance=pd.Timedelta(days=max_gap_days),
    )
    merged[value_col] = merged[value_col] * merged.pop("_fx")
    merged = merged.dropna(subset=[value_col]).reset_index(drop=True)
    merged.attrs.update(df.attrs)
    if fx_df.attrs.get("cache_updated_at"):
        merged.attrs["fx_cache_updated_at"] = fx_df.attrs["cache_updated_at"]
    return merged


def calc_ttm_dividend_yield(
    val_df: pd.DataFrame,
    div_df: pd.DataFrame,
    date_col: str = "数据日期",
    mode: str = "report_period",
    stale_months: int | None = 15,
) -> pd.Series:
    """Calculate report-period or calendar ex-date TTM dividend yield (%)."""
    if mode not in ("ex_date", "report_period"):
        raise ValueError(f"不支持的股息率计算模式: {mode}")

    missing = pd.Series(float("nan"), index=val_df.index, dtype=float)
    if div_df is None or div_df.empty or not {"除权除息日", "每股分红_元"} <= set(div_df.columns):
        return missing

    dates = pd.to_datetime(val_df[date_col], errors="coerce")
    denominator_col = "总市值" if "总市值" in val_df else "当日收盘价"
    if denominator_col not in val_df:
        return missing
    denom = pd.to_numeric(val_df[denominator_col], errors="coerce").to_numpy(dtype=float)

    valid_div = div_df.copy()
    valid_div["除权除息日"] = pd.to_datetime(valid_div["除权除息日"], errors="coerce")
    valid_div["每股分红_元"] = pd.to_numeric(valid_div["每股分红_元"], errors="coerce")
    valid_div = valid_div.loc[
        valid_div["除权除息日"].notna()
        & np.isfinite(valid_div["每股分红_元"])
        & valid_div["每股分红_元"].gt(0)
    ].copy()
    if "方案进度" in valid_div.columns:
        status = valid_div["方案进度"].astype("string").str.strip()
        valid_div = valid_div.loc[status.isin(["实施分配", "已实施", "实施完成", "实施"])].copy()

    report_dates = (
        pd.to_datetime(valid_div["报告期"], errors="coerce")
        if "报告期" in valid_div else valid_div["除权除息日"]
    )
    valid_div["统计报告期"] = report_dates.fillna(valid_div["除权除息日"])

    if denominator_col == "总市值":
        shares = pd.to_numeric(valid_div.get("总股本", np.nan), errors="coerce")
        valid_div["股本"] = shares
        valid_div["股本"] = valid_div["股本"].where(np.isfinite(valid_div["股本"]) & valid_div["股本"].gt(0))
        valid_div = valid_div.sort_values("股本", key=lambda col: col.isna(), kind="stable")
        if "总股本" in val_df and valid_div["股本"].isna().any():
            daily_shares = pd.to_numeric(val_df["总股本"], errors="coerce").to_numpy(dtype=float)
            share_history = pd.DataFrame({"日期": dates.to_numpy(), "历史股本": daily_shares})
            share_history = share_history.loc[
                share_history["日期"].notna() & np.isfinite(daily_shares) & (daily_shares > 0)
            ].sort_values("日期")
            valid_div = pd.merge_asof(
                valid_div.sort_values("除权除息日", kind="stable"),
                share_history,
                left_on="除权除息日",
                right_on="日期",
                direction="backward",
            )
            valid_div["股本"] = valid_div["股本"].fillna(valid_div["历史股本"])

    valid_div = valid_div.drop_duplicates(["统计报告期", "除权除息日", "每股分红_元"])
    ex_dates = valid_div["除权除息日"].to_numpy()
    rp_dates = valid_div["统计报告期"].to_numpy()
    payouts = valid_div["每股分红_元"].to_numpy(dtype=float)
    if denominator_col == "总市值":
        payouts = payouts * valid_div["股本"].to_numpy(dtype=float)

    yields = []
    for dt_val, d_val in zip(dates, denom):
        if pd.isna(dt_val) or not np.isfinite(d_val) or d_val <= 0:
            yields.append(float("nan"))
            continue
        cur_dt = dt_val.to_datetime64()
        implemented_mask = ex_dates <= cur_dt
        if not implemented_mask.any():
            yields.append(0.0)
            continue

        if mode == "ex_date":
            win_start = (dt_val - pd.DateOffset(years=1)).to_datetime64()
            ttm_mask = implemented_mask & (ex_dates > win_start)
        else:
            latest_ex = pd.Timestamp(ex_dates[implemented_mask].max())
            if stale_months is not None and dt_val > latest_ex + pd.DateOffset(months=stale_months):
                yields.append(0.0)
                continue
            latest_rp = pd.Timestamp(rp_dates[implemented_mask].max())
            rp_start = (latest_rp - pd.DateOffset(years=1)).to_datetime64()
            rp_end = latest_rp.to_datetime64()
            ttm_mask = implemented_mask & (rp_dates > rp_start) & (rp_dates <= rp_end)

        yields.append(float(payouts[ttm_mask].sum()) / float(d_val) * 100.0)
    return pd.Series(yields, index=val_df.index, dtype=float)
