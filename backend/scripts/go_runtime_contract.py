#!/usr/bin/env python3
"""Cross-plane Go runtime wiring contract: Python callers, workerd and the GPU worker agree on prod wiring.

Owns four invariants that per-plane checks cannot see, because each side is valid on its own. The Go
go-live surfaced the first three as runtime failures instead of red builds:

1. Workerd Workload Identity: when prod workerd can serve ``erase`` or ``intake`` (``values-prod.yaml``
   enables it, or the ``gcp_backend.yml`` release step wires its ``WORKERD_*_ENABLED`` variable), the
   chart must bind a Google service account (``firestoreServiceAccount``), or Firestore calls fail.
2. Workerd vendor keys: every key read in session_config.go and used to register a vendor in
   session_runtime.go must be mounted non-optionally in templates/deployment.yaml. Missing keys
   prevent workerd from starting with sessions enabled.
3. Python env parity: every ``GO_BATCH_*`` / ``GO_QUEUE_ERASE_*`` env read in the Python Go callers is
   declared for prod Cloud Run (rendered ``runtime_env.yaml`` from ``runtime_env/prod.overlay.yaml``,
   or a carried ``ops/live_only.yaml`` name), and every ``BATCH_PIPELINE_GO_COMPUTE_*`` read is
   declared by the ``batch-pipeline-worker`` chart.

4. Go kill switches: every ``ops_kill`` switch in ``config/feature-flags.yaml`` (and every ``sessionSwitch``
   and the record repair hold) that workerd or pushd reads can be set by that service's chart. For workerd the
   release preflight must admit it too. A switch the chart never renders cannot be flipped in an incident.
   listend is absent on purpose: its chart refuses the direct path that reads them.

Accepted violations live in ``backend/deploy/go_runtime_known_gaps.json`` (keys and tracking issues
only, never values). The ratchet runs both ways: a new violation fails, and so does a gap entry that
no longer occurs, so the PR that fixes a gap must delete its entry.

The check is hermetic: it parses checked-in files only (no Helm, network or GCP) and runs well under
a second.

    python backend/scripts/go_runtime_contract.py
"""

from __future__ import annotations

import ast
import functools
import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any, Iterator, Mapping

import yaml

ROOT = Path(__file__).resolve().parents[2]

KNOWN_GAPS = 'backend/deploy/go_runtime_known_gaps.json'

WORKERD_CHART = 'backend-go/deploy/workerd'
WORKERD_VALUES = f'{WORKERD_CHART}/values.yaml'
WORKERD_VALUES_PROD = f'{WORKERD_CHART}/values-prod.yaml'
WORKERD_DEPLOYMENT = f'{WORKERD_CHART}/templates/deployment.yaml'
WORKERD_SERVICE_ACCOUNT = f'{WORKERD_CHART}/templates/serviceaccount.yaml'
RELEASE_WORKFLOW = '.github/workflows/gcp_backend.yml'
SESSION_CONFIG = 'backend-go/cmd/workerd/session_config.go'
SESSION_RUNTIME = 'backend-go/cmd/workerd/session_runtime.go'
SESSION_ROUTES = 'backend-go/internal/session/session.go'

FLAG_REGISTRY = 'config/feature-flags.yaml'
# Go service -> (sources that read its environment, chart templates that set it).
GO_SWITCH_PLANES = {
    'workerd': (('backend-go/cmd/workerd/*.go',), f'{WORKERD_CHART}/templates/deployment.yaml'),
    'pushd': (
        ('backend-go/cmd/pushd/*.go', 'backend-go/cmd/internal/captureconfig/*.go'),
        'backend-go/deploy/pushd/templates/deployment.yaml',
    ),
}
# Not registered as ops_kill, but a service that reads the hold and cannot receive it seals held recordings.
CUSTODY_HOLDS = frozenset({'RECORD_REPAIR_HOLD_REVISION', 'RECORD_REPAIR_HOLD_MANIFEST_JSON'})

PYTHON_READERS = ('backend/config/go_batch.py', 'backend/services/users/go_queue_erase.py')
CLOUD_RUN_MANIFEST = 'backend/deploy/runtime_env.yaml'
CLOUD_RUN_LIVE_ONLY = 'backend/deploy/ops/live_only.yaml'
GPU_WORKER_CHART = 'backend/charts/batch-pipeline-worker'
GPU_WORKER_SOURCES = (f'{GPU_WORKER_CHART}/values.yaml', f'{GPU_WORKER_CHART}/prod_*.yaml')
GPU_WORKER_TEMPLATES = f'{GPU_WORKER_CHART}/templates/*'

# Every file the contract reads. The unit-test selector must select this contract's test for each of
# them (``tests/unit/test_go_runtime_contract.py`` enforces it), so the PR that fixes a gap fails on
# its stale entry instead of leaving main red.
INPUT_PATHS = (
    KNOWN_GAPS,
    WORKERD_VALUES,
    WORKERD_VALUES_PROD,
    WORKERD_DEPLOYMENT,
    WORKERD_SERVICE_ACCOUNT,
    RELEASE_WORKFLOW,
    SESSION_CONFIG,
    SESSION_RUNTIME,
    SESSION_ROUTES,
    *PYTHON_READERS,
    CLOUD_RUN_MANIFEST,
    CLOUD_RUN_LIVE_ONLY,
    *GPU_WORKER_SOURCES,
    GPU_WORKER_TEMPLATES,
    FLAG_REGISTRY,
    *(pattern for readers, _ in GO_SWITCH_PLANES.values() for pattern in readers),
    *(template for _, template in GO_SWITCH_PLANES.values()),
)

# Env prefix -> prod deploy target that must declare it.
CLOUD_RUN = 'cloud_run'
GPU_WORKER = 'batch-pipeline-worker'
ENV_TARGETS = (
    ('GO_BATCH_', CLOUD_RUN),
    ('GO_QUEUE_ERASE_', CLOUD_RUN),
    ('BATCH_PIPELINE_GO_COMPUTE_', GPU_WORKER),
)
WORKERD_PLANES = ('erase', 'intake')

ENV_NAME = re.compile(r'^[A-Z][A-Z0-9_]*$')
GSA_EMAIL = re.compile(r'^[a-z][a-z0-9-]{4,28}[a-z0-9]@[a-z][a-z0-9-]*\.iam\.gserviceaccount\.com$')
GAP_KEY = re.compile(r'^[a-z][a-z-]*\|[a-z_-]+\|[A-Za-z][A-Za-z0-9_]*$')
ISSUE_ID = re.compile(r'^SCA-[0-9]+$')
PR_REF = re.compile(r'^#[0-9]+$')

# libyaml is in the locked env; the pure-Python loader is the fallback.
_YAML_LOADER: Any = getattr(yaml, 'CSafeLoader', yaml.SafeLoader)


@functools.lru_cache(maxsize=32)
def _load_yaml(text: str) -> Any:
    return yaml.load(text, Loader=_YAML_LOADER)


@dataclass(frozen=True)
class Sources:
    """Read-only view of the repository, with per-path text overrides for mutation tests."""

    root: Path = ROOT
    overrides: Mapping[str, str | None] = field(default_factory=dict)

    def text(self, path: str) -> str | None:
        if path in self.overrides:
            return self.overrides[path]
        file = self.root / path
        return file.read_text(encoding='utf-8') if file.is_file() else None

    def glob(self, pattern: str) -> list[str]:
        on_disk = {p.relative_to(self.root).as_posix() for p in self.root.glob(pattern) if p.is_file()}
        overridden = {p for p in self.overrides if PurePosixPath(p).match(pattern)}
        return sorted(p for p in on_disk | overridden if self.text(p) is not None)


@dataclass(frozen=True)
class Gap:
    key: str
    issue: str
    why: str
    pr: str | None = None


@dataclass
class Report:
    violations: dict[str, str]
    unexpected: dict[str, str]
    stale: list[Gap]
    errors: list[str]

    @property
    def ok(self) -> bool:
        return not (self.unexpected or self.stale or self.errors)

    def lines(self) -> list[str]:
        out = [f'ERROR {message}' for message in self.errors]
        out += [f'VIOLATION {key}: {message}' for key, message in sorted(self.unexpected.items())]
        out += [
            f'STALE {gap.key} ({gap.issue}): no longer occurs; remove the resolved entry from {KNOWN_GAPS}'
            for gap in self.stale
        ]
        return out


# --------------------------------------------------------------------------------------------------
# Invariant 1: workerd Workload Identity.
# --------------------------------------------------------------------------------------------------


def _mapping(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def prod_workerd_planes(sources: Sources) -> list[str]:
    """Planes prod workerd can serve: enabled in values-prod, or wired by the prod release step."""
    values = _mapping(_load_yaml(sources.text(WORKERD_VALUES_PROD) or ''))
    workflow = sources.text(RELEASE_WORKFLOW) or ''
    planes = []
    for plane in WORKERD_PLANES:
        enabled = _mapping(values.get(plane)).get('enabled') is True
        wired = f'vars.WORKERD_{plane.upper()}_ENABLED' in workflow
        if enabled or wired:
            planes.append(plane)
    return planes


def check_workerd_identity(sources: Sources) -> dict[str, str]:
    violations: dict[str, str] = {}
    planes = prod_workerd_planes(sources)
    if not planes:
        return violations
    binding = sources.text(WORKERD_SERVICE_ACCOUNT) or ''
    if 'iam.gke.io/gcp-service-account' not in binding or '.Values.firestoreServiceAccount' not in binding:
        violations['workerd-gsa-binding|prod|firestoreServiceAccount'] = (
            f'{WORKERD_SERVICE_ACCOUNT} no longer annotates the KSA with firestoreServiceAccount; '
            'update this contract with the new Workload Identity binding'
        )
    defaults = _mapping(_load_yaml(sources.text(WORKERD_VALUES) or ''))
    prod = _mapping(_load_yaml(sources.text(WORKERD_VALUES_PROD) or ''))
    account = prod.get('firestoreServiceAccount', defaults.get('firestoreServiceAccount'))
    account = account.strip() if isinstance(account, str) else ''
    if not account:
        violations['workerd-gsa|prod|firestoreServiceAccount'] = (
            f'prod workerd serves {"/".join(planes)} but {WORKERD_VALUES_PROD} binds no firestoreServiceAccount; '
            'the pod runs as the node identity and its Firestore calls fail'
        )
    elif not GSA_EMAIL.match(account):
        violations['workerd-gsa-format|prod|firestoreServiceAccount'] = (
            f'{WORKERD_VALUES_PROD} firestoreServiceAccount is not a Google service account email'
        )
    return violations


# --------------------------------------------------------------------------------------------------
# Invariant 2: workerd vendor keys.
# --------------------------------------------------------------------------------------------------

_VENDOR_LOOKUP = re.compile(r'^\s*s\.(\w+), _ = lookup\("([A-Z][A-Z0-9_]*)"\)', re.MULTILINE)
_VENDOR_ROUTE = re.compile(r'^\s*vendors\[session\.(\w+)\] = \w+\.\w+\(s\.(\w+)', re.MULTILINE)
_ROUTE_CONST = re.compile(r'^\s*(\w+)\s+Route\s*=\s*"([^"]+)"', re.MULTILINE)
_RANGE_BLOCK = re.compile(
    r'\{\{-?\s*range\s+\$\w+\s*:=\s*list\s+((?:"[A-Z0-9_]+"\s*)+)-?\}\}(.*?)\{\{-?\s*end\s*-?\}\}', re.DOTALL
)
_ENV_ITEM_START = re.compile(r'^\s*-\s+(?:name:|\{name:)', re.MULTILINE)


def vendor_route_keys(sources: Sources) -> dict[str, str]:
    """Match vendor constructor arguments to the env lookups that populate sessionConfig."""
    lookups = dict(_VENDOR_LOOKUP.findall(sources.text(SESSION_CONFIG) or ''))
    routes = dict(_ROUTE_CONST.findall(sources.text(SESSION_ROUTES) or ''))
    keys: dict[str, str] = {}
    for const, field_name in _VENDOR_ROUTE.findall(sources.text(SESSION_RUNTIME) or ''):
        if field_name not in lookups:
            return {}  # Fail the scan even if other vendors still resolve.
        keys[lookups[field_name]] = routes.get(const, const.lower())
    return keys


def mounted_env(deployment: str) -> dict[str, bool]:
    """Container env name -> whether its secretKeyRef is ``optional: true``."""
    mounts: dict[str, bool] = {}
    for block in _RANGE_BLOCK.finditer(deployment):
        optional = bool(re.search(r'optional:\s*true\b', block.group(2)))
        for key in re.findall(r'"([A-Z0-9_]+)"', block.group(1)):
            mounts[key] = optional
    outside = _RANGE_BLOCK.sub('', deployment)
    starts = [m.start() for m in _ENV_ITEM_START.finditer(outside)] + [len(outside)]
    for begin, end in zip(starts, starts[1:]):
        item = outside[begin:end]
        name = re.match(r'\s*-\s+(?:name:|\{name:)\s*([A-Z][A-Z0-9_]*)\b', item)
        if name:
            mounts[name.group(1)] = bool(re.search(r'optional:\s*true\b', item))
    return mounts


def check_workerd_vendor_keys(sources: Sources) -> dict[str, str]:
    keys = vendor_route_keys(sources)
    if not keys:
        return {
            'workerd-vendor-scan|prod|sessionVendors': (
                f'could not trace vendor keys from {SESSION_RUNTIME} to {SESSION_CONFIG}; '
                'update this contract to the new vendor wiring'
            )
        }
    mounts = mounted_env(sources.text(WORKERD_DEPLOYMENT) or '')
    violations: dict[str, str] = {}
    for key, route in sorted(keys.items()):
        if key not in mounts:
            violations[f'workerd-vendor-key-unmounted|prod|{key}'] = (
                f'{WORKERD_DEPLOYMENT} never mounts {key}, so the {route} vendor route can never be enabled'
            )
        elif mounts[key]:
            violations[f'workerd-vendor-key-optional|prod|{key}'] = (
                f'{WORKERD_DEPLOYMENT} mounts {key} with optional: true; a missing Secret key '
                f'for {route} prevents session startup'
            )
    return violations


# --------------------------------------------------------------------------------------------------
# Invariant 3: Python -> deploy env parity.
# --------------------------------------------------------------------------------------------------


def _is_os_environ(node: ast.AST) -> bool:
    return isinstance(node, ast.Attribute) and node.attr == 'environ' and isinstance(node.value, ast.Name)


def python_env_reads(source: str) -> set[str]:
    """Literal env names read via ``os.getenv``, ``os.environ.get`` or ``os.environ[...]``."""
    reads: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        name: ast.AST | None = None
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.args:
            func = node.func
            getenv = func.attr == 'getenv' and isinstance(func.value, ast.Name) and func.value.id == 'os'
            environ_get = func.attr == 'get' and _is_os_environ(func.value)
            if getenv or environ_get:
                name = node.args[0]
        elif isinstance(node, ast.Subscript) and _is_os_environ(node.value):
            name = node.slice
        if isinstance(name, ast.Constant) and isinstance(name.value, str):
            reads.add(name.value)
    return reads


def _env_names(node: Any) -> Iterator[str]:
    if isinstance(node, dict):
        for key, value in node.items():
            if isinstance(key, str) and ENV_NAME.match(key):
                yield key
            yield from _env_names(value)
    elif isinstance(node, list):
        for item in node:
            if isinstance(item, str) and ENV_NAME.match(item):
                yield item
            else:
                yield from _env_names(item)


def cloud_run_declared(sources: Sources) -> set[str]:
    manifest = _mapping(_load_yaml(sources.text(CLOUD_RUN_MANIFEST) or ''))
    prod = _mapping(manifest.get('environments')).get('prod')
    live_only = _mapping(_mapping(_load_yaml(sources.text(CLOUD_RUN_LIVE_ONLY) or '')).get('prod'))
    carried = {key for section in live_only.values() for key in _mapping(section)}
    return set(_env_names(prod)) | carried


def gpu_worker_declared(sources: Sources) -> set[str]:
    """Env names explicitly wired into container env items in batch-pipeline-worker templates."""
    declared: set[str] = set()
    for path in sources.glob(GPU_WORKER_TEMPLATES):
        raw = sources.text(path) or ''
        stripped = re.sub(r'\{\{-?\s*/\*.*?\*/\s*-?\}\}', '', raw, flags=re.DOTALL)
        code = '\n'.join(line for line in stripped.splitlines() if not line.lstrip().startswith('#'))
        declared |= set(mounted_env(code))
    return declared


def check_python_env_parity(sources: Sources) -> dict[str, str]:
    violations: dict[str, str] = {}
    declared = {CLOUD_RUN: cloud_run_declared(sources), GPU_WORKER: gpu_worker_declared(sources)}
    where = {CLOUD_RUN: f'{CLOUD_RUN_MANIFEST} (prod) or {CLOUD_RUN_LIVE_ONLY}', GPU_WORKER: f'{GPU_WORKER_CHART}/'}
    for reader in PYTHON_READERS:
        text = sources.text(reader)
        reads = python_env_reads(text) if text is not None else set()
        go_reads = {name for name in reads if any(name.startswith(prefix) for prefix, _ in ENV_TARGETS)}
        if not go_reads:
            violations[f'go-env-scan|python|{PurePosixPath(reader).stem}'] = (
                f'{reader} has no literal Go env reads; update PYTHON_READERS to where they moved'
            )
            continue
        for name in sorted(go_reads):
            target = next(target for prefix, target in ENV_TARGETS if name.startswith(prefix))
            if name not in declared[target]:
                violations[f'go-env-undeclared|{target}|{name}'] = (
                    f'{reader} reads {name} but prod {target} never declares it in {where[target]}'
                )
    return violations


# --------------------------------------------------------------------------------------------------
# Invariant 4: Go kill switches can be flipped.
# --------------------------------------------------------------------------------------------------

_GO_ENV_NAME = re.compile(r'"([A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+)"')
_GO_SESSION_SWITCH = re.compile(r'\bsessionSwitch\(lookup, "([A-Z][A-Z0-9_]*)"\)')
_OFF_WORDS = re.compile(r'\$offWords\s*:=\s*dict\s+((?:"[A-Z0-9_]+"\s+"[a-z0-9]+"\s*)+)\}\}')
_PREFLIGHT_ENV = re.compile(r'\[\$worker\.env\[\]\.name\] - \[(.*?)\]', re.DOTALL)


def ops_kill_switches(sources: Sources) -> set[str]:
    rows = _mapping(_load_yaml(sources.text(FLAG_REGISTRY) or '')).get('flags') or []
    return {
        name
        for row in rows
        if row.get('kind') == 'env' and row.get('lifecycle') == 'ops_kill'
        for name in (row['key'], *row.get('aliases', ()))
    }


def go_switch_reads(sources: Sources, patterns: tuple[str, ...], registered: set[str]) -> set[str]:
    """Registered switches, custody holds and ``sessionSwitch`` names in non-test Go sources."""
    reads: set[str] = set()
    for path in (path for pattern in patterns for path in sources.glob(pattern)):
        if path.endswith('_test.go'):
            continue
        code = re.sub(r'^\s*//.*$', '', sources.text(path) or '', flags=re.MULTILINE)
        reads |= set(_GO_ENV_NAME.findall(code)) & (registered | CUSTODY_HOLDS)
        reads |= set(_GO_SESSION_SWITCH.findall(code))
    return reads


def chart_switches(template: str) -> set[str]:
    block = _OFF_WORDS.search(template)
    return set(mounted_env(template)) | (set(re.findall(r'"([A-Z0-9_]+)"', block.group(1))) if block else set())


def check_go_kill_switches(sources: Sources) -> dict[str, str]:
    registered = ops_kill_switches(sources)
    violations: dict[str, str] = {}
    for plane, (readers, template) in GO_SWITCH_PLANES.items():
        reads = go_switch_reads(sources, readers, registered)
        if not registered or not reads:
            violations[f'go-kill-switch-scan|{plane}|switches'] = (
                f'no kill switch read found for {plane}; update GO_SWITCH_PLANES or FLAG_REGISTRY to where they moved'
            )
            continue
        settable = chart_switches(sources.text(template) or '')
        for name in sorted(reads - settable):
            violations[f'go-kill-switch-unmounted|{plane}|{name}'] = (
                f'{plane} reads {name} but {template} never sets it, so turning it off there does nothing'
            )
        if plane != 'workerd':
            continue
        preflight = _PREFLIGHT_ENV.search(sources.text(RELEASE_WORKFLOW) or '')
        admitted = set(re.findall(r'"([A-Z0-9_]+)"', preflight.group(1))) if preflight else set()
        for name in sorted((reads & settable) - admitted):
            violations[f'go-kill-switch-refused|{plane}|{name}'] = (
                f'{template} can set {name} but the workerd install preflight in {RELEASE_WORKFLOW} refuses it'
            )
    return violations


# --------------------------------------------------------------------------------------------------
# Known gaps and evaluation.
# --------------------------------------------------------------------------------------------------

INVARIANTS = (check_workerd_identity, check_workerd_vendor_keys, check_python_env_parity, check_go_kill_switches)


def load_gaps(text: str | None) -> tuple[list[Gap], list[str]]:
    if text is None:
        return [], [f'{KNOWN_GAPS} is missing']
    try:
        data = json.loads(text)
    except json.JSONDecodeError as error:
        return [], [f'{KNOWN_GAPS} is not valid JSON: {error}']
    entries = data.get('gaps') if isinstance(data, dict) else None
    if not isinstance(entries, list):
        return [], [f'{KNOWN_GAPS} must be an object with a "gaps" list']
    gaps: list[Gap] = []
    errors: list[str] = []
    seen: set[str] = set()
    for index, entry in enumerate(entries):
        if not isinstance(entry, dict) or set(entry) - {'key', 'issue', 'pr', 'why'}:
            errors.append(f'gap #{index}: allowed fields are key, issue, pr, why')
            continue
        key, issue, why, pr = entry.get('key'), entry.get('issue'), entry.get('why'), entry.get('pr')
        if not isinstance(key, str) or not GAP_KEY.match(key):
            errors.append(f'gap #{index}: key must look like "kind|target|NAME" (names only, never values)')
        elif key in seen:
            errors.append(f'gap {key}: duplicate entry')
        if not isinstance(issue, str) or not ISSUE_ID.match(issue):
            errors.append(f'gap #{index}: issue must be a tracking issue id like SCA-1234')
        if pr is not None and (not isinstance(pr, str) or not PR_REF.match(pr)):
            errors.append(f'gap #{index}: pr must look like #1234')
        if not isinstance(why, str) or not why.strip():
            errors.append(f'gap #{index}: why must explain the accepted gap')
        if isinstance(key, str) and isinstance(issue, str) and isinstance(why, str):
            seen.add(key)
            gaps.append(Gap(key=key, issue=issue, why=why, pr=pr if isinstance(pr, str) else None))
    return gaps, errors


def evaluate(sources: Sources | None = None) -> dict[str, str]:
    sources = sources or Sources()
    violations: dict[str, str] = {}
    for invariant in INVARIANTS:
        violations.update(invariant(sources))
    return violations


def check(sources: Sources | None = None) -> Report:
    sources = sources or Sources()
    violations = evaluate(sources)
    gaps, errors = load_gaps(sources.text(KNOWN_GAPS))
    accepted = {gap.key for gap in gaps}
    return Report(
        violations=violations,
        unexpected={key: message for key, message in violations.items() if key not in accepted},
        stale=[gap for gap in gaps if gap.key not in violations],
        errors=errors,
    )


def main() -> int:
    report = check()
    for line in report.lines():
        print(line)
    accepted = len(report.violations) - len(report.unexpected)
    print(f'go runtime contract: {len(report.violations)} violation(s), {accepted} tracked in {KNOWN_GAPS}')
    return 0 if report.ok else 1


if __name__ == '__main__':
    sys.exit(main())
