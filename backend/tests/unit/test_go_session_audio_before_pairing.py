"""No playable audio is kept of a Go Batch recording that is hidden as from before pairing."""

from datetime import datetime, timedelta, timezone
import io
import wave

from google.api_core.exceptions import ServiceUnavailable
import pytest

from database import legal_holds
from tests.unit.test_go_session_audio import CID, KEYS, START, UID, _segment, save, world  # noqa: F401
from utils.batch_pipeline import go_session_audio
from utils.conversations.final_pass_split import split_segment_id
from utils.other import storage

FLAG = {'pre_pairing_quarantined': True}
REASON = {'home_hidden_reason': 'pre_account_untrusted_capture'}
HIDDEN = {**FLAG, **REASON, 'home_hidden': True, 'home_list_visible': False, 'terminal_no_derived_effects': True}


@pytest.mark.parametrize('mark', [HIDDEN, FLAG, REASON, {**HIDDEN, 'recording': True}, {**HIDDEN, 'v3_derived': True}])
@pytest.mark.parametrize('cloud_sync', [True, False, None])
def test_a_recording_with_the_mark_is_not_saved(world, mark, cloud_sync):  # noqa: F811
    world.row.update(mark, private_cloud_sync_enabled=cloud_sync)
    before = dict(world.row)
    alerted = go_session_audio.PIECES.labels('row_sync_off')._value.get()
    for options in ({'dry_run': True}, {}):
        assert save(**options) == {'row_sync_off_before_pairing': 1, 'row_sync_off': 1}
        assert (world.stored, world.fetches, world.projected, world.row) == ({}, [], [], before)
    assert world.states == dict.fromkeys(KEYS, 'row_sync_off') and world.finished == 1
    assert go_session_audio.PIECES.labels('row_sync_off')._value.get() == alerted


@pytest.mark.parametrize(
    'other', [{}, {'pre_pairing_quarantined': False}, {'home_hidden': True, 'home_hidden_reason': 'x'}]
)
def test_a_recording_without_the_mark_is_saved(world, other):  # noqa: F811
    world.row.update(other)
    assert save() == {'stored': 2, 'saved': 1}
    assert len(world.stored) == 2 and world.states == dict.fromkeys(KEYS, 'saved')


def test_a_recording_that_is_shown_again_is_saved_with_its_next_save(world):  # noqa: F811
    world.row.update(HIDDEN)
    save()
    world.row.update(pre_pairing_quarantined=False, home_hidden=False, home_hidden_reason=None)
    assert save() == {'stored': 2, 'saved': 1}


def test_storage_that_is_off_wins(world):  # noqa: F811
    world.row.update(HIDDEN)
    world.user.update(private_cloud_sync_enabled=False)
    assert save() == {'sync_off': 1} and world.states == dict.fromkeys(KEYS, 'sync_off')


def test_an_undated_recording_waits_until_its_text_is_placed(world):  # noqa: F811
    world.row.update(capture_time_trust='untrusted', v3_pending=True)
    assert save() == {'unplaced': 1}
    assert (world.stored, world.fetches, world.states, world.finished) == ({}, [], {}, 0)  # Still owed.
    world.row.update(v3_pending=False)
    assert save() == {'stored': 2, 'saved': 1}


@pytest.mark.parametrize('row', [{'v3_pending': True}, {'capture_time_trust': 'untrusted'}])
def test_nothing_else_waits(world, row):  # noqa: F811
    world.row.update(row)
    assert save() == {'stored': 2, 'saved': 1}


@pytest.mark.parametrize('uploads', [1, 2])
def test_a_recording_that_is_hidden_during_its_save_keeps_no_copy(world, uploads):  # noqa: F811
    done = []

    def hide(_cid, start):
        done.append(start)
        if len(done) == uploads:
            world.row.update(HIDDEN)

    world.bucket.after = hide
    assert save() == {'stored': 0, 'row_sync_off_before_pairing': 1, 'row_sync_off': 1}
    assert not world.stored and world.states == dict.fromkeys(KEYS, 'row_sync_off') and world.finished == 1
    # The staged copies are still there, so it is saved again once it is shown again.
    world.bucket.after = None
    world.row.update(pre_pairing_quarantined=False, home_hidden_reason=None)
    assert save() == {'stored': 2, 'saved': 1}


def test_a_check_that_fails_erases_nothing(world, monkeypatch):  # noqa: F811
    read, asked = go_session_audio._read_row, []

    def fail_after_the_first(*args):
        asked.append(args)
        if len(asked) > 1:
            raise ServiceUnavailable('no answer')
        return read(*args)

    monkeypatch.setattr(go_session_audio, '_read_row', fail_after_the_first)
    with pytest.raises(ServiceUnavailable):
        save()
    assert len(world.stored) == 2 and world.finished == 0  # Asked for again, and the copies are found then.
    monkeypatch.setattr(go_session_audio, '_read_row', read)
    assert save() == {'present': 2, 'saved': 1}


def test_only_what_the_save_itself_wrote_is_erased(world, monkeypatch):  # noqa: F811
    monkeypatch.setattr(go_session_audio, 'BATCH', 1)
    save()
    first = set(world.bucket.names)
    assert len(first) == 2
    world.states.clear()
    world.bucket.names.discard(max(first))  # The second piece has to be written again.
    world.bucket.after = lambda *_args: world.row.update(HIDDEN)
    save()
    assert world.bucket.names == {min(first)}


def test_a_piece_that_is_recorded_as_saved_keeps_its_copy(world, monkeypatch):  # noqa: F811
    third = '3' * 64
    world.stage(third, 10.0)
    uri = f'gs://staging/{world.name(third)}#7'
    piece = {'key': third, 'capture_start': START + 20, 'capture_end': START + 30, 'audio_uri': uri, 'segments': 1}
    world.chunks.append(piece)
    world.row['transcript_segments'].append(_segment(third, 'c0', 21.0, 22.0))
    monkeypatch.setattr(go_session_audio, 'BATCH', 1)
    world.bucket.after = lambda _cid, start: world.row.update(HIDDEN) if start >= START + 20 else None
    save()
    assert world.states == {KEYS[0]: 'saved', KEYS[1]: 'row_sync_off', third: 'row_sync_off'}
    assert len(world.stored) == 1  # workerd never changes a saved piece, so its copy must stay.


def test_a_legal_hold_keeps_what_was_written(world, monkeypatch):  # noqa: F811
    def held(_uid):
        raise legal_holds.LegalHoldActive('held')

    monkeypatch.setattr(storage, 'audio_purge_gate', held)
    world.bucket.after = lambda *_args: world.row.update(HIDDEN)
    with pytest.raises(legal_holds.LegalHoldActive):
        save()
    assert world.stored


def _cards(world, *claims, **cards):  # noqa: F811
    """Claims as ``(card, start, end)`` in seconds of the recording, and each card's own fields."""
    at = lambda seconds: datetime.fromtimestamp(START + seconds, timezone.utc)
    spans = [{'conversation_id': card, 'start': at(start), 'end': at(end)} for card, start, end in claims]
    world.row.update(capture_time_trust='untrusted', recording=True, claims=spans)
    world.client.rows.update({('users', UID, 'conversations', card): row for card, row in cards.items()})


@pytest.fixture
def no_margin(monkeypatch):
    """The cut itself, exactly at the claims."""
    monkeypatch.setattr(go_session_audio, 'BORDER_SECONDS', 0.0)


def _times(world):  # noqa: F811
    return {round(float(start) - START, 3): round(seconds, 3) for start, (seconds, _level) in world.stored.items()}


def test_only_the_times_of_shown_cards_are_saved(world, no_margin):  # noqa: F811
    _cards(world, ('dark', 1, 2), ('light', 3, 4), ('light', 11, 12), dark=HIDDEN, light={})
    assert save() == {'stored': 2, 'saved': 1}
    # The first piece keeps its shown words only. Nothing hidden reaches into the second, so it is stored whole.
    assert _times(world) == {3.0: 1.0, 10.0: 10.0}
    assert world.states == dict.fromkeys(KEYS, 'saved')


@pytest.mark.parametrize('options', [{'dry_run': True}, {}])
def test_a_piece_with_hidden_words_only_gets_no_copy_and_no_alert(world, options):  # noqa: F811
    _cards(world, ('dark', 1, 4), ('light', 11, 12), dark=FLAG, light={})
    alerted = go_session_audio.PIECES.labels('no_retained_text')._value.get()
    assert save(**options) == {'before_pairing': 1, 'stored': 1, 'saved': 1}
    assert go_session_audio.PIECES.labels('no_retained_text')._value.get() == alerted
    if not options:
        assert _times(world) == {10.0: 10.0} and world.finished == 1
        assert world.states == {KEYS[0]: 'row_sync_off', KEYS[1]: 'saved'}
        # Shown again, it is saved with the recording's next save.
        world.client.rows[('users', UID, 'conversations', 'dark')] = {}
        assert save() == {'stored': 1, 'saved': 1} and _times(world) == {0.0: 10.0, 10.0: 10.0}


def test_a_time_that_a_hidden_and_a_shown_card_hold_is_hidden(world, no_margin):  # noqa: F811
    _cards(world, ('light', 1, 4), ('dark', 3.5, 4), ('light', 11, 12), dark=REASON, light={})
    save()
    assert _times(world) == {1.0: 1.0, 3.0: 0.5, 10.0: 10.0}


def test_a_hidden_time_without_words_is_not_saved_with_its_piece(world, no_margin):  # noqa: F811
    _cards(world, ('light', 1, 4), ('dark', 6, 9), ('light', 11, 12), dark=HIDDEN, light={})
    save()
    assert _times(world) == {1.0: 1.0, 3.0: 1.0, 10.0: 10.0}


def test_a_line_that_was_split_between_a_shown_and_a_hidden_card_is_cut(world, no_margin):  # noqa: F811
    """The first part keeps the line's own id, so counting the lines finds nothing missing."""
    world.chunks[0]['segments'] = 1
    world.row['transcript_segments'].pop(1)
    world.row['transcript_segments'].insert(1, _segment(KEYS[0], split_segment_id('a0', 1), 2.0, 4.0))
    _cards(world, ('light', 1, 2), ('dark', 2, 4), ('light', 11, 12), dark=HIDDEN, light={})
    save()
    assert _times(world) == {1.0: 1.0, 10.0: 10.0}


@pytest.mark.parametrize('claims', [[('light', 1, 4)], [('light', 1, 4), ('gone', 11, 12)]])
def test_words_on_no_shown_card_are_not_saved_beside_a_hidden_one(world, claims):  # noqa: F811
    _cards(world, *claims, ('dark', 15, 16), dark=HIDDEN, light={})
    assert save() == {'stored': 1, 'before_pairing': 1, 'saved': 1}
    assert _times(world) == {0.0: 10.0}


def test_words_on_no_card_are_not_saved_in_a_piece_that_nothing_hidden_reaches(world):  # noqa: F811
    _cards(world, ('light', 1, 2), ('dark', 15, 16), dark=HIDDEN, light={})
    assert save() == {'stored': 1, 'before_pairing': 1, 'saved': 1}
    assert _times(world) == {1.0: 1.0}


def test_a_recording_with_hidden_cards_only_counts_as_hidden(world):  # noqa: F811
    _cards(world, ('dark', 1, 4), ('dark', 11, 12), dark=HIDDEN)
    assert save() == {'row_sync_off_before_pairing': 1, 'row_sync_off': 1}
    assert not world.fetches and world.states == dict.fromkeys(KEYS, 'row_sync_off') and world.finished == 1


@pytest.mark.parametrize('cards', [{'light': {}}, {'light': {'home_hidden': True, 'home_hidden_reason': 'x'}}, {}])
def test_nothing_is_cut_without_a_hidden_card(world, cards):  # noqa: F811
    _cards(world, ('light', 3, 4), **cards)
    assert save() == {'stored': 2, 'saved': 1} and _times(world) == {0.0: 10.0, 10.0: 10.0}


def test_a_dated_recording_reads_no_cards(world, monkeypatch):  # noqa: F811
    _cards(world, ('light', 3, 4), light={})
    world.row.pop('capture_time_trust')
    monkeypatch.setattr(world.client, 'get_all', lambda *_a, **_k: pytest.fail('read'))
    assert save() == {'stored': 2, 'saved': 1}


def test_a_recording_whose_cards_cannot_be_read_stays_owed(world, no_margin, monkeypatch):  # noqa: F811
    _cards(world, ('dark', 1, 2), ('light', 3, 4), ('light', 11, 12), dark=HIDDEN, light={})
    read = world.client.get_all

    def fail(*_args, **_options):
        raise ServiceUnavailable('no answer')

    monkeypatch.setattr(world.client, 'get_all', fail)
    with pytest.raises(ServiceUnavailable):
        save()
    assert (world.stored, world.fetches, world.states, world.finished) == ({}, [], {}, 0)
    # The first look answers and the look after the uploads does not: nothing is erased.
    answers = [read]
    monkeypatch.setattr(world.client, 'get_all', lambda *a, **k: (answers.pop() if answers else fail)(*a, **k))
    with pytest.raises(ServiceUnavailable):
        save()
    assert len(world.stored) == 2 and world.finished == 0
    monkeypatch.setattr(world.client, 'get_all', read)
    assert save() == {'present': 2, 'saved': 1}


@pytest.mark.parametrize('before, after', [({}, HIDDEN), (HIDDEN, {})])
def test_a_card_that_is_hidden_or_shown_during_the_save_starts_it_again(world, no_margin, before, after):  # noqa: F811
    _cards(world, ('other', 1, 2), ('light', 3, 4), ('light', 11, 12), other=before, light={})
    other = ('users', UID, 'conversations', 'other')
    world.bucket.after = lambda *_args: world.client.rows.update({other: after})
    assert save() == {'stored': 0, 'target_changed': 1}
    assert (world.stored, world.states, world.finished) == ({}, {}, 0)
    world.bucket.after = None
    assert save() == {'stored': 2, 'saved': 1}
    assert _times(world) == ({3.0: 1.0, 10.0: 10.0} if after else {0.0: 10.0, 10.0: 10.0})


SPOKEN = 'words that nobody may read in a log'


def _one_line(world, monkeypatch, start, end):  # noqa: F811
    """One line over the whole first piece. Every sample holds its own second, and what is stored is returned."""
    sound = io.BytesIO()
    with wave.open(sound, 'wb') as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(16000)
        wav.writeframes(b''.join((n // 160 + 1).to_bytes(2, 'little') for n in range(160000)))
    monkeypatch.setattr('tests.unit.test_go_session_audio._wav', lambda _seconds: sound.getvalue())
    world.stage(KEYS[0], 10.0)
    del world.chunks[1:]
    world.chunks[0]['segments'] = 1
    world.row['transcript_segments'] = [{**_segment(KEYS[0], 'a0', start, end), 'text': SPOKEN}]
    encode, heard = storage.encode_pcm_to_opus, []

    def keep(pcm, **options):
        heard.extend(int.from_bytes(pcm[i : i + 2], 'little') - 1 for i in range(0, len(pcm), 2))
        return encode(pcm, **options)

    monkeypatch.setattr(storage, 'encode_pcm_to_opus', keep)
    return heard  # In hundredths of a second of the piece.


@pytest.mark.parametrize(
    'hidden, kept',
    [
        ((4.0, 5.0), {0.0: 2.0, 7.0: 3.0}),  # Both borders inside the piece.
        ((-20.0, 1.0), {3.0: 7.0}),  # Only the end of the hidden time.
        ((9.0, 30.0), {0.0: 7.0}),  # Only its start.
        ((-20.0, -1.0), {1.0: 9.0}),  # It ends before the piece, but its margin reaches in.
        ((11.0, 30.0), {0.0: 9.0}),  # It starts after the piece.
        ((-20.0, -2.0), {0.0: 10.0}),
        ((12.0, 30.0), {0.0: 10.0}),
    ],
)
def test_more_is_cut_at_both_borders_of_a_hidden_time(world, monkeypatch, caplog, hidden, kept):  # noqa: F811
    heard = _one_line(world, monkeypatch, 0.0, 10.0)
    _cards(world, ('light', 0, 10), ('dark', *hidden), dark=HIDDEN, light={})
    with caplog.at_level('DEBUG'):
        assert save()['saved'] == 1
    assert _times(world) == kept
    # The stored samples themselves: none from the hidden time or from two seconds around it.
    assert heard and not [at for at in heard if (hidden[0] - 2) * 100 <= at < (hidden[1] + 2) * 100]
    assert len(heard) == sum(kept.values()) * 16000
    written = repr([world.bucket.metadata, caplog.messages])
    assert SPOKEN not in written and 'dark' not in written


def test_a_shown_time_inside_the_margin_gets_no_copy(world):  # noqa: F811
    _cards(world, ('light', 1, 2), ('dark', 2.5, 2.9), ('light', 3, 4), ('light', 11, 12), dark=HIDDEN, light={})
    assert save() == {'before_pairing': 1, 'stored': 1, 'saved': 1} and _times(world) == {10.0: 10.0}


def _long_waits(reason):
    return go_session_audio.LONG_WAITS.labels(reason)._value.get()


@pytest.mark.parametrize(
    'stamps, counted',
    [
        ({'v3_pending_since': 6.9}, 0),
        ({'v3_pending_since': 7.1}, 1),
        ({'v3_pending_since': 7.1, 'go_batch_last_accepted_at': 0.1}, 1),
        ({'go_batch_last_accepted_at': 6.9}, 0),
        ({'go_batch_last_accepted_at': 7.1}, 1),
        ({}, 1),  # Nobody can tell how long, so a person has to look.
    ],
)
@pytest.mark.parametrize('reason', ['unplaced', 'cards_unread'])
def test_a_wait_of_over_seven_days_is_counted(world, monkeypatch, stamps, counted, reason):  # noqa: F811
    _cards(world, ('dark', 1, 2), ('light', 11, 12), dark=HIDDEN, light={})
    now = datetime.now(timezone.utc)
    world.row.update({name: now - timedelta(days=days) for name, days in stamps.items()})
    before = _long_waits(reason)
    if reason == 'unplaced':
        world.row.update(v3_pending=True)
        assert save(dry_run=True) == save() == {'unplaced': 1}
    else:

        def fail(*_args, **_options):
            raise ServiceUnavailable('no answer')

        monkeypatch.setattr(world.client, 'get_all', fail)
        for options in ({'dry_run': True}, {}):
            with pytest.raises(ServiceUnavailable):
                save(**options)
    assert _long_waits(reason) - before == counted
    assert (world.stored, world.states, world.finished) == ({}, {}, 0)  # Still owed.
