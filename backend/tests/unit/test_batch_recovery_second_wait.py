"""A held unit whose second recognizer could not be asked waits for it, and the first one is never asked again."""

import copy

import httpx
import pytest

from config.batch_pipeline import HELD_DEAD_LETTER_SECONDS
from config.policy import resolve_stage_policy
from database import batch_provider_dispatch
from database.batch_pipeline_projection_protocol import ProjectionBlocked
from database.batch_pipeline_quarantine_recovery import first_answer
from database.batch_pipeline_recognizer_receipts import record_sent
from tests.unit.test_batch_pipeline_quarantine_recovery import (  # noqa: F401 (fixtures)
    _wake_env,
    legacy_dependencies,
    row,
    setup,
)
from tests.unit.test_batch_recovery_dispatch_check import (  # noqa: F401 (fixtures)
    CARD,
    MARKS,
    WORDS,
    blocked,
    live,
    recover,
)
from utils.batch_pipeline import merge, quarantine_recovery
from utils.batch_pipeline.input_retention import STAGING_BUCKET
from utils.batch_pipeline.recovery_second_wait import SECOND_WAITS

FIRST, SECOND = ['velma-2-stt-batch'], ['files', 'transcriptions']
DWELL = quarantine_recovery.MISSING_RESULT_DWELL_SECONDS
OWNER = 'synthetic-owner'


class Clock:
    now = 1000.0

    def __call__(self):
        return self.now


@pytest.fixture(params=['guarded', 'ordinary'])
def unit(request, live, monkeypatch):
    """The first recognizer hears nothing. ``ordinary``: a unit whose language is no question."""
    client, artifacts, recovery, world = live
    world.utterances, world.guarded = [], request.param == 'guarded'
    if not world.guarded:
        row(client)['worker_failure'] = {'stage': 'inference', 'reason': 'empty_asr'}
        row(client)['stt_route'] = {}
    world.clock = recovery.clock = Clock()
    world.paid = []
    monkeypatch.setattr(
        quarantine_recovery, 'record_accepted', lambda owner, provider, seconds: world.paid.append(provider)
    )
    before = {name: SECOND_WAITS.labels(name)._value.get() for name in ('waiting', 'returned', 'finished', 'failed')}
    world.counted = lambda: {
        name: moved for name, was in before.items() if (moved := SECOND_WAITS.labels(name)._value.get() - was)
    }
    return client, artifacts, recovery, world


@pytest.fixture
def silent(monkeypatch, unit):
    """``silent(since, until)``: the recordings' database gives no answer in that time."""
    world, check = unit[-1], batch_provider_dispatch.check_dispatch

    def between(since, until):
        def asked(*args, **kwargs):
            if since <= world.clock.now < until:
                raise TimeoutError('synthetic')
            return check(*args, **kwargs)

        monkeypatch.setattr(batch_provider_dispatch, 'check_dispatch', asked)

    return between


def silent_after_the_first(silent, world, seconds):
    """The first recognizer is asked and answers. Then the database is gone for ``seconds``."""

    def gone():
        silent(world.clock.now, world.clock.now + seconds)

    world.on_modulate = gone


def saved(client):
    return row(client)['recovery']['first_answer']['outcome']


@pytest.mark.parametrize('driver', ['async', 'sync'])
@pytest.mark.parametrize('minutes', [1, 15])
def test_the_second_is_asked_when_the_database_answers_again(unit, silent, monkeypatch, minutes, driver):
    """With the real pauses between the tries, as the sweep and the queue make them."""
    client, artifacts, recovery, world = unit
    module, enqueue = _wake_env(monkeypatch)
    monkeypatch.setattr(module.random, 'uniform', lambda low, high: high)
    silent_after_the_first(silent, world, minutes * 60)
    began, outcomes = world.clock.now, []
    while not outcomes or outcomes[-1] == 'held':
        assert recovery.dispatch('bad', OWNER) == 'queued'
        outcomes.append(recover(recovery, driver))
        recovery.delivered('bad', outcomes[-1], enqueue.call_args.args[2])
        if outcomes[-1] == 'held':
            assert row(client)['recovery_state'] == 'prepared' and saved(client) == 'empty'
            assert world.posts == FIRST and 'held_deadline_at' not in row(client)
            world.clock.now = row(client)['recovery_wake']['wake_until'] + 1
    assert outcomes[-1] == 'recovered' and world.clock.now - began <= minutes * 60 + 16 * 60
    assert world.posts == FIRST + SECOND and sorted(world.paid) == ['modulate', 'soniox']
    receipts = row(client)['recovery']['recognizers']
    assert receipts['modulate']['outcome'] == 'empty' and receipts['soniox']['outcome'] == 'words'
    assert world.counted() == {'waiting': 1, 'returned': 1, 'finished': 1}


def test_a_talk_deleted_during_the_wait_is_never_sent_to_the_second(unit, silent):
    client, artifacts, recovery, world = unit
    silent_after_the_first(silent, world, 60)
    assert recover(recovery) == 'held'
    world.card.update(MARKS['purge'][0])
    world.clock.now += 120
    artifacts.fetch_audio.reset_mock()
    assert recover(recovery) == 'failed_held'
    artifacts.fetch_audio.assert_not_called()
    assert world.posts == FIRST and world.paid == ['modulate']
    assert row(client)['held_deadline_at'] == world.clock.now + HELD_DEAD_LETTER_SECONDS
    assert merge._passed_by_siblings(row(client))


def test_a_talk_deleted_while_the_audio_is_fetched_again_is_not_sent_either(unit, silent):
    client, artifacts, recovery, world = unit
    silent_after_the_first(silent, world, 60)
    assert recover(recovery) == 'held'
    world.clock.now += 120
    audio = artifacts.fetch_audio.return_value
    artifacts.fetch_audio.side_effect = lambda *a, **kw: world.card.update(MARKS['purge'][0]) or audio
    assert recover(recovery) == 'failed_held'
    assert world.posts == FIRST and row(client)['recovery']['recognizers']['modulate']['outcome'] == 'empty'


class Killed(BaseException):
    """The process is gone: no handler of the attempt runs."""


DEATHS = {
    'before the second is claimed': 'second_allowed',
    'after the claim, before the check': 'check',
    'after the refusal, before the unit goes back': 'refusal',
}


def die(monkeypatch, recovery, silent, world, where):
    def killed(*_, **__):
        raise Killed

    if where == 'refusal':
        silent_after_the_first(silent, world, 60)
        monkeypatch.setattr(recovery.protocol, 'refuse_send', killed)
    elif where == 'check':
        world.on_modulate = lambda: monkeypatch.setattr(batch_provider_dispatch, 'check_dispatch', killed)
    else:
        monkeypatch.setattr(recovery, '_second_allowed', killed)


@pytest.mark.parametrize('death', DEATHS)
def test_a_process_that_dies_before_the_second_leaves_a_unit_that_still_asks_it(unit, silent, death):
    client, _, recovery, world = unit
    with pytest.MonkeyPatch.context() as patch:
        die(patch, recovery, silent, world, DEATHS[death])
        with pytest.raises(Killed):
            recover(recovery, 'sync')
    world.on_modulate = lambda: None
    token = row(client)['recovery']['token']
    assert row(client)['recovery_state'] == 'running' and world.posts == FIRST
    world.clock.now += DWELL
    assert recover(recovery) == 'held' and row(client)['recovery_state'] == 'running', 'it may still be alive'
    world.clock.now += 1
    assert recover(recovery) == 'held' and saved(client) == 'empty'
    assert row(client)['recovery']['token'] != token, 'the lost process can write nothing any more'
    assert recover(recovery) == 'recovered'
    assert world.posts == FIRST + SECOND and world.paid.count('soniox') == 1
    assert world.counted() == {'waiting': 1, 'returned': 1, 'finished': 1}


def test_a_second_request_that_may_have_left_is_never_repeated(unit):
    """The process dies while the second recognizer has the audio. That cannot be told from a paid answer."""
    client, _, recovery, world = unit

    def killed():
        raise Killed

    world.on_create = killed
    with pytest.raises(Killed):
        recover(recovery, 'sync')
    world.on_create = lambda: None
    assert row(client)['recovery']['recognizers']['soniox']['sent'] is True
    world.clock.now += DWELL + 1
    assert recover(recovery) == 'held' and row(client)['recovery_state'] == 'failed_held'
    assert row(client)['recovery']['failure']['reason'] == 'abandoned_running'
    assert recover(recovery) == 'held' and world.posts == FIRST + SECOND


def test_a_send_that_cannot_be_recorded_does_not_leave(unit):
    client, _, recovery, world = unit

    def unwritten(*_):
        raise TimeoutError('synthetic')

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(quarantine_recovery, 'record_sent', unwritten)
        assert recover(recovery) == 'held'
    assert world.posts == FIRST + ['files'] and saved(client) == 'empty'
    assert recover(recovery) == 'recovered'
    assert world.posts == FIRST + ['files'] + SECOND and sorted(world.paid) == ['modulate', 'soniox']


def test_several_silences_in_a_row_ask_nobody_twice(unit, silent):
    client, artifacts, recovery, world = unit
    silent_after_the_first(silent, world, 60)
    assert recover(recovery) == 'held'
    audio = artifacts.fetch_audio.return_value
    for _ in range(3):
        world.clock.now += 1800
        artifacts.fetch_audio.side_effect = lambda *a, **kw: silent(world.clock.now, world.clock.now + 60) or audio
        assert recover(recovery) == 'held' and saved(client) == 'empty' and world.posts == FIRST
    artifacts.fetch_audio.side_effect = None
    world.clock.now += 1800
    assert recover(recovery) == 'recovered' and world.posts == FIRST + SECOND
    assert world.counted() == {'waiting': 4, 'returned': 4, 'finished': 1}


def test_a_wait_without_minutes_left_goes_on(unit, silent):
    """Had the allowance ended the first pass, the unit would be held for good. A wait must not end like that."""
    client, _, recovery, world = unit
    silent_after_the_first(silent, world, 60)
    assert recover(recovery) == 'held'
    world.clock.now += 120
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(recovery, '_second_allowed', lambda *_: False)
        assert recover(recovery) == 'held' and saved(client) == 'empty'
    assert recover(recovery) == 'recovered' and world.posts == FIRST + SECOND


@pytest.mark.parametrize('unit', ['guarded'], indirect=True)
@pytest.mark.parametrize('mark', ['overlap', 'unknown', 'broken_link'])
def test_deleted_time_beside_the_unit_makes_it_wait_too(unit, mark):
    client, _, recovery, world = unit
    world.on_modulate = lambda: world.card.update(MARKS[mark][0])
    assert recover(recovery) == 'held' and world.posts == FIRST
    assert saved(client) == 'empty' and merge._passed_by_siblings(row(client)) is (mark != 'broken_link')
    for key in MARKS[mark][0]:
        del world.card[key]
    assert recover(recovery) == 'recovered' and world.posts == FIRST + SECOND


@pytest.mark.parametrize('unit', ['guarded'], indirect=True)
@pytest.mark.parametrize('first', ['error', 'words'])
def test_another_first_answer_is_kept_as_well(unit, silent, first, legacy_dependencies, monkeypatch):
    client, _, recovery, world = unit

    def answer():
        silent(world.clock.now, world.clock.now + 60)
        return httpx.Response(400) if first == 'error' else None

    world.on_modulate = answer
    if first == 'words':
        world.utterances = WORDS
        monkeypatch.setattr(legacy_dependencies[1], 'offline_pcm_speech_segments', lambda _: [])
    assert recover(recovery) == 'held' and saved(client) == first
    count = row(client)['recovery']['first_answer']['word_count']
    world.clock.now += 120
    recover(recovery)
    assert world.posts == FIRST + SECOND
    receipt = row(client)['recovery']['recognizers']['modulate']
    assert (receipt['outcome'], receipt['word_count']) == (first, count)


def test_an_answered_intent_is_no_unattempted_one(unit, silent):
    """No other path may take it for a unit that nobody was asked about."""
    from database import batch_pipeline_quarantine_recovery as store

    client, _, recovery, world = unit
    silent_after_the_first(silent, world, 60)
    assert recover(recovery) == 'held'
    staged = {'audio_uri': f'gs://{STAGING_BUCKET}/synthetic', 'enqueued_at': world.clock.now}
    job, token = {**row(client), 'quarantine_reason': 'worker_failed', **staged}, row(client)['recovery']['token']
    unasked = {**job, 'recovery': {key: value for key, value in job['recovery'].items() if key != 'first_answer'}}
    kind = store.language_recovery_unattempted if world.guarded else store.empty_asr_recovery_unattempted
    assert kind(unasked, world.clock.now) and not kind(job, world.clock.now)
    for refused in ({'local_silence': True}, {'operator_paid_attempt': True}, {'provider': 'legacy_sync'}):
        with pytest.raises(ValueError):
            recovery.protocol.start('bad', token, world.clock.now, **{'provider': 'modulate', **refused})
    assert row(client)['recovery_state'] == 'prepared' and saved(client) == 'empty'


def answers(world, monkeypatch, vad, first, second):
    """What each recognizer says from now on."""
    world.on_modulate = lambda: httpx.Response(400) if first == 'error' else None
    world.utterances = WORDS if first == 'words' else []
    if first == 'words':
        monkeypatch.setattr(vad, 'offline_pcm_speech_segments', lambda _: [])
    world.on_create = lambda: httpx.Response(400) if second == 'error' else None
    if second == 'empty':
        world.transcript = {**world.transcript, 'text': '', 'tokens': []}


@pytest.mark.parametrize('second', ['words', 'empty', 'error'])
@pytest.mark.parametrize('first', ['empty', 'error', 'words'])
def test_a_wait_ends_as_the_same_attempt_without_one(unit, silent, first, second, legacy_dependencies, monkeypatch):
    client, artifacts, recovery, world = unit
    if first == 'words' and not world.guarded:
        pytest.skip('sound without speech closes such a unit before any recognizer')
    answers(world, monkeypatch, legacy_dependencies[1], first, second)
    untouched, ends = copy.deepcopy(client.rows), []
    for waits in (False, True):
        client.rows.clear()
        client.rows.update(copy.deepcopy(untouched))
        world.card, before, asked = client.rows[CARD], world.counted(), len(world.posts)
        paid = len(world.paid)
        artifacts.persist_recovery_result.reset_mock()
        if waits:
            said = world.on_modulate
            world.on_modulate = lambda: silent(world.clock.now, world.clock.now + 60) or said()
            assert recover(recovery) == 'held' and saved(client) == first
            world.clock.now += 120
        outcome, job = recover(recovery), row(client)
        ending = 'failed' if outcome == 'failed_held' else 'finished'
        counted = world.counted()
        assert counted == ({**before, 'waiting': 1, 'returned': 1, ending: 1} if waits else before)
        payload = artifacts.persist_recovery_result.call_args
        receipts = {name: receipt['outcome'] for name, receipt in job['recovery']['recognizers'].items()}
        kept = {key: job.get(key) for key in ('state', 'recovery_state', 'terminal_disposition', 'quarantine_reason')}
        failure = job['recovery'].get('failure')
        ends.append((outcome, kept, failure, receipts, payload and payload.args[1], world.posts[asked:]))
        ends[-1] += (world.paid[paid:],)
    assert ends[0] == ends[1]
    assert ends[0][3] == {'modulate': first, 'soniox': second}


def test_a_wait_outlives_switches_turned_off_and_a_later_local_close(unit, silent, monkeypatch):
    client, _, recovery, world = unit
    monkeypatch.setenv('BATCH_PIPELINE_EMPTY_ASR_SAFETY_NET_ENABLED', 'true')
    policy = resolve_stage_policy(OWNER, 'recovery').to_dict()
    row(client)['policy_parts'] = {'recovery': {**policy, 'speech_empty_multilingual': False}}
    silent_after_the_first(silent, world, 60)
    assert recover(recovery) == 'held'
    world.clock.now += 120
    for name in ('EMPTY_ASR_SAFETY_NET', 'EMPTY_ASR_DISPOSITION', 'SPEECH_EMPTY_MULTILINGUAL'):
        monkeypatch.setenv(f'BATCH_PIPELINE_{name}_ENABLED', 'false')
    monkeypatch.setattr(quarantine_recovery, 'local_close_payload', lambda *_: pytest.fail('nothing is left to close'))
    assert recover(recovery) == 'recovered' and world.posts == FIRST + SECOND


def test_a_second_that_failed_and_may_be_paid_ends_the_attempt(unit):
    client, _, recovery, world = unit
    world.on_create = lambda: world.card.update(MARKS['broken_link'][0]) or httpx.Response(503)
    assert recover(recovery) == 'failed_held'
    assert row(client)['recovery']['recognizers']['soniox']['outcome'] == 'error'
    assert world.counted() == {}


def test_a_first_that_was_stopped_is_no_wait_for_the_second(unit):
    client, artifacts, recovery, world = unit
    audio = artifacts.fetch_audio.return_value
    artifacts.fetch_audio.side_effect = lambda *a, **kw: world.card.update(MARKS['broken_link'][0]) or audio
    assert recover(recovery) == 'held' and world.posts == [] and world.counted() == {}


def test_a_late_report_of_a_lost_process_does_not_end_an_answered_attempt(unit, silent):
    client, _, recovery, world = unit
    with pytest.MonkeyPatch.context() as patch:
        die(patch, recovery, silent, world, 'second_allowed')
        with pytest.raises(Killed):
            recover(recovery, 'sync')
    marker = row(client)['recovery']
    lost = {'failure': {'stage': 'provider', 'reason': 'abandoned_running'}, 'started_at': marker['started_at']}
    assert not recovery.protocol.settle('bad', marker['token'], world.clock.now + DWELL + 1, **lost)
    assert row(client)['recovery_state'] == 'running'


def test_only_the_running_attempt_records_that_its_request_leaves(unit):
    client, _, recovery, world = unit
    seen = []

    def leaves():
        token, store = row(client)['recovery']['token'], recovery.protocol.store
        with pytest.raises(ProjectionBlocked):
            record_sent(store, 'bad', 'another', 'soniox')
        row(client)['recovery_state'] = 'prepared'
        with pytest.raises(ProjectionBlocked):
            record_sent(store, 'bad', token, 'soniox')
        row(client)['recovery_state'] = 'running'
        seen.append(row(client)['recovery']['recognizers']['soniox']['sent'])

    world.on_files = leaves
    assert recover(recovery) == 'recovered' and seen == [False]


@pytest.mark.parametrize('paid', ['paid_state', 'paid_attempt'])
def test_an_attempt_an_operator_paid_for_is_no_answer(paid):
    marker = {'recognizers': {'modulate': {'outcome': 'empty'}}}
    assert first_answer(marker) == {'outcome': 'empty'}
    assert first_answer({**marker, paid: 'reserved'}) is None
    assert first_answer({'recognizers': {'modulate': {'outcome': 'words', 'word_count': 3}}}) is None
