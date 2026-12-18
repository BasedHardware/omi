"""New batch/sync Prometheus metrics must survive the sync-family GMP scrape allowlist.

Cloud Run GMP scrapes each service through a ``RunMonitoring`` profile whose
``metricRelabeling`` ``action: keep`` regex drops every series it does not name. Three
times a new metric shipped, had no production series, and the readback found nothing:

- 677ea960cc6 (pre-fix tree f3bd102d065): ``omi_batch_admission_vocabulary_total`` fell
  outside ``cloud_run_gmp_backend_integration.yaml``'s keep regex.
- 17cdad66a14 (#26329): the v3 audio purge counter was missing from the sync profile.
- 3beb9a83a68 (#25145): projection finish guard counters were missing from the sync scrape.

Every ``Counter``/``Gauge``/``Histogram``/``Summary`` defined under ``utils/batch_pipeline``
and ``utils/sync`` must therefore be kept (keep and drop rules applied in order) by at least
one sync-family profile: ``cloud_run_gmp_backend_integration.yaml``,
``cloud_run_gmp_backend_sync.yaml`` or ``cloud_run_gmp_sync.yaml``. The backend sidecar
profile keeps ``omi_.*`` wholesale, so it cannot vouch for a metric the sync family serves.

``BASELINE`` lists the 41 metrics no sync-family profile kept on origin/main 2026-12-18:
38 kept only by the backend sidecar (fine if only backend emits them, otherwise silently
missing from a sync-family service) and three with no ``omi_`` prefix that every profile
drops. Classify an entry by adding it to the emitting service's keep regex, deleting the
metric, or moving a backend-only metric out of these packages, then remove it here. The
list may only shrink: an entry that is now kept, or no longer defined, fails as stale.
"""

from __future__ import annotations

import argparse
import ast
import re
import sys
from dataclasses import dataclass
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
METRIC_PACKAGES = ('backend/utils/batch_pipeline', 'backend/utils/sync')
SYNC_FAMILY_PROFILES = (
    'backend/deploy/cloud_run_gmp_backend_integration.yaml',
    'backend/deploy/cloud_run_gmp_backend_sync.yaml',
    'backend/deploy/cloud_run_gmp_sync.yaml',
)
KINDS = frozenset({'Counter', 'Gauge', 'Histogram', 'Summary'})

# Kept only by the backend sidecar profile on origin/main 2026-12-18 (see module docstring).
BASELINE = frozenset(
    {
        'omi_batch_allowance_auto_grace_total',
        'omi_batch_artifact_missing_total',
        'omi_batch_idle_backlog_billed_seconds_total',
        'omi_batch_idle_backlog_churn_skipped_total',
        'omi_batch_idle_backlog_clock_wait_total',
        'omi_batch_idle_backlog_promoted_total',
        'omi_batch_projection_obligation_observed_at_seconds',
        'omi_batch_projection_obligation_oldest_age_seconds',
        'omi_batch_record_barrier_aged_total',
        'omi_batch_record_barrier_refusals_total',
        'omi_batch_recovery_second_provider_total',
        'omi_batch_result_protocol_refused_total',
        'omi_batch_rollout_completed_units_total',
        'omi_cap_hold_reservations_released_total',
        'omi_episode_survivor_refreshes_total',
        'omi_idle_backlog_first_open_total',
        'omi_playback_artifacts_total',
        'omi_playback_build_seconds',
        'omi_playback_demand_to_ready_seconds',
        'omi_record_audio_partial_reruns_total',
        'omi_record_gap_fill_total',
        'omi_record_retained_ack_total',
        'omi_record_seal_age_seconds',
        'omi_record_seal_attempts',
        'omi_record_seal_backlog',
        'omi_record_seal_invalid_clock_rows',
        'omi_record_seal_invalid_jobs',
        'omi_record_seal_oldest_age_seconds',
        'omi_record_seal_orphan_parked_total',
        'omi_record_seal_refreshed_at_seconds',
        'omi_record_seal_sealed',
        'omi_record_wal_settle_shadow_fetch_bytes_total',
        'omi_record_wal_settle_shadow_seconds_total',
        'omi_record_wal_settle_shadow_skipped_total',
        'omi_record_wal_settle_shadow_total',
        'omi_repeat_work_features_total',
        'omi_repeat_work_finalizations_total',
        'omi_repeat_work_llm_calls_total',
        # Dropped by every Cloud Run profile, sidecar included: no omi_ prefix (pre-existing).
        'sync_safety_wal_audio_bytes_not_stored',
        'sync_safety_wal_seconds_skipped',
        'sync_safety_wal_segments_deduped',
    }
)


@dataclass(frozen=True)
class Metric:
    path: str
    line: int
    kind: str
    name: str

    def series(self) -> tuple[str, ...]:
        """Sample names prometheus_client exposes (``_created`` omitted)."""
        if self.kind == 'Counter':
            return (self.name if self.name.endswith('_total') else f'{self.name}_total',)
        if self.kind == 'Gauge':
            return (self.name,)
        if self.kind == 'Histogram':
            return (f'{self.name}_bucket', f'{self.name}_count', f'{self.name}_sum')
        return (f'{self.name}_count', f'{self.name}_sum')


Rules = list[tuple[str, re.Pattern[str]]]


def profile_rules(text: str) -> Rules:
    """``__name__`` keep/drop rules of a RunMonitoring profile, in order."""
    rules: Rules = []
    document = yaml.safe_load(text)
    for endpoint in document['spec']['endpoints']:
        for rule in endpoint.get('metricRelabeling') or []:
            if rule.get('action') in {'keep', 'drop'} and rule.get('sourceLabels') == ['__name__']:
                rules.append((rule['action'], re.compile(str(rule['regex']))))
    return rules


def kept(rules: Rules, sample: str) -> bool:
    for action, regex in rules:
        matched = regex.fullmatch(sample) is not None
        if (action == 'keep' and not matched) or (action == 'drop' and matched):
            return False
    return True


class _Module:
    """Resolve metric constructors and their names in one module by folding string constants.

    Names may be literals, ``PREFIX + 'x'``, f-strings, module or function-local string
    constants, a constant of another backend module (``contracts.METRIC_X``), or the
    parameter of a helper that builds the metric (``_counter('name', ...)``).
    """

    def __init__(self, root: Path, source: str, path: str) -> None:
        self.root, self.path = root, path
        self.tree = ast.parse(source)
        self.kinds: dict[str, str] = {}
        self.prom_modules: set[str] = set()
        self.module_aliases: dict[str, str] = {}
        self.imported_constants: dict[str, tuple[str, str]] = {}
        for node in ast.walk(self.tree):
            if isinstance(node, ast.ImportFrom) and node.module:
                for alias in node.names:
                    local = alias.asname or alias.name
                    if node.module == 'prometheus_client' and alias.name in KINDS:
                        self.kinds[local] = alias.name
                    elif node.module != 'prometheus_client':
                        self.module_aliases[local] = f'{node.module}.{alias.name}'
                        self.imported_constants[local] = (node.module, alias.name)
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name == 'prometheus_client':
                        self.prom_modules.add(alias.asname or alias.name)
                    elif alias.asname:
                        self.module_aliases[alias.asname] = alias.name
        self.constants: dict[str, str] = {}
        self.constants = _string_assignments(self.tree.body, {}, self)

    def kind(self, func: ast.AST) -> str | None:
        if isinstance(func, ast.Name):
            return self.kinds.get(func.id)
        if (
            isinstance(func, ast.Attribute)
            and func.attr in KINDS
            and isinstance(func.value, ast.Name)
            and func.value.id in self.prom_modules
        ):
            return func.attr
        return None

    def external(self, module: str, name: str) -> str | None:
        file = self.root / 'backend' / (module.replace('.', '/') + '.py')
        if not file.is_file():
            return None
        tree = ast.parse(file.read_text(encoding='utf-8'))
        return _string_assignments(tree.body, {}, None).get(name)

    def fold(self, node: ast.AST | None, env: dict[str, str]) -> str | None:
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            return node.value
        if isinstance(node, ast.Name):
            if node.id in env:
                return env[node.id]
            if node.id in self.constants:
                return self.constants[node.id]
            if node.id in self.imported_constants:
                return self.external(*self.imported_constants[node.id])
            return None
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
            module = self.module_aliases.get(node.value.id)
            return self.external(module, node.attr) if module else None
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
            left, right = self.fold(node.left, env), self.fold(node.right, env)
            return left + right if left is not None and right is not None else None
        if isinstance(node, ast.JoinedStr):
            parts = []
            for value in node.values:
                part = self.fold(value.value if isinstance(value, ast.FormattedValue) else value, env)
                if part is None:
                    return None
                parts.append(part)
            return ''.join(parts)
        return None


def _string_assignments(body: list[ast.stmt], env: dict[str, str], module: '_Module | None') -> dict[str, str]:
    """Simple ``NAME = <string expression>`` assignments of one scope, in order."""
    found = dict(env)
    for node in body:
        target, value = None, None
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            target, value = node.targets[0].id, node.value
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            target, value = node.target.id, node.value
        if target is None or value is None:
            continue
        if module is None:
            folded = value.value if isinstance(value, ast.Constant) and isinstance(value.value, str) else None
        else:
            folded = module.fold(value, found)
        if folded is not None:
            found[target] = folded
    return found


def _name_arg(call: ast.Call) -> ast.AST | None:
    if call.args:
        return call.args[0]
    return next((kw.value for kw in call.keywords if kw.arg == 'name'), None)


def _scopes(node: ast.AST):
    """Yield every function definition with its enclosing function chain."""

    def visit(current: ast.AST, chain: tuple[ast.AST, ...]):
        for child in ast.iter_child_nodes(current):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
                yield child, chain
                yield from visit(child, chain + (child,))
            else:
                yield from visit(child, chain)

    yield from visit(node, ())


def _own_calls(scope: ast.AST):
    """Calls in ``scope`` that are not inside a nested function."""
    stack = list(ast.iter_child_nodes(scope))
    while stack:
        node = stack.pop()
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
            continue
        if isinstance(node, ast.Call):
            yield node
        stack.extend(ast.iter_child_nodes(node))


def metrics(source: str, path: str, root: Path = REPO_ROOT) -> tuple[list[Metric], list[str]]:
    """Metric definitions in one module, and definitions whose name cannot be resolved."""
    module = _Module(root, source, path)
    if not module.kinds and not module.prom_modules:
        return [], []
    scopes = [(module.tree, ())] + list(_scopes(module.tree))
    envs: dict[int, dict[str, str]] = {id(module.tree): module.constants}
    wrappers: dict[str, tuple[str, ast.AST, list[str], ast.AST, dict[str, str]]] = {}
    for scope, chain in scopes[1:]:
        parent = envs[id(chain[-1])] if chain else module.constants
        body = scope.body if isinstance(scope.body, list) else []
        envs[id(scope)] = _string_assignments(body, parent, module)
        params = [arg.arg for arg in scope.args.args if arg.arg not in {'self', 'cls'}]
        for call in _own_calls(scope):
            kind = module.kind(call.func)
            arg = _name_arg(call)
            if kind and arg is not None and module.fold(arg, envs[id(scope)]) is None:
                names = {n.id for n in ast.walk(arg) if isinstance(n, ast.Name)}
                if names & set(params) and isinstance(scope, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    wrappers[scope.name] = (kind, scope, params, arg, envs[id(scope)])
    found: list[Metric] = []
    unresolved: list[str] = []
    for scope, _chain in scopes:
        env = envs[id(scope)]
        for call in _own_calls(scope):
            kind = module.kind(call.func)
            name = None
            if kind:
                if any(wrapper[1] is scope for wrapper in wrappers.values()):
                    continue  # the helper's own constructor; its call sites carry the name
                name = module.fold(_name_arg(call), env)
            elif isinstance(call.func, ast.Name) and call.func.id in wrappers:
                kind, _, params, name_expr, wrapper_env = wrappers[call.func.id]
                bound = dict(wrapper_env)
                for param, value in zip(params, call.args):
                    folded = module.fold(value, env)
                    if folded is not None:
                        bound[param] = folded
                for keyword in call.keywords:
                    folded = module.fold(keyword.value, env)
                    if keyword.arg in params and folded is not None:
                        bound[keyword.arg] = folded
                name = module.fold(name_expr, bound)
            else:
                continue
            if name is None or any(kw.arg in {'namespace', 'subsystem', 'unit'} for kw in call.keywords):
                unresolved.append(
                    f'{path}:{call.lineno}: {kind} name cannot be resolved to a string; this check cannot see it'
                )
                continue
            found.append(Metric(path, call.lineno, kind, name))
    return found, unresolved


def findings(defined: list[Metric], profiles: dict[str, Rules], baseline=BASELINE) -> list[str]:
    problems = []
    names = {metric.name for metric in defined}
    unkept = set()
    for metric in defined:
        if any(all(kept(rules, sample) for sample in metric.series()) for rules in profiles.values()):
            continue
        unkept.add(metric.name)
        if metric.name not in baseline:
            problems.append(
                f'{metric.path}:{metric.line}: {metric.kind} {metric.name!r} is dropped by every sync-family '
                f'GMP profile ({", ".join(Path(p).name for p in profiles)}); add it to the keep regex of '
                'the service that emits it'
            )
    for name in sorted(baseline - unkept):
        reason = 'is now kept' if name in names else 'is no longer defined'
        problems.append(f'backend/scripts/check_prometheus_gmp_keep.py: BASELINE entry {name!r} {reason}; remove it')
    return problems


def run(root: Path) -> list[str]:
    profiles = {path: profile_rules((root / path).read_text(encoding='utf-8')) for path in SYNC_FAMILY_PROFILES}
    defined: list[Metric] = []
    problems: list[str] = []
    for package in METRIC_PACKAGES:
        for file in sorted((root / package).rglob('*.py')):
            source = file.read_text(encoding='utf-8')
            if 'prometheus_client' not in source:
                continue
            found, unresolved = metrics(source, file.relative_to(root).as_posix(), root)
            defined.extend(found)
            problems.extend(unresolved)
    return problems + findings(defined, profiles)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--root', type=Path, default=REPO_ROOT, help='repository root to scan')
    args = parser.parse_args(argv)
    problems = run(args.root)
    for problem in problems:
        print(problem, file=sys.stderr)
    if problems:
        print(f'prometheus GMP keep: {len(problems)} problem(s)', file=sys.stderr)
        return 1
    print('prometheus GMP keep: ok')
    return 0


if __name__ == '__main__':
    sys.exit(main())
