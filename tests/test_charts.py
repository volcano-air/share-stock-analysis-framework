import json
import re
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import pandas as pd

from core.charts import (
    plot_asset_comparison,
    plot_drawdown_history,
    plot_index_earnings,
    plot_index_turnover,
    plot_index_valuation_and_price,
    plot_market_cap_net_profit,
    plot_market_cap_revenue,
    plot_pb_history,
    plot_pe_history,
    plot_price_dividend_yield,
    plot_price_pe,
    plot_ratio_and_scale,
    plot_turnover_and_index,
)
from core.theme import PALETTE


def _extract_plotly_payload(html: str) -> dict:
    match = re.search(r"Plotly\.newPlot\(\s*\"[^\"]+\",\s*\[.*?\],\s*(\{.*\}),\s*\{", html, re.S)
    if not match:
        raise AssertionError("Plotly.newPlot layout payload not found in HTML")
    return json.loads(match.group(1))


def _simulate_button_relayout(html: str, args0: dict) -> dict:
    """Execute embedded chart JS in V8 and apply a single button relayout action."""
    import py_mini_racer
    from core.theme import AUTO_Y_RESCALE_JS

    match = re.search(r"Plotly\.newPlot\(\s*\"[^\"]+\",\s*(\[.*?\]),\s*(\{.*\}),\s*(\{.*?\})\s*\)", html, re.S)
    if not match:
        raise AssertionError("Plotly.newPlot call not found in HTML")
    ctx = py_mini_racer.MiniRacer()
    ctx.eval(f"""
    var __handler = null;
    var __upd = null;
    var __gd = {{
      data: {match.group(1)},
      layout: {match.group(2)},
      style: {{}},
      on: function(ev, fn) {{ if (ev === 'plotly_relayout') __handler = fn; }}
    }};
    var window = {{ innerHeight: 900, addEventListener: function() {{}} }};
    var document = {{
      getElementsByClassName: function() {{ return [__gd]; }},
      createElement: function() {{
        return {{ getContext: function() {{ return {{ font: '', measureText: function(t) {{ return {{ width: (t || '').length * 8 }}; }} }}; }} }};
      }}
    }};
    var Plotly = {{
      relayout: function(gd, upd) {{
        __upd = upd;
        Object.keys(upd).forEach(function(k) {{
          var m = k.match(/^([^.]+)\\.(.+)$/);
          if (m) {{
            if (!gd.layout[m[1]]) gd.layout[m[1]] = {{}};
            gd.layout[m[1]][m[2]] = upd[k];
          }}
        }});
        return {{ then: function(ok) {{ if (ok) ok(); return this; }} }};
      }}
    }};
    {AUTO_Y_RESCALE_JS}
    var a = {json.dumps(args0)};
    Object.keys(a).forEach(function(k) {{
      var m = k.match(/^([^.]+)\\.(.+)$/);
      if (m) {{
        if (!__gd.layout[m[1]]) __gd.layout[m[1]] = {{}};
        __gd.layout[m[1]][m[2]] = a[k];
      }}
    }});
    if (a['xaxis.range']) __gd.layout.xaxis.autorange = false;
    __handler(a);
    """)
    return json.loads(ctx.eval("JSON.stringify(__upd)"))


class TestCharts(unittest.TestCase):
    def test_valuation_dashes_a_short_gap_and_breaks_a_long_gap(self) -> None:
        df = pd.DataFrame({
            "数据日期": pd.to_datetime(["2025-01-01", "2025-01-02", "2025-01-03", "2025-01-04", "2025-03-01"]),
            "市净率": [2, None, 3, 4, 5],
            "当日收盘价": [1000, 1010, 1020, 1030, 1040],
        })
        with patch("core.charts.save_plotly_chart") as save:
            plot_index_valuation_and_price(
                df,
                "测试指数全收益",
                subject="测试指数",
                code="TR001",
                folder_code="TR001-PR001",
                metric="市净率",
                price_label="全收益指数点位",
                price_tag="全收益指数",
            )
        fig = save.call_args.args[0]
        self.assertEqual(fig.data[0].mode, "lines")
        self.assertEqual(fig.data[1].mode, "lines")
        self.assertEqual(fig.data[1].name, "全收益指数点位")
        self.assertFalse(fig.data[0].connectgaps)
        self.assertTrue(pd.isna(fig.data[0].y[1]))
        self.assertTrue(pd.isna(fig.data[0].y[-2]))
        orphan_markers = [tr for tr in fig.data if tr.mode == "markers"]
        self.assertGreaterEqual(len(orphan_markers), 1)
        self.assertIn("2025-01-01", orphan_markers[0].x)
        out_path_str = str(save.call_args.args[1])
        self.assertIn("测试指数(TR001-PR001)", out_path_str)
        self.assertIn("PB与全收益指数对照.html", out_path_str)
        bridges = [trace for trace in fig.data if trace.meta == "short-gap"]
        self.assertEqual(len(bridges), 1)
        self.assertEqual(list(bridges[0].x), ["2025-01-01", "2025-01-03", None])
        self.assertEqual(list(bridges[0].y), [2, 3, None])
        self.assertEqual(bridges[0].line.dash, "dash")

    def test_index_chart_hides_sparse_segments_and_retains_etf_history(self) -> None:
        dates = pd.to_datetime([
            "2025-01-01", "2025-01-04", "2025-02-01", "2025-02-02",
            "2025-02-04", "2025-02-05", "2025-02-06", "2025-02-07", "2025-03-01",
        ])
        val = pd.DataFrame({"数据日期": dates, "市净率": [20, 21, 1, 2, 3, 4, 5, 6, 22]})
        quotes = pd.DataFrame({"Date": pd.date_range("2025-01-01", "2025-03-15"), "Close": 100.0})
        df = quotes.rename(columns={"Date": "数据日期", "Close": "当日收盘价"}).merge(val, on="数据日期", how="left")
        with patch("core.charts.save_plotly_chart") as save:
            plot_index_valuation_and_price(df, "测试指数", metric="市净率", min_segment_points=5)
        fig = save.call_args.args[0]
        metric, etf = fig.data[:2]
        shown = {x: y for x, y in zip(metric.x, metric.y) if pd.notna(y)}
        self.assertEqual(list(shown.values()), [1, 2, 3, 4, 5, 6])
        self.assertEqual(list(etf.x), quotes["Date"].dt.strftime("%Y-%m-%d").tolist())
        self.assertEqual(fig.layout.meta["full_stats"]["q50"], 3.5)
        self.assertEqual(fig.layout.meta["full_stats"]["metric_end"], "2025-02-07")
        self.assertEqual(list(val["市净率"]), [20, 21, 1, 2, 3, 4, 5, 6, 22])
        bridge, = [tr for tr in fig.data if tr.meta == "short-gap"]
        self.assertEqual(list(bridge.x), ["2025-02-02", "2025-02-04", None])
        self.assertEqual(bridge.line.dash, "dash")

    def test_stock_fundamental_lines_connect_the_bar_centres(self) -> None:
        value = pd.DataFrame({
            "数据日期": pd.to_datetime(["2025-01-02", "2025-10-31"]), "总市值_亿": [100, 200],
        })
        reports = pd.DataFrame({
            "REPORT_DATE": pd.to_datetime(["2025-03-31", "2025-06-30"]),
            "REPORT_DATE_NAME": ["一季报", "半年报"],
            "有效披露日": pd.to_datetime(["2025-04-30", "2025-08-31"]),
            "TTM归母净利润_亿": [10, 15],
            "TTM营收_亿": [40, 36],
        })
        with (
            patch("core.charts.get_valuation_history", return_value=value),
            patch("core.charts.get_financial_ttm", return_value=reports),
            patch("core.charts.get_stock_name", return_value="测试公司"),
            patch("core.charts.save_plotly_chart") as save,
        ):
            for plot in (plot_market_cap_net_profit, plot_market_cap_revenue):
                with self.subTest(plot=plot.__name__):
                    plot("000001")
                    bars, _, trend = save.call_args.args[0].data
                    self.assertEqual(bars.type, "bar")
                    self.assertEqual(trend.mode, "lines+markers")
                    self.assertEqual(list(bars.x), list(trend.x))
                    self.assertEqual(list(bars.y), list(trend.y))
                    self.assertEqual(bars.yaxis, trend.yaxis)
                    self.assertEqual(bars.legendgroup, trend.legendgroup)

    def test_asset_comparison_keeps_dips_on_noncommon_trading_days(self) -> None:
        a = pd.DataFrame({"Date": pd.to_datetime(["2024-01-02", "2024-01-03", "2024-01-04"]), "Close": [100, 50, 100]})
        b = pd.DataFrame({"Date": pd.to_datetime(["2024-01-02", "2024-01-04"]), "Close": [100, 100]})
        with patch("core.charts.save_plotly_chart") as save:
            _, stats = plot_asset_comparison({"市场A": a, "市场B": b}, "市场对比")
        self.assertEqual(stats["最大回撤"].tolist(), ["-50.00%", "0.00%"])
        fig = save.call_args.args[0]
        self.assertEqual(list(fig.data[0].x), ["2024-01-02", "2024-01-03", "2024-01-04"])
        self.assertEqual(list(fig.data[1].x), ["2024-01-02", "2024-01-04"])

    def test_zoomed_comparison_uses_common_start_and_end(self) -> None:
        days = pd.date_range("2024-01-01", periods=8)
        a = pd.DataFrame({"Date": days, "Close": [100, 500, 100, 50, 110, 120, 600, 100]})
        b = pd.DataFrame({"Date": days[[0, 2, 4, 5, 7]], "Close": [100, 100, 105, 110, 100]})
        with tempfile.TemporaryDirectory() as tmpdir, patch("core.theme.CHARTS_DIR", Path(tmpdir)):
            path, _ = plot_asset_comparison({"市场A": a, "市场B": b}, "市场对比")
            html = path.read_text(encoding="utf-8")
        title = _simulate_button_relayout(html, {"xaxis.range": ["2024-01-02", "2024-01-07"]})["title.text"]
        self.assertIn("2024-01-03 ~ 2024-01-06", title)
        self.assertIn("+20.0%", title)
        self.assertIn("+10.0%", title)
        self.assertIn("回撤 -50.0%", title)
        title = _simulate_button_relayout(html, {"xaxis.range": ["2024-01-02", "2024-01-04"]})["title.text"]
        self.assertIn("共同交易日不足两个", title)

    def test_plot_pe_history_handles_negative_pe_without_invalid_range(self) -> None:
        dates = pd.date_range("2022-01-01", periods=30, freq="ME")
        pe_vals = [-80.0, -50.0] + [-5.0] * 28
        val_df = pd.DataFrame(
            {
                "数据日期": dates,
                "当日收盘价": [10.0] * 30,
                "总市值_亿": [100.0] * 30,
                "PE(TTM)": pe_vals,
            }
        )
        val_df.attrs["cache_updated_at"] = "2026-12-01 10:00"

        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_path = Path(tmpdir)
            with (
                patch("core.charts.get_valuation_history", return_value=val_df),
                patch("core.charts.get_stock_name", return_value="测试公司"),
                patch("core.charts.ensure_dirs"),
                patch("core.theme.CHARTS_DIR", tmp_path),
            ):
                out_path = plot_pe_history("000001")
                self.assertTrue(out_path.exists())
                html = out_path.read_text(encoding="utf-8")
                layout = _extract_plotly_payload(html)
                footer_texts = [ann["text"] for ann in layout["annotations"]]
                self.assertTrue(any("缓存时间：2026-12-01 10:00" in t for t in footer_texts))
                y_range = layout["yaxis"]["range"]
                self.assertLess(y_range[0], y_range[1])
                self.assertLessEqual(y_range[0], -80.0)
                self.assertIn("不适用(非正值)", layout["title"]["text"])
                self.assertNotIn("shapes", layout)

    def test_market_cap_subtitle_uses_disclosed_ratio(self) -> None:
        val_df = pd.DataFrame(
            {
                "数据日期": pd.to_datetime(["2025-03-31", "2025-04-20"]),
                "总市值_亿": [100.0, 200.0],
            }
        )
        val_df.attrs["cache_updated_at"] = "2026-12-01 10:00"
        fin_df = pd.DataFrame(
            {
                "REPORT_DATE": pd.to_datetime(["2024-12-31", "2025-03-31"]),
                "REPORT_DATE_NAME": ["2024年报", "2025一季报"],
                "有效披露日": pd.to_datetime(["2025-03-20", "2025-04-25"]),
                "TTM归母净利润_亿": [10.0, 20.0],
            }
        )
        fin_df.attrs["cache_updated_at"] = "2026-12-01 10:00"

        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_path = Path(tmpdir)
            with (
                patch("core.charts.get_valuation_history", return_value=val_df),
                patch("core.charts.get_financial_ttm", return_value=fin_df),
                patch("core.charts.get_stock_name", return_value="测试公司"),
                patch("core.charts.ensure_dirs"),
                patch("core.theme.CHARTS_DIR", tmp_path),
            ):
                out_path = plot_market_cap_net_profit("000001", align_by="notice_date")
                self.assertTrue(out_path.exists())
                self.assertIn("(按披露日)", out_path.name)
                html = out_path.read_text(encoding="utf-8")
                # 2025-04-20 is before 2025-04-25 disclosure of 2025Q1, so disclosed PE = 200 / 10 = 20.00x
                self.assertIn("20.00x", html)

    def test_market_cap_waits_for_ttm_availability(self) -> None:
        valuation = pd.DataFrame({
            "数据日期": pd.to_datetime(["2025-04-29", "2025-05-15", "2025-05-20"]),
            "总市值_亿": [200.0, 210.0, 220.0],
        })
        financials = pd.DataFrame({
            "REPORT_DATE": pd.to_datetime(["2024-12-31", "2025-03-31"]),
            "REPORT_DATE_NAME": ["2024年报", "2025一季报"],
            "有效披露日": pd.to_datetime(["2025-05-15", "2025-04-25"]),
            "TTM可用日": pd.to_datetime(["2025-05-15", "2025-05-15"]),
            "TTM归母净利润_亿": [10.0, 11.0],
        })
        with (
            patch("core.charts.get_valuation_history", return_value=valuation),
            patch("core.charts.get_financial_ttm", return_value=financials),
            patch("core.charts.get_stock_name", return_value="测试公司"),
            patch("core.charts.save_plotly_chart") as save,
        ):
            plot_market_cap_net_profit("000001", align_by="notice_date")
        customdata = save.call_args.args[0].data[1].customdata
        self.assertIsNone(customdata[0][0])
        self.assertIsNone(customdata[1][0])
        self.assertEqual(customdata[2][0], 20.0)
        self.assertEqual(customdata[2][1], "2025一季报")

    def test_market_cap_ignores_undisclosed_reports_for_latest_metrics(self) -> None:
        valuation = pd.DataFrame({
            "数据日期": pd.to_datetime(["2025-04-20"]),
            "总市值_亿": [200.0],
        })
        financials = pd.DataFrame({
            "REPORT_DATE": pd.to_datetime(["2024-12-31", "2025-03-31"]),
            "REPORT_DATE_NAME": ["2024年报", "2025一季报"],
            "有效披露日": pd.to_datetime([None, "2025-04-25"]),
            "TTM归母净利润_亿": [10.0, 20.0],
        })
        with (
            patch("core.charts.get_valuation_history", return_value=valuation),
            patch("core.charts.get_financial_ttm", return_value=financials),
            patch("core.charts.get_stock_name", return_value="测试公司"),
            patch("core.charts.ensure_dirs"),
            patch("core.charts.save_plotly_chart") as save,
        ):
            plot_market_cap_net_profit("000001", start_date="2024-01-01")
        fig = save.call_args.args[0]
        self.assertIn("无已披露数据", fig.layout.title.text)
        self.assertIn("不适用", fig.layout.title.text)
        self.assertTrue(any("已剔除 1 期" in a.text for a in fig.layout.annotations))

    def test_plot_price_pe_and_dividend_dual_axis(self) -> None:
        dates = pd.date_range("2024-01-01", periods=12, freq="ME")
        val_df = pd.DataFrame(
            {
                "数据日期": dates,
                "当日收盘价": [100 + i * 5 for i in range(12)],
                "总市值": [(100 + i * 5) * 10 for i in range(12)],
                "总市值_亿": [1000 + i * 50 for i in range(12)],
                "PE(TTM)": [20 + (i % 5) for i in range(12)],
                "市净率": [5.0 + (i % 3) * 0.5 for i in range(12)],
            }
        )
        val_df.attrs["cache_updated_at"] = "2026-12-01 15:00"
        div_df = pd.DataFrame(
            {
                "除权除息日": pd.to_datetime(["2024-06-20"]),
                "每股分红_元": [3.0],
                "总股本": [10.0],
                "方案进度": ["实施分配"],
            }
        )
        div_df.attrs["cache_updated_at"] = "2026-12-01 15:00"

        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_path = Path(tmpdir)
            with (
                patch("core.charts.get_valuation_history", return_value=val_df),
                patch("core.charts.get_dividend_history", return_value=div_df),
                patch("core.charts.get_stock_name", return_value="测试公司"),
                patch("core.charts.ensure_dirs"),
                patch("core.theme.CHARTS_DIR", tmp_path),
            ):
                pe_path = plot_price_pe("000001")
                div_path = plot_price_dividend_yield("000001")
                self.assertTrue(pe_path.exists())
                self.assertTrue(div_path.exists())
                self.assertIn("PE(TTM)与股价对照", pe_path.name)
                self.assertIn("股息率与股价对照", div_path.name)
                layout = _extract_plotly_payload(pe_path.read_text(encoding="utf-8"))
                self.assertIn("yaxis2", layout)
                anns = [a.get("text", "") for a in layout.get("annotations", [])]
                self.assertEqual(anns.count("左轴：PE(TTM)"), 1)
                self.assertTrue(any("均值:" in t for t in anns))
                self.assertTrue(any("20%分位" in t for t in anns))
                self.assertTrue(any("80%分位" in t for t in anns))
                self.assertEqual(layout["meta"]["quantile_mode"], "window")
                self.assertEqual(len(layout["shapes"]), 4)
                self.assertTrue(all(s.get("layer") == "below" for s in layout["shapes"]))
                self.assertEqual(layout["font"]["family"], "Microsoft YaHei UI, Microsoft YaHei, PingFang SC, Arial, sans-serif")
                self.assertGreaterEqual(layout["font"]["size"], 14)
                q_anns = [
                    a for a in layout.get("annotations", [])
                    if any(k in a.get("text", "") for k in ("80%分位", "均值:", "20%分位"))
                ]
                self.assertEqual(len(q_anns), 3)
                self.assertTrue(all(a.get("bgcolor") for a in q_anns))
                self.assertTrue(all(a.get("font", {}).get("size", 0) >= 12.5 for a in q_anns))
                btn_labels = [b["label"] for m in layout["updatemenus"] for b in m["buttons"]]
                self.assertIn("半年", btn_labels)
                self.assertIn("当前区间分位", btn_labels)
                self.assertIn("全历史分位", btn_labels)
                self.assertTrue((tmp_path / "_assets" / "plotly.min.js").exists())

    def test_plot_index_valuation_and_earnings(self) -> None:
        dates = pd.date_range("2022-01-31", periods=24, freq="ME")
        idx_df = pd.DataFrame(
            {
                "数据日期": dates,
                "当日收盘价": [2000 + i * 20 for i in range(24)],
                "PE(TTM)": [25 + (i % 5) for i in range(23)] + [None],
                "隐含TTM盈利_点": [80 + i for i in range(23)] + [None],
            }
        )
        idx_df.attrs["cache_updated_at"] = "2026-12-01 20:00"
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_path = Path(tmpdir)
            with (
                patch("core.charts.ensure_dirs"),
                patch("core.theme.CHARTS_DIR", tmp_path),
            ):
                p_pe = plot_index_valuation_and_price(idx_df, name="测试指数", code="399123", metric="PE(TTM)")
                p_earn = plot_index_earnings(idx_df, name="测试指数", code="399123")
                self.assertTrue(p_pe.exists())
                self.assertTrue(p_earn.exists())
                pe_layout = _extract_plotly_payload(p_pe.read_text(encoding="utf-8"))
                earn_layout = _extract_plotly_payload(p_earn.read_text(encoding="utf-8"))
                self.assertEqual(pe_layout["meta"]["price_label"], "指数点位")
                self.assertEqual(earn_layout["meta"]["metric_label"], "隐含TTM盈利")
                self.assertEqual(pe_layout["meta"]["full_stats"]["metric_end"], "2023-11-30")
                self.assertEqual(pe_layout["xaxis"]["range"][-1], "2023-12-31")
                self.assertEqual(earn_layout["xaxis"]["range"][-1], "2023-12-31")
                self.assertEqual(earn_layout["meta"]["summary_unit"], "点")
                self.assertIn("无数据", earn_layout["title"]["text"])

    def test_six_month_button_displays_quantile_lines(self) -> None:
        dates = pd.date_range("2024-01-01", periods=500, freq="D")
        val_df = pd.DataFrame(
            {
                "数据日期": dates,
                "当日收盘价": [100.0 + i * 0.1 for i in range(500)],
                "PE(TTM)": [18.0 + (i % 15) for i in range(500)],
            }
        )
        val_df.attrs["cache_updated_at"] = "2026-12-02 10:00"
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_path = Path(tmpdir)
            with (
                patch("core.charts.get_valuation_history", return_value=val_df),
                patch("core.charts.get_stock_name", return_value="测试公司"),
                patch("core.charts.ensure_dirs"),
                patch("core.theme.CHARTS_DIR", tmp_path),
            ):
                out_path = plot_price_pe("000001")
                html = out_path.read_text(encoding="utf-8")
                layout = _extract_plotly_payload(html)
                self.assertEqual(layout["title"]["x"], 0.5)
                self.assertEqual(layout["title"]["xanchor"], "center")
                self.assertIn("历史分位:", layout["title"]["text"])
                self.assertNotIn("历史均值", layout["title"]["text"])
                full_span = f"{dates[0]:%Y-%m-%d} ~ {dates[-1]:%Y-%m-%d}"
                self.assertEqual(layout["title"]["text"].count(full_span), 1)
                footer = next(a["text"] for a in layout["annotations"] if a.get("name") == "chart-footer")
                self.assertNotIn("区间价格涨跌", footer)
                self.assertIn("149.90 元", layout["title"]["text"])
                self.assertEqual(layout["meta"]["min_window_days"], 0)
                self.assertIs(layout["xaxis"]["mirror"], True)
                self.assertEqual(layout["yaxis"]["gridcolor"], PALETTE["band_grid"])
                self.assertFalse(layout["yaxis2"]["showgrid"])
                self.assertEqual(layout["shapes"][0]["layer"], "below")
                half_btn = next(b for b in layout["updatemenus"][0]["buttons"] if b["label"] == "半年")
                upd = _simulate_button_relayout(html, half_btn["args"][0])
                self.assertTrue(upd["shapes[0].visible"])
                self.assertIn("均值:", upd["annotations[1].text"])
                self.assertIn("20%分位:", upd["annotations[2].text"])
                self.assertNotIn("窗口不足", upd["title.text"])
                self.assertIn("区间分位:", upd["title.text"])
                self.assertNotIn("区间均值", upd["title.text"])
                self.assertIn("22.00", upd["title.text"])
                self.assertIn("149.90 元", upd["title.text"])
                self.assertIn("区间价格涨跌(未复权，不含分红)", upd["title.text"])
                hist = _simulate_button_relayout(html, {"xaxis.range": ["2024-01-02", "2024-01-08"]})
                self.assertIn("区间末值(2024-01-08)", hist["title.text"])
                self.assertEqual(hist["title.text"].count("2024-01-02 ~ 2024-01-08"), 1)

                from core.metrics import calc_normal_quantiles, calc_percentile

                half_start = pd.Timestamp(half_btn["args"][0]["xaxis.range"][0])
                half_series = val_df.loc[val_df["数据日期"] >= half_start, "PE(TTM)"]
                half_norm = calc_normal_quantiles(half_series)
                half_pct = calc_percentile(half_series) * 100.0
                self.assertAlmostEqual(upd["shapes[2].y0"], half_norm["mean"], places=4)
                self.assertAlmostEqual(upd["shapes[0].y0"], half_norm["q20"], places=4)
                self.assertAlmostEqual(upd["shapes[0].y1"], half_norm["q80"], places=4)
                self.assertIn(f"{half_pct:.1f}%", upd["title.text"])

                band_buttons = layout["updatemenus"][-1]["buttons"]
                self.assertEqual([button["label"] for button in band_buttons], ["20%–80%", "均值 ±1σ"])
                sigma_args = band_buttons[1]["args"][0]
                window_sigma = _simulate_button_relayout(html, {**half_btn["args"][0], **sigma_args})
                self.assertNotIn("yaxis.gridcolor", window_sigma)
                self.assertEqual(window_sigma["shapes[0].name"], "均值 ±1σ 区间")
                self.assertIn("均值 −1σ:", window_sigma["annotations[2].text"])
                self.assertIn(f"{half_pct:.1f}%", window_sigma["title.text"])
                self.assertAlmostEqual(window_sigma["shapes[0].y0"], half_norm["mean"] - half_norm["std"])
                self.assertAlmostEqual(window_sigma["shapes[0].y1"], half_norm["mean"] + half_norm["std"])

                full_args = {**half_btn["args"][0], "meta.quantile_mode": "full"}
                full_stats = calc_normal_quantiles(val_df["PE(TTM)"])
                full_sigma = _simulate_button_relayout(html, {**full_args, **sigma_args})
                self.assertNotIn("历史均值", full_sigma["title.text"])
                self.assertIn("全历史分位", full_sigma["title.text"])
                half_span = f"{half_start:%Y-%m-%d} ~ {dates[-1]:%Y-%m-%d}"
                self.assertIn(f"({half_span})", full_sigma["title.text"])
                self.assertAlmostEqual(full_sigma["shapes[0].y0"], full_stats["mean"] - full_stats["std"])
                self.assertAlmostEqual(full_sigma["shapes[0].y1"], full_stats["mean"] + full_stats["std"])
                self.assertLessEqual(full_sigma["yaxis.range"][0], full_sigma["shapes[0].y0"])
                self.assertGreaterEqual(full_sigma["yaxis.range"][1], full_sigma["shapes[0].y1"])
                full_percentile = _simulate_button_relayout(html, {**full_args, **band_buttons[0]["args"][0]})
                self.assertAlmostEqual(full_percentile["shapes[0].y1"], full_stats["q80"])

    def test_window_quantile_requires_five_samples_even_in_all_view(self) -> None:
        df = pd.DataFrame({
            "数据日期": pd.date_range("2025-01-01", periods=5),
            "当日收盘价": [10, 11, 12, 13, 14],
            "PE(TTM)": [-1, 1, 2, 3, 4],
        })
        with (
            tempfile.TemporaryDirectory() as tmpdir,
            patch("core.theme.CHARTS_DIR", Path(tmpdir)),
            patch("core.charts.get_valuation_history", return_value=df),
            patch("core.charts.get_stock_name", return_value="测试公司"),
        ):
            html = plot_price_pe("000001").read_text(encoding="utf-8")
        current = _simulate_button_relayout(html, {"meta.quantile_mode": "window"})
        self.assertFalse(current["shapes[0].visible"])
        self.assertIn("有效样本不足", current["title.text"])
        sigma = _simulate_button_relayout(html, {"meta.band_mode": "sigma"})
        self.assertFalse(sigma["shapes[0].visible"])
        full = _simulate_button_relayout(html, {"meta.quantile_mode": "full"})
        self.assertTrue(full["shapes[0].visible"])

    def test_drawdown_annotation_and_js_interactions_across_chart_types(self) -> None:
        dates = pd.date_range("2020-01-01", periods=400, freq="B")
        nav_vals = [100.0 + i * 0.2 for i in range(400)]
        nav_vals[150] = 75.0  # clear trough
        asset_df = pd.DataFrame({"Date": dates, "Close": nav_vals})
        asset_df.attrs["cache_updated_at"] = "2026-12-02 10:00"
        peer_df = pd.DataFrame({"Date": dates, "Close": [100.0 + i * 0.1 for i in range(400)]})
        peer_df.attrs["cache_updated_at"] = "2026-12-02 10:00"

        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_path = Path(tmpdir)
            with (
                patch("core.charts.ensure_dirs"),
                patch("core.theme.CHARTS_DIR", tmp_path),
            ):
                dd_path = plot_drawdown_history(asset_df, name="测试指数", code="TEST")
                dd_html = dd_path.read_text(encoding="utf-8")
                dd_layout = _extract_plotly_payload(dd_html)
                self.assertNotIn("最大回撤", dd_layout["title"]["text"])
                self.assertIn("当前回撤", dd_layout["title"]["text"])
                trough_notes = [a for a in dd_layout["annotations"] if a.get("showarrow") and "最大回撤" in a["text"]]
                self.assertEqual(len(trough_notes), 1)
                one_y_btn = next(b for b in dd_layout["updatemenus"][0]["buttons"] if b["label"] == "1年")
                dd_upd = _simulate_button_relayout(dd_html, one_y_btn["args"][0])
                self.assertIn("区间最大回撤:", dd_upd["title.text"])

                cmp_path, _ = plot_asset_comparison(
                    {"资产A": asset_df, "资产B": peer_df},
                    title="双资产对比",
                    subject="双资产",
                    log_y=True,
                )
                cmp_html = cmp_path.read_text(encoding="utf-8")
                cmp_layout = _extract_plotly_payload(cmp_html)
                cmp_half = next(b for b in cmp_layout["updatemenus"][0]["buttons"] if b["label"] == "半年")
                cmp_upd = _simulate_button_relayout(cmp_html, cmp_half["args"][0])
                self.assertIn("曲线基准:", cmp_upd["title.text"])
                self.assertIn("yaxis.range", cmp_upd)

    def test_drawdown_summary_uses_peak_inside_window(self) -> None:
        df = pd.DataFrame({"Date": pd.date_range("2025-01-01", periods=5), "Close": [200, 100, 105, 102, 110]})
        with tempfile.TemporaryDirectory() as tmpdir, patch("core.theme.CHARTS_DIR", Path(tmpdir)):
            path = plot_drawdown_history(df, name="测试资产")
            html = path.read_text(encoding="utf-8")
        title = _simulate_button_relayout(html, {"xaxis.range": ["2025-01-02", "2025-01-05"]})["title.text"]
        self.assertIn("-2.86%", title)
        self.assertIn("2025-01-04", title)
        self.assertIn("历史回撤末值 -45.00%", title)

    def test_outlier_chart_defaults_to_unclipped_all_mode_and_supports_mobile_resize(self) -> None:
        dates = pd.date_range("2020-01-01", periods=100, freq="ME")
        pe_vals = [20.0 + (i % 8) for i in range(100)]
        pe_vals[25] = 125.0  # outlier spike that should NOT be clipped on default load
        val_df = pd.DataFrame(
            {
                "数据日期": dates,
                "当日收盘价": [100.0 + i * 2.0 for i in range(100)],
                "PE(TTM)": pe_vals,
            }
        )
        val_df.attrs["cache_updated_at"] = "2026-12-02 11:00"
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_path = Path(tmpdir)
            with (
                patch("core.charts.get_valuation_history", return_value=val_df),
                patch("core.charts.get_stock_name", return_value="测试指数"),
                patch("core.charts.ensure_dirs"),
                patch("core.theme.CHARTS_DIR", tmp_path),
            ):
                out_path = plot_price_pe("000001")
                html = out_path.read_text(encoding="utf-8")
                layout = _extract_plotly_payload(html)
                self.assertEqual(layout["meta"]["y_range_mode"], "all")
                self.assertGreater(layout["yaxis"]["range"][1], 125.0)
                self.assertGreater(layout["yaxis2"]["range"][1], float(val_df["当日收盘价"].max()))

                # Clicking "聚焦正常区间" focuses y-axis onto normal quantile band
                mode_menu = layout["updatemenus"][2]
                self.assertEqual(mode_menu["buttons"][0]["label"], "全部区间")
                focus_btn = mode_menu["buttons"][1]
                self.assertEqual(focus_btn["label"], "聚焦正常区间")
                focus_upd = _simulate_button_relayout(html, focus_btn["args"][0])
                self.assertLess(focus_upd["yaxis.range"][1], 50.0)

                # Mobile viewport (390px) formats cleanly with readable fonts and no overflow
                import py_mini_racer
                from core.theme import AUTO_Y_RESCALE_JS

                match = re.search(r"Plotly\.newPlot\(\s*\"[^\"]+\",\s*(\[.*?\]),\s*(\{.*\}),\s*(\{.*?\})\s*\)", html, re.S)
                ctx = py_mini_racer.MiniRacer()
                ctx.eval(f"""
                var __relayouts = [];
                var __gd = {{
                  data: {match.group(1)},
                  layout: {match.group(2)},
                  clientWidth: 390,
                  style: {{}},
                  on: function() {{}}
                }};
                var window = {{ innerHeight: 844, addEventListener: function() {{}} }};
                var document = {{
                  getElementsByClassName: function() {{ return [__gd]; }},
                  createElement: function() {{
                    return {{ getContext: function() {{ return {{ font: '', measureText: function(t) {{ return {{ width: (t || '').length * 8 }}; }} }}; }} }};
                  }}
                }};
                var Plotly = {{
                  relayout: function(gd, upd) {{ __relayouts.push(upd); return {{ then: function(ok) {{ if (ok) ok(); return this; }} }}; }}
                }};
                {AUTO_Y_RESCALE_JS}
                """)
                mobile_upd = json.loads(ctx.eval("JSON.stringify(__relayouts[__relayouts.length - 1])"))
                self.assertGreaterEqual(mobile_upd["yaxis.tickfont.size"], 12.5)
                self.assertGreaterEqual(mobile_upd["legend.font.size"], 13.5)
                self.assertEqual(mobile_upd["xaxis.nticks"], 5)
                self.assertEqual(mobile_upd["margin.l"], 52)

                # Desktop viewport (1440px) keeps centered title/legend and right-aligned mode menus
                ctx_desk = py_mini_racer.MiniRacer()
                ctx_desk.eval(f"""
                var __relayouts = [];
                var __gd = {{
                  data: {match.group(1)},
                  layout: {match.group(2)},
                  clientWidth: 1440,
                  style: {{}},
                  on: function() {{}}
                }};
                var window = {{ innerHeight: 900, addEventListener: function() {{}} }};
                var document = {{
                  getElementsByClassName: function() {{ return [__gd]; }},
                  createElement: function() {{
                    return {{ getContext: function() {{ return {{ font: '', measureText: function(t) {{ return {{ width: (t || '').length * 8 }}; }} }}; }} }};
                  }}
                }};
                var Plotly = {{
                  relayout: function(gd, upd) {{ __relayouts.push(upd); return {{ then: function(ok) {{ if (ok) ok(); return this; }} }}; }}
                }};
                {AUTO_Y_RESCALE_JS}
                """)
                desk_upd = json.loads(ctx_desk.eval("JSON.stringify(__relayouts[__relayouts.length - 1])"))
                self.assertEqual(layout["xaxis"]["domain"], [0.0, 1.0])
                self.assertEqual(desk_upd["title.x"], 0.5)
                self.assertEqual(desk_upd["legend.x"], 0.5)
                self.assertEqual(desk_upd["margin.l"], desk_upd["margin.r"])
                self.assertEqual(desk_upd["updatemenus[0].xanchor"], "left")
                last_menu = f'updatemenus[{len(layout["updatemenus"]) - 1}]'
                self.assertEqual(desk_upd[f"{last_menu}.xanchor"], "right")
                self.assertEqual(desk_upd[f"{last_menu}.x"], 1.0)

    def test_turnover_template_keeps_zero_baseline_and_waits_for_full_window(self) -> None:
        dates = pd.date_range("2025-01-02", periods=22, freq="B")
        data = pd.DataFrame({"数据日期": dates, "成交额": range(1, 23), "点位": range(100, 122)})
        settings = dict(
            subject="测试标的", code="TEST", analysis_name="成交额对照", title_text="测试成交额对照",
            amount_col="成交额", amount_unit="亿元", index_col="点位", index_name="点位",
            source_note="测试数据", caliber_note="测试口径",
        )
        with patch("core.charts.save_plotly_chart") as save:
            plot_turnover_and_index(data, source_dfs=[data], **settings)
        fig = save.call_args.args[0]
        self.assertEqual(fig.layout.yaxis.range[0], 0.0)
        self.assertTrue(pd.isna(fig.data[1].y[18]))
        self.assertAlmostEqual(fig.data[1].y[19], 10.5)

        short = data.iloc[:3]
        with patch("core.charts.save_plotly_chart") as save:
            plot_turnover_and_index(short, source_dfs=[short], **settings)
        self.assertIn("样本不足", save.call_args.args[0].layout.title.text)

        index = data.rename(columns={"点位": "收盘", "成交额": "成交金额"})
        with patch("core.charts.save_plotly_chart") as save:
            plot_index_turnover(index, name="测试指数", code="TEST")
        self.assertEqual(save.call_args.args[0].layout.yaxis.range[0], 0.0)

    def test_monthly_amount_chart_keeps_bars_and_uses_consecutive_months_for_average(self) -> None:
        data = pd.DataFrame({
            "数据日期": pd.to_datetime(["2026-01-31", "2026-02-28", "2026-03-31", "2026-05-31", "2026-06-30", "2026-07-31"]),
            "开户数": [10, 20, 30, 40, 50, 60],
            "点位": [100, 110, 120, 130, 140, None],
        })
        with patch("core.charts.save_plotly_chart") as save:
            plot_turnover_and_index(
                data, source_dfs=[data], subject="测试标的", code="TEST",
                analysis_name="新开户对照", title_text="新开户对照",
                amount_col="开户数", amount_unit="万户", index_col="点位", index_name="点位",
                source_note="测试数据", caliber_note="测试口径",
                monthly=True, amount_label="新开户数", ma_window=3,
            )
        fig = save.call_args.args[0]
        bars, average, index = fig.data
        self.assertEqual(bars.x[-1], "2026-07-15")
        self.assertEqual(bars.y[-1], 60)
        self.assertTrue(pd.isna(index.y[-1]))
        self.assertTrue(pd.isna(average.y[3]))
        self.assertTrue(pd.isna(average.y[4]))
        self.assertEqual((average.y[2], average.y[5]), (20.0, 50.0))
        self.assertIn("近 3 个月平均每月新开户数", average.name)
        self.assertIn("当月新开户数", fig.layout.title.text)
        self.assertEqual(fig.layout.yaxis.range[0], 0.0)
        self.assertEqual(tuple(fig.layout.xaxis.range), ("2026-01-01", "2026-07-31"))

    def test_wrapped_legend_clears_range_buttons_at_iframe_width(self) -> None:
        import py_mini_racer
        from core.theme import AUTO_Y_RESCALE_JS

        dates = pd.date_range("2020-01-02", periods=6, freq="B")
        base_df = pd.DataFrame({"Date": dates, "Close": [100, 102, 101, 104, 105, 108]})
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_path = Path(tmpdir)
            with (
                patch("core.theme.CHARTS_DIR", tmp_path),
                patch("core.fetch.CHARTS_DIR", tmp_path),
            ):
                out_path, _ = plot_asset_comparison(
                    series_map={
                        "指数甲全收益 (TR001)": base_df,
                        "指数丙全收益 (TR003)": base_df,
                        "指数乙全收益 (TR002)": base_df,
                        "创业板R全收益 (399606)": base_df,
                    },
                    title="A股核心宽基与红利全收益对比",
                    subject="A股宽基测试对比",
                    code="TEST",
                )
            html = out_path.read_text(encoding="utf-8")
            m = re.search(r"Plotly\.newPlot\(\s*\"[^\"]+\",\s*(\[.*?\]),\s*(\{.*\}),\s*\{", html, re.S)
            self.assertIsNotNone(m)
            ctx = py_mini_racer.MiniRacer()
            ctx.eval(f"""
            var __relayouts = [];
            var __gd = {{
              data: {m.group(1)},
              layout: {m.group(2)},
              clientWidth: 1000,
              style: {{}},
              on: function() {{}}
            }};
            var window = {{ innerHeight: 820, addEventListener: function() {{}} }};
            var document = {{
              getElementsByClassName: function() {{ return [__gd]; }},
              createElement: function() {{
                return {{ getContext: function() {{ return {{ font: '', measureText: function(t) {{ return {{ width: (t || '').length * 11 }}; }} }}; }} }};
              }}
            }};
            var Plotly = {{
              relayout: function(gd, upd) {{ __relayouts.push(upd); return {{ then: function(ok) {{ if (ok) ok(); return this; }} }}; }}
            }};
            {AUTO_Y_RESCALE_JS}
            """)
            upd = json.loads(ctx.eval("JSON.stringify(__relayouts[__relayouts.length - 1])"))
            plot_h = upd["height"] - upd["margin.t"] - upd["margin.b"]
            legend_top_px = (upd["legend.y"] - 1.0) * plot_h
            menu_bottom_px = (upd["updatemenus[0].y"] - 1.0) * plot_h
            # Two legend rows (~64px) + clearance above button height (~38px) => gap >= 100px
            self.assertGreaterEqual(legend_top_px - menu_bottom_px, 100.0)

    def test_quantile_chart_fits_navigator_iframe_and_keeps_title_on_range_click(self) -> None:
        import py_mini_racer
        from core.theme import AUTO_Y_RESCALE_JS

        dates = pd.date_range("2020-01-02", periods=60, freq="B")
        val_df = pd.DataFrame(
            {
                "数据日期": dates,
                "当日收盘价": [10.0 + i * 0.15 for i in range(len(dates))],
                "总市值": [(10.0 + i * 0.15) * 10 for i in range(len(dates))],
                "总市值_亿": [(10.0 + i * 0.15) * 0.1 for i in range(len(dates))],
                "PE(TTM)": [15.0 + i * 0.1 for i in range(len(dates))],
                "市净率": [1.8 + i * 0.02 for i in range(len(dates))],
            }
        )
        val_df.attrs["cache_updated_at"] = "2026-12-01 15:00"
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_path = Path(tmpdir)
            with (
                patch("core.charts.get_valuation_history", return_value=val_df),
                patch("core.charts.get_stock_name", return_value="测试股"),
                patch("core.charts.ensure_dirs"),
                patch("core.theme.CHARTS_DIR", tmp_path),
            ):
                out_path = plot_price_pe("000001")
            html = out_path.read_text(encoding="utf-8")
            m = re.search(r"Plotly\.newPlot\(\s*\"[^\"]+\",\s*(\[.*?\]),\s*(\{.*\}),\s*\{", html, re.S)
            self.assertIsNotNone(m)
            ctx = py_mini_racer.MiniRacer()
            ctx.eval(f"""
            var __relayouts = [];
            var __handler = null;
            var __gd = {{
              data: {m.group(1)},
              layout: {m.group(2)},
              clientWidth: 1050,
              style: {{}},
              on: function(ev, fn) {{ if (ev === 'plotly_relayout') __handler = fn; }}
            }};
            var window = {{ innerHeight: 680, addEventListener: function() {{}} }};
            var document = {{
              getElementsByClassName: function() {{ return [__gd]; }},
              createElement: function() {{
                return {{ getContext: function() {{ return {{ font: '', measureText: function(t) {{ return {{ width: (t || '').length * 10 }}; }} }}; }} }};
              }}
            }};
            var Plotly = {{
              relayout: function(gd, upd) {{ __relayouts.push(upd); return {{ then: function(ok) {{ if (ok) ok(); return this; }} }}; }}
            }};
            {AUTO_Y_RESCALE_JS}
            __gd.layout.xaxis.range = ['2020-02-01', '2020-03-25'];
            __handler({{'xaxis.range': ['2020-02-01', '2020-03-25']}});
            """)
            upd = json.loads(ctx.eval("JSON.stringify(__relayouts[__relayouts.length - 1])"))
            self.assertLessEqual(upd["height"], 680)
            self.assertTrue(upd["title.text"].startswith("<b style='font-size:30px;color:#1E293B;'>测试股 (000001) PE(TTM)与股价对照</b>"))
            self.assertIn("区间分位", re.sub(r"<[^>]+>", "", upd["title.text"]))
            self.assertIn("2020-03-25", upd["title.text"])

    def test_annotations_automatically_slide_away_from_curves(self) -> None:
        import py_mini_racer
        from core.theme import AUTO_Y_RESCALE_JS

        # Left side starts right at q20/mean so fixed-left labels would collide with the curve,
        # while the right half rises well above so the middle/lower bands are completely open.
        dates = pd.date_range("2020-01-02", periods=60, freq="ME")
        pe_vals = [15.0, 29.0] * 10 + [32.0] * 40
        val_df = pd.DataFrame(
            {
                "数据日期": dates,
                "当日收盘价": [100.0 + i * 2.0 for i in range(60)],
                "PE(TTM)": pe_vals,
            }
        )
        val_df.attrs["cache_updated_at"] = "2026-12-01 15:00"
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_path = Path(tmpdir)
            with (
                patch("core.charts.get_valuation_history", return_value=val_df),
                patch("core.charts.get_stock_name", return_value="避让测试"),
                patch("core.charts.ensure_dirs"),
                patch("core.theme.CHARTS_DIR", tmp_path),
            ):
                out_path = plot_price_pe("000001")
            html = out_path.read_text(encoding="utf-8")
            m = re.search(r"Plotly\.newPlot\(\s*\"[^\"]+\",\s*(\[.*?\]),\s*(\{.*\}),\s*\{", html, re.S)
            self.assertIsNotNone(m)
            ctx = py_mini_racer.MiniRacer()
            ctx.eval(f"""
            var __relayouts = [];
            var __gd = {{
              data: {m.group(1)},
              layout: {m.group(2)},
              clientWidth: 1050,
              style: {{}},
              on: function() {{}}
            }};
            var window = {{ innerHeight: 680, addEventListener: function() {{}} }};
            var document = {{
              getElementsByClassName: function() {{ return [__gd]; }},
              createElement: function() {{
                return {{ getContext: function() {{ return {{ font: '', measureText: function(t) {{ return {{ width: (t || '').length * 9 }}; }} }}; }} }};
              }}
            }};
            var Plotly = {{
              relayout: function(gd, upd) {{ __relayouts.push(upd); return {{ then: function(ok) {{ if (ok) ok(); return this; }} }}; }}
            }};
            {AUTO_Y_RESCALE_JS}
            """)
            upd = json.loads(ctx.eval("JSON.stringify(__relayouts[__relayouts.length - 1])"))
            # 20%分位 (~20.8) clashes on the left [0..1/3], so it automatically slides right into clear space.
            self.assertGreater(upd["annotations[2].x"], 0.25)
            # Trailing endpoint value badges are omitted and no right-side gutter is padded on xaxis.
            layout_dict = json.loads(m.group(2))
            self.assertEqual(len(layout_dict["annotations"]), 6)
            self.assertNotIn("xaxis.range", upd)
            # Left and right Y axes share the exact same number of grid intervals.
            n1 = (upd["yaxis.range"][1] - upd["yaxis.range"][0]) / upd["yaxis.dtick"]
            n2 = (upd["yaxis2.range"][1] - upd["yaxis2.range"][0]) / upd["yaxis2.dtick"]
            self.assertAlmostEqual(n1, n2, places=6)

    def test_integer_formatted_dual_axis_avoids_fractional_rounding(self) -> None:
        import py_mini_racer
        from core.theme import AUTO_Y_RESCALE_JS

        def _eval_dual_sync(left_vals: list[float], right_vals: list[float]) -> dict:
            dates = ["2020-01-02", "2022-01-04", "2024-01-02", "2026-12-02"]
            gd = {
                "data": [
                    {"type": "bar", "x": dates, "y": left_vals, "yaxis": "y"},
                    {"type": "scatter", "x": dates, "y": right_vals, "yaxis": "y2"},
                ],
                "layout": {
                    "meta": {"zero_baseline_axes": ["yaxis", "yaxis2"]},
                    "xaxis": {"range": [dates[0], dates[-1]]},
                    "yaxis": {"tickformat": ",.0f", "range": [0, max(left_vals) * 1.1]},
                    "yaxis2": {"tickformat": ",.0f", "range": [0, max(right_vals) * 1.1]},
                    "annotations": [],
                    "title": {"text": "test"},
                    "margin": {"l": 60, "r": 60, "t": 110, "b": 70},
                    "height": 680,
                },
            }
            ctx = py_mini_racer.MiniRacer()
            ctx.eval(
                f"""
            var __relayouts = [];
            var __gd = {json.dumps(gd)};
            __gd.clientWidth = 1050;
            __gd.style = {{}};
            __gd.on = function() {{}};
            var window = {{ innerHeight: 680, addEventListener: function() {{}} }};
            var document = {{
              getElementsByClassName: function() {{ return [__gd]; }},
              createElement: function() {{
                return {{ getContext: function() {{ return {{ font: '', measureText: function(t) {{ return {{ width: (t || '').length * 9 }}; }} }}; }} }};
              }}
            }};
            var Plotly = {{
              relayout: function(gd, upd) {{ __relayouts.push(upd); return {{ then: function(ok) {{ if (ok) ok(); return this; }} }}; }}
            }};
            {AUTO_Y_RESCALE_JS}
            """
            )
            return json.loads(ctx.eval("JSON.stringify(__relayouts[__relayouts.length - 1])"))

        upd_int = _eval_dual_sync([3.8, 9.8, 3.2, 0.7], [130.0, 310.0, 95.0, 314.0])
        self.assertAlmostEqual(upd_int["yaxis.dtick"] % 1, 0.0, places=6)
        self.assertEqual(upd_int["yaxis.tickformat"], ",.0f")
        n1 = (upd_int["yaxis.range"][1] - upd_int["yaxis.range"][0]) / upd_int["yaxis.dtick"]
        n2 = (upd_int["yaxis2.range"][1] - upd_int["yaxis2.range"][0]) / upd_int["yaxis2.dtick"]
        self.assertAlmostEqual(n1, n2, places=6)

        upd_small = _eval_dual_sync([0.4, 1.5, 0.9, 0.7], [80.0, 120.0, 100.0, 314.0])
        if abs(upd_small["yaxis.dtick"] - round(upd_small["yaxis.dtick"])) > 1e-6:
            self.assertEqual(upd_small["yaxis.tickformat"], ",.1f")

    def test_ratio_template_preserves_customdata_on_sorted_and_filtered_rows(self) -> None:
        data = pd.DataFrame({
            "数据日期": pd.to_datetime(["2023-12-31", "2022-12-31", "2021-12-31"]),
            "比例": [20.0, 18.0, 16.0],
            "规模": [200.0, None, 100.0],
        })
        with (
            tempfile.TemporaryDirectory() as tmpdir,
            patch("core.charts.ensure_dirs"),
            patch("core.theme.CHARTS_DIR", Path(tmpdir) / "charts"),
        ):
            path = plot_ratio_and_scale(
                data, source_dfs=[data], subject="测试标的", code="TEST", analysis_name="比例对照",
                title_text="测试比例对照", metric_col="比例", metric_label="比例", metric_unit="%",
                right_col="规模", right_label="规模", right_unit="亿元", source_note="测试数据", caliber_note="测试口径",
                customdata=[[30], [20], [10]], line_mode="lines+markers", min_range_years=5,
            )
            html = path.read_text(encoding="utf-8")
            traces = json.loads(re.search(r'Plotly\.newPlot\(\s*"[^"]+",\s*(\[.*?\]),\s*\{', html, re.S).group(1))
            layout = _extract_plotly_payload(html)
            self.assertNotIn("历史均值", layout["title"]["text"])
            self.assertIn("均值: 18.00%", layout["annotations"][1]["text"])
            self.assertEqual(traces[0]["x"], ["2021-12-31", "2023-12-31"])
            self.assertEqual(traces[1]["customdata"], [[10], [30]])
            self.assertEqual(traces[1]["mode"], "lines+markers")


if __name__ == "__main__":
    unittest.main()
