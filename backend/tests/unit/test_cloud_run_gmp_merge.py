"""Exercise Git's actual union driver and the same renderer both deploy paths use."""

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
COMMON = DEPLOY / 'cloud_run_gmp_sync_family.keep'
PROFILE = DEPLOY / 'cloud_run_gmp_sync.yaml'


def _copy_profiles(root):
    (root / DEPLOY).mkdir(parents=True)
    for source in (ROOT / DEPLOY).glob('cloud_run_gmp_*'):
        shutil.copy(source, root / DEPLOY)


def _branches(rules):
    return {branch for action, pattern in rules if action == 'keep' for branch in keep_branches(pattern.pattern)}


@pytest.mark.parametrize('same_position', [True, False], ids=['same-line', 'different-lines'])
def test_both_merge_orders_preserve_every_branch(tmp_path, same_position):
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
    shutil.copy(ROOT / '.gitattributes', tmp_path)
    _copy_profiles(tmp_path)
    git('add', '.')
    git('commit', '-m', 'base')
    assert git('check-attr', 'merge', str(COMMON)).strip().endswith(': union')
    assert git('check-attr', 'merge', str(PROFILE)).strip().endswith(': unspecified')
    profiles = sorted((tmp_path / DEPLOY).glob('cloud_run_gmp_*.yaml'))
    original = {p: _branches(profile_rules(read_run_monitoring_config(p))) for p in profiles}
    sources = [tmp_path / COMMON, tmp_path / DEPLOY / 'cloud_run_gmp_sidecar.keep']
    additions = {'A': 'union_z_total', 'B': 'union_a_total'}
    for branch, metric in additions.items():
        git('checkout', '-b', branch, 'base')
        for source in sources:
            lines = source.read_text().splitlines()
            index = 1 if same_position or branch == 'A' else len(lines) - 1
            lines.insert(index, metric)
            source.write_text('\n'.join(lines) + '\n')
        git('commit', '-am', branch)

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


def test_renderer_deduplicates_across_sources_and_ignores_order(tmp_path):
    _copy_profiles(tmp_path)
    expected = read_run_monitoring_config(tmp_path / PROFILE)
    source = tmp_path / COMMON
    extra = (tmp_path / PROFILE.with_suffix('.keep')).read_text()
    source.write_text(extra + '\n'.join(reversed(source.read_text().splitlines())) + '\n' + extra)
    assert read_run_monitoring_config(tmp_path / PROFILE) == expected
    assert 'keepFiles' not in expected
    assert yaml.safe_load(expected)['kind'] == 'RunMonitoring'


@pytest.mark.parametrize(
    'content', ['', '\n', 'a|\n', 'a(\n', 'x' * 32769], ids=['empty', 'blank', 'empty-match', 'invalid', 'oversized']
)
def test_bad_or_oversized_source_cannot_be_deployed(tmp_path, content):
    _copy_profiles(tmp_path)
    (tmp_path / COMMON).write_text(content)
    with pytest.raises((ValueError, re.error)):
        read_run_monitoring_config(tmp_path / PROFILE)
