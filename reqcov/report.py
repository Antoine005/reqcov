"""Report writers: HTML, CSV, JSON, Markdown (PR comment / job summary), PDF, ReqIF."""
from __future__ import annotations

import csv
import dataclasses
import json
import os
from typing import Dict, List

from jinja2 import Environment, PackageLoader, select_autoescape

from . import __version__
from .config import Config, JiraConfig
from .models import CoverageReport
from .pdf import render_pdf
from .reqif import render_reqif

_env = Environment(loader=PackageLoader("reqcov", "templates"), autoescape=select_autoescape(["html"]))


def write_reports(report: CoverageReport, cfg: Config) -> Dict[str, str]:
    out_dir = os.path.join(cfg.root, cfg.report.out_dir)
    os.makedirs(out_dir, exist_ok=True)
    written: Dict[str, str] = {}
    for fmt in cfg.report.formats:
        if fmt == "html":
            p = os.path.join(out_dir, "index.html")
            with open(p, "w", encoding="utf-8") as fh:
                fh.write(render_html(report, cfg))
        elif fmt == "csv":
            p = os.path.join(out_dir, "matrix.csv")
            write_csv(report, p)
        elif fmt == "json":
            p = os.path.join(out_dir, "coverage.json")
            with open(p, "w", encoding="utf-8") as fh:
                json.dump(to_json(report), fh, indent=2)
        elif fmt == "md":
            p = os.path.join(out_dir, "summary.md")
            with open(p, "w", encoding="utf-8") as fh:
                fh.write(render_markdown(report, jira_url=cfg.jira.url))
        elif fmt == "pdf":
            p = os.path.join(out_dir, "matrix.pdf")
            with open(p, "wb") as fh:
                fh.write(render_pdf(report, cfg))
        elif fmt == "reqif":
            p = os.path.join(out_dir, "requirements.reqif")
            with open(p, "w", encoding="utf-8") as fh:
                fh.write(render_reqif(report, cfg))
        else:
            continue
        written[fmt] = p
    return written


def render_html(report: CoverageReport, cfg: Config) -> str:
    tpl = _env.get_template("report.html")
    return tpl.render(
        title=report.title,
        project=cfg.report.project,
        version=__version__,
        generated_at=report.generated_at,
        git_sha=report.git_sha,
        counts=report.counts(),
        test_pct=report.test_coverage_pct(),
        verified_pct=report.verified_pct(),
        has_results=bool(report.results),
        by_level=report.by_level(),
        findings=sorted(report.findings, key=lambda f: {"error": 0, "warning": 1, "info": 2}[f.severity]),
        unknown_ids=report.unknown_ids,
        orphan_tests=report.orphan_tests,
        delta=report.delta,
        jira=cfg.jira,
    )


def write_csv(report: CoverageReport, path: str) -> None:
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["id", "level", "title", "parents", "verification", "req_status", "tests", "test_results", "sources", "coverage_status", "file", "jira"])
        for level, rows in report.by_level().items():
            for rc in rows:
                r = rc.requirement
                w.writerow(
                    [
                        r.id,
                        level,
                        r.title,
                        "; ".join(r.parents),
                        r.verification,
                        r.status,
                        "; ".join(f"{t.symbol or t.marker} ({t.file}:{t.line})" for t in rc.tests),
                        "; ".join(f"{res.full_name}={res.status}" for res in rc.results),
                        "; ".join(f"{s.file}:{s.line}" for s in rc.sources),
                        rc.verification_status,
                        f"{r.file}:{r.line}" if r.line else r.file,
                        "; ".join(r.jira),
                    ]
                )


# coverage.json format version (docs/coverage-json.md): adding keys keeps it, anything a reader
# could trip on (renaming, removing, changing a meaning) bumps it
JSON_SCHEMA = 1


def _requirement_json(rc, report: CoverageReport) -> Dict:
    out = {
        "id": rc.requirement.id,
        "level": rc.requirement.level,
        "title": rc.requirement.title,
        "parents": rc.requirement.parents,
        "children": rc.children,
        "verification": rc.requirement.verification,
        "req_status": rc.requirement.status,
        "status": rc.verification_status,
        "tests": [dataclasses.asdict(t) for t in rc.tests],
        "results": [dataclasses.asdict(r) for r in rc.results],
        "sources": [dataclasses.asdict(s) for s in rc.sources],
        "file": rc.requirement.file,
        "line": rc.requirement.line,
        "jira": rc.requirement.jira,
    }
    # keys added by optional features appear only when the feature is on, so the files of
    # projects that do not use them stay byte-identical
    if rc.requirement.scope:
        out["scope"] = rc.requirement.scope
        out["local_id"] = rc.requirement.local_id
    if report.drift_enabled:
        out["drift"] = rc.drift
    return out


def to_json(report: CoverageReport) -> Dict:
    data = {
        "schema": JSON_SCHEMA,
        "reqcov": __version__,
        "generated_at": report.generated_at,
        "git_sha": report.git_sha,
        "summary": {
            **report.counts(),
            "test_coverage_pct": round(report.test_coverage_pct(), 2),
            "verified_pct": round(report.verified_pct(), 2),
            "unknown_ids": len(report.unknown_ids),
            "orphan_tests": len(report.orphan_tests),
            "errors": len(report.errors),
            "warnings": len(report.warnings),
        },
        "requirements": [_requirement_json(rc, report) for rc in report.requirements.values()],
        "unknown_ids": [dataclasses.asdict(u) for u in report.unknown_ids],
        "orphan_tests": [dataclasses.asdict(t) for t in report.orphan_tests],
        "findings": [dataclasses.asdict(f) for f in report.findings],
        "delta": None
        if report.delta is None
        else {
            "base_sha": report.delta.base_sha,
            "base_test_coverage_pct": round(report.delta.base_pct, 2),
            "test_coverage_change": round(report.delta.pct_change, 2),
            "added": [dataclasses.asdict(c) for c in report.delta.added],
            "removed": [dataclasses.asdict(c) for c in report.delta.removed],
            "improved": [dataclasses.asdict(c) for c in report.delta.improved],
            "regressed": [dataclasses.asdict(c) for c in report.delta.regressed],
            "other": [dataclasses.asdict(c) for c in report.delta.other],
        },
    }
    if report.scoped:
        data["summary"]["ambiguous_ids"] = len(report.ambiguous_ids)
        data["ambiguous_ids"] = [{**dataclasses.asdict(ref), "candidates": c} for ref, c in report.ambiguous_ids]
    if report.drift_enabled:
        data["summary"].update(report.drift_counts())
    return data


def _jira_links(keys: List[str], jira_url: str) -> str:
    if not keys:
        return ""
    jira = JiraConfig(url=jira_url)
    return " (" + ", ".join(f"[{k}]({jira.issue_url(k)})" if jira.url else f"`{k}`" for k in keys) + ")"


def render_markdown(report: CoverageReport, max_rows: int = 30, jira_url: str = "") -> str:
    c = report.counts()
    pct = report.test_coverage_pct()
    icon = "✅" if not report.errors else "❌"
    lines: List[str] = []
    lines.append("<!-- reqcov -->")
    head = f"## {icon} Requirements coverage: {pct:.1f}%"
    d = report.delta
    if d is not None:
        arrow = "▲" if d.pct_change > 1e-9 else ("▼" if d.pct_change < -1e-9 else "=")
        base = f" vs `{d.base_sha}`" if d.base_sha else " vs base"
        head += f" ({arrow} {d.pct_change:+.1f}%{base})"
    lines.append(head)
    lines.append("")
    lines.append("| Requirements | With test | Verified | Uncovered | Failing | Unknown ids | Orphan tests |")
    lines.append("|---:|---:|---:|---:|---:|---:|---:|")
    with_test = sum(1 for rc in report.requirements.values() if rc.has_test)
    lines.append(
        f"| {c['total']} | {with_test} | {c['verified']} | {c['uncovered']} | {c['failing']} | {len(report.unknown_ids)} | {len(report.orphan_tests)} |"
    )
    lines.append("")
    for level, rows in report.by_level().items():
        t = [rc for rc in rows if rc.requirement.verification == "test" and rc.requirement.status != "obsolete"]
        if not t:
            continue
        cov = 100.0 * sum(1 for rc in t if rc.has_test) / len(t)
        lines.append(f"- **{level}**: {cov:.0f}% of {len(t)} testable requirements have a test")
    if report.drift_enabled:
        dc = report.drift_counts()
        lines.append(f"- **Drift**: {dc['suspect']} suspect (text changed since confirmed), {dc['unconfirmed']} never confirmed")
    lines.append("")
    if report.errors:
        lines.append(f"### ❌ {len(report.errors)} error(s)")
        for f in report.errors[:max_rows]:
            loc = f" — `{f.file}:{f.line}`" if f.file and f.line else (f" — `{f.file}`" if f.file else "")
            lines.append(f"- `{f.code}` {f.message}{loc}")
        if len(report.errors) > max_rows:
            lines.append(f"- … {len(report.errors) - max_rows} more")
        lines.append("")
    if d is not None and d.has_changes:
        lines.append("### Changes vs base")
        for label, rows, fmt in (
            ("Regressed", d.regressed, lambda c: f"**{c.req_id}** {c.before} → {c.after}"),
            ("Improved", d.improved, lambda c: f"**{c.req_id}** {c.before} → {c.after}"),
            ("New", d.added, lambda c: f"**{c.req_id}** {c.title} ({c.after})"),
            ("Removed", d.removed, lambda c: f"**{c.req_id}** {c.title}"),
            ("Other", d.other, lambda c: f"**{c.req_id}** {c.before} → {c.after}"),
        ):
            if rows:
                shown = ", ".join(fmt(c) for c in rows[:max_rows])
                more = f", … {len(rows) - max_rows} more" if len(rows) > max_rows else ""
                lines.append(f"- {label} ({len(rows)}): {shown}{more}")
        lines.append("")
    uncovered = [rc for rc in report.requirements.values() if rc.verification_status == "uncovered"]
    if uncovered:
        lines.append("<details><summary>Uncovered requirements (" + str(len(uncovered)) + ")</summary>")
        lines.append("")
        for rc in uncovered[:max_rows]:
            lines.append(f"- **{rc.requirement.id}** {rc.requirement.title}{_jira_links(rc.requirement.jira, jira_url)}")
        if len(uncovered) > max_rows:
            lines.append(f"- … {len(uncovered) - max_rows} more")
        lines.append("")
        lines.append("</details>")
        lines.append("")
    if report.warnings:
        others = [w for w in report.warnings if w.code != "UNCOVERED"]
        if others:
            lines.append("<details><summary>Warnings (" + str(len(others)) + ")</summary>")
            lines.append("")
            for f in others[:max_rows]:
                lines.append(f"- `{f.code}` {f.message}")
            lines.append("")
            lines.append("</details>")
            lines.append("")
    lines.append(f"<sub>reqcov {__version__} · {report.generated_at}" + (f" · `{report.git_sha}`" if report.git_sha else "") + "</sub>")
    return "\n".join(lines) + "\n"
