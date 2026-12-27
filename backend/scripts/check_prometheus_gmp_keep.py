"""New batch/sync Prometheus metrics must survive the sync-family GMP scrape allowlist.

Cloud Run GMP scrapes each service through a ``RunMonitoring`` profile whose
``metricRelabeling`` buckets mark the union of metric names to keep before explicit drops. Three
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

A keep branch that another branch of the same profile already covers also fails: it changes
nothing in production and conflicts with every other PR that edits the same regex line.
``--check METRIC`` says whether a sample name is already kept before anyone edits a profile.
"""

from __future__ import annotations

import argparse
import ast
import functools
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


HELPER = '__tmp_omi_keep'
MAX_PROFILE_BYTES = 32_768
PROFILE_BUDGET = MAX_PROFILE_BYTES * 9 // 10


def effective_rules(rules: list[dict]) -> list[dict]:
    """Reduce the validated helper sequence to one name predicate followed by the original drops."""
    clear = {'action': 'labeldrop', 'regex': HELPER}
    keep = {'action': 'keep', 'sourceLabels': [HELPER], 'regex': '1'}
    if not rules or rules[0] != clear:
        raise ValueError(f'first rule must clear {HELPER} before matching exporter metrics')
    patterns = []
    for bucket in rules[1:]:
        if bucket.get('action') != 'replace':
            break
        regex = bucket.get('regex')
        if (
            not isinstance(regex, str)
            or not regex
            or bucket
            != {
                'action': 'replace',
                'sourceLabels': ['__name__'],
                'regex': regex,
                'targetLabel': HELPER,
                'replacement': '1',
            }
        ):
            raise ValueError(f'invalid {HELPER} metric prefix bucket')
        patterns.append(regex)
    end = 1 + len(patterns)
    if not patterns or rules[end : end + 2] != [keep, clear]:
        raise ValueError(f'expected metric prefix buckets, then keep and clear {HELPER}')
    drops = rules[end + 2 :]
    if any(rule.get('action') != 'drop' for rule in drops):
        raise ValueError(f'only drop rules may follow {HELPER} cleanup')
    return [{'action': 'keep', 'sourceLabels': ['__name__'], 'regex': '|'.join(patterns)}, *drops]


def keep_pattern(document: dict) -> str:
    return effective_rules(document['spec']['endpoints'][0]['metricRelabeling'])[0]['regex']


def profile_rules(text: str) -> Rules:
    """``__name__`` keep/drop rules of a RunMonitoring profile, in order."""
    rules: Rules = []
    document = yaml.safe_load(text)
    for endpoint in document['spec']['endpoints']:
        for rule in effective_rules(endpoint['metricRelabeling']):
            if rule.get('action') in {'keep', 'drop'} and rule.get('sourceLabels') == ['__name__']:
                rules.append((rule['action'], re.compile(str(rule['regex']))))
    return rules


def kept(rules: Rules, sample: str) -> bool:
    for action, regex in rules:
        matched = regex.fullmatch(sample) is not None
        if (action == 'keep' and not matched) or (action == 'drop' and matched):
            return False
    return True


PROMETHEUS_MODULES = frozenset(
    {'prometheus_client', 'prometheus_client.core', 'prometheus_client.metrics', 'prometheus_client.metrics_core'}
)
# Constructors and the sample family each exposes; ``*MetricFamily`` objects come from custom collectors.
CONSTRUCTORS = {kind: kind for kind in KINDS} | {f'{kind}MetricFamily': kind for kind in KINDS}
Names = set[str]
Env = dict[str, Names]


def _function_nodes(node: ast.AST):
    return isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda))


class _Module:
    """Resolve metric constructors and every name they can take in one module.

    Names fold from literals, ``+``, f-strings, conditionals, module or function-local string
    constants, constants of another backend module (``contracts.METRIC_X``), ``for`` loops over a
    literal or constant collection (``for name in METRICS``), and parameters of helpers or
    imported factory classes that build the metric (``_counter('name')``, ``PhaseMetrics(prefix)``).
    Constructors are recognised through prometheus_client imports and local subclasses of them.
    """

    def __init__(self, root: Path, source: str, path: str, *, follow_factories: bool = True) -> None:
        self.root, self.path = root, path
        self.tree = ast.parse(source)
        self.kinds: dict[str, str] = {}
        self.prom_modules: set[str] = set()
        self.module_aliases: dict[str, str] = {}
        self.imported: dict[str, tuple[str, str]] = {}
        for node in ast.walk(self.tree):
            if isinstance(node, ast.ImportFrom) and node.module:
                for alias in node.names:
                    local = alias.asname or alias.name
                    if node.module in PROMETHEUS_MODULES:
                        if alias.name in CONSTRUCTORS:
                            self.kinds[local] = CONSTRUCTORS[alias.name]
                    else:
                        self.module_aliases[local] = f'{node.module}.{alias.name}'
                        self.imported[local] = (node.module, alias.name)
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name in PROMETHEUS_MODULES:
                        self.prom_modules.add(alias.asname or alias.name)
                    elif alias.asname:
                        self.module_aliases[alias.asname] = alias.name
        classes = [node for node in ast.walk(self.tree) if isinstance(node, ast.ClassDef)]
        changed = bool(self.kinds) or bool(self.prom_modules)
        while changed:  # local subclasses of a metric class construct that kind
            changed = False
            for node in classes:
                if node.name not in self.kinds:
                    base = next((self.kind(b) for b in node.bases if self.kind(b)), None)
                    if base:
                        self.kinds[node.name] = base
                        changed = True
        self.constants: Env = {}
        self.constants = _assignments(self.tree.body, {}, self)
        self.factories: dict[str, list[tuple[str, ast.AST, list[str], Env]]] = {}
        if follow_factories:
            for local, (module, name) in self.imported.items():
                if not name[:1].isupper():
                    continue  # factories are classes
                built = _factory_class(root, module, name)
                if built:
                    self.factories[local] = built

    def kind(self, func: ast.AST) -> str | None:
        if isinstance(func, ast.Name):
            return self.kinds.get(func.id)
        if isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name) and func.value.id in self.prom_modules:
            return CONSTRUCTORS.get(func.attr)
        return None

    def external(self, module: str, name: str) -> Names | None:
        file = self.root / 'backend' / (module.replace('.', '/') + '.py')
        if not file.is_file():
            return None
        return _parsed_constants(file).get(name)

    def fold(self, node: ast.AST | None, env: Env) -> Names | None:
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            return {node.value}
        if isinstance(node, ast.Name):
            if node.id in env:
                return env[node.id]
            if node.id in self.constants:
                return self.constants[node.id]
            if node.id in self.imported:
                return self.external(*self.imported[node.id])
            return None
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
            module = self.module_aliases.get(node.value.id)
            return self.external(module, node.attr) if module else None
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
            left, right = self.fold(node.left, env), self.fold(node.right, env)
            return {a + b for a in left for b in right} if left is not None and right is not None else None
        if isinstance(node, ast.IfExp):
            body, orelse = self.fold(node.body, env), self.fold(node.orelse, env)
            return body | orelse if body is not None and orelse is not None else None
        if isinstance(node, ast.JoinedStr):
            parts: Names = {''}
            for value in node.values:
                part = self.fold(value.value if isinstance(value, ast.FormattedValue) else value, env)
                if part is None:
                    return None
                parts = {a + b for a in parts for b in part}
            return parts
        return None

    def iterated(self, node: ast.AST, env: Env, scope: ast.AST | None = None) -> Names | None:
        """String keys a loop over ``node`` yields: literal collections, module constant collections,
        and a dict local to ``scope`` built from literal keys (``d = {...}``, ``d.update(k=...)``,
        ``d['k'] = ...``)."""
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in {'items', 'keys'}:
            node = node.func.value
        if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
            values: Names = set()
            for elt in node.elts:
                if isinstance(elt, ast.Tuple) and elt.elts:  # ``for key, value in ((k, v), ...)``
                    elt = elt.elts[0]
                folded = self.fold(elt, env)
                if folded is None:
                    return None
                values |= folded
            return values
        if isinstance(node, ast.Dict):
            return self.iterated(ast.Tuple(elts=[k for k in node.keys if k is not None]), env)
        if isinstance(node, ast.Name) and scope is not None and scope is not self.tree:
            local = self._local_dict_keys(node.id, scope, env)
            if local is not None:
                return local
        if isinstance(node, ast.Name):
            for stmt in self.tree.body:
                if isinstance(stmt, ast.Assign) and any(
                    isinstance(t, ast.Name) and t.id == node.id for t in stmt.targets
                ):
                    if isinstance(stmt.value, (ast.Dict, ast.List, ast.Tuple, ast.Set)):
                        return self.iterated(stmt.value, env)
        return None

    def _local_dict_keys(self, name: str, scope: ast.AST, env: Env) -> Names | None:
        keys: Names = set()
        seeded = False
        for node in ast.walk(scope):
            if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == name for t in node.targets):
                if not isinstance(node.value, ast.Dict):
                    return None
                folded = self.iterated(node.value, env)
                if folded is None:
                    return None
                keys |= folded
                seeded = True
            elif isinstance(node, ast.Assign) and any(
                isinstance(t, ast.Subscript) and isinstance(t.value, ast.Name) and t.value.id == name
                for t in node.targets
            ):
                for target in node.targets:
                    folded = self.fold(target.slice, env) if isinstance(target, ast.Subscript) else None
                    if folded is None:
                        return None
                    keys |= folded
            elif (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == 'update'
                and isinstance(node.func.value, ast.Name)
                and node.func.value.id == name
            ):
                if node.args or any(kw.arg is None for kw in node.keywords):
                    return None
                keys |= {kw.arg for kw in node.keywords}
        return keys if seeded else None


def _assignments(body: list[ast.stmt], env: Env, module: '_Module | None') -> Env:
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
            folded = {value.value} if isinstance(value, ast.Constant) and isinstance(value.value, str) else None
        else:
            folded = module.fold(value, found)
        if folded is not None:
            found[target] = folded
    return found


@functools.lru_cache(maxsize=None)
def _parsed_constants(file: Path) -> Env:
    return _assignments(ast.parse(file.read_text(encoding='utf-8')).body, {}, None)


@functools.lru_cache(maxsize=None)
def _helper_module(root: Path, module: str) -> '_Module | None':
    file = root / 'backend' / (module.replace('.', '/') + '.py')
    if not file.is_file():
        return None
    source = file.read_text(encoding='utf-8')
    if 'prometheus_client' not in source:
        return None
    return _Module(root, source, file.relative_to(root).as_posix(), follow_factories=False)


@functools.lru_cache(maxsize=None)
def _factory_class(root: Path, module: str, name: str) -> list[tuple[str, ast.AST, list[str], Env]]:
    """Metrics an imported backend class builds in ``__init__`` from its parameters.

    ``gauge_factory: Callable = Gauge`` style parameters count as the default constructor.
    """
    helper = _helper_module(root, module)
    if helper is None:
        return []
    cls = next((n for n in helper.tree.body if isinstance(n, ast.ClassDef) and n.name == name), None)
    init = cls and next((n for n in cls.body if isinstance(n, ast.FunctionDef) and n.name == '__init__'), None)
    if init is None:
        return []
    args = init.args
    defaults = dict(zip([a.arg for a in args.args][len(args.args) - len(args.defaults) :], args.defaults))
    defaults |= {a.arg: d for a, d in zip(args.kwonlyargs, args.kw_defaults) if d is not None}
    params = [a.arg for a in args.args if a.arg != 'self']
    constructors = {param: helper.kind(default) for param, default in defaults.items() if helper.kind(default)}
    built = []
    for call, _loops in _own_calls(init):
        kind = helper.kind(call.func) or (isinstance(call.func, ast.Name) and constructors.get(call.func.id))
        arg = _name_arg(call)
        if kind and arg is not None and {n.id for n in ast.walk(arg) if isinstance(n, ast.Name)} & set(params):
            built.append((kind, arg, params, helper.constants))
    return built


def _name_arg(call: ast.Call) -> ast.AST | None:
    if call.args:
        return call.args[0]
    return next((kw.value for kw in call.keywords if kw.arg == 'name'), None)


def _scopes(node: ast.AST):
    """Yield every function definition with its enclosing function chain."""

    def visit(current: ast.AST, chain: tuple[ast.AST, ...]):
        for child in ast.iter_child_nodes(current):
            if _function_nodes(child):
                yield child, chain
                yield from visit(child, chain + (child,))
            else:
                yield from visit(child, chain)

    yield from visit(node, ())


def _own_calls(scope: ast.AST, loops: tuple[ast.AST, ...] = ()):
    """Calls in ``scope`` outside nested functions, with the loops and comprehensions enclosing each."""
    for child in ast.iter_child_nodes(scope):
        if _function_nodes(child):
            continue
        if isinstance(child, (ast.For, ast.AsyncFor)):
            inner = loops + (child,)
        elif isinstance(child, (ast.GeneratorExp, ast.ListComp, ast.SetComp, ast.DictComp)):
            inner = loops + tuple(child.generators)
        else:
            inner = loops
        if isinstance(child, ast.Call):
            yield child, loops
        yield from _own_calls(child, inner)


def _bind_args(module: '_Module', call: ast.Call, params: list[str], base: Env, env: Env) -> Env:
    bound = dict(base)
    for param, value in zip(params, call.args):
        folded = module.fold(value, env)
        if folded is not None:
            bound[param] = folded
    for keyword in call.keywords:
        folded = module.fold(keyword.value, env)
        if keyword.arg in params and folded is not None:
            bound[keyword.arg] = folded
    return bound


def metrics(source: str, path: str, root: Path = REPO_ROOT) -> tuple[list[Metric], list[str]]:
    """Metric definitions in one module, and definitions whose name cannot be resolved."""
    module = _Module(root, source, path)
    if not module.kinds and not module.prom_modules and not module.factories:
        return [], []
    scopes = [(module.tree, ())] + list(_scopes(module.tree))
    envs: dict[int, Env] = {id(module.tree): module.constants}
    wrappers: dict[str, tuple[str, ast.AST, list[str], ast.AST, Env]] = {}
    for scope, chain in scopes[1:]:
        parent = envs[id(chain[-1])] if chain else module.constants
        body = scope.body if isinstance(scope.body, list) else []
        envs[id(scope)] = _assignments(body, parent, module)
        params = [arg.arg for arg in scope.args.args if arg.arg not in {'self', 'cls'}]
        for call, _loops in _own_calls(scope):
            kind = module.kind(call.func)
            arg = _name_arg(call)
            if kind and arg is not None and module.fold(arg, envs[id(scope)]) is None:
                names = {n.id for n in ast.walk(arg) if isinstance(n, ast.Name)}
                if names & set(params) and isinstance(scope, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    wrappers[scope.name] = (kind, scope, params, arg, envs[id(scope)])
    wrapper_scopes = {id(wrapper[1]) for wrapper in wrappers.values()}
    found: list[Metric] = []
    unresolved: list[str] = []
    for scope, _chain in scopes:
        for call, loops in _own_calls(scope):
            env = dict(envs[id(scope)])
            for loop in loops:
                keys = module.iterated(loop.iter, env, scope)
                target = loop.target.elts[0] if isinstance(loop.target, ast.Tuple) else loop.target
                if keys is not None and isinstance(target, ast.Name):
                    env[target.id] = keys
            kind = module.kind(call.func)
            definitions: list[tuple[str, Names | None]] = []
            if kind:
                if id(scope) in wrapper_scopes:
                    continue  # the helper's own constructor; its call sites carry the name
                definitions.append((kind, module.fold(_name_arg(call), env)))
            elif isinstance(call.func, ast.Name) and call.func.id in wrappers:
                kind, _, params, name_expr, wrapper_env = wrappers[call.func.id]
                definitions.append((kind, module.fold(name_expr, _bind_args(module, call, params, wrapper_env, env))))
            elif isinstance(call.func, ast.Name) and call.func.id in module.factories:
                for kind, name_expr, params, factory_env in module.factories[call.func.id]:
                    definitions.append(
                        (kind, module.fold(name_expr, _bind_args(module, call, params, factory_env, env)))
                    )
            for kind, names in definitions:
                if names is None or any(kw.arg in {'namespace', 'subsystem', 'unit'} for kw in call.keywords):
                    unresolved.append(
                        f'{path}:{call.lineno}: {kind} name cannot be resolved to a string; this check cannot see it'
                    )
                    continue
                found.extend(Metric(path, call.lineno, kind, name) for name in sorted(names))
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


MAX_EXPANSIONS = 64


def _split_alternatives(pattern: str) -> list[str]:
    """Split on ``|`` outside every group."""
    parts, depth, start = [], 0, 0
    for index, char in enumerate(pattern):
        if char == '(':
            depth += 1
        elif char == ')':
            depth -= 1
        elif char == '|' and depth == 0:
            parts.append(pattern[start:index])
            start = index + 1
    return parts + [pattern[start:]]


def _group_end(pattern: str, start: int) -> int:
    """Index of the ``)`` closing the ``(`` at ``start``."""
    depth = 0
    for index in range(start, len(pattern)):
        depth += {'(': 1, ')': -1}.get(pattern[index], 0)
        if depth == 0:
            return index
    raise ValueError(f'unbalanced group in {pattern!r}')


def keep_branches(regex: str) -> list[str]:
    """Full metric-name patterns a keep regex alternates over, with ``(...)`` and ``omi_(...)`` unwrapped."""
    branches = []
    for part in _split_alternatives(regex):
        prefix = next((p for p in ('', 'omi_') if part.startswith(f'{p}(')), None)
        if prefix is None or _group_end(part, len(prefix)) != len(part) - 1:
            branches.append(part)
        elif prefix:
            branches.extend(prefix + inner for inner in _split_alternatives(part[len(prefix) + 1 : -1]))
        else:
            branches.extend(keep_branches(part[1:-1]))
    return branches


def _expand(pattern: str) -> set[str] | None:
    """Every name ``pattern`` matches; None if unbounded, unsupported syntax or over MAX_EXPANSIONS."""
    names: set[str] = set()
    for part in _split_alternatives(pattern):
        built, index = {''}, 0
        while index < len(part):
            if part[index] == '(':
                end = _group_end(part, index)
                atom = _expand(part[index + 1 : end])
            else:
                end = index
                atom = {part[index]} if re.fullmatch(r'[A-Za-z0-9_:]', part[index]) else None
            if atom is None:
                return None
            index = end + 1
            if part[index : index + 1] == '?':
                atom = atom | {''}
                index += 1
            if len(built) * len(atom) > MAX_EXPANSIONS:
                return None
            built = {head + tail for head in built for tail in atom}
        names |= built
    return names if len(names) <= MAX_EXPANSIONS else None


def redundant_keep_branches(profiles: dict[str, Rules]) -> list[str]:
    """Keep branches whose every name another branch of the same profile already keeps."""
    problems = []
    for path, rules in profiles.items():
        for action, regex in rules:
            if action != 'keep':
                continue
            branches = keep_branches(regex.pattern)
            live = dict(enumerate(branches))
            for index in reversed(range(len(branches))):  # of two equal branches, report the later one
                branch = branches[index]
                names = _expand(branch)
                covering = [
                    other
                    for position, other in live.items()
                    if position != index
                    and (other == branch or (names and all(re.fullmatch(other, name) for name in names)))
                ]
                if covering:
                    del live[index]
                    problems.append(
                        f'{path}: keep branch {branch!r} is already covered by {covering[0]!r} — '
                        "already covered, don't edit cloud_run_gmp_*.yaml"
                    )
    return problems


def coverage(profiles: dict[str, Rules], sample: str) -> list[str]:
    """One line per profile: is ``sample`` kept, and by which branch?"""
    lines = []
    for path, rules in profiles.items():
        if kept(rules, sample):
            branches = [b for action, regex in rules if action == 'keep' for b in keep_branches(regex.pattern)]
            covering = next((b for b in branches if re.fullmatch(b, sample)), None)
            lines.append(f"{path}: {sample} already covered by {covering!r} — don't edit")
        else:
            blocker = next((r for a, r in rules if a == 'drop' and r.fullmatch(sample)), None)
            reason = f'by drop rule {blocker.pattern!r}' if blocker else '(no keep branch matches)'
            lines.append(f'{path}: {sample} dropped {reason}')
    return lines


def load_profiles(root: Path) -> dict[str, Rules]:
    return {path: profile_rules((root / path).read_text(encoding='utf-8')) for path in SYNC_FAMILY_PROFILES}


def profile_problems(root: Path) -> list[str]:
    """Require literal relabel regexes across all sidecar profiles, including non-sync ones.

    github.com/goccy/go-yaml v1.11.2 is in the sidecar, outside our Go module. PyYAML
    removes double-quoted backslash-newlines that the sidecar can turn into backslash-space.
    Compare the source inside the quotes with PyYAML's decoded value before that evidence
    is lost. This checks the escape/folding discrepancy offline without a Go dependency.
    """

    def regex_scalars(document):
        # Compose preserves merge keys and aliases, including mappings defined outside the rules.
        pending = [(document, False)]
        seen = set()
        while pending:
            node, in_rules = pending.pop()
            if (node, in_rules) in seen:
                continue
            seen.add((node, in_rules))
            if isinstance(node, yaml.SequenceNode):
                pending.extend((item, in_rules) for item in node.value)
            elif isinstance(node, yaml.MappingNode):
                for key, value in node.value:
                    if in_rules and key.value == 'regex' and isinstance(value, yaml.ScalarNode):
                        yield value
                    pending.append((value, in_rules or key.value == 'metricRelabeling'))

    problems = []
    for profile in sorted((root / 'backend/deploy').glob('cloud_run_gmp_*.yaml')):
        size = profile.stat().st_size
        if size > PROFILE_BUDGET:
            problems.append(
                f'{profile.relative_to(root)}: {size} bytes exceeds 90% budget ({PROFILE_BUDGET} bytes '
                f'of {MAX_PROFILE_BYTES}). Split or simplify the keep patterns.'
            )
        text = profile.read_text(encoding='utf-8')
        document = yaml.compose(text, Loader=yaml.SafeLoader)
        for scalar in regex_scalars(document):
            raw = text[scalar.start_mark.index : scalar.end_mark.index]
            if scalar.style in ("'", '"'):
                raw = raw[1:-1]
            if raw != scalar.value or re.search(r'\\\s', raw) or re.search(r'\\\s', scalar.value):
                problems.append(
                    f'{profile.relative_to(root)}:{scalar.start_mark.line + 1}: relabel regex must be literal '
                    'with no YAML escapes, line continuations or backslash-space '
                    '(github.com/goccy/go-yaml v1.11.2 can disagree with PyYAML)'
                )
        try:
            profile_rules(text)
        except (ValueError, re.error) as exc:
            problems.append(f'{profile.relative_to(root)}: {exc}')
    return problems


def unused_keep_files(root: Path) -> list[str]:
    deploy = root / 'backend/deploy'
    files = sorted(deploy.rglob('*.keep'))
    if not files:
        return []

    def items(mapping, key):
        value = mapping.get(key) if isinstance(mapping, dict) else None
        return value if isinstance(value, list) else []

    referenced = set()
    for profile in deploy.glob('cloud_run_gmp_*.yaml'):
        document = yaml.safe_load(profile.read_text(encoding='utf-8'))
        spec = document.get('spec') if isinstance(document, dict) else None
        for endpoint in items(spec, 'endpoints'):
            for rule in items(endpoint, 'metricRelabeling'):
                referenced.update(name for name in items(rule, 'keepDirs') if isinstance(name, str))

    return [
        f'{file.relative_to(root)}: no backend/deploy/cloud_run_gmp_*.yaml profile reads this file via '
        'keepDirs. Add the metric patterns to the inline keep regexes instead and remove the .keep file.'
        for file in files
        if file.is_file() and (file.parent.parent != deploy or file.parent.name not in referenced)
    ]


def run(root: Path) -> list[str]:
    problems = profile_problems(root)
    if problems:
        return problems
    profiles = load_profiles(root)
    defined: list[Metric] = []
    for package in METRIC_PACKAGES:
        for file in sorted((root / package).rglob('*.py')):
            source = file.read_text(encoding='utf-8')
            found, unresolved = metrics(source, file.relative_to(root).as_posix(), root)
            defined.extend(found)
            problems.extend(unresolved)
    return problems + findings(defined, profiles) + redundant_keep_branches(profiles) + unused_keep_files(root)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--root', type=Path, default=REPO_ROOT, help='repository root to scan')
    parser.add_argument(
        '--check',
        nargs='+',
        metavar='METRIC',
        help='say per profile whether these sample names (with _total, _bucket, _count or _sum) are already kept',
    )
    args = parser.parse_args(argv)
    if args.check:
        problems = profile_problems(args.root)
        if problems:
            print('\n'.join(problems), file=sys.stderr)
            return 1
        profiles = load_profiles(args.root)
        for sample in args.check:
            print('\n'.join(coverage(profiles, sample)))
        return 0
    for profile in sorted((args.root / 'backend/deploy').glob('cloud_run_gmp_*.yaml')):
        size = profile.stat().st_size
        print(
            f'{profile.name}: {size}/{MAX_PROFILE_BYTES} bytes ({size / MAX_PROFILE_BYTES:.2%}), '
            f'{PROFILE_BUDGET - size} bytes to 90% budget, {MAX_PROFILE_BYTES - size} bytes to limit'
        )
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
