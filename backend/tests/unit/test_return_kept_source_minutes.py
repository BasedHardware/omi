"""Minutes a kept source cost come back exactly once, only after a count was approved, and never below zero.

Synthetic owners in an in-memory store; the real charge transaction books the minutes that are given back.
"""

from collections import Counter
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import hashlib
import json
import sys

import pytest

from config.sync_finalize import CUSTODY_KEEP_EXCLUDED_OWNERS_ENV, CUSTODY_KEEPS_SOURCE_OWNERS_ENV
from database import batch_pipeline_backfill_usage, kept_source_minutes, llm_usage, monthly_usage_totals
from database.batch_pipeline_projection import ProjectionStore
from database.batch_pipeline_projection_usage import ALLOWANCE_WAIVED, commit_usage
from database.kept_source_minutes import RETURNED_AT, RETURNED_SECONDS, check_charge, find_charges, give_back
from database.sync_ledger import sync_content_ledger_ref
from scripts import return_kept_source_minutes as cli
from tests.unit.fixtures.shadow_usage_firestore import Doc, Store, Transaction
from utils.batch_pipeline.contracts import ProjectionBinding

UID = 'synthetic-owner'
SINCE = datetime(2026, 12, 20, 0, 26, tzinfo=timezone.utc)
CHARGED = datetime(2026, 12, 21, 9, 30, tzinfo=timezone.utc)
HOUR = f'users/{UID}/hourly_usage/2026-12-21-09'
MONTH = f'users/{UID}/monthly_usage_totals/2026-12'
NS = 'batch_pipeline_prod'


class World:
    """One owner whose uploads were charged by the real accounting and the real charge transaction."""

    def __init__(self, monkeypatch):
        self.db = Store({f'users/{UID}': {'exists': True}})
        self.holds: dict[str, object] = {}
        monkeypatch.setattr(llm_usage, 'resolve_usage_plan_id', lambda *_, **__: 'basic')
        self.store = ProjectionStore(type('Data', (), {'client': self.db, 'namespace': NS})())

    def charge(self, name, *, seconds=(60, 120), text=SINCE - timedelta(days=9), at=CHARGED, stuck=True, **job):
        ids = tuple(f'{name}-{index}' for index in range(len(seconds)))
        binding = ProjectionBinding(UID, f'job-{name}', f'content-{name}', ids)
        ref = sync_content_ledger_ref(self.db, UID, binding.content_id)
        self.db.docs[ref.path] = {'status': 'processing', 'batch_pipeline': {'segment_ids': list(ids)}}
        self.db.docs[f'users/{UID}/conversations/source-{name}'] = {
            'transcript': 'never read',
            **({'sync_bridge_pending': {'expires_at': 9e9}} if stuck else {}),
        }
        for sid, value in zip(ids, seconds):
            self.db.docs[f'{NS}_results/{sid}'] = {
                'projection_state': 'ready',
                'projection': {
                    'state': 'ready',
                    'speech_seconds': float(value),
                    'persisted_at': text.timestamp(),
                    'conversation_id': f'source-{name}',
                },
            }
            clocks = {'enqueued_at': at.timestamp() - 60, 'capture_at': at.timestamp() - 120}
            hint = {**binding.__dict__, 'segment_ids': list(ids)}
            self.db.docs[f'{NS}_jobs/{sid}'] = {'projection_binding': hint, **clocks, **job}
        accounting = self.store.prepare_accounting(binding, at.timestamp())
        assert sum(accounting['charged_hours'].values()) == accounting['billing_delta'] == sum(seconds)
        transaction = Transaction()
        ledger = ref.get().to_dict()
        commit_usage(
            self.db,
            transaction,
            ref,
            ledger,
            binding,
            accounting,
            accounting['seconds'],
            at.timestamp(),
            monthly_usage_totals.queue_increment,
        )
        transaction.commit()
        self.db.docs[ref.path]['status'] = 'completed'
        return ref

    def ready_month(self, month='2026-12'):
        self.db.docs[f'users/{UID}/monthly_usage_totals/{month}']['ready'] = True

    def used(self, path=HOUR):
        row = self.db.docs[path]
        counts = row.get('totals', row)
        assert counts['transcription_seconds'] == counts['speech_seconds']
        return counts['transcription_seconds']

    def find(self):
        return find_charges(self.store, UID, SINCE)


@pytest.fixture
def world(monkeypatch):
    monkeypatch.setenv('OMI_ENV_STAGE', 'prod')
    # The shared fake's documents have no ``update``; a transaction here only updates top-level fields.
    monkeypatch.setattr(Doc, 'update', lambda ref, data: ref.store.docs[ref.path].update(data), raising=False)

    @contextmanager
    def fence(*_, **__):
        yield

    monkeypatch.setattr(batch_pipeline_backfill_usage, 'publication_fence', fence)
    monkeypatch.setattr(batch_pipeline_backfill_usage, 'writing', fence)
    return World(monkeypatch)


def test_a_late_charge_of_a_stuck_upload_comes_back_once(world):
    ref = world.charge('stuck')
    world.charge('normal', seconds=(300,), stuck=False)
    world.ready_month()
    assert (world.used(), world.used(MONTH)) == (480, 480)
    before = dict(world.db.docs)
    [charge], skipped = world.find()
    assert (charge.hours, skipped) == ({'2026-12-21-09': 180}, Counter())
    assert check_charge(world.db, UID, charge) and world.db.docs == before  # finding and proving write nothing

    assert give_back(world.db, UID, charge) is True
    assert (world.used(), world.used(MONTH)) == (300, 300)
    assert world.db.docs[MONTH]['days']['21']['transcription_seconds'] == 300
    assert world.db.docs[HOUR]['plan_usage']['basic']['transcription_seconds'] == 300
    row = world.db.docs[ref.path]
    assert (row[RETURNED_SECONDS], row[ALLOWANCE_WAIVED], row['allowance_billed_seconds']) == (180, True, 180)
    assert row[RETURNED_AT] and row['status'] == 'completed'

    # The same finding again, and a fresh search, give nothing back a second time.
    assert give_back(world.db, UID, charge) is False
    assert world.find() == ([], Counter(already_returned=1))
    assert (world.used(), world.used(MONTH)) == (300, 300)


def test_an_old_upload_is_returned_to_the_month_it_was_charged_to(world):
    november = datetime(2026, 11, 10, tzinfo=timezone.utc).timestamp()
    world.charge('old', seconds=(90,), enqueued_at=november, capture_at=november)
    path = f'users/{UID}/hourly_usage/2026-11-30-23'
    assert world.used(path) == 90
    [charge], _ = world.find()
    assert give_back(world.db, UID, charge)
    assert world.used(path) == world.used(f'users/{UID}/monthly_usage_totals/2026-11') == 0
    assert HOUR not in world.db.docs


@pytest.mark.parametrize(
    'text,expected',
    [
        (CHARGED - timedelta(minutes=10), 'ordinary'),  # charged as promptly as any other upload
        (CHARGED - timedelta(hours=2), None),
        (SINCE - timedelta(minutes=1), None),
    ],
)
def test_only_an_upload_that_waited_is_owed(world, text, expected):
    world.charge('one', text=text)
    found, skipped = world.find()
    assert (len(found), skipped) == ((0, Counter({expected: 1})) if expected else (1, Counter()))


def test_a_charge_that_does_not_add_up_is_left_alone(world):
    ref = world.charge('odd')
    world.db.docs[ref.path]['allowance_billed_seconds'] = 179
    assert world.find() == ([], Counter(unproven=1))


@pytest.mark.parametrize('short', ['hour', 'plan', 'day', 'total'])
def test_no_counter_goes_below_zero(world, short):
    world.charge('one')
    world.ready_month()
    [charge], _ = world.find()
    hour, month = world.db.docs[HOUR], world.db.docs[MONTH]
    counts = {
        'hour': hour,
        'plan': hour['plan_usage']['basic'],
        'day': month['days']['21'],
        'total': month['totals'],
    }[short]
    counts['speech_seconds'] = 179
    assert check_charge(world.db, UID, charge) is False
    assert give_back(world.db, UID, charge) is False
    assert hour['transcription_seconds'] == month['totals']['transcription_seconds'] == 180


@pytest.mark.parametrize(
    'change', [{'status': 'partial'}, {'allowance_billed_seconds': 200}, {'usage_committed_at': SINCE}]
)
def test_a_charge_that_changed_after_it_was_found_is_not_returned(world, change):
    ref = world.charge('one')
    [charge], _ = world.find()
    world.db.docs[ref.path].update(change)
    assert give_back(world.db, UID, charge) is False
    assert world.used() == 180 and RETURNED_AT not in world.db.docs[ref.path]


@pytest.fixture
def run(world, monkeypatch, tmp_path, capsys):
    owners = tmp_path / 'owners.json'
    owners.write_text(json.dumps([UID]))
    owners.chmod(0o600)
    monkeypatch.setenv(CUSTODY_KEEPS_SOURCE_OWNERS_ENV, '*')
    monkeypatch.setenv(CUSTODY_KEEP_EXCLUDED_OWNERS_ENV, 'count:0')
    monkeypatch.setenv('OMI_BACKEND_RELEASE_SHA', 'a' * 40)
    monkeypatch.delenv('FIRESTORE_EMULATOR_HOST', raising=False)
    monkeypatch.setattr(cli.logging, 'disable', lambda _: None)
    monkeypatch.setattr(cli, 'FirestoreStore', lambda _: world.store.store)

    def hold(uid, **_):
        value = world.holds.get(uid)
        if isinstance(value, Exception):
            raise value
        return value

    monkeypatch.setattr(cli, 'read_legal_hold', hold)

    def execute(*arguments, tier=None):
        monkeypatch.setenv('GCP_AGENT_TIER', tier or ('prod-operator' if '--apply' in arguments else 'ro-prod'))
        base = ['x', '--stage', 'prod', '--since', SINCE.isoformat(), '--owners-file', str(owners)]
        monkeypatch.setattr(sys, 'argv', [*base, *arguments])
        code = cli.main()
        output = capsys.readouterr().out
        assert UID not in output
        return code, [json.loads(line) for line in output.splitlines()]

    execute.owners = owners
    return execute


def test_counting_is_the_default_and_writes_nothing(world, run):
    world.charge('one')
    before = json.dumps(world.db.docs, default=str, sort_keys=True)
    code, [report] = run()
    assert (code, report['mode'], report['uploads'], report['seconds'], report['accounts']) == (0, 'count', 1, 180, 1)
    assert json.dumps(world.db.docs, default=str, sort_keys=True) == before


def test_writing_needs_the_approved_count(world, run):
    world.charge('one')
    for arguments in (['--apply'], ['--approved', '1:180'], ['--apply', '--approved', 'yes']):
        with pytest.raises(SystemExit):
            run(*arguments)
    for tier in ('ro-prod', 'other'):
        with pytest.raises(SystemExit):
            run('--apply', '--approved', '1:180', tier=tier)
    # More was found than was approved: nothing at all is written.
    for approved in ('0:180', '1:179'):
        code, output = run('--apply', '--approved', approved)
        assert code == 2 and output[-1] == {'mode': 'refused', 'reason': 'more_than_approved'}
    assert world.used() == 180
    code, output = run('--apply', '--approved', '1:180')
    assert code == 0 and output[-1] == {'mode': 'apply', 'seconds_returned': 180, 'uploads_returned': 1}
    # The same approval again finds nothing left.
    code, output = run('--apply', '--approved', '1:180')
    assert output[0]['uploads'] == 0 and output[-1]['mode'] == 'apply' and world.used() == 0


@pytest.mark.parametrize(
    'hold,excluded,label',
    [
        ({'active': True}, None, 'accounts_on_hold'),
        ({}, None, 'accounts_on_hold'),
        (RuntimeError('unreadable'), None, 'accounts_hold_unreadable'),
        (None, '', 'accounts_not_admitted'),
        (None, 'self', 'accounts_not_admitted'),
    ],
)
def test_held_and_excluded_accounts_are_only_counted(world, run, monkeypatch, hold, excluded, label):
    world.charge('one')
    world.holds[UID] = hold
    if excluded is not None:
        value = f'count:1,{hashlib.sha256(UID.encode()).hexdigest()[:12]}' if excluded else ''
        monkeypatch.setenv(CUSTODY_KEEP_EXCLUDED_OWNERS_ENV, value)
    _, output = run('--apply', '--approved', '9:9999')
    assert output[0][label] == 1 and output[0]['uploads'] == 0
    assert world.used() == 180


def test_a_hold_placed_after_the_count_stops_the_write(world, run, monkeypatch):
    world.charge('one')
    real = cli.count

    def count_then_hold(*args):
        result = real(*args)
        world.holds[UID] = {'active': True}
        return result

    monkeypatch.setattr(cli, 'count', count_then_hold)
    _, output = run('--apply', '--approved', '1:180')
    assert output[-1] == {'mode': 'apply', 'seconds_returned': 0, 'uploads_changed': 1}
    assert world.used() == 180


def test_the_owners_file_must_be_private(run):
    run.owners.chmod(0o644)
    with pytest.raises(ValueError):
        run()


def test_no_text_is_read():
    fields = [*kept_source_minutes._LEDGER_FIELDS, *kept_source_minutes._RESULT_FIELDS]
    assert not [name for name in fields if 'transcript' in name or 'text' in name or 'uri' in name]
