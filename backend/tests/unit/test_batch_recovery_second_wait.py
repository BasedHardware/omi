"""A held unit whose second recognizer could not be asked waits for it, and the first one is never asked again."""

import httpx
import pytest

from config.batch_pipeline import HELD_DEAD_LETTER_SECONDS
from database import batch_provider_dispatch
from tests.unit.test_batch_pipeline_quarantine_recovery import (  # noqa: F401 (fixtures)
    _wake_env,
    legacy_dependencies,
    row,
    setup,
)
from tests.unit.test_batch_recovery_dispatch_check import (  # noqa: F401 (fixtures)
    MARKS,
    WORDS,
    blocked,
    live,
    recover,
)
from utils.batch_pipeline import merge, quarantine_recovery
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
    job, token = row(client), row(client)['recovery']['token']
    assert not store.empty_asr_recovery_unattempted(job, world.clock.now)
    assert not store.language_recovery_unattempted(job, world.clock.now)
    for refused in ({'local_silence': True}, {'operator_paid_attempt': True}, {'provider': 'legacy_sync'}):
        with pytest.raises(ValueError):
            recovery.protocol.start('bad', token, world.clock.now, **{'provider': 'modulate', **refused})
    assert row(client)['recovery_state'] == 'prepared' and saved(client) == 'empty'
