"""Whole-tree run and unit tests of the real-clock budget check (scripts/check_real_clock_budget.py)."""

from __future__ import annotations

import pytest

from scripts import check_real_clock_budget as check

_OFFENDER = 'module.REQUEST_TIMEOUT_SECONDS = 0.05\n'
_KEY = 'tests/unit/test_new.py::<module>::REQUEST_TIMEOUT_SECONDS=0.05'


# A codebase scan: runs in the slow-guardrail lane (tests/slow_guardrail_manifest.txt).
@pytest.mark.slow
def test_the_whole_tree_matches_the_allowlist() -> None:
    assert check.main([]) == 0


@pytest.fixture
def tree(tmp_path, monkeypatch):
    unit = tmp_path / 'backend/tests/unit'
    unit.mkdir(parents=True)
    allowlist = unit / 'real_clock_budget_allowlist.txt'
    allowlist.write_text('')
    monkeypatch.setattr(check, 'BACKEND_ROOT', tmp_path / 'backend')
    monkeypatch.setattr(check, 'TESTS_ROOT', tmp_path / 'backend/tests')
    monkeypatch.setattr(check, 'ALLOWLIST_PATH', allowlist)

    def run(*changed: str) -> int:
        listing = tmp_path / 'changed.txt'
        listing.write_text('\n'.join(changed))
        return check.main(['--changed-files', str(listing)])

    return unit, allowlist, run


def test_a_changed_test_file_with_a_tiny_budget_fails_the_pull_request(tree, capsys) -> None:
    unit, _, run = tree
    (unit / 'test_new.py').write_text(_OFFENDER)
    assert run('backend/tests/unit/test_new.py') == 1
    assert _KEY in capsys.readouterr().err
    (unit / 'test_new.py').write_text(_OFFENDER.replace('0.05', '0.5'))
    assert run('backend/tests/unit/test_new.py', 'backend/tests/unit/test_deleted.py') == 0


def test_an_allowlisted_file_that_was_fixed_or_deleted_leaves_a_stale_entry(tree, capsys) -> None:
    unit, allowlist, run = tree
    allowlist.write_text(f'{_KEY}  # TODO(someone): #22767 reason\n')
    (unit / 'test_new.py').write_text(_OFFENDER)
    assert run('backend/tests/unit/test_new.py') == 0
    (unit / 'test_new.py').unlink()
    assert run('backend/tests/unit/test_new.py') == 1
    assert 'stale allowlist entry' in capsys.readouterr().err


def test_a_changed_file_run_ignores_files_outside_the_diff(tree) -> None:
    # Stage 1 runs in a sparse checkout: allowlisted files the diff does not touch are absent there, not deleted.
    unit, allowlist, run = tree
    allowlist.write_text(f'{_KEY}  # TODO(someone): #22767 reason\n')
    assert run('backend/tests/unit/test_other.py', 'backend/utils/module.py') == 0
    assert check.main([]) == 1
    allowlist.write_text('')
    (unit / 'test_new.py').write_text(_OFFENDER)
    assert run('backend/tests/unit/test_other.py') == 0
    assert check.main([]) == 1


def test_allowlist_entries_are_unique_and_owned() -> None:
    owned = (_KEY, 'TODO(someone): #22767 reason')
    assert check.problems({_KEY}, [owned]) == []
    assert [p.split(':')[0] for p in check.problems({_KEY}, [owned, owned])] == ['duplicate allowlist entry']
    assert 'comment must be' in check.problems({_KEY}, [(_KEY, 'no owner')])[0]
    assert 'malformed' in check.problems({'x'}, [('x', owned[1])])[0]


_SAMPLE = '''
import asyncio, os
from unittest.mock import patch

module.SYNC_JOB_HANDLER_BUDGET_SECONDS = 0.05

def test_flagged(monkeypatch):
    module.REQUEST_TIMEOUT_SECONDS = 0.02
    monkeypatch.setattr(module, 'DAILY_SUMMARY_USER_BUDGET_SECONDS', 0.05)
    monkeypatch.setattr('pkg.mod.FIRST_EVENT_TIMEOUT_SECONDS', 0.01)
    monkeypatch.setenv('STT_ROUTING_REDIS_TIMEOUT_SECONDS', '0.1')
    os.environ['WINDOW_DEADLINE_SECONDS'] = '0.2'
    with patch.object(module, 'PROBE_TIMEOUT', 1e-2), patch('pkg.mod.LIST_BUDGET', new=0.3):
        pass
    with patch.dict(os.environ, {'POST_TIMEOUT_SECONDS': '0.05'}):
        pass
    drain_tasks(tasks, timeout=0.1)

class TestShape:
    def test_method(self):
        shaped.Budget(deadline_seconds=0.01)

async def test_not_flagged(monkeypatch):
    module.REQUEST_TIMEOUT_SECONDS = 0.5
    module.REQUEST_TIMEOUT_SECONDS = 0
    module.RETRY_COUNT = 0.05
    timeout = 0.05
    await asyncio.wait_for(task, timeout=0.05)
    done.wait(timeout=0.01)
    queue.get(timeout=0.01)
    client.post.assert_called_once_with(url, timeout=0.2)
    await asyncio.sleep(0.01)
    monkeypatch.setenv('STT_TIMEOUT_SECONDS', 'off')

def test_fake_clock_is_exempt(monkeypatch):
    now = [0.0]
    monkeypatch.setattr(module.time, 'monotonic', lambda: now[0])
    module.SYNC_JOB_HANDLER_BUDGET_SECONDS = 0.05

def test_injected_clock_is_exempt():
    fetch(timeout_seconds=0.1, clock=fake)

@freeze_time('2026-10-20')
def test_frozen_by_decorator_is_exempt():
    module.SYNC_JOB_HANDLER_BUDGET_SECONDS = 0.05

def test_real_clock_mapping_is_not_a_fake(monkeypatch):
    deps = {'monotonic': time.monotonic}
    module.AUDIO_TIMELINE_ACK_TIMEOUT_SECONDS = 0.05

def test_clock_none_is_not_a_fake():
    fetch(timeout_seconds=0.2, clock=None)

def test_real_clock_via_new_is_not_a_fake():
    with patch.object(module, 'monotonic', new=time.monotonic):
        module.NEW_KW_TIMEOUT_SECONDS = 0.05

def test_parenthesized_real_clock_is_not_a_fake():
    fetch(timeout_seconds=0.3, clock=(time.monotonic))

def test_fake_clock_via_new_is_exempt():
    with patch.object(module, 'monotonic', new=lambda: 0.0):
        module.NEW_KW_TIMEOUT_SECONDS = 0.05

def test_more_spellings(monkeypatch):
    with patch.object(module, 'KW_TIMEOUT_SECONDS', new=0.02):
        pass
    module.PAREN_TIMEOUT_SECONDS = (0.05)
    with patch.dict('os.environ', {'STR_ENV_TIMEOUT': '0.02'}):
        pass
    with patch.dict(os.environ, KW_ENV_DEADLINE=' +0.03'):
        pass
    module.UNDERSCORE_BUDGET = 1_0e-2
'''


def test_scanner_flags_the_flaky_shapes_and_skips_harness_waits() -> None:
    found = check.scan_bytes('tests/unit/sample.py', _SAMPLE.encode('utf-8'))
    prefix = 'tests/unit/sample.py::'
    assert found == {
        prefix + '<module>::SYNC_JOB_HANDLER_BUDGET_SECONDS=0.05',
        prefix + 'test_flagged::REQUEST_TIMEOUT_SECONDS=0.02',
        prefix + 'test_flagged::DAILY_SUMMARY_USER_BUDGET_SECONDS=0.05',
        prefix + 'test_flagged::FIRST_EVENT_TIMEOUT_SECONDS=0.01',
        prefix + 'test_flagged::STT_ROUTING_REDIS_TIMEOUT_SECONDS=0.1',
        prefix + 'test_flagged::WINDOW_DEADLINE_SECONDS=0.2',
        prefix + 'test_flagged::PROBE_TIMEOUT=0.01',
        prefix + 'test_flagged::LIST_BUDGET=0.3',
        prefix + 'test_flagged::POST_TIMEOUT_SECONDS=0.05',
        prefix + 'test_flagged::timeout=0.1',
        prefix + 'TestShape.test_method::deadline_seconds=0.01',
        prefix + 'test_real_clock_mapping_is_not_a_fake::AUDIO_TIMELINE_ACK_TIMEOUT_SECONDS=0.05',
        prefix + 'test_clock_none_is_not_a_fake::timeout_seconds=0.2',
        prefix + 'test_real_clock_via_new_is_not_a_fake::NEW_KW_TIMEOUT_SECONDS=0.05',
        prefix + 'test_parenthesized_real_clock_is_not_a_fake::timeout_seconds=0.3',
        prefix + 'test_more_spellings::KW_TIMEOUT_SECONDS=0.02',
        prefix + 'test_more_spellings::PAREN_TIMEOUT_SECONDS=0.05',
        prefix + 'test_more_spellings::STR_ENV_TIMEOUT=0.02',
        prefix + 'test_more_spellings::KW_ENV_DEADLINE=0.03',
        prefix + 'test_more_spellings::UNDERSCORE_BUDGET=0.1',
    }


@pytest.mark.parametrize(
    'snippet',
    [
        b'module.REQUEST_TIMEOUT_SECONDS = (0.05)',
        b'drain_tasks(tasks, timeout=(0.05))',
        b"patch('pkg.mod.LIST_BUDGET', new=(0.05))",
        b"monkeypatch.setenv('X_TIMEOUT', ' +0.05')",
        b'module.X_BUDGET = 1_0e-2',
        b"patch.object(module, 'X_TIMEOUT', new=0.02)",
    ],
)
def test_prefilter_admits_every_spelling_the_visitor_flags(snippet: bytes) -> None:
    assert check._might_match(snippet)
    assert check.scan_bytes('x.py', snippet), snippet


def test_prefilter_matches_name_then_small_value_shapes_only() -> None:
    assert not check._might_match(b'module.REQUEST_TIMEOUT_SECONDS = 5\nvalue = 0.05\n')
    assert check._might_match(b'REQUEST_TIMEOUT_SECONDS: float = 0.05')
    assert check._might_match(b"patch.dict(os.environ, {'POST_TIMEOUT_SECONDS': '0.05'})")
    assert check._might_match(b"patch('pkg.mod.LIST_BUDGET', new=0.3)")
    assert not check._might_match(b'TIMEOUT = 1.5')
    assert not check._might_match(b'TIMEOUT = 10.05')
    assert check._might_match(b'TIMEOUT = .05')
    assert check._might_match(b"setattr(\n    module,\n    'X_TIMEOUT',\n    5e-2,\n)")
