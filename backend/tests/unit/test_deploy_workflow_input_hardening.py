"""Privileged deploy workflows run only merged main in production and never inline free-form inputs into shell.

Production deploy jobs hold prod Workload Identity, so they must check out either the
dispatching main workflow commit or an exact SHA proven to be an ancestor of main, never a
mutable branch name. Free-form dispatch inputs and run context reach ``run:`` blocks only as
quoted environment variables, never as inline ``${{ }}`` expressions.
"""

from pathlib import Path
import re
import subprocess

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[3]

HARDENED_FILES = (
    '.github/workflows/gcp_backend_pusher.yml',
    '.github/workflows/gcp_x_connector_sync_job.yml',
    '.github/workflows/gcp_notifications_job.yml',
    '.github/workflows/gcp_finops_unit_cost_job.yml',
    '.github/actions/deployment-notifier/action.yaml',
    '.github/actions/deployment-summary/action.yml',
)
PINNED_PROD_WORKFLOWS = (
    '.github/workflows/gcp_x_connector_sync_job.yml',
    '.github/workflows/gcp_notifications_job.yml',
    '.github/workflows/gcp_finops_unit_cost_job.yml',
)

# Any expression in a shell script that reads a dispatch input or caller-controlled run context.
INLINE_FREE_FORM = re.compile(
    r'\$\{\{(?:(?!\}\}).)*?\b(?:(?:github\.event\.)?inputs\.[\w-]+'
    r'|github\.(?:workflow|ref_name|head_ref|actor|run_id|run_number)\b)(?:(?!\}\}).)*\}\}'
)
PROD_CHECKOUT_REF = (
    "${{ github.event.inputs.environment == 'prod' && steps.deploy_source.outputs.sha "
    "|| github.event.inputs.branch }}"
)
MAIN_SHA = 'a' * 40
OTHER_SHA = 'b' * 40


def _load(relative: str) -> dict:
    return yaml.load((ROOT / relative).read_text(encoding='utf-8'), Loader=yaml.CSafeLoader)


def _steps(relative: str):
    document = _load(relative)
    if 'runs' in document:
        yield from (('action', step) for step in document['runs']['steps'])
        return
    for job_id, job in document['jobs'].items():
        yield from ((job_id, step) for step in job.get('steps') or [])


@pytest.mark.parametrize('relative', HARDENED_FILES)
def test_run_blocks_do_not_inline_free_form_inputs(relative):
    offenders = [
        f'{job_id}/{step.get("name")}: {match.group(0)}'
        for job_id, step in _steps(relative)
        for match in INLINE_FREE_FORM.finditer(step.get('run') or '')
    ]
    assert offenders == []


def test_pusher_service_reaches_shell_only_as_a_variable():
    # SERVICE is derived from the free-form `service` dispatch input.
    workflow = _load('.github/workflows/gcp_backend_pusher.yml')
    assert workflow['env']['SERVICE'] == "${{ github.event.inputs.service || 'pusher' }}"
    offenders = [
        f'{job_id}/{step.get("name")}'
        for job_id, step in _steps('.github/workflows/gcp_backend_pusher.yml')
        if re.search(r'\$\{\{\s*env\.SERVICE\s*\}\}', step.get('run') or '')
    ]
    assert offenders == []
    assert workflow['jobs']['deploy']['env']['DISPATCH_ENVIRONMENT'] == '${{ github.event.inputs.environment }}'


def _deploy_steps(relative: str) -> list[dict]:
    return _load(relative)['jobs']['deploy']['steps']


def _named(steps: list[dict], name: str) -> int:
    return next(index for index, step in enumerate(steps) if step.get('name') == name)


def _source_verifier(relative: str) -> dict:
    steps = _deploy_steps(relative)
    checkout = _named(steps, 'Checkout')
    return steps[checkout + 1]


@pytest.mark.parametrize('relative', PINNED_PROD_WORKFLOWS)
def test_prod_deploy_checks_out_only_the_admitted_source(relative):
    steps = _deploy_steps(relative)
    resolve = _named(steps, 'Resolve production deploy source')
    checkout = _named(steps, 'Checkout')
    assert resolve < checkout
    assert steps[resolve]['if'] == "github.event.inputs.environment == 'prod'"
    assert steps[resolve]['env']['WORKFLOW_SHA'] == '${{ github.workflow_sha }}'
    assert steps[checkout]['with']['ref'] == PROD_CHECKOUT_REF
    assert steps[checkout]['with']['fetch-depth'] == "${{ github.event.inputs.environment == 'prod' && '0' || '1' }}"
    root_checkouts = [
        step
        for step in steps
        if str(step.get('uses', '')).startswith('actions/checkout@')
        and str((step.get('with') or {}).get('path', '')).strip() in {'', '.', './'}
    ]
    assert root_checkouts == [steps[checkout]]
    # The verifier runs right after checkout, before any checked-out code executes.
    verifier = _source_verifier(relative)
    assert 'uses' not in verifier and 'if' not in verifier
    assert verifier['env']['ADMITTED_SHA'] == '${{ steps.deploy_source.outputs.sha }}'
    assert 'git merge-base --is-ancestor "$head_sha" origin/main' in verifier['run']


def _resolve(relative: str, tmp_path: Path, *, ref: str, branch: str) -> subprocess.CompletedProcess:
    step = _deploy_steps(relative)[_named(_deploy_steps(relative), 'Resolve production deploy source')]
    output = tmp_path / 'github-output'
    output.write_text('')
    env = {
        'PATH': '/usr/bin:/bin',
        'DISPATCH_REF': ref,
        'BRANCH_INPUT': branch,
        'WORKFLOW_SHA': MAIN_SHA,
        'GITHUB_OUTPUT': str(output),
    }
    return subprocess.run(['bash', '-c', step['run']], env=env, capture_output=True, text=True, check=False)


@pytest.mark.parametrize('relative', PINNED_PROD_WORKFLOWS)
@pytest.mark.parametrize(
    ('ref', 'branch', 'expected'),
    [
        ('refs/heads/main', 'main', MAIN_SHA),
        ('refs/heads/main', OTHER_SHA, OTHER_SHA),
        ('refs/heads/main', 'feature/x', None),
        ('refs/heads/main', 'B' * 40, None),
        ('refs/heads/main', OTHER_SHA[:7], None),
        ('refs/heads/main', '0' * 40, None),
        ('refs/heads/feature/x', 'main', None),
    ],
)
def test_prod_source_resolution(relative, tmp_path, ref, branch, expected):
    result = _resolve(relative, tmp_path, ref=ref, branch=branch)
    if expected is None:
        assert result.returncode != 0
        assert (tmp_path / 'github-output').read_text() == ''
    else:
        assert result.returncode == 0, result.stderr
        assert (tmp_path / 'github-output').read_text() == f'sha={expected}\n'


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(['git', *args], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


@pytest.fixture
def checkout(tmp_path):
    origin = tmp_path / 'origin'
    origin.mkdir()
    _git(origin, 'init', '-q', '-b', 'main')
    _git(origin, '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-q', '--allow-empty', '-m', 'merged')
    clone = tmp_path / 'clone'
    _git(tmp_path, 'clone', '-q', str(origin), str(clone))
    merged = _git(clone, 'rev-parse', 'HEAD')
    _git(clone, '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-q', '--allow-empty', '-m', 'unmerged')
    unmerged = _git(clone, 'rev-parse', 'HEAD')
    return clone, merged, unmerged


@pytest.mark.parametrize('relative', PINNED_PROD_WORKFLOWS)
def test_prod_source_verifier_rejects_unmerged_and_mismatched_heads(relative, checkout, tmp_path):
    clone, merged, unmerged = checkout
    script = _source_verifier(relative)['run']
    github_env = tmp_path / 'github-env'

    def run(head: str, admitted: str, environment: str = 'prod') -> int:
        _git(clone, 'checkout', '-q', '--detach', head)
        env = {
            'PATH': '/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin',
            'HOME': str(tmp_path),
            'DEPLOY_ENVIRONMENT': environment,
            'ADMITTED_SHA': admitted,
            'GITHUB_ENV': str(github_env),
        }
        return subprocess.run(['bash', '-c', script], cwd=clone, env=env, capture_output=True, check=False).returncode

    assert run(merged, merged) == 0
    assert run(unmerged, unmerged) != 0
    assert run(merged, unmerged) != 0
    # Development keeps dispatching arbitrary branches.
    assert run(unmerged, '', environment='development') == 0
