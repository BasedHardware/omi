"""A silent card plays its device's sound from a recording it does not name, only while nothing about it is in doubt."""

from copy import deepcopy
from datetime import timedelta

from firebase_admin.exceptions import UnavailableError
from google.api_core.exceptions import ServiceUnavailable
from google.auth.exceptions import TransportError
import pytest

from database import conversations_v3 as store
from database import conversations_v3_leases as leases, legal_holds
from tests.unit.test_conversations_v3_card_sound import AT, at, claimed, card, played, recording, saved, settle, stored
from tests.unit.test_conversations_v3_card_sound import project  # noqa: F401
from tests.unit.test_conversations_v3_review import builder  # noqa: F401
from tests.unit.test_conversations_v3_transactions import _hold, purge_world, strict  # noqa: F401
from utils.conversations.v3 import card_sound, planner, refinement, service, shared_clock

FIRST = 'we should move the synthetic launch to the second week'
SECOND = 'nobody has booked the invented room for that day yet'
OWN = 'these are the words that only the phone copy of the talk holds'
EARLIER = {'conversation_id': 'earlier', 'start': at(0), 'end': at(20)}
ACCOUNT = at(-86400).timestamp()


def copy(**extra):
    """The phone's copy: it holds every word, and no sound was saved from it."""
    words = ((0, 10, FIRST), (10, 20, SECOND), (60, 120, OWN))
    return {**recording('phone', words, sync_live_target=False), 'finished_at': at(120), **extra}


def stream(shift=0, **extra):
    """The live recording of the same time: it saved the sound, and heard the first twenty seconds only."""
    words = ((shift, shift + 10, FIRST), (shift + 10, shift + 20, SECOND))
    base = {'v3_pending': False, 'finished_at': at(120), 'record_lane_owner': 'batch_live_v1', 'sync_live_target': True}
    base['record_projection_revision'] = 1
    return {**recording('live', words, [saved((0, 120))]), 'claims': [EARLIER], **base, **extra}


def silent(**extra):
    """A finished card over the last minute, whose words are the copy's."""
    whole = {'started_at': at(60), 'finished_at': at(120), 'status': 'processing'}
    return card(rids=['phone'], claims={'phone': [{'start': at(60), 'end': at(120)}]}, **{**whole, **extra})


class Beside:
    """What the store holds beside the pass: the recordings around the card, and when the account was created."""

    def __init__(self):
        self.rows, self.asked, self.full = {'live': stream()}, 0, []

    def nearby(self, uid, left, right, loaded):
        self.asked += 1
        return [row for rid, row in self.rows.items() if rid not in loaded]

    def recording(self, uid, rid):
        self.full.append(rid)
        return deepcopy(self.rows[rid])


@pytest.fixture(autouse=True)
def beside(monkeypatch):
    found = Beside()
    monkeypatch.setattr(card_sound, 'nearby', found.nearby)
    monkeypatch.setattr(card_sound, 'read_recording', found.recording)
    monkeypatch.setattr(card_sound, 'account_created_at', lambda uid: ACCOUNT)
    return found


def lent(row):
    return [('live', 60.0, 120.0)] == played(row) and claimed(row, 'live') == [(60.0, 120.0)]


def test_a_silent_card_plays_the_live_sound_and_claims_exactly_that():
    [row] = settle([silent()], copy())
    assert played(row) == [('live', 60.0, 120.0)]
    assert claimed(row, 'live') == [(60.0, 120.0)]
    assert row['v3_recording_ids'] == ['phone'], 'the live recording gave it no words'
    assert [(af['recording_id'], af['recording_file_id']) for af in row['audio_files']] == [('live', 'file')]
    assert row['_v3_claims']['phone'] == silent()['_v3_claims']['phone']


def test_the_commit_gets_the_lender_as_it_was_read(beside):
    loaded = {'phone': copy()}
    card_sound.settle('u', [silent()], loaded)
    assert loaded['live'] == beside.rows['live'], 'so the claim is written, and refused if the lender changed since'
    beside.rows['live']['client_device_id'] = 'mac'
    untouched = {'phone': copy()}
    card_sound.settle('u', [silent()], untouched)
    assert list(untouched) == ['phone']


def test_a_lender_that_the_pass_loaded_lends_the_same(beside):
    beside.rows.clear()
    [row] = settle([silent()], copy(), stream())
    assert lent(row)
    assert beside.full == []


@pytest.mark.parametrize(
    ('reason', 'change'),
    [
        ('none', {'client_device_id': 'mac'}),
        ('none', {'client_device_id': None}),
        ('none', {'source': 'phone'}),
        ('none', {'finished_at': at(60)}),
        ('unusable', {'is_locked': True}),
        ('unusable', {'data_protection_level': 'enhanced'}),
        ('unusable', {'clock': 'imported'}),
        ('unusable', {'capture_time_trust': 'untrusted'}),
        ('unusable', {'imported': True}),
        ('unusable', {'pre_pairing_quarantined': True}),
        ('unusable', {'private_cloud_sync_enabled': False}),
        ('unusable', {'deleted': True}),
        ('unusable', {'discarded': True}),
        ('unusable', {'sync_merged_into': 'other'}),
        ('unusable', {'v3_audio_erased': True}),
        ('unusable', {'v3_audio_purge_pending': True}),
        ('open', {'status': 'in_progress'}),
        ('unplaced_words', {'v3_pending': True}),
        ('unplaced_words', {'transcript_segments': [], 'record_projection_revision': None}),
        ('custody', {'record_wal_original_ids_v1': ['one']}),
        ('custody', {'v3_backfill_run': 'run'}),
        ('taken', {'claims': [EARLIER, {'conversation_id': 'stored', 'start': at(60), 'end': at(120)}]}),
        ('taken', {'deleted_spans': [{'conversation_id': 'gone', 'start': at(55), 'end': at(120)}]}),
        ('silent', {'audio_files': [saved((0, 60))]}),
        ('silent', {'audio_files': [{**saved((0, 120)), 'chunk_spans': []}]}),
        ('clock', {'transcript_segments': []}),
        ('clock', {'transcript_segments': stream()['transcript_segments'][:1]}),
        ('clock', {'transcript_segments': stream(shift=4)['transcript_segments']}),
        ('clock', {'transcript_segments': stream(shift=-4)['transcript_segments']}),
    ],
    ids=lambda value: value if isinstance(value, str) else '-'.join(value),
)
def test_a_doubt_about_the_lender_keeps_the_card_silent(beside, caplog, reason, change):
    row = silent()
    beside.rows['live'].update(change)
    caplog.set_level('INFO')
    assert settle([row], copy()) == [row]
    assert f'outcome={reason}' in caplog.text


@pytest.mark.parametrize(
    'change',
    [
        {'status': 'in_progress'},
        {'v3_unlocked': True},
        {'v3_backfill_run': 'run'},
        {'record_wal_projected_original_ids_v1': ['one']},
        {'v3_recording_ids': ['phone', 'unread']},
    ],
    ids=lambda change: next(iter(change)),
)
def test_a_card_that_may_still_change_borrows_nothing_and_reads_nothing(beside, change):
    row = silent(**change)
    assert settle([row], copy()) == [row]
    assert beside.asked == 0


def test_a_card_that_has_sound_reads_nothing(beside):
    row = silent(recording_pieces=[{'recording_id': 'phone', 'audio_file_id': 'file', 'start': 60.0, 'end': 90.0}])
    assert settle([row], copy(audio_files=[saved((0, 90))])) == [row]
    assert beside.asked == 0


def test_a_moment_that_another_source_of_the_device_plays_is_not_played_twice():
    app = {**recording('app', (), [saved((60, 100))]), 'source': 'app', 'finished_at': at(120)}
    span = [{'start': at(60), 'end': at(100)}]
    pieces = [{'recording_id': 'app', 'audio_file_id': 'file', 'start': 0.0, 'end': 40.0}]
    row = silent(recording_pieces=pieces)
    row = {**row, 'v3_recording_ids': ['phone', 'app'], '_v3_claims': {**row['_v3_claims'], 'app': span}}
    [row] = settle([row], copy(), app)
    assert played(row) == [('app', 0.0, 40.0), ('live', 100.0, 120.0)]


def test_the_words_of_an_untrusted_copy_prove_nothing(beside):
    row = silent()
    assert settle([row], copy(clock='imported', capture_time_trust='untrusted')) == [row]


def test_lines_the_live_recording_took_from_the_copy_do_not_prove_its_clock(beside):
    """They are timed by the phone, so they agree with the copy even when the live sound is minutes away."""
    for segment in beside.rows['live']['transcript_segments']:
        segment['speaker_id_scope'] = 'sync:job'
    row = silent()
    assert settle([row], copy()) == [row]


def test_the_clock_is_proven_near_the_sound_not_somewhere_in_the_recording():
    phrases = [(100.0, 0.0), (110.0, 0.5), (2000.0, 40.0), (2010.0, 41.0)]
    assert list(shared_clock.proven(phrases, 0, 300)) == [(0, 300.0)]
    assert list(shared_clock.proven(phrases, 1800, 2100)) == []
    assert list(shared_clock.proven(phrases, 0, 2100)) == [(0, 300.0), (300.0, 600.0)]
    assert list(shared_clock.proven(phrases[:1], 0, 300)) == [], 'one phrase may have been said twice'


@pytest.mark.parametrize('error', [ServiceUnavailable('synthetic'), None], ids=['failed', 'cut'])
def test_a_read_that_failed_or_was_cut_lends_nothing_and_takes_nothing_back(monkeypatch, error):
    [borrower] = settle([silent()], copy())

    def unread(*_a):
        if error:
            raise error

    monkeypatch.setattr(card_sound, 'nearby', unread)
    row = silent()
    assert settle([row], copy()) == [row]
    [kept] = settle([borrower], copy(), stream())
    assert lent(kept)


def test_a_lender_that_cannot_be_read_lends_nothing(monkeypatch):
    def failing(error):
        def read(*_a):
            raise error

        return read

    row = silent()
    errors = ServiceUnavailable('synthetic'), ConnectionError('synthetic'), TransportError('synthetic')
    for read in (*map(failing, errors), lambda *_a: None):
        monkeypatch.setattr(card_sound, 'read_recording', read)
        assert settle([row], copy()) == [row]


def test_a_moment_deleted_or_claimed_since_the_short_read_is_not_lent(monkeypatch):
    gone, taken = ({'conversation_id': cid, 'start': at(60), 'end': at(90)} for cid in ('gone', 'living'))
    for change in ({'deleted_spans': [gone]}, {'claims': [EARLIER, taken]}):
        monkeypatch.setattr(card_sound, 'read_recording', lambda uid, rid: stream(**change))
        [row] = settle([silent()], copy())
        assert played(row) == [('live', 90.0, 120.0)]


def test_sound_from_before_the_account_is_not_lent(monkeypatch):
    monkeypatch.setattr(card_sound, 'account_created_at', lambda uid: at(90).timestamp())
    [row] = settle([silent()], copy())
    assert played(row) == [('live', 90.0, 120.0)]

    def unknown(uid):
        raise UnavailableError('synthetic')

    row = silent()
    for created in (lambda uid: at(120).timestamp(), unknown):
        monkeypatch.setattr(card_sound, 'account_created_at', created)
        assert settle([row], copy()) == [row]


def test_a_moment_taken_on_any_recording_of_the_device_is_not_lent(beside):
    beside.rows['live']['claims'].append({'conversation_id': 'living', 'start': at(70), 'end': at(75)})
    beside.rows['live']['deleted_spans'] = [{'conversation_id': 'gone', 'start': at(80), 'end': at(85)}]
    gone = [{'conversation_id': 'gone', 'start': at(90), 'end': at(95)}]
    beside.rows['third'] = {**stream(id='third', status='in_progress'), 'claims': [], 'deleted_spans': gone}
    other = card('other', ['mine'], {'mine': [{'start': at(100), 'end': at(105)}]})
    mine = recording('mine', ())
    row, _ = settle([silent(), other], copy(), mine)
    free = [(60.0, 70.0), (75.0, 80.0), (85.0, 90.0), (95.0, 100.0), (105.0, 120.0)]
    assert played(row) == [('live', *span) for span in free]
    assert claimed(row, 'live') == free


def test_two_silent_cards_of_one_moment_both_stay_silent(beside):
    rows = [silent(), {**silent(), 'id': 'twin'}]
    assert settle(rows, copy()) == rows


def test_at_most_three_recordings_are_read_in_full(beside):
    beside.rows = {f'r{n}': stream(id=f'r{n}', transcript_segments=[]) for n in range(6)}
    settle([silent()], copy())
    assert beside.full == ['r0', 'r1', 'r2']


def later(row, lender, *others, copied=None):
    """The next pass over a borrower that is stored as finished."""
    finished, claims = stored(row)
    held = [*lender.get('claims', []), *claims.get('live', [])]
    return settle(
        [{**finished, '_v3_claims': row['_v3_claims']}], copied or copy(), {**lender, 'claims': held}, *others
    )


def test_a_second_pass_changes_nothing(beside):
    [row] = settle([silent()], copy())
    asked = beside.asked
    [again] = later(row, stream())
    assert again == {k: v for k, v in row.items()} | {'status': 'completed', 'v3_unlocked': False}
    assert beside.asked == asked


@pytest.mark.parametrize(
    'change',
    [
        {'deleted': True},
        {'v3_audio_erased': True},
        {'v3_audio_purge_pending': True},
        {'sync_merged_into': 'other'},
        {'pre_pairing_quarantined': True},
        {'is_locked': True},
        {'data_protection_level': 'private'},
    ],
    ids=lambda change: next(iter(change)),
)
def test_a_lender_that_is_deleted_or_locked_stops_playing(change):
    [row] = settle([silent()], copy())
    [gone] = later(row, stream(**change))
    assert played(gone) == [] and gone['audio_files'] == [] and 'live' not in gone['_v3_claims']


def test_the_switch_off_still_stops_a_deleted_lender(monkeypatch):
    [row] = settle([silent()], copy())
    monkeypatch.setenv('CONVERSATIONS_V3_CARD_SOUND', 'off')
    [gone] = later(row, stream(deleted=True))
    assert played(gone) == [] and 'live' not in gone['_v3_claims']


def test_a_moment_that_goes_to_another_conversation_or_a_deletion_stops_playing():
    [row] = settle([silent()], copy())
    taken = {'conversation_id': 'living', 'start': at(70), 'end': at(80)}
    left = [(60.0, 70.0), (80.0, 120.0)]
    for change in ({'claims': [EARLIER, taken]}, {'deleted_spans': [{**taken, 'conversation_id': 'gone'}]}):
        [cut] = later(row, stream(**change))
        assert played(cut) == [('live', *span) for span in left]
        assert claimed(cut, 'live') == left


def test_the_copy_takes_over_once_its_own_sound_is_saved():
    [row] = settle([silent()], copy())
    pieces = [{'recording_id': 'phone', 'audio_file_id': 'file', 'start': 0.0, 'end': 60.0}, *row['recording_pieces']]
    [own] = later({**row, 'recording_pieces': pieces}, stream(), copied=copy(audio_files=[saved((60, 120))]))
    assert played(own) == [('phone', 0.0, 60.0)]
    assert 'live' not in own['_v3_claims']


@pytest.mark.asyncio
@pytest.mark.parametrize('switch', ['on', 'off'])
async def test_a_pass_lends_and_the_next_one_keeps_it_with_the_switch_on_or_off(
    project, monkeypatch, beside, switch  # noqa: F811
):
    copied = copy()
    copied['transcript_segments'] = copied['transcript_segments'][2:]
    proof = copy()['transcript_segments']
    real = shared_clock.offsets
    # The copy's first words belong to an earlier card; here they only prove the clock.
    monkeypatch.setattr(
        shared_clock, 'offsets', lambda words, other: real({**words, 'transcript_segments': proof}, other)
    )
    [row] = await project(copied)
    assert lent(row) and row['v3_recording_ids'] == ['phone']
    finished, claims = stored(row)
    monkeypatch.setenv('CONVERSATIONS_V3_CARD_SOUND', switch)
    heard = {**finished, 'id': 'earlier', 'v3_recording_ids': ['live'], 'recording_pieces': [], **SPAN}
    rows = await project(
        {**copied, 'claims': claims['phone']}, stream(claims=[EARLIER, *claims['live']]), existing=[finished, heard]
    )
    [again] = [each for each in rows if each['id'] == row['id']]
    assert lent(again) and again['recording_pieces'] == row['recording_pieces']


C = ('users', 'synthetic', 'conversations')


def written(strict):  # noqa: F811
    """The borrower as the real commit stores it, beside its two recordings."""
    [row] = settle([silent(transcript_segments=[], structured={})], copy())
    recordings = {'phone': {**copy(), '_v3_revision': 1}, 'live': {**stream(), '_v3_revision': 1}}
    strict.rows.update({(*C, rid): deepcopy(value) for rid, value in recordings.items()})
    token = leases.acquire('synthetic', 'builder', firestore_client=strict)
    store.commit_projection('synthetic', token, recordings, {}, [row], [], firestore_client=strict)
    return strict.rows[(*C, 'card')]


def claims(strict, rid='live'):  # noqa: F811
    return sorted((c['conversation_id'], c['start']) for c in strict.rows[(*C, rid)]['claims'])


def delete(strict, row):  # noqa: F811
    strict.rows[('users', 'synthetic', 'deleted_conversations', row['id'])] = {'conversation_id': row['id']}
    store.release_claims('synthetic', row, firestore_client=strict)
    return strict.rows[(*C, 'live')]


def test_the_commit_writes_the_claim_that_playback_asks_for(strict):  # noqa: F811
    row = written(strict)
    assert claims(strict) == [('card', at(60)), ('earlier', at(0))]
    assert row['v3_recording_ids'] == ['phone']


def test_deleting_the_borrower_deletes_the_sound_it_borrowed(strict):  # noqa: F811
    live = delete(strict, written(strict))
    assert [(s['start'], s['end']) for s in live['deleted_spans']] == [(at(60), at(120))]
    assert claims(strict) == [('earlier', at(0))]
    assert live['v3_audio_purge_pending'] is False, 'the earlier conversation still plays its own part'
    live = delete(strict, {'id': 'earlier', 'v3_derived': True, 'v3_recording_ids': ['live'], **SPAN})
    assert live['claims'] == [] and live['v3_audio_purge_pending'] is True, 'now the file itself goes'


SPAN = {'started_at': at(0), 'finished_at': at(20)}


@pytest.mark.parametrize('shared', [True, False])
@pytest.mark.parametrize('claim', [(60, 120), (60, 60), (None, 120), (60, None), (None, None)])
@pytest.mark.parametrize('piece, marked', [({}, [(60, 120)]), ({'end': 60.0}, [])])
def test_a_deletion_marks_only_time_that_lasts_on_the_lender(strict, shared, claim, piece, marked):  # noqa: F811
    """A mark without a start before its end hides every conversation of the lender, whatever the claim or piece says."""
    row = written(strict)
    [own] = row['recording_pieces']
    row = strict.rows[(*C, 'card')] = {**row, 'recording_pieces': [{**own, **piece}]}
    start, end = (None if second is None else at(second) for second in claim)
    lender = strict.rows[(*C, 'live')]
    lender['claims'] = [{'conversation_id': 'card', 'start': start, 'end': end}, *([EARLIER] if shared else [])]
    live = delete(strict, row)
    assert [(s['start'], s['end']) for s in live['deleted_spans']] == [(at(a), at(b)) for a, b in marked]
    assert live['claims'] == ([EARLIER] if shared else []) and live['v3_audio_purge_pending'] is not shared


def test_deleting_the_other_conversation_leaves_only_the_borrowers_own_time(strict):  # noqa: F811
    row = written(strict)
    live = delete(strict, {'id': 'earlier', 'v3_derived': True, 'v3_recording_ids': ['live'], **SPAN})
    assert [(s['start'], s['end']) for s in live['deleted_spans']] == [(at(0), at(20))]
    assert claims(strict) == [('card', at(60))]
    assert played(row) == [('live', 60.0, 120.0)], 'nothing of the deleted time was ever in it'


def test_a_legal_hold_keeps_the_lender_when_the_last_conversation_goes(strict, purge_world):  # noqa: F811
    delete(strict, written(strict))
    live = delete(strict, {'id': 'earlier', 'v3_derived': True, 'v3_recording_ids': ['live'], **SPAN})
    assert live['v3_audio_purge_pending'] is True
    _hold()
    with pytest.raises(legal_holds.LegalHoldActive):
        service.purge_audio('synthetic', 'live')
    assert purge_world == [] and strict.rows[(*C, 'live')] == live


def test_deleting_the_borrower_does_not_blank_a_neighbour_that_runs_around_it(strict):  # noqa: F811
    """A named recording with a deletion inside a conversation hides that conversation, so the neighbour stays whole."""
    row = written(strict)
    strict.rows[(*C, 'earlier')] = {'id': 'earlier', 'started_at': at(0), 'finished_at': at(90)}
    live = delete(strict, row)
    assert [(s['start'], s['end']) for s in live['deleted_spans']] == [(at(90), at(120))]
    assert claims(strict) == [('earlier', at(0))]


def test_a_merge_takes_the_claim_on_the_lender_along(strict):  # noqa: F811
    row = written(strict)
    strict.rows[(*C, 'merged')] = {'id': 'merged', 'started_at': at(60), 'finished_at': at(120)}
    legacy = {'recording_id': 'card', 'audio_file_id': 'own', 'start': 0, 'end': 1}
    row = {**row, 'recording_pieces': [*row['recording_pieces'], legacy]}
    store.transfer_claims('synthetic', [row], {'id': 'merged'}, firestore_client=strict)
    assert claims(strict) == [('earlier', at(0)), ('merged', at(60))]
    assert claims(strict, 'phone') == [('merged', at(60))]


def test_a_refinement_keeps_the_lender_unnamed_and_claimed():
    [row] = settle([silent()], copy())
    finished, own = stored(row)
    recordings = {'phone': copy(claims=own['phone']), 'live': stream(claims=[EARLIER, *own['live']])}
    joined = refinement._owned_claims([finished], recordings)  # pyright: ignore[reportPrivateUsage]
    assert set(joined) == {'phone', 'live'}
    merged = refinement._merged_row(  # pyright: ignore[reportPrivateUsage]
        [{**finished, 'transcript_segments': [], 'structured': {}, 'kind': 'conversation'}], joined
    )
    assert merged['v3_recording_ids'] == ['phone']
    assert claimed(merged, 'live') == [(60.0, 120.0)]
    unclaimed = {**recordings, 'live': stream()}
    assert refinement._owned_claims([finished], unclaimed) is None  # pyright: ignore[reportPrivateUsage]


def test_an_unavailable_preview_keeps_the_claim_on_what_it_plays():
    [row] = settle([silent()], copy())
    finished, own = stored(row)
    kept = planner.unavailable_preview(
        finished, {'phone': copy(claims=own['phone']), 'live': stream(claims=own['live'])}
    )
    assert claimed(kept, 'live') == [(60.0, 120.0)]


def test_playback_plays_the_lent_piece_and_drops_it_with_the_claim_or_the_lender(strict, monkeypatch):  # noqa: F811
    from database import conversation_tombstones
    from utils.conversations.v3 import audio

    written(strict)
    monkeypatch.setattr(conversation_tombstones, 'is_deleted', lambda uid, cid: False)
    monkeypatch.setattr(audio.conversations_db, 'get_conversation', lambda uid, cid: strict.rows.get((*C, cid)))

    def heard():
        parts = audio.playback_snapshot('synthetic', strict.rows[(*C, 'card')])['_v3_playback_parts']
        return [part.get('intervals') for part in parts]

    assert heard() == [[(60.0, 120.0)]]
    live = strict.rows[(*C, 'live')]
    live['deleted_spans'] = [{'conversation_id': 'gone', 'start': at(60), 'end': at(90)}]
    assert heard() == [[(90.0, 120.0)]]
    live['claims'] = [EARLIER]
    assert heard() == [None], 'no claim, no sound'
