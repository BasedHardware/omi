"""Read-only proof for the subset that needs no delegated erasure or pack rewrite."""

import hashlib
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

from google.cloud import firestore

from config import record_wal_duplicate as wal
from config.rollout_cohorts import valid_uid
from database import archive_links, audio_purge, conversation_batch_purge_jobs as batch
from database import conversation_tombstones as marks, conversations_v3 as store, go_conversation_purge as go
from database import legal_holds, merged_sources, recording_purge_queries as queries, session_audio_purge_jobs as jobs
from database.account_deletion_marker import ACCOUNT_DELETION_COLLECTION
from database.conversation_sources import names_a_document

MAX_OBJECTS = 128


class Refused(RuntimeError):
    """Only bounded reasons may be counted or displayed."""

    counts: dict[str, int] | None = None


def require(condition, reason='mismatch'):
    if not condition:
        raise Refused(reason)


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, default=str, separators=(',', ':')).encode()).hexdigest()


def owner_active(client, tx, uid):
    user = client.collection('users').document(uid)
    account = user.get(transaction=tx).to_dict()
    require(account and not account.get('deleted') and not account.get('account_deletion'), 'owner')
    require(not client.collection(ACCOUNT_DELETION_COLLECTION).document(uid).get(transaction=tx).exists, 'owner')
    legal_holds.assert_legal_hold_inactive_transaction(tx, client, uid=uid)
    return user


def simple_release(row, rid, now):
    require(store.audio_purge_due(row) and row.get('claims') == [] and row.get('recording') is True, 'not_due')
    require(
        row.get('v3_audio_purge_pending') is True and (row.get('v3_audio_purge_retry_after') or now) <= now, 'not_due'
    )
    require(not any(row.get(k) for k in wal.AUDIO_PURGE_CUSTODY_FIELDS), 'custody')
    require(
        not any(
            row.get(k)
            for k in (
                'v3_process_pending',
                'v3_backfill_process_pending',
                'v3_memory_pending',
                'send_blocked_spans',
                'record_wal_handoff_present',
                'is_locked',
                'discarded',
                'sync_live_target',
                'v3_audio_purge_attempts',
                store.AUDIO_PURGE_INTAKES_FIELD,
            )
        ),
        'intake',
    )
    require(
        not any(
            row.get(k)
            for k in (
                store.AUDIO_PURGE_DONORS_FIELD,
                store.AUDIO_PURGE_GO_SOURCES_FIELD,
                go.GO_SESSION_BINDING,
                'sync_merged_from',
                'sync_merged_into',
                'merge_job_id',
                'merge_target_job_id',
                'v3_recording_ids',
                go.UNRESOLVED_SOURCES,
            )
        )
        and not (row.get('external_data') or {}).get('merge_metadata'),
        'fanout',
    )
    spans = row.get('deleted_spans')
    require(isinstance(spans, list) and 0 < len(spans) <= 8, 'interval')
    for span in spans:
        require(isinstance(span, dict), 'interval')
        cid = span.get('conversation_id')
        require(isinstance(cid, str) and names_a_document(cid) and cid != rid, 'interval')
        require(
            isinstance(span.get('start'), datetime)
            and isinstance(span.get('end'), datetime)
            and span['start'] < span['end'] <= now,
            'interval',
        )
    return sorted({s['conversation_id'] for s in spans})


def _check_history(client, tx, user, uid, rid, cid, exclude):
    # The deleted interval is independent evidence of a former claimant even
    # when the current claims array is empty. No missing branch proves release.
    ref = user.collection('conversations').document(cid)
    intent = user.collection(marks.COLLECTION).document(cid)
    job = jobs.originals_ref(client, uid, cid)
    docs = {d.reference.path: d for d in client.get_all([ref, intent, job], transaction=tx)}
    current = docs[ref.path]
    card, mark = current.to_dict(), docs[intent.path].to_dict()
    if exclude:
        exclude(uid, [*references(cid, card or {}), *references(cid, mark or {})])
    require(mark and mark.get('recording_claimants') == [] and marks.ERASES_VOICE_SAMPLES in mark, 'history')
    require(
        not current.exists
        or (
            card.get('deleted') is True
            and not card.get('claims')
            and not card.get('sync_merged_into')
            and not card.get('sync_merged_from')
            and all(source == rid for source in card.get('v3_recording_ids') or ())
        ),
        'history',
    )
    require(
        not any(mark.get(k) for k in ('sync_merged_into', marks.ERASED_WITH, 'kept_by_merge', 'has_merged_sources')),
        'history',
    )
    require(not docs[job.path].exists, 'history')
    require(archive_links.resolve(client, uid, cid, tx) == (cid, 'deleted'), 'history')
    require(
        not audio_purge.recording_needed(
            client, uid, cid, mark, tx=tx, current=current, multiple=True, check_listings=False
        ),
        'history',
    )
    return digest([card, mark])


def references(rid, row):
    """Include stale links as well as the live custody fields in private exclusions."""
    yield rid
    for field in ('deleted_spans', 'claims'):
        values = row.get(field, [])
        require(isinstance(values, list), 'interval')
        for span in values:
            require(isinstance(span, dict) and isinstance(span.get('conversation_id'), str), 'interval')
            yield span['conversation_id']
    for field in (
        *merged_sources.LISTS,
        store.AUDIO_PURGE_DONORS_FIELD,
        store.AUDIO_PURGE_GO_SOURCES_FIELD,
        'recording_claimants',
    ):
        data = row
        for part in field.split('.'):
            data = (data or {}).get(part)
        yield from data or ()
    for field in ('sync_merged_into', marks.ERASED_WITH, 'sync_live_target'):
        yield row.get(field)


def inspect(client, tx, uid, rid, *, claimed=False, settled=False, exclude=None):
    require(valid_uid(uid) and names_a_document(rid) and uid not in ('.', '..'), 'owner')
    user = client.collection('users').document(uid)
    root_ref = user.collection('conversations').document(rid)
    intent_ref = user.collection(marks.COLLECTION).document(rid)
    pair = {doc.reference.path: doc for doc in client.get_all([root_ref, intent_ref], transaction=tx)}
    root, intent = pair[root_ref.path], pair[intent_ref.path]
    row = root.to_dict() or {}
    require(row.get('uid', uid) == uid and row.get('id', rid) == rid, 'owner')
    mark = intent.to_dict() or {}
    if exclude:
        exclude(uid, references(rid, row))
    if claimed:
        deleted_at = mark.get('deleted_at')
        if not isinstance(deleted_at, datetime):
            raise Refused('mismatch')
        require(row.get('deleted') is True and row.get('v3_audio_erased') is True)
        require(
            mark
            == {
                **marks.deletion_metadata(rid, row, deleted_at),
                **marks.scope_fields(marks.NOT_BY_PERSON),
                'recording_purge': True,
                'recording_claimants': [],
            }
        )
    else:
        require(not intent.exists and not row.get('deleted') and not row.get('v3_audio_erased'), 'prior_claim')
    if settled:
        require(row.get('v3_audio_purge_pending') is False and row.get('audio_files') == [])
        row['v3_audio_purge_pending'] = True
    cards = simple_release(row, rid, datetime.now(timezone.utc))

    # The transaction has begun and is read-only until every branch joins.
    # One history reader owns the exclusion callback. Join in proof order
    # so a missing former card cannot mask a live listing or delayed job.
    def listed(cid, released_by):
        return merged_sources.listed_by_a_living(
            client, uid, cid, cid, tx, lists=merged_sources.LISTS, released_by=released_by, first_pages=pages
        )

    def check_jobs():
        refs = [
            batch.job_ref(client, uid, rid),
            batch.erasure_job_ref(client, uid, rid),
            jobs.originals_ref(client, uid, rid),
        ]
        notice = go.notice(client, uid, rid)[0]
        docs = {d.reference.path: d for d in client.get_all([*refs, notice], transaction=tx)}
        require(not any(docs[ref.path].exists for ref in refs), 'intake')
        if docs[notice.path].exists:
            data = docs[notice.path].to_dict()
            require(settled and data.get('go_owner') == uid and data.get('conversation_id') == rid, 'go')
        require(not jobs.delayed_delete_exists(tx, client, uid, rid), 'delayed')
        require(archive_links.open_paths(uid, firestore_client=client, empty_only=True, tx=tx) == set(), 'intake')

    def read_history():
        return [_check_history(client, tx, user, uid, rid, cid, exclude) for cid in cards]

    with ThreadPoolExecutor(max_workers=8) as pages, ThreadPoolExecutor(max_workers=8) as pool:
        owner = pool.submit(owner_active, client, tx, uid)
        listings = pool.submit(listed, rid, cards)
        reverse = [pool.submit(listed, cid, ()) for cid in cards]
        dependencies = pool.submit(queries.dependencies, client, tx, uid, rid)
        jobs_check = pool.submit(check_jobs)
        prior = [pool.submit(queries.dependencies, client, tx, uid, cid) for cid in cards]
        histories = pool.submit(read_history)
        owner.result()
        require(not dependencies.result(), 'dependency')
        jobs_check.result()
        require(not listings.result(), 'listing')
        history = histories.result()
        require(not any(f.result() for f in prior), 'history')
        require(not any(result.result() for result in reverse), 'history')
    require(
        not audio_purge.recording_needed(client, uid, rid, mark, current=root, tx=tx, check_listings=False), 'claim'
    )
    # Claim and settlement rotate the generated Home feed version.
    for key in ('deleted', 'v3_audio_erased', 'audio_files', 'home_source_version'):
        row.pop(key, None)
    return digest([row, history, bool(go.workerd_url())])


def precheck(client, uid, rid, **options):
    @firestore.transactional
    def read(tx):
        return inspect(client, tx, uid, rid, **options)

    try:
        return read(client.transaction(read_only=True, max_attempts=1))
    except queries.IntakeLimit:
        raise Refused('intake_limit') from None
    except legal_holds.LegalHoldActive:
        raise Refused('hold') from None
    except (marks.SourcesUndecided, archive_links.UnresolvedRedirect):
        raise Refused('history') from None
