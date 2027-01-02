"""Experiment ``receipt_long_poll``: a finished legacy job wakes the waiter apid serves.

Off (the default) a finished legacy job publishes no wake.
"""

from unittest.mock import Mock

import pytest

from config import reliability_experiments
from database import sync_jobs

EXPERIMENT = 'receipt_long_poll'


@pytest.mark.parametrize('on', [False, True])
def test_finished_legacy_job_publishes_a_wake_only_with_the_experiment(monkeypatch, on):
    monkeypatch.setenv('OMI_ENV_STAGE', 'local')
    if on:
        monkeypatch.setenv(reliability_experiments.ENV, EXPERIMENT)
    else:
        monkeypatch.delenv(reliability_experiments.ENV, raising=False)
    redis = Mock()
    monkeypatch.setattr(sync_jobs, 'r', redis)
    sync_jobs._cleanup_terminal_segments('job-1', {'status': 'completed', 'uid': 'owner'})
    if on:
        redis.publish.assert_called_once_with(sync_jobs.receipt_channel('owner'), 'job-1')
    else:
        redis.publish.assert_not_called()
