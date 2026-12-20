"""Keep explicit Cloud Run disables and independent capacity witnesses."""

import ast
from collections import Counter
import re
import sys

import yaml

from prod_guard_diff import CHARTS, RUNTIME, changes, git, revisions

WITNESSES = (':(glob)**/test_*hpa*replay*.py', ':(glob)**/test_*chart*.py')


def environments(text):
    doc = yaml.safe_load(text) or {}
    cloud = doc.get('overlay', doc.get('environment_shared', {})).get('cloud_run', {})
    return {
        (kind, name): (config or {}).get('env') or {}
        for kind in ('services', 'jobs')
        for name, config in (cloud.get(kind) or {}).items()
    }


def _cloud_run_section(text):
    doc = yaml.safe_load(text) or {}
    return doc.get('overlay', doc.get('environment_shared', {})).get('cloud_run', {}) or {}


def forbidden_envs(text):
    cloud = _cloud_run_section(text)
    return {
        (kind, name): set(config['forbidden_env'] or ())
        for kind in ('services', 'jobs')
        for name, config in (cloud.get(kind) or {}).items()
        if isinstance(config, dict) and 'forbidden_env' in config
    }


def effective_forbidden(base_text=None, overlay_text=None):
    base_cloud = _cloud_run_section(base_text) if base_text else {}
    overlay_cloud = _cloud_run_section(overlay_text) if overlay_text else {}
    merged = {}
    for kind in ('services', 'jobs'):
        base_items = base_cloud.get(kind) or {}
        overlay_items = overlay_cloud.get(kind) or {}
        for name in base_items.keys() | overlay_items.keys():
            base_cfg = base_items.get(name) if isinstance(base_items.get(name), dict) else {}
            overlay_cfg = overlay_items.get(name) if isinstance(overlay_items.get(name), dict) else {}
            merged[(kind, name)] = {**base_cfg, **overlay_cfg}
    result = {}
    for (kind, name), entry in merged.items():
        own = set(entry.get('forbidden_env') or ())
        source_name = entry.get('derive_from') if kind == 'services' else None
        if isinstance(source_name, str) and ('services', source_name) in merged:
            own |= set(merged[('services', source_name)].get('forbidden_env') or ())
        if own:
            result[(kind, name)] = own
    return result


def deletions(before, after, forbidden=None):
    current = environments(after)
    removed = forbidden if forbidden is not None else forbidden_envs(after)
    for (kind, service), env in environments(before).items():
        for key in env.keys() - current.get((kind, service), {}).keys():
            if key in removed.get((kind, service), ()):
                continue
            value = env[key]
            if (
                key.endswith(('_ENABLED', '_KILL_SWITCH'))
                or isinstance(value, dict)
                and value.get('category') == 'ops_kill'
            ):
                yield (
                    f'kill-switch-key-deleted: {key} removed from {service}. '
                    'Set the explicit disable literal; Cloud Run merges env and preserves the previous served value.'
                )


def capacities(node, path=()):
    if isinstance(node, dict):
        for key, value in node.items():
            if key in ('minReplicas', 'maxReplicas') or (key == 'workers' and path[-1:] == ('recordSealRepair',)):
                yield (*path, key), int(value)
            else:
                yield from capacities(value, (*path, key))


def assertions(text):
    pins = Counter()
    behaviors = Counter()
    for node in ast.walk(ast.parse(text)):
        if not isinstance(node, ast.Assert) or isinstance(node.test, ast.Constant):
            continue
        # An equality against a computed limit is still a capacity pin.
        found = False
        for test in ast.walk(node.test):
            if not isinstance(test, ast.Compare) or not all(isinstance(op, ast.Eq) for op in test.ops):
                continue
            fields = re.findall(
                r'\b(minReplicas|maxReplicas|min_replicas|max_replicas|workers|replicas|replicaCount)\b',
                ast.unparse(test),
            )
            for field in fields:
                found = True
                for literal in [test.left, *test.comparators]:
                    if isinstance(literal, ast.Constant) and type(literal.value) is int:
                        pins[field.replace('_', '').lower(), literal.value] += 1
        if not found:
            # Changing an existing assertion's numeric expectation is still a pin rewrite.
            behaviors[re.sub(r'\b\d+(?:\.\d+)?\b', '#', ast.unparse(node.test))] += 1
    return pins, behaviors


def rewritten(before, after, field, old):
    left, old_checks = assertions(before)
    right, new_checks = assertions(after)
    name = field.lower()
    return not (new_checks - old_checks) and (name, old) in left - right


def errors(configs, witnesses, base_after=None, overlay_after=None):
    for path, _, after in configs:
        if path == RUNTIME[1]:
            base_after = after
        elif path == RUNTIME[0]:
            overlay_after = after
    prod_forbidden = effective_forbidden(base_after, overlay_after)
    for path, before, after in configs:
        if path in RUNTIME:
            yield from deletions(before, after, prod_forbidden)
            continue
        left, right = (dict(capacities(yaml.safe_load(text))) for text in (before, after))
        for keys in left:
            old, new = left[keys], right.get(keys, 'inherited default')
            if old != new and any(rewritten(a, b, keys[-1], old) for _, a, b in witnesses):
                field = 'recordSealRepair.workers' if keys[-1] == 'workers' else keys[-1]
                yield (
                    f'capacity-witness-rewritten: {path} changes {field} from {old} to {new} '
                    'while rewriting the witness pin in the same diff. Add a behavioral assertion.'
                )


if __name__ == '__main__':
    refs = revisions()
    runtime_configs = list(changes(*refs, *RUNTIME, CHARTS))
    changed_paths = {path for path, _, _ in runtime_configs}
    base_after = None
    overlay_after = None
    if changed_paths & set(RUNTIME):
        if RUNTIME[0] not in changed_paths:
            overlay_after = git('show', f'{refs[1]}:{RUNTIME[0]}')
        if RUNTIME[1] not in changed_paths:
            base_after = git('show', f'{refs[1]}:{RUNTIME[1]}')
    failures = list(
        errors(
            runtime_configs,
            list(changes(*refs, *WITNESSES)),
            base_after=base_after,
            overlay_after=overlay_after,
        )
    )
    for failure in failures:
        print(failure)
    sys.exit(bool(failures))
