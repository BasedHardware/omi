"""A card whose text was ready more than a day ago is saved quietly (``v3/quiet_late.py``).

The account under test was stuck: its recordings have had their words for days when the builder runs again. The passes
run the real ``service.reconcile`` and projection commit on the strict Firestore rows. Synthetic rows only.
"""

from datetime import timedelta
import logging

import pytest

from database import conversations_v3 as store
from utils.conversations.v3 import delivery_origin, policy, quiet_late, service
from utils.other import recap_window
from tests.unit.test_conversations_v3_claim_growth import strict, owners_import, path  # noqa: F401
from tests.unit.test_conversations_v3_live_passes import (
    T0,
    disable_live_title_unless_test_opts_in,  # noqa: F401
    planner_open,
    reconcile_at,
)
from tests.unit.test_conversations_v3_settle_older import cards, put, synced, talk

DAY = timedelta(days=1)
READY = T0 + timedelta(minutes=20)
NOW = READY + 3 * DAY


async def run(strict, monkeypatch, now, **kwargs):  # noqa: F811
    assert await reconcile_at(strict, monkeypatch, now, **kwargs) == 'committed'


def finished(strict, rid):  # noqa: F811
    (card,) = cards(strict, rid)
    assert not planner_open(card)
    return card


def written(strict, card):  # noqa: F811
    """What the summary stage leaves on the stored card."""
    strict.rows[path(card['id'])].update(
        status='completed',
        tile_state='done',
        v3_process_pending=False,
        v3_notes_written=True,
        summary_covers_through=card['finished_at'],
    )


@pytest.mark.asyncio
@pytest.mark.parametrize('waited, quiet', [(DAY, None), (DAY + timedelta(seconds=1), True), (30 * DAY, True)])
async def test_the_day_is_counted_from_when_the_text_was_ready(strict, monkeypatch, waited, quiet):  # noqa: F811
    put(strict, synced('old', T0, 1000, READY))
    await run(strict, monkeypatch, READY + waited)
    card = finished(strict, 'old')
    assert card.get('v3_quiet_repair') is quiet
    # Its notes are owed either way.
    assert card['v3_process_pending'] is True


@pytest.mark.asyncio
async def test_an_old_talk_that_the_phone_uploads_late_is_an_ordinary_card(strict, monkeypatch):  # noqa: F811
    put(strict, synced('late', T0, 1000, NOW - timedelta(hours=1)))
    await run(strict, monkeypatch, NOW)
    assert not finished(strict, 'late').get('v3_quiet_repair')


@pytest.mark.asyncio
async def test_a_new_talk_of_the_same_person_is_an_ordinary_card(strict, monkeypatch, caplog):  # noqa: F811
    put(strict, synced('old', T0, 1000, READY))
    put(strict, talk('new', NOW - timedelta(hours=1), 1000, NOW - timedelta(minutes=30)))
    with caplog.at_level(logging.INFO):
        await run(strict, monkeypatch, NOW)
    assert finished(strict, 'old')['v3_quiet_repair'] is True
    assert not finished(strict, 'new').get('v3_quiet_repair')
    assert [r.message for r in caplog.records if 'v3_quiet_late' in r.message] == ['event=v3_quiet_late cards=1']


@pytest.mark.asyncio
async def test_a_conversation_counts_from_its_newest_text(strict, monkeypatch):  # noqa: F811
    put(strict, synced('first', T0, 600, READY))
    put(strict, synced('second', T0 + timedelta(seconds=602), 600, NOW - timedelta(hours=1)))
    await run(strict, monkeypatch, NOW)
    card = finished(strict, 'first')
    assert set(card['v3_recording_ids']) == {'first', 'second'} and not card.get('v3_quiet_repair')


@pytest.mark.asyncio
async def test_rearming_synced_recordings_does_not_make_their_first_card_new(strict, monkeypatch):  # noqa: F811
    for i, rid in enumerate(('one', 'two', 'three')):
        start = T0 + timedelta(minutes=6 * i)
        landed = READY + timedelta(minutes=i)
        put(strict, synced(rid, start, 360, landed, sync_live_target=False, v3_pending_since=NOW))

    await run(strict, monkeypatch, NOW)
    card = finished(strict, 'one')
    assert set(card['v3_recording_ids']) == {'one', 'two', 'three'}
    assert card['v3_speech_landed_at'] == READY + timedelta(minutes=2)
    assert card['v3_quiet_repair'] and card['v3_process_pending']


@pytest.mark.asyncio
@pytest.mark.parametrize('pending_since, quiet', [(READY, True), (NOW - timedelta(hours=1), None)])
async def test_text_from_before_the_stamp_counts_from_when_it_began_to_wait(
    strict, monkeypatch, pending_since, quiet  # noqa: F811
):
    row = synced('old', T0, 1000, pending_since)
    del row['v3_speech_landed_at']
    put(strict, row)
    await run(strict, monkeypatch, NOW)
    assert finished(strict, 'old').get('v3_quiet_repair') is quiet


@pytest.mark.parametrize(
    'sources, ready',
    [
        # A recording another card already took, from before the stamp: its last write bounds its words.
        ([{'v3_speech_landed_at': READY}, {'_v3_revision': READY + DAY}], READY + DAY),
        ([{'v3_speech_landed_at': READY, 'v3_pending_since': NOW, '_v3_revision': NOW}], READY),
        ([{'v3_pending_since': READY, '_v3_revision': NOW}], READY),
        # Words landed as they were said, and the talk went on after the last stamp.
        ([{'v3_speech_landed_at': T0 - DAY}], T0 + timedelta(seconds=1000)),
        ([{'v3_speech_landed_at': READY}, {}], None),
    ],
)
def test_when_the_text_was_ready(sources, ready):
    assert quiet_late.text_ready_at({'finished_at': T0 + timedelta(seconds=1000)}, sources) == ready


SHORT = {'home_hidden': False, 'home_hidden_reason': 'below_word_minimum'}
HIDDEN = {'home_hidden': True, 'home_hidden_reason': 'wearer_recognition_uncertain'}
SHOWN = {'home_hidden': False, 'home_hidden_reason': 'conversation'}


@pytest.mark.parametrize(
    'before, after, quiet',
    [
        (SHOWN, SHOWN, None),
        (SHOWN, HIDDEN, None),
        (HIDDEN, HIDDEN, None),
        # A short card is not announced, on Home or not. New words may still make it a conversation to announce.
        (HIDDEN, SHORT, None),
        (SHORT, SHORT, None),
        (HIDDEN, SHOWN, True),
        (SHORT, SHOWN, True),
        ({**HIDDEN, 'v3_created_delivered_at': READY}, SHOWN, None),
        # The person asked for its notes again, and it keeps its tasks.
        ({**HIDDEN, 'v3_created_withheld': True}, SHOWN, None),
    ],
)
def test_a_card_with_notes_is_marked_only_when_it_first_owes_an_announcement(before, after, quiet):
    row = {'finished_at': T0, 'v3_recording_ids': ['a'], **after}
    quiet_late.mark(row, {'v3_notes_written': True, **before}, {'a': {'v3_speech_landed_at': READY}}, NOW)
    assert row.get('v3_quiet_repair') is quiet


async def shown_later(strict, monkeypatch, landed, now, repair=None, **stored):  # noqa: F811
    """A card finished in time with its notes, hidden from Home because it was not clear who spoke. Its recording is
    built again days later, and then the card belongs on Home."""
    put(strict, synced('old', T0, 1000, landed))
    await run(strict, monkeypatch, landed + timedelta(minutes=5))
    hidden = finished(strict, 'old')
    written(strict, hidden)
    hidden = strict.rows[path(hidden['id'])]
    hidden.update(HIDDEN | stored)
    assert not hidden.get('v3_quiet_repair') and not policy.created_eligible(hidden)  # not announced while hidden
    strict.rows[path('old')].update(v3_pending=True, v3_pending_since=landed, record_audio_partial=repair)
    await run(strict, monkeypatch, now)
    card = finished(strict, 'old')
    assert card['id'] == hidden['id'] and card['home_hidden'] is False
    return card


@pytest.mark.asyncio
@pytest.mark.parametrize('waited, quiet', [(timedelta(hours=1), None), (DAY, None), (DAY + timedelta(seconds=1), True)])
async def test_a_hidden_card_first_shown_a_day_after_its_text_is_not_announced(
    strict, monkeypatch, waited, quiet  # noqa: F811
):
    card = await shown_later(strict, monkeypatch, READY, READY + waited)
    assert card.get('v3_quiet_repair') is quiet
    assert bool(card.get('v3_created_pending')) is (quiet is None)  # what connected apps and the webhook are sent from
    assert card['v3_process_pending'] is False and card['v3_notes_written'] is True


@pytest.mark.asyncio
@pytest.mark.parametrize('landed, quiet', [(READY + timedelta(hours=1), True), (NOW - timedelta(hours=1), False)])
async def test_first_show_after_a_phone_upload_joins_a_server_recording(
    strict, monkeypatch, landed, quiet  # noqa: F811
):
    put(strict, talk('live', T0, 1000, READY, record_lane_owner='batch_live_v1', record_audio_closed=True))
    await run(strict, monkeypatch, READY + timedelta(minutes=5))
    card = finished(strict, 'live')
    # The card was hidden before its first notes. The phone then supplied the newest words.
    strict.rows[path(card['id'])].update(HIDDEN)
    strict.rows[path('live')].update(
        sync_recorded_end_at=card['finished_at'],
        v3_speech_landed_at=landed,
        v3_pending=True,
        v3_pending_since=NOW,
    )

    await run(strict, monkeypatch, NOW)
    shown = finished(strict, 'live')
    assert shown['id'] == card['id'] and not shown['home_hidden']
    assert bool(shown.get('v3_quiet_repair')) is quiet
    assert policy.created_eligible({**shown, 'status': 'completed', 'v3_notes_written': True}) is not quiet


@pytest.mark.asyncio
async def test_a_card_announced_before_it_was_hidden_is_left_as_it_is(strict, monkeypatch):  # noqa: F811
    card = await shown_later(strict, monkeypatch, READY, NOW, v3_created_delivered_at=READY)
    assert not card.get('v3_quiet_repair') and not card.get('v3_created_pending')


@pytest.mark.asyncio
async def test_fresh_words_in_an_old_talk_are_announced(strict, monkeypatch):  # noqa: F811
    """The talk is three days old, its text is an hour old: the phone was late, so the person has not seen it."""
    card = await shown_later(strict, monkeypatch, NOW, NOW + timedelta(hours=1))
    assert not card.get('v3_quiet_repair') and card['v3_created_pending'] is True


@pytest.mark.asyncio
@pytest.mark.parametrize('new_words', [True, False])
async def test_an_old_card_shown_during_an_audio_repair_is_never_announced(
    strict, monkeypatch, new_words  # noqa: F811
):
    """Neither when it is shown nor when the repair has ended, with more words or without."""
    monkeypatch.setattr(store, 'outline_attempt', lambda *args, **kwargs: True)  # three passes read the same words
    repair = {'generation': 1, 'applied_generation': 0}
    shown = await shown_later(strict, monkeypatch, READY, NOW, repair=repair)
    assert shown['tile_state'] == 'transcribing' and shown['v3_quiet_repair'] is True
    assert not shown.get('v3_created_pending') and not policy.created_eligible({**shown, 'status': 'completed'})
    ended = {'generation': 1, 'applied_generation': 1, 'applied_at': NOW + timedelta(minutes=5)}
    whole = synced('old', T0, 1000, NOW + timedelta(minutes=5) if new_words else READY, record_audio_partial=ended)
    if new_words:
        whole['transcript_segments'][10]['text'] += 'found again ' * 20
    put(strict, {**whole, 'claims': strict.rows[path('old')]['claims']})
    await run(strict, monkeypatch, NOW + timedelta(minutes=10))
    card = finished(strict, 'old')
    assert card['id'] == shown['id'] and card['v3_process_pending'] is True  # its notes are written again
    written(strict, card)
    card = strict.rows[path(card['id'])]
    assert not card.get('v3_created_pending') and not policy.created_eligible(card)
    assert policy.created_eligible({**card, 'v3_quiet_repair': False})  # the mark is all that keeps it quiet


@pytest.mark.asyncio
async def test_a_short_card_that_stays_hidden_beside_a_full_one_is_not_marked(strict, monkeypatch):  # noqa: F811
    """Every pass lists it and then hides it again: it was not shown, and new words may still make it a conversation."""
    monkeypatch.setenv('CONVERSATIONS_V3_HOME_LIST_SHORT', 'on')
    put(strict, synced('full', T0, 1000, READY))
    await run(strict, monkeypatch, READY + timedelta(minutes=5))
    put(strict, synced('short', T0 + timedelta(seconds=1100), 180, READY))
    await run(strict, monkeypatch, READY + timedelta(minutes=10))
    short = finished(strict, 'short')
    written(strict, short)
    strict.rows[path('short')].update(v3_pending=True, v3_pending_since=READY)
    await run(strict, monkeypatch, NOW)
    card = finished(strict, 'short')
    assert card['id'] == short['id'] and card['home_hidden'] is short['home_hidden'] is True
    assert card['home_hidden_reason'] == 'below_word_minimum' and not card.get('v3_quiet_repair')


@pytest.mark.asyncio
@pytest.mark.parametrize('rest_landed, quiet', [(READY, True), (NOW - timedelta(hours=1), None)])
async def test_a_card_built_in_parts_is_marked_only_when_it_is_whole(
    strict, monkeypatch, rest_landed, quiet  # noqa: F811
):
    # The pass reads a page of the backlog, and the talk goes on in the next one (store.load sets this mark).
    put(strict, synced('old', T0, 1000, READY, _v3_page_continues=True))
    await run(strict, monkeypatch, NOW)
    (part,) = cards(strict, 'old')
    assert planner_open(part) and not part.get('v3_quiet_repair')
    strict.rows[path('old')].update(_v3_page_continues=False)
    put(strict, synced('rest', T0 + timedelta(seconds=1002), 600, rest_landed))
    await run(strict, monkeypatch, NOW + timedelta(minutes=1))
    whole = finished(strict, 'rest')
    assert whole['id'] == part['id'] and whole.get('v3_quiet_repair') is quiet


@pytest.mark.asyncio
async def test_a_card_that_was_finished_in_time_stays_ordinary(strict, monkeypatch):  # noqa: F811
    put(strict, synced('a', T0, 1000, READY))
    await run(strict, monkeypatch, READY + timedelta(hours=1))
    # The summary never ran and the account is built again days later.
    assert finished(strict, 'a')['v3_process_pending'] is True
    strict.rows[path('a')].update(v3_pending=True, v3_pending_since=READY)
    await run(strict, monkeypatch, NOW)
    row = finished(strict, 'a')
    assert not row.get('v3_quiet_repair')
    assert service.writers.prepare_sweep_summary('synthetic', row['id'], row, NOW, firestore_client=strict)
    assert strict.rows[path(row['id'])]['v3_quiet_repair']


@pytest.mark.asyncio
async def test_sweep_silences_a_late_manual_end_at_planning(strict, monkeypatch):  # noqa: F811
    put(strict, synced('a', T0, 1000, READY, v3_manual_end=True))
    with delivery_origin('sweep'):
        await run(strict, monkeypatch, NOW)
    card = finished(strict, 'a')
    assert policy.manual_intent(card) and card['v3_quiet_repair']


@pytest.mark.asyncio
@pytest.mark.parametrize('new_words', [True, False])
@pytest.mark.parametrize('waited, quiet', [(timedelta(minutes=5), None), (2 * DAY, True)])
@pytest.mark.parametrize('first_pass', [READY + timedelta(minutes=10), NOW - timedelta(minutes=5)])
async def test_a_card_held_by_an_audio_repair_counts_from_its_end(
    strict, monkeypatch, waited, quiet, new_words, first_pass  # noqa: F811
):
    """The builder waited for the repair. It may end without new words, so with the old text stamp."""
    put(strict, synced('a', T0, 1000, READY, record_audio_partial={'generation': 1, 'applied_generation': 0}))
    await run(strict, monkeypatch, first_pass)
    waiting = finished(strict, 'a')
    assert waiting['tile_state'] == 'transcribing' and not waiting.get('v3_quiet_repair')
    ended = {'generation': 1, 'applied_generation': 1, 'applied_at': NOW}
    whole = synced('a', T0, 1000, NOW if new_words else READY, record_audio_partial=ended)
    put(strict, {**whole, 'claims': strict.rows[path('a')]['claims']})
    await run(strict, monkeypatch, NOW + waited)
    card = finished(strict, 'a')
    assert card['v3_process_pending'] is True and card.get('v3_quiet_repair') is quiet


@pytest.mark.asyncio
async def test_a_quarantined_card_is_left_alone(strict, monkeypatch):  # noqa: F811
    monkeypatch.setattr(service.pre_pairing_quarantine, 'is_pre_pairing_quarantined', lambda row: True)
    monkeypatch.setattr(service.pre_pairing_quarantine, 'stamp_quarantine', lambda row, **_: None)
    put(strict, synced('old', T0, 1000, READY))
    await run(strict, monkeypatch, NOW)
    assert not any(row.get('v3_quiet_repair') for row in cards(strict, 'old'))


@pytest.mark.asyncio
async def test_a_quiet_card_stays_quiet_when_it_is_built_again(strict, monkeypatch):  # noqa: F811
    put(strict, synced('old', T0, 1000, READY))
    await run(strict, monkeypatch, NOW)
    written(strict, finished(strict, 'old'))
    # Its phone uploads the next piece of the same talk: new words, landed now.
    grown = synced('old', T0, 1400, NOW + timedelta(hours=1))
    row = strict.rows[path('old')]
    row.update({key: grown[key] for key in ('finished_at', 'transcript_segments', 'v3_pending', 'v3_speech_landed_at')})
    row['v3_pending_since'] = NOW + timedelta(hours=1)
    await run(strict, monkeypatch, NOW + timedelta(hours=2))
    built = {card['id']: card for card in cards(strict, 'old')}
    card = min(built.values(), key=lambda card: card['started_at'])
    assert card['v3_quiet_repair'] is True
    # Nothing that sends or lists what is new may use it.
    card = {**card, 'status': 'completed', 'v3_notes_written': True, 'v3_process_pending': False}
    assert not policy.created_eligible(card)
    assert policy.created_eligible({**card, 'v3_quiet_repair': False, 'home_hidden': False, 'home_hidden_reason': None})
    assert not recap_window.may_read(card)


@pytest.mark.asyncio
async def test_a_backfill_is_not_marked(strict, monkeypatch):  # noqa: F811
    put(strict, synced('old', T0, 1000, READY))
    await reconcile_at(strict, monkeypatch, NOW, derive_run='run')
    assert not finished(strict, 'old').get('v3_quiet_repair')


@pytest.mark.parametrize(
    'waited, quiet', [(DAY - timedelta(seconds=1), False), (DAY, False), (DAY + timedelta(seconds=1), True)]
)
def test_first_notes_count_from_words_not_card_creation(waited, quiet):
    row = {
        'v3_derived': True,
        'finished_at': T0,
        'created_at': NOW,
        'arrival_at': NOW,
        'v3_speech_landed_at': READY,
    }
    assert bool(quiet_late.first_notes(row, READY + waited)) is quiet
    assert not quiet_late.first_notes({**row, 'status': 'in_progress'}, NOW)
    assert not quiet_late.first_notes(
        row, NOW, [{'v3_speech_landed_at': READY, 'record_audio_partial': {'applied_at': NOW}}]
    )
