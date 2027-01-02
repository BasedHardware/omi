#!/usr/bin/env python3
"""Clear false transcription failures from recordings whose only audio Go transcribed (SCA-10783).

Their words were saved, but finalization asked for a live audio registration that could not exist and
dead-lettered. v3 then closed every card built from the recording as a failed transcription. The
finalization job stays dead-lettered as history: a finished recording row owes nothing a rerun would do.

One transaction per recording clears the row's failure, resolves its attention item, and marks cards quiet. After commit,
each card still owed notes gets a background summary task. The worker writes full notes, makes a short task
call, or no model call under the task word minimum. It writes no transcript, title, audio, sync or privacy field, makes
no tasks, and leaves the tasks a card has as they are: these conversations are past the app's three-day task limit.

A recording is left whole, and counted by reason, if finishing any of its cards could send something outside Home and
the notes. Deploy the quiet readers before running this script. A missing mark on readback stops the run.
With ``--max-cards``, skip recordings larger than the entire batch and stop before crossing its remaining capacity.

A card is left as it is, and counted, if its owner deleted part of one of its recordings between its start and end.

A recording with no card to release is left alone, with its failure and its Retry: no summary task would write its notes.

Firestore cannot prove that Go finished an upload, so ``--go-done`` lists the settled ones from SQL, one
``uid,conversation_id,session_id,revision`` line each. A row whose published revision differs is left.

Dry run by default; prints totals only, and reads transcripts just to count words. The Home counts are what this write
changes at once: relevance can still hide a card when its notes are written. ``--max-usd`` stops before the recording
whose estimate would pass it; the estimate pays for every pass a card may take, the automatic retry included.
``--apply`` needs it, and a private log outside any repository, written before each commit; ``--undo LOG`` puts back
every field that nothing changed since, and nothing on a conversation deleted since. Create the ``--stop-file`` to stop
a run before its next recording. A run also stops when it cannot tell whether a logged change was committed. Repaired
rows no longer match. After an interrupted or failed handoff, use --resume LOG --stop-file PATH --apply to
retry only unchanged pending cards from that batch. It writes no Firestore fields. Named tasks deduplicate retries.
"""

import argparse
import csv
import json
import logging
import os
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from google.cloud import firestore

from config import historical_tier
from config.action_item_identity import creation_age_guard_enabled, auto_export_age_guard_enabled
from database.firestore_document_probe import install_document_read_probe
from utils.observability.firestore_request_reads import (
    RequestReadTrace,
    bind_request_read_trace,
    reset_request_read_trace,
)
from database import home_feed, legal_holds, processing_attention
from database._client import get_firestore_client
from database.batch_pipeline_privacy import BatchPrivacyBlocked, assert_batch_write_allowed
from database.conversation_epoch import EpochWriter, bump_conversation_epochs
from database.conversation_finalization_jobs import FINALIZATION_JOBS_COLLECTION
from database.conversations_v3 import user_conversations
from database.firestore_index_registry import FINALIZATION_BYOK_ABANDONED_WINDOW_QUERY
from database.conversations_v3_processing import MEMORY_MAX_ATTEMPTS
from database.conversations_v3_row_codec import decode_row
from database.go_conversation_purge import GO_SESSION_BINDING
from database.recording_cuts import SEND_BLOCKED
from models.finalization_owner import python_owns_finalization
from models.pre_pairing_quarantine import is_pre_pairing_quarantined
from utils import cloud_tasks
from utils.conversations.finalizer import _go_holds_only_audio  # pyright: ignore[reportPrivateUsage] -- the fix's rule
from utils.conversations.lifecycle_clocks import utc
from utils.conversations.task_export_age import conversation_ended_at, too_old_to_auto_export
from utils.conversations.v3 import backfill, handoff, policy, triggers
from utils.conversations.v3.word_floor import MIN_HOME_WORDS, MIN_TASK_WORDS, text_word_count

FAILURE_CODE = 'processing_failed'
GO_NOT_CHECKED = 'NOT CHECKED: no --go-done list, so Go may still be adding words to some of these recordings'
PAGE = 200
# One transaction reads and may write every card; far above any recording seen, far below Firestore's limit.
MAX_CARDS = 200
# begin_processing fails a card for good at its third pass, and every pass is paid for. The automatic summary retry
# may then write full notes once, whatever the card's length.
MAX_PASSES = 2
# Extracting a card's memories and deciding which to keep: two calls on the notes' model, each at most a notes call,
# for every attempt the memory stage may make.
MEMORY_CALLS = 2 * MEMORY_MAX_ATTEMPTS
OUTSIDE = ('too_recent', 'unknown_time', 'age_guard_disabled', 'desktop_suggestion', 'first_open', 'missing_mark')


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


def deleted_part_inside(card, recordings):
    """The owner deleted or send-blocked part of one of the card's recordings during the card (unknown times count)."""
    start, end = utc(card.get('started_at')), utc(card.get('finished_at'))
    for span in [span for row in recordings for key in ('deleted_spans', SEND_BLOCKED) for span in row.get(key) or []]:
        a, b = utc(span.get('start')), utc(span.get('end'))
        if None in (start, end, a, b) or (a < end and b > start):
            return True
    return False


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
    cleared = {
        'v3_quiet_repair': True,
        'v3_process_failed': False,
        'v3_process_failure_reason': None,
        'summary_retryable': False,
    }
    covered, end = utc(card.get('summary_covers_through')), utc(card.get('finished_at'))
    if card.get('v3_notes_written') and covered and end and covered >= end:
        return {**cleared, 'tile_state': 'done'}
    return {
        **cleared,
        **({'v3_notes_written': False} if card.get('v3_notes_written') else {}),
        # The ordinary pass writes no notes for a card it reads as covered.
        **({'summary_covers_through': None} if covered else {}),
        'tile_state': 'writing',
        'v3_process_pending': True,
        'v3_process_attempts': 0,
        'v3_process_retry_after': None,
    }


def _data(snapshot):
    return (snapshot.to_dict() or {}) if snapshot.exists else {}


def repair_in_transaction(
    tx, client, job_ref, now, apply, proof=None, record=None, budget=None, plan=None, max_cards=None, released=0
):
    """Returns ``(outcome, totals, cards)``, the cards being the ones to release, by id.

    Every check of a stored row is made on this transaction's own reads. ``record`` durably logs the planned change
    first. ``budget`` is what is left in micro-dollars. ``plan`` receives the estimate once the change is logged: from
    then on it may be committed.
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
    unfailed = sum(bool(_data(c).get('v3_derived')) for cid, c in snapshots.items() if cid not in failed)
    others = {r for card in failed.values() for r in card.get('v3_recording_ids') or []} - {rid}
    sources = {r: _data(rows.document(r).get(transaction=tx)) for r in sorted(others)}
    tombstones = client.collection('users').document(uid).collection('deleted_conversations')
    deleted = {cid for cid in failed if tombstones.document(cid).get(transaction=tx).exists}

    totals, patches, waiting = Counter(cards=len(failed), cards_left_not_failed=unfailed), {}, {}
    for cid, card in failed.items():
        still_failed = [
            sources[r]
            for r in card.get('v3_recording_ids') or []
            if r != rid and policy.transcription_failed(sources[r])
        ]
        if reason := 'deleted' if cid in deleted else protected(card):
            totals['cards_left_' + reason] += 1
        elif deleted_part_inside(card, [row, *(sources[r] for r in card.get('v3_recording_ids') or [] if r != rid)]):
            totals['cards_left_deleted_part'] += 1
        elif still_failed:
            totals['cards_left_other_recording_failed'] += 1
            if all(map(releasable, still_failed)):
                waiting[cid] = card
        else:
            patches[cid] = card_patch(card)
            totals.update(home_totals(card, {**card, **patches[cid]}))
    if not patches and not waiting:
        # Nothing would write this recording's notes, so its failure and its Retry must stay. Without the
        # recording marker the row is itself the conversation: its owner was not on v3 at capture.
        totals['no_cards_on_v3' if row.get('recording') else 'no_cards_not_on_v3'] += 1
        return 'skipped_no_cards', totals, {}
    if max_cards is not None:
        if len(patches) > max_cards:
            return 'skipped_over_card_limit', Counter(cards=len(failed), cards_left_over_card_limit=len(failed)), {}
        if released + len(patches) > max_cards:
            return 'over_cards', Counter(), {}
    user = f'users/{uid}'
    item_path = f'{user}/processing_attention_items/{processing_attention.item_id(rid, row)}'
    item = _data(client.document(item_path).get(transaction=tx))
    totals['attention_items'] += bool(item.get('active'))

    changes = [(f'{user}/conversations/{rid}', row, {'finalization_status': 'completed', 'summary_retryable': False})]
    changes += [(f'{user}/conversations/{cid}', failed[cid], patch) for cid, patch in patches.items()]
    if item.get('active'):
        changes.append((item_path, item, {'active': False, 'resolved_at': now}))
    for cid in patches:
        totals.update(forecast(uid, snapshots[cid]))
    totals['cards_to_finish'] = len(patches)
    micro_usd = totals['estimated_micro_usd']
    # Recheck every card on each transaction attempt, including cards waiting on another source.
    checked = datetime.now(timezone.utc)
    why = {cid: outside({cid: failed[cid]}, checked) for cid in {**patches, **waiting}}
    if reasons := set().union(*why.values()):
        left = Counter({'left_' + reason: 1 for reason in reasons})
        left['left_only_too_recent'] = reasons == {'too_recent'}
        left['cards'] = len(failed)
        left.update({key: value for key, value in totals.items() if key.startswith('cards_left_')})
        # One reason per card, so the counts add up.
        for cid in patches:
            left['cards_left_' + next((r for r in OUTSIDE if r in why[cid]), 'with_another_card')] += 1
        return 'skipped_outside_message', left, {}
    if budget is not None and micro_usd > budget:
        return 'over_budget', Counter(), {}
    if apply:
        if record is not None:
            record(uid, changes)
        if plan is not None:
            plan['micro_usd'] = micro_usd
        for path, _, patch in changes:
            tx.update(client.document(path), patch)
    return 'repaired' if apply else 'would_repair', totals, {cid: snapshots[cid] for cid in patches}


def home_totals(before, after):
    shown, still = home_feed.is_home_visible(before), home_feed.is_home_visible(after)
    return Counter(
        cards_on_home=shown,
        cards_hidden=not shown,
        cards_appearing_on_home=still and not shown,
        cards_leaving_home=shown and not still,
    )


def outside(cards, now, committed=False):
    reasons = set()
    for card in cards.values():
        if committed and not card.get('v3_quiet_repair'):
            reasons.add('missing_mark')
        if card.get('v3_unopened') and card_patch(card).get('v3_process_pending'):
            reasons.add('first_open')
        if card.get('source') == 'desktop':
            reasons.add('desktop_suggestion')
        end = conversation_ended_at(card)
        if end is None:
            reasons.add('unknown_time')
        elif not (creation_age_guard_enabled() and auto_export_age_guard_enabled()):
            reasons.add('age_guard_disabled')
        elif not too_old_to_auto_export(end, now) and not (
            committed
            and card.get('v3_quiet_repair') is True
            and card.get('live_archive_repair') == {'state': 'completed'}
        ):
            reasons.add('too_recent')
    return reasons


def forecast(uid, snapshot):
    """What the ordinary summary pass will write and cost for one released card (service._process)."""
    raw = _data(snapshot)
    if not card_patch(raw).get('v3_process_pending'):
        return Counter(cards_notes_already_written=1)
    card = decode_row(uid, snapshot) or raw
    words = sum(text_word_count(s.get('text') or '') for s in card.get('transcript_segments') or [])
    manual = policy.manual_intent(card)
    notes_usd = full_notes_usd(words)
    if card.get('kind') in {'media', 'background'} or (words < MIN_TASK_WORDS and not manual):
        return Counter(cards_finished_without_model=1, estimated_micro_usd=round(notes_usd * 1_000_000))
    full = manual or words >= MIN_HOME_WORDS
    shown = home_feed.is_home_visible(card)
    short = backfill.SHORT_TASKS_TOKENS
    usd = notes_usd if full else tokens_usd(short['in'] + words * backfill.TOKENS_PER_WORD, short['out'])
    return Counter(
        cards_full_notes_to_write=full,
        cards_short_task_call=not full,
        home_cards_failed_to_notes=shown and full,
        estimated_micro_usd=round((usd * MAX_PASSES + notes_usd + memories_usd(words)) * 1_000_000),
    )


def memories_usd(words):
    size = backfill.NOTES_TOKENS
    call = tokens_usd(size['in'] + words * backfill.TOKENS_PER_WORD, size['out'])
    return MEMORY_CALLS * call


def full_notes_usd(words):
    size = backfill.NOTES_TOKENS
    usd = tokens_usd(size['in'] + words * backfill.TOKENS_PER_WORD, size['out'])
    if words >= backfill.AGENT_MIN_WORDS:
        usd = backfill.AGENT_MAX_USD
    return usd


def tokens_usd(tokens_in, tokens_out):
    return (tokens_in * backfill.INPUT_USD_PER_MILLION + tokens_out * backfill.OUTPUT_USD_PER_MILLION) / 1e6


def check_summary_queues():
    """Check both possible background destinations before the recording can change."""
    target = urlsplit(triggers.task_base())
    project = os.getenv('SYNC_TASKS_PROJECT', '')
    location = os.getenv('SYNC_TASKS_LOCATION', '')
    if (
        target.scheme != 'https'
        or not target.hostname
        or not all(
            value.strip()
            for value in (
                project,
                location,
                triggers.queue(),
                os.getenv('SYNC_TASKS_INVOKER_SA', ''),
                os.getenv('SYNC_TASKS_OIDC_AUDIENCE') or os.getenv('SYNC_TASKS_HANDLER_URL', ''),
            )
        )
    ):
        raise ValueError('incomplete summary task binding')
    client = cloud_tasks._get_tasks_client()  # pyright: ignore[reportPrivateUsage] -- same client as enqueue_named_task
    for rewrite in (False, True):
        queue = triggers.queue(handoff.summary_queue(user_ended=False, rewrite=rewrite))
        name = client.queue_path(project, location, queue)
        if client.get_queue(name=name, timeout=5, retry=None).state != cloud_tasks.tasks_v2.Queue.State.RUNNING:
            raise ValueError('summary queue is not running')


def dispatch_summaries(uid, committed, totals):
    found = outside(committed, datetime.now(timezone.utc), True)
    totals.update({'outside_' + reason: 1 for reason in found})
    if not found:
        for cid, card in committed.items():
            if card.get('v3_process_pending') is not True or card.get('v3_quiet_repair') is not True:
                continue
            try:
                created = triggers.enqueue_summary(uid, {**card, 'id': cid}, source='summary_handoff', user_ended=False)
            except Exception:
                # Finish this committed recording's siblings, then stop before the next write.
                totals['summary_tasks_failed'] += 1
            else:
                totals['summary_tasks_created' if created else 'summary_tasks_deduped'] += 1


def repair(client, job_snapshot, *, apply, proof=None, record=None, budget=None, plan=None, max_cards=None, released=0):
    job = job_snapshot.to_dict() or {}

    @firestore.transactional
    def commit(tx):
        now = datetime.now(timezone.utc)
        return repair_in_transaction(
            tx, client, job_snapshot.reference, now, apply, proof, record, budget, plan, max_cards, released
        )

    if not apply:
        outcome, totals, cards = commit(client.transaction(read_only=True))
    else:
        try:
            check_summary_queues()
        except Exception:
            return 'error_summary_preflight', Counter()
        epochs = [job.get('conversation_id')]
        with bump_conversation_epochs(job.get('uid'), epochs, writer=EpochWriter.TERMINAL_REPAIR):
            outcome, totals, cards = commit(client.transaction())
    if cards and apply:
        rows = user_conversations(client, job['uid'])
        committed = {cid: _data(rows.document(cid).get()) for cid in cards}
        dispatch_summaries(job['uid'], committed, totals)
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


def run(client, **options):
    install_document_read_probe()
    trace = RequestReadTrace()
    token = bind_request_read_trace(trace)
    try:
        report = _run(client, **options)
        report['firestore_reads'] = int(trace.reads)
        return report
    finally:
        reset_request_read_trace(token)


def _run(client, *, since, until, limit, apply, max_usd=None, proof=None, record=None, stop_file=None, max_cards=None):
    if apply and (proof is None or max_usd is None):
        raise ValueError('a repair needs the list of settled Go sessions and a cost limit')
    outcomes, totals, people = Counter(), Counter(), set()
    done, stopped, spent = 'repaired' if apply else 'would_repair', None, 0
    for snapshot in dead_letters(client, since, until):
        if outcomes[done] >= limit:
            stopped = 'limit'
            break
        if stop_file and Path(stop_file).exists():
            stopped = 'stop_file'
            break
        budget, plan = None if max_usd is None else round(max_usd * 1e6) - spent, {}
        try:
            outcome, counts = repair(
                client,
                snapshot,
                apply=apply,
                proof=proof,
                record=record,
                budget=budget,
                plan=plan,
                max_cards=max_cards,
                released=totals['cards_to_finish'],
            )
        except Exception as error:  # One bad row must not hide the totals of the rest.
            outcome, counts = 'error_' + type(error).__name__, Counter()
        # Once logged, only a clean answer proves what was written. The client re-sends a commit whose answer was lost,
        # and may run this again after its own write, which then looks like a skip. Going on could pass --limit.
        unknown = bool(plan) and outcome != done
        if outcome == 'over_cards' and not unknown:
            stopped = 'max_cards'
            break
        if outcome == 'over_budget' and not unknown:
            stopped = 'max_usd'
            break
        spent += plan.get('micro_usd', counts['estimated_micro_usd'])
        outcomes[outcome] += 1
        totals.update(counts)
        if outcome == done:
            people.add((snapshot.to_dict() or {}).get('uid'))
        if outcome == 'error_summary_preflight' or counts['summary_tasks_failed']:
            stopped = 'summary_preflight' if outcome == 'error_summary_preflight' else 'summary_enqueue'
            break
        if any(counts['outside_' + reason] for reason in OUTSIDE):
            stopped = 'outside_message'
            break
        if unknown:
            stopped = 'unknown_outcome'
            break
    totals.pop('estimated_micro_usd', 0)
    messages = {reason: totals.pop('outside_' + reason, 0) for reason in OUTSIDE}
    return {
        'apply': apply,
        'go_done': 'checked' if proof is not None else GO_NOT_CHECKED,
        'stopped_by': stopped,
        'recordings': dict(sorted(outcomes.items())),
        'people': len(people),
        'cards': totals.pop('cards', 0),
        'cards_to_finish': totals.pop('cards_to_finish', 0),
        'estimated_usd': round(spent / 1e6, 4),
        'outside_messages': messages,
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
                'revision': before.get('sync_content_revision'),
                'before': {field: _stored(before[field]) if field in before else None for field in patch},
                'after': {field: _stored(value) for field, value in patch.items()},
            }
            for path, before, patch in changes
        ]
        log.write(json.dumps({'uid': uid, 'docs': docs}) + '\n')
        log.flush()
        os.fsync(log.fileno())

    return record


def logged_conversations(uid, docs):
    """The recording and its cards by document path; the attention item is the recording's."""
    prefix = f'users/{uid}/conversations/'
    return {doc['path']: doc['path'].removeprefix(prefix) for doc in docs if doc['path'].startswith(prefix)}


@firestore.transactional
def resumable_cards(tx, client, uid, docs):
    """The write log precedes commit. Never dispatch a plan that did not land or was since replaced."""
    ids = logged_conversations(uid, docs)
    rid = next(ids[d['path']] for d in docs if d['after'].get('finalization_status') == _stored('completed'))
    hold = client.collection(legal_holds.LEGAL_HOLDS_COLLECTION).document(uid).get(transaction=tx)
    if (legal_holds.validate_legal_hold_snapshot(hold) or {}).get('active'):
        raise ValueError('legal hold')
    rows = user_conversations(client, uid)
    cards = {}
    for doc in docs:
        if doc['after'].get('v3_process_pending') != _stored(True):
            continue
        cid = ids[doc['path']]
        card = _data(rows.document(cid).get(transaction=tx))
        if not card.get('v3_process_pending'):
            continue
        sources = card.get('v3_recording_ids') or []
        if (
            protected(card)
            or rid not in sources
            or card.get('sync_content_revision') != doc['revision']
            or any(card.get(k) != _loaded(v) for k, v in doc['after'].items())
            or privacy_refusal(tx, client, uid, [cid, *sources])
        ):
            raise ValueError('card changed or blocked')
        recordings = [_data(rows.document(rid).get(transaction=tx)) for rid in sources]
        if (
            recordings[sources.index(rid)].get('finalization_status') != 'completed'
            or any(protected(r) or policy.transcription_failed(r) for r in recordings)
            or deleted_part_inside(card, recordings)
        ):
            raise ValueError('recording changed or blocked')
        cards[cid] = card
    return cards


def resume(client, lines, *, apply, stop_file):
    totals = Counter()
    try:
        if apply:
            check_summary_queues()
        for line in lines:
            if stop_file and Path(stop_file).exists():
                totals['error_stop_file'] += 1
                break
            entry = json.loads(line)
            cards = resumable_cards(client.transaction(read_only=True), client, entry['uid'], entry['docs'])
            totals['pending_cards'] += len(cards)
            if apply:
                dispatch_summaries(entry['uid'], cards, totals)
                if totals['summary_tasks_failed'] or any(totals['outside_' + reason] for reason in OUTSIDE):
                    totals['error_summary_resume'] += 1
                    break
    except Exception:
        totals['error_summary_resume'] += 1
    return {'resume': True, 'apply': apply, **totals}


def undo_in_transaction(tx, client, uid, docs):
    """Put back each document whose repaired fields all still hold what the repair wrote.

    A deletion tombstone on any of the conversations leaves the whole entry. A conversation that is gone or protected
    is left, and the attention item with it.
    """
    conversations = logged_conversations(uid, docs)
    if privacy_refusal(tx, client, uid, sorted(conversations.values())):
        return Counter(documents_left=len(docs))
    refs = [client.document(doc['path']) for doc in docs]
    current = [_data(ref.get(transaction=tx)) for ref in refs]
    refused = {doc['path'] for row, doc in zip(current, docs) if doc['path'] in conversations and protected(row)}
    totals = Counter()
    for ref, row, doc in zip(refs, current, docs):
        left = doc['path'] in refused if doc['path'] in conversations else bool(refused)
        if left or any(field not in row or row[field] != _loaded(entry) for field, entry in doc['after'].items()):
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
        ids = sorted(logged_conversations(entry['uid'], entry['docs']).values())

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
    parser.add_argument('--max-cards', type=int, help='limit released cards across whole recordings')
    parser.add_argument('--go-done', help='CSV of settled Go sessions; required with --apply')
    parser.add_argument('--max-usd', type=float, help='stop before the estimate passes this; required with --apply')
    parser.add_argument('--log', help='new private file for the write log; required with --apply')
    parser.add_argument('--stop-file', help='stop while this file exists; required with --apply')
    recovery = parser.add_mutually_exclusive_group()
    recovery.add_argument('--resume', metavar='LOG', help='retry pending summary tasks from a private write log')
    recovery.add_argument('--undo', metavar='LOG', help='put back what this log recorded')
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args(argv)
    if not (args.undo or args.resume) and (args.since is None or args.limit is None or args.limit < 1):
        parser.error('--since and a positive --limit are required')
    if args.max_cards is not None and args.max_cards < 1:
        parser.error('--max-cards must be positive')
    if args.max_usd is not None and not 0 < args.max_usd < float('inf'):
        parser.error('--max-usd must be a positive amount')
    if args.apply and args.resume and not args.stop_file:
        parser.error('--resume --apply needs --stop-file')
    if (
        args.apply
        and not (args.undo or args.resume)
        and not (args.go_done and args.log and args.stop_file and args.max_usd)
    ):
        parser.error('--apply needs --go-done, --max-usd, --log and --stop-file')
    logging.disable(logging.CRITICAL)  # Library logs can carry identifiers; only totals are printed.
    client = get_firestore_client()
    if args.resume:
        with open(args.resume) as log:
            report = resume(client, log, apply=args.apply, stop_file=args.stop_file)
        print(json.dumps(report, sort_keys=True))
        return int('error_' in json.dumps(report))
    if args.undo:
        report = undo(client, Path(args.undo).read_text().splitlines(), apply=args.apply)
        print(json.dumps(report, sort_keys=True))
        return 0
    options = dict(
        since=args.since,
        until=args.until or datetime.now(timezone.utc),
        limit=args.limit,
        apply=args.apply,
        max_usd=args.max_usd,
        max_cards=args.max_cards,
        proof=read_proof(args.go_done) if args.go_done else None,
        stop_file=args.stop_file,
    )
    if args.apply:
        with open_log(args.log) as log:
            report = run(client, **options, record=recorder(log))
    else:
        report = run(client, **options)
    print(json.dumps(report, sort_keys=True))
    failed = report['stopped_by'] in {'outside_message', 'unknown_outcome', 'summary_enqueue', 'summary_preflight'}
    return 1 if failed or 'error_' in json.dumps(report) else 0


if __name__ == '__main__':
    sys.exit(main())
