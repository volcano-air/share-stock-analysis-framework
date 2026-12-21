import unittest

import pandas as pd

from core.metrics import (
    calc_cagr,
    calc_drawdown,
    calc_index_earnings_points,
    calc_normal_quantiles,
    calc_percentile,
    calc_ttm_dividend_yield,
    calc_ttm_from_cumulative,
    calc_volatility,
    convert_currency_series,
    normalize_series,
)


class TestMetrics(unittest.TestCase):
    def test_ttm_available_date_waits_for_every_input_report(self) -> None:
        reports = pd.DataFrame({
            "REPORT_DATE": ["2024-03-31", "2024-12-31", "2025-03-31", "2025-06-30"],
            "NOTICE_DATE": ["2024-04-20", "2025-05-15", "2025-04-25", "2025-08-15"],
            "PARENT_NETPROFIT": [10, 100, 20, 30],
        })
        result = calc_ttm_from_cumulative(
            reports, value_cols=("PARENT_NETPROFIT",), scale=1, disclosure_col="NOTICE_DATE"
        )
        self.assertEqual(result.loc[2, "PARENT_NETPROFIT_TTM"], 110)
        self.assertEqual(result.loc[2, "TTM可用日"], pd.Timestamp("2025-05-15"))
        self.assertTrue(pd.isna(result.loc[3, "TTM可用日"]))

    def test_ttm_does_not_use_invalid_report_or_early_disclosure(self) -> None:
        reports = pd.DataFrame({
            "REPORT_DATE": ["2024-03-31", "2024-12-31", "2025-03-31", "bad date"],
            "NOTICE_DATE": ["2024-04-20", "2024-12-25", "2025-04-25", "2025-05-01"],
            "PARENT_NETPROFIT": [10, 100, 20, 999],
        })
        result = calc_ttm_from_cumulative(
            reports, value_cols=("PARENT_NETPROFIT",), scale=1, disclosure_col="NOTICE_DATE"
        )
        self.assertEqual(result.index.tolist(), [0, 1, 2])
        self.assertEqual(result.loc[2, "PARENT_NETPROFIT_TTM"], 110)
        self.assertTrue(result["TTM可用日"].iloc[1:].isna().all())

    def test_calc_index_earnings_points_preserves_losses_and_missing_values(self) -> None:
        prices = pd.Series([100, 200, 300, 400, 500, 0, float("inf")])
        pe = pd.Series([10, -20, 0, None, float("inf"), 10, 10])
        earnings = calc_index_earnings_points(prices, pe)
        self.assertEqual(earnings.iloc[:2].tolist(), [10.0, -10.0])
        self.assertTrue(earnings.iloc[2:].isna().all())

    def test_calc_ttm_from_cumulative(self) -> None:
        df = pd.DataFrame(
            {
                "REPORT_DATE": [
                    "2024-03-31",
                    "2024-06-30",
                    "2024-09-30",
                    "2024-12-31",
                    "2025-03-31",
                    "2025-06-30",
                ],
                "TOTAL_OPERATE_INCOME": [10e8, 22e8, 35e8, 50e8, 12e8, 25e8],
            }
        )
        res = calc_ttm_from_cumulative(df, value_cols=("TOTAL_OPERATE_INCOME",), scale=1e8)
        ttm = res["TOTAL_OPERATE_INCOME_TTM"].tolist()
        self.assertTrue(pd.isna(ttm[0]))
        self.assertTrue(pd.isna(ttm[2]))
        self.assertAlmostEqual(ttm[3], 50.0)
        # 2025Q1 TTM = 12 + 50 - 10 = 52
        self.assertAlmostEqual(ttm[4], 52.0)
        # 2025H1 TTM = 25 + 50 - 22 = 53
        self.assertAlmostEqual(ttm[5], 53.0)

    def test_calc_cagr(self) -> None:
        s = pd.Series([100.0, 121.0])
        dates = pd.Series(pd.to_datetime(["2020-01-01", "2022-01-01"]))
        cagr = calc_cagr(s, dates=dates)
        self.assertAlmostEqual(cagr, 0.10, places=3)

    def test_calc_drawdown(self) -> None:
        s = pd.Series([100.0, 120.0, 90.0, 130.0])
        dd = calc_drawdown(s)
        self.assertAlmostEqual(dd.min(), -0.25)
        self.assertAlmostEqual(dd.iloc[-1], 0.0)

    def test_calc_volatility(self) -> None:
        s = pd.Series([100.0, 101.0, 99.0, 102.0, 100.0])
        vol = calc_volatility(s, periods_per_year=252)
        self.assertGreater(vol, 0.0)

    def test_calc_percentile(self) -> None:
        s = pd.Series([10.0, 20.0, 30.0, 40.0])
        nq = calc_normal_quantiles(s)
        self.assertAlmostEqual(nq["mean"], 25.0)
        self.assertAlmostEqual(calc_percentile(s, value=25.0), 0.5)
        self.assertAlmostEqual(calc_percentile(s, value=nq["q80"]), 0.8)
        self.assertAlmostEqual(calc_percentile(s, value=nq["q20"]), 0.2)
        self.assertGreater(calc_percentile(s), 0.8)

    def test_normalize_series(self) -> None:
        s = pd.Series([50.0, 75.0, 100.0])
        norm = normalize_series(s, base=100.0)
        self.assertEqual(norm.tolist(), [100.0, 150.0, 200.0])

    def test_calc_ttm_dividend_yield(self) -> None:
        val_df = pd.DataFrame(
            {
                "数据日期": pd.to_datetime(["2025-06-20", "2025-06-26", "2026-06-26"]),
                "当日收盘价": [100.0, 100.0, 100.0],
                "总市值": [1000.0, 1000.0, 1000.0],
            }
        )
        div_df = pd.DataFrame(
            {
                "除权除息日": pd.to_datetime(["2025-06-26", "2026-06-26"]),
                "每股分红_元": [2.0, 3.0],
                "总股本": [10.0, 10.0],
                "方案进度": ["实施分配", "实施分配"],
            }
        )
        y = calc_ttm_dividend_yield(val_df, div_df)
        self.assertAlmostEqual(y.iloc[0], 0.0)
        self.assertAlmostEqual(y.iloc[1], 2.0)
        # 2026-06-26 excludes 2025-06-26 (> 1 year ago) and includes 2026-06-26 -> 3.0%
        self.assertAlmostEqual(y.iloc[2], 3.0)

    def test_calc_ttm_dividend_yield_avoids_ex_date_shift_cliffs_and_spikes(self) -> None:
        val_df = pd.DataFrame(
            {
                "数据日期": pd.to_datetime(["2024-06-20", "2025-06-23", "2025-12-19"]),
                "当日收盘价": [100.0, 100.0, 100.0],
                "总市值": [1000.0, 1000.0, 1000.0],
            }
        )
        div_df = pd.DataFrame(
            {
                "报告期": pd.to_datetime(["2023-12-31", "2024-09-30", "2024-12-31", "2025-09-30"]),
                "除权除息日": pd.to_datetime(["2024-06-19", "2024-12-20", "2025-06-26", "2025-12-19"]),
                "每股分红_元": [3.0, 2.0, 2.5, 2.4],
                "总股本": [10.0, 10.0, 10.0, 10.0],
                "方案进度": ["实施分配", "实施分配", "实施分配", "实施分配"],
            }
        )
        y = calc_ttm_dividend_yield(val_df, div_df)
        # 2025-06-23 (before 2024-12-31 final goes ex on 2025-06-26): latest report is 2024-09-30 -> 2023-12-31 + 2024-09-30 = 5.0% (no 0% cliff)
        self.assertAlmostEqual(y.iloc[1], 5.0)
        # 2025-12-19: latest report is 2025-09-30 -> 2024-12-31 + 2025-09-30 = 4.9% (no 3-dividend spike)
        self.assertAlmostEqual(y.iloc[2], 4.9)

    def test_dividend_yield_uses_implemented_deduplicated_payouts_and_historical_shares(self) -> None:
        valuation = pd.DataFrame({
            "数据日期": ["2023-06-30", "2024-06-27", "2024-06-28", "2024-07-01"],
            "总市值": [1000, 1000, 1000, 1000],
            "总股本": [10, 10, 20, 30],
            "当日收盘价": [100, 100, 50, 1000 / 30],
        })
        dividends = pd.DataFrame({
            "报告期": ["2022-12-31", "2023-12-31", "2023-12-31", "2024-03-31"],
            "除权除息日": ["2023-06-30", "2024-06-28", "2024-06-28", "2024-07-01"],
            "每股分红_元": [2, 3, 3, 99],
            "总股本": [10, None, 15, None],
            "方案进度": ["实施分配", "实施分配", "实施分配", "未实施"],
        })
        self.assertEqual(calc_ttm_dividend_yield(valuation, dividends).tolist(), [2.0, 2.0, 4.5, 4.5])
        dividends.loc[2, "总股本"] = None
        self.assertEqual(calc_ttm_dividend_yield(valuation, dividends).tolist(), [2.0, 2.0, 6.0, 6.0])
        unknown = calc_ttm_dividend_yield(valuation.drop(columns="总股本"), dividends)
        self.assertEqual(unknown.iloc[:2].tolist(), [2.0, 2.0])
        self.assertTrue(unknown.iloc[2:].isna().all())
        pending = calc_ttm_dividend_yield(valuation, dividends.iloc[[-1]])
        self.assertEqual(pending.tolist(), [0.0, 0.0, 0.0, 0.0])

    def test_dividend_yield_report_period_and_calendar_expiry_differ(self) -> None:
        valuation = pd.DataFrame({
            "数据日期": ["2025-06-19", "2025-06-20", "2025-09-20", "2025-09-21", "2025-10-01"],
            "总市值": [1000, 1000, 1000, 1000, 0],
        })
        dividends = pd.DataFrame({
            "报告期": ["2023-12-31"],
            "除权除息日": ["2024-06-20"],
            "每股分红_元": [2],
            "总股本": [10],
        })
        report = calc_ttm_dividend_yield(valuation, dividends)
        calendar = calc_ttm_dividend_yield(valuation, dividends, mode="ex_date")
        self.assertEqual(report.iloc[:-1].tolist(), [2.0, 2.0, 2.0, 0.0])
        self.assertEqual(calendar.iloc[:-1].tolist(), [2.0, 0.0, 0.0, 0.0])
        self.assertTrue(pd.isna(report.iloc[-1]))
        self.assertTrue(pd.isna(calendar.iloc[-1]))

    def test_convert_currency_series_matches_prior_fx_within_seven_days(self) -> None:
        asset = pd.DataFrame({
            "Date": ["2025-01-01", "2025-01-04", "2025-01-12", "2025-01-20"],
            "Close": [100.0, 200.0, 300.0, 400.0],
        })
        asset.attrs["cache_updated_at"] = "2026-12-02 10:00"
        fx = pd.DataFrame({
            "Date": ["2025-01-01", "2025-01-08", "2025-01-19"],
            "Close": [7.0, 0.0, 7.2],
        })
        fx.attrs["cache_updated_at"] = "2026-12-02 10:05"
        converted = convert_currency_series(asset, fx)
        # 2025-01-04 matches 2025-01-01 (3d); 2025-01-12 drops because 2025-01-08 was invalid (0.0) & 2025-01-01 is >7d; 2025-01-20 matches 2025-01-19 (1d).
        self.assertEqual(converted["Date"].dt.strftime("%Y-%m-%d").tolist(), ["2025-01-01", "2025-01-04", "2025-01-20"])
        self.assertEqual(converted["Close"].tolist(), [700.0, 1400.0, 2880.0])
        self.assertEqual(converted.attrs["cache_updated_at"], "2026-12-02 10:00")
        self.assertEqual(converted.attrs["fx_cache_updated_at"], "2026-12-02 10:05")


if __name__ == "__main__":
    unittest.main()
