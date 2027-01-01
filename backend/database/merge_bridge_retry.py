"""A missing bridge destination is neither a copy receipt nor evidence of empty storage."""

from dataclasses import dataclass

from google.cloud import firestore
from google.api_core.exceptions import GoogleAPICallError, RetryError

from config.account_cloud_sync import account_cloud_sync_setting
from config.record_wal_duplicate import AUDIO_PURGE_CUSTODY_FIELDS
from database import archive_links, listen_audio_writers as writers
from database.go_conversation_purge import GO_SESSION_BINDING
from database.sync_bridges import AUDIO_WRITERS, UPLOAD_REVISION

EMPTY = 'sync_bridge_empty_donors'
FIELDS = [
    'private_cloud_sync_enabled',
    writers.REVISION,
    writers.WRITERS,
    AUDIO_WRITERS,
    UPLOAD_REVISION,
    'record_upload_revision',
    'record_upload_sessions',
    'record_upload_failed',
    'record_audio_removal_pending',
    'record_wal_handoff_present',
    'v3_audio_purge_pending',
    'is_locked',
    *AUDIO_PURGE_CUSTODY_FIELDS,
]


def drained(row):
    return (
        writers.drained(row)
        and row.get(AUDIO_WRITERS, {}) == {}
        and row.get('record_upload_sessions', {}) == {}
        and type(row.get(UPLOAD_REVISION, 0)) is int
        and row.get(UPLOAD_REVISION, 0) >= 0
        and type(row.get('record_upload_revision', 0)) is int
        and row.get('record_upload_revision', 0) >= 0
        and not any(
            row.get(key) for key in ('record_upload_failed', 'record_audio_removal_pending', 'v3_audio_purge_pending')
        )
    )


def candidate(source, donor, cid):
    revision = donor.get('sync_content_revision')
    return (
        type(donor.get('sync_bridge_cleaned_revision')) is int
        and donor['sync_bridge_cleaned_revision'] == revision
        and donor.get('sync_bridge_audio_target') is None
        and donor.get('sync_merged_into') == cid
        and not donor.get('merge_job_id')
        and not donor.get('is_locked')
        and not donor.get('transcript_corrections_moved_to')
        and not donor.get(GO_SESSION_BINDING)
        and not donor.get('record_wal_handoff_present')
        and not any(donor.get(key) for key in AUDIO_PURGE_CUSTODY_FIELDS)
        and drained(donor)
        and drained(source)
    )


def has_route(owner, tx, cid):
    # Include legacy private reservations without either publication marker.
    routes = owner.collection('raw_live_routes')
    return any(
        list(
            routes.where(filter=firestore.FieldFilter(field, '==', cid))
            .limit(1)
            .stream(transaction=tx, timeout=3, retry=None)
        )
        for field in ('conversation_id', 'published_for', 'pending_for')
    )


def plan(owner, tx, client, missing, sources, *, verified):
    try:
        return _plan(owner, tx, client, missing, sources, verified=verified)
    except (GoogleAPICallError, RetryError):
        return None


def _plan(owner, tx, client, missing, sources, *, verified):
    """Recomputed before I/O, again at claim, and for empty donors at transfer."""
    account = owner.get(transaction=tx, field_paths=['private_cloud_sync_enabled'])
    enabled = account_cloud_sync_setting(account.to_dict() or {})
    if not account.exists or type(enabled) is not bool:
        return None
    result = {}
    for donor_id, (cid, donor_sync) in missing.items():
        row = sources[cid]
        sync = row.get('private_cloud_sync_enabled')
        if type(sync) is not bool or (donor_sync is not None and type(donor_sync) is not bool):
            return None
        copy = enabled and sync and donor_sync is not False
        if not copy and (not verified or has_route(owner, tx, donor_id)):
            return None
        result[donor_id] = dict(
            survivor=cid,
            copy=copy,
            sync=sync,
            account=enabled,
            revision=row.get('sync_content_revision'),
            writer_revision=row.get(writers.REVISION, 0),
            upload_revision=row.get(UPLOAD_REVISION, 0),
            record_revision=row.get('record_upload_revision', 0),
        )
    if any(not item['copy'] for item in result.values()):
        if archive_links.open_paths(owner.id, firestore_client=client, empty_only=True, tx=tx) != set():
            return None
    return result


@dataclass(frozen=True)
class Retry:
    versions: dict
    actions: dict

    def after_copy(self):
        return Retry(self.versions, {k: v for k, v in self.actions.items() if not v['copy']})

    def matches(self, versions, actions):
        return actions == self.actions and all(
            versions[action['survivor']][cid] == self.versions[action['survivor']][cid]
            for cid, action in actions.items()
        )
