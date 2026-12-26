"""The builder leaves out deleted speech that another recording still holds (utils/conversations/v3/deleted_copies.py)."""

from argparse import Namespace
from copy import deepcopy
from dataclasses import replace
import re
from unittest.mock import Mock

from google.api_core.exceptions import ServiceUnavailable
import pytest
import yaml

from database import conversations_v3 as store, conversations_v3_rederive, deleted_intervals
from database.conversation_disclosure import disclose
from database.conversations import decode_transcript_segments_verified
from database.support_actions import ActionContext, ActionRecord
from services.users.export_audio import ExportAudio
from tests.unit.fixtures.deleted_copies_owner import (  # noqa: F401 -- owner is a fixture
    DEVICE,
    FIRST,
    MARK,
    OTHER,
    an_app_gets,
    at,
    builder,
    card,
    cards_after,
    delete,
    delete_card,
    lines_of,
    opens_whole,
    owner,
    recording,
    still_goes_on,
    stored,
    words,
)
from tests.unit.test_private_sync_call_metric_is_scraped import BACKEND, PROFILES, _keep_regexes
from utils.conversations.v3 import deleted_copies, service
from utils.support import late_sound

CASES = {
    'the same minute': (recording(words(2, 58)), {}, []),
    'speech after it stays': (recording(words(2, 58), words(62, 91)), {}, [(62, 91)]),
    'a line mostly after it stays': (recording(words(58, 91)), {}, [(58, 91)]),
    'an upload': (recording(words(2, 58), sync_live_target=False), {}, []),
    'an upload sent after the deletion': (recording(words(2, 58), created_at=at(9000)), {}, []),
    'another device': (recording(words(2, 58), client_device_id='ios_99999999'), {}, [(2, 58)]),
    'unknown device': (recording(words(2, 58), client_device_id=None), {}, [(2, 58)]),
    'untrusted clock': (recording(words(2, 58), capture_time_trust='untrusted'), {}, [(2, 58)]),
    'shown again by an operator': (recording(words(2, 58)), {'late_sound_shown_at': at(4000)}, [(2, 58)]),
    'a merged conversation': (recording(words(2, 58)), {'has_merged_sources': True}, [(2, 58)]),
    'a legal hold': (recording(words(2, 58)), {'legal_hold_deferred': True}, [(2, 58)]),
    'a deletion on another device': (recording(words(2, 58)), {'client_device_id': 'ios_99999999'}, [(2, 58)]),
    'recorded after the deletion': (recording(words(20, 58)), {'deleted_at': at(10)}, [(20, 58)]),
    # Only the margin meets it.
    'the next recording, a second later': (recording(words(0, 7), words(8, 20), started_at=at(61)), {}, [(61, 81)]),
}


@pytest.mark.asyncio
@pytest.mark.parametrize('held,deletion,expected', CASES.values(), ids=CASES.keys())
async def test_what_the_builder_makes_of_a_recording(owner, monkeypatch, held, deletion, expected):
    delete(owner, 0, 60, **deletion)
    assert list(await cards_after(owner, monkeypatch, held)) == expected


@pytest.mark.asyncio
async def test_time_in_which_the_deleted_connection_had_dropped_is_deleted_too(owner, monkeypatch):
    delete(owner, 0, 258)
    owner.rows[FIRST]['deleted_spans'][0]['end'] = at(60)
    assert not await cards_after(owner, monkeypatch, recording(words(70, 190)))


NEAR = {'right after it': [words(61, 64), words(66, 118)], 'later': [words(100, 158)]}


@pytest.mark.asyncio
@pytest.mark.parametrize('holds_both', [False, True], ids=['the deleted speech', 'both conversations'])
@pytest.mark.parametrize('near', NEAR.values(), ids=NEAR.keys())
async def test_a_conversation_near_the_deleted_one_stays_whole(owner, monkeypatch, near, holds_both):
    """The same pendant, not deleted. A second recording of the deleted speech arrives and changes nothing in it."""
    deletion = {path: owner.rows.pop(path) for path in (MARK, FIRST)}
    before = deepcopy(await cards_after(owner, monkeypatch, recording(*near)))
    assert lines_of(before) == [(line['start'], line['text']) for line in near]
    owner.rows.update(deletion)
    copy = recording(words(2, 58), *(near if holds_both else []), v3_pending_since=at(1))
    owner.rows[('users', 'u', 'conversations', 'copy')] = copy
    after = await cards_after(owner, monkeypatch, {**recording(*near), 'claims': owner.rows[OTHER]['claims']})
    assert not copy['v3_pending'] and copy['v3_hides_speech']
    assert list(after) == list(before) and lines_of(after) == lines_of(before)
    for (begin, end), card in after.items():
        assert {key: card[key] for key in SHOWN} == {key: before[begin, end][key] for key in SHOWN}
        # The second recording may add its sound of the same time, and none of the deleted time.
        assert all(piece in card['recording_pieces'] for piece in before[begin, end]['recording_pieces'])
        assert all(piece['start'] >= near[0]['start'] for piece in card['recording_pieces'])


SHOWN = ('id', 'started_at', 'finished_at', 'transcript_segments', 'structured')


@pytest.mark.asyncio
async def test_a_conversation_near_the_deleted_one_keeps_its_first_line_while_it_grows(owner, monkeypatch):
    """The second recording holds both conversations, and the builder makes the one that goes on again from both."""
    still_goes_on(monkeypatch)
    near = [words(61, 64), words(66, 118)]
    del owner.rows[MARK], owner.rows[FIRST]
    await cards_after(owner, monkeypatch, recording(*near, finished_at=at(118)))
    claims = owner.rows[OTHER]['claims']
    delete(owner, 0, 60, deleted_at=at(130))
    copy = recording(words(2, 58), *near, v3_pending_since=at(1), finished_at=at(118))
    owner.rows[('users', 'u', 'conversations', 'copy')] = copy
    grown = recording(*near, words(121, 150), finished_at=at(150), claims=claims)
    cards = await cards_after(owner, monkeypatch, grown)
    assert list(cards) == [(61, 150)] and [begin for begin, _ in lines_of(cards)] == [61, 66, 121]


@pytest.mark.asyncio
async def test_a_deletion_does_not_reach_the_same_pendant_in_another_account(owner, monkeypatch):
    for path in (MARK, FIRST):
        owner.rows[('users', 'previous owner', *path[2:])] = owner.rows.pop(path)
    held = recording(words(2, 58))
    assert held['client_device_id'] == DEVICE == owner.rows[('users', 'previous owner', *MARK[2:])]['client_device_id']
    assert list(await cards_after(owner, monkeypatch, held)) == [(2, 58)]
    assert 'v3_hides_speech' not in owner.rows[OTHER]


@pytest.mark.asyncio
async def test_the_command_brings_back_exactly_what_was_hidden(owner, monkeypatch):
    """Two conversations are deleted. The command for the first shows its speech again, and nothing of the second."""
    monkeypatch.setattr(late_sound, '_firestore_client', lambda: owner)
    monkeypatch.setattr(late_sound, 'shows_nothing', lambda *_: False)
    monkeypatch.setattr(late_sound.triggers, 'changed', lambda uid, cid, source: planned.append(cid))
    monkeypatch.setattr(late_sound.batch_go_privacy, 'show_late_sound', lambda *a: 0)
    planned = []
    cut = {'conversation_id': 'second', 'start': at(300), 'end': at(360)}
    owner.rows[('users', 'u', 'deleted_conversations', 'second')] = {
        **owner.rows[MARK],
        **{'created_at': at(300), 'started_at': at(300), 'finished_at': at(360)},
    }
    owner.rows[FIRST]['deleted_spans'].append(cut)
    spoken = [words(2, 28), words(30, 58), words(100, 158), words(302, 330), words(332, 358)]
    held = recording(*spoken)
    said = [(line['start'], line['text']) for line in spoken]
    assert lines_of(await cards_after(owner, monkeypatch, held)) == said[2:3]

    args = Namespace(uid='u', first=at(0).isoformat(), last=at(60).isoformat())
    context = ActionContext(ticket='t', actor='a', reason='r', agent='g')
    assert late_sound.show(args, context, ActionRecord(action_id='1')) == {'deletions_to_open': 1}
    again = {**held, 'claims': owner.rows[OTHER]['claims']}
    assert lines_of(await cards_after(owner, monkeypatch, again)) == said[2:3], 'without --apply nothing changes'

    late_sound.show(args, replace(context, apply=True), ActionRecord(action_id='2'))
    assert planned == ['other']
    again = {**held, 'claims': owner.rows[OTHER]['claims']}
    assert lines_of(await cards_after(owner, monkeypatch, again)) == said[:3]


@pytest.mark.asyncio
async def test_the_command_brings_back_a_first_line_that_the_margin_took(owner, monkeypatch):
    """The recording holds the deleted speech and the next conversation, which no pass has made yet."""
    monkeypatch.setattr(late_sound, '_firestore_client', lambda: owner)
    monkeypatch.setattr(late_sound, 'shows_nothing', lambda *_: False)
    monkeypatch.setattr(late_sound.triggers, 'changed', lambda *a, **k: None)
    monkeypatch.setattr(late_sound.batch_go_privacy, 'show_late_sound', lambda *a: 0)
    delete(owner, 0, 60)
    spoken = [words(2, 58), words(61, 64), words(66, 118)]
    held, said = recording(*spoken), [(line['start'], line['text']) for line in spoken]
    assert lines_of(await cards_after(owner, monkeypatch, held)) == said[2:]

    args = Namespace(uid='u', first=at(0).isoformat(), last=at(60).isoformat())
    context = ActionContext(ticket='t', actor='a', reason='r', agent='g', apply=True)
    late_sound.show(args, context, ActionRecord(action_id='1'))
    again = {**held, 'claims': owner.rows[OTHER]['claims']}
    assert lines_of(await cards_after(owner, monkeypatch, again)) == said


NOT_SURE = {
    'another source': {'source': 'phone'},
    'no source': {'source': None},
    'an untrusted clock': {'capture_time_trust': 'untrusted'},
    'not cut': {'deleted_spans': []},
}


@pytest.mark.asyncio
@pytest.mark.parametrize('first', NOT_SURE.values(), ids=NOT_SURE.keys())
async def test_speech_is_shown_unless_the_deleted_recording_surely_was_of_the_same_sound(owner, monkeypatch, first):
    owner.rows[FIRST].update(first)
    assert list(await cards_after(owner, monkeypatch, recording(words(2, 58)))) == [(2, 58)]


@pytest.mark.asyncio
async def test_speech_is_shown_when_one_of_two_deleted_recordings_has_an_untrusted_clock(owner, monkeypatch):
    second = ('users', 'u', 'conversations', 'second')
    owner.rows[second] = {**owner.rows[FIRST], 'capture_time_trust': 'untrusted'}
    assert list(await cards_after(owner, monkeypatch, recording(words(2, 58)))) == [(2, 58)]


@pytest.mark.asyncio
async def test_speech_is_shown_when_too_many_rows_lie_near_the_deletion(owner, monkeypatch):
    monkeypatch.setattr(deleted_intervals, 'ROW_PAGE', 2)
    assert list(await cards_after(owner, monkeypatch, recording(words(2, 58)))) == [(2, 58)]


@pytest.mark.asyncio
async def test_what_an_untrusted_clock_brought_back_stays_away_once_it_is_deleted_too(owner, monkeypatch):
    cards = await cards_after(owner, monkeypatch, recording(words(2, 58), capture_time_trust='untrusted'))
    delete_card(owner, cards[2, 58])
    owner.rows[OTHER]['v3_pending'] = True
    await service.reconcile('u')
    rows = [row for path, row in owner.rows.items() if path[2] == 'conversations' and row.get('v3_derived')]
    assert not [row for row in rows if not row.get('deleted')]


@pytest.mark.asyncio
@pytest.mark.parametrize('other', [{'source': 'phone'}, {'client_device_id': 'ios_99999999'}])
async def test_the_same_words_from_another_microphone_stay(owner, monkeypatch, other):
    heard = recording(words(2, 58), started_at=at(1), v3_pending_since=at(1), **other)
    owner.rows[('users', 'u', 'conversations', 'phone')] = heard
    cards = await cards_after(owner, monkeypatch, recording(words(2, 58)))
    assert list(cards) == [(3, 59)]
    assert cards[3, 59]['v3_recording_ids'] == ['phone']


@pytest.mark.asyncio
async def test_the_rest_of_a_deleted_conversation_stays_hidden_in_a_recording_that_gave_it_one_line(owner, monkeypatch):
    cut = {'conversation_id': 'gone', 'start': at(40), 'end': at(48)}
    held = recording(words(2, 30), words(40, 48), words(61, 64), words(66, 90), deleted_spans=[cut])
    # No margin after the end: this deletion took its own lines from this recording.
    assert list(await cards_after(owner, monkeypatch, held)) == [(61, 90)]


@pytest.mark.asyncio
async def test_a_line_that_its_owner_cut_still_covers_a_copy_when_its_recording_hides_speech(owner, monkeypatch):
    cut = {'conversation_id': 'gone', 'start': at(40), 'end': at(48)}
    repeat = recording(words(40, 48), capture_time_trust='untrusted', v3_pending_since=at(1))
    owner.rows[('users', 'u', 'conversations', 'repeat')] = repeat
    held = recording(words(2, 30), words(40, 48), words(100, 130), deleted_spans=[cut])
    assert [begin for begin, _ in lines_of(await cards_after(owner, monkeypatch, held))] == [100]
    assert owner.rows[OTHER]['v3_hides_speech']


@pytest.mark.asyncio
async def test_a_line_without_length_at_the_end_of_a_conversation_stays(owner, monkeypatch):
    claim = {'conversation_id': 'card', 'start': at(10), 'end': at(40)}
    held = recording(words(10, 38), words(40, 40), words(50, 58), claims=[claim], id='other')
    deleted_copies.find(owner, 'u', [held])
    assert [deleted_copies.hides(held, at(a), at(b)) for a, b in ((10, 38), (40, 40), (50, 58))] == [False, False, True]


@pytest.mark.asyncio
async def test_a_conversation_that_already_shows_the_line_keeps_it(owner, monkeypatch):
    shown = await cards_after(owner, monkeypatch, recording(words(2, 58), started_at=at(0)), passes=1)
    assert not shown
    owner.rows[MARK]['deleted_at'] = at(1)  # Not deleted yet when the conversation was made.
    held = recording(words(2, 58))
    assert list(await cards_after(owner, monkeypatch, held, passes=1)) == [(2, 58)]
    owner.rows[MARK]['deleted_at'] = at(3600)
    assert list(await cards_after(owner, monkeypatch, {**held, 'claims': owner.rows[OTHER]['claims']})) == [(2, 58)]


@pytest.mark.asyncio
async def test_time_of_a_conversation_from_another_recording_is_kept(owner, monkeypatch):
    owner.rows[('users', 'u', 'conversations', 'alive')] = card(0, 90)
    cards = await cards_after(owner, monkeypatch, recording(words(2, 58)))
    lines = decode_transcript_segments_verified('u', cards[0, 90]['transcript_segments'], True)
    assert [line['start'] for line in lines] == [2]


@pytest.mark.asyncio
async def test_a_conversation_around_deleted_time_neither_shows_nor_plays_it(owner, monkeypatch):
    delete(owner, 100, 160)
    cards = await cards_after(owner, monkeypatch, recording(words(10, 90), words(102, 158), words(170, 200)))
    assert list(cards) == [(10, 200)]
    row = cards[10, 200]
    lines = decode_transcript_segments_verified('u', row['transcript_segments'], True)
    assert [line['start'] for line in lines] == [0, 160]
    assert [(piece['start'], piece['end']) for piece in row['recording_pieces']] == [(10, 95), (165, 200)]
    # It still opens as a whole, with its title and notes. A hole without hidden speech is a boundary, as before.
    assert opens_whole(owner, row) and an_app_gets(owner, monkeypatch, row) == 'whole'
    del owner.rows[OTHER]['v3_hides_speech']
    assert not opens_whole(owner, row)


@pytest.mark.asyncio
async def test_speech_that_is_shown_again_makes_its_own_conversation_and_leaves_the_one_around_it(owner, monkeypatch):
    delete(owner, 100, 160)
    held = recording(words(10, 90), words(102, 158), words(170, 200))
    around = (await cards_after(owner, monkeypatch, held))[10, 200]
    owner.rows[MARK]['late_sound_shown_at'] = at(4000)
    cards = await cards_after(owner, monkeypatch, {**held, **stored(owner)})
    assert sorted(cards) == [(10, 200), (102, 158)]
    assert owner.rows[OTHER]['v3_hides_speech'] is False
    assert all(opens_whole(owner, row) for row in cards.values()) and cards[10, 200]['id'] == around['id']


@pytest.mark.asyncio
async def test_a_conversation_that_is_still_open_never_takes_the_deleted_words(owner, monkeypatch):
    """Two connections at once. The conversation names the first one, whose lines the second one repeats."""
    still_goes_on(monkeypatch)
    delete(owner, 100, 160, deleted_at=at(200))
    builder(monkeypatch)
    short = recording(words(10, 90), finished_at=at(90))
    owner.rows[('users', 'u', 'conversations', 'short')] = short
    await service.reconcile('u')
    owner.rows[OTHER] = recording(words(10, 90), words(102, 158), words(170, 200), finished_at=at(200))
    for _ in range(3):
        owner.rows[OTHER]['v3_pending'] = True
        await service.reconcile('u')
        rows = [row for path, row in owner.rows.items() if path[2] == 'conversations' and row.get('v3_derived')]
        assert [row['status'] for row in rows] == ['in_progress']
        assert set(rows[0]['v3_recording_ids']) == {'short', 'other'}
        assert [begin for begin, _ in lines_of({0: rows[0]})] == [10, 170]
        assert owner.rows[OTHER]['v3_hides_speech'] and opens_whole(owner, rows[0])


@pytest.mark.asyncio
@pytest.mark.parametrize('row', [{'deleted': True}, {}], ids=['marked in its row too', 'marked only'])
async def test_a_pass_between_the_delete_and_its_cut_does_not_make_the_conversation_again(owner, monkeypatch, row):
    del owner.rows[FIRST]['deleted_spans'], owner.rows[FIRST]['deleted'], owner.rows[FIRST]['v3_audio_erased']
    owner.rows[FIRST].update(shows('gone', 0, 60))
    gone = {
        **card(0, 60),
        'v3_recording_ids': ['first'],
        'transcript_segments': [],
        'data_protection_level': 'standard',
    }
    owner.rows[('users', 'u', 'conversations', 'gone')] = {**gone, 'recording_pieces': [], **row}
    cards = await cards_after(owner, monkeypatch, recording(words(2, 58)))
    assert len(cards) == (0 if row else 1) and not lines_of(cards), 'nothing but the row that is about to go'
    assert owner.rows[OTHER]['v3_hides_speech']


@pytest.mark.asyncio
async def test_an_export_has_neither_the_hidden_words_nor_their_sound(owner, monkeypatch):
    monkeypatch.setattr('database.conversation_tombstones.is_deleted', lambda uid, cid: (*MARK[:3], cid) in owner.rows)
    delete(owner, 100, 160)
    held = recording(words(10, 90), words(102, 158), words(170, 200), private_cloud_sync_enabled=True)
    row = (await cards_after(owner, monkeypatch, held))[10, 200]
    recorded = {**owner.rows[OTHER], 'id': 'other'}
    visible = disclose('u', recorded)
    assert [line['start'] for line in visible.row['transcript_segments']] == [10, 170] and not visible.incomplete
    # Finish and a speaker edit of a live recording get no more of it than a reader.
    assert disclose('u', recorded, capture=True) == visible

    audio = ExportAudio()
    audio.account({'private_cloud_sync_enabled': True})
    for item in (recorded, {**row, 'status': 'completed'}):
        audio.links(item)
        audio.observe(item, whole=True)
    assert audio.allowed() == set()
    audio.omit('other')
    assert audio.reasons['deleted'] == 1


@pytest.mark.asyncio
async def test_an_operator_run_over_old_conversations_leaves_hidden_speech_alone(owner, monkeypatch):
    """It would make a conversation of all lines that no conversation shows."""
    for module in (store, conversations_v3_rederive.store):
        monkeypatch.setattr(module, 'account_deletion_blocks_user_work', lambda *a, **k: False)
    delete(owner, 100, 160)
    held = recording(words(10, 90), words(102, 158), words(170, 200))
    cid = (await cards_after(owner, monkeypatch, held))[10, 200]['id']
    owner.rows[('users', 'u', 'conversations', cid)].update(status='completed', v3_process_pending=False)
    window = {'since': at(-60), 'until': at(3600), 'run_id': 'run', 'firestore_client': owner}
    recordings, rows, _, counts = conversations_v3_rederive.load_live_rederive('u', **window)
    assert not recordings and counts['sources_blocked_hidden_speech'] == 1
    assert rows[cid]['_v3_protected'] == 'source_blocked'

    owner.rows[OTHER]['v3_backfill_run'] = 'before'
    recordings, _, _ = store.load_derive('u', rederive=True, **window)
    assert deleted_copies.hides_speech(recordings['other'])


@pytest.mark.asyncio
async def test_a_conversation_around_deleted_time_does_not_let_a_third_recording_bring_it_back(owner, monkeypatch):
    delete(owner, 100, 160)
    held = recording(words(10, 90), words(102, 158), words(170, 200))
    await cards_after(owner, monkeypatch, held)
    owner.rows[('users', 'u', 'conversations', 'third')] = recording(words(103, 159), started_at=at(1))
    cards = await cards_after(owner, monkeypatch, {**held, 'claims': owner.rows[OTHER]['claims']})
    assert list(cards) == [(10, 200)]
    lines = decode_transcript_segments_verified('u', cards[10, 200]['transcript_segments'], True)
    assert [line['start'] for line in lines] == [0, 160]


def shows(cid, begin, end):
    return {'claims': [{'conversation_id': cid, 'start': at(begin), 'end': at(end)}]}


CARDS = {
    'of another recording that shows that time': ([shows('card', 0, 90)], False),
    'of another recording that shows other time': ([shows('card', 0, 20)], True),
    'of another microphone': ([{**shows('card', 0, 90), 'source': 'phone'}], True),
    'of a recording without a source': ([{**shows('card', 0, 90), 'source': None}], False),
    'of a recording that names no time': ([{'claims': [{'conversation_id': 'card'}]}], False),
    'of a recording it shows nothing of': ([{}], True),
    'of a recording from hours before': (
        [{**shows('card', -9000, -8000), 'started_at': at(-9000), 'finished_at': at(-8000)}],
        True,
    ),
    'of a recording that is gone': ([], False),
}


@pytest.mark.parametrize('built_from,hidden', CARDS.values(), ids=CARDS.keys())
def test_new_words_in_the_time_of_a_conversation_that_exists(owner, built_from, hidden):
    ids = [str(n) for n in range(len(built_from))] or ['nowhere']
    owner.rows[('users', 'u', 'conversations', 'card')] = {**card(-9000, 90), 'v3_recording_ids': ['other', *ids]}
    for n, fields in enumerate(built_from):
        owner.rows[('users', 'u', 'conversations', str(n))] = recording(**fields)
    held = {**recording(words(2, 18), words(40, 58), **shows('card', 0, 20)), 'id': 'other'}
    deleted_copies.find(owner, 'u', [held])
    assert deleted_copies.hides(held, at(40), at(58)) is hidden
    assert not deleted_copies.hides(held, at(2), at(18))


@pytest.mark.asyncio
async def test_a_pass_after_the_last_deletion_erases_a_recording_with_hidden_speech_too(owner, monkeypatch):
    """Its last conversation was deleted while the recording still waited for a pass."""
    before = {'conversation_id': 'before', 'start': at(-90), 'end': at(-1)}
    held = recording(words(2, 58), deleted_spans=[before])
    assert not await cards_after(owner, monkeypatch, held, passes=1, erased=True)
    assert store._audio_purge_due(owner.rows[OTHER])


@pytest.mark.asyncio
async def test_hidden_speech_goes_with_the_last_conversation_its_recording_shows(owner, monkeypatch):
    cards = await cards_after(owner, monkeypatch, recording(words(2, 58), words(400, 430), words(3000, 3030)))
    assert list(cards) == [(400, 430), (3000, 3030)]
    delete_card(owner, cards[400, 430])
    kept = owner.rows[OTHER]
    assert kept['v3_hides_speech'] and not store._audio_purge_due(kept), 'one conversation is left'
    delete_card(owner, cards[3000, 3030])
    assert store._audio_purge_due(owner.rows[OTHER])


@pytest.mark.asyncio
@pytest.mark.parametrize('entries', ['text', [None, 'text'], None])
async def test_odd_stored_values_do_not_stop_the_owner(owner, monkeypatch, entries):
    delete(owner, 0, 60, started_at='2026-12-01', finished_at=None)
    owner.rows[FIRST]['deleted_spans'][0]['end'] = None
    owner.rows[('users', 'u', 'sync_assignment', '2026-12-01')] = {'entries': entries}
    assert list(await cards_after(owner, monkeypatch, recording(words(2, 58)))) == [(2, 58)]


def test_a_row_that_cannot_be_compared_is_shown_and_a_failed_read_is_repeated(owner, monkeypatch):
    held = recording(words(2, 58))
    fallbacks = []
    monkeypatch.setattr(deleted_copies, 'record_fallback', lambda **fields: fallbacks.append(fields['outcome']))
    answers = Mock(side_effect=[[None], ServiceUnavailable('synthetic')])
    monkeypatch.setattr(deleted_intervals, 'rows_between', answers)
    deleted_copies.find(owner, 'u', [held])
    assert deleted_copies.DELETED not in held and fallbacks == ['degraded']
    with pytest.raises(ServiceUnavailable):
        deleted_copies.find(owner, 'u', [held])


@pytest.mark.parametrize('spans', [[{'conversation_id': 'x'}], [{'start': None, 'end': None}], ['x'], 'text'])
def test_a_recording_with_an_odd_cut_does_not_stop_the_others(owner, spans):
    odd = {**recording(words(2, 58), deleted_spans=spans), 'id': 'odd'}
    held = {**recording(words(2, 58)), 'id': 'other'}
    deleted_copies.find(owner, 'u', [odd, held])
    assert deleted_copies.DELETED not in odd and deleted_copies.hides_speech(held)


def test_a_long_load_with_very_many_newer_deletions_still_finds_the_old_one(owner):
    newer = {'client_session_id': None, 'created_at': at(90000), 'started_at': at(90000), 'finished_at': at(90100)}
    for n in range(deleted_intervals.MARK_PAGE):
        owner.rows[('users', 'u', 'deleted_conversations', str(n))] = newer
    held = {**recording(words(2, 58)), 'id': 'other'}
    later = {**recording(words(2, 58), started_at=at(100000)), 'id': 'later'}
    deleted_copies.find(owner, 'u', [held, later])
    assert deleted_copies.hides_speech(held) and not deleted_copies.hides_speech(later)


def test_recordings_without_a_deletion_nearby_cost_one_query(owner, monkeypatch):
    asked = []
    marks = [{'id': 'old', 'client_session_id': None, 'started_at': at(-9000), 'finished_at': at(-8000)}]
    monkeypatch.setattr(deleted_intervals, 'marks_created_between', lambda *a: asked.append('marks') or list(marks))
    monkeypatch.setattr(deleted_intervals, 'rows_between', lambda *a: asked.append('rows') or [])
    deleted_copies.find(owner, 'u', [recording(words(2, 58)) for _ in range(3)])
    assert asked == ['marks']
    claim = {'conversation_id': 'card', 'start': at(0), 'end': at(60)}
    deleted_copies.find(owner, 'u', [recording(words(2, 58), claims=[claim]), recording()])
    assert asked == ['marks']
    marks.append({'id': 'gone', 'client_session_id': None, 'started_at': at(0), 'finished_at': at(60)})
    deleted_copies.find(owner, 'u', [recording(words(2, 58), id=name) for name in 'abc'])
    assert asked == ['marks', 'marks', 'rows', 'rows', 'rows']


@pytest.mark.parametrize('profile', PROFILES)
def test_what_is_counted_reaches_the_monitoring(profile):
    documents = yaml.safe_load_all((BACKEND / 'deploy' / profile).read_text())
    rules = [rule for document in documents for rule in _keep_regexes(document)]
    for name in ('deleted_copies', 'hidden_speech_ended', 'hidden_speech_late', 'sweep_steps'):
        assert any(re.fullmatch(rule, f'omi_conversations_v3_{name}_total') for rule in rules), name
