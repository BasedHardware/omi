import os

"""Source provenance must not determine the input model used for summarization."""

import importlib
from contextlib import nullcontext
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from testing.import_isolation import stub_modules


@pytest.fixture(scope='module', autouse=True)
def _shaped_notes_enabled():
    """These suites exercise the notes writer, which is shaped-only after go-live."""
    os.environ['OMI_SHAPED_AGENT_MODE'] = 'on'
    yield
    os.environ.pop('OMI_SHAPED_AGENT_MODE', None)


@pytest.fixture(scope='module')
def stack():
    # Load names within the isolated fixture: other suites stub these modules.
    # Imports run during setup, outside the fast-unit call-phase CPU budget.
    with stub_modules({}):
        yield SimpleNamespace(
            process=importlib.import_module('utils.conversations.process_conversation'),
            models=importlib.import_module('models.conversation'),
            enums=importlib.import_module('models.conversation_enums'),
            structured=importlib.import_module('models.structured'),
            segments=importlib.import_module('models.transcript_segment'),
        )


@pytest.fixture
def processing(stack, monkeypatch):
    pc = stack.process
    monkeypatch.setattr(pc.notification_db, 'get_user_time_zone', lambda *_: 'UTC')
    monkeypatch.setattr(pc.users_db, 'get_user_language_preference', lambda *_: 'en')
    monkeypatch.setattr(pc, 'conversation_known_spellings', lambda *_: '')
    monkeypatch.setattr(pc, '_proposes_task_candidates', lambda *_: False)
    monkeypatch.setattr(pc, 'track_usage', lambda *_, **__: nullcontext())
    monkeypatch.setattr(pc, '_fetch_dedup_candidates_for_query', Mock(return_value=[]))
    monkeypatch.setattr(pc, 'decide_relevance', lambda **_: SimpleNamespace(discard=False, reason='kept'))
    return pc


@pytest.mark.parametrize('source', ['workflow', 'external_integration'])
@pytest.mark.parametrize('model_name', ['Conversation', 'CreateConversation'])
def test_segment_models_use_transcript_even_with_integration_provenance(
    stack, processing, monkeypatch, source, model_name
):
    now = datetime(2026, 10, 1, tzinfo=timezone.utc)
    segment = stack.segments.TranscriptSegment(
        id='segment-1',
        text='Synthetic transcript with enough workshop planning details to reach the real notes model',
        speaker='SPEAKER_00',
        is_user=False,
        start=0,
        end=10,
    )
    fields = dict(started_at=now, finished_at=now, source=source, transcript_segments=[segment])
    if model_name == 'Conversation':
        fields.update(id='segment-conversation', created_at=now, structured=stack.structured.Structured())
    conversation = getattr(stack.models, model_name)(**fields)
    assert not hasattr(conversation, 'text_source')
    transcript = Mock(return_value=('Synthetic transcript', '[segment-1] Synthetic transcript', {}))
    monkeypatch.setattr(processing, 'conversation_transcripts_for_llm', transcript)
    structured = stack.structured.Structured(title='Segment summary')
    notes = Mock(return_value=structured)
    prefix = Mock(return_value='Synthetic prefix')
    monkeypatch.setattr(processing, 'get_conversation_notes', notes)
    monkeypatch.setattr(processing, 'build_conversation_prompt_prefix', prefix)
    message = Mock(side_effect=AssertionError('Segment input reached message summarization'))
    monkeypatch.setattr(processing, 'get_message_structure', message)

    result, discarded = processing._get_structured('synthetic-uid', 'en', conversation)

    assert result is structured
    assert discarded is False
    transcript.assert_called_once_with('synthetic-uid', conversation, None)
    message.assert_not_called()
    notes.assert_called_once()
    processing._fetch_dedup_candidates_for_query.assert_called_once_with(
        'synthetic-uid', 'Synthetic transcript', conversation
    )
    assert prefix.call_args.kwargs['transcript_segment_ids'] == ['segment-1']


@pytest.mark.parametrize('source', ['workflow', 'external_integration'])
@pytest.mark.parametrize('text_source', ['audio', 'message', 'other'])
def test_external_create_models_keep_text_summarization(stack, processing, monkeypatch, source, text_source):
    now = datetime(2026, 10, 1, tzinfo=timezone.utc)
    conversation = stack.models.ExternalIntegrationCreateConversation(
        started_at=now,
        source=source,
        text='Synthetic integration input',
        text_source=getattr(stack.enums.ExternalIntegrationConversationSource, text_source),
        text_source_spec='synthetic',
    )
    transcript = Mock(side_effect=AssertionError('External create input reached segment summarization'))
    monkeypatch.setattr(processing, 'conversation_transcripts_for_llm', transcript)
    structured = stack.structured.Structured(title='External summary')
    providers = {}
    for name in (
        'get_conversation_notes',
        'get_message_structure',
        'summarize_experience_text',
    ):
        providers[name] = Mock(return_value=structured)
        monkeypatch.setattr(processing, name, providers[name])
    prefix = Mock(return_value='Synthetic prefix')
    monkeypatch.setattr(processing, 'build_conversation_prompt_prefix', prefix)

    result, discarded = processing._get_structured('synthetic-uid', 'en', conversation)

    assert result is structured
    assert discarded is False
    transcript.assert_not_called()
    expected = {
        'audio': 'get_conversation_notes',
        'message': 'get_message_structure',
        'other': 'summarize_experience_text',
    }[text_source]
    providers[expected].assert_called_once()
    for name, provider in providers.items():
        if name != expected:
            provider.assert_not_called()
    if text_source == 'audio':
        assert prefix.call_args.kwargs['transcript'] == conversation.text
        processing._fetch_dedup_candidates_for_query.assert_called_once_with(
            'synthetic-uid', conversation.text, conversation
        )
    else:
        processing._fetch_dedup_candidates_for_query.assert_not_called()
        assert providers[expected].call_args.args[0] == conversation.text
        if text_source == 'message':
            assert providers[expected].call_args.args[4] == conversation.text_source_spec
        elif text_source == 'other':
            assert providers[expected].call_args.args[1] == conversation.text_source_spec


def _blank_capture(stack):
    now = datetime(2026, 10, 1, 18, 0, tzinfo=timezone.utc)
    return stack.models.Conversation(
        id='blank-capture',
        created_at=now,
        started_at=now,
        finished_at=now,
        structured=stack.structured.Structured(),
        transcript_segments=[
            stack.segments.TranscriptSegment(
                id='seg-blank', text='   ', speaker='SPEAKER_00', speaker_id=0, is_user=True, start=0, end=3
            )
        ],
        source='omi',
        status='processing',
    )


@pytest.mark.parametrize(
    'trigger_name, icon',
    [
        ('CAPTURE_END', {}),
        ('SYNC_UPDATE', {}),
        ('SYNC_UPDATE', {'emoji': '🎙️'}),
    ],
    ids=['capture-end', 'sync-default-icon', 'sync-stored-icon'],
)
def test_empty_capture_is_rule_discarded_before_the_notes_model(stack, processing, monkeypatch, trigger_name, icon):
    from unittest.mock import Mock

    from models import conversation_emoji
    from routers.sync_finalization_reference import _empty_discard_home
    from utils.conversations import transcript_for_llm
    from utils.conversations.relevance import decide_relevance
    from utils.home_feed import projection

    choose = Mock(side_effect=['🧠', '🎉'])
    monkeypatch.setattr(conversation_emoji, 'choice', choose)
    monkeypatch.setattr(projection, 'seal_display', lambda _uid, card: card)

    conversation = stack.models.Conversation(
        id='empty-capture',
        created_at=datetime(2026, 10, 1, tzinfo=timezone.utc),
        started_at=datetime(2026, 10, 1, tzinfo=timezone.utc),
        finished_at=datetime(2026, 10, 1, tzinfo=timezone.utc),
        structured=stack.structured.Structured(**icon),
        transcript_segments=[],
        source='omi',
        status='processing',
    )
    monkeypatch.setattr(transcript_for_llm, 'get_user_name', lambda *_args, **_kwargs: 'User')
    monkeypatch.setattr(processing, 'decide_relevance', decide_relevance)
    monkeypatch.setattr(processing, 'calendar_overlap_retains_conversation', lambda *_args: False)
    notes = Mock(side_effect=AssertionError('empty capture reached the notes model'))
    monkeypatch.setattr(processing, 'get_conversation_notes', notes)
    decisions = []
    structured, discarded = processing._get_structured(
        'synthetic-uid',
        'en',
        conversation,
        trigger=getattr(processing.ProcessingTrigger, trigger_name),
        relevance_observer=decisions.append,
    )

    assert discarded is True
    emoji, home = _empty_discard_home('synthetic-uid', conversation.model_dump(), {'recorded_start': None})
    assert [set(call.args[0]) for call in choose.call_args_list] == [{'🧠', '🎉'}, {'🧠', '🎉'}]
    assert structured.emoji == '🧠'
    assert emoji == home['home_display']['emoji'] == '🎉'
    notes.assert_not_called()
    assert [(d.verdict, d.decided_by, d.reason) for d in decisions] == [('discard', 'rule', 'empty_transcript')]


def test_restored_blank_capture_keeps_deterministic_title_without_a_model_call(stack, processing, monkeypatch):
    """A user-restored capture whose transcript renders only structural headers
    keeps through the real relevance path, never reaches the model, and lands on
    the deterministic minimum title instead of a provider error."""
    from unittest.mock import Mock

    from utils.conversations import transcript_for_llm
    from utils.conversations.relevance import decide_relevance
    from utils.llm import conversation_processing as notes_module

    conversation = _blank_capture(stack)
    monkeypatch.setattr(transcript_for_llm, 'get_user_name', lambda *_args, **_kwargs: 'User')
    monkeypatch.setattr(processing, 'decide_relevance', decide_relevance)
    monkeypatch.setattr(processing, 'relevance_arm', lambda *_args: 'nano')
    monkeypatch.setattr(processing, 'calendar_overlap_retains_conversation', lambda *_args: False)
    get_llm = Mock(side_effect=AssertionError('content-free capture reached the notes model'))
    monkeypatch.setattr(notes_module, 'get_llm', get_llm)

    decisions = []
    structured, discarded = processing._get_structured(
        'synthetic-uid',
        'en',
        conversation,
        user_kept=True,
        relevance_observer=decisions.append,
    )

    assert discarded is False
    assert structured.title == ''
    assert [(d.verdict, d.decided_by, d.reason) for d in decisions] == [('keep', 'user', 'restored')]
    get_llm.assert_not_called()

    restored = processing._get_conversation_obj(
        'synthetic-uid', structured, conversation, relevance_discarded=discarded
    )
    assert restored.discarded is False
    assert restored.structured.title.startswith('Recording · ')


@pytest.mark.parametrize('model_name', ['Conversation', 'CreateConversation'])
@pytest.mark.parametrize('output_kind', ['notes', 'minimum'])
def test_completed_boundary_finalizes_salience(stack, processing, monkeypatch, model_name, output_kind):
    from utils.conversations import relevance_salience as contract
    from models.speaker_evidence import SpeakerEvidence, VoiceCluster

    now = datetime(2026, 10, 1, tzinfo=timezone.utc)
    rows = [
        stack.segments.TranscriptSegment(
            id=f's{i}',
            text='Synthetic broadcast. Synthetic broadcast.',
            speaker_id=i % 2,
            is_user=output_kind == 'notes' and i % 2 == 0,
            start=i * 2,
            end=i * 2 + 1,
        )
        for i in range(4)
    ]
    fields = dict(started_at=now, finished_at=now, transcript_segments=rows)
    if model_name == 'Conversation':
        fields.update(id='synthetic-salience', created_at=now, structured=stack.structured.Structured())
    capture = getattr(stack.models, model_name)(**fields)
    ev = SpeakerEvidence(
        status='resolved',
        policy_version='synthetic',
        clusters=[
            VoiceCluster(id=f'v{i}', segment_ids=[s.id for s in rows if s.speaker_id == i], speech_seconds=2)
            for i in range(2)
        ],
    )
    monkeypatch.setattr(contract, 'get_evidence', lambda *_: ev)
    note = (
        stack.structured.Structured(title='Synthetic note', salience='background')
        if output_kind == 'notes'
        else stack.structured.Structured(title='Synthetic minimum', title_provenance='server_minimum')
    )
    result = processing._get_conversation_obj('synthetic-account', note, capture, relevance_discarded=False)
    assert result.structured.salience == ('highlight' if output_kind == 'notes' else 'background')
    assert result.discarded is False


@pytest.fixture(autouse=True)
def _isolated_relevance_policy(monkeypatch):
    # This legacy model/input fixture has no episode or neighbor database.
    monkeypatch.setenv('CONVERSATION_OCCASION_RELEVANCE_ENABLED', 'false')


@pytest.mark.parametrize('marked', [False, True])
def test_first_open_summary_replaces_preview_in_returned_conversation(stack, processing, monkeypatch, marked):
    now = datetime(2026, 10, 1, tzinfo=timezone.utc)
    speech = 'We should review the pilot budget before Friday'
    row = stack.models.Conversation(
        id='synthetic-preview',
        created_at=now,
        started_at=now,
        finished_at=now,
        transcript_segments=[stack.segments.TranscriptSegment(text=speech, is_user=False, start=0, end=5)],
        structured=stack.structured.Structured(
            title=' '.join(speech.split()[:8]),
            **({'title_provenance': 'server_minimum'} if marked else {}),
        ),
    )
    monkeypatch.setattr(processing, 'finish_home_salience', lambda uid, note, *args, **kw: note)
    note = stack.structured.Structured(title='Pilot budget approval', overview='Approval is due Friday.')
    result = processing._get_conversation_obj('synthetic-account', note, row, relevance_discarded=False)
    assert result.structured.title == 'Pilot budget approval'
    changed = stack.structured.Structured(title='New headline wording', overview='Approval is due Friday.')
    result = processing._get_conversation_obj('synthetic-account', changed, result, relevance_discarded=False)
    assert result.structured.title == 'Pilot budget approval'
