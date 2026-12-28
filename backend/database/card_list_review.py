"""Owner-list admission metadata. Only deletion adds membership to existing links."""

from google.api_core.exceptions import FailedPrecondition, InvalidArgument, NotFound, ResourceExhausted
from google.cloud import firestore
from google.cloud.firestore_v1 import FieldFilter
from prometheus_client import Counter

from database.recording_cuts import REVIEW_FIELDS, recording_ids as links

FIELD = 'v3_list_review'
OMITTED = Counter('omi_card_list_omissions_total', 'Cards omitted during owner list admission')
LIMIT = 80


def inherit(patch, current=None, sources=None):
    """A writer without source snapshots conservatively checks newly introduced links."""
    prior, linked = current or {}, links(patch)
    added = linked - links(prior)
    patch.pop(FIELD, None)
    if prior.get(FIELD) or any(
        (source := (sources or {}).get(key) or {}).get(FIELD)
        or (key in added and (not source or source.get('deleted') or source.get('discarded')))
        for key in linked
    ):
        patch[FIELD] = True


def _listings(coll, group):
    return coll.where(filter=FieldFilter('v3_recording_ids', 'array_contains_any', group)).select([]).stream()


def commit(run):
    """Retry with the original writes and a durable obligation if a mark cannot land."""
    try:
        try:
            return run(False)
        except FailedPrecondition:
            # A publisher may have won the gap between claim discovery and the atomic source update.
            return run(False)
    except (FailedPrecondition, InvalidArgument, NotFound, ResourceExhausted):
        return run(True)


def mark(tx, client, coll, keys):
    refs = [coll.document(key) for key in sorted(keys)[:LIMIT]]
    for doc in client.get_all(refs, transaction=tx, field_paths=['deleted', FIELD]) if refs else ():
        keys.remove(doc.id)
        row = doc.to_dict() or {}
        if doc.exists and not row.get('deleted') and not row.get(FIELD):
            tx.update(doc.reference, {FIELD: True})
    return keys


def stage(tx, client, user, cid, row, *, seen=None, writes=None, extra=(), defer=False):
    """Read recording versions before the unlocked listing. Fence new claims on those versions."""
    coll = user.collection('conversations')
    original = links(row)
    ids = original | set(extra)
    if row.get('recording'):
        ids.add(cid)
    if not ids:
        return
    observed = {snap.id: (snap, data) for snap, data in seen or ()}
    observed[cid] = None, row
    aliases, candidates = set(), set()
    while True:
        for _, data in observed.values():
            candidates.update(c['conversation_id'] for c in data.get('claims') or ())
            if data.get('recording'):
                aliases.update(data.get('sync_merged_from') or ())
                if target := data.get('sync_merged_into'):
                    ids.add(target)
        if defer or not (pending := ids - observed.keys()):
            break
        for doc in client.get_all([coll.document(key) for key in pending], field_paths=REVIEW_FIELDS):
            observed[doc.id] = doc, doc.to_dict() or {}
            if seen is not None and doc.id in original:
                seen.append(observed[doc.id])
        if pending - observed.keys():
            raise RuntimeError('incomplete source batch')
    if target := row.get('v3_claims_transferred_to'):
        candidates.add(target)
    # A card can still list a former ID after claims move to the canonical recording.
    remaining, owed = candidates - ids - {cid}, ids
    if not defer:
        ordered = sorted(ids | aliases)
        for start in range(0, len(ordered), 30):
            remaining.update(doc.id for doc in _listings(coll, ordered[start : start + 30]))
        remaining -= ids | {cid}
        mark(tx, client, coll, remaining)
        owed = set()
        patches = {ref.id: patch for ref, patch, _ in writes or ()}
        for rid, (snap, data) in observed.items():
            if rid == cid or not data.get('recording') or data.get(FIELD):
                continue
            patch = patches.setdefault(rid, {})
            patch[FIELD] = True
            options = {'option': client.write_option(last_update_time=snap.update_time)} if snap.update_time else {}
            tx.update(snap.reference, patch, **options)
        if writes is not None:
            writes[:] = [entry for entry in writes if FIELD not in entry[1]]
    if remaining or owed:
        from database import conversation_batch_purge_jobs as jobs

        fields = {}
        if remaining:
            fields['review_cards'] = firestore.ArrayUnion(sorted(remaining))
        if owed:
            fields['review_sources'] = firestore.ArrayUnion(sorted(owed))
        tx.set(jobs.job_ref(client, user.id, cid), {**jobs.arm_fields(user.id, cid), **fields}, merge=True)
        jobs.keep_review(tx, client, user.id, cid, fields)


def resume(client, user, row):
    """Publish each source before rediscovery. A full row leaves only its own obligation outstanding."""
    coll = user.collection('conversations')
    pending = set(row.get('review_sources', ()))
    cards = set(row.get('review_cards', ()))
    failed, seen = set(), set()
    while pending:
        key = pending.pop()
        seen.add(key)
        ref = coll.document(key)
        doc = ref.get(field_paths=REVIEW_FIELDS)
        data = doc.to_dict() or {}
        if data.get('recording') and not data.get(FIELD) and key != row['conversation_id']:
            try:
                ref.update({FIELD: True}, option=client.write_option(last_update_time=doc.update_time))
            except (FailedPrecondition, InvalidArgument, NotFound, ResourceExhausted):
                failed.add(key)
        if (target := data.get('sync_merged_into')) and target not in seen:
            pending.add(target)
        cards.update(c['conversation_id'] for c in data.get('claims') or ())
        for rid in [key, *(data.get('sync_merged_from') or ())]:
            cards.update(doc.id for doc in _listings(coll, [rid]))
    remaining = cards - seen - {row['conversation_id']}
    refs = [coll.document(key) for key in sorted(remaining)]
    for start in range(0, len(refs), LIMIT):
        for doc in client.get_all(refs[start : start + LIMIT], field_paths=['deleted', FIELD]):
            data = doc.to_dict() or {}
            if doc.exists and not data.get('deleted') and not data.get(FIELD):
                try:
                    doc.reference.update({FIELD: True}, option=client.write_option(last_update_time=doc.update_time))
                except NotFound:
                    pass
                except (FailedPrecondition, InvalidArgument, ResourceExhausted):
                    continue
            remaining.remove(doc.id)
    return {'review_sources': sorted(failed), 'review_cards': sorted(remaining)}
