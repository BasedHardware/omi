"""Count-only zero-span sample against an isolated Firestore database."""

from datetime import datetime, timezone
import time

import pytest

from tests.integration import test_batch_go_engine_emulator as go_emulator
from utils.batch_pipeline import zero_span_sample as sample

pytestmark = pytest.mark.integration
plane = go_emulator.plane


def test_zero_span_snapshot_is_bounded_and_read_only(plane, monkeypatch):
    client, _, uid = plane
    owner = client.collection('users').document(uid)
    conv = owner.collection('conversations').document('live')
    row = {
        'started_at': datetime.fromtimestamp(100, timezone.utc),
        'capture_evidence': {'origin': 'live'},
        'transcript_segments': [
            {'text': '声', 'speaker_id_scope': 'a' * 32 + ':3', 'start': 0.0, 'end': 9.0},
            {'text': 'upload', 'speaker_id_scope': 'sync:chunk', 'start': 9.0, 'end': 10.0},
        ],
        'unrelated': 'omit',
    }
    conv.set(row)
    owner.collection('conversations').document('later').set(
        dict(row, started_at=datetime.fromtimestamp(110, timezone.utc))
    )
    day = int(time.time()) // 86400
    api = client._firestore_api
    batch, query = api.batch_get_documents, api.run_query
    reads = []

    def count_batch(*args, **kwargs):
        assert kwargs['retry'] is None
        reads.append(len(kwargs['request']['documents']))
        return batch(*args, **kwargs)

    def count_query(*args, **kwargs):
        assert kwargs['retry'] is None
        reads.append(1)
        return query(*args, **kwargs)

    # The normal write path stamps Home metadata on the seed document.
    before = conv.get()
    with monkeypatch.context() as calls:
        calls.setattr(api, 'batch_get_documents', count_batch)
        calls.setattr(api, 'run_query', count_query)
        for target in ('live', None):
            reads.clear()
            got = sample._read(uid, target, 110, day)
            assert reads == ([3, 1, 1] if target else [3, 1, 1, 1])
            assert 'unrelated' not in got
            assert sample._coverage(uid, got, 100, 110) == 9
    after = conv.get()
    assert before.update_time == after.update_time and before.to_dict() == after.to_dict()
    for marker in [
        client.collection('legal_holds').document(uid),
        client.collection('account_deletions').document(uid),
        owner.collection('deleted_conversations').document('live'),
    ]:
        marker.set({'exists': True})
        assert sample._read(uid, None, 110, day) is None
        marker.delete()
    for excluded in [
        {'deleted_spans': [{'start': 0, 'end': 1}]},
        {'is_locked': True},
        {'deleted': True},
        {'uses_custom_stt': True},
    ]:
        conv.set(dict(row, **excluded))
        assert sample._read(uid, None, 110, day) is None
    conv.set(row)
    for policy in [
        {'private_cloud_sync_enabled': False},
        {'data_protection_level': 'e2ee'},
        {'migration_status': 'moving'},
    ]:
        owner.set(policy)
        assert sample._read(uid, None, 110, day) is None


def test_recording_precedes_newer_v3_card(plane):
    client, _, uid = plane
    conversations = client.collection('users').document(uid).collection('conversations')
    conversations.document('recording').set(
        {
            'recording': True,
            'started_at': datetime.fromtimestamp(100, timezone.utc),
            'transcript_segments': [{'text': '声', 'speaker_id_scope': 'a' * 32 + ':0', 'start': 0, 'end': 9}],
        }
    )
    conversations.document('card').set(
        {'started_at': datetime.fromtimestamp(102, timezone.utc), 'v3_derived': True, 'v3_recording_ids': ['recording']}
    )
    row = sample._read(uid, None, 110, int(time.time()) // 86400)
    assert row and sample._coverage(uid, row, 100, 110) == 9
