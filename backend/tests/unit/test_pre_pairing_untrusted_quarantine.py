"""Tests for V3 untrusted capture-time provenance, pre-pairing quarantine, and device pairing state."""

from __future__ import annotations

import asyncio
import json
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

import pytest
from fastapi import HTTPException

from database import conversations_v3, device_pairing_state as device_pairing_state_db
from database.conversations_v3_source_fence import source_fence, speech_moved
from models.pre_pairing_quarantine import (
    QUARANTINE_EXPIRES_FIELD,
    QUARANTINE_FIELD,
    QUARANTINE_HOLD_FIELD,
    QUARANTINE_REASON,
    RETENTION_DAYS,
    hash_device_key,
    is_pre_pairing_quarantine_held,
    is_pre_pairing_quarantined,
)
from models.recorded_span import RecordedClock
from routers import users as users_router
from utils.conversations import admission, pre_pairing_quarantine, recorded_time
from utils.conversations.v3 import end_record, planner, silent_finish
from utils.conversations.v3 import visibility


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
        self.collection_calls: list[str] = []

    def collection(self, name: str):
        self.collection_calls.append(name)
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
    anchor = pre_pairing_quarantine.resolve_pairing_anchor(
        'owner-synth',
        recordings={'r1': _recording('r1', now - timedelta(hours=5), untrusted=False)},
        firestore_client=db,
    )
    assert anchor is None
    assert db.collection_calls == []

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
    from database import sync_capture_clock

    db.users['owner-synth'] = {}
    with patch.object(sync_capture_clock, 'account_created_at', return_value=account_created.timestamp()):
        assert (
            pre_pairing_quarantine.resolve_pairing_anchor(
                'owner-synth', recordings={'r3': untrusted_plain}, firestore_client=db
            )
            == account_created
        )
    with patch.object(sync_capture_clock, 'account_created_at', return_value=0.0):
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


def test_only_a_card_whose_recordings_support_all_opened_loses_the_mark():
    paired = datetime(2026, 12, 16, 12, 0, tzinfo=timezone.utc)
    start = paired - timedelta(days=2)
    recordings = {
        'r-one': _recording('r-one', start, untrusted=True),
        'r-two': _recording('r-two', start + timedelta(minutes=1), untrusted=True),
    }

    def build(existing=None, at_hand=('r-one', 'r-two'), anchor=paired):
        rows = [recordings[rid] for rid in at_hand]
        by_id = {rid: recordings[rid] for rid in at_hand}
        return planner.build(
            'owner', _window_for(rows), by_id, existing=existing, quarantine_anchor=anchor, quarantine_now=paired
        )

    marked = build()
    assert is_pre_pairing_quarantined(marked) and set(marked['v3_recording_ids']) == {'r-one', 'r-two'}
    recordings['r-one']['early_recording_opened'] = True
    # With no pairing date at hand only the stored mark speaks, and it stays.
    for mixed in (build(), build(marked), build(marked, anchor=None), build(marked, at_hand=['r-one'])):
        assert is_pre_pairing_quarantined(mixed) and 'early_recording_opened' not in mixed

    recordings['r-two']['early_recording_opened'] = True
    held = build({**marked, QUARANTINE_HOLD_FIELD: True})
    assert is_pre_pairing_quarantined(held) and held[QUARANTINE_HOLD_FIELD]
    opened = build(marked)
    assert opened['early_recording_opened'] is True and not is_pre_pairing_quarantined(opened)
    assert QUARANTINE_EXPIRES_FIELD not in opened and opened.get('home_hidden_reason') != QUARANTINE_REASON
    assert not is_pre_pairing_quarantined(build(opened, at_hand=['r-one']))

    # Support closed them again, or a recording that nobody opened joined the card.
    recordings['r-two'].pop('early_recording_opened')
    closed = build(opened)
    assert is_pre_pairing_quarantined(closed) and 'early_recording_opened' not in closed


def test_a_closed_card_does_not_close_an_opened_recording():
    recording = {'capture_time_trust': 'untrusted', 'early_recording_opened': True}
    card = {'id': 'c', QUARANTINE_FIELD: True}
    patch = conversations_v3._source_quarantine_patch
    assert patch(recording, recording, [{'conversation_id': 'c'}], {'c': card}, {}) == {}
    unopened = {'capture_time_trust': 'untrusted'}
    assert patch(unopened, unopened, [{'conversation_id': 'c'}], {'c': card}, {})[QUARANTINE_FIELD] is True


def test_a_pass_from_before_support_changed_a_recording_cannot_commit():
    before = {'recording': True, 'capture_time_trust': 'untrusted'}
    after = {**before, 'early_recording_opened': True}
    for planned, current in ((before, after), (after, before)):
        assert not speech_moved({**planned, '_v3_fence': source_fence(planned)}, current)
        assert speech_moved({**planned, '_v3_fence': source_fence(planned)}, planned)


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


def test_quarantine_legal_hold_no_ttl_and_magicmock_truthiness():
    # MagicMock child attributes are truthy under bool(), so is_pre_pairing_quarantined must require `is True`.
    mock_row = MagicMock()
    assert is_pre_pairing_quarantined(mock_row) is False
    mock_row.pre_pairing_quarantined = True
    assert is_pre_pairing_quarantined(mock_row) is True
    assert is_pre_pairing_quarantined({'pre_pairing_quarantined': True}) is True
    assert is_pre_pairing_quarantined({'home_hidden_reason': QUARANTINE_REASON}) is True
    assert is_pre_pairing_quarantined({'pre_pairing_quarantined': 1}) is False

    # Legal-hold rows preserve pre_pairing_quarantine_hold=True and must NEVER get a 30-day TTL stamped.
    now = datetime(2026, 12, 16, 12, 0, tzinfo=timezone.utc)
    anchor = now - timedelta(hours=1)
    r_pre = _recording('r-hold', anchor - timedelta(hours=5), untrusted=True)
    held_prior = {
        **_quarantined_doc('conv-hold-1'),
        QUARANTINE_HOLD_FIELD: True,
    }
    held_prior.pop(QUARANTINE_EXPIRES_FIELD, None)
    assert is_pre_pairing_quarantine_held(held_prior) is True

    rebuilt_hold = planner.build(
        'owner-synth',
        _window_for([r_pre]),
        {'r-hold': r_pre},
        existing=held_prior,
        quarantine_anchor=anchor,
        quarantine_now=now,
    )
    assert is_pre_pairing_quarantined(rebuilt_hold) is True
    assert rebuilt_hold[QUARANTINE_HOLD_FIELD] is True
    assert QUARANTINE_EXPIRES_FIELD not in rebuilt_hold

    # Source recording quarantine mirroring preserves hold=True and clears expiry (None) rather than stamping TTL.
    claims = [{'conversation_id': 'conv-hold-1', 'start': r_pre['started_at'], 'end': r_pre['finished_at']}]
    src_patch = conversations_v3._source_quarantine_patch(r_pre, r_pre, claims, {'conv-hold-1': rebuilt_hold}, {})
    assert src_patch == {
        QUARANTINE_FIELD: True,
        'home_hidden_reason': QUARANTINE_REASON,
        QUARANTINE_HOLD_FIELD: True,
        QUARANTINE_EXPIRES_FIELD: None,
    }


# ---------------------------------------------------------------------------
# Part 4: Server Device-Pairing State Endpoint (POST /v1/users/devices/pairing-state)
# ---------------------------------------------------------------------------


def test_device_pairing_state_read_only_idempotent_hash_and_http_contract(monkeypatch):
    created_at = datetime(2026, 12, 16, 8, 0, tzinfo=timezone.utc)
    t_seen = datetime(2026, 12, 16, 9, 0, tzinfo=timezone.utc)
    t1 = datetime(2026, 12, 16, 10, 0, tzinfo=timezone.utc)
    t2 = datetime(2026, 12, 16, 11, 0, tzinfo=timezone.utc)
    db = _FakeFirestore(users={'owner-synth': {'created_at': created_at}})
    raw_mac = 'AA:BB:CC:DD:EE:FF'

    # 1. Pre-pairing check on account with no prior trusted conversations stamps first_pairing_seen_at (not paired_pendants)
    state0 = device_pairing_state_db.get_or_update_device_pairing_state(
        'owner-synth', raw_mac, firmware_version='3.0.24', mark_paired=False, now=t_seen, firestore_client=db
    )
    assert state0 == {
        'previously_paired': False,
        'first_paired_at': None,
        'first_device_paired_at': None,
        'account_created_at': created_at.isoformat(),
        'is_first_time_buyer': True,
        'first_pairing_seen_at': t_seen.isoformat(),
    }
    assert 'paired_pendants' not in db.users['owner-synth']
    tx_count_after_seen = len(db.transactions)
    state0_repeat = device_pairing_state_db.get_or_update_device_pairing_state(
        'owner-synth', raw_mac, firmware_version='3.0.24', mark_paired=False, firestore_client=db
    )
    assert len(db.transactions) == tx_count_after_seen
    assert state0_repeat == state0

    # 2. First mark_paired=True records hashed device key + first_device_paired_at
    state1 = device_pairing_state_db.get_or_update_device_pairing_state(
        'owner-synth', raw_mac, firmware_version='3.0.24', mark_paired=True, now=t1, firestore_client=db
    )
    assert state1 == {
        'previously_paired': False,
        'first_paired_at': t1.isoformat(),
        'first_device_paired_at': t1.isoformat(),
        'account_created_at': created_at.isoformat(),
        'is_first_time_buyer': False,
        'first_pairing_seen_at': t_seen.isoformat(),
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
    assert state2['is_first_time_buyer'] is False

    # 4. Idempotent second mark_paired preserves original first_paired_at & updates firmware_version
    state3 = device_pairing_state_db.get_or_update_device_pairing_state(
        'owner-synth', '11:22:33:44:55:66', firmware_version='3.0.25', mark_paired=True, now=t2, firestore_client=db
    )
    assert state3['previously_paired'] is False
    assert state3['first_paired_at'] == t2.isoformat()
    assert state3['first_device_paired_at'] == t1.isoformat()
    assert state3['is_first_time_buyer'] is False

    # 4b. When users/{uid}.created_at is absent, falls back to Firebase Auth account_created_at
    from database import sync_capture_clock

    db_no_created = _FakeFirestore(users={'owner-synth': {}})
    auth_created = datetime(2026, 12, 1, 0, 0, tzinfo=timezone.utc)
    with patch.object(sync_capture_clock, 'account_created_at', return_value=auth_created.timestamp()):
        state_fallback = device_pairing_state_db.get_or_update_device_pairing_state(
            'owner-synth', raw_mac, mark_paired=False, now=t_seen, firestore_client=db_no_created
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
            'is_first_time_buyer': False,
            'first_pairing_seen_at': t_seen.isoformat(),
        },
    )
    req = users_router.DevicePairingStateRequest(device_key=raw_mac, firmware_version='3.0.24', mark_paired=False)
    resp = asyncio.run(users_router.device_pairing_state(req, uid='owner-synth'))
    validated = users_router.DevicePairingStateResponse.model_validate(resp)
    assert validated.previously_paired is True
    assert validated.is_first_time_buyer is False
    assert validated.first_pairing_seen_at == t_seen.isoformat()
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
