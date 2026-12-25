"""Automatic task export skips conversations that ended over 3 days ago.

A backlog drain turns weeks-old audio into conversations today. Their tasks stay in Omi, but neither
automatic export path (first processing, automatic refresh) may write them into the user's task app,
where they cannot be taken back. The age is the conversation's own time, not the processing time.
"""

import os
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

os.environ.setdefault(
    "ENCRYPTION_SECRET",
    "omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv",
)

from config.action_item_identity import AUTO_EXPORT_AGE_GUARD_ENV, CREATION_AGE_GUARD_ENV
from utils.conversations import action_item_refresh as refresh
from utils.conversations import process_conversation
from utils.conversations.processing_trigger import ProcessingTrigger
from utils.conversations.task_export_age import (
    OMI_TASK_AUTO_CREATE_SKIPPED_TOTAL,
    OMI_TASK_AUTO_EXPORT_SKIPPED_TOTAL,
    conversation_ended_at,
    too_old_to_auto_export,
)

NOW = datetime.now(timezone.utc)
OLD = NOW - timedelta(days=3, hours=1)
RECENT = NOW - timedelta(days=2, hours=23)


def skipped(path):
    return OMI_TASK_AUTO_EXPORT_SKIPPED_TOTAL.labels(path=path)._value.get()


def conversation(**times):
    item = SimpleNamespace(
        description='Send the budget', completed=False, created_at=None, updated_at=None, due_at=None, completed_at=None
    )
    return SimpleNamespace(
        id='conv-1', is_locked=False, structured=SimpleNamespace(action_items=[item]), created_at=NOW, **times
    )


class Recorded(list):
    created: list


@pytest.fixture
def writer(monkeypatch):
    """The real first-processing writer; every I/O seam recorded, submitted work run inline.

    The export tests switch the creation guard off so an old conversation still creates its tasks.
    """
    monkeypatch.delenv(AUTO_EXPORT_AGE_GUARD_ENV, raising=False)
    monkeypatch.setenv(CREATION_AGE_GUARD_ENV, 'false')
    w = process_conversation
    monkeypatch.setattr(w.conversation_capture, 'canonical_conversation_fields', lambda *a, **k: {})
    for name in ('delete_action_item_vectors_batch', 'upsert_action_item_vectors_batch', 'emit_product_event'):
        monkeypatch.setattr(w, name, MagicMock())
    monkeypatch.setattr(w, 'send_action_item_data_message', MagicMock())
    monkeypatch.setattr(w, 'sync_action_item_reminder', MagicMock(), raising=False)
    created = []

    def create(uid, data, document_ids=None):
        created.append(len(data))
        return ['t1']

    monkeypatch.setattr(w.action_items_db, 'create_action_items_batch', create)
    monkeypatch.setattr(w.action_items_db, 'delete_action_items_batch', MagicMock())
    monkeypatch.setattr(w.action_items_db, 'get_action_items_by_conversation', lambda uid, cid, **kw: [])
    monkeypatch.setattr(
        w.action_items_db,
        'get_action_items_by_ids',
        lambda uid, ids: [{'id': i, 'description': 'Send the budget', 'completed': False} for i in ids],
    )
    monkeypatch.setattr(w, 'submit_with_context', lambda executor, fn, *args: fn(*args))
    exports = Recorded()

    async def export(uid, items):
        exports.append([item['id'] for item in items])
        return []

    monkeypatch.setattr(w, 'auto_sync_action_items_batch', export)
    exports.created = created
    return exports


@pytest.mark.parametrize(
    ('times', 'exported'),
    [
        ({'started_at': OLD - timedelta(hours=1), 'finished_at': OLD}, False),
        ({'started_at': RECENT - timedelta(hours=1), 'finished_at': RECENT}, True),
        ({}, True),  # no readable time: exports as before
        ({'started_at': None, 'finished_at': 'not a time'}, True),
        ({'finished_at': OLD, 'capture_time_trust': 'untrusted'}, True),  # an untrusted clock decides nothing
        ({'started_at': OLD, 'recorded_end': RECENT}, True),  # the conversation's own end wins
        ({'started_at': OLD}, False),  # only a start: still the conversation's own time
    ],
)
def test_first_processing_exports_only_conversations_that_ended_within_3_days(writer, times, exported):
    before = skipped('process_conversation')
    process_conversation._write_action_items('uid-1', conversation(**times))
    assert writer == ([['t1']] if exported else [])
    assert skipped('process_conversation') == before + (0 if exported else 1)


@pytest.mark.parametrize('after_persist', [False, True])
def test_both_first_processing_delivery_orders_skip_old_conversations(writer, monkeypatch, after_persist):
    plan = process_conversation.plan_replacement

    def planned(*args, **kwargs):
        return replace(plan(*args, **kwargs), deliver_after_persist=after_persist)

    monkeypatch.setattr(process_conversation, 'plan_replacement', planned)
    process_conversation._write_action_items('uid-1', conversation(finished_at=OLD))
    assert writer == []
    process_conversation._write_action_items('uid-1', conversation(finished_at=RECENT))
    assert writer == [['t1']]


def test_processing_time_never_counts_as_the_conversation_time(writer):
    # created_at is when Omi wrote the card (the drain's processing time), never the conversation's age.
    old = conversation(started_at=OLD, finished_at=OLD)
    old.created_at = NOW
    process_conversation._write_action_items('uid-1', old)
    assert writer == []


def test_switch_off_restores_export_of_old_conversations(writer, monkeypatch):
    monkeypatch.setenv(AUTO_EXPORT_AGE_GUARD_ENV, 'false')
    process_conversation._write_action_items('uid-1', conversation(finished_at=OLD))
    assert writer == [['t1']]


def created_skips(trigger):
    return OMI_TASK_AUTO_CREATE_SKIPPED_TOTAL.labels(trigger=trigger.value if trigger else 'none')._value.get()


@pytest.mark.parametrize(
    ('times', 'trigger', 'created'),
    [
        ({'finished_at': OLD}, ProcessingTrigger.CAPTURE_END, False),
        ({'finished_at': OLD}, ProcessingTrigger.SYNC_UPDATE, False),
        ({'finished_at': OLD}, ProcessingTrigger.BACKLOG_CHOICE, False),  # bulk consent, not this conversation
        ({'finished_at': OLD}, None, False),
        ({'finished_at': RECENT}, ProcessingTrigger.CAPTURE_END, True),
        ({}, ProcessingTrigger.CAPTURE_END, True),  # no readable time: created as before
        ({'finished_at': OLD, 'capture_time_trust': 'untrusted'}, ProcessingTrigger.SYNC_UPDATE, True),
        ({'finished_at': OLD}, ProcessingTrigger.USER_REPROCESS, True),  # the user's own action
        ({'finished_at': OLD}, ProcessingTrigger.MERGE, True),
        ({'finished_at': OLD}, ProcessingTrigger.FIRST_OPEN, True),
    ],
)
def test_automatic_processing_creates_no_tasks_for_conversations_that_ended_over_3_days_ago(
    writer, monkeypatch, times, trigger, created
):
    monkeypatch.delenv(CREATION_AGE_GUARD_ENV, raising=False)
    monkeypatch.setattr(process_conversation, 'preserve_refresh_tasks', lambda *a, **k: False)
    deleted = process_conversation.action_items_db.delete_action_items_batch
    # A merge writes tasks only when its originals had none.
    existing = [] if trigger == ProcessingTrigger.MERGE else [{'id': 'old', 'description': 'Something else'}]
    monkeypatch.setattr(
        process_conversation.action_items_db, 'get_action_items_by_conversation', lambda uid, cid, **kw: existing
    )
    before = created_skips(trigger)
    process_conversation._write_action_items('uid-1', conversation(**times), trigger)
    assert writer.created == ([1] if created else [])
    assert deleted.called is (created and bool(existing))  # a skipped conversation's existing tasks are never replaced
    assert created_skips(trigger) == before + (0 if created else 1)


def test_creation_guard_skips_before_refresh_preservation(writer, monkeypatch):
    monkeypatch.delenv(CREATION_AGE_GUARD_ENV, raising=False)
    preserve = MagicMock(return_value=True)
    monkeypatch.setattr(process_conversation, 'preserve_refresh_tasks', preserve)
    process_conversation._write_action_items('uid-1', conversation(finished_at=OLD), ProcessingTrigger.SYNC_UPDATE)
    preserve.assert_not_called()


def test_creation_guard_switch_off_creates_old_conversations_tasks(writer, monkeypatch):
    monkeypatch.setenv(CREATION_AGE_GUARD_ENV, 'off')
    process_conversation._write_action_items('uid-1', conversation(finished_at=OLD), ProcessingTrigger.CAPTURE_END)
    assert writer.created == [1]


@pytest.fixture
def deliver(monkeypatch):
    """The real refresh delivery with its store reads, reminder and export recorded."""
    monkeypatch.delenv(AUTO_EXPORT_AGE_GUARD_ENV, raising=False)
    rows = [{'id': 'n1', 'description': 'Call the bank', 'due_at': None}]
    monkeypatch.setattr(refresh.refresh_db, 'pending_rows', lambda uid, cid, ids: [r for r in rows if r['id'] in ids])
    exports = []

    async def export(uid, items):
        exports.append([item['id'] for item in items])
        return []

    monkeypatch.setattr(refresh, 'auto_sync_action_items_batch', export)
    return rows, exports


@pytest.mark.parametrize(('ended_at', 'exported'), [(OLD, False), (RECENT, True), (None, True)])
def test_refresh_exports_only_conversations_that_ended_within_3_days(deliver, ended_at, exported):
    rows, exports = deliver
    before = skipped('refresh')
    refresh._deliver('uid-1', 'conv-1', rows, ended_at)
    assert exports == ([['n1']] if exported else [])
    assert skipped('refresh') == before + (0 if exported else 1)


def test_refresh_still_arms_reminders_when_the_export_is_skipped(deliver, monkeypatch):
    rows, exports = deliver
    rows[0]['due_at'] = NOW + timedelta(days=1)
    reminders = MagicMock()
    monkeypatch.setattr(refresh, 'dispatch_action_item_reminder', reminders)
    refresh._deliver('uid-1', 'conv-1', rows, OLD)
    assert exports == []
    assert reminders.call_count == 1 and reminders.call_args.kwargs['action_item_id'] == 'n1'


def test_refresh_hands_delivery_the_conversations_own_end(monkeypatch):
    monkeypatch.setattr(refresh, 'action_item_refresh_preserve_enabled', lambda: True)
    monkeypatch.setattr(refresh, 'filter_extracted_items', lambda uid, items: items)
    monkeypatch.setattr(refresh.refresh_db, 'reconcile', lambda *a, **k: {'counts': {}, 'pending': ['n1']})
    monkeypatch.setattr(refresh.refresh_db, 'pending_rows', lambda uid, cid, ids: [{'id': 'n1', 'description': 'x'}])
    monkeypatch.setattr(refresh.refresh_db, 'claim_delivery', lambda uid, cid, ids: [{'id': 'n1'}])
    submitted = []
    monkeypatch.setattr(refresh, 'submit_with_context', lambda executor, fn, *args: submitted.append((fn, args)))
    old = SimpleNamespace(id='conv-1', started_at=OLD, finished_at=OLD, created_at=NOW, sync_content_revision=None)
    assert refresh.preserve('uid-1', old, [], ProcessingTrigger.SYNC_UPDATE, lambda *a: None)
    [(fn, args)] = submitted
    assert fn is refresh._deliver and args[-1] == OLD


def test_age_reads_dicts_and_naive_times_as_utc():
    naive = OLD.replace(tzinfo=None)
    assert conversation_ended_at({'finished_at': naive}) == OLD
    assert too_old_to_auto_export(OLD) and not too_old_to_auto_export(RECENT)
    assert too_old_to_auto_export(naive) and not too_old_to_auto_export(RECENT.replace(tzinfo=None))
    assert not too_old_to_auto_export(NOW + timedelta(days=30))  # a future clock is never "old"
