"""``omi-support-ops late-sound``: show sound that a deletion hid.

When a person deletes a conversation, sound of the same time and device that becomes text later is not shown
(``backend-go/internal/adapters/batchconv/deleted_speech.go``). ``show`` undoes that for one account and time: it
writes ``late_sound_shown_at`` on the deletion marks of that time, and then has Go publish the sound again. The deleted
conversation itself does not come back.

An operator runs it when the person asks. A separate policy sets how long hidden words are stored. When the person also
deletes the conversation that the sound was uploaded to, its hidden words are erased. While workerd has not heard of such
a deletion yet, the command refuses. A repeat is safe. What it cannot show is in the runbook.

``--apply`` calls workerd, which answers only the backend's own service account. Run it as a one-off Cloud Run job
of the ``backend-sync`` image (``docs/runbooks/support-operator-cli.md``).
"""

from __future__ import annotations

import argparse
from datetime import datetime
from typing import Any

from database import batch_go_privacy, deleted_intervals, hidden_speech_deletions
from database.account_deletion_marker import account_deletion_blocks_user_work, account_deletion_firestore_client
from database.support_actions import ActionContext, ActionRecord
from utils.batch_pipeline import deleted_speech

MAX_WINDOW_SECONDS = 24 * 3600


class LateSoundError(RuntimeError):
    pass


def _firestore_client() -> Any:
    return account_deletion_firestore_client()


def shows_nothing(client: Any, uid: str) -> bool:
    """Whether the account itself refuses Go: it is being deleted, or its owner chose end-to-end encryption."""
    deleting = account_deletion_blocks_user_work(uid, firestore_client=client, fresh=True)
    return deleting or not batch_go_privacy.account_allows_go(client, uid)


def _moment(value: str) -> float:
    try:
        moment = datetime.fromisoformat(value)
    except ValueError as exc:
        raise LateSoundError('--from and --until must be ISO times') from exc
    if moment.tzinfo is None:
        raise LateSoundError('--from and --until need a time zone, for example 2026-12-25T10:00:00+00:00')
    return moment.timestamp()


def show(args: argparse.Namespace, ctx: ActionContext, record: ActionRecord) -> dict[str, Any]:
    first, last = _moment(args.first), _moment(args.last)
    if not first < last <= first + MAX_WINDOW_SECONDS:
        raise LateSoundError('--until must be after --from, by at most 24 hours')
    client = _firestore_client()
    if shows_nothing(client, args.uid):
        # Checked first, or the marks would stay open for sound that comes later.
        raise LateSoundError('This account is being deleted or uses end-to-end encryption: nothing can be shown')
    marks = [mark['id'] for mark in deleted_speech.marks_near(client, args.uid, first, last)]
    result: dict[str, Any] = {'deletions_to_open': len(marks)}
    if ctx.apply:
        if not hidden_speech_deletions.settle(client, args.uid):
            raise LateSoundError('This person deleted a conversation since, and its hidden words are not erased yet')
        deleted_intervals.show_late_sound(client, args.uid, marks)
        result['sessions_to_publish'] = batch_go_privacy.show_late_sound(args.uid, first, last)
    record.summary.update(result)
    return result


def register(groups: Any) -> None:
    group = groups.add_parser('late-sound', help='show sound that a deletion hid')
    actions = group.add_subparsers(dest='action', required=True)
    command = actions.add_parser('show', help='show it for one account and time')
    command.add_argument('uid')
    command.add_argument('--from', dest='first', required=True, help='ISO time with a zone: when the sound begins')
    command.add_argument('--until', dest='last', required=True, help='ISO time with a zone: when it ends')
    command.set_defaults(handler=show)
