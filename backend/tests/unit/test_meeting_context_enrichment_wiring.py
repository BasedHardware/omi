"""Production wiring for pre-summarization meeting identity.

`test_meeting_context_resolution.py` covers the pure selection/ordering rules.
This file exercises `process_conversation._enrich_meeting_context` itself, so a
future refactor cannot leave the resolver correct but unreachable — the original
defect was reachability, not logic: the only lookup was a Redis mapping that is
never written for most desktop conversations.

`process_conversation` is loaded through the sanctioned `stub_modules` +
`load_module_fresh` seam (`backend/docs/test_isolation.md`) so nothing stub-fed
leaks into other test modules.
"""

import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from types import ModuleType
from unittest.mock import MagicMock, patch

import pytest

from models.calendar_context import CalendarMeetingContext, MeetingParticipant
from testing.import_isolation import AutoMockModule, load_module_fresh, stub_modules

os.environ.setdefault(
    'ENCRYPTION_SECRET',
    'omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv',
)

BACKEND_DIR = Path(__file__).resolve().parents[2]

CONVERSATION_START = datetime(2026, 8, 18, 19, 29, tzinfo=timezone.utc)
CONVERSATION_END = datetime(2026, 8, 18, 19, 58, tzinfo=timezone.utc)

_STUBBED = [
    'anthropic',
    'av',
    'database._client',
    'database.firestore_read_metrics',
    'database.cache',
    'database.redis_db',
    'database.conversations',
    'database.memories',
    'database.short_term_memories',
    'database.action_items',
    'database.folders',
    'database.users',
    'database.user_usage',
    'database.vector_db',
    'database.chat',
    'database.apps',
    'database.goals',
    'database.notifications',
    'database.trends',
    'database.calendar_meetings',
    'database.screen_activity',
    'database.auth',
    'deepgram',
    'firebase_admin',
    'firebase_admin.messaging',
    'firebase_admin.auth',
    'google.cloud.firestore',
    'google.cloud.firestore_v1',
    # Real code imports Or from this submodule; a plain stub parent cannot serve submodules.
    'google.cloud.firestore_v1.base_query',
    'langchain_core',
    'langchain_core.output_parsers',
    'langchain_core.callbacks',
    'langchain_core.language_models',
    'langchain_core.prompts',
    'langchain_core.runnables',
    'langchain_core.tools',
    'langchain_openai',
    'openai',
    'pinecone',
    'pytz',
    'tiktoken',
    'typesense',
    'modal',
    'utils.cloud_tasks',
    'utils.other.storage',
    'utils.webhooks',
    'utils.task_sync',
    'utils.analytics',
    'utils.llm.memories',
    'utils.llm.conversation_processing',
    'utils.llm.external_integrations',
    'utils.llm.trends',
    'utils.llm.goals',
    'utils.llm.chat',
    'utils.llm.clients',
    'utils.llm.usage_tracker',
    'utils.conversations.factory',
    'utils.conversations.subjects',
    'utils.conversations.transcript_chunks',
    'utils.conversations.calendar_linking',
    'utils.notifications',
    'utils.apps',
    'utils.executors',
    'utils.subscription',
    'utils.task_intelligence.workstream_association',
]

pc = None


@pytest.fixture(scope='module', autouse=True)
def _loaded_process_conversation():
    global pc
    fakes: dict[str, ModuleType | None] = {}
    for name in _STUBBED:
        module = AutoMockModule(name)
        if name == 'langchain_core' or name.startswith('langchain_core.'):
            module.__path__ = []  # type: ignore[attr-defined]
        fakes[name] = module

    import hashlib
    import uuid as uuid_mod

    def _document_id_from_seed(seed: str) -> str:
        return str(uuid_mod.UUID(hashlib.sha256(seed.encode()).hexdigest()[:32]))

    fakes['database._client'].document_id_from_seed = _document_id_from_seed  # type: ignore[attr-defined]

    with stub_modules(fakes):
        # `calendar_linking` is stubbed, so the real coroutine never runs; the module
        # only needs the names to exist at import time.
        module = load_module_fresh(
            'utils.conversations.process_conversation',
            str(BACKEND_DIR / 'utils' / 'conversations' / 'process_conversation.py'),
        )
        pc = module
        try:
            yield module
        finally:
            pc = None
            sys.modules.pop('utils.conversations.process_conversation', None)


def _desktop_conversation():
    from models.conversation import Conversation
    from models.conversation_enums import ConversationSource
    from models.structured import Structured

    return Conversation(
        id='ff8b9998-1169-5c66-9998-8af7837045d9',
        created_at=CONVERSATION_START,
        started_at=CONVERSATION_START,
        finished_at=CONVERSATION_END,
        structured=Structured(),
        # Meeting-treatment eligibility (#11832) is the authority for desktop meeting-role
        # conversations, so a realistic fixture must clear it on the measurement the policy
        # uses: a transcript span of at least 5 minutes. The 29-minute capture window alone
        # is not a qualifying duration (#4056).
        transcript_segments=_qualifying_segments(),
        source=ConversationSource.desktop,
        external_data={'conversation_role': 'meeting'},
    )


def _qualifying_segments(seconds: float = 360.0):
    from models.transcript_segment import TranscriptSegment

    return [
        TranscriptSegment(
            id='seg-1',
            text='Talking for long enough to earn meeting treatment.',
            speaker='SPEAKER_00',
            speaker_id=0,
            is_user=True,
            start=0.0,
            end=seconds,
        )
    ]


def _ineligible_conversation():
    """A desktop meeting-role conversation the finalization policy rules out (too short)."""
    conversation = _desktop_conversation()
    conversation.finished_at = CONVERSATION_START
    conversation.transcript_segments = []
    return conversation


def _meeting_record():
    return {
        'id': 'doc-evt',
        'calendar_event_id': 'evt-scaling-forever',
        'title': 'Scaling Forever sync',
        'start_time': datetime(2026, 8, 18, 19, 30, tzinfo=timezone.utc),
        'end_time': datetime(2026, 8, 18, 20, 0, tzinfo=timezone.utc),
        'duration_minutes': 30,
        'participants': [{'name': 'David Zhang'}, {'name': 'Ash', 'email': 'ash@example.com'}],
        'calendar_source': 'macos_calendar',
    }


def _enrich(conversation, *, meetings=None, mapped_id=None, mapped_meeting=None, env=None):
    """Run the production enrichment with the Firestore/Redis reads faked."""
    range_calls: list[tuple] = []

    def _get_meetings_in_time_range(uid, start, end):
        range_calls.append((uid, start, end))
        return list(meetings or [])

    with (
        patch.dict(os.environ, env or {}, clear=False),
        patch.object(pc.redis_db, 'get_conversation_meeting_id', return_value=mapped_id),
        patch.object(pc.calendar_db, 'get_meeting', return_value=mapped_meeting),
        patch.object(pc.calendar_db, 'get_meetings_in_time_range', side_effect=_get_meetings_in_time_range),
    ):
        pc._enrich_meeting_context('uid-meeting', conversation)
    return range_calls


def _stored_context(conversation):
    raw = (conversation.external_data or {}).get('calendar_meeting_context')
    return CalendarMeetingContext(**raw) if raw else None


class TestTimeOverlapReachesTheConversation:
    def test_stored_meeting_populates_context_without_any_redis_mapping(self):
        conversation = _desktop_conversation()
        _enrich(conversation, meetings=[_meeting_record()])

        context = _stored_context(conversation)
        assert context is not None, 'the conversation reached summarization with no identity metadata'
        assert context.title == 'Scaling Forever sync'
        assert [p.name for p in context.participants] == ['David Zhang', 'Ash']
        assert context.calendar_source == 'macos_calendar'

    def test_an_ineligible_desktop_meeting_spends_no_provider_lookups(self):
        """A short or silent call still opens as a meeting; enrichment must not pay for it.

        conversation_role is open-time identity, not the treatment decision (#11832), so the
        authoritative finalization policy gates enrichment for desktop meeting-role
        conversations. Otherwise a 90-second call costs a Google Calendar read, a
        screen-activity query, and a stored-meetings row for something that never becomes a
        meeting."""
        conversation = _ineligible_conversation()
        calls = _enrich(conversation, meetings=[_meeting_record()])

        assert calls == [], 'an ineligible conversation triggered a stored-meeting range query'
        assert _stored_context(conversation) is None

    def test_a_short_call_inside_a_long_socket_spends_no_provider_lookups(self):
        """The capture-session window is not the call length (#4056).

        `started_at` is the live-socket streaming origin, so a 90-second call that began 29
        minutes into the socket cleared the wall-window gate and paid for a Google Calendar
        read plus a screen-activity query that the final treatment verdict (transcript span)
        then discards."""
        conversation = _desktop_conversation()
        conversation.transcript_segments = _qualifying_segments(90.0)

        calls = _enrich(conversation, meetings=[_meeting_record()])

        assert calls == [], 'a short call inside a long socket triggered provider lookups'
        assert _stored_context(conversation) is None

    def test_the_time_range_query_brackets_the_conversation_window(self):
        conversation = _desktop_conversation()
        calls = _enrich(conversation, meetings=[])

        assert len(calls) == 1
        _, start, end = calls[0]
        assert start < CONVERSATION_START
        assert end > CONVERSATION_END

    def test_an_exact_mapping_short_circuits_the_range_query(self):
        conversation = _desktop_conversation()
        calls = _enrich(conversation, mapped_id='doc-evt', mapped_meeting=_meeting_record())

        assert calls == []
        assert _stored_context(conversation).calendar_event_id == 'evt-scaling-forever'

    def test_client_supplied_context_is_kept_and_enriched(self):
        conversation = _desktop_conversation()
        conversation.external_data = {
            'conversation_role': 'meeting',
            'calendar_meeting_context': CalendarMeetingContext(
                calendar_event_id='client-evt',
                title='Client title',
                participants=[MeetingParticipant(name='Someone Else')],
                start_time=CONVERSATION_START,
                duration_minutes=29,
            ).model_dump(mode='json'),
        }
        _enrich(conversation, meetings=[_meeting_record()])

        context = _stored_context(conversation)
        # Stored calendar outranks the client payload, but no name is lost.
        assert context.calendar_event_id == 'evt-scaling-forever'
        assert {p.name for p in context.participants} == {'David Zhang', 'Ash', 'Someone Else'}


class TestDegradation:
    def test_no_matching_meeting_leaves_the_conversation_untouched(self):
        conversation = _desktop_conversation()
        _enrich(conversation, meetings=[])

        assert conversation.external_data == {'conversation_role': 'meeting'}

    def test_a_failing_meetings_read_does_not_raise(self):
        conversation = _desktop_conversation()
        with (
            patch.object(pc.redis_db, 'get_conversation_meeting_id', return_value=None),
            patch.object(
                pc.calendar_db,
                'get_meetings_in_time_range',
                side_effect=RuntimeError('firestore unavailable'),
            ),
        ):
            pc._enrich_meeting_context('uid-meeting', conversation)

        assert 'calendar_meeting_context' not in (conversation.external_data or {})

    def test_the_kill_switch_skips_the_stored_lookup_entirely(self):
        conversation = _desktop_conversation()
        calls = _enrich(
            conversation,
            meetings=[_meeting_record()],
            env={'CONVERSATION_STORED_MEETING_CONTEXT_ENABLED': 'false'},
        )

        assert calls == []
        assert _stored_context(conversation) is None

    def test_calendar_and_screen_context_are_read_without_rollout_flags(self):
        conversation = _desktop_conversation()
        with (
            patch.object(pc.redis_db, 'get_conversation_meeting_id', return_value=None),
            patch.object(pc.calendar_db, 'get_meetings_in_time_range', return_value=[]),
            patch.object(pc, 'get_overlapping_calendar_event', MagicMock()) as calendar,
            patch.object(pc.screen_activity_db, 'get_screen_activity', MagicMock(return_value=[])) as screen,
        ):
            pc._enrich_meeting_context('uid-meeting', conversation)

        calendar.assert_called_once()
        screen.assert_called_once()

    def test_member_context_persists_separately_and_separation_clears_it_on_reprocess(self):
        conversation = _desktop_conversation()
        own = CalendarMeetingContext(
            calendar_event_id='own-event',
            title='Own calendar identity',
            participants=[MeetingParticipant(name='Own Participant')],
            start_time=CONVERSATION_START,
            duration_minutes=29,
            calendar_source='system_calendar',
        )
        member = CalendarMeetingContext(
            calendar_event_id='member-event',
            title='Member calendar identity',
            participants=[MeetingParticipant(name='Member Participant')],
            start_time=CONVERSATION_START,
            duration_minutes=29,
            calendar_source='system_calendar',
        )
        conversation.external_data['calendar_meeting_context'] = own.model_dump(mode='json')
        conversation.started_at = None
        conversation.finished_at = None

        with patch.object(pc, 'merged_member_contexts', return_value=member):
            resolved = pc._enrich_meeting_context('uid-meeting', conversation)
        assert resolved is not None
        assert {person.name for person in resolved.participants} == {'Own Participant', 'Member Participant'}
        assert _stored_context(conversation).calendar_event_id == 'own-event'
        assert conversation._capture_group_member_context == member.model_dump(mode='json')
        assert 'capture_group_member_context' not in conversation.dict()
        payload = pc._normal_persist_payload(conversation, clear_terminal_marker=False)
        assert payload['capture_group_member_context'] == member.model_dump(mode='json')
        assert payload['external_data']['calendar_meeting_context']['calendar_event_id'] == 'own-event'

        # The user separates the member and reprocesses this primary. The fresh
        # resolver sees only its own context and writes an explicit clear for the
        # server-only derived member field.
        conversation.capture_group = None
        with patch.object(pc, 'merged_member_contexts', return_value=None):
            resolved_after_separation = pc._enrich_meeting_context('uid-meeting', conversation)
        assert resolved_after_separation is not None
        assert [person.name for person in resolved_after_separation.participants] == ['Own Participant']
        cleared = pc._normal_persist_payload(conversation, clear_terminal_marker=False)
        assert cleared['capture_group_member_context'] is None
        assert cleared['external_data']['calendar_meeting_context']['calendar_event_id'] == 'own-event'


class TestNeverMutatesTheUsersCalendar:
    def test_enrichment_does_not_write_back_to_google_calendar(self):
        conversation = _desktop_conversation()
        # `process_conversation` no longer imports the write-back helper; spy on the
        # stubbed provider module so any future re-wiring is caught instead.
        calendar_linking = sys.modules['utils.conversations.calendar_linking']
        with patch.object(calendar_linking, 'write_conversation_link_to_calendar_event', MagicMock()) as write_back:
            _enrich(
                conversation,
                meetings=[_meeting_record()],
            )
        write_back.assert_not_called()


def _external_integration_conversation():
    from models.conversation import ExternalIntegrationCreateConversation
    from models.conversation_enums import ConversationSource, ExternalIntegrationConversationSource

    return ExternalIntegrationCreateConversation(
        text='Synthetic integration transcript.',
        text_source=ExternalIntegrationConversationSource.audio,
        started_at=CONVERSATION_START,
        finished_at=CONVERSATION_END,
        source=ConversationSource.external_integration,
    )


class TestExternalIntegrationCreateConversation:
    """Regression for Cloud Error Reporting group ``CMma2pfi_ePzeg``.

    ``ExternalIntegrationCreateConversation`` carried neither
    ``calendar_meeting_context`` nor ``external_data``, so a resolved context
    raised ``ValueError`` out of ``process_conversation`` and the conversation
    never completed. The create model now carries the context as a field, the
    same way ``CreateConversation`` does, and the persisted ``Conversation``
    carries it in ``external_data``.
    """

    def test_a_resolved_context_is_stored_on_the_create_model(self):
        conversation = _external_integration_conversation()

        _enrich(conversation, meetings=[_meeting_record()])

        context = conversation.calendar_meeting_context
        assert context is not None, 'the resolved context was dropped instead of stored'
        assert context.title == 'Scaling Forever sync'
        assert [p.name for p in context.participants] == ['David Zhang', 'Ash']

    def test_the_context_reaches_the_persisted_conversation(self):
        from models.structured import Structured

        conversation = _external_integration_conversation()
        _enrich(conversation, meetings=[_meeting_record()])

        persisted = pc._get_conversation_obj(
            'uid-meeting',
            Structured(title='Synthetic summary'),
            conversation,
            relevance_discarded=False,
        )

        raw = persisted.external_data['calendar_meeting_context']
        assert isinstance(raw, dict), 'the persisted shape must stay a JSON mapping'
        assert raw['calendar_event_id'] == 'evt-scaling-forever'
        assert CalendarMeetingContext(**raw).title == 'Scaling Forever sync'
        assert persisted.external_data['text'] == 'Synthetic integration transcript.'


FOUR_HOURS = (datetime(2026, 8, 18, 18, 0, tzinfo=timezone.utc), datetime(2026, 8, 18, 22, 0, tzinfo=timezone.utc))
HALF_HOUR = (datetime(2026, 8, 18, 19, 30, tzinfo=timezone.utc), datetime(2026, 8, 18, 20, 0, tzinfo=timezone.utc))


def _event(title, window, **extra):
    return {
        'id': f'doc-{title}',
        'calendar_event_id': f'evt-{title}',
        'title': title,
        'start_time': window[0],
        'end_time': window[1],
        'duration_minutes': int((window[1] - window[0]).total_seconds() / 60),
        'participants': [],
        'calendar_source': 'ios_calendar',
        **extra,
    }


def _phone_conversation(event, *, source='omi', text='Talking for long enough to earn meeting treatment.'):
    """A finished recording that carries listen's stamp of the meeting active at its start."""
    from models.conversation_enums import ConversationSource

    conversation = _desktop_conversation()
    conversation.source = ConversationSource(source)
    conversation.transcript_segments[0].text = text
    keys = ('calendar_event_id', 'calendar_source', 'start_time', 'end_time', 'duration_minutes', 'title')
    conversation.external_data = {'calendar_meeting_context': {key: event[key] for key in keys}}
    return conversation


class TestMeetingAtStartFollowsTheLinkRules:
    ZOOM = {'meeting_link': 'https://zoom.us/j/1'}

    @pytest.mark.parametrize(
        ('event', 'stored'),
        [
            (_event('Harbour Festival', FOUR_HOURS), True),
            (_event('Harbour Festival', FOUR_HOURS), False),  # the stored event is gone: its own window decides
            (_event('Quarterly Forecast', HALF_HOUR, **ZOOM), True),
        ],
    )
    def test_an_unspecific_meeting_leaves_no_title(self, event, stored):
        conversation = _phone_conversation(event)
        _enrich(conversation, meetings=[event] if stored else [])

        assert _stored_context(conversation) is None
        # An explicit None: the persist write merges maps, so a missing key would keep the stored stamp.
        assert conversation.external_data == {'calendar_meeting_context': None}

    @pytest.mark.parametrize(
        ('event', 'conversation_options'),
        [
            (_event('Design Review', HALF_HOUR), {}),
            (_event('Quarterly Forecast', HALF_HOUR, **ZOOM), {'text': 'Let us open the forecast for next year.'}),
            (_event('Quarterly Forecast', HALF_HOUR, **ZOOM), {'source': 'desktop'}),
        ],
    )
    @pytest.mark.parametrize('stored', [True, False])
    def test_the_meeting_that_was_recorded_keeps_its_title(self, event, conversation_options, stored):
        conversation = _phone_conversation(event, **conversation_options)
        _enrich(conversation, meetings=[event] if stored else [])

        assert _stored_context(conversation).title == event['title']

    def test_a_long_workshop_recorded_for_most_of_its_time_keeps_its_title(self):
        event = _event('Hardware Workshop', FOUR_HOURS)
        conversation = _phone_conversation(event)
        conversation.started_at, conversation.finished_at = FOUR_HOURS[0], datetime(
            2026, 8, 18, 20, 30, tzinfo=timezone.utc
        )
        _enrich(conversation, meetings=[event])

        assert _stored_context(conversation).title == 'Hardware Workshop'

    def test_a_refused_desktop_mapping_falls_back_to_a_tighter_event(self):
        ambient, tight = _event('Harbour Festival', FOUR_HOURS), _event('Design Review', HALF_HOUR)
        conversation = _phone_conversation(ambient, source='desktop')
        calls = _enrich(conversation, meetings=[ambient, tight], mapped_id=ambient['id'], mapped_meeting=ambient)

        assert len(calls) == 1
        assert _stored_context(conversation).title == 'Design Review'

    def test_the_kill_switch_keeps_the_stamp(self):
        event = _event('Harbour Festival', FOUR_HOURS)
        conversation = _phone_conversation(event)
        _enrich(conversation, env={'CALENDAR_LINK_SPECIFICITY_ENABLED': 'false'})

        assert _stored_context(conversation).title == 'Harbour Festival'

    def test_a_context_the_client_sent_is_never_dropped(self):
        conversation = _phone_conversation(_event('Harbour Festival', FOUR_HOURS))
        conversation.external_data = {
            'calendar_meeting_context': CalendarMeetingContext(
                calendar_event_id='client-evt', title='Chosen', start_time=FOUR_HOURS[0], duration_minutes=240
            ).model_dump(mode='python')
        }
        _enrich(conversation)

        assert _stored_context(conversation).title == 'Chosen'
