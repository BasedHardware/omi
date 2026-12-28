"""Taking an account deletion back restarts the units it had stopped, once, and nothing else.

Real deletion marker, privacy fence, store, scheduler, vendor outbox and reconciler step on the Firestore emulator.
Skipped without a loopback emulator unless ``OMI_REQUIRE_STORE_BACKENDS`` names it.
"""

import hashlib
import time
import uuid
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import fakeredis
import pytest
from google.cloud.firestore import DELETE_FIELD, DocumentReference

from config.policy import BatchUnitPolicy
from database import _client, account_deletion_grace, fsr_read_cache, legal_holds
from database import batch_pipeline_deletion_restart as restarts
from database.batch_engine_pin import EXTERNAL_PIN
from database.batch_pipeline_intake import admit
from database.batch_pipeline_privacy import privacy_owner_key
from database.batch_pipeline_store import FirestoreStore
from database.outbox import Claim, Outcome
from database.outbox_provider_stt import FirestoreProviderSttOutbox
from testing.store_fixtures import BackendUnavailable, make_emulator, required_backends
from utils.batch_pipeline import backlog_release_checks, deletion_restart
from utils.batch_pipeline.contracts import Priority, ProjectionBinding, WorkItem, WorkResult
from utils.batch_pipeline.provider_stt import ProviderSttStore
from utils.batch_pipeline.provider_stt_admission import ELIGIBILITY_SOURCE_REDRIVE, SttRoute, provider_enqueue
from utils.batch_pipeline.scheduler import Scheduler, owner_key
from utils.batch_pipeline.vendor_route_contracts import VendorAttemptOutcome
from utils.sync.capture import chunk_identity

pytestmark = pytest.mark.integration
NAMESPACE = 'batch_pipeline_dev'
VENDOR = SttRoute('provider', 'unsupported_language', 'modulate', 'ta')


class Storage:
    """The stored sound of every unit, with the holds an object can carry."""

    def __init__(self):
        self.blob = SimpleNamespace(temporary_hold=False, event_based_hold=False)
        self.held: set[str] = set()
        self.asked: list[str] = []

    def bucket(self, name):
        return self

    def get_blob(self, name, **kwargs):
        unit = name.removesuffix('.enc')
        self.asked.append(unit)
        return SimpleNamespace(temporary_hold=True, event_based_hold=False) if unit in self.held else self.blob


class Account:
    """One synthetic account with real admissions, and the real request and restore of its deletion."""

    def __init__(self, client, storage, wakes):
        self.client, self.storage, self.wakes = client, storage, wakes
        self.uid = f'restart-{uuid.uuid4().hex}'
        self.user = client.document(f'users/{self.uid}')
        self.user.set({'data_protection_level': 'standard', 'private_cloud_sync_enabled': True})
        self.marker = client.document(f'account_deletions/{self.uid}')
        self.store = FirestoreStore(NAMESPACE, firestore_client=client)
        self.outbox = FirestoreProviderSttOutbox(client)
        self.now = time.time()
        self.made: list[str] = []

    def admit(self, *offsets, seconds=30.0, device='pendant', vendor=False, native=None, trust=None):
        """One upload with a piece per offset, in seconds before now. Returns the units."""
        content = uuid.uuid4().hex
        units = [hashlib.sha256(f'{content}{index}'.encode()).hexdigest() for index in range(len(offsets))]
        items = [
            WorkItem(
                unit,
                self.uid,
                self.now - offset,
                f'gs://synthetic/{unit}.enc',
                seconds,
                Priority.FRESH,
                conversation_id=native,
                privacy_generation=0,
                capture_time_trust=trust,
            )
            for unit, offset in zip(units, offsets)
        ]
        binding = ProjectionBinding(
            self.uid,
            f'bp_{content}',
            content,
            tuple(units),
            client_device_id=device,
            target_conversation_id=native,
            native_record=native is not None,
        )
        options: dict = {'policy': BatchUnitPolicy(batch_enabled=True)}
        if vendor:
            options['enqueue'] = provider_enqueue(VENDOR, self.outbox, {})
        admit(self.store, items, binding, self.now, namespace=NAMESPACE, intake=self._intake(units), **options)
        self.made += units
        return units if len(units) > 1 else units[0]

    def _intake(self, units):
        return {'owner_id': self.uid, 'lane': 'backfill', 'segment_ids': list(units)}

    def job(self, unit):
        return self.client.document(f'{NAMESPACE}_jobs/{unit}').get().to_dict()

    def change(self, unit, **fields):
        self.client.document(f'{NAMESPACE}_jobs/{unit}').update(fields)

    def row(self, unit):
        return self.client.document(f'{NAMESPACE}_provider_stt_outbox/{unit}').get().to_dict()

    def request(self):
        due = datetime.now(timezone.utc) + timedelta(days=14)
        intent = account_deletion_grace.mark_user_deletion_grace_intent(self.uid, due)
        assert account_deletion_grace.mark_user_deletion_grace_actions_complete(self.uid, intent['wipe_job_id'])

    def stop(self, *units):
        """The deletion is requested and the workers' own fence ends the units."""
        for unit in units:
            self.change(unit, state='retry')
        self.request()
        for unit in units:
            assert self.store.quarantine_fenced(unit, time.time())
            row = self.job(unit)
            assert (row['state'], row['merge_pending']) == ('privacy_blocked', False)
            assert row['privacy_blocked_reason'] == 'account_deleted'

    def take_back(self):
        assert account_deletion_grace.restore_user_deletion(self.uid) == 'restored'

    def restored(self):
        self.take_back()
        deletion_restart.restart_owner(self.uid)

    def run(self, *, facts=None, clock=time.time, seconds=60.0):
        """One pass over this account alone. Returns what became of its units."""
        facts = facts or backlog_release_checks.LiveFacts(firestore_client=self.client, storage_client=self.storage)
        outbox = deletion_restart.outbox_for(None)
        owner = deletion_restart.OwnerRestart(
            self.client, 'dev', store=self.store, outbox=outbox, facts=facts, clock=clock
        )
        return dict(owner.run(self.uid, time.time() + seconds))

    def due(self):
        """In how many seconds the next pass is due."""
        return self.mark()['dev']['due_at'].timestamp() - time.time()

    def mark(self):
        return self.marker.get().to_dict().get(restarts.FIELD, {})

    def walked(self, walks):
        self.marker.update({f'{restarts.FIELD}.dev.walks': walks})

    def hold(self):
        legal_holds.place_legal_hold(self.uid, issuer='admin', firestore_client=self.client)

    def engine(self, name, epoch=3):
        owner = self.client.document(f'{NAMESPACE}_owners/{owner_key(self.uid)}')
        owner.update({'batch_engine': name, 'batch_engine_epoch': epoch})

    def later(self, seconds=3600):
        """The reconciler's step, that long after the restore: every time on the marker moves back instead."""
        marker, past = self.marker.get().to_dict(), timedelta(seconds=seconds)
        moved = {name: marker[name] - past for name in ('wipe_intent_at', 'wipe_restored_at')}
        for stage, mark in self.mark().items():
            moved[f'{restarts.FIELD}.{stage}.due_at'] = mark['due_at'] - past
        self.marker.update(moved)
        deletion_restart.restart_due()

    def recording(self, name, start, seconds, **fields):
        begun = datetime.fromtimestamp(start, timezone.utc)
        row = {'started_at': begun, 'finished_at': begun + timedelta(seconds=seconds), 'source': 'omi'}
        self.user.collection('conversations').document(name).set({**row, 'client_device_id': 'pendant', **fields})

    def delete_by_hand(self, name, *, started, created=None):
        at = lambda moment: datetime.fromtimestamp(moment, timezone.utc)
        self.user.collection('deleted_conversations').document(name).set(
            {'deleted_at': at(self.now), 'started_at': at(started), 'created_at': at(created or started)}
        )

    def close(self):
        for table in ('jobs', 'provider_stt_outbox', 'results'):
            for unit in self.made:
                self.client.document(f'{NAMESPACE}_{table}/{unit}').delete()
        for table in ('owners', 'allowance_holds'):
            self.client.document(f'{NAMESPACE}_{table}/{owner_key(self.uid)}').delete()
        self.marker.delete()


@pytest.fixture(params=['true', 'false'], ids=['authority-writer', 'plain-writer'])
def account(request, monkeypatch):
    try:
        harness = make_emulator()
    except BackendUnavailable as exc:
        if 'emulator' in required_backends():
            pytest.fail(f'required store backend emulator unavailable: {exc}')
        pytest.skip(f'emulator unavailable: {exc}')
    client, storage, wakes = harness.customer.client, Storage(), []
    monkeypatch.setenv('OMI_ENV_STAGE', 'dev')
    monkeypatch.setenv('BATCH_ACCOUNT_PRIVACY_WRITER_ENABLED', request.param)
    monkeypatch.setattr(_client, 'get_data_plane_firestore_client', lambda: client)
    monkeypatch.setattr(deletion_restart, 'get_data_plane_firestore_client', lambda: client)
    monkeypatch.setattr(
        deletion_restart,
        'outbox_for',
        lambda kind: FirestoreProviderSttOutbox(client, create_wake=lambda unit, token, at: wakes.append(unit)),
    )
    monkeypatch.setattr(deletion_restart, 'FirestoreStore', lambda name: FirestoreStore(name, firestore_client=client))
    monkeypatch.setattr(backlog_release_checks, 'create_storage_client', lambda: storage)
    monkeypatch.setattr(fsr_read_cache, '_redis', lambda redis=fakeredis.FakeRedis(): redis)
    made = Account(client, storage, wakes)
    yield made
    made.close()
    harness.close()


def before_the_write(monkeypatch, change):
    """``change`` comes between the last read about a unit and the unit's own transaction."""
    read = backlog_release_checks.LiveFacts.input_refusal

    def changed(facts, uri):
        change()
        return read(facts, uri)

    monkeypatch.setattr(backlog_release_checks.LiveFacts, 'input_refusal', changed)


def test_a_stopped_unit_goes_on_at_its_place_and_gets_one_text(account):
    unit = account.admit(14 * 86400.0)
    before = account.job(unit)
    account.stop(unit)
    account.restored()

    row = account.job(unit)
    assert (row['state'], row['merge_pending'], row['token']) == ('retry', True, '')
    assert 'privacy_blocked_at' not in row and 'privacy_blocked_reason' not in row and 'retry_started_at' not in row
    assert (row['priority'], row['admitted_priority']) == (int(Priority.DEEP), int(Priority.FRESH))
    kept = ('capture_at', 'audio_uri', 'duration_seconds', 'projection_binding', 'enqueued_at', 'policy')
    assert {key: row[key] for key in kept} == {key: before[key] for key in kept}
    assert account.client.document(f'{NAMESPACE}_owners/{row["owner_key"]}').get().to_dict()['revision'] > 1

    # The ordinary recovery puts it back in its queue, a worker takes it, and its words come once.
    deletion_restart.restart_owner(account.uid)
    assert account.job(unit) == row
    queue = Scheduler(account.store)
    # The tests share one namespace. A run that was killed can leave a unit there, and it would be counted too.
    assert queue.recover(time.time() + 1) >= 1
    assert account.job(unit)['state'] == 'ready'
    lease = next(lease for lease in queue.pull(time.time() + 2, limit=8) if lease.item.segment_id == unit)
    assert queue.complete(WorkResult(unit, 'gs://synthetic/result'), lease.token, time.time() + 3)
    done = account.job(unit)
    assert done['state'] == 'result_ready'
    deletion_restart.restart_owner(account.uid)
    assert account.job(unit) == done


def test_request_and_restore_leave_the_privacy_generation_alone(account):
    ref = account.client.document(f'batch_pipeline_privacy/{privacy_owner_key(account.uid)}')
    ref.set({'generation': 0}, merge=True)
    account.request()
    account.take_back()
    row = ref.get().to_dict()
    assert row['generation'] == 0 and not row.get('blocked') and not row.get('purging')


def test_the_reconciler_finishes_a_restart_that_never_started(account, caplog):
    caplog.set_level('INFO')
    unit = account.admit(3600.0)
    account.stop(unit)
    account.take_back()  # And the process is gone.
    assert set(account.mark()) == {'prod', 'dev'}
    assert account.job(unit)['state'] == 'privacy_blocked'

    deletion_restart.restart_due()
    assert account.job(unit)['state'] == 'retry'
    assert 'dev' in account.mark(), 'a vendor row may still be closed by a check that began before the restore'
    assert caplog.text.count('outcome=pass restarted=1') == 1
    account.later()
    assert set(account.mark()) == {'prod'}, "the other stage's restart is not this one's to end"
    assert caplog.text.count('event=deletion_restart') == 1, 'nothing to do is not worth a line'


def test_a_pass_that_runs_out_of_time_goes_on_where_it_stopped(account):
    units = [account.admit(7200.0 - 600 * index) for index in range(3)]
    account.stop(*units)
    account.take_back()
    account.run(clock=iter([time.time() + at for at in (0, 0, 0, 100, 100, 100)]).__next__, seconds=50)
    assert [account.job(unit)['state'] for unit in units] == ['retry', 'privacy_blocked', 'privacy_blocked']
    after = account.mark()['dev']['after']
    assert (after['state'], after['segment_id']) == ('privacy_blocked', units[0])
    assert account.mark()['dev']['walks'] == 0
    deletion_restart.restart_due()
    assert [account.job(unit)['state'] for unit in units] == ['retry'] * 3
    account.later()
    assert 'dev' not in account.mark()


def test_a_pass_goes_on_between_two_units_of_one_moment(account):
    units = sorted([account.admit(3600.0), account.admit(3600.0, device='phone')])
    account.stop(*units)
    account.take_back()
    account.run(clock=iter([time.time() + at for at in (0, 0, 0, 100, 100, 100)]).__next__, seconds=50)
    assert [account.job(unit)['state'] for unit in units] == ['retry', 'privacy_blocked']
    deletion_restart.restart_due()
    assert [account.job(unit)['state'] for unit in units] == ['retry'] * 2


@pytest.mark.parametrize('when', ['before the request', 'after the restore'])
def test_a_conversation_deleted_by_hand_stays_deleted(account, when):
    target = f'talk-{uuid.uuid4().hex}'
    recording = {'record_lane_owner': 'batch_live_v1', 'private_cloud_sync_enabled': True}
    account.recording(target, account.now - 3600, 30.0, **recording)
    unit, other = account.admit(3600.0, native=target), account.admit(9000.0)
    if when == 'before the request':
        account.delete_by_hand(target, started=account.now - 3600)
        account.stop(unit, other)
        account.take_back()
    else:
        account.stop(unit, other)
        account.take_back()
        account.delete_by_hand(target, started=account.now - 3600)
    deletion_restart.restart_owner(account.uid)
    row = account.job(unit)
    assert (row['state'], row['merge_pending']) == ('privacy_blocked', False)
    assert row['privacy_blocked_reason'] == 'conversation_deleted'
    assert account.job(other)['state'] == 'retry'
    account.later()
    assert account.job(unit) == row


def test_sound_that_may_have_been_in_a_deleted_conversation_stays_closed(account):
    beside, inside = account.admit(9000.0), account.admit(3600.0)
    account.stop(beside, inside)
    account.delete_by_hand('neighbour', started=account.now - 3605)
    account.restored()
    assert account.job(beside)['state'] == 'retry'
    assert account.job(inside)['state'] == 'privacy_blocked'


def test_a_unit_that_does_not_say_when_it_was_recorded_stays_closed(account):
    """Its sound may have been deleted by hand, or have words already, and no time can tell."""
    undated, reset, dated = account.admit(600.0, trust='untrusted'), account.admit(1200.0), account.admit(1800.0)
    vendor = account.admit(2400.0, vendor=True, trust='untrusted')
    account.stop(undated, reset, dated)
    account.outbox.sweep(now=time.time())
    account.change(reset, capture_clock_reset=True)
    account.take_back()
    assert account.run() == {'undated': 3, 'restarted': 1}
    assert [account.job(unit)['state'] for unit in (undated, reset, vendor)] == ['privacy_blocked'] * 3
    assert account.job(dated)['state'] == 'retry' and account.job(vendor)['merge_pending'] is False


def test_a_row_from_before_the_clock_field_proves_its_time_by_its_anchor(account):
    recorded, reset, named, guessed, silent = units = [account.admit(600.0 * index) for index in range(1, 6)]
    account.stop(*units)
    anchor = lambda at: chunk_identity(account.uid, 'omi', 'pendant', False, at)
    old = {'capture_clock_reset': DELETE_FIELD}
    account.change(recorded, conversation_id=anchor(account.job(recorded)['capture_at']), **old)
    account.change(reset, conversation_id=anchor(788918400.0), **old)
    account.change(named, conversation_id='talk', **old)
    # The phone's own guess of the time stood in the file name, and intake did not say so yet.
    for unit, queued in ((guessed, 1796083199.0), (silent, None)):  # The last second of November 2026, or not known.
        account.change(unit, conversation_id=anchor(account.job(unit)['capture_at']), enqueued_at=queued, **old)
    account.take_back()
    assert account.run() == {'restarted': 1, 'undated': 4}
    assert [account.job(unit)['state'] for unit in units] == ['retry', *['privacy_blocked'] * 4]
    # A recording's own pieces never got their time from the server.
    assert not deletion_restart._undated({'projection_binding': {'native_record': True}})


def test_what_the_owner_ended_by_hand_or_another_rule_ended_is_not_touched(account):
    names = ('owner_cancelled', 'conversation_deleted', 'recording_privacy_changed', 'unknown')
    units = {name: account.admit(3600.0 + 600 * index) for index, name in enumerate(names)}
    erased, cancelled, silent = (account.admit(at) for at in (7200.0, 7800.0, 8400.0))
    account.stop(erased, cancelled)
    for name, unit in units.items():
        ended = {'state': 'privacy_blocked', 'merge_pending': False, 'privacy_blocked_reason': name}
        account.change(unit, **ended, privacy_blocked_at=time.time())
    account.change(silent, state='privacy_blocked', merge_pending=False)
    account.change(erased, audio_erased_at=time.time())
    account.change(cancelled, owner_cancelled_at=time.time())
    before = {unit: account.job(unit) for unit in (*units.values(), silent, erased, cancelled)}
    account.take_back()
    assert account.run() == {}
    assert {unit: account.job(unit) for unit in before} == before


def test_a_row_without_a_reason_goes_on_only_if_it_ended_while_the_deletion_was_pending(account):
    during, earlier = account.admit(3600.0), account.admit(7200.0)
    account.stop(during, earlier)
    account.change(during, privacy_blocked_reason=DELETE_FIELD)
    account.change(earlier, privacy_blocked_reason=DELETE_FIELD, privacy_blocked_at=time.time() - 60)
    account.restored()
    assert account.job(during)['state'] == 'retry'
    assert account.job(earlier)['state'] == 'privacy_blocked'


def test_sound_that_already_has_words_gets_no_second_text(account):
    told, resent, free = account.admit(9000.0), account.admit(6000.0), account.admit(3000.0)
    pieces = account.admit(1200.0, 1190.0, seconds=12.0)
    account.stop(told, resent, free, *pieces)
    closed = account.job(resent)
    account.recording('other-engine', account.now - 9010, 60.0)
    account.recording('other-device', account.now - 3010, 60.0, client_device_id='phone')
    account.take_back()
    again = account.admit(6000.0)  # The phone sent the same sound again under another name.
    account.change(again, state='committed', merge_pending=False)
    deletion_restart.restart_owner(account.uid)
    states = [account.job(unit)['state'] for unit in (told, resent, free, *pieces)]
    assert states == ['privacy_blocked', 'privacy_blocked', 'retry', 'retry', 'retry']
    assert account.job(resent) == closed


def test_a_unit_with_a_result_row_or_a_finished_upload_stays_closed(account):
    answered, finished = account.admit(3600.0), account.admit(7200.0)
    account.stop(answered, finished)
    account.client.document(f'{NAMESPACE}_results/{answered}').set({'segment_id': answered})
    content = account.job(finished)['projection_binding']['content_id']
    account.user.collection('sync_content_ledger_dev').document(content).update({'status': 'completed'})
    account.restored()
    assert [account.job(unit)['state'] for unit in (answered, finished)] == ['privacy_blocked'] * 2


def test_a_missing_sound_stays_closed_and_a_held_one_waits(account):
    unit = account.admit(3600.0)
    account.stop(unit)
    account.storage.blob = SimpleNamespace(temporary_hold=True, event_based_hold=False)
    account.restored()
    assert account.job(unit)['state'] == 'privacy_blocked'
    account.later(600)
    assert account.due() == pytest.approx(deletion_restart.RETRY_SECONDS, abs=60), 'the hold may be lifted'
    account.storage.blob = None
    account.later(7200)
    assert account.job(unit)['state'] == 'privacy_blocked' and 'dev' not in account.mark()


def test_nothing_under_a_legal_hold_is_touched_until_it_is_lifted(account):
    unit, vendor = account.admit(3600.0), account.admit(7200.0, vendor=True)
    account.stop(unit)
    account.outbox.sweep(now=time.time())
    account.hold()
    before = [account.job(unit), account.job(vendor), account.row(vendor)]
    account.restored()
    account.later()
    assert [account.job(unit), account.job(vendor), account.row(vendor)] == before
    assert account.due() == pytest.approx(3600, abs=60)
    account.client.document(f'legal_holds/{account.uid}').update({'active': False})
    account.later(9000)
    assert account.job(unit)['state'] == 'retry' and account.row(vendor)['state'] == 'open'


def test_a_new_deletion_wins_over_the_restart(account, monkeypatch):
    unit = account.admit(3600.0)
    account.stop(unit)
    account.take_back()
    before, mark = account.job(unit), account.mark()
    before_the_write(monkeypatch, account.request)
    assert account.run() == {'deleted_again': 1}
    assert (account.job(unit), account.mark()) == (before, mark)
    assert account.run() == {}
    assert account.job(unit) == before and 'dev' not in account.mark()


@pytest.mark.parametrize('change, outcome', [('hold', 'legal_hold'), ('engine', 'other_engine')])
def test_a_hold_or_another_engine_after_the_last_read_is_seen_by_the_write(account, monkeypatch, change, outcome):
    unit = account.admit(3600.0)
    account.stop(unit)
    account.take_back()
    before = account.job(unit)
    changes = {'hold': account.hold, 'engine': lambda: account.engine('go')}
    before_the_write(monkeypatch, changes[change])
    assert account.run() == {outcome: 1}
    assert account.job(unit) == before


def test_a_unit_that_another_pass_gave_to_a_worker_stays_with_it(account, monkeypatch):
    unit = account.admit(3600.0)
    account.stop(unit)
    account.take_back()
    taken = {'state': 'leased', 'merge_pending': True, 'token': 'worker', 'lease_until': account.now + 900.0}
    gone = {'privacy_blocked_at': DELETE_FIELD, 'privacy_blocked_reason': DELETE_FIELD}
    before_the_write(monkeypatch, lambda: account.change(unit, **taken, **gone))
    assert account.run() == {}
    job = account.job(unit)
    assert {name: job[name] for name in taken} == taken


def test_the_hold_and_the_vendor_row_are_read_in_the_transaction_that_writes(account, monkeypatch):
    unit = account.admit(3600.0, vendor=True)
    account.request()
    account.outbox.sweep(now=time.time())
    account.delete_by_hand('talk', started=account.now - 3600.0)
    account.take_back()
    read, last = DocumentReference.get, {}

    def spied(reference, *args, transaction=None, **kwargs):
        last[reference.parent.id] = transaction is not None
        return read(reference, *args, transaction=transaction, **kwargs)

    monkeypatch.setattr(DocumentReference, 'get', spied)
    assert account.run() == {'deletion': 1}
    assert last['legal_holds'] and last[f'{NAMESPACE}_provider_stt_outbox']
    assert account.job(unit)['state'] == 'privacy_blocked'


def test_a_running_wipe_is_not_touched(account):
    unit = account.admit(3600.0)
    account.stop(unit)
    account.take_back()
    before = account.job(unit)
    account.marker.update({'wipe_status': 'running'})
    deletion_restart.restart_owner(account.uid)
    assert account.job(unit) == before


def test_a_vendor_unit_whose_wake_was_closed_is_sent_once(account):
    unit = account.admit(3600.0, vendor=True)
    token = account.row(unit)['task_token']
    account.request()
    assert account.outbox.claim_key(unit, token, 1800.0, now=time.time()) is Outcome.DISCARDED
    assert account.job(unit)['state'] == 'provider_pending' and account.row(unit)['closed_reason'] == 'privacy_blocked'
    account.restored()
    assert account.wakes == [unit]
    row, job = account.row(unit), account.job(unit)
    assert (row['state'], job['state']) == ('open', 'provider_pending')
    assert (
        job['provider_eligible_at'] > account.now and job['provider_eligibility_source'] == ELIGIBILITY_SOURCE_REDRIVE
    )
    assert row['task_token'] != token
    deletion_restart.restart_owner(account.uid)
    assert account.wakes == [unit] and account.row(unit) == row
    assert isinstance(account.outbox.claim_key(unit, row['task_token'], 1800.0, now=time.time()), Claim)


def test_a_wake_closed_just_after_the_first_pass_is_opened_by_the_next(account):
    unit = account.admit(3600.0, vendor=True)
    account.request()
    account.restored()
    assert account.outbox._discard_blocked(unit, time.time())  # A check from before the restore lands now.
    account.later(600)
    assert account.row(unit)['state'] == 'open' and account.wakes == [unit]


@pytest.mark.parametrize('settled', [False, True], ids=['call-under-way', 'call-settled'])
def test_a_vendor_unit_ended_by_the_fence_never_pays_an_open_call_twice(account, settled):
    unit = account.admit(3600.0, vendor=True)
    protocol = ProviderSttStore(account.store)
    assert protocol.start(unit, 'a' * 32, time.time(), 'modulate')
    if settled:
        refused = VendorAttemptOutcome.ERROR_5XX
        failure = {'stage': 'provider', 'reason': 'provider_failed'}
        settled_as = protocol.settle(
            unit, 'a' * 32, time.time(), failure=failure, attempt_outcome=refused, failover_to=('soniox',)
        )
        assert settled_as == 'failover'
    account.request()
    account.outbox.sweep(now=time.time())
    assert account.store.quarantine_fenced(unit, time.time())
    attempts = account.job(unit)['provider_attempts']
    account.restored()
    job = account.job(unit)
    assert job['state'] == ('provider_pending' if settled else 'provider_running')
    assert job['merge_pending'] and job['provider_attempts'] == attempts and 'privacy_blocked_reason' not in job
    assert account.row(unit)['state'] == 'open'


@pytest.mark.parametrize('trust', [None, 'untrusted'])
def test_a_call_under_way_during_a_short_deletion_still_brings_its_words(account, trust):
    unit, vendor = account.admit(3600.0, vendor=True, trust=trust), ProviderSttStore(account.store)
    assert vendor.start(unit, 'call', time.time(), 'modulate')
    account.request()
    account.outbox.sweep(now=time.time())
    assert account.row(unit)['state'] == 'closed'
    account.take_back()
    assert account.run() == {'restarted': 1}
    assert account.row(unit)['state'] == 'open'
    assert vendor.settle(unit, 'call', time.time(), 'gs://synthetic/result', audio_seconds=30.0) == 'settled'


@pytest.mark.parametrize('sent, outcome', [(None, 'undated'), (60.0, 'restarted')], ids=['given-up', 'just-sent'])
def test_an_undated_unit_goes_on_only_while_its_call_is_awaited(account, sent, outcome):
    unit = account.admit(3600.0, vendor=True, trust='untrusted')
    assert ProviderSttStore(account.store).start(unit, 'call', time.time() - 1000, 'modulate')
    if sent is not None:
        account.change(unit, **{'provider_intent.sent_at': time.time() - sent})
    account.request()
    account.outbox.sweep(now=time.time())
    account.take_back()
    assert account.run() == {outcome: 1}
    assert account.row(unit)['state'] == ('closed' if outcome == 'undated' else 'open')
    assert account.job(unit)['merge_pending'] is (outcome == 'restarted')


def test_a_call_under_way_does_not_bring_back_what_may_not_go_on(account):
    deleted, ended = account.admit(3600.0, vendor=True), account.admit(9000.0, vendor=True, trust='untrusted')
    for unit in (deleted, ended):
        assert ProviderSttStore(account.store).start(unit, 'call', time.time(), 'modulate')
    account.request()
    account.outbox.sweep(now=time.time())
    assert account.store.quarantine_fenced(ended, time.time())
    account.delete_by_hand('neighbour', started=account.now - 3605)
    account.take_back()
    assert account.run() == {'deletion': 1, 'undated': 1}
    assert [account.job(unit)['state'] for unit in (deleted, ended)] == ['privacy_blocked'] * 2


def test_a_vendor_unit_that_is_not_waiting_keeps_its_state(account):
    unit = account.admit(3600.0, vendor=True)
    account.change(unit, state='vendor_held')
    before = account.job(unit)
    account.request()
    account.outbox.sweep(now=time.time())
    account.restored()
    assert account.row(unit)['state'] == 'open' and account.job(unit) == before


def test_a_refused_vendor_unit_leaves_the_owners_merge(account):
    unit, free = account.admit(3600.0, vendor=True), account.admit(9000.0, vendor=True)
    account.request()
    account.outbox.sweep(now=time.time())
    account.take_back()
    account.recording('other-engine', account.now - 3610, 60.0)
    deletion_restart.restart_owner(account.uid)
    job = account.job(unit)
    assert (job['state'], job['merge_pending']) == ('privacy_blocked', False)
    assert job['privacy_blocked_reason'] == 'account_deleted'
    assert account.row(unit)['state'] == 'closed' and account.job(free)['state'] == 'provider_pending'


def test_a_unit_that_waited_for_allowance_is_judged_again(account):
    unit = account.admit(3600.0)
    queue = Scheduler(account.store)
    lease = next(lease for lease in queue.pull(time.time(), limit=8) if lease.item.segment_id == unit)
    held = queue.defer(unit, lease.token, time.time(), held_reason='allowance_exhausted', admission_refused=True)
    assert held and account.job(unit)['state'] == 'allowance_held'
    account.request()
    assert account.store.quarantine_fenced(unit, time.time())
    account.restored()
    row = account.job(unit)
    assert row['state'] == 'retry' and row['compute_decision'] == {'outcome': 'unattempted'}
    assert queue.recover(time.time() + 1) >= 1
    assert account.job(unit)['state'] == 'ready'
    lease = next(lease for lease in queue.pull(time.time() + 2, limit=8) if lease.item.segment_id == unit)
    assert queue.defer(unit, lease.token, time.time() + 3, held_reason='allowance_exhausted', admission_refused=True)
    assert account.job(unit)['state'] == 'allowance_held'


def test_an_allowance_that_was_given_is_not_asked_again(account):
    unit, given = account.admit(3600.0), {'reason': 'unlimited', 'outcome': 'allowed', 'at': 1.0}
    account.stop(unit)
    account.change(unit, compute_decision=given)
    account.restored()
    assert account.job(unit)['state'] == 'retry' and account.job(unit)['compute_decision'] == given


def test_an_old_unit_joins_the_class_of_its_age_and_a_fresh_one_keeps_its_own(account):
    old, fresh = account.admit(14 * 86400.0), account.admit(60.0)
    account.stop(old, fresh)
    account.change(old, priority=0, admitted_priority=DELETE_FIELD, retry_started_at=account.now - 86400)
    account.change(fresh, admitted_priority=DELETE_FIELD)
    account.restored()
    row = account.job(old)
    assert (row['priority'], row['admitted_priority']) == (int(Priority.DEEP), 0)
    assert 'retry_started_at' not in row, 'the wait for its owner is not a retry that lasts'
    assert account.job(fresh)['priority'] == 0 and 'admitted_priority' not in account.job(fresh)


def test_a_later_pass_goes_on_at_the_cursor_and_then_looks_again_at_what_had_to_wait(account):
    held, *others = units = [account.admit(7200.0 - 600 * index) for index in range(3)]
    account.stop(*units)
    account.storage.held = {held}
    account.take_back()
    assert account.run(clock=iter([time.time() + at for at in (0, 0, 100, 100, 100)]).__next__, seconds=50) == {
        'later': 1
    }
    assert account.mark()['dev']['again'] is True
    account.storage.asked.clear()
    account.later()
    assert account.storage.asked == others, 'the pass goes on where the first one stopped'
    account.storage.held = set()
    account.later(7200)
    assert [account.job(unit)['state'] for unit in units] == ['retry'] * 3


def test_a_pass_that_stopped_among_the_vendor_units_does_not_begin_again_at_the_closed_ones(account):
    first, second = account.admit(7200.0, vendor=True), account.admit(5400.0, vendor=True)
    closed = account.admit(3600.0)
    account.stop(closed)
    account.outbox.sweep(now=time.time())
    account.storage.held = {closed}
    account.take_back()
    account.run(clock=lambda: time.time() + (100 if first in account.storage.asked else 0), seconds=50)
    assert account.mark()['dev']['after']['segment_id'] == first
    account.storage.asked.clear()
    account.later()
    assert account.storage.asked == [second]


def test_every_page_is_read_also_behind_units_that_stay_closed(account, monkeypatch):
    monkeypatch.setattr(deletion_restart, 'PAGE', 1)
    monkeypatch.setattr(deletion_restart, 'PASS_SECONDS', 10.0)
    units = [account.admit(7200.0 - 600 * index) for index in range(3)]
    account.stop(*units)
    account.change(units[0], owner_cancelled_at=time.time())
    account.restored()
    assert [account.job(unit)['state'] for unit in units] == ['privacy_blocked', 'retry', 'retry']


def test_units_that_cannot_be_judged_are_given_up_after_a_day_of_walks(account, caplog):
    unit = account.admit(3600.0)
    account.stop(unit)
    account.storage.held = {unit}
    account.restored()
    account.later(2 * 86400)
    assert account.mark()['dev']['walks'] == 2, 'days in which nobody looked are not counted'
    account.walked(deletion_restart.WALKS - 2)
    account.later()
    assert account.due() == pytest.approx(900, abs=60) and 'gave_up' not in caplog.text
    account.later()
    assert 'dev' not in account.mark() and account.job(unit)['state'] == 'privacy_blocked'
    assert 'gave_up' in caplog.text


def test_a_unit_given_up_in_an_earlier_pass_of_the_walk_is_logged(account, caplog):
    held, last = account.admit(7200.0), account.admit(3600.0)
    account.stop(held, last)
    account.storage.held = {held}
    account.take_back()
    account.run(clock=iter([time.time() + at for at in (0, 0, 100, 100)]).__next__, seconds=50)
    account.walked(deletion_restart.WALKS - 1)
    account.later()
    assert account.job(last)['state'] == 'retry' and 'dev' not in account.mark()
    assert 'gave_up' in caplog.text


def test_only_a_whole_walk_counts(account):
    units = [account.admit(7200.0), account.admit(3600.0)]
    account.stop(*units)
    account.storage.held = set(units)
    account.restored()
    account.later()
    account.run(clock=iter([time.time() + at for at in (0, 0, 100, 100)]).__next__, seconds=50)
    mark = account.mark()['dev']
    assert mark['after']['segment_id'] == units[0] and mark['walks'] == 2
    account.hold()
    account.later()
    account.later()
    assert account.mark()['dev']['walks'] == 2 and account.due() > deletion_restart.HOLD_SECONDS - 60
    account.client.document(f'legal_holds/{account.uid}').update({'active': False})
    account.later()
    assert account.mark()['dev']['walks'] == 3
    account.storage.held = set()
    account.later()
    assert [account.job(unit)['state'] for unit in units] == ['retry'] * 2


def test_an_account_that_used_up_a_pass_is_behind_the_others_in_the_next(account, monkeypatch):
    big, small, asked = account, Account(account.client, account.storage, account.wakes), account.storage.asked
    slow = SimpleNamespace(time=lambda: time.time() + (deletion_restart.PASS_SECONDS + 5) * len(asked))
    try:
        units = [big.admit(7200.0 - 600 * index) for index in range(3)]
        big.stop(*units)
        only = small.admit(3600.0)
        small.stop(only)
        big.take_back()
        small.take_back()
        monkeypatch.setattr(deletion_restart, 'time', slow)
        deletion_restart.restart_due()
        assert asked == units[:1]
        deletion_restart.restart_due()
        assert asked == [units[0], only]
    finally:
        small.close()


@pytest.mark.parametrize('engine', ['go', 'to_python'])
def test_a_unit_only_python_merges_waits_while_its_account_is_with_the_other_engine(account, engine):
    target = f'talk-{uuid.uuid4().hex}'
    lane = {'record_lane_owner': 'batch_live_v1', 'private_cloud_sync_enabled': True}
    account.recording(target, account.now - 9000, 30.0, **lane)
    unit, native, vendor = (
        account.admit(3600.0),
        account.admit(9000.0, native=target),
        account.admit(5400.0, vendor=True),
    )
    account.change(native, record_lane_owner='batch_live_v1', **{'projection_binding.record_origin': True})
    account.stop(unit, native, account.admit(12000.0, trust='untrusted'))
    account.outbox.sweep(now=time.time())
    account.engine(engine)
    before = account.job(unit)
    account.take_back()
    account.storage.asked.clear()
    assert account.run() == {'other_engine': 1, 'restarted': 2, 'undated': 1}
    assert unit not in account.storage.asked, 'waiting costs no reads of its own'
    assert account.job(unit) == before and account.job(native)['state'] == 'retry'
    assert account.row(vendor)['state'] == 'open', 'it never left the merge'
    account.walked(deletion_restart.WALKS)
    account.later(3 * 86400)
    account.later(3 * 86400)
    assert account.job(unit) == before and account.due() > deletion_restart.HOLD_SECONDS - 60
    assert account.mark()['dev']['walks'] == deletion_restart.WALKS, 'waiting uses up no walk'
    account.engine('python', 4)
    account.later()
    assert account.job(unit)['state'] == 'retry'


def test_a_long_list_that_waits_for_the_other_engine_is_walked_once_an_hour(account):
    waiting, last = account.admit(7200.0), account.admit(3600.0, trust='untrusted')
    account.stop(waiting, last)
    account.engine('go')
    account.take_back()
    assert account.run(clock=iter([time.time() + at for at in (0, 0, 100, 100)]).__next__, seconds=50) == {
        'other_engine': 1
    }
    account.later()
    assert account.mark()['dev'].get('after') is None, 'the walk is over, and its last pass met no waiting unit'
    assert account.due() > deletion_restart.HOLD_SECONDS - 60


def test_an_account_whose_pass_fails_is_put_off_and_keeps_its_place(account):
    unit = account.admit(3600.0)
    account.stop(unit)
    account.take_back()
    mark = restarts.read(account.client, account.uid, 'dev')
    place = ('a state of another version', 5.0, 'unit')
    kept = replace(mark, after=place, again=True, waits=True, walks=7)
    assert restarts.move(account.client, kept, 'dev', time.time())
    deletion_restart.restart_due()
    assert account.due() == pytest.approx(deletion_restart.RETRY_SECONDS, abs=30)
    assert restarts.read(account.client, account.uid, 'dev') == kept
    account.marker.update({f'{restarts.FIELD}.dev.after.state': 'privacy_blocked'})
    account.later()
    account.later()
    assert account.job(unit)['state'] == 'retry'


def test_each_account_is_judged_by_its_own_engine(account):
    other = Account(account.client, account.storage, account.wakes)
    try:
        moved, stays = account.admit(3600.0), other.admit(3600.0)
        account.stop(moved)
        other.stop(stays)
        account.engine('go')
        account.take_back()
        other.take_back()
        deletion_restart._restart([account.uid, other.uid], account.client, 'dev')
        assert (account.job(moved)['state'], other.job(stays)['state']) == ('privacy_blocked', 'retry')
    finally:
        other.close()


def test_one_failed_read_stops_neither_the_other_units_nor_the_other_accounts(account, monkeypatch, caplog):
    broken, fine = account.admit(7200.0), account.admit(3600.0)
    account.stop(broken, fine)
    read = backlog_release_checks.LiveFacts.deletions

    def failing(facts, uid, limit):
        if account.storage.asked[-1] == broken:
            raise TimeoutError
        return read(facts, uid, limit)

    monkeypatch.setattr(backlog_release_checks.LiveFacts, 'deletions', failing)
    account.take_back()
    assert account.run() == {'later': 1, 'restarted': 1}
    assert (account.job(broken)['state'], account.job(fine)['state']) == ('privacy_blocked', 'retry')
    assert 'outcome=unit_error exception_type=TimeoutError' in caplog.text

    unreadable = account.client.document(f'account_deletions/{account.uid}-other')
    unreadable.set({'wipe_status': 'cancelled', restarts.FIELD: {'dev': {'due_at': datetime.now(timezone.utc)}}})
    other = account.admit(5400.0)
    account.change(other, state='privacy_blocked', merge_pending=False, privacy_blocked_reason='account_deleted')
    try:
        deletion_restart._restart([unreadable.id, account.uid], account.client, 'dev')
    finally:
        unreadable.delete()
    assert account.job(other)['state'] == 'retry'


def test_a_stage_restarts_only_its_own_units(account, monkeypatch):
    unit = account.admit(3600.0)
    account.stop(unit)
    account.take_back()
    for stage in ('local', 'unknown'):
        monkeypatch.setenv('OMI_ENV_STAGE', stage)
        deletion_restart.restart_owner(account.uid)
        deletion_restart.restart_due()
        assert account.job(unit)['state'] == 'privacy_blocked' and set(account.mark()) == {'prod', 'dev'}


def test_the_mark_of_a_later_restore_is_not_moved_and_a_finished_one_not_brought_back(account):
    account.request()
    account.take_back()
    first = restarts.read(account.client, account.uid, 'dev')
    account.request()
    account.take_back()
    before = account.mark()
    assert not restarts.move(account.client, first, 'dev', None) and account.mark() == before
    second = restarts.read(account.client, account.uid, 'dev')
    assert restarts.move(account.client, second, 'dev', None) and set(account.mark()) == {'prod'}
    assert not restarts.move(account.client, second, 'dev', time.time()) and set(account.mark()) == {'prod'}
    assert restarts.read(account.client, account.uid, 'dev') is None and account.run() == {}


def test_the_reads_are_bounded_and_of_one_state(account):
    first, second, waiting = account.admit(7200.0), account.admit(3600.0), account.admit(1800.0)
    account.stop(first, second)
    account.take_back()
    key = owner_key(account.uid)
    page = restarts.units_in_state(account.client, NAMESPACE, key, 'privacy_blocked', 10)
    assert [job['segment_id'] for job in page] == [first, second] and waiting not in page
    assert len(restarts.units_in_state(account.client, NAMESPACE, key, 'privacy_blocked', 1)) == 1
    other = account.client.collection('account_deletions').document(f'{account.uid}-other')
    other.set({restarts.FIELD: {'dev': {'due_at': datetime.now(timezone.utc)}}})
    try:
        assert len(restarts.due_owners(account.client, 'dev', datetime.now(timezone.utc), 1)) == 1
    finally:
        other.delete()


def test_deleted_time_inside_a_kept_recording_stays_deleted(account):
    target = f'talk-{uuid.uuid4().hex}'
    at = lambda moment: datetime.fromtimestamp(moment, timezone.utc)
    lane = {'record_lane_owner': 'batch_live_v1', 'private_cloud_sync_enabled': True}
    account.recording(target, account.now - 3600, 600.0, **lane)
    cut, kept = account.admit(3600.0, native=target), account.admit(3300.0, native=target)
    account.stop(cut, kept)
    spans = [{'start': at(account.now - 3601), 'end': at(account.now - 3500)}]
    account.recording(target, account.now - 3600, 600.0, deleted_spans=spans, **lane)
    account.restored()
    assert [account.job(unit)['state'] for unit in (cut, kept)] == ['privacy_blocked', 'retry']


def test_a_unit_whose_recording_cannot_be_read_waits_for_it(account):
    target = f'talk-{uuid.uuid4().hex}'
    account.recording(target, account.now - 3600, 30.0)
    unit = account.admit(3600.0, native=target)
    account.stop(unit)
    account.user.collection('conversations').document(target).delete()
    account.take_back()
    assert account.run() == {'later': 1}
    account.recording(target, account.now - 3600, 30.0)
    assert account.run() == {'restarted': 1}


def test_a_protection_change_under_way_only_delays_the_restart(account):
    unit = account.admit(3600.0)
    account.stop(unit)
    account.take_back()
    before = account.job(unit)
    account.user.update({'migration_status': {'target_level': 'enhanced'}})
    assert account.run() == {'later': 1} and account.job(unit) == before
    account.user.update({'migration_status': None})
    assert account.run() == {'restarted': 1}


def test_other_units_beside_it_count_only_when_they_give_the_same_sound_words(account):
    cases = {
        'waiting': (dict(offset=0.0), {}, False),
        'began a little earlier': (dict(offset=20.0), {'state': 'committed', 'merge_pending': False}, False),
        'another phone': (dict(offset=0.0, device='phone'), {'state': 'committed', 'merge_pending': False}, True),
        'undated': (dict(offset=0.0, trust='untrusted'), {'state': 'committed', 'merge_pending': False}, True),
        'ended without words': (dict(offset=0.0), {'state': 'dead', 'merge_pending': False}, True),
    }
    units = {name: account.admit(3600.0 * (index + 2)) for index, name in enumerate(cases)}
    account.stop(*units.values())
    account.take_back()
    for index, (how, then, _) in enumerate(cases.values()):
        offset = how.pop('offset')
        beside = account.admit(3600.0 * (index + 2) + offset, **how)
        if then:
            account.change(beside, **then)
    deletion_restart.restart_owner(account.uid)
    went = {name: account.job(unit)['state'] == 'retry' for name, unit in units.items()}
    assert went == {name: expected for name, (_, _, expected) in cases.items()}


def test_of_two_stopped_copies_of_one_sound_one_goes_on(account):
    copies = [account.admit(3600.0), account.admit(3600.0)]
    account.stop(*copies)
    account.restored()
    assert sorted(account.job(unit)['state'] for unit in copies) == ['privacy_blocked', 'retry']


def test_too_many_units_beside_it_to_read_rule_a_restart_out(account, monkeypatch):
    unit = account.admit(3600.0)
    account.admit(3650.0, seconds=20.0)
    account.stop(unit)
    monkeypatch.setattr(deletion_restart, 'NEIGHBOURS', 1)
    account.restored()
    assert account.job(unit)['state'] == 'privacy_blocked'


def test_a_unit_that_changed_after_it_was_read_is_left_to_that_change(account, monkeypatch):
    unit = account.admit(3600.0)
    account.stop(unit)
    account.take_back()
    before_the_write(monkeypatch, lambda: account.change(unit, owner_cancelled_at=1.0))
    before = account.job(unit)
    assert account.run() == {}
    assert account.job(unit) == {**before, 'owner_cancelled_at': 1.0}


def test_units_that_something_else_ended_cost_no_reads(account):
    late, answered, cancelled = account.admit(3600.0), account.admit(7200.0), account.admit(10800.0)
    account.stop(late, answered, cancelled)
    account.change(late, privacy_blocked_reason=DELETE_FIELD, privacy_blocked_at=time.time() + 3600)
    account.change(answered, result={'outcome': 'success'})
    account.change(cancelled, owner_cancelled_at=time.time())
    before = [account.job(unit) for unit in (late, answered, cancelled)]
    account.take_back()
    assert account.run() == {} and account.storage.asked == []
    assert [account.job(unit) for unit in (late, answered, cancelled)] == before


def test_a_unit_that_does_not_say_its_generation_stays_closed(account):
    neither, one = account.admit(3600.0), account.admit(7200.0)
    account.stop(neither, one)
    account.change(neither, privacy_generation=None, **{'projection_binding.privacy_generation': None})
    account.change(one, privacy_generation=None)
    account.restored()
    assert account.job(neither)['state'] == account.job(one)['state'] == 'privacy_blocked'


def test_the_true_reason_is_written_only_on_a_unit_the_deletion_stopped(account, monkeypatch):
    unit, waiting = account.admit(3600.0), account.admit(7200.0)
    account.stop(unit)
    mirrored = []
    monkeypatch.setattr(restarts, 'mirror_refresh', lambda namespace, keys: mirrored.append((namespace, keys)))
    deleted = restarts.BatchPrivacyReason.CONVERSATION_DELETED
    assert not restarts.state_refusal(account.client, NAMESPACE, waiting, deleted)
    assert 'privacy_blocked_reason' not in account.job(waiting)
    assert restarts.state_refusal(account.client, NAMESPACE, unit, deleted)
    assert mirrored == [(NAMESPACE, [('jobs', unit)])]
    assert not restarts.state_refusal(account.client, NAMESPACE, unit, restarts.BatchPrivacyReason.UNKNOWN)
    assert account.job(unit)['privacy_blocked_reason'] == 'conversation_deleted' and len(mirrored) == 1


def test_a_vendor_unit_is_woken_only_when_its_wake_is_gone_or_closed_for_privacy(account):
    done, gone, passed = (account.admit(at, vendor=True) for at in (3600.0, 7200.0, 10800.0))
    account.request()
    account.outbox.sweep(now=time.time())
    outbox = account.client.collection(f'{NAMESPACE}_provider_stt_outbox')
    outbox.document(done).update({'closed_reason': 'processed'})
    outbox.document(gone).delete()
    account.change(passed, merge_pending=False)
    account.take_back()
    assert account.run() == {'restarted': 1}
    assert account.wakes == [gone] and account.row(gone)['state'] == 'open'
    assert account.row(done)['state'] == account.row(passed)['state'] == 'closed'


def test_a_lost_wake_is_left_to_the_outbox_sweep(account, monkeypatch):
    unit = account.admit(3600.0, vendor=True)
    account.request()
    account.outbox.sweep(now=time.time())
    account.take_back()

    def refused(*args):
        raise ConnectionError

    monkeypatch.setattr(
        deletion_restart, 'outbox_for', lambda kind: FirestoreProviderSttOutbox(account.client, create_wake=refused)
    )
    assert account.run() == {'restarted': 1}
    assert account.row(unit)['state'] == 'open'


def test_a_vendor_unit_that_has_to_wait_stays_as_it_is(account):
    unit = account.admit(3600.0, vendor=True)
    account.request()
    account.outbox.sweep(now=time.time())
    account.take_back()
    account.storage.held = {unit}
    before = account.job(unit)
    assert account.run() == {'later': 1}
    assert account.job(unit) == before and account.row(unit)['state'] == 'closed'


def test_a_vendor_unit_that_can_never_go_on_gets_its_own_end(account):
    lane = {'record_lane_owner': 'batch_live_v1', 'private_cloud_sync_enabled': True}
    names = {name: f'{name}-{uuid.uuid4().hex}' for name in ('deleted', 'retained')}
    for index, name in enumerate(names.values()):
        account.recording(name, account.now - 90000 * (index + 1), 30.0, **lane)
    deleted = account.admit(90000.0, vendor=True, native=names['deleted'])
    retained = account.admit(180000.0, vendor=True, native=names['retained'])
    finished = account.admit(3600.0, vendor=True)
    account.request()
    account.outbox.sweep(now=time.time())
    account.take_back()
    before = account.job(retained)
    kept = account.user.collection('conversations').document(names['retained'])
    kept.update({'retained_without_transcription_at': datetime.now(timezone.utc)})
    # The marker names the conversation and an older time: only the unit's own link says that this was deleted.
    account.delete_by_hand(names['deleted'], started=account.now - 900000)
    live = backlog_release_checks.LiveFacts(firestore_client=account.client, storage_client=account.storage)
    moments_before = SimpleNamespace(
        deleted_time=lambda job: None,
        input_refusal=live.input_refusal,
        deletions=live.deletions,
        recordings=live.recordings,
    )
    content = account.job(finished)['projection_binding']['content_id']
    account.user.collection('sync_content_ledger_dev').document(content).update({'status': 'completed'})
    assert account.run(facts=moments_before) == {'conversation_deleted': 1, 'retained': 1, 'superseded': 1}
    row = account.job(deleted)
    assert (row['state'], row['merge_pending']) == ('privacy_blocked', False)
    assert row['privacy_blocked_reason'] == 'conversation_deleted'
    assert account.job(retained) == before
    row = account.job(finished)
    assert (row['state'], row['merge_pending']) == ('provider_superseded', False)


@pytest.mark.parametrize(
    'owner, ordinary, native',
    [
        ({}, True, True),
        ({'batch_engine': 'python', 'batch_engine_epoch': 2}, True, True),
        ({'batch_engine': 'to_go', 'batch_engine_epoch': 2}, True, True),
        ({'batch_engine': 'go', 'batch_engine_epoch': 2}, False, True),
        ({'batch_engine': 'to_python', 'batch_engine_epoch': 2, EXTERNAL_PIN: True}, False, True),
        ({'batch_engine': 'go', 'batch_engine_epoch': 2, EXTERNAL_PIN: 'unreadable'}, False, False),
    ],
)
def test_which_units_the_python_engine_still_commits(owner, ordinary, native):
    binding = {'native_record': True, 'record_origin': True, 'target_conversation_id': 'talk'}
    recording = {'record_lane_owner': 'batch_live_v1', 'conversation_id': 'talk', 'projection_binding': binding}
    assert deletion_restart._merges_here(owner, {'projection_binding': {}}) is ordinary
    assert deletion_restart._merges_here(owner, recording) is native
