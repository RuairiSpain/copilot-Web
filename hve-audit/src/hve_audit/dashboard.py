"""Static, self-contained HTML rendering for aggregate governance reports."""

from __future__ import annotations

import html
import json
import os
import tempfile
from pathlib import Path
from typing import Any


def render_dashboard(reports: dict[str, dict[str, Any]]) -> str:
    executive = reports.get("executive", {}).get("data", {})

    def metric(value: object, *, percent: bool = False) -> str:
        if value is None:
            return "Unavailable"
        if percent and isinstance(value, (int, float)):
            return f"{value:.0%}"
        return str(value)

    cards = (
        ("Governed repositories", metric(executive.get("repositories_governed", 0))),
        ("Evidence coverage", metric(executive.get("evidence_coverage", 0), percent=True)),
        (
            "Validation coverage",
            metric(executive.get("latest_validation_coverage", 0), percent=True),
        ),
        ("Active exceptions", metric(executive.get("active_exceptions", 0))),
        ("Open security findings", metric(executive.get("open_security_findings", 0))),
        ("Archival failures", metric(executive.get("archival_failures", 0))),
    )
    card_html = "".join(
        f"<article><h2>{html.escape(label)}</h2><p>{html.escape(str(value))}</p></article>"
        for label, value in cards
    )
    report_html = "".join(
        "<details><summary>"
        + html.escape(name.title())
        + "</summary><pre>"
        + html.escape(json.dumps(report, sort_keys=True, indent=2))
        + "</pre></details>"
        for name, report in sorted(reports.items())
    )
    tenant = reports.get("executive", {}).get("tenant", "unknown")
    disclaimer = reports.get("executive", {}).get("disclaimer", "")
    return (
        '<!doctype html>\n<html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        "<title>HVE Audit Governance Dashboard</title>"
        "<style>body{font:16px system-ui;max-width:1100px;margin:2rem auto;padding:0 1rem}"
        ".cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(180px,1fr));gap:1rem}"
        "article,details{border:1px solid #bbb;border-radius:.4rem;padding:1rem}"
        "article p{font-size:1.6rem;font-weight:700}pre{overflow:auto;white-space:pre-wrap}"
        "</style></head><body><h1>HVE Audit Governance Dashboard</h1><p>Tenant: "
        + html.escape(str(tenant))
        + '</p><section class="cards">'
        + card_html
        + "</section><h2>Reports</h2>"
        + report_html
        + "<p>"
        + html.escape(str(disclaimer))
        + "</p></body></html>\n"
    )


def write_dashboard(path: Path, reports: dict[str, dict[str, Any]]) -> None:
    target = path.expanduser()
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.is_symlink():
        raise ValueError("dashboard output may not be a symbolic link")
    temporary: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=target.parent,
            delete=False,
        ) as output:
            temporary = Path(output.name)
            os.chmod(temporary, 0o600)
            output.write(render_dashboard(reports))
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, target)
    except OSError as exc:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
        raise ValueError(f"cannot write dashboard: {exc.strerror}") from exc
