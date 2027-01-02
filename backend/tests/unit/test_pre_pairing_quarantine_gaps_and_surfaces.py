"""Regression tests for pre-pairing quarantine Gaps 2 & 3, daily summaries, search, share links, and processing."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from database import conversations as conversations_db
from database import daily_summaries as daily_summaries_db
from database import device_pairing_state as device_pairing_state_db
from database import redis_db
from models.conversation import Conversation
from models.conversation_enums import ConversationStatus
from models.pre_pairing_quarantine import QUARANTINE_FIELD, QUARANTINE_REASON, hash_device_key
from models.structured import Structured
from routers import screen_frames as screen_frames_router
from utils.agent_capabilities import reads as agent_reads
from utils.conversations import pre_pairing_quarantine, process_conversation, search as conv_search
from utils.other import notifications as notifications_mod, recap_window


class _Snap:
    def __init__(self, doc_id: str, data: dict | None, path: str | None = None):
        self.id = doc_id
        self._data = dict(data) if data is not None else None
        self.exists = data is not None
        self.reference = SimpleNamespace(path=path or f'doc/{doc_id}', id=doc_id)

    def to_dict(self):
        return dict(self._data) if self._data is not None else None


class _FakeTx:
    def __init__(self):
        self._read_only = False
        self._max_attempts = 1
        self._id = b'fake-tx'
        self.in_progress = True

    def _begin(self, retry_id=None):
        self.in_progress = True

    def _commit(self):
        self.in_progress = False
        return []

    def _rollback(self):
        self.in_progress = False

    def _clean_up(self):
        self.in_progress = False

    def update(self, doc_ref, updates):
        doc_ref.update(updates)

    def set(self, doc_ref, data, merge=False):
        doc_ref.set(data, merge=merge)


class _DocRef:
    def __init__(
        self,
        store: dict[str, dict],
        doc_id: str,
        subcollections: dict[str, dict[str, dict]] | None = None,
        path: str | None = None,
    ):
        self._store = store
        self.id = doc_id
        self.path = path or f'doc/{doc_id}'
        self._subcollections = subcollections if subcollections is not None else {}

    def collection(self, name: str):
        return _CollRef(self._subcollections.setdefault(name, {}), name=name, prefix=f'{self.path}/{name}')

    def get(self, transaction=None, field_paths=None, timeout=None, retry=None):
        return _Snap(self.id, self._store.get(self.id), path=self.path)

    def set(self, data: dict, merge: bool = False):
        if merge and self.id in self._store:
            self._store[self.id] = {**self._store[self.id], **data}
        else:
            self._store[self.id] = dict(data)

    def update(self, updates: dict):
        self._store.setdefault(self.id, {}).update(updates)


class _CollRef:
    def __init__(
        self,
        store: dict[str, dict],
        name: str,
        filters: list[tuple[str, str, object]] | None = None,
        prefix: str | None = None,
    ):
        self._store = store
        self.id = name
        self._prefix = prefix or name
        self._limit: int | None = None
        self._filters = list(filters or [])

    def document(self, doc_id: str):
        return _DocRef(self._store, doc_id, path=f'{self._prefix}/{doc_id}')

    def where(self, *args, filter=None, **kwargs):
        new_filters = list(self._filters)
        if filter is not None and getattr(filter, 'op_string', None) == '==':
            new_filters.append((filter.field_path, '==', filter.value))
        clone = _CollRef(self._store, self.id, new_filters, prefix=self._prefix)
        clone._limit = self._limit
        return clone

    def select(self, *args, **kwargs):
        return self

    def order_by(self, *args, **kwargs):
        return self

    def limit(self, n: int):
        clone = _CollRef(self._store, self.id, self._filters, prefix=self._prefix)
        clone._limit = n
        return clone

    def offset(self, n: int):
        return self

    def stream(self, transaction=None):
        items = []
        for doc_id, data in self._store.items():
            if all(data.get(field) == value for field, _op, value in self._filters):
                items.append((doc_id, data))
        if self._limit is not None:
            items = items[: self._limit]
        return [_Snap(doc_id, data, path=f'{self._prefix}/{doc_id}') for doc_id, data in items]


class _FakeDb:
    def __init__(self, users: dict[str, dict] | None = None, subs: dict[str, dict[str, dict[str, dict]]] | None = None):
        self.users = dict(users or {})
        self.subs = subs or {}
        self.conv_scans = 0
        self.tx_count = 0

    def collection(self, name: str):
        outer = self
        if name != 'users':
            return _CollRef({}, name, prefix=name)

        class _Users:
            def document(self, uid: str):
                user_subs = outer.subs.setdefault(uid, {})

                class _UserDoc(_DocRef):
                    def collection(self, sub_name: str):
                        if sub_name == 'conversations':
                            outer.conv_scans += 1
                        return _CollRef(
                            user_subs.setdefault(sub_name, {}),
                            sub_name,
                            prefix=f'users/{uid}/{sub_name}',
                        )

                return _UserDoc(outer.users, uid, user_subs, path=f'users/{uid}')

        return _Users()

    def transaction(self):
        self.tx_count += 1
        return _FakeTx()

    def get_all(self, refs, field_paths=None):
        return [ref.get() for ref in refs]


def test_device_pairing_state_first_time_buyer_vs_existing_user():
    created_at = datetime(2026, 12, 10, 8, 0, tzinfo=timezone.utc)
    seen_now = datetime(2026, 12, 16, 10, 0, tzinfo=timezone.utc)
    raw_mac = 'AA:BB:CC:DD:EE:FF'

    # 1. User with only untrusted captures is treated as first-time buyer and stamped once.
    db_untrusted_only = _FakeDb(
        users={'owner-synth': {'created_at': created_at}},
        subs={'owner-synth': {'conversations': {'bss_1': {'capture_time_trust': 'untrusted'}}}},
    )
    res1 = device_pairing_state_db.get_or_update_device_pairing_state(
        'owner-synth', raw_mac, mark_paired=False, now=seen_now, firestore_client=db_untrusted_only
    )
    assert res1['is_first_time_buyer'] is True
    assert res1['first_pairing_seen_at'] == seen_now.isoformat()
    assert res1['previously_paired'] is False
    assert 'paired_pendants' not in db_untrusted_only.users['owner-synth']
    assert db_untrusted_only.conv_scans == 1

    # Re-reading uses first_pairing_seen_at with 0 conversation scans and 0 transactions.
    tx_before = db_untrusted_only.tx_count
    res2 = device_pairing_state_db.get_or_update_device_pairing_state(
        'owner-synth', raw_mac, mark_paired=False, firestore_client=db_untrusted_only
    )
    assert res2 == res1
    assert db_untrusted_only.conv_scans == 1
    assert db_untrusted_only.tx_count == tx_before

    # 2. Existing pre-Dec-16 user with non-untrusted conversation -> is_first_time_buyer=False, no stamp!
    db_existing = _FakeDb(
        users={'owner-synth': {'created_at': created_at}},
        subs={'owner-synth': {'conversations': {'conv_old': {'title': 'Old conversation'}}}},
    )
    res_existing = device_pairing_state_db.get_or_update_device_pairing_state(
        'owner-synth', raw_mac, mark_paired=False, now=seen_now, firestore_client=db_existing
    )
    assert res_existing['is_first_time_buyer'] is False
    assert res_existing['first_pairing_seen_at'] is None
    assert 'first_pairing_seen_at' not in db_existing.users['owner-synth']

    # 3. Already-paired user skips conversation scan completely (0 extra reads).
    paired_db = _FakeDb(
        users={
            'owner-synth': {
                'created_at': created_at,
                'first_device_paired_at': seen_now,
                'paired_pendants': {hash_device_key(raw_mac): {'first_paired_at': seen_now}},
            }
        }
    )
    res_paired = device_pairing_state_db.get_or_update_device_pairing_state(
        'owner-synth', raw_mac, mark_paired=False, firestore_client=paired_db
    )
    assert res_paired['previously_paired'] is True
    assert res_paired['is_first_time_buyer'] is False
    assert paired_db.conv_scans == 0


def test_resolve_pairing_anchor_precedence_and_should_quarantine_untrusted_conversation():
    created_at = datetime(2026, 12, 1, 0, 0, tzinfo=timezone.utc)
    seen_at = datetime(2026, 12, 14, 12, 0, tzinfo=timezone.utc)
    earliest_at = datetime(2026, 12, 15, 12, 0, tzinfo=timezone.utc)
    device_paired = datetime(2026, 12, 16, 12, 0, tzinfo=timezone.utc)
    dev = 'AA:BB:CC:DD:EE:FF'

    # Precedence (3) first_pairing_seen_at beats (4) created_at
    db_seen = _FakeDb(users={'owner-synth': {'created_at': created_at, 'first_pairing_seen_at': seen_at}})
    assert (
        pre_pairing_quarantine.resolve_pairing_anchor('owner-synth', device_key=dev, firestore_client=db_seen)
        == seen_at
    )

    # Precedence (1) device-specific beats (2) earliest and (3) first_pairing_seen_at
    db_full = _FakeDb(
        users={
            'owner-synth': {
                'created_at': created_at,
                'first_pairing_seen_at': seen_at,
                'first_device_paired_at': earliest_at,
                'paired_pendants': {
                    hash_device_key('11:22:33:44:55:66'): {'first_paired_at': earliest_at},
                    hash_device_key(dev): {'first_paired_at': device_paired},
                },
            }
        }
    )
    assert (
        pre_pairing_quarantine.resolve_pairing_anchor('owner-synth', device_key=dev, firestore_client=db_full)
        == device_paired
    )

    # should_quarantine_untrusted_conversation handles non-V3 untrusted rows cleanly
    pre_row = {
        'id': 'bss_1',
        'capture_time_trust': 'untrusted',
        'started_at': seen_at - timedelta(hours=1),
        'finished_at': seen_at - timedelta(minutes=59),
    }
    assert pre_pairing_quarantine.should_quarantine_untrusted_conversation(pre_row, seen_at) is True
    assert (
        pre_pairing_quarantine.should_quarantine_untrusted_conversation({**pre_row, 'manual_end': True}, seen_at)
        is False
    )
    assert (
        pre_pairing_quarantine.should_quarantine_untrusted_conversation({**pre_row, 'v3_derived': True}, seen_at)
        is False
    )
    assert (
        pre_pairing_quarantine.should_quarantine_untrusted_conversation(
            {**pre_row, 'started_at': seen_at - timedelta(minutes=10), 'finished_at': seen_at - timedelta(minutes=5)},
            seen_at,
        )
        is False
    )


def test_daily_summaries_database_and_recap_inputs_exclude_quarantined_and_hidden(monkeypatch):
    q_summary = {'id': 'ds-q', 'date': '2026-12-16', QUARANTINE_FIELD: True}
    hidden_summary = {'id': 'ds-h', 'date': '2026-12-15', 'hidden': True}
    ok_summary = {'id': 'ds-ok', 'date': '2026-12-15', 'headline': 'Normal day'}
    db = _FakeDb(
        subs={'owner-synth': {'daily_summaries': {'ds-q': q_summary, 'ds-h': hidden_summary, 'ds-ok': ok_summary}}}
    )
    monkeypatch.setattr(daily_summaries_db, 'db', db)

    assert daily_summaries_db.get_daily_summary('owner-synth', 'ds-q') is None
    assert daily_summaries_db.get_daily_summary('owner-synth', 'ds-h') is None
    assert daily_summaries_db.get_daily_summary('owner-synth', 'ds-ok')['id'] == 'ds-ok'
    assert daily_summaries_db.get_daily_summary_by_date('owner-synth', '2026-12-16') is None
    assert daily_summaries_db.get_daily_summary_by_date('owner-synth', '2026-12-15')['id'] == 'ds-ok'
    assert [row['id'] for row in daily_summaries_db.get_daily_summaries('owner-synth')] == ['ds-ok']

    # Both recap windows exclude quarantined conversations before generation.
    now = datetime(2026, 12, 16, 12, 0, tzinfo=timezone.utc)
    q_conv = {'id': 'bss-q', QUARANTINE_FIELD: True, 'started_at': now - timedelta(hours=3)}
    ok_conv = {'id': 'conv-ok', 'started_at': now - timedelta(hours=2)}
    monkeypatch.setattr(recap_window.conversations_db, 'get_conversations', lambda *a, **k: [q_conv, ok_conv])
    monkeypatch.setattr(recap_window.conversations_db, 'get_conversations_by_id', lambda *a, **k: [q_conv, ok_conv])
    monkeypatch.setattr(recap_window, 'app_cards', lambda _uid, rows: rows)
    rows = recap_window.read_started_between('owner-synth', now - timedelta(days=1), now)
    assert [r['id'] for r in rows] == ['conv-ok']

    monkeypatch.setattr(notifications_mod, 'account_deletion_blocks_user_work', lambda uid: False)
    monkeypatch.setattr(notifications_mod.conversations_db, 'get_conversations', lambda *a, **kw: [q_conv])
    monkeypatch.setattr(notifications_mod, 'generated_compute_allowed', lambda uid, feature: True)
    monkeypatch.setattr(notifications_mod, 'try_acquire_daily_summary_lock', lambda uid, d: True)
    monkeypatch.setattr(notifications_mod, 'release_daily_summary_lock', lambda uid, d: None)
    result, notify, err = notifications_mod._generate_and_store_daily_summary(
        'owner-synth', '2026-12-16', now - timedelta(days=1), now
    )
    assert result is None and notify is False
    assert err == notifications_mod._DECLINE_NO_CONVERSATIONS


def test_search_shared_preview_and_process_exclude_quarantined(monkeypatch):
    class _Docs:
        def search(self, params):
            return {
                'hits': [
                    {
                        'document': {
                            'id': 'q1',
                            QUARANTINE_FIELD: True,
                            'created_at': 1700000000,
                            'started_at': 1700000000,
                            'finished_at': 1700000060,
                        }
                    },
                    {
                        'document': {
                            'id': 'q2',
                            'home_hidden_reason': QUARANTINE_REASON,
                            'created_at': 1700000000,
                            'started_at': 1700000000,
                            'finished_at': 1700000060,
                        }
                    },
                    {
                        'document': {
                            'id': 'ok1',
                            'created_at': 1700000100,
                            'started_at': 1700000100,
                            'finished_at': 1700000160,
                        }
                    },
                ],
                'found': 3,
            }

    fake_client = SimpleNamespace(collections={'conversations': SimpleNamespace(documents=_Docs())})
    monkeypatch.setattr(conv_search, 'client', fake_client)
    monkeypatch.setattr(
        conv_search.conversations_db,
        'get_conversations_by_id_without_photos',
        lambda uid, ids, **kwargs: [{'id': cid} for cid in ids],
    )
    res = conv_search.search_conversations('owner-synth', 'hello')
    assert [m['id'] for m in res['items']] == ['ok1']

    speaker_rows = [
        {'id': 'q-spk', QUARANTINE_FIELD: True, 'transcript_segments': [{'person_id': 'p1'}]},
        {'id': 'ok-spk', 'transcript_segments': [{'person_id': 'p1'}]},
    ]
    browsed = conv_search.browse_conversations_by_speaker(speaker_rows, 'p1', page=1, per_page=10)
    assert [r['id'] for r in browsed['items']] == ['ok-spk']

    q_shared = {
        'id': 'q-share',
        'visibility': 'shared',
        'is_locked': False,
        QUARANTINE_FIELD: True,
        'home_hidden_reason': QUARANTINE_REASON,
    }
    db_share = _FakeDb(subs={'owner-synth': {'conversations': {'q-share': q_shared}}})
    assert (
        conversations_db.get_public_shared_conversation_bounded('owner-synth', 'q-share', firestore_client=db_share)
        is None
    )

    monkeypatch.setattr(redis_db, 'get_conversation_uid', lambda cid: 'owner-synth')
    monkeypatch.setattr(screen_frames_router, 'account_deletion_blocks_user_work', lambda uid: False)
    monkeypatch.setattr(screen_frames_router, 'read_product_conversation', lambda fn, uid, cid: q_shared)
    assert screen_frames_router.get_shared_conversation_screenshots('q-share') == screen_frames_router.EMPTY_FRAME_SET

    assert 'pre_pairing_quarantined' in agent_reads._CONVERSATION_PREVIEW_FIELDS
    assert 'home_hidden_reason' in agent_reads._CONVERSATION_PREVIEW_FIELDS
    monkeypatch.setattr(
        agent_reads,
        'read_product_conversation',
        lambda fn, uid, key, **kw: {**q_shared, 'structured': {'title': 'T'}},
    )
    assert agent_reads.preview_record('owner-synth', 'conversations/q-share') is None

    dispositions: list = []
    conv_obj = Conversation(
        id='q-proc',
        created_at=datetime(2026, 12, 16, 10, 0, tzinfo=timezone.utc),
        started_at=datetime(2026, 12, 16, 10, 0, tzinfo=timezone.utc),
        finished_at=datetime(2026, 12, 16, 10, 5, tzinfo=timezone.utc),
        home_hidden_reason=QUARANTINE_REASON,
        status=ConversationStatus.completed,
        structured=Structured(title='T', overview='O'),
    )
    out = process_conversation.process_conversation(
        'owner-synth',
        'en',
        conv_obj,
        derived_effects_disposition_observer=dispositions.append,
    )
    assert out.id == 'q-proc'
    assert dispositions == [process_conversation.DerivedEffectsDisposition.TERMINAL_NO_DERIVED_EFFECTS]
    assert process_conversation.update_goal_progress('owner-synth', conv_obj) is True
