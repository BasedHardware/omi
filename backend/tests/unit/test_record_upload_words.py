"""The server transcript lands on a recording that already holds a phone upload's words (``utils/batch_pipeline/upload_words``)."""

from copy import deepcopy
from datetime import datetime, timedelta, timezone
from functools import partial
from unittest.mock import Mock

import pytest

from config.batch_conversation_speakers import BATCH_CONVERSATION_SCOPE
from models.conversation import Conversation
from models.structured import Structured
from utils.agent_capabilities.transcripts import preserves_correction_anchors
from utils.batch_pipeline import projection, upload_words
from utils.batch_pipeline.contracts import Priority, ProjectionBinding, WorkItem
from utils.batch_pipeline.live_projection import replace_record
from utils.batch_pipeline.upload_words import sound_gaps
from utils.conversations.speaker_grouping_storage import protect_segments, reveal_segments
from utils.conversations.speaker_resolution import apply_speaker_resolution
from utils.conversations.v3 import outline, planner
from utils.sync.assignment_errors import SyncAssignmentSuperseded

T0 = datetime(2026, 3, 14, 9, 0, tzinfo=timezone.utc)
START = T0.timestamp()
NOW = T0 + timedelta(hours=2)
PHONE, SERVER, SOCKET = 'final:batch:phone-chunk', 'final:batch:server-unit', 'socket:0'
WORDS = (
    'we should move the planning meeting to Thursday because the venue is booked on Wednesday and Sam asked if the '
    'caterer can still come before lunch so I will call them tonight and send everyone our new address once it gets '
    'confirmed by their office manager'
).split()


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


def unit(*sound, start=0.0):
    """A batch unit whose stored sound covers these seconds of the recording."""
    references = [
        {'start_frame': round((begin - start) * 16000), 'frames': round((end - begin) * 16000)} for begin, end in sound
    ]
    return START + start, sound[-1][1] - start, references


def land(row, segments, *sound, **span):
    (gaps,) = sound_gaps([unit(*(sound or [(0, 300)]))])
    incoming = {'id': 'rec', 'started_at': T0, 'transcript_segments': deepcopy(segments)}
    end = START + (sound[-1][1] if sound else 300)
    span = {'start': START, 'end': end, 'whole_native_record': True, 'sound_gaps': gaps, **span}
    return replace_record(row, incoming, span)[0]


def said(scope, *cuts, first=0, late=0.0, words=WORDS, **extra):
    """Lines of the shared speech from word ``first``, broken at ``cuts``; a word lasts 0.4 s."""
    return [
        line(scope, late + low * 0.4, late + high * 0.4, ' '.join(words[low:high]), **extra)
        for low, high in zip((first, *cuts), cuts)
    ]


MARKS, OLD_SCOPES = 'audio_source', 'provider_speaker'


def named(*segments, lost=(), scope=BATCH_CONVERSATION_SCOPE + 'rec'):
    """The lines as stored after the speaker pass gave them all one scope and marked the uploaded ones. A recording of
    more than 256 lines has ``lost`` the old scopes, one from before the marks these too: then nobody can tell."""
    call = Conversation(
        id='rec', created_at=T0, started_at=T0, finished_at=T0, structured=Structured(), transcript_segments=segments
    )
    voices = {segment.id: 0 for segment in call.transcript_segments}
    apply_speaker_resolution(call, voices, {}, {}, owner_voiceprint_available=False, scope=scope)
    stored = [segment.model_dump() for segment in call.transcript_segments]
    stored = [{**segment, **dict.fromkeys(lost)} for segment in stored]
    protect_segments(stored, 'uid')
    reveal_segments(stored, 'uid')
    return stored


def text(row):
    return [segment['text'] for segment in row['transcript_segments']]


def card(row, existing=None):
    groups = outline.stretches([row], NOW)
    window = {
        'lines': [entry for group in groups for entry in group['lines']],
        'title': 'Planning',
        'line': 'Planning',
        'kind': 'conversation',
        'finished': True,
    }
    return planner.build('u', window, {row['id']: row}, existing)


def test_the_line_said_in_a_gap_of_the_server_sound_stays_and_the_rest_is_replaced():
    row = recording(
        line(PHONE, 0, 9, 'words before'), line(PHONE, 11, 19, 'only copy'), line(PHONE, 21, 30, 'words after')
    )
    server = [line(SERVER, 0, 9, 'Words before.'), line(SERVER, 21, 30, 'Words after.')]
    landed = land(row, server, (0, 10), (20, 300))
    assert text(landed) == text(card(landed)) == ['Words before.', 'only copy', 'Words after.']


@pytest.mark.parametrize('state', [None, {'v3_unlocked': True}, {'v3_unlocked': False}])
def test_a_new_an_open_and_a_finished_conversation_show_the_only_copy(state):
    row = recording(line(PHONE, 0, 9, 'words before'), line(PHONE, 11, 19, 'only copy'))
    existing = state and {**card(row), **state}
    shown = text(card(land(row, [line(SERVER, 0, 9, 'Words before.')], (0, 10), (20, 300)), existing))
    own = ['words before'] if state == {'v3_unlocked': False} else []  # A finished one also keeps its own text.
    assert sorted(shown) == sorted(['Words before.', 'only copy', *own])


@pytest.mark.parametrize('start,end', [(5, 11.5), (18.5, 29), (4, 28)])
def test_a_line_partly_in_a_gap_stays_whole(start, end):
    row = recording(line(PHONE, start, end, 'words on both sides'))
    landed = land(row, [line(SERVER, 0, 28, 'Server line.')], (0, 10), (20, 300))
    assert sorted(text(landed)) == ['Server line.', 'words on both sides']


def test_a_pause_too_short_for_a_word_keeps_nothing():
    row = recording(line(PHONE, 2, 28, 'both heard this'))
    pieces = [(second, second + 0.9) for second in range(300)]
    assert text(land(row, [line(SERVER, 2, 28, 'Both heard this.')], *pieces)) == ['Both heard this.']
    assert text(land(row, [line(SERVER, 2, 28, 'Both heard this.')], (0, 10), (10.9, 300))) == ['Both heard this.']


def test_words_said_after_the_server_sound_ended_stay():
    row = recording(line(PHONE, 40, 50, 'we can end here'), line(PHONE, 50.5, 58, 'and the last words'))
    server = [line(SERVER, 40, 50, 'We can end here.')]
    assert text(land(row, server, (0, 50))) == ['We can end here.', 'and the last words']


@pytest.mark.parametrize('outcome', ['silence', 'no_recoverable_speech'])
def test_a_unit_the_server_heard_nothing_in_keeps_the_phone_words(outcome):
    row = recording(line(PHONE, 40, 50, 'phone words'))
    landed = land(row, [], terminal_empty_outcome=outcome)
    assert text(landed) == ['phone words'] and landed['has_content']
    live = recording(line(SOCKET, 40, 50, 'live words'), sync_recorded_end_at=None)
    assert text(land(live, [], terminal_empty_outcome=outcome)) == []


def test_a_line_the_server_recognized_nothing_under_stays():
    row = recording(line(PHONE, 0, 9, 'words first'), line(PHONE, 12, 20, 'quiet words'))
    assert text(land(row, [line(SERVER, 0, 10, 'Words first.')])) == ['Words first.', 'quiet words']


def test_speech_only_the_server_heard_lands_whole():
    row = recording(*said(PHONE, 25, first=12))
    server = said(SERVER, 18, 45)
    assert text(land(row, server)) == text({'transcript_segments': server})


def test_a_recording_without_an_upload_lands_as_before():
    row = recording(line(PHONE, 11, 19, 'only copy'), sync_recorded_end_at=None)
    assert text(land(row, [line(SERVER, 0, 30, 'Server line.')], (0, 10), (20, 300))) == ['Server line.']


def test_without_known_gaps_the_words_alone_decide():
    row = recording(line(PHONE, 5, 9, 'both heard this'), line(PHONE, 11, 19, 'only copy'))
    server = [line(SERVER, 5, 9, 'Both heard this.')]
    assert text(land(row, server, (0, 10), (20, 300), sound_gaps=None)) == ['Both heard this.', 'only copy']


@pytest.mark.parametrize('hole', [3, 30, 31, 600])
def test_phone_lines_stay_in_a_hole_of_any_length(hole):
    # A pause of up to 30 s is bridged by one unit; a longer one starts the next unit.
    end = 100 + hole
    row = recording(
        line(PHONE, 90, 99, 'heard by both'),
        line(PHONE, 97, 101.5, 'runs into the hole'),
        line(PHONE, 101, end - 1, 'inside it'),
        line(PHONE, end - 1.5, end + 5, 'runs out of it'),
        line(PHONE, end + 1, end + 9, 'heard again'),
    )
    units = (
        [unit((0, 100), (end, end + 50))] if hole <= 30 else [unit((0, 100)), unit((end, end + 50), start=float(end))]
    )
    server = [line(SERVER, 90, 100, 'Heard by them both.'), line(SERVER, end, end + 10, 'We heard it again.')]
    for (start, duration, _), gaps in zip(units, sound_gaps(units)):
        begin = start - START
        heard = [entry for entry in server if begin <= entry['start'] < begin + duration]
        span = {'start': start, 'end': start + duration, 'sound_gaps': gaps}
        row = replace_record(row, {'id': 'rec', 'started_at': T0, 'transcript_segments': heard}, span)[0]
    assert text(row) == [
        'Heard by them both.',
        'runs into the hole',
        'inside it',
        'runs out of it',
        'We heard it again.',
    ]


def test_a_one_word_line_inside_a_short_hole_stays():
    row = recording(line(PHONE, 5, 9, 'are you coming tonight'), line(PHONE, 11, 11.3, 'yes'))
    server = [line(SERVER, 5, 9.9, 'Are you coming tonight?'), line(SERVER, 13, 20, 'Great, see you there.')]
    assert text(land(row, server, (0, 10), (13, 300))) == ['Are you coming tonight?', 'yes', 'Great, see you there.']


@pytest.mark.parametrize(
    'heard',
    [
        [],
        [line(SERVER, 0, 1.6, 'We should move the')],
        [line(SERVER, 0, 16, ' '.join(WORDS[::4]))],
        [line(SERVER, 0, 16, ' '.join(word for place, word in enumerate(WORDS[:40]) if place % 3))],
        [*said(SERVER, 12), *said(SERVER, 40, first=24)],
    ],
    ids=['nothing', 'only the start', 'one word in four', 'two words in three', 'a phrase missing in the middle'],
)
def test_a_much_shorter_server_answer_does_not_erase_the_phone_words(heard):
    row = recording(*said(PHONE, 40))
    assert ' '.join(WORDS[:40]) in text(land(row, heard))


@pytest.mark.parametrize('late', [0, 4, -4, 40, -25])
def test_the_phone_clock_may_run_off_the_server_clock(late):
    # 54 s of speech both heard, then a hole in the server sound where only the phone heard something.
    speech = [f'{word}{part}' for part in range(3) for word in WORDS]
    phone = said(PHONE, 6, 24, 25, 60, 90, 135, late=60 + late, words=speech)
    row = recording(*phone, line(PHONE, 116 + late, 122 + late, 'only the phone heard this'))
    server = said(SERVER, 19, 52, 100, 135, late=60, words=speech)
    landed = land(row, server, (0, 115), (125, 300))
    assert sorted(text(landed)) == sorted([*(entry['text'] for entry in server), 'only the phone heard this'])


@pytest.mark.parametrize('late', [15, 40, -40, 90])
def test_a_line_only_the_phone_heard_stays_when_nothing_gives_the_clock_offset(late):
    # Joining an upload drops its repeats, so often no phrase is left that both heard. The line then sits on the
    # wrong side of the hole, over other speech.
    row = recording(line(PHONE, 104 + late, 112 + late, 'please send the signed papers to my sister'))
    server = said(SERVER, 20, 45) + said(SERVER, 20, 45, late=114) + said(SERVER, 20, 45, late=170)
    assert 'please send the signed papers to my sister' in text(land(row, server, (0, 103), (113, 300)))


def test_a_quiet_line_and_a_second_voice_the_server_did_not_write_stay():
    row = recording(
        *said(PHONE, 25),
        line(PHONE, 3, 7, 'grandma is allergic to penicillin'),
        line(PHONE, 10.2, 12, 'the code is four four one seven'),
        *said(PHONE, 45, first=25, late=3),
    )
    server = [*said(SERVER, 25), *said(SERVER, 45, first=25, late=3)]
    kept = [segment for segment in text(land(row, server)) if segment not in text({'transcript_segments': server})]
    assert kept == ['grandma is allergic to penicillin', 'the code is four four one seven']


@pytest.mark.parametrize('word', ['yes', 'okay', 'да', 'はい', 'I see'])
def test_a_short_word_said_at_another_time_is_not_taken_for_a_repeat(word):
    times = [5, 9, 13.5, 21, 27]
    talk = [line(PHONE, at + 1, at + 3, ' '.join(WORDS[at : at + 5])) for at in (5, 14, 22)]
    row = recording(*talk, *(line(PHONE, at, at + 0.4, word) for at in times))
    server = [line(SERVER, *(entry[key] for key in ('start', 'end', 'text'))) for entry in talk]
    # The server wrote the word twice: once in a line of its own, once at the start of the next one.
    server += [line(SERVER, 9.1, 9.5, word), line(SERVER, 21, 21.9, f'{word} and')]
    kept = [entry['start'] for entry in land(row, server)['transcript_segments'] if entry['id'].startswith(PHONE)]
    assert kept == [5, 13.5, 27]


def test_a_phrase_said_twice_is_kept_as_often_as_it_was_said():
    phrase = 'I will call them tonight'
    row = recording(line(PHONE, 10, 12, phrase), line(PHONE, 16, 18, phrase), line(PHONE, 22, 24, phrase))
    once = land(row, [line(SERVER, 16.2, 18.1, phrase)])['transcript_segments']
    assert [entry['start'] for entry in once] == [10, 16.2, 22]
    assert len(land(row, [line(SERVER, at, at + 2, phrase) for at in (10, 16, 22)])['transcript_segments']) == 3


@pytest.mark.parametrize('phrase', ['I do not know', 'thank you very much', 'I will call you back later'])
def test_a_common_phrase_said_at_another_time_is_not_taken_for_a_repeat(phrase):
    row = recording(line(PHONE, 17, 18.6, phrase))
    server = [line(SERVER, 9, 10.6, phrase)]
    assert len(text(land(row, server))) == len(text(land(row, server, (0, 15), (22, 300)))) == 2


def test_a_short_line_is_not_put_together_from_common_words():
    row = recording(line(PHONE, 10, 12, 'I will call you back'))
    assert 'I will call you back' in text(land(row, [line(SERVER, 10, 12, 'I will see you there.')]))


@pytest.mark.parametrize(
    'stored', [lambda *lines: lines, partial(named, lost=(MARKS, OLD_SCOPES))], ids=['own scopes', 'unknown']
)
def test_a_word_of_the_second_speaker_is_not_the_first_speakers_word(stored):
    speech = 'yes I think we should leave now because the traffic gets bad after five'
    row = recording(*stored(line(PHONE, 10, 16, speech), line(PHONE, 12, 12.4, 'yes', speaker_id=1)))
    assert text(land(row, [line(SERVER, 10, 16, speech.capitalize())])) == [speech.capitalize(), 'yes']


@pytest.mark.parametrize('start', [12, 11.8])
@pytest.mark.parametrize('chunk', [PHONE, 'final:batch:next-phone-chunk'])
def test_a_phrase_said_again_at_once_stays(start, chunk):
    row = recording(line(PHONE, 10, 12, 'we have to stop here'), line(chunk, start, 14, 'we have to stop here'))
    assert text(land(row, [line(SERVER, 10, 12, 'We have to stop here.')])) == [
        'We have to stop here.',
        'we have to stop here',
    ]


@pytest.mark.parametrize('late', [0, 40])
def test_the_live_lines_and_the_upload_are_each_compared_with_the_whole_server_text(late):
    server = [*said(SERVER, 20, 40), line(SERVER, 20, 20.5, 'okay')]
    live = [{**entry, 'speaker_id_scope': SOCKET, 'id': f"live-{entry['id']}"} for entry in server]
    phone = [line(PHONE, entry['start'] + late, entry['end'] + late, entry['text']) for entry in server]
    assert text(land(recording(*live, *phone), server)) == text({'transcript_segments': server})


@pytest.mark.parametrize(
    'stored', [lambda *lines: lines, partial(named, lost=(MARKS, OLD_SCOPES))], ids=['own scopes', 'unknown']
)
def test_a_second_speaker_who_often_agrees_is_not_a_second_transcript(stored):
    # Ten times both say "yes" at once, and the server wrote it once. The rest of the second voice it wrote in full.
    phone, server = [], []
    for i in range(10):
        words = ' '.join(f'{word}{i}' for word in WORDS[:9])
        phone += [
            line(PHONE, i * 20, i * 20 + 4, f'yes {words}'),
            line(PHONE, i * 20, i * 20 + 0.4, 'yes', speaker_id=1),
        ]
        phone.append(line(PHONE, i * 20 + 3, i * 20 + 7, words[::-1], speaker_id=1))
        server += [line(SERVER, i * 20, i * 20 + 4, f'Yes {words}'), line(SERVER, i * 20 + 3, i * 20 + 7, words[::-1])]
    assert text(land(recording(*stored(*phone)), server)).count('yes') == 10


AGAIN = 'final:batch:phone-chunk-2'


@pytest.mark.parametrize('stored', [lambda *lines: lines, named], ids=['as uploaded', 'after the speaker pass'])
@pytest.mark.parametrize(
    'pieces',
    [((0, 14, 33, 40), (0, 20, 40)), ((0, 10, 25), (15, 33, 40)), ((0, 14, 33, 40), (0, 20, 40), (0, 9, 27, 40))],
    ids=['twice', 'overlapping pieces', 'three times'],
)
def test_a_sound_uploaded_twice_does_not_stand_beside_the_server_text(stored, pieces):
    phone = [
        entry
        for index, (first, *cuts) in enumerate(pieces)
        for entry in said(f'{AGAIN}-{index}', *cuts, first=first, late=0.2 * index)
    ]
    server = said(SERVER, 20, 40)
    assert text(land(recording(*stored(*phone)), server)) == text({'transcript_segments': server})


def test_a_talk_of_two_uploaded_twice_does_not_stand_beside_the_server_text():
    # They cut in on each other, so the lines of one copy overlap as well.
    turns = [
        (0, 0.7, 'so listen'),
        (0.8, 4, 'did you call the landlord about the boiler'),
        (3.8, 5, 'yes I did'),
        (4.8, 9, 'and what did he say about the money for the repair'),
        (8.7, 13, 'he will pay half of it if we find the plumber'),
        (12.8, 13.6, 'okay'),
        (13.5, 18, 'then I will ask the one who came in the spring'),
    ]
    talk = lambda scope, late=0.0: [
        line(scope, start + late, end + late, words, speaker_id=index % 2)
        for index, (start, end, words) in enumerate(turns)
    ]
    server = talk(SERVER)
    assert text(land(recording(*talk(PHONE), *talk(AGAIN, 0.2)), server)) == text({'transcript_segments': server})


def test_a_second_speaker_who_repeats_a_phrase_at_once_is_not_a_second_upload():
    # The server wrote the phrase once. Most of the second line is his own.
    echo = 'we have to sell the house but I do not want to live in another town with the children'
    phone = [line(PHONE, 0, 3, 'we have to sell the house'), line(PHONE, 1, 8, echo, speaker_id=1)]
    server = [line(SERVER, 0, 3, 'we have to sell the house'), line(SERVER, 3.4, 8, echo[26:], speaker_id=1)]
    assert text(land(recording(*phone), server)) == [server[0]['text'], echo, server[1]['text']]


def test_short_words_of_a_second_speaker_the_server_did_not_write_stay():
    phone, server = [], []
    for i in range(10):
        words = 'yes ' + ' '.join(f'{word}{i}' for word in WORDS[:9])
        phone += [
            line(PHONE, i * 12, i * 12 + 4, words),
            line(PHONE, i * 12 + 2.2, i * 12 + 2.6, 'yes', speaker_id=1),
        ]
        server.append(line(SERVER, i * 12, i * 12 + 4, words))
    assert text(land(recording(*phone), server)).count('yes') == 10


def test_a_phrase_said_again_later_is_not_taken_for_a_repeat():
    row = recording(*said(PHONE, 12, late=30))
    assert len(text(land(row, said(SERVER, 12, late=10)))) == 2


def test_other_words_of_the_server_do_not_make_up_for_a_phrase():
    words = 'please bring the blue folder from my desk before the meeting starts at nine tomorrow'
    row = recording(line(PHONE, 10, 16, words))
    server = 'Please bring the blue folder and then we can all go to lunch starts at nine tomorrow'
    assert words in text(land(row, [line(SERVER, 10, 16, server)]))


def test_a_word_said_as_the_server_sound_breaks_off_stays_beside_an_earlier_one():
    row = recording(line(PHONE, 9.6, 10.6, 'yes'))
    assert text(land(row, [line(SERVER, 8, 8.4, 'Yes.')], (0, 10), (20, 300))) == ['Yes.', 'yes']


def test_of_equal_words_the_nearest_is_the_same_one():
    heard = [(at, 'yes', 0) for at in (9.0, 10.0, 11.5)]
    assert upload_words._paired([[(10.1, 'yes', 0)]], heard, 10.0) == [[1]]


def test_a_pause_of_two_seconds_can_hide_a_word():
    row = recording(line(PHONE, 10.6, 11.2, 'yes'))
    server = [line(SERVER, 9.2, 9.6, 'Yes.')]
    assert text(land(row, server, (0, 10), (12, 300))) == ['Yes.', 'yes']
    assert text(land(row, server)) == ['Yes.']


def test_a_phrase_repeated_in_a_hole_stays_when_the_phone_clock_is_late():
    speech, phrase = WORDS + WORDS[::-1], 'the blue key opens the garden door'
    server = [*said(SERVER, 20, 40, 60, words=speech), line(SERVER, 103, 107, f'{phrase} by the wall')]
    phone = [*said(PHONE, 25, 60, late=40, words=speech), line(PHONE, 151, 155, f'{phrase} by the wall')]
    landed = land(recording(*phone), server, (0, 110), (116, 300))
    assert text(landed) == [*(entry['text'] for entry in server), f'{phrase} by the wall']


def test_a_text_read_twice_stays_where_only_the_phone_heard_it():
    read = said(PHONE, 16, 40, late=62)
    row = recording(*read)
    server = said(SERVER, 40, late=10)
    landed = land(row, server, (0, 60), (95, 300))
    assert text(landed) == [entry['text'] for entry in (*server, *read)]


def test_a_sentence_the_server_missed_inside_a_long_phone_line_stays():
    # The line builder joins one speaker's words across pauses, so a missed sentence is often part of a longer line.
    heard = 'so the landlord said the heating will be fixed by Friday {}and we should not pay for the plumber'
    row = recording(line(PHONE, 10, 20, heard.format('call me at six ')))
    assert 'call me at six' in ' '.join(text(land(row, [line(SERVER, 10, 20, heard.format(''))])))


def test_a_sentence_the_server_missed_beside_what_another_line_says_stays():
    # Neither the words of the line before nor what the server wrote seconds later stand for the missed sentence.
    first, missed, rest = 'so we go to the shop at five', 'call me at six', 'and we should not pay for the plumber'
    row = recording(line(PHONE, 10, 13, first), line(PHONE, 13.4, 19, f'{missed} {rest}'))
    spoken = [(START + 10 + index * 0.37, word) for index, word in enumerate(first.split())]
    spoken += [(START + 15 + index * 0.4, word) for index, word in enumerate(rest.split())]
    landed = land(row, [line(SERVER, 10, 19, f'{first} {rest}')], spoken=spoken)
    assert missed in ' '.join(text(landed))
    row = recording(line(PHONE, 10, 15.6, f'{rest} {missed}'))
    server = [line(SERVER, 10, 14, rest), line(SERVER, 20, 22, 'so tell your brother about it')]
    assert missed in ' '.join(text(land(row, server)))
    row = recording(line(PHONE, 20, 25.6, f'{missed} {rest}'))
    server = [line(SERVER, 14, 16, 'so tell your brother about it'), line(SERVER, 22, 25.6, rest)]
    assert missed in ' '.join(text(land(row, server)))


@pytest.mark.parametrize(
    'voice', [[], [line(SERVER, 10.5, 12.5, 'mum where is my bag', speaker='SPEAKER_01', speaker_id=1)]]
)
def test_another_voice_does_not_make_up_for_words_the_server_missed(voice):
    words = 'we leave at four from platform nine tonight'
    row = recording(line(PHONE, 10, 13, words))
    assert words in text(land(row, [line(SERVER, 10, 13, 'We leave from platform tonight.'), *voice]))


def test_a_word_is_compared_with_the_instant_the_server_heard_it_at():
    # One server line across a pause: its "yes" was said at 12 s, the one only the phone heard at 20 s.
    said_at = zip(
        (10, 10.4, 10.8, 11.2, 12, 26, 26.4, 26.8, 27.2, 27.6, 28), 'I think so well yes we go home now ok then'.split()
    )
    server = [line(SERVER, 10, 28.2, 'I think so well yes we go home now ok then')]
    spoken = [(START + at, word) for at, word in said_at]
    for at, stays in ((20, True), (12, False)):
        row = recording(line(PHONE, at - 0.2, at + 0.2, 'yes'))
        assert ('yes' in text(land(row, server, spoken=spoken))) is stays


def test_words_the_server_heard_at_one_instant_keep_their_order():
    heard = upload_words._heard([line(SERVER, 10, 13, 'it is now 250,000')], [(12.9, '250,000')])
    assert [word for _, word, _ in heard] == ['it', 'is', 'now', '250', '000']


def test_the_last_word_said_as_the_server_sound_breaks_off_stays():
    row = recording(line(PHONE, 5, 10.5, 'the code of the front door is seven'))
    server = [line(SERVER, 5, 10, 'The code of the front door is')]
    assert 'the code of the front door is seven' in text(land(row, server, (0, 10), (20, 300)))
    # A word the server heard differently long before the pause is not one it missed there.
    server = [line(SERVER, 5, 10.4, 'The coat of the front door is seven')]
    assert text(land(row, server, (0, 10), (20, 300))) == [server[0]['text']]


def test_words_the_server_wrote_differently_are_replaced():
    row = recording(line(PHONE, 0, 6, 'uh we could move the planing meeting to thirsty because of the venue'))
    server = [line(SERVER, 0, 8, 'We should move the planning meeting to Thursday because the venue is booked.')]
    assert text(land(row, server)) == [server[0]['text']]


def test_a_pause_does_not_save_a_line_the_server_wrote_in_full():
    row = recording(*said(PHONE, 20, 45))
    server = said(SERVER, 33, 45)
    assert text(land(row, server, (0, 5), (6.5, 300))) == text({'transcript_segments': server})


def test_the_same_unit_landing_again_with_other_line_breaks_leaves_none_of_its_old_lines():
    row = recording(line(PHONE, 11, 19, 'only the phone has this'))
    once = land(row, said(SERVER, 20, 25, 30, 45), (0, 10), (20, 300))
    again = [line(SERVER, 0, 18, 'All of it in one new line.')]
    assert text(land(once, again, (0, 10), (20, 300))) == ['All of it in one new line.', 'only the phone has this']


def test_scripts_without_spaces_are_compared_by_character():
    said_by_both, only_phone = '明日の会議は木曜日の午後に変更しました', '鍵は三番目の石の下にあります'
    row = recording(line(PHONE, 10, 14, said_by_both), line(PHONE, 15, 18, only_phone), line(PHONE, 30, 31, 'はい'))
    server = [line(SERVER, 10, 14, '明日の会議は木曜日の午後に変更になりました'), line(SERVER, 22, 23, 'はい')]
    assert text(land(row, server)) == [server[0]['text'], only_phone, 'はい', 'はい']


def test_the_same_unit_landing_again_stores_a_line_across_a_pause_once():
    row = recording(line(PHONE, 11, 19, 'only copy'))
    server = [line(SERVER, 5, 28, 'Before the pause and after it.')]
    once = land(row, server, (0, 10), (20, 300))
    server[0]['text'] = 'Before this pause and after it.'
    assert text(land(once, server, (0, 10), (20, 300))) == ['Before this pause and after it.', 'only copy']


@pytest.mark.parametrize('live_lines', [10, 300])
def test_live_lines_the_speaker_pass_named_are_replaced(live_lines):
    # The speaker pass writes one scope on live and phone lines alike, so a scope cannot tell them apart.
    segments = [line(SOCKET, i * 3, i * 3 + 2.5, f'live words number {i} said here') for i in range(live_lines)]
    segments.append(line(PHONE, live_lines * 3 + 10, live_lines * 3 + 14, 'phone words that came later'))
    server = [line(SERVER, i * 3, i * 3 + 2.5, f'Server words number {i} said here.') for i in range(live_lines)]
    landed = land(recording(*named(*segments)), server, (0, live_lines * 3 + 60))
    assert text(landed) == [*(entry['text'] for entry in server), 'phone words that came later']


@pytest.mark.parametrize('lines', [2, 85, 86])  # Past 256 lines their old scopes are not stored any more.
@pytest.mark.parametrize('late,lost', [(0, ()), (4, ()), (40, ()), (0, (MARKS, OLD_SCOPES))])
def test_live_and_phone_lines_of_one_sound_go_after_the_speaker_pass(lines, late, lost):
    live, phone, server = [], [], []
    for i in range(lines):
        words = [f'{word}{i}' for word in 'we leave for the airport at six do not forget the passport'.split()]
        live += [line(SOCKET, i * 8 + 0.1, i * 8 + 3.1, ' '.join(words[:7]))]
        live += [line(SOCKET, i * 8 + 3.5, i * 8 + 6.1, ' '.join(words[7:]))]
        phone.append(line(PHONE, i * 8 + late, i * 8 + 6.2 + late, ' '.join(words)))
        server.append(line(SERVER, i * 8, i * 8 + 6, ' '.join([*words[:11], f'passports{i}'])))
    landed = land(recording(*named(*live, *phone, lost=lost)), server, (0, lines * 8 + 60))
    assert text(landed) == text({'transcript_segments': server})


@pytest.mark.parametrize(
    'edit',
    [
        {'has_transcript_corrections': True},
        {'manual_speaker_assignments': {'segments': {f'{PHONE}-0.0': {'is_user': False, 'person_id': 'sam'}}}},
        {'translation_materializations': {'fr': {'state': 'done'}}},
        {'line': {'speaker_label_source': 'manual', 'person_id': 'sam', 'is_user': False}},
        {'line': {'translations': [{'lang': 'fr', 'text': 'bonjour'}]}},
        {'apps_results': [{'app_id': 'notes', 'content': 'Lunch moved.'}]},
        {'note_claims': [{'id': 'claim'}]},
        {'structured': {'action_items': [{'description': 'Call', 'source_segment_ids': [f'{PHONE}-0.0']}]}},
    ],
    ids='corrected chosen translated named-line translated-line app-result note cited'.split(),
)
def test_a_recording_a_person_edited_lands_as_it_did_before(edit):
    edit = dict(edit)
    phone = [*said(PHONE, 13, 25, 40), line(PHONE, 20, 24, 'only the phone heard this')]
    phone[0].update(edit.pop('line', {}))
    row = recording(*phone, **edit)
    server = said(SERVER, 7, 25, 45)
    marked = land(row, server, (0, 6), (9, 19), (26, 300))
    unmarked = land({**row, 'sync_recorded_end_at': None}, server, (0, 6), (9, 19), (26, 300))
    assert marked['transcript_segments'] == unmarked['transcript_segments']
    assert marked['manual_speaker_assignments'] == unmarked['manual_speaker_assignments']
    assert ' '.join(text(marked)).startswith(' '.join(WORDS[:40]))


def test_the_server_text_does_not_move_a_correction_off_its_line():
    phone = said(PHONE, 20, 27, first=12)
    corrections = [{'segment_index': 0, 'segment_id': phone[0]['id']}]
    for server in (said(SERVER, 39), said(SERVER, 12, 27, 39), []):
        landed = land(recording(*phone, has_transcript_corrections=True), server)
        assert preserves_correction_anchors(phone, landed['transcript_segments'], corrections)


def test_a_finish_is_kept_when_the_phone_already_brought_every_word(monkeypatch):
    monkeypatch.setattr('utils.batch_pipeline.live_projection.manual_end_marker_enabled', lambda: True)
    row = recording(*said(PHONE, 13, 25, 40), v3_manual_end_requested=True, v3_finish_no_pointer_window_id='w')
    landed = land(row, said(SERVER, 7, 25, 40))
    assert landed['v3_manual_end'] is True and landed['v3_pending'] is True


def test_a_replay_changes_nothing():
    row = recording(line(PHONE, 0, 9, 'words before'), line(PHONE, 11, 19, 'only copy'))
    server = [line(SERVER, 0, 9, 'Words before.'), line(SERVER, 21, 30, 'Words after.')]
    once = land(row, server, (0, 10), (20, 300))
    assert text(land(once, server, (0, 10), (20, 300))) == text(once)


def test_speech_the_person_deleted_does_not_come_back():
    deleted = {'start': T0 + timedelta(seconds=11), 'end': T0 + timedelta(seconds=30), 'conversation_id': 'gone'}
    row = recording(
        line(PHONE, 0, 9, 'words before'),
        line(PHONE, 11, 19, 'deleted in the gap'),
        line(PHONE, 21, 30, 'deleted after it'),
        deleted_spans=[deleted],
    )
    server = [line(SERVER, 0, 9, 'Words before.'), line(SERVER, 21, 30, 'Server deleted.')]
    assert text(card(land(row, server, (0, 10), (20, 300)))) == ['Words before.']


@pytest.mark.parametrize('corrected', [0, 1])
def test_a_corrected_line_keeps_its_text(corrected):
    segments = [line(PHONE, 0, 9, 'words before'), line(PHONE, 11, 19, 'only copy')]
    segments[corrected].update(translations=[{'lang': 'fr', 'text': 'corrige'}])
    row = recording(*segments, has_transcript_corrections=True)
    landed = land(row, [line(SERVER, 0, 9, 'Words before.')], (0, 10), (20, 300))
    assert 'only copy' in text(landed)
    assert any(segment.get('translations') for segment in landed['transcript_segments'])


def test_deleted_speech_stays_deleted_when_a_server_line_runs_past_it():
    # The server line holds the 20 deleted words, a pause and 5 more: it goes as a whole, as without an upload.
    deleted = {'start': T0, 'end': T0 + timedelta(seconds=8), 'conversation_id': 'gone'}
    row = recording(*said(PHONE, 20), deleted_spans=[deleted])
    server = [line(SERVER, 0, 28, ' '.join(WORDS[:25]))]
    for upload in (row['sync_recorded_end_at'], None):
        landed = land({**row, 'sync_recorded_end_at': upload}, server)
        assert not [entry for group in outline.stretches([landed], NOW) for entry in group['lines']]


@pytest.mark.parametrize('late', [0, 8, 40, -90])
def test_deleted_speech_goes_with_the_landing_at_any_phone_clock(late):
    deleted = {'start': T0 + timedelta(seconds=100), 'end': T0 + timedelta(seconds=106), 'conversation_id': 'gone'}
    words = 'I want to leave in May so do not tell anybody'
    row = recording(line(PHONE, 100 + late, 106 + late, words), deleted_spans=[deleted])
    landed = land(row, [line(SERVER, 100, 106, words)])
    assert not [entry for group in outline.stretches([landed], NOW) for entry in group['lines']]


DELETED = (  # What the server heard, what the phone heard.
    ('call my lawyer', 'call my lawyer'),
    ('fire her', 'fire her'),
    ('I do not love her', "I don't love her"),
    ('my password is hunter', 'my passport is hunter'),
    (
        'please do not tell anybody that I want to leave the company in May',
        "please don't tell anyone that I wanna leave the company in May",
    ),
    (
        'we should sell the house on the lake before my brother finds out',
        'we could sell that house by the lake before our brothers find out',
    ),
)


@pytest.mark.parametrize('late', [0, 5, 15, 40])
@pytest.mark.parametrize('heard,phone', DELETED)
@pytest.mark.parametrize('hole', [False, True])
def test_a_deleted_line_goes_at_any_phone_clock_when_some_words_differ(heard, phone, late, hole):
    deleted = {'start': '2026-03-14T09:01:40Z', 'end': '2026-03-14T09:01:45Z', 'conversation_id': 'gone'}
    live = [line(SOCKET, 100, 105, heard)] if hole else []
    row = recording(*live, line(PHONE, 100 + late, 105 + late, phone), deleted_spans=[deleted])
    landed = land(row, [line(SERVER, 100, 105, heard)], *([(0, 110), (150, 300)] if hole else []))
    assert not [entry for group in outline.stretches([landed], NOW) for entry in group['lines']]


@pytest.mark.parametrize('hole', [False, True])
@pytest.mark.parametrize('first,second', [(0, 15), (0, 40), (15, 0), (15, 40), (40, 0)])
def test_a_deleted_line_goes_when_another_piece_of_the_upload_has_its_own_clock(first, second, hole):
    # The first piece proves its clock. The second one holds the deleted sentence and nothing to tell its clock by.
    words = 'please do not tell anybody that I want to leave the company in May'
    both = said(SERVER, 20, 40)
    phone = [line(PHONE, entry['start'] + first, entry['end'] + first, entry['text']) for entry in both]
    phone.append(line(AGAIN, 60 + second, 65 + second, words))
    row = recording(*named(*phone, line(SOCKET, 60, 65, words)), deleted_spans=gone((60, 65)))
    server = both if hole else [*both, line(SERVER, 60, 65, words)]
    shown = text(card(land(row, server, *([(0, 42), (150, 300)] if hole else []))))
    assert words not in shown and {entry['text'] for entry in both} <= set(shown)


@pytest.mark.parametrize('late', [2, 3, 5])
@pytest.mark.parametrize(
    'heard,phone',
    [
        ('The PIN is 4417.', 'the pin is four four one seven'),
        ('I owe him $2,500', 'I owe him two thousand five hundred dollars'),
        ("Don't tell Siobhan", 'do not tell Shivon'),
        ('Она беременна', 'она береминна'),
    ],
)
def test_a_deleted_line_in_quite_other_words_goes_while_its_copy_was_not_found(heard, phone, late):
    server = [line(SERVER, 10, 12.5, heard), line(SERVER, 40, 42, 'so what is for dinner')]
    row = recording(*named(line(PHONE, 10 + late, 12.5 + late, phone)), deleted_spans=gone((10, 12.5)))
    assert text(card(land(row, server))) == ['so what is for dinner']


@pytest.mark.parametrize('copied', [True, False])
def test_words_after_a_deleted_line_stay_once_its_copy_was_found(copied):
    # Only the phone heard the second line. Its clock is not proven, so without a copy the line could be the copy.
    phone = [line(PHONE, 103, 105, 'we have to sell the house')] if copied else []
    phone.append(line(PHONE, 105.5, 107, 'bring some bread'))
    server = [line(SERVER, 2, 3, 'hello'), line(SERVER, 100, 102, 'we have to sell the house')]
    landed = land(recording(*phone, deleted_spans=gone((100, 102))), server, (0, 103), (120, 300))
    assert text(card(landed)) == ['hello', *(['bring some bread'] if copied else [])]


def test_a_part_of_a_deleted_line_is_not_its_copy():
    # The phone wrote the end of the sentence as the server did and the rest in other words. The live line has the end.
    words = 'please do not tell anybody that I want to leave the company in May'
    phone = [line(PHONE, 107, 109, 'I will quit this job soon'), line(PHONE, 109, 110, 'in May')]
    server = [line(SERVER, 2, 3, 'hello'), line(SERVER, 100, 105, words)]
    row = recording(line(SOCKET, 104, 105, 'in May'), *phone, deleted_spans=gone((100, 105)))
    landed = land(row, server, (0, 106), (130, 300))
    assert text(card(landed)) == ['hello']


@pytest.mark.parametrize(
    'deleted,later',
    [
        ('we meet at eight on Friday at the office', 'we meet at nine on Monday at the school'),
        ('I do not know', 'I do not know'),
    ],
)
def test_a_sentence_like_a_deleted_one_stays_when_the_phone_clock_is_known(deleted, later):
    # The phone did not hear the deleted sentence. What it heard later is too different or too short to be its copy.
    before, after = said(SERVER, 20, 40), said(SERVER, 20, 40, late=100, words=WORDS[::-1])
    server = [*before, line(SERVER, 30, 34, deleted), *after]
    phone = [{**entry, 'speaker_id_scope': PHONE, 'id': f"p{entry['id']}"} for entry in (*before, *after)]
    phone.append(line(PHONE, 60, 64, later))
    landed = land(recording(*phone, deleted_spans=gone((29, 35))), server, (0, 50), (80, 300))
    assert text(card(landed)) == [*(entry['text'] for entry in before), phone[-1]['text'], *(e['text'] for e in after)]


@pytest.mark.parametrize('late', [0, 4, 40])
def test_a_line_joined_from_two_pieces_of_the_upload_is_on_its_clock(late):
    both = said(SERVER, 10, 20, 30, 40)
    phone = [line(PHONE, entry['start'] + late, entry['end'] + late, entry['text']) for entry in both]
    phone[2]['provider_speaker'] = {'id': -1, 'scope': 'ambiguous'}
    assert text(land(recording(*phone), both)) == text({'transcript_segments': both})
    landed = land(recording(*phone, deleted_spans=gone((8, 12))), both)
    assert text(card(landed)) == [both[index]['text'] for index in (0, 1, 3)]


def gone(*spans):
    return [
        {'start': T0 + timedelta(seconds=start), 'end': T0 + timedelta(seconds=end), 'conversation_id': 'gone'}
        for start, end in spans
    ]


@pytest.mark.parametrize('hole', [True, False])
def test_deleting_one_line_leaves_the_lines_around_it(hole):
    lines = [
        'we should call the landlord before the end of the week',
        'he promised to fix the boiler twice already',
        'you are a complete idiot and I hate this flat',
        'the contract ends in March so we have time',
        'I will write him a letter tonight',
    ]
    phone = [line(PHONE, 100 + i * 4, 103.8 + i * 4, words) for i, words in enumerate(lines)]
    server = [line(SERVER, 50, 60, 'so what do we do about the flat now')]
    landed = land(recording(*phone, deleted_spans=gone((108, 111.8))), server, *([(0, 90), (125, 300)] if hole else []))
    assert text(card(landed)) == [server[0]['text'], *lines[:2], *lines[3:]]


@pytest.mark.parametrize('sound', [[(0, 300)], [(0, 95), (145, 300)], [(120, 130), (145, 300)]])
@pytest.mark.parametrize('words', ['my password is hunter', 'fire her'])
@pytest.mark.parametrize('lost', [None, (), (OLD_SCOPES,), (MARKS, OLD_SCOPES)])
def test_deleted_live_speech_does_not_come_back_with_the_upload(sound, words, lost):
    # The server missed it, so only the recording still knows what was deleted. The phone's clock is 40 s late, and
    # its copy can fall into the next unit.
    lines = [line(SOCKET, 100, 102, words), line(PHONE, 140, 142, words)]
    if lost is not None:
        lines = named(*lines, lost=lost, scope='conversation:rec')
    start = sound[0][0]
    server = [line(SERVER, start, start + 5, 'so what do we do about the flat now')]
    landed = land(recording(*lines, deleted_spans=gone((100, 102))), server, *sound, start=START + start)
    assert text(card(landed)) == [server[0]['text']]


@pytest.mark.parametrize('proven', [True, False])
def test_a_line_next_to_a_deletion_goes_only_as_a_likely_copy(proven):
    # Clocks drift, so a copy can sit some seconds off. With an unproven clock a word or two there can be anything.
    both = said(SERVER, 20, 40) if proven else [line(SERVER, 2, 3, 'hello')]
    server = [*both, line(SERVER, 100, 102, 'we have to sell the house')]
    phone = [{**entry, 'speaker_id_scope': PHONE, 'id': f"p{entry['id']}"} for entry in both]
    for start, words in ((105, 'we have to sell the house'), (106.5, 'yes'), (109, 'okay'), (112, 'bring some bread')):
        phone.append(line(PHONE, start, start + 1, words))
    landed = land(recording(*phone, deleted_spans=gone((100, 102))), server, (0, 103), (120, 300))
    assert text(card(landed)) == [
        *(entry['text'] for entry in both),
        *(['yes'] if proven else []),
        'okay',
        'bring some bread',
    ]


@pytest.mark.parametrize(
    'lost,upload', [(None, None), (None, 88), ((), None), ((OLD_SCOPES,), 88), ((OLD_SCOPES,), 900)]
)
def test_live_lines_share_the_server_clock(lost, upload):
    # The same text read twice: the first reading was deleted, the second one only the live lines have. A line of the
    # upload, in this unit or a later one, tells that the lines without a mark are live.
    read, server = said(SOCKET, 20, 40, late=62), said(SERVER, 40, late=10)
    phone = [line(PHONE, upload, upload + 2, 'phone words')] if upload else []
    lines = [*said(SOCKET, 20, 40, late=10), *read, *phone]
    lines = lines if lost is None else named(*lines, lost=lost)
    landed = land(recording(*lines, deleted_spans=gone((10, 26))), server, (0, 60), (95, 300))
    assert text(card(landed)) == [entry['text'] for entry in (*read, *phone)]


def test_deleted_time_is_found_on_the_corrected_phone_clock():
    # The live line that was deleted there says it in other words, and the server missed it.
    both = said(SERVER, 20, 40)
    phone = [line(PHONE, entry['start'] + 40, entry['end'] + 40, entry['text']) for entry in both]
    phone += [line(PHONE, 140, 142, 'my password is hunter'), line(PHONE, 150, 152, 'where is the milk')]
    row = recording(line(SOCKET, 100, 102, 'mike has worked in Dover'), *phone, deleted_spans=gone((100, 102)))
    landed = land(row, both, (0, 90), (130, 300))
    assert text(card(landed)) == [*(entry['text'] for entry in both), 'where is the milk']


def test_a_line_deleted_at_its_place_on_the_phone_clock_goes():
    # The person saw the phone's line before the server's text came, and deleted it at the time it had there.
    both = said(SERVER, 20, 40)
    phone = [line(PHONE, entry['start'] + 40, entry['end'] + 40, entry['text']) for entry in both]
    phone += [line(PHONE, 80, 82, 'where is the milk'), line(PHONE, 90, 92, 'bring some bread')]
    landed = land(recording(*phone, deleted_spans=gone((80, 82))), both, (0, 57), (120, 300))
    assert text(landed) == [*(entry['text'] for entry in both), 'bring some bread']


@pytest.mark.parametrize(
    'copy', ['we have to sell the house before the summer', 'we should sell our house before this summer']
)
@pytest.mark.parametrize('known', [True, False])
def test_a_deleted_copy_goes_where_the_phone_clock_is_not_proven(known, copy):
    # The clocks agreed at the start of the recording. That says little about it a quarter of an hour later.
    both, words = said(SERVER, 20, 40), 'we have to sell the house before the summer'
    server = [*both, line(SERVER, 1000, 1004, words)]
    phone = [{**entry, 'speaker_id_scope': PHONE, 'id': f"p{entry['id']}"} for entry in both]
    phone.append(line(PHONE, 1040, 1044, copy))
    if not known:
        server[-1].update(start=100, end=104)
        phone[-1].update(start=140, end=144)
        phone = named(*phone, lost=(MARKS, OLD_SCOPES))
    at = server[-1]['start']
    landed = land(recording(*phone, deleted_spans=gone((at, at + 4))), server, (0, at + 10), (at + 60, at + 300))
    assert text(card(landed)) == [entry['text'] for entry in both]


@pytest.mark.parametrize('late', [0, 40])
def test_with_the_clock_known_only_the_deleted_time_goes(late):
    # Both heard the talk around it, so the phone's clock is known. The person corrects the deleted sentence later.
    before, after = said(SERVER, 20, 40), said(SERVER, 20, 40, late=100, words=WORDS[::-1])
    server = [*before, line(SERVER, 30, 34, 'we meet at eight on Friday at the office'), *after]
    phone = [{**entry, 'speaker_id_scope': PHONE, 'id': f"p{entry['id']}"} for entry in server]
    phone.append(line(PHONE, 60, 64, 'we meet at nine on Friday at the office'))
    phone.append(line(PHONE, 70, 71, 'at the office'))
    shifted = [{**entry, 'start': entry['start'] + late, 'end': entry['end'] + late} for entry in phone]
    deleted = {'start': T0 + timedelta(seconds=29), 'end': T0 + timedelta(seconds=35), 'conversation_id': 'gone'}
    landed = land(recording(*shifted, deleted_spans=[deleted]), server, (0, 50), (80, 300))
    kept = [entry['text'] for entry in landed['transcript_segments'] if entry['speaker_id_scope'] == PHONE]
    assert kept == ['we meet at nine on Friday at the office', 'at the office']


def test_deleting_a_long_talk_leaves_what_only_the_phone_heard_after_it():
    speech = [word for part in range(6) for word in WORDS[part * 7 :] + WORDS[: part * 7]]
    end = len(speech) * 0.4
    deleted = {'start': T0, 'end': T0 + timedelta(seconds=end), 'conversation_id': 'gone'}
    only = 'the plan is to send our new address to the office before the venue asked for it'
    row = recording(line(PHONE, end + 20, end + 26, only), deleted_spans=[deleted])
    server = said(SERVER, *range(20, len(speech), 20), len(speech), words=speech)
    landed = land(row, server, (0, end + 10), (end + 40, end + 300))
    assert [entry['segment']['text'] for g in outline.stretches([landed], NOW) for entry in g['lines']] == [only]


@pytest.mark.parametrize('kept', [True, False])
def test_finish_and_discard_still_work_when_a_phone_line_stays(monkeypatch, kept):
    monkeypatch.setenv('CONVERSATIONS_V3_BATCH_MANUAL_END_ENABLED', 'true')
    row = recording(
        line(PHONE, 11, 19, 'only copy'),
        v3_manual_end_requested=True,
        discarded=True,
        relevance_decision={'source': 'automatic'},
    )
    monkeypatch.setattr('utils.batch_pipeline.live_projection.is_automatic_discard', lambda row: True)
    monkeypatch.setattr('utils.batch_pipeline.live_projection.restore_pending', lambda *_: False)
    monkeypatch.setattr('utils.batch_pipeline.live_projection.manual_end_marker_enabled', lambda: True)
    server = [line(SERVER, 11, 19, 'Server line.' if kept else 'Only copy.')]
    landed = land(row, server)
    assert ('only copy' in text(landed)) is kept
    assert landed['v3_manual_end'] is True and landed['discarded'] is False


def test_gaps_are_measured_across_units():
    # Unit one has a hole and ends 40 s before unit two. Unit three follows two without a pause.
    units = [unit((0, 10), (20, 60)), unit((100, 3700), start=100), unit((3700, 3800), start=3700)]
    first, second, third = [[edge - START for edge in gaps] for gaps in sound_gaps(units)]
    assert first == [-30, 0, 10, 20, 60, 90]
    assert second == [70, 100]
    assert third == [3800, 3830]


def test_overlapping_and_adjacent_pieces_are_one_stretch_of_sound():
    start, duration, _ = unit((0, 60))
    references = [
        {'start_frame': 30 * 16000, 'frames': 30 * 16000},
        {'start_frame': 0, 'frames': 40 * 16000},
    ]
    assert [edge - START for edge in sound_gaps([(start, duration, references)])[0]] == [-30, 0, 60, 90]


def test_the_projector_hands_the_units_gaps_to_the_landing(monkeypatch):
    binding = ProjectionBinding(
        'owner', 'job', 'content', ('segment',), target_conversation_id='rec', record_origin=True, native_record=True
    )
    item = WorkItem('segment', 'owner', START, 'gs://synthetic/audio', 1, Priority.DEEP)
    payload = {
        'words': [{'word': 'Fixture.', 'timestamp': [0, 1]}],
        'audio_seconds': 1,
        'speech_seconds': 1,
        'speech_spans': [{'start': 0, 'end': 1}],
        'diarization': {'turns': []},
    }
    projector = projection.Projector(Mock(), Mock(return_value=payload))
    projector.store = Mock()
    seen = []

    def assign(uid, incoming, **_):
        seen.append(incoming['_batch_replace_live'])
        raise SyncAssignmentSuperseded('enough')

    monkeypatch.setattr(projection.conversations_db, 'assign_sync_conversation', assign)
    monkeypatch.setattr(projector, 'supersede', lambda *_: None)
    monkeypatch.setattr(projector, 'finish_part', lambda *_, **__: None)
    job = {'record_sound_gaps': [1.0, 2.0]}
    projector.assign_parts(item, {'result': {'result_uri': 'fixture'}}, binding, job=job)
    assert seen[0]['sound_gaps'] == [1.0, 2.0]
    assert seen[0]['spoken'] == [(START + 0.5, 'Fixture.')]
