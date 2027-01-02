"""One immutable WAL part per recording. A plan or pending manifest is never a receipt."""

from datetime import datetime, timedelta, timezone
import hashlib
import logging
import math
import time

from config.refactor_modes import default_on
from database.recording_part_reads import COLLECTION, deletion_markers, due_reviews
from models.sync_job_status import RECORDING_PART_PREFIX as PREFIX

logger = logging.getLogger(__name__)
REVIEW_RETRY = timedelta(hours=1)
MAX_REVIEW_RETRY = timedelta(days=1)


def _job(client, uid, handle):
    if len(handle) != len(PREFIX) + 64 or not handle.startswith(PREFIX) or '/' in handle:
        raise ValueError('invalid recording job')
    return client.collection('users').document(uid).collection(COLLECTION).document(handle)


def split(uid, handle, frames, cuts, speech):
    entry, raw, offsets, edges, decoded = frames
    cursor, parts, payloads, seen = 0, [], {}, set()
    for cut in cuts:
        cid, first, limit = cut['id'], cut['first'], cut['limit']
        if not cid or cid in seen or first != cursor or not first < limit <= len(decoded):
            raise ValueError('invalid recording cut')
        seen.add(cid)
        cursor = limit
        pcm = b''.join(decoded[first:limit])
        part = dict(
            id=cid,
            start=edges[first],
            end=edges[limit],
            frames=limit - first,
            codec=entry['codec'],
            frame_size=entry['frame_size'],
        )
        spans = speech(pcm)
        if spans:
            body = raw[offsets[first] : offsets[limit]]
            name = f'{handle}-{first}'
            digest = hashlib.sha256(body).hexdigest()
            part.update(name=name, digest=digest, path=f'raw-mobile-batch/{uid}/{name}/{digest}.bin.enc')
            payloads[cid] = body, pcm, spans
        parts.append(part)
    if cursor != len(decoded):
        raise ValueError('incomplete recording cut')
    return parts, payloads


# The owner removed audio of a conversation, or never allowed it. This holds for a merge's sources too.
AUDIO_WITHHELD = (
    'record_audio_removal_pending',
    'v3_audio_erased',
    'v3_audio_purge_pending',
    'deleted_spans',
    'uses_custom_stt',
)


class _RecordingChanged(ValueError):
    """The planned conversation set can no longer authorize the staged audio."""


def recording_window(cid, row):
    if row.get('has_merged_sources'):
        raise _RecordingChanged('unknown deleted interval')
    start, end = row['started_at'].timestamp(), row['finished_at'].timestamp()
    if not 0 < start < end:
        raise _RecordingChanged('unknown recording interval')
    return dict(id=cid, start=start, end=end)


def _touching(client, tx, uid, start, end):
    from database.missing_target_placement_reads import rows_touching

    rows = rows_touching(
        client,
        uid,
        datetime.fromtimestamp(start, timezone.utc),
        datetime.fromtimestamp(end, timezone.utc),
        transaction=tx,
    )
    if rows is None:
        raise _RecordingChanged('unbounded recording')
    return sorted(
        {
            r['id']
            for r in rows
            if not r.get('v3_derived') and r['started_at'].timestamp() < end and r['finished_at'].timestamp() > start
        }
    )


class CloudSyncOff(ValueError):
    """The account no longer lets the server keep this audio."""


def _check_account(user):
    if user.get('private_cloud_sync_enabled') is not True or user.get('data_protection_level', 'enhanced') not in (
        'enhanced',
        'standard',
    ):
        raise CloudSyncOff('cloud sync unavailable')


def _same_recording(row, context):
    external = row.get('external_data') or {}
    return (
        row.get('private_cloud_sync_enabled') is True
        and row.get('source') == context['source']
        and row.get('client_device_id') == context['device']
        and context['sid']
        in (external.get('recording_origin_id'), external.get('recording_session_id'), row.get('recording_session_id'))
    )


def _authority(client, tx, uid, context):
    from database.batch_pipeline_privacy import read_batch_owner_snapshot
    from database.late_rollover_reads import DELETION_PAGE
    from utils.batch_pipeline.late_rollover import RESTRICTED, is_closed_live

    ids = _touching(client, tx, uid, context['start'], context['end'])
    if not ids or len(ids) > 16 or ids != context.get('ids', ids):
        raise _RecordingChanged('recording changed')
    snapshots = {}
    generation = read_batch_owner_snapshot(
        client,
        tx,
        uid,
        conversation_ids=ids,
        expected_generation=context.get('generation'),
        snapshots=snapshots,
        read_budget=None,
    )
    _check_account(snapshots['user'])
    windows = []
    for cid in ids:
        row = snapshots['conversations'][cid]
        if (
            not is_closed_live(row)
            or not _same_recording(row, context)
            or any(row.get(k) for k in (*RESTRICTED, 'deleted', 'sync_merged_into', 'deleted_spans', 'uses_custom_stt'))
            or (row.get('external_data') or {}).get('merge_metadata')
        ):
            raise _RecordingChanged('unproven conversation')
        windows.append(recording_window(cid, row))
    if windows != context.get('windows', windows):
        raise _RecordingChanged('recording bounds changed')
    markers = deletion_markers(client, uid, datetime.fromtimestamp(context['start'], timezone.utc), tx)
    deleted = [recording_window(doc.id, doc.to_dict()) for doc in markers]
    if len(deleted) >= DELETION_PAGE or any(
        d['id'] in ids or d['start'] < context['end'] and d['end'] > context['start'] for d in deleted
    ):
        raise _RecordingChanged('recording erased')
    return dict(generation=generation, windows=windows, deleted=deleted)


def _merged_into(client, tx, uid, cid):
    """The living conversation that holds ``cid`` now: itself, or where merges took it. Any other state refuses."""
    from database import archive_links
    from database.conversation_tombstones import marked_as_merge
    from database.go_conversation_purge import MAX_MERGE_HOPS

    user = client.collection('users').document(uid)
    seen = set()
    while cid not in seen and len(seen) <= MAX_MERGE_HOPS:
        seen.add(cid)
        mark = user.collection('deleted_conversations').document(cid).get(transaction=tx).to_dict()
        # The owner's own deletion always wins over a redirect.
        if mark is not None and not marked_as_merge(mark):
            raise _RecordingChanged('recording erased')
        row = user.collection('conversations').document(cid).get(transaction=tx).to_dict()
        if any((row or {}).get(field) for field in AUDIO_WITHHELD):
            raise _RecordingChanged('restricted conversation')
        if row and not row.get('deleted'):
            return cid, row
        target = (row or {}).get('sync_merged_into') or (mark or {}).get('sync_merged_into')
        if not target:
            # A manual merge removes the source row. Only its settled job names the destination.
            try:
                target = archive_links.manual_target(client, uid, cid, tx, sure=True)
            except archive_links.UnresolvedRedirect:
                target = None
        if not isinstance(target, str) or not target or '/' in target:
            raise _RecordingChanged('recording erased')
        cid = target
    raise _RecordingChanged('unresolved merge')


def _merged_authority(client, tx, uid, context):
    """Ownership of an already stored receipt after a merge moved or widened some of its conversations.

    The objects keep their original links, and a delete of the destination erases them too. So every destination must
    be alive and readable, and no deletion may touch the receipt's time.
    """
    from database.batch_pipeline_privacy import read_batch_owner_snapshot
    from database.conversation_tombstones import marked_as_merge
    from database.late_rollover_reads import DELETION_PAGE

    targets, merged = set(), False
    for cid in context['ids']:
        target, row = _merged_into(client, tx, uid, cid)
        targets.add(target)
        joined = bool(row.get('sync_merged_from') or (row.get('external_data') or {}).get('merge_metadata'))
        merged = merged or target != cid or joined
        if target == cid and not (
            _same_recording(row, context) and (joined or recording_window(cid, row) in context['windows'])
        ):
            raise _RecordingChanged('unproven conversation')
    if not merged:
        raise _RecordingChanged('recording changed')
    snapshots = {}
    read_batch_owner_snapshot(
        client,
        tx,
        uid,
        conversation_ids=targets,
        expected_generation=context['generation'],
        snapshots=snapshots,
        read_budget=None,
    )
    _check_account(snapshots['user'])
    for target in targets:
        row = snapshots['conversations'][target]
        if row.get('private_cloud_sync_enabled') is False or row.get('discarded') or row.get('is_locked'):
            raise _RecordingChanged('restricted conversation')
    markers = deletion_markers(client, uid, datetime.fromtimestamp(context['start'], timezone.utc), tx)
    if len(markers) >= DELETION_PAGE:
        raise _RecordingChanged('recording erased')
    for marker in markers:
        mark = marker.to_dict()
        if marked_as_merge(mark):
            continue
        try:
            deleted = recording_window(marker.id, mark)
        except (KeyError, AttributeError):
            raise _RecordingChanged('unknown deleted interval') from None
        if deleted['start'] < context['end'] and deleted['end'] > context['start']:
            raise _RecordingChanged('recording erased')


def _stored_authority(client, tx, uid, context):
    from database.batch_pipeline_privacy import BatchPrivacyBlocked, BatchPrivacyReason

    try:
        _authority(client, tx, uid, context)
    except (_RecordingChanged, KeyError, AttributeError):  # the last two: a merge's mark without an interval
        _merged_authority(client, tx, uid, context)
    except BatchPrivacyBlocked as error:
        # The strict walk cannot tell a merge's mark from the owner's deletion. Every other refusal stands.
        if error.reason is not BatchPrivacyReason.CONVERSATION_DELETED:
            raise
        _merged_authority(client, tx, uid, context)


def persist(parts, payloads, prepare, write, commit):
    prepare()
    for part in parts:
        if 'path' in part:
            raw = payloads[part['id']][0]
            if write(part, raw) != raw:
                raise ValueError('recording readback differs')
    commit()


def disposition(handle, parts):
    states = ['original_stored' if 'path' in p else 'silent' for p in parts]
    return dict(
        job_id=handle,
        status='processing',
        total_files=1,
        total_segments=len(parts),
        poll_after_ms=30000,
        reason_code='silent' if 'silent' in states else 'original_stored',
        parts=states,
    )


def take(store, uid, cid, sid, source, device, clock, content_id, paths):
    from database._client import run_in_transaction
    from database.batch_pipeline_privacy import BatchPrivacyBlocked
    from database.legal_holds import external_write_fence
    from utils.batch_pipeline import go_session, record_wal_handoff
    from utils.batch_pipeline.recording_coverage import phone_clock_ahead
    from utils.other.recording_part_storage import store_recording_part
    from utils.stt.local_vad import offline_pcm_speech_segments

    ahead = phone_clock_ahead(clock)
    if not sid or not device or ahead is None or not abs(ahead) <= 1:
        raise ValueError('untrusted clock')
    entry, raw, offsets, phone_edges, decoded = record_wal_handoff.recording_frames(uid, content_id, paths)
    # Use server time for the query, deletion fences, cuts and stored part bounds.
    edges = [edge - ahead for edge in phone_edges]
    frames = entry, raw, offsets, edges, decoded
    client = store.client
    start, end = edges[0], edges[-1]
    if end > clock[1] + 1:
        raise ValueError('future recording')
    context = dict(start=start, end=end, device=device, source=source, sid=sid)
    authority = run_in_transaction(client, lambda tx: _authority(client, tx, uid, context))
    ids = [window['id'] for window in authority['windows']]
    if cid not in ids:
        raise ValueError('unbound recording')
    context.update(ids=ids, generation=authority['generation'], windows=authority['windows'])
    offer = dict(edges=edges, windows=authority['windows'], deleted=authority['deleted'], trusted=True)
    plan = go_session.recording_offer(uid, offer)
    handle = PREFIX + hashlib.sha256(f'{uid}:{content_id}'.encode()).hexdigest()
    ref = _job(client, uid, handle)
    parts, payloads = split(uid, handle, frames, plan['cuts'], offline_pcm_speech_segments)
    manifest = dict(parts=parts, context=context, owner=uid)
    # Only a duplicate at admission is eligible for short retention. A gap
    # later filled with words stays on the ordinary playback/deletion path.
    proof = {}
    for part in parts:
        if 'path' in part:
            try:
                if not coverage(store, uid, part):
                    proof[part['id']] = datetime.now(timezone.utc)
            except Exception:
                continue  # uncertain coverage can never shorten retention

    def checked(tx, state=None, part=None, raw=None):
        with external_write_fence(uid, firestore_client=client, transaction=tx):
            if _authority(client, tx, uid, context) != authority:
                raise _RecordingChanged('recording changed')
            old = ref.get(transaction=tx).to_dict()
            if old and (
                old.get('expired')
                or old.get('state') not in ('pending', 'stored')
                or any(old.get(k) != v for k, v in manifest.items())
            ):
                raise ValueError('recording withdrawn')
            if state == 'pending' and not old:
                tx.create(ref, {**manifest, 'state': 'pending'})
            elif state == 'stored' and old and old['state'] == 'pending':
                fields = dict(state='stored', proof=proof, covered_ids=sorted(proof))
                if proof:
                    fields['review_at'] = min(proof.values()) + timedelta(days=7)
                tx.update(ref, fields)
            elif not old:
                raise ValueError('missing intent')
            if part is not None:
                return store_recording_part(uid, part, raw)

    verified = {}

    def write(part, raw):
        # The already committed intent survives a lost provider reply. Keep the
        # owner and deletion reads locked through this create-only write.
        from google.cloud import firestore

        body = firestore.transactional(checked)(client.transaction(max_attempts=1), None, part, raw)
        verified[part['id']] = hashlib.sha256(body).hexdigest()
        return body

    def commit():
        readback = [
            dict(
                id=p['id'],
                frames=p['frames'],
                silent='path' not in p,
                original=p.get('digest', ''),
                stored=verified.get(p['id'], ''),
            )
            for p in parts
        ]
        confirmed = go_session.recording_offer(uid, dict(offer, readback=readback))
        if confirmed['cuts'] != plan['cuts'] or confirmed['parts'] != disposition(handle, parts)['parts']:
            raise ValueError('plan changed')
        run_in_transaction(client, checked, 'stored')

    try:
        persist(parts, payloads, lambda: run_in_transaction(client, checked, 'pending'), write, commit)
    except (_RecordingChanged, BatchPrivacyBlocked):
        # Under the owner gate, withdraw only this pending intent. A concurrent
        # replay may already own a stored receipt for the same content.
        from database import legal_holds

        with legal_holds.destructive_operation_gate(uid, kind=legal_holds.AUDIO_GATE_KIND, firestore_client=client):
            old = ref.get().to_dict()
            if old and old['state'] == 'pending' and all(old.get(k) == v for k, v in manifest.items()):
                ref.update(dict(state='cancelled'))
                for part in parts:
                    if 'path' in part:
                        remove(uid, part, client)
        raise
    return disposition(handle, parts), plan['transcribe'], parts, payloads


def status(uid, handle):
    """The stored receipt, or None once its audio or its owner's permission is gone."""
    from google.api_core.exceptions import NotFound
    from database._client import get_firestore_client, run_in_transaction
    from utils.other.recording_part_storage import read_recording_part

    client = get_firestore_client()
    ref = _job(client, uid, handle)
    row = ref.get().to_dict()
    if not row or row['state'] != 'stored' or row.get('expired'):
        return None

    def verify(tx):
        current = ref.get(transaction=tx).to_dict()
        if not current or current['state'] != 'stored' or current.get('expired') or current['parts'] != row['parts']:
            return None
        _stored_authority(client, tx, uid, row['context'])
        return disposition(handle, row['parts'])

    try:
        run_in_transaction(client, lambda tx: _stored_authority(client, tx, uid, row['context']))
        for part in row['parts']:
            if 'path' in part:
                read_recording_part(uid, part)
        return run_in_transaction(client, verify)
    except (_RecordingChanged, CloudSyncOff, NotFound):
        return None


def remove(uid, part, client):
    from google.api_core.exceptions import NotFound
    from database.audio_purge import delete_generation
    from database.archive_links import final_ids
    from database import legal_holds
    import json
    from utils.other.storage import get_private_cloud_sync_bucket

    if not part['path'].startswith(f'raw-mobile-batch/{uid}/'):
        raise ValueError('wrong recording owner')
    blob = get_private_cloud_sync_bucket().blob(part['path'])
    try:
        blob.reload(timeout=10, retry=None)
        metadata = blob.metadata or {}
        cid = part['id']
        if (
            metadata.get('sha256') != part['digest']
            or metadata.get('conversation_id') != cid
            or json.loads(metadata.get('conversation_ids', '[]')) != [cid]
            or final_ids(metadata) != {cid}
            or metadata.get('final_conversation_ids_uncertain')
        ):
            raise ValueError('wrong recording generation')
        legal_holds.assert_destructive_gate_still_ours(uid, legal_holds.AUDIO_GATE_KIND, firestore_client=client)
        delete_generation(blob)
    except NotFound:
        pass


def cancel(uid, handle):
    """Called under the owner cancellation gate, even after the admission switch is off."""
    from database._client import get_firestore_client

    client = get_firestore_client()
    ref = _job(client, uid, handle)
    row = ref.get().to_dict()
    if not row:
        return dict(job_id=handle, outcome='not_found')
    from google.cloud import firestore

    ref.update(dict(state='cancelled', review_at=firestore.DELETE_FIELD))
    for part in row['parts']:
        if 'path' in part:
            remove(uid, part, client)
    return dict(job_id=handle, outcome='cancelled', erasure='complete')


def coverage(store, uid, part):
    """Only committed source runs count. A conversation envelope can contain holes."""
    from utils.batch_pipeline.recording_coverage import uncovered

    return uncovered(part['start'], part['end'], held_spans(store, uid, part) or [], minimum=0)


def held_spans(store, uid, part, deadline=None):
    """When finished units have sound near this part. None: the conversation has no units, so time proves nothing."""
    from utils.batch_pipeline.recording_coverage import touching_units, sound_spans

    units = store.run_read_only(lambda tx: touching_units(tx, uid, part['id'], part['start'], part['end']))
    return None if units is None else sound_spans(store, units, deadline or time.monotonic() + 10, {})


def reserve(client, uid, handle, seconds):
    """Conservative whole-cent per started second, including both daily and catch-up ceilings."""
    from database._client import run_in_transaction

    ref = client.collection('recording_part_budget').document('catchup')
    job = _job(client, uid, handle)

    def debit(tx):
        today = datetime.now(timezone.utc).date().isoformat()
        current = job.get(transaction=tx).to_dict()
        if not current or current['state'] != 'stored' or current.get('reserved'):
            return False
        row = ref.get(transaction=tx).to_dict() or {}
        daily = row.get('daily', 0) if row.get('date') == today else 0
        total = row.get('total', 0)
        if not 0 < seconds <= min(2000 - daily, 10000 - total):
            return False
        tx.set(ref, dict(date=today, daily=daily + seconds, total=total + seconds))
        tx.update(job, dict(reserved=True))
        return True

    return run_in_transaction(client, debit)


def transcription_gaps(store, uid, part, source, device):
    from utils.batch_pipeline import go_session
    from utils.batch_pipeline.recording_coverage import uncovered, word_spans

    row = (
        store.client.collection('users').document(uid).collection('conversations').document(part['id']).get().to_dict()
    )
    pieces = go_session.pieces(uid, part['id'], source, device, part['start'], part['end'])
    if pieces is None or not row:
        raise ValueError('unknown transcription coverage')
    # Exclude even unfinished Go work. No new recognizer may compete with it.
    spans = word_spans(uid, row) + [(piece['start'], piece['end']) for piece in pieces]
    return [hole for a, b in coverage(store, uid, part) for hole in uncovered(a, b, spans, minimum=0)]


def speech_cuts(store, uid, parts, payloads, source, device):
    cuts = []
    for part in parts:
        if 'path' not in part:
            continue
        _, pcm, spans = payloads[part['id']]
        for left, right in transcription_gaps(store, uid, part, source, device):
            for span in spans:
                start = max(left, part['start'] + span['start'])
                end = min(right, part['start'] + span['end'])
                if end - start > 10:
                    first = math.ceil((start - part['start']) * 16000)
                    limit = math.floor((end - part['start']) * 16000)
                    if limit - first > 160000:
                        cuts.append((start, pcm[first * 2 : limit * 2]))
    return cuts


def review(parts, proof, now, covered, erase):
    """A lost proof resets the seven-day clock. A missing end never authorizes deletion."""
    remaining = {}
    for part in parts:
        if 'path' not in part or not covered(part):
            continue
        key = part['id']
        since = proof.get(key, now)
        if now - since >= timedelta(days=7):
            if covered(part):
                erase(part)
        else:
            remaining[key] = since
    return remaining


def _review_row(client, store, snapshot, now, expired):
    from config.conversations_v3 import released_audio_purge_paused
    from database import legal_holds
    from google.cloud import firestore

    uid = snapshot.reference.parent.parent.id
    with legal_holds.destructive_operation_gate(uid, kind=legal_holds.AUDIO_GATE_KIND, firestore_client=client):
        row = snapshot.reference.get().to_dict()
        if not row or row['state'] != 'stored':
            return
        expired.update(row.get('expired', []))

        def erase(part):
            if released_audio_purge_paused():
                raise ValueError('audio purge paused')
            remove(uid, part, client)
            expired.add(part['id'])

        pending = [p for p in row['parts'] if p['id'] in row['covered_ids'] and p['id'] not in expired]
        proof = review(pending, row.get('proof', {}), now, lambda p: not coverage(store, uid, p), erase)
        due = now + REVIEW_RETRY if any(p['id'] not in expired for p in pending) else firestore.DELETE_FIELD
        snapshot.reference.update(
            dict(proof=proof, expired=sorted(expired), review_at=due, review_failures=firestore.DELETE_FIELD)
        )


def _defer_review(client, ref, now, expired):
    """Move a row that could not be reviewed out of the way. It keeps its audio and its proof.

    ``expired`` names parts erased before the failure. Record them, or a poll would promise audio that is gone.
    """
    from database._client import run_in_transaction

    def write(tx):
        row = ref.get(transaction=tx).to_dict()
        if not row or row.get('state') != 'stored' or row.get('review_at') is None:
            return  # cancelled or settled meanwhile
        failures = int(row.get('review_failures') or 0) + 1
        delay = min(REVIEW_RETRY * 2 ** min(failures - 1, 5), MAX_REVIEW_RETRY)
        fields: dict[str, object] = dict(review_at=now + delay, review_failures=failures)
        if expired:
            fields['expired'] = sorted(expired.union(row.get('expired', [])))
        tx.update(ref, fields)

    run_in_transaction(client, write)


def sweep(client=None, now=None):
    from config.conversations_v3 import released_audio_purge_paused
    from database import legal_holds
    from database.batch_pipeline_store import FirestoreStore
    from utils.sync.stage import current_stage

    if not default_on('SYNC_PART_CUSTODY') or released_audio_purge_paused():
        return
    client = legal_holds.account_deletion_firestore_client(firestore_client=client)
    now = now or datetime.now(timezone.utc)
    store = FirestoreStore(f'batch_pipeline_{current_stage()}', firestore_client=client)
    for snapshot in due_reviews(client, now):
        if released_audio_purge_paused():
            return
        expired = set()
        try:
            _review_row(client, store, snapshot, now, expired)
        except Exception as error:
            # One unreadable or held row must not keep the audio of every row behind it.
            logger.warning('event=recording_part_review outcome=deferred error_type=%s', type(error).__name__)
            try:
                _defer_review(client, snapshot.reference, now, expired)
            except Exception as failure:
                logger.warning('event=recording_part_review outcome=not_deferred error_type=%s', type(failure).__name__)
