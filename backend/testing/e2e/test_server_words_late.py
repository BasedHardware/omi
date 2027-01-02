"""What leaves the server when it is late with the words of its own recording (utils/conversations/v3/quiet_server.py)."""

import asyncio
import json
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, Mock

import pytest

from database import conversations, conversations_v3_leases as leases
from fakes.firestore import read_action_items, read_conversation, seed_conversation
from models.conversation import Conversation
from models.structured import Structured
from models.transcript_segment import TranscriptSegment
from test_conversation_processing import _patch_process_conversation_boundaries, recording_of
from utils import notifications, webhooks
import utils.conversations.process_conversation as process_module
from utils.conversations.v3 import created, quiet_server, service

TEXT = 'We should ship the plan this week and check every durable step of it together before the end. ' * 10


@pytest.fixture
def sent(client, monkeypatch):
    """Every way out of the server, by name."""
    _patch_process_conversation_boundaries(monkeypatch)
    ways = {
        name: Mock(name=name)
        for name in ('push', 'webhook', 'apps on creation', 'apps on the summary', 'task push', 'task export')
    }
    for module, name, way in (
        (notifications.messaging, 'send_each', 'push'),
        (notifications, '_send_to_user', 'push'),
        (notifications, '_send_to_user_async', 'push'),
        (webhooks, '_post_dev_webhook', 'webhook'),
        (process_module, 'conversation_created_webhook', 'webhook'),
        (process_module, 'trigger_conversation_apps', 'apps on the summary'),
        (process_module, 'send_action_item_data_message', 'task push'),
        (process_module, 'auto_sync_action_items_batch', 'task export'),
    ):
        monkeypatch.setattr(module, name, ways[way])
    monkeypatch.setattr(created, 'trigger_external_integrations', AsyncMock(side_effect=ways['apps on creation']))
    monkeypatch.setattr(service, 'enqueue_memory', lambda uid: None)
    monkeypatch.setattr(service, 'enqueue', lambda *args, **kwargs: None)
    return lambda: {way: mock.call_count for way, mock in ways.items() if mock.called}


def card(cid, now, ended_ago, **updates):
    """The builder's card of a recording the server transcribed only now, without a part it could not read."""
    ended = now - ended_ago
    row = Conversation(
        id=cid,
        created_at=ended - timedelta(minutes=5),
        started_at=ended - timedelta(minutes=5),
        finished_at=ended,
        source='omi',
        language='en',
        kind='conversation',
        v3_derived=True,
        structured=Structured(title='Outline'),
        transcript_segments=[
            TranscriptSegment(id='s', text=TEXT, speaker='SPEAKER_00', is_user=True, start=0.0, end=60.0)
        ],
    ).model_dump()
    row.update(v3_derived=True, v3_recording_ids=['r'], v3_process_pending=True, status='processing')
    row.update(home_hidden=False, sync_content_revision=1, **updates)
    recording = {
        'record_lane_owner': 'batch_live_v1',
        'record_audio_closed': False,
        'record_audio_partial': {'generation': 2, 'applied_generation': 2, 'applied_at': now},
        'server_batch_audio_end': ended.timestamp(),
        'v3_speech_landed_at': now,
    }
    quiet_server.mark(row, {'r': recording}, now)
    return row


def write_notes_and_deliver(cid):
    token = leases.acquire('123', f'summary-{cid}')
    service._process('123', {**read_conversation('123', cid), **conversations.get_conversation('123', cid)}, token)
    leases.release('123', f'summary-{cid}', token)
    asyncio.run(created.deliver('123'))


def build_again(cid):
    seed_conversation('123', {**read_conversation('123', cid), 'v3_process_pending': True, 'v3_rewrites': 1})
    write_notes_and_deliver(cid)


@pytest.mark.parametrize('ended_ago, goes_out', [(timedelta(days=2), False), (timedelta(hours=3), True)])
def test_the_builder_makes_the_card_of_words_that_landed_just_now(sent, monkeypatch, ended_ago, goes_out):
    now = datetime.now(timezone.utc).replace(microsecond=0)
    ended, landed = now - ended_ago, now - timedelta(hours=1)
    started = ended - timedelta(minutes=5)
    entry = {'first_line': 1, 'kind': 'conversation', 'title': 'Talk', 'line': '', 'people': [], 'sections': []}
    monkeypatch.setattr(service.models, 'outline', lambda uid, messages: json.dumps({'conversations': [entry]}))
    lines = [
        {
            'id': f's{i}',
            'text': TEXT[:200],
            'speaker': 'SPEAKER_00',
            'is_user': True,
            'start': i * 20.0,
            'end': i * 20.0 + 18,
        }
        for i in range(14)
    ]
    recording = dict(id='r', recording=True, source='omi', status='completed', language='en', transcript_segments=lines)
    recording.update(created_at=started, started_at=started, finished_at=ended, data_protection_level='standard')
    recording.update(v3_pending=True, v3_pending_since=landed, v3_speech_landed_at=landed, claims=[])
    recording.update(
        record_lane_owner='batch_live_v1', record_audio_closed=True, server_batch_audio_end=ended.timestamp()
    )
    seed_conversation('123', recording)
    assert asyncio.run(service.reconcile('123')) == 'committed'
    (made,) = read_conversation('123', 'r')['claims']
    stored = read_conversation('123', made['conversation_id'])
    assert stored['v3_notes_written'] and stored['tile_state'] == 'done'
    assert bool(stored.get('v3_quiet_repair')) is not goes_out
    assert sent() == ({'apps on creation': 1, 'apps on the summary': 1} if goes_out else {})
    assert bool(read_action_items('123')) is goes_out


def test_an_old_talk_gets_its_card_and_nothing_goes_out(sent):
    # Two days old: a talk may still get tasks for three.
    now = datetime.now(timezone.utc).replace(microsecond=0)
    row = card('old', now, timedelta(days=2))
    seed_conversation('123', row)
    seed_conversation('123', recording_of(row))
    write_notes_and_deliver('old')
    stored = read_conversation('123', 'old')
    assert stored['structured']['overview'] and stored['v3_notes_written'] and stored['tile_state'] == 'done'
    build_again('old')
    assert sent() == {} and read_action_items('123') == []


def test_a_finished_old_card_that_gets_more_words_sends_nothing(sent):
    now = datetime.now(timezone.utc).replace(microsecond=0)
    row = card('old', now, timedelta(days=2), v3_notes_written=True, v3_rewrites=1)
    seed_conversation('123', row)
    seed_conversation('123', recording_of(row))
    write_notes_and_deliver('old')
    assert read_conversation('123', 'old')['tile_state'] == 'done'
    assert sent() == {} and read_action_items('123') == []


def test_a_fresh_talk_after_a_short_outage_is_announced_once(sent):
    now = datetime.now(timezone.utc).replace(microsecond=0)
    row = card('fresh', now, timedelta(hours=3))
    seed_conversation('123', row)
    seed_conversation('123', recording_of(row))
    write_notes_and_deliver('fresh')
    first, tasks = sent(), read_action_items('123')
    assert first['apps on creation'] == 1 and first['apps on the summary'] == 1 and tasks
    build_again('fresh')
    assert sent()['apps on creation'] == 1 and len(read_action_items('123')) == len(tasks)
