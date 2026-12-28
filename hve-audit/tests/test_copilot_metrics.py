from __future__ import annotations

import json
import unittest
from http.client import IncompleteRead
from unittest.mock import MagicMock, Mock, patch
from urllib.error import HTTPError
from urllib.request import HTTPRedirectHandler, build_opener

from hve_audit.copilot_metrics import (
    MetricsError,
    _download_report,
    _NoRedirect,
    fetch_organization_metrics,
)


class CopilotMetricsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.client = Mock()
        self.url = "https://reports.example.invalid/data?signature=temporary"
        self.client.request.return_value = (
            200,
            {
                "report_start_day": "2026-10-01",
                "report_end_day": "2026-10-28",
                "download_links": [self.url],
            },
        )
        self.document = {
            "report_start_day": "2026-10-01",
            "report_end_day": "2026-10-28",
            "copilot_feature_engagement": {"active_user_count": 8},
            "day_totals": [
                {
                    "day": "2026-10-01",
                    "daily_active_users": 3,
                    "code_generation_activity_count": 10,
                    "code_acceptance_activity_count": 4,
                },
                {"day": "2026-10-02", "daily_active_users": 7},
            ]
            + [{"day": f"2026-10-{day:02d}"} for day in range(3, 29)],
        }

    def test_aggregate_report_uses_distinct_28_day_count_and_daily_activity(self) -> None:
        response = Mock()
        response.read.return_value = json.dumps([self.document]).encode()
        opener = MagicMock()
        opener.open.return_value.__enter__ = Mock(return_value=response)
        opener.open.return_value.__exit__ = Mock(return_value=False)
        with patch("hve_audit.copilot_metrics.build_opener", return_value=opener):
            report = fetch_organization_metrics(
                self.client, organization="example", download_host="reports.example.invalid"
            )
        self.assertEqual(report["distinct_active_users_28d"], 8)
        self.assertEqual(report["daily"][0]["daily_active_users"], 3)
        self.assertEqual(report["daily"][0]["code_generation_activity_count"], 10)
        self.assertEqual(report["daily"][0]["code_acceptance_activity_count"], 4)
        self.assertIsNone(report["daily"][1]["code_generation_activity_count"])
        self.assertNotIn("signature", json.dumps(report))
        request = opener.open.call_args.args[0]
        self.assertIsNone(request.get_header("Authorization"))
        self.client.request.assert_called_once_with(
            "GET", "/orgs/example/copilot/metrics/reports/organization-28-day/latest"
        )

    def test_untrusted_or_invalid_download_locations_fail_before_network_use(self) -> None:
        urls = [
            "http://reports.example.invalid/data",
            "https://reports.example.invalid.evil.invalid/data",
            "https://user@reports.example.invalid/data",
            "https://reports.example.invalid:444/data",
            "https://reports.example.invalid/data#fragment",
        ]
        with patch("hve_audit.copilot_metrics.build_opener") as opener:
            for url in urls:
                with self.subTest(url=url), self.assertRaises(MetricsError):
                    _download_report(url, "reports.example.invalid")
            opener.assert_not_called()
        with self.assertRaises(MetricsError):
            fetch_organization_metrics(
                self.client, organization="example", download_host="127.0.0.1"
            )

    def test_redirect_error_does_not_expose_signed_url(self) -> None:
        opener = Mock()
        opener.open.side_effect = HTTPError(self.url, 302, "redirect", {}, None)
        with (
            patch("hve_audit.copilot_metrics.build_opener", return_value=opener),
            self.assertRaises(MetricsError) as caught,
        ):
            _download_report(self.url, "reports.example.invalid")
        self.assertNotIn("signature", str(caught.exception))
        self.assertIsNone(caught.exception.__cause__)

    def test_downloader_has_no_default_redirect_handler_and_hides_read_errors(self) -> None:
        opener = build_opener(_NoRedirect())
        redirects = [item for item in opener.handlers if isinstance(item, HTTPRedirectHandler)]
        self.assertEqual(len(redirects), 1)
        self.assertIsInstance(redirects[0], _NoRedirect)
        response = Mock()
        response.read.side_effect = IncompleteRead(b"private-data")
        fake_opener = MagicMock()
        fake_opener.open.return_value.__enter__.return_value = response
        with (
            patch("hve_audit.copilot_metrics.build_opener", return_value=fake_opener),
            self.assertRaises(MetricsError) as caught,
        ):
            _download_report(self.url, "reports.example.invalid")
        self.assertNotIn("private-data", str(caught.exception))
        self.assertIsNone(caught.exception.__cause__)

    def test_inconsistent_or_invalid_aggregates_fail(self) -> None:
        cases = [
            {"day_totals": [], "report_start_day": "2026-10-02", "report_end_day": "2026-10-28"},
            {**self.document, "day_totals": [{"day": "2026-10-01", "daily_active_users": True}]},
            {**self.document, "day_totals": [{"day": "2026-11-01"}]},
            {
                **self.document,
                "day_totals": [{"day": "2026-10-01"}, {"day": "2026-10-01"}],
            },
            {"user_login": "not-an-aggregate"},
            {**self.document, "day_totals": self.document["day_totals"][:2]},
        ]
        for document in cases:
            with (
                self.subTest(document=document),
                patch(
                    "hve_audit.copilot_metrics._download_report",
                    return_value=json.dumps(document).encode(),
                ),
                self.assertRaises(MetricsError),
            ):
                fetch_organization_metrics(
                    self.client, organization="example", download_host="reports.example.invalid"
                )

    def test_ndjson_is_accepted_and_missing_period_count_is_unknown(self) -> None:
        del self.document["copilot_feature_engagement"]
        ndjson = json.dumps(self.document).encode() + b"\n"
        with patch("hve_audit.copilot_metrics._download_report", return_value=ndjson):
            report = fetch_organization_metrics(
                self.client, organization="example", download_host="reports.example.invalid"
            )
        self.assertIsNone(report["distinct_active_users_28d"])

    def test_multiple_report_files_must_cover_the_full_window(self) -> None:
        self.client.request.return_value[1]["download_links"] = [self.url, self.url + "-second"]
        first = {**self.document, "day_totals": self.document["day_totals"][:14]}
        second = {
            **self.document,
            "copilot_feature_engagement": {},
            "day_totals": self.document["day_totals"][14:],
        }
        with patch(
            "hve_audit.copilot_metrics._download_report",
            side_effect=[json.dumps(first).encode(), json.dumps(second).encode()],
        ):
            report = fetch_organization_metrics(
                self.client, organization="example", download_host="reports.example.invalid"
            )
        self.assertEqual(len(report["daily"]), 28)
        self.assertEqual(report["distinct_active_users_28d"], 8)
        second["copilot_feature_engagement"] = {"active_user_count": 9}
        with (
            patch(
                "hve_audit.copilot_metrics._download_report",
                side_effect=[json.dumps(first).encode(), json.dumps(second).encode()],
            ),
            self.assertRaises(MetricsError),
        ):
            fetch_organization_metrics(
                self.client, organization="example", download_host="reports.example.invalid"
            )

