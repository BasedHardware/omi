"""``deletion-request`` commands: mark an account whose owner asked for deletion, or take the mark off.

The mark only stops mass and marketing sends. Set it after the owner confirmed from the account's own
email address. Output, errors and the audit record name no account.
"""

from __future__ import annotations

import argparse
import re
from datetime import datetime, timezone
from typing import Any, Callable

from database import deletion_requests
from database.account_deletion_marker import account_deletion_firestore_client
from database.support_actions import ActionContext, ActionRecord, digest

# A case number, never a word, a sentence or an email address: it is stored on the mark.
_CASE = re.compile(r'(?=.*\d)[A-Za-z0-9#_-]{1,64}')


class DeletionRequestCommandError(RuntimeError):
    pass


def _firestore_client() -> Any:
    return account_deletion_firestore_client()


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _run(ctx: ActionContext, record: ActionRecord, change: Callable[[], dict[str, Any]]) -> dict[str, Any]:
    if not _CASE.fullmatch(ctx.ticket.strip()):
        raise DeletionRequestCommandError('--ticket must be the case number')
    if '@' in ctx.actor:
        raise DeletionRequestCommandError('--actor must be a name, not an email address')
    try:
        result = change()
    except deletion_requests.DeletionRequestRefused as refusal:
        raise DeletionRequestCommandError(str(refusal)) from None
    except Exception as error:  # noqa: BLE001 - a Firestore error can carry the document path
        raise DeletionRequestCommandError(f'the mark could not be read or written: {type(error).__name__}') from None
    record.before_digest = digest(result['before'])
    record.after_digest = digest(result['after'] if ctx.apply else result['before'])
    record.summary = {'changed': result['changed'] and ctx.apply, 'active': (result['after'] or {}).get('active')}
    return {'dry_run': not ctx.apply, **result}


def place(args: argparse.Namespace, ctx: ActionContext, record: ActionRecord) -> dict[str, Any]:
    def change() -> dict[str, Any]:
        return deletion_requests.set_mark(
            args.uid,
            set_by=ctx.actor.strip(),
            case=ctx.ticket.strip(),
            now=_now(),
            apply=ctx.apply,
            firestore_client=_firestore_client(),
        )

    return _run(ctx, record, change)


def clear(args: argparse.Namespace, ctx: ActionContext, record: ActionRecord) -> dict[str, Any]:
    def change() -> dict[str, Any]:
        return deletion_requests.clear_mark(args.uid, now=_now(), apply=ctx.apply, firestore_client=_firestore_client())

    return _run(ctx, record, change)


def register(groups: Any) -> None:
    group = groups.add_parser('deletion-request', help='mark an account that asked for deletion, or clear the mark')
    actions = group.add_subparsers(dest='action', required=True)

    set_parser = actions.add_parser(
        'set', help='mark it, after the owner confirmed from the account\'s own email that the whole account goes'
    )
    set_parser.add_argument('uid')
    # Many people who ask to erase some data keep using their account: those get no mark.
    set_parser.add_argument(
        '--whole-account',
        action='store_true',
        required=True,
        help='confirms the owner asked to delete the whole account, not only some of its data',
    )
    set_parser.set_defaults(handler=place)

    clear_parser = actions.add_parser('clear', help='take the mark off: the owner changed their mind')
    clear_parser.add_argument('uid')
    clear_parser.set_defaults(handler=clear)
