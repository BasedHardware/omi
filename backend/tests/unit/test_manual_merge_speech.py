"""Shared merge clocks use seconds relative to the card. Missing originals are normal after cleanup."""

import json
import random
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import Mock
from typing import Any

import pytest

from database import conversation_merge_jobs as jobs, legal_holds, mcp_read_queries
from database.conversations_v3_fence import ProcessingPersistenceFenced
from tests.unit.fixtures.strict_firestore_transaction import StrictFirestore
from tests.unit.test_recording_reader_visibility import UID, store as store
from utils.conversations import media_disclosure as media, merge_conversations as worker, merge_speech

with (Path(__file__).parents[1] / 'integration/shared-read-rule-cases.json').open('rb') as fixture:
    DATA = json.load(fixture)['mixed_merge']


@pytest.fixture
def hold(monkeypatch):
    reader = Mock(return_value=None)
    monkeypatch.setattr(legal_holds, 'read_legal_hold', reader)
    return reader


def at(n):
    return datetime.fromisoformat(DATA['clock']) + timedelta(seconds=n)


def part(cid, span, kind):
    return dict(id=cid, started_at=at(span[0]).isoformat(), finished_at=at(span[1]).isoformat(), speech=kind)


def merged(store, case):
    plain = part('plain', case.get('ordinary', DATA['ordinary']), 'ordinary')
    card = part('card', case.get('recording', DATA['recording']), 'v3')
    parts = [plain, card]
    earlier = []
    if case.get('nested') or case.get('leaves'):
        earlier = ['plain']
        parts[0] = part('prior', DATA['parent'], [plain] * case.get('leaves', 1))
    if case.get('reverse'):
        parts.reverse()
    if case.get('origins'):
        earlier += [f'other{i}' for i in range(case['origins'])]
    metadata = dict(source_details=parts, source_conversation_ids=[p['id'] for p in parts], earlier_source_ids=earlier)
    row: dict[str, Any] = dict(
        id='visible',
        started_at=at(0),
        created_at=at(0),
        finished_at=at(DATA['duration']),
        status='completed',
        structured={'title': 'Both'},
        merge_target_job_id='job',
        v3_derived=True,
        v3_recording_ids=['rec'],
        external_data={'merge_metadata': metadata},
    )
    row['transcript_segments'] = [
        dict(text=text, start=a, end=b, is_user=True) for text, a, b in case.get('lines', DATA['lines'])
    ]
    claims = [dict(conversation_id='visible', start=at(a), end=at(b)) for a, b in case.get('claims', [DATA['claim']])]
    if 'neighbour' in case:
        a, b = case['neighbour']
        claims.append(dict(conversation_id='sibling', start=at(a), end=at(b)))
    store._rows['rec'] = dict(id='rec', recording=True, claims=claims)
    if 'cut' in case:
        store._rows['rec'][case['cut']] = [dict(start=at(0), end=at(1))]
    if 'origin' in case:
        store._rows['plain'] = dict(id='plain', deleted=True, sync_merged_into='visible') | case['origin']
    if 'deleted' in case:
        store.tombstones.add(case['deleted'])
    return row


def words(view):
    return [s['text'] for s in view['transcript_segments']]


@pytest.mark.parametrize('case', DATA['cases'], ids=lambda c: c['name'])
def test_shared_merge_clock(store, hold, case):
    hold.return_value = {'active': case.get('hold', False)}
    row = merged(store, case)
    for owner in (True, False):
        view = media.read_card(UID, 'visible', row, owner=owner).view
        if (
            not owner
            and view is None
            and (
                case.get('deleted')
                or case.get('origins')
                or any(
                    case.get('origin', {}).get(k) for k in ('is_locked', 'v3_audio_erased', 'v3_audio_purge_pending')
                )
            )
        ):
            continue  # A shared link may withhold the entire card.
        assert words(view) == case['expected']
    assert words(media.visible_cards(UID, [row], owner=True, copy_sources={})[0]) == case['expected']
    if case['expected'] == ['card']:
        with pytest.raises((ProcessingPersistenceFenced, media.CardUnreadable)):
            media.admit_text(UID, 'visible', row)
    else:
        admitted = media.admit_text(UID, 'visible', row)
        store.tombstones.add('plain')
        with pytest.raises(ProcessingPersistenceFenced):
            media.refuse_deleted_text(UID, 'visible', row, admitted=admitted)(None)


@pytest.mark.parametrize('bad', ['job', 'ids', 'naive', 'parent', 'cycle', 'unknown', 'duplicate', 'kind', 'card'])
def test_bad_provenance_never_grants_ordinary_time(store, hold, bad):
    row = merged(store, {'nested': True})
    meta = row['external_data']['merge_metadata']
    parent, card = meta['source_details']
    leaf = parent['speech'][0]
    if bad == 'job':
        del row['merge_target_job_id']
    elif bad == 'ids':
        meta['source_conversation_ids'].append('extra')
    elif bad == 'naive':
        leaf['started_at'] = at(0).replace(tzinfo=None).isoformat()
    elif bad == 'parent':
        parent['started_at'] = parent['finished_at']
    elif bad == 'cycle':
        leaf['via'] = ['prior']
    elif bad == 'duplicate':
        leaf['via'] = ['via', 'via']
        meta['earlier_source_ids'].append('via')
    elif bad == 'unknown':
        leaf['via'] = ['missing']
    elif bad == 'kind':
        del card['speech']
    else:
        row['finished_at'] = at(10).replace(tzinfo=None)
    hold.side_effect = AssertionError('invalid proof read origins')
    assert words(media.read_card(UID, 'visible', row, owner=True).view) == ['card']


@pytest.mark.parametrize(
    'field',
    [
        'recording',
        'claims',
        'v3_claims_transferred_to',
        'v3_audio_erased',
        'v3_audio_purge_pending',
        'deleted_spans',
        'send_blocked_spans',
    ],
)
@pytest.mark.parametrize('index', [0, 49, 99])
def test_every_input_is_checked_inside_admission(field, index):
    rows = [dict(id=str(i), status='completed') for i in range(100)]
    rows[index][field] = [{}] if field.endswith('spans') or field == 'claims' else True
    client = StrictFirestore({('users', UID, 'conversations', r['id']): r for r in rows})
    assert jobs.admit(UID, [r['id'] for r in rows], False, firestore_client=client) is None
    assert not worker.validate_merge_compatibility(rows)[0]
    assert all(not tx.updates and not tx.creates for tx in client.transactions)


def test_origin_read_is_bounded_and_only_for_typed_merges(store, monkeypatch, hold):
    row = merged(store, {})
    get_all = Mock(wraps=store.get_all)
    monkeypatch.setattr(store, 'get_all', get_all)
    assert words(media.read_card(UID, 'visible', row, owner=True).view) == ['plain', 'card']
    assert [len(call.args[0]) for call in get_all.call_args_list] == [2, 2]
    hold.assert_called_once()
    for detail in row['external_data']['merge_metadata']['source_details']:
        del detail['speech']
    get_all.reset_mock()
    assert words(media.read_card(UID, 'visible', row, owner=True).view) == ['card']
    assert [len(call.args[0]) for call in get_all.call_args_list] == [2]
    hold.assert_called_once()
    get_all.reset_mock()
    assert media.read_card(UID, 'plain', dict(id='plain'), owner=True).view
    get_all.assert_not_called()


def test_compact_home_reloads_before_checking_a_merge(store, hold):
    row = merged(store, {})
    compact = {k: v for k, v in row.items() if k not in ('transcript_segments', 'merge_target_job_id')}
    load = Mock(return_value=[row])
    store.tombstones.add('plain')
    views = media.page_views(
        UID, [compact], None, load, prefetched={'markers': False, 'deleted_spans': [], 'send_blocked_spans': []}
    )
    load.assert_called_once_with(['visible'])
    assert words(views['visible']) == ['card']
    assert not views['visible']['structured']['title']


@pytest.mark.parametrize(
    'start,end', [(-1e-9, 1), (1.000000001, 1), (0, float('nan')), (0, float('inf')), (0, 2.000001)]
)
def test_source_clock_rejects_invalid_offsets_before_rounding(start, end):
    row = dict(id='source', started_at=at(0), finished_at=at(2), transcript_segments=[dict(start=start, end=end)])
    with pytest.raises(ValueError, match='Speech outside source window'):
        merge_speech.detail(row)


@pytest.mark.parametrize('bad', [None, -1, 2.001, float('inf')])
def test_line_cannot_cross_an_ordinary_boundary(store, hold, bad):
    row = merged(store, {})
    row['transcript_segments'][0]['end'] = bad
    assert words(media.read_card(UID, 'visible', row, owner=True).view) == ['card']


@pytest.mark.parametrize('failure', ['hold', 'partial'])
def test_incomplete_authority_is_not_clearance(store, monkeypatch, hold, failure):
    row = merged(store, {})
    if failure == 'hold':
        hold.side_effect = legal_holds.LegalHoldAuthorityUnavailable('offline')
        assert words(media.read_card(UID, 'visible', row, owner=True).view) == ['card']
    else:
        get_all = store.get_all
        monkeypatch.setattr(store, 'get_all', lambda refs, **kw: get_all([r for r in refs if r.id != 'plain'], **kw))
        with pytest.raises(media.CardUnreadable):
            media.read_card(UID, 'visible', row, owner=True)


@pytest.mark.parametrize('flag', ['cut', 'holds_deleted', 'listed_source', 'releasing', 'missing', 'unreadable'])
def test_legacy_worker_never_omits_one_input(monkeypatch, flag):
    rows = {key: dict(id=key) for key in ('a', 'b', 'c')}
    monkeypatch.setattr(worker.conversations_db, 'get_conversation', lambda uid, cid: rows.get(cid))
    monkeypatch.setattr(worker.conversation_tombstones, 'is_deleted', lambda *a, **kw: False)

    def read(uid, cid, row, *, owner, **kwargs):
        assert owner
        if cid != 'b':
            return media.CardRead(row)
        if flag == 'unreadable':
            raise media.CardUnreadable
        return media.CardRead(None) if flag == 'missing' else media.CardRead(row, **{flag: True})

    monkeypatch.setattr(media, 'read_card', read)
    rollback, copy = Mock(), Mock()
    monkeypatch.setattr(worker, '_handle_merge_failure', rollback)
    monkeypatch.setattr(worker, '_copy_audio_chunks_for_merge', copy)
    worker.perform_merge_async(UID, list(rows))
    rollback.assert_called_once()
    copy.assert_not_called()


def test_recording_edges_on_merged_clock(store):
    rng = random.Random(9)
    for _ in range(1500):
        gap = round(rng.uniform(700, 9000), 3)
        length = round(rng.uniform(5, 300), 2)
        finish = at(gap) + timedelta(seconds=length + 20)
        row = merged(store, {})
        row['finished_at'] = finish
        row['v3_recording_ids'] = ['r1', 'r2', 'r3']
        row['external_data']['merge_metadata']['source_details'] = [
            part('plain', [0, 60], 'v3'),
            part('card', [gap, gap + length + 20], 'v3'),
        ]
        store._rows['r1'] = dict(
            id='r1', recording=True, claims=[dict(conversation_id='visible', start=at(0), end=at(60))]
        )
        store._rows['r2'] = dict(
            id='r2',
            recording=True,
            claims=[dict(conversation_id='visible', start=at(gap), end=at(gap) + timedelta(seconds=length))],
        )
        store._rows['r3'] = dict(
            id='r3', recording=True, claims=[dict(conversation_id='visible', start=at(gap + length + 5), end=finish)]
        )
        row['transcript_segments'] = [
            dict(start=a, end=b, text=text, is_user=True)
            for a, b, text in [
                (0, 1, 'first'),
                (gap, gap + length, 'edge'),
                (gap + length + 6, gap + length + 19, 'last'),
            ]
        ]
        assert media.read_card(UID, 'visible', row, owner=True).view is row


@pytest.mark.parametrize('block', ['neighbour', 'deleted_spans', 'send_blocked_spans', 'unclaimed', None])
def test_rounding_does_not_cross_protected_time(store, hold, block):
    row = merged(
        store,
        dict(
            recording=[6, 10 if block == 'unclaimed' else 8],
            claims=[[6, 8]],
            lines=[['plain', 0, 1], ['edge', 7, 8.005]],
        ),
    )
    source = store._rows['rec']
    other = dict(start=at(8), end=at(9), conversation_id='other')
    if block == 'neighbour':
        source['claims'].append(other)
    elif block in ('deleted_spans', 'send_blocked_spans'):
        source[block] = [other]
    expected = ['plain'] if block else ['plain', 'edge']
    for owner in (True, False):
        assert words(media.read_card(UID, 'visible', row, owner=owner).view) == expected


def test_home_batches_mixed_origins(store, monkeypatch, hold):
    rows = []
    for i in range(3):
        row = merged(store, {})
        cid, rid, plain = f'v{i}', f'r{i}', f'p{i}'
        row.update(id=cid, v3_recording_ids=[rid])
        meta = row['external_data']['merge_metadata']
        meta['source_details'][0]['id'] = meta['source_conversation_ids'][0] = plain
        store._rows[rid] = dict(id=rid, recording=True, claims=[dict(conversation_id=cid, start=at(8), end=at(10))])
        rows.append(row)
    store.tombstones.add('p1')
    reads = Mock(wraps=store.get_all)
    monkeypatch.setattr(store, 'get_all', reads)
    views = media.page_views(
        UID, rows, None, None, prefetched={'markers': True, 'deleted_spans': [], 'send_blocked_spans': []}
    )
    assert [words(views[r['id']]) for r in rows] == [['plain', 'card'], ['card'], ['plain', 'card']]
    hold.assert_called_once()
    assert [
        {ref.id for ref in call.args[0]} for call in reads.call_args_list if any(ref.id == 'p0' for ref in call.args[0])
    ] == [{'p0', 'p1', 'p2'}]


def test_mcp_mask_reloads_deleted_origin_without_saved_notes(store, hold):
    fields = mcp_read_queries.MCP_CONVERSATION_CARD_FIELD_PATHS
    assert {'external_data.merge_metadata', 'merge_target_job_id'} <= set(fields)
    row = merged(store, {})
    store.tombstones.add('plain')
    compact = {k: v for k, v in row.items() if k in fields or k == 'external_data'}
    load = Mock(return_value=[row])
    [view] = media.visible_cards(UID, [compact], owner=True, load=load, copy_sources={})
    load.assert_called_once_with(['visible'])
    assert words(view) == ['card']
    assert not view['structured']['title'] and not view['structured']['overview']
