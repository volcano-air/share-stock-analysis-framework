import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from research.examples import stock_analysis


class TestStockAnalysisCLI(unittest.TestCase):
    def test_partial_failure_keeps_later_charts_and_stocks(self):
        successful = []

        def jobs(code):
            if code == "600519":
                def fail():
                    raise TimeoutError("fixture upstream timeout")

                yield "市净率", fail
            yield "回撤", lambda: successful.append(code) or Path(f"{code}.html")

        stdout, stderr = io.StringIO(), io.StringIO()
        with patch.object(stock_analysis, "_chart_jobs", side_effect=jobs):
            with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
                status = stock_analysis.main(["600519", "000001"])
        self.assertEqual(status, 1)
        self.assertEqual(successful, ["600519", "000001"])
        self.assertIn("成功 2 张，失败 1 张", stdout.getvalue())
        self.assertIn("600519 · 市净率：TimeoutError", stderr.getvalue())

    def test_demo_uses_standalone_output_without_touching_personal_dir(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            personal = root / "personal"
            demo = root / "output" / "stock-drawdown.html"
            env = {**os.environ, "SHARE_STOCK_ANALYSIS_HOME": str(personal)}
            entry = (
                "from pathlib import Path; from research.examples import stock_analysis as s; "
                "s.DEMO_OUTPUT = Path(__import__('sys').argv[1]); "
                "raise SystemExit(s.main(['--demo']))"
            )
            result = subprocess.run(
                [sys.executable, "-c", entry, str(demo)], cwd=stock_analysis.ROOT,
                env=env, capture_output=True, text=True, timeout=20,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertTrue(demo.is_file())
            html = demo.read_text(encoding="utf-8")
            label = "模拟数据"
            self.assertTrue(label in html or json.dumps(label)[1:-1] in html,
                            "The demo must label its data as simulated")
            self.assertTrue((demo.parent / "_assets" / "plotly.min.js").is_file())
            self.assertFalse(personal.exists())
