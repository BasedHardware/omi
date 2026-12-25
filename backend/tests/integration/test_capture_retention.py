"""Run only against an isolated, empty local emulator."""

from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
from types import SimpleNamespace

from google.api_core.exceptions import FailedPrecondition
from google.cloud import firestore
import pytest
import requests

from config.capture_retention import RETAINED_AT
from database.lifecycle_metrics_queries import in_progress_capture_stock
from scripts import retain_closed_captures as migration
from scripts import retention_control as control

pytestmark = pytest.mark.skipif(
    not os.getenv('FIRESTORE_EMULATOR_HOST', '').startswith('127.0.0.1:'),
    reason='requires a fresh loopback Firestore emulator',
)


def test_guard_rollback_counts_all_markers_from_runbook():
    client = firestore.Client(project='demo-retain-rollback')
    runbook = Path(__file__).resolve().parents[2] / 'docs/runbooks/retain-closed-captures.md'
    rollback = runbook.read_text().split('## Guard rollback\n', 1)[1]
    query = json.loads(rollback.split('```json\n', 1)[1].split('```', 1)[0])
    host = os.environ['FIRESTORE_EMULATOR_HOST']
    url = f'http://{host}/v1/projects/{client.project}/databases/(default)/documents:runAggregationQuery'

    def count():
        response = requests.post(url, json=query, timeout=10)
        response.raise_for_status()
        (result,) = response.json()
        assert result['readTime']
        return result['result']['aggregateFields']['markers']['integerValue']

    client.document('users/a/conversations/unmarked').create({'status': 'in_progress'})
    client.document('users/b/conversations/unmarked').create({'record_audio_closed': True})
    assert count() == '0'
    now = datetime.now(timezone.utc)
    client.document('users/b/conversations/statusless').create({RETAINED_AT: now})
    assert count() == '1'
    client.document('users/a/conversations/marked').create({'status': 'completed', RETAINED_AT: now})
    assert count() == '2'
    client.document('users/b/conversations/null').create({RETAINED_AT: None})
    assert count() == '3'


def test_retained_stock_above_cap():
    client = firestore.Client(project='demo-sca9909')
    rows = client.collection('users').document('synthetic').collection('conversations')
    now = datetime(2026, 12, 19, tzinfo=timezone.utc)
    old = now - timedelta(days=10)
    base = dict(status='in_progress', record_audio_closed=True, finished_at=old)
    for page in range(21):
        batch = client.batch()
        for i in range(500):
            batch.create(rows.document(), {**base, RETAINED_AT: now})
        batch.commit()
    for patch in [
        {RETAINED_AT: None},
        {'finished_at': old - timedelta(days=1)},
        {'finished_at': now - timedelta(hours=2)},
        {'finished_at': now - timedelta(hours=1)},
        {'finished_at': now},
        {'record_audio_closed': False},
        {'record_audio_closed': False, 'finished_at': now - timedelta(minutes=75)},
        {'status': 'completed'},
    ]:
        rows.document().create({**base, **patch})
    rows.document().create({'status': 'in_progress'})
    rows.document().create({**base, 'finished_at': None})
    assert in_progress_capture_stock(client, now.timestamp()) == {
        ('all', 'all'): 8,
        ('all', 'over_1h'): 5,
        ('all', 'over_2h'): 3,
        ('closed', 'over_1h'): 3,
        ('closed', 'over_2h'): 2,
    }

    for page in range(21):
        batch = client.batch()
        for i in range(500):
            batch.create(rows.document(), base)
        batch.commit()
    assert set(in_progress_capture_stock(client, now.timestamp()).values()) == {10_001}


def test_migration_interrupt_retry_race_and_rollback(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(migration, 'fence_record_retention', lambda *args, action: calls.append((args, action)))
    client = firestore.Client(project='demo-retain-migration')
    rows = client.collection('users').document('synthetic').collection('conversations')
    before = migration.CUTOFF - timedelta(microseconds=1)
    base = dict(status='in_progress', record_audio_closed=True, finished_at=before, unrelated='preserve')
    for i in range(52):
        rows.document(f'old{i:02}').create(base)
    for i, patch in enumerate(
        [
            {RETAINED_AT: before},
            {RETAINED_AT: None},
            {'finished_at': migration.CUTOFF},
            {'finished_at': migration.CUTOFF + timedelta(seconds=1)},
            {'finished_at': None},
            {'status': 'completed'},
            {'record_audio_closed': False},
        ]
    ):
        rows.document(f'skip{i}').create({**base, **patch})
    rows.document('missing').create(dict(status='in_progress', record_audio_closed=True))
    original = rows.document('old00').get().to_dict()
    receipt = client.document('users/synthetic/episode_links/old00')
    receipt_time = receipt.get().update_time
    path = tmp_path / 'private.sqlite'
    args = SimpleNamespace(apply=False, rollback=False, pages=1, rate=200, expected_eligible=52)
    with migration.checkpoint(path, True) as db:
        assert migration.run(client, db, args)['scan_complete'] == 0
    db.close()
    db = migration.checkpoint(path, False)
    dry = migration.run(client, db, args)
    assert (dry['scan_complete'], dry['eligible'], dry['skipped'], dry['marked']) == (1, 52, 2, 0)
    assert rows.document('old00').get().to_dict() == original
    control.initialize(client)

    def authorized_run():
        epoch = control.arm(client, control.hold(client), db, args.rollback)
        return migration.run(client, db, args, epoch=epoch)

    args.apply = True
    batch_type = type(client.batch())
    commit = batch_type.commit

    def lose_ack(batch, **kw):
        results = commit(batch, **kw)
        if len(results) > 1:
            raise KeyboardInterrupt
        return results

    with monkeypatch.context() as patch:
        patch.setattr(batch_type, 'commit', lose_ack)
        with pytest.raises(KeyboardInterrupt):
            authorized_run()
    db.close()
    db = migration.checkpoint(path, False)
    args.pages = 3
    assert authorized_run()['marked'] == 52
    assert len(calls) == 52 and all(action == 'block' for _, action in calls)
    assert authorized_run()['remaining'] == 0
    tagged = rows.document('old00').get().to_dict()
    assert tagged.pop(RETAINED_AT)
    assert tagged == original
    assert receipt.get().update_time == receipt_time
    report = migration.readback(client)
    assert (report['marked'], report['residual'], report['post_cutoff'], report['post_cutoff_marked']) == (54, 0, 2, 0)
    args.rollback, args.apply = True, False
    rows.document('old01').update({RETAINED_AT: before})
    with pytest.raises(ValueError):
        authorized_run()
    with monkeypatch.context() as patch:
        patch.setattr(batch_type, 'commit', lose_ack)
        with pytest.raises(KeyboardInterrupt):
            authorized_run()
    db.close()
    db = migration.checkpoint(path, False)
    assert migration.summary(db)['pending'] == 50
    resumed = authorized_run()
    assert (resumed['undone'], resumed['changed'], resumed['pending']) == (51, 1, 0)
    assert authorized_run()['remaining'] == 0
    assert sum(action == 'check-undo' for _, action in calls) == 51
    assert sum(action == 'undo' for _, action in calls) == 51
    assert rows.document('old00').get().to_dict() == original
    assert receipt.get().update_time == receipt_time
    assert rows.document('old01').get().to_dict()[RETAINED_AT] == before
    assert rows.document('skip0').get().to_dict()[RETAINED_AT] == before
    assert migration.readback(client)['residual'] == 51
    db.close()


def test_precondition_rejects_eligibility_race(tmp_path, monkeypatch):
    monkeypatch.setattr(migration, 'fence_record_retention', lambda *args, action: None)
    client = firestore.Client(project='demo-retain-race')
    doc = client.document('users/synthetic/conversations/race')
    doc.create(dict(status='in_progress', record_audio_closed=True, finished_at=migration.CUTOFF - timedelta(days=1)))
    db = migration.checkpoint(tmp_path / 'private.sqlite', True)
    assert not migration.scan_page(client, db)
    control.initialize(client)
    args = SimpleNamespace(apply=True, rollback=False, expected_eligible=1, pages=1, rate=200)
    get_all = client.get_all

    def race(*args, **kwargs):
        snaps = list(get_all(*args, **kwargs))
        doc.update({'status': 'completed'})
        return snaps

    with monkeypatch.context() as patch:
        patch.setattr(client, 'get_all', race)
        with pytest.raises(FailedPrecondition):
            migration.run(client, db, args, epoch=control.arm(client, control.hold(client), db, False))
    with pytest.raises(ValueError):
        migration.run(client, db, args, epoch=control.arm(client, control.hold(client), db, False))
    # The precondition failed after block. Do not discard pending privacy work as drift.
    assert migration.summary(db)['pending'] == 1
    assert control.hold(client).get('state') == 'stopped'
    assert RETAINED_AT not in doc.get().to_dict()
    db.close()
