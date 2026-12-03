"""Real grouping and strict transactions over synthetic storage and Firestore."""

from copy import deepcopy
from concurrent.futures import Future
from unittest.mock import Mock

import pytest

from config.playback_index import read_mode
from database import record_projection_rebuild as jobs
from database.batch_pipeline_privacy import privacy_owner_key
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
from utils import audio_index as index
from utils.sync import playback_metadata as demand

ROW = ('users', 'u', 'conversations', 'c')
USER = ROW[:2]


def chunk(stamp):
    return {'timestamp': stamp, 'size': 32000, 'path': f'chunks/u/c/{stamp}.batch.bin', 'generation': 1}


@pytest.fixture
def world(monkeypatch):
    client = StrictFirestore(
        {
            USER: {'private_cloud_sync_enabled': True},
            ROW: {
                'id': 'c',
                'audio_files': [],
                'private_cloud_sync_enabled': True,
                'status': 'completed',
                'record_lane_owner': 'batch_sync_v1',
                'record_upload_sessions': {'live': True},
            },
        }
    )
    listing = Mock(return_value=[chunk(100)])
    monkeypatch.setattr(jobs, 'get_firestore_client', lambda: client)
    monkeypatch.setattr(index, 'list_sources', listing)
    monkeypatch.setattr(index, 'wake_v3', Mock())
    monkeypatch.setattr(
        demand, '_index_coordinators', {mode: demand.DemandCoordinator(index_mode=mode) for mode in ('shadow', 'serve')}
    )
    monkeypatch.setenv('PLAYBACK_INDEX_READ_DERIVE', 'serve')
    return client, listing


def test_shadow_is_read_only_and_serve_heals_lost_push_then_verified_growth(world):
    client, listing = world
    before = deepcopy(client.rows)
    counter = index.ATTEMPTS.labels('shadow', 'urls', 'filled')
    start = counter._value.get()
    assert index.check_open('u', 'c', 'shadow', 'urls') == 'filled'
    assert counter._value.get() == start + 1
    assert client.rows == before
    index.wake_v3.assert_not_called()
    assert index.check_open('u', 'c', 'serve', 'urls') == 'filled'
    initial = deepcopy(client.rows[ROW]['audio_files'])
    assert initial[0]['chunk_timestamps'] == [100]
    assert client.rows[ROW]['record_upload_sessions'] == {'live': True}
    assert index.check_open('u', 'c', 'serve', 'urls') == 'match'
    assert len(client.transactions) == 1
    listing.return_value.append(chunk(101))
    assert index.check_open('u', 'c', 'serve', 'urls') == 'grew'
    grown = deepcopy(client.rows[ROW]['audio_files'])
    assert initial[0]['id'] in grown[0]['legacy_ids']
    assert grown[0]['source_fingerprint'] != initial[0]['source_fingerprint']
    listing.return_value[0]['generation'] = 2
    listing.return_value.append(chunk(102))
    assert index.check_open('u', 'c', 'serve', 'urls') == 'lost'
    listing.return_value.clear()
    assert index.check_open('u', 'c', 'serve', 'urls') == 'lost'
    assert client.rows[ROW]['audio_files'] == grown


def test_unversioned_legacy_identity_is_stable(world):
    client, listing = world
    del listing.return_value[0]['generation']
    assert index.check_open('u', 'c', 'serve', 'urls') == 'filled'
    old = deepcopy(client.rows[ROW])
    assert index.check_open('u', 'c', 'serve', 'urls') == 'match'
    assert client.rows[ROW] == old
    assert len(client.transactions) == 1


@pytest.mark.parametrize('late', [True, False])
@pytest.mark.parametrize(
    ('fence', 'outcome'),
    [
        ('tombstone', 'gone'),
        ('missing', 'gone'),
        ('deleted', 'gone'),
        ('discarded', 'gone'),
        ('is_locked', 'held'),
        ('user_consent', 'held'),
        ('row_consent', 'held'),
        ('purging', 'held'),
        ('v3_derived', 'held'),
        ('deleted_spans', 'held'),
        ('v3_audio_purge_pending', 'held'),
    ],
)
def test_owner_fences_before_listing_and_at_commit(world, late, fence, outcome):
    client, listing = world

    def fence_owner():
        if fence == 'tombstone':
            client.rows[USER + ('deleted_conversations', 'c')] = {'deleted': True}
        elif fence == 'missing':
            client.rows.pop(ROW)
        elif fence == 'purging':
            client.rows[('batch_pipeline_privacy', privacy_owner_key('u'))] = {'purging': True}
        elif fence in {'user_consent', 'row_consent'}:
            client.rows[USER if fence == 'user_consent' else ROW]['private_cloud_sync_enabled'] = False
        else:
            client.rows[ROW][fence] = True

    if late:

        def list_then_change(*args):
            fence_owner()
            return [chunk(100)]

        listing.side_effect = list_then_change
    else:
        fence_owner()
    assert index.refresh('u', 'c', 'serve', 'urls')[0] == outcome
    assert listing.call_count == int(late)
    assert not client.rows.get(ROW, {}).get('audio_files')
    index.wake_v3.assert_not_called()


def test_partial_error_and_lost_cas_do_not_publish(world, monkeypatch):
    client, listing = world
    listing.return_value = []
    assert index.check_open('u', 'c', 'serve', 'urls') == 'no_objects'
    for exc, label in [(ValueError(), 'partial'), (TimeoutError(), 'partial'), (OSError(), 'error')]:
        listing.side_effect = exc
        assert index.check_open('u', 'c', 'serve', 'urls') == label
    listing.side_effect = None
    listing.return_value = [chunk(100)]
    apply = Mock(side_effect=index.AudioFilesChanged())
    monkeypatch.setattr(jobs, 'apply_index', apply)
    assert index.check_open('u', 'c', 'serve', 'urls') == 'conflict'
    assert apply.call_count == 2
    assert not client.rows[ROW]['audio_files']


def test_warm_returns_committed_files_after_failed_wake(world, monkeypatch):
    client, _ = world
    client.rows[ROW]['recording'] = True
    index.wake_v3.side_effect = OSError('enqueue unavailable')
    fallback = Mock()
    monkeypatch.setattr(index, 'record_fallback', fallback)
    fills = index.ATTEMPTS.labels('serve', 'completion', 'filled')
    before = fills._value.get()

    files = index.warm('u', 'c', 'completion')

    assert files and files == client.rows[ROW]['audio_files']
    assert fills._value.get() == before + 1
    fallback.assert_called_once_with(
        component='audio_merge',
        from_mode='v3_wake',
        to_mode='stored_index',
        reason='enqueue_failed',
        outcome='degraded',
    )


@pytest.mark.parametrize('operation', ['refresh', 'check_open'])
def test_unexpected_error_logs_only_its_type(world, monkeypatch, caplog, operation):
    _, listing = world
    error = RuntimeError('private exception detail')
    if operation == 'refresh':
        listing.side_effect = error
    else:
        monkeypatch.setattr(jobs, 'index_owner', Mock(side_effect=error))
    assert index.check_open('u', 'c', 'shadow', 'detail') == 'error'
    assert [r.message for r in caplog.records if r.name == index.__name__] == [
        f'event=playback_index operation={operation} exception_type=RuntimeError'
    ]


def test_v3_card_refreshes_claimed_recording_only_and_retries_planner(world):
    client, listing = world
    card = ROW[:-1] + ('card',)
    client.rows[card] = {'id': 'card', 'v3_derived': True, 'recording_pieces': [], 'v3_recording_ids': ['c']}
    before = deepcopy(client.rows[card])
    client.rows[ROW].update(recording=True, claims=[{'conversation_id': 'other'}])
    index.check_open('u', 'card', 'serve', 'detail')
    listing.assert_not_called()
    client.rows[ROW]['claims'] = [{'conversation_id': 'card'}]
    index.check_open('u', 'card', 'shadow', 'detail')
    index.wake_v3.assert_not_called()
    index.check_open('u', 'card', 'serve', 'detail')
    index.wake_v3.assert_called_once_with('u', 'c')
    index.check_open('u', 'c', 'serve', 'urls')
    assert index.wake_v3.call_count == 1
    index.check_open('u', 'card', 'serve', 'detail')
    assert index.wake_v3.call_count == 2
    assert client.rows[card] == before


def test_detail_waits_for_fill_and_cooldown_serves_fresh_row_without_listing(world):
    client, listing = world
    assert demand.derive_on_open('u', 'c', client.rows[ROW], 'detail') == 'filled'
    assert client.rows[ROW]['audio_files']
    assert demand.derive_on_open('u', 'c', client.rows[ROW], 'urls') is None
    assert listing.call_count == 1


@pytest.mark.parametrize('value', [None, '', 'wrong', 'off'])
def test_off_or_invalid_never_submits(world, monkeypatch, value):
    client, listing = world
    if value is None:
        monkeypatch.delenv('PLAYBACK_INDEX_READ_DERIVE')
    else:
        monkeypatch.setenv('PLAYBACK_INDEX_READ_DERIVE', value)
    assert read_mode() == 'off'
    assert demand.derive_on_open('u', 'c', client.rows[ROW], 'detail') is None
    listing.assert_not_called()


def test_background_check_returns_immediately_and_deduplicates_while_running(world, monkeypatch):
    client, _ = world
    task = Future()
    submit = Mock(return_value=task)
    monkeypatch.setattr(demand, 'submit_with_context', submit)
    row = {**client.rows[ROW], 'audio_files': [{'id': 'cached'}]}
    assert demand.derive_on_open('u', 'c', row, 'urls') is None
    assert demand.derive_on_open('u', 'c', row, 'urls') is None
    assert submit.call_count == 1
    task.set_result('match')
    demand.derive_on_open('u', 'c', row, 'urls')
    assert submit.call_count == 1


@pytest.mark.parametrize('recording', [True, False])
def test_serve_batch_replay_wakes_only_recordings_without_rewriting(world, recording):
    from utils.batch_pipeline.record_projection_rebuild import project_sync_playback

    client, _ = world
    client.rows[ROW]['recording'] = recording
    index.wake_v3.side_effect = OSError('wake unavailable')
    assert project_sync_playback('u', 'c', recording=recording) == 'applied'
    index.wake_v3.reset_mock(side_effect=True)

    assert project_sync_playback('u', 'c', recording=recording) == 'unchanged'
    assert len(client.transactions) == 1
    if recording:
        index.wake_v3.assert_called_once_with('u', 'c')
    else:
        index.wake_v3.assert_not_called()


def test_batch_holds_and_exhaustion_leave_no_marker_in_serve(world, monkeypatch):
    from utils.batch_pipeline import record_projection_rebuild as batch

    client, listing = world
    mark = Mock(side_effect=AssertionError)
    monkeypatch.setattr(jobs, 'mark_due', mark)
    client.rows[USER]['private_cloud_sync_enabled'] = False
    batch.persist_sync_playback('u', 'c', client.rows[ROW])
    listing.assert_not_called()
    client.rows[USER]['private_cloud_sync_enabled'] = True
    listing.side_effect = OSError()
    batch.persist_sync_playback('u', 'c', client.rows[ROW])
    listing.assert_called_once()
    mark.assert_not_called()


def test_missing_card_pieces_rebuilt_by_real_planner_after_source_fill(world):
    from datetime import datetime, timedelta, timezone
    from utils.conversations.v3 import planner

    client, _ = world
    start = datetime.fromtimestamp(100, timezone.utc)
    end = start + timedelta(seconds=1)
    client.rows[ROW].update(started_at=start, recording=True)
    window = {
        'lines': [
            {'conversation_id': 'c', 'segment': {'text': 'synthetic', 'is_user': True}, 'start': start, 'end': end}
        ],
        'title': 'Fixture',
        'line': 'Fixture',
        'kind': 'conversation',
        'finished': True,
    }
    card = planner.build('u', window, {'c': client.rows[ROW]})
    assert not card['recording_pieces']
    client.rows[ROW[:-1] + (card['id'],)] = card
    client.rows[ROW]['claims'] = [{'conversation_id': card['id'], 'start': start, 'end': end}]
    assert index.check_open('u', card['id'], 'serve', 'detail') == 'card'
    index.wake_v3.assert_called_once_with('u', 'c')
    rebuilt = planner.build('u', window, {'c': client.rows[ROW]}, card)
    (part,) = rebuilt['recording_pieces']
    assert part == {
        'recording_id': 'c',
        'audio_file_id': client.rows[ROW]['audio_files'][0]['id'],
        'start': 0,
        'end': 1,
    }
    assert not card['audio_files']
    index.check_open('u', card['id'], 'serve', 'urls', missing_pieces=False)
    index.wake_v3.assert_called_once()
