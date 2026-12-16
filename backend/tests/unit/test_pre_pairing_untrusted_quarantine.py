"""Tests for V3 untrusted capture-time provenance, pre-pairing quarantine, and device pairing state."""

from __future__ import annotations

import asyncio
import json
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

import pytest
from fastapi import HTTPException

from database import conversations as conversations_db
from database import conversations_v3, device_pairing_state as device_pairing_state_db
from database import home_visibility_index, notifications as notifications_db, summary_ready_push as summary_push_db
from database import user_data_deletion
from models.conversation import Conversation, project_shared_conversation
from models.pre_pairing_quarantine import (
    QUARANTINE_EXPIRES_FIELD,
    QUARANTINE_FIELD,
    QUARANTINE_REASON,
    RETENTION_DAYS,
    hash_device_key,
    is_pre_pairing_quarantined,
)
from models.recorded_span import RecordedClock
from routers import conversations as conversations_router
from routers import sync as sync_router, users as users_router
from services.users import data_export
from utils.conversations import (
    admission,
    historical_summary,
    layer as conversation_layer,
    pre_pairing_quarantine,
    process_conversation,
)
from utils.conversations import recorded_time, relevance_content, typesense_index
from utils.conversations.v3 import (
    end_record,
    memory as v3_memory,
    planner,
    policy,
    silent_finish,
    summary as v3_summary,
)
from utils.conversations.v3 import visibility
from utils import review_projection


class _Snap:
    def __init__(self, doc_id: str, data: dict | None):
        self.id = doc_id
        self._data = dict(data) if data is not None else None
        self.exists = data is not None
        self.reference = MagicMock()
        self.reference.id = doc_id
        self.reference.path = f'users/owner-synth/conversations/{doc_id}'
        self.update_time = datetime(2026, 12, 16, 12, 0, tzinfo=timezone.utc)

    def to_dict(self):
        return dict(self._data) if self._data is not None else None


class _FakeTx:
    def __init__(self):
        self.writes = 0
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
        self.writes += 1
        doc_ref.update(updates)

    def set(self, doc_ref, data, merge=False):
        self.writes += 1
        doc_ref.set(data, merge=merge)


class _DocRef:
    def __init__(self, store: dict[str, dict], doc_id: str, subcollections: dict[str, dict[str, dict]] | None = None):
        self._store = store
        self.id = doc_id
        self._subcollections = subcollections if subcollections is not None else {}

    def collection(self, name: str):
        return _CollRef(self._subcollections.setdefault(name, {}), name=name)

    def collections(self):
        return [self.collection(name) for name in list(self._subcollections)]

    def get(self, transaction=None, field_paths=None, timeout=None, retry=None):
        return _Snap(self.id, self._store.get(self.id))

    def set(self, data: dict, merge: bool = False):
        if merge and self.id in self._store:
            merged = dict(self._store[self.id])
            for k, v in data.items():
                if isinstance(v, dict) and isinstance(merged.get(k), dict):
                    merged[k] = {**merged[k], **v}
                else:
                    merged[k] = v
            self._store[self.id] = merged
        else:
            self._store[self.id] = dict(data)

    def update(self, updates: dict):
        if self.id not in self._store:
            self._store[self.id] = {}
        self._store[self.id] = {**self._store[self.id], **updates}

    def delete(self):
        self._store.pop(self.id, None)


class _CollRef:
    def __init__(self, store: dict[str, dict], name: str = 'conversations'):
        self._store = store
        self.id = name

    def document(self, doc_id: str):
        return _DocRef(self._store, doc_id)

    def where(self, *args, **kwargs):
        return self

    def select(self, *args, **kwargs):
        return self

    def order_by(self, *args, **kwargs):
        return self

    def limit(self, *args, **kwargs):
        return self

    def list_documents(self):
        return iter([self.document(k) for k in list(self._store)])

    def stream(self, transaction=None):
        return [_Snap(doc_id, data) for doc_id, data in list(self._store.items())]


class _UserDocRef(_DocRef):
    def __init__(self, user_store: dict[str, dict], subcollections: dict[str, dict[str, dict]], uid: str):
        super().__init__(user_store, uid)
        self._subcollections = subcollections

    def collection(self, name: str):
        return _CollRef(self._subcollections.setdefault(name, {}), name=name)

    def collections(self):
        return [self.collection(name) for name in list(self._subcollections)]


class _FakeFirestore:
    def __init__(self, users: dict[str, dict] | None = None, conversations: dict[str, dict] | None = None):
        self.users = dict(users or {})
        self.subcollections: dict[str, dict[str, dict[str, dict]]] = {}
        if conversations is not None:
            self.subcollections['owner-synth'] = {'conversations': dict(conversations)}
        self.transactions: list[_FakeTx] = []

    def collection(self, name: str):
        if name != 'users':
            return _CollRef({})
        outer = self

        class _UsersColl:
            def document(self, uid: str):
                subs = outer.subcollections.setdefault(uid, {})
                return _UserDocRef(outer.users, subs, uid)

        return _UsersColl()

    def transaction(self):
        tx = _FakeTx()
        self.transactions.append(tx)
        return tx

    def get_all(self, refs, field_paths=None):
        return [ref.get() for ref in refs]

    def batch(self):
        class _Batch:
            def delete(self, ref):
                ref.delete()

            def commit(self):
                pass

        return _Batch()


def _seg(text: str, start: float, end: float, is_user: bool = True) -> dict:
    return {'id': f's-{start}', 'text': text, 'start': start, 'end': end, 'is_user': is_user}


def _words(n: int) -> str:
    return ' '.join(['conversation'] * n)


def _recording(
    rid: str,
    started_at: datetime,
    *,
    seconds: int = 120,
    untrusted: bool = True,
    sync_clock_run: str | None = 'run-1',
    manual_end: bool = False,
    text: str | None = None,
) -> dict:
    finished_at = started_at + timedelta(seconds=seconds)
    words = text if text is not None else _words(170)
    row = {
        'id': rid,
        'recording': True,
        'created_at': started_at,
        'started_at': started_at,
        'finished_at': finished_at,
        'status': 'completed',
        'source': 'omi',
        'language': 'en',
        'transcript_segments': [_seg(words, 0.0, float(seconds))],
    }
    if untrusted:
        row['capture_time_trust'] = 'untrusted'
    if sync_clock_run is not None:
        row['sync_clock_run'] = sync_clock_run
    if manual_end:
        row['manual_end'] = True
        row['v3_manual_end'] = True
    return row


def _window_for(recordings: list[dict], *, finished: bool = True, manual_end: bool = False) -> dict:
    lines = []
    for rec in recordings:
        for seg in rec['transcript_segments']:
            lines.append(
                {
                    'conversation_id': rec['id'],
                    'start': rec['started_at'] + timedelta(seconds=float(seg['start'])),
                    'end': rec['started_at'] + timedelta(seconds=float(seg['end'])),
                    'segment': seg,
                    'manual_end': manual_end,
                }
            )
    return {
        'title': 'Synced Talk',
        'line': 'A discussion recovered from ring storage.',
        'emoji': '💬',
        'kind': 'conversation',
        'outline_kind': 'conversation',
        'finished': finished,
        'manual_end': manual_end,
        'lines': lines,
        'sections': [{'title': 'Summary'}],
        'people': [],
    }


# ---------------------------------------------------------------------------
# Part 1: V3 capture_time_trust / clock provenance propagation
# ---------------------------------------------------------------------------


def test_planner_propagates_untrusted_provenance_and_clears_when_merged_with_trusted():
    t0 = datetime(2026, 12, 16, 10, 0, tzinfo=timezone.utc)
    r1 = _recording('r1', t0, untrusted=True, sync_clock_run='run-a')
    r2 = _recording('r2', t0 + timedelta(minutes=3), untrusted=True, sync_clock_run='run-a')
    derived = planner.build('owner-synth', _window_for([r1, r2]), {'r1': r1, 'r2': r2})

    assert derived['capture_time_trust'] == 'untrusted'
    assert derived['clock'] == 'imported'
    assert derived['sync_clock_run'] == 'run-a'

    # Differing sync_clock_run clears sync_clock_run while keeping untrusted + imported
    r3 = _recording('r3', t0 + timedelta(minutes=5), untrusted=True, sync_clock_run='run-b')
    derived_multi = planner.build('owner-synth', _window_for([r1, r3]), {'r1': r1, 'r3': r3})
    assert derived_multi['capture_time_trust'] == 'untrusted'
    assert derived_multi['clock'] == 'imported'
    assert 'sync_clock_run' not in derived_multi

    # Merging with ANY trusted recording clears stale 'untrusted' / 'imported'
    trusted = _recording('r4', t0 + timedelta(minutes=4), untrusted=False, sync_clock_run=None)
    merged = planner.build(
        'owner-synth',
        _window_for([r1, trusted]),
        {'r1': r1, 'r4': trusted},
        existing=derived,
    )
    assert 'capture_time_trust' not in merged
    assert 'sync_clock_run' not in merged
    assert merged.get('clock') != 'imported'


def test_end_record_and_silent_finish_propagate_untrusted_provenance():
    t0 = datetime(2026, 12, 16, 10, 0, tzinfo=timezone.utc)
    silent_rec = {
        **_recording('r-silent', t0, untrusted=True, sync_clock_run='run-silent', manual_end=True),
        'transcript_segments': [],
        'v3_manual_finish_empty': True,
    }
    silent_rows = silent_finish.rows_for_sources('owner-synth', {'r-silent': silent_rec}, {}, [])
    assert len(silent_rows) == 1
    assert silent_rows[0]['capture_time_trust'] == 'untrusted'
    assert silent_rows[0]['clock'] == 'imported'
    assert silent_rows[0]['sync_clock_run'] == 'run-silent'

    live_words_rec = _recording('r-end', t0, untrusted=True, sync_clock_run='run-end', manual_end=True)
    word_entries = [
        [
            ('word', (t0 + timedelta(seconds=i)).timestamp(), (t0 + timedelta(seconds=i + 1)).timestamp())
            for i in range(10)
        ]
    ]
    end_rows = end_record.rows(
        'owner-synth',
        [{'at': t0 + timedelta(seconds=90), 'lines': word_entries, 'recording': live_words_rec}],
        [],
        {},
    )
    assert len(end_rows) == 1
    assert end_rows[0]['capture_time_trust'] == 'untrusted'
    assert end_rows[0]['clock'] == 'imported'
    assert end_rows[0]['sync_clock_run'] == 'run-end'


def test_recorded_time_write_span_forces_imported_clock_even_with_sync_content_revision():
    t0 = datetime(2026, 12, 16, 10, 0, tzinfo=timezone.utc)
    row = {
        'v3_derived': True,
        'sync_content_revision': 1,
        'capture_time_trust': 'untrusted',
        'started_at': t0,
        'finished_at': t0 + timedelta(minutes=2),
        'transcript_segments': [_seg('hello world', 0.0, 10.0)],
    }
    span = recorded_time.write_span(row)
    assert span['clock'] == RecordedClock.imported

    metadata_only = {
        'capture_time_trust': 'untrusted',
        'sync_content_revision': 1,
        'recorded_start': int(t0.timestamp()),
        'recorded_end': int((t0 + timedelta(minutes=2)).timestamp()),
        'clock': 'device',
    }
    early_span = recorded_time.write_span(metadata_only)
    assert early_span['clock'] == RecordedClock.imported


def test_v3_codec_preserves_untrusted_provenance_round_trip():
    from database import conversations_v3_row_codec as codec

    t0 = datetime(2026, 12, 16, 10, 0, tzinfo=timezone.utc)
    row = {
        'id': 'v3-conv-1',
        'uid': 'owner-synth',
        'v3_derived': True,
        'created_at': t0,
        'started_at': t0,
        'finished_at': t0 + timedelta(minutes=2),
        'sync_content_revision': 1,
        'capture_time_trust': 'untrusted',
        'sync_clock_run': 'run-1',
        'data_protection_level': 'standard',
        'transcript_segments': [_seg(_words(10), 0.0, 5.0)],
        'structured': {'title': 'T', 'overview': 'O', 'category': 'other', 'emoji': '💬'},
    }
    encoded = codec.encode_row('owner-synth', row)
    assert encoded['capture_time_trust'] == 'untrusted'
    assert encoded['clock'] == 'imported'

    decoded = codec.decode_row('owner-synth', _Snap('v3-conv-1', encoded))
    assert decoded is not None
    assert decoded['capture_time_trust'] == 'untrusted'
    assert decoded['clock'] == 'imported'


# ---------------------------------------------------------------------------
# Part 2: Pre-pairing quarantine gate & anchor resolution
# ---------------------------------------------------------------------------


def test_quarantine_anchor_zero_reads_for_trusted_and_resolution_order():
    now = datetime(2026, 12, 16, 12, 0, tzinfo=timezone.utc)
    account_created = now - timedelta(hours=2)
    account_first_pair = now - timedelta(hours=1)
    device_first_pair = now - timedelta(minutes=30)
    dev_hash = hash_device_key('AA:BB:CC:DD:EE:FF')

    db = _FakeFirestore(
        users={
            'owner-synth': {
                'created_at': account_created,
                'first_device_paired_at': account_first_pair,
                'paired_pendants': {dev_hash: {'first_paired_at': device_first_pair}},
            }
        }
    )

    # Zero Firestore reads when pass has only trusted recordings
    with patch.object(db, 'collection', wraps=db.collection) as coll_spy:
        anchor = pre_pairing_quarantine.resolve_pairing_anchor(
            'owner-synth',
            recordings={'r1': _recording('r1', now - timedelta(hours=5), untrusted=False)},
            firestore_client=db,
        )
        assert anchor is None
        coll_spy.assert_not_called()

    # 1. Per-device paired_pendants wins when device_key is present on recording
    untrusted_with_dev = {
        **_recording('r2', now - timedelta(hours=5), untrusted=True),
        'device_key': 'aa:bb:cc:dd:ee:ff',
    }
    assert (
        pre_pairing_quarantine.resolve_pairing_anchor(
            'owner-synth', recordings={'r2': untrusted_with_dev}, firestore_client=db
        )
        == device_first_pair
    )

    # 2. Without matching device_key, earliest first_device_paired_at on users/{uid} wins over created_at
    untrusted_plain = _recording('r3', now - timedelta(hours=5), untrusted=True)
    assert (
        pre_pairing_quarantine.resolve_pairing_anchor(
            'owner-synth', recordings={'r3': untrusted_plain}, firestore_client=db
        )
        == account_first_pair
    )

    # 3. Fallback to users/{uid}.created_at
    db.users['owner-synth'] = {'created_at': account_created}
    assert (
        pre_pairing_quarantine.resolve_pairing_anchor(
            'owner-synth', recordings={'r3': untrusted_plain}, firestore_client=db
        )
        == account_created
    )

    # 4. Fallback to Firebase Auth creation_timestamp, or None for legacy accounts without either
    db.users['owner-synth'] = {}
    with patch.object(
        pre_pairing_quarantine.sync_capture_clock, 'account_created_at', return_value=account_created.timestamp()
    ):
        assert (
            pre_pairing_quarantine.resolve_pairing_anchor(
                'owner-synth', recordings={'r3': untrusted_plain}, firestore_client=db
            )
            == account_created
        )
    with patch.object(pre_pairing_quarantine.sync_capture_clock, 'account_created_at', return_value=0.0):
        assert (
            pre_pairing_quarantine.resolve_pairing_anchor(
                'owner-synth', recordings={'r3': untrusted_plain}, firestore_client=db
            )
            is None
        )


def test_quarantine_gate_triggers_and_preserves_legitimate_wals():
    anchor = datetime(2026, 12, 16, 12, 0, tzinfo=timezone.utc)
    now = datetime(2026, 12, 16, 12, 5, tzinfo=timezone.utc)

    # Pre-pairing untrusted audio (< anchor - 15m): QUARANTINED (both new account & unboxing fresh 3.0.24)
    pre_start = anchor - timedelta(minutes=16)
    r_pre = _recording('r-pre', pre_start, untrusted=True)
    q_row = planner.build(
        'owner-synth',
        _window_for([r_pre]),
        {'r-pre': r_pre},
        quarantine_anchor=anchor,
        quarantine_now=now,
    )
    assert is_pre_pairing_quarantined(q_row) is True
    assert q_row['home_hidden'] is True
    assert q_row['home_hidden_reason'] == QUARANTINE_REASON
    assert q_row[QUARANTINE_FIELD] is True
    assert q_row[QUARANTINE_EXPIRES_FIELD] == now + timedelta(days=RETENTION_DAYS)
    assert q_row['terminal_no_derived_effects'] is True
    assert q_row['status'] == 'completed'
    assert q_row['tile_state'] == 'done'
    assert q_row['v3_process_pending'] is False
    assert q_row['v3_unlocked'] is False

    # Re-reconcile preserves original expiry and keeps row settled even if user fields appear
    later = now + timedelta(hours=3)
    curated_prior = {**q_row, 'starred': True, 'user_title': 'Attempted override'}
    assert admission.user_curated(curated_prior) is False
    rebuilt = planner.build(
        'owner-synth',
        _window_for([r_pre]),
        {'r-pre': r_pre},
        existing=curated_prior,
        quarantine_anchor=anchor,
        quarantine_now=later,
    )
    assert is_pre_pairing_quarantined(rebuilt) is True
    assert rebuilt[QUARANTINE_EXPIRES_FIELD] == now + timedelta(days=RETENTION_DAYS)
    # visibility.keep_settled cannot un-hide it
    visibility.keep_settled([rebuilt], {'prior': {**q_row, 'home_hidden': False}}, later)
    assert rebuilt['home_hidden'] is True
    assert rebuilt['home_hidden_reason'] == QUARANTINE_REASON

    # Within 15-minute skew margin: NOT quarantined
    skew_start = anchor - timedelta(minutes=10)
    r_skew = _recording('r-skew', skew_start, untrusted=True)
    row_skew = planner.build(
        'owner-synth',
        _window_for([r_skew]),
        {'r-skew': r_skew},
        quarantine_anchor=anchor,
        quarantine_now=now,
    )
    assert is_pre_pairing_quarantined(row_skew) is False

    # Legitimate post-first-pair dead-battery WAL (untrusted, after anchor): NEVER quarantined
    r_post = _recording('r-post', anchor + timedelta(hours=2), untrusted=True)
    row_post = planner.build(
        'owner-synth',
        _window_for([r_post]),
        {'r-post': r_post},
        quarantine_anchor=anchor,
        quarantine_now=now,
    )
    assert is_pre_pairing_quarantined(row_post) is False

    # Valid-RTC offline WAL (capture_time_trust is None): NEVER quarantined even if earlier
    r_valid_rtc = _recording('r-rtc', anchor - timedelta(hours=3), untrusted=False)
    row_rtc = planner.build(
        'owner-synth',
        _window_for([r_valid_rtc]),
        {'r-rtc': r_valid_rtc},
        quarantine_anchor=anchor,
        quarantine_now=now,
    )
    assert is_pre_pairing_quarantined(row_rtc) is False

    # manual_end=True: NEVER quarantined
    r_manual = _recording('r-manual', pre_start - timedelta(hours=1), untrusted=True, manual_end=True)
    row_manual = planner.build(
        'owner-synth',
        _window_for([r_manual], manual_end=True),
        {'r-manual': r_manual},
        quarantine_anchor=anchor,
        quarantine_now=now,
    )
    assert is_pre_pairing_quarantined(row_manual) is False


def test_reconcile_quarantined_group_skips_outline_and_summary_llm_calls(monkeypatch):
    from utils.conversations.v3 import service as v3_service

    now = datetime(2026, 12, 16, 12, 0, tzinfo=timezone.utc)
    anchor = now - timedelta(hours=1)
    r_pre = _recording('r-pre', anchor - timedelta(hours=5), untrusted=True)
    group = {
        'key': 'g-pre',
        'start': r_pre['started_at'],
        'end': r_pre['finished_at'],
        'finished': True,
        'locked': True,
        'outline_ready': True,
        'manual_end': False,
        'lines': [
            {
                'conversation_id': 'r-pre',
                'start': r_pre['started_at'],
                'end': r_pre['finished_at'],
                'segment': r_pre['transcript_segments'][0],
            }
        ],
    }

    derive_mock = MagicMock(side_effect=AssertionError('outline LLM must not be called'))
    monkeypatch.setattr(v3_service, '_derive_outline', derive_mock)
    monkeypatch.setattr(v3_service.leases, 'renew', lambda *a, **kw: None)
    monkeypatch.setattr(
        v3_service.capture_timezone, 'outline_timezone', lambda uid: asyncio.sleep(0, result=timezone.utc)
    )
    monkeypatch.setattr(v3_service.owner_language, 'pin', lambda uid, g: asyncio.sleep(0, result=None))

    outlines, cache = asyncio.run(
        v3_service._reconcile_outlines(
            'owner-synth',
            'k',
            'tok',
            [group],
            [],
            {},
            silence_seconds=120,
            silence_gap=timedelta(seconds=120),
            cohesion=True,
            custom_timing=False,
            on_open=False,
            unlocked_page=None,
            retry_failed_outlines=False,
            flex_owner_deadline=False,
            recordings={'r-pre': r_pre},
            quarantine_anchor=anchor,
        )
    )
    derive_mock.assert_not_called()
    assert outlines == [[dict(v3_service.PLACEHOLDER_OUTLINE)]]
    assert cache == []

    # Plan projection with quarantined group: 1 pass, terminal done, v3_process_pending=False
    rows = asyncio.run(
        v3_service._plan_projection(
            'owner-synth',
            [group],
            outlines,
            {'r-pre': r_pre},
            {},
            {},
            derive=False,
            live=False,
            on_open=False,
            conversation_id=None,
            custom_timing=False,
            refine_locked=False,
            cohesion=False,
            silence_gap=timedelta(seconds=120),
            owner_cuts=[],
            now=now,
            lock_delay=timedelta(seconds=120),
            run_id='run-1',
            first_open_gating=False,
            quarantine_anchor=anchor,
        )
    )
    assert len(rows) == 1
    assert is_pre_pairing_quarantined(rows[0]) is True
    assert rows[0]['v3_process_pending'] is False
    assert rows[0]['v3_unlocked'] is False
    assert rows[0]['status'] == 'completed'
    assert rows[0]['tile_state'] == 'done'
    assert rows[0]['terminal_no_derived_effects'] is True
    assert 'v3_created_pending' not in rows[0]


# ---------------------------------------------------------------------------
# Part 3: Legal guardrails across ALL 8 downstream surfaces
# ---------------------------------------------------------------------------


def _quarantined_doc(cid: str = 'conv-q-1', *, visibility: str = 'private') -> dict:
    now = datetime(2026, 12, 16, 12, 0, tzinfo=timezone.utc)
    return {
        'id': cid,
        'uid': 'owner-synth',
        'v3_derived': True,
        'created_at': now - timedelta(hours=6),
        'started_at': now - timedelta(hours=6),
        'finished_at': now - timedelta(hours=6) + timedelta(minutes=2),
        'status': 'completed',
        'tile_state': 'done',
        'source': 'omi',
        'language': 'en',
        'discarded': False,
        'deleted': False,
        'visibility': visibility,
        'home_hidden': True,
        'home_hidden_reason': QUARANTINE_REASON,
        QUARANTINE_FIELD: True,
        QUARANTINE_EXPIRES_FIELD: now + timedelta(days=RETENTION_DAYS),
        'terminal_no_derived_effects': True,
        'capture_time_trust': 'untrusted',
        'clock': 'imported',
        'data_protection_level': 'standard',
        'transcript_segments': [_seg(_words(40), 0.0, 60.0)],
        'structured': {
            'title': 'Pre-pairing conversation',
            'overview': 'Factory test audio',
            'category': 'other',
            'emoji': '💬',
            'action_items': [{'description': 'Secret task', 'completed': False}],
        },
        'v3_recording_ids': ['rec-q-1'],
    }


def test_surface_1_home_feed_and_visibility_predicates_exclude_quarantined():
    q_doc = _quarantined_doc()
    assert conversations_db.is_visible_conversation(q_doc) is False
    assert (
        conversations_db.is_visible_conversation(
            q_doc, include_discarded=True, presentation=True, include_recordings=True, hide_home=False
        )
        is False
    )
    assert home_visibility_index.visible(q_doc) is False

    scout = conversations_db._Scout(sort_field='created_at', include_recordings=True, hide_home=False)
    assert 'pre_pairing_quarantined' in scout.fields
    assert 'home_hidden_reason' in scout.fields
    assert scout.hidden(q_doc) is True


def test_surface_2_detail_and_share_endpoints_return_404_and_refuse_visibility_change(monkeypatch):
    q_doc = _quarantined_doc(visibility='public')
    monkeypatch.setattr(conversations_db, 'get_conversation', lambda uid, cid, **kw: q_doc)

    # _get_valid_conversation_by_id -> 404
    with pytest.raises(HTTPException) as exc:
        conversations_router._get_valid_conversation_by_id('owner-synth', q_doc['id'])
    assert exc.value.status_code == 404

    # _assert_detail_visible -> 404 even when include_discarded=True
    with pytest.raises(HTTPException) as exc2:
        conversations_router._assert_detail_visible(q_doc, True)
    assert exc2.value.status_code == 404

    # set_conversation_visibility -> 404 before mutating visibility or Redis public set
    set_vis_mock = MagicMock()
    monkeypatch.setattr(conversations_db, 'set_conversation_visibility', set_vis_mock)
    with pytest.raises(HTTPException) as exc3:
        conversations_router.set_conversation_visibility(
            q_doc['id'], conversations_router.ConversationVisibility.public, uid='owner-synth'
        )
    assert exc3.value.status_code == 404
    set_vis_mock.assert_not_called()

    # get_shared_conversation_by_id -> 404
    monkeypatch.setattr(conversations_router.redis_db, 'get_conversation_uid', lambda cid: 'owner-synth')
    monkeypatch.setattr(conversations_router, 'account_deletion_blocks_user_work', lambda uid: False)
    with pytest.raises(HTTPException) as exc4:
        conversations_router.get_shared_conversation_by_id(q_doc['id'], response=MagicMock())
    assert exc4.value.status_code == 404

    # project_shared_conversation refuses quarantined payload directly
    conv_model = Conversation(**{k: v for k, v in q_doc.items() if k in Conversation.model_fields})
    with pytest.raises(ValueError, match='Quarantined'):
        project_shared_conversation(conv_model, [])


def test_surface_3_and_4_summary_push_memories_tasks_excluded(monkeypatch):
    q_doc = _quarantined_doc()
    assert v3_summary.summary_eligible(q_doc) is False
    assert policy.created_eligible(q_doc) is False
    assert policy.outline_recovery_target(q_doc) is False
    assert policy.needs_open_reconcile(q_doc) is False
    assert admission.excluded_by_r20261026_02(q_doc) is True
    for consumer in ('memories', 'action_items', 'recap', 'daily_summary', 'notes'):
        assert relevance_content.exclude_from_derived('owner-synth', q_doc, consumer=consumer) is True

    # v3 summary stream yields done immediately without lease or LLM
    monkeypatch.setattr(v3_summary, 'prepare', MagicMock(side_effect=AssertionError('must not acquire lease')))

    async def _collect():
        frames = []
        async for frame in v3_summary.stream('owner-synth', q_doc):
            frames.append(frame)
        return frames

    frames = asyncio.run(_collect())
    assert len(frames) == 1 and frames[0].startswith('done: ')

    # summary_ready_push skips quarantined rows
    assert summary_push_db._early_conversation(q_doc['id'], q_doc) is None

    # v3 memory stage skips without touching MemoryService
    monkeypatch.setattr(
        v3_memory.writers, 'require_memory_source_active', MagicMock(side_effect=AssertionError('must not extract'))
    )
    v3_memory._extract('owner-synth', q_doc['id'], q_doc)

    # process_conversation extract_memories + _save_action_items return cleanly with zero side effects
    conv_model = Conversation(**{k: v for k, v in q_doc.items() if k in Conversation.model_fields})
    with patch.object(process_conversation, 'MemoryService', side_effect=AssertionError('must not instantiate')) as ms:
        process_conversation.extract_memories('owner-synth', conv_model)
        ms.assert_not_called()
    with patch.object(process_conversation, '_write_action_items', side_effect=AssertionError('must not write')) as wai:
        process_conversation._save_action_items('owner-synth', conv_model)
        wai.assert_not_called()


def test_surface_5_pinecone_typesense_and_transcript_search_excluded(monkeypatch):
    q_doc = _quarantined_doc()
    conv_model = Conversation(**{k: v for k, v in q_doc.items() if k in Conversation.model_fields})

    # Pinecone vector indexing skipped before embedding
    with patch.object(process_conversation, 'generate_embedding', side_effect=AssertionError('must not embed')):
        assert process_conversation.save_structured_vector('owner-synth', conv_model) is False

    # Typesense indexing returns None and deletes stale entry
    assert typesense_index.build_conversation_index_document('owner-synth', q_doc) is None
    delete_mock = MagicMock(return_value=True)
    monkeypatch.setattr(typesense_index, 'typesense_configured', lambda: True)
    monkeypatch.setattr(typesense_index, 'user_allows_conversation_index', lambda uid, **kw: True)
    monkeypatch.setattr(typesense_index, 'conversation_index_writes_enabled', lambda: True)
    monkeypatch.setattr(typesense_index, '_fetch_index_projection', lambda uid, cid, **kw: q_doc)
    monkeypatch.setattr(typesense_index, 'delete_conversation_index_doc', delete_mock)
    assert typesense_index.sync_conversation_index_after_write('owner-synth', q_doc['id']) is True
    delete_mock.assert_called_once_with('owner-synth', q_doc['id'])

    # Transcript chunk vectors skipped by review_projection
    from database import vector_db

    monkeypatch.setattr(vector_db, 'index', object())
    upsert_chunks = MagicMock()
    monkeypatch.setattr(vector_db, 'upsert_transcript_chunk_vectors', upsert_chunks)
    db = _FakeFirestore(conversations={q_doc['id']: q_doc})
    review_projection.sync_transcript_chunks('owner-synth', q_doc['id'], firestore_client=db)
    upsert_chunks.assert_not_called()


def test_surface_6_and_7_retrieval_and_dsar_export_exclude_quarantined_and_source_recordings(monkeypatch):
    now = datetime(2026, 12, 16, 12, 0, tzinfo=timezone.utc)
    anchor = now - timedelta(minutes=30)
    q_doc = _quarantined_doc('conv-q-1')
    q_rec = {
        **_recording('rec-q-1', anchor - timedelta(hours=5), untrusted=True),
        'claims': [{'conversation_id': 'conv-q-1', 'start': q_doc['started_at'], 'end': q_doc['finished_at']}],
    }
    q_rec_stamped = {**_recording('rec-q-stamped', anchor - timedelta(hours=4), untrusted=True), QUARANTINE_FIELD: True}
    q_rec_unclaimed = _recording('rec-q-unclaimed', anchor - timedelta(hours=3), untrusted=True)
    ok_doc = {
        **_quarantined_doc('conv-ok-1'),
        'created_at': now - timedelta(minutes=5),
        'home_hidden': False,
        'home_hidden_reason': 'conversation',
        QUARANTINE_FIELD: False,
        'capture_time_trust': None,
    }
    ok_doc.pop(QUARANTINE_FIELD)

    db = _FakeFirestore(
        users={'owner-synth': {'first_device_paired_at': anchor}},
        conversations={
            'conv-ok-1': ok_doc,
            'conv-q-1': q_doc,
            'rec-q-1': q_rec,
            'rec-q-stamped': q_rec_stamped,
            'rec-q-unclaimed': q_rec_unclaimed,
        },
    )

    # Surface 6: raw internal get_conversation still reads q_doc for V3 idempotence, while user/retrieval readers drop it
    internal_doc = conversations_db.get_conversation('owner-synth', 'conv-q-1', firestore_client=db)
    assert internal_doc is not None and internal_doc['id'] == 'conv-q-1'
    monkeypatch.setattr(conversations_db, 'db', db)
    visible_batch = conversations_db.get_conversations_by_id(
        'owner-synth', ['conv-ok-1', 'conv-q-1'], include_discarded=True
    )
    assert [row['id'] for row in visible_batch] == ['conv-ok-1']

    # Surface 7: DSAR export skips quarantined derived row AND its untrusted source recordings
    monkeypatch.setattr(pre_pairing_quarantine, 'get_firestore_client', lambda: db)
    monkeypatch.setattr(data_export, 'get_user_profile', lambda uid: {'uid': uid})
    monkeypatch.setattr(data_export, 'get_people', lambda uid, **kw: [])
    monkeypatch.setattr(data_export, 'iter_all_action_items', lambda uid: iter(()))
    monkeypatch.setattr(
        data_export.MemoryService, 'iter_portability_export_memories', lambda self, uid, include_archive=True: iter(())
    )
    monkeypatch.setattr(data_export, 'export_plugin_user_state', lambda uid: {})
    monkeypatch.setattr(data_export.chat_db, 'iter_all_messages', lambda uid: iter(()))
    monkeypatch.setattr(data_export, '_iter_user_subcollection', lambda uid, name: iter(()))
    monkeypatch.setattr(data_export, '_iter_user_nested_subcollection', lambda uid, *a: iter(()))
    monkeypatch.setattr(conversations_db, 'get_conversation_photos', lambda uid, cid: [])
    monkeypatch.setattr(conversations_db, 'iter_all_conversation_photos', lambda uid: iter(()))
    monkeypatch.setattr(
        conversations_db,
        'iter_all_conversations',
        lambda uid, include_discarded=True, include_recordings=True: (
            row
            for row in [ok_doc, q_doc, q_rec, q_rec_stamped, q_rec_unclaimed]
            if conversations_db.is_visible_conversation(
                row, include_discarded=include_discarded, include_recordings=include_recordings
            )
        ),
    )

    exported = json.loads(''.join(data_export.iter_user_data_export('owner-synth')))
    assert [c['id'] for c in exported['conversations']] == ['conv-ok-1']


def test_surface_8_account_deletion_unconditionally_purges_quarantined_conversations(monkeypatch):
    db = _FakeFirestore(conversations={'conv-q-1': _quarantined_doc('conv-q-1')})
    deleted_collections = []

    def _delete_collection(coll_ref, **_kw):
        deleted_collections.append(len(coll_ref._store))
        coll_ref._store.clear()

    from database import batch_pipeline_purge

    monkeypatch.setattr(batch_pipeline_purge, 'purge_batch_owner', lambda uid: None)
    monkeypatch.setattr(user_data_deletion, 'get_data_plane_firestore_client', lambda: db)
    monkeypatch.setattr(user_data_deletion, 'purge_plugin_user_state', lambda *_a: None)
    monkeypatch.setattr(user_data_deletion, 'search_apps_db', lambda _uid, my_apps=True: [])
    monkeypatch.setattr(user_data_deletion, 'delete_generic_cache', lambda _key: None)
    monkeypatch.setattr(user_data_deletion, 'purge_finalization_jobs', lambda *_a, **_kw: None)
    result = user_data_deletion.purge_user_subtree('owner-synth', db, _delete_collection)
    assert result['status'] == 'ok'
    assert db.subcollections['owner-synth']['conversations'] == {}
    assert db.users.get('owner-synth') is None


# ---------------------------------------------------------------------------
# Part 4: Server Device-Pairing State Endpoint (POST /v1/users/devices/pairing-state)
# ---------------------------------------------------------------------------


def test_device_pairing_state_read_only_idempotent_hash_and_http_contract(monkeypatch):
    created_at = datetime(2026, 12, 16, 8, 0, tzinfo=timezone.utc)
    t1 = datetime(2026, 12, 16, 10, 0, tzinfo=timezone.utc)
    t2 = datetime(2026, 12, 16, 11, 0, tzinfo=timezone.utc)
    db = _FakeFirestore(users={'owner-synth': {'created_at': created_at}})
    raw_mac = 'AA:BB:CC:DD:EE:FF'

    # 1. Read-only check before clearing ring: ZERO writes
    state0 = device_pairing_state_db.get_or_update_device_pairing_state(
        'owner-synth', raw_mac, firmware_version='3.0.24', mark_paired=False, firestore_client=db
    )
    assert db.transactions == []
    assert state0 == {
        'previously_paired': False,
        'first_paired_at': None,
        'first_device_paired_at': None,
        'account_created_at': created_at.isoformat(),
    }

    # 2. First mark_paired=True records hashed device key + first_device_paired_at
    state1 = device_pairing_state_db.get_or_update_device_pairing_state(
        'owner-synth', raw_mac, firmware_version='3.0.24', mark_paired=True, now=t1, firestore_client=db
    )
    assert state1 == {
        'previously_paired': False,
        'first_paired_at': t1.isoformat(),
        'first_device_paired_at': t1.isoformat(),
        'account_created_at': created_at.isoformat(),
    }
    stored_user = db.users['owner-synth']
    assert raw_mac not in json.dumps(stored_user, default=str)
    assert raw_mac.lower() not in json.dumps(stored_user, default=str)
    assert hash_device_key(raw_mac) in stored_user['paired_pendants']

    # 3. Re-checking read-only sees previously_paired=True
    state2 = device_pairing_state_db.get_or_update_device_pairing_state(
        'owner-synth', raw_mac, mark_paired=False, firestore_client=db
    )
    assert state2['previously_paired'] is True
    assert state2['first_paired_at'] == t1.isoformat()

    # 4. Idempotent second mark_paired preserves original first_paired_at & updates firmware_version
    state3 = device_pairing_state_db.get_or_update_device_pairing_state(
        'owner-synth', '11:22:33:44:55:66', firmware_version='3.0.25', mark_paired=True, now=t2, firestore_client=db
    )
    assert state3['previously_paired'] is False
    assert state3['first_paired_at'] == t2.isoformat()
    assert state3['first_device_paired_at'] == t1.isoformat()

    # 4b. When users/{uid}.created_at is absent, falls back to Firebase Auth account_created_at
    db_no_created = _FakeFirestore(users={'owner-synth': {}})
    auth_created = datetime(2026, 12, 1, 0, 0, tzinfo=timezone.utc)
    with patch.object(
        device_pairing_state_db.sync_capture_clock, 'account_created_at', return_value=auth_created.timestamp()
    ):
        state_fallback = device_pairing_state_db.get_or_update_device_pairing_state(
            'owner-synth', raw_mac, mark_paired=False, firestore_client=db_no_created
        )
    assert state_fallback['account_created_at'] == auth_created.isoformat()

    # 5. FastAPI endpoint & schema validation contract test (without constructing full ASGI server in loop)
    from pydantic import ValidationError

    monkeypatch.setattr(
        device_pairing_state_db,
        'get_or_update_device_pairing_state',
        lambda uid, key, **kw: {
            'previously_paired': True,
            'first_paired_at': t1.isoformat(),
            'first_device_paired_at': t1.isoformat(),
            'account_created_at': created_at.isoformat(),
        },
    )
    req = users_router.DevicePairingStateRequest(device_key=raw_mac, firmware_version='3.0.24', mark_paired=False)
    resp = asyncio.run(users_router.device_pairing_state(req, uid='owner-synth'))
    assert resp == {
        'previously_paired': True,
        'first_paired_at': t1.isoformat(),
        'first_device_paired_at': t1.isoformat(),
        'account_created_at': created_at.isoformat(),
    }
    with pytest.raises(ValidationError):
        users_router.DevicePairingStateRequest(device_key='   ', mark_paired=False)


# ---------------------------------------------------------------------------
# Round-1 review regressions
# ---------------------------------------------------------------------------


def test_source_recording_quarantine_stamp_preserves_expiry_and_skips_mixed_claims():
    t0 = datetime(2026, 12, 16, 10, 0, tzinfo=timezone.utc)
    exp1 = datetime(2027, 1, 15, 10, 0, tzinfo=timezone.utc)
    exp2 = datetime(2027, 1, 20, 10, 0, tzinfo=timezone.utc)

    q_derived = {**_quarantined_doc('conv-q-1'), QUARANTINE_EXPIRES_FIELD: exp1}
    rec = _recording('rec-q-1', t0, untrusted=True)
    claims = [{'conversation_id': 'conv-q-1', 'start': t0, 'end': t0 + timedelta(minutes=2)}]

    patch1 = conversations_v3._source_quarantine_patch(rec, rec, claims, {'conv-q-1': q_derived}, {})
    assert patch1 == {
        QUARANTINE_FIELD: True,
        'home_hidden_reason': QUARANTINE_REASON,
        QUARANTINE_EXPIRES_FIELD: exp1,
    }

    # Re-runs preserve earlier existing TTL on observed recording
    observed_already = {**rec, **patch1}
    q_derived_later = {**_quarantined_doc('conv-q-1'), QUARANTINE_EXPIRES_FIELD: exp2}
    patch2 = conversations_v3._source_quarantine_patch(rec, observed_already, claims, {'conv-q-1': q_derived_later}, {})
    assert patch2[QUARANTINE_EXPIRES_FIELD] == exp1

    # Mixed claim (one quarantined + one non-quarantined) does NOT stamp quarantine
    ok_derived = {'id': 'conv-ok-1', 'v3_derived': True, 'home_hidden': False, 'home_hidden_reason': 'conversation'}
    mixed_claims = [
        {'conversation_id': 'conv-q-1', 'start': t0, 'end': t0 + timedelta(minutes=1)},
        {'conversation_id': 'conv-ok-1', 'start': t0 + timedelta(minutes=1), 'end': t0 + timedelta(minutes=2)},
    ]
    assert (
        conversations_v3._source_quarantine_patch(
            rec, rec, mixed_claims, {'conv-q-1': q_derived, 'conv-ok-1': ok_derived}, {}
        )
        == {}
    )


def test_post_ttl_deleted_derived_card_still_excludes_raw_receipt_from_export(monkeypatch):
    now = datetime(2027, 1, 20, 12, 0, tzinfo=timezone.utc)
    anchor = datetime(2026, 12, 16, 12, 0, tzinfo=timezone.utc)
    # Derived card 'conv-purged' was already removed by 30d TTL, while receipt recording remains with claims
    unexpired_raw_receipt = {
        **_recording('receipt-part-1', anchor - timedelta(hours=4), untrusted=True),
        'claims': [
            {'conversation_id': 'conv-purged', 'start': anchor - timedelta(hours=4), 'end': anchor - timedelta(hours=3)}
        ],
    }
    ok_doc = {
        **_quarantined_doc('conv-ok-1'),
        'created_at': now - timedelta(minutes=5),
        'home_hidden': False,
        'home_hidden_reason': 'conversation',
        'capture_time_trust': None,
    }
    ok_doc.pop(QUARANTINE_FIELD)
    ok_doc.pop(QUARANTINE_EXPIRES_FIELD)

    # Firestore has users/{uid} anchor and 'conv-ok-1', NOT 'conv-purged'
    db = _FakeFirestore(users={'owner-synth': {'first_device_paired_at': anchor}}, conversations={'conv-ok-1': ok_doc})
    monkeypatch.setattr(conversations_db, 'db', db)
    monkeypatch.setattr(pre_pairing_quarantine, 'get_firestore_client', lambda: db)
    monkeypatch.setattr(data_export, 'get_user_profile', lambda uid: {'uid': uid})
    monkeypatch.setattr(data_export, 'get_people', lambda uid, **kw: [])
    monkeypatch.setattr(data_export, 'iter_all_action_items', lambda uid: iter(()))
    monkeypatch.setattr(
        data_export.MemoryService, 'iter_portability_export_memories', lambda self, uid, include_archive=True: iter(())
    )
    monkeypatch.setattr(data_export, 'export_plugin_user_state', lambda uid: {})
    monkeypatch.setattr(data_export.chat_db, 'iter_all_messages', lambda uid: iter(()))
    monkeypatch.setattr(data_export, '_iter_user_subcollection', lambda uid, name: iter(()))
    monkeypatch.setattr(data_export, '_iter_user_nested_subcollection', lambda uid, *a: iter(()))
    monkeypatch.setattr(conversations_db, 'get_conversation_photos', lambda uid, cid: [])
    monkeypatch.setattr(conversations_db, 'iter_all_conversation_photos', lambda uid: iter(()))
    monkeypatch.setattr(
        conversations_db,
        'iter_all_conversations',
        lambda uid, include_discarded=True, include_recordings=True: (
            row
            for row in [ok_doc, unexpired_raw_receipt]
            if conversations_db.is_visible_conversation(
                row, include_discarded=include_discarded, include_recordings=include_recordings
            )
        ),
    )

    exported = json.loads(''.join(data_export.iter_user_data_export('owner-synth')))
    assert [c['id'] for c in exported['conversations']] == ['conv-ok-1']


def test_read_product_sync_audio_followup_process_historical_and_notifications_gate_quarantine(monkeypatch):
    q_doc = {
        **_quarantined_doc('conv-q-1'),
        'processing_tier': 'historical',
        'audio_files': [{'id': 'af-1'}],
    }
    q_rec = {**_quarantined_doc('rec-q-1'), 'recording': True, 'audio_files': [{'id': 'af-r1'}]}

    # 1. read_product appends pre_pairing_quarantined + home_hidden_reason to field_paths and returns None
    seen_kwargs: dict[str, object] = {}

    def _reader(*args, **kwargs):
        seen_kwargs.update(kwargs)
        return q_doc

    assert conversation_layer.read_product(_reader, 'owner-synth', 'conv-q-1', field_paths=['id', 'structured']) is None
    assert set(seen_kwargs['field_paths']) >= {
        'id',
        'structured',
        'recording',
        'pre_pairing_quarantined',
        'home_hidden_reason',
    }

    # 2. /v1/sync/audio/* routes return 404 for both quarantined derived card and quarantined recording
    for target_row, af_id in ((q_doc, 'af-1'), (q_rec, 'af-r1')):
        monkeypatch.setattr(sync_router.conversations_db, 'get_conversation', lambda *a, _row=target_row, **kw: _row)
        with pytest.raises(HTTPException) as e1:
            sync_router.precache_conversation_audio_endpoint(target_row['id'], uid='owner-synth')
        assert e1.value.status_code == 404
        with pytest.raises(HTTPException) as e2:
            sync_router.get_audio_signed_urls_endpoint(target_row['id'], uid='owner-synth')
        assert e2.value.status_code == 404
        with pytest.raises(HTTPException) as e3:
            sync_router.download_audio_file_endpoint(target_row['id'], af_id, request=MagicMock(), uid='owner-synth')
        assert e3.value.status_code == 404

    # 3. DELETE /v1/joan/{memory_id}/followup-question returns 404
    monkeypatch.setattr(users_router, 'get_conversation', lambda uid, mid: q_doc)
    with pytest.raises(HTTPException) as e_fu:
        users_router.delete_followup_question_endpoint(q_doc['id'], uid='owner-synth')
    assert e_fu.value.status_code == 404

    # 4. historical_summary.open_summary returns 404
    monkeypatch.setattr(historical_summary.conversations_db, 'get_conversation', lambda *a, **kw: q_doc)
    with pytest.raises(HTTPException) as e_hs:
        historical_summary.open_summary('owner-synth', q_doc['id'])
    assert e_hs.value.status_code == 404

    # 5. service._process short-circuits quarantined row without calling process_conversation
    from utils.conversations.v3 import service as v3_service

    settle_mock = MagicMock()
    monkeypatch.setattr(v3_service.writers, 'settle_processing', settle_mock)
    monkeypatch.setattr(
        process_conversation, 'process_conversation', MagicMock(side_effect=AssertionError('must not process'))
    )
    v3_service._process('owner-synth', {**q_doc, 'finalization_owner_engine': 'python'}, 'tok-1')
    settle_mock.assert_called_once()

    # 6. database/notifications.py selects quarantine fields and excludes quarantined rows
    assert 'pre_pairing_quarantined' in notifications_db._CONVERSATION_MARK_FIELDS
    assert 'home_hidden_reason' in notifications_db._CONVERSATION_MARK_FIELDS
    assert notifications_db._newest_conversation(q_doc) is None
    notif_db = _FakeFirestore(conversations={'conv-q-1': q_doc})
    assert notifications_db.get_conversations_from('owner-synth', None, 10, firestore_client=notif_db) == []
    assert notifications_db.get_newest_conversation('owner-synth', firestore_client=notif_db) is None


def test_candidate_device_keys_ignores_client_device_id_and_planner_missing_prior_sync_clock_run():
    t0 = datetime(2026, 12, 16, 10, 0, tzinfo=timezone.utc)
    rec = {
        **_recording('r1', t0, untrusted=True, sync_clock_run='run-shared'),
        'client_device_id': 'ios_phone_install_id',
        'capture_device_key': 'AA:BB:CC:DD:EE:01',
    }
    assert pre_pairing_quarantine._candidate_device_keys({'r1': rec}, None) == ['AA:BB:CC:DD:EE:01']

    # missing_prior with untrusted existing matching sync_clock_run retains it; mismatch clears it
    prior_match = {
        'id': 'c1',
        'capture_time_trust': 'untrusted',
        'sync_clock_run': 'run-shared',
        'v3_recording_ids': ['r0'],
    }
    row_match: dict = {}
    planner._apply_capture_time_provenance(row_match, ['r1'], {'r1': rec}, prior_match)
    assert row_match['sync_clock_run'] == 'run-shared'

    prior_diff = {
        'id': 'c1',
        'capture_time_trust': 'untrusted',
        'sync_clock_run': 'run-other',
        'v3_recording_ids': ['r0'],
    }
    row_diff: dict = {}
    planner._apply_capture_time_provenance(row_diff, ['r1'], {'r1': rec}, prior_diff)
    assert 'sync_clock_run' not in row_diff
