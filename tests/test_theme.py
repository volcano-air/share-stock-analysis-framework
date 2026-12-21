import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

import plotly.graph_objects as go

from core.theme import (
    AUTO_Y_RESCALE_JS,
    build_chart_path,
    build_charts_index,
    build_plotly_config,
    build_range_buttons,
    hex_to_rgba,
    save_plotly_chart,
)


class TestTheme(unittest.TestCase):
    def test_build_chart_path_with_code(self) -> None:
        base = Path("charts")
        out = build_chart_path(
            subject="测试公司",
            analysis_name="总市值与TTM总营收",
            code="002123",
            chart_date=date(2026, 12, 1),
            base_dir=base,
        )
        expected = base / "测试公司(002123)" / "2026-12-01-测试公司(002123)-总市值与TTM总营收.html"
        self.assertEqual(out, expected)
        cfg = build_plotly_config(out.stem)
        self.assertEqual(cfg["toImageButtonOptions"]["filename"], "2026-12-01-测试公司(002123)-总市值与TTM总营收")

    def test_build_chart_path_without_code_and_sanitizes(self) -> None:
        base = Path("charts")
        out = build_chart_path(
            subject="测试指数 全收益 / 价格指数",
            analysis_name="净值:对比",
            code="^DEMO_TR",
            chart_date="2026-12-01",
            base_dir=base,
        )
        expected = (
            base
            / "测试指数全收益-价格指数(DEMO_TR)"
            / "2026-12-01-测试指数全收益-价格指数(DEMO_TR)-净值-对比.html"
        )
        self.assertEqual(out, expected)

    def test_build_chart_path_topic_only(self) -> None:
        base = Path("charts")
        out = build_chart_path(
            subject="测试指数全收益vs价格指数",
            analysis_name="长期净值对比",
            chart_date="2026-12-01",
            base_dir=base,
        )
        expected = (
            base
            / "测试指数全收益vs价格指数"
            / "2026-12-01-测试指数全收益vs价格指数-长期净值对比.html"
        )
        self.assertEqual(out, expected)

    def test_build_range_buttons_adapts_to_span(self) -> None:
        short_labels = [b["label"] for b in build_range_buttons(8.9)]
        self.assertEqual(short_labels, ["半年", "1年", "2年", "3年", "5年", "全部"])

        long_labels = [b["label"] for b in build_range_buttons(38.9)]
        self.assertEqual(long_labels, ["半年", "1年", "2年", "3年", "5年", "10年", "20年", "全部"])

        tiny_labels = [b["label"] for b in build_range_buttons(0.3)]
        self.assertEqual(tiny_labels, ["全部"])

        val_labels = [b["label"] for b in build_range_buttons(8.9, min_years=1.0)]
        self.assertEqual(val_labels, ["1年", "2年", "3年", "5年", "全部"])

        anchored = build_range_buttons(
            8.9,
            min_years=1.0,
            date_bounds=("2018-01-02", "2026-11-30"),
        )
        self.assertEqual(anchored[0]["args"][0]["xaxis.range"], ["2025-11-30", "2026-11-30"])
        self.assertEqual(anchored[1]["args"][0]["xaxis.range"], ["2024-11-30", "2026-11-30"])
        self.assertEqual(anchored[-1]["args"][0]["xaxis.range"], ["2018-01-02", "2026-11-30"])

    def test_fixed_ten_year_range_with_short_and_long_histories(self) -> None:
        cases = [
            ("2026-10-30", "2026-11-30", 1 / 12, "2016-11-30"),
            ("2018-01-02", "2026-11-30", 8.9, "2016-11-30"),
            ("1988-01-04", "2026-11-27", 38.9, "2016-11-27"),
            ("2020-03-02", "2024-02-29", 4.0, "2014-02-28"),
        ]
        for start, end, span, ten_year_start in cases:
            with self.subTest(start=start, end=end):
                buttons = build_range_buttons(span, date_bounds=(start, end))
                ranges = {button["label"]: button["args"][0]["xaxis.range"] for button in buttons}
                self.assertEqual(ranges["10年"], [ten_year_start, end])
                self.assertEqual(ranges["全部"], [start, end])

    def test_save_plotly_chart_cleans_up_older_dated_version(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            base = Path(tmpdir)
            old_pe = build_chart_path("测试公司", "PE(TTM)估值分位", code="002123", chart_date="2026-06-01", base_dir=base)
            old_rev = build_chart_path("测试公司", "总市值与TTM总营收", code="002123", chart_date="2026-06-01", base_dir=base)
            new_pe = build_chart_path("测试公司", "PE(TTM)估值分位", code="002123", chart_date="2026-12-01", base_dir=base)
            self.assertEqual(old_pe.parent, new_pe.parent)

            fig = go.Figure()
            save_plotly_chart(fig, old_pe)
            save_plotly_chart(fig, old_rev)
            self.assertTrue(old_pe.exists())
            self.assertTrue(old_rev.exists())

            # Saving a newer PE chart removes old PE but keeps old revenue until revenue is also refreshed
            save_plotly_chart(fig, new_pe)
            self.assertFalse(old_pe.exists())
            self.assertTrue(old_rev.exists())
            self.assertTrue(new_pe.exists())

            # Refreshing revenue removes its earlier chart from the same directory.
            new_rev = build_chart_path("测试公司", "总市值与TTM总营收", code="002123", chart_date="2026-12-01", base_dir=base)
            save_plotly_chart(fig, new_rev)
            self.assertFalse(old_rev.exists())
            self.assertEqual(set(old_rev.parent.glob("*.html")), {new_pe, new_rev})
            self.assertTrue((base / "_assets" / "plotly.min.js").exists())
            self.assertTrue(new_rev.exists())

    def test_save_plotly_chart_opens_the_saved_interactive_html(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir, patch("core.theme.webbrowser.open") as open_browser:
            path = Path(tmpdir) / "chart.html"
            save_plotly_chart(go.Figure(), path, open_browser=True)
            html = path.read_text(encoding="utf-8")
            self.assertIn("syncChart", html)
            self.assertIn("initialLog", html)
            self.assertIn('name="viewport" content="width=device-width, initial-scale=1"', html)
            self.assertIn("presentationUpdates", html)
            open_browser.assert_called_once_with(path.as_uri())

    def test_failed_chart_publish_keeps_previous_html(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            path = Path(tmpdir) / "chart.html"
            save_plotly_chart(go.Figure(), path)
            previous = path.read_bytes()
            with patch.object(Path, "replace", side_effect=OSError("simulated publish failure")), self.assertRaises(OSError):
                save_plotly_chart(go.Figure(go.Scatter(y=[1, 2])), path)
            self.assertEqual(path.read_bytes(), previous)
            self.assertEqual(list(path.parent.glob("*.tmp")), [])

    def test_hex_to_rgba_and_loaded_js_asset(self) -> None:
        self.assertEqual(hex_to_rgba("#83A9D4", 0.22), "rgba(131, 169, 212, 0.22)")
        self.assertEqual(hex_to_rgba("#C45146", 0.16), "rgba(196, 81, 70, 0.16)")
        with self.assertRaises(ValueError):
            hex_to_rgba("#FFF", 0.5)
        self.assertIn("plotly_relayout", AUTO_Y_RESCALE_JS)

    def test_horizontal_legend_entries_get_default_spacing(self) -> None:
        fig = go.Figure(data=[
            go.Scatter(x=["2025-01-02"], y=[1.0], name="单日成交额 (亿元)"),
            go.Scatter(x=["2025-01-02"], y=[2.0], name="指数点位"),
        ])
        fig.add_shape(type="rect", x0=0, x1=1, y0=0, y1=1, name="20%~80%分位带", showlegend=True)
        with tempfile.TemporaryDirectory() as tmpdir:
            out = Path(tmpdir) / "legend.html"
            save_plotly_chart(fig, out)
            self.assertGreater(fig.data[0].legendwidth, fig.data[1].legendwidth)
            self.assertIsNotNone(fig.layout.shapes[0].legendwidth)

        vert_fig = go.Figure(data=[go.Scatter(x=[1], y=[1], name="A")])
        vert_fig.update_layout(legend=dict(orientation="v"))
        with tempfile.TemporaryDirectory() as tmpdir:
            save_plotly_chart(vert_fig, Path(tmpdir) / "v.html")
            self.assertIsNone(vert_fig.data[0].legendwidth)

    def test_build_charts_index_groups_subjects_and_auto_refreshes_under_charts_dir(self) -> None:
        import json as _json

        with tempfile.TemporaryDirectory() as tmpdir:
            base = Path(tmpdir) / "charts"
            base.mkdir(parents=True, exist_ok=True)
            (base / "index.html").write_text("legacy", encoding="utf-8")
            fig = go.Figure(data=[go.Scatter(x=["2026-12-01"], y=[10.0], name="PE")])
            with patch("core.theme.CHARTS_DIR", base):
                p1 = build_chart_path("示例公司", "PE(TTM)与股价对照", code="600123", chart_date="2026-12-02", base_dir=base)
                p2 = build_chart_path("示例指数", "PE(TTM)与全收益指数对照", code="TR001-PR001", chart_date="2026-12-02", base_dir=base)
                p3 = build_chart_path("A股市场温度计", "巴菲特指标与总市值对照", code="CN", chart_date="2026-12-02", base_dir=base)
                p4 = build_chart_path("中美日大盘跨市场对比(2013起)", "CNY统一口径净值对比", chart_date="2026-12-02", base_dir=base)
                p5 = build_chart_path("双指数对比", "全收益对比(2020起)", code="TR002-TR003", chart_date="2026-12-02", base_dir=base)
                p6 = build_chart_path("示例公司", "未复权股价回撤", code="600123", base_dir=base)
                p7 = build_chart_path("示例公司", "PCF与股价对照", code="600123", base_dir=base)
                for p in (p1, p2, p3, p4, p5, p6, p7):
                    save_plotly_chart(fig, p)

            index_file = base.parent / "股票研究图表导航.html"
            self.assertTrue(index_file.exists())
            self.assertFalse((base / "index.html").exists())
            html = index_file.read_text(encoding="utf-8")
            marker = "const CATALOG = "
            start = html.index(marker) + len(marker)
            end = html.index(";\n", start)
            catalog = _json.loads(html[start:end].replace("<\\/", "</"))
            categories = [item["category"] for item in catalog]
            self.assertEqual(categories, ["市场温度计", "指数研究", "跨市场对比", "A股指数对比", "个股研究"])
            hs300 = catalog[1]["charts"][0]
            self.assertEqual(hs300["group"], "估值分位")
            self.assertEqual(hs300["badge"], "全收益")
            self.assertTrue(hs300["path"].startswith("charts/"))
            stock_charts = {chart["label"]: chart for chart in catalog[-1]["charts"]}
            self.assertEqual(stock_charts["未复权股价回撤"]["badge"], "仅价格")
            self.assertEqual(stock_charts["PCF与股价对照"]["group"], "估值分位")

            explicit = build_charts_index(base)
            self.assertEqual(explicit, index_file)
            in_charts = build_charts_index(base, output_path=base / "index.html")
            self.assertTrue(in_charts.is_file())


if __name__ == "__main__":
    unittest.main()
