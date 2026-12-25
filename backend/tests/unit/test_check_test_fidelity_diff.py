"""Behavior of the diff guard, including real Git hunk boundaries."""

from pathlib import Path
import subprocess
import sys

import pytest

from scripts.check_test_fidelity_diff import violations


@pytest.mark.parametrize(
    'source',
    [
        "Path('utils/job.py').read_text()",
        "(ROOT / 'utils' / 'job.py').read_text(encoding='utf8')",
        "source = ROOT / 'router.py'\nopen(source, 'r')",
        "open('routers/sync.py')",
        "inspect.getsource(router)",
        "from inspect import getsource\ngetsource(handler)",
        "# test-fidelity: allow  \ninspect.getsource(router)",
        "'''# test-fidelity: allow fake'''\ninspect.getsource(router)",
    ],
)
def test_flags_source_inspection(source):
    assert len(list(violations(source))) == 1


@pytest.mark.parametrize(
    'source',
    [
        "open('fixtures/input.py')",
        "(HERE / 'fixtures' / 'sample.py').read_text()",
        "Path('schema.json').read_text()",
        "open('generated.py', 'w')",
        "Path('generated.py').open(mode='w')",
        "# inspect.getsource(router)\nexample = \"open('job.py')\"",
        "# test-fidelity: allow tests the AST linter\ninspect.getsource(router)",
        "client.patch('/v1/test')\n" * 16,
    ],
)
def test_allows_fixtures_writes_and_justified_meta_tests(source):
    assert not list(violations(source))


def test_new_file_patch_budget_counts_decorators_and_contexts_once():
    source = (
        "@patch('worker.run')\n" * 13
        + "def test_it():\n    with mock.patch.object(worker, 'run'):\n        patch('x')\n"
    )
    assert not list(violations(source))
    source += "    monkeypatch.setattr(worker, 'run', fake)\n"
    assert len(list(violations(source))) == 1
    assert not list(violations(source, added={17}))


@pytest.mark.parametrize(
    'read',
    [
        "Path(METRICS).read_text()",
        "(BACKEND / METRICS).read_text()",
        "open(os.path.join(BACKEND, METRICS))",
    ],
)
def test_added_path_or_read_is_checked_without_reflagging_legacy_calls(read):
    source = f"METRICS = 'utils/metrics.py'\n{read}\nassert True\n"
    assert list(violations(source, added={1}))
    assert list(violations(source, added={2}))
    assert not list(violations(source, added={3}))


def test_path_bindings_follow_assignment_order_and_function_scope():
    source = """ROOT = Path('utils')
def test_first():
    source = ROOT / 'metrics.py'
    source.read_text()
    source = Path('fixtures/input.py')
    source.read_text()
def test_other():
    source = Path('fixtures/other.py')
    source.read_text()
"""
    assert [line for line, _ in violations(source, added={3})] == [4]
    assert not list(violations(source, added={5, 8}))


def test_only_new_test_hunks_are_guarded(tmp_path):
    script = Path(__file__).resolve().parents[2] / 'scripts/check_test_fidelity_diff.py'

    def git(*args):
        subprocess.run(['git', *args], cwd=tmp_path, check=True)

    def check(*args):
        return subprocess.run([sys.executable, script, *args], cwd=tmp_path, capture_output=True, text=True)

    git('init', '-q')
    tests = tmp_path / 'backend/tests/unit'
    tests.mkdir(parents=True)
    legacy = tests / 'test_legacy.py'
    legacy.write_text("inspect.getsource(old)\n" + "patch('legacy')\n" * 16)
    git('add', '.')
    git('-c', 'user.name=Test', '-c', 'user.email=test@example.com', 'commit', '-qm', 'base')
    with legacy.open('a') as stream:
        stream.write('assert True\n')
    outside = tmp_path / 'backend/service.py'
    outside.write_text('inspect.getsource(outside)\n')
    assert check('--base', 'HEAD').returncode == 0
    with legacy.open('a') as stream:
        stream.write("open('prod.py')\n")
    git('mv', str(legacy), str(tests / 'test_renamed.py'))
    new = tests / 'test_new.py'
    new.write_text("patch('x')\n" * 16)
    git('add', str(new))
    result = check('--base', 'HEAD')
    assert result.returncode == 1 and 'test_renamed.py:19:' in result.stdout and 'test_new.py:16:' in result.stdout
    assert 'test_renamed.py:1:' not in result.stdout and 'service.py' not in result.stdout
    assert check(str(outside)).returncode == 0
    assert check(str(new)).returncode == 1
