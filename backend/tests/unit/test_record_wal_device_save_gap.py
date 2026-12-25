"""SCA-9435, wider save: audio up to 30 minutes outside its recording, clear of every other one."""

from copy import deepcopy
from datetime import timedelta

import pytest

from tests.unit.test_record_wal_device_save import (  # noqa: F401
    MISSED,
    changed,
    client,
    nothing_saved,
    outcome,
    phone,
    refused,
    rolled_over,
    rollover,
    world,
)
from tests.unit.test_record_wal_handoff import ROW_PATH, UID
from tests.unit.test_record_wal_rollover import ORIGIN
from tests.unit.test_recording_time_owner import read_rows
from utils.batch_pipeline import record_wal_device_save as save

MINUTE = timedelta(minutes=1)


@pytest.fixture
def gap(changed, monkeypatch):  # noqa: F811
    """The id began in an earlier recording that ended an hour before. The server started this one 10 minutes late."""
    read_rows(monkeypatch, changed.rows, UID)
    rolled_over(changed, changed.capture - 60 * MINUTE)
    changed.rows[ROW_PATH].update(started_at=changed.capture + 10 * MINUTE, finished_at=changed.capture + 20 * MINUTE)
    return changed


def neighbor(case, start, end):
    return dict(
        case.rows[ROW_PATH],
        id='neighbor',
        started_at=case.capture + start * MINUTE,
        finished_at=case.capture + end * MINUTE,
    )


def test_audio_just_outside_its_recording_is_saved_under_it_and_still_refused(gap):
    response, result = outcome(gap.send)
    refused(response, MISSED)
    assert result == ['saved'] and all(f'/{ROW_PATH[-1]}/' in name for name in gap.bucket.rows)


@pytest.mark.parametrize('merged', [False, True])
def test_audio_a_neighbor_holds_is_not_saved_here(gap, merged):
    row = neighbor(gap, -5, 5)
    if merged:
        row.update(deleted=True, sync_merged_into='elsewhere')
    gap.rows[(*ROW_PATH[:-1], 'neighbor')] = row
    before = deepcopy(gap.rows)
    response, result = outcome(gap.send)
    refused(response)
    assert result == ['skip_window']
    nothing_saved(gap, before)


def test_audio_a_deleted_recording_may_have_held_is_not_brought_back(gap):
    gap.rows[('users', UID, 'deleted_conversations', 'neighbor')] = dict(
        conversation_id='neighbor', deleted_at=gap.capture + 60 * MINUTE, started_at=gap.capture - 5 * MINUTE
    )
    before = deepcopy(gap.rows)
    response, result = outcome(gap.send)
    refused(response)
    assert result == ['skip_window']
    nothing_saved(gap, before)


def test_a_recording_deleted_during_the_save_leaves_no_copy(gap):
    def delete():
        gap.rows[('users', UID, 'deleted_conversations', 'neighbor')] = dict(
            conversation_id='neighbor', deleted_at=gap.capture + 60 * MINUTE, started_at=gap.capture - 5 * MINUTE
        )

    gap.bucket.after_upload = delete
    response, result = outcome(gap.send)
    refused(response)
    assert result == ['failed'] and not gap.bucket.rows


@pytest.mark.parametrize(
    'why, change',
    [
        (
            'too far',
            lambda case: case.rows[ROW_PATH].update(
                started_at=case.capture + timedelta(seconds=save.WINDOW_SECONDS + 1)
            ),
        ),
        ('overlaps the earlier one', lambda case: rolled_over(case, case.capture - MINUTE / 2)),
        (
            'part of the earlier one was deleted',
            lambda case: case.rows[(*ROW_PATH[:-1], ORIGIN)].update(deleted_spans=[[1, 2]]),
        ),
    ],
)
def test_the_other_limits_still_hold(gap, why, change):
    change(gap)
    before = deepcopy(gap.rows)
    response, result = outcome(gap.send)
    refused(response)
    assert result == ['skip_window'], why
    nothing_saved(gap, before)
