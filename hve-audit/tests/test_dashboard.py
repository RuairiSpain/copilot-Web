from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from hve_audit.dashboard import render_dashboard, write_dashboard


class DashboardTests(unittest.TestCase):
    def test_html_escapes_report_content_and_writes_static_output(self) -> None:
        reports = {
            "executive": {
                "tenant": "<script>alert(1)</script>",
                "disclaimer": "Aggregate only",
                "data": {
                    "repositories_governed": 0,
                    "evidence_coverage": 0.0,
                    "latest_validation_coverage": 0.0,
                    "active_exceptions": 0,
                    "open_security_findings": 0,
                    "archival_failures": 0,
                },
            },
            "audit": {"data": {"untrusted": "<img src=x onerror=alert(1)>"}},
        }
        rendered = render_dashboard(reports)
        self.assertNotIn("<script>", rendered)
        self.assertNotIn("<img src=x", rendered)
        self.assertIn("&lt;script&gt;", rendered)
        self.assertIn("&lt;img", rendered)

        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "dashboard.html"
            write_dashboard(output, reports)
            self.assertEqual(output.read_text(encoding="utf-8"), rendered)
            output.unlink()
            output.symlink_to(Path(directory) / "target.html")
            with self.assertRaisesRegex(ValueError, "symbolic link"):
                write_dashboard(output, reports)


if __name__ == "__main__":
    unittest.main()
