"""Account-scoped recovery. A successful preview is valid once for the same ticket and target."""

from __future__ import annotations

import argparse
import asyncio
import re
from datetime import datetime, timedelta, timezone
from typing import Any

from google.cloud import firestore

from database import (
    conversation_tombstones,
    conversations,
    deletion_requests,
    legal_holds,
    processing_backlog,
    support_actions,
)
from database.account_deletion_marker import account_deletion_firestore_client
from utils import processing_backlog_worker
from utils.processing_backlog import is_active
from utils.support import audio_protection


class Refused(RuntimeError):
    pass


def _id(value: str) -> str:
    if not isinstance(value, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', value):
        raise Refused('expected one identifier')
    return value


def _guard(client, uid, tx=None):
    with legal_holds.external_write_fence(uid, firestore_client=client, transaction=tx):
        pending = client.collection(deletion_requests.COLLECTION).document(uid).get(transaction=tx)
        hold = legal_holds.read_legal_hold(uid, firestore_client=client, transaction=tx)
        if (pending.exists and (pending.to_dict() or {}).get('active') is not False) or (hold and hold['active']):
            raise Refused('account protected or deletion pending')


def _check_preview(row, ctx, command, fingerprint, now):
    expected = dict(
        ticket=ctx.ticket,
        principal=ctx.principal,
        actor=ctx.actor,
        agent=ctx.agent,
        command=command,
        outcome='succeeded',
        before_digest=fingerprint,
    )
    when = row.get('finished_at')
    if (
        row.get('apply') is not False
        or row.get('consumed_by')
        or not isinstance(when, datetime)
        or not now - timedelta(minutes=10) <= when <= now
        or any(row.get(k) != v for k, v in expected.items())
    ):
        raise Refused('need a fresh matching dry run')


@firestore.transactional
def _consume(tx, client, args, ctx, record):
    _guard(client, args.uid, tx)
    ref = client.collection(support_actions.SUPPORT_ACTIONS_COLLECTION).document(_id(args.preview))
    _check_preview(
        ref.get(transaction=tx).to_dict() or {},
        ctx,
        f'recovery {args.action}',
        record.before_digest,
        datetime.now(timezone.utc),
    )
    tx.update(ref, {'consumed_by': record.action_id})


def _retry(client, uid):
    row = processing_backlog.summary_ref(uid, firestore_client=client).get().to_dict() or {}
    if (
        not is_active(row)
        or row.get('automatic') is not False
        or not row.get('token')
        or row.get('trial_grant')
        or row.get('pending_upgrade')
        or row.get('intake_wait')
    ):
        raise Refused('no active customer Process request eligible for retry')
    return row


def _can_restore(row):
    if row.get('status') != 'completed' or row.get('visibility') != 'private' or row.get('discarded') is not True:
        return False
    if any(
        row.get(k)
        for k in (
            'home_hidden',
            'home_hidden_reason',
            'recording',
            'pre_pairing_quarantined',
            'early_recording_opened',
            'record_lane_owner',
            'is_locked',
            'v3_derived',
            'v3_audio_erased',
            'v3_audio_purge_pending',
            'merged_into',
            'merged_into_conversation_id',
            'shared_with',
            'public',
            'deleted',
            'deleted_at',
        )
    ):
        return False
    decision = row.get('relevance_decision') or {}
    if decision.get('decided_by') != 'jev' or decision.get('verdict') != 'discard':
        return False
    return conversations.is_visible_conversation(
        {**row, 'discarded': False, 'sync_relevance': 'keep', 'sync_relevance_user_kept': True}, hide_home=True
    )


def _restore(client, args, ctx, record):
    uid, cid = args.uid, _id(args.conversation)
    if not args.customer_consent:
        raise Refused('record customer consent on the ticket first')
    account = client.collection('users').document(uid)
    marker = account.collection(conversation_tombstones.COLLECTION).document(cid)
    ref = account.collection(conversations.conversations_collection).document(cid)
    snap = ref.get()
    if marker.get().exists or not snap.exists or not _can_restore(snap.to_dict() or {}):
        raise Refused('not an eligible private auto-discard')
    record.before_digest = support_actions.digest([uid, args.action, cid, snap.update_time])
    record.summary.update(customer_consent=True, restored=False)
    if not ctx.apply:
        return {'eligible': True, 'restored': False}
    _consume(client.transaction(), client, args, ctx, record)

    def guard(tx, current):
        _guard(client, uid, tx)
        if current.update_time != snap.update_time or marker.get(transaction=tx).exists:
            raise Refused('conversation changed since preview')

    if not conversations.restore_conversation_from_discarded(uid, cid, guard=guard):
        raise Refused('restore did not commit')
    record.summary['restored'] = True
    return {'restored': True}


def recover(args: argparse.Namespace, ctx: support_actions.ActionContext, record: support_actions.ActionRecord) -> dict:
    uid = _id(args.uid)
    client = account_deletion_firestore_client()
    _guard(client, uid)
    if args.action == 'storage':
        if ctx.apply or args.operation not in ('place', 'remove'):
            raise Refused('storage preview only, use reviewed retention procedure')
        result = audio_protection.inspect(client, uid, _id(args.segment))
        record.summary.update(operation=args.operation, state=result['state'])
        return {**result, 'operation': args.operation, 'apply_available': False}
    if args.action == 'restore':
        return _restore(client, args, ctx, record)
    if args.action != 'retry':
        raise Refused('unknown recovery action')
    row = _retry(client, uid)
    record.before_digest = support_actions.digest([uid, args.action, row])
    record.summary['attempted'] = False
    if not ctx.apply:
        return {'eligible_for_retry': True, 'attempted': False}
    _consume(client.transaction(), client, args, ctx, record)
    # Never create a Process choice, grant minutes, move a cursor, or open the provider gate.
    result = asyncio.run(processing_backlog_worker.run(uid, expected_choice=row['token'], max_items=1))
    record.summary['attempted'] = True
    return {'attempted': True, 'more_work': result is True}


def register(groups: Any) -> None:
    actions = groups.add_parser('recovery').add_subparsers(dest='action', required=True)
    parser = actions.add_parser('retry')
    parser.add_argument('uid')
    parser.add_argument('--preview')
    parser.set_defaults(handler=recover)

    parser = actions.add_parser('restore')
    parser.add_argument('uid')
    parser.add_argument('conversation')
    parser.add_argument('--customer-consent', action='store_true')
    parser.add_argument('--preview')
    parser.set_defaults(handler=recover)

    parser = actions.add_parser('storage')
    parser.add_argument('uid')
    parser.add_argument('segment')
    parser.add_argument('operation', choices=('place', 'remove'))
    parser.set_defaults(handler=recover)
