from __future__ import annotations

import io
import json
import os
import re
import urllib.parse
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path
from typing import Callable
from uuid import uuid4

import akshare as ak
import pandas as pd

from core.metrics import calc_index_earnings_points

BASE_DIR = Path(__file__).resolve().parent.parent


def _resolve_research_dir(project_dir: Path) -> Path:
    configured = os.environ.get("SHARE_STOCK_ANALYSIS_HOME")
    if configured:
        return Path(configured).expanduser().resolve()
    parent = project_dir.parent
    private_dir = parent / "stock-private"
    for path in (private_dir, parent / "stock-privite", parent / "股票研究资料", project_dir):
        if (path / "config.local.json").is_file() or any((path / name).is_dir() for name in ("data", "charts")):
            return path
    return private_dir


RESEARCH_DIR = _resolve_research_dir(BASE_DIR)
DATA_DIR = RESEARCH_DIR / "data"
CHARTS_DIR = RESEARCH_DIR / "charts"


def ensure_dirs() -> None:
    """Create local cache and chart output directories if missing."""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    CHARTS_DIR.mkdir(parents=True, exist_ok=True)


def normalize_symbol(symbol: str) -> dict[str, str]:
    """Normalize an A-share stock code into formats expected by AKShare endpoints."""
    cleaned = symbol.strip().upper()
    for prefix in ("SH", "SZ", "BJ"):
        if cleaned.startswith(prefix):
            cleaned = cleaned[2:]
        if cleaned.endswith(f".{prefix}"):
            cleaned = cleaned[: -len(prefix) - 1]
    if not re.fullmatch(r"[0-9]{1,6}", cleaned):
        raise ValueError(f"无法识别的A股股票代码: {symbol}")
    code = cleaned.zfill(6)

    if code.startswith(("6", "900")):
        market = "SH"
    elif code.startswith(("0", "3", "200")):
        market = "SZ"
    elif code.startswith(("4", "8", "920")):
        market = "BJ"
    else:
        raise ValueError(f"无法识别的A股股票代码: {symbol}")

    return {
        "code": code,
        "market": market,
        "em_prefix": f"{market}{code}",
        "em_suffix": f"{code}.{market}",
    }


def get_cache_updated_at(cache_name: str) -> str | None:
    """Return local cache modification timestamp formatted as YYYY-MM-DD HH:MM, or None."""
    cache_path = DATA_DIR / cache_name
    if not cache_path.exists():
        return None
    mtime = datetime.fromtimestamp(cache_path.stat().st_mtime)
    return mtime.strftime("%Y-%m-%d %H:%M")


def _is_cache_fresh(
    mtime: datetime,
    max_age_days: int | None,
    now: datetime | None = None,
    *,
    mainland_daily: bool = False,
) -> bool:
    """Apply the cache age limit and, for mainland daily data, the weekday close cutoff."""
    if max_age_days is None:
        return True
    cur = datetime.now() if now is None else now
    if cur - mtime > timedelta(days=max_age_days):
        return False
    if mainland_daily and max_age_days == 1 and cur.weekday() < 5:
        close_cutoff = cur.replace(hour=15, minute=30, second=0, microsecond=0)
        if cur >= close_cutoff and mtime < close_cutoff:
            return False
    return True


def _write_csv_atomic(df: pd.DataFrame, path: Path) -> None:
    """Publish a complete cache file without truncating the previous version on failure."""
    path.parent.mkdir(parents=True, exist_ok=True)
    pending = path.with_name(f".{path.name}.{uuid4().hex}.tmp")
    try:
        df.to_csv(pending, index=False, encoding="utf-8-sig")
        pending.replace(path)
    finally:
        pending.unlink(missing_ok=True)


def load_or_fetch_csv(
    cache_name: str,
    fetch_fn: Callable[[], pd.DataFrame],
    max_age_days: int | None = 1,
    refresh: bool = False,
    *,
    mainland_daily: bool = False,
    required_columns: tuple[str, ...] = (),
) -> pd.DataFrame:
    """Reuse readable, complete caches and validate refreshed data before replacing them."""
    ensure_dirs()
    cache_path = DATA_DIR / cache_name

    if not refresh and cache_path.exists():
        mtime = datetime.fromtimestamp(cache_path.stat().st_mtime)
        if _is_cache_fresh(mtime, max_age_days, mainland_daily=mainland_daily):
            try:
                df = pd.read_csv(cache_path)
            except (pd.errors.EmptyDataError, pd.errors.ParserError, UnicodeDecodeError):
                df = None
            if df is not None and not df.empty and set(required_columns).issubset(df.columns):
                df.attrs["cache_name"] = cache_name
                df.attrs["cache_updated_at"] = mtime.strftime("%Y-%m-%d %H:%M")
                return df

    df = fetch_fn()
    if df is None or df.empty:
        raise ValueError(f"获取到空数据，已跳过缓存写入: {cache_name}")
    missing = set(required_columns).difference(df.columns)
    if missing:
        raise ValueError(f"数据缺少必要列，已跳过缓存写入: {cache_name} ({', '.join(sorted(missing))})")
    _write_csv_atomic(df, cache_path)
    df.attrs["cache_name"] = cache_name
    df.attrs["cache_updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M")
    return df


def _sanitize_cache_name(text: str) -> str:
    """Remove filesystem-unsafe characters from cache folder and file names."""
    return re.sub(r'[<>:"/\\|?*\s]+', "", text).strip(".-") or "data"


def _resolve_stock_cache_name(code: str, dataset_label: str) -> str:
    """Resolve readable stock cache path: stock/名称(代码)/名称(代码)-数据类型.csv."""
    stocks_dir = DATA_DIR / "stock"
    if stocks_dir.exists():
        for existing in stocks_dir.iterdir():
            if existing.is_dir() and (existing.name == code or existing.name.endswith(f"({code})")):
                folder_name = existing.name
                return f"stock/{folder_name}/{folder_name}-{dataset_label}.csv"

    name = get_stock_name(code)
    clean_name = _sanitize_cache_name(name)
    folder_name = f"{clean_name}({code})" if clean_name != code else code
    return f"stock/{folder_name}/{folder_name}-{dataset_label}.csv"


def get_stock_name(symbol: str, fin_raw: pd.DataFrame | None = None) -> str:
    """Resolve Chinese stock short name from financial tables without hitting push2 API."""
    info = normalize_symbol(symbol)
    for df in (fin_raw,):
        if df is not None and "SECURITY_NAME_ABBR" in df.columns:
            names = df["SECURITY_NAME_ABBR"].dropna()
            if not names.empty:
                return str(names.iloc[0])

    stocks_dir = DATA_DIR / "stock"
    if stocks_dir.exists():
        for candidate in stocks_dir.glob(f"*({info['code']})/*-利润表.csv"):
            cached = pd.read_csv(candidate, nrows=1)
            if "SECURITY_NAME_ABBR" in cached.columns:
                names = cached["SECURITY_NAME_ABBR"].dropna()
                if not names.empty:
                    return str(names.iloc[0])

    try:
        ind_df = ak.stock_financial_analysis_indicator_em(
            symbol=info["em_suffix"], indicator="按单季度"
        )
        if "SECURITY_NAME_ABBR" in ind_df.columns:
            names = ind_df["SECURITY_NAME_ABBR"].dropna()
            if not names.empty:
                return str(names.iloc[0])
    except Exception:
        pass
    return info["code"]


def get_valuation_history(
    symbol: str,
    refresh: bool = False,
    max_age_days: int | None = 1,
) -> pd.DataFrame:
    """Fetch daily valuation metrics (market cap in 亿元, PE, PB, PS) from Eastmoney."""
    info = normalize_symbol(symbol)
    raw = load_or_fetch_csv(
        _resolve_stock_cache_name(info["code"], "估值市值"),
        lambda: ak.stock_value_em(symbol=info["code"]),
        max_age_days=max_age_days,
        refresh=refresh,
        mainland_daily=True,
        required_columns=("数据日期", "当日收盘价", "总市值", "流通市值"),
    )
    df = raw.copy()
    df.attrs.update(raw.attrs)

    df["数据日期"] = pd.to_datetime(df["数据日期"])
    numeric_cols = [
        "当日收盘价",
        "当日涨跌幅",
        "总市值",
        "流通市值",
        "总股本",
        "流通股本",
        "PE(TTM)",
        "PE(静)",
        "市净率",
        "PEG值",
        "市现率",
        "市销率",
    ]
    for col in numeric_cols:
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors="coerce")

    df["总市值_亿"] = df["总市值"] / 1e8
    df["流通市值_亿"] = df["流通市值"] / 1e8
    return df.sort_values("数据日期").drop_duplicates("数据日期").reset_index(drop=True)


def get_profit_report(
    symbol: str,
    refresh: bool = False,
    max_age_days: int | None = 1,
) -> pd.DataFrame:
    """Fetch cumulative report-period income statement with actual disclosure dates."""
    info = normalize_symbol(symbol)
    revenue_fields = ("TOTAL_OPERATE_INCOME", "OPERATE_INCOME")

    def _fetch_report() -> pd.DataFrame:
        report = ak.stock_profit_sheet_by_report_em(symbol=info["em_prefix"])
        if report is not None and not report.empty and not set(revenue_fields).intersection(report.columns):
            raise ValueError(f"利润表缺少营业总收入和营业收入字段，已跳过缓存写入: {info['code']}")
        return report

    raw = load_or_fetch_csv(
        _resolve_stock_cache_name(info["code"], "利润表"),
        _fetch_report,
        max_age_days=max_age_days,
        refresh=refresh,
        required_columns=("REPORT_DATE", "REPORT_DATE_NAME", "PARENT_NETPROFIT"),
    )
    revenue_col = next((field for field in revenue_fields if field in raw.columns), None)
    if revenue_col is None:
        raise ValueError(f"利润表缓存缺少营业总收入和营业收入字段: {info['code']}")

    cols = [
        c
        for c in (
            "SECURITY_NAME_ABBR",
            "REPORT_DATE",
            "REPORT_DATE_NAME",
            "NOTICE_DATE",
            revenue_col,
            "PARENT_NETPROFIT",
        )
        if c in raw.columns
    ]
    df = raw[cols].rename(columns={revenue_col: "TOTAL_OPERATE_INCOME"}).copy()
    df["REPORT_DATE"] = pd.to_datetime(df["REPORT_DATE"], errors="coerce")
    df["NOTICE_DATE"] = pd.to_datetime(df.get("NOTICE_DATE", pd.Series(pd.NaT, index=df.index)), errors="coerce")
    df["有效披露日"] = df["NOTICE_DATE"].where(df["NOTICE_DATE"].ge(df["REPORT_DATE"]))
    df["TOTAL_OPERATE_INCOME"] = pd.to_numeric(df["TOTAL_OPERATE_INCOME"], errors="coerce")
    df["PARENT_NETPROFIT"] = pd.to_numeric(df["PARENT_NETPROFIT"], errors="coerce")
    df = (
        df.dropna(subset=["REPORT_DATE"])
        .sort_values(["REPORT_DATE", "有效披露日"], na_position="first")
        .drop_duplicates("REPORT_DATE", keep="last")
        .reset_index(drop=True)
    )
    df["披露日缺失"] = df["有效披露日"].isna()
    df.attrs.update(raw.attrs)
    df.attrs["missing_notice_count"] = int(df["披露日缺失"].sum())
    return df


def get_dividend_history(
    symbol: str,
    refresh: bool = False,
    max_age_days: int | None = 1,
) -> pd.DataFrame:
    """Fetch A-share historical dividend & split details from Eastmoney."""
    info = normalize_symbol(symbol)
    raw = load_or_fetch_csv(
        _resolve_stock_cache_name(info["code"], "分红送转"),
        lambda: ak.stock_fhps_detail_em(symbol=info["code"]),
        max_age_days=max_age_days,
        refresh=refresh,
        required_columns=("除权除息日", "现金分红-现金分红比例"),
    )
    df = raw.copy()
    for col in ("报告期", "业绩披露日期", "预案公告日", "股权登记日", "除权除息日", "最新公告日期"):
        if col in df.columns:
            df[col] = pd.to_datetime(df[col], errors="coerce")
    for col in ("现金分红-现金分红比例", "总股本"):
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors="coerce")
    if "现金分红-现金分红比例" in df.columns:
        df["每股分红_元"] = df["现金分红-现金分红比例"] / 10.0
    else:
        df["每股分红_元"] = float("nan")
    df.attrs.update(raw.attrs)
    return df


def _resolve_asset_cache_name(
    category: str,
    code: str,
    suffix: str = "",
    label: str | None = None,
) -> str:
    """Resolve human-readable CSV cache filename under `data/<category>/`."""
    cat = _sanitize_cache_name(category) or "index"
    if label:
        clean_label = _sanitize_cache_name(label)
        return f"{cat}/{clean_label}({code}){suffix}.csv"
    cat_dir = DATA_DIR / cat
    matched = sorted(cat_dir.glob(f"*({code}){suffix}.csv")) if cat_dir.exists() else []
    return f"{cat}/{matched[0].name}" if matched else f"{cat}/{code}{suffix}.csv"


def _standardize_date_close(
    df: pd.DataFrame,
    date_col: str,
    close_col: str,
) -> pd.DataFrame:
    """Attach canonical `Date` and numeric `Close` columns sorted chronologically."""
    out = df.copy()
    out["Date"] = pd.to_datetime(out[date_col], errors="coerce")
    out["Close"] = pd.to_numeric(out[close_col], errors="coerce")
    out = out.dropna(subset=["Date", "Close"]).sort_values("Date").drop_duplicates("Date")
    out = out.reset_index(drop=True)
    out.attrs.update(df.attrs)
    return out


def get_global_history(
    ticker: str,
    start: str = "2010-01-01",
    end: str | None = None,
    refresh: bool = False,
    max_age_days: int | None = 1,
    label: str | None = None,
    asset_type: str = "index",
    auto_adjust: bool = True,
) -> pd.DataFrame:
    """Fetch daily series for global indices/ETFs via yfinance (`auto_adjust=True` reflects dividend reinvestment)."""
    import yfinance as yf

    safe_name = ticker.replace("^", "").replace(".", "_")
    end_suffix = f"_{end}" if end else ""
    adj_suffix = "" if auto_adjust else "_raw"
    cache_name = _resolve_asset_cache_name(
        asset_type,
        safe_name,
        suffix=f"_{start}{end_suffix}{adj_suffix}",
        label=label,
    )

    def _fetch() -> pd.DataFrame:
        hist = yf.download(
            ticker,
            start=start,
            end=end,
            auto_adjust=auto_adjust,
            progress=False,
        )
        if isinstance(hist.columns, pd.MultiIndex):
            hist.columns = hist.columns.get_level_values(0)
        hist = hist.reset_index()
        return hist

    raw = load_or_fetch_csv(
        cache_name, _fetch, max_age_days=max_age_days, refresh=refresh, required_columns=("Date", "Close")
    )
    return _standardize_date_close(raw, "Date", "Close")


def get_csindex_history(
    symbol: str,
    start: str = "2005-01-01",
    end: str | None = None,
    refresh: bool = False,
    max_age_days: int | None = 1,
    label: str | None = None,
) -> pd.DataFrame:
    """Fetch official China Securities Index daily history via CSIndex."""
    clean_code = symbol.strip().upper()
    start_compact = pd.Timestamp(start).strftime("%Y%m%d")
    end_dt = pd.Timestamp(end) if end else pd.Timestamp.today()
    end_compact = end_dt.strftime("%Y%m%d")
    suffix = f"_{start}" + (f"_{end}" if end else "")
    cache_name = _resolve_asset_cache_name("index", clean_code, suffix=suffix, label=label)

    raw = load_or_fetch_csv(
        cache_name,
        lambda: ak.index_hist_csindex(symbol=clean_code, start_date=start_compact, end_date=end_compact),
        max_age_days=max_age_days,
        refresh=refresh,
        mainland_daily=True,
        required_columns=("日期", "收盘"),
    )
    return _standardize_date_close(raw, "日期", "收盘")


def get_cni_history(
    symbol: str,
    start: str = "2010-01-01",
    end: str | None = None,
    refresh: bool = False,
    max_age_days: int | None = 1,
    label: str | None = None,
) -> pd.DataFrame:
    """Fetch official CNI/SZSE index daily history via cnindex."""
    clean_code = symbol.strip().upper()
    start_compact = pd.Timestamp(start).strftime("%Y%m%d")
    end_dt = pd.Timestamp(end) if end else pd.Timestamp.today()
    end_compact = end_dt.strftime("%Y%m%d")
    suffix = f"_{start}" + (f"_{end}" if end else "")
    cache_name = _resolve_asset_cache_name("index", clean_code, suffix=suffix, label=label)

    raw = load_or_fetch_csv(
        cache_name,
        lambda: ak.index_hist_cni(symbol=clean_code, start_date=start_compact, end_date=end_compact),
        max_age_days=max_age_days,
        refresh=refresh,
        mainland_daily=True,
        required_columns=("日期", "收盘价"),
    )
    return _standardize_date_close(raw, "日期", "收盘价")


def get_etf_nav_history(
    symbol: str,
    refresh: bool = False,
    max_age_days: int | None = 1,
    label: str | None = None,
) -> pd.DataFrame:
    """Fetch China ETF daily NAV & ex-date cash dividends via Eastmoney and compute dividend-reinvested `复权净值`."""
    clean_code = symbol.strip().zfill(6)
    nav_cache = _resolve_asset_cache_name("fund", clean_code, suffix="_nav", label=label)
    div_cache = _resolve_asset_cache_name("fund", clean_code, suffix="_div", label=label)

    nav_raw = load_or_fetch_csv(
        nav_cache,
        lambda: ak.fund_open_fund_info_em(symbol=clean_code, indicator="单位净值走势"),
        max_age_days=max_age_days,
        refresh=refresh,
        mainland_daily=True,
        required_columns=("净值日期", "单位净值"),
    )

    required_div_cols = ["除息日", "每10份分红"]
    div_path = DATA_DIR / div_cache
    write_div_cache = False
    if (
        not refresh
        and div_path.exists()
        and _is_cache_fresh(datetime.fromtimestamp(div_path.stat().st_mtime), max_age_days)
    ):
        div_raw = pd.read_csv(div_path)
        div_stamp = datetime.fromtimestamp(div_path.stat().st_mtime).strftime("%Y-%m-%d %H:%M")
    else:
        div_raw = ak.fund_open_fund_info_em(symbol=clean_code, indicator="分红送配详情")
        if div_raw is None or not set(required_div_cols) <= set(div_raw.columns):
            raise ValueError(f"基金分派数据缺列，已保留原缓存: {clean_code}")
        div_stamp = datetime.now().strftime("%Y-%m-%d %H:%M")
        # Write only after all records have been checked.
        write_div_cache = True

    df = nav_raw.copy()
    df["Date"] = pd.to_datetime(df["净值日期"], errors="coerce")
    df["单位净值"] = pd.to_numeric(df["单位净值"], errors="coerce")
    df = df.dropna(subset=["Date", "单位净值"]).sort_values("Date").drop_duplicates("Date").reset_index(drop=True)

    if not set(required_div_cols) <= set(div_raw.columns):
        raise ValueError(f"基金分派缓存缺列: {clean_code}")
    div_map: dict[pd.Timestamp, float] = {}
    for _, row in div_raw.drop_duplicates().iterrows():
        ex_dt = pd.to_datetime(row["除息日"], errors="coerce")
        amount = re.search(r"派现金\s*([0-9,]+(?:\.[0-9]+)?)", str(row["每10份分红"]))
        if pd.isna(ex_dt) or amount is None:
            raise ValueError(f"无法核实基金分派日期或金额: {clean_code} {row['除息日']}")
        div_map[ex_dt.normalize()] = div_map.get(ex_dt.normalize(), 0.0) + float(amount.group(1).replace(",", "")) / 10.0
    if write_div_cache:
        _write_csv_atomic(div_raw, div_path)

    factors = []
    cur_factor = 1.0
    for dt, nav_val in zip(df["Date"], df["单位净值"]):
        payout = div_map.get(dt.normalize(), 0.0)
        if payout > 0 and nav_val > 0:
            cur_factor *= (nav_val + payout) / nav_val
        factors.append(cur_factor)

    df["复权因子"] = factors
    df["复权净值"] = df["单位净值"] * df["复权因子"]
    df["Close"] = df["复权净值"]
    ttm_cash = 0.0
    if div_map:
        cumulative = pd.Series(div_map, dtype=float).sort_index().cumsum()
        through_today = cumulative.reindex(df["Date"], method="ffill").fillna(0).to_numpy()
        through_last_year = cumulative.reindex(df["Date"] - pd.DateOffset(years=1), method="ffill").fillna(0).to_numpy()
        ttm_cash = through_today - through_last_year
    df["现金分派率(%)"] = 100 * ttm_cash / df["单位净值"].where(df["单位净值"].gt(0))
    df.attrs.update(nav_raw.attrs)
    df.attrs["dividend_cache_updated_at"] = div_stamp
    return df


def get_index_valuation_lg(
    index_code: str,
    refresh: bool = False,
    max_age_days: int | None = 1,
    label: str | None = None,
) -> pd.DataFrame:
    """Fetch Legulegu's index valuation and derive implied TTM earnings in index points."""
    clean_code = index_code.strip().upper()
    pe_cache = _resolve_asset_cache_name("index", clean_code, suffix="_lg_pe", label=label)
    pb_cache = _resolve_asset_cache_name("index", clean_code, suffix="_lg_pb", label=label)

    def _fetch_pair(endpoint: str) -> pd.DataFrame:
        import inspect

        import requests
        from py_mini_racer import MiniRacer

        lg_mod = inspect.getmodule(ak.stock_index_pe_lg)
        hash_code = getattr(lg_mod, "hash_code", None)
        get_cookie_csrf = getattr(lg_mod, "get_cookie_csrf", None)
        if not hash_code or not callable(get_cookie_csrf):
            raise RuntimeError("AKShare 乐咕接口内部签名函数结构已变更，无法提取 token/cookie")
        js = MiniRacer()
        js.eval(hash_code)
        token = js.call("hex", datetime.now().date().isoformat()).lower()
        cookies = get_cookie_csrf(url="https://legulegu.com/stockdata/sz50-ttm-lyr")
        resp = requests.get(
            f"https://legulegu.com/api/stockdata/{endpoint}",
            params={"token": token, "indexCode": clean_code},
            **cookies,
            timeout=15,
        )
        resp.raise_for_status()
        data = resp.json().get("data") or []
        return pd.DataFrame(data)

    def _daily_rows(raw: pd.DataFrame) -> pd.DataFrame:
        dates = pd.to_datetime(raw["date"], utc=True, format="mixed", errors="coerce")
        return (
            raw.assign(数据日期=dates.dt.tz_convert("Asia/Shanghai").dt.tz_localize(None).dt.normalize())
            .dropna(subset=["数据日期"])
            .drop_duplicates("数据日期", keep="last")
        )

    pe_raw = load_or_fetch_csv(
        pe_cache,
        lambda: _fetch_pair("index-basic-pe"),
        max_age_days=max_age_days,
        refresh=refresh,
        required_columns=("date", "close", "addTtmPe"),
    )
    pb_raw = load_or_fetch_csv(
        pb_cache,
        lambda: _fetch_pair("index-basic-pb"),
        max_age_days=max_age_days,
        refresh=refresh,
        required_columns=("date", "addPb"),
    )

    pe_df = _daily_rows(pe_raw)
    pe_df["当日收盘价"] = pd.to_numeric(pe_df["close"], errors="coerce")
    pe_df["PE(TTM)"] = pd.to_numeric(pe_df["addTtmPe"], errors="coerce")
    pe_df["等权PE(TTM)"] = pd.to_numeric(pe_df.get("ttmPe"), errors="coerce")
    pe_df["PE中位数"] = pd.to_numeric(pe_df.get("middleTtmPe"), errors="coerce")
    pe_df["总市值_亿"] = pd.to_numeric(pe_df.get("totalMv"), errors="coerce") / 1e4

    pb_df = _daily_rows(pb_raw)
    pb_df["_pb_close"] = pd.to_numeric(pb_df.get("close"), errors="coerce")
    pb_df["市净率"] = pd.to_numeric(pb_df["addPb"], errors="coerce")
    pb_df["PB中位数"] = pd.to_numeric(pb_df.get("middlePb"), errors="coerce")

    merged = pd.merge(
        pe_df[["数据日期", "当日收盘价", "总市值_亿", "PE(TTM)", "等权PE(TTM)", "PE中位数"]],
        pb_df[["数据日期", "_pb_close", "市净率", "PB中位数"]],
        on="数据日期",
        how="outer",
        validate="one_to_one",
    )
    pe_close = merged["当日收盘价"]
    pb_close = merged.pop("_pb_close")
    merged["当日收盘价"] = pe_close.where(pe_close.gt(0), pb_close)
    merged = merged.loc[merged["当日收盘价"].gt(0)].sort_values("数据日期").reset_index(drop=True)
    merged["隐含TTM盈利_点"] = calc_index_earnings_points(merged["当日收盘价"], merged["PE(TTM)"])
    merged.attrs.update(pe_raw.attrs)
    stamps = [frame.attrs.get("cache_updated_at") for frame in (pe_raw, pb_raw)]
    if all(stamps):
        merged.attrs["cache_updated_at"] = " / ".join(dict.fromkeys(stamps))
    return merged


def get_index_valuation_jq(
    index_code: str,
    metric: str,
    refresh: bool = False,
    max_age_days: int | None = 7,
    label: str | None = None,
    trading_prices: pd.DataFrame | None = None,
) -> pd.DataFrame:
    """Load Jiucai valuations, optionally paired with a separate trading price series."""
    import requests

    metric_codes = {"PE": "pe", "市净率": "pb", "股息率(%)": "xilv"}
    if metric not in metric_codes:
        raise ValueError(f"韭圈指数指标不受支持: {metric}")
    code = index_code.strip()
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", code):
        raise ValueError(f"指数代码无效: {index_code}")
    field = metric_codes[metric]
    cache_name = _resolve_asset_cache_name("index", code.upper(), suffix=f"_jq_{field}", label=label)

    def _fetch() -> pd.DataFrame:
        response = requests.get(
            "https://ai2.jiucaishuo.com/api/index-valuation/history",
            params={"code": code, "metric": field, "years2": 10},
            timeout=15,
        )
        response.raise_for_status()
        payload = response.json()
        if str(payload.get("code", "")).casefold() != code.casefold() or payload.get("metric") != field:
            raise ValueError(f"韭圈返回的代码或指标不匹配: {code} {metric}")
        rows = pd.DataFrame(payload.get("series"))
        if rows.empty or not {"date", "value", "close"} <= set(rows):
            raise ValueError(f"韭圈暂无可用历史数据: {code} {metric}")
        return rows[["date", "value", "close"]]

    raw = load_or_fetch_csv(
        cache_name, _fetch, max_age_days=max_age_days, refresh=refresh, required_columns=("date", "value", "close")
    )
    df = raw.rename(columns={"date": "数据日期", "value": metric, "close": "当日收盘价"}).copy()
    df["数据日期"] = pd.to_datetime(df["数据日期"], errors="coerce")
    df[metric] = pd.to_numeric(df[metric], errors="coerce").replace([float("inf"), -float("inf")], float("nan"))
    df["当日收盘价"] = pd.to_numeric(df["当日收盘价"], errors="coerce")
    df["当日收盘价"] = df["当日收盘价"].where(df["当日收盘价"].gt(0) & df["当日收盘价"].lt(float("inf")))
    df = df.dropna(subset=["数据日期"]).drop_duplicates("数据日期", keep="last").sort_values("数据日期")
    if trading_prices is not None and not df.empty:
        quotes = trading_prices[["Date", "Close"]].rename(columns={"Date": "数据日期", "Close": "当日收盘价"})
        quotes = quotes.loc[quotes["数据日期"].ge(df["数据日期"].iloc[0])]
        df = quotes.merge(
            df.rename(columns={"当日收盘价": "估值源点位"}), on="数据日期", how="left", validate="one_to_one"
        ).sort_values("数据日期", kind="stable")
        df.attrs["quote_cache_updated_at"] = trading_prices.attrs.get("cache_updated_at")
    df.attrs.update(raw.attrs)
    return df.reset_index(drop=True)


def get_sp500_shiller_history(
    start: str = "1988-01-01",
    refresh: bool = False,
    max_age_days: int | None = 1,
) -> pd.DataFrame:
    """Fetch Robert Shiller monthly S&P 500 earnings, dividends, PE(TTM), and CAPE(PE10) series."""
    cache_name = "index/标普500Shiller估值盈利(SP500)_1871.csv"
    url = "https://raw.githubusercontent.com/datasets/s-and-p-500/main/data/data.csv"

    raw = load_or_fetch_csv(
        cache_name,
        lambda: pd.read_csv(url),
        max_age_days=max_age_days,
        refresh=refresh,
        required_columns=("Date", "SP500", "Earnings", "Dividend", "PE10"),
    )
    df = raw.copy()
    df["数据日期"] = pd.to_datetime(df["Date"], errors="coerce")
    df["当日收盘价"] = pd.to_numeric(df["SP500"], errors="coerce")
    df["TTM每股盈利(EPS)"] = pd.to_numeric(df["Earnings"], errors="coerce")
    df["TTM股息"] = pd.to_numeric(df["Dividend"], errors="coerce")
    df["席勒CAPE(PE10)"] = pd.to_numeric(df["PE10"], errors="coerce")
    df["PE(TTM)"] = df["当日收盘价"] / df["TTM每股盈利(EPS)"].where(df["TTM每股盈利(EPS)"].ne(0))
    df["股息率(%)"] = df["TTM股息"] / df["当日收盘价"].where(df["当日收盘价"] > 0) * 100.0
    df = df.dropna(subset=["数据日期", "当日收盘价"]).sort_values("数据日期")
    if start:
        df = df[df["数据日期"] >= pd.Timestamp(start)]
    df = df.reset_index(drop=True)
    df.attrs.update(raw.attrs)
    return df


def get_buffett_indicator_history(
    refresh: bool = False,
    max_age_days: int | None = 1,
) -> pd.DataFrame:
    """Fetch daily China A-share total market cap, nominal GDP, and Buffett Indicator (%)."""
    raw = load_or_fetch_csv(
        "market/A股巴菲特指标_lg.csv",
        ak.stock_buffett_index_lg,
        max_age_days=max_age_days,
        refresh=refresh,
        mainland_daily=True,
        required_columns=("日期", "收盘价", "总市值", "GDP"),
    )
    df = raw.copy()
    df["数据日期"] = pd.to_datetime(df["日期"], errors="coerce")
    for col in ("收盘价", "总市值", "GDP"):
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors="coerce")
    df = (
        df.dropna(subset=["数据日期", "总市值", "GDP"])
        .sort_values("数据日期")
        .drop_duplicates("数据日期", keep="last")
        .reset_index(drop=True)
    )
    df["总市值_亿"] = df["总市值"]
    df["总市值_万亿"] = df["总市值"] / 1e4
    df["GDP_万亿"] = df["GDP"] / 1e4
    df["巴菲特指标(%)"] = df["总市值"] / df["GDP"].where(df["GDP"] > 0) * 100.0
    df.attrs.update(raw.attrs)
    return df


def get_tx_index_history(
    symbol: str,
    label: str | None = None,
    refresh: bool = False,
    max_age_days: int | None = 1,
) -> pd.DataFrame:
    """Fetch long-horizon daily index price and turnover amount from Tencent via AKShare."""
    clean_code = symbol.strip().lower()
    if label:
        cache_name = f"market/{_sanitize_cache_name(label)}_tx.csv"
    else:
        cache_name = _resolve_asset_cache_name("index", clean_code, suffix="_tx")

    raw = load_or_fetch_csv(
        cache_name,
        lambda: ak.index_zh_daily_tx(symbol=clean_code),
        max_age_days=max_age_days,
        refresh=refresh,
        mainland_daily=True,
    )
    df = _standardize_date_close(raw, "date", "close")
    df["数据日期"] = df["Date"]
    df["当日收盘价"] = df["Close"]
    for col in ("volume", "turnover", "amount"):
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors="coerce")
    if "amount" in df.columns:
        df["成交额_亿"] = df["amount"] / 1e8
        df["成交额_万亿"] = df["amount"] / 1e12
    else:
        df["成交额_亿"] = float("nan")
        df["成交额_万亿"] = float("nan")
    df.attrs.update(raw.attrs)
    return df


def get_margin_account_history(
    refresh: bool = False,
    max_age_days: int | None = 1,
) -> pd.DataFrame:
    """Fetch China A-share daily margin financing & securities lending summary via Eastmoney."""
    raw = load_or_fetch_csv(
        "market/两融账户统计_em.csv",
        ak.stock_margin_account_info,
        max_age_days=max_age_days,
        refresh=refresh,
        mainland_daily=True,
        required_columns=("日期", "融资余额", "融券余额"),
    )
    df = raw.copy()
    df["数据日期"] = pd.to_datetime(df["日期"], errors="coerce")
    for col in ("融资余额", "融券余额", "融资买入额", "融券卖出额", "担保物总价值", "平均维持担保比例"):
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors="coerce")
    df = (
        df.dropna(subset=["数据日期", "融资余额"])
        .sort_values("数据日期")
        .drop_duplicates("数据日期", keep="last")
        .reset_index(drop=True)
    )
    df["两融余额_亿"] = df["融资余额"] + df["融券余额"]
    df["两融余额_万亿"] = df["两融余额_亿"] / 1e4
    df.attrs.update(raw.attrs)
    return df


_HTTP_HEADERS = {"User-Agent": "Mozilla/5.0"}
_SSE_INVESTOR_REPORT = "https://www.sse.com.cn/aboutus/publication/monthly/investor/"
_FINRA_MARGIN_URL = "https://www.finra.org/sites/default/files/2021-03/margin-statistics.xlsx"
_JPX_MARKET_CAP_URL = "https://www.jpx.co.jp/english/markets/statistics-equities/misc/tvdivq0000001w3y-att/historical-jika.xlsx"
_JPX_MARGIN_PAGE_URL = "https://www.jpx.co.jp/english/markets/statistics-equities/margin/05.html"


def _http_get_bytes(url: str, timeout: int = 20, *, referer: str | None = None) -> bytes:
    """Download URL payload using a browser-like User-Agent."""
    headers = _HTTP_HEADERS if referer is None else {**_HTTP_HEADERS, "Referer": referer}
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def _fetch_sse_account_report(month: str = "") -> pd.DataFrame:
    """Read monthly A-share account openings from one SSE year-to-date report."""
    query = urllib.parse.urlencode({
        "sqlId": "COMMON_SSE_TZZ_M_ALL_ACCT_C",
        "isPagination": "false",
        "MDATE": month,
    })
    payload = json.loads(_http_get_bytes(
        f"https://query.sse.com.cn/commonQuery.do?{query}", referer=_SSE_INVESTOR_REPORT,
    ))
    raw = pd.DataFrame(payload["result"])
    if raw.empty or not {"TERM", "MDATE", "A_ACCT"}.issubset(raw.columns):
        raise ValueError(f"上交所新开户月报缺少数据（{month or '最新一期'}）")

    report_months = raw["MDATE"].unique()
    if len(report_months) != 1 or (month and report_months[0] != month):
        raise ValueError(f"上交所新开户月报的统计截止月份异常（{month or '最新一期'}）")
    report_end = pd.to_datetime(report_months[0], format="%Y%m").to_period("M")
    monthly_rows = raw.loc[raw["TERM"].str.fullmatch(r"\d{4}\.(0[1-9]|1[0-2])", na=False)]
    periods = pd.to_datetime(monthly_rows["TERM"], format="%Y.%m").dt.to_period("M")
    # The table includes annual totals and zero-filled future months.
    published = monthly_rows.loc[periods.le(report_end), ["A_ACCT"]].copy()
    published.index = pd.PeriodIndex(periods.loc[published.index])
    published = published.sort_index()
    expected_months = pd.period_range(f"{report_end.year}-01", report_end, freq="M")
    counts = pd.to_numeric(published["A_ACCT"], errors="coerce")
    if not published.index.equals(expected_months) or not counts.ge(0).all() or counts.eq(float("inf")).any():
        raise ValueError(f"上交所新开户月报包含缺失或无效的月度数据（{report_end}）")
    return pd.DataFrame({
        "数据日期": published.index.to_timestamp(how="end").normalize(),
        "A股新开户_万户": counts.to_numpy(),
    })


def get_sse_new_account_history(
    refresh: bool = False,
    max_age_days: int | None = 1,
) -> pd.DataFrame:
    """Fetch SSE monthly A-share account openings in 万户 from January 2021."""
    def _fetch() -> pd.DataFrame:
        latest = _fetch_sse_account_report()
        latest_year = latest["数据日期"].iloc[-1].year
        past_years = [_fetch_sse_account_report(f"{year}12") for year in range(2021, latest_year)]
        return pd.concat([*past_years, latest], ignore_index=True)

    raw = load_or_fetch_csv(
        "market/上交所A股新开户_sse.csv",
        _fetch,
        max_age_days=max_age_days,
        refresh=refresh,
        required_columns=("数据日期", "A股新开户_万户"),
    )
    return raw.assign(数据日期=pd.to_datetime(raw["数据日期"]))


def _fetch_wb_series(country: str, indicator: str) -> pd.Series:
    """Fetch annual non-null observations keyed by integer year from World Bank WDI API."""
    url = f"https://api.worldbank.org/v2/country/{country}/indicator/{indicator}?format=json&per_page=100"
    payload = json.loads(_http_get_bytes(url).decode("utf-8"))
    if not isinstance(payload, list) or len(payload) < 2 or not isinstance(payload[1], list):
        raise ValueError(f"World Bank returned unexpected payload for {country}/{indicator}")
    rows = {}
    for item in payload[1]:
        val = item.get("value")
        yr = item.get("date")
        if val is not None and str(yr).isdigit():
            rows[int(yr)] = float(val)
    return pd.Series(rows, dtype="float64")


def get_wb_market_history(
    country: str,
    label: str | None = None,
    refresh: bool = False,
    max_age_days: int | None = 7,
) -> pd.DataFrame:
    """Fetch World Bank annual Market Cap, GDP, Buffett Indicator, Turnover Value, and Turnover Ratio."""
    country_code = country.strip().upper()
    if not re.fullmatch(r"[A-Z]{2,3}", country_code):
        raise ValueError(f"国家或地区代码无效: {country}")
    cache_name = f"market/{_sanitize_cache_name(label or country_code)}_wb.csv"

    def _fetch() -> pd.DataFrame:
        indicators = {
            "巴菲特指标(%)": "CM.MKT.LCAP.GD.ZS",
            "总市值_美元": "CM.MKT.LCAP.CD",
            "GDP_美元": "NY.GDP.MKTP.CD",
            "年成交额_美元": "CM.MKT.TRAD.CD",
            "年换手率(%)": "CM.MKT.TRNR",
        }
        cols = {col: _fetch_wb_series(country_code, ind) for col, ind in indicators.items()}
        frame = pd.DataFrame(cols).sort_index()
        frame.index.name = "年份"
        frame = frame.reset_index()
        return frame

    raw = load_or_fetch_csv(cache_name, _fetch, max_age_days=max_age_days, refresh=refresh)
    df = raw.copy()
    df["年份"] = pd.to_numeric(df["年份"], errors="coerce").astype("Int64")
    df = df.dropna(subset=["年份"]).sort_values("年份").drop_duplicates("年份", keep="last").reset_index(drop=True)
    for col in ("巴菲特指标(%)", "总市值_美元", "GDP_美元", "年成交额_美元", "年换手率(%)"):
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors="coerce")
    df["数据日期"] = pd.to_datetime(df["年份"].astype(str) + "-12-31", errors="coerce")
    df["总市值_万亿美元"] = df["总市值_美元"] / 1e12
    df["GDP_万亿美元"] = df["GDP_美元"] / 1e12
    df["年成交额_万亿美元"] = df["年成交额_美元"] / 1e12
    computed_ratio = df["总市值_美元"] / df["GDP_美元"].where(df["GDP_美元"] > 0) * 100.0
    df["巴菲特指标(%)"] = df["巴菲特指标(%)"].fillna(computed_ratio)
    df.attrs.update(raw.attrs)
    return df


def get_us_margin_debt_history(
    refresh: bool = False,
    max_age_days: int | None = 7,
) -> pd.DataFrame:
    """Fetch official monthly US FINRA customer margin debit & free credit balances ($B/$T)."""
    def _fetch() -> pd.DataFrame:
        content = _http_get_bytes(_FINRA_MARGIN_URL)
        return pd.read_excel(io.BytesIO(content))

    raw = load_or_fetch_csv("market/美股FINRA融资余额.csv", _fetch, max_age_days=max_age_days, refresh=refresh)
    df = raw.copy()
    month_col = df.columns[0]
    debit_col = next((c for c in df.columns if "Debit Balances" in str(c)), df.columns[1])
    cash_credit_col = next((c for c in df.columns if "Cash Accounts" in str(c)), df.columns[2])
    margin_credit_col = next((c for c in df.columns if "Free Credit" in str(c) and "Margin Accounts" in str(c)), df.columns[3])

    df["数据日期"] = pd.to_datetime(df[month_col].astype(str).str.strip(), format="%Y-%m", errors="coerce") + pd.offsets.MonthEnd(0)
    for col in (debit_col, cash_credit_col, margin_credit_col):
        df[col] = pd.to_numeric(df[col], errors="coerce")
    df = df.dropna(subset=["数据日期", debit_col]).sort_values("数据日期").drop_duplicates("数据日期", keep="last").reset_index(drop=True)

    df["融资余额_十亿美元"] = df[debit_col] / 1e3
    df["融资余额_万亿美元"] = df[debit_col] / 1e6
    df["现金账户自由贷方_十亿美元"] = df[cash_credit_col] / 1e3
    df["融资账户自由贷方_十亿美元"] = df[margin_credit_col] / 1e3
    total_credit = df["现金账户自由贷方_十亿美元"] + df["融资账户自由贷方_十亿美元"]
    df["净融资余额_十亿美元"] = df["融资余额_十亿美元"] - total_credit
    df["融资与现金贷方比(%)"] = df["融资余额_十亿美元"] / df["现金账户自由贷方_十亿美元"].where(df["现金账户自由贷方_十亿美元"] > 0) * 100.0
    df.attrs.update(raw.attrs)
    return df


def _parse_jpx_market_cap_sheet(sheet_df: pd.DataFrame) -> pd.DataFrame:
    """Extract monthly `(数据日期, 总市值_百万日元)` rows from a JPX historical-jika sheet."""
    total_col = None
    for r_idx in range(min(8, len(sheet_df))):
        for c_idx, val in enumerate(sheet_df.iloc[r_idx]):
            text = "" if pd.isna(val) else str(val)
            if "合計" in text or "Total" in text:
                total_col = c_idx
                break
        if total_col is not None:
            break
    if total_col is None:
        total_col = sheet_df.shape[1] - 1

    out = pd.DataFrame({
        "数据日期": pd.to_datetime(sheet_df.iloc[:, 0], format="mixed", errors="coerce"),
        "总市值_百万日元": pd.to_numeric(sheet_df.iloc[:, total_col], errors="coerce"),
    })
    return out.dropna(subset=["数据日期", "总市值_百万日元"]).reset_index(drop=True)


def get_jp_market_cap_history(
    refresh: bool = False,
    max_age_days: int | None = 7,
) -> pd.DataFrame:
    """Fetch official Tokyo Stock Exchange (JPX) monthly total market capitalization (1949~latest)."""
    def _fetch() -> pd.DataFrame:
        xl = pd.ExcelFile(io.BytesIO(_http_get_bytes(_JPX_MARKET_CAP_URL)))
        frames = [_parse_jpx_market_cap_sheet(xl.parse(name)) for name in xl.sheet_names]
        # Prefer the newer sheet when overlapping dates occur.
        combined = pd.concat(reversed(frames), ignore_index=True)
        return combined

    raw = load_or_fetch_csv("market/日本东证总市值_jpx.csv", _fetch, max_age_days=max_age_days, refresh=refresh)
    df = raw.copy()
    df["数据日期"] = pd.to_datetime(df["数据日期"], errors="coerce")
    df["总市值_百万日元"] = pd.to_numeric(df["总市值_百万日元"], errors="coerce")
    df = df.dropna(subset=["数据日期", "总市值_百万日元"]).sort_values("数据日期").drop_duplicates("数据日期", keep="last").reset_index(drop=True)
    df["东证总市值_万亿日元"] = df["总市值_百万日元"] / 1e6
    df.attrs.update(raw.attrs)
    return df


def _parse_jpx_margin_sheet(sheet_df: pd.DataFrame) -> pd.DataFrame:
    """Extract weekly Total margin buy/sell value (million JPY) from a JPX margin workbook."""
    total_col = None
    for r_idx in range(min(8, len(sheet_df))):
        for c_idx, val in enumerate(sheet_df.iloc[r_idx]):
            text = "" if pd.isna(val) else str(val)
            if "合計" in text and "Total" in text:
                total_col = c_idx
                break
        if total_col is not None:
            break
    if total_col is None or total_col + 3 >= sheet_df.shape[1]:
        raise ValueError("Unable to locate Total margin buy/sell columns in JPX margin sheet")

    out = pd.DataFrame({
        "数据日期": pd.to_datetime(sheet_df.iloc[:, 0], format="mixed", errors="coerce"),
        "融券卖残_百万日元": pd.to_numeric(sheet_df.iloc[:, total_col + 1], errors="coerce"),
        "融资买残_百万日元": pd.to_numeric(sheet_df.iloc[:, total_col + 3], errors="coerce"),
    })
    return out.dropna(subset=["数据日期", "融资买残_百万日元"]).reset_index(drop=True)


def get_jp_margin_balance_history(
    refresh: bool = False,
    max_age_days: int | None = 3,
) -> pd.DataFrame:
    """Fetch official weekly JPX margin buying & selling balances (2002~latest)."""
    def _fetch() -> pd.DataFrame:
        page_html = _http_get_bytes(_JPX_MARGIN_PAGE_URL).decode("utf-8", errors="ignore")
        links = re.findall(r'href="([^"]*(?:mtcurrent_hist\.xlsx|747r\.xls)[^"]*)"', page_html, re.I)
        if not links:
            raise RuntimeError("No historical or current JPX margin file links found on JPX page")
        # Parse older archive first so newer mtcurrent_hist rows win on overlap.
        ordered = sorted(links, key=lambda u: 0 if "747r" in u.lower() else 1)
        frames = []
        for link in ordered:
            url = f"https://www.jpx.co.jp{link}" if link.startswith("/") else link
            xl = pd.ExcelFile(io.BytesIO(_http_get_bytes(url)))
            frames.append(_parse_jpx_margin_sheet(xl.parse(xl.sheet_names[0])))
        return pd.concat(frames, ignore_index=True)

    raw = load_or_fetch_csv("market/日本东证信用余额_jpx.csv", _fetch, max_age_days=max_age_days, refresh=refresh)
    df = raw.copy()
    df["数据日期"] = pd.to_datetime(df["数据日期"], errors="coerce")
    for col in ("融资买残_百万日元", "融券卖残_百万日元"):
        df[col] = pd.to_numeric(df[col], errors="coerce")
    df = df.dropna(subset=["数据日期", "融资买残_百万日元"]).sort_values("数据日期").drop_duplicates("数据日期", keep="last").reset_index(drop=True)
    df["融资买残_万亿日元"] = df["融资买残_百万日元"] / 1e6
    df["融券卖残_万亿日元"] = df["融券卖残_百万日元"] / 1e6
    df["信用净买入_万亿日元"] = df["融资买残_万亿日元"] - df["融券卖残_万亿日元"]
    df["信用买残卖残比"] = df["融资买残_万亿日元"] / df["融券卖残_万亿日元"].where(df["融券卖残_万亿日元"] > 0)
    df.attrs.update(raw.attrs)
    return df
