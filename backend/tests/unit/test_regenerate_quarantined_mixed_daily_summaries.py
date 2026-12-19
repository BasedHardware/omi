"""Unit tests for get_day_recording_count/get_summaries_count quarantine exclusion and mixed daily summary regeneration."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock

from google.api_core.exceptions import FailedPrecondition

import database.daily_summaries as daily_summaries_db
from models.conversation import Conversation, Structured
from models.pre_pairing_quarantine import QUARANTINE_FIELD, QUARANTINE_HOLD_FIELD, QUARANTINE_REASON
from models.transcript_segment import TranscriptSegment
from scripts import regenerate_quarantined_mixed_daily_summaries as regen


class _FakeSnap:
    def __init__(self, doc_id: str, data: dict | None):
        self.id = doc_id
        self._data = dict(data) if data is not None else None
        self.exists = data is not None

    def to_dict(self):
        return dict(self._data) if self._data is not None else None


class _FakeDocRef:
    def __init__(self, store: dict, doc_id: str):
        self._store = store
        self._id = doc_id

    def get(self, field_paths=None):
        return _FakeSnap(self._id, self._store.get(self._id))

    def set(self, data: dict):
        self._store[self._id] = dict(data)

    def update(self, updates: dict):
        if self._id not in self._store:
            raise KeyError(self._id)
        self._store[self._id].update(updates)


class _FakeCollection:
    def __init__(self, store: dict):
        self._store = store
        self._filters: list = []

    def document(self, doc_id: str):
        return _FakeDocRef(self._store, doc_id)

    def where(self, *args, filter=None, **kwargs):
        nxt = _FakeCollection(self._store)
        nxt._filters = [*self._filters, filter]
        return nxt

    def select(self, fields):
        return self

    def limit(self, n):
        return self

    def stream(self):
        out = []
        for doc_id, data in self._store.items():
            ok = True
            for flt in self._filters:
                val = data.get(flt.field_path)
                if flt.op_string == '==' and val != flt.value:
                    ok = False
                elif flt.op_string == '>=' and (val is None or val < flt.value):
                    ok = False
                elif flt.op_string == '<=' and (val is None or val > flt.value):
                    ok = False
            if ok:
                out.append(_FakeSnap(doc_id, data))
        return iter(out)

    def count(self):
        rows = list(self.stream())
        agg = MagicMock()
        agg.get.return_value = [[SimpleNamespace(value=len(rows))]]
        return agg


class _FakeUserDoc:
    def __init__(self, subcollections: dict, user_doc: dict | None = None):
        self._subs = subcollections
        self._user_doc = user_doc

    def get(self, field_paths=None):
        return _FakeSnap('u', self._user_doc)

    def collection(self, name: str):
        return _FakeCollection(self._subs.setdefault(name, {}))


class _FakeClient:
    def __init__(self, users: dict, legal_holds: dict | None = None):
        self._users = users
        self._legal_holds = legal_holds or {}

    def collection(self, name: str):
        if name == 'legal_holds':
            return _FakeCollection(self._legal_holds)
        if name == 'users':
            outer = MagicMock()
            outer.document.side_effect = lambda uid: _FakeUserDoc(
                self._users.setdefault(uid, {}).setdefault('subs', {}),
                self._users.setdefault(uid, {}).get('doc', {}),
            )
            return outer
        raise KeyError(name)


def test_get_day_recording_count_excludes_quarantined_indexed_and_fallback(monkeypatch):
    start = datetime(2026, 12, 18, 0, 0, tzinfo=timezone.utc)
    end = datetime(2026, 12, 18, 23, 59, tzinfo=timezone.utc)
    convs = {
        'real-1': {'started_at': start + timedelta(hours=2), 'discarded': False, 'recording': False},
        'real-rec': {'started_at': start + timedelta(hours=3), 'discarded': False, 'recording': True},
        'quar-1': {
            'started_at': start + timedelta(hours=4),
            'discarded': False,
            'recording': False,
            QUARANTINE_FIELD: True,
        },
        'quar-outside': {
            'started_at': start - timedelta(hours=5),
            'discarded': False,
            'recording': False,
            QUARANTINE_FIELD: True,
        },
        'quar-discarded': {
            'started_at': start + timedelta(hours=5),
            'discarded': True,
            'recording': False,
            QUARANTINE_FIELD: True,
        },
    }
    client = _FakeClient({'user-a': {'subs': {'conversations': convs}}})
    assert daily_summaries_db.get_day_recording_count('user-a', start, end, firestore_client=client) == 1

    # Also verify FailedPrecondition fallback scan path excludes quarantined rows.
    class _FailingCountQuery:
        def count(self):
            raise FailedPrecondition('index missing')

    monkeypatch.setattr(
        daily_summaries_db,
        'MCP_DAILY_RECORDINGS_QUERY',
        SimpleNamespace(build=lambda *a, **k: _FailingCountQuery()),
    )
    assert daily_summaries_db.get_day_recording_count('user-a', start, end, firestore_client=client) == 1


def test_get_summaries_count_excludes_hidden_and_quarantined(monkeypatch):
    summaries = {
        'ds-visible': {'date': '2026-12-18'},
        'ds-quar': {'date': '2026-12-17', QUARANTINE_FIELD: True, 'hidden': True},
        'ds-hidden': {'date': '2026-12-16', 'hidden': True},
    }
    client = _FakeClient({'user-a': {'subs': {'daily_summaries': summaries}}})
    monkeypatch.setattr(daily_summaries_db, 'db', client)
    assert daily_summaries_db.get_summaries_count('user-a') == 1


def _sample_buyer_conv(cid: str, ts: datetime) -> Conversation:
    return Conversation(
        id=cid,
        created_at=ts,
        started_at=ts,
        finished_at=ts + timedelta(minutes=10),
        structured=Structured(title='Buyer chat', overview='Real buyer summary overview'),
        transcript_segments=[
            TranscriptSegment(text='Hello from buyer', speaker='SPEAKER_00', is_user=True, start=0.0, end=2.0)
        ],
        discarded=False,
    )


def test_regenerate_mixed_daily_summaries_archives_preserves_metadata_and_handles_fallback_and_hold(monkeypatch):
    now = datetime(2026, 12, 19, 10, 30, tzinfo=timezone.utc)
    ws = datetime(2026, 12, 18, 5, 0, tzinfo=timezone.utc)
    we = datetime(2026, 12, 19, 3, 17, tzinfo=timezone.utc)
    orig_created = datetime(2026, 12, 19, 3, 17, 22, tzinfo=timezone.utc)

    users_state = {
        'user-regen': {
            'doc': {},
            'subs': {
                'daily_summaries': {
                    'sum-1': {
                        'id': 'sum-1',
                        'date': '2026-12-18',
                        'created_at': orig_created,
                        'visibility': 'private',
                        'notification_delivery_completed': True,
                        'window_start': ws.isoformat(),
                        'window_end': we.isoformat(),
                        'window_basis': 'since_previous_recap',
                        'carry_conversation_ids': ['bss_quar', 'buyer-1'],
                        'covers_until': we.isoformat(),
                        'headline': 'Old mixed headline',
                    }
                }
            },
        },
        'user-empty': {
            'doc': {},
            'subs': {
                'daily_summaries': {
                    'sum-empty': {
                        'id': 'sum-empty',
                        'date': '2026-12-18',
                        'created_at': orig_created,
                        'visibility': 'shared',
                        'notification_delivery_completed': True,
                        'window_start': ws.isoformat(),
                        'window_end': we.isoformat(),
                        'window_basis': 'since_previous_recap',
                        'carry_conversation_ids': ['bss_only'],
                        'covers_until': we.isoformat(),
                        'headline': 'Only factory audio',
                    }
                }
            },
        },
        'user-held': {
            'doc': {},
            'subs': {'daily_summaries': {'sum-held': {'id': 'sum-held', 'date': '2026-12-18'}}},
        },
    }
    client = _FakeClient(users_state, legal_holds={'user-held': {'active': True}})

    buyer_row = _sample_buyer_conv('buyer-1', ws + timedelta(hours=2)).model_dump()
    quar_row = {
        'id': 'bss_quar',
        'started_at': ws + timedelta(hours=1),
        QUARANTINE_FIELD: True,
        'home_hidden_reason': QUARANTINE_REASON,
    }

    monkeypatch.setattr(
        regen.recap_window,
        'regenerate_inputs',
        lambda uid, summary: (ws, we, [quar_row, buyer_row] if uid == 'user-regen' else [quar_row]),
    )
    monkeypatch.setattr(
        regen.conversations_db,
        'get_conversations_by_id',
        lambda uid, ids: [quar_row] if 'bss_quar' in ids else [],
    )
    monkeypatch.setattr(regen, 'memories_learned_payload', lambda *a, **k: [])
    monkeypatch.setattr(regen, 'exclude_from_derived', lambda *a, **k: False)
    monkeypatch.setattr(regen.notifications_util, 'bound_daily_summary_conversations', lambda uid, d, convs: convs)
    monkeypatch.setattr(regen, 'require_daily_summary', lambda data, **k: data)

    updated_docs = {}
    monkeypatch.setattr(
        regen.daily_summaries_db,
        'update_daily_summary',
        lambda uid, sid, data: updated_docs.__setitem__((uid, sid), dict(data)),
    )

    quota_calls = []
    monkeypatch.setattr(regen.ext_llm, 'require_generated_compute', lambda *a, **k: quota_calls.append((a, k)))

    def fake_generator(uid, convs, date_str, start_utc, end_utc, memories_learned=None):
        # Verify quota check is bypassed inside generator execution!
        regen.ext_llm.require_generated_compute(uid, 'daily_summary')
        assert [c.id for c in convs] == ['buyer-1']
        return {
            'id': 'fresh-uuid',
            'date': date_str,
            'headline': 'Clean buyer-only headline',
            'overview': 'Clean buyer-only overview',
            'stats': {'total_conversations': 1},
        }

    targets = [
        {'uid': 'user-regen', 'summary_id': 'sum-1', 'date': '2026-12-18'},
        {'uid': 'user-empty', 'summary_id': 'sum-empty', 'date': '2026-12-18'},
        {'uid': 'user-held', 'summary_id': 'sum-held', 'date': '2026-12-18'},
    ]

    # Dry run makes zero writes
    dry = regen.regenerate_mixed_daily_summaries(targets, client=client, apply=False, now=now, generator=fake_generator)
    assert dry['regenerated_count'] == 1
    assert dry['hidden_fallback_count'] == 1
    assert dry['legal_hold_skipped'] == 1
    assert dry['visibility_shared_count'] == 1
    assert dry['archived_count'] == 0
    assert updated_docs == {}

    # Apply archives verbatim first, regenerates user-regen with preserved metadata, hides user-empty, skips user-held
    applied = regen.regenerate_mixed_daily_summaries(
        targets, client=client, apply=True, now=now, generator=fake_generator
    )
    assert applied['errors_count'] == 0
    assert applied['regenerated_count'] == 1
    assert applied['hidden_fallback_count'] == 1
    assert applied['legal_hold_skipped'] == 1
    assert applied['archived_count'] == 2
    assert quota_calls == []  # Quota check bypassed!

    # Archive preserved verbatim under users/{uid}/pre_pairing_quarantine_archives/{summary_id}
    arc_regen = users_state['user-regen']['subs'][regen.ARCHIVE_SUBCOLLECTION]['sum-1']
    assert arc_regen[QUARANTINE_HOLD_FIELD] is True
    assert arc_regen['original_document']['headline'] == 'Old mixed headline'

    # Updated doc preserved id, created_at, visibility, notification_delivery_completed, and cleaned carry IDs
    upd = updated_docs[('user-regen', 'sum-1')]
    assert upd['id'] == 'sum-1'
    assert upd['created_at'] == orig_created
    assert upd['visibility'] == 'private'
    assert upd['notification_delivery_completed'] is True
    assert upd['carry_conversation_ids'] == ['buyer-1']

    # Zero-remaining fallback non-destructively stamped instead of deleted
    empty_doc = users_state['user-empty']['subs']['daily_summaries']['sum-empty']
    assert empty_doc[QUARANTINE_FIELD] is True
    assert empty_doc[QUARANTINE_HOLD_FIELD] is True
    assert empty_doc['hidden'] is True
    assert empty_doc['home_hidden_reason'] == QUARANTINE_REASON
    assert 'sum-empty' in users_state['user-empty']['subs'][regen.ARCHIVE_SUBCOLLECTION]

    # Legal-held account completely untouched
    assert regen.ARCHIVE_SUBCOLLECTION not in users_state['user-held']['subs']
