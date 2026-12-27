"""Phone uploads and final record transcripts share a recording clock."""

from copy import deepcopy
from dataclasses import asdict, replace
from datetime import datetime, timedelta, timezone

import pytest

from tests.unit.test_batch_pipeline_hold_recovery import (  # noqa: F401 (real_projection is a fixture)
    AUTOMATIC_DISCARDS,
    _automatically_discarded,
    _projected_segments,
    real_projection,
)
from utils.batch_pipeline.live_projection import replace_record
from utils.batch_pipeline.record_upload_lines import LANDINGS, LINES, uncovered
from utils.sync.assignment_errors import SyncAssignmentConflict

T0 = datetime(2026, 3, 14, 9, 0, tzinfo=timezone.utc)
START = T0.timestamp()
PHONE, SERVER, SOCKET = 'final:batch:phone-chunk', 'final:batch:server-unit', 'socket:0'


def line(scope, start, end, text, **extra):
    return {
        'id': f'{scope}-{start}',
        'start': start,
        'end': end,
        'text': text,
        'speaker': 'SPEAKER_00',
        'speaker_id': 0,
        'speaker_id_scope': scope,
        'is_user': True,
        **extra,
    }


def recording(*segments, **extra):
    return {
        'id': 'rec',
        'recording': True,
        'record_lane_owner': 'batch_live_v1',
        'source': 'omi',
        'status': 'completed',
        'data_protection_level': 'standard',
        'started_at': T0,
        'finished_at': T0 + timedelta(minutes=5),
        'sync_recorded_end_at': T0 + timedelta(minutes=5),
        'sync_content_revision': 1,
        'transcript_segments': list(segments),
        **extra,
    }


def land(row, segments, *, shift=0, **span):
    incoming = {'id': 'rec', 'started_at': T0 + timedelta(seconds=shift), 'transcript_segments': deepcopy(segments)}
    return replace_record(row, incoming, {'start': START, 'end': START + 300, **span})[0]


def text(row):
    return [segment['text'] for segment in row['transcript_segments']]


@pytest.mark.parametrize('scope', ['final:batch:' + 'a' * 64, 'sync:phone', PHONE])
@pytest.mark.parametrize('server_first', [False, True])
def test_phone_piece_survives_relanding_without_recorded_end(scope, server_first):
    shared = line(scope, 1, 4, 'we both heard this')
    only = line(scope, 12, 16, 'bring the blue folder')
    if scope == PHONE:
        only['audio_source'] = {'type': 'sync', 'id': 'piece'}
    server = [line(SERVER, 1, 4, 'We both heard this.')]
    row = recording(sync_recorded_end_at=None)
    if server_first:
        row = land(row, server)
    # Stored state after the upload joins. The recorded end is optional.
    row['transcript_segments'].extend([deepcopy(shared), deepcopy(only)])
    for unit_scope in (SERVER, SERVER, 'final:batch:second', 'final:batch:second', SERVER):
        row = land(row, [line(unit_scope, 1, 4, 'We both heard this.')])
        assert text(row) == ['We both heard this.', only['text']]
        assert row['transcript_segments'][1] == only


@pytest.mark.parametrize(
    'protection',
    [
        {'has_transcript_corrections': True},
        {'structured': {'action_items': [{'source_segment_ids': ['anchor']}]}},
        {'note_claims': [{'id': 'claim'}]},
        {'apps_results': [{'app_id': 'notes'}]},
        {'translation_materializations': {'fr': {'state': 'done'}}},
    ],
)
def test_uncovered_anchor_keeps_its_voice_and_text(protection):
    only = line(
        PHONE, 10, 14, 'edited by hand', id='anchor', speaker_label_source='manual', person_id='sam', is_user=False
    )
    row = recording(only, **protection)
    for _ in range(2):
        row = land(row, [line(SERVER, 1, 5, 'other speech')])
        assert row['transcript_segments'] == [only]


def test_upload_switch_is_read_on_each_landing(monkeypatch):
    row = recording(line('sync:phone', 11, 19, 'only copy'))
    server = [line(SERVER, 0, 9, 'Server line.')]
    monkeypatch.setenv('RECORD_UPLOAD_WORDS_ENABLED', 'off')
    assert text(land(row, server)) == ['Server line.']
    monkeypatch.delenv('RECORD_UPLOAD_WORDS_ENABLED')
    assert text(land(row, server)) == ['Server line.', 'only copy']


@pytest.mark.parametrize('shift', [5, 20])
def test_shifted_repeat_uses_recording_clock(shift):
    phone = line(PHONE, 1, 4, 'The door_is open!')
    result = land(recording(phone), [line(SERVER, 1, 4, 'the dooris open')], shift=shift)
    assert text(result) == ['the dooris open']


def test_similar_speech_and_short_repeats_are_replaced():
    row = recording(line(PHONE, 1, 4, 'please bring the red folder tomorrow'), line(PHONE, 10, 10.2, 'yes'))
    server = [line(SERVER, 7, 9, 'please take the blue folder tomorrow'), line(SERVER, 10, 10.2, 'yes')]
    for _ in range(5):
        row = land(row, server)
        assert text(row) == [s['text'] for s in server]


def test_sparse_overlap_keeps_phone_line_until_another_unit_covers_it():
    phone = line('sync:phone', 11, 14, 'bring the blue folder', audio_source={'type': 'sync'})
    thin = line(SERVER, 0, 24, 'hello')
    row = land(recording(phone), [thin])
    assert row['transcript_segments'][1] == phone
    for scope in ('final:batch:second', 'final:batch:second', SERVER):
        row = land(row, [line(scope, 0, 24, 'hello bring the blue folder')])
        assert text(row) == ['hello bring the blue folder']


@pytest.mark.parametrize(
    'other,keep',
    [
        ('明日の会議は木曜日に変更しました', False),
        ('今日の昼は公園で食べよう', True),
    ],
)
def test_japanese_character_windows(other, keep):
    phone = line(PHONE, 1, 4, '明日の会議は木曜日に変更しました')
    result = land(recording(phone), [line(SERVER, 21, 24, other)])
    assert (phone in result['transcript_segments']) == keep


def test_dense_letters_without_spaces_and_empty_text():
    phone = line(PHONE, 0, 4, '明日の会議は木曜日に変更しました')
    # The midpoint is outside the phone line, but many of the letters are inside.
    final = line(SERVER, 0, 9, '今朝から空が晴れていたので子供たちと遠くまで散歩に行きました')
    result = land(recording(phone, line(PHONE, 15, 16, '___!?')), [final])
    assert text(result) == [final['text']]


def test_protected_pass_without_a_match_never_appends_raw_asr(monkeypatch):
    phone = line(PHONE, 12, 15, 'corrected by hand')
    row = recording(phone, has_transcript_corrections=True)
    server = [line(SERVER, 1, 4, 'raw text')]
    for setting in ('off', 'on'):
        monkeypatch.setenv('RECORD_UPLOAD_WORDS_ENABLED', setting)
        assert text(land(row, server)) == [phone['text']]


def test_silence_keeps_only_phone_lines_and_excludes_deleted_speech():
    phone = line(PHONE, 1, 4, 'phone')
    row = recording(phone, line(SOCKET, 5, 8, 'provisional'))
    assert land(row, [])['transcript_segments'] == [phone]
    row['deleted_spans'] = [{'start': T0, 'end': T0 + timedelta(seconds=30), 'conversation_id': 'gone'}]
    assert text(land(row, [])) == []
    with pytest.raises(SyncAssignmentConflict):
        land({**row, 'deleted': True}, [])


def test_cited_phone_line_and_finished_summary_survive_a_partial_remap():
    phone = line(PHONE, 10, 16, 'only on phone')
    cited = {'title': 'Done', 'action_items': [{'source_segment_ids': [phone['id']]}]}
    row = recording(
        line(PHONE, 1, 4, 'shared'), phone, structured=cited, summary_completed_at=START, summary_output_present=True
    )
    result = land(row, [line(SERVER, 1, 4, 'shared')])
    assert result['transcript_segments'][1] == phone
    assert result['transcript_segments'][0]['speaker_id_scope'] == SERVER
    assert result['structured'] == cited
    assert result['summary_completed_at'] == START and not result.get('summary_due_at')


def test_same_unit_new_boundaries_and_partial_fill():
    old = line(SERVER, 20, 30, 'previous unit text')
    phone = line(PHONE, 50, 55, 'phone')
    row = recording(old, phone)
    replacement = [line(SERVER, 1, 4, 'new unit text')]
    assert text(land(row, replacement)) == ['new unit text', 'phone']
    assert text(land(row, replacement, preserve_existing=True)) == ['new unit text', 'previous unit text', 'phone']


@pytest.mark.parametrize('setting', ['off', 'on'])
@pytest.mark.parametrize('phone_only', [False, True])
def test_protected_landing_settles_the_row_either_way(monkeypatch, setting, phone_only):
    monkeypatch.setenv('RECORD_UPLOAD_WORDS_ENABLED', setting)
    stored = [line(PHONE, 10, 14, 'bring the blue folder')]
    if not phone_only:
        stored.append(line(PHONE, 1, 4, 'we agreed to ship on monday'))
    row = recording(
        *stored,
        note_claims=[{'id': 'c'}],
        v3_manual_end_requested=True,
        discarded=True,
        relevance_decision={'verdict': 'discard', 'decided_by': 'model'},
        structured={},
    )
    incoming = {
        'id': 'rec',
        'started_at': T0,
        'transcript_segments': [line(SERVER, 1, 4, 'we agreed to ship on monday')],
    }
    result, survivors = replace_record(row, incoming, {'start': START, 'end': START + 300, 'whole_native_record': True})
    assert sorted(s['id'] for s in survivors) == sorted(s['id'] for s in stored)
    assert result['v3_manual_end'] is True and result['discarded'] is False and result['summary_due_at']
    assert sorted(text(result)) == sorted(s['text'] for s in stored)


@pytest.mark.parametrize('discarded', [False, True])
def test_silent_landing_keeps_a_phone_line_and_the_verdict(real_projection, discarded):
    lane = real_projection
    binding = replace(lane.binding, partial_record=False, native_record=True)
    lane.client.rows[(lane.namespace + '_jobs', 'unit')]['projection_binding'] = asdict(binding)
    for table in ('jobs', 'results'):
        lane.client.rows[(f'{lane.namespace}_{table}', 'unit')]['result'] = {'outcome': 'silence'}
    row = _automatically_discarded(lane, AUTOMATIC_DISCARDS[0]) if discarded else deepcopy(lane.target)
    phone = line(PHONE, 1, 3, 'bring the blue folder')
    lane.client.rows[lane.target_key] = {
        **row,
        'record_projection_revision': 1,
        'record_landed_units': {'revision': 1, 'scopes': [SERVER]},
        'transcript_segments': [phone, line(SOCKET, 4, 6, 'provisional')],
    }
    lane.assign()
    assert [s['text'] for s in _projected_segments(lane)] == [phone['text']]
    stored = lane.client.rows[lane.target_key]
    assert stored['has_content'] is True and bool(stored.get('discarded')) is discarded


def test_each_compared_line_counts_once_by_its_outcome():
    phone = [
        line(PHONE, 1, 4, 'we both heard this'),
        line(PHONE, 40, 44, 'bring the blue folder'),
        line(PHONE, 60, 61, '___'),
        line(PHONE, 104, 108, 'we both heard this'),
        line(PHONE, 125, 129, 'webothheard this'),
    ]
    server = [line(SERVER, 1, 4, 'we both heard this'), line(SERVER, 100, 103, 'we both heard this')]
    names = ('kept', 'timing', 'words', 'letters', 'blank')
    read = lambda: [LINES.labels(name)._value.get() for name in names] + [LANDINGS._value.get()]
    before = read()
    # The last line is the server's own: a second run is not a comparison.
    assert uncovered([*phone, line(SERVER, 1, 4, 'old run')], server, set()) == [phone[1]]
    uncovered([line(SOCKET, 1, 4, 'live')], server, set())
    # Without proof that a batch line came from a phone file, it is not compared at all.
    assert uncovered(phone, server, None) == []
    assert [b - a for a, b in zip(before, read())] == [1, 1, 1, 1, 1, 1]


def test_a_second_landing_after_an_edit_or_deletion_restores_nothing():
    kept, gone = line(PHONE, 40, 44, 'bring the blue folder'), line(PHONE, 60, 64, 'forget the red one')
    server = [line(SERVER, 1, 4, 'we both heard this')]
    row = land(recording(kept, gone), server)
    row['transcript_segments'] = [s for s in row['transcript_segments'] if s['id'] != gone['id']]
    row['transcript_segments'][-1]['text'] = 'bring the green folder'
    for _ in range(3):
        row = land(row, server)
        assert text(row) == ['we both heard this', 'bring the green folder']


@pytest.mark.parametrize('named', [None, {'is_user': True}, {'person_id': 'sam'}])
def test_kept_line_without_a_name_adds_no_numbered_speaker(named):
    first = line(PHONE, 40, 44, 'bring the blue folder', is_user=False, audio_source={'type': 'sync', 'id': 'piece'})
    second = line(PHONE, 60, 64, 'forget the red one', is_user=False, speaker='SPEAKER_01', speaker_id=1)
    for segment in (first, second):
        segment.update(named or {})
    row = recording(first, second)
    seen = []
    for _ in range(3):
        row = land(row, [line(SERVER, 1, 4, 'we both heard this', is_user=False)])
        kept = row['transcript_segments'][1:]
        seen.append(kept)
        assert text(row) == ['we both heard this', first['text'], second['text']]
        if named:
            assert kept == [first, second]
            continue
        changed = {'speaker', 'speaker_id', 'speaker_identity_status', 'speaker_match_source'}
        for segment, original in zip(kept, (first, second)):
            assert segment['speaker'] == f"BATCH_UNASSIGNED_{original['id']}"
            assert {k: v for k, v in segment.items() if k not in changed} == {
                k: v for k, v in original.items() if k not in changed
            }
        assert len({s['speaker_id'] for s in row['transcript_segments']}) == 3
    assert seen[0] == seen[1] == seen[2]


OTHER = 'final:batch:other-server-unit'


@pytest.mark.parametrize('order', [('red', 'blue'), ('blue', 'red')])
def test_text_of_an_earlier_server_unit_never_stays(order):
    units = {
        'red': [line(SERVER, 1, 4, 'the red one')],
        'blue': [line(OTHER, 1, 4, 'a blue folder instead')],
    }
    row = recording(line(PHONE, 40, 44, 'only the phone heard this'))
    for name in order:
        row = land(row, units[name])
    row = land(row, [line('final:batch:last', 10, 12, 'go')])
    assert text(row) == ['go', 'only the phone heard this']
    assert text(land(row, [])) == ['only the phone heard this']
    assert row['record_landed_units']['scopes'] == sorted([SERVER, OTHER, 'final:batch:last'])


@pytest.mark.parametrize('again', [SERVER, 'final:batch:same-sound-under-a-new-id'])
def test_unit_that_lands_again_leaves_nothing_of_its_first_text(again):
    row = land(recording(), [line(SERVER, 40, 44, 'first reading')])
    row = land(row, [line(again, 1, 4, 'second reading')])
    assert text(row) == ['second reading']
    assert text(land(row, [line(OTHER, 10, 12, 'go')])) == ['go']


def _land_with_older_code(row, segments):
    """Older code raises the revision and carries the list over untouched."""
    result = land(row, segments)
    result.pop('record_landed_units', None)
    return {**result, **{key: row[key] for key in ('record_landed_units',) if key in row}}


@pytest.mark.parametrize('before', [(), (SERVER,)])
def test_server_text_landed_by_older_code_during_a_release_never_stays(before):
    row = recording()
    for scope in before:
        row = land(row, [line(scope, 1, 4, 'landed by the new code')])
    row = _land_with_older_code(row, [line(OTHER, 40, 44, 'landed by the older code')])
    for last in ('final:batch:third', 'final:batch:fourth'):
        row = land(row, [line(last, 10, 12, last)])
        assert text(row) == [last]


def test_phone_file_that_arrives_after_a_landing_stays_at_the_next_one():
    row = land(recording(), [line(SERVER, 1, 4, 'we both heard this')])
    late = line(PHONE, 40, 44, 'bring the blue folder')
    row['transcript_segments'].append(late)
    assert text(land(row, [line(OTHER, 1, 4, 'we both heard this')])) == ['we both heard this', late['text']]


@pytest.mark.parametrize(
    'state',
    [
        {'record_projection_revision': 1},  # landed before the units were listed
        {'record_projection_revision': 2, 'record_landed_units': {'revision': 1, 'scopes': []}},  # by older code since
        {'sync_merged_from': ['another']},
        {'smart_merge': {'kind': 'survivor'}},
        {'external_data': {'merge_metadata': {'source_count': 2}}},
    ],
)
def test_batch_line_of_unknown_origin_is_replaced(state):
    row = recording(line('sync:phone', 40, 44, 'bring the blue folder'), line(OTHER, 60, 64, 'who said this'), **state)
    for _ in range(2):
        row = land(row, [line(SERVER, 1, 4, 'we both heard this')])
        assert text(row) == ['we both heard this', 'bring the blue folder']
        assert row.get('record_landed_units') == state.get('record_landed_units')


def test_line_marked_as_server_sound_is_replaced_even_at_the_first_landing():
    marked = line(OTHER, 40, 44, 'server words', provider_speaker={'scope': OTHER, 'timing_store': 'batch'})
    assert text(land(recording(marked), [line(SERVER, 1, 4, 'other speech')])) == ['other speech']
