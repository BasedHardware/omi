"""An upload the keep-source setting lets through costs its owner no minutes; every other upload is charged once.

Real receipts, accounting and completion transactions; only the plan lookup and the hourly/monthly merge
writes (Firestore increments the strict fixture does not model) are recorded instead of applied.
"""

from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from config.policy import ProjectionPolicy
from database import llm_usage
from database.batch_pipeline_projection import ProjectionBlocked, ProjectionStore
from database.batch_pipeline_projection_usage import ALLOWANCE_WAIVED
from models.users import PlanType, Subscription
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestoreTransaction
from tests.unit.test_batch_pipeline_projection_followup import followup, owner_claim  # noqa: F401
from tests.unit.test_batch_pipeline_quarantine_recovery import ledger_row, row, setup  # noqa: F401
from utils import subscription
from utils.batch_pipeline.contracts import WorkItem
from utils.batch_pipeline.scheduler import owner_key

GOOD, FREED = 60, 120
BASIC_CAP = 18_000  # 300 min
PLUS_CAP = 90_000  # 1,500 min


@pytest.fixture
def upload(setup, monkeypatch):
    """Two pieces of one upload: ``good`` is ready, ``bad`` still has to land."""
    client, store, binding, *_ = setup
    charges: dict[str, list[int]] = {'hourly_usage': [], 'monthly_usage_totals': []}
    write = StrictFirestoreTransaction.set

    def record(tx, ref, data, merge=False):
        if len(ref.path) == 4 and ref.path[2] in charges:
            counts = data.get('totals', data)
            assert merge and counts['transcription_seconds'].value == counts['speech_seconds'].value
            charges[ref.path[2]].append(counts['transcription_seconds'].value)
            return None
        return write(tx, ref, data, merge=merge)

    monkeypatch.setattr(StrictFirestoreTransaction, 'set', record)
    monkeypatch.setattr(llm_usage, 'resolve_usage_plan_id', lambda *_, **__: 'synthetic-plan')
    row(client, 'results', 'good')['projection']['speech_seconds'] = GOOD
    client.rows['batch_pipeline_prod_intakes', binding.job_id] = {'owner_id': binding.owner_id}

    def charged():
        assert charges['hourly_usage'] == charges['monthly_usage_totals']
        return sum(charges['hourly_usage'])

    def land(*, waive, now=103):
        """The held piece gets its text and finishes, as ``finish_part`` does after the bridge answers."""
        result = {'segment_id': 'bad', 'result_uri': 'gs://synthetic/bad', 'outcome': 'success'}
        row(client).update(state='committed', recovery_state='recovered', result=result)
        client.rows['batch_pipeline_prod_results', 'bad'] = {
            'protocol_version': 1,
            'segment_id': 'bad',
            'owner_key': owner_key(binding.owner_id),
            'capture_at': 1,
            'previous_segment_id': 'good',
            'late_capture': True,
            'result': result,
            'projection_state': 'pending',
        }
        worker = ProjectionStore(store)
        session = worker.session('bad', binding, now - 1)

        def assign(transaction):
            session.prepare(transaction)
            session.speech_seconds = FREED
            session.persist(transaction)

        worker.run(assign)
        worker.ready('bad', binding, now, **({'waive_allowance': True} if waive else {}))

    def finish(now):
        """One worker attempt on its own store: accounting, then the completion transaction."""
        worker = ProjectionStore(store)
        accounting = worker.prepare_accounting(binding, now)
        return accounting, worker.complete('bad', binding, now, accounting)

    return SimpleNamespace(**locals())


def ledger(upload):
    return ledger_row(upload.client, upload.binding)


def test_an_ordinary_upload_is_charged_exactly_once(upload):
    upload.land(waive=False)
    stale = ProjectionStore(upload.store).prepare_accounting(upload.binding, 104)
    accounting, result = upload.finish(104)
    assert result['failed_segments'] == 0 and accounting['fair_use_seconds'] == GOOD + FREED
    assert upload.charged() == GOOD + FREED
    assert ledger(upload)['allowance_billed_seconds'] == GOOD + FREED
    assert ALLOWANCE_WAIVED not in ledger(upload)
    # A retry, and a second worker that prepared its charge before the first one committed.
    assert upload.finish(105)[1] == result
    assert ProjectionStore(upload.store).complete('bad', upload.binding, 106, stale) == result
    assert upload.charged() == GOOD + FREED


def test_a_freed_upload_is_never_charged_by_a_retry_or_a_second_worker(upload):
    upload.land(waive=True)
    assert ledger(upload)[ALLOWANCE_WAIVED] is True
    accounting, result = upload.finish(104)
    assert result['failed_segments'] == 0
    assert (accounting['billing_hours'], accounting['billing_delta'], accounting['fair_use_seconds']) == ({}, 0, 0.0)
    settled = ledger(upload)
    assert settled['status'] == 'completed' and settled['usage_committed_at']
    # The speech is on record as settled, with nothing billed, so nothing is left over to charge later.
    assert (settled['usage_committed_seconds'], settled['allowance_billed_seconds']) == (GOOD + FREED, 0)
    assert settled['usage_steps'] == [0.0]
    for now in (105, 106 + 40 * 86400):
        assert upload.finish(now)[1] == result
    assert upload.charged() == 0


def test_accounting_prepared_before_the_waiver_cannot_charge_after_it(upload):
    upload.land(waive=False)
    stale = ProjectionStore(upload.store).prepare_accounting(upload.binding, 104)
    assert stale['billing_delta'] == GOOD + FREED
    ledger(upload)[ALLOWANCE_WAIVED] = True
    ProjectionStore(upload.store).complete('bad', upload.binding, 105, stale)
    assert upload.charged() == 0
    assert ledger(upload)['usage_committed_seconds'] == GOOD + FREED and ledger(upload)['usage_steps'] == [0.0]


def test_a_later_correction_of_a_freed_upload_charges_nothing(upload):
    """More speech is recognised after the close, then the ledger is reopened as a partial and closed again."""
    upload.land(waive=True)
    upload.finish(104)
    row(upload.client, 'results', 'bad')['projection']['speech_seconds'] = FREED + 300
    accounting, _ = upload.finish(105)
    assert accounting['billing_hours'] == {} and upload.charged() == 0
    settled = ledger(upload)
    settled.update(status='partial')
    worker = ProjectionStore(upload.store)
    again = worker.prepare_accounting(upload.binding, 106)
    assert again['billing_hours'] == {} and again['charged'] == GOOD + FREED
    worker._commit_usage(
        upload.client.transaction(),
        worker.session('bad', upload.binding, 106).ledger_ref,
        settled,
        upload.binding,
        again,
        again['seconds'],
        106,
    )
    assert upload.charged() == 0 and ledger(upload)['allowance_billed_seconds'] == 0


def test_what_a_partial_charged_stays_and_the_freed_rest_is_free(upload):
    row(upload.client)['recovery_state'] = 'failed_held'
    worker = ProjectionStore(upload.store)
    partial = worker.prepare_accounting(upload.binding, 101, held=True)
    assert worker.complete_partial(upload.binding, 101, partial)[0]['outcome'] == 'partial'
    assert upload.charged() == GOOD  # That speech was ordinary when it landed.
    upload.land(waive=True)
    accounting, result = upload.finish(104)
    assert result['failed_segments'] == 0 and accounting['billing_hours'] == {}
    assert upload.charged() == GOOD
    assert ledger(upload)['allowance_billed_seconds'] == GOOD and ledger(upload)['usage_steps'] == [0.0, GOOD]
    upload.finish(105)
    assert upload.charged() == GOOD


def test_the_whole_upload_is_free_when_its_freed_piece_landed_before_a_partial(upload):
    """The refusal kept every sibling waiting, so the waiver covers the upload and outlives the partial."""
    ledger(upload)[ALLOWANCE_WAIVED] = True
    row(upload.client)['recovery_state'] = 'failed_held'
    worker = ProjectionStore(upload.store)
    partial = worker.prepare_accounting(upload.binding, 101, held=True)
    result, steps = worker.complete_partial(upload.binding, 101, partial)
    assert result['outcome'] == 'partial' and steps == ([0.0], [])
    upload.land(waive=False)
    upload.finish(104)
    assert upload.charged() == 0 and ledger(upload)[ALLOWANCE_WAIVED] is True


def test_a_refused_receipt_write_leaves_no_waiver(upload):
    with pytest.raises(ProjectionBlocked):
        ProjectionStore(upload.store).ready('bad', upload.binding, 103, waive_allowance=True)
    assert ALLOWANCE_WAIVED not in ledger(upload)


@pytest.mark.parametrize('plan, cap', [(PlanType.basic, BASIC_CAP), (PlanType.plus, PLUS_CAP)])
@pytest.mark.parametrize('waive', [True, False])
def test_free_and_plus_at_their_limit(upload, monkeypatch, plan, cap, waive):
    """One second short of the cap: a freed upload leaves that second, an ordinary one spends it."""
    monkeypatch.setattr(subscription, '_percentage_pairing_window', lambda *_, **__: False)
    monkeypatch.setattr(subscription, '_shadow_allowance', lambda *_: None)
    monkeypatch.setattr(subscription, 'is_marketplace_reviewer', lambda _: False)

    def allowance(used):
        return subscription.resolve_transcription_allowance(
            'uid',
            subscription=Subscription(plan=plan),
            usage={'transcription_seconds': used + upload.charged()},
            byok_active=False,
            support_credit=None,
            enforce=False,
        )

    assert allowance(cap - 1).managed and not allowance(cap).managed
    upload.land(waive=waive)
    upload.finish(104)
    assert upload.charged() == (0 if waive else GOOD + FREED)
    after = allowance(cap - 1)
    assert after.limit_seconds == cap
    assert (after.managed, after.remaining_seconds) == ((True, 1) if waive else (False, 0))
    assert not allowance(cap).managed


# --- the receipt that carries the waiver ----------------------------------------------------------


@pytest.mark.parametrize('waive', [True, False])
@pytest.mark.parametrize('notes_deferred', [False, True])
def test_the_waiver_commits_with_the_enrichment_receipt(upload, monkeypatch, waive, notes_deferred):
    from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
    from utils.sync import reprocess

    client = StrictFirestore()
    store = ProjectionStore(Mock(client=client))
    ref = client.collection('ledger').document('content')
    ref.create({'status': 'processing', 'record_notes_after_complete': notes_deferred})
    session = Mock(job={'priority': 0}, ledger=ref.get().to_dict(), ledger_ref=ref)
    session.receipt.return_value = {'state': 'persisted'}
    session.write_receipt.return_value = False
    monkeypatch.setattr(store, 'session', lambda *a, **k: session)
    monkeypatch.setattr(store, 'run', lambda operation, **_: operation(client.transaction()))
    monkeypatch.setattr(store, '_mirror', lambda *_: None)
    monkeypatch.setattr(reprocess, 'owns_runtime', lambda: True)
    monkeypatch.setattr(reprocess, '_enqueue', Mock())
    store.mark_enrichment('segment', upload.binding, 0, 'c', 'en', policy=ProjectionPolicy(), waive_allowance=waive)
    transaction = session.write_receipt.call_args.args[0]
    assert ((ref.path, {ALLOWANCE_WAIVED: True}) in transaction.updates) is waive
    assert ref.get().to_dict().get(ALLOWANCE_WAIVED, False) is waive


def _part(followup, enrich):  # noqa: F811
    fields = WorkItem.__dataclass_fields__
    item = WorkItem(**{key: value for key, value in followup.jobs['head'].items() if key in fields})
    receipt = {**followup.receipts['head'], 'enrichment_required': enrich}
    return item, replace(followup.binding, native_record=False), receipt


@pytest.mark.asyncio
@pytest.mark.parametrize('kept', [True, False])
@pytest.mark.parametrize('enrich', [True, False])
async def test_both_finish_paths_waive_only_what_the_bridge_kept(followup, monkeypatch, kept, enrich):  # noqa: F811
    from utils.sync import bridge

    def finish(_owner, cid, *, on_custody_keep, **_):
        if kept:
            on_custody_keep()
        return cid

    monkeypatch.setattr(bridge, 'finish_sync_bridges', finish)
    store = followup.projector.store
    store.settle_deleted_output = Mock()
    write = store.mark_enrichment if enrich else store.ready
    item, binding, receipt = _part(followup, enrich)

    await followup.runner.finish_part(item, binding, receipt, None)
    followup.projector.finish_part(item, binding, receipt, None)

    assert write.call_count == 2
    for call in write.call_args_list:
        assert call.kwargs.get('waive_allowance', False) is kept
