"""Read both sides of changed production config files, including adds and deletes."""

import argparse
import subprocess

RUNTIME = ('backend/deploy/runtime_env/prod.overlay.yaml', 'backend/deploy/runtime_env/_base.yaml')
CHARTS = ':(glob)backend/charts/**/prod_*_values.yaml'


def git(*args):
    return subprocess.check_output(['git', *args], text=True)


def revisions():
    parser = argparse.ArgumentParser()
    parser.add_argument('--base', default='origin/main')
    parser.add_argument('--head', default='HEAD')
    args = parser.parse_args()
    return args.base, args.head


def changes(base, head, *patterns):
    files = git('diff', '--no-renames', '--name-status', '-z', base, head, '--', *patterns).split('\0')
    for status, path in zip(files[::2], files[1::2]):
        before = '' if status == 'A' else git('show', f'{base}:{path}')
        after = '' if status == 'D' else git('show', f'{head}:{path}')
        yield path, before, after
