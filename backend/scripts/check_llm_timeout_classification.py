"""Every ``get_llm('<feature>')`` call site must have a declared request deadline.

``feature_request_timeout`` gives foreground features (``_FOREGROUND_TIMEOUT_FEATURES``)
a 60s deadline; every other feature silently falls onto the 15s background gateway
deadline. Six production incidents came from a user-waiting feature that was never
added to the foreground set, the latest ``external_structure`` (SCA-7418, fixed in
33f10801201; pre-fix tree 6e8ecbb131d). The default was implicit, so nobody decided.

This check makes the decision explicit. Each feature literal passed to ``get_llm``
outside tests must appear in exactly one of ``_FOREGROUND_TIMEOUT_FEATURES`` or
``_BACKGROUND_TIMEOUT_FEATURES`` (``backend/utils/llm/model_config.py``), unless the
call passes its own ``request_timeout=``. A name in either set that no call site uses
fails too, so the lists cannot rot.
"""

from __future__ import annotations

import argparse
import ast
import os
import sys
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
MODEL_CONFIG = 'backend/utils/llm/model_config.py'
FOREGROUND = '_FOREGROUND_TIMEOUT_FEATURES'
BACKGROUND = '_BACKGROUND_TIMEOUT_FEATURES'
RESOLVER = 'get_llm'
SKIP_DIRS = frozenset({'tests', '.venv', 'venv', 'node_modules', '__pycache__', '.git'})


@dataclass(frozen=True)
class CallSite:
    path: str
    line: int
    feature: str
    explicit_timeout: bool


def _string_set(node: ast.AST) -> frozenset[str] | None:
    """Return the literal strings of ``frozenset({...})``/``{...}``/``(...)``/``[...]``."""
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in {'frozenset', 'set'}:
        if not node.args:
            return frozenset()
        node = node.args[0]
    if not isinstance(node, (ast.Set, ast.List, ast.Tuple)):
        return None
    values = [elt.value for elt in node.elts if isinstance(elt, ast.Constant) and isinstance(elt.value, str)]
    return frozenset(values) if len(values) == len(node.elts) else None


def declared_sets(source: str) -> dict[str, frozenset[str]]:
    """Module-level literal string sets assigned in ``model_config.py``."""
    found: dict[str, frozenset[str]] = {}
    for node in ast.parse(source).body:
        target, value = None, None
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            target, value = node.targets[0].id, node.value
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.value is not None:
            target, value = node.target.id, node.value
        if target in {FOREGROUND, BACKGROUND} and value is not None:
            values = _string_set(value)
            if values is not None:
                found[target] = values
    return found


def _resolver_aliases(tree: ast.AST) -> set[str]:
    """Names bound to ``get_llm``: imports ``as`` and ``x = get_llm`` / ``x = cast(T, get_llm)``."""
    aliases = {RESOLVER}
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            for alias in node.names:
                if alias.name == RESOLVER:
                    aliases.add(alias.asname or RESOLVER)
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name)):
            continue
        value = node.value
        if isinstance(value, ast.Call) and isinstance(value.func, ast.Name) and value.func.id == 'cast':
            value = value.args[-1] if value.args else value
        if isinstance(value, ast.Name) and value.id in aliases:
            aliases.add(node.targets[0].id)
    return aliases


def call_sites(source: str, path: str) -> list[CallSite]:
    tree = ast.parse(source)
    aliases = _resolver_aliases(tree)
    sites: list[CallSite] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        if isinstance(func, ast.Name):
            matched = func.id in aliases
        else:
            matched = isinstance(func, ast.Attribute) and func.attr == RESOLVER
        if not matched:
            continue
        keywords = {kw.arg: kw.value for kw in node.keywords if kw.arg}
        arg = node.args[0] if node.args else keywords.get('feature')
        if not (isinstance(arg, ast.Constant) and isinstance(arg.value, str)):
            continue  # dynamic features resolve through their own literal call sites
        explicit = 'request_timeout' in keywords or len(node.args) >= 5
        sites.append(CallSite(path, node.lineno, arg.value, explicit))
    return sites


def iter_backend_sources(root: Path):
    for directory, subdirs, files in os.walk(root / 'backend'):
        subdirs[:] = sorted(d for d in subdirs if d not in SKIP_DIRS)
        for name in sorted(files):
            if name.endswith('.py'):
                yield Path(directory) / name


def findings(sets: dict[str, frozenset[str]], sites: list[CallSite]) -> list[str]:
    problems: list[str] = []
    for name in (FOREGROUND, BACKGROUND):
        if name not in sets:
            problems.append(f'{MODEL_CONFIG}: {name} must be a module-level literal frozenset of feature names')
    if problems:
        return problems
    foreground, background = sets[FOREGROUND], sets[BACKGROUND]
    for feature in sorted(foreground & background):
        problems.append(f'{MODEL_CONFIG}: {feature!r} is in both {FOREGROUND} and {BACKGROUND}')
    classified = foreground | background
    for site in sites:
        if site.feature not in classified and not site.explicit_timeout:
            problems.append(
                f'{site.path}:{site.line}: get_llm({site.feature!r}) has no declared deadline; add it to '
                f'{FOREGROUND} (a user waits on it: 60s) or {BACKGROUND} (15s gateway deadline) '
                f'in {MODEL_CONFIG}, or pass request_timeout='
            )
    used = {site.feature for site in sites}
    for name, values in ((FOREGROUND, foreground), (BACKGROUND, background)):
        for feature in sorted(values - used):
            problems.append(f'{MODEL_CONFIG}: {name} lists {feature!r}, which no get_llm call site uses; remove it')
    return problems


def run(root: Path) -> list[str]:
    sets = declared_sets((root / MODEL_CONFIG).read_text(encoding='utf-8'))
    sites: list[CallSite] = []
    for path in iter_backend_sources(root):
        source = path.read_text(encoding='utf-8')
        if RESOLVER not in source:
            continue
        sites.extend(call_sites(source, path.relative_to(root).as_posix()))
    return findings(sets, sites)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--root', type=Path, default=REPO_ROOT, help='repository root to scan')
    args = parser.parse_args(argv)
    problems = run(args.root)
    for problem in problems:
        print(problem, file=sys.stderr)
    if problems:
        print(f'llm timeout classification: {len(problems)} problem(s)', file=sys.stderr)
        return 1
    print('llm timeout classification: ok')
    return 0


if __name__ == '__main__':
    sys.exit(main())
