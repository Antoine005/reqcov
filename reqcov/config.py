"""Configuration loading (reqcov.yml)."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
import re
from typing import Any, Dict, List, Optional, Union

import yaml

DEFAULT_CONFIG_NAMES = ("reqcov.yml", "reqcov.yaml", ".reqcov.yml")

DEFAULT_ID_PATTERN = r"[A-Z][A-Z0-9_]*-\d+"

# A scope names a group of requirements whose ids restart from 1 (one GitHub Spec Kit feature:
# specs/001-user-auth/spec.md). Scoped ids read "001-user-auth/FR-001".
SCOPE_RE = re.compile(r"[A-Za-z0-9_.-]+")


@dataclass
class Rules:
    min_test_coverage: float = 100.0  # % of testable requirements with >= 1 linked test
    min_verified: Optional[float] = None  # % verified (needs JUnit); None = not enforced
    fail_on_unknown_ids: bool = True
    fail_on_orphan_tests: bool = False
    fail_on_failing_tests: bool = True
    require_parent_for: List[str] = field(default_factory=list)  # levels that must have a parent
    require_source_for: List[str] = field(default_factory=list)  # levels that must have an implements link
    allow_derived: bool = True  # if False, missing parent is an error instead of warning
    fail_on_coverage_drop: bool = False  # error when coverage drops or a requirement loses its test (needs a baseline)
    fail_on_suspect: bool = True  # drift: a requirement's text changed since it was confirmed (error; false: warning)
    fail_on_unconfirmed: bool = False  # drift: a requirement was never confirmed (error; false: info)


@dataclass
class ReportConfig:
    out_dir: str = "reqcov-report"
    formats: List[str] = field(default_factory=lambda: ["html", "csv", "json", "md"])
    title: str = "Requirements Traceability"
    project: str = ""


@dataclass
class JiraConfig:
    url: str = ""  # e.g. https://acme.atlassian.net — issue keys become links to {url}/browse/KEY

    def issue_url(self, key: str) -> str:
        return f"{self.url.rstrip('/')}/browse/{key}" if self.url else ""


@dataclass
class ReqifConfig:
    id_attribute: str = ""  # attribute holding the requirement id (default: ReqIF.ForeignID, ID, ...)
    # prepended to the id attribute (DOORS exports the absolute number: "SRS-" + "12"); a mapping
    # {specification LONG-NAME: prefix} gives each module of a multi-module export its own
    id_prefix: Union[str, Dict[str, str]] = ""
    parent_end: str = "target"  # which end of a SPEC-RELATION is the parent: target | source
    relation_types: List[str] = field(default_factory=list)  # relation LONG-NAMEs that mean "parent" (empty: all)


@dataclass
class Config:
    root: str = "."
    id_pattern: str = DEFAULT_ID_PATTERN
    requirements: List[str] = field(default_factory=lambda: ["docs/requirements/**/*.md", "docs/requirements/**/*.yml", "docs/requirements/**/*.reqif"])
    sources: List[str] = field(default_factory=lambda: ["src/**/*"])
    tests: List[str] = field(default_factory=lambda: ["tests/**/*", "test/**/*"])
    junit: List[str] = field(default_factory=list)
    exclude: List[str] = field(default_factory=lambda: ["**/node_modules/**", "**/.git/**", "**/build/**", "**/.venv/**"])
    markers: List[str] = field(default_factory=lambda: ["req", "requirement", "requirements", "implements", "verifies", "satisfies", "trace", "traces"])
    rules: Rules = field(default_factory=Rules)
    report: ReportConfig = field(default_factory=ReportConfig)
    jira: JiraConfig = field(default_factory=JiraConfig)
    reqif: ReqifConfig = field(default_factory=ReqifConfig)
    # requirement glob -> scope: "{dir}" (the file's directory name), "{stem}" (its name) or a literal
    requirement_scopes: Dict[str, str] = field(default_factory=dict)
    # test / source glob -> scope used to resolve short ids (FR-001) cited in those files
    scope_map: Dict[str, str] = field(default_factory=dict)
    drift_file: str = ""  # committed file of confirmed requirement texts; empty: drift detection off

    @property
    def scoped(self) -> bool:
        return bool(self.requirement_scopes)

    @staticmethod
    def load(path: Optional[str] = None, root: Optional[str] = None) -> "Config":
        root = root or "."
        data: Dict[str, Any] = {}
        cfg_path = path
        if cfg_path is None:
            for name in DEFAULT_CONFIG_NAMES:
                candidate = os.path.join(root, name)
                if os.path.exists(candidate):
                    cfg_path = candidate
                    break
        if cfg_path and os.path.exists(cfg_path):
            with open(cfg_path, "r", encoding="utf-8") as fh:
                data = yaml.safe_load(fh) or {}
        return Config.from_dict(data, root=root)

    @staticmethod
    def from_dict(data: Dict[str, Any], root: str = ".") -> "Config":
        cfg = Config(root=root)
        if "id_pattern" in data:
            cfg.id_pattern = str(data["id_pattern"])
        for key in ("requirements", "sources", "tests", "junit", "exclude", "markers"):
            if key in data and data[key] is not None:
                val = data[key]
                if isinstance(val, str):
                    val = [val]
                # accept list of {path: ...} too
                cfg.__dict__[key] = [v["path"] if isinstance(v, dict) else str(v) for v in val]
                if key == "requirements":
                    for v in val:
                        if isinstance(v, dict) and v.get("scope"):
                            cfg.requirement_scopes[str(v["path"])] = str(v["scope"])
        rules = data.get("rules") or {}
        for k, v in rules.items():
            if hasattr(cfg.rules, k):
                setattr(cfg.rules, k, v)
        rep = data.get("report") or {}
        for k, v in rep.items():
            if hasattr(cfg.report, k):
                setattr(cfg.report, k, v)
        jira = data.get("jira") or {}
        if isinstance(jira, str):
            jira = {"url": jira}
        for k, v in jira.items():
            if hasattr(cfg.jira, k):
                setattr(cfg.jira, k, v)
        reqif = data.get("reqif") or {}
        for k, v in reqif.items():
            if hasattr(cfg.reqif, k):
                setattr(cfg.reqif, k, v)
        if not isinstance(cfg.reqif.id_prefix, (str, dict)):
            raise ValueError("reqif.id_prefix must be a string or a mapping {specification name: prefix}")
        if cfg.reqif.parent_end not in ("target", "source"):
            raise ValueError(f"reqif.parent_end must be 'target' or 'source', not {cfg.reqif.parent_end!r}")
        for template in cfg.requirement_scopes.values():
            literal = template.replace("{dir}", "x").replace("{stem}", "x")
            if not SCOPE_RE.fullmatch(literal):
                raise ValueError(f"requirements scope {template!r}: use {{dir}}, {{stem}} or letters, digits, '.', '_', '-'")
        scope_map = data.get("scope_map") or {}
        if not isinstance(scope_map, dict):
            raise ValueError("scope_map must be a mapping {test or source glob: scope}")
        for pattern, scope in scope_map.items():
            if not SCOPE_RE.fullmatch(str(scope)):
                raise ValueError(f"scope_map: {scope!r} is not a valid scope (letters, digits, '.', '_', '-')")
            cfg.scope_map[str(pattern)] = str(scope)
        drift = data.get("drift") or {}
        if isinstance(drift, str):
            drift = {"file": drift}
        if not isinstance(drift, dict):
            raise ValueError("drift must be a mapping {file: path}")
        cfg.drift_file = str(drift.get("file") or "")
        return cfg


EXAMPLE_CONFIG = """# reqcov configuration — see https://github.com/Antoine005/reqcov
version: 1

# Regex for requirement identifiers. Level = everything before the last dash (SYS, SRS, HLR, LLR...).
id_pattern: "[A-Z][A-Z0-9_]*-\\\\d+"

# Where requirements live (Markdown headings, YAML lists, Doorstop items, ReqIF exports).
requirements:
  - docs/requirements/**/*.md
  - docs/requirements/**/*.yml
  - docs/requirements/**/*.reqif

# Files scanned for `@implements REQ-1` style markers (traces to code).
sources:
  - src/**/*

# Files scanned for `@req REQ-1` / `@verifies REQ-1` markers (traces to tests).
tests:
  - tests/**/*

# Optional JUnit XML results: turns "covered" into "verified" / "failing".
junit:
  - reports/**/*.xml

rules:
  min_test_coverage: 100      # % of testable requirements that must have at least one test
  fail_on_unknown_ids: true   # a marker references an id that does not exist
  fail_on_orphan_tests: false # a test has no requirement marker
  fail_on_failing_tests: true # a linked test failed (needs junit)
  require_parent_for: [SRS]   # these levels must trace up to a parent requirement
  fail_on_coverage_drop: false # with --base-ref / --baseline: error when coverage regresses

report:
  out_dir: reqcov-report
  formats: [html, csv, json, md]  # also: pdf (audit matrix), reqif (round-trip to DOORS, Polarion...)
  title: "Software Requirements Traceability"

# Optional: one spec per feature with ids restarting at 1 (GitHub Spec Kit). Each file's
# requirements get a scope, so specs/001-user-auth/spec.md defines 001-user-auth/FR-001.
# requirements:
#   - path: specs/*/spec.md
#     scope: "{dir}"
# Tests cite the scoped id, or the short one (FR-001) when their file declares its scope
# (`pytestmark = pytest.mark.spec("001-user-auth")`, a `@spec 001-user-auth` comment, or here):
# scope_map:
#   tests/auth/**: 001-user-auth

# Optional: drift detection. A requirement whose text changed since it was confirmed is
# "suspect" until someone checks its tests and runs `reqcov confirm <id>`.
# drift:
#   file: reqcov-confirmed.yml

# Optional: requirement metadata `Jira: PROJ-12` becomes a link to the issue.
# jira:
#   url: https://your-company.atlassian.net
"""
