"""The late Go upload repair on real Firestore transactions; isolated loopback emulator only."""

from concurrent.futures import ThreadPoolExecutor, wait
import os
from uuid import uuid4

from google.auth.credentials import AnonymousCredentials
from google.cloud import firestore
import pytest

from scripts import repair_go_late_uploads as repair
from tests.unit.test_repair_go_late_uploads import card, stored
from utils.conversations import home_step

pytestmark = pytest.mark.skipif(
    not os.getenv('FIRESTORE_EMULATOR_HOST', '').startswith(('127.0.0.1:', 'localhost:')),
    reason='isolated loopback Firestore emulator required',
)


@pytest.fixture
def client():
    return firestore.Client(project=f'demo-late-{uuid4().hex[:12]}', credentials=AnonymousCredentials())


def rows_of(client):
    return client.collection('users').document('synthetic-owner').collection('conversations')


def run(client, **options):
    return repair.run_repair(client, repair.Reads(500), apply=True, **options)


def test_the_repair_marks_a_late_row_and_leaves_a_repeated_one(client):
    rows = rows_of(client)
    late, repeated = stored('late'), stored('repeated', case='on_another_card')
    rows.document('late').set(late)
    assert repair.plan_reads(client, repair.Reads(500))['rows_to_scan'] == 1
    assert run(client)['outcomes'] == {'shown': 1}
    row = rows.document('late').get().to_dict()
    assert home_step.classify(row) == home_step.READY and row['home_sort_at'] == late['home_sort_at']
    rows.document('late').delete()

    rows.document('card').set(card(repeated, repeated['transcript_segments'][0]['text']))
    rows.document('repeated').set(repeated)
    before = rows.document('repeated').get()
    assert run(client)['outcomes'] == {'on_another_card': 1}
    assert rows.document('repeated').get().update_time == before.update_time


@pytest.mark.parametrize('change', ['deleted', 'removed'])
def test_a_deletion_between_the_scan_and_the_transaction_wins(client, monkeypatch, change):
    reference = rows_of(client).document('go')
    reference.set(stored())
    original = repair.repair_row

    def deleted_first(*args, **kwargs):
        reference.update({'deleted': True}) if change == 'deleted' else reference.delete()
        return original(*args, **kwargs)

    monkeypatch.setattr(repair, 'repair_row', deleted_first)
    assert run(client)['outcomes'] == {'deleted': 1}
    after = reference.get()
    assert after.exists is (change == 'deleted') and (after.to_dict() or {}).get('processing_tier') is None


def test_a_row_removed_inside_the_transaction_is_never_written_back(client, monkeypatch):
    """The owner's delete starts after the transaction read the row and before it commits."""
    reference = rows_of(client).document('go')
    reference.set(stored())
    original = repair.historical_update
    with ThreadPoolExecutor(1) as owner:
        deletes = []

        def removed(*args):
            if not deletes:
                deletes.append(owner.submit(reference.delete))
                wait(deletes, timeout=0.5)  # It may finish now, or wait for the transaction.
            return original(*args)

        monkeypatch.setattr(repair, 'historical_update', removed)
        result = run(client)
        deletes[0].result()
    assert not reference.get().exists
    assert set(result['outcomes']) <= {'shown', 'deleted', 'conflict'}
