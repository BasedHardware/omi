"""Invented regressions for deterministic post-model Dream quality policy."""

import asyncio
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from database import dream_feedback, dream_store, review_changes, review_store
from models.dream_edit import Edit
from models.dream_agent import Feedback
from models.dream_edit import Term
from utils.agent_capabilities import tools as dream_tools
from utils.agent_capabilities import guards as dream_guards

SPEECH = (
    'We will build a solar powered toy boat for the garden basin. '
    'The hull needs paint and the panel needs testing before Saturday. '
    'Our group will bring water and tools then check the steering and photograph the first launch together.'
)


def row(**fields):
    return {'structured': {'title': '', 'overview': '', **fields}, 'transcript_segments': [{'text': SPEECH}]}


def edit(kind='title', after='Solar powered toy boat', before=''):
    return Edit(
        kind=kind,
        target='conversations/c1',
        before=before,
        after=after,
        reason='Invented',
        evidence=['conversations/c1'],
    )


def feedback(text, component='transcription'):
    return Feedback(
        component=component,
        failure_class='spelling',
        severity='warning',
        count=1,
        latency_ms=0,
        error_rate=0,
        reproduction=text,
    )


@pytest.mark.parametrize('kind', ['title', 'overview'])
def test_nonempty_fields_cannot_be_rewritten_even_if_claimed_contradicted(kind):
    current = '## Garden launch\n\n- Paint and test the boat.' if kind == 'overview' else 'Untitled'
    assert dream_guards.summary_rejection(edit(kind, before=current), row(**{kind: current})) == 'nonempty_field'


@pytest.mark.parametrize('speech', [None, '', 'um yes', 'word ' * 39])
@pytest.mark.parametrize('kind', ['title', 'overview'])
def test_sparse_conversations_never_gain_placeholders(kind, speech):
    source = row()
    source['transcript_segments'] = [{'text': speech}]
    assert (
        dream_guards.summary_rejection(
            edit(kind, 'Missing Title' if kind == 'title' else 'This conversation has no discernible content.'), source
        )
        == 'insufficient_speech'
    )


def test_threshold_counts_across_segments_and_is_configurable(monkeypatch):
    source = row()
    source['transcript_segments'] = [{'text': 'solar ' * 20}, {'text': 'boat ' * 20}]
    assert dream_guards.summary_rejection(edit(), source) is None
    monkeypatch.setattr(dream_guards, 'MIN_SUMMARY_TRANSCRIPT_WORDS', 41)
    assert dream_guards.summary_rejection(edit(), source) == 'insufficient_speech'


@pytest.mark.parametrize(
    'text',
    [
        'Missing Title',
        'Untitled garden conversation',
        'Unknown boat subject',
        'No content available',
        'No discernible speech',
        'Conversation',
        'N/A',
        'Không có tiêu đề',
        'Không rõ nội dung',
        'Chưa có tiêu đề',
        'This conversation has no discernible content.',
        'The title is missing.',
        'Toy boat',
        'No meaningful discussion recorded',
        'Title updated from transcript',
        'Chưa xác định chủ đề',
    ],
)
def test_placeholder_and_meta_titles_rejected(text):
    assert dream_guards.summary_rejection(edit(after=text), row()) == 'placeholder'


def test_unrelated_title_rejected_and_grounding_is_accent_insensitive():
    assert dream_guards.summary_rejection(edit(after='Quantum particle experiments'), row()) == 'ungrounded'
    source = row()
    source['transcript_segments'] = [{'text': 'Chúng ta trồng rau trên ban công. ' * 6}]
    assert dream_guards.summary_rejection(edit(after='Trong rau tren ban cong'), source) is None


@pytest.mark.parametrize(
    'after,expected',
    [
        ('Boat is ready.', 'placeholder'),
        ('## Boat launch\n\nThe group will test the solar powered boat tomorrow.', 'overview_format'),
        ('The group will test the solar powered boat tomorrow in the basin.', 'overview_format'),
        ('## Boat launch\n- The solar boat will be tested tomorrow in a basin.', 'overview_format'),
        ('## Boat launch\n\n- The solar boat will be tested tomorrow in a basin.', None),
    ],
)
def test_overviews_require_long_enough_markdown_sections(after, expected):
    assert dream_guards.summary_rejection(edit('overview', after, before=' \n'), row(overview=' \n')) == expected


def test_visible_sections_are_not_erased_when_overview_is_blank():
    assert (
        dream_guards.summary_rejection(
            edit('overview', '## Solar boat\n\n- We will test the solar boat in the basin tomorrow.'),
            row(sections=[{'heading': 'Good notes', 'body_markdown': '- The boat is ready.'}]),
        )
        == 'nonempty_field'
    )


@pytest.mark.parametrize(
    'text',
    [
        'Mixed English/Vietnamese speech causes transcription failure.',
        'Non-English words should be translated.',
        'Code-switching causes a defect.',
        'Bilingual speech appears in the transcript.',
        'Translation failed.',
        'Lỗi ngôn ngữ trong bản chép.',
        'Không nhận dạng tiếng Việt.',
        'Can dich sang tieng Anh.',
        'Lời nói song ngữ bị trộn.',
    ],
)
def test_language_is_never_feedback_defect(text):
    assert dream_guards.feedback_rejection(feedback(text)) == 'language_not_defect'
    with pytest.raises(ValueError, match='language_not_defect'):
        dream_feedback.validate(feedback(text), {}, [])


@pytest.mark.parametrize(
    'text',
    [
        'conversations/abcdef12',
        'memory_items/deadbeef-1234',
        'abcdef12-3456-7890-abcd-1234567890ab',
        'CONVERSATIONS/ABCDEF12',
    ],
)
def test_generic_refs_and_uuids_rejected_even_if_not_in_input(text):
    assert dream_guards.feedback_rejection(feedback(text)) == 'ref_leak'
    with pytest.raises(ValueError, match='ref_leak'):
        dream_feedback.validate(feedback(text), {}, [])


def test_apply_rechecks_quality_before_journaling(monkeypatch):
    source = row()
    monkeypatch.setattr(review_changes, 'agent_change_allowed', lambda *a: True)
    monkeypatch.setattr(review_changes, 'record_agent_change', lambda *a, **k: pytest.fail('unsafe journal'))
    with pytest.raises(ValueError, match='agent_summary_ungrounded'):
        dream_tools.apply_edit('invented', edit(after='Quantum particle experiments'), {'conversations/c1': source})


def test_whitespace_title_is_preserved_but_whitespace_overview_is_empty():
    assert dream_guards.summary_rejection(edit(before='   '), row(title='   ')) == 'nonempty_field'
    assert (
        dream_guards.summary_rejection(
            edit('overview', '## Boat launch\n\n- The solar boat will be tested tomorrow in a basin.', before='   '),
            row(overview='   '),
        )
        is None
    )


def test_valid_feedback_survives_policy_but_existing_privacy_gate_remains():
    item = feedback('invented widget disappears after processing.', 'notes')
    assert dream_guards.feedback_rejection(item) is None
    with pytest.raises(ValueError, match='feedback_input_overlap'):
        dream_feedback.validate(item, {'text': 'invented widget disappears after processing.'}, [])


@pytest.mark.parametrize(
    'after',
    [
        'This conversation has no discernible content and no information to summarize.',
        '## Không có nội dung\n\n- Không rõ chủ đề vì chưa có thông tin trong bản ghi.',
    ],
)
def test_long_placeholder_overviews_are_rejected(after):
    assert dream_guards.summary_rejection(edit('overview', after), row()) == 'placeholder'


def test_info_severity_is_not_failure_even_with_a_failure_class():
    item = feedback('invented heading dropped.', 'notes').model_copy(update={'severity': 'info'})
    assert dream_guards.feedback_rejection(item) == 'not_a_failure'
    with pytest.raises(ValueError, match='not_a_failure'):
        dream_feedback.store('invented', item, {}, [], firestore_client=None)


def test_a_deleting_account_stores_no_feedback(monkeypatch):
    monkeypatch.setenv('DREAM_AGENT_FEEDBACK_SALT', 's' * 32)
    monkeypatch.setattr(dream_feedback, 'account_deletion_blocks_user_work', lambda *a, **k: True)
    client = SimpleNamespace(collection=lambda name: pytest.fail('wrote for a deleting account'))
    item = feedback('Synthetic empty heading remains blank after processing.', 'notes')
    with pytest.raises(ValueError, match='feedback_account_deleting'):
        dream_feedback.store('invented', item, {}, [], firestore_client=client)


@pytest.mark.parametrize(
    'text',
    [
        'The invented transcript is accurate and does not require any edits.',
        'The sample is fine.',
        'Everything looks correct.',
        'No issues were found.',
        'No errors in the sample.',
        'The sample does not need corrections.',
        "The sample doesn't require any edits.",
        'Accurate sample transcription.',
        'The sample accurately captures the test utterance.',
        'All good.',
        'Bản chép chính xác và không cần chỉnh sửa.',
        'Mọi thứ đều ổn.',
        'Không có vấn đề nào.',
        'Không có lỗi trong bản ghi.',
        'Khong can bat ky chinh sua nao.',
        'Nội dung hoàn toàn chính xác.',
        'Chính xác hoàn toàn.',
    ],
)
def test_english_and_vietnamese_positive_assurances_are_not_failures(text):
    item = feedback(text, 'notes')
    assert dream_guards.feedback_rejection(item) == 'not_a_failure'
    with pytest.raises(ValueError, match='not_a_failure'):
        dream_feedback.validate(item, {}, [])


@pytest.mark.parametrize(
    'text',
    [
        'The invented transcript is not accurate.',
        'The invented transcript is inaccurate.',
        'Bản chép không chính xác.',
        'An invented heading disappears after processing.',
    ],
)
def test_actual_failure_descriptions_survive_non_failure_guard(text):
    assert dream_guards.feedback_rejection(feedback(text, 'notes')) is None


TASK_TIME = '2026-01-10T00:00:00Z'
LATER_TIME = '2026-01-11T00:00:00Z'


def task_edit(kind='close_task', evidence=None):
    return Edit(
        kind=kind,
        target='action_items/t1',
        reason='Invented completion evidence',
        evidence=evidence or ['conversations/later'],
    )


def task_records(**fields):
    return {
        'action_items/t1': {'created_at': TASK_TIME, 'updated_at': TASK_TIME, 'conversation_id': 'source', **fields},
        'conversations/source': {'created_at': '2026-01-01T00:00:00Z', 'updated_at': LATER_TIME},
        'conversations/later': {'created_at': LATER_TIME},
    }


@pytest.mark.parametrize('time', [None, '', 'unknown', 123, TASK_TIME, '2026-01-09T23:59:59Z'])
def test_task_evidence_requires_known_strictly_newer_time(time):
    records = task_records()
    records['conversations/later'] = {'created_at': time}
    assert dream_guards.task_rejection(task_edit(), records['action_items/t1'], records) == 'stale_task_evidence'


@pytest.mark.parametrize(
    'fields',
    [
        {'updated_at': LATER_TIME},
        {'created_at': None, 'updated_at': None},
        {'created_at': 'invalid'},
        {'updated_at': 'invalid'},
    ],
)
def test_task_evidence_must_postdate_latest_known_task_state(fields):
    records = task_records(**fields)
    assert dream_guards.task_rejection(task_edit(), records['action_items/t1'], records) == 'stale_task_evidence'


def test_task_creation_and_update_are_both_fences():
    records = task_records(created_at=LATER_TIME, updated_at=TASK_TIME)
    assert dream_guards.task_rejection(task_edit(), records['action_items/t1'], records) == 'stale_task_evidence'


def test_old_conversation_metadata_refresh_is_not_new_evidence():
    records = task_records()
    records['conversations/later'] = {'created_at': TASK_TIME, 'updated_at': LATER_TIME}
    assert dream_guards.task_rejection(task_edit(), records['action_items/t1'], records) == 'stale_task_evidence'


def test_provenance_source_is_excluded_even_without_legacy_conversation_id():
    records = task_records(conversation_id=None, provenance=[{'kind': 'conversation', 'id': 'later'}])
    assert dream_guards.task_rejection(task_edit(), records['action_items/t1'], records) == 'stale_task_evidence'


def test_screen_capture_and_native_datetime_evidence_are_supported():
    records = task_records(created_at=datetime(2026, 1, 10), updated_at=None)
    records['screen/s1'] = {'timestamp': LATER_TIME}
    assert dream_guards.task_rejection(task_edit(evidence=['screen/s1']), records['action_items/t1'], records) is None
    records['conversations/later']['created_at'] = datetime(2026, 1, 11, tzinfo=timezone.utc)
    assert dream_guards.task_rejection(task_edit(), records['action_items/t1'], records) is None


@pytest.mark.parametrize(
    'age_days,expected', [(0, 'task_too_recent'), (6, 'task_too_recent'), (7, 'task_too_recent'), (8, None)]
)
def test_retirement_requires_more_than_seven_days(age_days, expected):
    records = task_records()
    now = datetime(2026, 1, 10, tzinfo=timezone.utc) + timedelta(days=age_days)
    assert (
        dream_guards.task_rejection(task_edit('retire_task'), records['action_items/t1'], records, now=now) == expected
    )


def test_retirement_requires_creation_time_even_with_known_update():
    records = task_records(created_at=None)
    assert (
        dream_guards.task_rejection(task_edit('retire_task'), records['action_items/t1'], records) == 'task_too_recent'
    )


@pytest.mark.parametrize('word', ['garden gate', 'garden-gate', 'jardín', 'qubit'])
def test_compounds_and_specialized_terms_are_not_common_single_words(word):
    assert dream_guards.vocabulary_rejection(Term(kind='jargon', spelling=word, evidence=['conversations/c1'])) is None


def test_apply_rechecks_task_policy_before_any_journal_or_storage(monkeypatch):
    records = task_records(updated_at=LATER_TIME)
    monkeypatch.setattr(review_changes, 'agent_change_allowed', lambda *a: pytest.fail('unsafe task reached journal'))
    with pytest.raises(ValueError, match='agent_stale_task_evidence'):
        dream_tools.apply_edit('invented', task_edit(), records)


def test_close_with_independent_evidence_uses_reversible_journal_and_fences_current_task(monkeypatch):
    records = task_records()
    raw = deepcopy(records['action_items/t1'])
    ref = SimpleNamespace(get=lambda: SimpleNamespace(to_dict=lambda: raw))
    monkeypatch.setattr(
        review_store,
        'user',
        lambda *a: SimpleNamespace(collection=lambda *a: SimpleNamespace(document=lambda *a: ref)),
    )
    monkeypatch.setattr(dream_tools, 'get_task_workflow_control', lambda *a: SimpleNamespace(account_generation=0))
    monkeypatch.setattr(review_changes, 'agent_change_allowed', lambda *a: True)
    writes = []
    monkeypatch.setattr(review_changes, 'record_agent_change', lambda *a, **k: writes.append((a, k)))
    assert dream_tools.apply_edit('invented', task_edit(), records) == 'applied'
    args, kwargs = writes[0]
    assert args[2][0].patch['status'] == 'completed'
    assert kwargs['expected_documents'] == {'t1': raw}
    # A changed source must fail the policy even when its updated_at was not refreshed.
    raw['conversation_id'] = 'later'
    with pytest.raises(ValueError, match='agent_stale_task_evidence'):
        dream_tools.apply_edit('invented', task_edit(), records)
    assert len(writes) == 1
