"""Tests for pre-pairing quarantine exclusion across LLM retrieval and DSAR exports."""

from __future__ import annotations

import io
import json
import zipfile
from datetime import date, datetime, timedelta, timezone

import pytest
from google.api_core.exceptions import DeadlineExceeded
from database import conversation_tombstones
from utils.support import dsar_export

from database import conversations as conversations_db
from models.action_item import EvidenceRef, TaskCreatePayload
from models.candidate import TaskCreateCandidate
from models.memory_evidence import MemoryEvidence
from models.pre_pairing_quarantine import QUARANTINE_EXPIRES_FIELD, QUARANTINE_FIELD, QUARANTINE_REASON, RETENTION_DAYS
from services.users import data_export
from services.users import data_export_registry as registry
from utils.conversations import pre_pairing_quarantine
from utils.open_loops.daily import ingest_model_loops


def _doc(cid: str, *, started_at: datetime, quarantined: bool = True, recording: bool = False) -> dict:
    finished_at = started_at + timedelta(minutes=2)
    row = {
        'id': cid,
        'uid': 'owner-synth',
        'recording': recording,
        'v3_derived': not recording,
        'created_at': started_at,
        'started_at': started_at,
        'finished_at': finished_at,
        'status': 'completed',
        'tile_state': 'done',
        'source': 'omi',
        'language': 'en',
        'discarded': False,
        'deleted': False,
        'visibility': 'private',
        'home_hidden': quarantined,
        'home_hidden_reason': QUARANTINE_REASON if quarantined else 'conversation',
        'data_protection_level': 'standard',
        'transcript_segments': [
            {'id': 's-0.0', 'text': 'conversation text', 'start': 0.0, 'end': 60.0, 'is_user': True}
        ],
        'structured': {'title': 'T', 'overview': 'O', 'category': 'other', 'emoji': '💬', 'action_items': []},
    }
    if quarantined:
        row[QUARANTINE_FIELD] = True
        row[QUARANTINE_EXPIRES_FIELD] = started_at + timedelta(days=RETENTION_DAYS)
        row['capture_time_trust'] = 'untrusted'
        row['clock'] = 'imported'
    elif recording:
        row['capture_time_trust'] = 'untrusted'
        row['home_hidden'] = False
        row['home_hidden_reason'] = None
    return row


class _Snap:
    def __init__(self, doc_id: str, data: dict | None):
        self.id = doc_id
        self._data = dict(data) if data is not None else None
        self.exists = data is not None

    def to_dict(self):
        return dict(self._data) if self._data is not None else None


class _FakeExportDb:
    def __init__(self, anchor: datetime, conversations: dict[str, dict]):
        self.users = {'owner-synth': {'first_device_paired_at': anchor}}
        self.conversations = dict(conversations)

    def collection(self, name: str):
        outer = self

        class _Users:
            def document(self, uid: str):
                class _User:
                    def get(self, *args, **kwargs):
                        return _Snap(uid, outer.users.get(uid))

                    def collection(self, sub: str):
                        class _Sub:
                            def document(self, cid: str):
                                class _Doc:
                                    id = cid
                                    path = f'users/{uid}/{sub}/{cid}'

                                    def get(self, *args, **kwargs):
                                        doc = outer.conversations.get(cid) if sub == 'conversations' else None
                                        snap = _Snap(cid, doc)
                                        snap.reference = self
                                        return snap

                                    def collection(self, sub_name: str):
                                        class _EmptySub:
                                            def stream(self, *args, **kwargs):
                                                return []

                                        return _EmptySub()

                                return _Doc()

                        return _Sub()

                return _User()

        return _Users()

    def get_all(self, refs, field_paths=None, **kwargs):
        return [ref.get() for ref in refs]


@pytest.fixture
def export_env(monkeypatch):
    def _configure(anchor: datetime, docs: dict[str, dict], iter_rows: list[dict]):
        db = _FakeExportDb(anchor, docs)
        monkeypatch.setattr(conversations_db, 'db', db)
        monkeypatch.setattr(pre_pairing_quarantine, 'get_firestore_client', lambda: db)
        monkeypatch.setattr(data_export, 'get_user_profile', lambda uid: {'uid': uid})
        monkeypatch.setattr(data_export, 'get_people', lambda uid, **kw: [])
        monkeypatch.setattr(data_export, 'iter_all_action_items', lambda uid: iter(()))
        monkeypatch.setattr(
            data_export.MemoryService,
            'iter_portability_export_memories',
            lambda self, uid, include_archive=True: iter(()),
        )
        monkeypatch.setattr(data_export, 'export_plugin_user_state', lambda uid: {})
        monkeypatch.setattr(data_export.chat_db, 'iter_all_messages', lambda uid: iter(()))
        monkeypatch.setattr(data_export, '_iter_user_subcollection', lambda uid, name, *, marker_after=None: iter(()))
        monkeypatch.setattr(data_export, '_iter_user_nested_subcollection', lambda uid, *a: iter(()))
        monkeypatch.setattr(data_export, '_list_user_collections', lambda _uid: [])
        monkeypatch.setattr(data_export, '_iter_user_child_collections', lambda *_args, **_kwargs: iter(()))
        monkeypatch.setattr(conversations_db, 'get_conversation_photos', lambda uid, cid: [])
        monkeypatch.setattr(conversations_db, 'iter_all_conversation_photos', lambda uid: iter(()))

        def iter_conversations(uid, include_discarded=True, include_recordings=True, on_read=None):
            for row in iter_rows:
                if on_read:
                    on_read(row)
                if conversations_db.is_visible_conversation(
                    row, include_discarded=include_discarded, include_recordings=include_recordings
                ):
                    yield row

        monkeypatch.setattr(conversations_db, 'iter_all_conversations', iter_conversations)
        return db

    return _configure


def test_surface_6_and_7_retrieval_and_dsar_export_exclude_quarantined_and_source_recordings(export_env, monkeypatch):
    now = datetime(2026, 12, 16, 12, 0, tzinfo=timezone.utc)
    anchor = now - timedelta(minutes=30)
    q_doc = _doc('conv-q-1', started_at=anchor - timedelta(hours=5), quarantined=True)
    q_rec = {
        **_doc('rec-q-1', started_at=anchor - timedelta(hours=5), quarantined=False, recording=True),
        'claims': [{'conversation_id': 'conv-q-1', 'start': q_doc['started_at'], 'end': q_doc['finished_at']}],
    }
    q_rec_stamped = {
        **_doc('rec-q-stamped', started_at=anchor - timedelta(hours=4), quarantined=False, recording=True),
        QUARANTINE_FIELD: True,
    }
    q_rec_unclaimed = _doc('rec-q-unclaimed', started_at=anchor - timedelta(hours=3), quarantined=False, recording=True)
    ok_doc = _doc('conv-ok-1', started_at=now - timedelta(minutes=5), quarantined=False)

    db = export_env(
        anchor,
        {'conv-ok-1': ok_doc, 'conv-q-1': q_doc, 'rec-q-1': q_rec},
        [ok_doc, q_doc, q_rec, q_rec_stamped, q_rec_unclaimed],
    )

    # Surface 6: raw internal get_conversation sees q_doc for V3 idempotence while user/retrieval readers drop it
    internal_doc = conversations_db.get_conversation('owner-synth', 'conv-q-1', firestore_client=db)
    assert internal_doc is not None and internal_doc['id'] == 'conv-q-1'
    monkeypatch.setattr(conversations_db.conversation_markers, 'deleted_ids', lambda uid, ids, **kwargs: set())
    visible_batch = conversations_db.get_conversations_by_id(
        'owner-synth', ['conv-ok-1', 'conv-q-1'], include_discarded=True
    )
    assert [row['id'] for row in visible_batch] == ['conv-ok-1']

    # Surface 7: DSAR export skips quarantined derived row AND its untrusted source recordings
    exported = json.loads(''.join(data_export.iter_user_data_export('owner-synth')))
    assert [c['id'] for c in exported['conversations']] == ['conv-ok-1']


def test_post_ttl_deleted_derived_card_still_excludes_raw_receipt_from_export(export_env):
    now = datetime(2027, 1, 20, 12, 0, tzinfo=timezone.utc)
    anchor = datetime(2026, 12, 16, 12, 0, tzinfo=timezone.utc)
    unexpired_raw_receipt = {
        **_doc('receipt-part-1', started_at=anchor - timedelta(hours=4), quarantined=False, recording=True),
        'claims': [
            {'conversation_id': 'conv-purged', 'start': anchor - timedelta(hours=4), 'end': anchor - timedelta(hours=3)}
        ],
    }
    ok_doc = _doc('conv-ok-1', started_at=now - timedelta(minutes=5), quarantined=False)

    export_env(anchor, {'conv-ok-1': ok_doc}, [ok_doc, unexpired_raw_receipt])

    exported = json.loads(''.join(data_export.iter_user_data_export('owner-synth')))
    assert [c['id'] for c in exported['conversations']] == ['conv-ok-1']


@pytest.mark.parametrize('path', ['app', 'stream', 'dsar'])
@pytest.mark.parametrize('case', ['partial', 'pending', 'unclaimed', 'unknown', 'full', 'intent', 'timeout', 'clean'])
def test_export_restricts_source_intervals(export_env, monkeypatch, path, case):
    start = datetime(2026, 12, 18, tzinfo=timezone.utc)
    boundary = start + timedelta(seconds=15)
    row = _doc('source', started_at=start, quarantined=False, recording=True)
    row.update(
        capture_time_trust='trusted',
        transcript_segments=[
            dict(start=0, end=12, text='erased sentence'),
            dict(start=14, end=16, text='overlapping sentence'),
            dict(start=16, end=19, text='surviving sentence'),
        ],
        claims=[dict(conversation_id='survivor', start=boundary, end=start + timedelta(seconds=20))],
        structured=dict(title='erased title'),
        audio_files=[{'id': 'unfiltered-attachment'}],
        v3_pending=case in ('pending', 'unclaimed'),
    )
    if case in ('partial', 'unknown', 'full'):
        end = dict(unknown=None, full=row['finished_at']).get(case, boundary)
        row['deleted_spans'] = [dict(start=start, end=end)]
    if case == 'unclaimed':
        row['claims'] = []

    def deleted(uid, cid):
        assert (uid, cid) == ('owner-synth', 'survivor')
        if case == 'timeout':
            raise DeadlineExceeded('synthetic')
        return case == 'intent'

    monkeypatch.setattr(conversation_tombstones, 'is_deleted', deleted)
    ordinary = _doc('ordinary', started_at=start, quarantined=False)
    export_env(start - timedelta(days=1), {}, [ordinary, row])
    read = dict(
        app=data_export.iter_user_data_export,
        stream=data_export.iter_user_data_export_streaming,
        dsar=lambda uid: dsar_export._export_chunks(uid, audio=data_export.ExportAudio()),
    )[path]
    if case == 'timeout' and path == 'app':
        with pytest.raises(data_export.ExportReadUnavailable):
            ''.join(read('owner-synth'))
        return
    body = ''.join(read('owner-synth'))
    result = json.loads(body)
    assert result['conversations'][0]['transcript_segments'] == ordinary['transcript_segments']
    assert result.get('export_complete', True) == (case in ('clean', 'partial', 'full'))
    if case == 'timeout':
        if path == 'dsar':
            assert 'export_error' not in result and 'export_issues' not in result
            return
        assert result['export_error'] == 'temporary_read_failure'
        assert result['retry_after_seconds'] == 5
        assert 'erased' not in body and len(result['conversations']) == 1
        return
    if case == 'clean':
        assert result['conversations'][1]['transcript_segments'] == row['transcript_segments']
        assert 'recording_redactions' not in result
        return
    assert 'erased' not in body and 'overlapping' not in body and 'unfiltered-attachment' not in body
    assert ('surviving sentence' in body) == (case in ('partial', 'pending'))
    assert result['recording_redactions']['applied']
    assert len(row['transcript_segments']) == 3


@pytest.mark.parametrize('path', ['app', 'stream', 'dsar'])
@pytest.mark.parametrize('reverse', [False, True])
def test_export_explains_unverified_conversations_once_without_naming_them(export_env, path, reverse):
    start = datetime(2026, 12, 18, tzinfo=timezone.utc)
    row = _doc('live', started_at=start, quarantined=False)
    links = ['missing-source', 'no-claim', 'locked']
    bad = [
        dict(row, id='missing-one', v3_recording_ids=links[::-1] if reverse else links),
        dict(row, id='missing-two', v3_recording_ids=['missing-source']),
        dict(row, id='self-reference', v3_recording_ids=['self-reference']),
        dict(row, id='no-owner', v3_recording_ids=['no-claim']),
        dict(row, id='blocked-card', v3_recording_ids=['locked']),
    ]
    source = dict(row, recording=True, capture_time_trust='trusted', claims=[])
    docs = {'locked': dict(source, id='locked', is_locked=True), 'no-claim': dict(source, id='no-claim')}
    export_env(start - timedelta(days=1), docs, [row, *bad])
    read = dict(
        app=data_export.iter_user_data_export,
        stream=data_export.iter_user_data_export_streaming,
        dsar=lambda uid: dsar_export._export_chunks(uid, audio=data_export.ExportAudio()),
    )[path]
    body = ''.join(read('owner-synth'))
    result = json.loads(body)
    assert result['export_complete'] is False
    assert 'export_error' not in result
    assert [entry['id'] for entry in result['conversations']] == ['live']
    assert all(entry['id'] not in body for entry in bad)
    if path == 'dsar':
        assert not {'export_issues', 'export_omissions'} & result.keys()
        return
    assert result['export_issues'] == {
        'A source recording could not be found.': 2,
        'A recording link was invalid.': 1,
        'The link between the conversation and its recording could not be verified.': 1,
    }
    assert sum(result['export_omissions'].values()) == 1


@pytest.mark.parametrize('cause', ['locked', 'unreadable', 'timeout'])
def test_private_archive_format_and_incomplete_gate_are_unchanged(export_env, monkeypatch, tmp_path, cause):
    start = datetime(2026, 12, 18, tzinfo=timezone.utc)
    row = _doc('card', started_at=start, quarantined=False)
    source = dict(row, id='source', recording=True, is_locked=True)
    if cause == 'timeout':

        def timeout(*args):
            raise DeadlineExceeded('private-path')

        monkeypatch.setattr(conversation_tombstones, 'is_deleted', timeout)
        row.update(recording=True, claims=[{'conversation_id': 'active'}])
    else:
        row['v3_recording_ids'] = ['source' if cause == 'locked' else 'missing']
    export_env(start, {'source': source}, [row])
    monkeypatch.setattr(dsar_export, '_account_metadata', lambda *_: {})
    from tests.unit.test_support_dsar_export import _data_plane_clients

    path = tmp_path / 'private.zip'
    result = dsar_export._build_zip(
        'owner-synth', str(path), include_audio=False, client=None, firestore_client=_data_plane_clients()['data_plane']
    )
    assert result['_audio_scope'].complete is False
    with zipfile.ZipFile(path) as archive:
        body = json.loads(archive.read('export.json'))
        assert body['export_complete'] is False
        assert not body['conversations']
        for field in ('export_omissions', 'export_issues', 'export_error', 'retry_after_seconds'):
            assert field not in body and field not in result['sections']
            assert field.encode() not in archive.read('README.txt')
    with pytest.raises(dsar_export.DsarExportError, match='incomplete'):
        dsar_export._spool_export('owner-synth', io.BytesIO(), streaming=True)


@pytest.mark.parametrize('streaming', [True, False])
def test_invisible_retained_tombstones_do_not_change_the_export(export_env, streaming):
    start = datetime(2026, 12, 18, tzinfo=timezone.utc)
    row = _doc('visible', started_at=start, quarantined=False)
    hidden = [
        dict(row, id='retained', deleted=True),
        dict(row, id='suppressed', suppressed=True),
        dict(row, id='retained-hidden', deleted=True, hidden=True),
        dict(row, id='promoted', promotion={'hidden': True}),
        _doc('quarantine', started_at=start),
    ]
    read = data_export.iter_user_data_export_streaming if streaming else data_export.iter_user_data_export
    export_env(start, {}, [row])
    ordinary = ''.join(read('owner-synth'))
    export_env(start, {}, [row, *hidden])
    assert ''.join(read('owner-synth')) == ordinary


@pytest.mark.parametrize('restriction', ['deleted', 'is_locked'])
@pytest.mark.parametrize('reciprocal', [True, False])
def test_only_a_verified_merge_can_explain_a_withheld_target(export_env, restriction, reciprocal):
    start = datetime(2026, 12, 18, tzinfo=timezone.utc)
    card = dict(_doc('card', started_at=start, quarantined=False), v3_recording_ids=['old'])
    old = dict(card, id='old', recording=True, deleted=True, sync_merged_into='target')
    target = dict(card, id='target', recording=True, sync_merged_from=['old' if reciprocal else 'unknown'])
    target[restriction] = True
    export_env(start, {'old': old, 'target': target}, [card])
    result = json.loads(''.join(data_export.iter_user_data_export_streaming('owner-synth')))
    assert result['conversations'] == []
    assert result['export_complete'] is reciprocal
    assert ('export_omissions' in result) is reciprocal
    assert ('export_issues' in result) is not reciprocal


@pytest.mark.parametrize('bad_offset', [True, False])
def test_partial_card_keeps_verified_lines_and_explains_an_unknown_gap(export_env, bad_offset):
    start = datetime(2026, 12, 18, tzinfo=timezone.utc)
    card = dict(_doc('card', started_at=start, quarantined=False), v3_recording_ids=['source'])
    card['transcript_segments'] = [
        dict(start=0, end=1, text='verified line'),
        dict(start=None if bad_offset else 61, end=65, text='unverified line'),
    ]
    right = card['finished_at'] if bad_offset else start + timedelta(seconds=60)
    source = dict(card, id='source', recording=True, claims=[dict(conversation_id='card', start=start, end=right)])
    export_env(start, {'source': source}, [card])
    body = ''.join(data_export.iter_user_data_export_streaming('owner-synth'))
    result = json.loads(body)
    assert result['export_complete'] is False
    assert result['export_issues'] == {'Only part of the conversation could be verified.': 1}
    assert result['recording_redactions']['applied']
    assert 'unverified line' not in body
    assert [segment['text'] for segment in result['conversations'][0]['transcript_segments']] == ['verified line']


@pytest.mark.parametrize('kind', ['anchor', 'claim'])
@pytest.mark.parametrize('recovers', [True, False])
def test_pairing_checks_retry_before_writing_the_record(export_env, monkeypatch, kind, recovers):
    start = datetime(2026, 12, 18, tzinfo=timezone.utc)
    row = _doc('unverified', started_at=start, quarantined=False, recording=kind == 'claim')
    row.update(capture_time_trust='untrusted', v3_derived=False)
    calls = 0

    def read(*args, **kwargs):
        nonlocal calls
        calls += 1
        if kind == 'anchor':
            assert kwargs['strict'] is True
        if calls == 1 or not recovers:
            raise DeadlineExceeded('private-read-path')
        return 'active' if kind == 'claim' else start - timedelta(days=1)

    if kind == 'claim':
        row['claims'] = [{'conversation_id': 'claimed', 'start': start, 'end': row['finished_at']}]
        monkeypatch.setattr(conversations_db, 'get_conversation_quarantine_status', read)
        monkeypatch.setattr(conversation_tombstones, 'is_deleted', lambda uid, cid: False)
    else:
        monkeypatch.setattr(data_export, 'resolve_pairing_anchor', read)
    export_env(start - timedelta(days=1), {}, [row])
    body = ''.join(data_export.iter_user_data_export_streaming('owner-synth'))
    result = json.loads(body)
    assert calls == 2
    assert 'private-read-path' not in body
    assert result['export_complete'] is recovers
    if recovers:
        assert [item['id'] for item in result['conversations']] == ['unverified']
    else:
        assert result['conversations'] == []
        assert result['export_error'] == 'temporary_read_failure'
        assert result['retry_after_seconds'] == 5


def test_pairing_check_keeps_separate_anchors_for_devices_on_the_same_phone(export_env, monkeypatch):
    start = datetime(2026, 12, 18, tzinfo=timezone.utc)
    row = _doc('first', started_at=start, quarantined=False)
    row.update(v3_derived=False, capture_time_trust='untrusted', client_device_id='phone', capture_device_key='one')
    second = dict(row, id='second', capture_device_key='two')
    export_env(start - timedelta(days=1), {}, [row, second])

    def anchor(uid, *, recordings, device_key, strict):
        assert device_key == 'phone' and strict
        return start + timedelta(days=1 if recordings[0]['capture_device_key'] == 'two' else -1)

    monkeypatch.setattr(data_export, 'resolve_pairing_anchor', anchor)
    payload = json.loads(''.join(data_export.iter_user_data_export_streaming('owner-synth')))
    assert [item['id'] for item in payload['conversations']] == ['first']
    assert 'export_omissions' not in payload
    assert payload['export_complete'] is True


@pytest.mark.parametrize('streaming', [True, False])
def test_omissions_count_each_conversation_once_and_never_count_recordings(export_env, streaming):
    start = datetime(2026, 12, 18, tzinfo=timezone.utc)
    row = _doc('live', started_at=start, quarantined=False)
    source = dict(row, id='deleted-source', recording=True, deleted=True)
    rows = [
        row,
        source,
        dict(row, id='deleted-card', v3_recording_ids=['deleted-source'], deleted=True),
        dict(row, id='excluded-card', v3_recording_ids=['deleted-source']),
        dict(row, id='suppressed-card', suppressed=True),
        _doc('quarantined-card', started_at=start),
        dict(row, id='before-pairing', capture_time_trust='untrusted', v3_derived=False),
    ]
    export_env(start + timedelta(days=1), {'deleted-source': source}, rows)
    read = data_export.iter_user_data_export_streaming if streaming else data_export.iter_user_data_export
    body = ''.join(read('owner-synth'))
    result = json.loads(body)
    assert [item['id'] for item in result['conversations']] == ['live']
    assert result.get('export_complete', True) is True
    assert result['export_omissions'] == {data_export._EXCLUDED: 1}
    assert all(item['id'] not in body for item in rows[1:])


@pytest.mark.parametrize('order', ['source-first', 'card-first', 'source-only'])
def test_pending_recording_is_not_counted_twice_with_its_card(export_env, order):
    start = datetime(2026, 12, 18, tzinfo=timezone.utc)
    card = dict(_doc('card', started_at=start, quarantined=False), v3_recording_ids=['source'])
    source = dict(
        _doc('source', started_at=start, recording=True, quarantined=False),
        v3_audio_purge_pending=True,
        capture_time_trust='trusted',
    )
    rows = {'source-first': [source, card], 'card-first': [card, source], 'source-only': [source]}
    export_env(start, {'source': source}, rows[order])
    result = json.loads(''.join(data_export.iter_user_data_export_streaming('owner-synth')))
    assert result['conversations'] == []
    assert result['export_complete'] is False
    assert sum(result['export_issues'].values()) == 1
    assert ('Some recording intervals could not be verified.' in result['export_issues']) == (order == 'source-only')


@pytest.mark.parametrize('streaming', [True, False])
@pytest.mark.parametrize('source_first', [True, False])
@pytest.mark.parametrize('reciprocal', [True, False])
def test_pending_merge_target_counts_with_card_only_for_verified_lineage(
    export_env, streaming, source_first, reciprocal
):
    start = datetime(2026, 12, 18, tzinfo=timezone.utc)
    card = dict(_doc('card', started_at=start, quarantined=False), v3_recording_ids=['donor'])
    target = dict(
        _doc('target', started_at=start, recording=True, quarantined=False),
        sync_merged_from=['donor' if reciprocal else 'unrelated'],
        v3_audio_purge_pending=True,
        capture_time_trust='trusted',
    )
    donor = dict(card, id='donor', recording=True, deleted=True, sync_merged_into='target')
    rows = [target, card] if source_first else [card, target]
    export_env(start, {'donor': donor, 'target': target}, rows)
    read = data_export.iter_user_data_export_streaming if streaming else data_export.iter_user_data_export
    result = json.loads(''.join(read('owner-synth')))
    assert result['conversations'] == []
    assert result['export_complete'] is False
    assert sum(result['export_issues'].values()) == (1 if reciprocal else 2)
    assert 'export_omissions' not in result


@pytest.mark.parametrize('fields', [dict(v3_audio_purge_pending=True), dict(owner_uid='other', deleted=True)])
def test_unconfirmed_exclusion_still_marks_the_file_incomplete(export_env, fields):
    start = datetime(2026, 12, 18, tzinfo=timezone.utc)
    card = dict(_doc('card', started_at=start, quarantined=False), v3_recording_ids=['source'])
    source = dict(_doc('source', started_at=start, recording=True, quarantined=False), **fields)
    source['capture_time_trust'] = 'trusted'
    export_env(start - timedelta(days=1), {'source': source}, [card])
    result = json.loads(''.join(data_export.iter_user_data_export_streaming('owner-synth')))
    assert result['conversations'] == []
    assert result['export_complete'] is False
    assert 'export_omissions' not in result
    assert sum(result['export_issues'].values()) == 1


@pytest.mark.parametrize('streaming', [True, False])
def test_unavailable_photo_marker_stops_private_audio(export_env, monkeypatch, streaming):
    from services.users.export_audio import ExportAudio

    export_env(datetime(2026, 12, 18, tzinfo=timezone.utc), {}, [])

    def photos(uid):
        yield 'visible', {'id': 'verified-photo'}
        raise data_export.ConversationMarkersUnavailable()

    monkeypatch.setattr(conversations_db, 'iter_all_conversation_photos', photos)
    audio = ExportAudio()
    with pytest.raises(data_export.ConversationMarkersUnavailable):
        list(dsar_export._export_chunks('owner-synth', audio=audio, streaming=streaming))
    assert audio.complete is False


@pytest.mark.parametrize('flag', ['deleted', 'is_locked', 'all_cut', 'quarantined', 'deleted_no_bounds'])
def test_confirmed_recording_exclusion_keeps_the_completion_suffix(export_env, flag):
    start = datetime(2026, 12, 18, tzinfo=timezone.utc)
    row = _doc('live', started_at=start, quarantined=False)
    excluded = dict(row, id='blocked-card', v3_recording_ids=['blocked-source'])
    source = dict(row, id='blocked-source', recording=True, capture_time_trust='trusted')
    if flag == 'all_cut':
        span = dict(start=start, end=row['finished_at'])
        source.update(claims=[dict(conversation_id='blocked-card', **span)], deleted_spans=[span])
    elif flag == 'quarantined':
        source[QUARANTINE_FIELD] = True
    elif flag == 'deleted_no_bounds':
        source['deleted'] = True
        del source['started_at'], source['finished_at']
    else:
        source[flag] = True
    export_env(start - timedelta(days=1), {'blocked-source': source}, [row, excluded])
    body = ''.join(data_export.iter_user_data_export_streaming('owner-synth'))
    assert body.endswith(',\n  "export_complete": true\n}\n')
    result = json.loads(body)
    assert sum(result['export_omissions'].values()) == 1
    assert 'export_issues' not in result
    assert 'blocked-card' not in body and 'blocked-source' not in body
    assert [entry['id'] for entry in result['conversations']] == ['live']


@pytest.mark.parametrize('include_staging', [False, True])
def test_partial_recording_stops_raw_audio_before_any_file_is_read(export_env, tmp_path, monkeypatch, include_staging):
    start = datetime(2026, 12, 18, tzinfo=timezone.utc)
    row = _doc('source', started_at=start, quarantined=False, recording=True)
    row.update(capture_time_trust='trusted', deleted_spans=[dict(start=start, end=start + timedelta(seconds=15))])
    row['transcript_segments'].append(dict(start=61, end=63, text='retained speech'))
    export_env(start - timedelta(days=1), {}, [row])
    monkeypatch.setattr(dsar_export, '_account_metadata', lambda db, uid: {})
    with pytest.raises(dsar_export.DsarExportError, match='no-audio'):
        dsar_export._build_zip(
            'owner-synth',
            str(tmp_path / 'synthetic.zip'),
            include_audio=True,
            include_staging_audio=include_staging,
            client=object(),
            firestore_client=object(),
        )


def _loop(cid: str, words: str, then: str = '') -> dict:
    """A loop as the daily pass stores it, optionally updated by an entry that names no conversation."""
    now = datetime(2026, 12, 18, tzinfo=timezone.utc)
    entry = {'kind': 'own_commitment', 'what': words, 'status': 'opened', 'evidence': words}
    meta = {cid: {'title': words, 'started_at': now.isoformat()}}

    def ingest(update, existing):
        writes, _, _ = ingest_model_loops(
            [update], existing, [], today=date(2026, 12, 18), conversation_meta=meta, now=now
        )
        return writes[0]

    loop = ingest({**entry, 'source_conversation_ids': [cid]}, [])
    if then:
        loop = ingest({**entry, 'loop_id': loop['id'], 'evidence': then, 'status': 'resolved'}, [loop])
        assert loop['evidence'] == loop['history'][-1]['evidence'] == then
        assert loop['source_conversation_ids'] == [cid]
    return {'id': loop['id'], 'status': loop['status'], 'data': loop}


def _candidate_row(cid: str, words: str) -> dict:
    ref = EvidenceRef(kind='conversation', id=cid, scope='canonical')
    candidate = TaskCreateCandidate(
        capture_confidence=0.9,
        ownership_confidence=0.9,
        evidence_refs=[ref],
        source_surface='conversation',
        task_change=TaskCreatePayload(description=words),
    )
    return {'item': {'kind': 'task', 'candidate': candidate.model_dump()}}


def _memory_row(cid: str, words: str) -> dict:
    evidence = MemoryEvidence(
        evidence_id='e',
        source_type='conversation',
        source_id=cid,
        source_version='1',
        artifact_preservation='preserved',
    ).model_dump()
    assert evidence['conversation_id'] is None
    return {'memory_hygiene': {'before': {'m': {'content': words, 'evidence': [evidence]}}}}


def _rows_about(cid: str, words: str) -> dict[str, dict]:
    """One row of every exported kind that repeats speech, in the shape its writer stores."""
    quoted = {'quote': words, 'conversation_id': cid}
    return {
        'transcript_corrections': {'id': cid, 'source': [{'segment_index': 0, 'before': words, 'after': words}]},
        'review_proposals': {'item': {'kind': 'spelling', 'quote': words, 'source_ref': f'conversations/{cid}'}},
        'review_answers': {'item': {'kind': 'task', 'task': {'description': words, 'evidence': quoted}}},
        'review_changes': {
            'change': {'title': words, 'refs': [{'type': 'conversation', 'id': cid, 'label': words}]},
            'edits': [{'collection': 'conversations', 'document_id': cid, 'before': {'transcript': words}}],
        },
        'open_loops': _loop(cid, words),
        'daily_summaries': {'overview': words, 'conversation_refs': [{'id': cid, 'title': words}]},
        'dream_vocabulary': {'source': [{'spelling': words, 'evidence': [f'conversations/{cid}#0']}]},
        'proactivity_items': {'source_kind': 'conversation', 'source_id': cid, 'content': {'body': words}},
    }


@pytest.mark.parametrize('path', ['app', 'stream', 'dsar'])
@pytest.mark.parametrize('case', ['interval deleted', 'source interval deleted', 'conversation deleted'])
def test_deleted_words_appear_nowhere_in_the_export(export_env, monkeypatch, path, case):
    start = datetime(2026, 12, 18, tzinfo=timezone.utc)
    whole = _doc('whole', started_at=start, quarantined=False)
    cut = _doc('cut', started_at=start, quarantined=False)
    cut.update(
        transcript_segments=[
            dict(start=0, end=12, text='erased sentence'),
            dict(start=16, end=19, text='surviving sentence'),
        ],
        deleted_spans=[dict(start=start, end=start + timedelta(seconds=15))],
    )
    if case == 'conversation deleted':
        cut['deleted'] = True
    rows = [whole, cut]
    if case == 'source interval deleted':
        # The card itself records no deletion; only the recording it was made from does.
        source = dict(cut, id='source', recording=True, v3_derived=False)
        source['claims'] = [dict(conversation_id='cut', start=start, end=cut['finished_at'])]
        cut.update(v3_recording_ids=['source'], deleted_spans=[])
        monkeypatch.setattr(conversation_tombstones, 'is_deleted', lambda uid, cid: False)
        rows.append(source)
    export_env(start - timedelta(days=1), {row['id']: row for row in rows}, rows)
    # The sections kept out of the file for now are judged here as they will be read.
    monkeypatch.setattr(registry, 'USER_COLLECTIONS', {**registry.USER_COLLECTIONS, **registry.WITHHELD})
    stored: dict[str, list[dict]] = {}
    for cid, words in (('cut', 'erased sentence'), ('whole', 'intact sentence')):
        for name, row in _rows_about(cid, words).items():
            stored.setdefault(name, []).append(row)
        stored['review_proposals'].append(_candidate_row(cid, words))
        stored['review_changes'].append(_memory_row(cid, words))
    stored['open_loops'].append(_loop('whole', 'intact sentence', then='erased sentence'))
    # A quote that names no conversation cannot be shown to be safe; a row with neither is not speech.
    stored['review_answers'] += [{'item': {'quote': 'erased sentence'}}, {'item': {'title': 'plain answer'}}]
    monkeypatch.setattr(
        data_export, '_iter_user_subcollection', lambda uid, name, *, marker_after=None: iter(stored.get(name, ()))
    )

    def children(uid, parent, wanted, found, parent_ids=None):
        if parent == 'conversations':
            for cid, words in (('cut', 'erased sentence'), ('whole', 'intact sentence')):
                if cid in parent_ids:
                    yield 'deepgram_streaming', {'id': 'raw', 'conversation_id': cid, 'text': words}

    monkeypatch.setattr(data_export, '_iter_user_child_collections', children)
    read = dict(
        app=data_export.iter_user_data_export,
        stream=data_export.iter_user_data_export_streaming,
        dsar=lambda uid: dsar_export._export_chunks(uid, audio=data_export.ExportAudio()),
    )[path]
    body = ''.join(read('owner-synth'))
    result = json.loads(body)

    assert 'erased' not in body
    assert ('surviving sentence' in body) == (case != 'conversation deleted')
    assert ('recording_redactions' in result) == (case != 'conversation deleted')
    assert 'export_manifest' in result
    for name in _rows_about('whole', 'intact sentence'):
        assert 'intact sentence' in json.dumps(result['other_data'][name]), name
    assert len(result['other_data']['open_loops']) == 2
    assert len(result['other_data']['review_proposals']) == len(result['other_data']['review_changes']) == 2
    assert {'item': {'title': 'plain answer'}} in result['other_data']['review_answers']
    assert [row['text'] for row in result['nested_records']] == ['intact sentence']


def test_archive_requires_whole_visible_source_before_any_audio_read(export_env, tmp_path, monkeypatch):
    import zipfile
    from unittest.mock import MagicMock
    from tests.unit.test_support_dsar_export import FakeBlob, FakeClient

    now = datetime(2026, 12, 18, tzinfo=timezone.utc)
    uid = 'owner-synth'
    hidden = _doc('hidden', started_at=now, quarantined=True, recording=True)
    allowed = _doc('allowed', started_at=now, quarantined=False)
    mixed = dict(allowed, id='mixed', v3_recording_ids=['hidden'])
    denied = dict(allowed, id='denied', private_cloud_sync_enabled=False)
    hidden['v3_recording_ids'] = ['oneway']
    hidden['claims'] = None
    oneway = dict(allowed, id='oneway')
    export_env(now, {}, [hidden, allowed, mixed, denied, oneway])
    monkeypatch.setenv('BUCKET_AUDIO_CANONICAL_REGIONAL', 'regional')
    monkeypatch.setattr(dsar_export, 'private_archive_bucket', lambda: 'private')
    monkeypatch.setattr(dsar_export, '_account_metadata', lambda *_: {})
    client = FakeClient(
        {},
        bucket_objects={
            'private': {
                f'chunks/{uid}/hidden/1.bin': b'private',
                f'playback/{uid}/hidden/1.mp3': b'private',
                f'raw-live/{uid}/hidden/1.bin': b'private',
                f'audio-outbox/{uid}/mixed/1.bin': b'private',
                f'playback/{uid}/allowed/live.mp3': b'live',
                f'playback/{uid}/oneway/1.mp3': b'private',
                f'playback/{uid}/denied/1.mp3': b'private',
            },
            'regional': {f'audio-outbox/{uid}/hidden/2.bin': b'private'},
            'memories-recordings': {f'{uid}/hidden.wav': b'private'},
            'speech-profiles': {f'{uid}/other.wav': b'private'},
        },
    )
    blocked = FakeBlob(None, 'hidden.enc', b'private')

    def staged(*args, **kwargs):
        return {
            'staging_items': [
                {'blob': blocked, 'job': {'conversation_id': 'allowed'}, 'artifact': {'conversation_ids': ['hidden']}},
                {'blob': blocked, 'job': {'conversation_id': 'allowed', 'state': 'quarantined'}},
            ],
            'session_staging_items': [{'blob': blocked}],
        }

    monkeypatch.setattr(dsar_export, '_staging_audio_selection', staged)
    monkeypatch.setattr(dsar_export, '_speech_profile_blobs', lambda *_: [blocked])
    monkeypatch.setattr(FakeBlob, 'download_as_bytes', lambda *_: pytest.fail('read restricted object'))

    def download(self, writer):
        assert self.data == b'live'
        writer.write(self.data)

    monkeypatch.setattr(FakeBlob, 'download_to_file', download)
    path = tmp_path / 'synthetic.zip'
    result = dsar_export._build_zip(
        uid,
        str(path),
        include_audio=True,
        include_staging_audio=True,
        include_speech_profile=True,
        client=client,
        firestore_client=MagicMock(),
    )
    assert result['audio_omitted'] == 12
    with zipfile.ZipFile(path) as archive:
        assert 'hidden' not in [row['id'] for row in json.loads(archive.read('export.json'))['conversations']]
        assert sorted(n for n in archive.namelist() if n.startswith('audio/')) == [
            'audio/audio_manifest.json',
            'audio/playback/allowed/live.mp3',
        ]
        assert archive.read('audio/playback/allowed/live.mp3') == b'live'


@pytest.mark.parametrize('quarantined', [False, True])
@pytest.mark.parametrize(
    'edges',
    [
        dict(v3_recording_ids=['source']),
        dict(claims=None, v3_recording_ids=['source']),
        dict(v3_recording_ids=None, claims=[{'conversation_id': 'source'}]),
    ],
)
def test_one_way_hidden_card_blocks_source_on_dry_run(export_env, monkeypatch, quarantined, edges):
    from tests.unit.test_support_dsar_export import FakeClient, _data_plane_clients, _args, _ctx, ActionRecord

    start = datetime(2026, 12, 18, tzinfo=timezone.utc)
    source = _doc('source', started_at=start, recording=True, quarantined=False)
    source['capture_time_trust'] = 'trusted'
    hidden = _doc('card', started_at=start, quarantined=quarantined)
    hidden.update(hidden=True, **edges)
    export_env(start, {}, [source, hidden])
    client = FakeClient({'chunks/owner-synth/source/1.bin': b'private'})
    monkeypatch.setattr(dsar_export, '_storage_client', lambda: client)
    monkeypatch.setattr(dsar_export, '_resolve_customer_data_plane', lambda: ({}, _data_plane_clients()['data_plane']))
    result = dsar_export.export(_args(uid='owner-synth'), _ctx(apply=False), ActionRecord(action_id='hidden-card'))
    assert result['audio_omitted'] == 1
    assert result['audio_objects'] == 0


@pytest.mark.parametrize('case', ['merged', 'deleted', 'missing', 'wrong_lineage', 'cut', 'gap', 'plain'])
def test_account_and_audio_follow_the_same_card_links(export_env, monkeypatch, case):
    from services.users.export_audio import ExportAudio

    start = datetime(2026, 12, 18, tzinfo=timezone.utc)
    card = _doc('card', started_at=start, quarantined=False)
    end = card['finished_at']
    card.update(
        v3_recording_ids=['source'],
        transcript_segments=[dict(start=0, end=1, text='first'), dict(start=65, end=66, text='last')],
    )
    source = dict(
        card,
        id='source',
        recording=True,
        v3_recording_ids=[],
        v3_derived=False,
        claims=[dict(conversation_id='card', start=start, end=end)],
    )
    rows = [card, source]
    if case in ('merged', 'wrong_lineage'):
        donor = dict(source, id='old', deleted=True, sync_merged_into='source')
        card['v3_recording_ids'] = ['old', 'source']
        source['sync_merged_from'] = ['old'] if case == 'merged' else ['other']
        rows.append(donor)
    elif case == 'deleted':
        source['deleted'] = True
    elif case == 'missing':
        rows.pop()
    elif case == 'cut':
        source['deleted_spans'] = [dict(start=start, end=start + timedelta(seconds=2))]
    elif case == 'gap':
        source['claims'][0]['start'] = start + timedelta(seconds=5)
    monkeypatch.setattr(conversation_tombstones, 'is_deleted', lambda uid, cid: False)
    export_env(start - timedelta(days=1), {r['id']: r for r in rows}, rows)
    audio = ExportAudio()
    app = json.loads(''.join(data_export.iter_user_data_export('owner-synth')))
    support = json.loads(''.join(dsar_export._export_chunks('owner-synth', audio=audio)))
    assert app['conversations'] == support['conversations']
    cards = [row for row in app['conversations'] if row['id'] == 'card']
    if case in ('plain', 'merged'):
        assert cards == [json.loads(data_export._dumps_record(card))]
        assert audio.allowed() == {'card', 'source'}
    else:
        assert not audio.allowed()
        if case in ('cut', 'gap'):
            assert [s['text'] for s in cards[0]['transcript_segments']] == ['last']
            assert not cards[0]['structured']['overview']
        else:
            assert not cards
    current = ExportAudio()
    list(dsar_export._export_chunks('owner-synth', audio=current, recheck=True))
    assert current.allowed() == audio.allowed() and current.complete == audio.complete


@pytest.mark.parametrize(
    'case, kept',
    [
        ('known', True),
        ('late recording', True),
        ('no anchor', False),
        ('no times', False),
        ('recording without anchor', False),
        ('other owner', False),
        ('claims unknown', False),
    ],
)
def test_audio_follows_the_apps_rule_when_pairing_or_owner_is_unknown(export_env, monkeypatch, case, kept):
    from services.users.export_audio import ExportAudio
    from utils.conversations import media_disclosure

    start = datetime(2026, 12, 18, tzinfo=timezone.utc)
    row = _doc('row', started_at=start, quarantined=False, recording='recording' in case or case == 'claims unknown')
    row.update(capture_time_trust='untrusted', v3_recording_ids=None)
    if case == 'no times':
        row.update(started_at=None, finished_at=None)
    elif case == 'other owner':
        row.update(owner_uid='somebody-else')
    elif case == 'claims unknown':
        row.update(claims=None)
    monkeypatch.setattr(conversation_tombstones, 'is_deleted', lambda uid, cid: False)
    export_env(start - timedelta(days=1), {}, [row])
    if 'anchor' in case:
        monkeypatch.setattr(data_export, 'resolve_pairing_anchor', lambda *a, **kw: None)
        monkeypatch.setattr(media_disclosure.pairing, 'resolve_pairing_anchor', lambda *a, **kw: None)
    for recheck in (False, True):
        audio = ExportAudio()
        list(dsar_export._export_chunks('owner-synth', audio=audio, recheck=recheck))
        assert audio.allowed() == ({'row'} if kept else set())
        if 'anchor' in case or case == 'no times':
            audio.omit('row')
            assert audio.reasons['before_pairing'] == audio.omitted == 1


@pytest.mark.parametrize('streaming', [True, False])
def test_a_failed_pairing_read_stops_the_export_instead_of_dropping_audio(export_env, monkeypatch, streaming):
    from google.api_core.exceptions import ServiceUnavailable
    from services.users.export_audio import ExportAudio
    from utils.conversations import media_disclosure

    def broken(*args, **kwargs):
        raise ServiceUnavailable('later')

    start = datetime(2026, 12, 18, tzinfo=timezone.utc)
    row = _doc('row', started_at=start, quarantined=False)
    row.update(capture_time_trust='untrusted')
    export_env(start - timedelta(days=1), {}, [row])
    monkeypatch.setattr(media_disclosure.pairing, 'resolve_pairing_anchor', broken)
    audio = ExportAudio()
    with pytest.raises(ServiceUnavailable):
        list(dsar_export._export_chunks('owner-synth', audio=audio, streaming=streaming))
    assert audio.complete is False


@pytest.mark.parametrize('path', ['app', 'stream', 'dsar'])
def test_export_names_no_conversation_whose_erasure_waits_and_no_deleted_task(export_env, monkeypatch, path):
    # A card may list a recording it holds no claim on, so the recording is still exported whole.
    start = datetime(2026, 12, 18, tzinfo=timezone.utc)
    row = _doc('source', started_at=start, quarantined=False, recording=True)
    row.update(
        capture_time_trust='trusted',
        claims=[dict(conversation_id='survivor', start=start, end=row['finished_at'])],
        send_blocked_spans=[dict(conversation_id='gone', start=start, end=start + timedelta(seconds=15))],
        action_item_refresh={'keys': {'hash': ['task']}, 'removed': {'task': {'lines': [], 'sketch': b'sketch'}}},
    )
    monkeypatch.setattr(conversation_tombstones, 'is_deleted', lambda uid, cid: cid == 'gone')
    export_env(start - timedelta(days=1), {}, [row])
    read = dict(
        app=data_export.iter_user_data_export,
        stream=data_export.iter_user_data_export_streaming,
        dsar=lambda uid: dsar_export._export_chunks(uid, audio=data_export.ExportAudio()),
    )[path]
    body = ''.join(read('owner-synth'))
    assert [exported['id'] for exported in json.loads(body)['conversations']] == ['source']
    assert 'send_blocked_spans' not in body and '"gone"' not in body
    assert 'action_item_refresh' not in body and 'sketch' not in body


@pytest.mark.parametrize('path', ['app', 'stream', 'dsar'])
def test_what_points_to_a_recording_whose_erasure_is_owed_stays_out(export_env, monkeypatch, path):
    # A failed row is never listed, so only the look at every stored row can say what is owed.
    start = datetime(2026, 12, 18, tzinfo=timezone.utc)
    owed = _doc('owed-recording', started_at=start, quarantined=False, recording=True)
    owed.update(status='failed', claims=[], v3_audio_purge_pending=True)
    export_env(start - timedelta(days=1), {'owed-recording': owed}, [owed])
    task = {'id': 'task', 'conversation_id': 'owed-recording', 'description': 'made from it'}
    monkeypatch.setattr(data_export, 'iter_all_action_items', lambda uid: iter([task]))
    photo = {'id': 'photo-of-it', 'description': 'seen with it'}
    monkeypatch.setattr(conversations_db, 'iter_all_conversation_photos', lambda uid: iter([('owed-recording', photo)]))
    read = dict(
        app=data_export.iter_user_data_export,
        stream=data_export.iter_user_data_export_streaming,
        dsar=dsar_export._export_chunks,
    )[path]

    body = ''.join(read('owner-synth'))

    assert not [text for text in ('owed-recording', 'made from it', 'photo-of-it') if text in body]
