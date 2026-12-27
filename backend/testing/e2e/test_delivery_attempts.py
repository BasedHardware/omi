"""Exercise saved and live deliveries with synthetic source transitions."""

import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest

from utils.conversations import transcript_delivery


@pytest.fixture
def saved(client, fake_firestore, monkeypatch):
    owner = fake_firestore.collection('users').document('123')
    owner.set({'uid': '123'})
    card = owner.collection('conversations').document('card')
    card.set({'status': 'completed'})
    # This fixture projects top-level fields only.
    original_get = type(card).get

    def get(ref, field_paths=None, **kwargs):
        if field_paths:
            field_paths = list({key.split('.')[0] for key in field_paths})
        return original_get(ref, field_paths=field_paths, **kwargs)

    monkeypatch.setattr(type(card), 'get', get)
    return owner, card


def test_optional_recordings_on_saved_card(saved):
    _, card = saved
    card.update({'v3_recording_ids': None})
    assert transcript_delivery.allowed('123', 'card')
    card.update({'v3_derived': True})
    assert not transcript_delivery.allowed('123', 'card')


def test_opened_capture(saved):
    owner, card = saved
    now = datetime.now(timezone.utc)
    owner.update({'first_device_paired_at': now})
    card.update({'capture_time_trust': 'untrusted', 'started_at': now - timedelta(days=4)})
    assert not transcript_delivery.allowed('123', 'card')
    card.update({'early_recording_opened': True})
    assert transcript_delivery.allowed('123', 'card')


def test_merge_lifecycle(saved, fake_firestore):
    from database.go_conversation_purge import delete_document

    owner, card = saved
    card.update({'external_data': {'merge_metadata': {'source_conversation_ids': ['a', 'b']}}})
    assert not transcript_delivery.allowed('123', 'card')
    for name in ('a', 'b'):
        donor = owner.collection('conversations').document(name)
        donor.set({'status': 'completed'})
        delete_document(fake_firestore, donor, '123', name, merged_into='card')
        assert not donor.get().exists
    assert transcript_delivery.allowed('123', 'card')
    owner.collection('deleted_conversations').document('b').set({'deleted': True})
    assert not transcript_delivery.allowed('123', 'card')


def test_optional_and_required_summary_links(saved):
    owner, _ = saved
    summary = {
        'id': 'day',
        'conversation_refs': [{'id': 'card'}],
        'action_items': [{'source': 'manual', 'source_conversation_id': None}],
        'decisions_made': [{'decision': 'synthetic'}],
    }
    ref = owner.collection('daily_summaries').document('day')
    ref.set(summary)
    assert transcript_delivery.summary_allowed('123', summary)
    summary['conversation_refs'].append(None)
    ref.set(summary)
    assert not transcript_delivery.summary_allowed('123', summary)


@pytest.mark.parametrize('kind', ['card', 'day'])
def test_changed_input_stops_retry(saved, monkeypatch, kind):
    from utils import webhooks

    owner, card = saved
    summary = {'id': 'day', 'overview': 'initial', 'conversation_refs': [{'id': 'card'}]}
    ref = owner.collection('daily_summaries').document('day')
    ref.set(summary)
    calls = []

    def respond(request):
        calls.append(request.method)
        if kind == 'card':
            card.update({'transcript_revision': 2})
        else:
            ref.update({'overview': 'next'})
        return httpx.Response(503)

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
            monkeypatch.setattr(webhooks, 'get_pinned_delivery_client', lambda: http)
            with pytest.raises(webhooks._SourceRemoved):
                await webhooks._post_dev_webhook(
                    'day_summary_webhook' if kind == 'day' else 'conversation_created_webhook',
                    'https://webhook.test/hook',
                    conversation_id='card' if kind == 'card' else None,
                    json={'summary_json': summary},
                    dlq_uid='123',
                    retry_delays=(0,),
                )

    asyncio.run(run())
    assert calls == ['POST']


@pytest.fixture
def receiver(saved, monkeypatch):
    from utils import app_integrations as apps

    app = MagicMock(id='app', uid='123', enabled=True)
    app.external_integration.webhook_url = 'https://app.test/hook'
    app.has_capability.return_value = False
    monkeypatch.setattr(apps, 'get_available_apps', lambda *a, **kw: [app])
    monkeypatch.setattr(apps, 'is_app_webhook_disabled', lambda *a: False)
    monkeypatch.setattr(apps, 'plugin_transport', lambda *a: None)
    monkeypatch.setattr(apps, 'get_webhook_circuit_breaker', lambda *a: MagicMock())
    http = AsyncMock()
    http.post.return_value = httpx.Response(200, json={})
    monkeypatch.setattr(apps, 'get_webhook_client', lambda: http)
    return apps, http


def test_success_receipt_survives_read_interruption(receiver, monkeypatch):
    apps, http = receiver
    monkeypatch.setattr(apps, 'conversation_to_dict', lambda c: {'id': c.id})
    monkeypatch.setattr(apps, 'redact_conversation_for_integration', lambda c: c)
    card = SimpleNamespace(id='card', source=None, discarded=False, is_locked=False)
    check = transcript_delivery._read_snapshot
    remaining = 2

    def interrupt(*args):
        nonlocal remaining
        if http.post.await_count and remaining:
            remaining -= 1
            raise TimeoutError
        return check(*args)

    monkeypatch.setattr(transcript_delivery, '_read_snapshot', interrupt)
    for _ in range(2):
        assert (
            asyncio.run(apps.trigger_external_integrations('123', card, require_delivery=True, idempotency_key='key'))
            == []
        )
    http.post.assert_awaited_once()
    assert apps.redis_db.app_delivery_receipt('key', 'app') == 'ack'


def test_pending_read_keeps_effect_available(receiver, monkeypatch):
    from routers import pushd_app_integrations as route

    _, http = receiver
    owner = SimpleNamespace(claim='claim', check=AsyncMock(), begin=AsyncMock(return_value=True), finish=AsyncMock())
    payload = SimpleNamespace(uid='123', segments=[{'text': 'sample'}], conversation_id='card', client_kind='unknown')
    finish = MagicMock()
    release = MagicMock()
    monkeypatch.setattr(route.claims, 'release_request', release)
    monkeypatch.setattr(route.claims, 'finish_request', finish)
    monkeypatch.setattr(route, '_slots', MagicMock())
    monkeypatch.setattr(transcript_delivery, '_read_snapshot', MagicMock(side_effect=TimeoutError))
    asyncio.run(route._run_accepted(owner, payload))
    http.post.assert_not_awaited()
    owner.begin.assert_not_awaited()
    owner.finish.assert_not_awaited()
    finish.assert_not_called()
    release.assert_called_once_with(owner.claim)


def test_claim_intersection(saved, receiver):
    owner, card = saved
    apps, http = receiver
    start = datetime.now(timezone.utc)
    card.update(
        {
            'recording': True,
            'started_at': start,
            'claims': [{'conversation_id': 'child', 'start': start, 'end': start + timedelta(minutes=1)}],
        }
    )
    child = owner.collection('conversations').document('child')
    child.set({'status': 'completed', 'home_hidden': True, 'v3_derived': True, 'v3_recording_ids': ['card']})

    def send(offset):
        asyncio.run(
            apps.trigger_realtime_integrations('123', [{'text': 'sample', 'start': offset, 'end': offset + 2}], 'card')
        )

    send(59)
    http.post.assert_not_awaited()
    send(60)
    child.update({'home_hidden': False})
    send(1)
    assert http.post.await_count == 2


def test_claim_transition_before_post(saved, receiver):
    apps, http = receiver
    _, card = saved

    async def change(effect):
        card.update({'home_hidden': True})
        return True

    owner = SimpleNamespace(check=AsyncMock(), begin=change, finish=AsyncMock())
    asyncio.run(apps.trigger_realtime_integrations('123', [{'text': 'sample'}], 'card', ownership=owner))
    http.post.assert_not_awaited()
    owner.finish.assert_awaited_once()
