"""Build the coverage model and evaluate rules."""
from __future__ import annotations

import datetime as _dt
import os
import subprocess
from typing import Dict, List, Tuple

from .config import Config
from .drift import apply_drift
from .files import find_files
from .junit import load_results, match_results
from .links import scan_files
from .models import CoverageReport, Finding, Reference, RequirementCoverage, TestResult
from .requirements import load_requirements
from .scopes import Resolver, declared_scopes, reference_pattern, requirement_file_scopes


def _git_sha(root: str) -> str:
    try:
        return subprocess.check_output(["git", "rev-parse", "--short", "HEAD"], cwd=root, stderr=subprocess.DEVNULL, text=True).strip()
    except Exception:  # pragma: no cover
        return ""


def analyze(cfg: Config, evaluate: bool = True) -> CoverageReport:
    findings: List[Finding] = []
    root = cfg.root

    req_files = find_files(root, cfg.requirements, cfg.exclude)
    if not req_files:
        findings.append(Finding("error", "NO_REQUIREMENTS", f"no requirement files matched {cfg.requirements}"))
    requirements = load_requirements(
        root, req_files, cfg.id_pattern, findings, cfg.reqif, requirement_file_scopes(cfg, req_files) if cfg.scoped else None
    )
    resolver = Resolver(requirements)

    # don't scan requirement files themselves as sources/tests
    src_files = [f for f in find_files(root, cfg.sources, cfg.exclude) if f not in req_files]
    test_files = [f for f in find_files(root, cfg.tests, cfg.exclude) if f not in req_files]
    src_set = set(src_files)
    test_files = [f for f in test_files if f not in src_set]  # tests win over sources only if not both

    ref_pattern = reference_pattern(cfg)
    refs = scan_files(root, test_files, "test", cfg.markers, ref_pattern)
    refs += scan_files(root, src_files, "source", cfg.markers, ref_pattern)
    file_scopes: Dict[str, str] = {}
    if cfg.scoped:
        file_scopes, conflicts = declared_scopes(cfg, test_files + src_files)
        for rel, found in conflicts:
            findings.append(Finding("warning", "SCOPE_CONFLICT", f"{rel} declares several scopes ({', '.join(found)}); its short ids are read as undeclared", rel))

    # junit results often live under build/ — never apply the exclude list to them
    results = load_results(root, find_files(root, cfg.junit, ())) if cfg.junit else []

    cov: Dict[str, RequirementCoverage] = {rid: RequirementCoverage(requirement=r) for rid, r in requirements.items()}
    unknown: List[Reference] = []
    ambiguous: List[Tuple[Reference, List[str]]] = []
    for ref in refs:
        rid, candidates = resolver.resolve(ref.req_id, file_scopes.get(ref.file))
        if rid is None:
            if candidates:
                ambiguous.append((ref, candidates))
            else:
                unknown.append(ref)
            continue
        ref.req_id = rid
        rc = cov[rid]
        if ref.kind == "test":
            rc.tests.append(ref)
        else:
            rc.sources.append(ref)

    # parent / child relationships
    for rc in cov.values():
        resolved: List[str] = []
        for p in rc.requirement.parents:
            pid, _ = resolver.resolve(p, rc.requirement.scope or None)
            if pid is not None:
                cov[pid].children.append(rc.requirement.id)
                resolved.append(pid)
            else:
                rc.unknown_parents.append(p)
                resolved.append(p)
        rc.requirement.parents = resolved

    # test results
    matched_result_ids = set()
    for rc in cov.values():
        seen = set()
        for t in rc.tests:
            for res in match_results(t.symbol, t.file, results):
                key = id(res)
                if key not in seen:
                    seen.add(key)
                    rc.results.append(res)
                    matched_result_ids.add(key)
    referenced_symbols = {r.symbol.split(".")[-1] for r in refs if r.kind == "test" and r.symbol}
    orphan_tests = [
        r for r in results if id(r) not in matched_result_ids and r.name.split("[")[0] not in referenced_symbols
    ]

    report = CoverageReport(
        requirements=cov,
        references=refs,
        results=results,
        findings=findings,
        unknown_ids=unknown,
        orphan_tests=orphan_tests,
        generated_at=_dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        git_sha=_git_sha(root),
        title=cfg.report.title,
        scoped=cfg.scoped,
        ambiguous_ids=ambiguous,
    )
    if cfg.drift_file:
        apply_drift(report, os.path.join(root, cfg.drift_file))
    if evaluate:
        evaluate_rules(report, cfg)
    return report


def evaluate_rules(report: CoverageReport, cfg: Config) -> None:
    rules = cfg.rules
    f = report.findings

    # tests often cite the Jira issue instead of the requirement: say which ids to use
    by_issue: Dict[str, List[str]] = {}
    for rc in report.requirements.values():
        for key in rc.requirement.jira:
            by_issue.setdefault(key, []).append(rc.requirement.id)

    resolver = Resolver({rid: rc.requirement for rid, rc in report.requirements.items()}) if report.scoped else None
    for ref in report.unknown_ids:
        hint = ""
        if ref.req_id in by_issue:
            hint = f" (it is a Jira issue: reference its requirement(s) {', '.join(by_issue[ref.req_id])} instead)"
        elif resolver is not None and resolver.defined_as(ref.req_id):
            hint = f" (defined as {', '.join(resolver.defined_as(ref.req_id))}: cite one of these, or check the file's declared scope)"
        f.append(
            Finding(
                "error" if rules.fail_on_unknown_ids else "warning",
                "UNKNOWN_ID",
                f"{ref.req_id} referenced by {ref.symbol or 'marker'} but not defined{hint}",
                ref.file,
                ref.line,
            )
        )

    for ref, candidates in report.ambiguous_ids:
        f.append(
            Finding(
                "error",
                "AMBIGUOUS_ID",
                f"{ref.req_id} referenced by {ref.symbol or 'marker'} is defined in several scopes "
                f"({', '.join(candidates)}): cite the scoped id or declare the file's scope",
                ref.file,
                ref.line,
            )
        )

    for rc in report.requirements.values():
        r = rc.requirement
        if rc.drift == "suspect":
            was = rc.confirmed_text if len(rc.confirmed_text) <= 100 else rc.confirmed_text[:97] + "..."
            f.append(
                Finding(
                    "error" if rules.fail_on_suspect else "warning",
                    "SUSPECT",
                    f"{r.id}: text changed since it was confirmed (was: \"{was}\"); "
                    f"check its tests, then run `reqcov confirm {r.id}`",
                    r.file,
                    r.line,
                )
            )
        elif rc.drift == "new":
            f.append(
                Finding(
                    "error" if rules.fail_on_unconfirmed else "info",
                    "UNCONFIRMED",
                    f"{r.id} has never been confirmed (`reqcov confirm {r.id}`)",
                    r.file,
                    r.line,
                )
            )
        for p in rc.unknown_parents:
            f.append(Finding("error", "UNKNOWN_PARENT", f"{r.id} traces to undefined parent {p}", r.file, r.line))
        if r.level in rules.require_parent_for and not r.parents and r.status != "obsolete":
            sev = "warning" if rules.allow_derived else "error"
            f.append(Finding(sev, "DERIVED", f"{r.id} has no parent requirement (derived?)", r.file, r.line))
        if r.level in rules.require_source_for and not rc.sources and r.status != "obsolete":
            f.append(Finding("error", "NO_SOURCE", f"{r.id} is not implemented by any source marker", r.file, r.line))
        if r.verification == "test" and r.status != "obsolete" and not rc.tests:
            f.append(Finding("warning", "UNCOVERED", f"{r.id} has no linked test", r.file, r.line))
        if rc.verification_status == "failing":
            failed = [t for t in rc.results if t.status in ("failed", "error")]
            f.append(
                Finding(
                    "error" if rules.fail_on_failing_tests else "warning",
                    "TEST_FAILED",
                    f"{r.id}: {len(failed)} linked test(s) failed ({', '.join(t.name for t in failed[:3])})",
                    r.file,
                    r.line,
                )
            )

    pct = report.test_coverage_pct()
    if pct + 1e-9 < rules.min_test_coverage:
        f.append(Finding("error", "COVERAGE", f"test coverage of requirements {pct:.1f}% is below the required {rules.min_test_coverage:.1f}%"))
    if rules.min_verified is not None:
        v = report.verified_pct()
        if v + 1e-9 < rules.min_verified:
            hint = " (no JUnit test results were loaded)" if not report.results else ""
            f.append(Finding("error", "VERIFIED", f"verified requirements {v:.1f}% is below the required {rules.min_verified:.1f}%{hint}"))

    if report.delta is not None:
        d = report.delta
        sev = "error" if rules.fail_on_coverage_drop else "warning"
        for ch in d.regressed:
            f.append(Finding(sev, "REGRESSION", f"{ch.req_id} lost its test ({ch.before} → {ch.after})",
                             report.requirements[ch.req_id].requirement.file, report.requirements[ch.req_id].requirement.line))
        if d.pct_change < -1e-9:
            f.append(Finding(sev, "COVERAGE_DROP", f"test coverage dropped from {d.base_pct:.1f}% to {d.pct:.1f}%"))

    for rid in report.stale_confirmations:
        f.append(Finding("info", "CONFIRMED_REMOVED", f"{rid} is confirmed but no longer defined (`reqcov confirm --all` drops it)"))

    for t in report.orphan_tests:
        f.append(
            Finding(
                "error" if rules.fail_on_orphan_tests else "info",
                "ORPHAN_TEST",
                f"test {t.full_name} is not linked to any requirement",
                t.file,
            )
        )
