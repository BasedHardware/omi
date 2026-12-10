"""Shifted-clock canary: classification with a stubbed pytest runner, plus the clock hook itself."""

from datetime import date, datetime, timezone

import pytest

from scripts import clock_canary

RECAP = 'tests/unit/test_recap.py::test_recent_window'
STABLE = 'tests/unit/test_recap.py::test_shape'
BROKEN = 'tests/unit/test_other.py::test_broken_today'


def _committed_lever_is_live() -> bool:
    """A simulated hardcoded-date bomb: a committed expiry compared with the wall clock."""
    return datetime.now(timezone.utc).date() <= date(2026, 12, 12)


def stub_runner(failures_by_clock):
    calls = []

    def run(targets, clock):
        calls.append((tuple(targets), clock))
        return {node for node in failures_by_clock.get(clock, set()) if any(node.startswith(t) for t in targets)}

    run.calls = calls
    return run


def test_shifted_failure_that_passes_today_is_a_clock_bomb():
    runner = stub_runner({'+8d': {RECAP, BROKEN}, None: {BROKEN}})

    report = clock_canary.run_canary(['tests/unit/test_recap.py', 'tests/unit/test_other.py'], ['+8d'], runner)

    assert report.bombs == {RECAP: ['+8d']}
    assert report.shifted_only_unknown == {BROKEN: ['+8d']}
    assert not report.ok
    # Only the shifted failures are re-run at the real clock.
    assert runner.calls[1] == ((BROKEN, RECAP), None)


def test_clean_run_does_not_rerun_and_is_ok():
    runner = stub_runner({})

    report = clock_canary.run_canary(['tests/unit/test_recap.py'], ['+8d', '+400d'], runner)

    assert report.ok and report.bombs == {}
    assert [clock for _, clock in runner.calls] == ['+8d', '+400d']


def test_allowlisted_flip_is_reported_but_not_a_bomb_and_stale_entries_fail():
    runner = stub_runner({'+400d': {RECAP}})
    allowlist = {RECAP: 'deliberate yearly window', STABLE: 'used to follow the calendar'}

    report = clock_canary.run_canary(['tests/unit/test_recap.py'], ['+400d'], runner, allowlist)

    assert report.bombs == {}
    assert report.allowed == {RECAP: ['+400d']}
    assert report.stale_allowlist == [STABLE]
    assert not report.ok


def test_allowlist_entries_outside_the_run_are_not_stale():
    report = clock_canary.run_canary(
        ['tests/unit/test_other.py'], ['+8d'], stub_runner({}), {RECAP: 'deliberate yearly window'}
    )

    assert report.ok


def test_allowlist_requires_a_reason(tmp_path):
    path = tmp_path / 'allow.txt'
    path.write_text(f'# comment\n\n{RECAP} deliberate weekly expiry\n')
    assert clock_canary.load_allowlist(path) == {RECAP: 'deliberate weekly expiry'}

    path.write_text(f'{RECAP} short\n')
    with pytest.raises(ValueError, match='reason of at least 10 characters'):
        clock_canary.load_allowlist(path)


def test_committed_allowlist_is_valid():
    clock_canary.load_allowlist()


def test_clock_target_accepts_day_shifts_and_instants():
    now = datetime(2026, 12, 9, 12, tzinfo=timezone.utc)

    assert clock_canary.clock_target('+8d', now) == datetime(2026, 12, 17, 12, tzinfo=timezone.utc)
    assert clock_canary.clock_target('400', now).date() == date(2028, 1, 13)
    assert clock_canary.clock_target('2026-12-13T00:30:00Z') == datetime(2026, 12, 13, 0, 30, tzinfo=timezone.utc)
    assert clock_canary.clock_target('2026-12-13T00:30') == datetime(2026, 12, 13, 0, 30, tzinfo=timezone.utc)


def test_failed_nodes_reads_the_short_summary():
    output = '\n'.join(
        [
            '..F.E',
            f'FAILED {RECAP} - AssertionError: window',
            f'ERROR {BROKEN} - fixture missing',
            'FAILED',
            '1 failed, 1 error, 3 passed',
        ]
    )

    assert clock_canary.failed_nodes(output) == {RECAP, BROKEN}


def test_normal_runs_leave_the_wall_clock_alone(pytestconfig):
    if pytestconfig.getoption('--shift-clock'):
        pytest.skip('this session runs under the clock canary')
    hooks = [plugin for plugin in pytestconfig.pluginmanager.get_plugins() if hasattr(plugin, '_clock_canary')]
    assert hooks, 'tests/conftest.py clock canary hook not registered'
    assert all(plugin._clock_canary is None for plugin in hooks)


def test_shifted_clock_flips_a_simulated_hardcoded_date_bomb():
    pytest.importorskip('time_machine')
    traveller = clock_canary.start_clock_shift('2026-12-12T23:00:00Z')
    try:
        assert _committed_lever_is_live()
    finally:
        traveller.stop()
    traveller = clock_canary.start_clock_shift('2026-12-13T00:30:00Z')
    try:
        assert datetime.now(timezone.utc).date() == date(2026, 12, 13)
        assert not _committed_lever_is_live()
    finally:
        traveller.stop()
