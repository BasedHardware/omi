"""Late audio of a split recording whose finished units have expired: the words of the conversations decide.

Through the upload route and the real Go admission, on the fixture of ``test_late_rollover.py``.
"""

from copy import deepcopy
import json
from unittest.mock import MagicMock

import numpy as np
import pytest

from config.record_audio import record_identity
from config.reliability_experiments import LATE_ROLLOVER_OLD_FILES_FLAG_KEY as OLD_SWITCH
from database import late_rollover_reads
from database.batch_pipeline_privacy import privacy_owner_key
from database.legal_holds import LEGAL_HOLD_SCHEMA_VERSION, LEGAL_HOLDS_COLLECTION
from tests.unit.test_late_rollover import (  # noqa: F401
    CID,
    DAY,
    INTAKE,
    LEFT_BEHIND,
    NS,
    OWNER,
    PHONE,
    RATE,
    ROWS,
    TARGET,
    UID,
    UNIT,
    V3,
    at,
    client,
    late,
    left_behind,
    live_piece,
    lose_the_answer,
    made_by_go,
    neighbour_goes,
    refused,
    rollover,
    stored,
    voice,
    world,
)
from utils.batch_pipeline import go_session, late_rollover

AGE = 50 * DAY
MARKERS = (*ROWS[:2], 'deleted_conversations')
QUIET = np.zeros(30 * RATE)


@pytest.fixture
def old(late, monkeypatch):  # noqa: F811
    """The same recording 50 days old. Its units are gone, and so far no conversation has a word."""
    late.switches.add(OLD_SWITCH)
    finished, place = {path: late.rows[path] for path in (UNIT, INTAKE)}, late.place

    def recorded(age, *, expired=True):
        late.rows.update(deepcopy(finished))
        place(age)
        for path in finished if expired else ():
            del late.rows[path]

    def loud(pcm):
        half = RATE // 2
        samples = np.abs(np.frombuffer(pcm, dtype='<i2').astype(int))
        windows = [samples[at : at + half] for at in range(0, len(samples), half)]
        return [{'start': i / 2, 'end': i / 2 + len(w) / RATE} for i, w in enumerate(windows) if w.max() > 500]

    monkeypatch.setattr(late_rollover, 'offline_pcm_speech_segments', loud)
    late.place = recorded
    late.place(AGE)
    return late


def say(case, *lines, key=CID, **changes):
    """Give a conversation its lines, in seconds from the start of the file: ``(start, end)`` full of words, or a text."""
    row = case.rows[(*ROWS, key)]
    shift = case.start - row['started_at'].timestamp()
    row['transcript_segments'] = [
        {
            'id': str(index),
            'text': text[0] if text else ' '.join(['word'] * max(1, round((end - start) * 3))),
            'start': shift + start,
            'end': shift + end,
            **changes,
        }
        for index, (start, end, *text) in enumerate(lines)
    ]


def beside(case, key='other', *, begin=0, end=40, **changes):
    """Another conversation at the time of the file, recorded by the same phone unless ``changes`` say otherwise."""
    row = dict(case.rows[TARGET], id=key, external_data=dict(recording_origin_id='another recording'))
    began = at(case.start + begin)
    row.update(created_at=began, started_at=began, finished_at=at(case.start + end), **changes)
    case.rows[(*ROWS, key)] = row
    return row


def deleted(case, key='gone', **marker):
    case.rows[(*MARKERS, key)] = dict(deleted_at=at(case.start + DAY), **marker)


def test_words_are_enough_once_the_units_are_gone(old):
    say(old, (-3, 12), (15, 40))
    before = deepcopy(old.rows)
    assert old.send((0, speech((0, 12), (15, 30)))) == 'old_covered'
    assert old.response.status_code == 200 and old.response.json()['outcome'] == 'success'
    assert old.seconds == {'covered': 30.0}
    assert not old.go.sent and old.rows == before
    stored(old)


def test_only_speech_without_words_is_sent_as_a_quiet_conversation_of_its_own(old):
    say(old, (0, 4))
    before = deepcopy(old.rows[TARGET])
    assert old.send() == 'old_sent'
    (upload,) = old.go.sent
    (chunk,) = upload.chunks
    assert chunk.at == old.start + 6  # a line may end two seconds early
    assert chunk.meta['conversation_id'] == '' and upload.capture['v3'] is True  # over three days: historical
    assert old.seconds == {'covered': 4.0, 'edge': 2.0, 'sent': 24.0}
    assert old.rows[TARGET] == before
    stored(old)


@pytest.mark.parametrize(
    'said, samples, outcome, seconds',
    [
        ([], QUIET, 'old_silent', {'silent': 30.0}),
        ([(0, 4)], QUIET, 'old_silent', {'covered': 6.0, 'silent': 24.0}),
        ([(0, 24)], voice(30, seed=3), 'old_leftover', {'covered': 24.0, 'edge': 2.0, 'leftover': 4.0}),
    ],
)
def test_a_file_without_missing_speech_is_stored_and_answered(old, said, samples, outcome, seconds):
    say(old, *said)
    assert old.send((0, samples)) == outcome
    assert old.seconds == seconds and not old.go.sent
    stored(old)


def speech(*spans, length=30):
    """A file of silence with speech in these seconds."""
    samples = np.zeros(length * RATE)
    for start, end in spans:
        samples[int(start * RATE) : int(end * RATE)] = voice(int(end - start) + 1, seed=3)[: int((end - start) * RATE)]
    return samples


def test_a_pause_of_ten_seconds_is_no_hole_and_a_longer_one_asks_the_speech_detector(old):
    say(old, (0, 10), (20, 30))
    assert old.send((0, speech((0, 10), (20, 30)))) == 'old_covered'
    old.claims.clear()
    say(old, (0, 3), (28, 30))
    old.rows[TARGET]['finished_at'] = at(old.start + 30)
    assert old.send((0, QUIET)) == 'old_silent'
    old.claims.clear()
    # Speech there belongs inside a finished recording, which Go would add it to.
    refused(old, 'inside_recording')


def test_speech_in_a_pause_is_never_called_there(old):
    say(old, (0, 10), (20, 30))
    assert old.send() == 'old_leftover'  # ten seconds of it, stored and not transcribed as the main rule allows
    assert old.seconds == {'covered': 20.0, 'edge': 4.0, 'leftover': 6.0}
    # The connection was gone for eight seconds between two lines, and these seconds are all the phone kept.
    old.claims.clear()
    refused(old, 'no_words', (11, voice(8, seed=3)))
    assert old.seconds == {'no_words': 8.0, 'refused': 8.0}
    old.claims.clear()
    say(old, (0, 10), (20, 30), (40, 50), (60, 70))
    refused(old, 'no_words', (0, voice(70, seed=3)))
    assert old.seconds == {'no_words': 30.0, 'refused': 70.0}
    assert not old.go.sent


def test_two_seconds_beside_a_line_do_not_keep_the_rest_on_the_phone(old):
    """The line starts right after the file. Its first word may lie in the file, so these two seconds are not sent."""
    say(old, (18, 30))
    assert old.send((0, voice(18, seed=3))) == 'old_sent'
    assert old.seconds == {'edge': 2.0, 'sent': 16.0}
    ((chunk,),) = [upload.chunks for upload in old.go.sent]
    assert (chunk.at - old.start, len(chunk.pcm) / 2 / RATE) == (0, 16)
    stored(old)


def isolated(number, *, length=1, every=20):
    """Lines far enough apart that the time between them is missing."""
    return [(every * n, every * n + length) for n in range(number)]


@pytest.mark.parametrize(
    'lines, length, seconds',
    [
        # More than two seconds from both lines, so it is not beside one: no more of it than what is there.
        ([(0, 1), (7, 8)], 30, {'covered': 2.0, 'edge': 6.0, 'leftover': 2.0, 'sent': 20.0}),
        ([(0, 1), (7.5, 8.5)], 30, None),
        # Ten seconds in all.
        (isolated(3), 60, {'covered': 3.0, 'edge': 10.0, 'sent': 47.0}),
        (isolated(4), 62, None),
        # No more than what is there and what is sent.
        ([(2, 2.5)], 8.5, {'covered': 0.5, 'edge': 4.0, 'sent': 4.0}),
        ([(2, 2.5)], 7.5, None),
    ],
)
def test_speech_beside_a_line_is_accepted_without_words_only_within_its_limits(old, lines, length, seconds):
    say(old, *lines)
    if seconds:
        assert old.send((0, voice(length, seed=3))) == 'old_sent'
        assert old.seconds == seconds
    else:
        refused(old, 'no_words', (0, voice(length, seed=3)))


def test_beside_a_line_a_file_that_nothing_is_sent_from_needs_as_much_with_words(old):
    say(old, (0, 1))
    refused(old, 'no_words', (0, voice(3, seed=3)))
    old.claims.clear()
    # Not even when speech of another file is sent.
    refused(old, 'no_words', (0, voice(3, seed=3)), (40, voice(20, seed=4)))
    assert old.seconds == {'no_words': 2.0, 'refused': 23.0}
    old.claims.clear()
    say(old, (0, 2))
    assert old.send((0, voice(4, seed=3)), (40, voice(20, seed=4))) == 'old_sent'
    assert old.seconds == {'covered': 2.0, 'edge': 2.0, 'sent': 20.0}


@pytest.mark.parametrize('number', [1, 6])
def test_short_files_without_a_word_on_the_server_stay_on_the_phone(old, number):
    """Each is too short to be sent, so nobody would ever make words of it."""
    files = [(40 * n, voice(1.5, seed=3 + n)) for n in range(number)]
    refused(old, 'unit_holes', *files)
    old.claims.clear()
    say(old, *[(40 * n - 1, 40 * n + 3) for n in range(number)])
    old.rows[TARGET]['finished_at'] = at(old.start + 40 * number)
    assert old.send(*files) == 'old_covered'


def test_a_short_file_beside_one_with_speech_to_send_stays_on_the_phone(old):
    """Sending the long one makes no words of the short one."""
    refused(old, 'unit_holes', (0, voice(20, seed=3)), (40, voice(1.5, seed=4)))
    assert not old.go.sent


def test_a_file_that_is_there_vouches_for_no_other_file(old):
    """Else speech of a second file would be answered as done though the server has none of it."""
    there = 0, voice(30, seed=3)
    say(old, (0, 30))
    assert old.send(there, (40, voice(4, seed=4))) == 'old_sent'
    assert old.seconds == {'covered': 30.0, 'sent': 4.0}
    old.claims.clear()
    refused(old, 'unit_holes', there, (40, voice(1.5, seed=4)))  # too short to be sent
    old.claims.clear()
    refused(old, 'no_words', there, (30, voice(3.5, seed=4)))  # in one piece with it: two seconds beside the line
    old.claims.clear()
    say(old, (0, 30), (40, 50))
    refused(old, 'no_words', there, (33, voice(4, seed=4)))  # in a pause


@pytest.mark.parametrize(
    'words, line, every, length',
    [(3, 1, 4, 40), (21, 12, 12, 60)],
    ids=['pauses of three seconds', 'lines with words for seven of their twelve seconds'],
)
def test_short_stretches_without_words_add_up(old, words, line, every, length):
    said, starts = words / 3, range(0, length, every)
    say(old, *[(start, start + line, ' '.join(['word'] * words)) for start in starts])
    # The detector may hear a second more than the words take, so that much in each is no hole.
    heard = speech(*[(start, start + said + 1) for start in starts], length=length)
    assert old.send((0, heard)) == 'old_covered'
    assert old.seconds['unfilled'] == len(starts)
    old.claims.clear()
    refused(old, 'no_words', (0, voice(length, seed=3)))
    assert old.seconds['no_words'] > 20


@pytest.mark.parametrize(
    'words, line, every, outcome',
    [
        (75, 30, 30, 'old_covered'),  # two and a half words a second
        (5, 1.5, 2, 'old_covered'),  # the same in short lines with short pauses
        (1, 1.5, 2, 'long_line'),  # one word in each
        (3, 1.5, 2.4, 'long_line'),  # no line lacks a word, but the pauses do
    ],
)
def test_no_more_than_a_third_of_the_speech_may_be_more_than_the_words_there_take(old, words, line, every, outcome):
    """No line and no pause here is long enough to be looked at alone."""
    old.rows[TARGET]['finished_at'] = at(old.start + 60)
    say(old, *[(every * n, every * n + line, ' '.join(['word'] * words)) for n in range(round(60 / every))])
    spoken = 0, voice(60, seed=3)
    unfilled = pytest.approx(60 - 60 / every * min(line, words / 3), abs=1)
    if outcome == 'long_line':
        refused(old, outcome, spoken)
        assert old.seconds['long_line'] == unfilled
    else:
        assert old.send(spoken) == outcome
        assert old.seconds == {'covered': 60.0, 'unfilled': unfilled}


def test_the_words_of_a_line_count_only_for_its_part_in_the_file(old):
    """Nine files under two seconds. In each a long line ends that has two seconds of words, most of them before it."""
    old.rows[TARGET]['finished_at'] = at(old.start + 90)
    say(old, *[(10 * n - 7, 10 * n + 1.9, 'one two three four five six') for n in range(9)])
    refused(old, 'long_line', *[(10 * n, voice(1.9, seed=n)) for n in range(9)])


def deletions_read(case):
    """How many deletions each comparison asked for at most. Only the one by words asks for more than a page."""
    return {query.count for query in case.queried if query.name == 'deleted_conversations'}


def test_with_the_old_file_switch_off_nothing_changes(old):
    say(old, (0, 30))
    old.switches.remove(OLD_SWITCH)
    old.queried.clear()
    refused(old, 'no_units')
    assert not old.originals() and deletions_read(old) == {late_rollover_reads.DELETION_PAGE}


def test_the_switch_changes_nothing_for_audio_whose_units_still_exist(old):
    old.place(44 * DAY, expired=False)
    old.queried.clear()
    assert old.send() == 'sent' and old.go.sent[0].chunks[0].at == old.start + 4
    assert deletions_read(old) == {late_rollover_reads.DELETION_PAGE}


def test_stored_live_sound_without_words_goes_to_the_speech_detector(old):
    """The main rule refuses this (``live_sound``), because a unit may still be on its way. Here none is left."""
    say(old, (0, 4))
    live_piece(old, 0, 30)
    assert old.send((0, QUIET)) == 'old_silent'
    old.claims.clear()
    assert old.send() == 'old_sent'
    assert old.seconds == {'covered': 4.0, 'edge': 2.0, 'sent': 24.0}


def test_speech_that_a_long_line_may_hide_keeps_the_refusal(old):
    say(old, (0, 30, 'only three words'))
    refused(old, 'long_line')
    assert old.seconds == {'long_line': 29.0, 'refused': 30.0}  # three words take one second
    old.claims.clear()
    say(old, (0, 30, 'only three words'), (0, 8))  # what another line says is there
    refused(old, 'long_line')
    assert old.seconds == {'long_line': 20.0, 'refused': 30.0}
    old.claims.clear()
    say(old, (0, 45), (45, 60, 'only three words'))  # in a longer file it is far less than a third
    old.rows[TARGET]['finished_at'] = at(old.start + 60)
    refused(old, 'long_line', (0, voice(60, seed=3)))
    assert old.seconds == {'long_line': 13.0, 'refused': 60.0}


def test_a_long_line_hides_nothing_when_its_words_fill_the_speech(old):
    say(old, (0, 30, 'only three words'), (0, 8))
    assert old.send((0, speech((0, 9)))) == 'old_covered'
    old.claims.clear()
    say(old, (0, 30, ' '.join(['word'] * 50)))  # slow, but no more speech here than its words fill
    assert old.send((0, speech((0, 9), (12, 21), (24, 30)))) == 'old_covered'
    old.claims.clear()
    say(old, (0, 28, '一' * 60))  # words of a script without spaces
    assert old.send((0, speech((0, 28)))) == 'old_covered'


def test_a_hole_as_long_as_the_file_may_be_inside_an_ordinary_line(old):
    """Lines are joined over pauses of any length: 12 seconds of words here, and 8 without."""
    say(old, (0, 20, ' '.join(['word'] * 36)))
    refused(old, 'no_words', (6, voice(8, seed=3)))
    old.claims.clear()
    assert old.send((0, voice(20, seed=3))) == 'old_leftover'  # the same eight seconds, but not most of the file
    assert old.seconds == {'covered': 12.0, 'leftover': 8.0}


@pytest.mark.parametrize(
    'change', [{'audio_alignment': 'unplaced'}, {'start': None}, {'end': float('nan')}, {'start': 9e9}]
)
def test_words_without_a_place_in_time_leave_everything_open(old, change):
    say(old, (0, 30), **change)
    refused(old, 'unplaced')


@pytest.mark.parametrize(
    'change, outcome',
    [
        ({'has_transcript_corrections': True}, 'edited'),
        ({'transcript_correction_overlay': {'0': 'x'}}, 'edited'),
        ({'user_corrections': [{'text': 'x'}]}, 'edited'),
        ({'deleted_spans': [{'start': 0, 'end': 1}]}, 'deleted'),
        ({'is_locked': True}, 'restricted'),
        ({'record_audio_removal_pending': True}, 'restricted'),
        ({'v3_audio_erased': True}, 'restricted'),
        # The person merged or discarded it.
        ({'external_data': {'recording_origin_id': 'first', 'merge_metadata': {'x': 1}}}, 'restricted'),
        ({'discarded': True}, 'restricted'),
        ({'discarded': True, 'sync_relevance_user_kept': False, 'relevance_decision': 'ours'}, 'restricted'),
        ({'external_data': {'recording_origin_id': 'another recording'}}, 'not_this_recording'),
    ],
)
def test_what_the_person_did_to_the_named_conversation_is_respected(old, change, outcome):
    say(old, (0, 30))
    if 'relevance_decision' in change:
        change = {**change, 'relevance_decision': {'verdict': 'discard', 'decided_by': 'model'}}
    old.rows[TARGET].update(change)
    refused(old, outcome)
    assert not old.originals()


@pytest.mark.parametrize(
    'change',
    [
        {'discarded': True, 'relevance_decision': {'verdict': 'discard', 'decided_by': 'model'}},
        {'sync_merged_from': ['x']},
        {'smart_merge': {'role': 'survivor'}},
        {'user_corrections': []},
        {'user_title': 'a name'},
        {'record_audio_closed': False},
    ],
)
def test_what_the_system_did_is_no_obstacle(old, change):
    old.rows[TARGET].update(change)
    before = deepcopy(old.rows[TARGET])
    say(old, (0, 30))
    assert old.send() == 'old_covered'
    old.claims.clear()
    say(old)
    if change.get('record_audio_closed') is False:
        refused(old, 'inside_recording')  # speech still joins a recording that was never closed
    else:
        assert old.send() == 'old_sent'
        assert old.go.sent[0].chunks[0].meta['conversation_id'] == ''
    assert old.rows[TARGET] == {**before, 'transcript_segments': []}


def test_an_open_recording_that_may_still_grow_is_not_compared(old):
    say(old, (0, 30))
    old.rows[TARGET].update(record_audio_closed=False, finished_at=at(old.start + 14 * 3600))
    refused(old, 'unfinished')
    # The query never returns a row without an end. The named one is read by its id.
    del old.rows[TARGET]['finished_at']
    old.claims.clear()
    refused(old, 'not_this_recording')


def merged(case, survivor='survivor', **changes):
    """A conversation of that time that our system merged into another one."""
    row = beside(case, survivor, begin=-600, end=40, sync_merged_from=['donor'], **changes)
    beside(case, 'donor', deleted=True, discarded=True, sync_merged_into=survivor)
    return row


def test_a_conversation_we_merged_away_is_compared_through_its_survivor(old):
    merged(old)
    say(old, (0, 30), key='survivor')
    assert old.send() == 'old_covered'
    old.claims.clear()
    say(old, key='survivor')
    old.rows[(*ROWS, 'survivor')]['finished_at'] = at(old.start + 20)
    assert old.send() == 'old_sent'


@pytest.mark.parametrize(
    'change, outcome',
    [
        (lambda case: deleted(case, 'survivor', started_at=at(1)), 'deleted'),
        (lambda case: case.rows[(*ROWS, 'survivor')].update(deleted=True), 'deleted'),
        (lambda case: case.rows.pop((*ROWS, 'survivor')), 'deleted'),
        (lambda case: case.rows[(*ROWS, 'donor')].pop('sync_merged_into'), 'deleted'),
        (lambda case: case.rows[(*ROWS, 'survivor')].update(deleted_spans=[{'start': 0}]), 'deleted'),
        (lambda case: case.rows[(*ROWS, 'survivor')].update(has_transcript_corrections=True), 'edited'),
        (lambda case: case.rows[(*ROWS, 'survivor')].update(external_data={'merge_metadata': {'x': 1}}), 'restricted'),
        (lambda case: case.rows[(*ROWS, 'survivor')].update(v3_derived=True), 'restricted'),
    ],
)
def test_a_survivor_the_person_deleted_or_changed_keeps_the_refusal(old, change, outcome):
    merged(old)
    say(old, (0, 30), key='survivor')
    change(old)
    refused(old, outcome)


def test_a_card_and_a_card_retired_into_it_only_show_recordings(old):
    say(old, (0, 30))
    beside(old, 'card', v3_derived=True, record_lane_owner=None)
    beside(old, 'retired', deleted=True, sync_merged_into='card', v3_rederive_live_run='run', record_lane_owner=None)
    assert old.send() == 'old_covered'
    old.claims.clear()
    old.rows[(*ROWS, 'retired')].pop('sync_merged_into')
    old.rows[(*ROWS, 'retired')]['v3_derived'] = True  # the person deleted this card
    refused(old, 'deleted')


PUT_AWAY = [{'discarded': True, 'sync_relevance_user_kept': False}, {'external_data': {'merge_metadata': {'x': 1}}}]


@pytest.mark.parametrize('change', PUT_AWAY)
def test_a_card_the_person_put_away_keeps_its_speech_away(old, change):
    """That is written on the card alone, not on the recordings it shows."""
    card = beside(old, 'card', v3_derived=True, record_lane_owner=None, **change)
    refused(old, 'restricted')
    assert not old.originals()
    old.claims.clear()
    card.update(started_at=at(old.start + 60), finished_at=at(old.start + 90))  # it does not show this time
    assert old.send() == 'old_sent'


@pytest.mark.parametrize(
    'change',
    [
        {'discarded': True, 'relevance_decision': {'verdict': 'discard', 'decided_by': 'model'}},
        {'has_transcript_corrections': True, 'user_corrections': [{'text': 'x'}]},
    ],
)
def test_a_card_we_discarded_or_the_person_corrected_is_no_obstacle(old, change):
    beside(old, 'card', v3_derived=True, record_lane_owner=None, **change)
    assert old.send() == 'old_sent'


@pytest.mark.parametrize('hours, outcome', [(-13, None), (-11, 'old_sent'), (11, 'old_sent'), (13, None)])
def test_files_from_another_time_than_their_conversation_are_refused(old, hours, outcome):
    """The phone's clock was wrong then. What the person deleted has the right time, so nobody would find it."""
    begin = old.start + hours * 3600
    old.rows[TARGET].update(started_at=at(begin), finished_at=at(begin + 60))
    if outcome:
        assert old.send() == outcome
    else:
        refused(old, 'not_this_recording')
        assert not old.originals()


@pytest.mark.parametrize(
    'markers, outcome',
    [
        ([dict(started_at=5)], 'deleted'),
        ([dict(created_at=5)], 'deleted'),
        ([dict(started_at=20 * DAY, has_merged_sources=True)], 'deleted'),
        ([dict(started_at=20 * DAY)] * 200, None),
        ([dict(started_at=20 * DAY)] * 200 + [dict(started_at=-3600)], 'deleted'),
        ([dict(started_at=20 * DAY)] * late_rollover.OLD_DELETIONS, 'many_deletions'),
    ],
)
def test_deletions_after_the_audio_are_read_up_to_a_limit(old, markers, outcome):
    say(old, (0, 30))
    for index, marker in enumerate(markers):
        times = {key: at(old.start + value) if key.endswith('_at') else value for key, value in marker.items()}
        deleted(old, f'gone{index}', **times)
    if outcome:
        refused(old, outcome)
    else:
        assert old.send() == 'old_covered'


def test_a_marker_without_a_time_is_judged_by_what_is_left_of_the_conversation(old):
    say(old, (0, 30))
    deleted(old)
    refused(old, 'deleted')
    beside(old, 'gone', begin=20 * DAY, end=21 * DAY, deleted=True)
    old.claims.clear()
    assert old.send() == 'old_covered'
    old.rows[(*ROWS, 'gone')].update(started_at=at(old.start - 7200), finished_at=at(old.start - 3600))
    old.claims.clear()
    refused(old, 'deleted')
    old.rows[(*ROWS, 'gone')].update(started_at=at(old.start + 20 * DAY), finished_at=at(old.start + 21 * DAY))
    for index in range(late_rollover.MAX_CONVERSATIONS):
        deleted(old, f'more{index}')
    old.claims.clear()
    refused(old, 'many_deletions')


def test_audio_from_before_deletions_kept_their_time_is_refused(old, monkeypatch):
    say(old, (0, 30))
    monkeypatch.setattr(late_rollover, 'CREATED_AT_TOMBSTONES_DEPLOYED', at(old.start + 1))
    refused(old, 'before_markers')


def test_another_conversation_of_the_same_iphone_covers_by_its_words(old):
    beside(old)
    say(old, (0, 30), key='other')
    assert old.send() == 'old_covered'


@pytest.mark.parametrize(
    'changes',
    [
        {'client_device_id': 'ios_87654321'},
        {'client_device_id': None, 'source': 'desktop', 'recording': False, 'record_lane_owner': None},
    ],
)
def test_another_device_blocks_only_where_it_has_words(old, changes):
    beside(old, **changes)
    say(old, (31, 40), key='other')
    assert old.send() == 'old_sent'
    old.go.receipts.clear(), old.go.pieces.clear(), old.claims.clear()
    say(old, (10, 14), key='other')
    refused(old, 'other_conversation')


def test_an_android_id_proves_nothing_about_another_conversation(old):
    old.rows[TARGET]['client_device_id'] = 'android_12345678'
    beside(old)
    say(old, (0, 30), key='other')
    refused(old, 'other_conversation', platform='android')
    old.claims.clear()
    say(old, (0, 30))  # its own recording still does
    assert old.send(platform='android') == 'old_covered'


def unit(case, key='late', **changes):
    row = dict(
        segment_id=key,
        owner_key=privacy_owner_key(UID),
        merge_pending=False,
        state='committed',
        capture_at=float(case.start),
        duration_seconds=30.0,
        projection_binding=dict(source='omi', client_device_id=PHONE),
    )
    case.rows[(NS + '_jobs', key)] = {**row, **changes}


def test_a_unit_that_still_exists_only_proves_that_silence_was_heard(old):
    """Its time includes the silence that the decoder puts between two files up to 30 seconds apart."""
    unit(old)
    assert old.send((0, QUIET)) == 'old_covered'
    old.claims.clear()
    refused(old, 'no_words')
    old.claims.clear()
    say(old, (0, 10), (12, 28))
    assert old.send((0, speech((0, 10), (12, 28)))) == 'old_covered'


@pytest.mark.parametrize('state', ['held', 'failed_held', 'recovered'])
def test_text_the_server_holds_back_is_not_there(old, state):
    unit(old, recovery_state=state)
    refused(old, 'unfinished')
    del old.rows[(NS + '_jobs', 'late')]
    old.claims.clear()
    old.rows[(NS + '_jobs', record_identity(UID, CID)[1])] = dict(state='committed', recovery_state=state)
    refused(old, 'unfinished')
    old.claims.clear()
    say(old, (0, 30))
    refused(old, 'unfinished')
    old.claims.clear()
    del old.rows[(NS + '_jobs', record_identity(UID, CID)[1])]['recovery_state']
    assert old.send() == 'old_covered'


@pytest.mark.parametrize('state', ['allowance_held', 'ready', 'dead', 'cancelled'])
def test_audio_the_server_still_holds_unheard_is_not_sent_again(old, state):
    unit(old, state=state)
    refused(old, 'unfinished')


def test_a_recording_that_still_waits_for_its_units_is_not_compared(old):
    say(old, (0, 30))
    old.rows[(NS + '_jobs', record_identity(UID, CID)[1])] = dict(state='record_pending')
    refused(old, 'unfinished')


def test_a_unit_of_another_phone_blocks_what_it_may_double(old):
    unit(old, projection_binding=dict(source='omi', client_device_id='ios_87654321'))
    refused(old, 'other_conversation')


def test_repeats_are_neither_sent_nor_stored_as_new_speech(old):
    parts = [(0, voice(12, seed=3)), (12, voice(12, seed=4))]
    assert old.send(*parts) == 'old_sent'
    assert old.send(*parts) == 'repeated'
    old.claims.clear()
    refused(old, 'go_unfinished', parts[1])
    old.claims.clear()
    old.go.hear()
    refused(old, 'no_words', parts[1])  # Go has listened, but no words came of it
    old.claims.clear()
    (piece,) = old.go.pieces
    say(old, (0, 24), key=piece['conversation'])
    assert old.send(parts[1]) == 'old_covered'
    assert len(old.go.sent) == 1


def test_a_hole_between_two_files_is_neither_sent_nor_later_called_there(old):
    """The decoder fills it with silence, up to 30 seconds of it."""
    before_the_file(old)
    assert old.send((0, voice(12, seed=3)), (30, voice(12, seed=4))) == 'old_sent'
    lengths = [(chunk.at - old.start, len(chunk.pcm) / 2 / RATE) for chunk in old.go.sent[0].chunks]
    assert lengths == [(0, 12), (30, 12)]
    assert old.seconds == {'sent': 24.0}
    old.go.hear(), old.claims.clear()
    assert old.send((12, voice(18, seed=5))) == 'old_sent'
    assert old.seconds == {'sent': 18.0}


def before_the_file(case):
    """The recording itself ended five minutes before the file."""
    case.rows[TARGET].update(started_at=at(case.start - 310), finished_at=at(case.start - 300))


@pytest.mark.parametrize('recording, outcome', [(None, 'not_v3'), (True, 'old_sent')])
def test_old_speech_joins_only_a_conversation_that_stays_quiet(old, recording, outcome):
    before_the_file(old)
    beside(old, 'bss_near', begin=60, end=90, sync_batch_session_id='bss_near', record_lane_owner=None)
    old.rows[(*ROWS, 'bss_near')]['recording'] = recording
    if outcome == 'not_v3':
        return refused(old, outcome)
    assert old.send() == outcome
    assert linked(old) >= {CID, 'bss_near', go_session.successor_id('bss_near')}


def test_old_speech_never_joins_a_session_that_belongs_to_a_live_recording(old):
    before_the_file(old)
    piece = dict(key='a' * 64, start=old.start - 90, end=old.start - 60, state='text', device=PHONE, conversation=CID)
    old.go.pieces.append(piece)
    beside(old, begin=-95, end=-55)
    refused(old, 'go_recording')


def deleted_session(case, first):
    """A Go session the person has deleted. It began 200 s after the file, but a row of pieces leads from there to it."""
    for key, begin in ('a', first), ('b', 200):
        span = dict(start=case.start + begin, end=case.start + begin + 90)
        case.go.pieces.append(dict(key=key * 64, state='text', device=PHONE, conversation='', **span))
    key = 'bss_' + 'b' * 64
    deleted(case, key, started_at=at(case.start + 200))
    return key


def test_a_conversation_that_is_deleted_already_gets_no_link(old):
    """Else a repeat would take the original for a deleted one, and erase what an accepted upload stored."""
    before_the_file(old)
    gone = deleted_session(old, 100)
    lose_the_answer(old, lambda case: None)
    assert 'bss_' + 'a' * 64 in linked(old) and gone not in linked(old)
    assert old.send() == 'repeated' and old.response.status_code == 202
    stored(old)


def test_nor_does_it_without_anything_to_send(old):
    say(old, (0, 30))
    gone = deleted_session(old, 29)
    assert old.send() == 'old_covered'
    assert 'bss_' + 'a' * 64 in linked(old) and gone not in linked(old)


def linked(case):
    """The conversations whose deletion erases the last upload."""
    return {
        cid
        for name, _ in case.files
        for path, row in case.originals().items()
        if f'/{name}/' in path
        for cid in json.loads(row['metadata']['conversation_ids'])
    }


def test_a_file_without_speech_is_linked_to_what_its_conversation_was_merged_into(old):
    merged(old, client_device_id='ios_87654321')
    assert old.send((0, QUIET)) == 'old_silent'
    assert linked(old) == {CID, 'survivor'}


def test_deleting_any_conversation_that_has_the_words_erases_the_originals(old):
    merged(old)
    say(old, (0, 12), key='survivor')
    beside(old, begin=10, end=20)
    say(old, (12, 20), key='other')
    say(old, (20, 30))
    beside(old, 'elsewhere', begin=200, end=300)
    assert old.send() == 'old_covered'
    assert linked(old) == {CID, 'survivor', 'other'}


def test_a_conversation_that_only_stands_near_is_linked_only_when_speech_may_join_it(old):
    near = made_by_go(old, 60, 90)
    say(old, (0, 30))
    assert old.send() == 'old_covered'
    assert linked(old) == {CID}
    old.claims.clear(), old.bucket.rows.clear()
    say(old, (0, 4))
    assert old.send() == 'old_sent'
    assert linked(old) > {CID, near, go_session.successor_id(near)}


def test_a_repeat_whose_originals_are_gone_stores_them_again(old):
    say(old, (0, 4))
    assert old.send() == 'old_sent'
    links = linked(old)
    old.claims.clear(), old.bucket.rows.clear()
    assert old.send() == 'repeated'
    assert old.response.status_code == 202 and len(old.go.sent) == 1 and not old.seconds
    stored(old)
    assert linked(old) >= links


@pytest.mark.parametrize(
    'doubt, edge, outcome',
    [(2.0, 0.0, 'sent'), (2.5, 0.0, 'unit_holes'), (0.5, 1.5, 'sent'), (0.5, 2.0, 'unit_holes')],
)
def test_speech_in_short_holes_and_in_pauses_adds_up(old, doubt, edge, outcome):
    covered = [(0.0, 10.0), (11.9, 20.0), (21.9, 30.0), (31.9, 40.0), (41.9, 50.0), (55.0, 60.0)]
    found = late_rollover.Found(1, tuple(covered), (), (), ())
    audio, files = [(0.0, voice(60, seed=3).astype('<i2').tobytes())], [(0.0, 60.0)]
    unsaid = late_rollover.Doubt(doubt, (doubt,), (edge,), 3.0)
    if outcome == 'sent':
        cuts, kinds, found_outcome = late_rollover._missing_speech(audio, files, found, unsaid)
        assert [at for at, _ in cuts] == [50.0] and found_outcome == outcome
        expected = dict(covered=45.4, sent=5.0, silent=0.0, leftover=7.6 + doubt, edge=edge, unfilled=3.0)
        assert kinds == pytest.approx(expected)
    else:
        with pytest.raises(late_rollover.Refused, match=outcome):
            late_rollover._missing_speech(audio, files, found, unsaid)


@pytest.mark.parametrize(
    'change, outcome',
    [
        (lambda case: say(case, (0, 30)), 'changed'),
        (lambda case: case.switches.remove(OLD_SWITCH), 'changed'),
        (lambda case: deleted(case, started_at=at(case.start)), 'deleted'),
        (lambda case: case.rows[TARGET].update(has_transcript_corrections=True), 'edited'),
        (lambda case: unit(case, state='ready'), 'unfinished'),
        (lambda case: case.rows[OWNER].update(batch_engine_epoch=4), 'changed'),
    ],
)
def test_everything_is_checked_again_right_before_sending(old, change, outcome):
    old.once_stored(lambda: change(old))
    refused(old, outcome)


@pytest.mark.parametrize(
    'change, copies',
    [
        (lambda case: deleted(case, started_at=at(case.start)), 0),  # the copies made meanwhile are erased again
        (lambda case: case.rows[('users', UID)].update(private_cloud_sync_enabled=False), 1),
    ],
)
def test_an_upload_without_missing_speech_is_checked_again_too(old, change, copies):
    say(old, (0, 30))
    old.once_stored(lambda: change(old))
    refused(old, 'deleted')
    assert len(old.originals()) == copies


def many_other_deletions(case):
    """More than the main rule reads. One is without a time, but its conversation is left and shows it."""
    for number in range(late_rollover_reads.DELETION_PAGE + 10):
        deleted(case, f'gone-{number}', started_at=at(case.start + 20 * DAY))
    beside(case, 'timeless', begin=20 * DAY, end=20 * DAY + 60)
    deleted(case, 'timeless')


def test_other_deletions_neither_stop_a_repeat_nor_erase_what_it_stored(old):
    many_other_deletions(old)
    lose_the_answer(old, lambda case: None)
    assert old.send() == 'repeated' and old.response.status_code == 202
    stored(old)


@pytest.mark.parametrize('others', [0, 17])
def test_after_a_refusal_the_new_copy_goes_only_if_a_deletion_may_have_held_the_sound(old, others):
    many_other_deletions(old)

    def change():
        old.switches.remove(OLD_SWITCH)
        for number in range(others):  # without a time and without a conversation, so nobody can say
            deleted(old, f'unknown-{number}')

    old.once_stored(change)
    refused(old, 'many_deletions' if others else 'changed')
    assert len(old.originals()) == (0 if others else 1)


def test_a_legal_hold_keeps_the_copy_of_a_refused_upload(old):
    held = dict(schema_version=LEGAL_HOLD_SCHEMA_VERSION, issuer='admin', active=True)
    old.rows[(LEGAL_HOLDS_COLLECTION, UID)] = held
    old.once_stored(lambda: deleted(old, started_at=at(old.start)))
    refused(old, 'deleted')
    stored(old)


@pytest.mark.parametrize('how', LEFT_BEHIND)
@pytest.mark.parametrize('said', [(0, 30), (0, 4)], ids=['nothing to send', 'speech to send'])
def test_what_a_try_left_of_a_deleted_conversation_goes_with_the_next_one(old, how, said):
    neighbour = made_by_go(old, 10, 60)
    say(old, said)
    assert left_behind(old, how, lambda: neighbour_goes(old, neighbour)) == 1
    refused(old, 'deleted')
    assert not old.originals()


def test_what_was_left_goes_even_among_too_many_deletions(old):
    neighbour = made_by_go(old, 10, 60)
    say(old, (0, 30))
    assert left_behind(old, LEFT_BEHIND[0], lambda: neighbour_goes(old, neighbour)) == 1
    for number in range(late_rollover.OLD_DELETIONS):
        deleted(old, f'gone-{number}', started_at=at(old.start + 20 * DAY))
    refused(old, 'many_deletions')
    assert not old.originals()


def test_without_v3_cards_old_speech_would_not_be_quiet(old, monkeypatch):
    monkeypatch.delenv(V3)
    refused(old, 'not_v3')


def test_without_minutes_old_speech_waits_locked(old):
    old.minutes = False
    assert old.send() == 'old_sent'
    assert old.go.sent[0].grant[0] == 0 and old.go.sent[0].chunks[0].meta['is_locked'] is True


def test_the_age_limit_stays_where_the_environment_puts_it(old, monkeypatch):
    monkeypatch.setattr(late_rollover, 'CREATED_AT_TOMBSTONES_DEPLOYED', at(0))
    old.place(75 * DAY)
    say(old, (0, 30))
    old.post()
    assert not old.outcome() and not old.originals()
    monkeypatch.setenv('SYNC_BACKFILL_MAX_AGE_SECONDS', str(90 * DAY))
    assert old.send() == 'old_covered'
    old.place(90 * DAY - 600)
    say(old, (0, 30))
    assert old.send() == 'old_covered'


def test_both_reads_are_bounded():
    query = MagicMock()
    for name in ('collection', 'document', 'where', 'order_by', 'select', 'limit'):
        getattr(query, name).return_value = query
    page = [MagicMock(id='x', to_dict=lambda: {})]
    query.stream.return_value = page * 99
    assert late_rollover_reads.deletions_since(query, UID, at(0), 99) is None
    assert len(late_rollover_reads.deletions_since(query, UID, at(0), 100)) == 99
    query.stream.return_value = page * late_rollover_reads.UNIT_PAGE
    assert late_rollover_reads.units_between(query, NS, 'owner', 0.0, 1.0) is None
    query.stream.return_value = page * 3
    assert len(late_rollover_reads.units_between(query, NS, 'owner', 0.0, 1.0)) == 3
