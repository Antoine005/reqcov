"""Requirement scopes: ids that restart from 1 in each spec (GitHub Spec Kit and the like).

A scoped requirement file gives its requirements a scope, and their id becomes
``scope/local_id`` (``001-user-auth/FR-001``). A marker can cite that global id, or the short
one (``FR-001``), which is resolved:

1. in the scope its file declares (``pytestmark = pytest.mark.spec("001-user-auth")``, a
   ``@spec 001-user-auth`` comment, or ``scope_map`` in reqcov.yml), then as an unscoped id;
2. without a declared scope: as an unscoped id, then as the only scoped requirement with that
   local id. When several scopes define it, the reference is ambiguous: reported, never guessed.

Without any scope configured nothing here changes how ids are read.
"""
from __future__ import annotations

import os
import re
from typing import Dict, Iterable, List, Optional, Tuple

from .config import SCOPE_RE, Config
from .files import find_files, read_text
from .models import Requirement

# Optional scope prefix accepted in front of an id once scopes are configured.
SCOPE_PREFIX = r"(?:[A-Za-z0-9_.-]+/)?"

_DECLARATION_RE = re.compile(
    r"(?:(?<![\w.])@spec\b\s*[:=(]?\s*|\bmark\.spec\s*\(\s*)[\"'`]?(" + SCOPE_RE.pattern + r")"
)


def reference_pattern(cfg: Config) -> str:
    """The id regex used to read markers: scoped ids are accepted only when scopes are configured."""
    return SCOPE_PREFIX + "(?:" + cfg.id_pattern + ")" if cfg.scoped else cfg.id_pattern


def requirement_file_scopes(cfg: Config, files: Iterable[str]) -> Dict[str, str]:
    """Requirement file -> scope, from the ``scope`` of the ``requirements`` entry that matched it."""
    wanted = set(files)
    out: Dict[str, str] = {}
    for pattern, template in cfg.requirement_scopes.items():
        for rel in find_files(cfg.root, [pattern], cfg.exclude):
            if rel not in wanted or rel in out:
                continue
            path = rel.replace(os.sep, "/")
            parent = path.rsplit("/", 1)[0] if "/" in path else ""
            scope = template.replace("{dir}", parent.rsplit("/", 1)[-1]).replace(
                "{stem}", os.path.splitext(os.path.basename(path))[0]
            )
            if scope and SCOPE_RE.fullmatch(scope):
                out[rel] = scope
    return out


def apply_scope(req: Requirement, scope: str) -> None:
    req.scope = scope
    req.local_id = req.id
    req.id = f"{scope}/{req.id}"


def declared_scopes(cfg: Config, files: Iterable[str]) -> Tuple[Dict[str, str], List[Tuple[str, List[str]]]]:
    """Test / source file -> the scope it declares, and the files declaring several scopes.

    A declaration in the file wins over ``scope_map``. A file that declares two different scopes
    gets none: its short ids are then resolved as if undeclared.
    """
    out: Dict[str, str] = {}
    conflicts: List[Tuple[str, List[str]]] = []
    files = list(files)
    for pattern, scope in cfg.scope_map.items():
        for rel in find_files(cfg.root, [pattern], cfg.exclude):
            out.setdefault(rel, scope)
    for rel in files:
        try:
            text = read_text(cfg.root, rel)
        except OSError:
            continue
        found = list(dict.fromkeys(_DECLARATION_RE.findall(text)))
        if len(found) == 1:
            out[rel] = found[0]
        elif len(found) > 1:
            conflicts.append((rel, found))
            out.pop(rel, None)
    return out, conflicts


class Resolver:
    def __init__(self, requirements: Dict[str, Requirement]):
        self.ids = set(requirements)
        self.by_local: Dict[str, List[str]] = {}
        for rid, r in requirements.items():
            if r.scope:
                self.by_local.setdefault(r.local_id, []).append(rid)

    def resolve(self, cited: str, scope: Optional[str] = None) -> Tuple[Optional[str], List[str]]:
        """Return (global id, []) when resolved, (None, candidates) when ambiguous, (None, []) when unknown."""
        if scope and "/" not in cited and f"{scope}/{cited}" in self.ids:
            return f"{scope}/{cited}", []
        if cited in self.ids:
            return cited, []
        if "/" in cited or scope:  # a declared scope is never left for another one
            return None, []
        candidates = self.by_local.get(cited, [])
        if len(candidates) == 1:
            return candidates[0], []
        return None, sorted(candidates)

    def defined_as(self, cited: str) -> List[str]:
        """Scoped ids whose local id is ``cited`` (for error hints)."""
        return sorted(self.by_local.get(cited.rsplit("/", 1)[-1], []))
