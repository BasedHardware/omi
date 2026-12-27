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
    end = words[-1]['end']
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
