"""Explicit conversation merge moves correction anchors and their Undo receipts atomically."""

from database.conversation_merge_policy import unsafe_speech
from database import (
    conversation_merge_jobs,
    listen_audio_writers,
    merge_bridge_retry as bridge_retry,
    transcript_pointer,
)
from config.record_wal_duplicate import MERGE_PLAN_FIELD
from database.record_wal_merge import publication
from database.go_conversation_purge import GO_SESSION_BINDING, UNRESOLVED_SOURCES
from database.session_audio_purge_jobs import split_sources

from copy import deepcopy
from datetime import datetime, timezone
from google.cloud import firestore
from database.account_deletion_policy import account_deletion_marker_blocks_access
from database import review_store as store
from database.review_transcript_changes import edit_sizes
from utils.agent_capabilities.transcripts import apply_entries, corrected_line, line_places, original_fingerprint


def transfer(
    uid,
    source_ids,
    destination_id,
    *,
    placements: list[list[int]] | None = None,
    firestore_client=None,
    merge_job_id: str | None = None,
    expected_claims=None,
    checked_empty=None,
    merge_lease_epoch: int = 0
):
    """``placements[k][i]`` is the destination index of segment ``i`` of ``source_ids[k]``.

    The merge sorts its transcript by time, so overlapping sources interleave. Without
    placements, each source's segments must be one block, in ``source_ids`` order.
    """
    database = firestore_client or store.client()
    owner = database.collection('users').document(uid)
    target = owner.collection('conversations').document(destination_id)

    @firestore.transactional
    def commit(tx):
        from database.conversations import decode_transcript_segments_verified

        deletion = database.collection('account_deletions').document(uid).get(transaction=tx)
        if account_deletion_marker_blocks_access(
            marker_exists=deletion.exists, raw_status=(deletion.to_dict() or {}).get('wipe_status')
        ):
            raise store.ReviewConflict('Account deletion fences correction transfer')
        job = {}
        merge_ref = None
        retention_plan = {}
        if merge_job_id is not None:
            merge_ref = database.collection(conversation_merge_jobs.COLLECTION).document(merge_job_id)
            job = merge_ref.get(transaction=tx).to_dict() or {}
            if not conversation_merge_jobs.owned(job, merge_lease_epoch, datetime.now(timezone.utc)):
                raise store.ReviewConflict('Merge lease expired before correction transfer')
            if listen_audio_writers.REVISIONS in job and set(job.get('conversation_ids', ())) != set(source_ids):
                raise store.ReviewConflict('Merge source set changed')
            if job.get('merge_target_id') != destination_id or job.get('uid') != uid:
                raise store.ReviewConflict('Merge target does not match admission')
            retention_plan = job.get(MERGE_PLAN_FIELD) or {}

        def seal():
            if merge_ref is not None:
                tx.update(merge_ref, {'phase': 'source_cleanup', 'updated_at': datetime.now(timezone.utc)})

        from database.conversation_tombstones import source_list

        raw_target = target.get(transaction=tx).to_dict()
        source_list((raw_target or {}).get(UNRESOLVED_SOURCES))
        if not raw_target or raw_target.get('deleted') or raw_target.get('is_locked'):
            raise store.ReviewConflict('Merged correction destination unavailable')
        if owner.collection('deleted_conversations').document(destination_id).get(transaction=tx).exists:
            # Its delete is running: it leaves these sources, and what was taught from them, to come back.
            raise store.ReviewConflict('Merged conversation deleted')
        segments = decode_transcript_segments_verified(
            uid, raw_target.get('transcript_segments') or [], bool(raw_target.get('transcript_segments_compressed'))
        )
        combined, journals, sources, placed, overlays = [], {}, [], [], []
        offset = 0
        source_rows = {}
        for source_index, source_id in enumerate(source_ids):
            source_ref = owner.collection('conversations').document(source_id)
            source = source_ref.get(transaction=tx).to_dict() or {}
            if merge_job_id is not None and (
                source.get('merge_job_id') != merge_job_id
                or source.get('status') != 'merging'
                or not listen_audio_writers.unchanged(job, source_id, source)
                or not bridge_retry.unchanged(job, source_id, source)
            ):
                raise store.ReviewConflict('Merge source binding changed')
            if source.get('deleted') or source.get('is_locked') or unsafe_speech(source):
                raise store.ReviewConflict('Merge source unavailable')
            if source.get('transcript_corrections_moved_to'):
                raise store.ReviewConflict('Correction anchors already moved by another merge')
            if owner.collection('deleted_conversations').document(source_id).get(transaction=tx).exists:
                # Deleted after the merge read it. The merge rolls back, and its text does not live on in the target.
                raise store.ReviewConflict('Merge source deleted')
            sources.append(source_ref)
            source_rows[source_id] = source
            captured = decode_transcript_segments_verified(
                uid, source.get('transcript_segments') or [], bool(source.get('transcript_segments_compressed'))
            )
            positions = range(offset, offset + len(captured)) if placements is None else placements[source_index]
            if len(positions) != len(captured) or any(
                position >= len(segments) or segment.get('text') != segments[position].get('text')
                for position, segment in zip(positions, captured)
            ):
                raise store.ReviewConflict('Captured speech changed during merge')
            if source.get('has_transcript_corrections'):
                overlay = owner.collection('transcript_corrections').document(source_id).get(transaction=tx).to_dict()
                rows = store.require_doc(uid, overlay)['source']
                overlays.append(overlay)
                places = line_places(captured)
                named = {segment.get(key) for segment in captured for key in ('id', 'segment_id')}
                for row in rows:
                    line = corrected_line(captured, places, row)
                    if line is None:
                        if row['undone']:
                            continue  # It shows nowhere, so there is nothing to lose.
                        if not row['segment_id'] or row.get('legacy_anchor') or row['segment_id'] in named:
                            # Its line may still be here, and the merge deletes the source with the only copy.
                            raise store.ReviewConflict('Transcript correction anchor changed')
                        continue  # Its line is gone, so no reader showed it. It must not land on another line.
                    moved = deepcopy(row)
                    moved['segment_index'] = positions[line]
                    anchor = segments[moved['segment_index']]
                    moved.update(
                        segment_id=anchor.get('id'),
                        start=anchor.get('start'),
                        legacy_anchor=False,
                        conversation_id=destination_id,
                    )
                    combined.append(moved)
                    if moved['change_id'] not in journals:
                        ref = owner.collection('review_changes').document(store.safe_id(moved['change_id']))
                        data = store.require_doc(uid, ref.get(transaction=tx).to_dict())
                        if 'transcript_overlay' not in data:
                            raise store.ReviewConflict('Correction receipt unavailable during merge')
                        journals[moved['change_id']] = (ref, data)
            placed.extend(positions)
            offset += len(captured)
        if merge_job_id is not None and not conversation_merge_jobs.recordings_intact(
            owner, tx, source_rows, expected_claims
        ):
            raise store.ReviewConflict('Merge recording changed')
        if sorted(placed) != list(range(len(segments))):
            raise store.ReviewConflict('Merged speech shape changed')
        handoff = {}
        empty = job.get(bridge_retry.EMPTY, {})
        if merge_job_id is not None:
            missing = {}
            copies = conversation_merge_jobs.bridge_copy_versions(
                owner.collection('conversations'), tx, source_rows, retention_plan, handoff=handoff, missing=missing
            )
            if copies is None or copies != job.get(conversation_merge_jobs.MERGE_COPIES, {}):
                raise store.ReviewConflict('Bridge audio changed during merge')
            if missing or empty:
                if (
                    not empty
                    or set(missing) != set(checked_empty or ())
                    or empty
                    != bridge_retry.plan(
                        owner, tx, database, missing, source_rows, verified=listen_audio_writers.REVISIONS in job
                    )
                ):
                    raise store.ReviewConflict('Empty bridge proof changed during merge')
        retained_updates = publication(tx, owner, source_rows, destination_id, raw_target, retention_plan)
        # The clean-up removes each source's row and its list, so the merged row takes over what they cannot place. A
        # merge that fails before this commit leaves the sources their lists, and one that fails after it goes on.
        unresolved = [cid for key, row in source_rows.items() for cid in split_sources(tx, database, uid, key, row)[1]]
        if handoff:
            # Move the retained originals with their copied audio. A late upload
            # may already be stored on a donor before it clears the old receipt.
            # Neither immediate nor retried source cleanup may erase that donor.
            # A Go recording can receive an original naming only its old ID.
            # While both cards exist, either one must protect it if the other
            # is deleted. Cleanup follows the moved redirect and skips it.
            for cid, donors in job[conversation_merge_jobs.MERGE_COPIES].items():
                retained_updates[cid] = {
                    'sync_merged_from': [key for key in donors if handoff[key].get(GO_SESSION_BINDING)]
                }
            destination = retained_updates.setdefault(destination_id, {})
            existing = destination.get('sync_merged_from', raw_target.get('sync_merged_from'))
            destination['sync_merged_from'] = sorted(set(source_list(existing)).union(handoff))
            for donor_id, donor in handoff.items():
                # An empty result belongs only to this job. Advance the redirect
                # without certifying a copy that never happened.
                revision = donor['sync_content_revision'] + 1
                retained_updates[donor_id] = {
                    'sync_merged_into': destination_id,
                    'sync_content_revision': revision,
                    'sync_bridge_cleaned_revision': revision,
                    'sync_bridge_audio_target': None if donor_id in empty else destination_id,
                }
                if (donor.get('smart_merge') or {}).get('role') == 'donor':
                    retained_updates[donor_id]['smart_merge.survivor_id'] = destination_id
        if unresolved:
            tx.update(target, {UNRESOLVED_SOURCES: firestore.ArrayUnion(unresolved)})
        for cid, patch in retained_updates.items():
            tx.update(owner.collection('conversations').document(cid), patch)
        if not combined:
            # Seal every source against a correction arriving between merge
            # finalization and deletion, even when no overlay existed at read time.
            for source_ref in sources:
                tx.update(
                    source_ref,
                    {
                        'transcript_corrections_moved_to': destination_id,
                        'dream_duplicate': True,
                        'dream_duplicate_of': destination_id,
                    },
                )
            seal()
            return True
        apply_entries(segments, combined)  # Strict validation before any writes.
        for change_id, (ref, data) in journals.items():
            corrections = [row for row in combined if row['change_id'] == change_id]
            indices = sorted({row['segment_index'] for row in corrections})
            receipt = data['transcript_overlay']
            # The merged summary is newly generated, not owned by an old source
            # edit. Undo retains that summary and reverses only the moved overlay.
            data['transcript_overlay'] = {
                **receipt,
                'conversation_id': destination_id,
                'corrections': corrections,
                'original_anchor_indices': indices,
                'original_fingerprint': original_fingerprint(uid, raw_target, indices),
                'before': {},
                'after': {},
            }
            for change_ref in data['change'].get('refs', []):
                if change_ref.get('type') == 'conversation' and change_ref.get('id') in source_ids:
                    change_ref['id'] = destination_id
            data['overlay_merged_from'] = receipt['conversation_id']
        encoded = store.encode_doc(uid, {'source': combined})
        tx.update(
            target,
            {
                'has_transcript_corrections': True,
                'has_user_transcript_corrections': any(row.get('source') != 'dream' for row in combined),
                'transcript_correction_overlay': encoded,
            },
        )
        tx.set(owner.collection('transcript_corrections').document(destination_id), {**encoded, **edit_sizes(overlays)})
        for source_ref in sources:
            tx.update(
                source_ref,
                {
                    'transcript_corrections_moved_to': destination_id,
                    'dream_duplicate': True,
                    'dream_duplicate_of': destination_id,
                },
            )
        for ref, data in journals.values():
            tx.set(ref, store.encode_doc(uid, data))
        seal()
        return True

    try:
        return transcript_pointer.run_preloaded_transactional(database, commit)
    except (transcript_pointer.TranscriptBlobAbsent, transcript_pointer.TranscriptShredded):
        raise store.ReviewConflict('Merged correction destination/source unavailable') from None
