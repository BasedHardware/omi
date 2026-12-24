"""Read the manifest runner's merge base and exact comparison tree (including per-commit CI)."""

from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[2]


def git(*args):
    return subprocess.check_output(['git', *args], cwd=ROOT).decode()


def changed(base, head, *paths):
    """Count renames as removal and addition. Local preflight includes unstaged files."""
    target = [head] if head else []
    diff = git('diff', '--no-renames', '--name-status', '-z', '--diff-filter=ADMT', base, *target, '--', *paths)
    entries = iter(diff.rstrip('\0').split('\0'))
    changes = {path: status for status, path in zip(entries, entries)}
    if not head:
        for path in git('ls-files', '--others', '--exclude-standard', '-z', '--', *paths).split('\0'):
            if path:
                changes[path] = 'A'
    for path, status in changes.items():
        if not path.endswith(('.py', '.go', '.yaml', '.yml', '.json', '.tpl')):
            continue
        before = None if status == 'A' else git('show', f'{base}:{path}')
        after = None
        if status != 'D':
            after = git('show', f'{head}:{path}') if head else (ROOT / path).read_text()
        yield path, before, after
