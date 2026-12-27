"""A sealed live utterance arrives again in smaller phone files."""

import logging
from collections import Counter
from contextlib import nullcontext
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock

import pytest
from google.api_core.exceptions import Aborted
from database import conversations as db
from utils.sync import absorption_metrics as metrics, assignment, intake_completion, recording_lineage
from utils.batch_pipeline import projection_parts
from utils.conversations.v3 import triggers
from utils.sync.intake_completion import log_append_observations
from tests.unit.test_batch_pipeline_projection_donor_dedupe import batch_projection
from utils.batch_pipeline.audio import audio_unit, with_context

WORDS = [f'Word{i}' for i in range(62)]
SCOPE = 'final:batch:' + 'a' * 64
REF = ('users', 'u', 'conversations', 'live')


def live_line(key, start, end, words):
    return dict(
        id=key,
        start=start,
        end=end,
        text=' '.join(words),
        speaker_id=0,
        speaker='SPEAKER_00',
        is_user=False,
        speaker_id_scope=SCOPE,
    )


def prepare(lane):
    # End at 1040, reopen 16 minutes later. Original capture positions are unchanged.
    lane.projector.clock = lambda: 2002
    store = lane.client.rows
    store.pop(('users', 'u', 'conversations', 'donor'), None)
    live = store[REF]
    store[('users', 'u')]['private_cloud_sync_enabled'] = True
    live.update(
        private_cloud_sync_enabled=True,
        sync_live_target=True,
        recording=True,
        record_lane_owner='batch_live_v1',
        record_projection_revision=1,
        record_landed_units={'revision': 1, 'scopes': [SCOPE]},
        sync_content_revision=1,
        record_sealed_at=1047,
        record_units_landed_seal_at=1047,
        finished_at=live['started_at'] + timedelta(seconds=40),
        transcript_segments=[live_line('first', 11.05, 11.38, WORDS[:1]), live_line('rest', 11.38, 33.77, WORDS[1:])],
    )
    jobs = lane.namespace + '_jobs'
    results = lane.namespace + '_results'
    job = store.pop((jobs, 'segment'))
    entry = store.pop((results, 'segment'))
    ids = ['quiet', 'head', 'tail']
    store[lane.ledger.path]['batch_pipeline']['segment_ids'] = ids
    for idx, (key, at, length) in enumerate(zip(ids, [999.95, 1009.83, 1019.77], [9.9, 10.02, 15.62])):
        work = dict(
            deepcopy(job),
            segment_id=key,
            capture_at=at,
            duration_seconds=length,
            timing_store="sync",
            late_capture=True,
            enqueued_at=2001,
        )
        work['projection_binding'].update(segment_ids=ids)
        if idx == 0:
            work['result'] = {'outcome': 'silence'}
        store[(jobs, key)] = work
        store[(results, key)] = dict(
            deepcopy(entry),
            segment_id=key,
            capture_at=at,
            late_capture=True,
            result=work['result'],
            previous_segment_id=ids[idx - 1] if idx else None,
        )

    def audio(item):
        return with_context(
            audio_unit(item.capture_at, b'\0\0').wav,
            dict(
                lane.context,
                capture_at=item.capture_at,
                segment_id=item.segment_id,
                audio_start_seconds=990,
                audio_end_seconds=1040,
            ),
        )

    lane.projector.fetch_audio = audio


def project(lane, key, words, speaker="SPEAKER_00"):
    job = lane.client.rows[(lane.namespace + '_jobs', key)]
    if words:
        a, b = (1.2, 9.8) if key == 'head' else (0.1, 14.0)
        lane.payload.update(
            audio_seconds=job['duration_seconds'],
            speech_seconds=b - a,
            speech_spans=[dict(start=a, end=b)],
            words=[dict(word=' '.join(words), timestamp=[a, b])],
            diarization={'turns': [dict(start=a, end=b, speaker=speaker)]},
        )
    lane.projector.project(key)
    row = lane.client.rows[REF]
    lines = db.decode_transcript_segments_verified(
        'u', row['transcript_segments'], row.get('transcript_segments_compressed', False)
    )
    return [w for s in lines for w in s['text'].split()]


def counts():
    return Counter(
        {
            s.labels['result']: s.value
            for m in metrics.LATE_UPLOADS.collect()
            for s in m.samples
            if s.name.endswith('_total')
        }
    )


@pytest.mark.parametrize(
    'case',
    [
        'repeat',
        'kept_clock',
        'kept_no_link',
        'kept_multiple_speakers',
        'kept_too_short',
        'kept_no_proof',
        'fresh',
        'twice',
        'german',
        'units',
        'label',
        'song',
        'tv',
        'different',
        'disabled',
        'unbound_multi',
        'covered',
        'desktop',
        'overridden',
    ],
)
def test_committed_late_file_decision(batch_projection, monkeypatch, case):
    monkeypatch.setattr(triggers, 'committed_sync_assignment', lambda *args, **kwargs: None)
    lane = batch_projection
    prepare(lane)
    rows = lane.client.rows
    before = counts()
    project(lane, 'quiet', [])
    assert counts() == before
    base = WORDS.copy()
    if case == 'tv':
        base[:8] = 'Please bring those yellow flowers home before dinner'.split()
    if case == 'song':
        base[:8] = 'Sing about the red balloon above our garden'.split()
    if case == 'twice':
        base[22] = 'No'
    if case in ('units', 'german'):
        base[3] = '1mW' if case == 'units' else 'Maße'
    lines = [live_line('first', 11.05, 11.38, base[:1]), live_line('rest', 11.38, 33.77, base[1:])]
    rows[REF]['transcript_segments'] = lines
    head = base[:23]
    if case == 'repeat':
        lines[:] = [live_line('first', 11.05, 19.65, head)]
    if case in ('german', 'units'):
        head[3] = '1MW' if case == 'units' else 'Masse'
    if case == 'kept_clock':
        for name in ('_jobs', '_results'):
            rows[(lane.namespace + name, 'head')]['capture_at'] += 1
    elif case == 'kept_no_link':
        lane.context.pop('capture_evidence_claims')
    elif case == 'kept_multiple_speakers':
        rows[REF]['transcript_segments'][1]['speaker_id'] = 2
    elif case == 'kept_too_short':
        head = WORDS[:5]
    elif case == 'fresh':
        rows[(lane.namespace + '_results', 'head')]['late_capture'] = False
    elif case == 'different':
        head = head + ['additional']
    elif case == 'disabled':
        monkeypatch.setenv('SYNC_LINEAGE_LIVE_DEDUPE_ENABLED', 'false')
        monkeypatch.setenv('SYNC_SAFETY_WAL_DEDUPE_ENABLED', 'true')
        # Keep append observations active. Expose any accidental access to unset live coverage.
        monkeypatch.setattr(assignment, 'suppress', nullcontext)
    elif case == 'unbound_multi':
        lane.context.pop('capture_evidence_claims')
        lines[1]['speaker_id'] = 2
    elif case == 'covered':
        monkeypatch.setattr(assignment, 'capture_covered_indices', lambda *args, **kwargs: frozenset({0}))
    elif case == 'desktop':
        rows[REF]['source'] = 'desktop'
        rows[(lane.namespace + '_jobs', 'head')]['projection_binding'].update(source='desktop', client_platform='macos')
        lane.context.update(source='desktop', client_platform='macos')
    elif case == 'overridden':
        rows[REF].update(
            source='omi',
            client_device_id='pendant',
            is_locked=False,
            external_data={'recording_origin_id': 'synthetic-origin', 'recording_session_id': 'second'},
        )
        lane.context['conversation_id'] = 'stale'
        rows[(lane.namespace + '_jobs', 'head')]['projection_binding']['target_conversation_id'] = 'stale'

        def resolve(ids, start, length, uid, origin, target, source, device, locked, job, reasons):
            choice = recording_lineage.select_segment_targets(
                [rows[REF]],
                origin,
                {k: (start(k), start(k) + length(k)) for k in ids},
                stamped_target=target,
                source=source,
                client_device_id=device,
                is_locked=locked,
            )
            assert choice.binding_reasons == {ids[0]: 'stamp_overridden'}
            reasons.update(choice.binding_reasons)
            return choice.targets

        lane.planned.side_effect = resolve
    expected = case if case.startswith('kept_') or case == 'repeat' else 'kept_no_proof'
    expected = {'covered': 'kept_other', 'unbound_multi': 'kept_no_link'}.get(case, expected)
    silent = case in ('fresh', 'different', 'disabled', 'units', 'german')
    result = project(lane, 'head', head, 'SPEAKER_01' if case == 'label' else 'SPEAKER_00')
    assert Counter(result) == Counter(head if case == 'repeat' else base + head)
    assert counts() - before == ({} if silent else {expected: 1})
    assert '_batch_late_upload' not in repr(rows)
    assert "'late_upload':" not in repr(rows)
    if case in ('kept_no_proof', 'twice'):
        tail = base[22 if case == 'twice' else 23 :]
        result = project(lane, 'tail', tail)
        assert Counter(result) == Counter(base + head + tail)
        assert counts() - before == {'kept_no_proof': 2}
        for name in ('_jobs', '_results'):
            rows[(lane.namespace + name, 'tail')]['conversation_ids'] = ['live']
        lane.projector.project('tail')
        assert counts() - before == {'kept_no_proof': 2}


def test_failed_commit_does_not_count(batch_projection, monkeypatch):
    monkeypatch.setattr(triggers, 'committed_sync_assignment', lambda *args, **kwargs: None)
    lane = batch_projection
    prepare(lane)
    project(lane, 'quiet', [])
    before = counts()
    assign = db.assign_sync_conversation

    def abort(transaction, planned):
        assert planned[0]['_sync_lineage_dedupe']['late_upload'] == 'kept_no_proof'
        assert counts() == before
        raise RuntimeError('aborted')

    def fail_before_commit(uid, incoming, **kwargs):
        kwargs['after_assign'] = abort
        return assign(uid, incoming, **kwargs)

    monkeypatch.setattr(db, 'assign_sync_conversation', fail_before_commit)
    with pytest.raises(RuntimeError, match='aborted'):
        project(lane, 'head', WORDS[:23])
    assert counts() == before


def test_aborted_assignment_retries_and_counts_only_after_commit(batch_projection, monkeypatch):
    lane = batch_projection
    prepare(lane)
    monkeypatch.setattr(triggers, 'committed_sync_assignment', Mock())
    project(lane, 'quiet', [])
    before = counts()
    snapshot = deepcopy(lane.client.rows)
    transaction = lane.client.transaction
    attempts = []

    def retry_once(*args, **kwargs):
        tx = transaction(*args, **kwargs)
        tx._max_attempts = 2

        def commit():
            if not tx.has_written:
                return
            attempts.append(counts())
            if len(attempts) == 1:
                # The strict fixture applies writes immediately. Undo them before the SDK retries.
                lane.client.rows.clear()
                lane.client.rows.update(deepcopy(snapshot))
                tx.has_written = False
                for writes in (tx.sets, tx.creates, tx.updates, tx.deletes):
                    writes.clear()
                raise Aborted('synthetic conflict')

        tx._commit = commit
        return tx

    monkeypatch.setattr(lane.client, 'transaction', retry_once)
    classify = Mock(wraps=assignment.late_upload_result)
    monkeypatch.setattr(assignment, 'late_upload_result', classify)
    assert Counter(project(lane, 'head', WORDS[:23])) == Counter(WORDS + WORDS[:23])
    assert classify.call_count == 2
    assert attempts == [before, before]
    assert counts() - before == {'kept_no_proof': 1}


def test_only_fixed_labels_and_consumed_once(monkeypatch, caplog):
    caplog.set_level(logging.INFO)
    before = counts()
    assert set(before) == {
        'repeat',
        'kept_clock',
        'kept_no_link',
        'kept_multiple_speakers',
        'kept_too_short',
        'kept_no_proof',
        'kept_other',
    }
    marker = 'synthetic-private-marker'
    metrics.record_late_upload(marker)
    assert set(counts()) == set(before)
    row = {'_sync_lineage_dedupe': {'late_upload': 'repeat'}}
    log_append_observations(row)
    log_append_observations(row)
    assert counts() - before == {'repeat': 1}
    assert row == {}

    def unavailable():
        raise RuntimeError(marker)

    monkeypatch.setattr(metrics._LATE_RESULTS['repeat'], 'inc', unavailable)
    metrics.record_late_upload('repeat')
    assert counts() - before == {'repeat': 1}
    assert 'phase=emit_late_upload outcome=dropped' in caplog.text
    assert marker not in caplog.text


@pytest.mark.parametrize(
    'case',
    ['covered', 'unknown_scope', 'mixed_scopes', 'short', 'fillers', 'clock', 'bad_line', 'capitalized', 'punctuation'],
)
def test_observation_boundaries(case):
    words = WORDS[:8]
    if case == 'fillers':
        words = ['Go', 'now'] * 4
    if case == 'short':
        words = words[:-1]
    live = {
        'started_at': datetime.fromtimestamp(1000, timezone.utc),
        'transcript_segments': [live_line('first', 0, 20, words + WORDS[8:])],
        'record_projection_revision': 7,
        'record_landed_units': {'revision': 7, 'scopes': [SCOPE]},
    }
    segment = dict(start=0, end=4, timestamp=1000, text=' '.join(words))
    expected = 'kept_other'
    if case == 'unknown_scope':
        live['record_landed_units']['revision'] = 6
        expected = None
    if case == 'mixed_scopes':
        live['record_landed_units']['scopes'].append('different')
        expected = None
    if case in ('short', 'fillers'):
        expected = 'kept_too_short'
    if case == 'clock':
        segment['timestamp'] += 0.11
        expected = 'kept_clock'
    if case == 'bad_line':
        live['transcript_segments'][0].pop('text')
        expected = None
    if case == 'capitalized':
        segment['text'] = segment['text'].lower()
        expected = None
    if case == 'punctuation':
        segment['text'] += '!'
        expected = None
    assert metrics.late_upload_result(segment, live, bound=True, kept=True, covered=True) == expected


@pytest.mark.parametrize('fault', ['increment_and_log', 'classify', 'emit'])
def test_telemetry_failure_preserves_commit_wake_and_finish(batch_projection, monkeypatch, fault):
    lane = batch_projection
    prepare(lane)
    wake = Mock()
    monkeypatch.setattr(triggers, 'committed_sync_assignment', wake)
    project(lane, 'quiet', [])
    wake.reset_mock()
    lane.projector.finish_part.reset_mock()
    before = counts()
    broken = Mock(side_effect=RuntimeError('unavailable'))
    if fault == 'classify':
        monkeypatch.setattr(assignment, 'late_upload_result', broken)
    elif fault == 'emit':
        monkeypatch.setattr(intake_completion, 'record_late_upload', broken)
    else:
        monkeypatch.setattr(metrics._LATE_RESULTS['kept_no_proof'], 'inc', broken)
        monkeypatch.setattr(metrics.logger, 'warning', broken)
    assert Counter(project(lane, 'head', WORDS[:23])) == Counter(WORDS + WORDS[:23])
    assert lane.client.rows[REF]['sync_content_revision'] == 2
    assert broken.call_count == (2 if fault == 'increment_and_log' else 1)
    wake.assert_called_once()
    lane.projector.finish_part.assert_called_once()
    assert counts() == before


@pytest.mark.parametrize('record', [True, False], ids=['record-origin', 'multi-part'])
def test_excluded_projection_never_marks_assignment(batch_projection, monkeypatch, record):
    lane = batch_projection
    prepare(lane)
    project(lane, 'quiet', [])
    if record:
        lane.client.rows[(lane.namespace + '_jobs', 'head')]['projection_binding']['record_origin'] = True
    else:
        monkeypatch.setattr(projection_parts, 'split_result', lambda item, payload: [(item, payload)] * 2)

    class Inspected(Exception):
        pass

    def inspect(owner, incoming, **kwargs):
        assert ('_batch_replace_live' in incoming) is record
        assert '_batch_late_upload' not in incoming
        raise Inspected

    monkeypatch.setattr(db, 'assign_sync_conversation', inspect)
    with pytest.raises(Inspected):
        project(lane, 'head', WORDS[:23])


@pytest.mark.parametrize('case', ['four', 'excess_tokens', 'at_limit', 'uppercase', 'punctuated', 'clock', 'epoch'])
def test_retained_label_limits(case):
    words = WORDS[:8]
    if case == 'uppercase':
        words = 'Um Uh Hmm Well Okay The And So'.split()
    if case == 'punctuated':
        words = 'Um, Uh! Hmm. Well? Okay: The; And, So.'.split()
    origin = 1700000000 if case == 'epoch' else 1000
    reference = words + WORDS[8:16]
    if case in ('excess_tokens', 'at_limit'):
        reference = words + ['x'] * (248 + (case == 'excess_tokens'))
    lines = [live_line('first', 0, 20, reference)]
    if case == 'four':
        lines.extend(live_line(str(i), 20 + i, 21 + i, ['extra']) for i in range(3))
    live = dict(
        started_at=datetime.fromtimestamp(origin, timezone.utc),
        transcript_segments=lines,
        record_projection_revision=1,
        record_landed_units={'revision': 1, 'scopes': [SCOPE]},
    )
    segment = dict(
        text=' '.join(words), start=0, end=4, timestamp=origin + 0.1 if case in ('clock', 'epoch') else origin
    )
    expected = {'four': None, 'excess_tokens': None, 'uppercase': 'kept_too_short', 'punctuated': 'kept_too_short'}.get(
        case, 'kept_no_proof'
    )
    assert metrics.late_upload_result(segment, live, kept=True, bound=True, covered=False) == expected


@pytest.mark.parametrize('edge', ['prefix', 'suffix'])
@pytest.mark.parametrize('ms, expected', [(100, 'kept_no_proof'), (101, 'kept_clock')])
def test_matching_edge_clock(edge, ms, expected):
    origin = 1_700_000_000
    live = dict(
        started_at=datetime.fromtimestamp(origin, timezone.utc),
        transcript_segments=[live_line('reference', 0, 20, WORDS)],
        record_projection_revision=1,
        record_landed_units={'revision': 1, 'scopes': [SCOPE]},
    )
    offset, words = (0, WORDS[:8]) if edge == 'prefix' else (16, WORDS[-8:])
    segment = dict(start=0, end=4, timestamp=origin + offset + ms / 1000, text=' '.join(words))
    assert metrics.late_upload_result(segment, live, kept=True, bound=True, covered=False) == expected


def test_exact_limits_and_private_inputs(caplog):
    marker = 'synthetic-private-speech'
    words = [marker] + WORDS
    line = live_line('private-line-id', 0, 20, words + ['x'] * (256 - len(words)))
    live = dict(
        started_at=datetime.fromtimestamp(1000, timezone.utc),
        record_projection_revision=1,
        record_landed_units={'revision': 1, 'scopes': [SCOPE]},
        transcript_segments=[dict(line, speaker_id_scope='other')] * 63 + [line],
    )
    segment = dict(line, timestamp=1000)
    before = counts()
    with caplog.at_level(logging.INFO):
        result = metrics.late_upload_result(segment, live, kept=True, bound=True, covered=False)
        metrics.record_late_upload(result)
    assert counts() - before == {'kept_no_proof': 1}
    for private in (marker, line['id'], SCOPE):
        assert private not in caplog.text
        assert private not in repr(metrics.LATE_UPLOADS.collect())


def test_classification_caps_raw_input_and_stops_at_fourth_match():
    visited = []

    class Lines(list):
        def __iter__(self):
            for line in super().__iter__():
                visited.append(line)
                yield line

    live = dict(
        started_at=datetime.fromtimestamp(1000, timezone.utc),
        record_projection_revision=1,
        record_landed_units={'revision': 1, 'scopes': [SCOPE]},
    )
    line = live_line('first', 0, 10, WORDS[:8])
    segment = dict(line, timestamp=1000)

    def classify():
        return metrics.late_upload_result(segment, live, kept=True, bound=True, covered=False)

    live['transcript_segments'] = Lines([line] * 65)
    assert classify() is None and not visited
    live['transcript_segments'] = Lines([line] * 8)
    assert classify() is None and len(visited) == 4
    visited.clear()
    live['record_landed_units']['scopes'] = [SCOPE] * 1000
    assert classify() is None and not visited


def test_split_budget_is_shared_by_reference_lines():
    limits = []

    class Meter(str):
        def split(self, sep=None, maxsplit=-1):
            limits.append(maxsplit)
            return super().split(sep, maxsplit)

    a = live_line('a', 0, 1, WORDS[:8])
    b = live_line('b', 1, 3, WORDS[8:])
    a['text'] = Meter(a['text'])
    b['text'] = Meter('x ' * 1000)
    live = dict(
        started_at=datetime.fromtimestamp(1000, timezone.utc),
        record_projection_revision=1,
        record_landed_units={'revision': 1, 'scopes': [SCOPE]},
        transcript_segments=[a, b],
    )
    segment = dict(a, timestamp=1000)
    assert metrics.late_upload_result(segment, live, kept=True, bound=True, covered=False) is None
    assert limits == [256, 256, 248]
