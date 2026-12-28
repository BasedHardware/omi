"""Keep source uploads discoverable when a paused merge removes the source document."""

import json
from datetime import datetime, timezone

from database import archive_links, session_audio_purge_jobs as jobs
from database._client import get_firestore_client, run_in_transaction
from database.legal_holds import external_write_fence


def _named(metadata):
    """Each list of its own: one that cannot be read must not hide what another says."""
    names = {metadata.get('conversation_id')}
    for field in ('conversation_ids', archive_links.FINAL):
        try:
            names.update(name for name in json.loads(metadata.get(field) or '[]') if isinstance(name, str))
        except (TypeError, ValueError):
            continue
    return names


def leave(bucket, uid, conversation_id, merged_into):
    """Do not finish source cleanup unless the owner can find its remaining uploads."""
    if not any(
        conversation_id in _named(blob.metadata or {})
        for prefix in ('raw-sync', 'raw-mobile-batch')
        for blob in bucket.list_blobs(prefix=f'{prefix}/{uid}/', versions=True)
    ):
        return
    client = get_firestore_client()
    ref = jobs.originals_ref(client, uid, conversation_id)
    mark = client.collection('users').document(uid).collection(jobs.TOMBSTONES).document(merged_into)

    def record(tx):
        with external_write_fence(uid, firestore_client=client, transaction=tx):
            row = ref.get(transaction=tx, timeout=5).to_dict() or {}
            gone = mark.get(transaction=tx, timeout=5)
            # Conflicting destinations cannot prove that all owners have gone.
            into = merged_into if row.get('original_merged_into', merged_into) == merged_into else conversation_id
            fields: dict[str, object] = {'original_merged_into': into}
            if not row:
                fields.update(
                    originals=True,
                    original_owner=uid,
                    original_id=conversation_id,
                    armed_at=datetime.now(timezone.utc),
                    last_outcome='shared',
                )
            if gone.exists and not (gone.to_dict() or {}).get('kept_by_merge') and not row.get('original_owed_at'):
                fields['original_owed_at'] = datetime.now(timezone.utc)
            tx.set(ref, fields, merge=True)

    run_in_transaction(client, record)


def owe(uid, sources):
    """An owner delete of the merged card makes the kept uploads due for review."""
    if not sources:
        return
    client = get_firestore_client()
    refs = [jobs.originals_ref(client, uid, cid) for cid in set(sources)]
    for snap in client.get_all(refs, timeout=5, retry=None):
        row = snap.to_dict() or {}
        if row.get('original_merged_into') and not row.get('original_owed_at'):
            snap.reference.update(
                {'original_owed_at': datetime.now(timezone.utc)},
                option=client.write_option(last_update_time=snap.update_time),
                timeout=5,
                retry=None,
            )
