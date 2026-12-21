from __future__ import annotations

import argparse
from functools import partial
import json
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core import (
    get_stock_name,
    get_valuation_history,
    normalize_symbol,
    plot_drawdown_history,
    plot_market_cap_net_profit,
    plot_market_cap_revenue,
    plot_price_and_valuation,
    plot_price_dividend_yield,
    plot_valuation_history,
)
from core.fetch import RESEARCH_DIR

DEMO_OUTPUT = ROOT / "output" / "demo" / "stock-drawdown.html"


def _drawdown_for_stock(code: str) -> Path:
    quotes = get_valuation_history(code)
    name = get_stock_name(code)
    return plot_drawdown_history(
        quotes, name=f"{name} ({code})", subject=name, code=code,
        date_col="数据日期", value_col="当日收盘价", analysis_name="未复权股价回撤",
        source_note="数据来源：东方财富 (AKShare) · CNY 未复权收盘价（不含分红）",
    )


def _chart_jobs(code: str):
    yield "总市值与归母净利润", partial(plot_market_cap_net_profit, code)
    yield "总市值与营收", partial(plot_market_cap_revenue, code)
    for metric in ("PE(TTM)", "市净率", "市销率", "市现率"):
        yield f"{metric}历史分位", partial(plot_valuation_history, code, metric=metric)
        yield f"股价与{metric}", partial(plot_price_and_valuation, code, metric=metric)
    yield "股息率", partial(plot_price_dividend_yield, code)
    yield "未复权股价回撤", partial(_drawdown_for_stock, code)


def _demo() -> Path:
    fixture = pd.DataFrame({
        "Date": pd.date_range("2023-01-01", periods=16, freq="MS"),
        "Close": [100, 108, 105, 117, 112, 97, 90, 99, 106, 118, 125, 120, 109, 115, 127, 132],
    })
    return plot_drawdown_history(
        fixture, name="离线演示（模拟数据）", out_path=DEMO_OUTPUT,
        source_note="模拟数据，仅用于演示，不代表任何真实标的或收益。",
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="根据股票代码生成个股研究图表")
    parser.add_argument("codes", nargs="*", metavar="股票代码", help="要分析的 A 股代码")
    parser.add_argument(
        "--config", type=Path,
        help="股票清单 JSON 路径（默认读取资料目录下的 config.local.json）",
    )
    parser.add_argument("--demo", action="store_true", help="不联网，用模拟数据生成一张回撤演示图")
    args = parser.parse_args(argv)
    if args.demo:
        if args.codes or args.config is not None:
            parser.error("--demo 不能和股票代码或 --config 一起使用")
        print(_demo())
        return 0

    codes = args.codes
    if not codes:
        config_path = args.config if args.config is not None else RESEARCH_DIR / "config.local.json"
        try:
            config = json.loads(config_path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError) as exc:
            parser.error(f"请提供股票代码或可读取的股票清单：{exc}")
        codes = config.get("stocks") if isinstance(config, dict) else None
        if not isinstance(codes, list) or not codes or not all(isinstance(code, str) for code in codes):
            parser.error('股票清单的 "stocks" 应为非空的字符串列表')
    try:
        codes = list(dict.fromkeys(normalize_symbol(code)["code"] for code in codes))
    except ValueError as exc:
        parser.error(str(exc))

    successes = 0
    failures = []
    for code in codes:
        print(f"\n=== 生成 {code} 个股研究图 ===", flush=True)
        for label, run in _chart_jobs(code):
            try:
                path = run()
            except Exception as exc:
                # This is the CLI boundary: don't discard other charts on a provider failure.
                failures.append(f"{code} · {label}：{type(exc).__name__}: {exc}")
                print(f"出图失败：{code} · {label}（继续其余图）", file=sys.stderr, flush=True)
            else:
                successes += 1
                print(path)
    print(f"\n生成完成：成功 {successes} 张，失败 {len(failures)} 张。", flush=True)
    for failure in failures:
        print(f"- {failure}", file=sys.stderr)
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
