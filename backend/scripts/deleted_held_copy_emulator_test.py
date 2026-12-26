#!/usr/bin/env python3
# LIFECYCLE: permanent
"""Loopback-only proof: what a person deletes also loses its source copy in ``chunks/{uid}/cap-held/``.

Real deletion intent, batch purge, hand-off, settlement and erasure run against the Firestore
emulator. Only object storage and the Go receipt service are replaced. Synthetic data only.
"""

import asyncio
import os
import sys
import time
import traceback
from contextlib import ExitStack
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault('ENCRYPTION_SECRET', 'omi_held_audio_emulator_secret_key_32_bytes')
os.environ.setdefault('OMI_ENV_STAGE', 'prod')
os.environ.setdefault('GOOGLE_CLOUD_PROJECT', 'demo-held-audio')

from google.auth.credentials import AnonymousCredentials
from google.cloud import firestore

from database import (
    batch_go_privacy,
    batch_pipeline_conversation_purge as conversation_purge,
    batch_pipeline_purge as inline_purge,
    batch_pipeline_store,
    cap_hold_redrive as redrive_store,
    conversation_batch_purge_jobs as purge_jobs,
    conversation_tombstones,
    conversations_v3,
    go_conversation_purge,
    held_copy_deletions,
    legal_holds,
)
from config import conversation_purge_switches
from config.conversation_purge_switches import HELD_COPIES_SINCE
from config.record_wal_duplicate import DEVICE_ORIGINAL_FIELD
from database.batch_pipeline_privacy import privacy_owner_key
from utils.batch_pipeline import cap_hold_admission, go_session, owner_cancel
from utils.batch_pipeline.cap_hold_admission import HeldAdmission, held_content_id
from utils.observability.held_content import COPY_DELETION, COPY_KEPT
from utils.other import storage
from utils.sync import cap_hold, cap_hold_recovery, cap_hold_redrive, held_copy_deletion, owner_cancel_legacy

NS = 'batch_pipeline_prod'
# What projection leaves of a part when it finds the tombstone of its conversation.
DROPPED = {'conversation_id': None, 'disposition': 'superseded', 'privacy_reason': 'conversation_deleted'}
ISSUER = 'legal_hold_service'


class Bucket:
    """Object store without versions, so ``cap_hold_erasure`` takes its test-bucket path."""

    def __init__(self):
        self.objects = set()
        self.fail_deletes = 0
        self.on_delete = lambda: None

    def blob(self, name):
        def delete(**_kwargs):
            if self.fail_deletes:
                self.fail_deletes -= 1
                raise RuntimeError('synthetic storage unavailable')
            self.on_delete()
            self.objects.discard(name)

        return SimpleNamespace(name=name, delete=delete)

    def list_blobs(self, **_kwargs):
        return []


# Go had published the deleted part, or found it silent.
DELETED_AFTER_WORDS = {'cancelled': True, 'purge_terminal': True, 'projected': True, 'released': True, 'failed': False}


class Owner:
    """One synthetic person with one conversation and the copies their held audio left behind."""

    def __init__(self, client, bucket):
        self.client, self.bucket = client, bucket
        self.uid = f'held-copy-{uuid4().hex}'
        self.receipts = {}
        self.slow_pass = []
        self.user = client.collection('users').document(self.uid)
        self.user.set({'id': self.uid})

    def conversation(self, conversation_id, **row):
        self.user.collection('conversations').document(conversation_id).set({'id': conversation_id, **row})

    def held(self, hold_id, *, job=None, state='batch_admitted', **extra):
        path = f'chunks/{self.uid}/cap-held/{hold_id}.wav.enc'
        self.bucket.objects.add(path)
        row = {'state': state, 'seconds': 30.0, 'audio_path': path, 'metadata': 'synthetic', 'lease_until': 0, **extra}
        if job:
            row['batch_job_id'] = job
            self.user.collection('stt_cap_hold_reservations').document('current').set(
                {'entries': {hold_id: {'units': 1.0, 'period': '2026-12', 'batch_job_id': job, 'reserved_at': 1.0}}},
                merge=True,
            )
        self.user.collection('stt_cap_holds').document(hold_id).set(row)
        return path

    def python_upload(self, job, units, *, projected=False, placed=True, **intake):
        """An upload admitted by the Python pipeline: one unit per conversation id, made for that conversation.

        Without ``placed`` the units come from the capture clock, and only name the recording that they begin in.
        """
        segments = [f'{job}-{index}' for index in range(len(units))]
        binding = {'owner_id': self.uid, 'job_id': job, 'content_id': f'{job}-content', 'segment_ids': segments}
        for segment, conversation_id in zip(segments, units):
            target = {'target_conversation_id': conversation_id} if placed else {}
            self.client.collection(f'{NS}_jobs').document(segment).set(
                {
                    'owner_id': self.uid,
                    'owner_key': privacy_owner_key(self.uid),
                    'segment_id': segment,
                    'conversation_id': conversation_id,
                    'projection_binding': {**binding, **target},
                    'state': 'ready',
                    'priority': 1,
                    'duration_seconds': 30.0,
                }
            )
        self.client.collection(f'{NS}_intakes').document(job).set(
            {
                'owner_id': self.uid,
                'owner_key': privacy_owner_key(self.uid),
                'content_id': f'{job}-content',
                'segment_ids': segments,
                'lane': 'backfill',
                **intake,
            }
        )
        if projected:
            self.complete(job, units)

    def complete(self, job, units):
        result = {'new_memories': [], 'updated_memories': sorted(set(units)), 'failed_segments': 0, 'errors': []}
        ledger = {'status': 'completed', 'job_id': job, 'result': {**result, 'total_segments': len(units)}}
        self.user.collection('sync_content_ledger').document(f'{job}-content').set(ledger)

    def go_upload(self, hold_id, **receipt):
        handle = 'bp_go_' + uuid4().hex * 2
        if receipt.get('released'):
            receipt.setdefault('released_by', ['gone'])
        self.receipts[held_content_id(self.uid, hold_id)] = {'found': True, 'job_id': handle, 'seconds': 0, **receipt}
        return handle

    def delete(self, conversation_id, **tombstone):
        """The production delete: durable intent, then the background purge until nothing is owed."""
        with conversation_tombstones.defer_batch_purges(self.uid):
            conversation_tombstones.record_deletion(self.uid, conversation_id)
        if tombstone:
            self.user.collection('deleted_conversations').document(conversation_id).update(tombstone)
        self.user.collection('conversations').document(conversation_id).delete()
        self.drain_purge()

    def purge_recording(self, recording_id):
        """What the recording's own purge does once its last card is gone, until its batch records are erased."""
        claim = lambda: conversations_v3.claim_audio_purge(  # noqa: E731
            self.uid, recording_id, defer_intake_purge=True, firestore_client=self.client
        )
        first = claim()
        self.drain_purge()
        return first.intakes, claim().intakes

    def tombstone(self, conversation_id, **fields):
        """What a merge leaves of a conversation that it removed."""
        fields = {'conversation_id': conversation_id, 'deleted_at': purge_jobs._now(), 'merged_into': None, **fields}
        self.user.collection('deleted_conversations').document(conversation_id).set(fields)

    def drain_purge(self):
        for _ in range(12):
            rows = list(self.client.collection(purge_jobs.COLLECTION).where('uid', '==', self.uid).stream())
            rows = [row for row in rows if not (row.to_dict() or {}).get('post_window')]
            if not rows:
                return
            for row in rows:
                row.reference.update(
                    {'due_at': purge_jobs._now() - purge_jobs.timedelta(seconds=1), 'lease_until': None}
                )
                claim = purge_jobs.claim_dispatch(row.id, firestore_client=self.client)
                if claim:
                    purge_jobs.run_job(row.id, claim[0], firestore_client=self.client, sleep=lambda _s: None)
        raise AssertionError('the purge still owes work')

    def sweep(self, *, slow_pass_arrived=False):
        """One scheduled cleanup. The slow rotation reaches this owner only when told to."""
        rows = list(self.user.collection('stt_cap_holds').stream()) if slow_pass_arrived else []
        rows = [row for row in rows if (row.to_dict() or {}).get('state') in redrive_store.KINDS['handoff'][1]]
        with patch.object(redrive_store, 'discover', lambda kind, limit=None: rows if kind == 'handoff' else []):
            asyncio.run(cap_hold_redrive.sweep())

    def owed(self):
        rows = self.client.collection(purge_jobs.COLLECTION).where('held_copy_owner', '==', self.uid).stream()
        return [row for row in rows]

    def later(self):
        """Pretend that the next pass is due."""
        for row in self.owed():
            row.reference.update({'held_copy_due_at': purge_jobs._now()})

    def states(self):
        return sorted((row.to_dict() or {}).get('state') for row in self.user.collection('stt_cap_holds').stream())

    def kept_reason(self, hold_id='h'):
        return (self.user.collection('stt_cap_holds').document(hold_id).get().to_dict() or {}).get('held_copy_kept')

    def reserved(self):
        row = self.user.collection('stt_cap_hold_reservations').document('current').get().to_dict() or {}
        return row.get('entries')

    def erased(self, paths):
        return sum(path not in self.bucket.objects for path in paths)

    def assert_erased(self, path):
        assert path not in self.bucket.objects, f'the copy is still stored; hold states {self.states()}'

    def transcribed(self, segment, **projection):
        self.client.collection(f'{NS}_results').document(segment).set(
            {
                'owner_id': self.uid,
                'owner_key': privacy_owner_key(self.uid),
                'segment_id': segment,
                'projection': {'state': 'ready', 'conversation_id': 'live', **projection},
                'projection_state': 'completed',
            }
        )

    def known_to_batch(self):
        """The purge erases a part's result only for an owner that the pipeline knows."""
        self.client.collection(f'{NS}_owners').document(privacy_owner_key(self.uid)).set({'owner_id': self.uid})

    def assert_kept_for(self, why, *, hold=None, **intake):
        """Delete ``gone``, whose upload has one unit, and expect the copy to stay for this reason."""
        self.python_upload('bp_one', ['gone'], **intake)
        path = self.held('h', job='bp_one', **(hold or {}))
        self.delete('gone')
        self.sweep()
        self.assert_kept(path)
        assert self.kept_reason() == why, self.kept_reason()
        return path

    def assert_kept(self, path):
        assert path in self.bucket.objects, 'a copy that a live conversation still needs was erased'


def go_projected_before_deletion(owner):
    """а) Go transcribed the copy, then the person deleted the conversation."""
    owner.conversation('gone', sync_batch_session_id='session')
    path = owner.held('h', job=owner.go_upload('h', **DELETED_AFTER_WORDS))
    owner.delete('gone')
    owner.sweep()
    owner.assert_erased(path)


def go_deleted_before_projection(owner):
    """б) The person deleted the conversation before Go transcribed the copy."""
    owner.conversation('gone', sync_batch_session_id='session')
    path = owner.held(
        'h',
        job=owner.go_upload('h', cancelled=True, purge_terminal=True, projected=False, released=True, failed=False),
    )
    owner.delete('gone')
    owner.sweep()
    owner.sweep(slow_pass_arrived=True)
    owner.sweep(slow_pass_arrived=True)
    owner.assert_erased(path)


def python_only_conversation(owner):
    """в) The Python pipeline's intake row goes with the conversation, and it was the copy's only link."""
    owner.conversation('gone')
    owner.python_upload('bp_one', ['gone'])
    path = owner.held('h', job='bp_one')
    owner.delete('gone')
    assert not owner.client.collection(f'{NS}_intakes').document('bp_one').get().exists
    owner.sweep()
    owner.sweep(slow_pass_arrived=True)
    owner.sweep(slow_pass_arrived=True)
    owner.assert_erased(path)


def python_projected_before_deletion(owner):
    """в2) Transcribed already, but the slow pass had not come round before the person deleted it."""
    owner.conversation('gone')
    owner.python_upload('bp_one', ['gone'], projected=True)
    path = owner.held('h', job='bp_one')
    owner.delete('gone')
    owner.sweep()
    owner.sweep(slow_pass_arrived=True)
    owner.assert_erased(path)


def slow_pass_erases_a_projected_copy(owner):
    """Control: without a deletion the slow pass still erases what is transcribed."""
    owner.conversation('kept')
    owner.python_upload('bp_one', ['kept'], projected=True)
    path = owner.held('h', job='bp_one')
    owner.sweep(slow_pass_arrived=True)
    owner.assert_erased(path)


def slow_pass_erases_a_copy_go_transcribed(owner):
    """Control: the same rule for Go."""
    owner.conversation('kept', sync_batch_session_id='session')
    path = owner.held('h', job=owner.go_upload('h', projected=True, failed=False))
    owner.sweep(slow_pass_arrived=True)
    owner.assert_erased(path)


def python_copy_shared_with_a_live_conversation(owner):
    """Control: another conversation's unit of the same upload still waits for transcription."""
    owner.conversation('gone')
    owner.conversation('live')
    owner.python_upload('bp_two', ['gone', 'live'])
    path = owner.held('h', job='bp_two')
    owner.delete('gone')
    owner.sweep()
    owner.sweep(slow_pass_arrived=True)
    owner.assert_kept(path)


def go_copy_shared_with_a_live_conversation(owner):
    """Control: Go still waits to transcribe another conversation from the same upload."""
    owner.conversation('gone', sync_batch_session_id='session')
    receipt = {'cancelled': True, 'projected': False, 'released': False, 'failed': False}
    path = owner.held('h', job=owner.go_upload('h', purge_terminal=False, **receipt))
    owner.delete('gone')
    owner.sweep()
    owner.sweep(slow_pass_arrived=True)
    owner.assert_kept(path)


def python_copy_of_two_deleted_conversations(owner):
    """The copy goes with the last conversation that it fed."""
    owner.conversation('gone')
    owner.conversation('gone-too')
    owner.python_upload('bp_two', ['gone', 'gone-too'])
    path = owner.held('h', job='bp_two')
    owner.delete('gone')
    owner.sweep()
    owner.assert_kept(path)
    owner.delete('gone-too')
    owner.sweep()
    owner.assert_erased(path)


def python_copy_whose_live_part_is_transcribed(owner):
    """The live conversation has its words, and the part that never got any is deleted."""
    owner.conversation('gone')
    owner.conversation('live')
    owner.python_upload('bp_two', ['gone', 'live'])
    owner.transcribed('bp_two-1')
    path = owner.held('h', job='bp_two')
    owner.delete('gone')
    owner.sweep()
    owner.assert_erased(path)


def claimed_recording(owner, conversation_id, **row):
    claims = [{'conversation_id': 'card', 'start': 1, 'end': 2}]
    owner.conversation(conversation_id, recording=True, claims=claims, **row)
    owner.conversation('card')


def recording_that_feeds_another_card(owner):
    """The deleted recording is still claimed by a card that its owner kept. Its row goes before the purge runs."""
    claimed_recording(owner, 'gone')
    owner.assert_kept_for('claimed')


def go_copy_of_a_recording_that_feeds_another_card(owner):
    claimed_recording(owner, 'gone', sync_batch_session_id='session')
    path = owner.held('h', job=owner.go_upload('h', **{**DELETED_AFTER_WORDS, 'projected': False}))
    owner.delete('gone')
    with patch.dict(os.environ, {HELD_COPIES_SINCE: 'all'}):
        owner.sweep(slow_pass_arrived=True)
    owner.assert_kept(path)
    assert owner.kept_reason() == 'claimed', owner.kept_reason()


def recording_merged_into_a_live_conversation(owner):
    owner.conversation('gone', deleted=True, sync_merged_into='live')
    owner.conversation('live')
    owner.assert_kept_for('merged')


def recording_merged_by_the_go_worker(owner):
    """The chain passes a conversation that the Go merge worker removed. Its tombstone names the field differently."""
    owner.conversation('gone', deleted=True, sync_merged_into='middle')
    owner.tombstone('middle', sync_merged_into='live')
    owner.conversation('live')
    owner.assert_kept_for('merged')


def recording_whose_merge_chain_breaks(owner):
    owner.conversation('gone', deleted=True, sync_merged_into='nowhere')
    owner.assert_kept_for('merged')


def recording_with_a_tombstone_of_an_older_worker(owner):
    """The older worker did not write that the recording was merged. The copy stays, limit or no limit."""
    owner.conversation('gone', deleted=True, sync_merged_into='live')
    owner.conversation('live')
    owner.user.collection('deleted_conversations').document('gone').set({'deleted_at': purge_jobs._now()})
    path = owner.assert_kept_for('unknown')
    with patch.dict(os.environ, {HELD_COPIES_SINCE: 'all'}):
        owner.sweep(slow_pass_arrived=True)
    owner.assert_kept(path)


def recording_and_its_card_both_deleted(owner):
    claimed_recording(owner, 'gone')
    owner.python_upload('bp_one', ['gone'])
    path = owner.held('h', job='bp_one')
    owner.delete('card')
    owner.delete('gone')
    owner.sweep()
    owner.assert_erased(path)


def go_copy_of_a_merged_row_without_its_own_tombstone(owner):
    """Deleting a conversation also deletes the row that it took in. Only the first has a deletion date."""
    owner.conversation('source', deleted=True, sync_merged_into='gone', sync_batch_session_id='session')
    path = go_copy_without_words(owner, released=True, released_by=['source'])
    owner.delete('gone')
    owner.sweep()
    owner.assert_erased(path)


def upload_joined_with_others(owner):
    owner.conversation('gone')
    owner.assert_kept_for('coalesced', coalesce_group='group')


def copy_kept_for_a_failed_part(owner):
    owner.conversation('gone')
    owner.assert_kept_for('retained', hold={'failed_reconciliation': True})


def shared_upload(owner, *, speech=True, recovery=None, **intake):
    """``gone`` never got its words. ``live`` is the other part of the same upload, and is published."""
    owner.conversation('live')
    owner.python_upload('bp_two', ['gone', 'live'], **intake)
    owner.transcribed('bp_two-1')
    if not speech:
        result = {'result': {'outcome': 'no_recoverable_speech'}}
        owner.client.collection(f'{NS}_results').document('bp_two-1').update(result)
    if recovery:
        owner.client.collection(f'{NS}_jobs').document('bp_two-1').update({'recovery_state': recovery})
    path = owner.held('h', job='bp_two')
    owner.delete('gone')
    for _ in range(2):
        owner.later()
        owner.sweep(slow_pass_arrived=True)
    return path


def shared_upload_whose_deleted_part_feeds_another_card(owner):
    claimed_recording(owner, 'gone')
    owner.assert_kept(shared_upload(owner))
    assert owner.kept_reason() == 'claimed', owner.kept_reason()


def shared_upload_whose_deleted_part_also_names_a_live_conversation(owner):
    for name in ('gone', 'live', 'other'):
        owner.conversation(name)
    owner.python_upload('bp_two', ['gone', 'other'])
    owner.client.collection(f'{NS}_jobs').document('bp_two-0').update({'conversation_ids': ['gone', 'live']})
    owner.transcribed('bp_two-1')
    path = owner.held('h', job='bp_two')
    owner.delete('gone')
    owner.sweep(slow_pass_arrived=True)
    owner.assert_kept(path)
    assert owner.kept_reason() == 'claimed', owner.kept_reason()


def shared_upload_whose_deleted_part_also_names_an_absorbed_conversation(owner):
    """The other conversation has no row any more, but its words belong to a card that its owner kept."""
    owner.conversation('joined')
    owner.tombstone('donor', merged_into='joined')
    owner.tombstone('recording', claimed_by=['joined'])
    owner.conversation('source')
    source = owner.user.collection('conversations').document('source')
    go_conversation_purge.delete_document(owner.client, source, owner.uid, 'source', 'joined')
    for name in ('donor', 'recording', 'source'):
        path = part_that_also_names(owner, name)
        owner.assert_kept(path)
        assert owner.kept_reason(name) == 'claimed', (name, owner.kept_reason(name))


def shared_upload_whose_deleted_part_also_names_a_redirect_to_it(owner):
    owner.conversation('donor', deleted=True, sync_merged_into='gone-donor')
    owner.assert_erased(part_that_also_names(owner, 'donor'))


def part_that_also_names(owner, name):
    """An upload whose first part waits for its words and names ``gone-…`` and ``name``. The person deletes the first."""
    for conversation in (f'gone-{name}', f'live-{name}'):
        owner.conversation(conversation)
    owner.python_upload(f'bp_{name}', [f'gone-{name}', f'live-{name}'])
    names = {'conversation_ids': [f'gone-{name}', name], 'recovery_state': 'held'}
    owner.client.collection(f'{NS}_jobs').document(f'bp_{name}-0').update(names)
    owner.transcribed(f'bp_{name}-1')
    path = owner.held(name, job=f'bp_{name}')
    owner.delete(f'gone-{name}')
    owner.sweep(slow_pass_arrived=True)
    return path


def recording_with_many_claims_of_one_deleted_card(owner):
    """A purge step holds its gate for 8 seconds, so it cannot read the same card once per claim."""
    owner.tombstone('card')
    owner.conversation('gone', claims=[{'conversation_id': 'card', 'start': start} for start in range(300)])
    owner.python_upload('bp_one', ['gone'])
    path = owner.held('h', job='bp_one')
    with conversation_tombstones.defer_batch_purges(owner.uid):
        conversation_tombstones.record_deletion(owner.uid, 'gone')
    reads = []
    get = firestore.DocumentReference.get

    def counted(reference, *args, **kwargs):
        reads.append(reference.id)
        return get(reference, *args, **kwargs)

    with patch.object(firestore.DocumentReference, 'get', counted):
        owner.drain_purge()
    assert reads.count('card') < 20, reads.count('card')
    owner.sweep(slow_pass_arrived=True)
    owner.assert_erased(path)


def shared_upload_that_lost_its_needed_part_first(owner):
    """The upload forgets a part once it is purged. The copy still remembers why it stays."""
    owner.conversation('donor', deleted=True, sync_merged_into='joined')
    owner.conversation('joined', sync_merged_from=['donor'])
    claimed_recording(owner, 'recording')
    paths = []
    for needed, why in (('donor', 'merged'), ('recording', 'claimed')):
        owner.conversation(f'gone-{needed}')
        owner.python_upload(f'bp_{needed}', [needed, f'gone-{needed}'])
        paths.append(owner.held(needed, job=f'bp_{needed}'))
        owner.delete(needed)
        owner.delete(f'gone-{needed}')
        owner.sweep(slow_pass_arrived=True)
        assert owner.kept_reason(needed) == why, owner.kept_reason(needed)
    for path in paths:
        owner.assert_kept(path)


def shared_upload_that_lost_a_part_to_a_manual_merge(owner):
    """A manual merge purges its sources at once, without the background job. The copy must remember that too."""
    owner.conversation('donor', deleted=True, sync_merged_into='joined')
    owner.conversation('joined', sync_merged_from=['donor'])
    claimed_recording(owner, 'recording')
    owner.conversation('plain')
    for needed, why in (('donor', 'merged'), ('recording', 'claimed'), ('plain', None)):
        owner.conversation(f'gone-{needed}')
        owner.python_upload(f'bp_{needed}', [needed, f'gone-{needed}'])
        path = owner.held(needed, job=f'bp_{needed}')
        conversation_tombstones.record_deletion(owner.uid, needed)
        upload = owner.client.collection(f'{NS}_intakes').document(f'bp_{needed}').get().to_dict()
        assert upload['segment_ids'] == [f'bp_{needed}-1'], upload['segment_ids']
        assert owner.kept_reason(needed) == why, owner.kept_reason(needed)
        owner.delete(f'gone-{needed}')
        owner.sweep(slow_pass_arrived=True)
        (owner.assert_kept if why else owner.assert_erased)(path)


def shared_upload_whose_merged_part_was_settled_as_deleted(owner):
    """Projection may reach a part after its tombstone is written and before its job is purged. The part then looks
    finished, but its words were dropped, and the merged conversation still needs the audio."""
    owner.conversation('donor', deleted=True, sync_merged_into='joined')
    owner.conversation('joined', sync_merged_from=['donor'])
    owner.tombstone('go-donor', merged_into=None, sync_merged_into='joined')
    owner.known_to_batch()
    owner.conversation('plain')
    for part, why in (('donor', 'merged'), ('go-donor', 'merged'), ('plain', None)):
        owner.conversation(f'gone-{part}')
        owner.python_upload(f'bp_{part}', [part, f'gone-{part}'])
        owner.transcribed(f'bp_{part}-0', **DROPPED)
        path = owner.held(part, job=f'bp_{part}')
        if part != 'go-donor':  # The Go worker writes the tombstone and leaves the Python rows alone.
            conversation_tombstones.record_deletion(owner.uid, part)
            assert owner.kept_reason(part) == why, owner.kept_reason(part)
        owner.delete(f'gone-{part}')
        owner.sweep(slow_pass_arrived=True)
        (owner.assert_kept if why else owner.assert_erased)(path)


def finished_upload_whose_words_were_dropped(owner):
    """Projection reaches the part after the tombstone and before the purge. It drops the words and finishes the
    upload, so nothing waits any more, and only the merge says that a living conversation still needs the audio."""
    owner.known_to_batch()
    owner.conversation('donor', deleted=True, sync_merged_into='joined')
    owner.conversation('joined', sync_merged_from=['donor', 'go-donor'])
    owner.tombstone('go-donor', merged_into=None, sync_merged_into='joined')
    claimed_recording(owner, 'recording')
    owner.conversation('plain')
    for part, why in (('donor', 'merged'), ('go-donor', 'merged'), ('recording', 'claimed'), ('plain', None)):
        owner.python_upload(f'bp_{part}', [part], projected=True)
        owner.transcribed(f'bp_{part}-0', **DROPPED)
        path = owner.held(part, job=f'bp_{part}')
        owner.delete(part)
        owner.sweep(slow_pass_arrived=True)
        assert owner.kept_reason(part) == why, (part, owner.kept_reason(part))
        (owner.assert_kept if why else owner.assert_erased)(path)


def finished_shared_upload_whose_words_were_dropped(owner):
    """The same for an upload of two conversations. Nobody purges the part of a merge that the Go worker made."""
    owner.known_to_batch()
    owner.conversation('donor', deleted=True, sync_merged_into='joined')
    owner.conversation('joined', sync_merged_from=['donor', 'go-donor'])
    owner.tombstone('go-donor', merged_into=None, sync_merged_into='joined')
    owner.conversation('plain')
    for part in ('donor', 'go-donor', 'plain'):
        gone = f'gone-{part}'
        owner.conversation(gone)
        owner.python_upload(f'bp_{part}', [part, gone], projected=True)
        owner.transcribed(f'bp_{part}-0', **DROPPED)
        owner.transcribed(f'bp_{part}-1', conversation_id=gone)
        path = owner.held(part, job=f'bp_{part}')
        if part != 'go-donor':
            owner.delete(part)
        owner.delete(gone)
        for _ in range(2):
            owner.sweep(slow_pass_arrived=True)
        (owner.assert_erased if part == 'plain' else owner.assert_kept)(path)


def slow_pass_before_the_purge_of_dropped_words(owner):
    """The slow rotation can reach a finished upload first. It leaves the copy until the living conversation goes."""
    owner.conversation('joined', sync_merged_from=['go-donor'])
    owner.tombstone('go-donor', merged_into=None, sync_merged_into='joined')
    owner.tombstone('plain')
    owner.tombstone('older-worker')
    owner.user.collection('deleted_conversations').document('older-worker').update(
        {'merged_into': firestore.DELETE_FIELD}
    )
    owner.python_upload('bp_both', ['older-worker', 'go-donor'], projected=True)
    for segment in ('bp_both-0', 'bp_both-1'):
        owner.transcribed(segment, **DROPPED)
    paths = {'both': owner.held('both', job='bp_both')}
    for part in ('go-donor', 'plain', 'older-worker'):
        # The second part of the unit already gave its words to a living conversation.
        owner.python_upload(f'bp_{part}', [part], projected=True)
        owner.client.collection(f'{NS}_jobs').document(f'bp_{part}-0').update({'conversation_ids': ['joined']})
        owner.transcribed(f'bp_{part}-0', **DROPPED)
        paths[part] = owner.held(part, job=f'bp_{part}')
    owner.sweep(slow_pass_arrived=True)
    for part in ('go-donor', 'both'):
        owner.assert_kept(paths[part])
    for part in ('plain', 'older-worker'):
        owner.assert_erased(paths[part])
    owner.tombstone('joined')
    owner.sweep(slow_pass_arrived=True)
    for path in paths.values():
        owner.assert_erased(path)


def source_of_a_manual_merge_whose_words_were_dropped(owner):
    """A second phone deletes the source that a manual merge removed, and projection finds that tombstone first."""
    owner.known_to_batch()
    owner.conversation('joined', external_data={'merge_metadata': {'source_conversation_ids': ['gone', 'two']}})
    owner.conversation('gone')
    owner.python_upload('bp_one', ['gone'])
    path = owner.held('h', job='bp_one')
    source = owner.user.collection('conversations').document('gone')
    go_conversation_purge.delete_document(owner.client, source, owner.uid, 'gone', 'joined')
    with conversation_tombstones.defer_batch_purges(owner.uid):
        conversation_tombstones.record_deletion(owner.uid, 'gone')
    owner.transcribed('bp_one-0', **DROPPED)
    owner.complete('bp_one', ['gone'])
    owner.drain_purge()
    owner.sweep(slow_pass_arrived=True)
    owner.assert_kept(path)
    assert owner.kept_reason() == 'unknown', owner.kept_reason()


def joined_upload_that_lost_a_merged_part_first(owner):
    """An upload joined with others keeps its copy. The merge must outlive that reason once the rest is transcribed."""
    owner.conversation('donor', deleted=True, sync_merged_into='joined')
    owner.conversation('joined', sync_merged_from=['donor'])
    owner.conversation('other')
    owner.python_upload('bp_two', ['donor', 'other'], coalesce_group='g')
    path = owner.held('h', job='bp_two')
    owner.delete('donor')
    owner.complete('bp_two', ['other'])
    owner.sweep(slow_pass_arrived=True)
    owner.assert_kept(path)
    assert owner.kept_reason() == 'merged', owner.kept_reason()


def shared_upload_whose_deleted_part_lost_its_job(owner):
    """Another purge took the job, and with it the names. Nothing says that no living conversation needs the part."""
    owner.tombstone('gone')
    owner.conversation('live')
    for name, why in (('whole', None), ('lost', 'unknown')):
        owner.python_upload(f'bp_{name}', ['gone', 'live'])
        owner.transcribed(f'bp_{name}-1')
        owner.held(name, job=f'bp_{name}')
        if why:
            owner.client.collection(f'{NS}_jobs').document(f'bp_{name}-0').delete()
        held_copy_deletions.release_transcribed(
            owner.client,
            NS,
            owner.uid,
            owner.client.collection(f'{NS}_intakes').document(f'bp_{name}'),
            {f'bp_{name}-0'},
            {'gone'},
            fence=lambda _tx: None,
            in_transaction=lambda body: conversation_purge._in_transaction(owner.client, body),
        )
        assert owner.kept_reason(name) == why, (name, owner.kept_reason(name))
    assert owner.states() == ['batch_admitted', 'completed'], owner.states()


def transcribed_part_that_also_names_an_earlier_deletion(owner):
    """The date limit counts every deleted conversation of the part, not only the one deleted now."""
    owner.conversation('live')
    owner.known_to_batch()
    for name, days, why in (('long-ago', 40, 'before_cutoff'), ('just-now', 0, None)):
        owner.tombstone(name, deleted_at=purge_jobs._now() - timedelta(days=days))
        for whole in (False, True):
            hold, gone = f'{name}-{whole}', f'gone-{name}-{whole}'
            owner.conversation(gone)
            owner.python_upload(f'bp_{hold}', [gone] if whole else [gone, 'live'], projected=whole)
            for index in range(1 if whole else 2):
                owner.transcribed(f'bp_{hold}-{index}')
            owner.client.collection(f'{NS}_jobs').document(f'bp_{hold}-0').update({'conversation_ids': [gone, name]})
            path = owner.held(hold, job=f'bp_{hold}')
            owner.delete(gone)
            owner.sweep()
            assert owner.kept_reason(hold) == why, (hold, owner.kept_reason(hold))
            (owner.assert_kept if why else owner.assert_erased)(path)


def merged_and_deleted(owner, name):
    """``donor-…`` lives on inside a conversation that the person kept. ``gone-…`` is deleted later."""
    donor, gone = f'donor-{name}', f'gone-{name}'
    owner.conversation(donor, deleted=True, sync_merged_into=f'joined-{name}')
    owner.conversation(f'joined-{name}', sync_merged_from=[donor])
    owner.conversation(gone)
    return donor, gone


def hand_over(owner, hold_id, job, units, between=lambda: None):
    """The real recovery of one held copy. ``between`` runs after the admission and before the hold names the upload."""

    async def admit(_uid, _snapshot, _row):
        upload = owner.client.collection(f'{NS}_intakes').document(job).get()
        if not upload.exists:
            owner.python_upload(job, units)
        between()
        return HeldAdmission('already_admitted' if upload.exists else 'admitted', job)

    async def lane(*_args):
        return 'sync'

    async def paced(*_args):
        return True

    with ExitStack() as stack:
        stack.enter_context(patch.object(cap_hold_admission, 'admit_held', admit))
        stack.enter_context(patch.object(cap_hold_admission, 'enabled_for', lambda *_a, **_k: True))
        stack.enter_context(patch.object(cap_hold_recovery, '_selected_lane', lane))
        stack.enter_context(patch.object(cap_hold_recovery, '_new_dispatch_allowed', lambda *_a: True))
        stack.enter_context(patch.object(cap_hold_recovery, '_handoff_paced', paced))
        snapshot = owner.user.collection('stt_cap_holds').document(hold_id).get()
        assert asyncio.run(cap_hold_recovery.recover_selected(owner.uid, snapshot))
    row = snapshot.reference.get().to_dict() or {}
    assert (row['state'], row['batch_job_id']) == ('batch_admitted', job), row


def manual_merge(owner, conversation_id):
    """What a manual merge does with a row that was merged into its source: it purges it there and then."""
    conversation_tombstones.record_deletion(owner.uid, conversation_id)


class Crash(Exception):
    pass


def crash(*_args, **_kwargs):
    raise Crash()


def upload_purged_before_its_hold_names_it(owner):
    """The donor's purge can land before or after the hold names the upload. The copy stays in both orders."""
    for purge in (Owner.delete, manual_merge):
        for order in ('purge first', 'name first'):
            name = f'{purge.__name__}-{order[:5].strip()}'
            donor, gone = merged_and_deleted(owner, name)
            path = owner.held(name, state='held')
            erase = lambda: purge(owner, donor)  # noqa: B023,E731
            if order == 'purge first':
                hand_over(owner, name, f'bp_{name}', [donor, gone], erase)
            else:
                hand_over(owner, name, f'bp_{name}', [donor, gone])
                erase()
            upload = owner.client.collection(f'{NS}_intakes').document(f'bp_{name}').get().to_dict() or {}
            assert upload['segment_ids'] == [f'bp_{name}-1'], (name, upload['segment_ids'])
            owner.delete(gone)
            owner.sweep(slow_pass_arrived=True)
            owner.assert_kept(path)
            assert owner.kept_reason(name) == 'merged', (name, owner.kept_reason(name))


def upload_purged_before_its_hold_names_it_with_a_living_part(owner):
    """The person deletes one of the two parts that are left, and the other has its words already."""
    owner.conversation('live')
    for purge in (Owner.delete, manual_merge):
        name = purge.__name__
        donor, gone = merged_and_deleted(owner, name)
        path = owner.held(name, state='held')
        hand_over(owner, name, f'bp_{name}', [donor, gone, 'live'], lambda: purge(owner, donor))  # noqa: B023
        owner.transcribed(f'bp_{name}-2')
        owner.delete(gone)
        owner.sweep(slow_pass_arrived=True)
        owner.assert_kept(path)
        assert owner.kept_reason(name) == 'merged', (name, owner.kept_reason(name))


def recovery_that_dies_before_its_hold_names_the_upload(owner):
    """The purge has landed, and the worker dies. The next one finds the upload and names it."""
    for purge in (Owner.delete, manual_merge):
        name = purge.__name__
        donor, gone = merged_and_deleted(owner, name)
        path = owner.held(name, state='held')

        def purge_and_die():
            purge(owner, donor)  # noqa: B023
            raise Crash()

        try:
            hand_over(owner, name, f'bp_{name}', [donor, gone], purge_and_die)
        except Crash:
            pass
        assert owner.states().count('held') == 1, owner.states()
        owner.user.collection('stt_cap_holds').document(name).update({'next_attempt_at': 0})
        hand_over(owner, name, f'bp_{name}', [donor, gone])
        owner.delete(gone)
        owner.sweep(slow_pass_arrived=True)
        owner.assert_kept(path)
        assert owner.kept_reason(name) == 'merged', (name, owner.kept_reason(name))


def purge_that_dies_before_the_hold_names_the_upload(owner):
    """The purge dies right before or right after the upload loses the part. Its next run finishes."""
    trim, delete_job = conversation_purge._erase_intake_segments, inline_purge._delete_job

    def after(step):
        def run(*args, **kwargs):
            step(*args, **kwargs)
            raise Crash()

        return run

    for purge, module, step, dying in (
        (Owner.delete, conversation_purge, '_erase_intake_segments', crash),
        (Owner.delete, conversation_purge, '_erase_intake_segments', after(trim)),
        (manual_merge, inline_purge, '_delete_job', crash),
        (manual_merge, inline_purge, '_delete_job', after(delete_job)),
    ):
        name = f'{purge.__name__}-{"before" if dying is crash else "after"}'
        donor, gone = merged_and_deleted(owner, name)
        path = owner.held(name, state='held')

        def purge_until_it_dies():
            with patch.object(module, step, dying):  # noqa: B023
                try:
                    purge(owner, donor)  # noqa: B023
                except Crash:
                    return
            raise AssertionError('the purge did not die')

        hand_over(owner, name, f'bp_{name}', [donor, gone], purge_until_it_dies)
        purge(owner, donor)
        owner.delete(gone)
        owner.sweep(slow_pass_arrived=True)
        owner.assert_kept(path)


def upload_purged_before_its_hold_names_it_completes_later(owner):
    """The other part gets its words, so the slow rotation finds a finished upload and an unmarked hold."""
    for purge in (Owner.delete, manual_merge):
        name = purge.__name__
        donor, other = merged_and_deleted(owner, name)
        path = owner.held(name, state='held')
        hand_over(owner, name, f'bp_{name}', [donor, other], lambda: purge(owner, donor))  # noqa: B023
        owner.complete(f'bp_{name}', [other])
        for _ in range(2):
            owner.sweep(slow_pass_arrived=True)
        owner.assert_kept(path)


def upload_that_owes_nothing_purged_before_its_hold_names_it(owner):
    """Control: both parts belong to deleted conversations, so the copy goes with the second."""
    for purge in (Owner.delete, manual_merge):
        name = purge.__name__
        first, second = f'first-{name}', f'second-{name}'
        owner.conversation(first)
        owner.conversation(second)
        path = owner.held(name, state='held')
        hand_over(owner, name, f'bp_{name}', [first, second], lambda: purge(owner, first))  # noqa: B023
        owner.delete(second)
        owner.sweep(slow_pass_arrived=True)
        owner.assert_erased(path)


def slow_pass_with_an_old_row(owner):
    """The rotation reads fifty rows and then works through them. A purge can mark one of them in between."""
    owner.conversation('live')
    for purge in (Owner.delete, manual_merge):
        for moment in ('before', 'after'):
            name = f'{purge.__name__}-{moment}'
            donor, gone = merged_and_deleted(owner, name)
            owner.python_upload(f'bp_{name}', [gone, donor, 'live'])
            owner.transcribed(f'bp_{name}-2')
            path = owner.held(name, job=f'bp_{name}')
            owner.delete(gone)
            row = owner.user.collection('stt_cap_holds').document(name).get()
            assert row.to_dict()['held_copy_kept'] == 'shared', row.to_dict()
            if moment == 'before':
                purge(owner, donor)
                asyncio.run(cap_hold_recovery.finish_handoff(owner.uid, row))
            else:
                read = held_copy_deletions._read

                def purged_meanwhile(tx, client, namespace, intake):
                    if tx is None:  # The rotation asks outside a transaction.
                        purge(owner, donor)  # noqa: B023
                        intake = {'segment_ids': [f'bp_{name}-2']}  # noqa: B023
                    return read(tx, client, namespace, intake)  # noqa: B023

                with patch.object(held_copy_deletions, '_read', purged_meanwhile):
                    asyncio.run(cap_hold_recovery.finish_handoff(owner.uid, row))
            owner.assert_kept(path)
            assert owner.kept_reason(name) == 'merged', (name, owner.kept_reason(name))


def purge_between_the_two_reads_of_a_finished_upload(owner):
    """Projection dropped the donor's words and finished the upload. The purge lands while the rotation looks at it."""
    owner.known_to_batch()
    dropped_words_owed = cap_hold_recovery._dropped_words_owed
    for shared in (False, True):
        for moment in ('before', 'after'):
            name = f'{shared}-{moment}'
            donor, other = merged_and_deleted(owner, name)
            units = [donor, other] if shared else [donor]
            owner.python_upload(f'bp_{name}', units, projected=True)
            owner.transcribed(f'bp_{name}-0', **DROPPED)
            if shared:
                owner.transcribed(f'bp_{name}-1', conversation_id=other)
            path = owner.held(name, job=f'bp_{name}')

            def purged_meanwhile(uid, job):
                if moment == 'before':  # noqa: B023
                    owner.delete(donor)  # noqa: B023
                owed = dropped_words_owed(uid, job)
                if moment == 'after':  # noqa: B023
                    owner.delete(donor)  # noqa: B023
                return owed

            with patch.object(cap_hold_recovery, '_dropped_words_owed', purged_meanwhile):
                owner.sweep(slow_pass_arrived=True)
            owner.assert_kept(path)
            assert owner.kept_reason(name) == 'merged', (name, owner.kept_reason(name))


def part_whose_result_names_a_living_conversation(owner):
    """Only the result says where the words of this part belong. They could not be read, so the copy is needed."""
    owner.known_to_batch()
    owner.conversation('gone')
    owner.conversation('live')
    owner.python_upload('bp_one', ['gone'])
    owner.transcribed('bp_one-0')
    result = {'result': {'outcome': 'no_recoverable_speech'}}
    owner.client.collection(f'{NS}_results').document('bp_one-0').update(result)
    path = owner.held('h', job='bp_one')
    owner.delete('gone')
    owner.sweep(slow_pass_arrived=True)
    owner.assert_kept(path)
    assert owner.kept_reason() == 'shared', owner.kept_reason()


def purge_that_lost_its_authority(owner):
    """A purge stalls until its gate expires, and a legal hold is placed. Its late commit must change nothing."""
    owner.conversation('live')
    waiting_holds = held_copy_deletions._waiting
    for units in (['gone'], ['gone', 'live']):
        name = f'bp_{len(units)}'
        gone = f'gone-{name}'
        owner.conversation(gone)
        owner.python_upload(name, [gone, *units[1:]])
        if len(units) > 1:
            owner.transcribed(f'{name}-1')
        owner.held(name, job=name)
        upload = owner.client.collection(f'{NS}_intakes').document(name)
        hold = owner.user.collection('stt_cap_holds').document(name)
        before = upload.get().to_dict(), hold.get().to_dict()

        def stalled(client, uid, intake_id):
            expire_erase_gate(owner)
            legal_holds.place_legal_hold(owner.uid, issuer=ISSUER, active=True)
            return waiting_holds(client, uid, intake_id)

        with patch.object(held_copy_deletions, '_waiting', stalled):
            try:
                owner.delete(gone)
            except AssertionError as error:
                assert 'still owes work' in str(error), error
            else:
                raise AssertionError('the purge went on without its authority')
        assert (upload.get().to_dict(), hold.get().to_dict()) == before, name
        legal_holds.place_legal_hold(owner.uid, issuer=ISSUER, active=False)
        owner.drain_purge()
        assert (hold.get().to_dict() or {})['state'] == 'completed', name


def merged_part_of_an_upload_that_completes_later(owner):
    """The rest of the upload gets its words. The usage is due, and the copy still owes the merged part its words."""
    owner.conversation('donor', deleted=True, sync_merged_into='joined')
    owner.conversation('joined', sync_merged_from=['donor'])
    owner.conversation('other')
    owner.python_upload('bp_two', ['donor', 'other'])
    path = owner.held('h', job='bp_two')
    owner.delete('donor')
    owner.complete('bp_two', ['other'])
    for _ in range(2):
        owner.sweep(slow_pass_arrived=True)
    owner.assert_kept(path)
    assert owner.kept_reason() == 'merged' and not owner.reserved(), owner.kept_reason()


def transcribed_upload_with_an_unrelated_merge(owner):
    """The merged part has its words, so it does not hold the copy when the person deletes the other one."""
    owner.conversation('donor', deleted=True, sync_merged_into='joined')
    owner.conversation('joined', sync_merged_from=['donor'])
    owner.conversation('gone')
    owner.python_upload('bp_two', ['donor', 'gone'], projected=True)
    owner.known_to_batch()
    for part in ('bp_two-0', 'bp_two-1'):
        owner.transcribed(part)
    path = owner.held('h', job='bp_two')
    owner.delete('donor')
    owner.delete('gone')
    owner.sweep(slow_pass_arrived=True)
    owner.assert_erased(path)


def shared_upload_whose_other_part_was_merged(owner):
    owner.conversation('gone')
    owner.conversation('joined')
    owner.tombstone('source', merged_into='joined')
    owner.python_upload('bp_two', ['gone', 'source'], conversation_id='gone')
    path = owner.held('h', job='bp_two')
    owner.delete('gone')
    owner.sweep(slow_pass_arrived=True)
    owner.assert_kept(path)
    assert owner.kept_reason() == 'merged', owner.kept_reason()


def upload_purged_together_with_a_merged_conversation(owner):
    """One purge takes several conversations. A merged one says nothing about the uploads of the others."""
    owner.conversation('joined')
    owner.tombstone('gone')
    owner.tombstone('source', merged_into='joined')
    owner.python_upload('bp_one', ['gone'])
    path = owner.held('h', job='bp_one')
    held_copy_deletions.owe(owner.client, owner.uid)
    held_copy_deletions.erase_intake(
        owner.client,
        NS,
        owner.uid,
        owner.client.collection(f'{NS}_intakes').document('bp_one'),
        {'gone', 'source'},
        fence=lambda _tx: None,
        in_transaction=lambda body: conversation_purge._in_transaction(owner.client, body),
    )
    owner.sweep()
    owner.assert_erased(path)


def older_worker():
    """A purge by a server from before this change: it trims the part, or erases the upload, and says nothing."""
    stack = ExitStack()
    stack.enter_context(patch.object(held_copy_deletions, 'owe', lambda *_a: False))
    stack.enter_context(patch.object(held_copy_deletions, 'owns_copies', lambda *_a: False))
    return stack


def upload_fields(owner, job):
    return owner.client.collection(f'{NS}_intakes').document(job).get().to_dict() or {}


def part_trimmed_by_an_older_worker(owner):
    """The upload forgot the merged part, but the binding of every other part still names it."""
    for purge in (Owner.delete, manual_merge):
        for rest in ('deleted', 'transcribed', 'transcribed-later'):
            name = f'{purge.__name__}-{rest}'
            donor, gone = merged_and_deleted(owner, name)
            owner.conversation('live')
            owner.python_upload(f'bp_{name}', [donor, gone] if rest == 'deleted' else [donor, gone, 'live'])
            path = owner.held(name, job=f'bp_{name}')
            if rest == 'transcribed':
                owner.transcribed(f'bp_{name}-2')
            if rest == 'transcribed-later':
                owner.delete(gone)
                assert owner.kept_reason(name) == 'shared', owner.kept_reason(name)
            with older_worker():
                purge(owner, donor)
            upload = upload_fields(owner, f'bp_{name}')
            assert f'bp_{name}-0' not in upload['segment_ids'], upload
            if rest == 'transcribed-later':
                owner.transcribed(f'bp_{name}-2')
            else:
                assert 'held_copy_kept' not in upload, upload
                owner.delete(gone)
            for _ in range(2):
                owner.later()
                owner.sweep(slow_pass_arrived=True)
            owner.assert_kept(path)
            why = 'shared' if rest == 'transcribed-later' else 'unknown'
            assert owner.kept_reason(name) == why, (name, owner.kept_reason(name))


def part_trimmed_by_an_older_worker_before_the_date(owner):
    """The date counts only the conversations that the upload still names, so it does not save this copy."""
    donor, gone = merged_and_deleted(owner, 'x')
    owner.python_upload('bp_h', [donor, gone])
    path = owner.held('h', job='bp_h')
    with older_worker():
        owner.delete(donor, deleted_at=long_ago())
    owner.delete(gone)
    with patch.dict(os.environ, {HELD_COPIES_SINCE: 'all'}):
        owner.sweep(slow_pass_arrived=True)
    owner.assert_kept(path)
    assert owner.kept_reason() == 'unknown', owner.kept_reason()


def upload_whose_jobs_do_not_name_its_parts(owner):
    """Without a usable binding nothing says that the upload has not lost a part."""
    owner.conversation('live')
    bindings = {'none': None, 'empty': {}, 'no-parts': {'segment_ids': []}, 'text': {'segment_ids': 'bp'}}
    bindings['other-upload'] = {'segment_ids': ['bp_other-0']}
    for kind, binding in bindings.items():
        for units in (1, 2):
            name = f'{kind}-{units}'
            owner.conversation(f'gone-{name}')
            owner.python_upload(f'bp_{name}', [f'gone-{name}', 'live'][:units])
            owner.transcribed(f'bp_{name}-1')
            # One bad binding is enough, also when the job of the other part has a good one.
            owner.client.collection(f'{NS}_jobs').document(f'bp_{name}-0').update({'projection_binding': binding})
            path = owner.held(name, job=f'bp_{name}')
            owner.delete(f'gone-{name}')
            owner.sweep(slow_pass_arrived=True)
            owner.assert_kept(path)
            assert owner.kept_reason(name) == 'unknown', (name, owner.kept_reason(name))


def upload_whose_other_part_lost_its_job(owner):
    """The whole record goes, and one of its parts has no job. Nothing says whose words that part owes."""
    owner.conversation('gone')
    owner.conversation('live')
    owner.python_upload('bp_two', ['gone', 'live'], conversation_id='gone')
    owner.client.collection(f'{NS}_jobs').document('bp_two-1').delete()
    path = owner.held('h', job='bp_two')
    owner.delete('gone')
    owner.sweep(slow_pass_arrived=True)
    owner.assert_kept(path)
    assert owner.kept_reason() == 'shared', owner.kept_reason()


def finished_upload_with_speech_it_could_not_read(owner):
    """The upload is complete, but recognition found speech without words in the part that was merged."""
    owner.conversation('gone')
    owner.conversation('joined')
    owner.tombstone('source', merged_into='joined')
    ledger = owner.user.collection('sync_content_ledger')
    for name, unread, why in (('read', 0, None), ('unread', 1, 'merged')):
        owner.conversation(f'gone-{name}')
        units = [f'gone-{name}', 'source']
        owner.python_upload(f'bp_{name}', units, projected=True, conversation_id=f'gone-{name}')
        ledger.document(f'bp_{name}-content').update({'result.no_recoverable_speech_segments': unread})
        path = owner.held(name, job=f'bp_{name}')
        owner.delete(f'gone-{name}')
        owner.sweep(slow_pass_arrived=True)
        assert owner.kept_reason(name) == why, (name, owner.kept_reason(name))
        (owner.assert_kept if why else owner.assert_erased)(path)


def hold_that_moved_on_before_its_release(owner):
    """The rotation decides on the row that it read. By then the hold can wait on another upload, or be retained."""
    owner.conversation('live')
    moves = {'job': {'batch_job_id': 'bp_new'}, 'state': {'state': 'retained'}, 'on-purpose': {'retain_audio': True}}
    for name, moved in moves.items():
        owner.conversation(f'gone-{name}')
        owner.python_upload(f'bp_{name}', [f'gone-{name}', 'live'])
        path = owner.held(name, job=f'bp_{name}')
        owner.delete(f'gone-{name}')
        owner.transcribed(f'bp_{name}-1')
        row = owner.user.collection('stt_cap_holds').document(name).get()
        assert row.to_dict()['held_copy_kept'] == 'shared', row.to_dict()
        row.reference.update(moved)
        asyncio.run(cap_hold_recovery.finish_handoff(owner.uid, row))
        owner.assert_kept(path)
        after = row.reference.get().to_dict()
        assert after == {**row.to_dict(), **moved}, after


def owner_without_held_audio(owner):
    """The purge asks once whether the person has any copy, not once per upload."""
    owner.conversation('gone')
    owner.conversation('live')
    for index in range(3):
        owner.python_upload(f'bp_{index}', ['gone', 'live'] if index else ['gone'])
    asked = []
    waiting_holds = held_copy_deletions._waiting
    with patch.object(held_copy_deletions, '_waiting', lambda *a: asked.append(a[-1]) or waiting_holds(*a)):
        owner.delete('gone')
    assert not asked and not owner.owed(), asked
    assert [upload_fields(owner, f'bp_{index}').get('segment_ids') for index in range(3)] == [
        None,
        ['bp_1-1'],
        ['bp_2-1'],
    ]


def purge_reads_each_part_once(owner):
    owner.conversation('gone')
    owner.conversation('live')
    owner.python_upload('bp_two', ['gone', 'live'])
    path = owner.held('h', job='bp_two')
    reads = []
    rows = held_copy_deletions._rows

    def counted(tx, client, namespace, table, parts):
        parts = list(parts)
        reads.extend((table, part) for part in parts)
        return rows(tx, client, namespace, table, parts)

    with patch.object(held_copy_deletions, '_rows', counted):
        owner.delete('gone')
    assert sorted(reads) == [(table, f'bp_two-{part}') for table in ('jobs', 'results') for part in (0, 1)], reads
    owner.assert_kept(path)


def shared_upload_joined_with_others(owner):
    owner.conversation('gone')
    owner.assert_kept(shared_upload(owner, coalesce_group='group'))
    assert owner.kept_reason() == 'coalesced', owner.kept_reason()


def shared_upload_whose_live_part_has_no_words(owner):
    """The live part holds speech that recognition could not read. Only the copy can still give its words."""
    owner.conversation('gone')
    owner.assert_kept(shared_upload(owner, speech=False))
    assert owner.kept_reason() == 'shared', owner.kept_reason()


def shared_upload_whose_live_part_is_recovered(owner):
    owner.conversation('gone')
    path = shared_upload(owner, recovery='held')
    owner.assert_kept(path)
    assert owner.kept_reason() == 'shared', owner.kept_reason()
    # A finished recovery leaves its mark on the job for good.
    owner.client.collection(f'{NS}_jobs').document('bp_two-1').update({'recovery_state': 'recovered'})
    owner.sweep(slow_pass_arrived=True)
    owner.assert_erased(path)


def shared_upload_whose_live_part_waits(owner, **tombstone):
    owner.conversation('gone')
    owner.conversation('live')
    owner.python_upload('bp_two', ['gone', 'live'])
    path = owner.held('h', job='bp_two')
    owner.delete('gone', **tombstone)
    for _ in range(2):
        owner.later()
        owner.sweep(slow_pass_arrived=True)
    owner.assert_kept(path)
    return path


def shared_upload_whose_live_part_gets_its_words_later(owner):
    """The upload lost a part without a result, so it never completes. The words of the other part free the copy."""
    before = waiting('shared')
    path = shared_upload_whose_live_part_waits(owner)
    assert (owner.kept_reason(), waiting('shared') - before) == ('shared', 1), owner.kept_reason()
    owner.transcribed('bp_two-1')
    owner.sweep(slow_pass_arrived=True)
    owner.assert_erased(path)
    assert waiting('shared') == before and not owner.reserved()


def shared_upload_whose_live_part_gets_its_words_after_an_earlier_deletion(owner):
    before = waiting('shared_before_cutoff')
    path = shared_upload_whose_live_part_waits(owner, deleted_at=long_ago())
    with patch.dict(os.environ, {HELD_COPIES_SINCE: 'all'}):
        owner.sweep(slow_pass_arrived=True)
    owner.assert_kept(path)
    owner.transcribed('bp_two-1')
    assert_waits_for_the_limit(owner, path, 'shared_before_cutoff', before)


def shared_upload_whose_live_part_is_deleted_too(owner):
    path = shared_upload_whose_live_part_waits(owner)
    owner.delete('live')
    owner.sweep()
    owner.assert_erased(path)


def shared_upload_whose_record_expires(owner):
    """Without the record nothing says that the live part has its words."""
    path = shared_upload_whose_live_part_waits(owner)
    owner.transcribed('bp_two-1')
    owner.client.collection(f'{NS}_intakes').document('bp_two').delete()
    with patch.dict(os.environ, {HELD_COPIES_SINCE: 'all'}):
        owner.sweep(slow_pass_arrived=True)
    owner.assert_kept(path)


def unit_that_can_hold_another_recording(owner):
    """A unit from the capture clock can hold the speech of two recordings, and names only the first one.

    Until its words are sorted nothing says that the deletion took all of its speech, so the copy stays.
    """
    owner.known_to_batch()
    owner.conversation('live')
    for words in (False, True):
        for shared in (False, True):
            job = f'bp_{words}_{shared}'
            owner.conversation('gone')
            owner.python_upload(job, ['gone', 'live'] if shared else ['gone'], placed=False)
            path = owner.held(f'h-{job}', job=job)
            if words:
                owner.transcribed(f'{job}-0', conversation_id='gone')
                owner.client.collection(f'{NS}_jobs').document(f'{job}-0').update({'conversation_ids': ['gone']})
            owner.delete('gone')
            if shared:
                owner.transcribed(f'{job}-1')
            owner.sweep(slow_pass_arrived=True)
            if words:
                owner.assert_erased(path)
            else:
                owner.assert_kept(path)
                assert owner.kept_reason(f'h-{job}') == 'unknown', owner.kept_reason(f'h-{job}')
                with patch.dict(os.environ, {HELD_COPIES_SINCE: 'all'}):
                    owner.sweep(slow_pass_arrived=True)
                owner.assert_kept(path)
            owner.user.collection('deleted_conversations').document('gone').delete()


def unit_that_is_only_partly_sorted(owner):
    """Projection names each recording as it writes it. A unit that stopped halfway, or dropped the rest after the
    deletion, names only the deleted one."""
    owner.known_to_batch()
    for name, state, recovery, dropped, stays in (
        ('open', None, None, None, True),
        ('held', 'quarantined', None, None, True),
        ('again', 'ready', 'running', None, True),
        ('rest', 'ready', None, 'conversation_deleted', True),
        ('whole', 'ready', None, None, False),
    ):
        job = f'bp_{name}'
        owner.conversation('gone')
        owner.python_upload(job, ['gone'], placed=False)
        path = owner.held(f'h-{name}', job=job)
        owner.transcribed(f'{job}-0', conversation_id='gone', state=state, privacy_reason=dropped)
        row = {'conversation_ids': ['gone'], 'recovery_state': recovery}
        owner.client.collection(f'{NS}_jobs').document(f'{job}-0').update(row)
        owner.delete('gone')
        owner.sweep(slow_pass_arrived=True)
        (owner.assert_kept if stays else owner.assert_erased)(path)
        assert owner.kept_reason(f'h-{name}') == ('unknown' if stays else None), owner.kept_reason(f'h-{name}')
        owner.user.collection('deleted_conversations').document('gone').delete()


def unit_dropped_before_the_purge(owner):
    """Projection meets the tombstone first, drops the whole unit and finishes the upload. Its words were not sorted."""
    owner.known_to_batch()
    for placed in (False, True):
        job = f'bp_{placed}'
        owner.conversation('gone')
        owner.python_upload(job, ['gone'], placed=placed, projected=True)
        path = owner.held(f'h-{placed}', job=job)
        owner.transcribed(f'{job}-0', conversation_id='gone', state=None, privacy_reason='conversation_deleted')
        owner.delete('gone')
        owner.sweep(slow_pass_arrived=True)
        (owner.assert_erased if placed else owner.assert_kept)(path)
        assert owner.kept_reason(f'h-{placed}') == (None if placed else 'unknown'), owner.kept_reason(f'h-{placed}')
        owner.user.collection('deleted_conversations').document('gone').delete()


def merge_source_that_can_hold_another_recording(owner):
    """The same for a part that a manual merge erases there and then."""
    owner.known_to_batch()
    owner.conversation('older')
    owner.tombstone('older')
    owner.python_upload('bp_one', ['older', 'live'], placed=False)
    path = owner.held('h', job='bp_one')
    inline_purge.purge_batch_owner(owner.uid, firestore_client=owner.client, conversation_id='older')
    owner.assert_kept(path)
    assert owner.kept_reason() == 'unknown', owner.kept_reason()


def stop_keeps_a_shared_copy(owner):
    """``off`` also stops the release of a copy that a deletion before it had marked."""
    path = shared_upload_whose_live_part_waits(owner)
    owner.transcribed('bp_two-1')
    with patch.dict(os.environ, {HELD_COPIES_SINCE: 'off'}):
        owner.sweep(slow_pass_arrived=True)
        owner.assert_kept(path)
    owner.sweep(slow_pass_arrived=True)
    owner.assert_erased(path)


def stopped():
    return patch.dict(os.environ, {HELD_COPIES_SINCE: 'off'})


def upload_that_finishes_during_a_stop(owner):
    """The words are there, so the slow rotation erases the copy. A deletion before it ties the copy to the limit."""
    owner.conversation('kept')
    owner.conversation('gone')
    with stopped():
        paths = {}
        for name in ('kept', 'gone'):
            owner.python_upload(f'bp_{name}', [name], projected=True)
            paths[name] = owner.held(name, job=f'bp_{name}')
        owner.delete('gone')
        owner.sweep(slow_pass_arrived=True)
        owner.assert_erased(paths['kept'])
        owner.assert_kept(paths['gone'])
        assert owner.kept_reason('gone') == 'before_cutoff', owner.kept_reason('gone')
    owner.later()
    owner.sweep(slow_pass_arrived=True)
    owner.assert_kept(paths['gone'])
    with patch.dict(os.environ, {HELD_COPIES_SINCE: 'all'}):
        owner.later()
        owner.sweep(slow_pass_arrived=True)
    owner.assert_erased(paths['gone'])


def copy_released_before_a_stop(owner):
    """A stop holds back releases. It does not take back one that is already written."""
    owner.conversation('gone')
    owner.python_upload('bp_one', ['gone'])
    path = owner.held('h', job='bp_one')
    owner.delete('gone')
    owner.assert_kept(path)
    with stopped():
        owner.sweep()
    owner.assert_erased(path)


def go_copy_with_all_words_during_a_stop(owner):
    """Every part has its words, so nobody needs the audio. The deletion erases it at once, without a date."""
    with stopped():
        path = projected_copy_of_a_deleted_conversation(owner)
        owner.sweep()
    owner.assert_erased(path)


def go_copy_deleted_during_a_stop(owner):
    """It waits, and goes by the date that is set later, if the deletion is not older."""
    with stopped():
        path = go_copy_without_words(owner, released=True)
        owner.delete('gone')
        owner.sweep(slow_pass_arrived=True)
        owner.assert_kept(path)
        assert owner.kept_reason() == 'before_cutoff', owner.kept_reason()
    owner.later()
    owner.sweep(slow_pass_arrived=True)
    owner.assert_erased(path)


def visit(owner, *, limit=None):
    """The hurried pass and the slow rotation, twice each."""
    with patch.dict(os.environ, {HELD_COPIES_SINCE: limit or os.environ[HELD_COPIES_SINCE]}):
        for _ in range(2):
            owner.later()
            owner.sweep(slow_pass_arrived=True)


def copy_that_was_not_handed_over(owner):
    """The hold still waits for its turn, so no upload and no purge knows it. The copy stays, without a reason."""
    owner.conversation('gone')
    path = owner.held('h', state='held', target_conversation_id='gone')
    owner.delete('gone')
    visit(owner, limit='all')
    owner.assert_kept(path)
    assert owner.kept_reason() is None, owner.kept_reason()


def whole_upload_purged_before_its_hold_names_it(owner):
    """The only link between the two is gone before it is written. The copy stays, without a reason."""
    owner.conversation('gone')
    path = owner.held('h', state='held')
    hand_over(owner, 'h', 'bp_one', ['gone'], lambda: owner.delete('gone'))
    assert not upload_fields(owner, 'bp_one')
    visit(owner, limit='all')
    owner.assert_kept(path)
    assert owner.kept_reason() is None, owner.kept_reason()


def copy_that_arrives_during_a_purge(owner):
    """The purge asked once whether the person has a copy, and the first one came after that. The copy stays."""
    owner.conversation('gone')
    owner.python_upload('bp_one', ['gone'])
    owe, paths = held_copy_deletions.owe, []

    def owe_before_the_copy(client, uid):
        owns = owe(client, uid)
        paths.append(owner.held('h', job='bp_one'))
        return owns

    with patch.object(held_copy_deletions, 'owe', owe_before_the_copy):
        owner.delete('gone')
    assert len(paths) == 1 and not upload_fields(owner, 'bp_one')
    visit(owner, limit='all')
    owner.assert_kept(paths[0])
    assert owner.kept_reason() is None, owner.kept_reason()


def shared_upload_whose_recovery_was_cancelled(owner):
    """A cancelled recovery gave the living part no words."""
    owner.conversation('gone')
    owner.assert_kept(shared_upload(owner, recovery='cancelled'))
    assert owner.kept_reason() == 'shared', owner.kept_reason()


def shared_upload_whose_last_words_are_dropped(owner):
    """The other part is deleted too, and projection drops its words. The copy stays until the purge of that part."""
    owner.known_to_batch()
    path = shared_upload_whose_live_part_waits(owner)
    owner.tombstone('live')
    owner.transcribed('bp_two-1', **DROPPED)
    visit(owner, limit='all')
    owner.assert_kept(path)
    assert owner.kept_reason() == 'shared', owner.kept_reason()
    owner.delete('live')
    visit(owner, limit='all')
    owner.assert_erased(path)


def part_that_names_an_unknown_conversation(owner):
    """Nothing says that the second name was ever a conversation, or that its owner deleted it."""
    owner.conversation('gone')
    owner.python_upload('bp_one', ['gone'])
    owner.client.collection(f'{NS}_jobs').document('bp_one-0').update({'conversation_ids': ['gone', 'never']})
    path = owner.held('h', job='bp_one')
    owner.delete('gone')
    visit(owner, limit='all')
    owner.assert_kept(path)
    assert owner.kept_reason() == 'shared', owner.kept_reason()


def merge_target_that_is_deleted_later(owner):
    """The mark of a merge is not taken back when the living conversation goes as well."""
    donor, gone = merged_and_deleted(owner, 'x')
    owner.python_upload('bp_h', [donor, gone])
    path = owner.held('h', job='bp_h')
    owner.delete(donor)
    owner.delete(gone)
    owner.delete('joined-x')
    visit(owner, limit='all')
    owner.assert_kept(path)
    assert owner.kept_reason() == 'merged', owner.kept_reason()


def finished_upload_trimmed_by_an_older_worker(owner):
    """An older worker leaves no mark on a finished upload, so the slow rotation takes the copy, as it did before."""
    donor, _ = merged_and_deleted(owner, 'x')
    owner.known_to_batch()
    owner.conversation('live')
    owner.python_upload('bp_h', [donor, 'live'], projected=True)
    owner.transcribed('bp_h-0', **DROPPED)
    owner.transcribed('bp_h-1')
    path = owner.held('h', job='bp_h')
    with older_worker():
        owner.delete(donor)
    assert upload_fields(owner, 'bp_h')['segment_ids'] == ['bp_h-1']
    owner.sweep(slow_pass_arrived=True)
    owner.assert_erased(path)


def mark_that_only_the_hold_has(owner):
    """The hold says that a living conversation needs the copy. An upload without that mark does not overrule it."""
    owner.conversation('gone')
    owner.assert_kept_for('merged', hold={'held_copy_kept': 'merged'})
    visit(owner, limit='all')
    assert owner.states() == ['batch_admitted'], owner.states()


def deleted_part_with_words_but_no_job(owner):
    """Two parts are deleted. One waits for its words, and nothing names the conversations of the other."""
    owner.known_to_batch()
    owner.conversation('gone')
    owner.conversation('live')
    owner.python_upload('bp_h', ['gone', 'gone', 'live'])
    owner.transcribed('bp_h-1', conversation_id='gone')
    owner.transcribed('bp_h-2')
    owner.client.collection(f'{NS}_jobs').document('bp_h-1').delete()
    path = owner.held('h', job='bp_h')
    owner.delete('gone')
    assert upload_fields(owner, 'bp_h')['segment_ids'] == ['bp_h-2']
    visit(owner, limit='all')
    owner.assert_kept(path)
    assert owner.kept_reason() == 'unknown', owner.kept_reason()


def last_card_of_a_recording(owner):
    """The person deletes the only card of a recording whose upload still waits for its words.

    The recording's own purge owes the batch rows only when the recording has an original on the phone, as before.
    """
    end = purge_jobs._now()
    span = {'started_at': end - timedelta(minutes=1), 'finished_at': end}
    claims = [{'conversation_id': 'card', 'start': span['started_at'], 'end': end}]
    owner.known_to_batch()
    owner.conversation('live', recording=True, status='completed')
    for original in (True, False):
        name, job = f'recording-{original}', f'bp_{original}'
        phone = {DEVICE_ORIGINAL_FIELD: True} if original else {}
        owner.conversation(name, recording=True, status='completed', claims=claims, **phone)
        owner.conversation('card', v3_derived=True, status='completed', v3_recording_ids=[name], **span)
        owner.python_upload(job, [name] if original else [name, 'live'])
        path = owner.held(f'h-{original}', job=job)
        owner.delete('card')
        assert owner.purge_recording(name) == (('pending', 'done') if original else ('none', 'none')), original
        owner.sweep(slow_pass_arrived=True)
        if not original:
            owner.assert_kept(path)
            for part in (f'{job}-0', f'{job}-1'):
                assert owner.client.collection(f'{NS}_jobs').document(part).get().exists, part
            assert owner.client.collection(f'{NS}_intakes').document(job).get().exists
            owner.transcribed(f'{job}-0', **DROPPED)
            owner.transcribed(f'{job}-1')
            owner.complete(job, [name, 'live'])
            owner.sweep(slow_pass_arrived=True)
        owner.assert_erased(path)
        assert not owner.reserved()
        for row in owner.user.collection('deleted_conversations').stream():
            row.reference.delete()


def go_copy_whose_live_part_has_no_words(owner):
    """Go counts such a part as published. The copy stays, but the usage is settled as for any finished upload."""
    owner.conversation('gone', sync_batch_session_id='session')
    receipt = {**DELETED_AFTER_WORDS, 'released': False, 'seconds': 600, 'period': '2026-12'}
    path = owner.held('h', job=owner.go_upload('h', **receipt))
    owner.delete('gone')
    for _ in range(3):
        owner.later()
        owner.sweep(slow_pass_arrived=True)
    owner.assert_kept(path)
    assert owner.states() == ['retained'] and owner.kept_reason() == 'shared', owner.kept_reason()
    assert not owner.reserved(), 'the reservation is still open'
    hours = [row.to_dict() or {} for row in owner.user.collection('hourly_usage').stream()]
    assert len(hours) == 1, hours


def go_copies_that_no_delete_touched(owner):
    """A delete must not hurry the copies of the owner's other conversations. The slow pass takes them."""
    owner.conversation('gone', sync_batch_session_id='session')
    path = owner.held('h', job=owner.go_upload('h', projected=True, failed=False))
    owner.delete('gone')
    owner.sweep()
    owner.assert_kept(path)
    owner.sweep(slow_pass_arrived=True)
    owner.assert_erased(path)


def source_that_a_merge_removed(owner):
    """The person joined two conversations. The rows of both are gone, and the words belong to the joined one."""
    owner.conversation('gone', deleted=True, sync_merged_into='older')
    owner.conversation('older', sync_merged_from=['gone'])
    owner.conversation('joined')
    owner.python_upload('bp_one', ['gone'])
    path = owner.held('h', job='bp_one')
    owner.user.collection('conversations').document('older').delete()
    owner.delete('gone')
    owner.sweep(slow_pass_arrived=True)
    owner.assert_kept(path)
    assert owner.kept_reason() == 'merged', owner.kept_reason()


def source_of_a_manual_merge_deleted_on_a_second_phone(owner):
    """The merge removes the source with no tombstone. A phone that still shows it then deletes an empty row."""
    owner.conversation('joined', external_data={'merge_metadata': {'source_conversation_ids': ['gone', 'two']}})
    owner.conversation('gone')
    owner.python_upload('bp_one', ['gone'])
    path = owner.held('h', job='bp_one')
    source = owner.user.collection('conversations').document('gone')
    go_conversation_purge.delete_document(owner.client, source, owner.uid, 'gone', 'joined')
    assert not source.get().exists and not conversation_tombstones.is_deleted(owner.uid, 'gone')
    owner.delete('gone')
    owner.sweep(slow_pass_arrived=True)
    owner.assert_kept(path)
    assert owner.kept_reason() == 'unknown', owner.kept_reason()


def card_deleted_while_a_manual_merge_takes_its_recording(owner):
    """The merged card holds the interval now, so the copy waits until nothing claims the recording."""
    start = purge_jobs._now()
    spans = {name: {'started_at': start, 'finished_at': start + timedelta(minutes=1)} for name in ('source', 'kept')}
    for order in ('delete first', 'merge first'):
        job = f'bp_{order[:5]}'
        claims = [
            {'conversation_id': card, 'start': span['started_at'], 'end': span['finished_at']}
            for card, span in spans.items()
        ]
        owner.conversation('recording', recording=True, status='completed', claims=claims)
        for card in (*spans, 'merged'):
            span = spans.get(card, spans['source'])
            owner.conversation(card, v3_derived=True, status='completed', v3_recording_ids=['recording'], **span)
        owner.python_upload(job, ['recording'])
        path = owner.held('h', job=job)
        source = owner.user.collection('conversations').document('source')
        steps = [
            lambda: conversation_tombstones.accept_deletion(owner.uid, 'source', firestore_client=owner.client),
            lambda: conversations_v3.transfer_claims(
                owner.uid,
                [{'id': 'source', **(source.get().to_dict() or {})}],
                {'id': 'merged'},
                firestore_client=owner.client,
            ),
        ]
        for step in steps if order == 'delete first' else reversed(steps):
            step()
        go_conversation_purge.delete_document(owner.client, source, owner.uid, 'source', 'merged')
        owner.delete('source')
        owner.sweep(slow_pass_arrived=True)
        owner.assert_kept(path)
        recording = owner.user.collection('conversations').document('recording')
        holders = {claim['conversation_id'] for claim in (recording.get().to_dict() or {})['claims']}
        assert holders == {'merged', 'kept'}, (order, holders)
        for card in ('merged', 'kept'):
            owner.delete(card)
            owner.sweep(slow_pass_arrived=True)
            owner.assert_kept(path)
        assert not (recording.get().to_dict() or {})['claims'], order
        assert owner.purge_recording('recording') == ('none', 'none')
        owner.transcribed(f'{job}-0', **DROPPED)
        owner.complete(job, ['recording'])
        owner.sweep(slow_pass_arrived=True)
        owner.assert_erased(path)
        for row in owner.user.collection('deleted_conversations').stream():
            row.reference.delete()


def source_deleted_while_its_manual_merge_runs(owner):
    """The owner's deletion wins over the merge, which then removes the row."""
    owner.conversation('gone', status='completed')
    owner.conversation('joined', external_data={'merge_metadata': {'source_conversation_ids': ['gone', 'two']}})
    owner.python_upload('bp_one', ['gone'])
    path = owner.held('h', job='bp_one')
    conversation_tombstones.accept_deletion(owner.uid, 'gone', firestore_client=owner.client)
    source = owner.user.collection('conversations').document('gone')
    assert (source.get().to_dict() or {})['deleted']
    go_conversation_purge.delete_document(owner.client, source, owner.uid, 'gone', 'joined')
    owner.delete('gone')
    owner.sweep()
    owner.assert_erased(path)


def source_deleted_after_its_words_moved(owner):
    """The joined conversation already holds the words when the owner deletes the source, and then the row goes."""
    owner.conversation('gone', status='merging', transcript_corrections_moved_to='joined')
    owner.conversation('joined', external_data={'merge_metadata': {'source_conversation_ids': ['gone', 'two']}})
    owner.python_upload('bp_one', ['gone'])
    path = owner.held('h', job='bp_one')
    conversation_tombstones.accept_deletion(owner.uid, 'gone', firestore_client=owner.client)
    source = owner.user.collection('conversations').document('gone')
    go_conversation_purge.delete_document(owner.client, source, owner.uid, 'gone', 'joined')
    owner.delete('gone')
    owner.sweep(slow_pass_arrived=True)
    owner.assert_kept(path)
    assert owner.kept_reason() == 'merged', owner.kept_reason()


def broken_merge_data_does_not_stop_the_purge(owner):
    for index, row in enumerate(({'claims': True}, {'claims': [{'conversation_id': 'a/b'}]}, {'sync_merged_into': 7})):
        name = f'gone-{index}'
        owner.conversation(name, **row)
        owner.python_upload(f'bp_{index}', [name])
        owner.held(name, job=f'bp_{index}')
        owner.delete(name)
    reasons = [owner.kept_reason(f'gone-{index}') for index in range(3)]
    assert reasons == [None, 'claimed', 'merged'], reasons


def source_of_a_deleted_conversation(owner):
    """The person deleted the conversation that took in the other one."""
    owner.conversation('gone', deleted=True, sync_merged_into='older')
    owner.conversation('older', sync_merged_from=['gone'])
    owner.python_upload('bp_one', ['gone'])
    path = owner.held('h', job='bp_one')
    with conversation_tombstones.defer_batch_purges(owner.uid):
        conversation_tombstones.record_deletion(owner.uid, 'older')
    owner.user.collection('conversations').document('older').delete()
    owner.delete('gone')
    owner.sweep()
    owner.assert_erased(path)


def unreadable_receipt_stays_owed_after_the_last_pass(owner):
    path = projected_copy_of_a_deleted_conversation(owner)
    for row in owner.owed():
        row.reference.update({'held_copy_asked_at': purge_jobs._now() - timedelta(hours=25)})
    with patch.object(go_session, 'backfill_receipt', side_effect=RuntimeError('unavailable')):
        owner.sweep()
    owner.assert_kept(path)
    assert owner.owed() and held_copy_deletions.oldest_pending(owner.client) is not None
    owner.later()
    owner.sweep()
    owner.assert_erased(path)


def failure_on_an_earlier_page_is_retried(owner):
    owner.conversation('gone', sync_batch_session_id='session')
    paths = [owner.held(name, job=owner.go_upload(name, **DELETED_AFTER_WORDS)) for name in ('a', 'b', 'c')]
    owner.delete('gone')
    with patch.object(held_copy_deletion, 'COPIES_PER_PASS', 1):
        with patch.object(go_session, 'backfill_receipt', side_effect=RuntimeError('unavailable')):
            owner.sweep()
        for _ in range(4):
            owner.sweep()
        assert held_copy_deletions.oldest_pending(owner.client) is not None, 'the first page was forgotten'
        for _ in range(5):
            owner.later()
            owner.sweep()
    for path in paths:
        owner.assert_erased(path)
    assert held_copy_deletions.oldest_pending(owner.client) is None


def row_that_outlasts_the_sweep(owner):
    """One owner can hold a hundred slow copies. A sweep stops between two of them and the next one goes on."""
    owner.conversation('gone', sync_batch_session_id='session')
    paths = [owner.held(name, job=owner.go_upload(name, **DELETED_AFTER_WORDS)) for name in ('a', 'b', 'c')]
    owner.delete('gone')
    with patch.object(held_copy_deletion, 'SWEEP_BUDGET_SECONDS', 0.0):
        owner.sweep()
        assert not owner.erased(paths), 'a sweep without time started a row'
    clock = iter(range(0, 10_000, 40))
    with patch.object(held_copy_deletion, 'time', SimpleNamespace(monotonic=lambda: next(clock))):
        for done in (1, 2, 3):
            owner.sweep()
            assert owner.erased(paths) == done, (done, owner.erased(paths))


def sweep_that_dies_inside_a_row(owner):
    """The request ends in the middle of a row. The next sweep starts with the others, and the metric still sees it."""
    projected_copy_of_a_deleted_conversation(owner)

    async def die(*_args, **_kwargs):
        raise asyncio.CancelledError()

    with patch.object(cap_hold_recovery, 'finish_handoff', die):
        try:
            asyncio.run(held_copy_deletion.sweep())
        except asyncio.CancelledError:
            pass
    assert not held_copy_deletions.due(owner.client, 10), 'the same row is first again'
    assert held_copy_deletions.oldest_pending(owner.client) is not None, 'the metric lost the row'
    owner.later()
    owner.sweep()
    assert owner.states() == [] and held_copy_deletions.oldest_pending(owner.client) is None


def released_copies_behind_a_page_that_storage_refuses(owner):
    """A copy that storage refuses stays released. It must not hide the ones after it."""
    refused = [owner.held(f'a{i}', state='completed', settled=True, cleanup_pending=True) for i in range(3)]
    good = owner.held('z', state='completed', settled=True, cleanup_pending=True)
    held_copy_deletions.owe(owner.client, owner.uid)
    real = cap_hold_recovery._erase

    def refuse(uid, snapshot, row):
        if snapshot.id != 'z':
            raise RuntimeError('synthetic storage hold')
        return real(uid, snapshot, row)

    with patch.object(held_copy_deletion, 'COPIES_PER_PASS', 2), patch.object(cap_hold_recovery, '_erase', refuse):
        for _ in range(3):
            owner.sweep()
    owner.assert_erased(good)
    for path in refused:
        owner.assert_kept(path)
    assert held_copy_deletions.oldest_pending(owner.client) is not None


def erasure_that_never_succeeds(owner):
    """After a day the row is tried once a day, and it stays visible."""
    path = projected_copy_of_a_deleted_conversation(owner)
    for age, retry in ((timedelta(0), timedelta(minutes=15)), (timedelta(hours=25), timedelta(days=1))):
        for row in owner.owed():
            asked = purge_jobs._now() - age
            row.reference.update({'held_copy_asked_at': asked, 'held_copy_due_at': purge_jobs._now()})
        with patch.object(go_session, 'backfill_receipt', side_effect=RuntimeError('unavailable')):
            owner.sweep()
        (row,) = owner.owed()
        wait = row.to_dict()['held_copy_due_at'] - purge_jobs._now()
        assert retry - timedelta(minutes=1) < wait <= retry, wait
        assert held_copy_deletions.oldest_pending(owner.client) is not None
    owner.assert_kept(path)


def released_copies_are_read_in_pages(owner):
    for name in 'abcde':
        owner.held(name, state='completed', settled=True, cleanup_pending=True)
    page, _more = held_copy_deletions.copies(owner.client, owner.uid, after=None, limit=2)
    assert len(page) == 2, len(page)


def legal_hold_stops_the_erase(owner):
    """A hold placed after the deletion keeps the copy. Releasing it lets the same owed row finish."""
    path = projected_copy_of_a_deleted_conversation(owner)
    legal_holds.place_legal_hold(owner.uid, issuer=ISSUER, active=True)
    before = {outcome: COPY_DELETION.labels(outcome=outcome)._value.get() for outcome in ('held', 'failed')}
    owner.sweep()
    owner.assert_kept(path)
    counted = {outcome: COPY_DELETION.labels(outcome=outcome)._value.get() - n for outcome, n in before.items()}
    assert counted == {'held': 1, 'failed': 0}, counted  # The pass ends before it reads a copy.
    owner.later()
    owner.sweep()
    owner.assert_kept(path)
    assert owner.owed(), 'the owed erasure was dropped under a legal hold'
    legal_holds.place_legal_hold(owner.uid, issuer=ISSUER, active=False)
    owner.later()
    owner.sweep()
    owner.assert_erased(path)


def storage_failure_is_retried_without_the_slow_pass(owner):
    path = projected_copy_of_a_deleted_conversation(owner)
    owner.bucket.fail_deletes = 1
    owner.sweep()
    owner.assert_kept(path)
    assert held_copy_deletions.oldest_pending(owner.client) is not None, 'the metric does not see the owed erasure'
    expire_erase_gate(owner)
    owner.later()
    owner.sweep()
    owner.assert_erased(path)


def live_audio_is_accepted_during_the_erase(owner):
    """The erase must not take the account gate, which refuses every write of this person."""
    path = projected_copy_of_a_deleted_conversation(owner)
    accepted = []

    def write_live_audio():
        with legal_holds.external_write_fence(owner.uid, firestore_client=owner.client):
            accepted.append(True)

    owner.bucket.on_delete = write_live_audio
    owner.sweep()
    owner.assert_erased(path)
    assert accepted, 'no erase ran'


def owed_row_ends_after_its_last_pass(owner):
    projected_copy_of_a_deleted_conversation(owner)
    owner.sweep()
    assert len(owner.owed()) == 1
    for row in owner.owed():
        row.reference.update({'held_copy_asked_at': purge_jobs._now() - purge_jobs.timedelta(hours=25)})
    owner.later()
    owner.sweep()
    assert not owner.owed()


def projected_copy_of_a_deleted_conversation(owner):
    owner.conversation('gone', sync_batch_session_id='session')
    path = owner.held('h', job=owner.go_upload('h', **DELETED_AFTER_WORDS))
    owner.delete('gone')
    return path


def cancelled_upload_with_a_failed_erase(owner):
    """г) The person cancelled the upload and storage failed once in the middle."""
    path = owner.held('h', state='held')
    ledger = owner.user.collection('sync_content_ledger').document('content')
    ledger.set({'job_id': 'legacy-1', 'status': 'held', 'dispatch_protocol': 'stt_cap_hold_v1', 'cap_hold_ids': ['h']})

    class Eraser(owner_cancel_legacy.FirestoreLegacyEraser):
        def erase_archives(self, uid, job_id, paths):
            pass

    owner.bucket.fail_deletes = 1
    result = owner_cancel.cancel_owner_upload(
        owner.uid,
        'legacy-1',
        store=None,
        eraser=Eraser(),
        legacy=owner_cancel_legacy.FirestoreLegacyStore(owner.client),
        now=time.time(),
    )
    assert result.erasure == 'pending'
    expire_erase_gate(owner)
    owner.later()
    with patch.object(storage, 'delete_unlinked_upload_archives', lambda *_a, **_k: 0):
        with patch.object(held_copy_deletion, 'account_deletion_blocks_user_work', return_value=True):
            owner.sweep()
        assert owner.owed(), 'a restored account would keep the copy'
        owner.later()
        before = copies_erased()
        owner.sweep()
    owner.assert_erased(path)
    assert copies_erased() - before == 1, copies_erased() - before


def cancelled_upload_that_its_request_erased(owner):
    """The request finished. The owed row finds nothing to do, and the counter must not claim an erasure."""
    path = owner.held('h', state='held')
    ledger = owner.user.collection('sync_content_ledger').document('content')
    ledger.set({'job_id': 'legacy-1', 'status': 'held', 'dispatch_protocol': 'stt_cap_hold_v1', 'cap_hold_ids': ['h']})
    before = copies_erased()
    with patch.object(storage, 'delete_unlinked_upload_archives', lambda *_a, **_k: 0):
        result = owner_cancel.cancel_owner_upload(
            owner.uid,
            'legacy-1',
            store=None,
            eraser=held_copy_deletion.ResumedEraser(),
            legacy=owner_cancel_legacy.FirestoreLegacyStore(owner.client),
            now=time.time(),
        )
        assert result.erasure == 'complete' and owner.owed()
        owner.assert_erased(path)
        owner.later()
        owner.sweep()
    assert not owner.owed() and copies_erased() == before, copies_erased() - before


def legal_hold_stops_the_archives_of_a_cancelled_upload(owner):
    """The hold is placed after the pass began, when the cancelled upload's originals are being listed."""
    ledger = owner.user.collection('sync_content_ledger').document('content')
    ledger.set({'job_id': 'legacy-1', 'status': 'held', 'dispatch_protocol': 'stt_cap_hold_v1', 'cap_hold_ids': ['h']})
    owner.held('h', state='held')
    original = f'raw-sync/{owner.uid}/original.wav'
    stored = {original}

    def listed(prefix, versions):
        legal_holds.place_legal_hold(owner.uid, issuer=ISSUER, active=held)
        blob = SimpleNamespace(name=original, generation=1, metageneration=1, metadata={'sync_job_id': 'legacy-1'})
        blob.delete = lambda **_kwargs: stored.discard(original)
        return [blob for name in stored if name.startswith(prefix)]

    held = True
    archives = SimpleNamespace(bucket=lambda _name: SimpleNamespace(list_blobs=listed))
    with patch.object(storage, '_get_storage_client', lambda: archives):
        result = owner_cancel.cancel_owner_upload(
            owner.uid,
            'legacy-1',
            store=None,
            eraser=SimpleNamespace(erase_hold=crash),
            legacy=owner_cancel_legacy.FirestoreLegacyStore(owner.client),
            now=time.time(),
        )
        assert result.erasure == 'pending'
        owner.later()
        owner.sweep()
        assert stored == {original}, 'an original was erased under a legal hold'
        assert owner.owed()
        held = False
        legal_holds.place_legal_hold(owner.uid, issuer=ISSUER, active=False)
        owner.later()
        owner.sweep()
    assert not stored


def copies_erased():
    return COPY_DELETION.labels(outcome='erased')._value.get()


def waiting(reason):
    """How many copies the counter says wait for this reason."""
    marked, cleared = (COPY_KEPT.labels(reason=reason, change=change)._value.get() for change in ('marked', 'cleared'))
    return marked - cleared


def assert_waits_for_the_limit(owner, path, reason, before):
    """The copy stays and is counted once, however often it is visited. One setting then lets it go."""
    for _ in range(2):
        owner.later()
        owner.sweep(slow_pass_arrived=True)
    owner.assert_kept(path)
    assert owner.kept_reason() == reason, owner.kept_reason()
    assert waiting(reason) - before == 1, waiting(reason) - before
    with patch.dict(os.environ, {HELD_COPIES_SINCE: 'all'}):
        owner.sweep(slow_pass_arrived=True)
    owner.assert_erased(path)
    assert waiting(reason) == before


def long_ago():
    return purge_jobs._now() - timedelta(days=2)


def python_copy_of_an_earlier_deletion(owner):
    before = waiting('before_cutoff')
    owner.conversation('gone')
    owner.python_upload('bp_one', ['gone'])
    path = owner.held('h', job='bp_one')
    owner.delete('gone', deleted_at=long_ago())
    assert_waits_for_the_limit(owner, path, 'before_cutoff', before)


def transcribed_python_copy_of_an_earlier_deletion(owner):
    before = waiting('before_cutoff')
    owner.conversation('gone')
    owner.python_upload('bp_one', ['gone'], projected=True)
    path = owner.held('h', job='bp_one')
    owner.delete('gone', deleted_at=long_ago())
    assert_waits_for_the_limit(owner, path, 'before_cutoff', before)


def shared_python_copy_of_an_earlier_deletion(owner):
    """The live conversation has its words, but the deletion is older than the limit."""
    before = waiting('before_cutoff')
    owner.conversation('gone')
    owner.conversation('live')
    owner.python_upload('bp_two', ['gone', 'live'])
    owner.transcribed('bp_two-1')
    path = owner.held('h', job='bp_two')
    owner.delete('gone', deleted_at=long_ago())
    assert_waits_for_the_limit(owner, path, 'before_cutoff', before)


def python_copy_with_no_deletion_date(owner):
    before = waiting('no_date')
    owner.conversation('gone')
    owner.python_upload('bp_one', ['gone'])
    path = owner.held('h', job='bp_one')
    owner.delete('gone', deleted_at=firestore.DELETE_FIELD)
    assert_waits_for_the_limit(owner, path, 'no_date', before)


def python_copy_with_an_unreadable_deletion_date(owner):
    before = waiting('no_date')
    owner.conversation('gone')
    owner.python_upload('bp_one', ['gone'])
    path = owner.held('h', job='bp_one')
    owner.delete('gone', deleted_at='yesterday')
    assert_waits_for_the_limit(owner, path, 'no_date', before)


def go_copy_of_an_earlier_deletion(owner):
    before = waiting('before_cutoff')
    path = go_copy_without_words(owner, released=True)
    owner.delete('gone', deleted_at=long_ago())
    assert_waits_for_the_limit(owner, path, 'before_cutoff', before)


def go_copy_whose_deletions_are_unknown(owner):
    """Go erased a part before it recorded which conversation asked. A living one may need it, limit or no limit."""
    before = waiting('no_date')
    path = go_copy_without_words(owner, released=True, released_by=None)
    owner.delete('gone')
    for limit in (os.environ[HELD_COPIES_SINCE], 'all'):
        with patch.dict(os.environ, {HELD_COPIES_SINCE: limit}):
            owner.later()
            owner.sweep(slow_pass_arrived=True)
        owner.assert_kept(path)
        assert owner.kept_reason() == 'no_date' and waiting('no_date') - before == 1


def go_worker_that_cannot_name_deletions(owner):
    """An older worker sends no ``released``. The copy waits, is counted, and goes once the worker is updated."""
    before = waiting('go_outdated')
    path = go_copy_without_words(owner)
    owner.delete('gone')
    with patch.dict(os.environ, {HELD_COPIES_SINCE: 'all'}):
        owner.sweep()
        owner.sweep(slow_pass_arrived=True)
    owner.assert_kept(path)
    assert owner.kept_reason() == 'go_outdated' and waiting('go_outdated') - before == 1
    owner.receipts[held_content_id(owner.uid, 'h')].update(released=True, released_by=['gone'])
    owner.sweep(slow_pass_arrived=True)
    owner.assert_erased(path)
    assert waiting('go_outdated') == before


def go_worker_that_cannot_name_a_part_without_words(owner):
    """An older worker counts speech without words as published. Only an updated one can clear such a copy."""
    owner.conversation('gone', sync_batch_session_id='session')
    old = {name: value for name, value in DELETED_AFTER_WORDS.items() if name != 'released'}
    path = owner.held('h', job=owner.go_upload('h', **old))
    owner.delete('gone')
    owner.sweep()
    owner.assert_kept(path)
    assert owner.kept_reason() == 'go_outdated', owner.kept_reason()
    receipt = owner.receipts[held_content_id(owner.uid, 'h')]
    receipt.update(released=True, released_by=None)  # The mark that the older worker left names nobody.
    owner.later()
    with patch.dict(os.environ, {HELD_COPIES_SINCE: 'all'}):
        owner.sweep(slow_pass_arrived=True)
    owner.assert_kept(path)
    assert owner.kept_reason() == 'no_date', owner.kept_reason()
    receipt.update(released_by=['gone'])
    owner.sweep(slow_pass_arrived=True)
    owner.assert_erased(path)


def go_mark_of_an_older_worker(owner):
    """An older worker erased a part whose speech had no words. It counts as published, and names nobody."""
    owner.conversation('gone', sync_batch_session_id='session')
    path = owner.held('h', job=owner.go_upload('h', **{**DELETED_AFTER_WORDS, 'released_by': None}))
    owner.delete('gone')
    with patch.dict(os.environ, {HELD_COPIES_SINCE: 'all'}):
        for _ in range(2):
            owner.sweep(slow_pass_arrived=True)
            owner.assert_kept(path)
    assert owner.kept_reason() == 'no_date' and not owner.reserved(), owner.kept_reason()


def go_copy_retained_before_this_code(owner):
    """An older sweep retained the copy, and an older Go purge did not write down who asked. No date says when the
    owner deleted the parts, so the copy stays: with an updated Go worker, or one that is updated later."""
    for name in ('updated', 'updated-later'):
        receipt = {**DELETED_AFTER_WORDS, 'released_by': None}
        path = owner.held(name, job=owner.go_upload(name, **receipt), state='retained')
        content = owner.receipts[held_content_id(owner.uid, name)]
        if name == 'updated-later':
            del content['released']
            owner.sweep(slow_pass_arrived=True)
            content['released'] = True
        for limit in (os.environ[HELD_COPIES_SINCE], 'all'):
            with patch.dict(os.environ, {HELD_COPIES_SINCE: limit}):
                owner.sweep(slow_pass_arrived=True)
            owner.assert_kept(path)
            assert owner.kept_reason(name) == 'no_date', (name, limit, owner.kept_reason(name))
    # A receipt that names the deleted conversation gives the date.
    owner.tombstone('gone', deleted_at=long_ago())
    content['released_by'] = ['gone']
    owner.sweep(slow_pass_arrived=True)
    owner.assert_kept(path)
    assert owner.kept_reason(name) == 'before_cutoff', owner.kept_reason(name)
    with patch.dict(os.environ, {HELD_COPIES_SINCE: 'all'}):
        owner.sweep(slow_pass_arrived=True)
    owner.assert_erased(path)


def go_copy_without_words(owner, **receipt):
    owner.conversation('gone', sync_batch_session_id='session')
    terminal = {'cancelled': True, 'purge_terminal': True, 'projected': False, 'failed': False}
    return owner.held('h', job=owner.go_upload('h', **terminal, **receipt))


def copies_that_stuck_live_records_need(owner):
    """A live conversation without words can still get them from its copy, in every state a stuck record can have."""
    owner.conversation('gone')
    owner.conversation('live')
    owner.conversation('live-go', sync_batch_session_id='session')
    owner.python_upload('bp_gone', ['gone'])
    gone = owner.held('gone', job='bp_gone')
    kept = [
        owner.held('waiting', state='held'),
        owner.held('retained', state='retained'),
        owner.held('failed-part', job='bp_failed', state='retained', failed_reconciliation=True),
        owner.held('finished-kept', job='bp_kept', state='completed', settled=True, retain_audio=True),
        owner.held('no-record', job='bp_missing'),
        owner.held('go-waits', job=owner.go_upload('go-waits', projected=False, failed=False)),
        owner.held('go-failed', job=owner.go_upload('go-failed', projected=False, failed=True)),
    ]
    for state in ('pending', 'quarantined', 'failed'):
        owner.python_upload(f'bp_{state}', ['live'], state=state)
        owner.client.collection(f'{NS}_jobs').document(f'bp_{state}-0').update({'state': state})
        kept.append(owner.held(state, job=f'bp_{state}'))
    go = {'cancelled': True, 'purge_terminal': True, 'projected': False, 'failed': True, 'released': False}
    kept.append(owner.held('go-shared', job=owner.go_upload('go-shared', **go)))
    owner.delete('gone')
    with patch.dict(os.environ, {HELD_COPIES_SINCE: 'all'}):
        for _ in range(3):
            owner.later()
            owner.sweep(slow_pass_arrived=True)
    owner.assert_erased(gone)
    for path in kept:
        owner.assert_kept(path)


def expire_erase_gate(owner):
    """A lost storage reply keeps the 20 s gate; pretend that time passed."""
    for collection in ('go_session_erase_gates', legal_holds.LEGAL_HOLD_DELETION_GATES_COLLECTION):
        owner.client.collection(collection).document(owner.uid).delete()


CASES = (
    go_projected_before_deletion,
    go_deleted_before_projection,
    python_only_conversation,
    python_projected_before_deletion,
    cancelled_upload_with_a_failed_erase,
    cancelled_upload_that_its_request_erased,
    python_copy_of_two_deleted_conversations,
    python_copy_whose_live_part_is_transcribed,
    recording_that_feeds_another_card,
    go_copy_of_a_recording_that_feeds_another_card,
    recording_merged_into_a_live_conversation,
    recording_merged_by_the_go_worker,
    recording_whose_merge_chain_breaks,
    recording_with_a_tombstone_of_an_older_worker,
    recording_and_its_card_both_deleted,
    go_copy_of_a_merged_row_without_its_own_tombstone,
    upload_joined_with_others,
    copy_kept_for_a_failed_part,
    shared_upload_whose_deleted_part_feeds_another_card,
    shared_upload_that_lost_its_needed_part_first,
    shared_upload_that_lost_a_part_to_a_manual_merge,
    shared_upload_whose_merged_part_was_settled_as_deleted,
    finished_upload_whose_words_were_dropped,
    finished_shared_upload_whose_words_were_dropped,
    slow_pass_before_the_purge_of_dropped_words,
    source_of_a_manual_merge_whose_words_were_dropped,
    joined_upload_that_lost_a_merged_part_first,
    shared_upload_whose_deleted_part_lost_its_job,
    part_trimmed_by_an_older_worker,
    part_trimmed_by_an_older_worker_before_the_date,
    upload_whose_jobs_do_not_name_its_parts,
    upload_whose_other_part_lost_its_job,
    finished_upload_with_speech_it_could_not_read,
    hold_that_moved_on_before_its_release,
    owner_without_held_audio,
    purge_reads_each_part_once,
    transcribed_part_that_also_names_an_earlier_deletion,
    merged_part_of_an_upload_that_completes_later,
    upload_purged_before_its_hold_names_it,
    upload_purged_before_its_hold_names_it_with_a_living_part,
    recovery_that_dies_before_its_hold_names_the_upload,
    purge_that_dies_before_the_hold_names_the_upload,
    upload_purged_before_its_hold_names_it_completes_later,
    upload_that_owes_nothing_purged_before_its_hold_names_it,
    slow_pass_with_an_old_row,
    purge_between_the_two_reads_of_a_finished_upload,
    part_whose_result_names_a_living_conversation,
    purge_that_lost_its_authority,
    legal_hold_stops_the_archives_of_a_cancelled_upload,
    transcribed_upload_with_an_unrelated_merge,
    shared_upload_whose_other_part_was_merged,
    upload_purged_together_with_a_merged_conversation,
    shared_upload_joined_with_others,
    shared_upload_whose_deleted_part_also_names_a_live_conversation,
    shared_upload_whose_deleted_part_also_names_an_absorbed_conversation,
    shared_upload_whose_deleted_part_also_names_a_redirect_to_it,
    recording_with_many_claims_of_one_deleted_card,
    shared_upload_whose_live_part_has_no_words,
    shared_upload_whose_live_part_is_recovered,
    shared_upload_whose_live_part_gets_its_words_later,
    shared_upload_whose_live_part_gets_its_words_after_an_earlier_deletion,
    shared_upload_whose_live_part_is_deleted_too,
    shared_upload_whose_record_expires,
    last_card_of_a_recording,
    unit_that_can_hold_another_recording,
    unit_that_is_only_partly_sorted,
    unit_dropped_before_the_purge,
    merge_source_that_can_hold_another_recording,
    stop_keeps_a_shared_copy,
    upload_that_finishes_during_a_stop,
    copy_released_before_a_stop,
    go_copy_with_all_words_during_a_stop,
    go_copy_deleted_during_a_stop,
    copy_that_was_not_handed_over,
    whole_upload_purged_before_its_hold_names_it,
    copy_that_arrives_during_a_purge,
    shared_upload_whose_recovery_was_cancelled,
    shared_upload_whose_last_words_are_dropped,
    part_that_names_an_unknown_conversation,
    merge_target_that_is_deleted_later,
    finished_upload_trimmed_by_an_older_worker,
    mark_that_only_the_hold_has,
    deleted_part_with_words_but_no_job,
    go_copy_whose_live_part_has_no_words,
    go_copies_that_no_delete_touched,
    source_that_a_merge_removed,
    source_of_a_manual_merge_deleted_on_a_second_phone,
    card_deleted_while_a_manual_merge_takes_its_recording,
    source_deleted_while_its_manual_merge_runs,
    source_deleted_after_its_words_moved,
    broken_merge_data_does_not_stop_the_purge,
    source_of_a_deleted_conversation,
    unreadable_receipt_stays_owed_after_the_last_pass,
    failure_on_an_earlier_page_is_retried,
    row_that_outlasts_the_sweep,
    sweep_that_dies_inside_a_row,
    released_copies_behind_a_page_that_storage_refuses,
    erasure_that_never_succeeds,
    released_copies_are_read_in_pages,
    legal_hold_stops_the_erase,
    storage_failure_is_retried_without_the_slow_pass,
    live_audio_is_accepted_during_the_erase,
    owed_row_ends_after_its_last_pass,
    slow_pass_erases_a_projected_copy,
    slow_pass_erases_a_copy_go_transcribed,
    python_copy_shared_with_a_live_conversation,
    go_copy_shared_with_a_live_conversation,
    copies_that_stuck_live_records_need,
    python_copy_of_an_earlier_deletion,
    transcribed_python_copy_of_an_earlier_deletion,
    shared_python_copy_of_an_earlier_deletion,
    python_copy_with_no_deletion_date,
    python_copy_with_an_unreadable_deletion_date,
    go_copy_of_an_earlier_deletion,
    go_copy_whose_deletions_are_unknown,
    go_worker_that_cannot_name_deletions,
    go_worker_that_cannot_name_a_part_without_words,
    go_mark_of_an_older_worker,
    go_copy_retained_before_this_code,
)


def main():
    if not os.environ.get('FIRESTORE_EMULATOR_HOST', '').startswith(('127.0.0.1:', 'localhost:')):
        raise RuntimeError('requires loopback Firestore emulator')
    wanted = set(sys.argv[1:])
    failed = []
    for case in CASES:
        if wanted and case.__name__ not in wanted:
            continue
        # A project of its own: the sweep reads owed rows across owners.
        client = firestore.Client(project=f'demo-held-{uuid4().hex[:12]}', credentials=AnonymousCredentials())
        bucket = Bucket()
        owner = Owner(client, bucket)
        since = purge_jobs._now() - timedelta(hours=1)
        with ExitStack() as stack:
            stack.enter_context(patch.object(conversation_purge_switches, '_HELD_COPIES_SINCE_DEFAULT', since))
            stack.enter_context(patch.dict(os.environ, {HELD_COPIES_SINCE: since.isoformat()}))
            for module in (purge_jobs, cap_hold, redrive_store):
                stack.enter_context(patch.object(module, 'get_firestore_client', lambda: client))
            from utils.sync import cap_hold_reservations

            stack.enter_context(patch.object(cap_hold_reservations, 'get_firestore_client', lambda: client))
            stack.enter_context(patch.object(conversation_tombstones, 'db', client))
            stack.enter_context(patch.object(batch_pipeline_store, 'get_data_plane_firestore_client', lambda: client))
            for module in (conversation_purge, inline_purge):
                stack.enter_context(patch.object(module, 'get_data_plane_firestore_client', lambda: client))
                stack.enter_context(patch.object(module, 'purge_jobstore_owner', lambda *_a: 0))
            stack.enter_context(patch.object(inline_purge, 'purge_record_wal_owner', lambda *_a: None))
            stack.enter_context(patch.object(legal_holds, 'account_deletion_firestore_client', lambda **_k: client))
            stack.enter_context(patch.object(cap_hold, 'get_private_cloud_sync_bucket', lambda: bucket))
            stack.enter_context(patch.object(conversation_purge, 'conversation_objects', lambda *_a, **_k: []))
            stack.enter_context(patch.object(batch_go_privacy, 'push_conversation_deletion', lambda *_a, **_k: True))
            stack.enter_context(
                patch.object(
                    go_session,
                    'backfill_receipt',
                    lambda _uid, content: {'content_id': content, **owner.receipts[content]},
                )
            )
            try:
                case(owner)
            except Exception as error:  # noqa: BLE001 - report every case
                failed.append(case.__name__)
                print(f'RED   {case.__name__}: {type(error).__name__}: {error}')
                if not isinstance(error, AssertionError):
                    traceback.print_exc()
            else:
                print(f'GREEN {case.__name__}')
    if failed:
        raise SystemExit(f'{len(failed)} of {len(CASES)} cases failed: {", ".join(failed)}')


if __name__ == '__main__':
    main()
