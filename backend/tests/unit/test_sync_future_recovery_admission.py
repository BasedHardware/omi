from dataclasses import replace
from models.conversation import Conversation

from utils.batch_pipeline import projection
from utils.batch_pipeline.contracts import Priority, ProjectionBinding, WorkItem
from utils.conversations.recorded_time import write_span
from utils.sync import live_overlap


def test_recovered_projection_uses_source_identity_and_exposes_unknown_date():
    item = WorkItem(
        'segment',
        'synthetic',
        1800000000,
        'gs://synthetic/audio',
        2,
        Priority.DEEP,
        conversation_id='receipt-source',
        capture_time_trust='untrusted',
    )
    binding = ProjectionBinding('synthetic', 'job', 'content', ('segment',))
    payload = {
        'audio_seconds': 2,
        'speech_seconds': 1,
        'words': [{'word': 'A recovered recording.', 'timestamp': [0, 1]}],
        'diarization': {'turns': [{'start': 0, 'end': 1, 'speaker': 'SPEAKER_00'}]},
    }
    first = projection.build_incoming(item, binding, payload)
    later = projection.build_incoming(replace(item, capture_at=item.capture_at + 100), binding, payload)
    assert first['id'] == later['id'] == 'receipt-source'
    assert first['capture_time_trust'] == 'untrusted' and first['clock'] == 'imported'
    span_patch = write_span({**first, 'sync_content_revision': 1, 'sync_bridge_pending': {'expires_at': 123}})
    assert span_patch['clock'] == 'imported'
    assert set(span_patch) == {'recorded_start', 'recorded_end', 'arrival_at', 'clock'}
    assert first['sync_clock_run'] == later['sync_clock_run'] == first['id']
    assert Conversation.model_validate(first).model_dump()['capture_time_trust'] == 'untrusted'
    neighbour = {**first, 'id': 'neighbour', 'sync_clock_run': 'receipt-other'}
    assert not live_overlap.compatible_capture(first, neighbour)
    # Old row readers already partition on sync_clock_run even without trust.
    assert first['sync_clock_run'] != neighbour['sync_clock_run']
