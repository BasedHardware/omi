"""Keep explicit Cloud Run disables and independent capacity witnesses."""

import ast
from collections import Counter
import re
import sys

import yaml

from prod_guard_diff import CHARTS, OVERLAY, changes, revisions

WITNESSES = (':(glob)**/test_*hpa*replay*.py', ':(glob)**/test_*chart*.py')


def services(text):
    overlay = (yaml.safe_load(text) or {}).get('overlay', {})
    return overlay.get('cloud_run', {}).get('services', {})


def deletions(before, after):
    current = services(after)
    for service, config in services(before).items():
        env = config.get('env') or {}
        for key in env.keys() - ((current.get(service) or {}).get('env') or {}).keys():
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
        found = False
        for test in ast.walk(node.test):
            if not isinstance(test, ast.Compare) or not all(isinstance(op, ast.Eq) for op in test.ops):
                continue
            parts = [test.left, *test.comparators]
            for literal in (parts[0], parts[-1]):
                if not isinstance(literal, ast.Constant) or type(literal.value) is not int:
                    continue
                expr = ast.unparse(test)
                for field in re.findall(
                    r'\b(minReplicas|maxReplicas|min_replicas|max_replicas|workers|replicas|replicaCount)\b', expr
                ):
                    pins[field.replace('_', '').lower(), literal.value] += 1
                    found = True
        if not found:
            # Changing an existing assertion's numeric expectation is still a pin rewrite.
            behaviors[re.sub(r'\b\d+(?:\.\d+)?\b', '#', ast.unparse(node.test))] += 1
    return pins, behaviors


def rewritten(before, after, field, old, new):
    left, old_checks = assertions(before)
    right, new_checks = assertions(after)
    name = field.lower()
    return not (new_checks - old_checks) and (name, old) in left - right and (name, new) in right - left


def errors(configs, witnesses):
    for path, before, after in configs:
        if path == OVERLAY:
            yield from deletions(before, after)
            continue
        left, right = (dict(capacities(yaml.safe_load(text))) for text in (before, after))
        for keys in left.keys() & right.keys():
            old, new = left[keys], right[keys]
            if old != new and any(rewritten(a, b, keys[-1], old, new) for _, a, b in witnesses):
                field = 'recordSealRepair.workers' if keys[-1] == 'workers' else keys[-1]
                yield (
                    f'capacity-witness-rewritten: {path} changes {field} from {old} to {new} '
                    'while rewriting the witness pin in the same diff. Add a behavioral assertion.'
                )


if __name__ == '__main__':
    refs = revisions()
    failures = list(errors(changes(*refs, OVERLAY, CHARTS), list(changes(*refs, *WITNESSES))))
    for failure in failures:
        print(failure)
    sys.exit(bool(failures))
