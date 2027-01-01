"""Recording and merge erasures with local object versions and a loopback database."""

from datetime import timedelta, datetime, timezone
from unittest.mock import Mock

import pytest

from database import recording_purge_proof as release_proof
from google.cloud.firestore_v1 import document, query

from database import conversation_merge_jobs as merges, conversation_tombstones as marks
from database import conversations_v3 as store, kept_originals, merged_sources, session_audio_purge_jobs as jobs
from tests.integration.test_audio_link_cleanup_emulator import (
    due,
    mark_of,
    original,
    register,
    setup,
    sweep,  # noqa: F401
)
from tests.integration.test_session_audio_purge_emulator import (
    _deleted_recording,
    _pass,
    _purge_world,
    _row,
    _store,
    bucket,
    merge,
    plane,
    purge_tasks,
    sent,  # noqa: F401
)
from utils.conversations import wider_delete
from utils.conversations.v3 import service
from utils.other import storage

pytestmark = pytest.mark.integration


@pytest.fixture(params=['true', 'false'])
def recording(plane, monkeypatch, request):
    _purge_world(plane, monkeypatch)
    monkeypatch.setenv('AUDIO_LINK_CLEANUP_ENABLED', 'false')
    monkeypatch.setenv('CONVERSATIONS_V3_AUDIO_PURGE_PAUSED', request.param)
    root = _row(plane, 'rec')
    root.set(dict(id='rec', status='completed', recording=True, claims=[], v3_audio_purge_pending=True))
    return root


def test_recording_release_and_a_later_cascade(plane, recording):
    assert store.claim_audio_purge(plane.uid, 'rec')
    mark = mark_of(plane, 'rec').get().to_dict()
    assert mark[marks.DELETE_SCOPE] == marks.NOT_BY_PERSON
    assert not marks.adds_to_delete(plane.uid, 'rec', marks.DeleteScope.EVERYTHING)
    assert merged_sources.erased_with(plane.uid, 'rec') == []


def test_recording_donors_follow_the_recorded_scope_once(plane, recording):
    recording.update({store.SETTLED_FIELD: True, store.RETAINED_DONORS_FIELD: ['new', 'prior']})
    mark_of(plane, 'rec').set({marks.DELETE_SCOPE: 'with_memories'})
    prior = mark_of(plane, 'prior')
    prior.set({marks.DELETE_SCOPE: 'conversation'})
    before = prior.get()
    assert store.claim_audio_purge(plane.uid, 'rec')
    assert prior.get().update_time == before.update_time
    donor = mark_of(plane, 'new').get().to_dict()
    assert donor['recording_purge'] and donor['recording_claimants'] == []
    assert donor[marks.DELETE_SCOPE] == 'with_memories'
    assert not marks.adds_to_delete(plane.uid, 'new', marks.DeleteScope.WITH_MEMORIES)
    assert marks.adds_to_delete(plane.uid, 'new', marks.DeleteScope.EVERYTHING)
    assert merged_sources.erased_with(plane.uid, 'rec') == []


def test_recording_merge_receipt_and_repeat_scope(plane, recording):
    recording.update({'merge_target_job_id': 'job'})
    assert store.claim_audio_purge(plane.uid, 'rec')
    _row(plane, 'source').set(dict(status='completed', recording=True, claims=[], v3_audio_purge_pending=True))
    assert store.claim_audio_purge(plane.uid, 'source')
    job = plane.client.collection(merges.COLLECTION).document('job')
    job.set(dict(uid=plane.uid, merge_target_id='other', conversation_ids=['source']))
    assert merged_sources.merged_from(plane.uid, 'rec') == []
    job.update({'merge_target_id': 'rec'})
    assert merged_sources.merged_from(plane.uid, 'rec') == ['source']
    assert not wider_delete.adds(plane.uid, 'rec', marks.DeleteScope.EVERYTHING)


def test_named_destinations_at_recording_release(plane, recording, bucket, sent):
    _row(plane, 'other').set({'id': 'other'})
    shared = original(plane, bucket, cid='rec', final_conversation_ids='["rec","other"]')
    own = original(plane, bucket, cid='rec', name='own')
    waiting = original(plane, bucket, cid='rec', name='waiting')
    link = register(plane, waiting)
    service.purge_audio(plane.uid, 'rec')
    mark = mark_of(plane, 'rec').get().to_dict()
    assert mark['recording_purge'] and mark['recording_claimants'] == [] and marks.ERASES_VOICE_SAMPLES not in mark
    assert shared.exists() and waiting.exists() and not own.exists()
    assert not recording.get().get('v3_audio_purge_pending')
    link.delete()
    ref = jobs.originals_ref(plane.client, plane.uid, 'rec')
    due(ref)
    assert _pass(sent) and not waiting.exists() and shared.exists() and ref.get().get('last_outcome') == 'shared'


@pytest.mark.parametrize('when', ['claim', 'gate'])
@pytest.mark.parametrize('kind', ['claim', 'listing', 'earlier', 'move'])
def test_a_recording_keeps_its_pending_bit(plane, recording, bucket, monkeypatch, when, kind):
    other = _row(plane, 'other')
    other.set({'id': 'other'})
    audio = _store(plane, bucket, 'rec')
    upload = original(plane, bucket, cid='rec')

    def change():
        if kind == 'listing':
            other.update({'v3_recording_ids': ['rec']})
        elif kind == 'claim':
            recording.update({'claims': [{'conversation_id': 'other'}]})
        elif kind == 'move':
            recording.update({'sync_merged_into': 'other'})
        else:
            mark_of(plane, 'rec').set({'recording_claimants': ['other']}, merge=True)

    if when == 'claim':
        change()
    else:
        real = storage.audio_purge_gate

        def gate(uid):
            change()
            return real(uid)

        monkeypatch.setattr(storage, 'audio_purge_gate', gate)
    service.purge_audio(plane.uid, 'rec')
    if kind == 'listing':
        assert not audio.exists() and not upload.exists() and not recording.get().get('v3_audio_purge_pending')
        return
    assert recording.get().get('v3_audio_purge_retry_after') > jobs._now()
    assert audio.exists() and upload.exists() and recording.get().get('v3_audio_purge_pending')
    if when == 'claim':
        assert 'v3_audio_erased' not in recording.get().to_dict()


@pytest.mark.parametrize('stop', ['chunks', 'recording', 'finish'])
def test_repeated_go_erasure(plane, bucket, sent, monkeypatch, stop):
    _deleted_recording(plane, monkeypatch)
    root = _row(plane, 'survivor')
    _store(plane, bucket, 'conversation')
    site, name = {
        'chunks': (storage, 'delete_conversation_chunks'),
        'recording': (storage, 'delete_privacy_conversation_audio'),
        'finish': (service.conversations_db, 'update_conversation'),
    }[stop]
    with monkeypatch.context() as patch:
        patch.setattr(site, name, Mock(side_effect=InterruptedError))
        with pytest.raises(InterruptedError):
            service.purge_audio(plane.uid, 'survivor')
    audio = _store(plane, bucket, 'conversation')
    listing = _row(plane, 'other')
    listing.set({'sync_merged_from': ['conversation']})
    own = _store(plane, bucket, 'survivor')
    peer = _store(plane, bucket, 'middle')
    service.purge_audio(plane.uid, 'survivor')
    assert not own.exists() and not peer.exists()
    assert root.get().get('v3_audio_purge_retry_after') > jobs._now()
    assert audio.exists() and 'conversation' in root.get().get(store.AUDIO_PURGE_GO_SOURCES_FIELD)
    listing.delete()
    service.purge_audio(plane.uid, 'survivor')
    assert not audio.exists() and not root.get().get('v3_audio_purge_pending')
    late = _store(plane, bucket, 'survivor')
    listing.set({'v3_recording_ids': ['survivor']})
    ref = jobs._delete_ref(plane.client, plane.uid, 'survivor')
    ref.update({'armed_at': jobs._now() - jobs.PASSES[-1], 'due_at': jobs._now()})
    assert _pass(sent) and not late.exists() and not ref.get().exists


@pytest.mark.parametrize('block', ['leased', 'queued', 'held', 'expired', 'listing', 'claim'])
def test_cleanup_checks_its_lease_and_destination(plane, merge, bucket, block):
    source, target = _row(plane, 's'), _row(plane, 't')
    source.set(dict(status='merging', merge_job_id='a', transcript_corrections_moved_to='t'))
    target.set(dict(external_data={'merge_metadata': {'source_conversation_ids': ['s']}}))
    copied = _store(plane, bucket, 's')
    ref = plane.client.collection(merges.COLLECTION).document('a')
    state = dict(
        kind=merges.KIND,
        uid=plane.uid,
        conversation_ids=['s'],
        merge_target_id='t',
        status='leased',
        phase='source_cleanup',
        lease_epoch=1,
        lease_expires_at=jobs._now() + timedelta(minutes=3),
    )
    ref.set(state)
    claim = merges.CleanupClaim('a', 1, 't')
    peer = ref.parent.document('b')
    other = _row(plane, 'other')
    if block == 'expired':
        ref.update({'lease_expires_at': jobs._now() - timedelta(minutes=1)})
    elif block == 'listing':
        other.set({'sync_merged_from': ['s']})
    elif block == 'claim':
        other.set({'id': 'other'})
        source.update({'claims': [{'conversation_id': 'other'}]})
    else:
        peer.set({**state, **({'phase': 'held', 'status': 'waiting'} if block == 'held' else {'status': block})})
    with storage.audio_purge_gate(plane.uid), pytest.raises((marks.SourcesUndecided, RuntimeError)):
        kept_originals.check_cleanup(plane.uid, 's', 't', claim, None)
    with pytest.raises((marks.SourcesUndecided, RuntimeError)):
        merge.delete_merged_source(plane.uid, 's', 't', merge_claim=claim)
    assert copied.exists() and source.get().exists
    peer.delete()
    ref.set(state)
    other.delete()
    source.update({'claims': []})
    if block == 'claim':
        marks.record_deletion(plane.uid, 'other')
    merge.delete_merged_source(plane.uid, 's', 't', merge_claim=claim)
    assert not copied.exists() and not source.get().exists
    ref.delete()
    blob = original(plane, bucket, cid='s')
    sweep(plane, 'elsewhere')
    assert blob.exists() and jobs.originals_ref(plane.client, plane.uid, 's').get().get('original_merged_into') == 't'


def test_recording_reads(plane, bucket, recording, monkeypatch):
    blob = original(plane, bucket, cid='rec')
    calls = []

    def count(cls, name):
        real = getattr(cls, name)

        def read(ref, *args, **kwargs):
            calls.append(ref.path if name == 'get' else ref._parent.id)
            return real(ref, *args, **kwargs)

        monkeypatch.setattr(cls, name, read)

    count(document.DocumentReference, 'get')
    count(query.Query, 'stream')
    service.purge_audio(plane.uid, 'rec')
    assert len(calls) < 7 + 35
    assert not blob.exists()


def test_ancestor_rearm_keeps_intent_and_rejects_the_old_dispatch(plane, bucket, monkeypatch):
    uid = plane.uid
    source = _row(plane, 'a')
    source.set({'claims': []})
    kept_originals.leave(bucket, uid, 'a', 'm')
    source.delete()
    mark_of(plane, 'm').set({'created_at': jobs._now(), 'recording_claimants': [], marks.ERASES_VOICE_SAMPLES: False})
    ref = jobs.originals_ref(plane.client, uid, 'a')
    kept_originals.owe(uid, lambda: ['a'])
    since = ref.get().get('original_owed_at')
    assert ref.get().get('original_due')
    ref.update({'dispatched_at': since, 'original_generation': 17})
    kept_originals.owe(uid, lambda: ['a'])
    assert {'dispatched_at', 'original_generation'}.isdisjoint(ref.get().to_dict())
    late = original(plane, bucket, cid='a')
    assert jobs.run(ref.id, 17, erase=Mock(), sweep_originals=storage.sweep_originals) == 'superseded'
    assert late.exists() and ref.get().get('original_owed_at') == since
    ref.update({'dispatched_at': since, 'original_generation': 18})
    monkeypatch.setenv('SYNC_ARCHIVE_FOLLOWUP_ENABLED', 'true')
    assert jobs.run(ref.id, 18, erase=Mock(), sweep_originals=storage.sweep_originals) == 'erased'
    assert not ref.get().exists and not late.exists()


@pytest.mark.parametrize('field', ['claims', 'v3_pending', 'v3_backfill_run', store.MERGE_TARGET_FIELD])
def test_go_custody_before_the_first_commit(plane, bucket, sent, monkeypatch, field):
    _deleted_recording(plane, monkeypatch)
    source = _row(plane, 'conversation')
    before = source.get().to_dict()
    source.update({field: [{'conversation_id': 'other'}] if field == 'claims' else 'other'})
    root = _row(plane, 'survivor')
    audio = _store(plane, bucket, 'conversation')
    service.purge_audio(plane.uid, 'survivor')
    assert audio.exists() and mark_of(plane, 'survivor').get().exists
    assert root.get().get('v3_audio_purge_pending') == (field == 'v3_pending')
    if field == 'v3_pending':
        assert root.get().get('v3_audio_purge_retry_after') > jobs._now()
        source.set(before)
        service.purge_audio(plane.uid, 'survivor')
        assert not audio.exists() and not root.get().get('v3_audio_purge_pending')


@pytest.mark.parametrize('field', merged_sources.LISTS)
def test_controlled_proof_includes_all_root_listings(plane, recording, field, monkeypatch):
    monkeypatch.delenv('GO_BATCH_WORKERD_URL', raising=False)
    end = datetime.now(timezone.utc)
    recording.update({'deleted_spans': [dict(start=end - timedelta(seconds=5), end=end, conversation_id='card')]})
    other = _row(plane, 'live')
    other.set({'deleted': False})
    other.update({field: ['rec']})
    with pytest.raises(release_proof.Refused, match='listing'):
        release_proof.precheck(plane.client, plane.uid, 'rec')
    assert not mark_of(plane, 'rec').get().exists
