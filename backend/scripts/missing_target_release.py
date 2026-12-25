#!/usr/bin/env python3
# LIFECYCLE: permanent
"""Release one account's held missing-target pieces in time order, or undo what landed. Dry run by default.

    python scripts/missing_target_release.py --uid <uid>            # report only, writes nothing
    python scripts/missing_target_release.py --uid <uid> --apply    # release, wait for each piece, then report
    python scripts/missing_target_release.py --uid <uid> --undo     # take the run's cards off Home
    python scripts/missing_target_release.py --uid <uid> --redo     # put them back

This command is the only thing that releases such a piece (``utils/batch_pipeline/missing_target_placement.py``). The
switch, the owner's tag and the run id are read from this shell's environment and must match the projection
service's. At most ``--window`` pieces are in flight. All state is in Firestore: after a stop, run it again and it
picks up the pieces still in flight, then the rest.

It stops the account, with ``stop`` in the report, when a landed neighbour's transcript cannot be read
(``unreadable``), the service is not placing (``not_placing``), nothing moved for ``STALL_SECONDS`` (``stalled``) or
a card of another run id appears (``other_run``). It refuses to start while cards of another run id or undone
cards exist. Once every piece settled, it gives each untitled card up to ``TITLE_RETRIES`` more title calls; a rerun
retries again. Exit 1 when it stopped, a card is still untitled, or the account is drained with short cards.

Prints counts, closed reasons and the ids of cards that need a look, never text.
Change note: backend/docs/listen_pusher_pipeline/changes/2026-12-13-missing-live-target-placement.md.
"""

from __future__ import annotations

import argparse
from collections import Counter
from collections.abc import Callable
import hashlib
import heapq
import json
import logging
import os
from pathlib import Path
import re
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from google.cloud import firestore
from google.cloud.firestore_v1.base_query import FieldFilter

from config import historical_tier
from config.batch_pipeline import (
    PLACEMENT_RUN_FIELD,
    missing_target_placement_admits,
    missing_target_placement_run_id,
)
from config.recorded_time_tolerances import CONTINUE_GAP_SECONDS
from database import home_visibility_index
from database.conversation_effect_fence import ConversationEffectFenced, require_active_account
from database.conversation_idle_policy import (
    HOME_GATE_REASON,
    OVERVIEW_TITLE_ATTEMPTS,
    UNDO_HIDE_REASON as UNDONE,
)
from database.enrichment_outbox_schema import ENRICHMENT_OUTBOX_COLLECTION, key as outbox_key
from utils.batch_pipeline import missing_target_placement as placement
from utils.batch_pipeline.missing_target_placement_guard import user_edited
from utils.batch_pipeline.scheduler import owner_key

NAMESPACE = 'batch_pipeline_prod'
# Replayed with one deletion mid-run per account: up to 4 in flight strand as few half-built cards as 1; 32 strand 20x.
WINDOW = 4
POLL_SECONDS = 5.0
STALL_SECONDS = 1800.0
TITLE_RETRIES = OVERVIEW_TITLE_ATTEMPTS
# How near a scrap another piece must land for it to be tried again: one piece of at most a gap's length, and a gap.
RETRY_SECONDS = 2 * CONTINUE_GAP_SECONDS
CARD_FIELDS = [
    'processing_tier',
    'structured.title',
    'structured.overview',
    'structured.title_provenance',
    'home_hidden',
    'home_hidden_reason',
    'deleted',
    'finished_at',
    'idle_backlog.title_claimed_through',
    'external_data.merge_metadata',
]


class Refused(RuntimeError):
    pass


def _conversations(client, uid: str):
    return client.collection('users').document(uid).collection('conversations')


def cards(client, uid: str, run: str) -> list[dict]:
    """The owner's live cards this run created (automatic single-field index)."""
    query = _conversations(client, uid).where(filter=FieldFilter(PLACEMENT_RUN_FIELD, '==', run)).select(CARD_FIELDS)
    rows = [dict(doc.to_dict() or {}, id=doc.id) for doc in query.stream()]
    return [row for row in rows if not row.get('deleted')]


def other_run(client, uid: str, run: str) -> bool:
    """Whether the account holds a card of another run id. The whole pilot keeps one."""
    return any(
        list(_conversations(client, uid).where(filter=FieldFilter(PLACEMENT_RUN_FIELD, op, run)).limit(1).stream())
        for op in ('<', '>')
    )


def card_state(row: dict) -> str:
    """``short`` is off Home under the word minimum; ``titled_early`` was titled before its last piece joined."""
    if (row.get('external_data') or {}).get('merge_metadata'):
        return 'user_merged'
    if row.get('home_hidden_reason') in (HOME_GATE_REASON, UNDONE):
        return 'short' if row['home_hidden_reason'] == HOME_GATE_REASON else 'undone'
    if row.get('home_hidden'):
        return 'hidden'
    structured = row.get('structured') or {}
    # Transcript-only cards keep their deterministic title until the owner requests notes.
    if (
        historical_tier.is_historical(row)
        and structured.get('title_provenance') == historical_tier.TITLE_PROVENANCE
        and structured.get('title')
    ):
        return 'historical'
    if not structured.get('overview') or structured.get('title_provenance') == 'server_minimum':
        return 'untitled'
    through, finished = (row.get('idle_backlog') or {}).get('title_claimed_through'), row.get('finished_at')
    return 'titled_early' if through is not None and finished is not None and finished > through else 'titled'


def held_pieces(store, uid: str) -> list[tuple[float, str]]:
    """The account's held units with a committed transcript, oldest first."""
    query = (
        store.client.collection(f'{store.store.namespace}_jobs')
        .where(filter=FieldFilter('owner_key', '==', owner_key(uid)))
        .where(filter=FieldFilter('recovery_state', '==', 'held'))
        .select(['capture_at', 'result.outcome'])
    )
    rows = [(doc.id, doc.to_dict() or {}) for doc in query.stream()]
    return sorted(
        (float(row['capture_at']), segment) for segment, row in rows if (row.get('result') or {}).get('outcome')
    )


def waiting_pieces(store, uid: str) -> dict[str, float]:
    """Released pieces projection has not settled yet, this command's earlier ones included."""
    query = (
        store.client.collection(f'{store.store.namespace}_results')
        .where(filter=FieldFilter('owner_key', '==', owner_key(uid)))
        .where(filter=FieldFilter('projection_state', '==', 'pending'))
        .select(['capture_at', 'projection_redriven_at'])
    )
    rows = [(doc.id, doc.to_dict() or {}) for doc in query.stream()]
    return {segment: float(row['capture_at']) for segment, row in rows if row.get('projection_redriven_at')}


def report(store, uid: str, run: str, now: float) -> dict:
    """Everything the account still holds, judged now, and every card. ``drained``: nothing is left to release."""
    judged = Counter(placement.release(store, segment, now, apply=False) for _, segment in held_pieces(store, uid))
    releasable, other = judged.pop(None, 0), judged.pop('other_hold', 0)
    waiting = len(waiting_pieces(store, uid))
    states = {row['id']: card_state(row) for row in cards(store.client, uid, run)}
    by_state = Counter(states.values())
    return {
        'owner': hashlib.sha256(uid.encode()).hexdigest()[:12],
        'run': run,
        'held': releasable + sum(judged.values()),
        'releasable': releasable,
        'refused': {str(reason): count for reason, count in sorted(judged.items(), key=str)},
        'held_for_other_reasons': other,
        'waiting': waiting,
        'cards': len(states),
        'short_cards': by_state['short'],
        'cards_by_state': dict(sorted(by_state.items())),
        'look_at': {
            state: sorted(cid for cid, found in states.items() if found == state)
            for state in ('short', 'titled_early', 'untitled')
            if by_state[state]
        },
        'drained': not releasable and not waiting and not by_state['untitled'],
    }


def release_account(
    store,
    uid: str,
    run: str,
    *,
    window: int = WINDOW,
    clock: Callable[[], float] = time.time,
    wait: Callable[[float], None] = time.sleep,
) -> dict:
    """Release the held pieces oldest first, at most ``window`` in flight, and follow each until it settles.

    A piece refused as a scrap is tried again once a piece near it has landed, and once more at the end while that
    still releases any, so what stays is a scrap for good.
    """
    queue = held_pieces(store, uid)
    flying = waiting_pieces(store, uid)
    scraps: dict[str, float] = {}
    counts: Counter = Counter()
    stop, moved_at, swept = None, clock(), 0
    while stop is None:
        while queue and len(flying) < window:
            at, segment = heapq.heappop(queue)
            refused = placement.release(store, segment, clock(), apply=True)
            if refused is None:
                flying[segment] = at
                counts['released'] += 1
                moved_at = clock()
            elif refused == 'scrap':
                scraps[segment] = at
        if not flying:
            if not scraps or swept == counts['released']:
                break
            swept, queue, scraps = counts['released'], sorted((at, one) for one, at in scraps.items()), {}
            continue
        landed = []
        for segment, at in sorted(flying.items(), key=lambda piece: piece[1]):
            entry = store.ref('results', segment).get().to_dict() or {}
            if entry.get('projection_state') == 'pending':
                continue
            del flying[segment]
            moved_at = clock()
            receipt = entry.get('projection') or {}
            if receipt.get('state') != 'quarantined':
                counts['landed'] += 1
                landed.append(at)
                continue
            counts['returned'] += 1
            subtype = receipt.get('hold_conflict_subtype')
            if subtype == placement.LIVE_TARGET_NOT_PERSISTED:
                stop = 'not_placing'
            elif placement.REFUSALS.get(subtype) == 'unreadable':
                stop = 'unreadable'
            elif placement.REFUSALS.get(subtype) == 'scrap':
                scraps[segment] = at
        if landed and other_run(store.client, uid, run):
            stop = 'other_run'
        for segment, at in list(scraps.items()):
            if any(abs(at - there) <= RETRY_SECONDS for there in landed):
                heapq.heappush(queue, (scraps.pop(segment), segment))
        if stop is None and flying and not landed and clock() - moved_at >= STALL_SECONDS:
            stop = 'stalled'
        elif stop is None and flying:
            wait(POLL_SECONDS)
    return {**{key: counts[key] for key in ('released', 'landed', 'returned')}, 'stop': stop}


class _Tx:
    """Bind Firestore client and transaction for ``FirestoreEnrichmentOutbox.enqueue``."""

    def __init__(self, client, transaction):
        self.client = client
        self.transaction = transaction


def _untouched_quiet_wait(obligation: dict, now: float) -> bool:
    """An open obligation still sitting in its initial post-projection quiet window (not deliberately deferred)."""
    return (
        bool(obligation)
        and not obligation.get('dormant')
        and (obligation.get('due_at') or 0) > now
        and not obligation.get('claim_attempts')
        and not obligation.get('attempts')
        and not obligation.get('deferred_reason')
        and float(obligation.get('lease_until') or 0) <= now
    )


def _expedite_title_tx(client, uid: str, cid: str, run: str, now: float) -> bool:
    """Move an untouched initial quiet-window obligation due now without overriding deliberate deferrals."""
    from database.outbox_firestore import FirestoreEnrichmentOutbox

    conv_ref = _conversations(client, uid).document(cid)
    key = outbox_key(uid, cid)
    outbox = FirestoreEnrichmentOutbox(client)
    committed: list[dict] = []

    def commit(transaction) -> bool:
        committed.clear()
        row = conv_ref.get(transaction=transaction).to_dict() or {}
        if (
            row.get(PLACEMENT_RUN_FIELD) != run
            or row.get('deleted')
            or row.get('home_hidden')
            or row.get('home_hidden_reason') in (HOME_GATE_REASON, UNDONE)
            or user_edited(row, uid)
            or card_state(row) != 'untitled'
        ):
            return False
        before = client.collection(ENRICHMENT_OUTBOX_COLLECTION).document(key).get(transaction=transaction).to_dict()
        if not _untouched_quiet_wait(before or {}, now):
            return False
        pending: list = []
        outbox.expedite(key, now=now, tx=_Tx(client, transaction), pending_writes=pending)
        if not pending:
            return False
        for ref, data in pending:
            transaction.set(ref, data)
        committed.append(pending[0][1])
        return True

    changed = firestore.transactional(commit)(client.transaction())
    if changed and committed and outbox._can_wake(committed[0]):
        outbox._rearmed(committed[0])
    return changed


def _retry_title_tx(client, uid: str, cid: str, run: str, now: float) -> str:
    """Ensure one untitled placed card has an open, due enrichment obligation (resetting exhausted tries)."""
    # Imported here so the CLI checks ENCRYPTION_SECRET before loading modules that read it at import.
    from database.outbox_firestore import FirestoreEnrichmentOutbox

    conv_ref = _conversations(client, uid).document(cid)
    key = outbox_key(uid, cid)
    outbox = FirestoreEnrichmentOutbox(client)
    committed: list[dict] = []

    def commit(transaction) -> str:
        committed.clear()
        row = conv_ref.get(transaction=transaction).to_dict() or {}
        if (
            row.get(PLACEMENT_RUN_FIELD) != run
            or row.get('deleted')
            or row.get('home_hidden')
            or row.get('home_hidden_reason') in (HOME_GATE_REASON, UNDONE)
            or user_edited(row, uid)
            or card_state(row) != 'untitled'
        ):
            return 'skip'
        marker = row.get('idle_backlog') or {}
        if marker.get('conversation_id') != cid or marker.get('overview') is not True or marker.get('opened_at'):
            return 'skip'
        try:
            require_active_account(transaction, client, uid)
        except ConversationEffectFenced:
            return 'skip'
        before = client.collection(ENRICHMENT_OUTBOX_COLLECTION).document(key).get(transaction=transaction).to_dict()
        fresh = not before or bool(before.get('dormant'))
        if not fresh:
            return 'waiting'
        prior_dispatch = (before or {}).get('dispatch')
        # Older workerd rows stored the entire parent. Keep the server's routing and OIDC fields.
        if isinstance(prior_dispatch, dict) and isinstance(prior_dispatch.get('queue'), str):
            path = re.fullmatch(
                r'projects/[A-Za-z0-9-]+/locations/[A-Za-z0-9-]+/queues/([A-Za-z0-9_-]+)', prior_dispatch['queue']
            )
            if path:
                prior_dispatch = {**prior_dispatch, 'queue': path[1]}
        pending: list = []
        outbox.enqueue(
            key,
            uid,
            {'conversation_id': cid, 'language': row.get('language') or 'en'},
            now,
            coalesce='min',
            tx=_Tx(client, transaction),
            now=now,
            pending_writes=pending,
        )
        if not pending or pending[0][1].get('dormant'):
            return 'skip'
        # Preserve the projection service's dispatch binding instead of reading the operator shell's SYNC_TASKS_* env.
        for _, data in pending:
            data['dispatch'] = prior_dispatch
        patch: dict = {'idle_backlog.projected_at': now}
        if (marker.get('title_attempts') or 0) >= OVERVIEW_TITLE_ATTEMPTS:
            patch['idle_backlog.title_attempts'] = 0
        transaction.update(conv_ref, patch)
        for ref, data in pending:
            transaction.set(ref, data)
        committed.append(pending[0][1])
        return 'enqueued'

    outcome = firestore.transactional(commit)(client.transaction())
    if outcome == 'enqueued' and committed and outbox._can_wake(committed[0]):
        outbox._rearmed(committed[0])
    return outcome


def retry_titles(store, uid: str, run: str, *, clock: Callable[[], float] = time.time, wait=time.sleep) -> dict:
    """Give every untitled card of the run up to ``TITLE_RETRIES`` more title calls, then wait for them.

    A card is untitled when its title call failed or came back incomplete: Home's apps drop such a row as noise. Each
    retry is one enrichment obligation (the path that made the first call), so rerunning the command later retries
    again. Waiting is bounded by polls, not by the clock: ``stalled`` after ``STALL_SECONDS`` of no obligation settling.
    """
    retries: Counter = Counter()
    given_up: set[str] = set()
    expedited: set[str] = set()
    previous_state: dict[str, tuple] | None = None
    idle_polls, stop = 0, None
    obligations = store.client.collection(ENRICHMENT_OUTBOX_COLLECTION)
    while True:
        open_, progressed = False, False
        current_state: dict[str, tuple] = {}
        now = clock()
        for row in cards(store.client, uid, run):
            cid = row['id']
            if card_state(row) != 'untitled' or cid in given_up:
                continue
            key = outbox_key(uid, cid)
            obligation = obligations.document(key).get().to_dict() or {}
            if obligation and not obligation.get('dormant'):
                open_ = True
                if cid not in expedited and _untouched_quiet_wait(obligation, now):
                    expedited.add(cid)
                    if _expedite_title_tx(store.client, uid, cid, run, now):
                        progressed = True
                        obligation = obligations.document(key).get().to_dict() or {}
            elif retries[cid] >= TITLE_RETRIES or _retry_title_tx(store.client, uid, cid, run, now) == 'skip':
                given_up.add(cid)
                continue
            else:
                retries[cid] += 1
                open_, progressed = True, True
                obligation = obligations.document(key).get().to_dict() or {}
            current_state[cid] = (
                bool(obligation.get('dormant')),
                obligation.get('version'),
                obligation.get('task_token'),
                obligation.get('claim_attempts'),
                obligation.get('attempts'),
            )
        if previous_state is not None and current_state != previous_state:
            progressed = True
        previous_state = current_state
        if not open_:
            break
        idle_polls = 0 if progressed else idle_polls + 1
        if idle_polls * POLL_SECONDS >= STALL_SECONDS:
            stop = 'stalled'
            break
        wait(POLL_SECONDS)
    return {'title_retries': sum(retries.values()), 'stop': stop}


def set_undone(store, uid: str, run: str, undone: bool) -> dict:
    """Undo hides the run's cards from Home and redo lists them again. Nothing is deleted and no piece is touched.

    Cards already hidden for another reason stay as they are; so do cards the user edited or merged, which are
    counted. Rechecks for pieces in flight right before each hide and after the pass.
    """
    client = store.client
    counts: Counter = Counter()

    def change(transaction, ref) -> str:
        row = ref.get(transaction=transaction).to_dict() or {}
        if row.get(PLACEMENT_RUN_FIELD) != run or row.get('deleted'):
            return 'skipped'
        if not undone and row.get('home_hidden_reason') != UNDONE:
            return 'skipped'
        if undone and (row.get('home_hidden') or user_edited(row, uid)):
            if (row.get('external_data') or {}).get('merge_metadata'):
                return 'user_merged'
            return 'user_edited' if user_edited(row, uid) else 'already_hidden'
        patch = {'home_hidden': undone, 'home_hidden_reason': UNDONE if undone else None}
        transaction.update(ref, home_visibility_index.stamp(patch, row))
        return 'hidden' if undone else 'listed'

    seen: set[str] = set()
    while batch := [row['id'] for row in cards(client, uid, run) if row['id'] not in seen]:
        for cid in batch:  # A card another operator's apply landed meanwhile is listed again and taken too.
            if waiting_pieces(store, uid):
                raise Refused('pieces_in_flight')
            seen.add(cid)
            counts[
                firestore.transactional(change)(client.transaction(), _conversations(client, uid).document(cid))
            ] += 1
    if waiting_pieces(store, uid):
        raise Refused('pieces_in_flight')
    return dict(sorted(counts.items()))


def execute(store, uid: str, action: str, **options) -> dict:
    run = missing_target_placement_run_id()
    if run is None or not missing_target_placement_admits(uid):
        raise Refused('account_or_run_not_admitted')
    if other_run(store.client, uid, run):
        raise Refused('cards_of_another_run_id')
    clock = options.get('clock', time.time)
    done: dict = {}
    if action == 'apply':
        if any(card_state(row) == 'undone' for row in cards(store.client, uid, run)):
            raise Refused('cards_are_undone')
        done = release_account(store, uid, run, **options)
        if done['stop'] is None and not waiting_pieces(store, uid):
            titled = retry_titles(store, uid, run, clock=clock, wait=options.get('wait', time.sleep))
            done = {**done, 'title_retries': titled['title_retries'], 'stop': titled['stop']}
    elif action in ('undo', 'redo'):
        if waiting_pieces(store, uid):
            raise Refused('pieces_in_flight')
        done = {'changed': set_undone(store, uid, run, action == 'undo')}
    return {'action': action, **done, **report(store, uid, run, clock())}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--uid', required=True)
    parser.add_argument('--window', type=int, default=WINDOW)
    action = parser.add_mutually_exclusive_group()
    for name in ('apply', 'undo', 'redo'):
        action.add_argument(f'--{name}', dest='action', action='store_const', const=name, default='dry_run')
    args = parser.parse_args(argv)
    logging.disable(logging.CRITICAL)
    tiers = ('ro-prod', 'prod-operator') if args.action == 'dry_run' else ('prod-operator',)
    if os.getenv('GCP_AGENT_TIER') not in tiers or args.window < 1:
        print(json.dumps({'action': args.action, 'refused': 'wrong_identity_or_window'}))
        return 2
    if len(os.getenv('ENCRYPTION_SECRET', '')) < 32:
        print(json.dumps({'action': args.action, 'refused': 'encryption_secret_required'}))  # for the imports below
        return 2
    os.environ['OMI_ENV_STAGE'] = 'prod'  # The store checks it against its namespace.
    from database.batch_pipeline_projection import ProjectionStore
    from database.batch_pipeline_store import FirestoreStore
    from database.operator_firestore import operator_firestore_database

    client = firestore.Client(project='based-hardware', database=operator_firestore_database('based-hardware'))
    options = {'window': args.window} if args.action == 'apply' else {}
    try:
        result = execute(
            ProjectionStore(FirestoreStore(NAMESPACE, firestore_client=client)), args.uid, args.action, **options
        )
    except Refused as error:
        print(json.dumps({'action': args.action, 'refused': str(error)}))
        return 2
    print(json.dumps(result, indent=1))
    return exit_code(result)


def exit_code(result: dict) -> int:
    """1 when the command stopped, a card is untitled (Home's apps drop it as noise), or it drained short cards."""
    untitled = result['cards_by_state'].get('untitled')
    return int(bool(result.get('stop') or untitled or (result['drained'] and result['short_cards'])))


if __name__ == '__main__':
    raise SystemExit(main())
