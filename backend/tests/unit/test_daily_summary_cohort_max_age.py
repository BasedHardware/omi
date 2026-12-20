import importlib
from datetime import datetime, timedelta, timezone

import utils.other.daily_summary_budget as budget

NOW = datetime(2026, 12, 14, 6, 0, tzinfo=timezone.utc)
THREE_HOURS_AGO = NOW - timedelta(hours=3)


def _reload(monkeypatch, value):
    if value is None:
        monkeypatch.delenv('DAILY_SUMMARY_COHORT_MAX_AGE_SECONDS', raising=False)
    else:
        monkeypatch.setenv('DAILY_SUMMARY_COHORT_MAX_AGE_SECONDS', value)
    return importlib.reload(budget)


def _queued_instants(module):
    cursor = {'cohorts': [{'cohort_utc': THREE_HOURS_AGO.isoformat(), 'parts': []}]}
    queue, _ = module.admit_cohorts(NOW, cursor, lambda _at: {})
    return [cohort.at for cohort in queue]


def test_unset_keeps_the_two_hour_bound_and_abandons_a_three_hour_old_cohort(monkeypatch):
    module = _reload(monkeypatch, None)
    assert module.JOB_CURSOR_TTL_SECONDS == 7200
    assert THREE_HOURS_AGO not in _queued_instants(module)


def test_env_raises_the_bound_so_a_three_hour_old_cohort_is_still_served(monkeypatch):
    try:
        module = _reload(monkeypatch, '64800')
        assert module.JOB_CURSOR_TTL_SECONDS == 64800
        assert THREE_HOURS_AGO in _queued_instants(module)
    finally:
        _reload(monkeypatch, None)
