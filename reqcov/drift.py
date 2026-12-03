"""Requirement drift: a requirement's text changed while its tests kept passing.

The confirmation file (``drift.file`` in reqcov.yml, committed with the code) records, for each
confirmed requirement, its normalized text, a hash of it and the tests linked when it was
confirmed. On every run a requirement is:

- ``confirmed`` when its text still hashes to the confirmed hash;
- ``suspect`` when its text changed: its tests may check the old meaning;
- ``new`` when it was never confirmed.

``reqcov confirm <id>`` (or ``--all``) records the current text; the diff of the file in the pull
request is the review. Formatting-only edits (line wrapping, emphasis, list markers) are not
changes.
"""
from __future__ import annotations

import hashlib
import os
import re
from typing import Dict, Iterable, List, Optional, Tuple

import yaml

from .models import CoverageReport, Finding, RequirementCoverage, natural_key

HEADER = (
    "# Requirements confirmed by a reviewer, written by `reqcov confirm`. Commit it with the code.\n"
    "# A requirement whose text no longer matches is reported as suspect until its tests are\n"
    "# checked and it is confirmed again.\n"
)

_LINE_PREFIX_RE = re.compile(r"^\s*(?:[-*+]|\d+[.)]|>|#{1,6})\s+")
_EMPHASIS_RE = re.compile(r"[*`]|(?<![A-Za-z0-9])_+|_+(?![A-Za-z0-9])")


def normalize(title: str, text: str) -> str:
    """Wording only: list markers, quote and heading marks, emphasis and line breaks are dropped."""
    lines = [_LINE_PREFIX_RE.sub("", line) for line in f"{title}\n{text}".splitlines()]
    joined = _EMPHASIS_RE.sub("", " ".join(lines))
    # the parser drops a one-line requirement's final period but keeps a wrapped one's: ignore it
    return re.sub(r"\s+", " ", joined).strip().rstrip(" .;")


def text_hash(normalized: str) -> str:
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:16]


def _tracked(rc: RequirementCoverage) -> bool:
    return rc.requirement.status != "obsolete"


def _tests(rc: RequirementCoverage) -> List[str]:
    return sorted({f"{t.file}::{t.symbol}" if t.symbol else t.file for t in rc.tests})


def entry(rc: RequirementCoverage) -> Dict:
    norm = normalize(rc.requirement.title, rc.requirement.text)
    return {"hash": text_hash(norm), "text": norm, "tests": _tests(rc)}


def load_confirmed(path: str) -> Dict[str, Dict]:
    """Confirmed entries by id; an absent file means nothing was confirmed yet."""
    if not os.path.exists(path):
        return {}
    with open(path, "r", encoding="utf-8") as fh:
        data = yaml.safe_load(fh) or {}
    reqs = data.get("requirements") if isinstance(data, dict) else None
    if reqs is None:
        reqs = {}
    if not isinstance(reqs, dict) or not all(isinstance(v, dict) and v.get("hash") for v in reqs.values()):
        raise ValueError("expected `requirements: {id: {hash, text, tests}}`")
    return {str(k): v for k, v in reqs.items()}


def dump_confirmed(entries: Dict[str, Dict]) -> str:
    ordered = {rid: entries[rid] for rid in sorted(entries, key=natural_key)}
    body = yaml.safe_dump({"version": 1, "requirements": ordered}, sort_keys=False, allow_unicode=True, width=100)
    return HEADER + body


def apply_drift(report: CoverageReport, path: str) -> None:
    """Set each requirement's drift status from the confirmation file."""
    report.drift_enabled = True
    try:
        confirmed = load_confirmed(path)
    except (OSError, ValueError, yaml.YAMLError) as exc:
        report.findings.append(Finding("error", "CONFIRMED_FILE", f"cannot read the confirmation file: {exc}", path))
        confirmed = {}
    for rid, rc in report.requirements.items():
        if not _tracked(rc):
            continue
        old = confirmed.get(rid)
        if old is None:
            rc.drift = "new"
        elif str(old.get("hash")) == entry(rc)["hash"]:
            rc.drift = "confirmed"
        else:
            rc.drift = "suspect"
            rc.confirmed_text = str(old.get("text", ""))
    report.stale_confirmations = sorted(set(confirmed) - set(report.requirements), key=natural_key)


def confirm(report: CoverageReport, path: str, ids: Iterable[str], everything: bool = False) -> Tuple[List[str], List[str]]:
    """Record the current text of ``ids`` (all tracked requirements with ``everything``).

    Returns (changed ids, removed ids). The file is written only when its content changes.
    """
    try:
        current = load_confirmed(path)
    except (ValueError, yaml.YAMLError):
        if not everything:
            raise
        current = {}
    tracked = {rid: rc for rid, rc in report.requirements.items() if _tracked(rc)}
    updated: Dict[str, Dict] = {} if everything else dict(current)
    targets = list(tracked) if everything else list(ids)
    for rid in targets:
        updated[rid] = entry(tracked[rid])
    changed = sorted((rid for rid in updated if current.get(rid) != updated[rid]), key=natural_key)
    removed = sorted(set(current) - set(updated), key=natural_key)
    new_text = dump_confirmed(updated)
    old_text: Optional[str] = None
    if os.path.exists(path):
        with open(path, "r", encoding="utf-8") as fh:
            old_text = fh.read()
    if new_text != old_text and (changed or removed or old_text is None):
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        with open(path, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(new_text)
    return changed, removed
