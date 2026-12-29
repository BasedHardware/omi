"""Keep a manual card's phone lines when the final pass has exactly the same words."""

from copy import deepcopy
from datetime import datetime, timedelta, timezone
from uuid import NAMESPACE_URL, uuid5

import pytest

from database import conversations_v3 as store
from tests.unit.test_conversations_v3_live_passes import (
    REAL_PREPARE,
    UID,
    decoded,
    derived,
    owners_import,
    path,
    production_loader,
    reconcile_at,
    strict,
)
from database.conversations_v3_source_fence import source_fence, speech_moved
from utils.batch_pipeline.live_projection import replace_record
from utils.conversations.v3 import outline, planner, final_turn

START = datetime(2026, 1, 1, tzinfo=timezone.utc)
END = START + timedelta(seconds=65)
ENTRY = dict(first_line=1, title='Test', line='Test', kind='conversation', emoji='', people=[], sections=[])
WORDS = [a + b for a in 'abcdefg' for b in 'abcdefghij'][:67]
TWO = [(0, 19.12, 43), (19.7802, 29.7802, 24)]
THREE = [(0, 1.2, 3), (1.6097, 20.9697, 44), (22.068661, 29.908661, 19)]


def segment(index, start, end, words):
    key = 'abcdef'[index] * 64
    return dict(
        id=str(uuid5(NAMESPACE_URL, f'batch:{key}:0')),
        start=start,
        end=end,
        text=' '.join(words),
        speaker_id_scope='final:batch:' + key,
        speaker='SPEAKER_00',
        speaker_id=index,
        is_user=False,
        speaker_identity_status='no_match',
        speaker_match_source='batch_pyannote',
    )


def build(row, prior=None, other=None):
    rows = [row, other] if other else [row]
    sources = {r['id']: r for r in rows}
    (group,) = outline.stretches(rows, END + timedelta(hours=1))
    (window,) = planner.windows([group], [[ENTRY]])
    if prior and prior.get('manual_end') and not other:
        (window,) = planner.preserve_finished_windows(
            [window], {prior['id']: prior}, sources, absorb_late=True, now=END + timedelta(hours=1)
        )
    return dict(planner.build('synthetic', window, sources, prior), status='completed')


def versions(cuts=TWO, offset=25.197940, shift=0.744916, heard=WORDS, final_words=WORDS):
    row = dict(
        id='live',
        started_at=START,
        finished_at=END,
        status='completed',
        recording=True,
        record_lane_owner='batch_live_v1',
        sync_live_target=True,
        sync_batch_session_id='bss_' + 'a' * 64,
        sync_batch_session_revision=len(cuts),
        sync_content_revision=1,
        record_audio_closed=True,
        audio_files=[{'id': 'file', 'duration': 65}],
        transcript_segments=[],
    )
    for index, (left, right, count) in enumerate(cuts):
        row['transcript_segments'].append(segment(index, offset + left, offset + right, heard[:count]))
        heard = heard[count:]
    prior = build(row)
    prior['structured']['overview'] = 'The group reviewed the list.'
    prior.update(
        manual_end=True,
        v3_manual_cut_at=END,
        home_hidden=False,
        summary_covers_through=prior['finished_at'],
        v3_notes_written=True,
        tile_state='done',
    )
    row['claims'] = [dict(conversation_id=prior['id'], start=prior['started_at'], end=prior['finished_at'])]
    final = segment(len(cuts), offset + shift, offset + shift + 29.76, final_words)
    final['provider_speaker'] = dict(id=0, scope=final['speaker_id_scope'], provider='parakeet', timing_store='batch')
    row, _ = replace_record(
        row,
        dict(id='live', started_at=START, transcript_segments=[final]),
        {'start': START.timestamp(), 'end': END.timestamp()},
    )
    row.update(record_sealed_at=42, record_units_landed_seal_at=42)
    return row, prior


def words(row):
    return [word for s in row['transcript_segments'] for word in s['text'].split()]


@pytest.mark.parametrize('case', ['equal', 'extra', 'separate', 'open', 'doubled'])
@pytest.mark.asyncio
async def test_project_and_reopen(strict, monkeypatch, case):
    if case == 'extra':
        row, prior = versions(THREE, 24.265, 1.695, WORDS[:47] + WORDS[48:])
    elif case == 'separate':
        row, prior = versions([(0, 0.92, 4), (1, 1.92, 4)], 20, 2, WORDS[:8])
        row['transcript_segments'][0].update(text=' '.join(WORDS[:8]), end=23.92)
    else:
        row, prior = versions()
        second = prior['transcript_segments'][1]
        second['text'] = second['text'].capitalize() + '.'
    kwargs = {}
    prior.update(v3_notes_written=True, tile_state='done', source='omi')
    if case == 'open':
        prior.update(
            v3_process_failed=True,
            v3_process_failure_reason='outline',
            v3_notes_written=False,
            summary_covers_through=None,
        )
        kwargs = dict(on_open=True, conversation_id=prior['id'], promote_llm=True)
    if case == 'doubled':
        with monkeypatch.context() as off:
            off.setattr(final_turn, 'already_shown', lambda *args: False)
            prior = build(row, prior)
        assert len(words(prior)) == 134
    row.update(v3_pending=case != 'open', source='omi')
    if row['v3_pending']:
        row['v3_pending_since'] = END + timedelta(seconds=20)
    monkeypatch.setattr(store.conversations, '_prepare_conversation_for_write', REAL_PREPARE)
    loader = production_loader(strict, monkeypatch)
    for data in [row, prior]:
        raw = REAL_PREPARE(
            {k: deepcopy(v) for k, v in data.items() if not k.startswith('_v3_')}, UID, 'standard', allow_offload=False
        )
        assert isinstance(raw['transcript_segments'], bytes)
        strict.rows[path(data['id'])] = raw
    previous = None
    # First landing or recovery, a forced background pass, and another open.
    for turn in range(3):
        if turn == 1:
            strict.rows[path(row['id'])].update(v3_pending=True, v3_pending_since=END + timedelta(minutes=10))
            kwargs = {}
        now = END + timedelta(minutes=10 + turn, days=30 if case == 'open' else 0)
        if turn == 2:
            kwargs = dict(on_open=True, conversation_id=prior['id'], promote_llm=True)
        await reconcile_at(strict, monkeypatch, now, loader=loader, **kwargs)
        (saved,) = derived(strict)
        lines = decoded(saved)
        n = planner.word_count(lines)
        source = strict.rows[path(row['id'])]
        assert saved.get('content_word_units') == n
        assert not saved.get('home_hidden')
        assert source['sync_content_revision'] == 2
        assert n == dict(equal=67, extra=133, separate=16, open=134, doubled=134)[case]
        assert not source.get('v3_pending')
        if case == 'equal':
            assert not saved.get('v3_process_pending')
            assert saved['sync_content_revision'] == prior['sync_content_revision']
            assert saved.get('summary_covers_through') == prior.get('summary_covers_through')
        anchors = {s['id']: (s['text'], s['start'], s['end']) for s in lines}
        for old in prior['transcript_segments']:
            assert anchors[old['id']] == (old['text'], old['start'], old['end'])
        if turn:
            assert lines == previous
        previous = lines


def test_keeps_anchors_audio_and_notes_across_builds(monkeypatch):
    row, prior = versions()
    first, second = prior['transcript_segments']
    first.update(
        speaker_id_scope='resolved',
        speaker='SPEAKER_01',
        recurring_voice_id='phone',
        translations=[{'text': 'translated'}],
        highlight=True,
    )
    second.update(original_text=second['text'], text='corrected', person_id='named', speaker_label_source='manual')
    prior.update(v3_notes_written=True, manual_speaker_assignments={'1': 'named'})
    prior['structured'].update(overview='summary', action_items=[dict(source_segment_ids=[second['id']])])
    row['transcript_segments'][0]['recurring_voice_id'] = 'other'
    row['_v3_fence'] = source_fence(row)
    original = deepcopy(row)
    later = dict(row, sync_content_revision=3)
    assert speech_moved(row, later)
    with monkeypatch.context() as off:
        off.setattr(final_turn, 'already_shown', lambda *args: False)
        appended = build(deepcopy(row), deepcopy(prior))
    assert len(appended['transcript_segments']) == 3
    card = build(row, deepcopy(prior))
    assert row == {**original, '_v3_exact_capture_input': True}
    assert not speech_moved(row, later)
    for field in (
        'transcript_segments',
        'manual_speaker_assignments',
        'summary_covers_through',
        'sync_content_revision',
    ):
        assert card[field] == prior[field]
    for field in ('overview', 'action_items'):
        assert card['structured'][field] == prior['structured'][field]
    for field in ('recording_pieces', 'audio_files', '_v3_claims', 'v3_recording_ids'):
        assert card[field] == appended[field]
    card['tile_state'] = 'done'  # The planner returns a provisional tile before service settlement.
    assert build(row, card)['transcript_segments'] == prior['transcript_segments']


@pytest.mark.parametrize('alteration', ['add', 'omit', 'order', 'repeat', 'replace', 'negation'])
def test_never_match_a_partial_sequence(alteration):
    row, prior = versions()
    incoming = WORDS.copy()
    if alteration == 'add':
        incoming.insert(43, WORDS[42])
    elif alteration == 'omit':
        del incoming[43]
    elif alteration == 'order':
        incoming.reverse()
    elif alteration == 'repeat':
        incoming[43] = incoming[42]
    elif alteration == 'negation':
        incoming.insert(43, 'not')
    else:
        incoming[43] = 'other'
    row['transcript_segments'][0]['text'] = ' '.join(incoming)
    card = build(row, prior)
    assert len(words(card)) == len(incoming) + len(WORDS)


@pytest.mark.parametrize(
    'field,value',
    [
        ('recording', False),
        ('record_lane_owner', 'batch_sync_v1'),
        ('sync_live_target', False),
        ('record_audio_closed', False),
        ('record_audio_partial', True),
        ('record_upload_failed', True),
        ('finalization_status', 'dead_letter'),
        ('sync_batch_session_id', None),
        ('sync_batch_session_revision', 1),
        ('record_projection_revision', 2),
        ('record_units_landed_seal_at', 41),
        ('record_landed_units', {'revision': 1, 'scopes': ['different']}),
        ('sync_content_revision', 3),
        ('_v3_unreadable', True),
        ('status', 'processing'),
        ('claims', []),
        ('sync_merged_from', ['other']),
        ('deleted_spans', [{}]),
        ('record_upload_sessions', {'running': True}),
    ],
)
def test_incomplete_or_different_recording(field, value):
    row, prior = versions()
    incoming = dict(row['transcript_segments'][0], start=0.745, end=30.505)
    assert final_turn.already_shown(prior, row, prior['transcript_segments'], incoming)
    row[field] = value
    assert not final_turn.already_shown(prior, row, prior['transcript_segments'], incoming)


@pytest.mark.parametrize(
    'start,end,match',
    [
        (1, 20, True),
        (1.001, 20, False),
        (0, 19, True),
        (0, 18.999, False),
        (0, 10, False),
        (1, 1, False),
        (-1, 19, False),
        (0, float('inf'), False),
        (float('nan'), 20, False),
    ],
)
def test_coverage_of_each_line(start, end, match):
    row, prior = versions([(0, 10, 43), (10, 20, 24)])
    incoming = dict(row['transcript_segments'][0], start=start, end=end)
    assert final_turn.already_shown(prior, row, prior['transcript_segments'], incoming) is match


def test_different_occurrences_can_have_identical_transcripts():
    # One real occurrence can go unrepresented when each recognizer misses a different copy.
    spoken = [WORDS[0], *WORDS]
    phone, final = spoken[:1] + spoken[2:], spoken[1:]
    assert len(spoken) == 68 and phone == final
    row, prior = versions(heard=phone)
    assert words(row) == final
    card = build(row, prior)
    assert words(card) == phone and len(words(card)) == 67
    assert spoken.count(WORDS[0]) == 2 and words(card).count(WORDS[0]) == 1


@pytest.mark.parametrize('separate', [False, True])
def test_late_lines_still_on_source_or_in_another_recording_keep_both(monkeypatch, separate):
    row, _ = versions()
    speech = WORDS[:62]
    left, split, right = (0.452615, 0.772615, 23.172615) if separate else (0.81878, 1.13878, 23.53878)
    live = [segment(3, left, split, speech[:1]), segment(4, split, right, speech[1:])]
    live[1]['speaker_id_scope'] = live[0]['speaker_id_scope']
    row['record_landed_units']['scopes'] = [live[0]['speaker_id_scope']]
    live[0].update(speaker='BATCH_UNASSIGNED', speaker_identity_status='ambiguous')
    row.update(transcript_segments=live, claims=[], clock='device', client_device_id='device', source='omi')
    prior = other = None
    if separate:
        other = dict(
            row,
            id='phone',
            sync_live_target=False,
            record_lane_owner=None,
            sync_batch_session_revision=3,
            sync_content_revision=1,
            transcript_segments=[
                segment(0, 0, 4.159999, [*speech[:11], 'variant']),
                segment(1, 4.91716, 14.51716, speech[12:41]),
                segment(2, 14.722735, 22.562735, speech[41:]),
            ],
        )
        for field in (
            'record_landed_units',
            'record_projection_revision',
            'record_sealed_at',
            'record_units_landed_seal_at',
        ):
            other.pop(field)
        row.pop('sync_batch_session_id')
        row.pop('sync_batch_session_revision')
        prior = build(other)
        prior.update(manual_end=True, v3_manual_cut_at=END, home_hidden=False)
        other['claims'] = [dict(conversation_id=prior['id'], start=prior['started_at'], end=prior['finished_at'])]
    else:
        prior = build(row)
        prior.update(manual_end=True, v3_manual_cut_at=END, home_hidden=False)
        row['claims'] = [dict(conversation_id=prior['id'], start=prior['started_at'], end=prior['finished_at'])]
        row.update(
            sync_content_revision=3,
            transcript_segments=[
                segment(0, 0, 13.2, speech[:35]),
                *live,
                segment(1, 13.511897, 22.631897, speech[35:]),
            ],
        )
    assert len(words(prior)) == 62
    expected_inputs = deepcopy((row, prior, other))
    with monkeypatch.context() as off:
        off.setattr(final_turn, 'already_shown', lambda *args: False)
        baseline = build(*expected_inputs)
    result = build(row, prior, other)
    assert result == baseline
    assert (row, prior, other) == expected_inputs
    assert len(words(result)) == 124
    assert len(result['v3_recording_ids']) == (2 if separate else 1)


def test_deleted_span_cannot_be_restored_by_a_new_turn():
    row, prior = versions()
    row['deleted_spans'] = [{'start': START + timedelta(seconds=29), 'end': START + timedelta(seconds=31)}]
    groups = outline.stretches([row], END + timedelta(hours=1))
    assert not any(group['lines'] for group in groups)


def test_retained_identical_line_keeps_editor_id_and_revision():
    row, prior = versions()
    row['transcript_segments'] = deepcopy(prior['transcript_segments'])
    for line in row['transcript_segments']:
        line['start'] += 25.197940
        line['end'] += 25.197940
        line['id'] += '-new'
    result = build(row, prior)
    assert result['transcript_segments'] == prior['transcript_segments']
    assert result['sync_content_revision'] == prior['sync_content_revision']


@pytest.mark.parametrize('bad', [{'deleted': True}, {'hidden': True}, {'audio_alignment': 'unplaced'}, {'text': ''}])
def test_uncertain_phone_line_cannot_certify_the_turn(bad):
    row, prior = versions()
    prior['transcript_segments'][1].update(bad)
    incoming = dict(row['transcript_segments'][0], start=0.745, end=30.505)
    assert not final_turn.already_shown(prior, row, prior['transcript_segments'], incoming)


@pytest.mark.parametrize('length', [7, 8])
def test_minimum_sequence(length):
    row, prior = versions()
    prior['transcript_segments'][0]['text'] = ' '.join(WORDS[:4])
    prior['transcript_segments'][1]['text'] = ' '.join(WORDS[4:length])
    row['transcript_segments'][0]['text'] = ' '.join(WORDS[:length])
    incoming = dict(row['transcript_segments'][0], start=0.745, end=30.505)
    assert final_turn.already_shown(prior, row, prior['transcript_segments'], incoming) == (length == 8)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'phone,final',
    [
        ('', '๗๕'),
        ('๑๒', '๗๕'),
        ('၁၂', '၇၅'),
        ('12', '−12'),
        ('1.5', '15'),
        ('1,5', '15'),
        ('1.5', '1,5'),
        ('12', '€12'),
        ('12', '12%'),
        ('12', '+12'),
        ('12', '12‰'),
        ('12', '12⁺'),
    ],
)
async def test_changed_quantity_reaches_storage(strict, monkeypatch, phone, final):
    if final == '−12':
        before = 'Keep the storage room at'.split()
        after = 'degrees throughout the night'.split()
        old, new = before + [phone] + after, before + [final] + after
    else:
        before = 'Please send the purchase order'.split()
        after = 'boxes before noon today'.split()
        old = before + ['for'] + phone.split() + after
        new = before + ['for', final] + after
    row, prior = versions([(0, 14.9, 5), (15.1, 30, len(old) - 5)], 20, 0.1, old, new)
    await check_changed_storage(strict, monkeypatch, row, prior, [before, new, old[5:]])


async def check_changed_storage(strict, monkeypatch, row, prior, expected):
    prior.update(v3_notes_written=True, tile_state='done', source='omi')
    row.update(v3_pending=True, v3_pending_since=END + timedelta(seconds=20), source='omi')
    monkeypatch.setattr(store.conversations, '_prepare_conversation_for_write', REAL_PREPARE)
    loader = production_loader(strict, monkeypatch)
    for data in (row, prior):
        raw = REAL_PREPARE(
            {k: deepcopy(v) for k, v in data.items() if not k.startswith('_v3_')}, UID, 'standard', allow_offload=False
        )
        assert isinstance(raw['transcript_segments'], bytes)
        strict.rows[path(data['id'])] = raw
    for turn in range(2):
        strict.rows[path(row['id'])]['v3_pending'] = True
        await reconcile_at(strict, monkeypatch, END + timedelta(minutes=10 + turn), loader=loader)
        (saved,) = derived(strict)
        lines = decoded(saved)
        assert [s['text'] for s in lines] == [' '.join(pieces) for pieces in expected]
        assert saved['sync_content_revision'] == 2
        assert not saved.get('summary_covers_through')
        assert saved.get('v3_process_pending')


@pytest.mark.parametrize(
    'change',
    [
        'link',
        'owner',
        'merge',
        'manual',
        'one',
        'overlap',
        'blank',
        'identity',
        'incoming_edit',
        'tail',
    ],
)
def test_whole_turn_requires_the_original_card_and_complete_lines(change):
    row, card = versions()
    a, b = card['transcript_segments']
    incoming = dict(row['transcript_segments'][0], start=0.745, end=30.505)
    if change == 'link':
        card['v3_recording_ids'] = ['different']
    elif change == 'owner':
        row['claims'].append(dict(row['claims'][0], conversation_id='another'))
    elif change == 'merge':
        card['external_data'] = {'merge_metadata': {'count': 2}}
    elif change == 'manual':
        card['manual_end'] = False
    elif change == 'one':
        card['transcript_segments'] = [dict(a, text=incoming['text'], end=b['end'])]
        row['sync_batch_session_revision'] = 1
    elif change == 'overlap':
        b['start'] = a['end'] - 0.1
    elif change == 'blank':
        a['text'] = ''
        b['text'] = incoming['text']
    elif change == 'identity':
        incoming['id'] = 'different'
    elif change == 'incoming_edit':
        incoming['original_text'] = incoming['text']
        incoming['text'] = row['transcript_segments'][0]['text'] = 'manually corrected'
    elif change == 'tail':
        b['text'] = ' '.join(WORDS[43:-1])
    assert not final_turn.already_shown(card, row, card['transcript_segments'], incoming)


def test_extra_hidden_line_keeps_normal_append():
    row, card = versions()
    (group,) = outline.stretches([row], END + timedelta(hours=1))
    (window,) = planner.windows([group], [[ENTRY]])
    hidden = deepcopy(window['lines'][0])
    hidden[planner.sync_repeats.HIDDEN] = True
    window['lines'].append(hidden)
    result = planner.build('synthetic', window, {row['id']: row}, card)
    assert len(words(result)) == 134


@pytest.mark.parametrize('symbol', ['๗', '၇', '۷', '¼', '₿', '−', '±', '∓', '≤', '٪', '™', '😃', '\u200d'])
def test_a_character_outside_word_boundaries_must_match(symbol):
    row, card = versions()
    text = row['transcript_segments'][0]['text'].replace(WORDS[2], WORDS[2] + symbol)
    row['transcript_segments'][0]['text'] = text
    assert len(words(build(row, card))) == 134


def test_punctuation_and_spaces_do_not_change_words():
    row, card = versions()
    card['transcript_segments'][0]['text'] = '  '.join(WORDS[:43]).capitalize() + ','
    assert build(row, card)['transcript_segments'] == card['transcript_segments']


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'left,right',
    [
        ('๑๒', '๑, ๒'),
        ('໑໒', '໑, ໒'),
        ('១២', '១, ២'),
        ('၁၂', '၁, ၂'),
        ('႑႒', '႑, ႒'),
        ('꧱꧲', '꧱, ꧲'),
        ('12', '1, 2'),
        ('enabled', '! enabled'),
        ('못하다', '못 하다'),
    ],
)
@pytest.mark.parametrize('reverse', [False, True])
@pytest.mark.parametrize('at_join', [False, True])
async def test_distinct_whitespace_pieces_reach_storage(strict, monkeypatch, left, right, reverse, at_join):
    first, second = (right, left) if reverse else (left, right)
    prefix = 'Please double check the answer before returning'.split()
    tail = 'to the team today'.split()
    old = prefix + first.split() + tail
    new = prefix + second.split() + tail
    cut = len(prefix) + len(first.split()) - 1 if at_join else 5
    row, prior = versions([(0, 14.9, cut), (15.1, 30, len(old) - cut)], 20, 0.1, old, new)
    await check_changed_storage(strict, monkeypatch, row, prior, [old[:cut], new, old[cut:]])


@pytest.mark.parametrize(
    'phone,final',
    [
        ('４', '６'),
        ('12', '1 2'),
        ('e', 'e\u0301'),
        ('Ⅳ', 'IV'),
        ('a', 'a\u200f'),
        ('T', 'T-'),
        ('A', 'A+'),
        ('red', 'blue'),
        ('못 하다', '못하다'),
        ('5!', '5'),
        ('5%', '5'),
        ('−!', '−'),
        ('now!!', 'now!'),
        ('MW', 'mW'),
        ('US', 'us'),
        ('Å', 'Å'),
        ('İpek', 'i\u0307pek'),
        ('1.5', '15'),
        ('we!', 'we?'),
        ('a!b', 'ab'),
        ('go!', 'go !'),
    ],
)
def test_distinct_final_pieces_keep_both(phone, final):
    prefix = 'one two three four five six seven eight nine ten'.split()
    row, card = versions([(0, 14.9, 4), (15.1, 30, 7)], 20, 0.1, prefix + [phone], prefix + [final])
    incoming = dict(row['transcript_segments'][0], start=0.1, end=29.86)
    assert not final_turn.already_shown(card, row, card['transcript_segments'], incoming)


@pytest.mark.parametrize('change', ['failed', 'unreadable', 'zero', 'symbol'])
def test_unproven_card_never_certifies_the_turn(change):
    row, card = versions()
    if change == 'failed':
        card['status'] = 'failed'
    elif change == 'unreadable':
        card['_v3_unreadable'] = True
    elif change == 'zero':
        card['transcript_segments'][0].update(start=1, end=1)
    else:
        row, card = versions([(0, 14.9, 4), (15.1, 30, 4)], 20, 0.1, WORDS[:7] + ['+'], WORDS[:7] + ['+'])
    incoming = dict(row['transcript_segments'][0], start=0.1, end=30.505)
    assert not final_turn.already_shown(card, row, card['transcript_segments'], incoming)


@pytest.mark.parametrize(
    'phone,final,expected',
    [
        ({'person_id': 'first'}, {'person_id': 'other'}, 134),
        ({'person_id': 'first'}, {'person_id': 'first'}, 67),
        ({'is_user': True}, {'person_id': 'other'}, 134),
        ({'person_id': 'first'}, {'is_user': True}, 134),
        ({}, {'person_id': 'other'}, 67),
    ],
)
def test_known_speakers(phone, final, expected):
    row, card = versions()
    card['transcript_segments'][1].update(phone)
    row['transcript_segments'][0].update(final)
    assert len(words(build(row, card))) == expected


@pytest.mark.parametrize(
    'prev,first,other,matched',
    [
        ('here', 'we', 'We', True),
        ('now', 'May', 'may', True),
        ('5', 'we', 'We', False),
        ('๔,', 'we', 'We', False),
        ('now', 'us', 'US', False),
        ('here', 'we', 'We!', True),
        ('file', 'open', 'open?', True),
        ('file', 'open', 'Open.', True),
        ('file', 'open', 'Open,', True),
    ],
)
def test_case_decision_uses_previous_piece_across_the_join(prev, first, other, matched):
    prefix = ['please', 'tell', 'me', prev]
    suffix = ['have', 'some', 'more', 'time']
    row, card = versions([(0, 14.9, 4), (15.1, 30, 5)], 20, 0.1, prefix + [first] + suffix, prefix + [other] + suffix)
    incoming = dict(row['transcript_segments'][0], start=0.1, end=29.86)
    assert final_turn.already_shown(card, row, card['transcript_segments'], incoming) is matched


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'case,expected', [('filtered', 47), ('resolved', 47), ('fast', 24), ('manual', 24), ('off', 24), ('two_people', 48)]
)
async def test_final_turn_survives_phone_projection(strict, monkeypatch, case, expected):
    prefix = 'Please check the next instruction very carefully before acting on this request because the manager left a message for us about the invoice'.split()
    instruction = '不要付款'
    speech = [*prefix, instruction]
    start = 28 if case == 'fast' else 27
    row, prior = versions([(0, 12, 10), (12.1, start - 0.1, len(prefix) - 10), (start, 30, 1)], 20, 0.1, speech, speech)
    first, _, last = prior['transcript_segments']
    (final,) = row['transcript_segments']
    last.update(person_id='second', speaker_label_source='auto', speaker_identity_status='not_user')
    if case in ('manual', 'two_people'):
        last.update(speaker_label_source='manual')
    if case == 'two_people':
        first.update(person_id='first', speaker_label_source='manual')
    else:
        final.update(person_id='second', speaker_identity_status='not_user')
    if case == 'resolved':
        last.pop('person_id')
        last.update(speaker_identity_status='no_match')
        prior.update(speaker_resolution=dict(status='resolved', owner_profile_compared=True))
    if case == 'off':
        monkeypatch.setenv('CONVERSATIONS_V3_QUALITY_GUARDS', 'off')
    row.update(language='en', source='omi', v3_pending=True, v3_pending_since=END + timedelta(seconds=20))
    prior.update(language='en', source='omi', v3_notes_written=True, tile_state='done')
    monkeypatch.setattr(store.conversations, '_prepare_conversation_for_write', REAL_PREPARE)
    loader = production_loader(strict, monkeypatch)
    for data in (row, prior):
        strict.rows[path(data['id'])] = REAL_PREPARE(
            {k: deepcopy(v) for k, v in data.items() if not k.startswith('_v3_')}, UID, 'standard', allow_offload=False
        )
    for turn in range(3):
        strict.rows[path(row['id'])]['v3_pending'] = True
        await reconcile_at(strict, monkeypatch, END + timedelta(minutes=10 + turn), loader=loader)
        (saved,) = derived(strict)
        lines = decoded(saved)
        assert any(instruction in s['text'] and s.get('person_id') == 'second' for s in lines)
        assert sum(len(s['text'].split()) for s in lines) == expected
        assert (final['id'] in {s['id'] for s in lines}) == (case in ('filtered', 'resolved', 'two_people'))
        if case == 'filtered':
            assert not saved.get('summary_covers_through')
            assert saved.get('v3_process_pending')
        if case == 'two_people':
            assert {s.get('person_id') for s in lines if s.get('person_id')} == {'first', 'second'}


@pytest.mark.parametrize('field,value', [('text', 'shortened'), ('id', 'other'), ('person_id', 'other'), ('end', 2)])
def test_same_line_count_after_projection_is_not_enough(monkeypatch, field, value):
    row, card = versions()
    original = card['transcript_segments']

    def project(lines, **kwargs):
        if lines == original:
            return [dict(lines[0], **{field: value}), lines[1]], 1
        return lines, 0

    monkeypatch.setattr(planner.quality_guards, 'project_segments', project)
    result = build(row, card)
    assert len(words(result)) == 134
    assert '_v3_exact_capture_input' not in row


@pytest.mark.parametrize(
    'first,second,final,expected',
    [
        ({'person_id': 'one'}, {}, {'person_id': 'two'}, 134),
        ({'is_user': True}, {}, {'person_id': 'two'}, 134),
        ({'person_id': 'one'}, {'person_id': 'two'}, {}, 134),
        ({'is_user': True}, {'person_id': 'two'}, {}, 134),
        ({'person_id': 'one'}, {'person_id': 'two'}, {'person_id': 'two'}, 134),
        ({'person_id': 'one'}, {'person_id': 'one'}, {}, 67),
        ({'is_user': True}, {'is_user': True}, {'is_user': True}, 67),
    ],
)
def test_all_known_speakers_must_agree(first, second, final, expected):
    row, card = versions()
    a, b = card['transcript_segments']
    a.update(first)
    b.update(second)
    row['transcript_segments'][0].update(final)
    assert len(words(build(row, card))) == expected


@pytest.mark.parametrize(
    'left,right,match',
    [
        ('K', 'k', False),
        ('k', 'K', False),
        ('Été', 'été', True),
        ('a4 m', 'a4 M', False),
        ('x² m', 'x² M', False),
        ('Ⅲ m', 'Ⅲ M', True),
        ('aBc', 'ABc', False),
        ('hello', 'hello:', False),
        ('5', '5?', False),
        ('ab', 'a/b', False),
        ('seven', 'other', False),
        ('1', '1', True),
    ],
)
def test_penultimate_piece_and_its_context(left, right, match):
    prefix = 'one two three four five six'.split()
    phone = [*prefix, *left.split(), 'eight']
    final = [*prefix, *right.split(), 'eight']
    row, card = versions([(0, 14.9, 4), (15.1, 30, len(phone) - 4)], 20, 0.1, phone, final)
    incoming = dict(row['transcript_segments'][0], start=0.1, end=29.86)
    assert final_turn.already_shown(card, row, card['transcript_segments'], incoming) is match


@pytest.mark.parametrize('change', ['source', 'filtered', 'projection'])
@pytest.mark.parametrize('guarded', [False, True])
def test_exact_projection_input_is_required(change, guarded):
    row, card = versions()
    stored = card['transcript_segments']
    incoming = dict(row['transcript_segments'][0], start=0.745, end=30.505)
    if change == 'source':
        row['transcript_segments'][0]['text'] = 'other'
    if change == 'filtered':
        card['transcript_segments'] = [*stored, dict(stored[-1], id='other')]
    if change == 'projection':
        row['record_projection_revision'] = 2
        row['record_landed_units']['revision'] = 2
    assert not final_turn.already_shown(card, row, stored, incoming, guarded)


@pytest.mark.parametrize('case', ['short', 'four', 'wearer', 'middle', 'tab', 'first'])
def test_short_manual_turn_preserves_every_line_and_speaker(case):
    pieces = 'Please read the short list slowly and check the numbers before you leave today'.split()
    cuts = [(0, 14.9, 10), (15.1, 30, 4)]
    if case == 'four':
        cuts = [(0, 7, 3), (7.1, 14, 3), (14.1, 22, 4), (22.1, 30, 4)]
    if case == 'middle':
        cuts = [(0, 10, 5), (10.1, 20, 5), (20.1, 30, 4)]
    final = pieces.copy()
    if case == 'first':
        final[0] = 'Never'
    row, card = versions(cuts, 20, 0.1, pieces, final)
    lines = card['transcript_segments']
    if case == 'wearer':
        lines[0].update(is_user=True, speaker_identity_status='user')
    if case == 'middle':
        lines[1].update(person_id='other')
        lines[2].update(person_id='named')
    if case == 'tab':
        row['transcript_segments'][0]['text'] = '\t'.join(pieces)
    before = deepcopy(lines)
    result = build(row, card)
    assert result['manual_end'] and not result['home_hidden']
    if case in ('middle', 'first'):
        assert len(words(result)) == 28
    else:
        assert result['transcript_segments'] == before


@pytest.mark.parametrize(
    'patch',
    [
        dict(status='processing'),
        dict(tile_state='failed'),
        dict(tile_state='writing'),
        dict(tile_state='transcribing'),
        dict(v3_process_failed=True),
        dict(v3_process_failure_reason='outline'),
        dict(v3_process_attempts=1),
        dict(v3_process_attempts=2),
        dict(v3_process_pending=True),
        dict(v3_process_retry_after=START - timedelta(seconds=1)),
        dict(v3_process_retry_after=END),
        dict(v3_process_started_at=START),
        dict(summary_retryable=True),
        dict(record_upload_failed=True),
        dict(finalization_status='dead_letter'),
        dict(v3_notes_written=False),
        dict(v3_notes_written=1),
        dict(structured={}),
        dict(structured=dict(overview='  ', sections=[dict(body_markdown='\t')])),
        dict(summary_due_at=END.timestamp()),
        dict(summary_due_at=END.timestamp(), summary_output_present=False),
        dict(summary_covers_through=None),
        dict(summary_covers_through=START),
    ],
)
def test_unsettled_cards_keep_the_ordinary_append_path(patch, monkeypatch):
    row, card = versions()
    card.update(patch)
    with monkeypatch.context() as control:
        control.setattr(final_turn, 'already_shown', lambda *args: False)
        expected = build(deepcopy(row), deepcopy(card))
    assert build(row, card) == expected
    assert '_v3_exact_capture_input' not in row


@pytest.mark.parametrize('field', ['v3_notes_written', 'tile_state', 'structured'])
def test_missing_notes_fields_keep_both(field):
    row, card = versions()
    card.pop(field)
    assert len(words(build(row, card))) == 134


@pytest.mark.parametrize('coverage', ['first_line', 'microsecond_short', 'exact'])
def test_notes_must_cover_the_last_phone_word(coverage):
    row, card = versions()
    first, last = card['transcript_segments']
    through = first if coverage == 'first_line' else last
    card['summary_covers_through'] = card['started_at'] + timedelta(seconds=through['end'])
    if coverage == 'microsecond_short':
        card['summary_covers_through'] -= timedelta(microseconds=1)
    assert len(words(build(row, card))) == (67 if coverage == 'exact' else 134)


@pytest.mark.parametrize('field', ['v3_process_pending', 'summary_retryable'])
def test_explicit_false_is_settled(field):
    row, card = versions()
    card[field] = False
    assert len(words(build(row, card))) == 67
