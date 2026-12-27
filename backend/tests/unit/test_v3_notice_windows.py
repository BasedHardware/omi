"""Recovered speech still follows the ordinary conversation boundaries, on every delivery."""

from datetime import timedelta

import pytest

from database.conversation_disclosure import unavailable_card
from tests.unit.test_conversations_v3_claim_growth import owners_import, path, strict  # noqa: F401
from tests.unit.test_conversations_v3_live_passes import T0, derived, reconcile_at, speech
from tests.unit.test_v3_unavailable_finish import _source, no_generated_notes  # noqa: F401
from utils.conversations.v3 import service


def at(seconds):
    return T0 + timedelta(seconds=seconds)


async def notice(db, monkeypatch):
    _source(db).update(
        finished_at=at(6),
        audio_files=[dict(id='original', started_at=T0, duration=6, chunk_timestamps=[T0.timestamp()])],
    )
    assert await reconcile_at(db, monkeypatch, T0 + timedelta(days=1)) == 'committed'
    (card,) = derived(db)
    source = db.rows[path('r')]
    source.pop('v3_transcript_unavailable')
    source.pop('v3_transcript_unavailable_revision')
    return card['id']


async def deliver(db, monkeypatch, day, words):
    # finishRecord only moves the recording end forward, even if a turn shrinks.
    end = max(words[-1]['end'], (db.rows[path('r')]['finished_at'] - T0).total_seconds())
    db.rows[path('r')].update(
        finished_at=at(end),
        transcript_segments=words,
        audio_files=[dict(id='original', started_at=T0, duration=end, chunk_timestamps=[T0.timestamp()])],
        has_content=True,
        v3_pending=True,
    )
    assert await reconcile_at(db, monkeypatch, T0 + timedelta(days=day)) == 'committed'
    return derived(db)


def pieces(card):
    return sorted((p['start'], p['end']) for p in card['recording_pieces'])


@pytest.mark.asyncio
@pytest.mark.parametrize('start,cut', [(2700, None), (400, 300), (9000, None), (10, 6)])
async def test_first_late_window_respects_a_break(strict, monkeypatch, start, cut):
    cid = await notice(strict, monkeypatch)
    if cut:
        monkeypatch.setattr(service.manual_cuts, 'enabled', lambda uid: True)
        monkeypatch.setattr(service.manual_cuts, 'load', lambda uid, eligible: [at(cut)])
    words = [dict(speech(1)[0], start=start, end=start + 10)]
    for day in (2, 3):
        first, late = await deliver(strict, monkeypatch, day, words)
        assert first['id'] == cid and first['finished_at'] == at(6)
        assert not first['transcript_segments'] and pieces(first) == [(0, 6)]
        assert not unavailable_card(first, strict.rows[path('r')])  # Never disclose a stale notice.
        assert late['started_at'] == at(start) and pieces(late) == [(start, start + 10)]
        assert len(late['transcript_segments']) == 1 and late['terminal_no_derived_effects']
        if day == 2:
            late_id = late['id']
        assert late['id'] == late_id


@pytest.mark.asyncio
@pytest.mark.parametrize('revise', [True, False])
async def test_extending_disjoint_claims_keeps_the_gap(strict, monkeypatch, revise):
    cid = await notice(strict, monkeypatch)
    first = dict(speech(1)[0], start=7, end=9)
    (card,) = await deliver(strict, monkeypatch, 2, [first])
    assert card['id'] == cid and pieces(card) == [(0, 6), (7, 9)]
    card['structured']['title'] = 'Keep this title'
    card.update(user_title=True, title_locked=True)
    words = [dict(first, end=12)] if revise else [first, dict(speech(2)[1], start=8, end=12, text='Further words.')]
    for day in (3, 4):
        (shown,) = await deliver(strict, monkeypatch, day, words)
        assert shown['id'] == cid and shown['finished_at'] == at(12)
        assert shown['structured']['title'] == 'Keep this title'
        assert [(s['id'], s['end']) for s in shown['transcript_segments']] == [(w['id'], w['end']) for w in words]
        assert sorted((c['start'], c['end']) for c in strict.rows[path('r')]['claims']) == [
            (at(0), at(6)),
            (at(7), at(12)),
        ]
        assert pieces(shown) == [(0, 6), (7, 12)]


@pytest.mark.asyncio
async def test_extension_of_second_recovered_window_straddles_only_its_own_end(strict, monkeypatch):
    cid = await notice(strict, monkeypatch)
    words = [dict(speech(2)[0], start=4, end=5), dict(speech(2)[1], start=2700, end=2710)]
    _, later = await deliver(strict, monkeypatch, 2, words)
    words.append(dict(speech(3)[2], start=2709, end=2715, text='A new sentence.'))
    for day in (3, 4):
        first, last = await deliver(strict, monkeypatch, day, words)
        assert first['id'] == cid and first['finished_at'] == at(6)
        assert last['id'] == later['id'] and last['finished_at'] == at(2715)
        assert [line['id'] for line in last['transcript_segments']] == ['s1', 's2']


@pytest.mark.asyncio
async def test_first_window_fits_two_hours_only_without_the_notice(strict, monkeypatch):
    cid = await notice(strict, monkeypatch)
    words = [dict(s, start=s['start'] + 10, end=s['end'] + 10) for s in speech(120, step=60)]
    for day in (2, 3):
        first, late = await deliver(strict, monkeypatch, day, words)
        assert first['id'] == cid and first['finished_at'] == at(6)
        assert late['started_at'] == at(10) and late['finished_at'] == at(7208)
        assert len(late['transcript_segments']) == len(words)


@pytest.mark.asyncio
@pytest.mark.parametrize('edited', [True, False])
async def test_a_revised_line_keeps_the_owners_correction(strict, monkeypatch, edited):
    cid = await notice(strict, monkeypatch)
    word = dict(speech(1)[0], start=7, end=9)
    (card,) = await deliver(strict, monkeypatch, 2, [word])
    if edited:
        card['transcript_segments'][0].update(original_text=word['text'], text='My correction')
    extended = word['text'] + 'one last phrase'
    for day in (3, 4):
        (card,) = await deliver(strict, monkeypatch, day, [dict(word, end=12, text=extended)])
        assert card['id'] == cid
        (line,) = card['transcript_segments']
        assert line['text'] == ('My correction' if edited else extended) and line['end'] == 12


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'before,after',
    [
        ('I will call you.', 'I will call you tomorrow at noon.'),
        ('I will fall', 'I will call the bank tomorrow'),
    ],
)
@pytest.mark.parametrize('ended', [False, True])
async def test_revision_replaces_the_whole_unedited_utterance(strict, monkeypatch, before, after, ended):
    cid = await notice(strict, monkeypatch)
    if ended:
        monkeypatch.setattr(service.manual_cuts, 'enabled', lambda uid: True)
        monkeypatch.setattr(service.manual_cuts, 'load', lambda uid, eligible: [at(20)])
    word = dict(speech(1)[0], text=before, start=7, end=9)
    (card,) = await deliver(strict, monkeypatch, 2, [word])
    if ended:
        assert card['v3_manual_cut_at'] == at(20)
    for day in (3, 4):
        (card,) = await deliver(strict, monkeypatch, day, [dict(word, text=after, end=12)])
        assert card['id'] == cid
        (line,) = card['transcript_segments']
        assert line['text'] == after and line['end'] == 12
        assert pieces(card) == [(0, 6), (7, 12)]
        if ended:
            assert card['v3_manual_cut_at'] == at(20)


@pytest.mark.asyncio
@pytest.mark.parametrize('start', [4, 6, 7])
@pytest.mark.parametrize('ended', [False, True])
async def test_distant_speech_arriving_first_does_not_steal_the_notice(strict, monkeypatch, start, ended):
    cid = await notice(strict, monkeypatch)
    if ended:
        monkeypatch.setattr(service.manual_cuts, 'enabled', lambda uid: True)
        monkeypatch.setattr(service.manual_cuts, 'load', lambda uid, eligible: [at(2720)])
    late = dict(speech(2)[1], start=2700, end=2710)
    _, other = await deliver(strict, monkeypatch, 2, [late])
    if ended:
        assert other['v3_manual_cut_at'] == at(2720)
    for day in (3, 4):
        first, last = await deliver(strict, monkeypatch, day, [dict(speech(1)[0], start=start, end=9), late])
        assert first['id'] == cid and last['id'] == other['id']
        assert pieces(first) == ([(0, 9)] if start <= 6 else [(0, 6), (7, 9)])
        assert pieces(last) == [(2700, 2710)]
        assert [[s['id'] for s in c['transcript_segments']] for c in (first, last)] == [['s0'], ['s1']]


@pytest.mark.asyncio
@pytest.mark.parametrize('removed', [0, 1])
async def test_cutting_one_recovered_card_preserves_the_other(strict, monkeypatch, removed):
    from tests.unit.fixtures.card_cut import cut_card
    from tests.unit.test_conversations_v3_claim_growth import UID

    await notice(strict, monkeypatch)
    words = [dict(speech(2)[0], start=4, end=5), dict(speech(2)[1], start=2700, end=2710)]
    cards = await deliver(strict, monkeypatch, 2, words)
    gone, kept = cards[removed], cards[1 - removed]
    cut_card(UID, gone, firestore_client=strict)
    gone['deleted'] = True
    strict.rows['users', UID, 'deleted_conversations', gone['id']] = {'deleted': True}
    assert strict.rows[path('r')]['deleted_spans']
    revised = words[1 - removed]
    revised.update(end=9 if removed else 2715, text='Keep these extra words.')
    for day in (3, 4):
        (card,) = await deliver(strict, monkeypatch, day, words)
        assert card['id'] == kept['id']
        (line,) = card['transcript_segments']
        assert line['id'] == revised['id'] and line['text'] == revised['text']
        assert pieces(card) == ([(0, 9)] if removed else [(2700, 2715)])
        assert {c['conversation_id'] for c in strict.rows[path('r')]['claims']} == {kept['id']}


@pytest.mark.asyncio
async def test_replaying_a_speaker_split_does_not_regrow_the_first_piece(strict, monkeypatch):
    from utils.conversations.final_pass_split import split_segment_id

    await notice(strict, monkeypatch)
    word = dict(speech(1)[0], text='Good morning. Hello again.', start=4, end=9)
    (card,) = await deliver(strict, monkeypatch, 2, [word])
    parts = [
        dict(word, end=6, text='Good morning.'),
        dict(word, id=split_segment_id('s0', 1), start=6, text='Hello again.'),
    ]
    card['transcript_segments'] = parts
    for day in (3, 4):
        (shown,) = await deliver(strict, monkeypatch, day, [word])
        assert [(s['start'], s['end'], s['text']) for s in shown['transcript_segments']] == [
            (4, 6, 'Good morning.'),
            (6, 9, 'Hello again.'),
        ]


@pytest.mark.asyncio
async def test_saved_end_keeps_new_speech_on_its_own_side(strict, monkeypatch):
    cid = await notice(strict, monkeypatch)
    monkeypatch.setattr(service.manual_cuts, 'enabled', lambda uid: True)
    monkeypatch.setattr(service.manual_cuts, 'load', lambda uid, eligible: [at(20)])
    first = dict(speech(1)[0], start=7, end=9)
    (card,) = await deliver(strict, monkeypatch, 2, [first])
    assert card['v3_manual_cut_at'] == at(20)
    for day in (3, 4):
        before, after = await deliver(
            strict, monkeypatch, day, [dict(first, end=12), dict(speech(2)[1], start=20, end=25)]
        )
        assert before['id'] == cid and before['v3_manual_cut_at'] == at(20)
        assert pieces(before) == [(0, 6), (7, 12)]
        assert pieces(after) == [(20, 25)]
        assert [s['id'] for s in before['transcript_segments']] == ['s0']
        assert [s['id'] for s in after['transcript_segments']] == ['s1']


@pytest.mark.asyncio
async def test_deleted_gap_cannot_be_reclaimed_by_a_later_window(strict, monkeypatch):
    cid = await notice(strict, monkeypatch)
    strict.rows[path('r')]['deleted_spans'] = [dict(start=at(6), end=at(8), conversation_id='deleted')]
    words = [dict(speech(2)[0], start=7, end=9, text='Removed.'), dict(speech(2)[1], start=10, end=12)]
    for day in (2, 3):
        before, after = await deliver(strict, monkeypatch, day, words)
        assert before['id'] == cid and not before['transcript_segments']
        assert pieces(before) == [(0, 6)] and pieces(after) == [(10, 12)]
        assert [s['id'] for s in after['transcript_segments']] == ['s1']
        assert all(c['end'] <= at(6) or c['start'] >= at(8) for c in strict.rows[path('r')]['claims'])


@pytest.mark.asyncio
@pytest.mark.parametrize('edited', [False, True])
async def test_split_revision_keeps_one_copy_of_each_word(strict, monkeypatch, edited):
    from utils.conversations.final_pass_split import split_segment_id

    cid = await notice(strict, monkeypatch)
    word = dict(speech(1)[0], text='Good morning. Hello again.', start=4, end=9)
    (card,) = await deliver(strict, monkeypatch, 2, [word])
    first = dict(word, end=6, text='Good morning.')
    if edited:
        first.update(text='My greeting.', original_text='Good morning.')
    card['transcript_segments'] = [first, dict(word, id=split_segment_id('s0', 1), start=6, text='Hello again.')]
    revised = dict(word, end=12, text='Good morning. Hello again, everybody at home.')
    for day in (3, 4):
        (card,) = await deliver(strict, monkeypatch, day, [revised])
        assert card['id'] == cid
        lines = card['transcript_segments']
        assert len({s['id'] for s in lines}) == len(lines)
        if edited:
            assert [(s['start'], s['end'], s['text']) for s in lines] == [
                (4, 6, 'My greeting.'),
                (6, 9, 'Hello again.'),
                (9, 12, 'everybody at home.'),
            ]
        else:
            assert [(s['id'], s['start'], s['end'], s['text']) for s in lines] == [('s0', 4, 12, revised['text'])]


@pytest.mark.asyncio
@pytest.mark.parametrize('start,end', [(7, 9), (7, 8), (6.5, 12)])
async def test_revised_timing_uses_the_same_native_line_id(strict, monkeypatch, start, end):
    cid = await notice(strict, monkeypatch)
    word = dict(speech(1)[0], start=7, end=9, text='We should meet the whole team on Friday sometime soon.')
    (card,) = await deliver(strict, monkeypatch, 2, [word])
    revised = dict(word, start=start, end=end, text='A new plan is ready to share with the community today.')
    for day in (3, 4):
        (card,) = await deliver(strict, monkeypatch, day, [revised])
        assert card['id'] == cid
        (line,) = card['transcript_segments']
        assert (line['id'], line['start'], line['end'], line['text']) == ('s0', start, end, revised['text'])
        assert 'whole team' not in card['structured']['title']
