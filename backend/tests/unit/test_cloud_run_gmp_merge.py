"""Merge independent GMP drop-ins with ordinary Git and exercise the deploy renderer."""

import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

from scripts.attach_cloud_run_gmp_sidecar import read_run_monitoring_config
from scripts.check_prometheus_gmp_keep import keep_branches, kept, profile_rules, redundant_keep_branches

ROOT = Path(__file__).resolve().parents[3]
DEPLOY = Path('backend/deploy')
COMMON = DEPLOY / 'cloud_run_gmp_sync_family.d'
PROFILE = DEPLOY / 'cloud_run_gmp_sync.yaml'


def _copy_profiles(root):
    (root / DEPLOY).mkdir(parents=True)
    for source in (ROOT / DEPLOY).glob('cloud_run_gmp_*'):
        if source.is_dir():
            shutil.copytree(source, root / DEPLOY / source.name)
        else:
            shutil.copy(source, root / DEPLOY)


def _branches(rules):
    return {branch for action, pattern in rules if action == 'keep' for branch in keep_branches(pattern.pattern)}


def test_both_merge_orders_preserve_every_branch(tmp_path):
    def git(*args):
        # A hook may have exported the parent repo's index or working tree.
        env = {k: v for k, v in os.environ.items() if not k.startswith('GIT_')}
        return subprocess.run(
            ['git', '-c', 'user.name=Test', '-c', 'user.email=test@example.org', *args],
            cwd=tmp_path,
            env=env,
            check=True,
            capture_output=True,
            text=True,
        ).stdout

    git('init', '-b', 'base')
    _copy_profiles(tmp_path)
    git('add', '.')
    git('commit', '-m', 'base')
    assert git('check-attr', 'merge', str(PROFILE)).strip().endswith(': unspecified')
    profiles = sorted((tmp_path / DEPLOY).glob('cloud_run_gmp_*.yaml'))
    original = {p: _branches(profile_rules(read_run_monitoring_config(p))) for p in profiles}
    sources = [tmp_path / COMMON, tmp_path / DEPLOY / 'cloud_run_gmp_sidecar.d']
    additions = {'A': 'feature_z_total', 'B': 'feature_a_total'}
    for branch, metric in additions.items():
        git('checkout', '-b', branch, 'base')
        for source in sources:
            drop_in = source / f'{metric}.keep'
            drop_in.write_text(metric + '\n')
            assert git('check-attr', 'merge', str(drop_in.relative_to(tmp_path))).strip().endswith(': unspecified')
        git('add', '.')
        git('commit', '-m', branch)

    rendered = []
    for ours, theirs in [('A', 'B'), ('B', 'A')]:
        git('checkout', '--detach', ours)
        git('merge', '--no-edit', theirs)
        assert not git('ls-files', '-u')
        payloads = {p: read_run_monitoring_config(p) for p in profiles}
        for profile, payload in payloads.items():
            rules = profile_rules(payload)
            assert _branches(rules) == original[profile] | set(additions.values())
            assert all(kept(rules, metric) for metric in additions.values())
            assert not redundant_keep_branches({profile.relative_to(tmp_path).as_posix(): rules})
        rendered.append(payloads)
    assert rendered[0] == rendered[1]


def test_renderer_ignores_branch_order(tmp_path):
    _copy_profiles(tmp_path)
    expected = read_run_monitoring_config(tmp_path / PROFILE)
    source = tmp_path / COMMON / '00-base.keep'
    source.write_text('\n'.join(reversed(source.read_text().splitlines())) + '\n')
    assert read_run_monitoring_config(tmp_path / PROFILE) == expected
    assert 'keepDirs' not in expected
    assert yaml.safe_load(expected)['kind'] == 'RunMonitoring'


@pytest.mark.parametrize('pattern', ['feature_.*', 'feature_a_total'])
def test_checker_reports_duplicate_and_redundant_drop_ins(tmp_path, pattern):
    _copy_profiles(tmp_path)
    (tmp_path / COMMON / 'first.keep').write_text('feature_.*\n')
    (tmp_path / PROFILE.with_suffix('.d') / 'second.keep').write_text(pattern + '\n')
    rules = profile_rules(read_run_monitoring_config(tmp_path / PROFILE))
    problems = redundant_keep_branches({PROFILE.as_posix(): rules})
    assert len(problems) == 1
    assert f"keep branch {pattern!r} is already covered" in problems[0]


def test_empty_directory_fails_even_with_other_profile_branches(tmp_path):
    _copy_profiles(tmp_path)
    for source in (tmp_path / COMMON).iterdir():
        source.unlink()
    with pytest.raises(ValueError, match='empty keep directory'):
        read_run_monitoring_config(tmp_path / PROFILE)


@pytest.mark.parametrize(
    'name', ['README.md', '.DS_Store', '.hidden.keep', 'UPPER.keep', 'bad name.keep', 'nested.keep', 'link.keep']
)
def test_unexpected_directory_entry_fails(tmp_path, name):
    _copy_profiles(tmp_path)
    entry = tmp_path / COMMON / name
    if name == 'nested.keep':
        entry.mkdir()
    elif name == 'link.keep':
        entry.symlink_to('00-base.keep')
    else:
        entry.write_text('feature_total\n')
    with pytest.raises(ValueError, match='unexpected entry'):
        read_run_monitoring_config(tmp_path / PROFILE)


@pytest.mark.parametrize(
    'content', ['', '\n', 'a|\n', 'a(\n', 'x' * 32769], ids=['empty', 'blank', 'empty-match', 'invalid', 'oversized']
)
def test_bad_or_oversized_source_cannot_be_deployed(tmp_path, content):
    _copy_profiles(tmp_path)
    (tmp_path / COMMON / '00-base.keep').write_text(content)
    with pytest.raises((ValueError, re.error)):
        read_run_monitoring_config(tmp_path / PROFILE)
