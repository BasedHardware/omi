#!/usr/bin/env python3
"""Execute the hermetic scope fetch from `.github/actions/detect-changes` on a depth-one merge.

The backend unit fixture `test_targeted_scope_fetch_preserves_shallow_checkout_diff` runs this
scenario inside the pytest suite. The manifest check `backend-hermetic-scope-fixtures` needs the
same coverage in the Hygiene lane, which installs pyyaml but not the backend pytest environment,
so both call `run_case` here instead of the manifest lane invoking `backend/test.sh` (SCA-6325).

Each case builds a two-commit repository, models the PR merge ref that `actions/checkout` hands
to a merge-group run, clones it with `--depth=1` (no network), then runs the action's own fetch
and scope shell steps and compares the reported changed files with `git diff base...HEAD`.
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import tempfile
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
FETCH_STEP = 'Fetch hermetic scope base history'
SCOPE_STEP_ID = 'backend'
# (event, changed path, expected `applies` value). `backend/` admits the job, docs/ does not.
CASES = (
    ('pull_request', 'backend/probe.py', 'true'),
    ('pull_request', 'docs/probe.md', 'false'),
    ('merge_group', 'backend/probe.py', 'true'),
    ('merge_group', 'docs/probe.md', 'false'),
)
CASE_TIMEOUT_SECONDS = 60


def git(cwd, *args):
    return subprocess.check_output(['git', '-C', str(cwd), *args], text=True).strip()


def action_scripts(root=REPO_ROOT):
    """The action's fetch and scope shell steps, read from the action this fixture guards."""
    action = yaml.safe_load((Path(root) / '.github/actions/detect-changes/action.yml').read_text(encoding='utf-8'))
    steps = action['runs']['steps']
    fetch = next((step.get('run') for step in steps if step.get('name') == FETCH_STEP), None)
    scope = next((step.get('run') for step in steps if step.get('id') == SCOPE_STEP_ID), None)
    if not fetch or not scope:
        raise AssertionError(f'detect-changes action lost its {FETCH_STEP!r} step or its {SCOPE_STEP_ID!r} scope step')
    return fetch, scope


def run_case(directory, *, event, changed_path, root=REPO_ROOT):
    """Run one fetch/scope scenario and return its evidence; raises on any mismatch."""

    def git(cwd, *args):
        return subprocess.check_output(['git', '-C', str(cwd), *args], text=True).strip()

    directory = Path(directory)
    source = directory / 'source'
    checkout = directory / 'checkout'
    source.mkdir(parents=True)
    identity = ('-c', 'user.name=Scope Fetch Check', '-c', 'user.email=scope-fetch-check@example.invalid')
    git(source, 'init', '-b', 'main')
    # A `.github` tree exists at the base so the scope job's sparse pattern has something to read.
    (source / '.github' / 'workflows').mkdir(parents=True)
    (source / '.github' / 'workflows' / 'probe.yml').write_text('name: probe\n', encoding='utf-8')
    git(source, 'add', '.')
    git(source, *identity, 'commit', '-m', 'base')
    base = git(source, 'rev-parse', 'HEAD')
    git(source, 'checkout', '-b', 'pr-merge')
    changed = source / changed_path
    changed.parent.mkdir(parents=True, exist_ok=True)
    changed.write_text('probe\n', encoding='utf-8')
    git(source, 'add', '.')
    git(source, *identity, 'commit', '-m', 'change')
    # Model a PR merge ref whose first parent is main, as actions/checkout sees it.
    git(source, 'checkout', '-b', 'merge', base)
    git(source, *identity, 'merge', '--no-ff', 'pr-merge', '-m', 'merge')
    subprocess.run(
        ['git', 'clone', '--no-local', '--depth=1', '--branch=merge', str(source), str(checkout)],
        check=True,
        capture_output=True,
        text=True,
        timeout=CASE_TIMEOUT_SECONDS,
    )
    by_shallow = git(checkout, 'rev-parse', '--is-shallow-repository')
    if by_shallow != 'true':
        raise AssertionError(f'{event} fixture did not produce a depth-one checkout')
    expected = git(source, 'diff', '--name-only', f'{base}...HEAD')
    fetch, scope = action_scripts(root)
    output = directory / 'output'
    output.write_text('', encoding='utf-8')
    environment = os.environ | {
        'EVENT_NAME': event,
        'PR_BASE_REF': 'main',
        'MERGE_GROUP_BASE_SHA': base,
        'FULL_CI': 'true',
        'NIGHTLY_MAIN_SHA': '',
        'GITHUB_OUTPUT': str(output),
    }
    subprocess.run(
        ['bash', '-e', '-c', fetch],
        cwd=checkout,
        env=environment,
        check=True,
        timeout=CASE_TIMEOUT_SECONDS,
    )
    shallow_after_fetch = git(checkout, 'rev-parse', '--is-shallow-repository') == 'true'
    if shallow_after_fetch is not (event == 'merge_group'):
        raise AssertionError(
            f'{event} fetch left the checkout {"shallow" if shallow_after_fetch else "complete"}; '
            'the scope step must read a merge-group base from history the fetch actually pulled'
        )
    result = subprocess.run(
        ['bash', '-e', '-c', scope],
        cwd=checkout,
        env=environment | {'PR_BASE_REF': 'origin/main'},
        text=True,
        capture_output=True,
        check=True,
        timeout=CASE_TIMEOUT_SECONDS,
    )
    changed_files = result.stdout.strip()
    if changed_files != expected:
        raise AssertionError(f'{event} scope reported {changed_files!r}; git diff {base[:12]}...HEAD is {expected!r}')
    lines = output.read_text(encoding='utf-8').splitlines()
    applies = next((line.split('=', 1)[1] for line in lines if line.startswith('applies=')), None)
    if applies is None:
        raise AssertionError(f'{event} scope step wrote no applies= line to GITHUB_OUTPUT')
    stray_refs = git(checkout, 'for-each-ref', '--format=%(refname)', 'refs/remotes/origin/pr-merge')
    if stray_refs:
        raise AssertionError(f'{event} fetch pulled the PR head ref: {stray_refs!r}')
    return {
        'event': event,
        'changed_path': changed_path,
        'applies': applies,
        'shallow': shallow_after_fetch,
        'changed': changed_files,
        'expected': expected,
        'stray_pr_merge_refs': [line for line in stray_refs.splitlines() if line],
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', default=str(REPO_ROOT), help='repository root holding the action')
    args = parser.parse_args(argv)
    root = Path(args.root)
    failures = []
    with tempfile.TemporaryDirectory(prefix='hermetic-scope-fetch-') as directory:
        for index, (event, changed_path, applies) in enumerate(CASES):
            try:
                result = run_case(Path(directory) / f'case-{index}', event=event, changed_path=changed_path, root=root)
                if result['applies'] != applies:
                    raise AssertionError(f'{event} {changed_path}: applies={result["applies"]}, expected {applies}')
            except (AssertionError, OSError, subprocess.SubprocessError) as error:
                failures.append(f'{event} {changed_path}: {error}')
                print(f'FAIL {event} {changed_path}: {error}', file=sys.stderr, flush=True)
            else:
                print(
                    f'PASS {event} {changed_path}: applies={result["applies"]} '
                    f'shallow={result["shallow"]} changed={result["changed"]!r}',
                    flush=True,
                )
    if failures:
        print(f'hermetic scope fetch: {len(failures)} of {len(CASES)} cases failed', file=sys.stderr, flush=True)
        return 1
    print(f'hermetic scope fetch: {len(CASES)} cases passed', flush=True)
    return 0


if __name__ == '__main__':
    sys.exit(main())
