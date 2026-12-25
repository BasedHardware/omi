"""Late speech of a person on the Python engine: the projector keeps it out of every conversation that exists."""

from dataclasses import asdict, replace
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock

import pytest

from config import historical_tier
from database import conversations
from tests.unit.test_batch_pipeline_projection_donor_dedupe import batch_projection  # noqa: F401
from utils.batch_pipeline import projection
from utils.batch_pipeline.contracts import ProjectionBinding
from utils.sync.capture import chunk_identity
from utils.sync.clock_run import OWN_RUN_PREFIX, clock_run_from_path, estimated_clock

RUN = OWN_RUN_PREFIX + 'a' * 64
ROWS = ('users', 'u', 'conversations')


@pytest.fixture
def late(batch_projection, monkeypatch):  # noqa: F811
    lane = batch_projection
    lane.projector.clock = lambda: lane.work.capture_at + 50 * 86400
    lane.context['conversation_id'] = None
    monkeypatch.setattr(lane.projector, 'fetch_audio', Mock(side_effect=AssertionError('no provider manifest')))
    # The hint names the neighbour, as production's lookup by time would.
    monkeypatch.setattr(
        conversations,
        'get_closest_fenced_conversation_to_timestamps',
        lambda *a: {'id': 'neighbour'} if (*ROWS, 'neighbour') in lane.client.rows else None,
    )
    lane.webhooks = Mock()
    monkeypatch.setattr(projection, 'dispatch_batch_realtime_webhooks', lane.webhooks)

    def project(own_run):
        binding = replace(lane.binding, target_conversation_id=None, own_run=own_run)
        work = replace(lane.work, requires_compute_admission=False)
        lane.client.rows[(f'{lane.namespace}_jobs', 'segment')].update(
            work.to_dict(), projection_binding=asdict(binding)
        )
        lane.projector.project('segment')
        receipt = lane.client.rows[(f'{lane.namespace}_results', 'segment')]['projection']
        return receipt, lane.client.rows[(*ROWS, receipt['conversation_id'])]

    lane.project_late = project
    return lane


def neighbour(lane):
    """An ordinary phone conversation at the very same time, which assignment would join."""
    at = datetime.fromtimestamp(lane.work.capture_at, timezone.utc)
    row = dict(
        id='neighbour',
        source=lane.binding.source,
        client_device_id=lane.binding.client_device_id,
        is_locked=False,
        status='completed',
        created_at=at,
        started_at=at - timedelta(seconds=5),
        finished_at=at + timedelta(seconds=5),
        sync_content_revision=1,
        transcript_segments=[dict(start=0, end=4, text='What is here already.', speaker_id=0, is_user=False)],
        structured={'title': 'Kept'},
    )
    conversations.assign_sync_conversation('u', row, firestore_client=lane.client)
    return row['id']


@pytest.mark.parametrize('own_run', [None, RUN])
def test_only_the_mark_keeps_the_speech_out_of_a_neighbour(late, own_run):
    neighbour(late)
    kept = {path: dict(row) for path, row in late.client.rows.items() if path[:3] == ROWS}
    receipt, row = late.project_late(own_run)
    if own_run is None:
        assert not receipt['created']  # the control: without the mark assignment changes a row that exists
        return
    assert receipt['created'] and receipt['conversation_id'] not in {path[-1] for path in kept}
    assert {path: late.client.rows[path] for path in kept} == kept
    words = conversations.decode_transcript_segments_verified(
        'u', row['transcript_segments'], bool(row.get('transcript_segments_compressed'))
    )
    assert [word['text'] for word in words] == ['Fresh projected speech is also preserved.']


def test_the_new_conversation_is_quiet_and_keeps_the_recorders_clock(late):
    _, row = late.project_late(RUN)
    assert historical_tier.is_historical(row) and row['terminal_no_derived_effects'] is True
    assert row['clock'] == 'device'
    late.webhooks.assert_not_called()


def test_an_ordinary_row_of_the_same_second_keeps_its_id():
    args = ('u', 'omi', 'pendant', False, 1020.0)
    assert chunk_identity(*args) != chunk_identity(*args, clock_run=RUN)


def test_a_phone_cannot_name_an_own_run():
    assert clock_run_from_path(f'audio_clke{RUN}_1700000000.bin') is None
    assert estimated_clock('abc123') and not estimated_clock(RUN) and not estimated_clock(None)


@pytest.mark.parametrize(
    'fields',
    [
        {'own_run': 'own-short'},
        {'own_run': RUN, 'target_conversation_id': 'c'},
        {'own_run': RUN, 'record_origin': True},
    ],
)
def test_an_own_run_never_names_a_conversation(fields):
    with pytest.raises(ValueError, match='own run'):
        ProjectionBinding('u', 'job', 'content', ('segment',), **fields)
