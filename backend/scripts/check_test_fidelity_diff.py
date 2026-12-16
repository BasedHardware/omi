#!/usr/bin/env python3
"""Check new backend test code. Pass --base REF or explicit test paths (treated as new files).

A genuine source-inspection test can explain itself with '# test-fidelity: allow <reason>'.
"""

import argparse
import ast
import io
from pathlib import Path
import re
import subprocess
import tokenize


def git(*args, cwd=None):
    return subprocess.check_output(['git', *args], cwd=cwd, text=True)


def changed_tests(root, base):
    """Map test paths to added lines, or None for new files. Include local work."""
    scope = ':(glob)backend/tests/**/*.py'
    diff = git(
        '-c',
        'core.quotePath=false',
        'diff',
        '--no-color',
        '-U0',
        '--diff-filter=AMR',
        '--merge-base',
        base,
        '--',
        scope,
        cwd=root,
    )
    changed = {}
    for section in re.split(r'^diff --git ', diff, flags=re.M)[1:]:
        header = section.partition('\n@@ ')[0]
        match = re.search(r'^\+\+\+ b/(.+)$', header, re.M)
        if not match:
            continue
        path = Path(match[1].rstrip('\t'))
        if 'new file mode ' in header:
            changed[path] = None
            continue
        added = set()
        for first, count in re.findall(r'^@@ -[\d,]+ \+(\d+)(?:,(\d+))? @@', section, re.M):
            added.update(range(int(first), int(first) + int(count or 1)))
        changed[path] = added
    for name in git('ls-files', '--others', '--exclude-standard', '-z', '--', scope, cwd=root).split('\0'):
        if name:
            changed[Path(name)] = None
    return changed


def touched(node, added):
    return added is None or not added.isdisjoint(range(node.lineno, node.end_lineno + 1))


def path_parts(expr, bindings):
    parts, changed = set(), False
    for node in ast.walk(expr):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            parts.add(node.value)
        elif isinstance(node, ast.Name) and node.id in bindings:
            values, edited = bindings[node.id]
            parts.update(values)
            changed |= edited
    return parts, changed


def calls(node, bindings, added):
    """Resolve simple assignments in order, keeping function-local names local."""
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
        bindings = bindings.copy()
    if isinstance(node, ast.Call):
        yield node, bindings
    for child in ast.iter_child_nodes(node):
        yield from calls(child, bindings, added)
    if isinstance(node, (ast.Assign, ast.AnnAssign)) and node.value is not None:
        parts, changed = path_parts(node.value, bindings)
        for target in node.targets if isinstance(node, ast.Assign) else [node.target]:
            if isinstance(target, ast.Name):
                bindings[target.id] = parts, changed or touched(node, added)


def reads_source(call, bindings, added):
    func = call.func
    name = ast.unparse(func)
    if name in ('inspect.getsource', 'getsource'):
        return touched(call, added)
    if name == 'open' or (isinstance(func, ast.Attribute) and func.attr == 'open'):
        is_method = name != 'open'
        args = call.args if is_method else call.args[1:]
        mode = args[0] if args else next((k.value for k in call.keywords if k.arg == 'mode'), None)
        if isinstance(mode, ast.Constant) and str(mode.value).startswith(('w', 'a', 'x')):
            return False
        path = func.value if is_method else next(iter(call.args), None)
    elif isinstance(func, ast.Attribute) and func.attr == 'read_text':
        path = func.value
    else:
        return False
    if path is None:
        return False
    parts, edited = path_parts(path, bindings)
    return (
        (edited or touched(call, added))
        and any(p.endswith('.py') for p in parts)
        and not any('fixtures' in Path(p).parts for p in parts)
    )


def violations(source, added=None):
    for token in tokenize.generate_tokens(io.StringIO(source).readline):
        if token.type == tokenize.COMMENT and re.match(r'# test-fidelity: allow\s+\S', token.string):
            return
    patches = []
    for node, bindings in calls(ast.parse(source), {}, added):
        if reads_source(node, bindings, added):
            yield node.lineno, 'exercise behavior instead of reading Python source'
        if re.search(r'^((unittest\.)?mock\.)?patch(\.object)?$|^monkeypatch\.setattr$', ast.unparse(node.func)):
            patches.append(node.lineno)
    if added is None and len(patches) > 15:
        yield sorted(patches)[15], f'{len(patches)} patches in a new test file (limit 15)'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--base')
    parser.add_argument('paths', nargs='*', type=Path)
    args = parser.parse_args()
    if bool(args.base) == bool(args.paths):
        parser.error('pass --base REF or test paths')
    root = Path(git('rev-parse', '--show-toplevel').strip())
    paths = changed_tests(root, args.base) if args.base else dict.fromkeys(args.paths)
    failed = False
    for path, added in paths.items():
        path = (root / path if args.base else path).resolve()
        if not path.is_relative_to(root / 'backend/tests') or path.suffix != '.py' or not path.is_file():
            continue
        for line, reason in violations(path.read_text(encoding='utf-8'), added):
            print(f'{path.relative_to(root)}:{line}: {reason}')
            failed = True
    return int(failed)


if __name__ == '__main__':
    raise SystemExit(main())
