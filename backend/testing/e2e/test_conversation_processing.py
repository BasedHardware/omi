"""Hermetic conversation create/process/finalize lifecycle coverage."""

import asyncio
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, Mock

import pytest

from fakes.firestore import read_action_items, read_conversation, seed_conversation
from database import conversations, home_feed
from utils.conversations.processing_trigger import ProcessingTrigger
from models.conversation import Conversation, CreateConversation
from utils.conversations.factory import deserialize_conversation
import utils.conversations.notes_task_context as notes_task_context_module
import utils.conversations.process_conversation as process_module
from models.structured import ActionItem, Structured
from models.transcript_segment import TranscriptSegment
from utils.llm.memories import CanonicalL1MemoryCandidate


def _patch_process_conversation_boundaries(monkeypatch):

    # Universal canonical intake is deployment-fenced; this hermetic lifecycle
    # test explicitly opts its local process into the enabled read/write mode.
    monkeypatch.setenv("MEMORY_ENABLED", "on")

    def run_selected_postprocess(_executor, fn, *args, **kwargs):
        if fn.__name__ in {"_extract_memories", "_save_action_items"}:
            fn(*args, **kwargs)

        class DoneFuture:
            def result(self, timeout=None):
                return None

        return DoneFuture()

    monkeypatch.setattr(process_module, "should_defer_desktop_processing", lambda uid: False)
    monkeypatch.setattr(process_module, "get_user_name", lambda uid, use_default=True: "David")
    monkeypatch.setattr(process_module.notification_db, "get_user_time_zone", lambda uid: "UTC")
    monkeypatch.setattr(process_module.users_db, "get_user_language_preference", lambda uid: "en")
    monkeypatch.setattr(process_module.users_db, "get_people_by_ids", lambda uid, person_ids: [])
    monkeypatch.setattr(process_module.folders_db, "get_folders", lambda uid: [])
    monkeypatch.setattr(process_module.folders_db, "initialize_system_folders", lambda uid: [])
    monkeypatch.setattr(process_module, "record_usage", lambda *args, **kwargs: None)
    monkeypatch.setattr(process_module, "track_usage", lambda *args, **kwargs: _NoopContext())
    monkeypatch.setattr(process_module, "should_discard_conversation", lambda *args, **kwargs: False)
    # Dedup similarity lookup moved to utils.conversations.notes_task_context;
    # stub it where the production call now resolves.
    monkeypatch.setattr(notes_task_context_module, "find_similar_action_items", lambda *args, **kwargs: [])
    monkeypatch.setattr(process_module, "upsert_vector2", lambda *args, **kwargs: None)
    monkeypatch.setattr(process_module, "update_vector_metadata", lambda *args, **kwargs: None)
    monkeypatch.setattr(process_module, "send_action_item_data_message", lambda *args, **kwargs: None)
    monkeypatch.setattr(process_module, "conversation_created_webhook", _async_noop)
    monkeypatch.setattr(process_module, "get_overlapping_calendar_event", _async_none)
    monkeypatch.setattr(process_module, "precache_conversation_audio", lambda *args, **kwargs: None)
    monkeypatch.setattr(process_module, "trigger_conversation_apps", lambda *args, **kwargs: None)
    monkeypatch.setattr(process_module, "update_goal_progress", lambda *args, **kwargs: None)
    monkeypatch.setattr(process_module, "submit_with_context", run_selected_postprocess)

    def notes_result(prefix, **_kwargs):
        reprocess = "Remember to ship" in prefix.context
        return Structured(
            title=("Hermetic Conversation Lifecycle Reprocessed" if reprocess else "Hermetic Conversation Lifecycle"),
            overview="A deterministic processing result created by the E2E harness.",
            emoji="🧪",
            category="work",
            action_items=[
                ActionItem(description="Ship deterministic conversation lifecycle coverage", completed=False)
            ],
        )

    monkeypatch.setattr(process_module, "get_conversation_notes", notes_result)

    def extract_canonical_candidates(_uid, _source_id, segments, **_kwargs):
        return [
            CanonicalL1MemoryCandidate(
                content="David wants conversation lifecycle tests to fail hard.",
                about="user",
                evidence_quotes=[segments[0].text],
            )
        ]

    monkeypatch.setattr(process_module, "extract_canonical_l1_memory_candidates", extract_canonical_candidates)
    return []


class _NoopContext:
    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


async def _async_noop(*args, **kwargs):
    return None


async def _async_none(*args, **kwargs):
    return None


def test_processing_boundaries_do_not_require_retired_trial_gate(monkeypatch):
    assert not hasattr(process_module, 'is_trial_paywalled')
    _patch_process_conversation_boundaries(monkeypatch)


def test_conversation_create_process_finalize_lifecycle(client, auth_headers, monkeypatch):
    kg_calls = _patch_process_conversation_boundaries(monkeypatch)

    # Recent on purpose: automatic processing creates no tasks for a conversation
    # that ended more than 3 days ago (ACTION_ITEM_CREATION_AGE_GUARD_ENABLED).
    started_at = datetime.now(timezone.utc).replace(microsecond=0) - timedelta(minutes=10)
    create_conversation = CreateConversation(
        started_at=started_at,
        finished_at=started_at + timedelta(minutes=5),
        source="omi",
        language="en",
        transcript_segments=[
            TranscriptSegment(
                id="seg-life-1",
                text="We should ship deterministic conversation lifecycle coverage for the complete create process and finalize flow. I want these tests to verify durable memory persistence, retries after listener restarts, and exactly once integration delivery.",
                speaker="SPEAKER_00",
                is_user=True,
                start=0.0,
                end=8.0,
            )
        ],
    )

    processed = process_module.process_conversation("123", "en", create_conversation)
    assert processed.status == "completed"
    assert processed.discarded is False
    assert processed.structured.title == "Hermetic Conversation Lifecycle"
    assert processed.structured.action_items[0].description == "Ship deterministic conversation lifecycle coverage"

    persisted = client.get(f"/v1/conversations/{processed.id}", headers=auth_headers)
    assert persisted.status_code == 200, persisted.text
    body = persisted.json()
    assert body["id"] == processed.id
    assert body["status"] == "completed"
    assert body["structured"]["title"] == "Hermetic Conversation Lifecycle"
    assert (
        body["transcript_segments"][0]["text"]
        == "We should ship deterministic conversation lifecycle coverage for the complete create process and finalize flow. I want these tests to verify durable memory persistence, retries after listener restarts, and exactly once integration delivery."
    )

    # INV-TASK-2: an omi conversation has no Suggested surface to review a
    # proposal on, so what the extractor admits lands in the task list.
    written = read_action_items("123")
    assert [item["description"] for item in written] == ["Ship deterministic conversation lifecycle coverage"]
    assert {item["conversation_id"] for item in written} == {processed.id}
    memories_response = client.get("/v3/memories", headers=auth_headers)
    assert memories_response.status_code == 200, memories_response.text
    memories = memories_response.json()
    assert [memory["content"] for memory in memories] == ["David wants conversation lifecycle tests to fail hard."]
    assert read_conversation("123", processed.id)["status"] == "completed"
    # Universal canonical intake persists the memory for later KG maintenance;
    # conversation finalization no longer performs a direct model extraction.
    assert kg_calls == []


@pytest.mark.parametrize('route, tier', [('review', 'short_term'), ('archive', 'archive'), (None, 'short_term')])
def test_quiet_repair_saves_memories_without_sending_anything(
    client, auth_headers, monkeypatch, fake_firestore, route, tier
):
    """The repair of wrongly failed cards (SCA-10783): real memory storage, with every way out watched."""
    from utils import notifications, webhooks
    from utils.conversations.v3 import memory, policy
    from utils.memory import canonical_consolidation as intake
    from utils.memory.short_term_promotion import run_canonical_short_term_maintenance

    _patch_process_conversation_boundaries(monkeypatch)
    sent = Mock()
    for module, name in (
        (notifications.messaging, 'send_each'),
        (notifications, '_send_to_user'),
        (notifications, '_send_to_user_async'),
        (webhooks, '_post_dev_webhook'),
        (process_module, 'conversation_created_webhook'),
        (process_module, 'trigger_conversation_apps'),
        (process_module, 'send_action_item_data_message'),
        (process_module, 'auto_sync_action_items_batch'),
    ):
        monkeypatch.setattr(module, name, sent)
    started = datetime.now(timezone.utc).replace(microsecond=0) - timedelta(days=5)
    text = 'I want conversation lifecycle tests to fail hard, and I want every durable memory to be checked. ' * 10
    row = Conversation(
        id='quiet-card',
        created_at=started,
        started_at=started,
        finished_at=started + timedelta(minutes=5),
        source='omi',
        language='en',
        kind='conversation',
        v3_derived=True,
        v3_quiet_repair=True,
        structured=Structured(title='Outline'),
        transcript_segments=[
            TranscriptSegment(id='s', text=text, speaker='SPEAKER_00', is_user=True, start=0.0, end=60.0)
        ],
    ).model_dump()
    row.update(v3_derived=True, v3_quiet_repair=True, kind='conversation')
    seed_conversation('123', row)

    def decide(items):
        if route is None:
            raise TimeoutError  # The model is down, now and three days on.
        return [
            intake.ConsolidationAgentDecision(source_memory_id=item.memory_id, route=route, rationale='test')
            for item in items
        ]

    monkeypatch.setattr(intake, 'plan_observation_intake', decide)  # The model's answer. Everything after it is real.
    process_module.process_conversation(
        '123', 'en', Conversation(**row), trigger=process_module.ProcessingTrigger.CAPTURE_END
    )
    stored = read_conversation('123', 'quiet-card')
    assert stored['structured']['overview'] and policy.memory_eligible(stored)
    assert client.get('/v3/memories', headers=auth_headers).json() == []

    memory._extract('123', 'quiet-card', conversations.get_conversation('123', 'quiet-card'))

    def listed():
        return client.get('/v3/memories', headers=auth_headers).json()

    kept = ['David wants conversation lifecycle tests to fail hard.'] if route != 'archive' else []
    assert [item['content'] for item in listed()] == kept
    if kept:
        # The conversation's date. Storage time (created_at) still orders the list and starts the 48-hour clock.
        assert datetime.fromisoformat(listed()[0]['valid_at']) == started
    # The automatic step decides, as for any conversation. Three days on, past the 48-hour clock and with nobody
    # having done anything, a memory that is in doubt or still undecided is there. Only one it archived is not.
    later = datetime.now(timezone.utc) + timedelta(days=3)
    run_canonical_short_term_maintenance('123', db_client=fake_firestore, now=later, run_id='later')
    assert [item['content'] for item in listed()] == kept
    rows = [row.to_dict() for row in fake_firestore.collection('users/123/memory_items').stream()]
    assert [(row['tier'], row['status']) for row in rows] == [(tier, 'active')]
    sent.assert_not_called()


def recording_of(row):
    """The stored recording of a card. Without it no app could read the card."""
    times = {'started_at': row['started_at'], 'finished_at': row['finished_at']}
    claim = {'conversation_id': row['id'], 'start': row['started_at'], 'end': row['finished_at']}
    return {'id': 'r', 'recording': True, 'source': 'omi', 'status': 'completed', 'claims': [claim], **times}


@pytest.mark.parametrize(
    'path, text_waited, quiet',
    [
        ('builder', timedelta(days=2), True),
        ('pending', timedelta(days=2), True),
        ('capture_end', timedelta(days=2), True),
        ('automatic_retry', timedelta(days=2), True),
        ('pending', timedelta(hours=1), False),
    ],
)
def test_a_card_of_text_that_waited_over_a_day_sends_nothing(
    client, auth_headers, monkeypatch, path, text_waited, quiet
):
    """First notes may come from the builder's drain or a separate finalization job."""
    from database import conversations_v3_leases as leases
    from utils import notifications, webhooks
    from utils.conversations.v3 import created, quiet_late, service

    _patch_process_conversation_boundaries(monkeypatch)
    ways_out = {
        name: Mock(name=name)
        for name in ('push', 'webhook', 'apps on creation', 'apps on the summary', 'task push', 'task export')
    }
    for module, name, way in (
        (notifications.messaging, 'send_each', 'push'),
        (notifications, '_send_to_user', 'push'),
        (notifications, '_send_to_user_async', 'push'),
        (process_module, 'trigger_conversation_apps', 'apps on the summary'),
        (process_module, 'send_action_item_data_message', 'task push'),
        (process_module, 'auto_sync_action_items_batch', 'task export'),
    ):
        monkeypatch.setattr(module, name, ways_out[way])
    monkeypatch.setattr(created, 'trigger_external_integrations', AsyncMock(side_effect=ways_out['apps on creation']))
    # The person has a webhook of their own. Its real function runs up to the request.
    ways_out['webhook'].return_value = Mock(status_code=200)
    monkeypatch.setattr(webhooks, '_post_dev_webhook', AsyncMock(side_effect=ways_out['webhook']))
    monkeypatch.setattr(webhooks, 'user_webhook_status_db', lambda uid, kind: True)
    monkeypatch.setattr(webhooks, 'get_user_webhook_db', lambda uid, kind: 'https://webhook.example.test/new')
    monkeypatch.setattr(process_module, 'conversation_created_webhook', webhooks.conversation_created_webhook)
    submit = process_module.submit_with_context
    monkeypatch.setattr(
        process_module,
        'submit_with_context',
        lambda pool, fn, *args, **kw: (
            fn(*args, **kw) if fn.__name__ == '_run_webhook' else submit(pool, fn, *args, **kw)
        ),
    )
    monkeypatch.setattr(service, 'enqueue_memory', lambda uid: None)
    usage = Mock()
    monkeypatch.setattr(process_module, 'record_usage', usage)

    # Two days old: inside the three days in which a conversation may still get tasks.
    now = datetime.now(timezone.utc).replace(microsecond=0)
    ended = now - timedelta(days=2, hours=1)
    text = 'We should ship the plan this week and check every durable step of it together before the end. ' * 10
    row = Conversation(
        id='late-card',
        created_at=ended - timedelta(minutes=5),
        started_at=ended - timedelta(minutes=5),
        finished_at=ended,
        source='omi',
        language='en',
        kind='conversation',
        v3_derived=True,
        structured=Structured(title='Outline'),
        transcript_segments=[
            TranscriptSegment(id='s', text=text, speaker='SPEAKER_00', is_user=True, start=0.0, end=60.0)
        ],
    ).model_dump()
    row.update(
        v3_derived=True,
        v3_recording_ids=['r'],
        v3_process_pending=True,
        status='processing',
        home_hidden=False,
        sync_content_revision=1,
    )
    row['v3_speech_landed_at'] = now - text_waited
    if path == 'builder':
        quiet_late.mark(row, None, {'r': {'v3_speech_landed_at': now - text_waited}}, now)
    seed_conversation('123', row)
    seed_conversation('123', recording_of(row))

    def notes_then_deliveries():
        token = leases.acquire('123', 'summary-late-card')
        service._process(
            '123',
            {**read_conversation('123', 'late-card'), **conversations.get_conversation('123', 'late-card')},
            token,
        )
        leases.release('123', 'summary-late-card', token)
        asyncio.run(created.deliver('123'))

    if path in ('capture_end', 'automatic_retry'):
        automatic = path == 'automatic_retry'
        disposition = []
        result = process_module.process_conversation(
            '123',
            'en',
            Conversation(**row),
            trigger=ProcessingTrigger.USER_REPROCESS if automatic else ProcessingTrigger.CAPTURE_END,
            automatic_retry=automatic,
            defer_derived_effects=True,
            finalization_fence=('job', 1, 1),
            derived_effects_disposition_observer=disposition.append,
        )
        assert disposition[-1] == process_module.DerivedEffectsDisposition.TERMINAL_NO_DERIVED_EFFECTS
        assert result.v3_quiet_repair
        asyncio.run(created.deliver('123'))
    else:
        notes_then_deliveries()
    stored = read_conversation('123', 'late-card')
    assert home_feed.is_home_visible(stored)
    assert bool(stored.get('v3_quiet_repair')) is quiet
    assert not stored.get('task_capture_pending_job_id')
    assert not stored.get('v3_created_pending')
    assert stored['structured']['overview'] and stored['v3_notes_written'] and stored['tile_state'] == 'done'
    # The person renames it, then the builder writes it again with late words.
    renamed = client.patch('/v1/conversations/late-card/title', params={'title': 'Plan'}, headers=auth_headers)
    assert renamed.status_code == 200, renamed.text
    seed_conversation('123', {**read_conversation('123', 'late-card'), 'v3_process_pending': True, 'v3_rewrites': 1})
    notes_then_deliveries()

    updated = read_conversation('123', 'late-card')
    assert home_feed.is_home_visible(updated) and updated['structured']['title'] == 'Plan'
    assert bool(updated.get('v3_quiet_repair')) is quiet
    # Its minutes were counted when the audio was recognized. Making the card counts none.
    minutes = ('transcription_seconds', 'speech_seconds', 'words_transcribed')
    assert not any(call.kwargs.get(name) for call in usage.call_args_list for name in minutes)
    if quiet:
        assert {way: sent.call_count for way, sent in ways_out.items() if sent.called} == {}
        assert read_action_items('123') == []
        # The person asks for it again: now its tasks are made. It is still no new conversation to anyone else.
        asked = client.post('/v1/conversations/late-card/reprocess', headers=auth_headers)
        assert asked.status_code == 200, asked.text
        asyncio.run(created.deliver('123'))
        assert read_action_items('123')
        assert not any(ways_out[way].called for way in ('push', 'webhook', 'apps on creation'))
        # Late words send it back to its notes once more, by itself this time and before the card is a day late.
        again = {'v3_process_pending': True, 'v3_rewrites': 2}
        seed_conversation('123', {**read_conversation('123', 'late-card'), **again})
        notes_then_deliveries()
        assert read_conversation('123', 'late-card')['v3_created_withheld'] is True
        assert not any(ways_out[way].called for way in ('push', 'webhook', 'apps on creation'))
        # Nothing was delivered, so no delivery time either: the End timing dashboard reads it.
        assert not read_conversation('123', 'late-card').get('v3_created_delivered_at')
    else:
        assert all(ways_out[way].called for way in ('webhook', 'apps on creation', 'apps on the summary'))
        assert read_action_items('123')


@pytest.mark.parametrize('existing_debt', [False, True])
def test_short_recording_minimum_survives_api_readback_without_paid_intelligence(
    client, auth_headers, monkeypatch, existing_debt
):

    app_boundary = process_module.trigger_conversation_apps
    _patch_process_conversation_boundaries(monkeypatch)
    monkeypatch.setattr(process_module, 'trigger_conversation_apps', app_boundary)
    monkeypatch.setenv('NOTES_SHORT_CLIP_FLOOR', 'on')
    paid = Mock(side_effect=AssertionError('minimum attempted paid intelligence'))
    monkeypatch.setattr(process_module, 'get_conversation_notes', paid)
    monkeypatch.setattr(process_module, 'extract_canonical_l1_memory_candidates', paid)
    monkeypatch.setattr(process_module, 'get_available_apps', paid)
    webhook = AsyncMock()
    monkeypatch.setattr(process_module, 'conversation_created_webhook', webhook)
    submit = process_module.submit_with_context

    def run_creation_webhook(executor, fn, *args, **kwargs):
        if fn.__name__ == '_run_webhook':
            fn(*args, **kwargs)
        return submit(executor, fn, *args, **kwargs)

    monkeypatch.setattr(process_module, 'submit_with_context', run_creation_webhook)
    started = datetime(2026, 10, 31, 12, tzinfo=timezone.utc)
    capture = CreateConversation(
        started_at=started,
        finished_at=started.replace(second=2),
        source='omi',
        language='en',
        transcript_segments=[
            TranscriptSegment(
                id='short-source',
                text='Small recording fragment.',
                speaker='SPEAKER_00',
                is_user=True,
                start=0,
                end=2,
            )
        ],
    )
    if existing_debt:
        row = Conversation(
            id='short-debt',
            created_at=started,
            structured=Structured(title='Pending recording', title_provenance='server_minimum'),
            **capture.model_dump(),
        ).model_dump()
        row.update(
            status='processing',
            summary_first_pending_at=started.timestamp(),
            summary_due_at=started.timestamp() + 120,
            summary_title_provenance='server_minimum',
            summary_output_present=False,
        )
        seed_conversation('123', row)
        capture = deserialize_conversation(row)
    minimum = process_module.process_conversation(
        '123', 'en', capture, trigger=process_module.ProcessingTrigger.CLIENT_FINALIZE
    )
    response = client.get(f'/v1/conversations/{minimum.id}', headers=auth_headers)
    assert response.status_code == 200, response.text
    saved = response.json()
    assert saved['status'] == 'completed' and not saved['discarded']
    assert saved['structured']['title']
    assert saved['structured']['title_provenance'] == 'server_minimum'
    assert saved['structured']['overview'] == '' and saved['structured']['action_items'] == []
    assert saved['transcript_segments'][0]['text'] == 'Small recording fragment.'
    assert read_action_items('123') == []
    memories = client.get('/v3/memories', headers=auth_headers)
    assert memories.status_code == 200 and memories.json() == []
    stored = read_conversation('123', minimum.id)
    assert stored['summary_due_at'] is None
    assert stored['summary_blocked_reason'] == 'content_below_floor'
    assert not stored.get('terminal_no_derived_effects')
    paid.assert_not_called()
    webhook.assert_awaited_once()


@pytest.mark.parametrize('authority', ['user_title', 'enriched', 'title_only'])
def test_existing_short_row_notes_survive_user_reprocess(client, auth_headers, monkeypatch, authority):

    _patch_process_conversation_boundaries(monkeypatch)
    notes = Mock(wraps=process_module.get_conversation_notes)
    monkeypatch.setattr(process_module, 'get_conversation_notes', notes)
    monkeypatch.setenv('NOTES_SHORT_CLIP_FLOOR', 'on')
    seed_conversation(
        '123',
        {
            'id': 'renamed-short',
            'created_at': '2026-10-31T12:00:00Z',
            'started_at': '2026-10-31T12:00:00Z',
            'finished_at': '2026-10-31T12:00:02Z',
            'source': 'omi',
            'language': 'en',
            'status': 'completed',
            'discarded': False,
            **({'user_title': 'My chosen title'} if authority == 'user_title' else {}),
            'structured': Structured(
                title='Old notes', overview='Existing rich notes' if authority == 'enriched' else ''
            ).model_dump(),
            'transcript_segments': [
                dict(id='curated-source', text='A tiny recording', speaker='SPEAKER_00', is_user=True, start=0, end=2)
            ],
            'data_protection_level': 'standard',
        },
    )
    response = client.post('/v1/conversations/renamed-short/reprocess', headers=auth_headers)
    assert response.status_code == 200, response.text
    notes.assert_called_once()
    stored = read_conversation('123', 'renamed-short')
    assert stored['structured'].get('title_provenance') != 'server_minimum'
    assert stored['structured']['overview'] == 'A deterministic processing result created by the E2E harness.'
    if authority == 'user_title':
        assert stored['user_title'] == 'My chosen title'
    else:
        assert not stored.get('user_title')


def test_transactional_create_exposes_recorded_span_and_ignores_retired_episode_links(
    client, auth_headers, fake_firestore
):

    started = datetime(2026, 10, 29, 12, tzinfo=timezone.utc)
    cid = 'recorded-membership-create'
    # A link left by the retired Episodes engine (SCA-5535) is not adopted.
    fake_firestore.collection('users').document('123').collection('episode_links').document(cid).set(
        {'episode_id': 'recorded-episode'}
    )
    payload = Conversation(
        id=cid,
        created_at=started,
        started_at=started,
        finished_at=started.replace(second=2),
        structured=Structured(title='Recorded creation'),
        source='omi',
        transcript_segments=[
            TranscriptSegment(id='new', text='Recorded speech.', start=0, end=2, speaker='SPEAKER_00', is_user=True)
        ],
    ).model_dump()

    assert conversations.create_conversation_if_absent_with_lifecycle('123', payload)
    response = client.get(f'/v1/conversations/{cid}', headers=auth_headers)
    assert response.status_code == 200, response.text
    saved = response.json()
    assert saved.get('episode_id') is None
    assert datetime.fromisoformat(saved['recorded_start'].replace('Z', '+00:00')) == started
    assert datetime.fromisoformat(saved['recorded_end'].replace('Z', '+00:00')) == started.replace(second=2)
    assert saved['arrival_at'] is not None and saved['clock'] is not None
    assert not conversations.create_conversation_if_absent_with_lifecycle('123', payload)


@pytest.mark.parametrize(
    'title_provenance,expected_title',
    [
        (None, 'Before Reprocess'),
        ('server_minimum', 'Hermetic Conversation Lifecycle Reprocessed'),
    ],
    ids=['established-title', 'provisional-title'],
)
def test_reprocess_route_persists_deterministic_processing_result(
    client, auth_headers, monkeypatch, title_provenance, expected_title
):
    kg_calls = _patch_process_conversation_boundaries(monkeypatch)
    conv_id = "deterministic-processing-001"
    seed_conversation(
        "123",
        {
            "id": conv_id,
            "created_at": "2025-01-15T12:00:00Z",
            "started_at": "2025-01-15T12:00:00Z",
            "finished_at": "2025-01-15T12:05:00Z",
            "source": "omi",
            "language": "en",
            "structured": {
                "title": "Before Reprocess",
                "title_provenance": title_provenance,
                "overview": "",
                "emoji": "🧠",
                "category": "other",
                "action_items": [],
                "events": [],
            },
            "transcript_segments": [
                {
                    "id": "seg-1",
                    "text": "Remember to ship the hermetic harness follow-up.",
                    "speaker": "SPEAKER_00",
                    "is_user": True,
                    "start": 0.0,
                    "end": 2.0,
                }
            ],
            "discarded": False,
            "status": "completed",
            "is_locked": False,
            "data_protection_level": "standard",
        },
    )

    response = client.post(f"/v1/conversations/{conv_id}/reprocess", headers=auth_headers)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["id"] == conv_id
    # Reprocessing replaces derived notes/tasks, while the title policy keeps
    # an established title for unchanged speech and enriches provisional ones.
    assert body["structured"]["title"] == expected_title
    assert body["structured"]["overview"] == "A deterministic processing result created by the E2E harness."
    assert body["structured"]["action_items"][0]["description"] == (
        "Ship deterministic conversation lifecycle coverage"
    )

    persisted = client.get(f"/v1/conversations/{conv_id}", headers=auth_headers)
    assert persisted.status_code == 200, persisted.text
    persisted_body = persisted.json()
    assert persisted_body["structured"]["title"] == expected_title
    assert persisted_body["structured"]["overview"] == body["structured"]["overview"]
    assert persisted_body["structured"]["action_items"][0]["description"] == (
        "Ship deterministic conversation lifecycle coverage"
    )
    memories_response = client.get("/v3/memories", headers=auth_headers)
    assert memories_response.status_code == 200, memories_response.text
    memories = memories_response.json()
    assert kg_calls == []


def test_seed_and_read_conversation(client, auth_headers, conversation_fixture):
    conv_data = dict(conversation_fixture["current_format_conversation"])
    seed_conversation("123", conv_data)

    response = client.get(f"/v1/conversations/{conv_data['id']}", headers=auth_headers)
    assert response.status_code == 200, response.text

    body = response.json()
    assert body["id"] == conv_data["id"]
    assert body["source"] == conv_data["source"]


def test_in_progress_to_completed_fixture_is_readable(client, auth_headers, conversation_fixture):
    conv_data = dict(conversation_fixture["with_segments"])
    seed_conversation("123", conv_data)

    response = client.get(f"/v1/conversations/{conv_data['id']}", headers=auth_headers)
    assert response.status_code == 200, response.text
    assert response.json()["status"] in ("in_progress", "completed", "processing")


def test_discarded_conversation_filtered(client, auth_headers):
    active_conv = {
        "id": "discard-test-active",
        "created_at": "2025-01-15T14:00:00Z",
        "started_at": "2025-01-15T14:00:00Z",
        "finished_at": "2025-01-15T14:02:00Z",
        "source": "omi",
        "structured": {
            "title": "Active",
            "overview": "",
            "emoji": "🧠",
            "category": "other",
            "action_items": [],
            "events": [],
        },
        "transcript_segments": [],
        "discarded": False,
        "status": "completed",
        "is_locked": False,
    }
    discarded_conv = dict(active_conv, id="discard-test-discarded", discarded=True)

    seed_conversation("123", active_conv)
    seed_conversation("123", discarded_conv)

    response = client.get("/v1/conversations?include_discarded=false", headers=auth_headers)
    assert response.status_code == 200, response.text
    ids = [conversation["id"] for conversation in response.json()]
    assert "discard-test-active" in ids
    assert "discard-test-discarded" not in ids
