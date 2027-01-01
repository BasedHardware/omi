"""What a refused request of quarantine recovery may have cost, and which refusals end the intent."""

from dataclasses import asdict
from types import SimpleNamespace
from unittest.mock import Mock

import httpx
import pytest
from google.cloud import firestore

from database import batch_pipeline_privacy, batch_pipeline_shadow_hook, batch_pipeline_store
from database.batch_pipeline_privacy import BatchPrivacyBlocked
from database.batch_pipeline_quarantine_recovery import cancel_fenced_recovery as cancel_fenced
from database.jobstore.postgres_store import PostgresStore
from tests.unit.test_batch_pipeline_quarantine_recovery import legacy_dependencies, row, setup  # noqa: F401 (fixtures)
from tests.unit.test_batch_recovery_dispatch_check import (
    MARKS,
    blocked,
    live,
    recover,
    unspent,
)  # noqa: F401 (fixtures)
from utils.batch_pipeline import vendor_admission
from utils.batch_pipeline.contracts import ProjectionBinding
from utils.batch_pipeline.held_terminal import refused_for_good
from utils.stt import batch_language, pre_recorded

OLD_ROUTE = pre_recorded.prerecorded_from_bytes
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


def owes_the_second(job):
    """The first vendor may have been paid, so the unit waits to ask only the second one."""
    return job['recovery_state'] == 'prepared' and job['recovery'].get('first_answer', {}).get('outcome') == 'error'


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
def test_only_an_answer_that_costs_nothing_lets_the_first_vendor_be_asked_again(live, blocked, answer, driver):
    client, _, recovery, world = live
    fields = MARKS['broken_link'][0]
    world.on_modulate = turned_away(world, answer, fields)
    unpaid = answer in UNPAID
    assert recover(recovery, driver) == 'held'
    assert set(world.posts) == {STT} and set(blocked) == {'unavailable'}
    assert unspent(row(client)) and owes_the_second(row(client)) is not unpaid
    del world.card['sync_merged_into']
    world.on_modulate, sent = lambda: None, len(world.posts)
    assert recover(recovery, driver) == 'recovered'
    assert world.posts[sent:] == ([STT] if unpaid else ['files', 'transcriptions'])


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
    # A second vendor that turned it away unbilled can still be asked. A lost connection ends the attempt.
    waits = unpaid or answer == 429
    assert recover(recovery, driver) == ('held' if waits else 'failed_held')
    assert world.posts[-2:] == ['files', 'transcriptions'] and unspent(row(client)) is waits
    assert not waits or owes_the_second(row(client)) is not unpaid


def test_a_paid_attempt_stays_paid_when_a_later_free_request_was_the_last(live, blocked):
    client, _, recovery, world = live
    world.on_modulate = lambda: httpx.Response(503, json={})
    world.on_files = lambda: world.card.update(MARKS['broken_link'][0])
    assert recover(recovery) == 'held'
    assert world.posts[-1] == 'files' and owes_the_second(row(client))


def test_a_check_that_keeps_no_payment_reads_an_unbilled_answer_as_any_other():
    with vendor_admission.attempt('synthetic', dispatch_check=lambda billable: None):
        guard = vendor_admission.AudioDispatch()
    transport = httpx.MockTransport(lambda request: httpx.Response(429))
    with httpx.Client(transport=transport) as vendor:
        assert vendor.post('https://synthetic.invalid', **guard.options()).status_code == 429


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
