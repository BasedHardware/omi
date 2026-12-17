"""Historical-tier (T1+) rows through process_conversation.

Automatic triggers store the row without a model call, before the funded-budget
block; owner triggers generate a summary that takes no derived effects.
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from models.conversation import Conversation
from models.conversation_enums import ConversationStatus
from models.structured import Structured
from tests.unit.test_process_conversation_free_tier_branch import (  # noqa: F401  (module fixture)
    _capture_all_persists,
    _existing_desktop,
    _spy_managed_effects,
    _stub_completed_for_normal_path,
    pc,
)
from utils.conversations import historical_minimum
from utils.conversations.deterministic_minimum import build_deterministic_minimum_structured
from utils.conversations.processing_trigger import ProcessingTrigger
from utils.conversations.minimum_derived import is_server_minimum as pc_is_server_minimum

AUTOMATIC = sorted(set(ProcessingTrigger) - historical_minimum.SUMMARY_TRIGGERS, key=lambda t: t.value)
OWNER = sorted(historical_minimum.SUMMARY_TRIGGERS, key=lambda t: t.value)


def _historical(**updates) -> Conversation:
    row = _existing_desktop('historical-row').model_copy(update={'processing_tier': 'historical', **updates})
    return row


def _forbid_funded_block(monkeypatch, pc):
    # Funded admission is on and the budget is gone: the funded block would store a
    # budget-waiting shell. The historical short-circuit must answer before it asks.
    monkeypatch.setattr(pc.funded_processing, 'enabled', lambda *_: True)
    allowed = MagicMock(side_effect=AssertionError('the historical short-circuit runs before the funded block'))
    monkeypatch.setattr(pc.funded_processing, 'processing_allowed', allowed)
    return allowed


def test_trigger_table_splits_owner_and_automatic_triggers():
    assert ProcessingTrigger.HISTORICAL_OPEN in historical_minimum.SUMMARY_TRIGGERS
    assert ProcessingTrigger.USER_REPROCESS in historical_minimum.SUMMARY_TRIGGERS
    assert ProcessingTrigger.MERGE in historical_minimum.SUMMARY_TRIGGERS
    for trigger in (
        ProcessingTrigger.SYNC_UPDATE,
        ProcessingTrigger.FIRST_OPEN,
        ProcessingTrigger.SERVER_RECOVERY,
        ProcessingTrigger.SILENT_BACKFILL,
        ProcessingTrigger.CAPTURE_END,
    ):
        assert historical_minimum.short_circuits({'processing_tier': 'historical'}, trigger)
        assert not historical_minimum.short_circuits({'processing_tier': None}, trigger)


@pytest.mark.parametrize('trigger', AUTOMATIC, ids=lambda t: t.value)
def test_automatic_triggers_store_without_a_model_before_the_funded_block(monkeypatch, pc, trigger):
    spies = _spy_managed_effects(monkeypatch, pc)
    _forbid_funded_block(monkeypatch, pc)
    payloads = _capture_all_persists(monkeypatch, pc)
    submitted = MagicMock(side_effect=AssertionError('no derived work for a historical row'))
    monkeypatch.setattr(pc, 'submit_with_context', submitted)
    vector = MagicMock()
    notify = MagicMock()
    monkeypatch.setattr(pc, 'save_structured_vector', vector)
    monkeypatch.setattr(pc, '_send_important_conversation_notification_if_needed', notify)
    disposition = []
    row = _historical(structured=Structured(title=''), status=ConversationStatus.processing, deferred=True)

    result = pc.process_conversation(
        'uid', 'en', row, trigger=trigger, derived_effects_disposition_observer=disposition.append
    )

    spies['get_structured'].assert_not_called()
    for key in ('extract_memories', 'extract_memories_inner', 'trigger_apps', 'assign_folder'):
        spies[key].assert_not_called()
    submitted.assert_not_called()
    vector.assert_not_called()
    notify.assert_not_called()
    assert disposition == [pc.DerivedEffectsDisposition.TERMINAL_NO_DERIVED_EFFECTS]
    payload = payloads[-1]
    assert payload['status'] == 'completed' and payload['deferred'] is False
    assert payload[pc.TERMINAL_NO_DERIVED_EFFECTS_FIELD] is True
    assert payload['summary_blocked_reason'] == 'historical_on_open'
    assert payload['processing_tier'] == 'historical'
    # The historical stand-in title owes no summary: it is not the server_minimum marker.
    assert result.structured.title and result.structured.title_provenance == 'historical_minimum'
    assert payload['structured']['title_provenance'] == 'historical_minimum'


def test_a_later_append_keeps_the_open_time_summary(monkeypatch, pc):
    spies = _spy_managed_effects(monkeypatch, pc)
    _forbid_funded_block(monkeypatch, pc)
    payloads = _capture_all_persists(monkeypatch, pc)
    summary = Structured(title='Opened earlier', overview='The summary written on open')
    pc.process_conversation('uid', 'en', _historical(structured=summary), trigger=ProcessingTrigger.SYNC_UPDATE)
    spies['get_structured'].assert_not_called()
    assert payloads[-1]['structured']['overview'] == 'The summary written on open'
    assert 'summary_blocked_reason' not in payloads[-1]


@pytest.mark.parametrize('trigger', OWNER, ids=lambda t: t.value)
def test_owner_triggers_generate_a_summary_with_no_derived_effects(monkeypatch, pc, trigger):
    monkeypatch.setattr(pc.funded_processing, 'enabled', lambda *_: False)
    spies = _spy_managed_effects(monkeypatch, pc)
    spies['get_structured'].return_value = (Structured(title='Real title', overview='A real summary'), False)
    completed = _stub_completed_for_normal_path(monkeypatch, pc)
    completed.sync_content_revision = 3
    payloads = _capture_all_persists(monkeypatch, pc)
    submitted = MagicMock(side_effect=AssertionError('no derived work for a historical row'))
    monkeypatch.setattr(pc, 'submit_with_context', submitted)
    explicit = MagicMock()
    monkeypatch.setattr(pc, 'complete_explicit', explicit)
    disposition = []

    pc.process_conversation(
        'uid', 'en', _historical(), trigger=trigger, derived_effects_disposition_observer=disposition.append
    )

    spies['get_structured'].assert_called_once()
    for key in ('extract_memories', 'extract_memories_inner', 'trigger_apps', 'assign_folder'):
        spies[key].assert_not_called()
    submitted.assert_not_called()
    assert payloads[-1][pc.TERMINAL_NO_DERIVED_EFFECTS_FIELD] is True
    assert disposition[-1] is pc.DerivedEffectsDisposition.TERMINAL_NO_DERIVED_EFFECTS
    # The open-time summary settles an outstanding sync hold inside the historical seam.
    explicit.assert_called_once_with('uid', completed, trigger)


def test_an_explicit_app_cannot_run_on_a_historical_row(monkeypatch, pc):
    monkeypatch.setattr(pc.funded_processing, 'enabled', lambda *_: False)
    spies = _spy_managed_effects(monkeypatch, pc)
    spies['get_structured'].return_value = (Structured(title='Real title', overview='A real summary'), False)
    _stub_completed_for_normal_path(monkeypatch, pc)
    _capture_all_persists(monkeypatch, pc)
    monkeypatch.setattr(pc, 'submit_with_context', MagicMock(side_effect=AssertionError('no derived work')))
    monkeypatch.setattr(pc, 'complete_explicit', MagicMock())
    update = MagicMock()
    monkeypatch.setattr(pc.conversations_db, 'update_conversation', update)
    app = MagicMock()

    pc.process_conversation(
        'uid', 'en', _historical(), trigger=ProcessingTrigger.USER_REPROCESS, app_id='template', explicit_app=app
    )

    spies['get_structured'].assert_called_once()
    spies['trigger_apps'].assert_not_called()
    update.assert_not_called()
    for key in ('extract_memories', 'extract_memories_inner', 'assign_folder'):
        spies[key].assert_not_called()


def test_a_non_historical_row_still_takes_the_funded_block(monkeypatch, pc):
    _spy_managed_effects(monkeypatch, pc)
    enabled = MagicMock(return_value=False)
    monkeypatch.setattr(pc.funded_processing, 'enabled', enabled)
    _stub_completed_for_normal_path(monkeypatch, pc)
    _capture_all_persists(monkeypatch, pc)
    monkeypatch.setattr(pc, 'submit_with_context', MagicMock())
    pc.process_conversation('uid', 'en', _existing_desktop(), trigger=ProcessingTrigger.SYNC_UPDATE)
    enabled.assert_called()


def test_the_historical_minimum_carries_its_own_stand_in_provenance():
    row = _existing_desktop()
    assert build_deterministic_minimum_structured(row, uid='uid').title_provenance == 'server_minimum'
    historical = build_deterministic_minimum_structured(row, uid='uid', historical=True)
    assert historical.title_provenance == 'historical_minimum'
    # A stand-in for the title rules, never the summary-debt or derived-effects marker.
    assert not pc_is_server_minimum(SimpleNamespace(structured=historical))


def test_the_open_time_summary_replaces_the_deterministic_title(monkeypatch, pc):
    # Real title path: title_for_stability and stable_title, no title mock.
    monkeypatch.setattr(pc, 'finish_home_salience', lambda uid, structured, conversation, **_: structured)
    monkeypatch.setattr(pc.notification_db, 'get_user_time_zone', lambda uid: None)
    row = _historical(transcript_segments=_existing_desktop().transcript_segments)
    row.structured = build_deterministic_minimum_structured(row, uid='uid', historical=True)
    stand_in = row.structured.title
    generated = Structured(title='Planning the spring garden beds', overview='We chose what to plant.')
    result = pc._get_conversation_obj('uid', generated, row, relevance_discarded=False)
    assert stand_in and result.structured.title == 'Planning the spring garden beds'


@pytest.mark.parametrize('fence', ['capture_group', 'smart_merge'])
def test_the_automatic_short_circuit_keeps_the_refresh_write_fences(monkeypatch, pc, fence):
    _forbid_funded_block(monkeypatch, pc)
    calls = []
    monkeypatch.setattr(
        pc.lifecycle_service, 'persist_processed_conversation', lambda uid, data, **kwargs: calls.append(kwargs) or True
    )
    kwargs = (
        {'capture_group_refresh_fence': ('group-1', 4, 'reservation-1')}
        if fence == 'capture_group'
        else {'smart_merge_refresh': (2, 'refresh-1')}
    )
    pc.process_conversation('uid', 'en', _historical(), trigger=ProcessingTrigger.SYNC_UPDATE, **kwargs)
    expected = (
        {'expected_capture_group': ('group-1', 4), 'capture_group_notes_refresh': ('group-1', 'reservation-1')}
        if fence == 'capture_group'
        else {'smart_merge_refresh': (2, 'refresh-1')}
    )
    assert calls == [expected]


@pytest.mark.parametrize(
    'mode, calls, deferred',
    [('deterministic', 0, False), ('title_emoji', 1, False), ('title_emoji_full_on_open', 1, True)],
)
def test_idle_automatic_trigger_skips_full_llm(monkeypatch, pc, mode, calls, deferred):
    from database import conversation_idle_policy as jobs
    import sys

    marker = dict(mode=mode, opened_at=None)
    row = _existing_desktop('idle-row').model_copy(update={'idle_backlog': marker})
    title = MagicMock(return_value=('Planning lunch', 'Unused overview'))
    monkeypatch.setitem(sys.modules, 'utils.sync.minimal_redrive', SimpleNamespace(generate_title=title))
    monkeypatch.setattr(jobs, 'idle_processing_policy', lambda *args, **kwargs: (marker, bool(calls)))
    spies = _spy_managed_effects(monkeypatch, pc)
    _forbid_funded_block(monkeypatch, pc)
    writes = _capture_all_persists(monkeypatch, pc)
    pc.process_conversation('uid', 'en', row, trigger=ProcessingTrigger.SYNC_UPDATE)
    assert title.call_count == calls
    assert writes[-1]['deferred'] is deferred
    assert writes[-1]['status'] == 'completed'
    for key in ('get_structured', 'extract_memories', 'extract_memories_inner', 'trigger_apps', 'assign_folder'):
        spies[key].assert_not_called()


@pytest.mark.parametrize(
    'mode, granted, trigger, switch',
    [
        ('title_emoji_full_on_open', True, ProcessingTrigger.FIRST_OPEN, 'on'),
        ('title_emoji_full_on_open', False, ProcessingTrigger.FIRST_OPEN, 'off'),
        ('title_emoji_full_on_open', False, ProcessingTrigger.USER_REPROCESS, 'on'),
        ('full', False, ProcessingTrigger.USER_REPROCESS, 'on'),
        ('full', False, ProcessingTrigger.MERGE, 'on'),
        ('full', True, ProcessingTrigger.FIRST_OPEN, 'on'),
        ('full', True, ProcessingTrigger.SYNC_UPDATE, 'on'),
    ],
)
def test_idle_open_exemption_checks_receipt_trigger_and_switch(monkeypatch, pc, mode, granted, trigger, switch):
    from datetime import datetime, timezone
    from database import conversation_idle_policy as jobs

    now = datetime.now(timezone.utc)
    marker = dict(mode=mode, opened_at=now)
    row = _existing_desktop('idle-row').model_copy(update={'idle_backlog': marker})
    monkeypatch.setattr(jobs, 'idle_processing_policy', lambda *args, **kwargs: (marker, False))
    monkeypatch.setenv('BATCH_IDLE_BACKLOG_OPEN_EXEMPT', switch)
    monkeypatch.setattr(pc.funded_processing, 'enabled', lambda *_: True)
    allowed = MagicMock(return_value=False)
    monkeypatch.setattr(pc.funded_processing, 'processing_allowed', allowed)
    spies = _spy_managed_effects(monkeypatch, pc)
    _stub_completed_for_normal_path(monkeypatch, pc)
    _capture_all_persists(monkeypatch, pc)
    monkeypatch.setattr(pc, 'submit_with_context', MagicMock())
    pc.process_conversation('uid', 'en', row, trigger=trigger, idle_first_open_at=now)
    assert bool(spies['get_structured'].call_count) == granted
    assert bool(allowed.call_count) != granted


def test_idle_model_factory_budget_is_owner_feature_and_invocation_scoped(monkeypatch):
    import contextvars
    from datetime import datetime, timezone
    from utils import funded_processing, generated_compute as compute
    from utils.conversations import historical_minimum
    from database import conversation_idle_policy as jobs

    now = datetime.now(timezone.utc)
    marker = dict(mode='title_emoji_full_on_open', opened_at=None, conversation_id='idle-row')
    row = _existing_desktop('idle-row').model_copy(update={'idle_backlog': marker})
    monkeypatch.setattr(jobs, 'idle_processing_policy', lambda *args, claim_title: (marker, claim_title))
    monkeypatch.setattr(compute, 'generated_compute_configured', lambda: True)
    monkeypatch.setattr(compute, 'execution_admission_enabled', lambda *args: True)
    monkeypatch.setattr(funded_processing, 'processing_allowed', lambda *args, **kwargs: False)
    monkeypatch.setattr(funded_processing, 'consent_allows', lambda *_: True)

    def allowed(uid, feature):
        return compute.generated_compute_allowed(uid, feature, allow_byok=False)

    with compute.idle_dispatch_scope('uid', row):
        historical_minimum.idle_policy('uid', row, ProcessingTrigger.SYNC_UPDATE, None)
        assert allowed('uid', 'sync_redrive_title')
        assert not allowed('uid', 'conversation_structure')
    marker['opened_at'] = now
    with compute.idle_dispatch_scope('uid', row):
        historical_minimum.idle_policy('uid', row, ProcessingTrigger.FIRST_OPEN, now)
        assert allowed('uid', 'conversation_structure')
        assert not allowed('other', 'conversation_structure')
        copy = contextvars.copy_context()
    assert not copy.run(allowed, 'uid', 'conversation_structure')


def test_a_held_backlog_summary_is_summary_only_on_an_ordinary_legacy_row(monkeypatch, pc):
    monkeypatch.setattr(pc.funded_processing, 'enabled', lambda *_: False)
    spies = _spy_managed_effects(monkeypatch, pc)
    spies['get_structured'].return_value = (Structured(title='Real title', overview='A real summary'), False)
    monkeypatch.setattr(pc, 'finish_home_salience', lambda uid, structured, conversation, **_: structured)
    monkeypatch.setattr(pc.notification_db, 'get_user_time_zone', lambda uid: None)
    payloads = _capture_all_persists(monkeypatch, pc)
    monkeypatch.setattr(pc, 'submit_with_context', MagicMock(side_effect=AssertionError('no derived work')))
    disposition = []

    result = pc.process_conversation(
        'uid',
        'en',
        _existing_desktop(),
        trigger=ProcessingTrigger.HELD_BACKLOG_SUMMARY,
        derived_effects_disposition_observer=disposition.append,
    )

    spies['get_structured'].assert_called_once()
    assert spies['get_structured'].call_args.kwargs['summary_app_selected'] is True  # first party only
    for key in ('extract_memories', 'extract_memories_inner', 'trigger_apps', 'assign_folder'):
        spies[key].assert_not_called()
    assert payloads[-1][pc.TERMINAL_NO_DERIVED_EFFECTS_FIELD] is True
    assert payloads[-1]['structured']['overview'] == 'A real summary'
    assert disposition[-1] is pc.DerivedEffectsDisposition.TERMINAL_NO_DERIVED_EFFECTS
    assert result.structured.overview == 'A real summary'
    # The persisted summary is what Home reads: the row is ready, not a stand-in to hide.
    from utils.conversations import home_step

    persisted = {**_existing_desktop().model_dump(mode='json'), **payloads[-1]}
    assert home_step.classify(persisted) == home_step.READY


def test_a_held_backlog_summary_refuses_an_unpriced_transcript_before_any_model_call(monkeypatch, pc):
    from config import held_backlog

    spies = _spy_managed_effects(monkeypatch, pc)
    payloads = _capture_all_persists(monkeypatch, pc)
    monkeypatch.setattr(held_backlog, 'MAX_TRANSCRIPT_CHARS', 10)
    row = _historical()
    assert sum(len(segment.text) for segment in row.transcript_segments) > 10
    with pytest.raises(held_backlog.OverBound):
        pc.process_conversation('uid', 'en', row, trigger=ProcessingTrigger.HELD_BACKLOG_SUMMARY)
    spies['get_structured'].assert_not_called()
    assert payloads == []
