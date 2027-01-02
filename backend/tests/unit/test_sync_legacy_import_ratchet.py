"""Ratchet: importers of the legacy sync modules scheduled for retirement.

Why: workstream C of the backend target architecture retires legacy sync
transcription (the per-owner backfill sequencer, legacy redrive/dead letters,
the legacy fresh-lane budget, pre-STT WAL trims and the legacy empty-ASR
recovery) once the batch record lane serves 100% of owners. Each deletion PR
must be able to see every dependant it has to cut. This test freezes today's
import edges into those modules so the set can only shrink.

Scope (exact):

- Retiring modules: ``RETIRING_MODULES`` below, the class (a) rows of plan C
  section 2. Shared sync infrastructure that batch imports (assignment, ledger,
  bridge, stage, lineage, ...), enrichment (``reprocess``, custody, scan) and the
  cap-hold family are class (b) and deliberately absent.
- Importers: every ``*.py`` under ``backend/`` except ``tests/``,
  ``routers/sync.py`` (the retiring modules' main caller; the route itself
  survives the retirement) and the retiring modules
  themselves. Surviving modules inside ``utils/sync/`` (the cap-hold core,
  assignment, ledger, ...) ARE scanned: they outlive the retirement, so their
  legacy edges are exactly the ones the C10/C11 deletion PRs must cut.
  ``testing/`` (hermetic harness) and ``scripts/`` (operator tools) are in
  scope: a dependant there blocks deletion just as a runtime caller does.
- Edges: ``import a.b``, ``from a import b``, ``from a.b import c`` and
  package-relative forms, at any nesting depth (function-local imports count),
  plus ``importlib.import_module('<literal>')`` — through aliases bound by
  ``import importlib [as imp]`` or ``from importlib import import_module
  [as load]``, with relative names resolved against a literal ``package``
  argument. Unproven callees (``obj.import_module`` or a local function of
  that name) are not dynamic imports. An edge is keyed by (backend-relative
  importer path, retiring module), never by line number.

The test fails when an edge appears (call the batch pipeline or shared
infrastructure instead; an edge that must exist goes into the baseline with a
reviewed ``why``) and when a baseline edge has disappeared (delete it so the
baseline stays tight). Deletion PRs C10/C11 take a module's edge list to zero.

Regenerate after deleting edges (keeps existing ``why`` strings; new edges get
the unreviewed placeholder, which a reviewer must replace)::

    cd backend && python tests/unit/test_sync_legacy_import_ratchet.py --write
"""

from __future__ import annotations

import ast
import json
import os
import re
import sys
import unicodedata
from pathlib import Path

import pytest

BACKEND_DIR = Path(__file__).resolve().parents[2]
# Direct ``--write`` invocation (``python tests/unit/test_sync_legacy_import_ratchet.py``)
# runs without backend/ on sys.path; bootstrap like scripts/select_backend_unit_tests.py.
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from tests.support.sync_legacy_ratchet_scope import (  # noqa: E402
    EXCLUDED_FILES as SCOPE_EXCLUDED_FILES,
    EXCLUDED_PARTS as SCOPE_EXCLUDED_PARTS,
    EXCLUDED_PREFIXES as SCOPE_EXCLUDED_PREFIXES,
    EXCLUDED_TOP_DIRS as SCOPE_EXCLUDED_TOP_DIRS,
    is_sync_legacy_ratchet_path,
)

BASELINE_PATH = BACKEND_DIR / 'tests' / 'unit' / 'fixtures' / 'sync_legacy_import_baseline.json'
UNREVIEWED = 'UNREVIEWED: justify this new dependant on retiring legacy sync code'

# module -> plan C deletion PR. Plan: omi-knowledge-base
# projects/backend-target-architecture/plan-c-legacy-consolidation.md, section 2.
RETIRING_MODULES: dict[str, str] = {
    'utils.sync.legacy_segment_core': 'C11',
    'utils.sync.wal_audio_coverage': 'C11',
    'utils.sync.wal_audio_coverage_metrics': 'C11',
    'utils.sync.safety_wal_coverage': 'C11',
    'utils.sync.safety_wal_metrics': 'C11',
}

# Retiring modules are frozen (SCA-2965): each carries the RETIRING banner, and a file
# may only shrink. Raising a ceiling is a reviewed decision to change dead code; prefer
# fixing the batch pipeline, which serves every sync upload.
RETIRING_LINE_CEILINGS: dict[str, int] = {
    # Plan C C11 (Wave A2): the verbatim segment-core closure moved out of the deleted
    # utils/sync/pipeline.py (4,087 lines); A3 deletes it with the cap-hold rehome.
    # SCA-10339: +3 lines (import + 2-line recording-source settle) mirrored from enrich_conversation, which
    # test_enrichment_callback_parity requires to stay identical; the net is 1753 against the 1750 base.
    'utils.sync.legacy_segment_core': 1753,
    # Plan C C11 (Wave A2): the neutral frame-map helpers moved to utils/capture/frame_maps.py.
    'utils.sync.wal_audio_coverage': 341,
    'utils.sync.wal_audio_coverage_metrics': 37,
    'utils.sync.safety_wal_coverage': 373,
    'utils.sync.safety_wal_metrics': 36,
}
RETIRING_BANNER = '# RETIRING: legacy sync is dark in production'

EXCLUDED_TOP_DIRS = SCOPE_EXCLUDED_TOP_DIRS
# Local environments and caches (``.venv``, ``.openapi-venv``, ...) are not first-party code.
EXCLUDED_PARTS = SCOPE_EXCLUDED_PARTS
EXCLUDED_PREFIXES = SCOPE_EXCLUDED_PREFIXES
EXCLUDED_FILES = SCOPE_EXCLUDED_FILES


def _module_path(module: str) -> str:
    return module.replace('.', '/') + '.py'


def _module_name(relative: str) -> str:
    parts = relative[: -len('.py')].split('/')
    if parts[-1] == '__init__':
        parts = parts[:-1]
    return '.'.join(parts)


def _in_scope(relative: str) -> bool:
    parts = relative.split('/')
    if parts[0] in EXCLUDED_TOP_DIRS or any(part.startswith('.') or part in EXCLUDED_PARTS for part in parts):
        return False
    if relative.startswith(EXCLUDED_PREFIXES) or relative in EXCLUDED_FILES:
        return False
    return _module_name(relative) not in RETIRING_MODULES


def _resolve_from(node: ast.ImportFrom, importer: str) -> str | None:
    if not node.level:
        return node.module
    package = _module_name(importer).split('.')
    if not importer.endswith('__init__.py'):
        package = package[:-1]
    if node.level > 1:
        package = package[: len(package) - (node.level - 1)]
    return '.'.join([*package, *([node.module] if node.module else [])]) or None


def _retiring(candidate: str | None) -> str | None:
    if not candidate:
        return None
    for module in RETIRING_MODULES:
        if candidate == module or candidate.startswith(module + '.'):
            return module
    return None


def _resolve_relative_import_module(name: str, package: str) -> str | None:
    """Resolve ``importlib.import_module('.pipeline', package='utils.sync')``.

    Mirrors the interpreter's rule: each leading dot beyond the first removes
    one trailing component from ``package``. Returns None for names that
    cannot resolve (empty package or too many dots).
    """
    dots = len(name) - len(name.lstrip('.'))
    if not dots:
        return name
    if not package:
        return None
    parts = package.split('.')
    if len(parts) < dots:
        return None
    if dots > 1:
        parts = parts[: -(dots - 1)]
    rest = name[dots:]
    return '.'.join([*parts, rest]) if rest else '.'.join(parts)


_RETIRING_LEAVES = tuple(module.rpartition('.')[2] for module in RETIRING_MODULES)


def _can_name_retiring_module(source: str) -> bool:
    """False only when no import in ``source`` can resolve to a retiring module.

    Every static import form spells the module's last component as one
    identifier, and Python compares identifiers after NFKC normalization. Only
    a dynamic import can assemble the name from string pieces, so any source
    that mentions ``import_module`` is always parsed.
    """
    text = source if source.isascii() else unicodedata.normalize('NFKC', source)
    return 'import_module' in text or any(leaf in text for leaf in _RETIRING_LEAVES)


def imported_retiring_modules(source: str, importer: str) -> set[str]:
    found: set[str] = set()
    # Parsing and walking every backend module costs ~30s; few can hold an edge.
    if not _can_name_retiring_module(source):
        return found
    tree = ast.parse(source, filename=importer)
    # Only calls proven to reference importlib.import_module count: attribute
    # receivers bound by ``import importlib [as imp]`` and bare names bound by
    # ``from importlib import import_module [as load]``. An unrelated
    # ``obj.import_module(...)`` or a local function named import_module is
    # not a dynamic import of the retiring modules.
    importlib_names = {'importlib'}
    import_module_names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            importlib_names.update(alias.asname or 'importlib' for alias in node.names if alias.name == 'importlib')
        elif isinstance(node, ast.ImportFrom) and node.module == 'importlib':
            import_module_names.update(
                alias.asname or 'import_module' for alias in node.names if alias.name == 'import_module'
            )
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found.update(m for m in (_retiring(alias.name) for alias in node.names) if m)
        elif isinstance(node, ast.ImportFrom):
            base = _resolve_from(node, importer)
            module = _retiring(base)
            if module:
                found.add(module)
                continue
            for alias in node.names:
                module = _retiring(f'{base}.{alias.name}' if base else alias.name)
                if module:
                    found.add(module)
        elif isinstance(node, ast.Call):
            proven = (
                isinstance(node.func, ast.Attribute)
                and node.func.attr == 'import_module'
                and isinstance(node.func.value, ast.Name)
                and node.func.value.id in importlib_names
            ) or (isinstance(node.func, ast.Name) and node.func.id in import_module_names)
            if not proven:
                continue
            name_arg = next(
                (keyword.value for keyword in node.keywords if keyword.arg == 'name'),
                node.args[0] if node.args else None,
            )
            package_arg = next(
                (keyword.value for keyword in node.keywords if keyword.arg == 'package'),
                node.args[1] if len(node.args) > 1 else None,
            )
            if not (isinstance(name_arg, ast.Constant) and isinstance(name_arg.value, str)):
                continue
            module_name: str | None = name_arg.value
            if module_name.startswith('.'):
                module_name = (
                    _resolve_relative_import_module(module_name, package_arg.value)
                    if isinstance(package_arg, ast.Constant) and isinstance(package_arg.value, str)
                    else None
                )
            module = _retiring(module_name)
            if module:
                found.add(module)
    return found


def current_edges() -> dict[str, set[str]]:
    edges: dict[str, set[str]] = {module: set() for module in RETIRING_MODULES}
    for root, dirs, files in os.walk(BACKEND_DIR):
        # Prune environments/caches before descending; _in_scope stays the authority.
        dirs[:] = sorted(d for d in dirs if not d.startswith('.') and d not in EXCLUDED_PARTS)
        for name in sorted(files):
            if not name.endswith('.py'):
                continue
            path = Path(root) / name
            relative = path.relative_to(BACKEND_DIR).as_posix()
            if not _in_scope(relative):
                continue
            for module in imported_retiring_modules(path.read_text(encoding='utf-8'), relative):
                edges[module].add(relative)
    return edges


def load_baseline() -> dict[str, dict[str, str]]:
    data = json.loads(BASELINE_PATH.read_text(encoding='utf-8'))
    return {module: dict(entry.get('importers', {})) for module, entry in data['modules'].items()}


def write_baseline() -> None:
    previous = load_baseline() if BASELINE_PATH.exists() else {}
    edges = current_edges()
    data = {
        'description': (
            'Frozen importers of legacy sync modules scheduled for retirement (plan C class (a)). '
            'May only shrink. Owned by tests/unit/test_sync_legacy_import_ratchet.py.'
        ),
        'modules': {
            module: {
                'retire_in': RETIRING_MODULES[module],
                'importers': {
                    importer: previous.get(module, {}).get(importer, UNREVIEWED) for importer in sorted(edges[module])
                },
            }
            for module in sorted(RETIRING_MODULES)
        },
    }
    BASELINE_PATH.write_text(json.dumps(data, indent=2, sort_keys=False) + '\n', encoding='utf-8')


def _without_runtime_env_removals(relative: str, source: str) -> str:
    service_indent = {
        'deploy/runtime_env.yaml': 10,
        'deploy/runtime_env/prod.overlay.yaml': 8,
    }.get(relative)
    if service_indent is None:
        return source
    # Compose emits indentless service-level removal lists. The prod overlay
    # can interleave comments with entries, so keep the comments in the scan.
    indent = ' ' * service_indent
    removal = re.compile(rf'{indent}- [A-Z0-9_]+')
    in_removals = False
    kept = []
    for line in source.splitlines(keepends=True):
        if in_removals and removal.fullmatch(line.rstrip()):
            continue
        if line.strip() and not line.lstrip().startswith('#'):
            in_removals = line.rstrip() == f'{indent}forbidden_env:'
        kept.append(line)
    return ''.join(kept)


@pytest.fixture(scope='module')
def deleted_artifact_references():
    """Permanent-dark cleanup: keep retired env/config/imports out of the backend.

    Documentation and history are the audit trail. Construct the retired names
    so this guard is subject to its own scan. Lane reason strings and the dark
    mode's historical enum are not module references.
    """
    module = 'utils.sync.' + 'legacy_' + 'fresh'
    module_path = _module_path(module)
    needles = ('SYNC_LEGACY_' + 'FRESH', module, module_path)
    assert not (BACKEND_DIR / module_path).exists()
    found = []
    for root, dirs, files in os.walk(BACKEND_DIR):
        dirs[:] = sorted(
            d for d in dirs if not d.startswith('.') and d not in EXCLUDED_PARTS and d not in {'docs', 'history'}
        )
        for name in sorted(files):
            path = Path(root, name)
            if path.is_symlink():
                continue
            try:
                source = path.read_text(encoding='utf-8')
            except UnicodeDecodeError:
                continue
            relative = path.relative_to(BACKEND_DIR).as_posix()
            source = _without_runtime_env_removals(relative, source)
            if name == module_path.rsplit('/', 1)[1] or any(needle in source for needle in needles):
                found.append(relative)
            if name.endswith('.py') and module.rsplit('.', 1)[1] in source:
                tree = ast.parse(source, filename=relative)
                for node in ast.walk(tree):
                    if isinstance(node, ast.ImportFrom):
                        base = _resolve_from(node, relative)
                        if any(f'{base}.{alias.name}' == module for alias in node.names):
                            found.append(relative)
    # These root registries also declare deployment/flag names. Keep the same
    # retirement contract after pruning their stale classification exceptions.
    for relative in (
        'config/feature-flags.yaml',
        'config/deployment-setting-classification.json',
        'scripts/check_feature_flag_registry.py',
    ):
        source = (BACKEND_DIR.parent / relative).read_text(encoding='utf-8')
        if any(needle in source for needle in needles):
            found.append(relative)
    return sorted(set(found))


def test_deleted_legacy_sync_artifacts_stay_absent(deleted_artifact_references):
    assert not deleted_artifact_references, f'Retired legacy sync artifacts reintroduced: {deleted_artifact_references}'


@pytest.mark.parametrize(
    'path, indent, body, remains',
    [
        ('deploy/runtime_env.yaml', 10, 'forbidden_env:\n- {key}', False),
        ('deploy/runtime_env.yaml', 10, 'forbidden_env:\n- OTHER_KEY\nenv:\n- {key}', True),
        ('deploy/runtime_env.yaml', 10, 'env:\n  {key}: true', True),
        ('deploy/runtime_env/prod.overlay.yaml', 8, 'forbidden_env:\n# Remove on deploy.\n- {key}', False),
        ('deploy/runtime_env/prod.overlay.yaml', 8, 'other_list:\n- {key}', True),
        ('deploy/other.yaml', 10, 'forbidden_env:\n- {key}', True),
    ],
)
def test_only_runtime_manifest_removals_may_name_retired_env(path, indent, body, remains):
    key = 'SYNC_LEGACY_' + 'FRESH_ENABLED'
    source = ''.join(f'{" " * indent}{line}\n' for line in body.format(key=key).splitlines())
    assert (key in _without_runtime_env_removals(path, source)) is remains


def test_retiring_modules_exist():
    missing = [m for m in RETIRING_MODULES if not (BACKEND_DIR / _module_path(m)).is_file()]
    assert not missing, (
        f'retired legacy sync modules {missing} no longer exist: remove them from RETIRING_MODULES '
        'and the baseline (their importer lists must already be empty)'
    )


def test_retiring_modules_carry_the_retiring_banner():
    for module in RETIRING_MODULES:
        head = (BACKEND_DIR / _module_path(module)).read_text(encoding='utf-8').splitlines()[:12]
        assert RETIRING_BANNER in '\n'.join(head), f'{module}: add the RETIRING banner (SCA-2965)'


def test_retiring_modules_only_shrink():
    assert set(RETIRING_LINE_CEILINGS) == set(RETIRING_MODULES)
    for module, ceiling in RETIRING_LINE_CEILINGS.items():
        lines = len((BACKEND_DIR / _module_path(module)).read_text(encoding='utf-8').splitlines())
        assert lines <= ceiling, (
            f'{module} grew to {lines} lines (ceiling {ceiling}). Legacy sync is dark in production: '
            'fix the batch pipeline instead, or raise the ceiling here with a reviewed reason.'
        )


def test_baseline_covers_exactly_the_retiring_modules():
    assert sorted(load_baseline()) == sorted(RETIRING_MODULES)


def test_baseline_edges_are_reviewed():
    unreviewed = [
        f'{importer} -> {module}'
        for module, importers in load_baseline().items()
        for importer, why in importers.items()
        if not why.strip() or why.startswith('UNREVIEWED')
    ]
    assert not unreviewed, f'baseline edges need a reviewed "why": {unreviewed}'


@pytest.fixture(scope='module')
def edges() -> dict[str, set[str]]:
    # Parse the tree once per module, outside the per-test call budget.
    return current_edges()


def test_no_new_importers_of_retiring_legacy_sync_modules(edges):
    baseline = load_baseline()
    added = sorted(
        f'{importer} -> {module}'
        for module, importers in edges.items()
        for importer in importers - set(baseline.get(module, {}))
    )
    assert not added, (
        'New dependants on legacy sync modules scheduled for deletion (plan C). Use the batch pipeline or '
        f'shared sync infrastructure instead: {added}'
    )


def test_baseline_only_shrinks_stale_edges_are_removed(edges):
    stale = sorted(
        f'{importer} -> {module}'
        for module, importers in load_baseline().items()
        for importer in set(importers) - edges.get(module, set())
    )
    assert not stale, (
        'These baseline edges no longer exist; remove them so the ratchet stays tight '
        f'(python tests/unit/test_sync_legacy_import_ratchet.py --write): {stale}'
    )


@pytest.mark.parametrize(
    ('source', 'importer', 'expected'),
    [
        ('import utils.sync.legacy_segment_core', 'utils/x.py', {'utils.sync.legacy_segment_core'}),
        ('import utils.sync.legacy_segment_core as legacy', 'utils/x.py', {'utils.sync.legacy_segment_core'}),
        ('from utils.sync import legacy_segment_core, reprocess', 'utils/x.py', {'utils.sync.legacy_segment_core'}),
        ('from utils.sync.safety_wal_metrics import SEGMENTS_DEDUPED', 'utils/x.py', {'utils.sync.safety_wal_metrics'}),
        (
            'def f():\n    from utils.sync import safety_wal_metrics\n',
            'services/x.py',
            {'utils.sync.safety_wal_metrics'},
        ),
        ('from .safety_wal_metrics import x', 'utils/sync/other.py', {'utils.sync.safety_wal_metrics'}),
        ('from . import safety_wal_metrics', 'utils/sync/other.py', {'utils.sync.safety_wal_metrics'}),
        (
            'import importlib\nimportlib.import_module("utils.sync.safety_wal_metrics")',
            'utils/x.py',
            {'utils.sync.safety_wal_metrics'},
        ),
        (
            'import importlib\nimportlib.import_module(name="utils.sync.safety_wal_metrics")',
            'utils/x.py',
            {'utils.sync.safety_wal_metrics'},
        ),
        (
            'from importlib import import_module as load\nload("utils.sync.safety_wal_metrics")',
            'utils/x.py',
            {'utils.sync.safety_wal_metrics'},
        ),
        (
            'from importlib import import_module as load\nload(name="utils.sync.safety_wal_metrics")',
            'utils/x.py',
            {'utils.sync.safety_wal_metrics'},
        ),
        (
            'import importlib as imp\nimp.import_module("utils.sync.safety_wal_metrics")',
            'utils/x.py',
            {'utils.sync.safety_wal_metrics'},
        ),
        # Relative targets resolve against the literal package argument.
        (
            'import importlib\nimportlib.import_module(".legacy_segment_core", package="utils.sync")',
            'utils/x.py',
            {'utils.sync.legacy_segment_core'},
        ),
        (
            'import importlib\nimportlib.import_module(".legacy_segment_core", "utils.sync")',
            'utils/x.py',
            {'utils.sync.legacy_segment_core'},
        ),
        (
            'import importlib\nimportlib.import_module("..wal_audio_coverage", package="utils.sync.legacy_segment_core")',
            'utils/x.py',
            {'utils.sync.wal_audio_coverage'},
        ),
        # Relative name without a literal package cannot be resolved.
        ('import importlib\nimportlib.import_module(".legacy_segment_core")', 'utils/x.py', set()),
        # Unproven bindings are not importlib.import_module.
        ('from importlib import load  # not import_module\nload("utils.sync.safety_wal_metrics")', 'utils/x.py', set()),
        ('import load\nload("utils.sync.safety_wal_metrics")', 'utils/x.py', set()),
        ('obj.import_module("utils.sync.safety_wal_metrics")', 'utils/x.py', set()),
        ('def import_module(n):\n    return None\nimport_module("utils.sync.safety_wal_metrics")', 'utils/x.py', set()),
        ('importlib.import_module(name=name_variable)', 'utils/x.py', set()),
        ('from utils.sync import reprocess, assignment', 'utils/x.py', set()),
        ('from utils.sync.pipeline_v2 import x', 'utils/x.py', set()),
        ('import database.sync_ledger', 'utils/x.py', set()),
    ],
)
def test_import_detection(source, importer, expected):
    assert imported_retiring_modules(source, importer) == expected


@pytest.mark.parametrize(
    ('relative', 'scoped'),
    [
        ('utils/batch_pipeline/enrichment.py', True),
        ('testing/pipeline_sim/x.py', True),
        # Surviving utils/sync modules are scanned: their legacy edges are the
        # ones the C10/C11 deletion PRs must cut.
        ('utils/sync/cap_hold_recovery.py', True),
        ('utils/sync/recording_lineage.py', True),
        ('utils/sync/reprocess.py', True),  # class (b) survivor: scanned, zero edges today
        ('routers/sync.py', False),
        ('utils/sync/legacy_segment_core.py', False),
        ('tests/unit/test_x.py', False),
        ('.openapi-venv/lib/python3.11/site-packages/aenum/_py2.py', False),
        ('venv/lib/x.py', False),
    ],
)
def test_importer_scope(relative, scoped):
    assert _in_scope(relative) is scoped


@pytest.mark.parametrize(
    ('path', 'selects'),
    [
        # Any importer in the ratchet's scope selects the ratchet, even when
        # its AREA_TESTS mapping has no test_sync_* glob (utils/apps).
        ('backend/utils/apps/app_loader.py', True),
        ('backend/utils/other/storage.py', True),
        ('backend/database/sync_jobs.py', True),
        ('backend/testing/pipeline_sim/sim.py', True),
        ('backend/scripts/repair_sync_redrive.py', True),
        ('backend/main.py', True),
        # The ratchet's own excluded scopes stay narrow.
        ('backend/tests/unit/test_x.py', False),
        # Retiring modules and routers/sync.py never add edges, but selecting
        # the ratchet on their edits is the safe superset (they also select
        # test_sync_* via AREA_TESTS).
        ('backend/utils/sync/pipeline.py', True),
        ('backend/routers/sync.py', False),
        # Not Python source: cannot add an import edge.
        ('backend/utils/apps/README.md', False),
    ],
)
def test_ratchet_selects_for_every_scoped_importer(path, selects):
    assert is_sync_legacy_ratchet_path(path) is selects


def test_selection_scope_is_the_ratchet_scope():
    """The selector predicate must be a superset of the ratchet's importer
    scope: every ``_in_scope`` path must select the ratchet, and the shared
    exclusion constants cannot drift apart."""
    assert SCOPE_EXCLUDED_TOP_DIRS == {'tests'}
    assert SCOPE_EXCLUDED_PREFIXES == ()
    assert SCOPE_EXCLUDED_FILES == {'routers/sync.py'}
    for relative in _all_source_paths():
        if _in_scope(relative):
            assert is_sync_legacy_ratchet_path(relative), relative


def _all_source_paths():
    for root, dirs, files in os.walk(BACKEND_DIR):
        dirs[:] = sorted(d for d in dirs if not d.startswith('.') and d not in EXCLUDED_PARTS)
        for name in sorted(files):
            if name.endswith('.py'):
                yield Path(root, name).relative_to(BACKEND_DIR).as_posix()


if __name__ == '__main__':
    if sys.argv[1:] == ['--write']:
        write_baseline()
        print(f'wrote {BASELINE_PATH.relative_to(BACKEND_DIR)}')
    else:
        raise SystemExit('usage: python tests/unit/test_sync_legacy_import_ratchet.py --write')
