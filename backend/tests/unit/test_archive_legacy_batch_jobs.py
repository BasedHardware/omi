from unittest.mock import Mock

import pytest
from google.api_core.exceptions import FailedPrecondition

from scripts.archive_legacy_batch_jobs import AGE, RETIRED_AT, STATES, archive

CUTOFF = RETIRED_AT - AGE


@pytest.mark.parametrize('state', STATES)
@pytest.mark.parametrize(
    'extra',
    [
        {'enqueued_at': CUTOFF + 1},
        {'enqueued_at': None},
        {'enqueued_at': float('nan')},
        {'ready_at': CUTOFF + 1},
        {'provider_intent': {'settled_at': CUTOFF + 1}},
        {'lease_until': RETIRED_AT + 1},
        {'state': 'committed'},
    ],
)
def test_recent_or_changed_job_stays_untouched(state, extra):
    snapshot = Mock()
    snapshot.to_dict.return_value = {'state': state, 'enqueued_at': CUTOFF, **extra}
    assert archive(snapshot, state, CUTOFF, apply=True) in {'changed', 'unknown_or_recent'}
    snapshot.reference.update.assert_not_called()


@pytest.mark.parametrize('state', STATES)
def test_boundary_is_metadata_only_and_concurrent_edits_win(state):
    snapshot = Mock()
    snapshot.to_dict.return_value = {'state': state, 'enqueued_at': CUTOFF, 'audio_uri': 'retained'}
    assert archive(snapshot, state, CUTOFF, apply=False) == 'eligible'
    snapshot.reference.update.assert_not_called()
    assert archive(snapshot, state, CUTOFF, apply=True) == 'archived'
    patch = snapshot.reference.update.call_args.args[0]
    assert set(patch) == {'state', 'merge_pending', 'archived_from', 'archived_at', 'dead_letter_reason'}
    assert patch['state'] == 'dead' and patch['merge_pending'] is False and patch['archived_from'] == state
    snapshot.reference.update.side_effect = FailedPrecondition('updated')
    assert archive(snapshot, state, CUTOFF, apply=True) == 'changed'
