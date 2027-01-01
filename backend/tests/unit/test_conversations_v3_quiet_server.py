"""Words the server is over a day late with make a quiet card (``v3/quiet_server.py``).

The passes run the real ``service.reconcile`` and projection commit on the strict Firestore rows. Synthetic rows only.
"""

from datetime import timedelta

import pytest

from database.conversations_v3_leases import go_recovery_blocked
from utils.batch_pipeline.live_projection import replace_record
from utils.conversations.v3 import quiet_server, service
from tests.unit.test_conversations_v3_claim_growth import strict, owners_import, path  # noqa: F401
from tests.unit.test_conversations_v3_live_passes import (
    T0,
    disable_live_title_unless_test_opts_in,  # noqa: F401
    planner_open,
    reconcile_at,
)
from tests.unit.test_conversations_v3_settle_older import cards, put, synced, talk

DAY = timedelta(days=1)
END = T0 + timedelta(seconds=1000)
READY = T0 + timedelta(minutes=20)
NOW = READY + 3 * DAY


def left_out_a_part(runs=1, applied=None, **mark):
    """What the server leaves on a recording it transcribed without a part it could not read."""
    applied = runs if applied is None else applied
    repair = {'version': 1, 'reason': 'tail_lost_or_unproven', 'finished_at': END, 'upload_revision': 1}
    repair.update(generation=runs, applied_generation=applied, applied_at=NOW, **mark)
    return {'record_audio_closed': False, 'record_audio_partial': repair, 'record_upload_revision': 1}


def kept(rid, start, landed, words='server', **updates):
    """A closed 1,000 s recording whose sound the server stored, with one line every 20 s."""
    row = talk(rid, start, 1000, landed)
    row.update(
        record_lane_owner='batch_live_v1',
        record_audio_closed=True,
        server_batch_audio_start=start.timestamp(),
        server_batch_audio_end=(start + timedelta(seconds=1000)).timestamp(),
        transcript_segments=[
            {
                'id': f'{rid}-{words}-{i}',
                'text': f'{words} {i} ' * 6,
                'start': i * 20.0,
                'end': i * 20.0 + 18,
                'is_user': True,
            }
            for i in range(50)
        ],
    )
    return {**row, **updates}


async def built(strict, monkeypatch, now, rid, **kwargs):  # noqa: F811
    assert await reconcile_at(strict, monkeypatch, now, **kwargs) == 'committed'
    return sorted(cards(strict, rid), key=lambda card: card['started_at'])


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'extra',
    [
        {},
        left_out_a_part(),
        left_out_a_part(runs=2),
        {'server_batch_audio_end': None},  # Also transcribed live: only the server-only lane keeps this field.
        {'server_batch_audio_end': None, **left_out_a_part()},
        {'server_batch_audio_end': END.timestamp() * 1000},  # Not a time in seconds.
        {'sync_recorded_end_at': END, **left_out_a_part(runs=2)},
    ],
    ids=['whole', 'gap', 'found later', 'no stamp', 'no stamp, gap', 'bad stamp', 'after a phone upload'],
)
@pytest.mark.parametrize('ended_ago, quiet', [(3 * DAY, True), (timedelta(hours=20), None)])
async def test_late_words_of_the_servers_own_sound(strict, monkeypatch, extra, ended_ago, quiet):  # noqa: F811
    start = NOW - ended_ago - timedelta(seconds=1000)
    if 'record_audio_partial' in extra:
        mark = {**extra['record_audio_partial'], 'finished_at': start + timedelta(seconds=1000)}
        extra = {**extra, 'record_audio_partial': mark}
    put(strict, kept('old', start, NOW, **extra))
    (card,) = await built(strict, monkeypatch, NOW + timedelta(minutes=30), 'old')
    assert not planner_open(card) and card['v3_process_pending'] is True
    assert card.get('v3_quiet_repair') is quiet


@pytest.mark.asyncio
@pytest.mark.parametrize('extra', [{}, left_out_a_part(), left_out_a_part(runs=2)], ids=['whole', 'gap', 'found later'])
async def test_the_rest_of_an_old_talk_makes_a_quiet_card(strict, monkeypatch, extra):  # noqa: F811
    """Its first words made a card in time. Days later the server's words for the rest of the talk come."""
    row = kept('old', T0, READY, 'phone')
    row['transcript_segments'] = row['transcript_segments'][:20]
    put(strict, row)
    (first,) = await built(strict, monkeypatch, READY + timedelta(hours=1), 'old')
    assert not first.get('v3_quiet_repair')
    written = dict(status='completed', tile_state='done', v3_process_pending=False, v3_notes_written=True)
    strict.rows[path(first['id'])].update(written, summary_covers_through=first['finished_at'])
    stored = strict.rows[path('old')]
    lines = kept('old', T0, NOW)['transcript_segments']
    incoming = {'id': 'in', 'started_at': T0, 'finished_at': row['finished_at'], 'transcript_segments': lines}
    span = {'start': T0.timestamp(), 'end': T0.timestamp() + 1000, 'preserve_existing': True}
    stored.update(replace_record(stored, incoming, span)[0], v3_speech_landed_at=NOW)
    stored.update(extra, v3_pending=True, v3_pending_since=NOW)
    old, new = await built(strict, monkeypatch, NOW + timedelta(minutes=30), 'old')
    assert old['id'] == first['id'] and not old.get('v3_quiet_repair') and not old['v3_process_pending']
    assert len(new['transcript_segments']) == 30 and new['v3_quiet_repair'] is True


async def written(strict, monkeypatch, row):  # noqa: F811
    """The recording's card, finished in time, with its notes written and announced."""
    put(strict, row)
    (card,) = await built(strict, monkeypatch, row['finished_at'] + timedelta(hours=1), 'old')
    notes = dict(status='completed', tile_state='done', v3_process_pending=False, v3_notes_written=True)
    strict.rows[path(card['id'])].update(notes, summary_covers_through=card['finished_at'])
    return card


@pytest.mark.asyncio
@pytest.mark.parametrize('ended_ago, quiet', [(3 * DAY, True), (timedelta(hours=20), None)])
async def test_a_finished_card_the_server_opens_again(strict, monkeypatch, ended_ago, quiet):  # noqa: F811
    """While a part is transcribed later its finished card waits again, and its notes are written once more."""
    start = NOW - ended_ago - timedelta(seconds=1000)
    row = kept('old', start, start + timedelta(seconds=1100))
    lines = row['transcript_segments']
    first = await written(strict, monkeypatch, {**row, 'transcript_segments': lines[:10] + lines[12:]})
    run = {**left_out_a_part(runs=2, applied=1)['record_audio_partial'], 'finished_at': row['finished_at']}
    strict.rows[path('old')].update(record_audio_closed=False, record_audio_partial=run, v3_pending=True)
    (card,) = await built(strict, monkeypatch, NOW, 'old')
    assert card['tile_state'] == 'transcribing' and not card.get('v3_quiet_repair')
    done = {'record_audio_partial': {**run, 'applied_generation': 2}, 'transcript_segments': lines}
    strict.rows[path('old')].update(done, v3_speech_landed_at=NOW, v3_pending=True)
    (card,) = await built(strict, monkeypatch, NOW + timedelta(minutes=30), 'old')
    assert card['id'] == first['id'] and card['v3_process_pending'] is True
    assert len(card['transcript_segments']) == 50
    assert card.get('v3_quiet_repair') is quiet


@pytest.mark.asyncio
@pytest.mark.parametrize('ended_ago, quiet', [(3 * DAY, True), (timedelta(hours=20), None)])
async def test_a_short_card_that_late_words_bring_to_home(strict, monkeypatch, ended_ago, quiet):  # noqa: F811
    start = NOW - ended_ago - timedelta(seconds=1000)
    row = kept('old', start, start + timedelta(seconds=1100))
    lines = row['transcript_segments'][:16]
    short = [{**lines[0], 'text': 'yes'}, {**lines[-1], 'text': 'ok'}]
    first = await written(strict, monkeypatch, {**row, 'transcript_segments': short})
    assert first['home_hidden'] is True and not first.get('v3_quiet_repair')
    stored = strict.rows[path('old')]
    stored.update(transcript_segments=lines, v3_speech_landed_at=NOW, v3_pending=True)
    (card,) = await built(strict, monkeypatch, NOW + timedelta(minutes=30), 'old')
    assert card['id'] == first['id'] and not card['home_hidden']
    assert card.get('v3_quiet_repair') is quiet
    assert bool(card.get('v3_created_pending') or card['v3_process_pending']) is not bool(quiet)


@pytest.mark.asyncio
@pytest.mark.parametrize('upload', [{}, {'sync_recorded_end_at': END}], ids=['alone', 'an upload joined'])
@pytest.mark.parametrize('ended_ago, quiet', [(3 * DAY, True), (timedelta(hours=20), None)])
async def test_a_short_card_shown_while_the_server_still_works_on_it(
    strict, monkeypatch, upload, ended_ago, quiet  # noqa: F811
):
    """The words of a run land a moment before the run is marked as ended, and a pass can fall in between."""
    start = NOW - ended_ago - timedelta(seconds=1000)
    row = kept('old', start, start + timedelta(seconds=1100))
    lines = row['transcript_segments'][:16]
    short = [{**lines[0], 'text': 'yes'}, {**lines[-1], 'text': 'ok'}]
    first = await written(strict, monkeypatch, {**row, 'transcript_segments': short})
    run = left_out_a_part(runs=2, applied=1)['record_audio_partial']
    run.update(finished_at=row['finished_at'], applied_at=row['finished_at'])  # The first run ended back then.
    stored = strict.rows[path('old')]
    stored.update(transcript_segments=lines, v3_speech_landed_at=NOW, v3_pending=True)
    stored.update(record_audio_closed=False, record_audio_partial=run, **upload)
    (card,) = await built(strict, monkeypatch, NOW + timedelta(minutes=30), 'old')
    assert card['id'] == first['id'] and not card['home_hidden'] and card['tile_state'] == 'transcribing'
    assert card.get('v3_quiet_repair') is quiet


@pytest.mark.asyncio
async def test_a_card_whose_outline_failed_is_ordinary_when_the_person_opens_it(strict, monkeypatch):  # noqa: F811
    first = await written(strict, monkeypatch, kept('old', T0, READY))
    failed = dict(status='failed', v3_process_failed=True, v3_process_failure_reason='outline', v3_notes_written=False)
    strict.rows[path(first['id'])].update(failed)
    strict.rows[path('old')].update(v3_pending=True)
    (card,) = await built(strict, monkeypatch, NOW, 'old', on_open=True, conversation_id=first['id'], promote_llm=True)
    assert card['v3_process_pending'] is True and not card.get('v3_quiet_repair')


@pytest.mark.asyncio
async def test_a_quiet_card_stays_quiet_when_it_is_built_again(strict, monkeypatch):  # noqa: F811
    first = await written(strict, monkeypatch, kept('old', T0, NOW))
    strict.rows[path(first['id'])]['v3_quiet_repair'] = True
    strict.rows[path('old')].update(v3_pending=True)
    (card,) = await built(strict, monkeypatch, NOW + timedelta(minutes=30), 'old')
    assert card['id'] == first['id'] and card['v3_quiet_repair'] is True


@pytest.mark.asyncio
async def test_a_card_that_is_still_open_is_not_marked(strict, monkeypatch):  # noqa: F811
    put(strict, kept('old', T0, NOW))
    (card,) = await built(strict, monkeypatch, NOW + timedelta(minutes=1), 'old')
    assert planner_open(card) and not card.get('v3_quiet_repair')
    (card,) = await built(strict, monkeypatch, NOW + timedelta(minutes=30), 'old')
    assert not planner_open(card) and card['v3_quiet_repair'] is True


@pytest.mark.asyncio
async def test_a_short_card_that_stays_off_home_is_not_marked(strict, monkeypatch):  # noqa: F811
    row = kept('old', T0, READY)
    first, last = row['transcript_segments'][0], row['transcript_segments'][15]
    short = [{**first, 'text': 'yes'}, {**last, 'text': 'ok'}]
    hidden = await written(strict, monkeypatch, {**row, 'transcript_segments': short})
    more = [short[0], {**row['transcript_segments'][5], 'text': 'no'}, short[1]]
    strict.rows[path('old')].update(transcript_segments=more, v3_speech_landed_at=NOW, v3_pending=True)
    (card,) = await built(strict, monkeypatch, NOW + timedelta(minutes=30), 'old')
    assert card['id'] == hidden['id'] and card['home_hidden'] and len(card['transcript_segments']) == 3
    assert not card.get('v3_quiet_repair')


@pytest.mark.asyncio
async def test_a_quarantined_card_is_not_marked(strict, monkeypatch):  # noqa: F811
    """Sound from before the account was paired is held back and hidden. It has no notes to be quiet about."""
    monkeypatch.setattr(service, '_resolve_quarantine_anchor', lambda uid, recordings: NOW)
    put(strict, kept('old', T0, NOW, capture_time_trust='untrusted'))
    (card,) = await built(strict, monkeypatch, NOW + timedelta(minutes=30), 'old')
    assert card['home_hidden_reason'] == 'pre_account_untrusted_capture' and not card.get('v3_quiet_repair')


@pytest.mark.asyncio
async def test_a_card_is_marked_only_when_the_server_is_done_with_it(strict, monkeypatch):  # noqa: F811
    put(strict, kept('old', T0, NOW, **left_out_a_part(runs=2, applied=1)))
    (card,) = await built(strict, monkeypatch, NOW + timedelta(minutes=30), 'old')
    assert card['tile_state'] == 'transcribing' and not card.get('v3_quiet_repair')
    strict.rows[path('old')].update(left_out_a_part(runs=2), v3_pending=True)
    (card,) = await built(strict, monkeypatch, NOW + timedelta(minutes=60), 'old')
    assert card['v3_process_pending'] is True and card['v3_quiet_repair'] is True


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'row',
    [
        synced('late', T0, 1000, NOW),
        kept('late', T0, NOW, **left_out_a_part(retry_proof_sha256='proof')),
        kept('late', T0, NOW, **{**left_out_a_part(), 'record_retry_partial': {'version': 1}}),
        kept('late', T0, NOW, record_wal_handoff_present=True),
        kept('late', T0, NOW, sync_recorded_end_at=END),
        kept('late', T0, NOW + timedelta(minutes=1), sync_recorded_end_at=END, **left_out_a_part()),
        kept('late', T0, NOW, record_lane_owner='batch_sync_v1'),
    ],
    ids=[
        'phone file',
        'sound the phone returned',
        'returned, then repaired',
        'the phone log',
        'upload joined',
        'upload joined after a repair',
        'sync lane',
    ],
)
async def test_an_old_talk_the_phone_brings_late_is_an_ordinary_card(strict, monkeypatch, row):  # noqa: F811
    put(strict, row)
    (card,) = await built(strict, monkeypatch, NOW + timedelta(minutes=30), 'late')
    assert not planner_open(card) and not card.get('v3_quiet_repair')


REPAIRED_LONG_AGO = left_out_a_part()
REPAIRED_LONG_AGO['record_audio_partial']['applied_at'] = READY


def released(row, accepted, landed=NOW):
    """What Go Batch leaves when the newest words come from a file the server accepted and held until its release."""
    row.update(v3_speech_landed_at=NOW, v3_released_words_landed_at=landed, v3_held_audio_accepted_at=accepted)
    return row


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'row',
    [
        synced('late', T0, 1000, NOW),
        kept('late', T0, NOW, sync_recorded_end_at=END),
        kept('late', T0, NOW, sync_recorded_end_at=END, **REPAIRED_LONG_AGO),
        kept('late', T0, NOW, record_lane_owner='batch_sync_v1'),
    ],
    ids=['phone file', 'joined the server', 'joined after a repair', 'sync lane'],
)
@pytest.mark.parametrize(
    'accepted, landed, quiet',
    [
        (END + timedelta(minutes=5), NOW, True),
        (NOW - timedelta(hours=30), NOW, True),  # The phone was offline for days. The server then waited over a day.
        (NOW - timedelta(hours=20), NOW, None),
        (END + timedelta(minutes=5), NOW - timedelta(minutes=1), None),  # A phone brought words after the release.
        (None, NOW, None),
    ],
    ids=['held for days', 'phone late, server later', 'held for hours', 'phone words after it', 'no time'],
)
async def test_words_of_a_released_file(strict, monkeypatch, row, accepted, landed, quiet):  # noqa: F811
    put(strict, released({**row}, accepted, landed))
    (card,) = await built(strict, monkeypatch, NOW + timedelta(minutes=30), 'late')
    assert not planner_open(card) and card['v3_process_pending'] is True
    assert card.get('v3_quiet_repair') is quiet


@pytest.mark.parametrize('ended_ago, quiet', [(24.1, True), (23.9, False)])
def test_a_released_file_never_counts_from_before_the_end_of_its_sound(ended_ago, quiet):
    ended = NOW - timedelta(hours=ended_ago)
    source = released({'finished_at': ended}, ended - timedelta(days=2))
    row = {'finished_at': END, 'v3_recording_ids': ['a']}
    quiet_server.mark(row, {'a': source}, NOW)
    assert row.get('v3_quiet_repair', False) is quiet


@pytest.mark.parametrize(
    'source',
    [
        kept('a', T0, NOW, **left_out_a_part(retry_proof_sha256='proof')),
        kept('a', T0, NOW, record_retry_partial={'version': 1}),
        kept('a', T0, NOW, record_wal_handoff_present=True),
        kept('a', T0, NOW, server_batch_audio_end=None, finished_at=None),
        kept('a', T0, NOW, server_batch_audio_end=None, finished_at='unknown'),
    ],
    ids=['sound the phone returned', 'returned, then repaired', 'the phone log', 'no end', 'unreadable end'],
)
def test_a_released_file_is_ordinary_beside_returned_sound_or_without_an_end(source):
    row = {'finished_at': END, 'v3_recording_ids': ['a']}
    quiet_server.mark(row, {'a': released(source, END)}, NOW)
    assert 'v3_quiet_repair' not in row


@pytest.mark.asyncio
@pytest.mark.parametrize('fresh_ago, quiet', [(2, None), (30, True)])
async def test_fresh_words_win_when_an_old_file_joins_them(strict, monkeypatch, fresh_ago, quiet):  # noqa: F811
    """Go never writes an accepted time older than the words that the recording already had."""
    put(strict, released(synced('late', T0, 1000, NOW), NOW - timedelta(hours=fresh_ago)))
    (card,) = await built(strict, monkeypatch, NOW + timedelta(minutes=30), 'late')
    assert card['v3_process_pending'] is True and card.get('v3_quiet_repair') is quiet


@pytest.mark.asyncio
async def test_a_released_file_of_the_historical_tier_owes_no_notes_and_no_news(strict, monkeypatch):  # noqa: F811
    put(strict, released(synced('late', T0, 1000, NOW), END, NOW) | {'processing_tier': 'historical'})
    (card,) = await built(strict, monkeypatch, NOW + timedelta(minutes=30), 'late')
    assert not card['v3_process_pending'] and not card['v3_memory_pending'] and not card['v3_created_pending']


@pytest.mark.asyncio
async def test_a_backfill_is_not_marked(strict, monkeypatch):  # noqa: F811
    put(strict, kept('old', T0, NOW))
    await reconcile_at(strict, monkeypatch, NOW, derive_run='run')
    (card,) = cards(strict, 'old')
    assert not card.get('v3_quiet_repair')


@pytest.mark.parametrize(
    'other, quiet',
    [
        ({'v3_speech_landed_at': READY}, True),
        ({'v3_speech_landed_at': NOW}, False),
        ({'v3_speech_landed_at': READY, 'record_audio_partial': {'applied_at': NOW}}, False),
        ({'v3_speech_landed_at': NOW, 'record_audio_partial': {'applied_at': READY}}, False),
        ({'v3_speech_landed_at': READY, 'v3_pending_since': NOW}, True),
        ({'v3_speech_landed_at': NOW, 'v3_pending_since': READY}, False),
        ({'v3_pending_since': READY}, True),
        ({'_v3_revision': NOW}, False),
        ({'_v3_revision': READY}, True),
        ({}, False),
        (kept('b', T0, NOW, record_audio_closed=False), False),
    ],
)
def test_a_card_with_words_of_another_recording_counts_from_the_newest(other, quiet):
    row = {'finished_at': END, 'v3_recording_ids': ['a', 'b', 'gone'], 'v3_speech_landed_at': NOW}
    quiet_server.mark(row, {'a': kept('a', T0, NOW), 'b': other}, NOW)
    assert row.get('v3_quiet_repair', False) is quiet


@pytest.mark.parametrize('sound_ago, card_ago, quiet', [(24.1, 24.1, True), (23.9, 23.9, False), (72, 23.9, False)])
def test_the_day_is_counted_from_the_end_of_the_sound_and_of_the_card(sound_ago, card_ago, quiet):
    source = kept('a', NOW - timedelta(hours=sound_ago, seconds=1000), NOW)
    row = {'finished_at': NOW - timedelta(hours=card_ago), 'v3_recording_ids': ['a']}
    quiet_server.mark(row, {'a': source}, NOW)
    assert row.get('v3_quiet_repair', False) is quiet


def test_the_servers_own_end_of_the_sound_counts_and_an_upload_without_a_landing_time_changes_nothing():
    source = kept('a', T0, NOW, finished_at=NOW - timedelta(hours=1))
    row = {'finished_at': END, 'v3_recording_ids': ['a']}
    quiet_server.mark(row, {'a': source}, NOW)
    assert row['v3_quiet_repair'] is True
    joined = kept('a', T0, None, sync_recorded_end_at=END, **left_out_a_part())
    assert quiet_server.sound_stored_at(joined) == END


def test_a_backfill_and_a_card_without_server_sound_are_left_alone():
    for extra, source in (({'backfilled': True}, kept('a', T0, NOW)), ({}, {'v3_speech_landed_at': READY})):
        row = {'finished_at': END, 'v3_recording_ids': ['a'], **extra}
        quiet_server.mark(row, {'a': source}, NOW)
        assert 'v3_quiet_repair' not in row


def test_go_chased_card_stays_quiet_even_when_the_words_are_new():
    card = {'v3_recording_ids': ['r'], 'finished_at': END}
    quiet_server.mark(card, {'r': {'go_record_chase': True, 'v3_quiet_repair': True}}, NOW)
    assert card['v3_quiet_repair'] is True


@pytest.mark.parametrize('key', ['paused', 'guarded', 'v3_blocked_head', 'v3_size_quarantine', 'v3_set_aside_reason'])
def test_go_chaser_does_not_release_parked_owners(key):
    assert go_recovery_blocked({key: T0})
    assert not go_recovery_blocked({key: None})
