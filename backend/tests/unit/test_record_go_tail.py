"""A record may leave its tail to Go Batch only when workerd accounts for all of it."""

import copy
from collections import Counter
from datetime import datetime, timezone
from unittest.mock import AsyncMock, Mock

import pytest

from config.record_drain import RECORD_GO_TAIL_FROM, TAIL_NOT_DURABLE, record_go_tail_since
from tests.unit.test_batch_pipeline_scheduler import MemoryStore
from utils.batch_pipeline import go_session, go_tail, live
from utils.batch_pipeline.live import record_identity, register_recording
from utils.executors import sync_executor

HOURS = 3600
START = 1_000_000.0  # Python holds 100 s of it and Go the next 50 s.
HELD, FINISH = START + 100, START + 150
ACCEPTED = FINISH + HOURS
READY = ACCEPTED + 2 * HOURS


def at(seconds):
    return datetime.fromtimestamp(seconds, timezone.utc)


def piece(key, start, end, state='text'):
    return {'key': key, 'start': start, 'end': end, 'state': state}


TAIL = [piece('a', HELD, HELD + 30), piece('b', HELD + 30, FINISH)]


class Workerd:
    """Answers session-pieces from ``held``, as workerd does: whole, or not at all."""

    def __init__(self, monkeypatch, held=TAIL):
        self.held, self.limit, self.reply, self.asked = list(held), 256, None, []
        monkeypatch.setattr(go_session, '_call', self.call)

    def call(self, method, path, uid, body, **_):
        question = go_session.json.loads(body)
        assert (method, path) == ('POST', '/internal/batch/session-pieces')
        assert question['end'] - question['start'] <= 24 * HOURS  # workerd refuses more
        self.asked.append({'uid': uid, **question})
        if isinstance(self.reply, Exception):
            raise self.reply
        if self.reply is not None:
            return {} if self.reply == 'no route' else self.reply
        found = [row for row in self.held if row['start'] < question['end'] and row['end'] > question['start']]
        return {'version': 1, 'too_many': True} if len(found) > self.limit else {'version': 1, 'pieces': found}


@pytest.fixture
def workerd(monkeypatch):
    monkeypatch.setenv('RECORD_GO_TAIL_SINCE', str(START))
    return Workerd(monkeypatch)


@pytest.fixture
def outcomes(monkeypatch):
    seen = []

    class Attempts:
        def labels(self, outcome):
            return Mock(inc=lambda: seen.append(outcome))

    monkeypatch.setattr(go_tail, 'ATTEMPTS', Attempts())
    return seen


def row(**changes):
    return {
        'source': 'omi',
        'client_device_id': 'phone',
        'started_at': at(START),
        'finished_at': at(FINISH),
        'go_batch_last_accepted_at': at(ACCEPTED),
        **changes,
    }


async def attempt(
    pending, *, now, current=None, units=((START, 100.0, []),), chunks=({'timestamp': START},), proof='p'
):
    """One admission attempt, storing on the row what the drain stores."""
    refusal = ValueError(TAIL_NOT_DURABLE)
    tail = go_tail.GoTail(pending, current or row(), chunks, proof, now=now)
    excused = await tail.excuses(refusal) and await tail.excuses(refusal, units)
    if hasattr(refusal, 'go_tail'):
        pending['record_go_tail'] = refusal.go_tail
    return excused


def waiting(**changes):
    return {'owner_id': 'owner', 'conversation_id': 'card', 'record_snapshot': row(finished_at=at(HELD)), **changes}


async def settled(workerd_, **kwargs):
    """The verdict once the same pieces have been seen for two hours."""
    pending = waiting()
    await attempt(pending, now=READY - 2 * HOURS, **kwargs)
    return await attempt(pending, now=READY, **kwargs)


async def test_a_tail_go_transcribed_no_longer_holds_the_record(workerd, outcomes):
    assert await settled(workerd)
    assert outcomes == ['recent', 'handled']
    # One question per attempt, about the whole recording and nobody else's.
    assert (
        workerd.asked
        == [
            {
                'uid': 'owner',
                'conversation_id': 'card',
                'source': 'omi',
                'client_device_id': 'phone',
                'start': START,
                'end': FINISH,
            }
        ]
        * 2
    )


@pytest.mark.parametrize('state', ['silence', 'no_words'])
async def test_a_tail_without_words_is_handled_and_counted_apart(workerd, monkeypatch, state):
    seconds = {}
    monkeypatch.setattr(
        go_tail, 'SECONDS', Mock(labels=lambda state: Mock(inc=lambda value: seconds.update({state: value})))
    )
    workerd.held[1] = piece('b', HELD + 30, FINISH, state)
    assert await settled(workerd)
    assert seconds == {'text': 30, state: 20}


@pytest.mark.parametrize('state', ['working', 'failed', 'unknown', 'speech_no_text', 'a state from a newer workerd'])
async def test_one_unsettled_piece_keeps_the_record_waiting(workerd, outcomes, state):
    workerd.held[1] = piece('b', HELD + 30, FINISH, state)
    assert not await settled(workerd)
    assert outcomes == [state if state in go_tail.UNSETTLED else 'unknown'] * 2


async def test_speech_without_words_is_counted_only_when_nothing_else_holds_the_record(workerd, outcomes):
    workerd.held = [piece('a', HELD, HELD + 30, 'speech_no_text'), piece('b', HELD + 30, FINISH, 'working')]
    assert not await settled(workerd)
    assert outcomes == ['working'] * 2


async def test_the_question_names_the_recording_as_go_does(workerd):
    await attempt(waiting(), now=READY, current=row(source='friend_com', client_device_id=None))
    await attempt(waiting(), now=READY, current=row(source=None))
    assert [(asked['source'], asked['client_device_id']) for asked in workerd.asked] == [
        ('friend_com', ''),
        ('omi', 'phone'),
    ]


@pytest.mark.parametrize(
    'reply, outcome',
    [
        (None, 'unavailable'),
        ('no route', 'unavailable'),
        (go_session.GoAdmissionUnavailable('down'), 'unavailable'),
        ({'version': 2, 'pieces': TAIL}, 'unavailable'),
        ({'version': 1}, 'unavailable'),
        ({'version': 1, 'pieces': None}, 'unavailable'),
        ({'version': 1, 'pieces': [piece('a', HELD, 'soon')]}, 'unavailable'),
        ({'version': 1, 'pieces': [piece('a', HELD, float('nan'))]}, 'unavailable'),
        ({'version': 1, 'pieces': [piece('a', HELD, HELD)]}, 'unavailable'),
        ({'version': 1, 'pieces': [{'key': 'a', 'start': HELD, 'end': FINISH}]}, 'unavailable'),
        ({'version': 1, 'gone': True}, 'gone'),
        ({'version': 1, 'too_many': True}, 'too_many'),
        ({'version': 1, 'pieces': []}, 'hole'),
    ],
)
async def test_without_a_whole_answer_the_record_waits(monkeypatch, workerd, outcomes, reply, outcome):
    if reply is None:
        monkeypatch.setattr(go_session, '_call', lambda *_, **__: None)  # A workerd without the route.
    workerd.reply = reply
    assert not await settled(workerd)
    assert outcomes[-1] == outcome


async def test_no_answer_does_not_restart_the_two_hours(workerd):
    pending = waiting()
    await attempt(pending, now=ACCEPTED)
    workerd.reply = go_session.GoAdmissionUnavailable('down')
    assert not await attempt(pending, now=ACCEPTED + HOURS)
    workerd.reply = None
    assert await attempt(pending, now=READY)


@pytest.mark.parametrize(
    'held, outcome',
    [
        ([piece('a', HELD, HELD + 30)], 'hole'),  # Nobody holds the last 20 s.
        ([piece('b', HELD + 30, FINISH)], 'hole'),
        ([piece('a', HELD, HELD + 20), piece('b', HELD + 30, FINISH)], 'hole'),
        ([piece('a', HELD, FINISH - 0.2)], 'hole'),
        # Two pieces of the same audio do not make up for audio nobody holds.
        ([piece('a', HELD, HELD + 20), piece('b', HELD + 10, HELD + 30), piece('c', HELD + 35, FINISH)], 'hole'),
        # Gaps add up until an overlap pays them back.
        ([piece('a', HELD + 0.6, HELD + 30), piece('b', HELD + 30.6, FINISH)], 'hole'),
        ([piece(str(i), HELD + i, HELD + i + 0.5) for i in range(1, 50)] + [piece('z', FINISH, FINISH + 1)], 'hole'),
        ([piece('a', HELD - 0.2, FINISH)], 'overlap'),
        ([*TAIL, piece('c', START + 10, START + 20)], 'overlap'),
        ([*TAIL, piece('c', START - 50, START + 20)], 'overlap'),
    ],
)
async def test_the_pieces_must_cover_the_tail_and_nothing_python_holds(monkeypatch, workerd, outcomes, held, outcome):
    seconds = Mock()
    monkeypatch.setattr(go_tail, 'SECONDS', seconds)
    workerd.held = held
    assert not await settled(workerd)
    assert outcomes == ['recent', outcome]
    seconds.labels.assert_not_called()  # Only an admitted record counts.


@pytest.mark.parametrize(
    'held, seconds, gaps',
    [
        ([piece('a', HELD - 0.1, HELD + 30), piece('b', HELD + 29, FINISH)], 50, 0),
        ([piece('a', HELD + 1, HELD + 30), piece('b', HELD + 30, FINISH - 0.1)], 48.9, 1),
        ([piece('a', HELD + 0.4, HELD + 30), piece('b', HELD + 30.5, FINISH)], 49.1, 0.9),
        # In an unbroken row a file that starts late is followed by one that starts early.
        ([piece('a', HELD + 1, HELD + 20), piece('b', HELD + 19, HELD + 30), piece('c', HELD + 31, FINISH)], 48, 2),
        ([piece('a', HELD, FINISH), piece('b', HELD + 10, HELD + 20)], 50, 0),
    ],
)
async def test_whole_second_file_clocks_do_not_hold_the_record(monkeypatch, workerd, held, seconds, gaps):
    counted = Counter()
    monkeypatch.setattr(
        go_tail, 'SECONDS', Mock(labels=lambda state: Mock(inc=lambda value: counted.update({state: value})))
    )
    workerd.held = held
    assert await settled(workerd)
    # Audio that two pieces hold, or Python too, counts once. What nobody holds is counted apart.
    assert counted.pop('gap', 0) == pytest.approx(gaps)
    assert sum(counted.values()) == pytest.approx(seconds)


async def test_a_refused_comparison_is_not_repeated_until_something_changes(workerd, outcomes):
    decoded = []

    class Units(list):
        def __iter__(self):
            decoded.append(1)
            return super().__iter__()

    pending, units = waiting(), Units([(START, 100.0, [])])
    workerd.held = [piece('a', HELD - 5, FINISH)]
    await attempt(pending, now=ACCEPTED, units=units)
    for hour in range(4):
        assert not await attempt(pending, now=READY + hour * HOURS, units=units)
    assert outcomes == ['recent'] + ['overlap'] * 4 and len(decoded) == 1
    # Other audio, or other code to decode it with.
    assert not await attempt(pending, now=READY + 4 * HOURS, units=units, proof='other')
    assert len(decoded) == 2
    workerd.held = TAIL
    assert not await attempt(pending, now=READY + 4 * HOURS, units=units, proof='other')
    assert await attempt(pending, now=READY + 6 * HOURS, units=units, proof='other')


async def test_a_record_whose_audio_cannot_be_told_apart_waits(workerd):
    pending = waiting()
    assert not await attempt(pending, now=READY, proof=None)
    assert not workerd.asked and 'record_go_tail' not in pending


async def test_audio_between_two_python_units_is_no_overlap(workerd):
    workerd.held.append(piece('c', START + 40, START + 60))
    units = ((START, 40.0, []), (START + 60, 40.0, []))
    assert await settled(workerd, units=units)
    for start, end in ((START + 39, START + 60), (START + 40, START + 61)):
        workerd.held[-1] = piece('c', start, end)
        assert not await settled(workerd, units=units)


async def test_a_new_piece_starts_the_two_hours_again(workerd, outcomes):
    pending = waiting()
    await attempt(pending, now=ACCEPTED)
    workerd.held.append(piece('c', FINISH - 5, FINISH))
    assert not await attempt(pending, now=READY - 60)
    assert not await attempt(pending, now=READY + HOURS)
    assert await attempt(pending, now=READY - 60 + 2 * HOURS)
    # Its words may land in between. That is progress, not a new piece.
    workerd.held[2] = piece('c', FINISH - 5, FINISH, 'working')
    assert not await attempt(pending, now=READY + 3 * HOURS)
    workerd.held[2] = piece('c', FINISH - 5, FINISH)
    assert await attempt(pending, now=READY + 3 * HOURS + 1)
    assert outcomes == ['recent', 'recent', 'recent', 'handled', 'working', 'handled']


@pytest.mark.parametrize(
    'changed',
    [
        piece('b', HELD + 30.05, FINISH),
        piece('b', HELD + 30, FINISH + 0.05),
        piece('c', HELD + 30, FINISH),
    ],
)
async def test_a_longer_or_replaced_piece_starts_them_again_too(workerd, outcomes, changed):
    pending = waiting()
    await attempt(pending, now=ACCEPTED)
    workerd.held[1] = changed
    assert not await attempt(pending, now=READY)
    assert await attempt(pending, now=READY + 2 * HOURS)
    assert outcomes == ['recent', 'recent', 'handled']


async def test_the_tail_ends_at_the_later_of_the_two_finishes(workerd, outcomes):
    """The end stored with the waiting record may be past the one on the conversation."""
    pending = waiting(record_snapshot=row(finished_at=at(FINISH + 20)))
    await attempt(pending, now=ACCEPTED)
    assert not await attempt(pending, now=READY)
    workerd.held.append(piece('c', FINISH, FINISH + 20))
    await attempt(pending, now=READY)
    assert await attempt(pending, now=READY + 2 * HOURS)
    assert outcomes == ['recent', 'hole', 'recent', 'handled']


@pytest.mark.parametrize('field', ['finished_at', 'go_batch_last_accepted_at'])
async def test_the_two_hours_also_count_from_the_end_and_the_last_accepted_audio(workerd, field):
    pending, current = waiting(), row(**{field: at(READY)})
    workerd.held[1] = piece('b', HELD + 30, READY if field == 'finished_at' else FINISH)
    pending['record_go_tail'] = {'digest': go_tail._digest(dict(map(go_tail._piece, workerd.held))), 'since': 0}
    assert not await attempt(pending, now=READY + 2 * HOURS - 1, current=current)
    assert await attempt(pending, now=READY + 2 * HOURS, current=current)


@pytest.mark.parametrize(
    'since, current',
    [
        ('', row()),  # Older than the release.
        ('off', row()),
        ('0', row()),
        ('-1', row()),
        ('nan', row()),
        ('inf', row()),
        ('on', row()),
        (str(START + 1), row()),  # An older recording.
        (str(START), row(started_at=None)),
        (str(START), row(finished_at=None)),
        (str(START), row(finished_at=at(READY + 1))),
        (str(START), row(go_batch_last_accepted_at=None)),  # Go never took audio of it.
    ],
)
async def test_other_records_wait_as_before_without_a_question(monkeypatch, workerd, outcomes, since, current):
    monkeypatch.setenv('RECORD_GO_TAIL_SINCE', since)
    pending = waiting()
    pending['record_snapshot']['finished_at'] = current['finished_at']
    assert not await attempt(pending, now=READY, current=current)
    assert not workerd.asked and not outcomes and 'record_go_tail' not in pending


@pytest.mark.parametrize(
    'value, since',
    [
        (None, RECORD_GO_TAIL_FROM),
        (' ', RECORD_GO_TAIL_FROM),
        ('1798000000', 1798000000),
        ('off', None),
        ('false', None),
    ],
)
def test_the_switch(monkeypatch, value, since):
    monkeypatch.delenv('RECORD_GO_TAIL_SINCE', raising=False)
    if value is not None:
        monkeypatch.setenv('RECORD_GO_TAIL_SINCE', value)
    assert record_go_tail_since() == since


async def test_only_a_missing_tail_is_excused(workerd):
    tail = go_tail.GoTail(waiting(), row(), ({'timestamp': START},), 'p', now=READY)
    assert not await tail.excuses(ValueError('retained capture unit budget exceeded'))
    assert not workerd.asked


async def test_a_long_or_crowded_recording_is_asked_about_in_parts(workerd):
    count = 1500
    finish = HELD + count * 60
    workerd.held = [piece(str(i), HELD + i * 60, HELD + (i + 1) * 60) for i in range(count)]
    current = row(finished_at=at(finish), go_batch_last_accepted_at=at(finish))
    pending = waiting()
    assert not await attempt(pending, now=finish, current=current)
    assert await attempt(pending, now=finish + 2 * HOURS, current=current)
    assert len(workerd.asked) < 2 * go_tail.MAX_QUESTIONS


async def test_a_piece_that_changes_between_two_questions_waits(workerd, outcomes, monkeypatch):
    replies = [
        {'version': 1, 'too_many': True},
        {'version': 1, 'pieces': [piece('a', HELD - 50, FINISH)]},
        {'version': 1, 'pieces': [piece('a', HELD - 50, FINISH, 'silence')]},
    ]
    monkeypatch.setattr(go_session, '_call', lambda *_, **__: replies.pop(0))
    assert not await attempt(waiting(), now=READY)
    assert outcomes == ['working'] and not replies


CARD = {
    'id': 'record',
    'record_lane_owner': 'batch_live_v1',
    'language': 'en',
    'private_cloud_sync_enabled': True,
    'status': 'completed',
    'data_protection_level': 'standard',
    'transcript_segments': [],
    'record_audio_closed': True,
}


def admission_chunk():
    return {
        'path': 'raw-live/owner/record/pack.bin',
        'generation': 7,
        'metageneration': 1,
        'timestamp': START,
        'size': 64,
        'raw_offset_samples': 0,
        'span': {'sample_rate': 16000, 'samples': 1_600_000},
    }


@pytest.fixture
def admission(monkeypatch, workerd):
    """admit_recording and the drain over a card whose end Go has moved."""
    monkeypatch.setenv('BATCH_HELD_DEAD_LETTER_ENABLED', 'false')
    monkeypatch.setenv('BATCH_PIPELINE_RECORD_PROTOCOL_READY', 'true')
    monkeypatch.setenv('OMI_BACKEND_RELEASE_SHA', 'e' * 40)
    store = MemoryStore()
    current = {**CARD, **row(finished_at=at(HELD))}
    register_recording('owner', current, store=store, now=START)
    _, segment = record_identity('owner', 'record')
    current['finished_at'] = at(FINISH)
    store.client = Mock()
    store.client.collection.return_value = store.client.document.return_value = store.client
    store.client.get.return_value.to_dict.side_effect = lambda: copy.deepcopy(current)
    monkeypatch.setattr(live, 'create_storage_client', Mock())
    monkeypatch.setattr(live, 'create_artifact_store', Mock())
    monkeypatch.setattr(live, 'authorize_record_language', AsyncMock(return_value=(None, False)))
    monkeypatch.setattr(live, 'native_finish_route', Mock(return_value=None))
    monkeypatch.setattr(live, 'list_audio_chunks', lambda *_, **__: [admission_chunk()])
    walks, routed = [], AsyncMock(return_value={'outcome': 'go'})
    monkeypatch.setattr(
        live, 'retained_record_units', lambda *_, **__: walks.append(1) or (unit for unit in [(START, 100.0, [])])
    )
    monkeypatch.setattr(live, '_native_record_cohort_contains', AsyncMock(return_value=True))
    monkeypatch.setattr(live.go_native_record, 'route', routed)
    return store, segment, walks, routed


@pytest.mark.parametrize('read_cut', ['on', 'off'])
async def test_the_drain_admits_the_record_after_two_quiet_hours(monkeypatch, admission, read_cut):
    monkeypatch.setenv('RECORD_READ_CUT_ENABLED', read_cut)
    store, segment, walks, routed = admission
    clock = [ACCEPTED]
    monkeypatch.setattr(live.time, 'time', lambda: clock[0])
    while clock[0] < READY:
        await live.drain_recordings(store)
        job = store.rows['jobs', segment]
        assert job['state'] == 'record_pending' and job['record_go_tail']['since'] == ACCEPTED
        clock[0] = job['available_at']
    # Until then no download is added: none, or three without the read cut.
    assert len(walks) == (0 if read_cut == 'on' else 3)
    assert not routed.await_count
    await live.drain_recordings(store)
    assert routed.await_count == 1
    assert [unit[:2] for unit in routed.await_args.args[3]] == [(START, 100.0)]


@pytest.mark.parametrize('read_cut', ['on', 'off'])
@pytest.mark.parametrize(
    'held, outcome', [([piece('a', HELD - 5, FINISH)], 'overlap'), ([piece('a', HELD + 5, FINISH)], 'hole')]
)
async def test_the_drain_compares_the_pieces_with_the_decoded_audio_once(
    monkeypatch, admission, workerd, outcomes, held, outcome, read_cut
):
    """The object's clock is enough to start decoding, but not to admit the record."""
    monkeypatch.setenv('RECORD_READ_CUT_ENABLED', read_cut)
    workerd.held = held
    store, segment, walks, routed = admission
    clock = [ACCEPTED]
    monkeypatch.setattr(live.time, 'time', lambda: clock[0])
    while clock[0] < READY + 24 * HOURS:
        if len(outcomes) == 50 and read_cut == 'on':
            monkeypatch.setenv('OMI_BACKEND_RELEASE_SHA', 'f' * 40)  # A deploy is no reason to compare again.
        await live.drain_recordings(store)
        clock[0] = store.rows['jobs', segment]['available_at']
    # A day of retries costs one download more than without the question.
    assert len(walks) == (1 if read_cut == 'on' else 4)
    assert set(outcomes) == {'recent', outcome} and outcomes.count(outcome) > 90
    assert store.rows['jobs', segment]['state'] == 'record_pending' and not routed.await_count


@pytest.mark.parametrize('changed', ['audio', 'conversation end', 'stored end'])
async def test_the_drain_compares_again_once_the_audio_or_an_end_changes(
    monkeypatch, admission, workerd, outcomes, changed
):
    workerd.held = [piece('a', HELD + 5, FINISH + 5)]
    store, segment, walks, routed = admission
    clock = [ACCEPTED]
    monkeypatch.setattr(live.time, 'time', lambda: clock[0])

    async def attempts(hours):
        until = clock[0] + hours * HOURS
        while clock[0] < until:
            await live.drain_recordings(store)
            clock[0] = store.rows['jobs', segment]['available_at']

    await attempts(6)
    assert len(walks) == 1 and outcomes[-1] == 'hole'
    if changed == 'audio':
        monkeypatch.setattr(live, 'list_audio_chunks', lambda *_, **__: [{**admission_chunk(), 'generation': 8}])
    elif changed == 'conversation end':
        store.client.get.return_value.to_dict.side_effect = lambda: {**CARD, **row(finished_at=at(FINISH + 1))}
    else:
        store.rows['jobs', segment]['record_snapshot']['finished_at'] = at(FINISH + 2)
    await attempts(6)
    assert len(walks) == 2 and not routed.await_count


async def test_the_question_does_not_occupy_the_database_threads(workerd, monkeypatch):
    used = []

    async def run_blocking(executor, call, *args):
        used.append(executor)
        return call(*args)

    monkeypatch.setattr(go_tail, 'run_blocking', run_blocking)
    await attempt(waiting(), now=READY)
    assert used == [sync_executor]


async def test_the_drain_keeps_waiting_with_the_switch_off(monkeypatch, admission, workerd):
    monkeypatch.setenv('RECORD_GO_TAIL_SINCE', 'off')
    store, segment, _, routed = admission
    monkeypatch.setattr(live.time, 'time', lambda: READY + 100 * HOURS)
    await live.drain_recordings(store)
    assert store.rows['jobs', segment]['state'] == 'record_pending'
    assert 'record_go_tail' not in store.rows['jobs', segment]
    assert not workerd.asked and not routed.await_count
