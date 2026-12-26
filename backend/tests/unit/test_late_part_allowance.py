"""A page is free only if for over 72 h its very sound was here and its owner had minutes left. All else is charged."""

from dataclasses import replace
from datetime import datetime, timezone
import logging
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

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
from utils.transcription_allowance import TranscriptionAllowance

NOW = datetime(2027, 1, 20, 12, tzinfo=timezone.utc).timestamp()
HOUR = 3600
JOBS, RESULTS, INTAKES = (f'batch_pipeline_dev_{name}' for name in ('jobs', 'results', 'intakes'))
LEDGER = ('users', 'owner', 'sync_content_ledger', 'content')


def allowance(reason='plan_within_allowance'):
    managed = reason != 'plan_allowance_exhausted'
    return TranscriptionAllowance('managed' if managed else 'on_device', None, reason, limit_seconds=1200)


@pytest.fixture
def minutes(monkeypatch):
    """The allowance answer. The generation itself is the real one, read from the owner's row."""
    state = SimpleNamespace(answer=allowance(), reads=0)

    def funded(uid, *, lane):
        assert lane == 'batch'
        state.reads += 1
        return state.answer

    monkeypatch.setattr(late_part, 'funded_allowance', funded)
    monkeypatch.setattr(llm_usage, 'resolve_usage_plan_id', lambda *args, **kwargs: 'plan')
    return state


@pytest.fixture
def page(monkeypatch, minutes):
    """Two units of 30 s speech each, admitted an hour ago. Sound and minutes were there for ten days."""
    monkeypatch.setenv('OMI_ENV_STAGE', 'prod')
    owner = {'subscription': {'plan': 'plus', 'status': 'active'}}
    mark = {
        'generation': late_part.generation(owner, NOW),
        'since': NOW - 240 * HOUR,
        'checked_at': NOW,
        'proven_at': NOW,
    }
    rows = {
        ('users', 'owner'): owner,
        (INTAKES, 'bp_content'): {
            'owner_id': 'owner',
            'server_batch_only': True,
            'record_partial_parent': 'recording',
            'record_partial_wait': late_part.page_wait(mark, NOW - 240 * HOUR),
            'record_ranges': [{'start': NOW - 241 * HOUR, 'end': NOW - 241 * HOUR + 30}],
        },
        (JOBS, 'recording'): {'partial_run': {'minutes': mark}},
        LEDGER: {'status': 'processing', 'job_id': 'bp_content'},
    }
    for unit in ('a', 'b'):
        rows[JOBS, unit] = {'priority': 0, 'enqueued_at': NOW - HOUR, 'capture_at': NOW - 241 * HOUR}
        rows[RESULTS, unit] = {'projection': {'state': 'ready', 'speech_seconds': 30}}
    binding = ProjectionBinding(
        'owner', 'bp_content', 'content', ('a', 'b'), record_origin=True, native_record=True, partial_record=True
    )
    store = ProjectionStore(SimpleNamespace(client=StrictFirestore(rows), namespace='batch_pipeline_dev'))
    rows = store.client.rows
    return SimpleNamespace(store=store, binding=binding, rows=rows, wait=rows[INTAKES, 'bp_content'])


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


@pytest.mark.parametrize('fact,why', [('received_at', None), ('minutes_since', ('unproven', 'plan'))])
@pytest.mark.parametrize('hours,charged', [(1, 60), (72, 60), (72.01, 0)])
def test_the_limit_is_72_hours_for_the_sound_and_for_the_minutes(page, hours, charged, fact, why):
    page.wait['record_partial_wait'][fact] = NOW - hours * HOUR
    accounting = page.store.prepare_accounting(page.binding, NOW)
    assert (accounting['billing_delta'], accounting['late_part_seconds']) == (charged, 60 - charged)
    assert accounting['late_part_charged'] == (why if charged else None)  # New sound is charged as ever, not counted.
    assert accounting['fair_use_seconds'] == charged


@pytest.mark.parametrize(
    'case,why',
    [
        ('admitted before this rule', 'admitted_before'),
        ('unknown sound', 'unknown_arrival'),
        ('no generation', 'no_minutes'),
        ('intake gone', 'admitted_before'),
        ('coordinator gone', 'unproven'),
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
    elif case == 'no generation':
        page.wait['record_partial_wait']['generation'] = None
    elif case == 'intake gone':
        del page.rows[INTAKES, 'bp_content']
        binding = replace(binding, native_record=False)
    elif case == 'coordinator gone':
        del page.rows[JOBS, 'recording']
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
    assert minutes.reads == 0


@pytest.mark.parametrize('hours,why', [(1, 'unproven'), (72, 'unproven'), (72.01, None)])
def test_a_mark_that_began_again_after_the_admission_counts_from_there(page, hours, why):
    page.rows[JOBS, 'recording']['partial_run']['minutes']['since'] = NOW - hours * HOUR
    accounting = page.store.prepare_accounting(page.binding, NOW)
    assert accounting['late_part_charged'] == (why and (why, 'plan'))
    assert accounting['billing_delta'] == (60 if why else 0)


def test_a_coordinator_that_sees_no_minutes_now_proves_nothing(page):
    page.rows[JOBS, 'recording']['partial_run']['minutes'] = {'checked_at': NOW}
    assert page.store.prepare_accounting(page.binding, NOW)['late_part_charged'] == ('unproven', 'plan')


@pytest.mark.parametrize('case', ['used up', 'bought more', 'new month', 'support credit', 'check off', 'pairing'])
def test_a_page_whose_owner_may_have_waited_for_minutes_is_charged(page, minutes, case):
    """Minutes that ran out come back only with a new plan, credit or month, and each of them is a new generation."""
    now, owner = NOW, page.rows['users', 'owner']
    if case == 'used up':
        minutes.answer = allowance('plan_allowance_exhausted')
    elif case == 'bought more':
        owner['subscription']['plan'] = 'unlimited'
    elif case == 'new month':
        now = datetime(2027, 2, 1, 1, tzinfo=timezone.utc).timestamp()
    elif case == 'support credit':
        owner[late_part.SUPPORT_CREDIT_FIELD] = {'seconds': 60}
    else:  # Neither answer says anything about the time before it.
        minutes.answer = allowance('dispatch_scope_disabled' if case == 'check off' else 'first_pairing_window')
    accounting = page.store.prepare_accounting(page.binding, now)
    assert accounting['billing_delta'] == 60 and accounting['late_part_seconds'] == 0
    why = 'unproven' if case in {'bought more', 'new month', 'support credit'} else 'used_up'
    assert accounting['late_part_charged'] == (why, 'plan')


@pytest.mark.parametrize('fact', ['received_at', 'minutes_since'])
def test_an_ordinary_page_asks_for_no_allowance(page, minutes, fact):
    page.wait['record_partial_wait'][fact] = NOW - HOUR
    page.store.prepare_accounting(page.binding, NOW)
    assert minutes.reads == 0


def test_only_the_rest_of_a_page_is_free_when_it_turns_late(page):
    """One unit settled and was charged on time. The other one follows after ten days."""
    early = NOW - 239 * HOUR
    page.rows[JOBS, 'a']['enqueued_at'] = early
    first = page.store.prepare_accounting(replace(page.binding, segment_ids=('a',)), early, held=True)
    assert commit(page, first, BATCH_PARTIAL_STATUS, early) == 30
    rest = page.store.prepare_accounting(page.binding, NOW)
    assert rest['late_part_seconds'] == 30
    assert commit(page, rest, 'completed') == 0
    assert page.rows[LEDGER]['allowance_billed_seconds'] == 30
    assert page.rows[LEDGER]['usage_committed_seconds'] == 60


@pytest.mark.parametrize('unit_age', [1, 100])
def test_only_the_rest_of_a_free_page_is_charged_when_its_owner_ran_out(page, minutes, unit_age):
    for unit in ('a', 'b'):
        page.rows[JOBS, unit]['enqueued_at'] = NOW - unit_age * HOUR
    first = page.store.prepare_accounting(replace(page.binding, segment_ids=('a',)), NOW, held=True)
    assert commit(page, first, BATCH_PARTIAL_STATUS) == 0
    minutes.answer = allowance('plan_allowance_exhausted')
    rest = page.store.prepare_accounting(page.binding, NOW + 60)
    assert rest['late_part_seconds'] == 0 and commit(page, rest, 'completed', NOW + 60) == 30
    assert page.rows[LEDGER]['allowance_billed_seconds'] == 30
    # The free part was not counted for fair use, and the charged one is counted unless it is late itself.
    assert page.rows[LEDGER]['usage_steps'] == ([0.0, 30] if unit_age == 1 else [0.0])


def test_a_late_page_charged_while_a_unit_is_held_counts_its_free_seconds(page):
    first = page.store.prepare_accounting(replace(page.binding, segment_ids=('a',)), NOW, held=True)
    assert first['late_part_seconds'] == 30 and commit(page, first, BATCH_PARTIAL_STATUS) == 0
    rest = page.store.prepare_accounting(page.binding, NOW + 60)
    assert rest['late_part_seconds'] == 30 and commit(page, rest, 'completed', NOW + 60) == 0
    assert page.rows[LEDGER]['allowance_billed_seconds'] == 0


# The mark: since when the owner is known to have had minutes left.


def renew(page, mark, now):
    return late_part.renew_mark(page.store.client, 'owner', mark, now)


def test_the_mark_lasts_as_long_as_the_generation(page, minutes):
    first = renew(page, None, NOW)
    assert first['since'] == first['checked_at'] == first['proven_at'] == NOW and minutes.reads == 1
    kept = renew(page, first, NOW + HOUR)
    assert (
        kept == {**first, 'checked_at': NOW + HOUR, 'proven_at': NOW + HOUR} and minutes.reads == 1
    )  # One small read an hour while it lasts.
    page.rows['users', 'owner']['subscription']['plan'] = 'unlimited'
    assert renew(page, kept, NOW + 2 * HOUR)['since'] == NOW + 2 * HOUR


def test_no_mark_while_there_are_no_minutes(page, minutes):
    mark = renew(page, None, NOW)
    minutes.answer = allowance('plan_allowance_exhausted')
    page.rows['users', 'owner']['subscription']['plan'] = 'basic'
    spent = renew(page, mark, NOW + HOUR)
    assert (
        spent == {'generation': None, 'checked_at': NOW + HOUR}
        and late_part.page_wait(spent, NOW)['generation'] is None
    )
    minutes.answer = allowance()
    assert renew(page, spent, NOW + 2 * HOUR)['since'] == NOW + 2 * HOUR


def test_an_unreadable_owner_ends_the_mark_and_starts_none(page):
    mark = renew(page, None, NOW)
    del page.rows['users', 'owner']
    assert renew(page, mark, NOW + HOUR) == {'checked_at': NOW + HOUR}
    assert renew(page, None, NOW) == {'checked_at': NOW}


@pytest.mark.parametrize('elapsed,continuous', [(2 * HOUR - 1, True), (2 * HOUR, False), (20 * HOUR, False)])
def test_same_cutoff_at_poll_wake_and_billing(page, elapsed, continuous):
    mark = page.rows[JOBS, 'recording']['partial_run']['minutes']
    then = NOW - elapsed
    mark.update(checked_at=then, proven_at=then)
    assert renew(page, mark, NOW)['since'] == (mark['since'] if continuous else NOW)
    for complete in (False, True):
        awake = record_partial.config.rearmed_run({'minutes': mark, 'complete': complete}, NOW)
        assert ('minutes' in awake) == continuous
    assert page.store.prepare_accounting(page.binding, NOW)['billing_delta'] == (0 if continuous else 60)


@pytest.mark.parametrize('case', ['legacy', 'pending', 'future', 'reversed', 'no start', 'no generation'])
def test_incomplete_or_inconsistent_proof_is_never_renewed_or_billed_free(page, case):
    mark = page.rows[JOBS, 'recording']['partial_run']['minutes']
    if case == 'legacy':
        del mark['proven_at']
    elif case == 'pending':
        mark['proven_at'] -= 1
    elif case == 'future':
        mark.update(checked_at=NOW + 1, proven_at=NOW + 1)
    elif case == 'reversed':
        mark['since'] = NOW + 1
    elif case == 'no start':
        del mark['since']
    else:
        del mark['generation']
    assert not record_partial.config.minutes_unbroken(mark, NOW)
    assert renew(page, mark, NOW)['since'] == NOW
    assert page.store.prepare_accounting(page.binding, NOW)['billing_delta'] == 60


def test_later_proof_cannot_predate_failed_read_or_replace_known_exhaustion(page):
    wait = page.wait['record_partial_wait']
    for mark in ({'checked_at': NOW - 100 * HOUR}, {'checked_at': NOW - 300 * HOUR, 'generation': None}, {}):
        page.wait['record_partial_wait'] = late_part.page_wait(mark, wait['received_at'])
        assert page.store.prepare_accounting(page.binding, NOW)['billing_delta'] == 60


def test_admission_and_parent_must_each_match_the_current_plan(page):
    page.wait['record_partial_wait']['generation'] = 'another'
    assert page.store.prepare_accounting(page.binding, NOW)['billing_delta'] == 60
    mark = page.rows[JOBS, 'recording']['partial_run']['minutes']
    page.wait['record_partial_wait']['generation'] = mark['generation']
    mark['generation'] = 'another'
    assert page.store.prepare_accounting(page.binding, NOW)['billing_delta'] == 60


@pytest.mark.parametrize('failure', ['owner', 'allowance_unavailable', 'usage_invalid'])
def test_failed_read_at_billing_is_an_ordinary_charge(page, minutes, failure):
    if failure == 'owner':
        del page.rows['users', 'owner']
    else:
        minutes.answer = allowance(failure)
    accounting = page.store.prepare_accounting(page.binding, NOW)
    assert accounting['late_part_charged'] == ('unproven', 'plan')
    assert commit(page, accounting, 'completed') == 60


def test_promotional_minutes_expiring_restart_proof(page):
    owner = page.rows['users', 'owner']
    owner['subscription'] = {'plan': 'basic', 'status': 'active'}
    owner['subscription_promo'] = {'plan': 'plus', 'expires_at': NOW + HOUR}
    first = renew(page, None, NOW)
    assert renew(page, first, NOW + HOUR)['since'] == NOW + HOUR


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
    source[1].rows['users', 'synthetic']['subscription'] = {'plan': 'plus', 'status': 'active'}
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
    assert run['generation'] == 2 and run['minutes']['since'] == today  # No polls in the intervening days.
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
    minutes.answer = allowance('plan_unlimited')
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
        job = pending(recording.source)
        job['partial_run'].pop('minutes')
        recording.source[0].run(lambda tx: tx.put('jobs', job['segment_id'], job))
        listed = Mock(side_effect=lambda *args, **kwargs: list(recording.audio.chunks))
        monkeypatch.setattr(record_partial, 'list_audio_chunks', listed)
        await recording.audio.drain(now=START)
        return listed

    return plan


async def test_a_recording_that_waited_when_the_rule_went_live_is_free_once_its_minutes_are_proven(
    recording, planned_before
):
    listed = await planned_before(START - 240 * HOUR)
    assert pending(recording.source)['partial_run']['minutes']['since'] == START
    assert charge(recording, START + 60) == (30, 30)  # The sound is old, the mark is not.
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
    listed = await planned_before(START - 240 * HOUR)
    await wait_hourly(recording, START, 80)
    now = START + 80 * HOUR
    await settle(recording, now)
    listed.side_effect = RuntimeError('synthetic')
    await recording.audio.drain(now=now)
    assert recording.rows[INTAKES, 'bp_' + content(recording)]['record_partial_wait']['received_at'] is None
    assert charge(recording, now + 60) == (30, 30)


@pytest.mark.parametrize('parked', [True, False])
async def test_a_plan_that_lapsed_and_came_back_the_same_is_charged(recording, minutes, parked):
    """Past due for 80 hours, then paid: the owner's row is the same as before, but there were no minutes meanwhile."""
    owner = recording.rows['users', 'synthetic']
    paid = {'plan': 'plus', 'status': 'active', 'current_period_end': START + 720 * HOUR}
    owner['subscription'] = dict(paid)
    upload(recording, 100, START - HOUR)
    begin(recording)
    await recording.audio.drain(now=START)
    await recording.audio.drain(now=START)
    owner['subscription'] = {'plan': 'basic', 'status': 'active'}
    minutes.answer = allowance('plan_allowance_exhausted')
    await wait_hourly(recording, START, 80)
    owner['subscription'] = dict(paid)
    minutes.answer = allowance()
    if parked:  # Units of an outside provider are never held, so the coordinator's mark has to tell.
        for (table, *_), row in recording.rows.items():
            if table == JOBS and row.get('projection_binding'):
                row['allowance_held_at'] = START + 2 * HOUR
    now = START + 81 * HOUR
    await recording.audio.drain(now=now)
    assert charge(recording, now + 60) == (30, 30)


def charged_late(reason):
    return idle_metrics.LATE_PART_CHARGED.labels(reason, 'plan')._value.get()


def test_charged_seconds_are_counted_by_missing_proof_and_plan(page):
    page.wait['record_partial_wait']['minutes_since'] = NOW - HOUR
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
    assert idle_metrics.LATE_PART._value.get() == before + (30 if changed else 0)
