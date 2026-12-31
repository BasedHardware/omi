"""The saver may add playback to old cards, never publish their words again."""

from datetime import datetime, timezone
import logging

from google.cloud import firestore
from prometheus_client import Counter

from config import sync_playback_audio_files
from config.policy.kill_switches import kill_switch
from database import legal_holds, record_projection_rebuild as jobs
from database._client import run_transactional
from database.batch_account_authority_schema import account_recording_policy_denies
from database.batch_pipeline_privacy import BatchPrivacyBlocked, BatchPrivacyReason, assert_batch_write_allowed
from database.conversations_v3_write_equality import same_patch
from models.playback_spans import InvalidPackedSpans, unpack_audio_file
from models.pre_pairing_quarantine import is_withheld
from utils.batch_pipeline import record_projection_rebuild as rebuild
from utils.conversations.v3 import OWNER_DELETED, planner, quiet_server

logger = logging.getLogger(__name__)
SWITCH = 'GO_SESSION_AUDIO_QUIET_LISTING_ENABLED'
CARDS = Counter('omi_go_session_audio_cards_total', 'Saved playback by card outcome', ['outcome'])
RECORDINGS = Counter('omi_go_session_audio_quiet_listings_total', 'Old recording listings by outcome', ['outcome'])
# The session stays owed: its next save reads the newer rows and lists what is missing.
RETRY = ('failed', 'changed', 'held', 'deferred')
REFUSED = ('deleted', 'transferred', 'merged', 'cut', 'withheld', 'storage_off', 'legal_hold')
BOTH = ('unchanged', 'too_large', 'invalid', 'failed', 'changed', *REFUSED, *(r.value for r in BatchPrivacyReason))
for _name in ('updated', 'unclaimed', *BOTH):
    CARDS.labels(_name)
for _name in ('applied', 'no_chunks', 'held', 'deferred', 'disabled', *BOTH):
    RECORDINGS.labels(_name)


def old_recording(row):
    if row.get('recording') is not True:
        return False
    ready = quiet_server.words_landed_at(row)
    return ready is None or datetime.now(timezone.utc) - ready > quiet_server.AFTER


class _Skip(Exception):
    """A closed reason for leaving a recording or card as it was."""


def _check(uid, cid, row):
    if not row or row.get('deleted') or row.get('discarded') or row.get(OWNER_DELETED):
        raise _Skip('deleted')
    if row.get('id', cid) != cid or row.get('owner_uid', uid) != uid or row.get('v3_claims_transferred_to'):
        raise _Skip('transferred')
    if row.get('sync_merged_into') or row.get('status') == 'merging' or row.get('merge_job_id'):
        raise _Skip('merged')
    # A recording or card its owner merely finished keeps its claims, so its sound is listed like any other.
    if row.get('deleted_spans') or row.get(planner.CUT_FIELD):
        raise _Skip('cut')
    if (
        is_withheld(row)
        or row.get('v3_audio_erased')
        or row.get('v3_audio_purge_pending')
        or row.get('record_audio_removal_pending')
    ):
        raise _Skip('withheld')
    if row.get('private_cloud_sync_enabled') is False or (row.get('data_protection_level') or 'enhanced') not in (
        'enhanced',
        'standard',
    ):
        raise _Skip('storage_off')


def _guard(client, tx, uid, owner):
    legal_holds.assert_legal_hold_inactive_transaction(tx, client, uid=uid)
    if account_recording_policy_denies(owner):
        raise _Skip('storage_off')


def _same_sound(card, sound):
    if not isinstance(card.get('audio_files'), list):
        return same_patch(card, sound)
    try:
        stored = [unpack_audio_file(f) for f in card['audio_files']]
        planned = [unpack_audio_file(f) for f in sound['audio_files']]
    except InvalidPackedSpans:
        return same_patch(card, sound)
    return same_patch({**card, 'audio_files': stored}, {**sound, 'audio_files': planned})


def _card(client, uid, rid, original, cid):
    if not isinstance(cid, str) or not cid or '/' in cid or len(cid.encode()) > 256:
        return 'invalid'
    ref = client.collection('users').document(uid).collection('conversations').document(cid)
    # This read only selects the transaction's inputs. The privacy walk rereads
    # every one, including the card and its tombstone, on every attempt.
    prior = ref.get()
    ids = (prior.to_dict() or {}).get('v3_recording_ids') or []

    @firestore.transactional
    def commit(tx):
        observed, snapshots = {}, {}
        assert_batch_write_allowed(
            client,
            tx,
            uid,
            conversation_ids=(cid, rid, *ids),
            live=True,
            snapshots=snapshots,
            live_conversations_out=observed,
        )
        _guard(client, tx, uid, snapshots['user'])
        rows = snapshots['conversations']
        card = rows[cid]
        _check(uid, cid, card)
        if observed[cid].update_time != prior.update_time:
            return 'changed'
        if not card.get('v3_derived') or planner.is_unlocked(card) or rid not in ids:
            return 'unclaimed'
        claims = {}
        for source in ids:
            row = rows[source]
            _check(uid, source, row)
            if not row.get('recording') or row.get('home_hidden'):
                return 'withheld'
            if source == rid and not _same_source(original, row):
                return 'changed'
            spans = planner.held_spans(row, cid)
            if not spans:
                return 'unclaimed'
            claims[source] = [{'start': a, 'end': b} for a, b in spans]
        sound = planner.playback({source: rows[source] for source in ids}, claims, card)
        if _same_sound(card, sound):
            return 'unchanged'
        if jobs.playback_too_large(card, sound):
            if not sync_playback_audio_files.pack_spans_enabled() and not any(
                isinstance(f.get('chunk_spans'), str) for f in card.get('audio_files') or []
            ):
                return 'too_large'
            packed = jobs.verified_packing(sound['audio_files'])
            if packed is None:
                return 'failed'
            sound['audio_files'] = packed
            if jobs.playback_too_large(card, sound):
                return 'too_large'
        tx.update(ref, sound)
        return 'updated'

    return run_transactional(client, commit, transient=True)


def _same_source(original, current):
    # Only the recording's own list changed between the save and its card commits.
    return {**original, 'audio_files': None} == {**current, 'audio_files': None}


def _outcome(operation, *args):
    try:
        return operation(*args)
    except _Skip as skipped:
        return str(skipped)
    except legal_holds.LegalHoldActive:
        return 'legal_hold'
    except BatchPrivacyBlocked as blocked:
        return blocked.reason.value
    except Exception as error:
        logger.warning('quiet playback listing failed type=%s', type(error).__name__)
        return 'failed'


def publish(client, uid, rid, row, on_listing, chunks_only):
    """Replay also repairs a card missed after a successful recording write."""

    def record():
        if not kill_switch(SWITCH) or not sync_playback_audio_files.enabled():
            return 'disabled'
        _check(uid, rid, row)
        if row.get('home_hidden'):
            return 'withheld'

        def guard(tx, current, owner):
            _guard(client, tx, uid, owner)
            _check(uid, rid, current)
            if not _same_source(row, current):
                raise _Skip('changed')

        return rebuild.project_sync_playback(
            uid, rid, recording=False, on_listing=on_listing, chunks_only=chunks_only, guard=guard
        )

    result = _outcome(record)
    RECORDINGS.labels(result).inc()
    if result not in ('applied', 'unchanged'):
        return result
    try:
        owners = dict.fromkeys(c['conversation_id'] for c in row.get('claims') or [])
    except (KeyError, TypeError):
        CARDS.labels('invalid').inc()
        return 'invalid'
    for cid in owners:
        outcome = _outcome(_card, client, uid, rid, row, cid)
        CARDS.labels(outcome).inc()
        # One card's refusal must not settle a session that another card still needs.
        if outcome not in ('updated', 'unchanged') and result not in RETRY:
            result = outcome
    return result
