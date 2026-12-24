#!/usr/bin/env python3
"""Clear false transcription failures from recordings whose only audio Go transcribed (SCA-10783).

Their words were saved, but finalization asked for a live audio registration that could not exist and
dead-lettered. v3 then closed every card built from the recording as a failed transcription. The
finalization job stays dead-lettered as history: a finished recording row owes nothing a rerun would do.

One transaction per recording clears the row's failure, resolves its attention item, and hands each card that
has no notes to the ordinary v3 sweep, which finishes it exactly like a first finish: full notes, a short task
call, or no model call under the task word minimum. Cards never delivered before then run their ordinary derived
effects once. It writes no transcript, title, audio, sync or privacy field.

A recording with no card to release is left alone, with its failure and its Retry: no v3 sweep would write its notes.

Firestore cannot prove that Go finished an upload, so ``--go-done`` lists the settled ones from SQL, one
``uid,conversation_id,session_id,revision`` line each. A row whose published revision differs is left.

Dry run by default; prints totals only, and reads transcripts just to count words. ``--apply`` needs a private log
outside any repository, written before each commit; ``--undo LOG`` puts back every field that nothing changed
since. Create the ``--stop-file`` to stop a run before its next recording. Repaired rows no longer match, so a
run can be repeated.
"""

import argparse
import csv
import json
import logging
import os
import sys
from collections import Counter
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from google.cloud import firestore

from config import historical_tier
from database import home_feed, legal_holds, processing_attention, redis_db
from database._client import get_firestore_client
from database.batch_pipeline_privacy import BatchPrivacyBlocked, assert_batch_write_allowed
from database.conversation_epoch import EpochWriter, bump_conversation_epochs
from database.conversation_finalization_jobs import FINALIZATION_JOBS_COLLECTION
from database.conversations_v3 import user_conversations
from database.firestore_index_registry import FINALIZATION_BYOK_ABANDONED_WINDOW_QUERY
from database.conversations_v3_row_codec import decode_row
from database.go_conversation_purge import GO_SESSION_BINDING
from models.finalization_owner import python_owns_finalization
from models.pre_pairing_quarantine import is_pre_pairing_quarantined
from models.users import WebhookType
from utils.apps import get_available_apps
from utils.conversations.finalizer import _go_holds_only_audio  # pyright: ignore[reportPrivateUsage] -- the fix's rule
from utils.conversations.task_export_age import conversation_ended_at, too_old_to_auto_export
from utils.conversations.v3 import backfill, policy
from utils.conversations.v3.word_floor import MIN_HOME_WORDS, MIN_TASK_WORDS, text_word_count

FAILURE_CODE = 'processing_failed'
GO_NOT_CHECKED = 'NOT CHECKED: no --go-done list, so Go may still be adding words to some of these recordings'
PAGE = 200
# One transaction reads and may write every card; far above any recording seen, far below Firestore's limit.
MAX_CARDS = 200
# Planning size of the calls beside full notes (memories, goals, folder), on the same model and price card.
SIDE_CALL_TOKENS = {'in': 8000, 'out': 1000}


def protected(row):
    """Why a recording or card must stay exactly as it is (None: it may be repaired)."""
    if not row or row.get('deleted') or row.get('is_deleted'):
        return 'deleted'
    if row.get('sync_merged_into') or row.get('status') == 'merging':
        return 'merged'
    if row.get('discarded'):
        return 'discarded'
    if row.get('is_locked'):
        return 'locked'
    if row.get('data_protection_level') == 'private':
        return 'private'
    if row.get('backfilled') or historical_tier.is_historical(row) or is_pre_pairing_quarantined(row):
        return 'historical'
    if not python_owns_finalization(row):
        return 'other_owner'
    return None


def recording_skip(row, job_id, job):
    if reason := protected(row):
        return reason
    if row.get('finalization_job_id') != job_id or row.get('finalization_revision') != job.get('finalization_revision'):
        return 'other_job'
    if not (row.get('has_content') and _go_holds_only_audio(row)):
        return 'other_shape'
    if row.get('finalization_status') != 'dead_letter':
        return 'already_repaired'
    # Clearing the dead letter must leave no other transcription failure on the row.
    if row.get('status') != 'completed':
        return 'not_completed'
    # Go marks the row pending in the same write that adds words; the builder has not placed them yet.
    if row.get('v3_pending'):
        return 'words_landing'
    return None


def releasable(row):
    """Another failed recording this script can also repair, so a card may wait for it."""
    return not protected(row) and row.get('finalization_status') == 'dead_letter' and _go_holds_only_audio(row)


def privacy_refusal(tx, client, uid, ids=()):
    """The batch lane's own write fence, read live in this transaction (None: writes are allowed).

    It covers a deleted, missing, migrating or private account, a blocked or purging privacy record, cloud sync
    turned off, and each id's deletion tombstone. It writes nothing.
    """
    try:
        assert_batch_write_allowed(client, tx, uid, conversation_ids=ids, live=True, allow_token_mint=False)
    except BatchPrivacyBlocked as error:
        return error.reason.value
    return None


def go_done(proof, uid, rid, row):
    """Go settled every piece of this session, and the row shows the revision that settled it."""
    return proof.get((uid, rid)) == (row.get(GO_SESSION_BINDING), row.get('sync_batch_session_revision'))


def card_patch(card):
    cleared = {'v3_process_failed': False, 'v3_process_failure_reason': None, 'summary_retryable': False}
    if card.get('v3_notes_written') or card.get('v3_unopened'):
        return {**cleared, 'tile_state': 'done'}
    return {
        **cleared,
        'tile_state': 'writing',
        'v3_process_pending': True,
        'v3_process_attempts': 0,
        'v3_process_retry_after': None,
    }


def _data(snapshot):
    return (snapshot.to_dict() or {}) if snapshot.exists else {}


def repair_in_transaction(tx, client, job_ref, now, apply, proof=None, record=None):
    """Returns ``(outcome, totals, cards)``, the cards being the ones to release, by id.

    Every check is made on this transaction's own reads. ``record`` durably logs the planned change first.
    """
    job = _data(job_ref.get(transaction=tx))
    uid, rid = job.get('uid'), job.get('conversation_id')
    if job.get('status') != 'dead_letter' or job.get('last_failure_code') != FAILURE_CODE or not (uid and rid):
        return 'skipped_job_changed', Counter(), {}
    rows = user_conversations(client, uid)
    row = _data(rows.document(rid).get(transaction=tx))
    reason = recording_skip(row, job_ref.id, job)
    if not reason and proof is not None and not go_done(proof, uid, rid, row):
        reason = 'go_not_done'
    if reason:
        return 'skipped_' + reason, Counter(), {}
    if reason := privacy_refusal(tx, client, uid, [rid]):
        return 'skipped_' + reason, Counter(), {}
    hold = client.collection(legal_holds.LEGAL_HOLDS_COLLECTION).document(uid).get(transaction=tx)
    if (legal_holds.validate_legal_hold_snapshot(hold) or {}).get('active'):
        return 'skipped_legal_hold', Counter(), {}

    claimed = sorted({c['conversation_id'] for c in row.get('claims') or [] if c.get('conversation_id')})
    if len(claimed) > MAX_CARDS:
        return 'skipped_too_many_cards', Counter(), {}
    snapshots = {cid: rows.document(cid).get(transaction=tx) for cid in claimed}
    failed = {
        cid: card
        for cid, snapshot in snapshots.items()
        if (card := _data(snapshot)).get('v3_derived')
        and card.get('v3_process_failed')
        and card.get('v3_process_failure_reason') == 'transcription'
    }
    others = {r for card in failed.values() for r in card.get('v3_recording_ids') or []} - {rid}
    sources = {r: _data(rows.document(r).get(transaction=tx)) for r in sorted(others)}
    tombstones = client.collection('users').document(uid).collection('deleted_conversations')
    deleted = {cid for cid in failed if tombstones.document(cid).get(transaction=tx).exists}

    totals, patches, waiting = Counter(), {}, 0
    for cid, card in failed.items():
        still_failed = [
            sources[r]
            for r in card.get('v3_recording_ids') or []
            if r != rid and policy.transcription_failed(sources[r])
        ]
        if reason := 'deleted' if cid in deleted else protected(card):
            totals['cards_left_' + reason] += 1
        elif still_failed:
            totals['cards_left_other_recording_failed'] += 1
            waiting += all(map(releasable, still_failed))
        else:
            patches[cid] = card_patch(card)
            totals.update(home_totals(card, {**card, **patches[cid]}))
    if not patches and not waiting:
        # Nothing would write this recording's notes, so its failure and its Retry must stay. Without the
        # recording marker the row is itself the conversation: its owner was not on v3 at capture.
        totals['no_cards_on_v3' if row.get('recording') else 'no_cards_not_on_v3'] += 1
        return 'skipped_no_cards', totals, {}
    user = f'users/{uid}'
    item_path = f'{user}/processing_attention_items/{processing_attention.item_id(rid, row)}'
    item = _data(client.document(item_path).get(transaction=tx))
    totals['attention_items'] += bool(item.get('active'))

    changes = [(f'{user}/conversations/{rid}', row, {'finalization_status': 'completed', 'summary_retryable': False})]
    changes += [(f'{user}/conversations/{cid}', failed[cid], patch) for cid, patch in patches.items()]
    if item.get('active'):
        changes.append((item_path, item, {'active': False, 'resolved_at': now}))
    if apply:
        if record is not None:
            record(uid, changes)
        for path, _, patch in changes:
            tx.update(client.document(path), patch)
    return 'repaired' if apply else 'would_repair', totals, {cid: snapshots[cid] for cid in patches}


def home_totals(before, after):
    shown, still = home_feed.is_home_visible(before), home_feed.is_home_visible(after)
    return Counter(
        cards=1,
        cards_on_home=shown,
        cards_hidden=not shown,
        cards_appearing_on_home=still and not shown,
        cards_leaving_home=shown and not still,
    )


@lru_cache(maxsize=None)
def deliveries(uid):
    """(developer webhook on, enabled apps that receive new conversations)."""
    kind = WebhookType.memory_created
    webhook = bool(redis_db.user_webhook_status_db(uid, kind) and redis_db.get_user_webhook_db(uid, kind))
    apps = get_available_apps(uid, enabled_only=True)
    return webhook, any(
        app.triggers_on_conversation_creation() and app.external_integration and app.external_integration.webhook_url
        for app in apps
    )


def forecast(uid, snapshot, *, webhook, apps, now):
    """What the ordinary summary pass will do with one released card: service._process, then process_conversation.

    Effects are upper bounds: relevance, owner speech and content gates can still withhold them.
    """
    raw = _data(snapshot)
    if not card_patch(raw).get('v3_process_pending'):
        unopened = not raw.get('v3_notes_written')
        return Counter({'cards_waiting_for_first_open' if unopened else 'cards_notes_already_written': 1})
    card = decode_row(uid, snapshot) or raw
    words = sum(text_word_count(s.get('text') or '') for s in card.get('transcript_segments') or [])
    manual = policy.manual_intent(card)
    if card.get('kind') in {'media', 'background'} or (words < MIN_TASK_WORDS and not manual):
        return Counter(cards_finished_without_model=1)
    full = manual or words >= MIN_HOME_WORDS
    shown = home_feed.is_home_visible(card)
    created = {**card, 'v3_notes_written': True, 'v3_process_failed': False, 'status': 'completed'}
    if not full:
        size, extra = backfill.SHORT_TASKS_TOKENS, 0.0
    else:
        size, extra = backfill.NOTES_TOKENS, tokens_usd(SIDE_CALL_TOKENS['in'], SIDE_CALL_TOKENS['out'])
    usd = tokens_usd(size['in'] + words * backfill.TOKENS_PER_WORD, size['out'])
    if full and words >= backfill.AGENT_MIN_WORDS:
        usd = backfill.AGENT_MAX_USD
    return Counter(
        cards_full_notes_to_write=full,
        cards_short_task_call=not full,
        home_cards_failed_to_notes=shown and full,
        cards_developer_webhook=webhook,
        cards_app_integrations=apps and policy.created_eligible(created),
        cards_may_write_memories=full,
        # Tasks are the only source of a push: silent, it sets a reminder on the phone or syncs Apple Reminders.
        cards_may_create_tasks=not too_old_to_auto_export(conversation_ended_at(card), now),
        estimated_micro_usd=round((usd + extra) * 1_000_000),
    )


def tokens_usd(tokens_in, tokens_out):
    return (tokens_in * backfill.INPUT_USD_PER_MILLION + tokens_out * backfill.OUTPUT_USD_PER_MILLION) / 1e6


def repair(client, job_snapshot, *, apply, proof=None, record=None):
    job = job_snapshot.to_dict() or {}

    @firestore.transactional
    def commit(tx):
        now = datetime.now(timezone.utc)
        return repair_in_transaction(tx, client, job_snapshot.reference, now, apply, proof, record)

    if not apply:
        outcome, totals, cards = commit(client.transaction(read_only=True))
        if cards:
            webhook, apps = deliveries(job['uid'])
            for snapshot in cards.values():
                now = datetime.now(timezone.utc)
                totals.update(forecast(job['uid'], snapshot, webhook=webhook, apps=apps, now=now))
        return outcome, totals
    with bump_conversation_epochs(job.get('uid'), [job.get('conversation_id')], writer=EpochWriter.TERMINAL_REPAIR):
        outcome, totals, _ = commit(client.transaction())
    return outcome, totals


def dead_letters(client, since, until):
    """Dead-lettered jobs with this failure code, oldest first."""
    query = FINALIZATION_BYOK_ABANDONED_WINDOW_QUERY.build(
        client.collection(FINALIZATION_JOBS_COLLECTION),
        {'status': 'dead_letter', 'failure_code': FAILURE_CODE, 'after': since, 'before': until},
        field_filter_factory=firestore.FieldFilter,
    ).order_by('terminal_at')
    page = query.limit(PAGE)
    while True:
        snapshots = list(page.stream())
        yield from snapshots
        if len(snapshots) < PAGE:
            return
        page = query.start_after(snapshots[-1]).limit(PAGE)


def run(client, *, since, until, limit, apply, proof=None, record=None, stop_file=None):
    if apply and proof is None:
        raise ValueError('a repair needs the list of settled Go sessions')
    outcomes, totals, people = Counter(), Counter(), set()
    done, stopped = 'repaired' if apply else 'would_repair', None
    for snapshot in dead_letters(client, since, until):
        if outcomes[done] >= limit:
            stopped = 'limit'
            break
        if stop_file and Path(stop_file).exists():
            stopped = 'stop_file'
            break
        try:
            outcome, counts = repair(client, snapshot, apply=apply, proof=proof, record=record)
        except Exception as error:  # One bad row must not hide the totals of the rest.
            outcome, counts = 'error_' + type(error).__name__, Counter()
        outcomes[outcome] += 1
        totals.update(counts)
        if outcome == done:
            people.add((snapshot.to_dict() or {}).get('uid'))
    micro_usd = totals.pop('estimated_micro_usd', 0)
    return {
        'apply': apply,
        'go_done': 'checked' if proof is not None else GO_NOT_CHECKED,
        'stopped_by': stopped,
        'recordings': dict(sorted(outcomes.items())),
        'people': len(people),
        **({} if apply else {'estimated_usd': round(micro_usd / 1e6, 4)}),
        **{key: int(value) for key, value in totals.items()},
    }


# The write log: one JSON line per attempted commit, with each changed field before and after.
def _stored(value):
    return {'at': value.isoformat()} if isinstance(value, datetime) else {'value': value}


def _loaded(entry):
    return datetime.fromisoformat(entry['at']) if 'at' in entry else entry['value']


def open_log(path):
    """A new private file outside every repository."""
    path = Path(path).resolve()
    if any((parent / '.git').exists() for parent in path.parents):
        raise ValueError('the log must be outside any repository')
    return os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), 'w')


def recorder(log):
    def record(uid, changes):
        docs = [
            {
                'path': path,
                'before': {field: _stored(before[field]) if field in before else None for field in patch},
                'after': {field: _stored(value) for field, value in patch.items()},
            }
            for path, before, patch in changes
        ]
        log.write(json.dumps({'uid': uid, 'docs': docs}) + '\n')
        log.flush()
        os.fsync(log.fileno())

    return record


def undo_in_transaction(tx, client, uid, docs):
    """Put back each document whose repaired fields all still hold what the repair wrote."""
    if privacy_refusal(tx, client, uid):
        return Counter(documents_left=len(docs))
    refs = [client.document(doc['path']) for doc in docs]
    current = [_data(ref.get(transaction=tx)) for ref in refs]
    totals = Counter()
    for ref, row, doc in zip(refs, current, docs):
        if any(field not in row or row[field] != _loaded(entry) for field, entry in doc['after'].items()):
            totals['documents_left'] += 1
            continue
        before = {f: firestore.DELETE_FIELD if entry is None else _loaded(entry) for f, entry in doc['before'].items()}
        tx.update(ref, before)
        totals['documents_restored'] += 1
    return totals


def undo(client, lines, *, apply):
    totals = Counter()
    for line in lines:
        entry = json.loads(line)
        if not apply:
            totals['documents_logged'] += len(entry['docs'])
            continue
        ids = [doc['path'].rsplit('/', 1)[-1] for doc in entry['docs']]

        @firestore.transactional
        def commit(tx, entry=entry):
            return undo_in_transaction(tx, client, entry['uid'], entry['docs'])

        with bump_conversation_epochs(entry['uid'], ids, writer=EpochWriter.TERMINAL_REPAIR):
            totals.update(commit(client.transaction()))
    return {'undo': True, 'apply': apply, **totals}


def read_proof(path):
    with open(path, newline='') as source:
        return {(uid, rid): (session, int(revision)) for uid, rid, session, revision in csv.reader(source)}


def instant(value):
    parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if parsed.tzinfo is None:
        raise argparse.ArgumentTypeError('time needs an offset, for example 2026-12-23T06:00:00Z')
    return parsed


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--since', type=instant, help='earliest dead-letter time')
    parser.add_argument('--until', type=instant, help='latest dead-letter time (default: now)')
    parser.add_argument('--limit', type=int, help='stop after this many recordings')
    parser.add_argument('--go-done', help='CSV of settled Go sessions; required with --apply')
    parser.add_argument('--log', help='new private file for the write log; required with --apply')
    parser.add_argument('--stop-file', help='stop while this file exists; required with --apply')
    parser.add_argument('--undo', metavar='LOG', help='put back what this log recorded')
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args(argv)
    if not args.undo and (args.since is None or args.limit is None or args.limit < 1):
        parser.error('--since and a positive --limit are required')
    if args.apply and not args.undo and not (args.go_done and args.log and args.stop_file):
        parser.error('--apply needs --go-done, --log and --stop-file')
    logging.disable(logging.CRITICAL)  # Library logs can carry identifiers; only totals are printed.
    client = get_firestore_client()
    if args.undo:
        report = undo(client, Path(args.undo).read_text().splitlines(), apply=args.apply)
        print(json.dumps(report, sort_keys=True))
        return 0
    options = dict(
        since=args.since,
        until=args.until or datetime.now(timezone.utc),
        limit=args.limit,
        apply=args.apply,
        proof=read_proof(args.go_done) if args.go_done else None,
        stop_file=args.stop_file,
    )
    if args.apply:
        with open_log(args.log) as log:
            report = run(client, **options, record=recorder(log))
    else:
        report = run(client, **options)
    print(json.dumps(report, sort_keys=True))
    return 1 if 'error_' in json.dumps(report) else 0


if __name__ == '__main__':
    sys.exit(main())
