"""The v3 projection hides a device-sync line's repeat of live speech (``utils/conversations/v3/sync_repeats``).

Every case runs the real ``outline.stretches`` on synthetic recordings: a live row (no ``sync:`` scope) and a
sync row whose lines carry the ``sync:`` scope the sync pipeline stamps.
"""

from copy import deepcopy
from typing import Any
from datetime import datetime, timedelta, timezone

import pytest

from utils.conversations.v3 import outline, planner, sync_repeats

T0 = datetime(2026, 3, 14, 9, 0, tzinfo=timezone.utc)
NOW = T0 + timedelta(hours=2)
LIVE_LINE = 'We should move the planning meeting to Thursday because the venue is booked on Wednesday.'


@pytest.fixture(autouse=True)
def flag_default(monkeypatch):
    monkeypatch.delenv(sync_repeats.SYNC_REPEAT_DEDUPE_ENV, raising=False)


def seg(start, end, text, scope, index=0):
    return {
        'id': f'{scope}-{index}',
        'start': start,
        'end': end,
        'text': text,
        'speaker': 'SPEAKER_00',
        'is_user': True,
        'speaker_id_scope': scope,
    }


def rec(rid, *segments, started=T0, **extra) -> dict[str, Any]:
    return {'id': rid, 'started_at': started, 'finished_at': started + timedelta(minutes=5), **extra,
            'transcript_segments': [dict(s, id=f'{rid}-{i}') for i, s in enumerate(segments)]}  # fmt: skip


def live(*lines, **extra):
    return rec('live', *(seg(a, b, text, 'socket:0') for a, b, text in lines), **extra)


def copy(*lines, scope='sync:wal-1', **extra):
    return rec('copy', *(seg(a, b, text, scope) for a, b, text in lines), **extra)


def projected_lines(*rows):
    """Every line of the projection, hidden ones included (they keep grouping, ownership and audio)."""
    return [line for group in outline.stretches(list(rows), NOW) for line in group['lines']]


def shown(*rows):
    """What the conversation's transcript shows."""
    return [(line['conversation_id'], line['text']) for line in projected_lines(*rows) if not line.get(sync_repeats.HIDDEN)]  # fmt: skip


def test_live_only_projection_does_not_tokenize_covering_lines(monkeypatch):
    def unexpected_cover(*args):
        pytest.fail('A live-only transcript does not need a sync phrase index')

    monkeypatch.setattr(sync_repeats, 'Cover', unexpected_cover)
    assert shown(live((0.0, 6.0, LIVE_LINE))) == [('live', LIVE_LINE)]


def test_fully_covered_copy_line_is_dropped():
    # Reworded line breaks: the copy's line is the second half of the live line, with a cut-off word.
    rows = live((0.0, 6.0, LIVE_LINE)), copy((2.4, 6.3, 'to Thursday because the venue is booked on Wednesday. And'))
    assert shown(*rows) == [('live', LIVE_LINE)]


def test_partly_covered_copy_line_keeps_only_the_words_live_missed():
    rows = (
        live((0.0, 6.0, LIVE_LINE)),
        copy((0.5, 10.5, 'the venue is booked on Wednesday. Can you call the caterer before lunch?')),
    )
    assert shown(*rows) == [('live', LIVE_LINE), ('copy', 'Can you call the caterer before lunch?')]
    trimmed = projected_lines(*rows)[1]
    # Only the text changes: id and recorded span stay as stored, so ownership, claims and playback do not move.
    assert (trimmed['start'], trimmed['end']) == (T0 + timedelta(seconds=0.5), T0 + timedelta(seconds=10.5))
    assert trimmed['segment']['text'] == 'Can you call the caterer before lunch?'
    assert (trimmed['segment']['id'], trimmed['segment']['start'], trimmed['segment']['end']) == ('copy-0', 0.5, 10.5)


def test_a_hidden_line_keeps_its_place_in_the_projection():
    """Grouping, ownership, audio claims and playback pieces read the projection: a hidden copy line stays in
    it, unchanged and marked, and only the transcript leaves it out."""
    rows = live((0.0, 6.0, LIVE_LINE)), copy((2.4, 6.3, 'to Thursday because the venue is booked on Wednesday. And'))
    copy_line = next(line for line in projected_lines(*rows) if line['conversation_id'] == 'copy')
    assert copy_line[sync_repeats.HIDDEN] is True
    assert copy_line['text'] == 'to Thursday because the venue is booked on Wednesday. And'
    assert planner.word_count(projected_lines(*rows)) == len(LIVE_LINE.split())


def test_new_words_between_two_repeats_are_kept():
    rows = (
        live((0.0, 6.0, LIVE_LINE), (14.0, 18.0, 'Then we can send the invitations out on Friday morning.')),
        copy(
            (
                1.0,
                18.0,
                'because the venue is booked on Wednesday. I will tell the team tonight. '
                'we can send the invitations out on Friday morning.',
            )
        ),
    )
    assert [text for rid, text in shown(*rows) if rid == 'copy'] == ['I will tell the team tonight.']


def test_copy_without_a_live_counterpart_is_untouched():
    # The live stream had dropped: the copy is the only capture of this speech.
    rows = live((0.0, 6.0, LIVE_LINE)), copy(
        (40.0, 46.0, 'The caterer said the menu is ready and the price did not change.')
    )
    assert shown(*rows) == [
        ('live', LIVE_LINE),
        ('copy', 'The caterer said the menu is ready and the price did not change.'),
    ]


def test_a_shared_phrase_shorter_than_six_words_is_not_a_repeat():
    rows = live((0.0, 6.0, LIVE_LINE)), copy((7.0, 12.0, 'I heard the venue is booked again for a wedding.'))
    assert shown(*rows)[-1] == ('copy', 'I heard the venue is booked again for a wedding.')


def test_a_cut_off_word_or_two_beside_a_repeat_is_dropped_three_words_are_kept():
    two = live((0.0, 6.0, LIVE_LINE)), copy((0.4, 6.2, 'the planning meeting to Thursday because the ve'))
    assert shown(*two) == [('live', LIVE_LINE)]
    three = live((0.0, 6.0, LIVE_LINE)), copy((0.4, 6.2, 'move the planning meeting to Thursday ask Sam first'))
    assert shown(*three)[-1] == ('copy', 'ask Sam first')


def test_genuine_repeat_after_the_live_stream_dropped_is_kept():
    """Live heard the sentence once and dropped; the speaker said it again. The copy holds both: only the
    first is live's, so only the first hides (each live phrase accounts for one repeat)."""
    rows = (
        live((0.0, 6.0, LIVE_LINE)),
        copy(
            (1.5, 6.3, 'meeting to Thursday because the venue is booked on Wednesday. Right'), (12.0, 18.0, LIVE_LINE)
        ),
    )
    assert shown(*rows) == [('live', LIVE_LINE), ('copy', LIVE_LINE)]
    assert [line['start'] for line in projected_lines(*rows) if line['conversation_id'] == 'copy' and not line.get(sync_repeats.HIDDEN)] == [T0 + timedelta(seconds=12.0)]  # fmt: skip


def test_known_limit_a_repeat_inside_the_window_loses_the_words_the_copy_missed():
    """The accepted risk, pinned: the copy starts mid-sentence (it never held "We should move the planning"),
    and the speaker says the sentence again within ``WINDOW``. Those unspent live words then hide the head of
    the genuine repeat; the rest of it stays. Whole lines are never lost this way."""
    rows = (
        live((0.0, 6.0, LIVE_LINE)),
        copy((1.5, 6.3, 'meeting to Thursday because the venue is booked on Wednesday. Right'), (9.0, 15.0, LIVE_LINE)),
    )
    assert shown(*rows) == [('live', LIVE_LINE), ('copy', 'Thursday because the venue is booked on Wednesday.')]


def test_genuine_repeat_inside_one_copy_line_is_kept():
    said_twice = 'the venue is booked on Wednesday. Yes really, the venue is booked on Wednesday.'
    rows = live((0.0, 6.0, LIVE_LINE)), copy((2.5, 12.0, said_twice))
    assert shown(*rows)[-1] == ('copy', 'Yes really, the venue is booked on Wednesday.')


@pytest.mark.parametrize('offset, hidden', [(0.0, True), (9.8, True), (10.2, False), (25.0, False)])
def test_window_boundary(offset, hidden):
    """A phrase counts against the same phrase at most ``WINDOW`` (10 s) away in recorded time, either way."""
    assert sync_repeats.WINDOW == timedelta(seconds=10)
    # Too unlike the live line for the projection's whole-line duplicate rule: only sync_repeats can hide it.
    reworded = 'to Thursday because the venue is booked on Wednesday. And'
    after = live((0.0, 6.0, LIVE_LINE)), copy((2.4 + offset, 6.4 + offset, reworded))
    before = live((40.0 + offset, 46.0 + offset, LIVE_LINE)), copy((42.4, 46.4, reworded))
    for rows in (after, before):
        assert (len(shown(*rows)) == 1) is hidden, rows


def test_kill_switch_off_shows_every_line(monkeypatch):
    rows = live((0.0, 6.0, LIVE_LINE)), copy((2.4, 6.3, 'to Thursday because the venue is booked on Wednesday. And'))
    assert len(shown(*rows)) == 1
    for value in ('off', 'false', '0'):
        monkeypatch.setenv(sync_repeats.SYNC_REPEAT_DEDUPE_ENV, value)
        assert len(shown(*rows)) == 2


def test_bound_copy_in_the_live_row_is_hidden_too():
    """The safety WAL appended into the live recording itself (one row, two scopes)."""
    row = rec(
        'live',
        seg(0.0, 6.0, LIVE_LINE, 'socket:0'),
        seg(0.4, 6.2, 'the planning meeting to Thursday because the venue is booked on Wednesday.', 'sync:wal-1'),
    )
    assert shown(row) == [('live', LIVE_LINE)]


def test_only_live_speech_covers_another_copy_or_legacy_text_does_not():
    other_copy = copy((0.0, 6.0, LIVE_LINE), scope='sync:wal-0')
    later_copy = rec('copy2', seg(2.4, 6.3, 'to Thursday because the venue is booked on Wednesday. And', 'sync:wal-1'))
    assert len(shown(other_copy, later_copy)) == 2
    legacy = rec('legacy', seg(0.0, 6.0, LIVE_LINE, 'legacy-conversation:abc'))
    assert len(shown(legacy, later_copy)) == 2


def test_a_deleted_live_line_keeps_its_copy_hidden():
    deleted = live(
        (0.0, 6.0, LIVE_LINE),
        deleted_spans=[{'start': T0.isoformat(), 'end': (T0 + timedelta(seconds=6)).isoformat()}],
    )
    assert shown(deleted, copy((2.4, 6.3, 'to Thursday because the venue is booked on Wednesday. And'))) == []


def test_estimated_receipt_cannot_resurface_deleted_speech_beside_another_live_capture():
    shared = {'source': 'omi', 'client_device_id': 'test-phone'}
    batch = dict(clock='device', sync_live_target=True, record_lane_owner='batch_live_v1', **shared)
    deleted = live(
        (0.0, 6.0, LIVE_LINE),
        deleted_spans=[{'start': T0.isoformat(), 'end': (T0 + timedelta(seconds=6)).isoformat()}],
        **batch,
    )
    intact = dict(live((10, 13, 'Can we go now?'), **batch), id='other')
    wal = copy(
        (2.4, 6.3, 'to Thursday because the venue is booked on Wednesday. And'),
        clock='imported',
        capture_time_trust='untrusted',
        v3_receipt_file='a' * 64,
        **shared,
    )
    assert shown(deleted, intact, wal) == [('other', 'Can we go now?')]


def test_stored_segments_are_not_changed():
    rows = [
        live((0.0, 6.0, LIVE_LINE)),
        copy((0.5, 10.5, 'the venue is booked on Wednesday. Can you call the caterer before lunch?')),
    ]
    before = deepcopy(rows)
    outline.stretches(rows, NOW)
    assert rows == before


def test_hide_reports_what_it_hid():
    report = {}
    lines = [
        {
            'start': T0 + timedelta(seconds=a),
            'end': T0 + timedelta(seconds=b),
            'text': text,
            'conversation_id': 'copy',
            'segment': seg(a, b, text, 'sync:wal-1'),
        }
        for a, b, text in ((0.3, 6.3, LIVE_LINE), (6.5, 9.0, 'Please bring the signed contract along. See you there.'))
    ]
    covering = [
        sync_repeats.Cover(T0, T0 + timedelta(seconds=8), LIVE_LINE + ' Please bring the signed contract along.')
    ]
    kept = sync_repeats.hide(lines, covering, report=report)
    assert [line['text'] for line in kept if not line.get(sync_repeats.HIDDEN)] == ['See you there.']
    assert len(kept) == 2 and report == {'hidden': 1, 'trimmed': 1}


def test_an_exact_copy_hidden_as_a_duplicate_still_spends_its_live_words():
    """The cross-recording duplicate rule hides an exact copy first; the repeat said after it must stay."""
    # The copy row starts a second after live, so the rule reads live first and hides the copy's exact line.
    rows = live((0.0, 6.0, LIVE_LINE)), copy(
        (-0.7, 5.3, LIVE_LINE), (8.0, 14.0, LIVE_LINE), started=T0 + timedelta(seconds=1)
    )
    assert shown(*rows) == [('live', LIVE_LINE), ('copy', LIVE_LINE)]
    assert [line['start'] for line in projected_lines(*rows) if line['conversation_id'] == 'copy' and not line.get(sync_repeats.HIDDEN)] == [T0 + timedelta(seconds=9.0)]  # fmt: skip


def test_a_live_line_dropped_as_the_copys_duplicate_never_hides_the_copy():
    """A sync row that starts first keeps its line and the duplicate rule drops live's; the speech stays once."""
    early_copy = copy((0.0, 6.0, LIVE_LINE), started=T0 - timedelta(seconds=1))
    late_live = live((1.0, 7.0, LIVE_LINE))
    assert shown(early_copy, late_live) == [('copy', LIVE_LINE)]


def test_two_people_starting_with_the_same_words_keep_both_lines():
    """A common opening said by someone else while the live stream was down is not a repeat."""
    rows = live((0.0, 6.0, "I don't know what to do about it.")), copy(
        (7.0, 11.0, "I don't know what happened after that.")
    )
    assert shown(*rows)[-1] == ('copy', "I don't know what happened after that.")


ENTRY = {'first_line': 1, 'title': 'A plan', 'line': 'A plan.', 'kind': 'conversation', 'emoji': '🛠',
         'people': [], 'sections': []}  # fmt: skip


def window_of(*rows):
    return planner.windows([outline.stretches(list(rows), NOW)[0]], [[ENTRY]])[0]


@pytest.mark.parametrize('first, then', [('off', 'on'), ('on', 'off')])
def test_a_finished_conversation_never_shows_one_copy_line_twice(monkeypatch, first, then):
    """A finished conversation never shows one copy line twice. A copy line it stored trimmed keeps that variant
    when the kill switch turns off; one it stored whole shrinks to the trimmed variant when the switch turns on
    (``sync_repeats.stored_segments``: a stored sync line may shrink, never grow)."""
    rows = (
        live((0.0, 6.0, LIVE_LINE)),
        copy(
            (0.5, 14.0, 'to Thursday because the venue is booked on Wednesday. Can you call the caterer before lunch?')
        ),
    )
    recordings = {row['id']: row for row in rows}
    monkeypatch.setenv(sync_repeats.SYNC_REPEAT_DEDUPE_ENV, first)
    stored: dict[str, Any] = dict(planner.build('synthetic', window_of(*rows), recordings), status='completed')
    copies = [s for s in stored['transcript_segments'] if sync_repeats.is_sync(s)]
    assert len(copies) == 1
    monkeypatch.setenv(sync_repeats.SYNC_REPEAT_DEDUPE_ENV, then)
    rebuilt = planner.build('synthetic', window_of(*rows), recordings, stored)
    rebuilt_copies = [s for s in rebuilt['transcript_segments'] if sync_repeats.is_sync(s)]
    if then == 'off':
        assert rebuilt_copies == copies
    else:
        assert rebuilt_copies == [dict(copies[0], text='Can you call the caterer before lunch?')]


@pytest.mark.parametrize('field', ['send_blocked_spans', 'deleted_spans'])
def test_only_a_cut_trims_a_finished_neighbour(field):
    """While an erasure waits (a legal hold, a busy account), the deleted interval is only kept from vendors."""
    whole = copy(
        (0.5, 14.0, 'to Thursday because the venue is booked on Wednesday. Can you call the caterer before lunch?')
    )
    stored = dict(planner.build('synthetic', window_of(whole), {'copy': whole}), status='completed')
    gone = live((0.0, 6.0, LIVE_LINE), **{field: [{'start': T0, 'end': T0 + timedelta(seconds=6)}]})
    lines = projected_lines(whole)
    kept = sync_repeats.stored_segments(stored, lines, {'copy': whole, 'live': gone})
    assert (kept == stored['transcript_segments']) is (field == 'send_blocked_spans')


def test_phrases_from_two_unrelated_sentences_never_join_into_a_repeat():
    """Codex review: "please call Alice" and "before Friday morning" each appear live, but never one after the
    other; the sync-only sentence that joins them is new speech."""
    rows = (
        live(
            (0.0, 4.0, 'Please call Alice when you get home.'),
            (4.0, 8.0, "Let's finish the report before Friday morning."),
        ),
        copy((8.0, 11.0, 'Please call Alice before Friday morning.')),
    )
    assert shown(*rows)[-1] == ('copy', 'Please call Alice before Friday morning.')


def test_a_repeat_runs_on_from_one_live_line_into_the_next():
    rows = (
        live((0.0, 3.0, 'We should move the planning meeting.'), (3.0, 6.0, 'The venue is booked on Wednesday.')),
        copy((1.0, 6.0, 'the planning meeting the venue is booked on Wednesday.')),
    )
    assert [rid for rid, _ in shown(*rows)] == ['live', 'live']


def test_short_copies_hidden_as_duplicates_still_spend_their_live_words():
    """Codex review: the copy's own short lines are exact duplicates the projection hides first; the sentence
    said again afterwards, heard only by the copy, must stay."""
    rows = (
        live((0.0, 2.0, 'Please call Alice tomorrow.'), (2.0, 4.0, 'We need her approval.')),
        copy(
            (-0.9, 1.1, 'Please call Alice tomorrow.'),
            (1.1, 3.1, 'We need her approval.'),
            (4.1, 8.1, 'Please call Alice tomorrow. We need her approval.'),
            started=T0 + timedelta(seconds=0.9),
        ),
    )
    assert shown(*rows)[-1] == ('copy', 'Please call Alice tomorrow. We need her approval.')


def test_an_exact_copy_between_visible_lines_spends_before_the_later_repetition():
    sentence = 'Please call Alice tomorrow. We need her approval.'
    opening = 'I brought a spare umbrella.'
    rows = (
        live((0.0, 2.0, sentence)),
        copy(
            (0.0, 1.1, opening),
            (1.1, 3.1, sentence),
            (4.1, 8.1, sentence),
            started=T0 + timedelta(seconds=0.1),
        ),
    )
    assert shown(*rows) == [('live', sentence), ('copy', opening), ('copy', sentence)]


@pytest.mark.parametrize('first, then', [('on', 'off'), ('off', 'on')])
def test_a_finished_conversation_keeps_its_copy_lines_across_a_switch_flip(monkeypatch, first, then):
    """Codex review: the production path routes lines through ``preserve_finished_windows`` before ``build``.
    A trimmed or hidden line keeps its id and span, so after a flip every line is still owned by the finished
    conversation (no second card), which keeps the variant it stored."""
    rows = (
        live((0.0, 6.0, LIVE_LINE), (6.0, 9.0, 'Please bring the signed contract along tomorrow.')),
        copy(
            (2.4, 6.3, 'to Thursday because the venue is booked on Wednesday. And'),
            (6.5, 14.0, 'please bring the signed contract along tomorrow. Can you call the caterer before lunch?'),
        ),
    )
    monkeypatch.setenv(sync_repeats.SYNC_REPEAT_DEDUPE_ENV, first)
    recordings = {row['id']: deepcopy(row) for row in rows}
    window = window_of(*rows)
    stored: dict[str, Any] = dict(planner.build('synthetic', window, recordings), status='completed')
    # The commit writes each recording's claims for the conversation, as production does.
    for rid, spans in stored.pop('_v3_claims').items():
        recordings[rid]['claims'] = [{**span, 'conversation_id': stored['id']} for span in spans]
    monkeypatch.setenv(sync_repeats.SYNC_REPEAT_DEDUPE_ENV, then)
    planned = planner.windows([outline.stretches(list(rows), NOW)[0]], [[ENTRY]])
    routed = planner.preserve_finished_windows(planned, {stored['id']: stored}, recordings)
    assert [w.get('existing_id') for w in routed] == [stored['id']]
    rebuilt = planner.build('synthetic', routed[0], recordings, stored)
    before = {s['id']: s['text'] for s in stored['transcript_segments']}
    after = {s['id']: s['text'] for s in rebuilt['transcript_segments']}
    assert len(rebuilt['transcript_segments']) == len(after)  # nothing shows twice
    if then == 'off':
        # Every stored line keeps its stored text (the trimmed one stays trimmed); the hidden one comes back, in
        # the same conversation.
        assert {sid: after[sid] for sid in before} == before
        assert set(after) - set(before) == {'copy-0'}
    else:
        # The copy lines stored whole shrink to what the projection shows now: the covered one hides, the other
        # keeps only the words the live capture missed. Live lines are unchanged and nothing grows.
        assert {sid: text for sid, text in after.items() if not sid.startswith('copy')} == {
            sid: text for sid, text in before.items() if not sid.startswith('copy')
        }
        assert set(after) == set(before) - {'copy-0'}
        assert after['copy-1'] == 'Can you call the caterer before lunch?'


def test_a_fully_hidden_copy_still_gives_the_conversation_its_audio():
    """The pendant copy can be the conversation's only stored audio (cloud audio off, live lane). Hiding all of
    its lines must not drop the recording from the conversation or shrink its claim."""
    rows = live((0.0, 6.0, LIVE_LINE)), copy((2.4, 6.3, 'to Thursday because the venue is booked on Wednesday. And'))
    built = planner.build('synthetic', window_of(*rows), {row['id']: row for row in rows})
    assert [s['text'] for s in built['transcript_segments']] == [LIVE_LINE]
    assert set(built['v3_recording_ids']) == {'live', 'copy'}
    assert [(c['start'], c['end']) for c in built['_v3_claims']['copy']] == [
        (T0 + timedelta(seconds=2.4), T0 + timedelta(seconds=6.3))
    ]


def test_a_copy_split_into_short_lines_repeats_the_whole_sentence():
    """Codex review: sync splits the live sentence into two four-word lines. Read as one stream they repeat it
    (both hide and spend it), so the sentence said again later, heard only by the copy, stays."""
    rows = (
        live((0.0, 4.0, 'Please call Alice tomorrow. We need her approval.')),
        copy(
            (0.1, 2.1, 'Please call Alice tomorrow.'),
            (2.1, 4.1, 'We need her approval.'),
            (7.0, 11.0, 'Please call Alice tomorrow. We need her approval.'),
        ),
    )
    assert shown(*rows) == [
        ('live', 'Please call Alice tomorrow. We need her approval.'),
        ('copy', 'Please call Alice tomorrow. We need her approval.'),
    ]
    assert [line['start'] for line in projected_lines(*rows) if line['conversation_id'] == 'copy' and not line.get(sync_repeats.HIDDEN)] == [T0 + timedelta(seconds=7.0)]  # fmt: skip


def test_new_words_that_run_across_a_sync_line_break_are_kept():
    """Codex review: "Please call / Alice tomorrow" is a new instruction split over two copy lines (two new words
    in each). It is kept as one run of four, on both lines."""
    rows = (
        live((0.0, 3.0, 'We should move the planning meeting.'), (4.0, 7.0, 'The venue is booked on Wednesday.')),
        copy(
            (0.1, 3.6, 'We should move the planning meeting. Please call'),
            (3.6, 7.1, 'Alice tomorrow. The venue is booked on Wednesday.'),
        ),
    )
    assert [text for rid, text in shown(*rows) if rid == 'copy'] == ['Please call', 'Alice tomorrow.']


def test_a_two_hour_copy_beside_two_hours_of_live_stays_fast():
    """Codex review: one long sync stream must not make every phrase scan the whole day (it runs on the builder's
    event loop). Each lookup reads only its own window."""
    import gc
    import time

    vocabulary = 'alpha bravo charlie delta echo foxtrot golf hotel india juliet kilo lima mike'.split()

    def sentence(i, changed=None):
        words = [vocabulary[(i * 7 + j * 3) % len(vocabulary)] + str(i % 97) for j in range(10)]
        return ' '.join('zulu' if j == changed else word for j, word in enumerate(words))

    # Each copy line repeats its live line except one word: every phrase lookup finds candidates.
    lines = [(i * 6.0, i * 6.0 + 5.5, sentence(i)) for i in range(1200)]
    copies = [(a + 0.3, b + 0.3, sentence(i, changed=8)) for i, (a, b, _) in enumerate(lines)]
    projected = [
        {'start': T0 + timedelta(seconds=a), 'end': T0 + timedelta(seconds=b), 'text': text,
         'conversation_id': 'copy', 'segment': seg(a, b, text, 'sync:wal-1')}
        for a, b, text in copies
    ]  # fmt: skip
    covering = [sync_repeats.Cover(T0 + timedelta(seconds=a), T0 + timedelta(seconds=b), text) for a, b, text in lines]
    # The collector is paused while the work is timed: one full collection in here walks every object the other
    # test files in this process left behind (0.2 s of a 0.26 s reading with 1.2 M of them, 0.9 s on CI).
    collecting = gc.isenabled()
    gc.disable()
    try:
        began = time.process_time()
        kept = sync_repeats.hide(projected, covering)
        spent = time.process_time() - began
    finally:
        if collecting:
            gc.enable()
    # Measured 0.03 s CPU here; scanning every nearby covering line per phrase took about 7.5 s on a two-hour stream.
    assert spent < 0.8
    # Eight repeated words, then two new ones (under MIN_KEPT_WORDS): every copy line is hidden.
    assert all(line.get(sync_repeats.HIDDEN) for line in kept)


def test_another_recordings_line_in_between_does_not_break_a_copy_stream():
    """Codex review: a second sync recording overlapping the first must not split the first one's copy."""
    rows = (
        live((0.0, 4.0, 'Please call Alice tomorrow. We need her approval.')),
        copy(
            (0.1, 2.1, 'Please call Alice tomorrow.'),
            (2.1, 4.1, 'We need her approval.'),
            (7.0, 11.0, 'Please call Alice tomorrow. We need her approval.'),
        ),
        rec('other', seg(1.0, 1.5, 'Hmm okay.', 'sync:wal-2')),
    )
    assert [text for rid, text in shown(*rows) if rid == 'copy'] == [
        'Please call Alice tomorrow. We need her approval.'
    ]
    assert [line['start'] for line in projected_lines(*rows) if line['conversation_id'] == 'copy' and not line.get(sync_repeats.HIDDEN)] == [T0 + timedelta(seconds=7.0)]  # fmt: skip


@pytest.mark.parametrize('clock_shift', [0, 27])
@pytest.mark.parametrize('scope', ['sync:part', 'final:batch:part'])
def test_receipt_keeps_single_gap_word_between_matching_runs(clock_shift, scope):
    before = 'We moved the outdoor rehearsal into the empty auditorium'
    after = 'The stage crew will bring the folding chairs tomorrow'
    shared = {'source': 'omi', 'client_device_id': 'test-phone'}
    trusted = live(
        (0, 4, before),
        (7, 12, after),
        clock='device',
        sync_live_target=True,
        record_lane_owner='batch_live_v1',
        **shared,
    )
    receipt = copy(
        (clock_shift, clock_shift + 12, before + ' downstairs ' + after),
        scope=scope,
        clock='imported',
        capture_time_trust='untrusted',
        v3_receipt_file='a' * 64,
        **shared,
    )
    recordings = {row['id']: row for row in (trusted, receipt)}
    window = window_of(trusted, receipt)
    card = planner.build('synthetic', window, recordings)
    assert [s['text'] for s in card['transcript_segments'] if s['id'] == 'copy-0'] == ['downstairs']
    assert {s['text'] for s in card['transcript_segments']} == {before, after, 'downstairs'}
    assert set(card['v3_recording_ids']) == set(recordings)
    assert receipt['transcript_segments'][0]['text'] == before + ' downstairs ' + after


@pytest.mark.parametrize(
    'condition', ['other_device', 'other_lock', 'no_device', 'far', 'switch_off', 'ambiguous', 'no_match']
)
def test_receipt_needs_one_trusted_matching_source(monkeypatch, condition):
    text = 'Please pick up the glass samples after the office opens'
    shared = {'source': 'omi', 'client_device_id': 'test-phone'}
    trusted = live((0, 6, text), clock='device', sync_live_target=True, record_lane_owner='batch_live_v1', **shared)
    offset = 90 if condition == 'far' else 24
    spoken = 'The express train is boarding at the second platform' if condition == 'no_match' else text
    receipt = copy(
        (offset, offset + 6, spoken),
        clock='imported',
        capture_time_trust='untrusted',
        v3_receipt_file='a' * 64,
        **shared,
    )
    if condition in ('other_device', 'no_device'):
        receipt['client_device_id'] = 'another-device' if condition == 'other_device' else None
    if condition == 'other_lock':
        receipt['is_locked'] = True
    if condition == 'switch_off':
        monkeypatch.setenv(sync_repeats.SYNC_REPEAT_DEDUPE_ENV, 'off')
    rows = [trusted, receipt]
    if condition == 'ambiguous':
        rows.append(dict(trusted, id='live-two', started_at=T0 + timedelta(seconds=15)))
    built = planner.build('synthetic', window_of(*rows), {row['id']: row for row in rows})
    if condition == 'ambiguous':
        # Uncorroborated, so the ordinary exact-repeat rule applies (panel F1 on #27422): the overlapping live line
        # shows these exact words, and nothing only the copy heard is lost.
        assert [s['text'] for s in built['transcript_segments']].count(spoken) >= 1
        return
    assert any(s['id'] == 'copy-0' and s['text'] == spoken for s in built['transcript_segments'])


def test_unconfirmed_gap_is_not_lost_to_fuzzy_append_on_a_finished_card():
    phrase = 'Our van collected every package outside the warehouse on Tuesday'
    live_row = live(
        (0, 9, phrase),
        source='omi',
        client_device_id='d',
        clock='device',
        sync_live_target=True,
        record_lane_owner='batch_live_v1',
    )
    # One extra word in the middle: the lines are very similar, but neither side of the gap
    # has an eight-word match. Preserve the receipt until its words can be corroborated.
    with_gap = phrase.replace('every package', 'every green package')
    wal = copy(
        (0, 9, with_gap),
        scope='final:batch:wal',
        source='omi',
        client_device_id='d',
        clock='imported',
        capture_time_trust='untrusted',
        v3_receipt_file='c' * 64,
    )
    card = planner.build('synthetic', window_of(live_row), {'live': live_row})
    card['status'] = 'completed'
    rebuilt = planner.build('synthetic', window_of(live_row, wal), {'live': live_row, 'copy': wal}, card)
    assert [s['text'] for s in rebuilt['transcript_segments'] if s['id'] == 'copy-0'] == [with_gap]


@pytest.mark.parametrize('bridge', [False, True])
def test_verified_part_and_its_gap_join_the_live_owner_after_publication(bridge):
    phrase = 'Our van collected every package outside the warehouse on Tuesday'
    trusted = live(
        (2, 8, phrase),
        (80, 85, 'We should check the route.'),
        source='omi',
        client_device_id='d',
        clock='device',
        sync_live_target=True,
        record_lane_owner='batch_live_v1',
    )
    wal = copy(
        (28, 36, phrase + ' downstairs'),
        source='omi',
        client_device_id='d',
        scope='final:batch:copy',
        clock='imported',
        capture_time_trust='untrusted',
        v3_receipt_file='e' * 64,
        claims=[],
    )
    if bridge:
        trusted['client_device_id'] = wal['client_device_id'] = None
        for segment in trusted['transcript_segments']:
            segment['speaker_id_scope'] = 'final:batch:live'
        wal.pop('v3_receipt_file')
        wal.update(
            sync_live_target=False, sync_bridge_pending={'target_id': 'live'}, clock='device', capture_time_trust=None
        )
        wal['transcript_segments'][0].update(start=14.3, end=20.3)
    for row in (trusted, wal):
        row['audio_files'] = [dict(id=row['id'], duration=100, started_at=T0)]
    recordings = {r['id']: r for r in (trusted, wal)}
    card = planner.build('synthetic', window_of(trusted), recordings)
    card['status'] = 'completed'
    cid = card['id']
    trusted['claims'] = [{'start': card['started_at'], 'end': card['finished_at'], 'conversation_id': cid}]
    [window] = planner.preserve_finished_windows(
        [window_of(trusted, wal)], {cid: card}, recordings, absorb_late=True, now=NOW
    )
    assert window.get('existing_id') == cid
    result = planner.build('synthetic', window, recordings, card)
    assert [s['text'] for s in result['transcript_segments'] if s['id'] == 'copy-0'] == ['downstairs']
    assert result['_v3_claims']['copy']
    assert {p['recording_id'] for p in result['recording_pieces']} == {'live', 'copy'}
    for rid, claims in result['_v3_claims'].items():
        recordings[rid]['claims'] = [dict(span, conversation_id=cid) for span in claims]
    again = planner.build('synthetic', window, recordings, dict(result, status='completed'))
    for field in ('transcript_segments', 'recording_pieces', '_v3_claims'):
        assert again[field] == result[field]


def test_uncorroborated_receipt_exact_repeat_shows_once():
    """Panel F1 on #27422: a paired receipt the matcher cannot corroborate (under eight words) keeps the exact-repeat
    rule, so the same utterance is not shown twice. A near repeat with an extra word stays whole (BLE gap)."""
    text = 'Can you send the deck to Alice'
    shared = {'source': 'omi', 'client_device_id': 'test-phone'}
    trusted = live((0, 4, text), clock='device', sync_live_target=True, record_lane_owner='batch_live_v1', **shared)
    receipt = copy(
        (0.2, 4.2, text),
        scope='final:batch:part',
        clock='imported',
        capture_time_trust='untrusted',
        v3_receipt_file='a' * 64,
        **shared,
    )
    recordings = {row['id']: row for row in (trusted, receipt)}
    card = planner.build('synthetic', window_of(trusted, receipt), recordings)
    assert [s['text'] for s in card['transcript_segments']] == [text]
    near = dict(
        receipt,
        transcript_segments=[dict(receipt['transcript_segments'][0], text='Can you send the deck today to Alice')],
    )
    recordings['copy'] = near
    card = planner.build('synthetic', window_of(trusted, near), recordings)
    assert sorted(s['text'] for s in card['transcript_segments']) == sorted(
        [text, 'Can you send the deck today to Alice']
    )


@pytest.mark.parametrize(
    'case',
    [
        'bound',
        'no_device',
        'device',
        'lock',
        'target',
        'missing',
        'contradictory',
        'off',
        'nonoverlap',
        'deleted',
        'unrelated',
        'ambiguous',
    ],
)
def test_bridge_requires_target_partition_and_corroboration(monkeypatch, case):
    from utils.conversations.v3 import receipt_copy

    shared = dict(source='omi', client_device_id=None if case == 'no_device' else 'phone', clock='device')
    phrase = 'eight distinct words help identify exactly one shared passage'
    if case == 'ambiguous':
        phrase = ' '.join(['repeat'] * 12)
    target = rec(
        'live', seg(0, 4, phrase, 'final:batch:a'), sync_live_target=True, record_lane_owner='batch_live_v1', **shared
    )
    spoken = (
        'an unrelated sentence has different words in this recording' if case == 'unrelated' else phrase
    ) + ' downstairs'
    wal = copy(
        (12.3, 16.3, spoken),
        scope='final:batch:b',
        sync_live_target=False,
        sync_bridge_pending={'target_id': 'live'},
        **shared,
    )
    if case == 'device':
        wal['client_device_id'] = None
    elif case == 'lock':
        wal['is_locked'] = True
    elif case == 'target':
        wal['sync_bridge_pending']['target_id'] = 'another'
    elif case == 'contradictory':
        wal.update(clock='imported', capture_time_trust='untrusted', v3_receipt_file='a' * 64)
        wal['sync_bridge_pending']['target_id'] = 'absent'
    elif case == 'missing':
        wal['sync_bridge_pending'] = {}
    elif case == 'off':
        monkeypatch.setenv(sync_repeats.SYNC_REPEAT_DEDUPE_ENV, 'off')
    elif case == 'nonoverlap':
        target['finished_at'] = wal['started_at']
    elif case == 'deleted':
        target['deleted_spans'] = [{'start': 0, 'end': 4}]
    lines = [
        dict(
            conversation_id=row['id'],
            start=T0 + timedelta(seconds=s['start']),
            end=T0 + timedelta(seconds=s['end']),
            text=s['text'],
            segment=s,
        )
        for row in (target, wal)
        for s in row['transcript_segments']
    ]
    visible = receipt_copy.shown(lines, {'live': target, 'copy': wal})
    assert visible[-1]['text'] == ('downstairs' if case in ('bound', 'no_device') else spoken)


def test_late_same_device_wal_with_null_bridge_and_receipt_with_null_bridge():
    """Firestore documents carry explicit sync_bridge_pending=None; both estimated receipts and late
    same-device non-live WAL copies (after bridge expiry) must still corroborate against live."""
    from utils.conversations.v3 import receipt_copy

    phrase = 'eight distinct words help identify exactly one shared passage'
    shared = dict(source='omi', client_device_id='ios_de60a999', clock='device')
    live_row = rec(
        'live',
        seg(0, 4, phrase, 'final:batch:a'),
        sync_live_target=True,
        record_lane_owner='batch_live_v1',
        sync_bridge_pending=None,
        **shared,
    )
    late_wal = copy(
        (12.3, 16.3, phrase + ' downstairs'),
        scope='final:batch:b',
        sync_live_target=False,
        record_lane_owner=None,
        sync_bridge_pending=None,
        **shared,
    )
    est_receipt = copy(
        (24.0, 28.0, phrase + ' upstairs'),
        scope='final:batch:c',
        clock='imported',
        capture_time_trust='untrusted',
        v3_receipt_file='a' * 64,
        sync_bridge_pending=None,
        source='omi',
        client_device_id='ios_de60a999',
    )
    for wal_row, expected in ((late_wal, 'downstairs'), (est_receipt, 'upstairs')):
        lines = [
            dict(
                conversation_id=row['id'],
                start=T0 + timedelta(seconds=s['start']),
                end=T0 + timedelta(seconds=s['end']),
                text=s['text'],
                segment=s,
            )
            for row in (live_row, wal_row)
            for s in row['transcript_segments']
        ]
        visible = receipt_copy.shown(lines, {'live': live_row, 'copy': wal_row})
        assert visible[-1]['text'] == expected


@pytest.mark.parametrize('bridge', [True, False])
def test_uncorroborated_device_wal_copy_keeps_fuzzy_duplicate_rule(bridge):
    """Panel F1 on #27771: a same-device WAL copy with one mid-line substitution (no 8-word anchor)
    must stay subject to outline's >=0.92 whole-line duplicate drop instead of entering unconfirmed."""
    live_text = 'alpha bravo charlie delta echo foxtrot golf hotel india juliet kilo lima mike'
    copy_text = 'alpha bravo charlie delta echo foxtrot golf hotelX india juliet kilo lima mike'
    shared = dict(source='omi', client_device_id='ios_de60a999', clock='device')
    live_row = live((0, 6, live_text), sync_live_target=True, record_lane_owner='batch_live_v1', **shared)
    wal_row = dict(
        copy(
            (0.2, 6.2, copy_text),
            scope='final:batch:wal',
            sync_live_target=False,
            record_lane_owner=None,
            sync_bridge_pending={'target_id': 'live'} if bridge else None,
            **shared,
        ),
        id='wal',
    )
    card = planner.build('synthetic', window_of(live_row, wal_row), {'live': live_row, 'wal': wal_row})
    assert [s['text'] for s in card['transcript_segments']] == [live_text]


def batch_sync_rec(*lines, rid='sync_copy', scope='final:batch:sync-seg-1', **extra):
    defaults = {'record_lane_owner': None, 'sync_content_revision': 1, 'sync_live_target': False}
    defaults.update(extra)
    return rec(rid, *(seg(a, b, text, scope, i) for i, (a, b, text) in enumerate(lines)), **defaults)


def batch_live_rec(*lines, rid='live', scope='final:batch:live-seg-1', **extra):
    defaults = {'record_lane_owner': 'batch_live_v1', 'sync_live_target': True}
    defaults.update(extra)
    return rec(rid, *(seg(a, b, text, scope, i) for i, (a, b, text) in enumerate(lines)), **defaults)


def test_large_live_target_scans_batch_scopes_once_per_outline_and_retained_build(monkeypatch):
    # Without a lane owner the last segment can decide whether every batch unit is a sync copy.
    row = batch_live_rec(*((i, i + 0.75, f'Line {i}') for i in range(2000)), record_lane_owner=None)
    row['finished_at'] = T0 + timedelta(seconds=2000)
    row['transcript_segments'][0]['text'] = LIVE_LINE
    original = deepcopy(row)
    recordings = {'live': row}
    classify = sync_repeats._is_batch_sync_recording
    scans = []

    def counted(recording):
        scans.append(recording['id'])
        return classify(recording)

    monkeypatch.setattr(sync_repeats, '_is_batch_sync_recording', counted)
    window = window_of(row)
    assert scans == ['live']
    stored = dict(planner.build('synthetic', window, recordings), status='completed', v3_unlocked=False)
    scans.clear()
    rebuilt = planner.build('synthetic', window, recordings, stored)
    assert scans == ['live']
    assert rebuilt['transcript_segments'] == original['transcript_segments']
    assert row == original

    # The same recording now has a live line. Reclassify it and hide only the batch copy.
    row['transcript_segments'].append(seg(0, 0.75, LIVE_LINE, 'socket:0'))
    scans.clear()
    lines = projected_lines(row)
    assert scans == ['live']
    assert [line['segment']['id'] for line in lines if line.get(sync_repeats.HIDDEN)] == ['live-0']


@pytest.mark.parametrize('malformed_shape', ['string-element', 'mapping-field'])
def test_present_in_skips_malformed_recording_transcript_segments(malformed_shape):
    sync_row = batch_sync_rec((0.0, 6.0, LIVE_LINE))
    segment = sync_row['transcript_segments'][0]
    recordings = {sync_row['id']: sync_row}
    if malformed_shape == 'string-element':
        sync_row['transcript_segments'].insert(0, 'invalid segment')
    else:
        recordings['malformed'] = {'transcript_segments': {'segment': segment}}

    already_present = planner.present_in([segment], recordings=recordings)

    # A changed span avoids the exact-match path. The batch scope needs recording context to count as sync.
    assert already_present(dict(segment, end=5.0), compare_text=False)


def test_batch_lane_device_sync_upload_is_hidden_against_socket_and_batch_live():
    covered = 'We should move the planning meeting to Thursday because the venue is booked on Wednesday.'
    continued = f'{covered} Remember to bring the signed contract tomorrow.'
    split_a = 'We should move the planning meeting'
    split_b = 'to Thursday because the venue is booked on Wednesday.'
    for live_row in (
        live((0.0, 6.0, covered)),
        batch_live_rec((0.0, 6.0, covered)),
        batch_live_rec((0.0, 6.0, covered), rid='desktop', record_lane_owner='batch_sync_v1', sync_live_target=False),
    ):
        for sync_row in (
            batch_sync_rec((0.2, 3.0, split_a), (3.1, 6.2, split_b)),
            batch_sync_rec((0.2, 8.0, continued), sync_live_target=None),
        ):
            visible = shown(live_row, sync_row)
            if len(sync_row['transcript_segments']) == 2:
                assert visible == [(live_row['id'], covered)]
            else:
                assert visible == [
                    (live_row['id'], covered),
                    ('sync_copy', 'Remember to bring the signed contract tomorrow.'),
                ]


def test_live_only_batch_recordings_do_not_hide_each_other_or_tokenize_cover(monkeypatch):
    def boom(*_args, **_kwargs):
        raise AssertionError('Live final:batch recordings must not trigger Cover tokenization')

    monkeypatch.setattr(sync_repeats, 'Cover', boom)
    text = 'We should move the planning meeting to Thursday because the venue is booked on Wednesday.'
    a = batch_live_rec((0.0, 6.0, text), rid='a', scope='final:batch:a-0')
    b = batch_live_rec((25.0, 31.0, text), rid='b', scope='final:batch:b-0')
    assert shown(a, b) == [('a', text), ('b', text)]

    unmarked_a = rec('ua', seg(0.0, 6.0, text, 'final:batch:ua-0'))
    unmarked_b = rec('ub', seg(25.0, 31.0, text, 'final:batch:ub-0'))
    assert shown(unmarked_a, unmarked_b) == [('ua', text), ('ub', text)]


def test_two_batch_lane_sync_uploads_do_not_cover_each_other():
    text = 'We should move the planning meeting to Thursday because the venue is booked on Wednesday.'
    part_a = 'We should move the planning meeting'
    part_b = 'to Thursday because the venue is booked on Wednesday.'
    first = batch_sync_rec((0.0, 6.0, text), rid='sync-a', scope='final:batch:sa-0')
    second = batch_sync_rec((0.2, 3.0, part_a), (3.1, 6.2, part_b), rid='sync-b', scope='final:batch:sb-0')
    assert shown(first, second) == [('sync-a', text), ('sync-b', part_a), ('sync-b', part_b)]
    assert sync_repeats.is_sync(first['transcript_segments'][0], first)
    assert not sync_repeats.covers(first['transcript_segments'][0], first)


def test_mixed_live_row_hides_only_its_batch_sync_segments():
    text = 'We should move the planning meeting to Thursday because the venue is booked on Wednesday.'
    live_row = live((0.0, 6.0, text), sync_live_target=True)
    mixed = rec(
        'target',
        seg(0.0, 6.0, text, 'socket:0', 0),
        seg(25.0, 31.0, text, 'final:batch:synced-1', 1),
        sync_live_target=True,
        record_lane_owner=None,
    )
    assert shown(live_row, mixed) == [('live', text), ('target', text)]
    # When the mixed sync segment falls inside the live span, only that batch-sync segment hides.
    overlap_mixed = rec(
        'target',
        seg(0.0, 6.0, 'First distinct live sentence before the sync fragment.', 'socket:0', 0),
        seg(1.0, 7.0, text, 'final:batch:synced-1', 1),
        sync_live_target=True,
        record_lane_owner=None,
    )
    assert shown(live_row, overlap_mixed) == [
        ('live', text),
        ('target', 'First distinct live sentence before the sync fragment.'),
    ]


@pytest.mark.parametrize('scope_mode', ['sync', 'batch'])
def test_japanese_chinese_and_thai_repeats_hide_across_line_breaks_and_keep_new_tail(scope_mode):
    samples = [
        (
            [
                (
                    60.0,
                    67.28,
                    '港の近くにある小さな灯台では毎朝みんなが集まって今日の天気と海の様子について話しています',
                ),
                (
                    72.34,
                    82.46,
                    '来週の遠足では森の中をゆっくり歩いて途中の小川でお弁当を食べてから博物館へ行く予定です',
                ),
                (84.79, 89.72, '雨が降ったときは体育館で折り紙と歌の練習をすることにしましょう'),
            ],
            [
                (60.39, 63.1, '港の近くにある小さな灯台では毎朝みんなが'),
                (62.99, 73.01, '集まって今日の天気と海の様子について話しています。来週の遠足では'),
                (74.79, 82.09, '森の中をゆっくり歩いて途中の小川でお弁当を食べてから博物館へ行く予定です。'),
                (
                    85.32,
                    92.97,
                    '雨が降ったときは体育館で折り紙と歌の練習をすることにしましょう。それから帰りのバスは五時に出ます',
                ),
            ],
            'それから帰りのバスは五時に出ます',
        ),
        (
            [
                (60.0, 68.0, '明天上午我们在海边的小公园集合一起讨论下个季度的产品发布计划'),
                (70.0, 79.0, '如果下雨的话大家就先回到公司三楼的会议室继续完成剩下的测试任务'),
            ],
            [
                (60.4, 69.0, '明天上午我们在海边的小公园集合一起讨论下个季度的产品发布计划。'),
                (70.2, 82.0, '如果下雨的话大家就先回到公司三楼的会议室继续完成剩下的测试任务。晚上再一起去吃晚饭吧'),
            ],
            '晚上再一起去吃晚饭吧',
        ),
        (
            [
                (
                    60.0,
                    68.0,
                    'พรุ่งนี้ตอนเช้าพวกเราทุกคนจะไปพบกันที่ห้องประชุมชั้นสามเพื่อสรุปแผนงานทั้งหมดก่อนเริ่มงาน',
                ),
            ],
            [
                (
                    60.5,
                    72.0,
                    'พรุ่งนี้ตอนเช้าพวกเราทุกคนจะไปพบกันที่ห้องประชุมชั้นสามเพื่อสรุปแผนงานทั้งหมดก่อนเริ่มงาน แล้วค่อยเดินทางไปเยี่ยมลูกค้า',
                ),
            ],
            'แล้วค่อยเดินทางไปเยี่ยมลูกค้า',
        ),
    ]
    for live_lines, sync_lines, expected_tail in samples:
        live_row = live(*live_lines)
        expected_copy_id = 'copy' if scope_mode == 'sync' else 'sync_copy'
        sync_row = (
            copy(*sync_lines) if scope_mode == 'sync' else batch_sync_rec(*sync_lines, scope='final:batch:unspaced-1')
        )
        result = shown(live_row, sync_row)
        assert [cid for cid, _ in result] == ['live'] * len(live_lines) + [expected_copy_id]
        assert result[-1] == (expected_copy_id, expected_tail)


def test_unspaced_cutoff_and_thai_combining_marks_and_negative_controls():
    # Five or more unspaced characters remain kept; four or fewer remaining characters are dropped.
    ja_live = '雨が降ったときは体育館で折り紙と歌の練習をすることにしましょう'
    short_tail_copy = copy((0.2, 6.2, f'{ja_live}。はい。'))
    assert shown(live((0.0, 6.0, ja_live)), short_tail_copy) == [('live', ja_live)]

    long_tail_copy = copy((0.2, 6.2, f'{ja_live}。五時に出発'))
    assert shown(live((0.0, 6.0, ja_live)), long_tail_copy) == [('live', ja_live), ('copy', '五時に出発')]

    # Thai combining marks stay attached to their base consonant when trimming before new words.
    thai_live = 'วันนี้ตอนเช้าพวกเราทุกคนประชุมเรื่องแผนงานไตรมาสใหม่'
    thai_kept = 'เพื่อเตรียมงานสัปดาห์หน้า'  # starts with เ-พ-ื-่-อ containing combining vowel+tone marks
    thai_copy = batch_sync_rec((0.2, 7.0, f'{thai_live} {thai_kept}'))
    assert shown(live((0.0, 5.5, thai_live)), thai_copy) == [('live', thai_live), ('sync_copy', thai_kept)]

    # Common short unspaced greetings/clauses seconds apart do NOT falsely hide distinct sentences.
    for live_text, copy_text in [
        ('おはようございます。また明日話しましょう。', 'おはようございます。資料を確認しましたか。'),
        ('ありがとうございます。次の議題に移ります。', 'ありがとうございます。午後から雨が降るそうです。'),
        ('我觉得这个问题。还需要再仔细讨论一下。', '我觉得这个问题。其实早就已经解决了吧。'),
        ('สวัสดีครับวันนี้สบายดีไหม', 'สวัสดีครับพรุ่งนี้เจอกันนะครับ'),
    ]:
        assert shown(live((0.0, 4.0, live_text)), copy((4.5, 8.5, copy_text))) == [
            ('live', live_text),
            ('copy', copy_text),
        ]

    # Speech only the batch/sync copy heard is always kept.
    only_ja = '駅前の新しいパン屋さんは朝七時から開いているそうです'
    assert shown(batch_sync_rec((0.0, 5.0, only_ja))) == [('sync_copy', only_ja)]


def test_kill_switch_off_restores_batch_sync_and_unspaced_repeats_across_planner_build(monkeypatch):
    ja_live = '港の近くにある小さな灯台では毎朝みんなが集まって今日の天気と海の様子について話しています'
    ja_part_1 = '港の近くにある小さな灯台では毎朝みんなが'
    ja_part_2 = '集まって今日の天気と海の様子について話しています'
    live_row = live((0.0, 6.0, ja_live))
    sync_row = batch_sync_rec((0.2, 3.0, ja_part_1), (3.1, 6.2, ja_part_2))
    assert shown(live_row, sync_row) == [('live', ja_live)]

    window = window_of(live_row, sync_row)
    card = planner.build('synthetic', window, {'live': live_row, 'sync_copy': sync_row})
    assert [s['text'] for s in card['transcript_segments']] == [ja_live]

    monkeypatch.setenv(sync_repeats.SYNC_REPEAT_DEDUPE_ENV, 'off')
    assert shown(live_row, sync_row) == [('live', ja_live), ('sync_copy', ja_part_1), ('sync_copy', ja_part_2)]

    # Flipping off and rebuilding the finished card with a previously deduplicated batch-sync row appends cleanly.
    rebuilt = planner.build(
        'synthetic',
        window_of(live_row, sync_row),
        {'live': live_row, 'sync_copy': sync_row},
        {
            **card,
            'id': card['id'],
            'structured': ENTRY,
            'v3_recording_ids': ['live', 'sync_copy'],
            'v3_unlocked': False,
            'status': 'completed',
        },
    )
    assert [s['text'] for s in rebuilt['transcript_segments']] == [ja_live, ja_part_1, ja_part_2]
