"""A page is free only if for over 72 h its very sound was here and its owner had minutes left. All else is charged."""

from dataclasses import replace
from datetime import datetime, timezone
import logging
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from config.monthly_usage import usage_month_epoch
from config.plan_catalog import allocation_limit
from database import llm_usage
from database import record_custody_append as custody
from database.batch_pipeline_projection import ProjectionStore
from database.sync_ledger import BATCH_PARTIAL_STATUS
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
from tests.unit.test_record_partial import audio, finish, pending, source  # noqa: F401
from utils.batch_pipeline import idle_metrics, late_part, record_partial
from utils.batch_pipeline.contracts import ProjectionBinding
from utils.batch_pipeline.record_lease_append import wake_partial
from utils.other.gcs_audio_discovery import list_chunk_inventory

NOW = datetime(2027, 1, 20, 12, tzinfo=timezone.utc).timestamp()
HOUR = 3600
JOBS, RESULTS, INTAKES = (f'batch_pipeline_dev_{name}' for name in ('jobs', 'results', 'intakes'))
LEDGER = ('users', 'owner', 'sync_content_ledger', 'content')


def paid(rows, uid, since):
    stamp = datetime.fromtimestamp(since, timezone.utc)
    rows['users', uid].update(
        paid_term_since=stamp,
        stripe_customer_id='cus_owner',
        subscription=dict(
            plan='plus',
            status='active',
            stripe_subscription_id='sub_paid',
            paid_term_customer='cus_owner',
            current_period_start=int(since),
            current_period_end=int(since) + 31 * 86400,
        ),
    )
    rows['users', uid, 'monthly_usage_totals', stamp.strftime('%Y-%m')] = {
        'totals': {'transcription_seconds': 10},
        'ready': True,
        'schema_version': 1,
        'epoch': usage_month_epoch(),
        'days': {},
        'rebuilt_at': stamp,
    }


@pytest.fixture
def minutes(monkeypatch):
    monkeypatch.setattr(llm_usage, 'resolve_usage_plan_id', lambda *args, **kwargs: 'plan')


@pytest.fixture
def page(monkeypatch, minutes):
    """Two units of 30 s speech each, admitted an hour ago. Sound and minutes were there for ten days."""
    monkeypatch.setenv('OMI_ENV_STAGE', 'prod')
    rows = {
        ('users', 'owner'): {},
        (INTAKES, 'bp_content'): {
            'owner_id': 'owner',
            'server_batch_only': True,
            'record_partial_parent': 'recording',
            'record_partial_wait': {'received_at': NOW - 240 * HOUR},
            'record_ranges': [{'start': NOW - 241 * HOUR, 'end': NOW - 241 * HOUR + 30}],
        },
        (JOBS, 'recording'): {'partial_run': {}},
        LEDGER: {'status': 'processing', 'job_id': 'bp_content'},
    }
    paid(rows, 'owner', NOW - 250 * HOUR)
    for unit in ('a', 'b'):
        rows[JOBS, unit] = {'priority': 0, 'enqueued_at': NOW - HOUR, 'capture_at': NOW - 241 * HOUR}
        rows[RESULTS, unit] = {'projection': {'state': 'ready', 'speech_seconds': 30}}
    binding = ProjectionBinding(
        'owner', 'bp_content', 'content', ('a', 'b'), record_origin=True, native_record=True, partial_record=True
    )
    store = ProjectionStore(SimpleNamespace(client=StrictFirestore(rows), namespace='batch_pipeline_dev'))
    rows = store.client.rows
    return SimpleNamespace(
        store=store,
        binding=binding,
        rows=rows,
        wait=rows[INTAKES, 'bp_content'],
        owner=rows['users', 'owner'],
        month=rows['users', 'owner', 'monthly_usage_totals', '2027-01'],
    )


def commit(page, accounting, status, now=NOW):
    """The real charge write. Returns the seconds charged by it."""
    client, tx = page.store.client, Mock()
    ref = client.collection('users').document('owner').collection('sync_content_ledger').document('content')
    page.store._commit_usage(tx, ref, page.rows[LEDGER], page.binding, accounting, accounting['seconds'], now)
    page.rows[LEDGER].update(tx.update.call_args.args[1], status=status)
    hourly = [call.args[1] for call in tx.set.call_args_list if 'hourly_usage' in call.args[0].path]
    return sum(update['transcription_seconds'].value for update in hourly)


def test_a_late_part_is_not_charged(page):
    accounting = page.store.prepare_accounting(page.binding, NOW)
    assert accounting['billing_hours'] == {} and accounting['billing_delta'] == 0
    assert accounting['late_part_seconds'] == 60
    assert accounting['fair_use_seconds'] == 0  # Like every late unit, it is not speech spoken now.
    assert commit(page, accounting, 'completed') == 0
    ledger = page.rows[LEDGER]
    assert ledger['usage_committed_seconds'] == 60 and ledger['allowance_billed_seconds'] == 0


@pytest.mark.parametrize('age, charged', [(1, 60), (72 * HOUR, 60), (72 * HOUR + 1, 0)])
def test_exact_age(page, age, charged):
    page.wait['record_partial_wait']['received_at'] = NOW - age
    accounting = page.store.prepare_accounting(page.binding, NOW)
    assert (accounting['billing_delta'], accounting['late_part_seconds']) == (charged, 60 - charged)
    assert accounting['late_part_charged'] is None
    assert accounting['fair_use_seconds'] == charged


@pytest.mark.parametrize(
    'case,why',
    [
        ('admitted before this rule', 'admitted_before'),
        ('unknown sound', 'unknown_arrival'),
        ('free plan', 'no_minutes'),
        ('intake gone', 'admitted_before'),
        ('parent key gone', 'unproven'),
        ('bad wait', 'unproven'),
        ('not a partial recording', None),
    ],
)
def test_everything_unproven_is_charged_as_before(page, case, why):
    binding = page.binding
    if case == 'admitted before this rule':  # An old recording alone is no reason: its age is not looked at.
        del page.wait['record_partial_wait']
        page.rows[JOBS, 'recording']['enqueued_at'] = NOW - 240 * HOUR
    elif case == 'unknown sound':
        page.wait['record_partial_wait']['received_at'] = None
    elif case == 'free plan':
        page.owner['subscription']['plan'] = 'basic'
    elif case == 'intake gone':
        del page.rows[INTAKES, 'bp_content']
        binding = replace(binding, native_record=False)
    elif case == 'bad wait':
        page.wait['record_partial_wait'] = 'old'
    elif case == 'parent key gone':
        del page.wait['record_partial_parent']
    else:
        binding = replace(binding, partial_record=False)
    accounting = page.store.prepare_accounting(binding, NOW)
    assert accounting['billing_delta'] == 60 and accounting['late_part_seconds'] == 0
    assert accounting['late_part_charged'] == (why and (why, 'plan'))


@pytest.mark.parametrize('known', ['admitted before this rule', 'unknown sound'])
@pytest.mark.parametrize('hours,counted', [(72, False), (72.01, True)])
def test_sound_captured_in_the_last_72_hours_is_not_counted_as_late(page, known, hours, counted):
    """Without an arrival time the capture time still tells new sound from sound that may have waited."""
    if known == 'unknown sound':
        page.wait['record_partial_wait']['received_at'] = None
    else:
        del page.wait['record_partial_wait']
    page.wait['record_ranges'].append({'start': NOW - hours * HOUR - 30, 'end': NOW - hours * HOUR})
    accounting = page.store.prepare_accounting(page.binding, NOW)
    assert accounting['billing_delta'] == 60 and bool(accounting['late_part_charged']) == counted


@pytest.mark.parametrize('unit', ['a', 'b'])
def test_a_page_with_a_unit_that_was_held_for_minutes_is_charged(page, minutes, unit):
    """The hold is over and everything else looks the same as before it."""
    page.rows[JOBS, unit]['allowance_held_at'] = NOW - 90 * HOUR
    accounting = page.store.prepare_accounting(page.binding, NOW)
    assert accounting['billing_delta'] == 60 and accounting['late_part_charged'] == ('held_for_minutes', 'plan')


@pytest.mark.parametrize(
    'change',
    [
        {'status': 'inactive'},
        {'prepaid': True},
        {'plan': 'future-plan'},
        {'provider': 'play'},
        {'stripe_subscription_id': 'pi_trial'},
        {'current_period_end': int(NOW)},
        {'current_period_start': int(NOW - 200 * HOUR)},
        {'current_period_start': 0},
        {'current_period_end': int(NOW) + 365 * 86400},
        {'paid_term_customer': 'cus_other'},
        {'paid_term_customer': None},
    ],
)
def test_paid_term_must_cover_the_wait(page, change):
    page.owner['subscription'].update(change)
    assert page.store.prepare_accounting(page.binding, NOW)['billing_delta'] == 60


@pytest.mark.parametrize(
    'change',
    [
        {'ready': False},
        {'epoch': 'other'},
        {'totals': {}},
        {'totals': {'transcription_seconds': -1}},
        {'totals': {'transcription_seconds': allocation_limit('plus', 'transcription')}},
        {'rebuilt_at': datetime.fromtimestamp(NOW - 200 * HOUR, timezone.utc)},
        {'rebuilt_at': None},
    ],
)
def test_unproved_or_exhausted_month(page, change):
    page.month.update(change)
    assert page.store.prepare_accounting(page.binding, NOW)['billing_delta'] == 60


def test_month_rollover_cannot_prove_last_month(page):
    page.wait['record_partial_wait']['received_at'] = NOW - 21 * 86400
    page.owner['subscription']['current_period_start'] = int(NOW - 22 * 86400)
    page.owner['subscription']['current_period_end'] = int(NOW + 86400)
    page.month['rebuilt_at'] = page.owner['paid_term_since'] = datetime.fromtimestamp(1, timezone.utc)
    assert page.store.prepare_accounting(page.binding, NOW)['billing_delta'] == 60


def test_matching_unrecognized_customer_is_not_proof(page):
    page.owner['stripe_customer_id'] = page.owner['subscription']['paid_term_customer'] = 'other'
    assert page.store.prepare_accounting(page.binding, NOW)['billing_delta'] == 60


def test_daily_use_and_unrelated_owner_writes_do_not_cost_the_late_part(page):
    for day in range(1, 10):
        page.owner['language'] = 'en' if day % 2 else 'de'
        page.month['totals']['transcription_seconds'] += 600
    assert page.store.prepare_accounting(page.binding, NOW)['billing_delta'] == 0


@pytest.mark.parametrize('case', ['held', 'erased', 'missing', 'prior partial', 'prior usage'])
def test_incomplete_history_keeps_the_ordinary_charge(page, case):
    if case == 'erased':
        page.rows[RESULTS, 'b']['projection_state'] = 'erased'
    if case == 'missing':
        del page.rows[JOBS, 'b']
    if case == 'prior partial':
        page.rows[LEDGER]['status'] = BATCH_PARTIAL_STATUS
    if case == 'prior usage':
        page.rows[LEDGER]['usage_committed_at'] = datetime.fromtimestamp(NOW - HOUR, timezone.utc)
    accounting = page.store.prepare_accounting(page.binding, NOW, held=case == 'held')
    assert accounting['billing_delta'] == (30 if case == 'erased' else 60)


def test_earlier_partial_and_late_remainder_are_each_charged_once(page):
    first = page.store.prepare_accounting(replace(page.binding, segment_ids=('a',)), NOW, held=True)
    assert commit(page, first, BATCH_PARTIAL_STATUS) == 30
    rest = page.store.prepare_accounting(page.binding, NOW + 60)
    assert commit(page, rest, 'completed', NOW + 60) == 30
    assert page.rows[LEDGER]['allowance_billed_seconds'] == page.rows[LEDGER]['usage_committed_seconds'] == 60


def test_the_newest_sound_of_a_page_counts_and_one_unknown_makes_it_unknown():
    received = late_part.received_times(
        [
            {'path': 'old', 'generation': 1, 'created_at': 10},
            {'path': 'pack', 'generation': '2', 'raw_created_at': 30},
            {'path': 'undated', 'generation': 3},
        ]
    )

    def unit(*refs):
        return (0, 1, [{'path': path, 'generation': generation} for path, generation in refs])

    assert late_part.newest_received([unit(('old', 1)), unit(('pack', 2), ('old', 1))], received) == 30
    assert late_part.newest_received([unit(('old', 1)), unit(('undated', 3))], received) is None
    assert late_part.newest_received([unit(('old', 2))], received) is None  # Another version of the same object.


def test_the_listing_reports_the_storage_servers_clock():
    created = datetime(2027, 1, 5, tzinfo=timezone.utc)
    blob = SimpleNamespace(name='chunks/u/c/100.000.opus', size=1, generation=1, metadata={}, time_created=created)
    bucket = Mock(**{'list_blobs.return_value': [blob]})
    bucket.name = 'primary'
    options = dict.fromkeys(
        ['timeout', 'retry', 'deadline', 'max_count', 'raw_memo', 'listing_memo', 'playback_sources', 'list_raw']
    )
    flags = dict.fromkeys(['source_identity', 'require_archive', 'include_raw', 'include_archive', 'strict_refresh'])
    client = Mock(**{'bucket.return_value': bucket})
    listed = list_chunk_inventory(client, 'primary', None, 'u', 'c', source_metadata=True, **options, **flags)
    assert [chunk['created_at'] for chunk in listed] == [created.timestamp()]


# From the upload to the charge, through the real plan, admission and accounting.


@pytest.fixture
def recording(source, audio, minutes, monkeypatch):  # noqa: F811
    monkeypatch.setattr(record_partial.config, 'PAGE_UNITS', 1)
    paid(source[1].rows, 'synthetic', START - 2 * HOUR)
    return SimpleNamespace(source=source, audio=audio, rows=source[1].rows)


def upload(recording, capture_at, received_at):
    recording.audio.add(capture_at)
    recording.audio.chunks[-1]['created_at'] = received_at


def content(recording):
    return record_partial.page_content(pending(recording.source)['partial_run'])


def charge(recording, now, speech=30):
    """What the page the run stands on is charged."""
    jobs = [row for (table, *_), row in recording.rows.items() if table == JOBS and row.get('projection_binding')]
    raw = next(
        row['projection_binding'] for row in jobs if row['projection_binding']['content_id'] == content(recording)
    )
    binding = ProjectionBinding(**{**raw, 'segment_ids': tuple(raw['segment_ids'])})
    for unit in binding.segment_ids:
        recording.rows[JOBS, unit]['enqueued_at'] = now - 60
        recording.rows[RESULTS, unit] = {'projection': {'state': 'ready', 'speech_seconds': speech}}
    recording.rows[INTAKES, binding.job_id]['server_batch_only'] = True
    accounting = ProjectionStore(recording.source[0]).prepare_accounting(binding, now)
    return accounting['billing_delta'], accounting['fair_use_seconds']


async def settle(recording, now):
    key = 'synthetic/' + content(recording)
    recording.source[0].run(lambda tx: tx.put('content', key, {'status': 'completed'}))
    await recording.audio.drain(now=now)


async def wait_hourly(recording, start, hours):
    for hour in range(1, hours + 1):
        await recording.audio.drain(now=start + hour * HOUR)


START = datetime(2027, 1, 5, tzinfo=timezone.utc).timestamp()


def begin(recording):
    """The recording is registered at START. Its age alone must never make a page free."""
    assert finish(recording.source) == 'partial_finished'
    job = pending(recording.source)
    job['enqueued_at'] = START
    recording.source[0].run(lambda tx: tx.put('jobs', job['segment_id'], job))


async def test_a_page_that_waited_behind_another_one_is_free(recording):
    for capture in (100, 200):
        upload(recording, capture, START - HOUR)
    begin(recording)
    await recording.audio.drain(now=START)
    await recording.audio.drain(now=START)
    assert charge(recording, START + 60) == (30, 30)
    await wait_hourly(recording, START, 80)
    now = START + 80 * HOUR
    await settle(recording, now)
    await recording.audio.drain(now=now)
    assert charge(recording, now + 60) == (0, 0)


async def test_sound_uploaded_today_into_an_old_recording_is_charged(recording, monkeypatch):
    """The recording and its first file are ten days old, the new sound is not."""
    monkeypatch.setenv('RECORD_TOKEN_LEASE_MODE', 'serve')
    monkeypatch.setenv('RECORD_TOKEN_LEASE_MODE_SERVE_PERCENT', '100')
    upload(recording, 100, START)
    begin(recording)
    await recording.audio.drain(now=START)
    await recording.audio.drain(now=START)
    await settle(recording, START)
    today = START + 240 * HOUR
    assert custody.begin('synthetic', 'record', 'custody:late', firestore_client=recording.source[1])
    upload(recording, 105, today)
    assert custody.finish('synthetic', 'record', 'custody:late', accepted=True, firestore_client=recording.source[1])
    await recording.audio.drain(now=today)
    await recording.audio.drain(now=today)
    run = pending(recording.source)['partial_run']
    assert run['generation'] == 2
    assert charge(recording, today + 60) == (30, 30)


async def test_each_page_has_the_age_of_its_own_sound(recording):
    """Sound stored after ten hours and sound stored after ten days are planned together, on two pages."""
    upload(recording, 100, START)
    begin(recording)
    await recording.audio.drain(now=START)
    await recording.audio.drain(now=START)
    today = START + 240 * HOUR
    await wait_hourly(recording, START, 240)
    await settle(recording, today)
    upload(recording, 200, START + 10 * HOUR)
    upload(recording, 300, today)
    wake_partial(recording.source[0], 'synthetic', 'record', today)
    await recording.audio.drain(now=today)
    await recording.audio.drain(now=today)
    assert charge(recording, today + 60) == (0, 0)
    await settle(recording, today)
    await recording.audio.drain(now=today)
    assert charge(recording, today + 60) == (30, 30)


@pytest.mark.parametrize('admitted_after', [0, 71])
async def test_a_page_that_waited_for_its_owners_minutes_is_charged(recording, minutes, admitted_after):
    upload(recording, 100, START)
    begin(recording)
    await recording.audio.drain(now=START)
    await recording.audio.drain(now=START + admitted_after * HOUR)
    # The minutes ran out, the units waited, and a new plan let them go on.
    recording.rows['users', 'synthetic']['subscription'] = {'plan': 'unlimited', 'status': 'active'}
    assert charge(recording, START + 73 * HOUR) == (30, 30)


async def test_a_page_behind_one_that_waited_for_minutes_is_charged(recording, minutes):
    for capture in (100, 200):
        upload(recording, capture, START - HOUR)
    begin(recording)
    await recording.audio.drain(now=START)
    await recording.audio.drain(now=START)
    await wait_hourly(recording, START, 80)
    recording.rows['users', 'synthetic']['subscription'] = {'plan': 'unlimited', 'status': 'active'}
    now = START + 81 * HOUR
    await settle(recording, now)
    await recording.audio.drain(now=now)
    assert charge(recording, now + 60) == (30, 30)


@pytest.fixture
def planned_before(recording, monkeypatch):
    """Two pages planned by the code before this rule: no arrival times in the plan, no mark on the run."""
    original = recording.audio.artifacts.stage_record_plan

    def before(seed, plan, **kwargs):
        plan.pop('page_received_at')
        return original(seed, plan, **kwargs)

    async def plan(received_at):
        for capture in (100, 200):
            upload(recording, capture, received_at)
        begin(recording)
        with monkeypatch.context() as patch:
            patch.setattr(recording.audio.artifacts, 'stage_record_plan', before)
            await recording.audio.drain(now=START)
        listed = Mock(side_effect=lambda *args, **kwargs: list(recording.audio.chunks))
        monkeypatch.setattr(record_partial, 'list_audio_chunks', listed)
        await recording.audio.drain(now=START)
        return listed

    return plan


async def test_a_recording_that_waited_when_the_rule_went_live_is_free_once_its_minutes_are_proven(
    recording, planned_before
):
    listed = await planned_before(START - HOUR)
    assert charge(recording, START + 60) == (30, 30)  # The sound is still new.
    assert listed.call_count == 1
    await wait_hourly(recording, START, 80)
    now = START + 80 * HOUR
    await settle(recording, now)
    assert listed.call_count == 1  # Once per page, when it is admitted.
    await recording.audio.drain(now=now)
    assert listed.call_count == 2
    assert charge(recording, now + 60) == (0, 0)


async def test_a_new_plan_lists_the_sound_only_for_itself(recording, monkeypatch):
    upload(recording, 100, START)
    begin(recording)
    listed = Mock(side_effect=lambda *args, **kwargs: list(recording.audio.chunks))
    monkeypatch.setattr(record_partial, 'list_audio_chunks', listed)
    await recording.audio.drain(now=START)
    await recording.audio.drain(now=START)
    assert recording.rows[INTAKES, 'bp_' + content(recording)]['record_partial_wait']['received_at'] == START
    assert listed.call_count == 1


async def test_new_sound_in_a_plan_from_before_the_rule_is_charged(recording, planned_before):
    await planned_before(START)
    assert charge(recording, START + 60) == (30, 30)
    wait = recording.rows[INTAKES, 'bp_' + content(recording)]['record_partial_wait']
    assert wait['received_at'] == START


async def test_a_failed_listing_does_not_hold_the_page_back(recording, planned_before):
    listed = await planned_before(START - HOUR)
    await wait_hourly(recording, START, 80)
    now = START + 80 * HOUR
    await settle(recording, now)
    listed.side_effect = RuntimeError('synthetic')
    await recording.audio.drain(now=now)
    assert recording.rows[INTAKES, 'bp_' + content(recording)]['record_partial_wait']['received_at'] is None
    assert charge(recording, now + 60) == (30, 30)


def charged_late(reason):
    return idle_metrics.LATE_PART_CHARGED.labels(reason, 'plan')._value.get()


def test_charged_seconds_are_counted_by_missing_proof_and_plan(page):
    first = page.store.prepare_accounting(replace(page.binding, segment_ids=('a',)), NOW, held=True)
    before = charged_late('unproven')
    commit(page, first, BATCH_PARTIAL_STATUS)
    idle_metrics.observe_billing(first, NOW)
    assert charged_late('unproven') == before + 30
    rest = page.store.prepare_accounting(page.binding, NOW + 60)  # Only what this step charges.
    commit(page, rest, 'completed', NOW + 60)
    idle_metrics.observe_billing(rest, NOW)
    assert charged_late('unproven') == before + 60
    idle_metrics.observe_billing(
        page.store.prepare_accounting(page.binding, NOW + 120), NOW
    )  # A replay charges nothing.
    assert charged_late('unproven') == before + 60


def test_a_free_page_is_not_counted_as_charged(page):
    accounting = page.store.prepare_accounting(page.binding, NOW)
    assert accounting['late_part_charged'] is None


def test_uncharged_seconds_are_counted_without_identities(page, caplog):
    accounting = page.store.prepare_accounting(page.binding, NOW)
    before = idle_metrics.LATE_PART._value.get()
    with caplog.at_level(logging.INFO, logger=idle_metrics.__name__):
        idle_metrics.observe_billing(accounting, NOW)
        idle_metrics.observe_billing({**accounting, 'late_part_seconds': 0}, NOW)
        idle_metrics.observe_billing({**accounting, 'source_deleted': True}, NOW)
        idle_metrics.observe_billing({}, NOW)
    assert idle_metrics.LATE_PART._value.get() == before + 60
    assert [record.getMessage() for record in caplog.records] == ['event=batch_late_part_unbilled seconds=60']


@pytest.mark.parametrize('changed', [True, False])
def test_a_committed_completion_reports_them_once(page, monkeypatch, changed):
    accounting = page.store.prepare_accounting(page.binding, NOW)
    seen = []
    monkeypatch.setattr(idle_metrics, 'observe_billing', lambda *args: seen.append(args))
    monkeypatch.setattr(page.store, 'policy', lambda segment: None)
    monkeypatch.setattr(page.store, 'run', lambda commit, policy=None: ({}, changed, 60))
    monkeypatch.setattr(page.store, '_settle_allowance', lambda *args, **kwargs: None)
    page.store.complete('a', page.binding, NOW, accounting)
    assert seen == ([(accounting, NOW)] if changed else [])


@pytest.mark.parametrize('changed', [True, False])
def test_a_page_charged_while_a_unit_is_held_reports_them_once(page, monkeypatch, changed):
    accounting = page.store.prepare_accounting(replace(page.binding, segment_ids=('a',)), NOW, held=True)
    outcome = ({'held_segments': 1}, ([0.0], []))
    before = idle_metrics.LATE_PART._value.get()
    monkeypatch.setattr(page.store, 'run', lambda commit: (outcome, changed, ['a']))
    monkeypatch.setattr(page.store, '_settle_allowance', lambda *args, **kwargs: None)
    assert page.store.complete_partial(page.binding, NOW, accounting) == outcome
    assert idle_metrics.LATE_PART._value.get() == before


@pytest.fixture
def settlement(page, monkeypatch):
    from tests.unit.fixtures.strict_firestore_transaction import StrictFirestoreDocument, StrictFirestoreTransaction
    from tests.unit.test_batch_pipeline_projection import native_finish_completion
    from utils import fair_use

    del page.rows[LEDGER]
    complete, _, receipts = native_finish_completion(
        monkeypatch, page.store.client, 'owner', None, 2, admitted_binding=page.binding, namespace='batch_pipeline_dev'
    )
    for receipt in receipts:
        receipt['speech_seconds'] = 30
    original = StrictFirestoreDocument.get
    real_set = StrictFirestoreTransaction.set
    probe = SimpleNamespace(complete=complete, server=NOW, fail=None, reads=[], hourly=[], speech=Mock())
    monkeypatch.setattr(fair_use, 'record_speech_ms', probe.speech)

    def read(ref, *a, **kw):
        snapshot = original(ref, *a, **kw)
        if kw.get('transaction') is not None:
            snapshot.read_time = datetime.fromtimestamp(probe.server, timezone.utc)
            if ref.path in (('users', 'owner'), (INTAKES, page.binding.job_id)) or 'monthly_usage_totals' in ref.path:
                probe.reads.append((ref.path, kw.get('timeout'), kw.get('retry', 'default')))
                if probe.fail in ref.path:
                    raise TimeoutError('synthetic')
        return snapshot

    def capture(tx, ref, data, *, merge=False):
        if merge and ref.path[-2] in ('hourly_usage', 'monthly_usage_totals'):
            tx._assert_reference_belongs(ref)
            tx.has_written = True
            if ref.path[-2] == 'hourly_usage':
                probe.hourly.append(data['transcription_seconds'].value)
            return
        return real_set(tx, ref, data, merge=merge)

    monkeypatch.setattr(StrictFirestoreDocument, 'get', read)
    monkeypatch.setattr(StrictFirestoreTransaction, 'set', capture)
    return probe


@pytest.mark.parametrize(
    'change', ['usage', 'cancel', 'restored', 'held', 'arrival', 'fast clock', 'slow clock', 'month end', 'stable']
)
def test_settlement_rechecks_proof_in_the_ledger_transaction(page, settlement, change):
    page.wait['record_partial_wait']['received_at'] = NOW - 72 * HOUR - 1
    accounting = page.store.prepare_accounting(page.binding, NOW)
    assert accounting['late_part_seconds'] == 60
    if change == 'usage':
        page.month['totals']['transcription_seconds'] = allocation_limit('plus', 'transcription')
    if change == 'cancel':
        page.owner['subscription']['plan'] = 'basic'
    if change == 'restored':
        page.owner['paid_term_since'] = datetime.fromtimestamp(NOW - 1, timezone.utc)
    if change == 'held':
        page.rows[JOBS, 'b']['allowance_held_at'] = NOW - 1
    if change == 'arrival':
        page.wait['record_partial_wait']['received_at'] = NOW
    if change == 'fast clock':
        settlement.server = NOW - 1
    if change == 'slow clock':
        page.owner['subscription']['current_period_end'] = int(NOW) + 600
        settlement.server = NOW + 300
    if change == 'month end':
        settlement.server = datetime(2027, 2, 1, tzinfo=timezone.utc).timestamp() - 300
    settlement.complete(NOW, accounting)
    debit = 0 if change == 'stable' else 60
    row = page.rows[LEDGER]
    assert row['status'] == 'completed' and row['usage_committed_seconds'] == 60
    assert row['allowance_billed_seconds'] == sum(settlement.hourly) == debit
    if debit:
        assert settlement.speech.call_args.args == ('owner', 60000)
    else:
        settlement.speech.assert_not_called()
        assert len(settlement.reads) == 3
        assert all(timeout == 1 and retry is None for _, timeout, retry in settlement.reads)


@pytest.mark.parametrize('fail', ['users', INTAKES, 'monthly_usage_totals'])
def test_repeated_transaction_read_timeout_finishes_on_first_attempt(page, settlement, fail):
    # Keep the fault active across five independent processing ledgers, including a replay of each.
    initial = dict(page.rows[LEDGER])
    settlement.fail = fail
    for attempt in range(1, 6):
        page.rows[LEDGER] = dict(initial)
        accounting = page.store.prepare_accounting(page.binding, NOW)
        settlement.complete(NOW, accounting)
        assert page.rows[LEDGER]['status'] == 'completed'
        assert page.rows[LEDGER]['allowance_billed_seconds'] == 60
        settlement.complete(NOW, accounting)
        assert settlement.hourly == [60] * attempt
    assert sum(fail in path for path, *_ in settlement.reads) == 5
    assert all(call.kwargs['idempotency_key'] == page.binding.content_id for call in settlement.speech.call_args_list)


def test_crash_before_commit_cannot_put_waived_seconds_in_the_live_limit(page, settlement, monkeypatch):
    from utils.batch_pipeline.projection import record_speech

    with monkeypatch.context() as patch:
        patch.setattr(late_part.monthly_usage_totals, 'month_ref', Mock(side_effect=TimeoutError('synthetic')))
        attempt = page.store.prepare_accounting(page.binding, NOW)
    assert attempt['billing_delta'] == 60
    record_speech(page.binding, attempt, NOW)
    # The worker dies before it can call complete. The next worker can prove eligibility.
    retry = page.store.prepare_accounting(page.binding, NOW + 1)
    record_speech(page.binding, retry, NOW + 1)
    settlement.complete(NOW + 1, retry)
    settlement.complete(NOW + 2, attempt)
    assert page.rows[LEDGER]['usage_steps'] == [0.0] and not settlement.hourly
    settlement.speech.assert_not_called()


def test_crash_after_charge_replays_only_the_committed_step(page, settlement):
    accounting = page.store.prepare_accounting(page.binding, NOW)
    settlement.fail = 'monthly_usage_totals'
    settlement.speech.side_effect = TimeoutError('crash after commit')
    with pytest.raises(TimeoutError):
        settlement.complete(NOW, accounting)
    settlement.speech.side_effect = None
    settlement.fail = None
    settlement.complete(NOW + 1, accounting)
    first, replay = settlement.speech.call_args_list
    assert first == replay and first.args == ('owner', 60000)
    assert first.kwargs['idempotency_key'] == page.binding.content_id
    assert settlement.hourly == [60]


@pytest.mark.parametrize('state', ['quarantined', 'quarantine_parked', 'assignment'])
def test_held_sibling_without_a_ready_receipt_then_redrive(page, state):
    page.rows[JOBS, 'b'].update(allowance_held_at=NOW - 30, state=state, recovery_state='failed_held')
    if state == 'assignment':
        page.rows[JOBS, 'b']['recovery_state'] = 'held'
        page.rows[RESULTS, 'b']['projection']['state'] = 'quarantined'
    else:
        del page.rows[RESULTS, 'b']
    first = page.store.prepare_accounting(page.binding, NOW, held=True)
    assert commit(page, first, BATCH_PARTIAL_STATUS) == 30
    page.rows[RESULTS, 'b'] = {'projection': {'state': 'ready', 'speech_seconds': 30}}
    rest = page.store.prepare_accounting(page.binding, NOW + 60)
    assert commit(page, rest, 'completed', NOW + 60) == 30
    assert page.rows[LEDGER]['allowance_billed_seconds'] == 60


@pytest.mark.parametrize(
    'claim', [{'checked_at': NOW}, {'since': NOW - 240 * HOUR, 'generation': 'old', 'proven_at': NOW}]
)
def test_concurrent_or_stale_claim_neither_denies_nor_proves_coverage(page, claim):
    page.rows[JOBS, 'recording']['partial_run']['minutes'] = claim
    assert page.store.prepare_accounting(page.binding, NOW)['billing_delta'] == 0
    page.owner['paid_term_since'] = datetime.fromtimestamp(NOW - HOUR, timezone.utc)
    assert page.store.prepare_accounting(page.binding, NOW)['billing_delta'] == 60


def test_hourly_overwrite_invalidates_proof_until_the_next_verified_window(page, monkeypatch):
    from database import monthly_usage_totals as totals
    from tests.unit.fixtures.shadow_usage_firestore import Store

    now = datetime.fromtimestamp(NOW, timezone.utc)
    path = 'users/owner/monthly_usage_totals/2027-01'
    store = Store({'users/owner': page.owner, path: page.month})
    user = store.collection('users').document('owner')
    batch = store.batch()
    totals.queue_invalidation(batch, user, now)
    batch.commit()
    page.month.update(store.docs[path])
    assert page.store.prepare_accounting(page.binding, NOW)['billing_delta'] == 60
    monkeypatch.setattr(totals, '_month_rows', lambda *_: [])
    totals._rebuild(store.transaction(), user, now, usage_month_epoch(), firestore_client=store)
    rebuilt = store.docs[path]
    assert rebuilt['ready'] and rebuilt['rebuilt_at'] == totals.firestore.SERVER_TIMESTAMP
    page.month.update(rebuilt, rebuilt_at=now)
    assert page.store.prepare_accounting(page.binding, NOW)['billing_delta'] == 60


@pytest.mark.parametrize('value', [None, False, 0, -1, float('nan'), float('inf'), 'old'])
def test_corrupt_arrival_never_waives_speech(page, value):
    page.wait['record_partial_wait']['received_at'] = value
    accounting = page.store.prepare_accounting(page.binding, NOW)
    assert accounting['late_part_charged'] == ('unknown_arrival', 'plan') and accounting['billing_delta'] == 60


def test_unavailable_owner_charges_once_and_finishes(page, settlement, monkeypatch):
    from tests.unit.fixtures.strict_firestore_transaction import StrictFirestoreDocument

    original = StrictFirestoreDocument.get
    calls = []

    def failed(ref, *a, **kw):
        if ref.path == ('users', 'owner'):
            calls.append((kw.get('timeout'), kw.get('retry', 'default')))
            raise TimeoutError('synthetic')
        return original(ref, *a, **kw)

    monkeypatch.setattr(StrictFirestoreDocument, 'get', failed)
    accounting = page.store.prepare_accounting(page.binding, NOW)
    assert accounting['billing_delta'] == 60 and calls == [(1, None)]
    settlement.complete(NOW, accounting)
    assert page.rows[LEDGER]['status'] == 'completed' and settlement.hourly == [60]


def test_missing_payment_proof_or_usage_timeout_is_ordinary(page, monkeypatch):
    stamp = page.owner.pop('paid_term_since')
    assert page.store.prepare_accounting(page.binding, NOW)['billing_delta'] == 60
    page.owner['paid_term_since'] = stamp
    monkeypatch.setattr(late_part.monthly_usage_totals, 'month_ref', Mock(side_effect=TimeoutError('synthetic')))
    assert page.store.prepare_accounting(page.binding, NOW)['billing_delta'] == 60


def test_unlimited_is_outside_the_waiver(page):
    page.owner['subscription']['plan'] = 'unlimited_v2'
    page.month.clear()
    assert page.store.prepare_accounting(page.binding, NOW)['billing_delta'] == 60
