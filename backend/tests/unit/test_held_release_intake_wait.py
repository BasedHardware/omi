"""A held-audio release waits while intake refuses the owner's held files.

The real worker, store transactions, recovery claim and intake decision run together; only storage,
the engine pin and the Go hand-off are synthetic.
"""

from copy import deepcopy
from random import Random
from types import SimpleNamespace
from typing import get_args
from unittest.mock import AsyncMock, Mock
from uuid import UUID

from fastapi.responses import JSONResponse
from google.api_core.exceptions import Aborted, InvalidArgument
import pytest

from database import processing_backlog as store
from database.batch_engine_pin import EnginePin
from database.firestore_transaction_retry import FirestoreContentionExhausted
from tests.unit.test_processing_backlog_reservation import (  # noqa: F401
    HOUR,
    MINUTE,
    NOW,
    UID,
    intake_wait_release,
    reservation,
    source_path,
    worker_reservation,
)
from utils import executors, processing_backlog, processing_backlog_worker as worker
from utils.batch_pipeline import cap_hold_admission, held_live_gap, intake
from utils.batch_pipeline.intake_support import UnavailableBranch, sync_unavailable_response
from utils.sync import capture_receipt_telemetry


@pytest.fixture
def release(intake_wait_release):  # noqa: F811
    return intake_wait_release


async def test_a_long_wait_asks_first_and_spends_nothing(release):
    # False: this owner gives its slot back to the other releases in the same sweep.
    assert await release.sweep() is False
    release.untouched()
    assert release.choice['intake_wait'] == {'count': 1, 'until': NOW + 10 * MINUTE}
    await release.sweep(3 * 24 * HOUR)
    # 10, 20, 40, 80, 160 and 320 minutes, then every 6 hours. No file is reserved, read or paced.
    assert len(release.checked) == release.choice['intake_wait']['count'] and 12 <= len(release.checked) <= 20
    assert release.asked == release.fleet == release.paced == release.handed == []
    assert release.choice['state'] == 'processing'
    release.untouched()


async def test_a_refusal_the_check_did_not_foresee_gives_every_hour_back(release):
    release.unsure['on'] = True
    await release.sweep(24 * HOUR)
    assert set(release.asked) == {'newest'} and len(release.asked) == release.choice['intake_wait']['count']
    assert release.choice['state'] == 'processing' and release.handed == []
    release.untouched()


async def test_a_refund_whose_reply_is_lost_does_not_end_the_release(release, monkeypatch):
    release.unsure['on'] = True
    real, lost = store.checkpoint, []

    def checkpoint(uid, token, lease, updates):
        saved = real(uid, token, lease, updates)
        if 'intake_wait' in updates and not lost:
            lost.append(updates)
            raise TimeoutError('synthetic lost reply')
        return saved

    monkeypatch.setattr(store, 'checkpoint', checkpoint)
    await release.sweep()
    assert lost and release.choice['state'] == 'processing'
    release.untouched()


async def test_a_file_carried_over_the_month_end_does_not_skip_newer_files(release):
    # store.roll() keeps the open reservation and starts both cursors again.
    item = dict(kind='audio', id='live', units=2, at=10, state='held', legacy_started=False, queued_at=NOW - 10)
    release.choice.update(
        reserved={**item, 'release': 'conversion', 'normal_priority': False}, cursor_audio=None, cursor_text=None
    )
    await release.sweep()
    assert release.asked == ['live'] and release.choice['cursor_audio'] is None
    release.pins['engine'] = 'go'
    await release.sweep(HOUR)
    assert release.handed == ['newest', 'live']


@pytest.mark.parametrize('target', ({}, {'id': 'newest', 'deleted': True}, {'id': 'newest', 'record_lane_owner': 'x'}))
async def test_one_file_that_can_never_be_taken_does_not_block_the_rest(release, monkeypatch, target):
    """The backfill route is open. Only the newest file has a conversation that route does not take."""
    release.pins['route'] = True

    def authorize(backend, seed, *, snapshots):
        found = target if seed.conversation_id == 'newest' else {'id': seed.conversation_id}
        snapshots.update(user={'private_cloud_sync_enabled': True}, conversations={seed.conversation_id: found})
        return SimpleNamespace(generation=0)

    async def enroll(uid, backend, content_id, pin, *rest):
        release.pins['engine'] = 'go'
        return EnginePin('go', 1), None

    monkeypatch.setattr(intake, 'batch_artifact_authorize', authorize)
    monkeypatch.setattr(intake, '_enroll_backfill', enroll)
    await release.sweep(HOUR)
    assert release.asked == ['newest', 'live'] and release.handed == ['live']
    assert release.newest['state'] == 'held' and release.choice['remaining'] == 18.0


async def test_a_file_an_earlier_python_job_holds_does_not_block_the_rest(release):
    release.pins['engine'] = 'go'
    content_id = cap_hold_admission.held_content_id(UID, 'newest')
    prior = dict(dispatch_protocol='batch_v1', job_id='bp_' + content_id[:32], status='processing', owner_id=UID)
    intake.FirestoreStore('').run(
        lambda tx: tx.put('content', f'{UID}/{content_id}', {**prior, 'artifact_missing_units': ['unit']})
    )
    await release.sweep(HOUR)
    assert release.asked == ['newest', 'live'] and release.handed == ['live']
    assert release.newest['state'] == 'held' and release.choice['remaining'] == 18.0


@pytest.mark.parametrize(
    'refuse, legacy, engine, route, closed',
    (
        ('true', 'DARK', 'python', False, True),
        ('false', 'DARK', 'python', False, False),
        ('true', 'ON', 'python', False, False),
        ('true', 'DARK', 'to_go', False, False),
        ('true', 'DARK', 'python', True, False),
        ('true', 'DARK', None, False, False),
    ),
)
async def test_intake_is_closed_only_when_no_route_takes_held_files(
    release, monkeypatch, refuse, legacy, engine, route, closed
):
    monkeypatch.setenv('BATCH_PIPELINE_PYTHON_INTAKE_REFUSE', refuse)
    monkeypatch.setattr(intake.legacy_dark, 'current_mode', lambda uid: intake.LegacySyncMode[legacy])
    release.pins.update(engine=engine, route=route)
    if engine is None:
        unreadable = AsyncMock(side_effect=OSError('synthetic pin read failure'))
        monkeypatch.setattr(intake.go_session_intake, 'admission_pin', unreadable)
    assert await cap_hold_admission.intake_closed(UID) is closed


async def test_a_waiting_file_has_its_own_age(release):
    seen = []
    await worker.run(UID, continuation=True, observe=lambda at, waiting: seen.append(waiting))
    await worker.run(UID, continuation=True, observe=lambda at, waiting: seen.append(waiting))
    assert seen == [False, True]


async def test_the_owner_sees_the_recordings_while_waiting_and_a_tap_asks_again(release, monkeypatch):
    monkeypatch.setattr(processing_backlog.funded_processing, 'enabled', lambda uid, lane=None: True)
    monkeypatch.setattr(processing_backlog, 'recovery_cohort_admits', lambda uid: True)
    monkeypatch.setattr(processing_backlog.funded_processing, 'capacity', lambda allowance: (50.0, 100.0))
    managed = SimpleNamespace(managed=True, reason=None)
    monkeypatch.setattr(processing_backlog.funded_processing, 'allowance', lambda uid: managed)

    def choice():
        return release.h.client.rows[store.summary_ref(UID).path]

    def state():
        audio = {'count': 2, 'seconds': 5.0}
        return processing_backlog.snapshot(UID, allowance=managed, audio=audio, summary=choice(), paid=True).state

    def tap(key):
        store.start(UID, period=choice()['period'], remaining=50.0, cutoff=NOW + 1, request_key=key)

    assert state() == 'processing'
    await release.sweep()
    assert state() == 'waiting_choice'
    tap('first')
    assert state() == 'processing'
    # The tap is the owner's own choice: it covers what arrived since and leaves the automatic limits.
    assert choice()['automatic'] is False and choice()['remaining'] == 50.0
    await release.sweep()
    assert len(release.checked) == 2 and state() == 'waiting_choice'
    release.pins['engine'] = 'go'
    tap('second')
    await release.sweep()
    assert release.handed == ['newest', 'live']


@pytest.mark.parametrize('kept', ({'trial_grant': True}, {'reserved': {'kind': 'audio', 'id': 'live', 'units': 2}}))
async def test_a_tap_keeps_a_trials_hours_and_an_open_reservation(release, kept):
    await release.sweep()
    release.choice.update(kept)
    before = deepcopy(release.choice)
    store.start(UID, period=before['period'], remaining=50.0, cutoff=NOW + 1, request_key='tap')
    assert release.choice == {**before, 'intake_wait': {}}


async def test_a_pause_left_by_an_ended_release_does_not_swallow_the_next_tap(release):
    await release.sweep()
    release.choice.update(state='waiting_choice', trial_grant=True)
    started = store.start(UID, period=release.choice['period'], remaining=50.0, cutoff=NOW + 1, request_key='tap')
    assert started['state'] == 'processing' and started['trial_grant'] is False and started['intake_wait'] == {}


async def test_a_refusal_that_ends_hands_every_file_over_once_and_finishes(release, monkeypatch):
    await release.sweep(2 * HOUR)
    release.untouched()
    refused = len(release.asked)
    monkeypatch.setenv('BATCH_PIPELINE_PYTHON_INTAKE_REFUSE', 'false')
    await release.sweep(3 * HOUR)
    assert release.handed == ['newest', 'live'] and release.asked[refused:] == ['newest', 'live']
    assert release.newest['state'] == release.older['state'] == 'batch_admitted'
    assert release.choice['remaining'] == 15.0 and release.choice['state'] == 'waiting_choice'


async def test_an_account_that_moves_to_go_while_waiting_continues_at_the_next_try(release):
    await release.sweep(HOUR)
    release.untouched()
    refused, until = len(release.asked), release.choice['intake_wait']['until']
    release.pins['engine'] = 'to_go'
    release.clock['now'] = until - 1
    await release.sweep()
    assert len(release.asked) == refused
    release.clock['now'] = until
    await release.sweep()
    assert release.handed == ['newest', 'live'] and release.asked[refused:] == ['newest', 'live']
    assert release.newest['state'] == release.older['state'] == 'batch_admitted'
    # Both files are paid for exactly once, whatever the refusals asked for before.
    assert release.choice['remaining'] == 15.0 and release.choice['release_day_units'] == 6.0
    assert release.choice['release_priority_units'] == 0.0
    assert release.choice['intake_wait'] == {} and release.choice['state'] == 'waiting_choice'


async def test_cancelling_the_refused_file_while_waiting_moves_on_to_the_next(release):
    await release.sweep()
    release.newest['state'] = 'owner_cancelled'
    release.pins['engine'] = 'go'
    await release.sweep(10 * MINUTE)
    assert release.handed == release.asked == ['live']
    assert release.newest['state'] == 'owner_cancelled' and release.choice['remaining'] == 18.0


async def test_cancelling_everything_while_waiting_ends_the_release_without_another_try(release):
    await release.sweep()
    release.newest['state'] = release.older['state'] = 'owner_cancelled'
    release.pins['engine'] = 'go'
    await release.sweep()
    assert release.choice['state'] == 'waiting_choice' and release.choice['remaining'] == 20.0
    assert len(release.checked) == 1 and release.asked == release.handed == []


async def test_waiting_audio_does_not_hold_up_a_deferred_conversation(release, monkeypatch):
    await release.sweep()
    monkeypatch.setattr(worker.funded_processing, 'enabled', lambda uid, lane=None: True)
    release.h.client.rows[source_path('text', 'summary')] = {'units': 1, 'started_at': 5, 'queued_at': NOW - 10}
    monkeypatch.setattr(worker, '_process_text', lambda uid, identity: worker.AttemptOutcome.COMPLETE)
    assert await release.sweep() is False
    assert release.choice['cursor_text'] == {'at': 5, 'id': 'summary'} and release.choice['remaining'] == 19.0
    assert release.choice['intake_wait']['count'] == len(release.checked) == 1


async def test_a_failed_visit_does_not_end_a_waiting_release(release, monkeypatch):
    await release.sweep()
    monkeypatch.setattr(worker, '_page', Mock(side_effect=OSError('synthetic read failure')))
    await release.sweep()
    assert release.choice['state'] == 'processing'
    release.untouched()


@pytest.mark.parametrize(
    'error, state',
    (
        (InvalidArgument('The referenced transaction has expired or is no longer valid.'), 'processing'),
        (Aborted('synthetic contention'), 'processing'),
        (FirestoreContentionExhausted('synthetic'), 'processing'),
        (InvalidArgument('synthetic rejected query'), 'waiting_choice'),
        (OSError('synthetic read failure'), 'waiting_choice'),
    ),
)
async def test_only_a_transaction_that_wrote_nothing_keeps_the_release(release, monkeypatch, error, state):
    """The write that reserves the first file fails, so nothing is reserved when the visit ends."""
    release.pins['engine'] = 'go'
    real, failed = store.checkpoint, []

    def checkpoint(uid, token, lease, updates):
        if updates.get('reserved') and not failed:
            failed.append(updates)
            raise error
        return real(uid, token, lease, updates)

    monkeypatch.setattr(store, 'checkpoint', checkpoint)
    assert await release.sweep() is False
    assert failed and release.choice['state'] == state and release.choice['lease_until'] == 0
    release.untouched()
    await release.sweep(HOUR)
    # Both files are handed over and paid once, or the release has ended with everything still held.
    assert release.handed == (['newest', 'live'] if state == 'processing' else [])
    assert release.choice['remaining'] == (15.0 if state == 'processing' else 20.0)


async def test_an_accepted_upgrade_is_taken_while_the_release_waits(release):
    await release.sweep()
    release.choice['pending_upgrade'] = {'period': release.choice['period'], 'remaining': 50.0, 'cutoff': NOW + 1}
    assert await release.sweep() is True
    assert release.choice['state'] == 'processing' and release.choice['remaining'] == 50.0
    # The pause belongs to intake, not to the choice.
    assert await release.sweep() is False
    assert release.choice['intake_wait']['count'] == len(release.checked) == 1


async def test_a_file_whose_conversation_the_live_lane_owns_does_not_block_the_next_one(release):
    release.live_owned.add('newest')
    release.pins['engine'] = 'go'
    await release.sweep(10 * MINUTE)
    assert release.asked == ['newest', 'live'] and release.handed == ['live']
    # The passed-over file keeps its audio and gives its hours back.
    assert release.newest['state'] == 'held' and release.newest['lease_until'] == 0
    assert release.older['state'] == 'batch_admitted'
    assert release.choice['remaining'] == 18.0 and release.choice['state'] == 'waiting_choice'


async def test_a_live_owned_file_off_go_is_passed_over_and_the_next_one_waits_for_intake(release):
    release.live_owned.add('newest')
    release.unsure['on'] = True
    await release.sweep(MINUTE)
    assert release.asked == ['newest', 'live'] and release.handed == []
    assert release.choice['state'] == 'processing' and release.choice['intake_wait']['count'] == 1
    release.untouched()
    release.pins['engine'] = 'go'
    await release.sweep(10 * MINUTE)
    assert release.handed == ['live'] and release.newest['state'] == 'held'
    assert release.choice['remaining'] == 18.0


def test_every_unavailable_branch_has_an_explicit_held_decision():
    # A missing retry entry would be invisible to a response-only test.
    assert set(get_args(UnavailableBranch)) == cap_hold_admission.UNAVAILABLE_OUTCOMES.keys()


@pytest.mark.parametrize('branch', get_args(UnavailableBranch))
async def test_only_definitive_refusals_release_the_held_reservation(release, monkeypatch, branch):
    response = sync_unavailable_response(branch)
    monkeypatch.setattr(intake, 'accept_upload', AsyncMock(return_value=response))
    monkeypatch.setattr(held_live_gap, 'look', AsyncMock())
    result = await cap_hold_admission.admit_held(UID, SimpleNamespace(id='newest'), release.newest)
    if branch in {'go_record_target', 'go_missing_target', 'go_unsupported_target', 'python_prior_content'}:
        assert result.outcome == 'deferred'
    elif branch == 'python_intake_refused':
        assert result.outcome == 'waiting'
    else:
        assert result.outcome == 'retry'


async def test_seeded_release_preserves_audio_and_charges_only_the_handoff(release, monkeypatch):
    # Use the real worker, admission, recovery claim and fenced checkpoints. Keep
    # the lease heartbeat off the clock by doing all executor work inline.
    rng = Random(30529)
    monkeypatch.setattr(executors, 'run_blocking', worker.run_blocking)
    monkeypatch.setattr(worker.cap_hold_recovery, 'run_blocking', worker.run_blocking)
    monkeypatch.setattr(store, 'uuid4', lambda: UUID(int=rng.getrandbits(128)))
    monkeypatch.setattr(worker.cap_hold, 'uuid4', lambda: UUID(int=rng.getrandbits(128)))
    release.unsure['on'] = True
    choice = release.choice
    attempts = []

    async def accept(**kwargs):
        attempts.append(kwargs['conversation_id'])
        return response

    monkeypatch.setattr(intake, 'accept_upload', accept)
    # A marker from a newer deployment must be as safe as a known transient refusal.
    unknown = sync_unavailable_response()
    capture_receipt_telemetry.mark(unknown, reason='sync_batch_unavailable', branch='future_refusal')
    retries = [unknown, sync_unavailable_response('go_receipt_unfinished'), sync_unavailable_response()]
    rng.shuffle(retries)
    waits = 0
    for retry in retries:
        # A retry of a retry must keep the same reservation and never debit twice.
        for response in (retry, retry):
            assert await worker.run(UID, continuation=True, max_items=1) is False
            assert choice['reserved']['id'] == 'newest'
            assert choice['remaining'] == 17 and choice['release_day_units'] == 4
            assert choice['release_priority_units'] == 0
            assert choice['lease_until'] == release.newest['lease_until'] == 0
            assert release.newest['state'] == 'held'
        response = sync_unavailable_response('python_intake_refused')
        assert await worker.run(UID, continuation=True, max_items=1) is False
        release.untouched()
        until = release.clock['now'] + 600 * 2**waits
        waits += 1
        assert choice['intake_wait'] == {'count': waits, 'until': until}
        release.clock['now'] = until - rng.randint(1, 599)
        assert await worker.run(UID, continuation=True, max_items=1) is False
        assert attempts == ['newest'] * (3 * waits)
        release.clock['now'] = until

    # The target is permanently gone. Refund the hold, leave its audio in place
    # and let the next file through on the next turn.
    response = sync_unavailable_response('go_missing_target')
    assert await worker.run(UID, continuation=True, max_items=1) is True
    release.untouched()
    response = JSONResponse(status_code=202, content={'status': 'queued'})
    await release.sweep()
    assert attempts == ['newest'] * (3 * waits + 1) + ['live']
    assert release.newest['state'] == 'held' and release.older['state'] == 'batch_admitted'
    assert choice['remaining'] == 18 and choice['release_day_units'] == 3
    assert choice['release_priority_units'] == 0.5
    assert choice['reserved'] == choice['intake_wait'] == {}
    assert choice['state'] == 'waiting_choice'
    worker.cap_hold_recovery._erase.assert_not_called()
