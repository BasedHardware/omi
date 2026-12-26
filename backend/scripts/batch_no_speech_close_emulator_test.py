"""Closing an old upload without words on a real Firestore: exact undo, kept sound, immediate deletion, the program."""

from datetime import datetime, timedelta, timezone
import csv
import json
import os
from pathlib import Path
import stat
import sys
import uuid

os.environ.setdefault('OMI_ENV_STAGE', 'dev')
BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

pytest_plugins = ['tests.conftest']

from google.cloud import firestore
import pytest

from database import batch_pipeline_purge
from database.batch_no_speech_close import NoSpeechClose
from database.batch_pipeline_store import FirestoreStore
from database.sync_ledger import sync_content_ledger_ref
from scripts import batch_no_speech_close as program
from tests.unit.test_batch_no_speech_close import CONTENT, DAY, JOB, NOW, UID, seed
from utils.batch_pipeline import intake, retention

pytestmark = pytest.mark.integration
NAMESPACE = 'batch_pipeline_dev'
TABLES = ('jobs', 'results', 'artifacts', 'intakes', 'owners', 'control', 'queues')
CLOCKS = {'projection_finish_due_at', 'projection_finish_backoff_step', 'projection_followup_due_at'}


@pytest.fixture
def plane(monkeypatch):
    if not os.getenv('FIRESTORE_EMULATOR_HOST', '').startswith(('127.0.0.1:', 'localhost:')):
        pytest.fail('this proof writes: it needs a loopback Firestore emulator')
    monkeypatch.setenv('OMI_ENV_STAGE', 'dev')
    monkeypatch.setattr(intake, 'experiment', lambda *_: False)
    client = firestore.Client(project=f'demo-close-{uuid.uuid4().hex[:8]}')
    for path, value in seed(NAMESPACE).items():
        record = path[2:3] == ('sync_content_ledger',)  # Its collection is named after the stage.
        (sync_content_ledger_ref(client, UID, CONTENT) if record else client.document('/'.join(path))).set(value)
    retention.CLEANUP.reset()
    yield client, FirestoreStore(NAMESPACE, firestore_client=client)
    retention.CLEANUP.reset()


def everything(client):
    rows = {}
    for table in TABLES:
        rows |= {f'{table}/{row.id}': row.to_dict() for row in client.collection(f'{NAMESPACE}_{table}').stream()}
    person = client.document(f'users/{UID}')
    rows['user'] = person.get().to_dict()
    for group in person.collections():
        rows |= {f'user/{group.id}/{row.id}': row.to_dict() for row in group.stream()}
    return rows


def without_clocks(rows):
    return {key: {name: kept for name, kept in value.items() if name not in CLOCKS} for key, value in rows.items()}


def sweep(store, days):
    """The hourly cleanup, as of so many days after the close. Returns the files it deleted."""
    deleted = []
    retention.CLEANUP.reset()
    retention.cleanup_completed_artifacts(
        store,
        datetime.fromtimestamp(NOW, timezone.utc) + timedelta(days=days),
        delete_uri=lambda _uid, uri: deleted.append(uri) or True,
        read_legal_holds=lambda _limit: [],
    )
    return deleted


def test_close_and_undo_on_the_real_database(plane):
    client, store = plane
    close, before = NoSpeechClose(store), everything(client)
    assert close.close(UID, CONTENT, 'plan', NOW) == 'closed'
    closed = everything(client)
    # Nothing new exists: no card, usage row, queue entry or message to the person.
    assert closed.keys() == before.keys()
    changed, record = {key for key in before if closed[key] != before[key]}, sync_content_ledger_ref(
        client, UID, CONTENT
    )
    assert {key for key in changed if key.startswith('user')} == {f'user/{record.parent.id}/{CONTENT}'}
    answer = intake.durable_status(store, UID, JOB, poll=True)
    assert (answer['status'], answer['failed_segments'], answer['processed_segments']) == ('completed', 0, 3)

    assert close.reopen(UID, CONTENT, 'plan', NOW + DAY) == 'reopened'
    assert without_clocks(everything(client)) == without_clocks(before)
    assert intake.durable_status(store, UID, JOB, poll=True)['status'] == 'processing'


def test_the_cleanup_leaves_the_sound_for_thirty_days(plane):
    client, store = plane
    assert sweep(store, 400) == []  # Before: no end at all.
    assert NoSpeechClose(store).close(UID, CONTENT, 'plan', NOW) == 'closed'
    # What follows every finished upload would shorten this to a day for the pieces on a card.
    for piece in ('talk-1', 'talk-2'):
        retention.expire_completed_segment(store, UID, piece, NOW)
    assert sweep(store, 29.9) == []
    assert sorted(sweep(store, 30.1)) == ['gs://synthetic/quiet', 'gs://synthetic/talk-1']


def test_after_an_undo_the_sound_has_no_end_again(plane):
    _, store = plane
    close = NoSpeechClose(store)
    assert close.close(UID, CONTENT, 'plan', NOW) == 'closed'
    assert close.reopen(UID, CONTENT, 'plan', NOW + 28 * DAY) == 'reopened'
    assert sweep(store, 400) == []


def test_deleting_the_account_does_not_wait_for_the_thirty_days(plane):
    client, store = plane
    assert NoSpeechClose(store).close(UID, CONTENT, 'plan', NOW) == 'closed'
    erased = []
    batch_pipeline_purge.purge_batch_owner(
        UID, firestore_client=client, namespaces=(NAMESPACE,), delete_uri=lambda _uid, uri: erased.append(uri)
    )
    assert {'gs://synthetic/quiet', 'gs://synthetic/talk-1'} <= set(erased)
    assert not list(client.collection(f'{NAMESPACE}_artifacts').stream())


def test_the_program_plans_closes_checks_and_undoes(plane, monkeypatch, tmp_path):
    client, _ = plane
    monkeypatch.setenv('GOOGLE_CLOUD_PROJECT', client.project)
    monkeypatch.setattr(program.time, 'time', lambda: NOW)
    before = everything(client)
    lists = {name: tmp_path / f'{name}.csv' for name in ('other', 'same')}
    for name, account in (('other', 'someone-else'), ('same', UID)):
        with open(lists[name], 'w', newline='') as out:
            csv.writer(out).writerows([['uid'], [account]])

    pieces = tmp_path / 'pieces.json'
    pieces.write_text(json.dumps(['quiet', 'talk-1', 'nowhere']))
    pieces.chmod(0o600)

    def run(step, plan, *more):
        more += ('--pieces', str(pieces)) if step == 'plan' else ()
        return program.main([step, '--stage', 'dev', '--plan', str(tmp_path / plan), *more])

    skipped = run('plan', 'none.json', '--exclude', str(lists['same']))
    assert skipped['uploads'] == {'excluded': 1} and skipped['people'] == 0
    planned = run('plan', 'plan.json', '--exclude', str(lists['other']))
    assert (planned['pieces_named'], planned['uploads'], planned['people'], planned['closes_pieces']) == (
        {'can_close': 1, 'not_parked': 2},
        {'can_close': 1},
        1,
        1,
    )
    assert stat.S_IMODE((tmp_path / 'plan.json').stat().st_mode) == 0o600
    assert UID not in json.dumps(planned)
    assert everything(client) == before
    checksum = ('--checksum', planned['checksum'])

    for wrong in (('--checksum', 'other'), checksum[:1] + (checksum[1][:16],)):
        with pytest.raises(SystemExit, match='not the plan'):
            run('apply', 'plan.json', *wrong, '--exclude', str(lists['other']))
    assert run('check', 'plan.json', *checksum) == {'uploads': {'open_partial': 1}}
    assert run('apply', 'plan.json', *checksum, '--exclude', str(lists['same'])) == {'uploads': {'excluded': 1}}
    assert everything(client) == before

    assert run('apply', 'plan.json', *checksum, '--exclude', str(lists['other'])) == {'uploads': {'closed': 1}}
    assert run('apply', 'plan.json', *checksum, '--exclude', str(lists['other'])) == {'uploads': {'already': 1}}
    assert run('check', 'plan.json', *checksum) == {'uploads': {'closed_sound_kept': 1}}
    assert run('undo', 'plan.json', *checksum, '--exclude', str(lists['same'])) == {'uploads': {'excluded': 1}}
    assert run('undo', 'plan.json', *checksum, '--exclude', str(lists['other'])) == {'uploads': {'reopened': 1}}
    assert without_clocks(everything(client)) == without_clocks(before)
