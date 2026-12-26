"""Speech from a time its owner deleted that lands afterwards: the builder, Finish, playback, the waiting card.

The builder tests run the real ``service.reconcile`` and ``commit_projection`` (see test_conversations_v3_live_passes).
"""

import asyncio
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from config import deleted_time as rule
from config.deleted_time import DeletedSpan
from database import batch_pipeline_privacy, conversation_disclosure, deleted_time as stored
from database import _client as db_client
from database.batch_pipeline_privacy import BatchPrivacyBlocked
from database.conversation_markers import ConversationMarkersUnavailable
from database.conversations_v3_fence import ProcessingPersistenceFenced
from tests.unit import test_conversations_v3_fast_finish as finish_tests
from tests.unit.test_conversation_playback_artifact import _v3_fixture
from tests.unit.test_conversations_v3_claim_growth import strict, owners_import, path, UID  # noqa: F401
from tests.unit.test_conversations_v3_live_passes import T0, derived, put_recording, reconcile_at, speech
from services.users import data_export
from utils.batch_pipeline import live
from utils.conversations import media_disclosure
from utils.conversations.v3 import pending_audio, service

PLACE = ('users', UID, 'deletion_times', 'current')


@pytest.fixture
def account(strict, monkeypatch):  # noqa: F811
    """A recording of 10:00-10:04 that lands at 10:07. ``deletes`` says what its owner deleted at 10:06."""
    monkeypatch.setattr(stored, 'get_firestore_client', lambda: strict)
    monkeypatch.setattr(media_disclosure, 'get_firestore_client', lambda: strict)
    monkeypatch.setattr(stored.scope, 'clears', lambda _uid: False)
    monkeypatch.setenv('CONVERSATIONS_V3_LIVE_TITLE', 'off')
    put_recording(strict, speech(8), status='completed', landed=T0 + timedelta(minutes=7))
    strict.rows[path('r')]['v3_manual_end'] = True

    def deletes(start=None, end=T0 + timedelta(minutes=6)):
        span = {'start': start, 'end': end, 'set_at': T0 + timedelta(minutes=6)}
        strict.rows[PLACE] = {'version': 1, 'revision': 1, 'spans': [span]}

    return SimpleNamespace(strict=strict, deletes=deletes)


async def build(account, monkeypatch, mode, minutes=60):
    monkeypatch.setenv('DELETED_TIME_ENABLED', mode)
    account.strict.rows[path('r')]['v3_pending'] = True
    return await reconcile_at(account.strict, monkeypatch, T0 + timedelta(minutes=minutes))


def words(rows):
    return [segment['id'] for card in rows for segment in card.get('transcript_segments') or []]


async def test_late_speech_from_the_deleted_time_makes_no_card(account, monkeypatch):
    account.deletes()
    before = deepcopy(account.strict.rows[path('r')])
    assert await build(account, monkeypatch, 'on') == 'committed'
    assert words(derived(account.strict)) == []
    assert not [card for card in derived(account.strict) if card['home_hidden'] is False]
    after = account.strict.rows[path('r')]
    assert after['transcript_segments'] == before['transcript_segments']
    # Nothing here may start the erasure of the sound.
    assert not after.get('deleted_spans') and not after.get('v3_audio_purge_pending')
    assert rule.ACCOUNT_DELETED not in str(account.strict.rows)


async def test_a_time_taken_back_brings_the_speech_back_at_the_next_build(account, monkeypatch):
    account.deletes()
    await build(account, monkeypatch, 'on')
    del account.strict.rows[PLACE]
    assert await build(account, monkeypatch, 'on', minutes=70) == 'committed'
    assert len(words(derived(account.strict))) == 8


async def test_only_the_deleted_part_is_left_out(account, monkeypatch):
    account.deletes(end=T0 + timedelta(minutes=2))
    await build(account, monkeypatch, 'on')
    assert len(words(derived(account.strict))) == 4


async def test_a_wrong_end_in_the_header_does_not_let_deleted_lines_through(account, monkeypatch):
    """The recording says it ended before the deleted time began. Its lines say otherwise."""
    account.strict.rows[path('r')]['finished_at'] = T0 + timedelta(seconds=30)
    account.deletes(start=T0 + timedelta(minutes=1), end=T0 + timedelta(minutes=6))
    await build(account, monkeypatch, 'on')
    row = {**deepcopy(account.strict.rows[path('r')]), 'v3_pending': False}
    first_minute = [line['id'] for line in row['transcript_segments'] if line['end'] <= 60]
    assert 0 < len(first_minute) < 8 and words(derived(account.strict)) == first_minute
    monkeypatch.setattr(conversation_disclosure.conversation_tombstones, 'is_deleted', lambda *_a, **_k: False)
    shown = conversation_disclosure.disclose(UID, row).row
    assert shown is not None and [line['id'] for line in shown['transcript_segments']] == first_minute


async def test_what_was_built_while_off_is_hidden_again_when_on(account, monkeypatch):
    """A rollback shows the deleted lines, as main does. Back on, nobody sees them, before and after the next build."""
    account.deletes()

    def shown():
        cards = derived(account.strict)
        ones = [media_disclosure.read_card(UID, card['id'], card, firestore_client=account.strict) for card in cards]
        return words(one.view for one in ones if one.view), words(media_disclosure.visible_cards(UID, cards))

    await build(account, monkeypatch, 'on')
    assert shown() == ([], [])
    await build(account, monkeypatch, 'off', minutes=70)
    assert [len(lines) for lines in shown()] == [8, 8]
    monkeypatch.setenv('DELETED_TIME_ENABLED', 'on')
    assert shown() == ([], [])
    await build(account, monkeypatch, 'on', minutes=80)
    assert shown() == ([], [])


async def test_off_builds_exactly_what_no_deleted_time_builds(account, monkeypatch):
    rows = deepcopy(account.strict.rows)
    await build(account, monkeypatch, 'on')
    plain = deepcopy(account.strict.rows)
    account.strict.rows.clear()
    account.strict.rows.update(rows)
    account.deletes()
    monkeypatch.setattr(stored, 'read_spans', Mock(side_effect=AssertionError('read')))
    await build(account, monkeypatch, 'off')
    place = account.strict.rows.pop(PLACE)
    assert place and len(words(derived(account.strict))) == 8
    assert _stable(account.strict.rows) == _stable(plain)


def _stable(rows):
    # The lease of each pass has its own token and end.
    return {key: {k: v for k, v in row.items() if k not in ('token', 'until')} for key, row in rows.items()}


@pytest.mark.parametrize('off', [None, '', 'off'])
@pytest.mark.parametrize('lines', [8, 0])
@pytest.mark.parametrize(
    'field,value',
    [
        (rule.ACCOUNT_DELETED, [{'start': T0, 'end': T0 + timedelta(minutes=6)}]),
        (rule.ACCOUNT_DELETED, True),
        ('deleted_spans', True),
        ('deleted_spans', 5),
    ],
)
async def test_off_a_leftover_mark_or_damaged_cuts_change_nothing(account, monkeypatch, off, lines, field, value):
    """The outcomes are those of the code before the deleted time existed."""
    row = account.strict.rows[path('r')]
    row[field] = value
    if not lines:
        row['transcript_segments'] = []
    account.deletes()
    row['v3_pending'] = True
    monkeypatch.delenv('DELETED_TIME_ENABLED', raising=False)
    if off is not None:
        monkeypatch.setenv('DELETED_TIME_ENABLED', off)
    if lines and field == 'deleted_spans':
        with pytest.raises(TypeError):
            await reconcile_at(account.strict, monkeypatch, T0 + timedelta(hours=1))
        return
    assert await reconcile_at(account.strict, monkeypatch, T0 + timedelta(hours=1)) == 'committed'
    assert len(words(derived(account.strict))) == lines
    assert not account.strict.rows[path('r')]['v3_pending'] and account.strict.rows[path('r')][field] == value


async def test_on_a_stored_mark_is_not_the_accounts_time(account, monkeypatch):
    account.strict.rows[path('r')][rule.ACCOUNT_DELETED] = [{'start': T0, 'end': T0 + timedelta(minutes=6)}]
    assert await build(account, monkeypatch, 'on') == 'committed'
    assert len(words(derived(account.strict))) == 8


@pytest.mark.parametrize('mode,place', [('on', 'left_out'), ('off', 'undeclared'), ('', 'undeclared')])
def test_an_export_names_the_deleted_time_only_once_it_is_in_use(monkeypatch, mode, place):
    monkeypatch.setenv('DELETED_TIME_ENABLED', mode)
    manifest = data_export._export_manifest({'deletion_times', 'deleted_conversations'})
    assert 'deletion_times' in manifest[place]
    assert [name for name in ('left_out', 'undeclared') if 'deletion_times' in manifest[name]] == [place]
    assert 'deleted_conversations' in manifest['left_out']


async def test_a_time_set_while_the_builder_works_stops_that_commit(account, monkeypatch):
    commit = service._commit

    def set_first(*args, **kwargs):
        account.deletes()
        return commit(*args, **kwargs)

    monkeypatch.setattr(service, '_commit', set_first)
    assert await build(account, monkeypatch, 'on') == 'raced'
    assert derived(account.strict) == []
    # The next pass knows the time from its start: the same document again is no change.
    assert await build(account, monkeypatch, 'on', minutes=61) == 'committed'
    assert words(derived(account.strict)) == []


async def test_a_time_that_cannot_be_read_builds_nothing(account, monkeypatch):
    account.deletes()
    account.strict.rows[PLACE]['version'] = 2
    with pytest.raises(rule.DeletedTimeUnreadable):
        await build(account, monkeypatch, 'on')
    assert derived(account.strict) == []


@pytest.mark.parametrize('listed', [True, False])
async def test_an_answer_without_the_time_stops_only_the_commit_of_an_account_that_has_one(
    account, monkeypatch, listed
):
    account.deletes()
    get_all = account.strict.get_all

    def leaves_it_out(references, **options):
        return get_all([ref for ref in references if ref.path != PLACE], **options)

    monkeypatch.setattr(account.strict, 'get_all', leaves_it_out)
    scope = stored.AccountScope(lambda: frozenset({UID} if listed else ()), run=lambda load: load())
    monkeypatch.setattr(stored, 'scope', scope)
    stored.cleared(UID)
    if listed:
        with pytest.raises(stored.DeletedTimeUnanswered):
            await build(account, monkeypatch, 'on')
        assert derived(account.strict) == []
    else:
        await build(account, monkeypatch, 'on')
        assert len(words(derived(account.strict))) == 8


# ------------------------------------------------------------------ Finish

UNITS = [(5000.0, 60.0, b'new'), (1000.0, 60.0, b'old')]


@pytest.fixture
def spans(monkeypatch):
    read = Mock(return_value=(DeletedSpan(None, 4000.0, 4000.0),))
    monkeypatch.setattr(live, 'read_spans', read)
    monkeypatch.setattr(live, 'scoped_spans', read)
    return read


def test_finish_leaves_deleted_time_to_the_queue(monkeypatch, spans):
    monkeypatch.setenv('DELETED_TIME_ENABLED', 'on')
    assert live.finish_outside_deleted_time(UID, UNITS) is False
    assert live.finish_outside_deleted_time(UID, UNITS[:1]) is True
    transaction = object()
    assert live.finish_outside_deleted_time(UID, UNITS, transaction=transaction) is False
    assert spans.call_args.kwargs == {'transaction': transaction}


def test_finish_goes_on_and_reads_nothing_while_off(monkeypatch, spans):
    monkeypatch.setenv('DELETED_TIME_ENABLED', 'off')
    assert live.finish_outside_deleted_time(UID, UNITS) is True
    assert live.finish_outside_deleted_time(UID, UNITS, transaction=object()) is True
    spans.assert_not_called()


@pytest.mark.parametrize(
    'mode,at,sent,stored_there',
    [('on', 1000.0, False, 'refused'), ('on', 5000.0, True, 'published'), ('off', 1000.0, True, 'published')],
)
def test_the_finish_pass_asks_before_it_sends_and_again_as_it_stores(monkeypatch, spans, mode, at, sent, stored_there):
    monkeypatch.setenv('DELETED_TIME_ENABLED', mode)
    live._FAST_FINISH_STARTED.clear()
    outcomes, transaction = [], object()

    def run(*_args, privacy, fence, **_kwargs):
        outcomes.append(finish_tests.fast_finish._privacy_allows(privacy))
        try:
            fence(transaction)
            outcomes.append('published')
        except BatchPrivacyBlocked:
            outcomes.append('refused')
        return 'privacy_blocked'

    monkeypatch.setattr(finish_tests.fast_finish, 'enabled', lambda _uid: True)
    monkeypatch.setattr(finish_tests.fast_finish, 'run', run)
    monkeypatch.setattr(batch_pipeline_privacy, 'assert_batch_write_allowed', lambda *_a, **_k: 7)
    monkeypatch.setattr(db_client, 'get_firestore_client', object)
    unit = (at, *finish_tests.UNIT[1:])

    async def admit():
        store = finish_tests._PrivacyStore(False)
        row = finish_tests.row()
        await live._manual_finish_admitted(store, UID, 'cid', row, [unit, unit], object(), b'k', privacy_generation=7)
        await asyncio.gather(*live._FAST_FINISH_TASKS)

    asyncio.run(admit())
    assert outcomes == [sent, stored_there]
    if mode == 'on':
        assert spans.call_args_list[-1].kwargs == {'transaction': transaction}


# ------------------------------------------------------------------ playback


@pytest.mark.parametrize(
    'mode,deleted,left',
    [
        ('off', (1002, 1007), [(1, 3), (6, 8)]),
        ('on', (1002, 1007), [(1, 2), (7, 8)]),
        ('on', (0, 990), [(1, 3), (6, 8)]),  # a recording made after the deleted time plays whole
    ],
)
def test_playback_leaves_out_exactly_the_deleted_seconds(account, monkeypatch, mode, deleted, left):
    monkeypatch.setenv('DELETED_TIME_ENABLED', mode)
    start, end, set_at = (datetime.fromtimestamp(at, timezone.utc) for at in (*deleted, 2000))
    span = {'start': start, 'end': end, 'set_at': set_at}
    account.strict.rows[('users', 'u', *PLACE[2:])] = {'version': 1, 'revision': 1, 'spans': [span]}
    audio, card, _ = _v3_fixture(monkeypatch)
    parts = audio.playback_snapshot('u', card)['_v3_playback_parts']
    assert [tuple(span) for part in parts for span in part['intervals']] == left


# ------------------------------------------------------------------ cards made of no recording


def plain(**change):
    lines = [
        {'id': f'l{at}', 'start': at, 'end': at + 5, 'text': 'words', 'speaker': 'S', 'is_user': True}
        for at in (0, 100)
    ]
    times = {'started_at': T0, 'finished_at': T0 + timedelta(seconds=105)}
    notes = {'title': 'of the whole', 'overview': 'of the whole'}
    return {'id': 'plain', 'source': 'desktop', **times, 'transcript_segments': lines, 'structured': notes, **change}


@pytest.mark.parametrize(
    'mode,end,change,left',
    [
        ('on', 360, {}, None),
        ('on', 50, {}, ['l100']),
        ('on', -1, {}, ['l0', 'l100']),
        ('on', 50, {'finished_at': T0 - timedelta(hours=1)}, ['l100']),
        ('on', 360, {'source': 'external_integration'}, ['l0', 'l100']),
        ('off', 360, {}, ['l0', 'l100']),
    ],
)
def test_a_plain_card_is_shown_without_the_deleted_lines(account, monkeypatch, mode, end, change, left):
    account.deletes(end=T0 + timedelta(seconds=end))
    monkeypatch.setenv('DELETED_TIME_ENABLED', mode)
    row = plain(**change)
    read = media_disclosure.read_card(UID, 'plain', row, firestore_client=account.strict, owner=True)
    assert (read.view and [line['id'] for line in read.view['transcript_segments']]) == left
    whole = left == ['l0', 'l100']
    assert (read.view is row) is whole and read.holds_deleted is not whole
    assert whole or 'of the whole' not in str(read.view)
    save = media_disclosure.refuse_deleted_text(UID, 'plain', row)
    if whole:
        save(None)
    else:
        with pytest.raises(ProcessingPersistenceFenced):
            save(None)


def test_a_plain_card_is_not_shown_while_the_time_cannot_be_read(account, monkeypatch):
    account.deletes()
    account.strict.rows[PLACE]['version'] = 2
    monkeypatch.setenv('DELETED_TIME_ENABLED', 'on')
    with pytest.raises(media_disclosure.CardUnreadable):
        media_disclosure.read_card(UID, 'plain', plain(), firestore_client=account.strict)


def test_a_page_of_cards_reads_the_time_once(account, monkeypatch):
    account.deletes(end=T0 + timedelta(seconds=50))
    monkeypatch.setenv('DELETED_TIME_ENABLED', 'on')
    read = Mock(wraps=media_disclosure.spans_in_force)
    monkeypatch.setattr(media_disclosure, 'spans_in_force', read)
    rows = [plain(), plain(id='app', source='external_integration'), plain(id='locked', is_locked=True)]
    cards = media_disclosure.visible_cards(UID, rows, owner=True)
    # A locked row that lost lines comes back with none of them.
    assert [len(card['transcript_segments']) for card in cards] == [1, 2, 0]
    read.assert_called_once()
    account.strict.rows[PLACE]['version'] = 2
    with pytest.raises(ConversationMarkersUnavailable):
        media_disclosure.visible_cards(UID, rows, owner=True)


RECORDED = {'v3_recording_ids': ['r']}


@pytest.mark.parametrize('mode,made_of', [('on', {}), ('on', RECORDED), ('off', RECORDED)])
def test_a_list_without_lines_loads_only_the_cards_the_time_can_reach(account, monkeypatch, mode, made_of):
    account.deletes(end=T0 + timedelta(seconds=50))
    monkeypatch.setenv('DELETED_TIME_ENABLED', mode)
    claims = [
        {'conversation_id': cid, 'start': T0 + timedelta(seconds=at), 'end': T0 + timedelta(seconds=at + 105)}
        for cid, at in (('plain', 0), ('later', 120))
    ]
    account.strict.rows[path('r')]['claims'] = claims
    old = {'updated_at': T0 + timedelta(minutes=1), **made_of}
    later = {'id': 'later', 'started_at': T0 + timedelta(seconds=120), 'finished_at': T0 + timedelta(seconds=225)}
    whole = [plain(**old), plain(**{**old, **later})]
    rows = [{key: value for key, value in row.items() if key != 'transcript_segments'} for row in whole]
    asked = []

    def load(ids):
        asked.extend(ids)
        return [row for row in whole if row['id'] in ids]

    cards = media_disclosure.visible_cards(UID, rows, owner=True, load=load)
    assert asked == (['plain'] if mode == 'on' else [])
    assert cards[1] == rows[1]
    if mode == 'off':
        assert cards == rows
        return
    assert [line['id'] for line in cards[0]['transcript_segments']] == ['l100']
    assert 'of the whole' not in str(cards[0])
    # Setting the time writes no card. The answer says when it was set, or an app keeps its older copy with all lines.
    assert cards[0]['updated_at'] == T0 + timedelta(minutes=6)
    one = media_disclosure.read_card(UID, 'plain', whole[0], firestore_client=account.strict, owner=True)
    assert one.view == cards[0]
    # A caller that cannot load the lines gets no title.
    unread, _ = media_disclosure.visible_cards(UID, rows, owner=True)
    assert isinstance(unread, media_disclosure.UnreadView) and 'of the whole' not in str(unread)


# ------------------------------------------------------------------ the waiting card and the exports


@pytest.mark.parametrize('mode,left', [('on', ['new']), ('off', ['old', 'new', 'no-date'])])
def test_the_waiting_card_leaves_deleted_time_out(account, monkeypatch, mode, left):
    account.deletes()
    at = T0.timestamp()
    units = [{'id': 'old', 'capture_at': at}, {'id': 'new', 'capture_at': at + 900}, {'id': 'no-date'}]
    monkeypatch.setenv('DELETED_TIME_ENABLED', mode)
    assert [unit['id'] for unit in pending_audio._outside_deleted_time(UID, units)] == left


@pytest.mark.parametrize('mode,lines', [('on', 4), ('off', 8)])
def test_a_recording_is_shown_without_the_deleted_part(account, monkeypatch, mode, lines):
    account.deletes(end=T0 + timedelta(minutes=2))
    monkeypatch.setenv('DELETED_TIME_ENABLED', mode)
    row = {**deepcopy(account.strict.rows[path('r')]), 'v3_pending': False}
    shown = conversation_disclosure.disclose(UID, row)
    assert shown.row is not None and len(shown.row['transcript_segments']) == lines
