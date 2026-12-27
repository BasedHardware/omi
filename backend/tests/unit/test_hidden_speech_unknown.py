"""What is unknown about hidden speech neither erases it nor brings it back (conversations_v3_hidden_speech.py)."""

import random
from contextlib import suppress
from datetime import datetime, timedelta, timezone

import pytest

from database import conversations_v3 as store, conversations_v3_hidden_speech as term, deleted_intervals
from database.batch_go_privacy import StillInGo
from database.conversation_disclosure import disclose
from tests.unit.fixtures.deleted_copies_owner import (  # noqa: F401 -- owner is a fixture
    FIRST,
    MARK,
    OTHER,
    at,
    cards_after,
    owner,
    recording,
    words,
)
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestoreDocument
from tests.unit.test_hidden_speech_term import (  # noqa: F401 -- go and sweep are fixtures
    DAY,
    HOLD,
    LIST_SENT,
    go,
    sweep,
    until,
)
from utils.conversations.v3 import deleted_copies, metrics, service

ACCOUNT = ('users', 'u')
SECOND = ('users', 'u', 'deleted_conversations', 'second')
ACCOUNTS = {
    'no settings': None,
    'cloud sync on': {'private_cloud_sync_enabled': True},
    'cloud sync off': {'private_cloud_sync_enabled': False},
    'cloud sync unknown': {'private_cloud_sync_enabled': None},
    'E2EE': {'data_protection_level': 'e2ee'},
    'E2EE and cloud sync off': {'data_protection_level': 'e2ee', 'private_cloud_sync_enabled': False},
    'protection changes': {'data_protection_level': 'e2ee', 'migration_status': {'target_level': 'enhanced'}},
}


def hidden(client):
    return [(span['start'], span['end']) for span in client.rows[OTHER]['v3_hidden_spans']]


def late(reason):
    return metrics.HIDDEN_SPEECH_LATE.labels(reason)._value.get()


@pytest.mark.asyncio
@pytest.mark.parametrize('account', ACCOUNTS.values(), ids=ACCOUNTS.keys())
async def test_before_the_first_list_nothing_of_anybody_is_erased(owner, monkeypatch, sweep, account):  # noqa: F811
    """The first list switches the erasure on. Until then no setting and no time does it."""
    await cards_after(owner, monkeypatch, recording(words(2, 58), words(60.5, 63)))
    if account is not None:
        owner.rows[ACCOUNT] = account
    before, over = dict(owner.rows[OTHER]), until(owner)
    assert await sweep(datetime.now(timezone.utc).replace(minute=0), None) == ([], 0)
    for days in (0, 1, 40, 400):
        assert await sweep(over + days * DAY, None) == (['no_list'], 0)
        assert owner.rows[OTHER] == {**before, 'v3_hidden_until': over + (days + 1) * DAY}


@pytest.mark.asyncio
@pytest.mark.parametrize('account', ACCOUNTS.values(), ids=ACCOUNTS.keys())
async def test_no_setting_ends_the_term_early(owner, monkeypatch, sweep, account):  # noqa: F811
    """One switch must not erase for good."""
    await cards_after(owner, monkeypatch, recording(words(2, 58)))
    if account is not None:
        owner.rows[ACCOUNT] = account
    before, over = dict(owner.rows[OTHER]), until(owner)
    now = datetime.now(timezone.utc).replace(minute=0)
    while now < over:
        assert await sweep(now) == ([], 0) and owner.rows[OTHER] == before
        now += DAY
    assert await sweep(over) == (['erased'], 0)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'path,row,outcome',
    [
        (('legal_holds', 'u'), HOLD, 'legal_hold'),
        (('account_deletions', 'u'), {'wipe_status': 'pending_deletion'}, 'owner_deleting'),
        (('timed_erasure_keeps', 'u'), {'listed_at': at(0)}, 'listed'),
    ],
    ids=['legal hold', 'account deletion', 'list'],
)
async def test_what_begins_while_the_end_asks_go_stops_it(
    owner, monkeypatch, sweep, go, path, row, outcome
):  # noqa: F811
    """Go is asked before the transaction of the cut, and that can take seconds."""
    await cards_after(owner, monkeypatch, recording(words(2, 58)))
    before, over = dict(owner.rows[OTHER]), until(owner)
    go['still_in_go'] = lambda *_: owner.rows.update({path: row}) or StillInGo()
    assert await sweep(over) == ([outcome], 0)
    assert owner.rows[OTHER] == {**before, 'v3_hidden_until': over + DAY}
    del owner.rows[path]
    go['still_in_go'] = lambda *_: StillInGo()
    assert await sweep(over + DAY) == (['erased'], 0)


@pytest.mark.asyncio
async def test_what_stops_the_end_is_read_in_the_transaction_of_the_cut(owner, monkeypatch, sweep):  # noqa: F811
    """Firestore then repeats the cut when one of them changes before the commit."""
    await cards_after(owner, monkeypatch, recording(words(2, 58)))
    read, plain = set(), StrictFirestoreDocument.get

    def get(self, *args, transaction=None, **kwargs):
        if transaction is not None:
            read.add(self.path)
        return plain(self, *args, transaction=transaction, **kwargs)

    monkeypatch.setattr(StrictFirestoreDocument, 'get', get)
    assert await sweep(until(owner)) == (['erased'], 0)
    stops = {('legal_holds', 'u'), ('account_deletions', 'u'), ('timed_erasure_keeps', 'u'), LIST_SENT}
    assert stops | {MARK, OTHER} <= read


@pytest.mark.asyncio
async def test_an_account_that_its_owner_kept_goes_on(owner, monkeypatch, sweep):  # noqa: F811
    await cards_after(owner, monkeypatch, recording(words(2, 58)))
    owner.rows['account_deletions', 'u'] = {'wipe_status': 'cancelled'}
    assert await sweep(until(owner)) == (['erased'], 0)


@pytest.mark.asyncio
async def test_a_deletion_whose_mark_is_gone_is_neither_erased_nor_shown(owner, monkeypatch, sweep):  # noqa: F811
    await cards_after(owner, monkeypatch, recording(words(2, 58)))
    mark = owner.rows.pop(MARK)
    before, over = dict(owner.rows[OTHER]), until(owner)
    for days in range(3):
        assert await sweep(over + days * DAY) == (['mark_gone'], 0)
        assert owner.rows[OTHER] == {**before, 'v3_hidden_until': over + (days + 1) * DAY}
        assert not await cards_after(owner, monkeypatch, owner.rows[OTHER]), 'a pass shows it'
        assert hidden(owner) == [(at(2), at(58))] and until(owner) == over
    owner.rows[MARK] = {**mark, 'late_sound_shown_at': at(4000)}
    assert await sweep(over + 3 * DAY) == (['pass_owed'], 0)
    assert list(await cards_after(owner, monkeypatch, owner.rows[OTHER])) == [(2, 58)]


@pytest.mark.asyncio
@pytest.mark.parametrize('compared', [True, False], ids=['compared again', 'cannot be compared'])
async def test_a_span_that_names_no_deletion_is_neither_erased_nor_shown(
    owner, monkeypatch, sweep, compared
):  # noqa: F811
    await cards_after(owner, monkeypatch, recording(words(2, 58)))
    owner.rows[OTHER]['v3_hidden_spans'][0]['deleted_by'] = []
    over = until(owner)
    if not compared:
        del owner.rows[FIRST]
    assert not await cards_after(owner, monkeypatch, owner.rows[OTHER])
    assert hidden(owner) == [(at(2), at(58))] and until(owner) == over
    assert await sweep(over) == (['mark_gone'], 0)
    owner.rows[MARK]['late_sound_shown_at'] = at(4000)
    assert not await cards_after(owner, monkeypatch, owner.rows[OTHER]), 'nobody knows that it was this one'
    assert await sweep(over + DAY) == (['mark_gone'], 0)


def odd(change):
    def write(row):
        (span,) = row['v3_hidden_spans']
        change(span)

    return write


UNREADABLE = {
    'text': lambda row: row.update(v3_hidden_spans='text'),
    'a part is text': lambda row: row.update(v3_hidden_spans=['text']),
    'no part': lambda row: row.update(v3_hidden_spans=[]),
    'no parts at all': lambda row: row.pop('v3_hidden_spans'),
    'no start': odd(lambda span: span.pop('start')),
    'an odd end': odd(lambda span: span.update(end='soon')),
    'the end before the start': odd(lambda span: span.update(end=at(1))),
    'no end of the wait': odd(lambda span: span.pop('until')),
    'no deletions': odd(lambda span: span.pop('deleted_by')),
    'odd deletions': odd(lambda span: span.update(deleted_by=5)),
    'a deletion without a name': odd(lambda span: span.update(deleted_by=[None])),
    'an odd deletion beside a good one': odd(lambda span: span.update(deleted_by=[*span['deleted_by'], 5])),
}


@pytest.mark.asyncio
@pytest.mark.parametrize('compared', [True, False], ids=['compared again', 'cannot be compared'])
@pytest.mark.parametrize('codes', ['', None, 5, 'kept'], ids=['no code', 'none', 'odd codes', 'its code'])
@pytest.mark.parametrize('change', UNREADABLE.values(), ids=UNREADABLE.keys())
async def test_hidden_speech_that_cannot_be_read_stays_as_it_is(
    owner, monkeypatch, sweep, change, codes, compared
):  # noqa: F811
    """It is neither shown nor erased, somebody hears of it in time, and once it is repaired all goes on."""
    shown = await cards_after(owner, monkeypatch, recording(words(2, 58), words(100, 158)))
    assert list(shown) == [(100, 158)]
    row = owner.rows[OTHER]
    good, over = {key: row[key] for key in ('v3_hidden_spans', 'v3_hidden_lines')}, until(owner)
    good['v3_hidden_spans'] = [dict(span) for span in good['v3_hidden_spans']]
    change(row)
    if codes != 'kept':
        row['v3_hidden_lines'] = codes
    if not compared:
        del owner.rows[FIRST]
    before = {key: row.get(key) for key in good}
    assert list(await cards_after(owner, monkeypatch, row)) == [(100, 158)]
    row = owner.rows[OTHER]
    monkeypatch.setattr('database.conversation_tombstones.is_deleted', lambda uid, cid: (*MARK[:3], cid) in owner.rows)
    assert row['v3_hides_speech'] is True and {key: row.get(key) for key in good} == before
    assert disclosed(row) == [100]

    soon = until(owner)
    assert soon < over and soon <= datetime.now(timezone.utc) + DAY
    failed = late('failed') + late('mark_gone')
    for when in (soon, over, over + DAY + timedelta(minutes=5)):
        outcomes, failures = await sweep(when)
        assert outcomes in ([], ['mark_gone']) and len(outcomes) + failures == 1
    assert late('failed') + late('mark_gone') > failed and 'deleted_spans' not in owner.rows[OTHER]

    owner.rows[OTHER].update(good, v3_hidden_until=soon)
    assert await sweep(soon) == (['pass_owed'], 0), 'the builder has not read it since'
    owner.rows[OTHER]['v3_hidden_until'] = soon
    assert list(await cards_after(owner, monkeypatch, owner.rows[OTHER])) == [(100, 158)]
    assert await sweep(soon) == (['changed'], 0) and until(owner) == over, 'the wait is as long as before'
    assert await sweep(over) == (['cut'], 0) and until(owner) is None
    assert hidden(owner) == [] and owner.rows[OTHER]['deleted_spans'][0]['until'] == over


def disclosed(row):
    return [line['start'] for line in disclose('u', {**row, 'id': 'other'}).row['transcript_segments']]


@pytest.mark.asyncio
async def test_new_speech_of_a_recording_with_unreadable_hidden_speech_is_shown(owner, monkeypatch):  # noqa: F811
    """Its codes tell the hidden lines from the others. A line that another deletion took since gets a code too."""
    await cards_after(owner, monkeypatch, recording(words(2, 58)))
    row, codes = owner.rows[OTHER], owner.rows[OTHER]['v3_hidden_lines']
    row.update(
        v3_hidden_spans='text', transcript_segments=recording(words(2, 58), words(300, 358))['transcript_segments']
    )
    assert list(await cards_after(owner, monkeypatch, row)) == [(300, 358)]
    assert owner.rows[OTHER]['v3_hidden_lines'] == codes

    row = owner.rows[OTHER]
    owner.rows[SECOND] = {**owner.rows[MARK], **{key: at(400) for key in ('created_at', 'started_at')}}
    owner.rows[SECOND]['finished_at'] = at(460)
    owner.rows[FIRST]['deleted_spans'].append({'conversation_id': 'second', 'start': at(400), 'end': at(460)})
    lines = words(2, 58), words(300, 358), words(402, 458)
    row['transcript_segments'] = recording(*lines)['transcript_segments']
    assert list(await cards_after(owner, monkeypatch, row)) == [(300, 358)]
    assert len(owner.rows[OTHER]['v3_hidden_lines']) == 2 * len(codes)
    del owner.rows[FIRST]
    assert list(await cards_after(owner, monkeypatch, owner.rows[OTHER])) == [(300, 358)], 'also without a comparison'


DAMAGED = {
    'cut short': lambda codes: codes[:5],
    'in capitals': str.upper,
    'no code': lambda codes: 'no code!',
}
OF_ANOTHER_LINE = {'of another line': lambda codes: '0' * 8}


@pytest.mark.asyncio
@pytest.mark.parametrize('damage', [*DAMAGED.values(), *OF_ANOTHER_LINE.values()], ids=[*DAMAGED, *OF_ANOTHER_LINE])
async def test_a_damaged_code_shows_nothing(owner, monkeypatch, damage):  # noqa: F811
    await cards_after(owner, monkeypatch, recording(words(2, 58)))
    row = owner.rows[OTHER]
    codes = damage(row['v3_hidden_lines'])
    assert codes != row['v3_hidden_lines']
    row.update(v3_hidden_spans='text', v3_hidden_lines=codes)
    assert not await cards_after(owner, monkeypatch, row)
    del owner.rows[FIRST]
    assert not await cards_after(owner, monkeypatch, owner.rows[OTHER]), 'also without a comparison'
    assert owner.rows[OTHER]['v3_hidden_lines'].startswith(codes)


@pytest.mark.asyncio
@pytest.mark.parametrize('gone', [MARK, FIRST], ids=['no mark', 'no deleted recording'])
@pytest.mark.parametrize('damage', [*DAMAGED.values(), lambda codes: None], ids=[*DAMAGED, 'none'])
async def test_a_damaged_code_beside_good_parts_shows_nothing(owner, monkeypatch, damage, gone):  # noqa: F811
    """A line that covers a part of the hidden one arrived with it, so only the code still tells that it is hidden."""
    lines = recording(words(2, 40), words(50, 76), words(62, 110))
    assert list(await cards_after(owner, monkeypatch, lines)) == [(62, 110)]
    row = owner.rows[OTHER]
    row['v3_hidden_lines'] = damage(row['v3_hidden_lines'])
    del owner.rows[gone]
    for _ in range(2):
        assert list(await cards_after(owner, monkeypatch, owner.rows[OTHER])) == [(62, 110)]


@pytest.mark.asyncio
@pytest.mark.parametrize('others', [(), (words(100, 158),)], ids=['shows nothing', 'shows another conversation'])
@pytest.mark.parametrize('damage', [*DAMAGED.values(), lambda codes: None], ids=[*DAMAGED, 'none'])
async def test_the_end_of_the_term_takes_nothing_beside_a_damaged_code(
    owner, monkeypatch, sweep, damage, others
):  # noqa: F811
    """New speech is hidden with the rest then, and nobody deleted it. It is shown once the code is repaired: the sweep
    asks for that pass, and ends the term after it."""
    await cards_after(owner, monkeypatch, recording(words(2, 58), *others))
    row, over = owner.rows[OTHER], until(owner)
    code, row['v3_hidden_lines'] = row['v3_hidden_lines'], damage(row['v3_hidden_lines'])
    row['transcript_segments'] = recording(words(2, 58), *others, words(300, 358))['transcript_segments']
    assert len(await cards_after(owner, monkeypatch, row)) == len(others)
    told = late('mark_gone')
    for when in (over, over + DAY + timedelta(minutes=5)):
        assert await sweep(when) == (['mark_gone'], 0)
    row = owner.rows[OTHER]
    assert late('mark_gone') > told and 'deleted_spans' not in row and not row.get('v3_audio_purge_pending')

    row['v3_hidden_lines'] = code
    for when in (over + 3 * DAY, over + 5 * DAY):
        assert await sweep(when) == (['pass_owed'], 0)
    assert owner.rows[OTHER]['v3_pending'] and 'deleted_spans' not in owner.rows[OTHER]
    shown = await cards_after(owner, monkeypatch, owner.rows[OTHER])
    assert max(end for _, end in shown) == 358 and min(start for start, _ in shown) >= 100
    assert await sweep(over + 7 * DAY) == (['cut'], 0)
    assert owner.rows[OTHER]['claims'] and not owner.rows[OTHER].get('v3_audio_purge_pending')


async def _new_speech_that_nobody_can_judge(owner, monkeypatch, *more):
    """The codes of what is hidden are damaged when it arrives, and repaired after that pass."""
    await cards_after(owner, monkeypatch, recording(words(2, 58), words(100, 158), finished_at=at(2400)))
    row = owner.rows[OTHER]
    code, row['v3_hidden_lines'] = row['v3_hidden_lines'], row['v3_hidden_lines'][:5]
    row['transcript_segments'] = recording(words(2, 58), words(100, 158), *more)['transcript_segments']
    assert list(await cards_after(owner, monkeypatch, row)) == [(100, 158)]
    owner.rows[OTHER]['v3_hidden_lines'] = code


async def _opens(owner):
    ((path, card),) = [(path, row) for path, row in owner.rows.items() if row.get('v3_derived')]
    card['v3_unlocked'] = True
    assert await service.reconcile('u', on_open=True, promote_llm=True, conversation_id=path[-1])
    assert owner.rows[OTHER]['v3_hidden_unread'] is True


@pytest.mark.asyncio
@pytest.mark.parametrize('reopened', [False, True], ids=['still deleted', 'opened by an operator'])
async def test_opening_a_conversation_leaves_the_new_speech_owed(owner, monkeypatch, sweep, reopened):  # noqa: F811
    """That pass shows only the conversation that was opened."""
    await _new_speech_that_nobody_can_judge(owner, monkeypatch, words(2000, 2058))
    if reopened:
        owner.rows[MARK]['late_sound_shown_at'] = at(4000)
    await _opens(owner)

    assert await sweep(until(owner)) == (['pass_owed'], 0)
    shown = await cards_after(owner, monkeypatch, owner.rows[OTHER])
    assert sorted(shown) == [(2 if reopened else 100, 158), (2000, 2058)]
    assert owner.rows[OTHER]['v3_hidden_unread'] is False


@pytest.mark.asyncio
@pytest.mark.parametrize('dies', [False, True], ids=['opened', 'died between two batches'])
@pytest.mark.parametrize('gone', ['mark', 'recording', 'clock', 'hold'])
async def test_what_such_a_pass_hides_keeps_its_deletion(owner, monkeypatch, sweep, gone, dies):  # noqa: F811
    """What it hid stays hidden when nothing else says so any more."""
    await _new_speech_that_nobody_can_judge(owner, monkeypatch, words(402, 458), words(2000, 2058))
    owner.rows[SECOND] = {
        **owner.rows[MARK],
        **dict.fromkeys(('created_at', 'started_at'), at(400)),
        'finished_at': at(460),
    }
    owner.rows[FIRST]['deleted_spans'].append({'conversation_id': 'second', 'start': at(400), 'end': at(460)})
    if dies:
        with monkeypatch.context() as patched:
            split, renew, batches = store.partition_rows, store.leases.renew, []

            def between(*args, **kwargs):
                batches.append(owner.rows[OTHER].get('v3_hidden_spans'))
                if len(batches[-1]) > 1:
                    raise RuntimeError('the pass dies here')
                return renew(*args, **kwargs)

            patched.setattr(
                store, 'partition_rows', lambda *a, **k: [[pair] for batch in split(*a, **k) for pair in batch]
            )
            patched.setattr(store.leases, 'renew', between)
            owner.rows[OTHER]['v3_pending'] = True
            with suppress(RuntimeError):
                await service.reconcile('u')
        assert (
            len(batches[-1]) > 1 and owner.rows[OTHER]['v3_pending'] and owner.rows[OTHER]['v3_hidden_unread'] is True
        )
        for path in [path for path in owner.rows if 'lease' in path[-2]]:
            del owner.rows[path]
    else:
        await _opens(owner)
    assert deleted_copies.hidden_by(owner.rows[OTHER]) == ['gone', 'second']

    if gone == 'mark':
        del owner.rows[SECOND]
    elif gone == 'recording':
        del owner.rows[FIRST]
    elif gone == 'clock':
        owner.rows[FIRST]['capture_time_trust'] = 'untrusted'
    else:
        owner.rows[SECOND]['legal_hold_deferred'] = True
    shown = await cards_after(owner, monkeypatch, owner.rows[OTHER])
    assert sorted(shown) == [(100, 158), (2000, 2058)] and owner.rows[OTHER]['v3_hidden_unread'] is False


@pytest.mark.parametrize('spans', [[{'conversation_id': 'x'}], ['x'], 'text'])
def test_an_odd_cut_does_not_clear_what_is_hidden(owner, spans):  # noqa: F811
    held = {**recording(words(2, 58), deleted_spans=spans), 'id': 'other', 'v3_hides_speech': True}
    deleted_copies.find(owner, 'u', [held])
    assert deleted_copies.hides_speech(held)
    written = deleted_copies.stored(held, [], at(9000))
    assert written == {'v3_hides_speech': True, 'v3_hidden_until': at(9000) + DAY, 'v3_hidden_unread': True}


@pytest.mark.asyncio
@pytest.mark.parametrize('compared', [True, False], ids=['compared', 'not compared'])
async def test_a_recording_without_its_start_keeps_what_is_hidden(owner, monkeypatch, sweep, compared):  # noqa: F811
    await cards_after(owner, monkeypatch, recording(words(2, 58)))
    row, over = owner.rows[OTHER], until(owner)
    kept = {key: row[key] for key in ('v3_hides_speech', 'v3_hidden_spans', 'v3_hidden_lines')}
    start, row['started_at'] = row['started_at'], None
    if compared:
        held = {**row, 'id': 'other'}
        deleted_copies.find(owner, 'u', [held])
        row.update(deleted_copies.stored(held, [], at(9000)))
    else:
        # The builder has no lines of it to compare then.
        assert not await cards_after(owner, monkeypatch, row)
    row = owner.rows[OTHER]
    assert {key: row[key] for key in kept} == kept and row['v3_hidden_unread'] is True

    del owner.rows[MARK]
    row['started_at'] = start
    assert not await cards_after(owner, monkeypatch, row)
    assert await sweep(over) == (['mark_gone'], 0)


@pytest.mark.asyncio
async def test_a_text_that_cannot_be_decoded_for_a_while_keeps_what_is_hidden(owner, monkeypatch, sweep):  # noqa: F811
    """The builder stores such a recording without comparing it."""
    await cards_after(owner, monkeypatch, recording(words(2, 58)))
    before, over, plain = dict(owner.rows[OTHER]), until(owner), store.decode_row

    def decode_row(uid, snapshot, **kwargs):
        if snapshot.id == OTHER[-1]:
            raise ValueError('no key')
        return plain(uid, snapshot, **kwargs)

    with monkeypatch.context() as patched:
        patched.setattr(store, 'decode_row', decode_row)
        assert not await cards_after(owner, patched, owner.rows[OTHER])
    row = owner.rows[OTHER]
    assert row['v3_hidden_unread'] is True and row['v3_hidden_until'] < over
    assert all(row[key] == before[key] for key in ('v3_hides_speech', 'v3_hidden_spans', 'v3_hidden_lines'))

    # Nothing but what is stored can hide it now.
    del owner.rows[MARK]
    assert not await cards_after(owner, monkeypatch, row)
    assert owner.rows[OTHER]['v3_hidden_spans'] == before['v3_hidden_spans']
    assert owner.rows[OTHER]['v3_hidden_unread'] is False
    assert await sweep(over) == (['mark_gone'], 0)


OVERLAPS = {
    'two speakers at the end': [(2, 40), (50, 76), (66, 72)],
    'two speakers at the start': [(-14, 12), (-12, -8), (20, 58)],
    'a line without length at the end': [(2, 40), (50, 78), (64.9995, 64.9995), (65.0005, 72)],
}


@pytest.mark.asyncio
@pytest.mark.parametrize('lines', OVERLAPS.values(), ids=OVERLAPS.keys())
async def test_a_part_of_a_hidden_line_after_the_deleted_time_goes_with_its_line(
    owner, monkeypatch, sweep, lines
):  # noqa: F811
    """A line that stays parts it, and one of the parts has no deleted time."""
    begin = min(low for low, _ in lines)
    said = [words(low - begin, high - begin) for low, high in lines]
    await cards_after(owner, monkeypatch, recording(*said, started_at=at(begin)))
    spans = owner.rows[OTHER]['v3_hidden_spans']
    assert len(spans) > 1 and all(span['deleted_by'] == ['gone'] for span in spans)
    assert await sweep(until(owner)) == (['cut'], 0)


@pytest.mark.asyncio
async def test_such_a_part_has_only_the_deletion_of_its_own_line(owner, monkeypatch):  # noqa: F811
    """One line that touches it was hidden by another deletion for longer, and one for less."""
    now, third = datetime.now(timezone.utc), (*SECOND[:-1], 'third')
    times = {MARK: (40, 60, 1), SECOND: (0, 10, 0), third: (100, 110, 2)}
    for path, (begin, end, days) in times.items():
        ends = {'started_at': at(begin), 'finished_at': at(end), 'deleted_at': now - days * DAY}
        owner.rows[path] = {**owner.rows[MARK], **ends}
    owner.rows[FIRST]['deleted_spans'] = [
        {'conversation_id': path[-1], 'start': at(begin), 'end': at(end)} for path, (begin, end, _) in times.items()
    ]
    lines = words(0, 128), words(90, 132), words(131, 200)
    await cards_after(owner, monkeypatch, recording(*lines, started_at=at(-60)))
    longer, own, less = owner.rows[OTHER]['v3_hidden_spans']
    assert own == {'start': at(68.001), 'end': at(72), 'deleted_by': ['gone'], 'until': now + 25 * DAY}
    assert longer['until'] == now + 26 * DAY and less['until'] == now + 24 * DAY, 'a second pass changes none'


@pytest.mark.asyncio
@pytest.mark.parametrize('seed', range(8))
async def test_every_hidden_part_names_its_deletion(owner, monkeypatch, seed):  # noqa: F811
    """Whatever the lines are: a part without a name would never be erased."""
    dice, parts = random.Random(seed), 0
    for _ in range(5):
        lines = [(low, low + dice.choice([0, 0.001, 1, 6, 25])) for low in (dice.uniform(0, 90) for _ in range(6))]
        await cards_after(owner, monkeypatch, recording(*(words(low, high) for low, high in sorted(lines))))
        spans = owner.rows[OTHER].get('v3_hidden_spans') or []
        assert all(span['deleted_by'] == ['gone'] for span in spans), lines
        parts += len(spans)
    assert parts >= 5


@pytest.mark.asyncio
async def test_a_claim_without_its_time_stops_the_end(owner, monkeypatch, sweep):  # noqa: F811
    """Nobody can tell what a conversation shows of it."""
    await cards_after(owner, monkeypatch, recording(words(2, 58)))
    owner.rows[OTHER]['claims'] = [{'conversation_id': 'card'}]
    before, over = dict(owner.rows[OTHER]), until(owner)
    assert await sweep(over) == ([], 1)
    assert owner.rows[OTHER] == {**before, 'v3_hidden_until': over + DAY}


NOT_COMPARED = {
    'many conversations near it': lambda client, monkeypatch: monkeypatch.setattr(deleted_intervals, 'ROW_PAGE', 1),
    'the deleted recording is gone': lambda client, _: client.rows.pop(FIRST),
    'an untrusted clock': lambda client, _: client.rows[OTHER].update(capture_time_trust='untrusted'),
    'no device': lambda client, _: client.rows[OTHER].update(client_device_id=None),
    'a legal hold at the deletion': lambda client, _: client.rows[MARK].update(legal_hold_deferred=True),
}


@pytest.mark.asyncio
@pytest.mark.parametrize('change', NOT_COMPARED.values(), ids=NOT_COMPARED.keys())
async def test_a_pass_that_cannot_compare_the_recording_brings_nothing_back(owner, monkeypatch, change):  # noqa: F811
    await cards_after(owner, monkeypatch, recording(words(2, 58)))
    over = until(owner)
    change(owner, monkeypatch)
    assert not await cards_after(owner, monkeypatch, owner.rows[OTHER])
    assert hidden(owner) == [(at(2), at(58))] and until(owner) == over
    owner.rows[MARK]['late_sound_shown_at'] = at(4000)
    assert list(await cards_after(owner, monkeypatch, owner.rows[OTHER])) == [(2, 58)], 'only the operator does'


@pytest.mark.asyncio
@pytest.mark.parametrize('compared', [True, False], ids=['compared again', 'cannot be compared'])
@pytest.mark.parametrize(
    'opened,shown,left', [(MARK, (2, 28), (40, 58)), (SECOND, (40, 58), (2, 28))], ids=['the first', 'the second']
)
async def test_opening_one_of_two_deletions_shows_only_its_part(
    owner, monkeypatch, opened, shown, left, compared
):  # noqa: F811
    """One stored span is of both."""
    owner.rows[MARK]['finished_at'] = at(30)
    owner.rows[SECOND] = {**owner.rows[MARK], 'created_at': at(30), 'started_at': at(30), 'finished_at': at(60)}
    owner.rows[FIRST]['deleted_spans'] = [
        {'conversation_id': 'gone', 'start': at(0), 'end': at(30)},
        {'conversation_id': 'second', 'start': at(30), 'end': at(60)},
    ]
    assert not await cards_after(owner, monkeypatch, recording(words(2, 20), words(20.5, 28), words(40, 58)))
    (span,) = owner.rows[OTHER]['v3_hidden_spans']
    assert span['deleted_by'] == ['gone', 'second']
    owner.rows[opened]['late_sound_shown_at'] = at(4000)
    if not compared:
        del owner.rows[FIRST]
    assert list(await cards_after(owner, monkeypatch, owner.rows[OTHER])) == [shown]
    assert hidden(owner) == [(at(left[0]), at(left[1]))]


@pytest.mark.asyncio
@pytest.mark.parametrize('stops', ['mark_gone', 'no_list', 'legal_hold', 'failed'])
async def test_what_stops_the_end_does_not_stop_the_new_speech(owner, monkeypatch, sweep, stops):  # noqa: F811
    """Nobody deleted that speech. Its pass is asked for although the hidden speech has to stay."""
    await _new_speech_that_nobody_can_judge(owner, monkeypatch, words(2000, 2058))
    await _opens(owner)
    assert not owner.rows[OTHER].get('v3_pending')
    if stops == 'mark_gone':
        del owner.rows[MARK]
    elif stops == 'legal_hold':
        owner.rows['legal_holds', 'u'] = HOLD
    elif stops == 'failed':
        monkeypatch.setattr(term, '_asked_for', lambda *_: 1 / 0)

    found = await sweep(until(owner), *([None] if stops == 'no_list' else []))
    assert found == (([], 1) if stops == 'failed' else ([stops], 0))
    assert owner.rows[OTHER]['v3_pending'] and owner.rows[OTHER]['v3_pending_since']
    assert sorted(await cards_after(owner, monkeypatch, owner.rows[OTHER])) == [(100, 158), (2000, 2058)]
    assert 'deleted_spans' not in owner.rows[OTHER] and hidden(owner)


@pytest.mark.asyncio
async def test_new_speech_that_waits_alone_is_late_too(owner, monkeypatch, sweep):  # noqa: F811
    """An operator opened the only deletion, so nothing but the new speech waits, and its pass does not come."""
    await _new_speech_that_nobody_can_judge(owner, monkeypatch, words(2000, 2058))
    owner.rows[MARK]['late_sound_shown_at'] = at(4000)
    await _opens(owner)
    row = owner.rows[OTHER]
    assert not row.get('v3_hidden_spans') and row['v3_hides_speech'] is False
    since, told = row['v3_hidden_since'], late('pass_owed')
    assert await sweep(since + deleted_copies.TERM) == (['pass_owed'], 0) and late('pass_owed') == told
    when = since + deleted_copies.TERM + DAY + timedelta(minutes=5)
    assert await sweep(when) == (['pass_owed'], 0) and late('pass_owed') == told + 1


@pytest.mark.asyncio
async def test_what_is_a_day_late_is_counted_by_its_reason(owner, monkeypatch, sweep):  # noqa: F811
    """An alert reads this while three days are left."""
    await cards_after(owner, monkeypatch, recording(words(2, 58)))
    over = until(owner)
    before = {reason: late(reason) for reason in ('no_list', 'failed', 'not_looked_at')}
    assert await sweep(over + timedelta(minutes=4), None) == (['no_list'], 0) and late('no_list') == before['no_list']
    assert await sweep(over + DAY + timedelta(minutes=9), None) == (['no_list'], 0)
    assert late('no_list') == before['no_list'] + 1

    def broken(*_):
        raise RuntimeError('synthetic')

    working = term.batch_go_privacy.still_in_go
    monkeypatch.setattr(term.batch_go_privacy, 'still_in_go', broken)
    assert await sweep(over + 2 * DAY + timedelta(minutes=14)) == ([], 1) and late('failed') == before['failed'] + 1
    monkeypatch.setattr(term.batch_go_privacy, 'still_in_go', working)
    assert late('not_looked_at') == before['not_looked_at']
    assert await sweep(over + 5 * DAY) == (['erased'], 0), 'no look for two days'
    assert late('not_looked_at') == before['not_looked_at'] + 1
    assert store._audio_purge_due(owner.rows[OTHER])


@pytest.mark.asyncio
async def test_a_recording_that_cannot_even_be_put_off_is_late(owner, monkeypatch, sweep):  # noqa: F811
    """It stays the first in the queue. Three of these end every sweep, and the phase still counts as finished."""
    await cards_after(owner, monkeypatch, recording(words(2, 58)))
    over, before, row = until(owner), late('failed'), dict(owner.rows[OTHER])

    def broken(*_):
        raise RuntimeError('synthetic')

    monkeypatch.setattr(term, '_end', broken)
    monkeypatch.setattr(term, '_put_off', broken)
    assert await sweep(over + timedelta(hours=23)) == ([], 1) and late('failed') == before
    assert await sweep(over + timedelta(hours=25)) == ([], 1) and late('failed') == before + 1
    monkeypatch.setattr(term, '_read', lambda *_: 1 / 0)
    with pytest.raises(RuntimeError, match='synthetic'):
        term.end(owner, 'u', OTHER[-1], over)
    assert late('failed') == before + 2, 'nobody can say how late it is, so it counts'
    assert owner.rows[OTHER] == row


@pytest.mark.asyncio
async def test_a_time_that_cannot_be_read_is_heard_of_every_day(owner, monkeypatch, sweep):  # noqa: F811
    await cards_after(owner, monkeypatch, recording(words(2, 58)))
    over, before = until(owner), late('failed')
    del owner.rows[OTHER]['v3_hidden_spans'][0]['until']
    assert await sweep(over) == ([], 1) and late('failed') == before + 1
    assert await sweep(over + timedelta(hours=23)) == ([], 0) and late('failed') == before + 1
    assert await sweep(over + DAY) == ([], 1) and late('failed') == before + 2


@pytest.mark.asyncio
async def test_a_recording_that_the_sweep_never_reaches_is_late(owner, monkeypatch, sweep):  # noqa: F811
    await cards_after(owner, monkeypatch, recording(words(2, 58)))
    over, before = until(owner), late('not_looked_at')
    row = dict(owner.rows[OTHER])
    term.not_reached(owner, 'u', OTHER[-1], over + timedelta(hours=23))
    assert late('not_looked_at') == before
    term.not_reached(owner, 'u', OTHER[-1], over + timedelta(hours=25))
    assert late('not_looked_at') == before + 1 and owner.rows[OTHER] == row, 'it keeps its place'


@pytest.mark.asyncio
async def test_nobody_is_asked_about_words_that_stay_anyway(owner, monkeypatch, sweep, go):  # noqa: F811
    """Without a list each such recording would ask Go and Batch every day."""
    await cards_after(owner, monkeypatch, recording(words(2, 58)))
    asked = []
    go['still_in_go'] = lambda *question: asked.append(question) or StillInGo()
    assert await sweep(until(owner), None) == (['no_list'], 0) and not asked
    assert await sweep(until(owner)) == (['erased'], 0) and asked
