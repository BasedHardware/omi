"""Tests for pre-pairing quarantine exclusion across LLM retrieval and DSAR exports."""

from __future__ import annotations

import json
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
                                    def get(self, *args, **kwargs):
                                        return _Snap(cid, outer.conversations.get(cid))

                                    def collection(self, sub_name: str):
                                        class _EmptySub:
                                            def stream(self, *args, **kwargs):
                                                return []

                                        return _EmptySub()

                                return _Doc()

                        return _Sub()

                return _User()

        return _Users()

    def get_all(self, refs, field_paths=None):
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
        monkeypatch.setattr(data_export, '_iter_user_subcollection', lambda uid, name: iter(()))
        monkeypatch.setattr(data_export, '_iter_user_nested_subcollection', lambda uid, *a: iter(()))
        monkeypatch.setattr(data_export, '_list_user_collections', lambda _uid: [])
        monkeypatch.setattr(data_export, '_iter_user_child_collections', lambda *_args, **_kwargs: iter(()))
        monkeypatch.setattr(conversations_db, 'get_conversation_photos', lambda uid, cid: [])
        monkeypatch.setattr(conversations_db, 'iter_all_conversation_photos', lambda uid: iter(()))
        monkeypatch.setattr(
            conversations_db,
            'iter_all_conversations',
            lambda uid, include_discarded=True, include_recordings=True: (
                row
                for row in iter_rows
                if conversations_db.is_visible_conversation(
                    row, include_discarded=include_discarded, include_recordings=include_recordings
                )
            ),
        )
        return db

    return _configure


def test_surface_6_and_7_retrieval_and_dsar_export_exclude_quarantined_and_source_recordings(export_env):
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
        dsar=dsar_export._export_chunks,
    )[path]
    body = ''.join(read('owner-synth'))
    result = json.loads(body)
    assert result['conversations'][0]['transcript_segments'] == ordinary['transcript_segments']
    assert result.get('export_complete', True) == (case in ('clean', 'partial', 'full'))
    if case == 'clean':
        assert result['conversations'][1]['transcript_segments'] == row['transcript_segments']
        assert 'recording_redactions' not in result
        return
    assert 'erased' not in body and 'overlapping' not in body and 'unfiltered-attachment' not in body
    assert ('surviving sentence' in body) == (case in ('partial', 'pending'))
    assert result['recording_redactions']['applied']
    assert len(row['transcript_segments']) == 3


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
@pytest.mark.parametrize('case', ['interval deleted', 'conversation deleted'])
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
    export_env(start - timedelta(days=1), {}, [whole, cut])
    stored: dict[str, list[dict]] = {}
    for cid, words in (('cut', 'erased sentence'), ('whole', 'intact sentence')):
        for name, row in _rows_about(cid, words).items():
            stored.setdefault(name, []).append(row)
        stored['review_proposals'].append(_candidate_row(cid, words))
        stored['review_changes'].append(_memory_row(cid, words))
    stored['open_loops'].append(_loop('whole', 'intact sentence', then='erased sentence'))
    # A quote that names no conversation cannot be shown to be safe; a row with neither is not speech.
    stored['review_answers'] += [{'item': {'quote': 'erased sentence'}}, {'item': {'title': 'plain answer'}}]
    monkeypatch.setattr(data_export, '_iter_user_subcollection', lambda uid, name: iter(stored.get(name, ())))

    def children(uid, parent, wanted, found, parent_ids=None):
        if parent == 'conversations':
            for cid, words in (('cut', 'erased sentence'), ('whole', 'intact sentence')):
                if cid in parent_ids:
                    yield 'deepgram_streaming', {'id': 'raw', 'conversation_id': cid, 'text': words}

    monkeypatch.setattr(data_export, '_iter_user_child_collections', children)
    read = dict(
        app=data_export.iter_user_data_export,
        stream=data_export.iter_user_data_export_streaming,
        dsar=dsar_export._export_chunks,
    )[path]
    body = ''.join(read('owner-synth'))
    result = json.loads(body)

    assert 'erased' not in body
    assert ('surviving sentence' in body) == (case == 'interval deleted')
    assert ('recording_redactions' in result) == (case == 'interval deleted')
    assert 'export_manifest' in result
    for name in _rows_about('whole', 'intact sentence'):
        assert 'intact sentence' in json.dumps(result['other_data'][name]), name
    assert len(result['other_data']['open_loops']) == 2
    assert len(result['other_data']['review_proposals']) == len(result['other_data']['review_changes']) == 2
    assert {'item': {'title': 'plain answer'}} in result['other_data']['review_answers']
    assert [row['text'] for row in result['nested_records']] == ['intact sentence']
