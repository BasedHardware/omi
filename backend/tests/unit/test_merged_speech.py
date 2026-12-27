"""An ordinary part gets only its stored bounds. Recording gaps are still private."""

from datetime import timedelta
from pathlib import Path
import re

import pytest

from database import legal_holds
from tests.unit.test_v3_audio_purge_metric_is_scraped import _name_keep_regexes
from tests.unit.test_recording_reader_visibility import AT, UID, _row, store  # noqa: F401
from utils.conversations import media_disclosure as media


def at(seconds):
    return AT + timedelta(seconds=seconds)


def part(cid, start, end, speech='ordinary'):
    return dict(id=cid, started_at=at(start).isoformat(), finished_at=at(end).isoformat(), source='omi', speech=speech)


def line(start, text):
    return dict(start=start, end=start + 1, text=text, is_user=True)


@pytest.fixture
def card(store, monkeypatch):
    monkeypatch.setattr(legal_holds, 'read_legal_hold', lambda *a, **kw: None)
    store._rows['rec'] = _row('rec', recording=True, claims=[dict(conversation_id='visible', start=at(8), end=at(10))])
    parts = [part('old', 0, 2), part('middle', 4, 5), part('new', 6, 10, 'v3')]
    merge = dict(source_details=parts, source_conversation_ids=[p['id'] for p in parts])
    row = _row(
        'visible',
        merge_target_job_id='job',
        v3_derived=True,
        v3_recording_ids=['rec'],
        external_data={'merge_metadata': merge},
    )
    row['transcript_segments'] = [line(0, 'old'), line(4, 'middle'), line(8, 'new')]
    return row


def shown(row):
    for owner in (True, False):
        view = media.read_card(UID, 'visible', row, owner=owner).view
        assert view
        yield [s['text'] for s in view['transcript_segments']], view['structured']


@pytest.mark.parametrize('pause', [None, 2.5, 5, 6, 1.005])
def test_separate_ordinary_parts(card, pause):
    if pause is not None:
        card['transcript_segments'].append(line(pause, 'unclaimed'))
    for words, notes in shown(card):
        assert words == ['old', 'middle', 'new']
        assert notes == (card['structured'] if pause is None else {'title': '', 'overview': ''})


@pytest.mark.parametrize(
    'case,reason',
    [
        ('missing', 'missing_span'),
        ('malformed', 'missing_span'),
        ('reverse', 'invalid_span'),
        ('zero', 'invalid_span'),
        ('early', 'outside_card'),
        ('late', 'outside_card'),
        ('unknown', 'unknown_kind'),
        ('overlap', 'v3_overlap'),
        ('delete', 'deleted_time'),
        ('marked', 'source_deleted'),
        ('held', 'legal_hold'),
        ('restored', 'source_present'),
    ],
)
def test_hidden_part(card, store, monkeypatch, case, reason):
    old, middle, new = card['external_data']['merge_metadata']['source_details']
    if case == 'missing':
        del old['finished_at']
    elif case == 'malformed':
        old['finished_at'] = 'yesterday'
    elif case == 'reverse':
        old.update(part('old', 2, 1))
    elif case == 'zero':
        old.update(part('old', 0, 0))
    elif case == 'early':
        old.update(part('old', -1, 2))
    elif case == 'late':
        old.update(part('old', 0, 11))
    elif case == 'unknown':
        del old['speech']
    elif case == 'overlap':
        old['finished_at'] = at(7).isoformat()
    elif case == 'delete':
        store._rows['rec']['deleted_spans'] = [dict(start=at(0.5), end=at(1))]
    elif case == 'marked':
        store.tombstones.add('old')
    elif case == 'held':
        monkeypatch.setattr(legal_holds, 'read_legal_hold', lambda *a, **kw: {'active': True})
    elif case == 'restored':
        store._rows['old'] = _row('old')
    counter = media.HIDDEN_PARTS.labels(reason=reason)
    before = counter._value.get()
    for words, notes in shown(card):
        assert words == (['new'] if case == 'held' else ['middle', 'new'])
        assert notes == {'title': '', 'overview': ''}
    assert counter._value.get() > before


def test_merge_never_uses_neighbour_or_uncertain_owner_fallback(card, store):
    store._rows['rec']['claims'].append(dict(conversation_id='other', start=at(6), end=at(8)))
    card['transcript_segments'].append(line(6, 'someone else'))
    for words, _ in shown(card):
        assert words == ['old', 'middle', 'new']
    card['v3_recording_ids'].append('missing')
    assert media.read_card(UID, 'visible', card, owner=True).view is None


def test_untyped_history_never_grants_speech(card, store, monkeypatch):
    for detail in card['external_data']['merge_metadata']['source_details']:
        del detail['speech']
    monkeypatch.setattr(legal_holds, 'read_legal_hold', lambda *a, **kw: pytest.fail('unexpected hold read'))
    for words, _ in shown(card):
        assert words == ['new']
    del card['external_data']
    reads = []
    original = store.get_all

    def observe(refs, **kwargs):
        reads.append([ref.id for ref in refs])
        return original(refs, **kwargs)

    monkeypatch.setattr(store, 'get_all', observe)
    assert media.read_card(UID, 'visible', card).view
    assert reads == [['rec', 'rec']]


def test_deleted_recording_line_does_not_return(card, store):
    store._rows['rec']['deleted_spans'] = [dict(start=at(8), end=at(9))]
    for words, notes in shown(card):
        assert words == ['old', 'middle']
        assert notes == {'title': '', 'overview': ''}


def test_hidden_parts_scraped():
    for profile in ('sidecar', 'sync', 'backend_sync', 'backend_integration'):
        config = Path(__file__).resolve().parents[2] / 'deploy' / f'cloud_run_gmp_{profile}.yaml'
        assert any(
            re.fullmatch(regex, 'omi_conversation_merge_hidden_speech_total') for regex in _name_keep_regexes(config)
        )


def test_later_ordinary_part_is_out_of_scope(card):
    old, middle, new = card['external_data']['merge_metadata']['source_details']
    middle.update(part('middle', 11, 12))
    card['finished_at'] = at(12)
    card['transcript_segments'] = [line(0, 'old'), line(8, 'new'), line(11, 'middle')]
    for words, _ in shown(card):
        assert words == ['old', 'new']


def test_missing_v3_bounds_cannot_exclude_overlap(card):
    del card['external_data']['merge_metadata']['source_details'][-1]['started_at']
    for words, _ in shown(card):
        assert words == ['new']


def test_rolled_back_target_and_incomplete_marker_batch(card, store, monkeypatch):
    assert media.read_card(UID, 'visible', dict(card, merge_rollback=True)).view is None
    original = store.get_all

    def partial(refs, **kwargs):
        return original([r for r in refs if not r.path.endswith('deleted_conversations/old')], **kwargs)

    monkeypatch.setattr(store, 'get_all', partial)
    with pytest.raises(media.CardUnreadable):
        media.read_card(UID, 'visible', card)


def test_deletion_of_intermediate_merge_cuts_all_its_ordinary_leaves(card, store):
    merge = card['external_data']['merge_metadata']
    old, middle, new = merge['source_details']
    merge.update(source_conversation_ids=['prior', 'new'], earlier_source_ids=['old', 'middle', 'first'])
    old['via'] = ['first']
    merge['source_details'] = [part('prior', 0, 5, [old, middle]), new]
    store.tombstones.add('first')
    for words, _ in shown(card):
        assert words == ['middle', 'new']


def test_ordinary_span_can_touch_already_claimed_recording_time(card, store):
    _, middle, new = card['external_data']['merge_metadata']['source_details']
    middle['finished_at'] = at(7).isoformat()
    store._rows['rec']['claims'][0]['start'] = at(6)
    for words, _ in shown(card):
        assert words == ['old', 'middle', 'new']
    store._rows['rec']['deleted_spans'] = [dict(start=at(6.5), end=at(7))]
    for words, _ in shown(card):
        assert words == ['old', 'new']
