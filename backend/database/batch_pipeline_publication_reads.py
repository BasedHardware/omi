"""Owner-scoped by-ID reads of the active publication during copy-forward."""

from database.batch_pipeline_privacy import BatchPrivacyBlocked, assert_batch_write_allowed
from database.batch_pipeline_publication_authority import read_routing, routing_ref

ACTIVE_ROW = '_active_batch_publication_row'
MAX_DEPENDENCIES = 64


def _valid_id(value):
    return (
        isinstance(value, str)
        and bool(value)
        and len(value.encode()) <= 256
        and '/' not in value
        and value not in {'.', '..'}
        and not (value.startswith('__') and value.endswith('__'))
    )


def read_by_id(client, transaction, uid, ids, field_paths):
    """Return overlay rows and the IDs for which canonical fallback is allowed.

    A manifest owns every ID in its bindings, even when a binding is denied.
    A missing or invalid active manifest suppresses the whole request.
    """
    publication = read_routing(client, transaction, uid).get('active_publication')
    if publication is None:
        return {}, ids, set()
    if not _valid_id(publication):
        return {}, [], set()
    ref = routing_ref(client, uid).collection('publications').document(publication)
    manifest = ref.get(transaction=transaction, retry=None).to_dict() or {}
    bindings = manifest.get('bindings')
    generation = manifest.get('privacy_generation')
    if (
        manifest.get('owner_uid') != uid
        or type(generation) is not int
        or generation < 0
        or not isinstance(bindings, dict)
        or not 0 < len(bindings) <= MAX_DEPENDENCIES
    ):
        return {}, [], set()
    canonical_ids = [cid for cid in ids if cid not in bindings]
    if canonical_ids:
        try:
            assert_batch_write_allowed(client, transaction, uid, expected_generation=generation, live_only=True)
        except BatchPrivacyBlocked:
            return {}, [], set()

    rows = {}
    for cid in dict.fromkeys(ids):
        binding = bindings.get(cid)
        if not isinstance(binding, dict):
            continue
        revision, sources = binding.get('revision'), binding.get('sources')
        if (
            not _valid_id(cid)
            or type(revision) is not int
            or revision <= 0
            or not isinstance(sources, list)
            or not 0 < len(sources) <= MAX_DEPENDENCIES
            or not all(_valid_id(source) for source in sources)
        ):
            continue
        authority = {}
        try:
            assert_batch_write_allowed(
                client,
                transaction,
                uid,
                conversation_ids=[cid, *sources],
                expected_generation=generation,
                live_only=True,
                snapshots=authority,
            )
        except BatchPrivacyBlocked:
            continue
        if any(row.get('is_locked') for row in authority.get('conversations', {}).values()):
            continue
        row = (
            ref.collection('rows')
            .document(cid)
            .get(
                transaction=transaction,
                retry=None,
                field_paths=list(dict.fromkeys([*field_paths, 'id', 'owner_uid', 'sync_content_revision'])),
            )
            .to_dict()
            or {}
        )
        if (
            row.get('owner_uid') == uid
            and row.get('id') == cid
            and type(row.get('sync_content_revision')) is int
            and row['sync_content_revision'] == revision
            and not row.get('is_locked')
        ):
            rows[cid] = {**row, ACTIVE_ROW: True}
    return rows, canonical_ids, bindings.keys()
