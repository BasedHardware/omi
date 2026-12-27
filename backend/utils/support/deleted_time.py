"""``deleted-time`` commands: the time an owner deleted, so that older sound does not come back.

Only for an owner who erased a period or everything and keeps the account. Output, errors and the audit record
name no account.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
import re
from typing import Any, Callable, TypeVar

from config.deleted_time import MARGIN_SECONDS, Mode, mode, parse
from database import deleted_time_changes
from database.account_deletion_marker import account_deletion_firestore_client
from database.support_actions import ActionContext, ActionRecord, digest

T = TypeVar('T')

# A case number, never a word, a sentence or an email address: it is stored with the time.
_CASE = re.compile(r'(?=.*\d)[A-Za-z0-9#_-]{1,64}')
# Earliest possible erasure. Operators must also verify an uninterrupted alarm-free hour across the fleet.
_WAIT_BEFORE_ERASING = timedelta(hours=1)
# The shortest rule by which the Go servers' storage deletes a copy (backend-go/deploy/workerd/README.md). workerd writes the
# copy of what waits anew each day, so this date moves on for as long as that works.
_COPY_KEPT = timedelta(days=7)
# A name carries whole seconds and a length is measured again, so a file is let through with this much around it.
_SLACK = timedelta(seconds=5)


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
    'the switch is the one where this command runs: it cannot see the servers. A time is in force only if each of them '
    'runs a version with this feature and has it on: check that first',
    f'sound up to {MARGIN_SECONDS / 3600:.0f} hours outside such a time waits too, and so does all sound without a proven '
    'date. It is neither published nor erased: look at "held" each day',
    'this stops sound that arrives from now on. What the servers already have must be erased, and nothing before the '
    'time under erase_nothing_before',
    f'a live connection is not stopped. Before anything is erased a person must look at the {MARGIN_SECONDS / 3600:.0f} '
    'hours after the time ends and at the first live connection of each device after it ("held" lists those as '
    '"connection")',
)


def _standing(document: dict[str, Any]) -> dict[str, Any]:
    shown = {'switch': mode().value, **_shown(document)}
    if not document['spans']:
        return {**shown, 'notes': [_NOTES[0]]}
    ready = max(row['set_at'] for row in document['spans']) + _WAIT_BEFORE_ERASING
    return {**shown, 'erase_nothing_before': ready, 'notes': list(_NOTES)}


def _shown(document: dict[str, Any]) -> dict[str, Any]:
    def rows(name: str) -> list[dict[str, Any]]:
        fields = ('start', 'end', 'set_at', 'case')
        return [{'index': at, **{key: row.get(key) for key in fields}} for at, row in enumerate(document[name])]

    shown = {'revision': document['revision'], 'spans': rows('spans'), 'let_through': rows('passes')}
    items = [{key: row.get(key) for key in ('item', 'set_at', 'case')} for row in document['items']]
    return {**shown, 'items_let_through': items, 'taken_back': rows('lifted')}


def _guarded(call: Callable[[], T]) -> T:
    try:
        return call()
    except deleted_time_changes.DeletedTimeRefused as refusal:
        raise DeletedTimeCommandError(str(refusal)) from None
    except Exception as error:  # noqa: BLE001 - a Firestore error can carry the document path
        raise DeletedTimeCommandError(f'the time could not be read or written: {type(error).__name__}') from None


def _change(
    args: argparse.Namespace, ctx: ActionContext, record: ActionRecord, change: Callable[..., dict[str, Any]], **given
) -> dict[str, Any]:
    if not _CASE.fullmatch(ctx.ticket.strip()):
        raise DeletedTimeCommandError('--ticket must be the case number')
    if '@' in ctx.actor:
        raise DeletedTimeCommandError('--actor must be a name, not an email address')
    looked = {'revision': args.revision, 'now': _now(), 'apply': ctx.apply, 'client': _firestore_client()}
    result = _guarded(lambda: change(args.uid, **looked, **given))
    record.before_digest = digest(result['before'])
    record.after_digest = digest(result['after'] if ctx.apply else result['before'])
    record.summary = {'changed': result['changed'] and ctx.apply, 'spans': len(result['after']['spans'])}
    return {
        'dry_run': not ctx.apply,
        'changed': result['changed'],
        'before': _shown(result['before']),
        'after': _standing(result['after']),
    }


def _who(ctx: ActionContext) -> dict[str, str]:
    return {'case': ctx.ticket.strip(), 'set_by': ctx.actor.strip()}


def show(args: argparse.Namespace, _ctx: ActionContext, record: ActionRecord) -> dict[str, Any]:
    document = _guarded(lambda: deleted_time_changes.read_document(args.uid, client=_firestore_client()))
    record.summary = {'spans': len(document['spans'])}
    return _standing(document)


def held(args: argparse.Namespace, _ctx: ActionContext, record: ActionRecord) -> dict[str, Any]:
    """Times, lengths, devices and reasons. Nothing of what was said."""
    client = _firestore_client()
    try:
        account = parse(_guarded(lambda: deleted_time_changes.read_document(args.uid, client=client)))
    except DeletedTimeCommandError:
        # Review rows have an independent storage deadline even when the account cannot be read.
        account = None
    rows = _guarded(lambda: deleted_time_changes.held_rows(args.uid, client=client, after=args.after))
    record.summary = {'held': len(rows)}
    more = {'next': rows[-1]['item']} if len(rows) == deleted_time_changes.PAGE else {}
    if account is None:
        more['warning'] = 'Account unreadable. Do not release or erase anything. Check copy deadlines now.'
    shown = sorted((_line(account, row) for row in rows), key=lambda line: str(line.get('last_at')), reverse=True)
    return {'held': shown, 'complete': not more, **more}


def _line(account: Any, row: dict[str, Any]) -> dict[str, Any]:
    start, seconds = row.get('start'), row.get('seconds')
    line = {key: row.get(key) for key in ('what', 'device', 'source', 'own_provider', 'reason', 'last_at')}
    if row.get('what') != 'connection':
        line.update(
            seconds=seconds, waits=deleted_time_changes.waits(account, row) if account is not None else 'unknown'
        )
        if not deleted_time_changes.has_time(row):
            line['item'] = row['item']
    if isinstance(row.get('stored_at'), datetime):
        line['copy_kept_until'] = row['stored_at'] + _COPY_KEPT
    if start is not None:
        begun = datetime.fromtimestamp(start, timezone.utc)
        line['from'] = begun - _SLACK if seconds else begun
        if seconds:
            line['before'] = begun + timedelta(seconds=seconds) + _SLACK
    return {key: value for key, value in line.items() if value is not None}


def place(args: argparse.Namespace, ctx: ActionContext, record: ActionRecord) -> dict[str, Any]:
    given = {'start': args.start, 'end': args.end, 'everything': args.everything, **_who(ctx)}
    return _change(args, ctx, record, deleted_time_changes.set_span, **given)


def let_through(args: argparse.Namespace, ctx: ActionContext, record: ActionRecord) -> dict[str, Any]:
    if args.item is not None:
        if args.start is not None or args.end is not None:
            raise DeletedTimeCommandError('name one item, or a time with --from and --before')
        change, given = deleted_time_changes.let_item_through, {'item': args.item}
    else:
        if args.start is None or args.end is None:
            raise DeletedTimeCommandError('a time needs both --from and --before')
        change, given = deleted_time_changes.let_through, {'start': args.start, 'end': args.end}
    stored: dict[str, Any] = {}

    def noted(*asked: Any, **named: Any) -> dict[str, Any]:
        stored.update(change(*asked, **named))
        return stored

    answer = _change(args, ctx, record, noted, **given, **_who(ctx))
    before, after = (parse(stored[name]) for name in ('before', 'after'))
    rows = _guarded(lambda: list(deleted_time_changes.all_held_rows(args.uid, client=_firestore_client())))
    sound = [row for row in rows if row.get('what') != 'connection']
    opens = [
        row for row in sound if deleted_time_changes.waits(before, row) and not deleted_time_changes.waits(after, row)
    ]
    # A time knows no device: what another one recorded then goes through as well, also what was not sent yet.
    return {**answer, 'opens': [_line(after, row) for row in opens]}


def lift(args: argparse.Namespace, ctx: ActionContext, record: ActionRecord) -> dict[str, Any]:
    return _change(args, ctx, record, deleted_time_changes.lift_span, index=args.index)


def register(groups: Any) -> None:
    """While the switch is off the tool knows only ``show``, which says so and writes nothing."""
    group = groups.add_parser('deleted-time', help='the time an owner deleted, so older sound does not come back')
    actions = group.add_subparsers(dest='action', required=True)

    def action(name: str, handler: Callable[..., dict[str, Any]], text: str) -> argparse.ArgumentParser:
        parser = actions.add_parser(name, help=text)
        parser.add_argument('uid')
        parser.set_defaults(handler=handler)
        return parser

    action('show', show, 'the switch, the deleted times and the revision a change needs')
    if mode() is not Mode.ON:
        return
    held_parser = action('held', held, 'what waits: time, length, device and reason, and what let-through needs')
    held_parser.add_argument('--after', help='for the next page: what this one prints under "next"')

    revision = 'for --apply: as the run without it prints under "before"'
    set_parser = action('set', place, 'add one: only for a deleted period or for everything so far')
    what = set_parser.add_mutually_exclusive_group(required=True)
    what.add_argument('--everything', action='store_true', help='everything recorded before --before')
    what.add_argument('--from', dest='start', type=_time, help='the start of the deleted period')
    pass_parser = action('let-through', let_through, 'accept what lies whole in this time, or one item, at any age')
    pass_parser.add_argument('--from', dest='start', type=_time, help='as held prints it')
    pass_parser.add_argument(
        '--item', help='instead of a time: the item that held prints for sound or text without one'
    )
    for parser, needed in ((set_parser, True), (pass_parser, False)):
        parser.add_argument('--before', dest='end', type=_time, required=needed, help='when this time ends')
        parser.add_argument('--revision', type=int, help=revision)

    lift_parser = action('lift', lift, 'take one back: sound of that time is accepted again')
    lift_parser.add_argument('--index', type=int, required=True, help='as show prints it')
    lift_parser.add_argument('--revision', type=int, help=revision)
