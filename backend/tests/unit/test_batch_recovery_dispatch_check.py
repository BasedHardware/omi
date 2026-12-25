"""Quarantine recovery sends nothing the owner deleted, and asks less often while a unit stays held."""

import asyncio
from dataclasses import asdict
from datetime import datetime, timezone
import io
from types import SimpleNamespace
from unittest.mock import Mock
import wave

import httpx
import pytest
from google.cloud import firestore

from config.batch_pipeline import HELD_DEAD_LETTER_SECONDS
from database import batch_pipeline_privacy, batch_pipeline_shadow_hook, batch_pipeline_store
from database.batch_pipeline_policy import unit_privacy_ids
from database.batch_pipeline_privacy import BatchPrivacyBlocked
from database.batch_pipeline_quarantine_recovery import cancel_fenced_recovery as cancel_fenced
from database.jobstore.postgres_store import PostgresStore
from tests.unit.test_batch_language_recovery import guarded
from tests.unit.test_batch_pipeline_quarantine_recovery import (  # noqa: F401 (fixtures)
    _wake_env,
    legacy_dependencies,
    row,
    setup,
)
from tests.unit.test_soniox_batch import FILE, TRANSCRIPT, TRANSCRIPTION
from utils.batch_pipeline import dispatch_hold, merge, quarantine_recovery, vendor_admission, vendor_route_metrics
from utils.batch_pipeline.contracts import ProjectionBinding
from utils.batch_pipeline.held_terminal import refused_for_good
from utils.stt import allowance_watch, batch_language, pre_recorded, soniox_batch

CARD = ('users', 'synthetic-owner', 'conversations', 'card')
MODULATE, OLD_ROUTE = pre_recorded.modulate_prerecorded_from_bytes, pre_recorded.prerecorded_from_bytes
SONIOX, SONIOX_ASYNC = soniox_batch.transcribe, soniox_batch.transcribe_async
SYNC_CLIENT = httpx.Client
WORDS = [{'text': 'synthetic words', 'start_ms': 1000, 'duration_ms': 900, 'language': 'vi'}]


def at(second):
    return datetime.fromtimestamp(second, timezone.utc)


def cut(start, end):
    return {'conversation_id': 'gone', 'start': at(start), 'end': at(end)}


# The unit is [1, 6).
MARKS = {
    'purge': ({'v3_audio_purge_pending': True}, 'failed_held', 'deleted'),
    'covered': ({'deleted_spans': [cut(0, 60)]}, 'failed_held', 'deleted'),
    'overlap': ({'deleted_spans': [cut(3, 60)]}, 'held', 'span_overlap'),
    'unknown': ({'deleted_spans': [{'start': at(0)}]}, 'held', 'span_unknown'),
    'broken_link': ({'sync_merged_into': 'nowhere'}, 'held', 'unavailable'),
    # The store's own privacy fence refuses this one as well.
    'broken_merge': ({'deleted': True, 'sync_merged_into': 'nowhere'}, 'held', 'unavailable'),
}


@pytest.fixture
def blocked(monkeypatch):
    counted = []
    monkeypatch.setattr(vendor_route_metrics, 'dispatch_blocked', lambda outcome: counted.append(outcome.value))
    return counted


@pytest.fixture
def live(setup, monkeypatch, legacy_dependencies, blocked):
    """A language-guarded unit of a live card, the real vendor clients and a transport that logs every POST."""
    client, _, _, artifacts, _, _, recovery, _ = guarded(setup, monkeypatch, legacy_dependencies)
    monkeypatch.setattr(allowance_watch, 'entitlement', lambda *a, **kw: ('paid_or_trial', None))
    monkeypatch.setenv('STT_PRERECORDED_VENDOR_FAIL_FAST', 'false')
    row(client)['conversation_id'] = 'card'
    client.rows[CARD] = {}
    world = SimpleNamespace(card=client.rows[CARD], posts=[], utterances=WORDS, on_modulate=lambda: None)
    world.on_probe = world.on_files = world.on_create = lambda: None

    def handler(request):
        if request.method == 'POST':
            world.posts.append(request.url.path.rsplit('/', 1)[-1])
        if request.url.path.endswith('velma-2-stt-batch'):
            answer = world.on_modulate()
            return answer or httpx.Response(200, json={'text': '', 'duration_ms': 5000, 'utterances': world.utterances})
        if 'language-detection' in request.url.path:
            world.on_probe()
            return httpx.Response(200, json={'predicted_language_code': 'vi', 'confidence': 0.99})
        if request.url.path.endswith('/transcript'):
            return httpx.Response(200, json=TRANSCRIPT)
        if request.method == 'POST' and request.url.path.endswith('/files'):
            world.on_files()
        if request.method == 'POST' and request.url.path.endswith('/transcriptions'):
            if (answer := world.on_create()) is not None:
                return answer
        created = TRANSCRIPTION if 'transcriptions' in request.url.path else FILE
        return httpx.Response(200, json={'id': created, 'status': 'completed'})

    transport = httpx.MockTransport(handler)
    sync_client = lambda **kwargs: SYNC_CLIENT(**{**kwargs, 'transport': transport})
    monkeypatch.setattr(pre_recorded.httpx, 'Client', sync_client)
    monkeypatch.setattr(pre_recorded, 'modulate_prerecorded_from_bytes', MODULATE)

    async def soniox(*args, **kwargs):
        async with httpx.AsyncClient(transport=transport) as async_client:
            return await SONIOX_ASYNC(*args, **kwargs, client=async_client)

    monkeypatch.setattr(soniox_batch, 'transcribe_async', soniox)
    monkeypatch.setattr(
        soniox_batch, 'transcribe', lambda *a, **kw: SONIOX(*a, **kw, client_factory=sync_client, sleep=lambda _: None)
    )
    return client, artifacts, recovery, world


def recover(recovery, driver='async'):
    if driver == 'sync':
        return recovery.recover('bad', 'synthetic-owner')
    return asyncio.run(recovery.recover_async('bad', 'synthetic-owner'))


def unspent(job):
    return not {'started_at', 'provider', 'recognizers', 'failure'} & set(job.get('recovery') or {})


def test_a_wanted_unit_is_sent_once(live):
    client, _, recovery, world = live
    world.card['deleted_spans'] = [cut(6, 60)]
    assert recover(recovery) == 'recovered'
    assert world.posts == ['velma-2-stt-batch']


@pytest.mark.parametrize('mark', MARKS)
def test_a_refused_unit_is_neither_downloaded_nor_sent(live, blocked, mark):
    client, artifacts, recovery, world = live
    fields, outcome, reason = MARKS[mark]
    world.card.update(fields)
    assert recover(recovery) == outcome
    artifacts.fetch_audio.assert_not_called()
    assert world.posts == [] and blocked == [reason]
    # Under the store's own fence not even the intent could be prepared.
    waiting = 'held' if mark == 'broken_merge' else 'prepared'
    assert row(client)['recovery_state'] == (waiting if outcome == 'held' else outcome)
    assert unspent(row(client))
    # The recording goes on without a piece that is deleted or waits on deleted time.
    assert merge._passed_by_siblings(row(client)) is (mark not in {'broken_link', 'broken_merge'})
    if outcome == 'failed_held':
        assert row(client)['held_deadline_at'] == recovery.clock() + HELD_DEAD_LETTER_SECONDS


def test_a_piece_deleted_without_its_recording_lets_the_others_pass(live, blocked):
    client, artifacts, recovery, world = live
    piece = next(iter(unit_privacy_ids(row(client)) - {'card'}))
    client.rows[(*CARD[:-1], piece)] = {'v3_audio_erased': True}
    assert recover(recovery) == 'failed_held'
    artifacts.fetch_audio.assert_not_called()
    assert world.posts == [] and blocked == ['deleted'] and unspent(row(client))
    assert merge._passed_by_siblings(row(client))


@pytest.mark.parametrize('mark', ['purge', 'covered'])
def test_deleted_audio_is_never_requeued_on_its_own(live, mark):
    client, _, recovery, world = live
    world.card.update(MARKS[mark][0])
    assert recover(recovery) == 'failed_held'
    row(client).update(state='dead', dead_letter_reason='held_expired', held_expired_at=1, merge_pending=True)
    now = recovery.clock()
    assert recovery.protocol.requeue_quarantined('bad', now, dead_before=now) is False
    assert row(client)['state'] == 'dead' and merge._passed_by_siblings(row(client))


def test_audio_moved_to_a_live_card_between_two_reads_is_sent(live, blocked, monkeypatch):
    _, _, recovery, world = live
    check = dispatch_hold.refusal
    world.card['deleted_spans'] = [cut(0, 60)]

    def moved(*args, **kwargs):
        answer = check(*args, **kwargs)
        world.card.pop('deleted_spans', None)
        return answer

    monkeypatch.setattr(dispatch_hold, 'refusal', moved)
    assert recover(recovery) == 'recovered'
    assert world.posts == ['velma-2-stt-batch'] and blocked == []


def test_a_failed_read_after_a_cut_holds_later_pieces_again(live):
    client, _, recovery, world = live
    world.card.update(MARKS['overlap'][0])
    assert recover(recovery) == 'held' and merge._passed_by_siblings(row(client))
    world.card.update(MARKS['broken_link'][0])
    assert recover(recovery) == 'held' and not merge._passed_by_siblings(row(client))


def test_a_unit_from_before_the_clock_mark_is_held_not_ended(live, blocked):
    client, artifacts, recovery, world = live
    del row(client)['capture_clock_reset']
    world.card.update(MARKS['covered'][0])
    assert recover(recovery) == 'held'
    artifacts.fetch_audio.assert_not_called()
    assert world.posts == [] and blocked == ['span_unknown']
    assert row(client)['recovery_state'] == 'prepared' and unspent(row(client))


@pytest.mark.parametrize('driver', ['async', 'sync'])
@pytest.mark.parametrize('mark', MARKS)
def test_a_mark_written_during_the_download_stops_the_request(live, blocked, monkeypatch, mark, driver):
    client, artifacts, recovery, world = live
    burn = Mock()
    monkeypatch.setattr(pre_recorded, 'record_vendor_burn', burn)
    fields, outcome, reason = MARKS[mark]
    audio = artifacts.fetch_audio.return_value
    artifacts.fetch_audio.side_effect = lambda *a, **kw: world.card.update(fields) or audio
    assert recover(recovery, driver) == outcome
    assert world.posts == [] and blocked == [reason]
    burn.assert_not_called()
    assert unspent(row(client))
    if outcome != 'held':
        assert row(client)['recovery_state'] == outcome
        return
    # The owner's audio is still wanted: the same intent runs once the marks allow it.
    token = row(client)['recovery']['token']
    artifacts.fetch_audio.side_effect = None
    for key in fields:
        del world.card[key]
    assert recover(recovery, driver) == 'recovered'
    assert world.posts == ['velma-2-stt-batch']
    assert row(client)['recovery']['token'] == token
    assert not merge._awaits_cut({**row(client), 'state': 'quarantined'})


@pytest.mark.parametrize('driver', ['async', 'sync'])
@pytest.mark.parametrize('mark', MARKS)
def test_a_mark_written_during_the_first_call_stops_the_second_vendor(live, blocked, mark, driver):
    client, _, recovery, world = live
    fields, outcome, reason = MARKS[mark]
    world.utterances, world.on_modulate = [], lambda: world.card.update(fields)
    # Nothing can be written until the broken link is repaired.
    assert recover(recovery, driver) == ('held' if mark == 'broken_merge' else 'failed_held')
    assert world.posts == ['velma-2-stt-batch'] and set(blocked) == {reason}
    if mark == 'broken_merge':
        assert row(client)['recovery_state'] == 'running'
        return
    receipts = row(client)['recovery']['recognizers']
    assert receipts['modulate']['outcome'] == 'empty' and receipts['soniox']['outcome'] == 'refused'
    # The first vendor was paid, and the unit keeps the proof of that.
    assert row(client)['recovery']['started_at']
    assert refused_for_good(row(client)) is (reason == 'deleted')


@pytest.mark.parametrize('mark', ['purge', 'covered', 'overlap', 'broken_link'])
def test_a_late_refusal_never_undoes_a_running_attempt(live, monkeypatch, mark):
    client, _, recovery, world = live
    check = dispatch_hold.refusal

    def stalled(*args, **kwargs):
        # While this delivery reads the marks, another one of the same wake starts the paid call.
        assert recovery.protocol.start('bad', row(client)['recovery']['token'], recovery.clock(), provider='modulate')
        monkeypatch.setattr(dispatch_hold, 'refusal', check)
        world.card.update(MARKS[mark][0])
        return check(*args, **kwargs)

    monkeypatch.setattr(dispatch_hold, 'refusal', stalled)
    recover(recovery)
    assert row(client)['recovery_state'] == 'running' and row(client)['recovery']['started_at']
    assert world.posts == []


def wav(seconds):
    body = io.BytesIO()
    with wave.open(body, 'wb') as out:
        out.setparams((1, 2, 16000, 0, 'NONE', ''))
        out.writeframes(b'\1\0' * round(seconds * 16000))
    return body.getvalue()


@pytest.mark.parametrize(
    'seconds, end, outcome, reason, downloads',
    [
        (5.05, 6, 'held', 'span_overlap', 1),
        (5.0, 6, 'failed_held', 'deleted', 1),
        (5.05, 6.2, 'failed_held', 'deleted', 0),
    ],
)
def test_the_decoded_length_decides_about_a_cut_at_the_declared_end(
    live, blocked, seconds, end, outcome, reason, downloads
):
    client, artifacts, recovery, world = live
    artifacts.fetch_audio.return_value = wav(seconds)
    world.card['deleted_spans'] = [cut(0, end)]
    assert recover(recovery) == outcome
    assert artifacts.fetch_audio.call_count == downloads
    assert world.posts == [] and blocked == [reason] and unspent(row(client))


@pytest.mark.parametrize('seconds, outcome', [(5.05, 'held'), (5.0, 'recovered')])
def test_audio_past_the_declared_end_is_checked_without_an_inspection(live, blocked, monkeypatch, seconds, outcome):
    client, artifacts, recovery, world = live
    del row(client)['worker_failure']
    monkeypatch.setenv('BATCH_PIPELINE_EMPTY_ASR_SAFETY_NET_ENABLED', 'false')
    monkeypatch.setenv('BATCH_PIPELINE_EMPTY_ASR_DISPOSITION_ENABLED', 'false')
    sent = []

    def vendor(item, binding, audio):
        next(vendor_admission.AudioDispatch().sync_auth_flow(None))
        sent.append(audio)
        return {'synthetic': True}

    recovery.stt = vendor
    artifacts.fetch_audio.return_value = wav(seconds)
    world.card['deleted_spans'] = [cut(6, 60)]
    assert recover(recovery) == outcome
    assert len(sent) == (outcome == 'recovered') and blocked == (['span_overlap'] if outcome == 'held' else [])


@pytest.mark.parametrize('seconds, outcome', [(5.0, 'failed_held'), (5.05, 'held')])
def test_a_recognizer_that_never_asks_again_gets_no_deleted_audio(live, seconds, outcome):
    # The self-hosted one has no check inside its request. The declared time is deleted right up to its end.
    client, artifacts, recovery, world = live
    recovery.stt = Mock(return_value={'synthetic': True})
    artifacts.fetch_audio.return_value = wav(seconds)
    world.card['deleted_spans'] = [cut(0, 6)]
    assert recover(recovery) == outcome
    assert artifacts.fetch_audio.called == (outcome == 'held' or seconds == 5.0) and not recovery.stt.called
    assert unspent(row(client))


PROBE, STT = 'velma-2-language-detection-batch', 'velma-2-stt-batch'


@pytest.mark.parametrize(
    'mark, during, posts, outcome',
    [
        (None, None, [PROBE, STT], 'recovered'),
        ('covered', 'download', [], 'failed_held'),
        ('overlap', 'download', [], 'held'),
        ('covered', 'probe', [PROBE], 'failed_held'),
        ('broken_link', 'probe', [PROBE], 'failed_held'),
        ('overlap', 'probe', [PROBE], 'failed_held'),
    ],
)
def test_the_language_probe_of_the_old_route_is_checked_and_paid_once(
    live, blocked, monkeypatch, mark, during, posts, outcome
):
    client, artifacts, recovery, world = live
    del row(client)['worker_failure']
    for name in ('EMPTY_ASR_SAFETY_NET', 'EMPTY_ASR_DISPOSITION', 'SPEECH_EMPTY_MULTILINGUAL'):
        monkeypatch.setenv(f'BATCH_PIPELINE_{name}_ENABLED', 'false')
    monkeypatch.setattr(pre_recorded, 'prerecorded_from_bytes', OLD_ROUTE)
    monkeypatch.setenv('MODULATE_API_KEY', 'synthetic-only-key')
    fallback, burn = Mock(), Mock()
    monkeypatch.setattr(batch_language, '_outage_fallback', fallback)
    monkeypatch.setattr(batch_language, 'record_vendor_burn', burn)
    change = lambda: world.card.update(MARKS[mark][0])
    audio = artifacts.fetch_audio.return_value
    if during == 'download':
        artifacts.fetch_audio.side_effect = lambda *a, **kw: change() or audio
    elif during == 'probe':
        world.on_probe = change
    assert recover(recovery) == outcome
    assert world.posts == posts and blocked == ([MARKS[mark][2]] if mark else [])
    fallback.assert_not_called()
    assert burn.call_count == posts.count(PROBE)
    assert refused_for_good(row(client)) is (mark == 'covered')
    assert unspent(row(client)) is (during == 'download')
    if mark is None:
        return
    # A paid probe ends the attempt. An attempt that sent nothing runs once the marks allow it.
    world.on_probe, artifacts.fetch_audio.side_effect = lambda: None, None
    for key in MARKS[mark][0]:
        del world.card[key]
    assert recover(recovery) == ('recovered' if outcome == 'held' else 'held')
    assert world.posts == (posts + [PROBE, STT] if outcome == 'held' else posts)


@pytest.mark.parametrize('driver', ['async', 'sync'])
@pytest.mark.parametrize('posts', [[], ['files']])
@pytest.mark.parametrize('mark', ['covered', 'overlap', 'unknown', 'broken_link'])
def test_a_refusal_before_any_paid_request_leaves_the_intent_unspent(live, blocked, monkeypatch, mark, posts, driver):
    client, _, recovery, world = live
    fields, outcome, reason = MARKS[mark]

    def breaker_open(service, *_):
        if not posts:
            world.card.update(fields)
        raise vendor_admission.AdmissionRefused('synthetic open breaker')

    # The first vendor gets nothing. The marks appear before the second one's upload, or after it.
    monkeypatch.setattr(vendor_admission, 'before_post', breaker_open)
    world.on_files = lambda: world.card.update(fields)
    assert recover(recovery, driver) == outcome
    assert world.posts == posts and blocked == [reason] and unspent(row(client))
    if outcome == 'failed_held':
        return
    world.on_files = lambda: None
    monkeypatch.setattr(vendor_admission, 'before_post', lambda *_: None)
    for key in fields:
        del world.card[key]
    assert recover(recovery, driver) == 'recovered'
    assert world.posts == posts + [STT]


def turned_away(world, answer, fields):
    """One vendor answer (a status or a transport error), after which the marks change."""

    def reply():
        world.card.update(fields)
        if isinstance(answer, int):
            return httpx.Response(answer, json={'error': 'synthetic'})
        raise answer('synthetic')

    return reply


UNPAID = [401, 402, 403, 429, httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout]
MAYBE_PAID = [500, 503, httpx.ReadTimeout, httpx.RemoteProtocolError]


@pytest.mark.parametrize('driver', ['async', 'sync'])
@pytest.mark.parametrize('answer', UNPAID + MAYBE_PAID)
def test_only_an_answer_that_costs_nothing_leaves_the_intent_unspent(live, blocked, answer, driver):
    client, _, recovery, world = live
    fields = MARKS['broken_link'][0]
    world.on_modulate = turned_away(world, answer, fields)
    unpaid = answer in UNPAID
    assert recover(recovery, driver) == ('held' if unpaid else 'failed_held')
    assert set(world.posts) == {STT} and blocked == ['unavailable'] and unspent(row(client)) is unpaid
    del world.card['sync_merged_into']
    world.on_modulate, sent = lambda: None, len(world.posts)
    assert recover(recovery, driver) == ('recovered' if unpaid else 'held')
    assert world.posts[sent:] == ([STT] if unpaid else [])


@pytest.mark.parametrize('driver', ['async', 'sync'])
@pytest.mark.parametrize('answer, unpaid', [(429, True), (429, False), (httpx.ConnectTimeout, False)])
def test_a_refused_second_vendor_leaves_the_payment_as_the_first_one_did(
    live, blocked, monkeypatch, answer, unpaid, driver
):
    client, _, recovery, world = live
    fields = MARKS['broken_link'][0]
    # The second vendor's own retry is refused. Unpaid: the first vendor got nothing. Paid: it may have worked,
    # and neither the free upload nor an unbilled answer or a lost connection after it takes that back.
    if unpaid:
        breaker = lambda service, *_: (_ for _ in ()).throw(vendor_admission.AdmissionRefused('synthetic'))
        monkeypatch.setattr(vendor_admission, 'before_post', lambda s, *a: breaker(s) if s == 'modulate' else None)
    else:
        world.on_modulate = lambda: httpx.Response(503, json={})
    world.on_create = turned_away(world, answer, fields)
    assert recover(recovery, driver) == ('held' if unpaid else 'failed_held')
    assert world.posts[-2:] == ['files', 'transcriptions'] and unspent(row(client)) is unpaid


def test_a_paid_attempt_stays_paid_when_a_later_free_request_was_the_last(live, blocked):
    client, _, recovery, world = live
    world.on_modulate = lambda: httpx.Response(503, json={})
    world.on_files = lambda: world.card.update(MARKS['broken_link'][0])
    assert recover(recovery) == 'failed_held'
    assert world.posts[-1] == 'files' and row(client)['recovery']['started_at']


def test_a_stale_reader_never_abandons_the_attempt_that_followed(live):
    client, _, recovery, _ = live
    protocol = recovery.protocol
    protocol.prepare('bad', 'synthetic-owner', recovery.clock())
    token = row(client)['recovery']['token']
    first = recovery.clock()
    assert protocol.start('bad', token, first, provider='modulate')
    seen = row(client)['recovery']['started_at']
    refused = dispatch_hold.DispatchBlocked(dispatch_hold.DispatchRefusalReason.UNAVAILABLE)
    protocol.refuse_send('bad', token, first, refused, started=True)
    assert protocol.start('bad', token, first + 2000, provider='modulate')
    failure = {'stage': 'provider', 'reason': 'abandoned_running'}
    assert not protocol.settle('bad', token, first + 2001, failure=failure, started_at=seen)
    assert row(client)['recovery_state'] == 'running'
    assert protocol.settle('bad', token, first + 4000, failure=failure, started_at=first + 2000)
    assert row(client)['recovery_state'] == 'failed_held'


def test_an_abandoned_attempt_is_named_so_the_next_one_survives(live, monkeypatch):
    client, _, recovery, _ = live
    protocol, settle = recovery.protocol, recovery.protocol.settle
    protocol.prepare('bad', 'synthetic-owner', recovery.clock())
    token, first = row(client)['recovery']['token'], recovery.clock()
    assert protocol.start('bad', token, first, provider='modulate')
    later = first + quarantine_recovery.MISSING_RESULT_DWELL_SECONDS + 1

    def another_worker_first(*args, **kwargs):
        refused = dispatch_hold.DispatchBlocked(dispatch_hold.DispatchRefusalReason.UNAVAILABLE)
        protocol.refuse_send('bad', token, later, refused, started=True)
        assert protocol.start('bad', token, later, provider='modulate')
        return settle(*args, **kwargs)

    monkeypatch.setattr(recovery, 'clock', lambda: later)
    monkeypatch.setattr(protocol, 'settle', another_worker_first)
    assert recover(recovery, 'sync') == 'held'
    assert row(client)['recovery_state'] == 'running' and row(client)['recovery']['started_at'] == later


def test_a_check_that_keeps_no_payment_reads_an_unbilled_answer_as_any_other():
    with vendor_admission.attempt('synthetic', dispatch_check=lambda billable: None):
        guard = vendor_admission.AudioDispatch()
    transport = httpx.MockTransport(lambda request: httpx.Response(429))
    with httpx.Client(transport=transport) as vendor:
        assert vendor.post('https://synthetic.invalid', **guard.options()).status_code == 429


def test_the_second_vendor_still_answers_for_a_wanted_unit(live):
    _, _, recovery, world = live
    world.utterances = []
    assert recover(recovery) == 'recovered'
    assert world.posts == ['velma-2-stt-batch', 'files', 'transcriptions']


@pytest.mark.parametrize('reason', ['redirect_cycle', 'redirect_missing', 'fence_budget', 'deleted'])
@pytest.mark.parametrize('store', ['firestore', 'fallback', 'postgres'])
def test_only_a_real_deletion_cancels_the_intent(monkeypatch, store, reason):
    refusal = Mock(side_effect=BatchPrivacyBlocked(f'conversation_{reason}'))
    monkeypatch.setattr(firestore, 'transactional', lambda fn: fn)
    monkeypatch.setattr(batch_pipeline_privacy, 'assert_batch_write_allowed', refusal)
    monkeypatch.setattr(batch_pipeline_store, 'assert_batch_write_allowed', refusal)
    monkeypatch.setattr(batch_pipeline_store, 'track_queue_transaction', lambda fn: fn)
    monkeypatch.setattr(batch_pipeline_store.batch_pipeline_queue_flow, 'stage_job', Mock())
    monkeypatch.setattr(batch_pipeline_shadow_hook, 'mirror_refresh', Mock())
    binding = ProjectionBinding('synthetic-owner', 'job', 'content', ('bad',))
    job = {'owner_id': 'synthetic-owner', 'recovery': {'token': 't'}, 'projection_binding': asdict(binding)}
    if store == 'postgres':
        tx = Mock(get=Mock(return_value=job), check_privacy=refusal)
        cancelled = PostgresStore.cancel_fenced_recovery(SimpleNamespace(run=lambda body: body(tx)), 'bad')
        written = tx.store.write_doc
    else:
        client = Mock()
        client.collection.return_value.document.return_value.get.return_value.to_dict.return_value = job
        fields = SimpleNamespace(client=client, namespace='batch_pipeline_dev')
        cancel = {'firestore': batch_pipeline_store.FirestoreStore.cancel_fenced_recovery, 'fallback': cancel_fenced}
        cancelled = cancel[store](fields, 'bad')
        written = client.transaction.return_value.update
    assert refusal.called
    assert cancelled is written.called is (reason == 'deleted')


def test_the_pause_grows_while_a_unit_stays_held(setup, monkeypatch):
    module, enqueue = _wake_env(monkeypatch)
    client, _, binding, _, _, recovery = setup
    monkeypatch.setattr(module.random, 'uniform', lambda low, high: high)
    clock = [1000.0]
    recovery.clock = lambda: clock[0]
    pauses = []
    for _ in range(7):
        assert recovery.dispatch('bad', binding.owner_id) == 'queued'
        recovery.delivered('bad', 'held', enqueue.call_args.args[2])
        until = row(client)['recovery_wake']['wake_until']
        pauses.append(until - clock[0])
        clock[0] = until - 1
        assert recovery.dispatch('bad', binding.owner_id) == 'pending'
        clock[0] = until + 1
    assert pauses == [120, 240, 480, 960, 1800, 1800, 1800]
    assert enqueue.call_count == 7
