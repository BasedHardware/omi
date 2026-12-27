"""An ordinary part gets only its stored bounds. Recording gaps are still private."""

from datetime import timedelta
from pathlib import Path
from random import Random
import re

import pytest
from google.api_core.exceptions import ServiceUnavailable

from database import legal_holds
from database.conversation_disclosure import UNMARKED
from tests.unit.test_v3_audio_purge_metric_is_scraped import _name_keep_regexes
from tests.unit.test_recording_reader_visibility import AT, UID, _row, store  # noqa: F401
from utils.conversations import media_disclosure as media, merge_conversations as mc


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


def projections(reader, row):
    return (
        reader.read_card(UID, 'visible', row, owner=True).view,
        reader.read_card(UID, 'visible', row, owner=False).view,
        reader.project_card(UID, 'visible', row),
    )


def shown(row):
    for view in projections(media, row):
        assert view
        yield [s['text'] for s in view['transcript_segments']], view['structured']


@pytest.mark.parametrize('pause', [None, 2.5, 5, 6, 1.005])
def test_separate_ordinary_parts(card, pause):
    if pause is not None:
        card['transcript_segments'].append(line(pause, 'unclaimed'))
    for words, notes in shown(card):
        if pause == 1.005:
            assert words == ['old', 'middle', 'new', 'unclaimed']
            assert notes == card['structured']
        else:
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
        ('erased', 'source_unavailable'),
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
    elif case == 'erased':
        store._rows['old'] = _row('old', deleted=True, sync_merged_into='visible', v3_audio_erased=True)
    elif case == 'restored':
        store._rows['old'] = _row('old')
    counter = media.HIDDEN_PARTS.labels(reason=reason)
    before = counter._value.get()
    for words, notes in shown(card):
        assert words == (
            ['new'] if reason in ('legal_hold', 'invalid_span', 'missing_span', 'outside_card') else ['middle', 'new']
        )
        assert notes == {'title': '', 'overview': ''}
    assert counter._value.get() > before


def test_owner_keeps_neighbour_and_uncertain_recording_views(card, store):
    store._rows['rec']['claims'].append(dict(conversation_id='other', start=at(6), end=at(8)))
    card['transcript_segments'].append(line(6, 'neighbour'))
    owner, shared, exported = shown(card)
    assert owner[0] == ['old', 'middle', 'new', 'neighbour']
    assert shared[0] == exported[0] == ['old', 'middle', 'new']
    card['v3_recording_ids'].append('missing')
    detail, link, export = projections(media, card)
    assert detail['transcript_segments'] == card['transcript_segments']
    assert link is export is None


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


def test_later_ordinary_part_uses_its_stored_span(card):
    old, middle, new = card['external_data']['merge_metadata']['source_details']
    middle.update(part('middle', 11, 12))
    card['finished_at'] = at(12)
    card['transcript_segments'] = [line(0, 'old'), line(8, 'new'), line(11, 'middle')]
    for words, _ in shown(card):
        assert words == ['old', 'new', 'middle']
    del middle['speech']
    for words, _ in shown(card):
        assert words == ['old', 'new']


def test_missing_v3_bounds_cannot_exclude_overlap(card):
    del card['external_data']['merge_metadata']['source_details'][-1]['started_at']
    for words, _ in shown(card):
        assert words == ['new']


def test_incomplete_marker_batch(card, store, monkeypatch):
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


def test_neighbour_claim_inside_ordinary_window(card, store):
    """A v3 part's stored line runs past that part and another live conversation claims it."""
    merge = card['external_data']['merge_metadata']
    merge['source_details'] = [part('v1', 0, 2, 'v3'), part('mid', 2, 6), part('new', 6, 10, 'v3')]
    merge['source_conversation_ids'] = ['v1', 'mid', 'new']
    store._rows['rec']['claims'] = [
        dict(conversation_id='visible', start=at(0), end=at(2)),
        dict(conversation_id='neighbour', start=at(3), end=at(4)),
        dict(conversation_id='visible', start=at(6), end=at(10)),
    ]
    card['transcript_segments'] = [line(0, 'v1'), line(3, 'NEIGHBOUR'), line(5, 'mid'), line(8, 'new')]
    owner, shared, exported = shown(card)
    assert owner[0] == ['v1', 'NEIGHBOUR', 'new']
    assert shared[0] == exported[0] == ['v1', 'new']


def test_v3_flag_cleared_is_not_ordinary():
    assert mc._speech_origin(dict(id='x', v3_derived=False, home_hidden=True)) != 'ordinary'


def test_ordinary_last_line_ends_at_its_own_finish(card):
    """finished_at built from the last line rounds to a microsecond; the line keeps the longer float."""
    card['transcript_segments'][0]['end'] = 2.0000004
    for words, _ in shown(card):
        assert words == ['old', 'middle', 'new']


def test_hold_read_failure_is_retryable(card, monkeypatch):
    def boom(*a, **k):
        raise ServiceUnavailable('x')

    monkeypatch.setattr(legal_holds, 'read_legal_hold', boom)
    with pytest.raises(media.CardUnreadable):
        media.read_card(UID, 'visible', card)


@pytest.mark.parametrize('how', ['deleted_span', 'marker_on_part', 'marker_on_neighbour'])
def test_conflicting_window_is_cut(card, store, how):
    if how == 'deleted_span':
        store._rows['rec']['deleted_spans'] = [dict(start=at(0), end=at(2))]
    elif how == 'marker_on_part':
        store.tombstones.add('old')
    else:
        store._rows['rec']['claims'].append(dict(conversation_id='nb', start=at(0), end=at(2)))
        store.tombstones.add('nb')
    for words, notes in shown(card):
        assert 'old' not in words and notes['title'] == ''


@pytest.mark.parametrize('destination', ['visible', 'middle', 'unrelated', None])
@pytest.mark.parametrize('marker', [True, False])
def test_redirect_must_stay_in_merge(card, store, destination, marker):
    if marker:
        store.tombstones.add('old')
        store.moved['old'] = destination
    else:
        store._rows['old'] = dict(id='old', deleted=True, sync_merged_into=destination)
    for words, _ in shown(card):
        assert ('old' in words) == (destination == 'visible')


@pytest.mark.parametrize('field,value', [('via', 'bad'), ('via', ['unknown']), ('id', 'bad/id')])
def test_invalid_origin_keeps_recording_claims(card, field, value):
    card['external_data']['merge_metadata']['source_details'][0][field] = value
    for words, _ in shown(card):
        assert words == ['new']


def test_cleanup_pending_is_temporary(card, store):
    store._rows['old'] = _row('old')
    assert not media.read_card(UID, 'visible', card).cut


def test_source_marker_takes_priority_during_claim_transfer(card, store):
    store._rows['rec']['claims'][0]['conversation_id'] = 'new'
    store.tombstones.add('old')
    assert projections(media, card) == (None, None, None)


def existing_merge(store, rng, case):
    start = AT + timedelta(microseconds=rng.randrange(10**6))
    middle = start + timedelta(microseconds=rng.randrange(60 * 10**6, 7200 * 10**6))
    end = middle + timedelta(milliseconds=10 * rng.randrange(100, 360000))
    spans = [(start, start + timedelta(seconds=30)), (middle, end)]
    if case != 'last':
        spans.append((end + timedelta(seconds=60), end + timedelta(seconds=90)))
    parts = []
    sources = []
    recordings = []
    for cid, (a, b) in zip('abc', spans):
        rid = 'r' + cid
        recordings.append(rid)
        parts.append(dict(id=cid, started_at=a.isoformat(), finished_at=b.isoformat(), source='omi'))
        segment = dict(start=0.0, end=20.0 if cid == 'c' else (b - a).total_seconds(), text=cid, is_user=True)
        sources.append(dict(id=cid, started_at=a, finished_at=b, transcript_segments=[segment]))
        claim = dict(conversation_id=cid if case == 'pending' else 'visible', start=a, end=b)
        store._rows[rid] = _row(rid, recording=True, claims=[claim])
    claims = store._rows['rb']['claims']
    if case == 'straddle':
        split = end - timedelta(milliseconds=500)
        claims[0]['end'] = split
        claims.append(dict(conversation_id='other', start=split, end=end))
    elif case == 'skipped':
        claims.append(dict(conversation_id='other', start=end, end=end + timedelta(seconds=10)))
    elif case == 'missing':
        recordings.append('missing')
    elif case == 'moved':
        recordings.append('empty')
        store._rows['empty'] = _row('empty', recording=True, claims=[])
    elif case == 'cut':
        store._rows['rb']['deleted_spans'] = [dict(start=middle, end=end)]
    merge = dict(source_conversation_ids=[p['id'] for p in parts], source_details=parts)
    row = _row(
        'visible',
        v3_derived=True,
        v3_recording_ids=recordings,
        merge_target_job_id='job',
        external_data={'merge_metadata': merge},
    )
    row.update(started_at=start, finished_at=spans[-1][1], transcript_segments=mc._merge_transcript_segments(sources))
    return row


@pytest.mark.parametrize('case', ['middle', 'last', 'pending', 'straddle', 'skipped', 'missing', 'moved', 'cut'])
@pytest.mark.parametrize('seed', range(5))
def test_existing_merges_match_recording_reader(store, case, seed):
    """The base reader projects only recording claims, independently of merge metadata."""
    rng = Random(seed)
    for _ in range(20):
        row = existing_merge(store, rng, case)
        expected = projections(media, dict(row, external_data=None))
        actual = projections(media, row)
        for current, base in zip(actual, expected):
            assert (current is None) == (base is None)
            if base is not None:
                assert current['transcript_segments'] == base['transcript_segments']
                assert current['structured'] == base['structured']


def test_uncertain_recording_with_incomplete_card_bounds(card):
    card['finished_at'] = None
    card['v3_recording_ids'].append('gone')
    assert projections(media, card) == projections(media, dict(card, external_data=None))


@pytest.mark.parametrize('case', ['held', 'withdrawn', 'redirect'])
@pytest.mark.parametrize('uncertain', [False, True])
def test_recording_coverage_is_independent(card, store, monkeypatch, case, uncertain):
    card['external_data']['merge_metadata']['source_details'][1]['finished_at'] = at(9).isoformat()
    store._rows['rec']['claims'][0]['start'] = at(6)
    if uncertain:
        card['v3_recording_ids'].append('gone')
    if case == 'held':
        monkeypatch.setattr(legal_holds, 'read_legal_hold', lambda *a, **kw: {'active': True})
    else:
        store._rows['middle'] = _row(
            'middle',
            deleted=True,
            is_locked=case == 'withdrawn',
            sync_merged_into='visible' if case == 'withdrawn' else 'elsewhere',
        )
    for current, base in zip(projections(media, card), projections(media, dict(card, external_data=None))):
        if base:
            assert all(segment in current['transcript_segments'] for segment in base['transcript_segments'])
        else:
            assert current is None


@pytest.mark.parametrize('reverse', [False, True])
@pytest.mark.parametrize('case', ['marked', 'redirect', 'invalid_origin'])
def test_every_part_is_checked_before_any_grant(card, store, reverse, case):
    parts = card['external_data']['merge_metadata']['source_details']
    parts[0].update(part('old', 0, 6))
    parts[1].update(part('middle', 3, 4))
    card['transcript_segments'] = [line(0, 'old'), line(4.5, 'middle'), line(8, 'new')]
    if case == 'redirect':
        store._rows['middle'] = _row('middle', deleted=True, sync_merged_into='old')
    else:
        store.tombstones.add('middle')
        if case == 'invalid_origin':
            parts[1]['via'] = ['unknown']
    if reverse:
        parts.reverse()
    for words, _ in shown(card):
        assert words == ['new']


@pytest.mark.parametrize('seed', range(10))
def test_typed_parts_preserve_recording_lines(card, store, monkeypatch, seed):
    rng = Random(seed)
    parts = card['external_data']['merge_metadata']['source_details']
    for _ in range(40):
        store.tombstones.clear()
        held = rng.choice([True, False])
        monkeypatch.setattr(legal_holds, 'read_legal_hold', lambda *a, **kw: {'active': held})
        parts[0].update(part('old', 0, rng.randint(1, 9)))
        parts[1].update(part('middle', rng.randint(1, 4), rng.randint(5, 9)))
        if rng.choice([True, False]):
            store.tombstones.add('middle')
        card['v3_recording_ids'] = ['rec', 'gone'] if rng.choice([True, False]) else ['rec']
        for current, base in zip(projections(media, card), projections(media, dict(card, external_data=None))):
            words = [s['text'] for s in current['transcript_segments']] if current else []
            if store.tombstones:
                assert 'middle' not in words
            elif base:
                assert all(s['text'] in words for s in base['transcript_segments'])
            if held and not store.tombstones:
                assert current == base


def _a_strangers_view(card):
    """What somebody the card was shared with reads of it. Its owner still reads it."""
    assert media.read_card(UID, 'visible', card, owner=True).view
    view = media.read_card(UID, 'visible', card).view
    return view and [s['text'] for s in view['transcript_segments']]


def test_a_stranger_reads_the_rest_of_a_card_whose_target_also_lists_its_parts(card, store):
    card['sync_merged_from'] = ['old', 'middle', 'new']
    store.tombstones.add('old')
    assert _a_strangers_view(card) == ['middle', 'new']


def test_a_stranger_reads_nothing_of_a_whole_card_with_a_deleted_part(card, store):
    del card['merge_target_job_id']  # Without the job no part is looked at.
    store._rows['rec']['claims'][0]['start'] = at(0)
    store.tombstones.add('old')
    assert media.read_card(UID, 'visible', card, owner=True).view is card
    assert _a_strangers_view(card) is None


def test_a_stranger_reads_nothing_of_a_merge_that_cannot_tell_its_parts(card, store):
    del card['external_data']['merge_metadata']['source_details'][1]['speech']
    store.tombstones.add('old')
    assert _a_strangers_view(card) is None


@pytest.mark.parametrize('holder', ['card', 'recording'])
def test_a_stranger_reads_nothing_of_a_card_with_a_deleted_upload_in_it(card, store, holder):
    store.tombstones.add('upload')
    (card if holder == 'card' else store._rows['rec'])['sync_merged_from'] = ['upload']
    card['transcript_segments'].append(line(2.5, 'unclaimed'))
    assert _a_strangers_view(card) is None


def test_a_stranger_reads_nothing_of_a_card_whose_list_of_uploads_cannot_be_read(card):
    card['sync_merged_from'] = 'old'
    card['transcript_segments'].append(line(2.5, 'unclaimed'))
    assert _a_strangers_view(card) is None


@pytest.mark.parametrize('named', [False, True])
def test_a_stranger_reads_nothing_of_a_card_without_recordings_with_a_deleted_part(card, store, named):
    """Also when the card names a deleted time itself, which takes only the words at that time from it."""
    card.update(
        {'v3_recording_ids': [], UNMARKED: [{'conversation_id': 'gone', 'start': at(4), 'end': at(5)}] if named else []}
    )
    assert media.read_card(UID, 'visible', card).view
    store.tombstones.add('old')
    assert _a_strangers_view(card) is None
    owners = media.read_card(UID, 'visible', card, owner=True).view['transcript_segments']
    assert [s['text'] for s in owners] == (['old', 'new'] if named else ['old', 'middle', 'new'])
