import asyncio
import json
from collections import deque
from hashlib import sha256
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from routers.listen import teardown_gaps
from routers.listen.contracts import ConversationCaptureOrigin, ListenSessionState
from routers.listen.transcripts import TranscriptProcessor
from utils.audio_timeline import CaptureTimeline

CID = '31b62dac-d72c-4dca-8adc-e2ab45b131d1'
BASE = 1_700_000_000.0


def segment(start=1, end=2, **fields):
    return (
        dict(start=BASE + start, end=BASE + end, _conversation_id=CID, audio_capture_run=0, text='private', id='secret')
        | fields
    )


@pytest.fixture
def pending():
    clock = CaptureTimeline(16000, next_sample=160000, anchors=[(0, BASE)])
    state = ListenSessionState(
        current_conversation_id=CID,
        capture_timeline=clock,
        capture_timeline_v2=True,
        conversation_capture_origins={CID: ConversationCaptureOrigin(BASE, True)},
        conversation_sample_ranges=deque([(0, 160000, CID)]),
    )
    processor = object.__new__(TranscriptProcessor)
    processor.host = SimpleNamespace(
        state=state,
        client_conversation_id=None,
        private_cloud_sync_enabled=True,
        request=SimpleNamespace(
            uid='account',
            device='device',
            owner_persistence_blocked=asyncio.Event(),
            owner_access_refused=asyncio.Event(),
        ),
    )
    processor.unsaved_segments = ()
    processor.segment_buffer = deque([segment()])
    processor._v2_legacy_fallback = deque()
    return processor, dict(id=CID, started_at=BASE, audio_timeline={'version': 2})


def summary(processor, row):
    count = len(processor.unsaved_segments) + len(processor.segment_buffer) + len(processor._v2_legacy_fallback)
    return json.loads(teardown_gaps.loss_details(processor, row, count, current_consent=True))


def test_disjoint_mixed_queues_redacted(pending):
    processor, row = pending
    processor.unsaved_segments = [segment(_conversation_id='old')]
    processor.segment_buffer.append(segment(4, 5, packet='data', audio='bytes'))
    processor._v2_legacy_fallback.append(segment(audio_alignment='unplaced'))
    assert summary(processor, row) == dict(
        recording_correlation_id=sha256(CID.encode()).hexdigest()[:16], gaps_s=[[1, 2], [4, 5]], unknown=2, omitted=0
    )


@pytest.mark.parametrize(
    'changes',
    [
        {'start': None},
        {'end': float('nan')},
        {'end': float('inf')},
        {'end': BASE + 1},
        {'start': BASE - 1},
        {'end': BASE + 11},
        {'_checkpoint_owner': 'other'},
        {'_conversation_id': None},
        {'audio_capture_run': None},
        {'audio_capture_run': -1},
        {'_provider_send_owner': 'old'},
        {'_capture_window_unavailable': True},
        {'audio_alignment': 'unplaced'},
    ],
)
def test_unknown_windows(pending, changes):
    processor, row = pending
    processor.segment_buffer[0].update(changes)
    assert summary(processor, row) == dict(unknown=1, omitted=0)


@pytest.mark.parametrize(
    'case',
    [
        'blocked',
        'refused',
        'deleted',
        'discarded',
        'consent',
        'client',
        'row',
        'resumed',
        'rotated',
        'stale',
        'marker',
        'cross_cut',
        'hiatus',
    ],
)
def test_generation_and_privacy(pending, case):
    processor, row = pending
    host = processor.host
    state = host.state
    if case == 'blocked':
        host.request.owner_persistence_blocked.set()
    elif case == 'refused':
        host.request.owner_access_refused.set()
    elif case in ('deleted', 'discarded'):
        row[case] = True
    elif case == 'consent':
        host.private_cloud_sync_enabled = False
    elif case == 'client':
        host.client_conversation_id = CID
    elif case == 'row':
        row['id'] = 'other'
    elif case == 'resumed':
        state.conversation_capture_origins[CID] = ConversationCaptureOrigin(BASE, False)
    elif case == 'rotated':
        state.conversation_sample_ranges[-1] = (0, 160000, 'other')
    elif case == 'stale':
        row['started_at'] = BASE - 1
    elif case == 'marker':
        del row['audio_timeline']
    elif case == 'cross_cut':
        state.conversation_sample_ranges = deque([(0, 24000, 'old'), (24000, 160000, CID)])
        state.conversation_capture_origins[CID] = ConversationCaptureOrigin(BASE + 1.5, True)
        row['started_at'] = BASE + 1.5
    elif case == 'hiatus':
        state.capture_timeline.anchors.append((24000, BASE + 5))
    assert summary(processor, row) == dict(unknown=1, omitted=0)


def test_legacy_requires_receiver_window(pending):
    processor, row = pending
    processor.host.state.capture_timeline_v2 = False
    del row['audio_timeline']
    processor.unsaved_segments = [dict(_capture_abs_start=BASE + 3, _capture_abs_end=BASE + 3.125)]
    result = summary(processor, row)
    assert result['gaps_s'] == [[3, 3.125]]
    assert result['unknown'] == 1


@pytest.mark.parametrize('valid,shown,unknown', [(True, 8, 0), (False, 0, 64)])
def test_limits(pending, valid, shown, unknown):
    processor, row = pending
    processor.segment_buffer = deque([segment() if valid else {}] * 500)
    result = summary(processor, row)
    assert len(result.get('gaps_s', [])) == shown
    assert result['unknown'] == unknown
    assert result['omitted'] == 500 - shown - unknown


def test_revocation_after_connect_suppresses_details(pending):
    processor, row = pending
    assert 'gaps_s' in summary(processor, row)
    assert processor.host.private_cloud_sync_enabled is True
    details = teardown_gaps.loss_details(processor, row, 1, current_consent=False)
    assert json.loads(details) == dict(unknown=1, omitted=0)


def test_observer_failure_is_redacted(pending, monkeypatch):
    monkeypatch.setattr(teardown_gaps, '_recording', Mock(side_effect=RuntimeError('private')))
    assert summary(*pending) == dict(unknown=1, omitted=0)


@pytest.mark.parametrize('empty', [False, True])
def test_clear_with_only_connection_consent_preserves_counts_and_cleanup(pending, caplog, empty):
    processor, row = pending
    for name in (
        'photo_buffer',
        'current_session_segments',
        'suggested_segments',
        'cache',
        'language_cache',
        'translation_service',
    ):
        setattr(processor, name, Mock())
    if empty:
        processor.segment_buffer.clear()
    processor.clear(teardown_row=row)
    processor.translation_service.clear_session_cache.assert_called_once()
    assert not processor.segment_buffer
    lines = [r.getMessage() for r in caplog.records if 'Live transcript lost' in r.getMessage()]
    assert len(lines) == int(not empty)
    if lines:
        assert lines[0] == 'Live transcript lost 1 unsaved segment(s) reason=other {"unknown":1,"omitted":0}'
