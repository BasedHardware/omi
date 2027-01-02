"""Released Home fallback sees terminal emptiness consistently across both wires."""

from copy import deepcopy
from datetime import datetime, timedelta, timezone

import pytest

from utils.conversations import home_step, legacy_empty_wire
from utils.batch_pipeline import empty_transcription

T0 = datetime(2026, 10, 30, 7, 56, tzinfo=timezone.utc)


def _row(cid, start, minutes, *, status='completed', title='T', overview='O', lines=None):
    lines = lines if lines is not None else [(0, 'We planned the launch.'), (60 * minutes - 30, 'Done.')]
    return {
        'id': cid,
        'status': status,
        'started_at': start,
        'finished_at': start + timedelta(minutes=minutes),
        'recorded_start': start,
        'recorded_end': start + timedelta(minutes=minutes),
        'structured': {'title': title, 'overview': overview, 'action_items': [{'description': 'Ship it'}]},
        'transcript_segments': [
            {'start': s, 'end': s + 5, 'text': t, 'is_user': i % 2 == 0, 'speaker': 'SPEAKER_01'}
            for i, (s, t) in enumerate(lines)
        ],
    }


def empty(**overrides):
    row = _row('empty', T0, 1, title='', overview='', lines=[])
    row.update(
        summary_blocked_reason='empty_output_exhausted',
        record_projection_revision=1,
        summary_output_present=False,
        notes_written_at=T0,
        episode_id='ep1',
    )
    row.update(
        server_batch_audio_closed=True,
        server_batch_audio_start=row['started_at'].timestamp(),
        server_batch_audio_end=row['finished_at'].timestamp(),
    )
    empty_transcription.stamp(
        row,
        row,
        {
            'start': row['started_at'].timestamp(),
            'end': row['finished_at'].timestamp(),
            'terminal_empty_outcome': 'silence',
        },
    )
    row.update(overrides)
    return row


def test_a_receipt_replaces_the_marker_of_a_recording_closed_without_audio():
    # Late audio reopened a recording that workerd had closed with the boolean marker.
    row = empty()
    receipt = row['record_transcription_empty']
    row['record_transcription_empty'] = True
    span = {
        'start': receipt['spans'][0]['start'],
        'end': receipt['spans'][0]['end'],
        'terminal_empty_outcome': 'silence',
    }
    empty_transcription.stamp(row, row, span)
    assert row['record_transcription_empty'] == receipt and empty_transcription.terminal(row)


def old_awaiting(row):
    """b78ea0112d82 home_member_fallback.dart:43-55, list/detail optional fields omitted."""
    return (
        row['status'] == 'completed'
        and not row.get('discarded')
        and not row.get('deleted')
        and not row.get('is_locked')
        and not row.get('summary_retryable')
        and not row.get('processing_deferred')
        and row.get('client_processing') is None
        and not row.get('photos')
        and not (row.get('structured') or {}).get('title', '').strip()
        and not (row.get('structured') or {}).get('overview', '').strip()
        and not any(s.get('text', '').strip() for s in row.get('transcript_segments') or [])
    )


def test_both_shapes_stop_old_fallback_without_mutating_stored_result():
    row = empty()
    before = deepcopy(row)
    assert old_awaiting(row)
    conversation = home_step.project(row)
    assert conversation['home_step'] == 'noise' and not old_awaiting(conversation)
    assert row == before
    assert conversation['structured']['overview'] == '' and conversation['transcript_segments'] == []


def test_owner_shape_before_after_preserves_gate_and_full_action_ids(monkeypatch):
    ready = {f'ready-{i}': _row(f'ready-{i}', T0 + timedelta(minutes=i), 1) for i in range(10)}
    noise = {f'noise-{i}': {**empty(), 'id': f'noise-{i}'} for i in range(3)}
    active = {'active': _row('active', T0 + timedelta(hours=2), 1, status='in_progress')}
    rows = {**ready, **noise, **active}
    assert len(rows) == 14
    monkeypatch.setenv('HOME_SETTLED_EMPTY_WIRE_ENABLED', 'false')
    before_list = [home_step.project(r) for r in [*ready.values(), *noise.values()]]
    assert any(old_awaiting(r) for r in before_list)  # old client: whole completed group Transcribing, count 13
    monkeypatch.delenv('HOME_SETTLED_EMPTY_WIRE_ENABLED')
    after_list = [home_step.project(r) for r in [*ready.values(), *noise.values()]]
    assert not any(old_awaiting(r) for r in after_list)


@pytest.mark.parametrize(
    'overrides',
    [
        {'summary_due_at': T0},
        {'summary_completed_at': T0},
        {'summary_output_present': True},
        {'record_transcription_empty': None},
        {'status': 'processing'},
        {'structured': {'title': 'User title'}},
    ],
)
def test_nonterminal_or_nonempty_title_is_unchanged(overrides):
    row = empty(**overrides)
    assert legacy_empty_wire.project(row, noise=True) == row


def test_noise_classification_and_curation_are_respected():
    row = empty(starred=True)
    assert home_step.project(row)['home_step'] == 'ready'
    assert home_step.project(row)['structured']['title'] == ''
    assert legacy_empty_wire.project(empty(), noise=False)['structured']['title'] == ''


def test_stt_empty_receipt_needs_no_summary_failure_to_fix_both_wires():
    row = empty(summary_blocked_reason=None)
    assert home_step.project(row)['home_step'] == 'noise'
    assert not old_awaiting(home_step.project(row))


def test_stt_only_noise_classification_rolls_back_with_wire_switch(monkeypatch):
    row = empty(summary_blocked_reason=None)
    monkeypatch.setenv('HOME_SETTLED_EMPTY_WIRE_ENABLED', 'false')
    assert home_step.classify(row) == 'transcribing'
    assert old_awaiting(home_step.project(row))
