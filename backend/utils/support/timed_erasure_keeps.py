"""``timed-erasure-keeps send``: tell the server whose hidden speech no timer may erase.

The file is the whole list, as CSV with a ``uid`` column. Rows with an empty one (a person who was not found) are
counted and left out. A broken file changes nothing: no accounts, a value that is no account id, or many accounts fewer
than before. The server stops every timed erasure when nobody has sent the list for three days
(``database/timed_erasure_keeps.py``). Output, errors and the audit record name no account.
"""

from __future__ import annotations

import argparse
import csv
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from database import timed_erasure_keeps
from database.account_deletion_marker import account_deletion_firestore_client
from database.support_actions import ActionContext, ActionRecord

_ACCOUNT = re.compile(r'[A-Za-z0-9]{20,128}')
# More accounts than this leave the list only when their number is given: half a file would take people off it.
USUALLY_LEAVE = 5


class TimedErasureKeepsError(RuntimeError):
    pass


def _firestore_client() -> Any:
    return account_deletion_firestore_client()


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _read(path: str) -> tuple[frozenset[str], int]:
    """The accounts of the file, and how many of its rows name none."""
    try:
        with Path(path).open(newline='', encoding='utf-8-sig') as file:
            rows = [(row.get('uid') or '').strip() for row in csv.DictReader(file)]
    except (OSError, UnicodeDecodeError, csv.Error) as error:
        raise TimedErasureKeepsError(f'the file could not be read: {type(error).__name__}') from None
    uids = frozenset(filter(None, rows))
    if not uids:
        raise TimedErasureKeepsError('the file has no accounts in a column named uid')
    if broken := sum(not _ACCOUNT.fullmatch(uid) for uid in uids):
        raise TimedErasureKeepsError(f'{broken} values in the column uid are not account ids')
    return uids, rows.count('')


def _quietly(call: Callable[[], Any]) -> Any:
    try:
        return call()
    except Exception as error:  # noqa: BLE001 - a Firestore error can carry the document path
        raise TimedErasureKeepsError(f'the list could not be read or sent: {type(error).__name__}') from None


def send(args: argparse.Namespace, ctx: ActionContext, record: ActionRecord) -> dict[str, Any]:
    uids, without_account = _read(args.file)
    client = _firestore_client()
    before = _quietly(lambda: timed_erasure_keeps.listed(client))
    sent_at = _quietly(lambda: timed_erasure_keeps.sent_at(client))
    leave = len(before - uids)
    result = {
        'hours_since_last_send': None if sent_at is None else round((_now() - sent_at).total_seconds() / 3600, 1),
        'accounts': len(uids),
        'rows_without_account': without_account,
        'added': len(uids - before),
        'removed': leave,
    }
    record.summary.update(result)
    if leave > USUALLY_LEAVE and leave != args.removing:
        raise TimedErasureKeepsError(f'{leave} accounts would leave the list: pass --removing with that number')
    if ctx.apply:
        _quietly(lambda: timed_erasure_keeps.send(uids, before, now=_now(), client=client))
    return {'dry_run': not ctx.apply, **result}


def register(groups: Any) -> None:
    group = groups.add_parser('timed-erasure-keeps', help='whose hidden speech no timer may erase')
    actions = group.add_subparsers(dest='action', required=True)
    command = actions.add_parser('send', help='send the whole list; without a fresh one no timer erases')
    command.add_argument('--file', required=True, help='CSV with a uid column: the whole list')
    command.add_argument('--removing', type=int, default=0, help='how many accounts leave the list, when many do')
    command.set_defaults(handler=send)
