import json
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlparse

import pandas as pd

from core.fetch import (
    _is_cache_fresh,
    _parse_jpx_margin_sheet,
    _parse_jpx_market_cap_sheet,
    _resolve_research_dir,
    _resolve_stock_cache_name,
    get_buffett_indicator_history,
    get_cni_history,
    get_csindex_history,
    get_etf_nav_history,
    get_global_history,
    get_index_valuation_jq,
    get_index_valuation_lg,
    get_margin_account_history,
    get_profit_report,
    get_sp500_shiller_history,
    get_sse_new_account_history,
    get_tx_index_history,
    get_us_margin_debt_history,
    get_wb_market_history,
    load_or_fetch_csv,
    normalize_symbol,
)


class TestFetchUtils(unittest.TestCase):
    def test_sse_new_accounts_use_monthly_a_share_values_and_ignore_future_months(self) -> None:
        def report(url, *, referer):
            self.assertTrue(referer.endswith("/monthly/investor/"))
            month = parse_qs(urlparse(url).query, keep_blank_values=True)["MDATE"][0]
            year = 2021 if month else 2022
            end_month = 12 if month else 2
            rows = [
                {"TERM": f"{year}.{n:02}", "MDATE": f"{year}{end_month:02}", "A_ACCT": n if n <= end_month else 0, "TOTAL": 999}
                for n in range(12, 0, -1)
            ]
            rows.append({"TERM": f"{year}年合计", "MDATE": f"{year}{end_month:02}", "A_ACCT": 500})
            return json.dumps({"result": rows}).encode()

        with (
            tempfile.TemporaryDirectory() as tmpdir,
            patch("core.fetch.DATA_DIR", Path(tmpdir)),
            patch("core.fetch.CHARTS_DIR", Path(tmpdir) / "charts"),
            patch("core.fetch._http_get_bytes", side_effect=report) as http,
        ):
            first = get_sse_new_account_history()
            cached = get_sse_new_account_history(max_age_days=None)
            self.assertEqual(http.call_count, 2)
            self.assertEqual(list(first["数据日期"]), list(pd.date_range("2021-01-31", periods=14, freq=pd.offsets.MonthEnd())))
            self.assertEqual(list(first["A股新开户_万户"]), [*range(1, 13), 1, 2])
            pd.testing.assert_frame_equal(first, cached)

            http.side_effect = None
            http.return_value = b'{"result":[]}'
            with self.assertRaises(ValueError):
                get_sse_new_account_history(refresh=True)
            pd.testing.assert_frame_equal(first, get_sse_new_account_history(max_age_days=None))

    def test_research_dir_can_live_outside_framework(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir, patch.dict("os.environ", {"SHARE_STOCK_ANALYSIS_HOME": ""}):
            root = Path(tmpdir)
            project = root / "framework"
            sibling = root / "stock-private"
            self.assertEqual(_resolve_research_dir(project), sibling)
            self.assertFalse(sibling.exists())
            sibling.mkdir()
            (project / "data").mkdir(parents=True)
            self.assertEqual(_resolve_research_dir(project), project)
            legacy = root / "股票研究资料"
            legacy.mkdir()
            (legacy / "config.local.json").write_text('{"stocks": []}', encoding="utf-8")
            self.assertEqual(_resolve_research_dir(project), legacy)
            old_spelling = root / "stock-privite"
            (old_spelling / "data").mkdir(parents=True)
            self.assertEqual(_resolve_research_dir(project), old_spelling)
            (sibling / "charts").mkdir()
            self.assertEqual(_resolve_research_dir(project), sibling)
            with patch.dict("os.environ", {"SHARE_STOCK_ANALYSIS_HOME": str(root / "another-folder")}):
                self.assertEqual(_resolve_research_dir(project), (root / "another-folder").resolve())

    def test_mainland_close_cutoff_is_specific_to_mainland_daily_cache(self) -> None:
        mtime = datetime(2026, 12, 1, 14)
        now = datetime(2026, 12, 1, 16)
        self.assertFalse(_is_cache_fresh(mtime, 1, now, mainland_daily=True))
        self.assertTrue(_is_cache_fresh(mtime, 1, now))

    def test_failed_csv_replacement_keeps_previous_cache(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            base = Path(tmpdir)
            cache = base / "previous.csv"
            cache.write_text("Close\n100\n", encoding="utf-8")

            def interrupted_write(frame, path, **kwargs):
                path.write_text("Close\n", encoding="utf-8")
                raise OSError("simulated interruption")

            with (
                patch("core.fetch.DATA_DIR", base),
                patch("core.fetch.ensure_dirs"),
                patch.object(pd.DataFrame, "to_csv", autospec=True, side_effect=interrupted_write),
                self.assertRaises(OSError),
            ):
                load_or_fetch_csv(cache.name, lambda: pd.DataFrame({"Close": [200]}), refresh=True)
            self.assertEqual(pd.read_csv(cache)["Close"].tolist(), [100])
            self.assertEqual(list(base.iterdir()), [cache])

    def test_normalize_symbol(self) -> None:
        self.assertEqual(normalize_symbol("002123")["em_prefix"], "SZ002123")
        self.assertEqual(normalize_symbol("600123.SH")["em_prefix"], "SH600123")
        self.assertEqual(normalize_symbol("sh601234")["em_suffix"], "601234.SH")
        self.assertEqual(normalize_symbol("830799")["market"], "BJ")
        self.assertEqual(normalize_symbol("920001")["market"], "BJ")

    def test_normalize_symbol_invalid(self) -> None:
        for symbol in ("123456", "600XYZ", "6001230", ""):
            with self.subTest(symbol=symbol), self.assertRaises(ValueError):
                normalize_symbol(symbol)

    def test_load_or_fetch_rejects_empty_dataframe(self) -> None:
        with patch("core.fetch.DATA_DIR") as mock_dir:
            fake_path = mock_dir.__truediv__.return_value
            fake_path.exists.return_value = False
            with self.assertRaises(ValueError):
                load_or_fetch_csv("empty_test.csv", lambda: pd.DataFrame(), refresh=True)

    def test_cache_refresh_rejects_missing_columns_and_rebuilds_invalid_cache(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            base = Path(tmpdir)
            cache = base / "prices.csv"
            original = "Close\n100\n"
            cache.write_text(original, encoding="utf-8")
            with patch("core.fetch.DATA_DIR", base), patch("core.fetch.ensure_dirs"):
                with self.assertRaisesRegex(ValueError, "缺少必要列.*Close"):
                    load_or_fetch_csv(cache.name, lambda: pd.DataFrame({"Error": [1]}), refresh=True, required_columns=("Close",))
                self.assertEqual(cache.read_text(encoding="utf-8"), original)
                cache.write_text("Error\n1\n", encoding="utf-8")
                prices = load_or_fetch_csv(cache.name, lambda: pd.DataFrame({"Close": [200]}), required_columns=("Close",))
                self.assertEqual(prices["Close"].tolist(), [200])
                self.assertEqual(pd.read_csv(cache)["Close"].tolist(), [200])

    def test_get_global_history_separates_cache_by_end_date(self) -> None:
        sample = pd.DataFrame(
            {"Date": ["2020-01-02", "2020-01-03"], "Close": [100.0, 101.0]}
        )
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_path = Path(tmpdir)
            with (
                patch("core.fetch.DATA_DIR", tmp_path),
                patch("core.fetch.CHARTS_DIR", tmp_path),
                patch("yfinance.download", return_value=sample) as mock_dl,
            ):
                df1 = get_global_history("^DEMO", start="2020-01-01", end="2020-01-10")
                df2 = get_global_history("^DEMO", start="2020-01-01", end=None, label="测试价格指数")
                df3 = get_global_history("^DEMO", start="2020-01-01", end=None)
                self.assertEqual(mock_dl.call_count, 2)
                self.assertTrue((tmp_path / "index" / "DEMO_2020-01-01_2020-01-10.csv").exists())
                self.assertTrue((tmp_path / "index" / "测试价格指数(DEMO)_2020-01-01.csv").exists())
                self.assertIn("cache_updated_at", df1.attrs)
                self.assertIn("cache_updated_at", df2.attrs)
                self.assertEqual(len(df3), len(df2))

    def test_resolve_stock_cache_name_uses_chinese_folder(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_path = Path(tmpdir)
            with (
                patch("core.fetch.DATA_DIR", tmp_path),
                patch("core.fetch.get_stock_name", return_value="测试公司"),
            ):
                rel = _resolve_stock_cache_name("002123", "估值市值")
                self.assertEqual(rel, "stock/测试公司(002123)/测试公司(002123)-估值市值.csv")

    def test_profit_report_accepts_bank_operating_revenue(self) -> None:
        report = pd.DataFrame({
            "REPORT_DATE": ["2026-09-30"],
            "REPORT_DATE_NAME": ["2026三季报"],
            "NOTICE_DATE": ["2026-10-31"],
            "OPERATE_INCOME": [240000e6],
            "PARENT_NETPROFIT": [100000e6],
        })
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            with (
                patch("core.fetch.DATA_DIR", root),
                patch("core.fetch.ensure_dirs"),
                patch("core.fetch.get_stock_name", return_value="测试银行"),
                patch("core.fetch.ak.stock_profit_sheet_by_report_em", return_value=report) as request,
            ):
                first = get_profit_report("600234")
                cached = get_profit_report("600234")
                request.assert_called_once_with(symbol="SH600234")
                self.assertEqual(first["TOTAL_OPERATE_INCOME"].tolist(), [240000e6])
                self.assertEqual(cached["TOTAL_OPERATE_INCOME"].tolist(), [240000e6])
                self.assertEqual(cached["有效披露日"].tolist(), [pd.Timestamp("2026-10-31")])

    def test_csindex_cni_and_etf_nav_history(self) -> None:
        cs_sample = pd.DataFrame({"日期": ["2025-01-02", "2025-01-03"], "收盘": [1000.0, 1020.0]})
        cni_sample = pd.DataFrame({"日期": ["2025-01-02", "2025-01-03"], "收盘价": [2000.0, 2050.0]})
        nav_sample = pd.DataFrame({"净值日期": ["2025-01-02", "2025-01-03"], "单位净值": [1.0, 1.0], "日增长率": [0.0, 5.0]})
        div_sample = pd.DataFrame({
            "年份": ["2025年"],
            "权益登记日": ["2025-01-02"],
            "除息日": ["2025-01-03"],
            "每10份分红": ["每10份派现金0.5000元"],
            "分红发放日": ["2025-01-06"],
        })
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_path = Path(tmpdir)
            with (
                patch("core.fetch.DATA_DIR", tmp_path),
                patch("core.fetch.CHARTS_DIR", tmp_path),
                patch("core.fetch.ak.index_hist_csindex", return_value=cs_sample),
                patch("core.fetch.ak.index_hist_cni", return_value=cni_sample),
                patch("core.fetch.ak.fund_open_fund_info_em", side_effect=[nav_sample, div_sample]),
            ):
                cs_df = get_csindex_history("TR001", start="2025-01-01", label="测试全收益指数")
                cni_df = get_cni_history("399123", start="2025-01-01", label="测试指数")
                etf_df = get_etf_nav_history("510123", label="测试ETF")
                etf_cached = get_etf_nav_history("510123", label="测试ETF")
                self.assertEqual(cs_df["Close"].tolist(), [1000.0, 1020.0])
                self.assertEqual(cni_df["Close"].tolist(), [2000.0, 2050.0])
                self.assertAlmostEqual(etf_df["复权净值"].iloc[-1], 1.05)
                self.assertAlmostEqual(etf_cached["复权净值"].iloc[-1], 1.05)
                self.assertEqual(etf_df["现金分派率(%)"].tolist(), [0.0, 5.0])
                self.assertIn("dividend_cache_updated_at", etf_df.attrs)

    def test_jq_valuation_keeps_provider_dates_prices_and_percent_units(self) -> None:
        sample = pd.DataFrame({
            "date": ["2025-02-01", "2025-01-01", "2025-03-01"],
            "value": ["0.51", "0", None],
            "close": ["2000", "1900", "2100"],
        })
        sample.attrs["cache_updated_at"] = "2025-03-01 10:00"
        with patch("core.fetch.load_or_fetch_csv", return_value=sample):
            df = get_index_valuation_jq("TEST.GI", "股息率(%)")
        self.assertEqual(df["当日收盘价"].tolist(), [1900, 2000, 2100])
        self.assertEqual(df["股息率(%)"].iloc[:2].tolist(), [0.0, 0.51])
        self.assertTrue(pd.isna(df["股息率(%)"].iloc[-1]))
        self.assertEqual(df.attrs["cache_updated_at"], "2025-03-01 10:00")
        exchange_prices = pd.DataFrame({
            "Date": pd.to_datetime(["2025-02-01", "2025-04-01"]), "Close": [1995.0, 2300.0]
        })
        with patch("core.fetch.load_or_fetch_csv", return_value=sample):
            actual = get_index_valuation_jq("TEST.GI", "股息率(%)", trading_prices=exchange_prices)
        self.assertEqual(actual["当日收盘价"].tolist(), [1995.0, 2300.0])
        self.assertEqual(actual["估值源点位"].iloc[0], 2000.0)
        self.assertTrue(pd.isna(actual["估值源点位"].iloc[1]))
        self.assertEqual(actual["股息率(%)"].iloc[0], 0.51)
        self.assertTrue(pd.isna(actual["股息率(%)"].iloc[1]))

    def test_jq_preserves_provider_values_for_caller_to_filter(self) -> None:
        raw = pd.DataFrame({
            "date": ["2025-01-01", "2025-01-02", "2025-01-03"],
            "value": [10.0, 7.0, 10.5],
            "close": [1000.0, 1002.0, 1010.0],
        })
        with patch("core.fetch.load_or_fetch_csv", return_value=raw):
            values = get_index_valuation_jq("TEST.GI", "市净率")
        self.assertEqual(values["市净率"].tolist(), raw["value"].tolist())
        self.assertEqual(values["当日收盘价"].tolist(), raw["close"].tolist())

    def test_etf_dividend_outage_preserves_the_dividend_cache(self) -> None:
        nav = pd.DataFrame({"净值日期": ["2025-01-02"], "单位净值": [1.0]})
        with tempfile.TemporaryDirectory() as tmpdir:
            base = Path(tmpdir)
            cache = base / "fund" / "510123_div.csv"
            cache.parent.mkdir()
            previous = "除息日,每10份分红\n2025-01-02,每10份派现金0.5000元\n"
            cache.write_text(previous, encoding="utf-8")
            with (
                patch("core.fetch.DATA_DIR", base),
                patch("core.fetch.load_or_fetch_csv", return_value=nav),
                patch("core.fetch.ak.fund_open_fund_info_em", side_effect=TimeoutError("simulated outage")),
                self.assertRaises(TimeoutError),
            ):
                get_etf_nav_history("510123", refresh=True)
            self.assertEqual(cache.read_text(encoding="utf-8"), previous)

    def test_index_valuation_lg_and_shiller(self) -> None:
        pe_sample = pd.DataFrame({
            "date": ["2025-01-31T00:00:00Z", "2025-02-28", "2025-02-28T00:00:00Z"],
            "close": [1000.0, 1150.0, 1200.0],
            "addTtmPe": [10.0, 12.0, -12.0],
            "ttmPe": [11.0, 13.0, 13.0],
            "middleTtmPe": [9.5, 11.5, 11.5],
            "totalMv": [1000000.0, 1150000.0, 1200000.0],
        })
        pb_sample = pd.DataFrame({
            "date": ["2025-01-31T00:00:00Z", "2025-02-28T00:00:00Z", "2025-03-31"],
            "close": [1000.0, 1200.0, 1400.0],
            "addPb": [1.1, 1.3, 1.4],
            "middlePb": [1.0, 1.2, 1.3],
        })
        shiller_sample = pd.DataFrame({
            "Date": ["2024-01-01", "2025-01-01", "2025-02-01"],
            "SP500": [5000.0, 6000.0, 6500.0],
            "Earnings": [200.0, -240.0, None],
            "Dividend": [75.0, 90.0, None],
            "PE10": [32.0, 36.0, 37.0],
        })
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_path = Path(tmpdir)
            with (
                patch("core.fetch.DATA_DIR", tmp_path),
                patch("core.fetch.CHARTS_DIR", tmp_path),
                patch("core.fetch.load_or_fetch_csv", side_effect=[pe_sample, pb_sample, shiller_sample]),
            ):
                lg_df = get_index_valuation_lg("399123.SZ", label="测试指数")
                sh_df = get_sp500_shiller_history(start="2024-01-01")
                self.assertEqual(lg_df["隐含TTM盈利_点"].iloc[:2].tolist(), [100.0, -100.0])
                self.assertNotIn("隐含TTM净利润_亿", lg_df)
                self.assertTrue(pd.isna(lg_df["隐含TTM盈利_点"].iloc[-1]))
                self.assertEqual(lg_df["市净率"].tolist(), [1.1, 1.3, 1.4])
                self.assertEqual(sh_df["PE(TTM)"].iloc[:2].tolist(), [25.0, -25.0])
                self.assertAlmostEqual(sh_df["股息率(%)"].iloc[1], 1.5)
                self.assertTrue(pd.isna(sh_df["PE(TTM)"].iloc[-1]))
                self.assertEqual(sh_df["当日收盘价"].iloc[-1], 6500.0)

    def test_legulegu_raises_clear_error_when_internal_helpers_change(self) -> None:
        import inspect
        from types import SimpleNamespace

        from core.fetch import get_index_valuation_lg

        with tempfile.TemporaryDirectory() as tmpdir:
            with (
                patch("core.fetch.DATA_DIR", Path(tmpdir)),
                patch.object(inspect, "getmodule", return_value=SimpleNamespace()),
                self.assertRaises(RuntimeError),
            ):
                get_index_valuation_lg("399123.SZ", refresh=True)

    def test_market_data_fetchers_normalize_units_and_keep_missing_values(self) -> None:
        buffett_raw = pd.DataFrame({
            "日期": ["2025-01-02", "2025-01-03"],
            "收盘价": [3800.0, 3900.0],
            "总市值": [900000.0, 920000.0],
            "GDP": [1300000.0, 1300000.0],
        })
        daily_raw = pd.DataFrame({
            "date": ["2025-01-02", "2025-01-03"],
            "close": [3300.0, 3350.0],
            "amount": [5.0e11, 6.0e11],
        })
        margin_raw = pd.DataFrame({
            "日期": ["2025-01-02", "2025-01-03"],
            "融资余额": [18000.0, 18200.0],
            "融券余额": [None, 110.0],
            "融资买入额": [1200.0, 1400.0],
            "平均维持担保比例": [250.0, 255.0],
        })
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_path = Path(tmpdir)
            with (
                patch("core.fetch.DATA_DIR", tmp_path),
                patch("core.fetch.CHARTS_DIR", tmp_path),
                patch("core.fetch.ak.stock_buffett_index_lg", return_value=buffett_raw),
                patch("core.fetch.ak.index_zh_daily_tx", return_value=daily_raw),
                patch("core.fetch.ak.stock_margin_account_info", return_value=margin_raw),
            ):
                b_df = get_buffett_indicator_history()
                turn_df = get_tx_index_history("test_index")
                m_df = get_margin_account_history()

                self.assertAlmostEqual(b_df["总市值_万亿"].iloc[-1], 92.0)
                self.assertAlmostEqual(b_df["巴菲特指标(%)"].iloc[0], 900000.0 / 1300000.0 * 100.0)
                self.assertAlmostEqual(turn_df["成交额_万亿"].iloc[-1], 0.6)
                self.assertAlmostEqual(turn_df["成交额_亿"].iloc[-1], 6000.0)
                self.assertTrue(pd.isna(m_df["两融余额_万亿"].iloc[0]))
                self.assertAlmostEqual(m_df["两融余额_万亿"].iloc[-1], 1.831)

    def test_world_bank_finra_and_jpx_fetchers_and_parsers(self) -> None:
        wb_series_map = {
            "CM.MKT.LCAP.GD.ZS": pd.Series({2024: 210.0, 2025: 224.0}),
            "CM.MKT.LCAP.CD": pd.Series({2024: 60.0e12, 2025: 68.0e12}),
            "NY.GDP.MKTP.CD": pd.Series({2024: 29.0e12, 2025: 30.0e12}),
            "CM.MKT.TRAD.CD": pd.Series({2024: 48.0e12, 2025: 55.0e12}),
            "CM.MKT.TRNR": pd.Series({2024: 68.5}),
        }
        finra_raw = pd.DataFrame({
            "Year-Month": ["2026-10", "2026-09"],
            "Debit Balances in Customers' Securities Margin Accounts": [1400000.0, 1300000.0],
            "Free Credit Balances in Customers' Cash Accounts": [200000.0, 210000.0],
            "Free Credit Balances in Customers' Securities Margin Accounts": [210000.0, 205000.0],
        })
        jpx_cap_sheet = pd.DataFrame([
            [None, None, None],
            ["月末", "Prime", "合計 Total"],
            ["2026-10-30", 1200000000, 1345000000],
        ])
        jpx_margin_sheet = pd.DataFrame([
            ["月日", None, None, "合計 Total", None, None, None],
            ["2026-11-27", 1, 2, 100, 900000, 200, 6500000],
        ])
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_path = Path(tmpdir)
            with (
                patch("core.fetch.DATA_DIR", tmp_path),
                patch("core.fetch.CHARTS_DIR", tmp_path),
                patch("core.fetch._fetch_wb_series", side_effect=lambda _iso, ind: wb_series_map[ind]),
                patch("core.fetch._http_get_bytes", return_value=b"mock"),
                patch("core.fetch.pd.read_excel", return_value=finra_raw),
            ):
                wb_df = get_wb_market_history("CAN")
                us_m = get_us_margin_debt_history()
                self.assertAlmostEqual(wb_df["巴菲特指标(%)"].iloc[-1], 224.0)
                self.assertAlmostEqual(wb_df["总市值_万亿美元"].iloc[-1], 68.0)
                self.assertEqual(us_m["数据日期"].iloc[-1].strftime("%Y-%m-%d"), "2026-10-31")
                self.assertAlmostEqual(us_m["融资余额_十亿美元"].iloc[-1], 1400.0)
                self.assertAlmostEqual(us_m["融资与现金贷方比(%)"].iloc[-1], 700.0)

        cap_parsed = _parse_jpx_market_cap_sheet(jpx_cap_sheet)
        mar_parsed = _parse_jpx_margin_sheet(jpx_margin_sheet)
        self.assertEqual(float(cap_parsed["总市值_百万日元"].iloc[0]), 1345000000.0)
        self.assertEqual(float(mar_parsed["融券卖残_百万日元"].iloc[0]), 900000.0)
        self.assertEqual(float(mar_parsed["融资买残_百万日元"].iloc[0]), 6500000.0)


if __name__ == "__main__":
    unittest.main()
