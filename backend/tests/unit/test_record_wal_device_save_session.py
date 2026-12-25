"""SCA-9435, wider save: a session id the recording was not started with, bound to it by the server."""

from copy import deepcopy
from datetime import timedelta

import pytest

from database import record_wal_handoff as receipts
from tests.unit.test_record_wal_device_save import (  # noqa: F401
    MISSED,
    changed,
    client,
    nothing_saved,
    outcome,
    phone,
    refused,
    rollover,
    world,
)
from tests.unit.test_record_wal_handoff import CID, NS, ROW_PATH, UID
from tests.unit.test_record_wal_rollover import ORIGIN, session
from tests.unit.test_recording_time_owner import read_rows

OTHER = 'other-session'


@pytest.fixture
def other(changed, monkeypatch):  # noqa: F811
    read_rows(monkeypatch, changed.rows, UID)
    changed.rows[session(OTHER)] = dict(changed.rows[session(ORIGIN)], recording_session_id=OTHER, conversation_id=CID)
    send = changed.send
    changed.send = lambda: send(params=dict(conversation_id=CID, recording_session_id=OTHER))
    return changed


def test_an_id_the_server_bound_to_this_recording_is_enough(other):
    response, result = outcome(other.send)
    refused(response, MISSED)
    assert result == ['saved']
    (job,) = other.rows[ROW_PATH]['record_wal_device_original_ids_v1']
    assert receipts.published_ids(other.rows[ROW_PATH]) == []  # never listed for playback
    stored = other.rows[(NS + '_intakes', job)]
    # The copy says which id sent it, and keeps the recording it belongs to.
    assert (stored['recording_origin_id'], stored['conversation_id']) == (OTHER, CID)


@pytest.mark.parametrize(
    'change',
    [
        dict(conversation_id='its-own'),  # a second phone on the account
        dict(conversation_id=None),
        dict(uid='another-account'),
        dict(recording_session_id='renamed'),
        None,
    ],
)
def test_any_other_binding_is_refused(other, change):
    if change is None:
        del other.rows[session(OTHER)]
    else:
        other.rows[session(OTHER)].update(change)
    before = deepcopy(other.rows)
    response, result = outcome(other.send)
    refused(response)
    assert result == ['skip_origin']
    nothing_saved(other, before)


@pytest.mark.parametrize('deleted', [False, True])
def test_audio_from_after_the_id_moved_to_a_later_recording_is_not_saved_here(other, deleted):
    start = other.capture - timedelta(seconds=30)
    if deleted:
        path = ('users', UID, 'deleted_conversations', 'later')
        other.rows[path] = dict(conversation_id='later', started_at=start, deleted_at=other.capture + timedelta(days=1))
    else:
        other.rows[(*ROW_PATH[:-1], 'later')] = dict(
            other.rows[ROW_PATH],
            id='later',
            started_at=start,
            finished_at=start + timedelta(minutes=5),
            external_data=dict(recording_origin_id=OTHER),
        )
    before = deepcopy(other.rows)
    response, result = outcome(other.send)
    refused(response)
    assert result == ['skip_window']
    nothing_saved(other, before)
