"""Admission must work across processes. TTL exception syntax on the assignment:
# fleet-wide-meter: shared_meter_name
"""

import argparse
import ast
from pathlib import Path
import re
import sys

from prod_guard_diff import git

PROJECTION = 'backend/utils/batch_pipeline/projection.py'
CAP = 'backend/utils/backfill_hours_cap.py'


def draining(expr):
    return any(
        isinstance(n, ast.Attribute) and n.attr == 'draining' and isinstance(n.value, ast.Name) and n.value.id == 'self'
        for n in ast.walk(expr)
    )


def requests(node):
    return any(
        isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == 'request_drain'
        for n in ast.walk(node)
    )


def projection_errors(text):
    for loop in ast.walk(ast.parse(text)):
        if not isinstance(loop, (ast.For, ast.AsyncFor)) or not requests(loop):
            continue
        owner_loop = 'owner' in ast.unparse(loop.target) or 'owner' in ast.unparse(loop.iter)
        if draining(loop.iter) or (
            owner_loop
            and any(
                isinstance(n, ast.If)
                and draining(n.test)
                and (requests(n) or any(isinstance(stmt, ast.Continue) for stmt in ast.walk(n)))
                for n in ast.walk(loop)
            )
        ):
            yield f'{PROJECTION}:{loop.lineno}: request_drain must include stored owners. Remove the self.draining filter.'


def ttl_errors(text):
    for node in ast.parse(text).body:
        if not isinstance(node, (ast.Assign, ast.AnnAssign)):
            continue
        targets = node.targets if isinstance(node, ast.Assign) else [node.target]
        if not any(isinstance(t, ast.Name) and t.id == '_READ_TTL_SECONDS' for t in targets):
            continue
        if (
            isinstance(node.value, ast.Constant)
            and isinstance(node.value.value, (float, int))
            and node.value.value <= 30
        ):
            continue
        if not re.search(r'# fleet-wide-meter: [\w.-]+\s*$', text.splitlines()[node.end_lineno - 1]):
            yield f'{CAP}:{node.lineno}: set _READ_TTL_SECONDS <= 30 or name the shared meter with # fleet-wide-meter: NAME.'


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--head')
    head = parser.parse_args().head
    failures = []
    for path, check in ((PROJECTION, projection_errors), (CAP, ttl_errors)):
        if head and not git('ls-tree', '--name-only', head, '--', path):
            continue  # Historical snapshots may predate this module.
        failures.extend(check(git('show', f'{head}:{path}') if head else Path(path).read_text()))
    for failure in failures:
        print(failure)
    sys.exit(bool(failures))
