"""Owner deletion and archive delivery on loopback Firestore and local storage."""

import json
import time
from datetime import timedelta
from pathlib import Path

import pytest
from google.cloud import firestore

from database import archive_links as links, audio_purge, conversation_tombstones as tombstones, kept_originals
from database import conversation_batch_purge_jobs as batch
from database import legal_holds, privacy_check_metrics as metrics, session_audio_purge_jobs as jobs
from database.privacy_check_metrics import ORIGINAL_DECISIONS
from tests.integration.test_audio_link_cleanup_emulator import (
    _pass,
    card,
    due,
    mark_of,
    original,
    owner_deletes,
    records,
    register,
    setup,  # noqa: F401
    tap,  # noqa: F401
)
from tests.integration.test_session_audio_purge_emulator import (
    bucket,
    merge,
    plane,
    purge_tasks,
    route,
    sent,
)  # noqa: F401
from tests.integration.test_owed_sources_emulator import _check, _debts, remove  # noqa: F401
from utils.batch_pipeline import archive_followup as follow
from utils.other import lake_wipe
from utils.other.local_storage import LocalBlob

pytestmark = pytest.mark.integration


@pytest.mark.parametrize('flag', ['incomplete', 'legacy', 'true'])
def test_uncertain_coverage(plane, bucket, sent, flag):
    card(plane, 'c')
    card(plane, 'n')
    blob = original(plane, bucket, final_conversation_ids='["c","n"]', final_conversation_ids_uncertain=flag)
    own = original(plane, bucket, name='own', final_conversation_ids='["c"]', final_conversation_ids_uncertain=flag)
    observed = ORIGINAL_DECISIONS.labels('incomplete')._value
    before = observed.get()
    owner_deletes(plane, 'c')
    assert not own.exists()
    owner_deletes(plane, 'n')
    assert blob.exists() and records(plane)
    if flag == 'incomplete':
        assert observed.get() > before


@pytest.mark.parametrize('claimed', [False, True])
def test_a_living_card_uses_an_open_recording(plane, bucket, tap, claimed):
    card(plane, 'a', v3_recording_ids=[] if claimed else ['rec'])
    claims = [{'conversation_id': 'a'}] if claimed else []
    card(plane, 'rec', recording=True, status='in_progress', claims=claims)
    blob = original(plane, bucket, cid='rec')
    tap('rec')
    assert 'open_at_delete' in mark_of(plane, 'rec').get().to_dict()
    assert blob.exists() and records(plane)


def test_a_late_destination_arms_the_delete(plane, bucket, sent):
    card(plane, 'c')
    blob = original(plane, bucket, cid='unknown')
    link = register(plane, blob)
    link.update({'since': 0, 'state': 'ready', 'ids': ['c']})
    owner_deletes(plane, 'c')
    follow.deliver(plane.client, bucket, link.get())
    assert not link.get().exists
    (job,) = records(plane)
    assert job.get().get('original_due')
    due(job)
    _pass(sent)
    assert not blob.exists() and not records(plane)


def test_a_local_retry_is_specific_to_the_file(plane, bucket, sent, monkeypatch):
    card(plane, 'c')
    first = original(plane, bucket, name='first', prefix='raw-sync')
    other = original(plane, bucket, name='other')
    delete = LocalBlob.delete

    def attempt(blob, **options):
        if blob.name == first.name:
            raise OSError('busy')
        return delete(blob, **options)

    with monkeypatch.context() as patch:
        patch.setattr(LocalBlob, 'delete', attempt)
        owner_deletes(plane, 'c')
    assert first.exists() and not other.exists()
    (job,) = records(plane)
    due(job)
    _pass(sent)
    assert not first.exists() and not records(plane)


def test_age_of_active_links(plane):
    work = links.collection(plane.client)
    now = time.time()
    for state in ('waiting', 'ready', 'unresolved'):
        for age in (1, 20):
            when = now - age * 86400
            work.document().set({'state': state, 'since': when, state + '_since': when, 'paths': []})
    follow.publish_report(*follow.report(work, now))
    for state in ('waiting', 'ready', 'unresolved'):
        assert follow.AGED.labels(state)._value.get() == 1


def test_merged_age_alert():
    directory = Path(__file__).resolve().parents[2] / 'charts/monitoring'
    for name in ('alert-rules.json', 'alerts/go-batch.json'):
        rules = json.loads((directory / name).read_text())
        rule = next(item for item in rules if item['uid'] == 'omi-merged-originals-age')
        assert 'omi_sync_originals_owed_oldest_seconds{why="merged"}' in rule['data'][0]['model']['expr']
        assert rule['data'][1]['model']['expression'] == '$A > 1209600'


def test_a_redirect_to_itself_is_undecided(plane, bucket, sent):
    card(plane, 'c')
    blob = original(plane, bucket)
    jobs.owe_originals(plane.uid, 'c', 'shared')
    (record,) = records(plane)
    record.update({'original_merged_into': 'c'})
    owner_deletes(plane, 'c')
    assert blob.exists() and record.get().exists


def test_shared_pass_moves_past_a_living_conversation(plane, bucket, sent, monkeypatch):
    names = sorted('cn', key=lambda cid: jobs.originals_ref(plane.client, plane.uid, cid).id)
    first, last = names
    card(plane, 'living')
    for cid in names:
        card(plane, cid)
        owner_deletes(plane, cid)
    for cid in names:
        jobs.owe_originals(plane.uid, cid, 'shared')
    held = original(plane, bucket, cid=first, final_conversation_ids='["living"]')
    ready = original(plane, bucket, cid=last, name='ready')
    monkeypatch.setattr(jobs, 'SHARED_PAGE', 1)
    now = jobs._now()
    follow.revisit_shared(plane.client, now)
    assert held.exists() and ready.exists()
    follow.revisit_shared(plane.client, now + timedelta(days=1))
    assert held.exists() and not ready.exists()


def test_shared_listing_resumes_with_the_same_evidence(plane, bucket, sent, monkeypatch):
    card(plane, 'c')
    owner_deletes(plane, 'c')
    jobs.owe_originals(plane.uid, 'c', 'shared')
    held = original(plane, bucket, name='first', final_conversation_ids='["living"]')
    ready = original(plane, bucket, name='last')
    monkeypatch.setattr(audio_purge, '_REVIEW_FILES', 1)
    now = jobs._now()
    follow.revisit_shared(plane.client, now)
    assert held.exists() and ready.exists()
    for day in range(1, 4):
        follow.revisit_shared(plane.client, now + timedelta(days=day))
    assert held.exists() and not ready.exists() and records(plane)


def test_claim_proof_survives_removal_of_the_recording(plane, bucket, sent):
    card(plane, 'a')
    card(plane, 'rec', recording=True, status='in_progress', claims=[{'conversation_id': 'a'}])
    blob = original(plane, bucket, cid='rec')
    owner_deletes(plane, 'rec')
    assert blob.exists()
    owner_deletes(plane, 'a')
    assert not blob.exists() and not records(plane)


def test_claimant_needs_a_proven_destination(plane, bucket, sent):
    card(plane, 'rec', recording=True, status='in_progress', claims=[{'conversation_id': 'claim'}])
    blob = original(plane, bucket, cid='rec')
    owner_deletes(plane, 'rec')
    assert blob.exists()
    card(plane, 'claim')
    owner_deletes(plane, 'claim')
    assert not blob.exists()


def test_merged_claimant_uses_its_destination(plane, bucket, sent, merge, monkeypatch):
    monkeypatch.setenv('CONVERSATIONS_V3_AUDIO_PURGE_PAUSED', 'true')
    card(plane, 'm', id='m', status='completed')
    card(plane, 'b')
    card(plane, 'c')
    card(plane, 'rec', recording=True, status='in_progress', claims=[{'conversation_id': 'c'}])
    blob = original(plane, bucket, cid='multiple', conversation_ids='["rec","b"]', final_conversation_ids='["rec"]')
    owner_deletes(plane, 'rec')
    card(plane, 'c', deleted=True, discarded=True, sync_merged_into='s')
    card(plane, 's', id='s', status='completed', sync_merged_from=['c'])
    merge.delete_merged_source(plane.uid, 's', 'm')
    _job(plane, 's', 'm')
    owner_deletes(plane, 'b')
    assert blob.exists()


@pytest.mark.parametrize('listed', [True, False])
def test_recording_use_with_earlier_evidence(plane, bucket, sent, listed):
    card(plane, 'rec', recording=True, status='completed', claims=[{'conversation_id': 'c'}])
    card(plane, 'c', v3_recording_ids=['rec'] if listed else [])
    card(plane, 'b')
    blob = original(plane, bucket, cid='multiple', conversation_ids='["rec","b"]', final_conversation_ids='["rec"]')
    tombstones.record_deletion(
        plane.uid, 'rec', seen_open=True, voice_samples_too=True, owes=tombstones.DeleteScope.EVERYTHING
    )
    mark = mark_of(plane, 'rec')
    assert mark.get().get('recording_claimants') == ['c']
    mark.update({'recording_claimants': firestore.DELETE_FIELD})
    plane.client.document(f'users/{plane.uid}/conversations/rec').delete()
    owner_deletes(plane, 'b')
    assert blob.exists()
    if listed:
        assert audio_purge._is_needed_by(plane.uid, None, 'rec')


@pytest.mark.parametrize('case', ['old', 'unknown', 'no projection', 'disabled', 'partial'])
def test_shared_delivery_evidence(plane, bucket, sent, monkeypatch, case):
    for cid in 'ab':
        card(plane, cid)
    fields = {} if case == 'no projection' else {links.FINAL: '["a"]'}
    if case == 'old':
        monkeypatch.setattr(LocalBlob, 'time_created', follow._FIRST_CREATION - timedelta(seconds=1))
    if case == 'unknown':
        monkeypatch.setattr(LocalBlob, 'time_created', None)
    if case == 'disabled':
        monkeypatch.setenv('SYNC_ARCHIVE_FOLLOWUP_ENABLED', 'false')
    if case == 'partial':
        fields[links.UNCERTAIN] = links.INCOMPLETE
    blob = original(plane, bucket, cid='multiple', conversation_ids='["a","b"]', **fields)
    owner_deletes(plane, 'a')
    owner_deletes(plane, 'b')
    assert blob.exists()


def _job(plane, source, target, status='completed'):
    plane.client.collection('conversation_finalization_jobs').document().set(
        dict(
            uid=plane.uid,
            kind='conversation_merge',
            status=status,
            phase='done',
            merge_target_id=target,
            conversation_ids=[source],
        )
    )


@pytest.mark.parametrize('case', ['record conflict', 'job conflict', 'mark conflict'])
def test_disputed_destination(plane, bucket, sent, case):
    card(plane, 'dest')
    owner_deletes(plane, 'dest')
    jobs.owe_originals(plane.uid, 'source', 'shared')
    ref = jobs.originals_ref(plane.client, plane.uid, 'source')
    if case == 'record conflict':
        ref.update({'original_merged_into': 'dest', 'original_conflict': True})
    else:
        ref.update({'original_merged_into': 'other'})
        _job(plane, 'source', 'dest')
        if case == 'mark conflict':
            mark_of(plane, 'source').set({'kept_by_merge': True, 'recording_claimants': []})
    assert audio_purge._is_needed_by(plane.uid, None, 'source')


def test_shared_review_reserves_reads():
    budget = audio_purge._ReviewBudget()
    budget(2999)
    budget(1)
    with pytest.raises(TimeoutError):
        budget(1)


def test_shared_review_obeys_the_account_gate(plane, bucket, sent):
    card(plane, 'c')
    owner_deletes(plane, 'c')
    blob = original(plane, bucket)
    jobs.owe_originals(plane.uid, 'c', 'shared')
    legal_holds.place_legal_hold(plane.uid, issuer='legal_hold_service')
    with pytest.raises(legal_holds.LegalHoldActive):
        follow.revisit_shared(plane.client, jobs._now())
    assert blob.exists()


def test_each_account_gets_a_turn(plane):
    now = jobs._now()
    for owner, size in [('a', 60), ('b', 1)]:
        for index in range(size):
            cid = str(index)
            jobs.owe_originals(owner, cid, 'shared')

    def selected(minutes):
        page = jobs.shared_page(plane.client, now + timedelta(minutes=minutes))
        return page[0] if page else None

    assert selected(0) == 'a'
    assert selected(10) == 'b'
    assert selected(20) is None
    assert selected(1450) == 'b'
    assert selected(1460) == 'a'


def test_claimant_limit_is_indeterminate(plane, bucket, sent):
    claims = [{'conversation_id': str(i)} for i in range(65)]
    card(plane, 'rec', recording=True, status='in_progress', claims=claims)
    blob = original(plane, bucket, cid='rec')
    owner_deletes(plane, 'rec')
    assert mark_of(plane, 'rec').get().get('recording_claimants') is None
    assert blob.exists()


def test_lease_transfer_withdraws_archive_age():
    metrics.ORIGINALS_OWED_AGE.labels('merged').set(123)
    metrics.ORIGINALS_OWED.labels('merged').set(1)
    metrics.withdraw_originals()
    assert metrics.ORIGINALS_OWED_AGE.labels('merged')._value.get() == 0
    assert metrics.ORIGINALS_OWED.labels('merged')._value.get() == 0


def test_paused_replay_requires_attribution(plane, bucket, sent, monkeypatch):
    monkeypatch.setenv('CONVERSATIONS_V3_AUDIO_PURGE_PAUSED', 'true')
    card(plane, 'c')
    blob = original(plane, bucket)
    link = register(plane, blob)
    owner_deletes(plane, 'c')
    old = audio_purge._MARKS_SAY_WHO - timedelta(days=1)
    mark_of(plane, 'c').set({'deleted_at': old, 'created_at': old})
    link.delete()
    (ref,) = records(plane)
    due(ref)
    assert '"shared"' in _pass(sent)[0][1]
    assert blob.exists() and 'original_due' not in ref.get().to_dict()


def test_stalled_link_is_overdue_during_pause(plane, bucket, sent, monkeypatch):
    monkeypatch.setenv('CONVERSATIONS_V3_AUDIO_PURGE_PAUSED', 'true')
    card(plane, 'c')
    blob = original(plane, bucket)
    register(plane, blob).update({'wait_reason': 'record_jobs_missing'})
    owner_deletes(plane, 'c')
    (job,) = records(plane)
    old = jobs._now() - timedelta(days=30)
    job.update({'armed_at': old, 'original_open': old})
    due(job)
    assert _pass(sent) and blob.exists()
    overdue = metrics.SESSION_AUDIO_PURGE_PASSES.labels('overdue')._value
    before = overdue.get()
    assert not _pass(sent) and overdue.get() == before + 1


def test_multiple_names_require_claim_evidence_at_each_claimant(plane, bucket, sent):
    card(plane, 'claim')
    owner_deletes(plane, 'claim')
    mark_of(plane, 'claim').update({'recording_claimants': firestore.DELETE_FIELD})
    card(plane, 'rec', recording=True, status='in_progress', claims=[{'conversation_id': 'claim'}])
    owner_deletes(plane, 'rec')
    assert not audio_purge._is_needed_by(plane.uid, None, 'rec')
    assert audio_purge._is_needed_by(plane.uid, None, 'rec', multiple=True)


def test_unknown_destination_never_starts_merged_age(plane):
    jobs.owe_originals(plane.uid, 'a', 'shared')
    ref = jobs.originals_ref(plane.client, plane.uid, 'a')
    ref.update({'original_owed_at': jobs._now() - timedelta(days=30)})
    jobs.advance_shared(ref.get(), {}, kept=True, uncertain=True)
    assert 'original_review_due_at' not in ref.get().to_dict()


@pytest.mark.parametrize('next_step', ['m', 'other', 'redirect', 'record', 'queued'])
def test_joined_donor_must_reach_the_recorded_merge(plane, bucket, sent, monkeypatch, next_step):
    monkeypatch.setattr(lake_wipe.space_keys, 'space_key_firestore_client', lambda: plane.client)
    lake_wipe._fence_conversation_uploads(plane.uid, 'x', 'a')
    assert mark_of(plane, 'x').get().get(tombstones.ERASED_WITH) == 'a'
    card(plane, 'm')
    card(plane, 'other')
    owner_deletes(plane, 'other')
    blob = original(plane, bucket, cid='x')
    jobs.owe_originals(plane.uid, 'x', 'shared')
    jobs.originals_ref(plane.client, plane.uid, 'x').update({'original_merged_into': 'm'})
    if next_step == 'redirect':
        card(plane, 'a', deleted=True, sync_merged_into='other')
    elif next_step == 'record':
        # Keep the taker's own record across both reviews.
        card(plane, 'live')
        original(plane, bucket, cid='a', name='second', final_conversation_ids='["a","live"]')
        jobs.owe_originals(plane.uid, 'a', 'shared')
        jobs.originals_ref(plane.client, plane.uid, 'a').update({'original_merged_into': 'other'})
    elif next_step == 'queued':
        _job(plane, 'a', 'm', status='queued')
    else:
        card(plane, 'a')
        kept_originals.leave(bucket, plane.uid, 'a', next_step)
        plane.client.document(f'users/{plane.uid}/conversations/a').delete()
        _job(plane, 'a', next_step)
    follow.revisit_shared(plane.client, jobs._now())
    assert blob.exists()
    owner_deletes(plane, 'm')
    assert blob.exists() == (next_step != 'm')


@pytest.mark.parametrize('flag', ['incomplete', 'legacy', 'true'])
@pytest.mark.parametrize('owner', ['unknown', '', None])
def test_unknown_owner_keeps_uncertain_single_name(plane, bucket, sent, flag, owner):
    card(plane, 'a')
    blob = original(plane, bucket, cid=owner, final_conversation_ids='["a"]', final_conversation_ids_uncertain=flag)
    if owner is None:
        blob.metadata = {k: v for k, v in blob.metadata.items() if k != 'conversation_id'}
        blob.patch()
    owner_deletes(plane, 'a')
    assert blob.exists()


def test_uncertain_files_count_once_after_all_known_owners_are_gone(plane, bucket, sent, monkeypatch):
    for cid in 'ab':
        card(plane, cid)
    monkeypatch.setattr(LocalBlob, 'time_created', jobs._now() - timedelta(days=2))
    files = [
        original(
            plane,
            bucket,
            name=str(i),
            cid='unknown',
            final_conversation_ids='["a","b"]',
            final_conversation_ids_uncertain='true',
        )
        for i in range(2)
    ]
    count = metrics.UNCERTAIN_FILES.labels('reviewed')._value
    owner_deletes(plane, 'a')
    follow.revisit_shared(plane.client, jobs._now())
    _pass(sent)
    assert count.get() == 0
    owner_deletes(plane, 'b')
    monkeypatch.setattr(audio_purge, '_REVIEW_FILES', 1)
    for expected in (1, 2, 2, 2):
        rows = jobs.shared_originals(plane.uid)
        audio_purge.delete_linked_originals(bucket, plane.uid, None, real_gcs=False, review=rows)
        _pass(sent)
        assert count.get() == expected, [ref.get().to_dict() for ref in records(plane)]
    assert metrics.UNCERTAIN_AGE.labels('reviewed')._value.get() >= 2 * 86400
    assert all(blob.exists() for blob in files)


@pytest.mark.parametrize('earlier', ['a', 'b', 'no first record', 'separate pages'])
def test_uncertain_review_uses_the_first_shared_record(plane, bucket, sent, earlier):
    for cid in 'ab':
        card(plane, cid)
    blob = original(
        plane, bucket, cid='unknown', final_conversation_ids='["a","b"]', final_conversation_ids_uncertain='true'
    )
    for cid in 'ab':
        owner_deletes(plane, cid)
    if earlier in ('a', 'b'):
        mark_of(plane, earlier).update({'recording_claimants': firestore.DELETE_FIELD})
    elif earlier == 'no first record':
        jobs.originals_ref(plane.client, plane.uid, 'a').delete()
    rows = jobs.shared_originals(plane.uid)
    for cid in rows:
        audio_purge.delete_linked_originals(bucket, plane.uid, None, real_gcs=False, review={cid: rows[cid]})
    _pass(sent)
    assert blob.exists() and metrics.UNCERTAIN_FILES.labels('reviewed')._value.get() == 1


def test_recording_review_includes_current_claims(plane, bucket, sent):
    card(plane, 'live')
    card(plane, 'rec', recording=True, status='in_progress', claims=[])
    blob = original(plane, bucket, cid='rec')
    tombstones.record_deletion(plane.uid, 'rec', seen_open=True, owes=tombstones.DeleteScope.CONVERSATION)
    assert mark_of(plane, 'rec').get().get('recording_claimants') == []
    plane.client.document(f'users/{plane.uid}/conversations/rec').update({'claims': [{'conversation_id': 'live'}]})
    audio_purge.delete_linked_originals(bucket, plane.uid, 'rec', real_gcs=False, owner_delete=True)
    assert blob.exists()


@pytest.mark.parametrize('case', ['unknown', 'conflict', 'living'])
def test_owed_source_destination_evidence(plane, bucket, sent, case):
    blob = original(plane, bucket, cid='a')
    if case == 'living':
        card(plane, 'm')
    jobs.owe_originals(plane.uid, 'a', 'shared')
    ref = jobs.originals_ref(plane.client, plane.uid, 'a')
    since = jobs._now() - timedelta(days=40)
    ref.update({'original_merged_into': 'm', 'original_owed_at': since, 'original_conflict': case == 'conflict'})
    follow.revisit_shared(plane.client, jobs._now())
    _pass(sent)
    assert blob.exists()
    assert metrics.ORIGINALS_OWED.labels('unresolved')._value.get() == int(case != 'living')
    assert (metrics.ORIGINALS_OWED_AGE.labels('unresolved')._value.get() >= 40 * 86400) == (case != 'living')


def test_uncertain_query_error_counts_as_a_scan_error(plane, monkeypatch):
    collection = plane.client.collection(jobs.SESSION_AUDIO_COLLECTION)
    order = collection.order_by

    def query(field):
        if field == 'uncertain_oldest':
            raise RuntimeError('index')
        return order(field)

    monkeypatch.setattr(collection, 'order_by', query)
    errors = metrics.SESSION_AUDIO_PURGE_PASSES.labels('error')._value
    clear = metrics.SESSION_AUDIO_PURGE_PASSES.labels('clear')._value
    before = errors.get(), clear.get()
    metrics.observe_session_audio_overdue(collection, jobs._now())
    assert (errors.get(), clear.get()) == (before[0] + 1, before[1])


@pytest.mark.parametrize('skipped', ['donor', 'taker', 'middle', 'steps', 'conflict'])
def test_redirect_checks_the_record_it_skips(plane, bucket, sent, skipped):
    card(plane, 'm')
    card(plane, 'z')
    blob = original(plane, bucket, cid='x')
    jobs.owe_originals(plane.uid, 'x', 'shared')
    cid = 'x'
    if skipped in ('taker', 'middle'):
        cid = 'a'
        if skipped == 'taker':
            mark_of(plane, 'x').set({'erased_with': 'a', 'deleted_at': jobs._now()})
        else:
            card(plane, 'x', deleted=True, sync_merged_into='a')
        jobs.owe_originals(plane.uid, cid, 'shared')
    card(plane, cid, deleted=True, sync_merged_into='z')
    fields = {'original_merged_into': 'm'}
    if skipped == 'steps':
        fields = {'original_steps': {'x': 'm'}}
    if skipped == 'conflict':
        fields = {'original_merged_into': 'z', 'original_conflict': True}
    jobs.originals_ref(plane.client, plane.uid, cid).update(fields)
    owner_deletes(plane, 'z')
    assert blob.exists()
    follow.revisit_shared(plane.client, jobs._now())
    assert blob.exists()
    # m can itself have joined z. A different target is not a permanent veto.
    card(plane, 'm', deleted=True, sync_merged_into='z')
    follow.revisit_shared(plane.client, jobs._now() + timedelta(days=2))
    assert blob.exists() == (skipped == 'conflict')


@pytest.mark.parametrize('fault', ['lookup', 'deadline', 'reads'])
def test_uncertain_review_keeps_previous_count_and_age_after_a_bad_page(plane, bucket, sent, monkeypatch, fault):
    for cid in 'ab':
        card(plane, cid)
    monkeypatch.setattr(LocalBlob, 'time_created', jobs._now() - timedelta(days=40))
    for name in '123':
        original(
            plane,
            bucket,
            name=name,
            cid='unknown',
            final_conversation_ids='["a","b"]',
            final_conversation_ids_uncertain='true',
        )
    for cid in 'ab':
        owner_deletes(plane, cid)
    count = metrics.UNCERTAIN_FILES.labels('reviewed')._value
    age = metrics.UNCERTAIN_AGE.labels('reviewed')._value
    clear = metrics.SESSION_AUDIO_PURGE_PASSES.labels('clear')._value
    errors = metrics.SESSION_AUDIO_PURGE_PASSES.labels('error')._value
    limits = metrics.SESSION_AUDIO_PURGE_PASSES.labels('incomplete')._value

    def page():
        audio_purge.delete_linked_originals(
            bucket, plane.uid, None, real_gcs=False, review=jobs.shared_originals(plane.uid)
        )
        _pass(sent)

    page()
    assert count.get() == 3 and age.get() >= 40 * 86400
    monkeypatch.setattr(LocalBlob, 'time_created', jobs._now())
    monkeypatch.setattr(audio_purge, '_REVIEW_FILES', 1)
    page()
    assert age.get() >= 40 * 86400
    before = clear.get(), errors.get(), limits.get()
    with monkeypatch.context() as patch:

        def failed(*args, **kwargs):
            raise RuntimeError('unavailable')

        if fault == 'lookup':
            patch.setattr(audio_purge, '_is_needed_by', failed)
        elif fault == 'reads':
            patch.setattr(audio_purge._ReviewBudget, '__call__', failed)
        else:
            patch.setattr(audio_purge, '_REVIEW_SECONDS', -1)
        page()
    page()
    assert count.get() == 3 and age.get() >= 40 * 86400
    # A spent allowance is an incomplete review. Only a failed read is an error.
    spent = 2 if fault == 'deadline' else 0
    assert (clear.get(), errors.get(), limits.get()) == (before[0], before[1] + 2 - spent, before[2] + spent)
    for _ in range(3):
        page()
    assert count.get() == 3 and age.get() < 86400
    assert clear.get() == before[0] + 1


@pytest.mark.parametrize('kind', ['redirect', 'taker', 'owner'])
def test_original_waits_for_a_listing_even_without_an_unlisted_stamp(plane, bucket, sent, kind):
    card(plane, 'z')
    card(plane, 'lister', external_data={'merge_metadata': {'joined_source_ids': ['x']}})
    if kind == 'redirect':
        card(plane, 'x', deleted=True, sync_merged_into='z')
    elif kind == 'owner':
        card(plane, 'x')
        owner_deletes(plane, 'x')
    else:
        mark_of(plane, 'x').set({'erased_with': 'z', 'deleted_at': jobs._now()})
    jobs.owe_originals(plane.uid, 'x', 'shared')
    blob = original(plane, bucket, cid='x')
    owner_deletes(plane, 'z')
    follow.revisit_shared(plane.client, jobs._now())
    assert blob.exists()
    owner_deletes(plane, 'lister')
    assert not blob.exists()


def test_a_later_recording_listing_keeps_a_single_original(plane, bucket, sent):
    card(plane, 'r', recording=True, status='completed', claims=[])
    owner_deletes(plane, 'r')
    assert mark_of(plane, 'r').get().get(tombstones.UNUSED_RECORDING)
    card(plane, 'lister', v3_recording_ids=['r'])
    blob = original(plane, bucket, cid='r')
    jobs.owe_originals(plane.uid, 'r', 'shared')
    follow.revisit_shared(plane.client, jobs._now())
    assert blob.exists()


@pytest.mark.parametrize('later', [True, False])
def test_source_cleanup_keeps_an_upload_naming_another_owner(plane, bucket, sent, remove, later):
    card(plane, 'live')
    # A real owner card supplies the timestamp that distinguishes its delete from a merge fence.
    plane.client.document(f'users/{plane.uid}/conversations/owner').update({'created_at': jobs._now()})
    blob = original(plane, bucket, cid='source', final_conversation_ids='["live"]')
    if later:
        card(plane, 'listing', external_data={'merge_metadata': {'earlier_source_ids': ['source']}})
    assert remove('owner').is_success and blob.exists()
    if later:
        assert _debts(plane)
        assert remove('listing').is_success
        _check(plane, sent)
    assert not _debts(plane) and blob.exists()
    ref = jobs.originals_ref(plane.client, plane.uid, 'source')
    assert ref.get().get('last_outcome') == 'shared'
    owner_deletes(plane, 'live')
    assert not blob.exists() and not ref.get().exists


def test_source_and_original_redrives_do_not_share_a_clock(plane, bucket, sent, remove):
    card(plane, 'listing', sync_merged_from=['source'])
    assert remove('owner').is_success
    (debt,) = _debts(plane)
    jobs.owe_originals(plane.uid, 'source', 'open')
    archive = jobs.originals_ref(plane.client, plane.uid, 'source')
    chunks = jobs._delete_ref(plane.client, plane.uid, 'owner')
    now = jobs._now() + timedelta(days=1)
    queue = jobs.SESSION_AUDIO_COLLECTION
    for ref, clock, generation, collection in (
        (debt, 'source_due', 'source_generation', batch.COLLECTION),
        (chunks, 'source_due', 'source_generation', queue),
        (archive, 'original_due', 'original_generation', queue),
    ):
        assert ref.id in {r.id for r in batch.due_jobs(now=now, collection=collection)}
        token, _ = batch.claim_dispatch(ref.id, collection=collection, now=now)
        row = ref.get().to_dict()
        assert row[generation] == token and row[clock] > now
        assert set(row) & {'due_at', 'source_due', 'original_due'} == {clock}
        assert set(row) & {'generation', 'source_generation', 'original_generation'} == {generation}
    versions = [ref.get().update_time for ref in (debt, chunks, archive)]
    assert (
        jobs.run(
            archive.id, archive.get().get('original_generation'), erase=pytest.fail, sweep_originals=lambda *_: 'erased'
        )
        == 'erased'
    )
    assert not archive.get().exists and [ref.get().update_time for ref in (debt, chunks)] == versions[:2]


def test_unresolved_destination_survives_a_later_page_and_failed_look(plane, bucket, sent, monkeypatch):
    jobs.owe_originals(plane.uid, 'a', 'shared')
    ref = jobs.originals_ref(plane.client, plane.uid, 'a')
    ref.update({'original_merged_into': 'm', 'original_owed_at': jobs._now()})
    original(plane, bucket, cid='a', name='first')
    original(plane, bucket, cid='other', name='last')
    monkeypatch.setattr(audio_purge, '_REVIEW_FILES', 1)

    def page():
        audio_purge.delete_linked_originals(bucket, plane.uid, None, real_gcs=False, review={'a': ref.get()})
        return 'original_unresolved_at' in ref.get().to_dict()

    assert page() and page()
    card(plane, 'm')
    with monkeypatch.context() as patch:

        def fail(*args, **kwargs):
            raise RuntimeError('failed lookup')

        patch.setattr(audio_purge, '_is_needed_by', fail)
        assert page()
    assert page()
    assert page() and not page()


def test_a_living_claim_on_a_source_survives_its_removal(plane, bucket, sent, remove):
    card(plane, 'live')
    plane.client.document(f'users/{plane.uid}/conversations/owner').update({'created_at': jobs._now()})
    source = plane.client.document(f'users/{plane.uid}/conversations/source')
    source.update({'claims': [{'conversation_id': 'live'}]})
    blob = original(plane, bucket, cid='source')
    assert remove('owner').is_success
    assert mark_of(plane, 'source').get().get('recording_claimants') == ['live']
    assert not source.get().exists and blob.exists()
    owner_deletes(plane, 'live')
    assert not blob.exists()


def test_unreadable_storage_page_is_not_a_clear_pass(plane, bucket, sent, monkeypatch):
    jobs.owe_originals(plane.uid, 'x', 'shared')
    ref = jobs.originals_ref(plane.client, plane.uid, 'x')
    ref.update({'uncertain_count': 2, 'uncertain_oldest': jobs._now() - timedelta(days=5)})
    clear = metrics.SESSION_AUDIO_PURGE_PASSES.labels('clear')._value
    before = clear.get()

    def unavailable(*args):
        raise RuntimeError('unavailable')

    monkeypatch.setattr(audio_purge, '_original_page', unavailable)
    with pytest.raises(RuntimeError, match='unavailable'):
        follow.revisit_shared(plane.client, jobs._now())
    _pass(sent)
    assert clear.get() == before
    assert metrics.UNCERTAIN_FILES.labels('reviewed')._value.get() == 2
    assert metrics.UNCERTAIN_AGE.labels('reviewed')._value.get() >= 5 * 86400


def test_delivery_distinguishes_a_merge_mark(plane, bucket, sent):
    blob = original(plane, bucket, cid='unknown')
    mark_of(plane, 'c').set({'kept_by_merge': True, 'erases_voice_samples': False})
    link = register(plane, blob)
    link.update({'state': 'ready', 'ids': ['c']})
    follow.deliver(plane.client, bucket, link.get())
    assert not link.get().exists and not records(plane)


def test_merged_age_requires_a_complete_review(plane, bucket, sent):
    card(plane, 'm')
    owner_deletes(plane, 'm')
    blob = original(plane, bucket, cid='a')
    link = register(plane, blob)
    jobs.owe_originals(plane.uid, 'a', 'shared')
    ref = jobs.originals_ref(plane.client, plane.uid, 'a')
    since = jobs._now() - timedelta(days=15)
    ref.update({'original_merged_into': 'm', 'original_claimants': [], 'original_owed_at': since})
    _pass(sent)
    assert metrics.ORIGINALS_OWED.labels('merged')._value.get() == 0
    follow.revisit_shared(plane.client, jobs._now())
    _pass(sent)
    assert ref.get().get('original_review_due_at') == since
    assert metrics.ORIGINALS_OWED_AGE.labels('merged')._value.get() >= 15 * 86400
    card(plane, 'live')
    blob.metadata = {**blob.metadata, links.FINAL: '["live"]'}
    blob.patch()
    link.delete()
    follow.revisit_shared(plane.client, jobs._now() + timedelta(days=1))
    _pass(sent)
    assert blob.exists() and 'original_review_due_at' not in ref.get().to_dict()
    assert metrics.ORIGINALS_OWED_AGE.labels('merged')._value.get() == 0
