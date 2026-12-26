"""Keep explicit Cloud Run disables and independent capacity witnesses."""

import ast
import subprocess
from collections import Counter
import re
import sys

import yaml

from prod_guard_diff import CHARTS, RUNTIME, changes, git, revisions

WITNESSES = (':(glob)**/test_*hpa*replay*.py', ':(glob)**/test_*chart*.py')
REGISTRY = 'config/feature-flags.yaml'
# A retired name may still appear in the registry, docs, changelogs and tests; any other mention is a reader.
NOT_READERS = (
    f':(exclude){REGISTRY}',
    ':(exclude,glob)**/*.md',
    ':(exclude,glob)**/docs/**',
    ':(exclude,glob)**/CHANGELOG*',
    ':(exclude,glob)**/test_*',
    ':(exclude,glob)**/*_test.*',
    ':(exclude,glob)**/*.test.*',
    ':(exclude,glob)**/*Tests.swift',
    ':(exclude,glob)**/test/**',
    ':(exclude,glob)**/tests/**',
    ':(exclude,glob)**/__tests__/**',
)
RETIRE_HINT = (
    f'To retire a key properly, list it under retired: in {REGISTRY} and delete every read and '
    'every declaration of it in the same change; the guard then accepts the removal.'
)


def environments(text):
    doc = yaml.safe_load(text) or {}
    cloud = doc.get('overlay', doc.get('environment_shared', {})).get('cloud_run', {})
    return {
        (kind, name): (config or {}).get('env') or {}
        for kind in ('services', 'jobs')
        for name, config in (cloud.get(kind) or {}).items()
    }


def retired_keys(text):
    return {entry['key'] for entry in (yaml.safe_load(text) or {}).get('retired') or []}


def head_file(head, path):
    try:
        return git('show', f'{head}:{path}')
    except Exception:  # absent at this revision
        return ''


def readers_at(head):
    def readers(key):
        # A whole-repo search for the exact name, so the answer never depends on what the flag registry parses.
        found = subprocess.run(
            ['git', 'grep', '-l', '-w', '-F', '-e', key, head, '--', *NOT_READERS], capture_output=True, text=True
        )
        if found.returncode > 1:  # 1 is "no match"; anything above it means the search never ran.
            raise RuntimeError(f'git grep for readers of {key} failed ({found.returncode}): {found.stderr.strip()}')
        return found.stdout.split()

    return readers


def deletions(
    before, after, *, retired=frozenset(), declared=None, readers=lambda key: (), retired_services=frozenset()
):
    """Yield one failure per removed kill-switch key.

    Cloud Run keeps a deleted variable, so a removal is accepted only for a key that is listed as retired, is declared
    nowhere in the resulting tree and has no reader any more: its leftover value then does nothing, and an older
    image still reads the value it reads today. `retired`, `declared` (every key still declared in the resulting
    runtime manifests, default: those of `after`) and `readers` (key -> paths that mention it) come from the head tree.
    """
    current = environments(after)
    if declared is None:
        declared = {key for env in current.values() for key in env}
    for (kind, service), env in environments(before).items():
        if (kind, service) in retired_services:
            continue
        for key in env.keys() - current.get((kind, service), {}).keys():
            value = env[key]
            if (
                key.endswith(('_ENABLED', '_KILL_SWITCH'))
                or isinstance(value, dict)
                and value.get('category') == 'ops_kill'
            ):
                message = (
                    f'kill-switch-key-deleted: {key} removed from {service}. '
                    'Set the explicit disable literal; Cloud Run merges env and preserves the previous served value. '
                    + RETIRE_HINT
                )
                if key not in retired:
                    yield message
                elif key in declared:
                    yield f'{message} {key} is retired but another service still declares it.'
                elif paths := list(readers(key)):
                    yield f'{message} {key} is retired but still mentioned in: {", ".join(paths[:5])}.'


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


def errors(configs, witnesses, *, retired=frozenset(), declared=None, readers=lambda key: ()):
    configs = list(configs)
    retired_services = {
        target
        for path, before, after in configs
        if path == 'backend/deploy/runtime_env/_base.yaml'
        for target in environments(before).keys() - environments(after).keys()
    }
    for path, before, after in configs:
        if path in RUNTIME:
            yield from deletions(
                before,
                after,
                retired=retired,
                declared=declared,
                readers=readers,
                retired_services=retired_services,
            )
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
    head = refs[1]
    declared = {key for path in RUNTIME for env in environments(head_file(head, path)).values() for key in env}
    failures = list(
        errors(
            changes(*refs, *RUNTIME, CHARTS),
            list(changes(*refs, *WITNESSES)),
            retired=retired_keys(head_file(head, REGISTRY)),
            declared=declared,
            readers=readers_at(head),
        )
    )
    for failure in failures:
        print(failure)
    sys.exit(bool(failures))
