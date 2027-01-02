"""Experiment ``end_open_conversation``: an End with no stored text gets its conversation at once.

Off (the default) nothing is kept with an End, the builder reads no End for this and plans exactly as
before. On, the pass an End wakes writes the ended conversation from that End's live words (they arrive
only with ``live_words_cascade``) when no conversation holds its speech, stored text that lands later
joins that same conversation, and its first landing owes one summary pass outside the one late rewrite.
"""

from datetime import datetime, timedelta, timezone
from unittest.mock import Mock

import pytest

from config import reliability_experiments
from database import conversations_v3_manual_cuts as cuts_db
from utils.conversations.v3 import end_record, live_tail, planner, policy

NOW = datetime(2026, 12, 1, 20, 54, 50, tzinfo=timezone.utc)
END = NOW + timedelta(seconds=9)
ON = 'end_open_conversation'
# The live words themselves are accepted, stored and read by the summary only under these two.
WITH_WORDS = ON + ',live_words_cascade,vendor_recognizer_on_opened_app'
RECORDING = {'language': 'en', 'source': 'omi', 'data_protection_level': 'enhanced', 'private_cloud_sync_enabled': True}


@pytest.fixture
def on(monkeypatch):
    monkeypatch.setenv(reliability_experiments.ENV, ON)


@pytest.fixture
def off(monkeypatch):
    monkeypatch.delenv(reliability_experiments.ENV, raising=False)


def words(*spans, text='one two three'):
    """Live words as the stored End keeps them: lines of ``[text, start, end]`` in epoch seconds."""
    return [
        [[text, (NOW + timedelta(seconds=a)).timestamp(), (NOW + timedelta(seconds=b)).timestamp()]] for a, b in spans
    ]


def end(at=END, lines=None, recording=None):
    return {
        'at': at,
        'lines': lines if lines is not None else words((3, 5), (5, 8)),
        'recording': recording or RECORDING,
    }


def conversation(cid='other', *, start, seconds, **extra):
    return {
        'id': cid,
        'status': 'completed',
        'v3_derived': True,
        'started_at': start,
        'finished_at': start + timedelta(seconds=seconds),
        **extra,
    }


def test_an_end_with_words_and_no_conversation_gets_a_user_ended_row():
    (row,) = end_record.rows('u', [end()], [], {})
    assert row['id'] == end_record.identifier('u', END)
    assert row[planner.CUT_FIELD] == END and row[policy.END_RECORD] is True
    assert (row['started_at'], row['finished_at']) == (NOW + timedelta(seconds=3), NOW + timedelta(seconds=8))
    assert row['manual_end'] is True and row['v3_derived'] is True and row['v3_process_pending'] is False
    assert row['status'] == 'processing' and row['tile_state'] == 'transcribing' and row['home_hidden'] is False
    assert row['transcript_segments'] == [] and row['v3_recording_ids'] == [] and row['_v3_claims'] == {}
    assert row['v3_rewrites'] == 0 and row['sync_content_revision'] == 1
    assert (row['language'], row['source'], row['data_protection_level']) == ('en', 'omi', 'enhanced')
    assert row['private_cloud_sync_enabled'] is True and row['is_locked'] is False
    # The existing rules then carry it: a user-ended row is kept whatever its transcript holds, and it
    # is finished (not open), so planner.Ownership treats it as an ended owner.
    assert policy.manual_intent(row) and not planner.is_unlocked(row)


def test_the_id_is_one_per_owner_and_end_instant():
    assert end_record.identifier('u', END) == end_record.identifier('u', END.replace(tzinfo=None))
    assert end_record.identifier('u', END) != end_record.identifier('u', END + timedelta(milliseconds=1))
    assert end_record.identifier('u', END) != end_record.identifier('v', END)


def test_the_words_never_reach_past_the_end():
    (row,) = end_record.rows('u', [end(lines=words((3, 5), (8, 12)))], [], {})
    assert row['finished_at'] == END


@pytest.mark.parametrize(
    'row, reason',
    [
        ({planner.CUT_FIELD: END}, 'the conversation that End closed is already there'),
        ({'status': 'in_progress'}, 'a conversation still open before the End may be the one it closes'),
        ({'v3_unlocked': True}, 'a held preview before the End may be the one it closes'),
        ({}, 'a finished conversation covers the time of the words'),
    ],
)
def test_no_row_when_a_conversation_holds_or_may_take_that_speech(row, reason):
    other = conversation(start=NOW, seconds=6, **row)
    assert end_record.rows('u', [end()], [], {'other': other}) == [], reason
    assert end_record.rows('u', [end()], [other], {}) == [], 'the same for a row this pass planned'


def test_a_conversation_that_ended_before_the_words_or_was_deleted_does_not_stand_in_the_way():
    earlier = conversation(
        start=NOW - timedelta(minutes=2), seconds=60, **{planner.CUT_FIELD: NOW - timedelta(seconds=50)}
    )
    deleted = conversation('gone', start=NOW, seconds=6, deleted=True)
    assert len(end_record.rows('u', [end()], [], {'other': earlier, 'gone': deleted})) == 1


def test_an_open_conversation_from_another_time_does_not_stand_in_the_way():
    # Late sync of old audio can be built, still open, in the very pass an End wakes.
    old = conversation(start=NOW - timedelta(days=5), seconds=600, status='in_progress')
    held = conversation('held', start=NOW - timedelta(hours=2), seconds=60, v3_unlocked=True)
    assert len(end_record.rows('u', [end()], [old], {'held': held})) == 1
    # One whose last speech is less than a silence gap before the first live word still does.
    near = conversation(start=NOW - timedelta(minutes=6), seconds=120, status='in_progress')
    assert end_record.rows('u', [end()], [near], {}) == []
    assert len(end_record.rows('u', [end()], [near], {}, silence_gap=timedelta(minutes=2))) == 1


def test_few_words_or_an_id_already_loaded_write_nothing():
    assert end_record.rows('u', [end(lines=words((3, 5), text='one two'))], [], {}) == []
    cid = end_record.identifier('u', END)
    assert end_record.rows('u', [end()], [], {cid: {'id': cid, 'deleted': True}}) == []


def test_two_ends_get_a_row_each_and_a_repeat_of_one_does_not():
    later = END + timedelta(seconds=30)
    second = end(at=later, lines=words((12, 20), (20, 30)))
    assert [row[planner.CUT_FIELD] for row in end_record.rows('u', [end(), second, end()], [], {})] == [END, later]


def test_off_nothing_is_kept_with_an_end_and_nothing_is_read(off, monkeypatch):
    note, read = Mock(), Mock()
    monkeypatch.setattr(cuts_db, 'note_recording', note)
    monkeypatch.setattr(cuts_db, 'recent_with_words', read)
    end_record.note_recording('u', 'cut-1', {'recording': True, **RECORDING}, {'v': 1, 'lines': []})
    assert end_record.load('u', END) == []
    note.assert_not_called()
    read.assert_not_called()


def test_on_the_end_keeps_the_recording_attributes_a_conversation_is_built_with(on, monkeypatch):
    note = Mock()
    monkeypatch.setattr(cuts_db, 'note_recording', note)
    row = {'recording': True, 'id': 'rec', 'transcript_segments': 'blob', 'status': 'in_progress', **RECORDING}
    end_record.note_recording('u', 'cut-1', row, {'v': 1, 'lines': []})
    note.assert_called_once_with('u', 'cut-1', RECORDING)


@pytest.mark.parametrize(
    'cut_id, row, tail',
    [
        (None, {'recording': True}, {'v': 1}),  # the End was not stored
        ('cut-1', {'recording': True}, None),  # it carries no live words
        ('cut-1', None, {'v': 1}),  # no listening session
        ('cut-1', {'recording': False}, {'v': 1}),  # a legacy row, not a recording
        ('cut-1', {'recording': True, 'is_locked': True}, {'v': 1}),
        ('cut-1', {'recording': True, 'uses_custom_stt': True}, {'v': 1}),
        ('cut-1', {'recording': True, 'discarded': True}, {'v': 1}),
    ],
)
def test_on_nothing_is_kept_when_there_is_no_record_to_build(on, monkeypatch, cut_id, row, tail):
    note = Mock()
    monkeypatch.setattr(cuts_db, 'note_recording', note)
    end_record.note_recording('u', cut_id, row, tail)
    note.assert_not_called()


def test_on_the_end_never_fails_on_this_write_and_the_pass_never_fails_on_the_read(on, monkeypatch):
    monkeypatch.setattr(cuts_db, 'note_recording', Mock(side_effect=RuntimeError('store down')))
    monkeypatch.setattr(cuts_db, 'recent_with_words', Mock(side_effect=RuntimeError('store down')))
    end_record.note_recording('u', 'cut-1', {'recording': True}, {'v': 1})
    assert end_record.load('u', END) == []


def test_on_the_pass_reads_the_ends_of_the_last_minutes(on, monkeypatch):
    read = Mock(return_value=[end()])
    monkeypatch.setattr(cuts_db, 'recent_with_words', read)
    assert end_record.load('u', END) == [end()]
    read.assert_called_once_with('u', END - end_record.WINDOW)


def line(at, seconds=2, *, recording='rec', sid='stored'):
    start = NOW + timedelta(seconds=at)
    text = f'{sid} words here'  # words of its own: a retained row drops a line that repeats a stored one
    return {
        'start': start,
        'end': start + timedelta(seconds=seconds),
        'text': text,
        'speaker': 'ME',
        'conversation_id': recording,
        'segment': {'id': sid, 'text': text, 'start': 0.0, 'end': float(seconds)},
    }


def record_row(**extra):
    (row,) = end_record.rows('u', [end()], [], {})
    return {**row, 'status': 'completed', 'tile_state': 'done', 'v3_process_pending': False, **extra}


def test_stored_speech_from_the_records_own_time_belongs_to_it():
    row = record_row()
    owners = planner.Ownership({row['id']: row}, {'rec': {}})
    assert owners.owner_of(line(4))['id'] == row['id'], 'inside the time of the live words'
    assert owners.owner_of(line(8.5, 0.4))['id'] == row['id'], 'after the last live word, before the End'
    assert owners.owner_of(line(9)) is None, 'speech from the End on starts the next conversation'
    # A recording that already carries claims of another conversation gives up only its unclaimed speech.
    claimed = {'rec': {'claims': [{'conversation_id': 'elsewhere', 'start': NOW, 'end': NOW + timedelta(seconds=2)}]}}
    owners = planner.Ownership({row['id']: row}, claimed)
    assert owners.owner_of(line(4))['id'] == row['id']
    assert owners.owner_of(line(1, 0.5)) is None


def landed_row(**extra):
    """The record after its first stored speech: the mark cleared, one line published and claimed."""
    return record_row(
        **{policy.END_RECORD: False},
        finished_at=NOW + timedelta(seconds=6),
        v3_recording_ids=['rec'],
        transcript_segments=[{'id': 's1', 'text': 'stored words here', 'start': 1.0, 'end': 3.0}],
        **extra,
    )


def claim(cid, start, end):
    return {'conversation_id': cid, 'start': NOW + timedelta(seconds=start), 'end': NOW + timedelta(seconds=end)}


def test_once_it_holds_stored_speech_it_still_owns_its_whole_time_before_the_end():
    # Stored text lands in pieces. The first landing clears the mark (service: first_stored_words); the
    # later pieces, inside the row's time and outside its audio claim, are still its own.
    row = landed_row()
    owners = planner.Ownership({row['id']: row}, {'rec': {'claims': [claim(row['id'], 4, 6)]}})
    assert owners.owner_of(line(7))['id'] == row['id'], 'after its last line, as any ended conversation'
    assert owners.owner_of(line(6.5, 1, sid='new'))['id'] == row['id'], 'before its end, outside its claim'
    assert owners.owner_of(line(3.2, 0.5, sid='new'))['id'] == row['id'], 'before its first stored line'
    assert owners.owner_of(line(9)) is None, 'speech from the End on starts the next conversation'


def test_an_ended_conversation_built_from_stored_text_owns_its_stretch_the_same_way():
    # No END_RECORD field: the row was built from stored text and closed by the End. The End is the key,
    # not how the row came to be, so its reach is the same.
    row = landed_row()
    del row[policy.END_RECORD]
    owners = planner.Ownership({row['id']: row}, {'rec': {'claims': [claim(row['id'], 4, 6)]}}, cuts=[END])
    assert owners.owner_of(line(7))['id'] == row['id'], 'after its last line'
    assert owners.owner_of(line(3.2, 0.5, sid='new'))['id'] == row['id'], 'before its last line'
    assert owners.owner_of(line(2, 0.5, sid='new'))['id'] == row['id'], 'before its start, inside the stretch'
    assert owners.owner_of(line(5.5, 1, sid='new'))['id'] == row['id'], 'across the edge of its own claim'
    assert owners.owner_of(line(9)) is None, 'speech from the End on starts the next conversation'
    assert owners.owner_of(line(-310, 1)) is None, 'a silence gap before its start is another conversation'


@pytest.mark.parametrize(
    'change, why',
    [
        ({planner.CUT_FIELD: None}, 'no stored End closed it (the baseline, and every row with the experiment off)'),
        ({'manual_end': False}, 'it was not ended by its owner'),
        ({'v3_unlocked': True}, 'it is still open: ordinary planning owns its extent'),
        ({'deleted': True}, 'it is deleted: a tombstone owns only what it published'),
    ],
)
def test_a_row_no_end_closed_has_no_reach_beyond_what_it_published(change, why):
    row = {**landed_row(), **change}
    row.pop(policy.END_RECORD)
    owners = planner.Ownership({row['id']: row}, {'rec': {'claims': [claim(row['id'], 4, 6)]}}, cuts=[END])
    assert owners.owner_of(line(3.2, 0.5, sid='new')) is None, why
    assert owners.owner_of(line(7, sid='new')) is None, why


@pytest.mark.parametrize('mark', [True, False])
def test_stored_speech_from_just_before_the_first_live_word_belongs_to_it(mark):
    # The stored text is timed by another recogniser: its first line can start before the first live word.
    row = record_row(**{policy.END_RECORD: mark})
    owners = planner.Ownership({row['id']: row}, {'rec': {}})
    assert owners.owner_of(line(2.4, 1))['id'] == row['id']
    assert owners.owner_of(line(-290, 1))['id'] == row['id']
    assert owners.owner_of(line(-310, 1)) is None, 'a silence gap before its start is another conversation'
    near = planner.Ownership({row['id']: row}, {'rec': {}}, silence_gap=timedelta(seconds=60))
    assert near.owner_of(line(-50, 1))['id'] == row['id'] and near.owner_of(line(-70, 1)) is None


def test_it_never_reaches_before_the_previous_end_or_into_an_earlier_conversation():
    row = record_row()
    previous_end = NOW + timedelta(seconds=1)
    owners = planner.Ownership({row['id']: row}, {'rec': {}}, cuts=[previous_end, END, END + timedelta(seconds=60)])
    assert owners.owner_of(line(0.5, 0.2)) is None, 'speech from before the previous End is that End\'s'
    assert owners.owner_of(line(1, 0.5))['id'] == row['id'], 'a line belongs to the side of an End it starts on'
    # A conversation that started earlier bounds it the same way, ended by an End or not.
    earlier = conversation('earlier', start=NOW - timedelta(seconds=30), seconds=32)
    owners = planner.Ownership({'earlier': earlier, row['id']: row}, {'rec': {}})
    assert owners.owner_of(line(1.5, 0.3, sid='inside'))['id'] == 'earlier', 'inside the earlier one: its own'
    assert owners.owner_of(line(2.5, 0.3))['id'] == row['id']
    # One that overlaps the record never pushes the reach past the record's own start.
    over = conversation('over', start=NOW - timedelta(seconds=30), seconds=36)
    owners = planner.Ownership({row['id']: row, 'over': over}, {'rec': {'claims': []}})
    assert owners.owner_of(line(3.5, 0.3))['id'] == row['id']
    assert owners.owner_of(line(2.5, 0.3)) is None


def test_the_end_of_a_loaded_earlier_conversation_bounds_it_when_the_pass_read_no_such_end():
    # The pass reads the Ends from its earliest recording on, so an earlier End may not be among them. The
    # conversation that End closed carries it: speech between that row's last line and its End is that
    # row's, never the next conversation's, in either row order.
    row = record_row()
    earlier_end = NOW + timedelta(seconds=2)
    earlier = conversation(
        'earlier', start=NOW - timedelta(seconds=30), seconds=30, manual_end=True, **{planner.CUT_FIELD: earlier_end}
    )
    for existing in ({'earlier': earlier, row['id']: row}, {row['id']: row, 'earlier': earlier}):
        owners = planner.Ownership(existing, {'rec': {}})
        assert owners.owner_of(line(1, 0.5, sid='held'))['id'] == 'earlier', 'held audio of the earlier End'
        assert owners.owner_of(line(2.2, 0.5, sid='next'))['id'] == row['id'], 'after that End: this one\'s'


def test_its_own_claim_never_keeps_it_from_a_line_and_another_conversations_does():
    row = landed_row()
    # A later piece re-timed a turn across the edge of the audio the row already claims.
    own = planner.Ownership({row['id']: row}, {'rec': {'claims': [claim(row['id'], 4, 6)]}})
    assert own.owner_of(line(5.5, 1, sid='retimed'))['id'] == row['id']
    other = planner.Ownership(
        {row['id']: row}, {'rec': {'claims': [claim(row['id'], 4, 6), claim('elsewhere', 6.2, 7)]}}
    )
    assert other.owner_of(line(5.5, 1, sid='retimed')) is None
    assert other.owner_of(line(7.5, 0.5, sid='free'))['id'] == row['id']


def planned(*lines, manual_end=False):
    return {
        'lines': list(lines),
        'finished': True,
        'manual_end': manual_end,
        'title': 'Planned',
        'kind': 'conversation',
        'line': 'A planned line',
        'emoji': '💬',
    }


def test_landed_speech_joins_the_record_and_keeps_its_id():
    row = record_row()
    existing, recordings = {row['id']: row}, {'rec': {'language': 'en', 'source': 'omi'}}
    first, second, after = line(3.5, sid='a'), line(6, sid='b'), line(12, sid='after')
    windows = planner.preserve_finished_windows(
        [planned(first, second, manual_end=True), planned(after)], existing, recordings
    )
    assert [(w.get('existing_id'), [l['segment']['id'] for l in w['lines']]) for w in windows] == [
        (row['id'], ['a', 'b']),
        (None, ['after']),
    ]
    built = planner.build('u', windows[0], recordings, row)
    assert built['id'] == row['id'] and built['manual_end'] is True and built[planner.CUT_FIELD] == END
    assert [segment['id'] for segment in built['transcript_segments']] == ['a', 'b']
    assert built['v3_recording_ids'] == ['rec'] and built['started_at'] == row['started_at']
    assert built['finished_at'] == NOW + timedelta(seconds=8)
    assert built['sync_content_revision'] == 2


def test_a_line_before_its_start_moves_the_start_and_the_stored_offsets_with_it():
    row = landed_row(recording_pieces=[], audio_files=[])
    recordings = {'rec': {'language': 'en', 'source': 'omi', 'claims': [claim(row['id'], 4, 6)]}}
    early = line(2.4, 1, sid='early')
    window = {**planned(early, manual_end=True), 'existing_id': row['id']}
    built = planner.build('u', window, recordings, row)
    assert built['started_at'] == NOW + timedelta(seconds=2.4) and built['finished_at'] == row['finished_at']
    assert [(s['id'], round(s['start'], 3), round(s['end'], 3)) for s in built['transcript_segments']] == [
        ('early', 0.0, 1.0),
        ('s1', 1.6, 3.6),
    ]
    # Its audio claim grows to the new speech and keeps what it held.
    assert built['_v3_claims']['rec'] == [
        {'start': NOW + timedelta(seconds=2.4), 'end': NOW + timedelta(seconds=3.4)},
        {'start': NOW + timedelta(seconds=4), 'end': NOW + timedelta(seconds=6)},
    ]
    # The same for a row built from stored text that the End closed: the End is the key.
    del row[policy.END_RECORD]
    same = planner.build('u', window, recordings, row)
    assert same['started_at'] == built['started_at'] and same['_v3_claims'] == built['_v3_claims']
    # A finished row no End closed keeps its start and its claim, as before.
    del row[planner.CUT_FIELD]
    kept = planner.build('u', window, recordings, row)
    assert kept['started_at'] == row['started_at']
    assert kept['_v3_claims']['rec'] == [{'start': NOW + timedelta(seconds=4), 'end': NOW + timedelta(seconds=6)}]


def stored(monkeypatch, found, *, id_free=True):
    """Stand in the two store reads of ``end_record.free``; returns the list of ranges asked for."""
    asked = []

    def overlapping(uid, left, right):
        asked.append((left, right))
        if isinstance(found, Exception):
            raise found
        return found

    monkeypatch.setattr(end_record.store, 'overlapping', overlapping)
    monkeypatch.setattr(end_record.store, 'id_free', lambda uid, cid: id_free)
    monkeypatch.setattr(end_record.store, 'has_stored_end', lambda uid, at: False)
    return asked


def test_the_store_is_asked_about_the_time_the_end_could_belong_to(monkeypatch):
    (row,) = end_record.rows('u', [end()], [], {})
    asked = stored(monkeypatch, [])
    assert end_record.free('u', row, set()) is True
    assert asked == [(NOW + timedelta(seconds=3) - timedelta(minutes=5), END)]
    asked.clear()
    assert end_record.free('u', row, set(), silence_gap=timedelta(minutes=2)) is True
    assert asked == [(NOW + timedelta(seconds=3) - timedelta(minutes=2), END)]


@pytest.mark.parametrize(
    'other, reason',
    [
        ({planner.CUT_FIELD: END}, 'a stored conversation carries that End'),
        ({'status': 'in_progress'}, 'a stored conversation is still open before the End'),
        ({'v3_unlocked': True}, 'a held preview before the End'),
        ({}, 'a stored conversation covers the time of the words'),
    ],
)
def test_a_conversation_the_pass_did_not_load_still_takes_the_end(monkeypatch, other, reason):
    (row,) = end_record.rows('u', [end()], [], {})
    stored(monkeypatch, [conversation(start=NOW, seconds=6, **other)])
    assert end_record.free('u', row, set()) is False, reason
    # A row the pass loaded or planned was judged as the pass has it now, not as the store last saw it.
    assert end_record.free('u', row, {'other'}) is True


def test_stored_conversations_from_another_time_or_deleted_leave_the_end_free(monkeypatch):
    (row,) = end_record.rows('u', [end()], [], {})
    earlier = conversation(
        start=NOW - timedelta(minutes=2), seconds=60, **{planner.CUT_FIELD: NOW - timedelta(seconds=50)}
    )
    stored(monkeypatch, [earlier, conversation('gone', start=NOW, seconds=6, deleted=True)])
    assert end_record.free('u', row, set()) is True


def test_an_id_already_held_in_the_store_is_not_free(monkeypatch):
    (row,) = end_record.rows('u', [end()], [], {})
    stored(monkeypatch, [], id_free=False)
    assert end_record.free('u', row, set()) is False


@pytest.mark.parametrize('answer', [RuntimeError('store down'), None])
def test_a_failed_or_incomplete_store_read_is_not_free(monkeypatch, answer):
    (row,) = end_record.rows('u', [end()], [], {})
    stored(monkeypatch, answer)
    fallback = Mock()
    monkeypatch.setattr(end_record, 'record_fallback', fallback)
    assert end_record.free('u', row, set()) is False
    fallback.assert_called_once()
    assert fallback.call_args.kwargs['outcome'] == 'degraded'


def test_the_first_stored_words_owe_a_pass_and_only_the_first():
    row = record_row()
    assert end_record.first_stored_words(row, 0, 13) is True
    assert end_record.first_stored_words(row, 0, 0) is False, 'nothing landed'
    assert end_record.first_stored_words({**row, policy.END_RECORD: False}, 0, 13) is False, 'already counted'
    assert end_record.first_stored_words(row, 8, 5) is False, 'it already holds stored words'
    assert end_record.first_stored_words(None, 0, 13) is False
    assert end_record.first_stored_words({'id': 'ordinary'}, 0, 13) is False, 'every other row keeps the baseline'


def test_no_created_delivery_while_the_notes_rest_on_live_words_alone():
    done = record_row(v3_notes_written=True)
    assert policy.created_eligible(done) is False
    assert policy.created_eligible({**done, policy.END_RECORD: False}) is True


def test_preexisting_pending_end_record_waits_for_stored_words():
    row = record_row(v3_process_pending=True)
    assert policy.awaiting_end_transcript(row)
    assert not policy.awaiting_end_transcript({**row, 'transcript_segments': [{'text': 'Stored speech'}]})


@pytest.mark.parametrize('reason', ['below_word_minimum', 'uncertain_background_below_word_minimum'])
def test_no_created_delivery_for_a_listed_conversation_under_the_word_minimum(reason):
    done = {**record_row(v3_notes_written=True), policy.END_RECORD: False, 'home_hidden': False}
    assert policy.created_eligible({**done, 'home_hidden_reason': 'conversation'}) is True
    assert policy.created_eligible({**done, 'home_hidden_reason': reason}) is False


def test_the_summary_reads_the_records_live_words(monkeypatch):
    monkeypatch.setenv(reliability_experiments.ENV, WITH_WORDS)
    row = record_row()
    monkeypatch.setattr(cuts_db, 'tail', Mock(return_value=words((3, 5), (5, 8))))
    text, used, since = live_tail.for_conversation('u', row, now=END + timedelta(seconds=5))
    assert text == 'one two three\none two three' and used == 6 and since == NOW + timedelta(seconds=3)


def test_the_landing_that_reaches_the_last_live_word_completes_the_transcript():
    row = record_row()
    until = row[policy.END_WORDS_UNTIL]
    assert until == NOW + timedelta(seconds=8), 'the record keeps the instant of its last live word'

    def built(last_end, **extra):
        segments = [{'id': 's', 'text': 'stored', 'start': 0.0, 'end': last_end}]
        return {**row, 'transcript_segments': segments, **extra}

    assert end_record.caught_up(row, built(2.0)) is False, 'stored speech ends 3 s short of it'
    assert end_record.caught_up(row, built(3.1)) is True, 'within the slack between two recognisers'
    assert end_record.caught_up(row, built(9.0)) is True
    assert end_record.caught_up(row, {**row, 'transcript_segments': []}) is False
    # Owed once: the service clears the field on that landing. Any other row never carries it.
    assert end_record.caught_up({**row, policy.END_WORDS_UNTIL: None}, built(9.0)) is False
    assert end_record.caught_up(conversation(start=NOW, seconds=6), built(9.0)) is False
    assert end_record.caught_up(None, built(9.0)) is False


def test_overlapping_reaches_of_historical_duplicate_ends_are_stable():
    first = conversation('first', start=NOW, seconds=2, manual_end=True, **{planner.CUT_FIELD: END})
    second = conversation(
        'second', start=NOW + timedelta(seconds=6), seconds=2, manual_end=True, **{planner.CUT_FIELD: END}
    )
    for ordered in [(first, second), (second, first)]:
        owner = planner.Ownership({row['id']: row for row in ordered})
        assert owner.owner_of(line(4, 0.5))['id'] == 'first'


def test_real_pause_between_expected_live_words_does_not_block_the_final_summary():
    ends = [end(at=NOW + timedelta(seconds=60), lines=words((1, 2), (50, 51)))]
    (prior,) = end_record.rows('u', ends, [], {})
    row = {
        **prior,
        'started_at': NOW,
        'transcript_segments': [
            {'text': 'early', 'start': 0, 'end': 2},
            {'text': 'late', 'start': 50, 'end': 51},
        ],
    }
    assert end_record.caught_up(prior, row)
