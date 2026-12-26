"""``deleted-time`` commands: the time an owner deleted, so that older sound does not come back.

Only for an owner who erased a period or everything and keeps the account. Output, errors and the audit record
name no account.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
import re
from typing import Any, Callable, TypeVar

from config.deleted_time import Mode, mode
from database import conversations_v3, deleted_time_changes
from database.account_deletion_marker import account_deletion_firestore_client
from database.support_actions import ActionContext, ActionRecord, digest

T = TypeVar('T')

# A case number, never a word, a sentence or an email address: it is stored with the time.
_CASE = re.compile(r'(?=.*\d)[A-Za-z0-9#_-]{1,64}')


class DeletedTimeCommandError(RuntimeError):
    pass


def _firestore_client() -> Any:
    return account_deletion_firestore_client()


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _time(value: str) -> datetime:
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        raise argparse.ArgumentTypeError('needs a time zone, for example 2026-12-01T10:00Z')
    return parsed


_NOTES = (
    'the switch is the one where this command runs: it cannot see the servers, so check that each of them is on',
    'sound without a sure date waits too, on the whole account and also if it is new',
    'a piece that touches one of these times waits whole: up to about a minute of the sound next to it, and what a '
    'recorder with a slow clock dates into it',
)
_PERIOD_NOTE = 'in a period every recorder is held: also a second one that ran at the same time as a named recording'


# After a lost connection a desktop app sends live sound up to six minutes late, dated as it arrives.
_LIVE_IS_LATE = timedelta(minutes=10)
# A server acts on its list of accounts for at most a minute (LEASE_SECONDS). The rest is for work already under way.
_EVERY_SERVER_KNOWS = timedelta(minutes=5)
_WAIT_NOTE = (
    f'erase nothing before the time under erase_nothing_before: the deleted time must have ended '
    f'{_LIVE_IS_LATE.seconds // 60} minutes ago, and {_EVERY_SERVER_KNOWS.seconds // 60} minutes must have passed '
    'since it was set. A person must also look at what is dated in the 10 minutes after the deleted time before anything '
    'is erased: a desktop app that lost its connection sends old live sound late, and it is dated as it arrives'
)


def _standing(document: dict[str, Any]) -> dict[str, Any]:
    """The stored times with the switch and with what else they hold, for whoever is about to rely on them."""
    shown = _shown(document)
    period = any(row['start'] is not None for row in shown['spans'])
    if not shown['spans']:
        return {'switch': mode().value, **shown, 'notes': [_NOTES[0]]}
    ready = max(max(row['end'] + _LIVE_IS_LATE, row['set_at'] + _EVERY_SERVER_KNOWS) for row in shown['spans'])
    notes = [*_NOTES, *([_PERIOD_NOTE] if period else []), _WAIT_NOTE]
    return {'switch': mode().value, **shown, 'erase_nothing_before': ready, 'notes': notes}


def _shown(document: dict[str, Any]) -> dict[str, Any]:
    fields = ('start', 'end', 'set_at', 'case')
    spans = [{'index': at, **{key: row.get(key) for key in fields}} for at, row in enumerate(document['spans'])]
    return {'revision': document.get('revision'), 'spans': spans}


def _guarded(call: Callable[[], T]) -> T:
    try:
        return call()
    except deleted_time_changes.DeletedTimeRefused as refusal:
        raise DeletedTimeCommandError(str(refusal)) from None
    except Exception as error:  # noqa: BLE001 - a Firestore error can carry the document path
        raise DeletedTimeCommandError(f'the time could not be read or written: {type(error).__name__}') from None


def _change(ctx: ActionContext, record: ActionRecord, change: Callable[..., dict[str, Any]], **given: Any):
    if not _CASE.fullmatch(ctx.ticket.strip()):
        raise DeletedTimeCommandError('--ticket must be the case number')
    if '@' in ctx.actor:
        raise DeletedTimeCommandError('--actor must be a name, not an email address')
    result = _guarded(lambda: change(now=_now(), apply=ctx.apply, client=_firestore_client(), **given))
    record.before_digest = digest(result['before'])
    record.after_digest = digest(result['after'] if ctx.apply else result['before'])
    record.summary = {'changed': result['changed'] and ctx.apply, 'spans': len(result['after']['spans'])}
    return {
        'dry_run': not ctx.apply,
        'changed': result['changed'],
        'before': _shown(result['before']),
        'after': _standing(result['after']),
    }


def show(args: argparse.Namespace, _ctx: ActionContext, record: ActionRecord) -> dict[str, Any]:
    document = _guarded(lambda: deleted_time_changes.read_document(args.uid, firestore_client=_firestore_client()))
    record.summary = {'spans': len(document['spans'])}
    return _standing(document)


def place(args: argparse.Namespace, ctx: ActionContext, record: ActionRecord) -> dict[str, Any]:
    given = {'start': args.start, 'end': args.end, 'everything': args.everything, 'revision': args.revision}
    who = {'case': ctx.ticket.strip(), 'set_by': ctx.actor.strip()}
    return _change(ctx, record, deleted_time_changes.set_span, uid=args.uid, **given, **who)


def lift(args: argparse.Namespace, ctx: ActionContext, record: ActionRecord) -> dict[str, Any]:
    looked = {'index': args.index, 'revision': args.revision}
    shown = _change(ctx, record, deleted_time_changes.lift_span, uid=args.uid, **looked)
    return {**shown, 'recordings_to_build': _build_again(args.uid)} if ctx.apply else shown


def rebuild(args: argparse.Namespace, ctx: ActionContext, record: ActionRecord) -> dict[str, Any]:
    if not ctx.apply:
        found = _guarded(lambda: deleted_time_changes.held_recordings(args.uid, client=_firestore_client()))
        return {'dry_run': True, 'recordings_to_build': len(found)}
    record.summary = {'recordings': (marked := _build_again(args.uid))}
    return {'dry_run': False, 'recordings_to_build': marked}


def _build_again(uid: str) -> int:
    """Leave the held recordings to the builder's sweep, which finds the mark. Safe to repeat."""
    if mode() is not Mode.ON:
        raise DeletedTimeCommandError('DELETED_TIME_ENABLED is off here: nothing is written')
    client = _firestore_client()
    try:
        found = deleted_time_changes.held_recordings(uid, client=client)
        return sum(bool(conversations_v3.mark_pending(uid, cid, firestore_client=client)) for cid in found)
    except Exception as error:  # noqa: BLE001 - a Firestore error can carry the document path
        name = type(error).__name__
        raise DeletedTimeCommandError(f'run "rebuild" again: not every recording is marked ({name})') from None


def register(groups: Any) -> None:
    """While the switch is off the tool knows only ``show``, which says so and writes nothing."""
    group = groups.add_parser('deleted-time', help='the time an owner deleted, so older sound does not come back')
    actions = group.add_subparsers(dest='action', required=True)

    show_parser = actions.add_parser('show', help='the switch, the deleted times and the revision a change needs')
    show_parser.add_argument('uid')
    show_parser.set_defaults(handler=show)
    if mode() is not Mode.ON:
        return

    set_parser = actions.add_parser('set', help='add one: only for a deleted period or for everything so far')
    set_parser.add_argument('uid')
    what = set_parser.add_mutually_exclusive_group(required=True)
    what.add_argument('--everything', action='store_true', help='everything recorded before --before')
    what.add_argument('--from', dest='start', type=_time, help='the start of the deleted period')
    set_parser.add_argument('--before', dest='end', type=_time, required=True, help='when the deleted time ends')
    set_parser.add_argument('--revision', type=int, help='for --apply: as the run without it prints under "before"')
    set_parser.set_defaults(handler=place)

    lift_parser = actions.add_parser('lift', help='take one back: sound of that time is accepted again')
    lift_parser.add_argument('uid')
    lift_parser.add_argument('--index', type=int, required=True, help='as show prints it')
    lift_parser.add_argument('--revision', type=int, required=True, help='as show prints it')
    lift_parser.set_defaults(handler=lift)

    rebuild_parser = actions.add_parser('rebuild', help='build what was held once more, if lift did not finish that')
    rebuild_parser.add_argument('uid')
    rebuild_parser.set_defaults(handler=rebuild)
