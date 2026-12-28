"""Merge evidence for original uploads."""

from database import recording_cuts


def merged_by_hand(row: dict) -> dict[str, list[str]]:
    """What a merge made this row from. A voice sample names the conversation it was cut from."""
    merge = ((row.get('external_data') or {}).get('merge_metadata')) or {}
    return {
        **({'recordings': sorted(ids)} if (ids := recording_cuts.recording_ids(row)) else {}),
        'merge_sources': merge.get('source_conversation_ids') or [],
        'merge_ancestors': [*(merge.get('earlier_source_ids') or []), *(merge.get('joined_source_ids') or [])],
    }


def handle_originals(bucket, uid, cid, merged_into, keep_shared, owner_delete, source_of, real_gcs):
    """Apply the owner checks separately from ordinary merge cleanup."""
    from database import audio_purge

    audio_purge.delete_linked_originals(
        bucket, uid, cid, real_gcs=real_gcs, keep_shared=keep_shared, owner_delete=owner_delete, source_of=source_of
    )
