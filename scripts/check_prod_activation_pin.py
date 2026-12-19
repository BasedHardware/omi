"""Keep explicit Cloud Run disables and independent capacity witnesses."""

import ast
from collections import Counter
import re
import sys

import yaml

from prod_guard_diff import CHARTS, RUNTIME, changes, revisions

WITNESSES = (':(glob)**/test_*hpa*replay*.py', ':(glob)**/test_*chart*.py')


def environments(text):
    doc = yaml.safe_load(text) or {}
    cloud = doc.get('overlay', doc.get('environment_shared', {})).get('cloud_run', {})
    return {
        (kind, name): (config or {}).get('env') or {}
        for kind in ('services', 'jobs')
        for name, config in (cloud.get(kind) or {}).items()
    }


def deletions(before, after, retired=()):
    current = environments(after)
    for (kind, service), env in environments(before).items():
        if (kind, service) in retired:
            continue
        for key in env.keys() - current.get((kind, service), {}).keys():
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


def errors(configs, witnesses):
    configs = list(configs)
    retired = {
        target
        for path, before, after in configs
        if path == 'backend/deploy/runtime_env/_base.yaml'
        for target in environments(before).keys() - environments(after).keys()
    }
    for path, before, after in configs:
        if path in RUNTIME:
            yield from deletions(before, after, retired=retired)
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
    failures = list(errors(changes(*refs, *RUNTIME, CHARTS), list(changes(*refs, *WITNESSES))))
    for failure in failures:
        print(failure)
    sys.exit(bool(failures))
