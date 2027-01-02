"""Tests for async webhook delivery (issue #6369 Phase 1).

Verifies that realtime_transcript_webhook and send_audio_bytes_developer_webhook
use httpx.AsyncClient instead of blocking requests.post.
"""

import ast
import asyncio
import os
import re
import socket
import sys
from unittest.mock import MagicMock, AsyncMock, patch

import pytest

import utils.webhooks as webhooks_module
from models.users import WebhookType
from testing.bounded_http import mock_post
from utils.webhooks import realtime_transcript_webhook, send_audio_bytes_developer_webhook, day_summary_webhook


@pytest.fixture(autouse=True)
def _stub_webhook_db_helpers(monkeypatch):
    """Hermetic defaults for the DB-interfacing names ``utils.webhooks`` binds.

    Replaces the former module-scope ``sys.modules`` stubs of ``database.redis_db``
    etc. Individual tests override specific names via ``with patch(...)`` as needed.
    """
    monkeypatch.setattr(socket, "getaddrinfo", lambda *_: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("8.8.8.8", 0))])
    monkeypatch.setattr(webhooks_module, "as_sent", lambda uid, conversation: conversation)
    monkeypatch.setattr(webhooks_module, "enqueue_dev_webhook_dlq", MagicMock())
    monkeypatch.setattr(webhooks_module, "user_webhook_status_db", MagicMock(return_value=True))
    monkeypatch.setattr(webhooks_module, "get_user_webhook_db", MagicMock(return_value="https://example.com/webhook"))
    monkeypatch.setattr(webhooks_module, "disable_user_webhook_db", MagicMock())
    monkeypatch.setattr(
        webhooks_module, "initialize_user_webhook_status_db", MagicMock(side_effect=lambda uid, kind, enabled: enabled)
    )
    monkeypatch.setattr(webhooks_module, "record_dev_webhook_success", MagicMock())
    monkeypatch.setattr(webhooks_module, "record_dev_webhook_failure", MagicMock(return_value=False))
    monkeypatch.setattr(webhooks_module, "send_bounded", mock_post)


class TestRealtimeTranscriptWebhook:
    """Test realtime_transcript_webhook uses httpx async."""

    @pytest.mark.asyncio
    async def test_success_sends_via_httpx(self):
        """Verify webhook uses httpx.AsyncClient.post, not requests.post."""
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.json.return_value = {}

        mock_client = AsyncMock()
        mock_client.post = AsyncMock(return_value=mock_response)

        with patch("utils.webhooks.get_pinned_delivery_client", return_value=mock_client):
            await realtime_transcript_webhook("uid-1", [{"text": "hello"}])

        mock_client.post.assert_called_once()
        call_args = mock_client.post.call_args
        assert "segments" in call_args.kwargs.get("json", {})

    @pytest.mark.asyncio
    async def test_notification_on_200_with_message(self):
        """Verify webhook notification sent when response has message > 5 chars."""
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.json.return_value = {"message": "Important alert here"}

        mock_client = AsyncMock()
        mock_client.post = AsyncMock(return_value=mock_response)

        with patch("utils.webhooks.get_pinned_delivery_client", return_value=mock_client), patch(
            "utils.webhooks.send_webhook_notification"
        ) as mock_notify:
            await realtime_transcript_webhook("uid-1", [{"text": "hello"}])
            mock_notify.assert_called_once_with("uid-1", "Important alert here")

    @pytest.mark.asyncio
    async def test_no_notification_on_short_message(self):
        """Verify no notification for messages <= 5 chars."""
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.json.return_value = {"message": "hi"}

        mock_client = AsyncMock()
        mock_client.post = AsyncMock(return_value=mock_response)

        with patch("utils.webhooks.get_pinned_delivery_client", return_value=mock_client), patch(
            "utils.webhooks.send_webhook_notification"
        ) as mock_notify:
            await realtime_transcript_webhook("uid-1", [{"text": "hello"}])
            mock_notify.assert_not_called()

    @pytest.mark.asyncio
    async def test_disabled_webhook_skips(self):
        """Verify disabled webhook returns early without HTTP call."""
        mock_client = AsyncMock()

        with patch("utils.webhooks.user_webhook_status_db", return_value=False), patch(
            "utils.webhooks.get_pinned_delivery_client", return_value=mock_client
        ):
            await realtime_transcript_webhook("uid-1", [{"text": "hello"}])
            mock_client.post.assert_not_called()

    @pytest.mark.asyncio
    async def test_timeout_error_handled(self):
        """Verify httpx timeout is caught and logged."""
        import httpx

        mock_client = AsyncMock()
        mock_client.post = AsyncMock(side_effect=httpx.TimeoutException("connect timeout"))

        with patch("utils.webhooks.get_pinned_delivery_client", return_value=mock_client), patch(
            "utils.webhooks._get_dev_webhook_retry_delays", return_value=()
        ):
            # Should not raise
            await realtime_transcript_webhook("uid-1", [{"text": "hello"}])


class TestSendAudioBytesDeveloperWebhook:
    """Test send_audio_bytes_developer_webhook uses httpx async."""

    @pytest.mark.asyncio
    async def test_success_sends_via_httpx(self):
        """Verify audio bytes webhook uses httpx.AsyncClient.post."""
        mock_response = MagicMock()
        mock_response.status_code = 200

        mock_client = AsyncMock()
        mock_client.post = AsyncMock(return_value=mock_response)

        with patch("utils.webhooks.get_pinned_delivery_client", return_value=mock_client):
            await send_audio_bytes_developer_webhook("uid-1", 8000, bytearray(b'\x00' * 100))

        mock_client.post.assert_called_once()
        call_args = mock_client.post.call_args
        assert call_args.kwargs.get("headers", {}).get("Content-Type") == "application/octet-stream"

    @pytest.mark.asyncio
    async def test_bytearray_converted_to_bytes_at_call_site(self):
        """Verify bytearray is converted to bytes inline at httpx call (required by httpx 0.28)."""
        mock_response = MagicMock()
        mock_response.status_code = 200

        mock_client = AsyncMock()
        mock_client.post = AsyncMock(return_value=mock_response)

        with patch("utils.webhooks.get_pinned_delivery_client", return_value=mock_client):
            await send_audio_bytes_developer_webhook("uid-1", 8000, bytearray(b'\xab\xcd'))

        call_args = mock_client.post.call_args
        sent_content = call_args.kwargs.get("content")
        assert isinstance(sent_content, bytes)
        assert sent_content == b'\xab\xcd'

    @pytest.mark.asyncio
    async def test_url_comma_parsing(self):
        """Verify url,seconds format is parsed correctly — seconds stripped, only URL used."""
        mock_response = MagicMock()
        mock_response.status_code = 200

        mock_client = AsyncMock()
        mock_client.post = AsyncMock(return_value=mock_response)

        with patch("utils.webhooks.get_user_webhook_db", return_value="https://example.com/audio,10"), patch(
            "utils.webhooks.get_pinned_delivery_client", return_value=mock_client
        ):
            await send_audio_bytes_developer_webhook("uid-1", 8000, bytearray(b'\x00'))

        call_url = mock_client.post.call_args[0][0]
        assert call_url.startswith("https://8.8.8.8/audio")
        assert mock_client.post.call_args.kwargs["headers"]["Host"] == "example.com"
        assert ",10" not in call_url

    @pytest.mark.asyncio
    async def test_disabled_webhook_skips(self):
        """Verify disabled webhook returns early."""
        mock_client = AsyncMock()

        with patch("utils.webhooks.user_webhook_status_db", return_value=False), patch(
            "utils.webhooks.get_pinned_delivery_client", return_value=mock_client
        ):
            await send_audio_bytes_developer_webhook("uid-1", 8000, bytearray(b'\x00'))
            mock_client.post.assert_not_called()

    @pytest.mark.asyncio
    async def test_invalid_webhook_url_skips(self):
        mock_client = AsyncMock()

        with patch("utils.webhooks.get_user_webhook_db", return_value="ftp://evil.example/audio,5"), patch(
            "utils.webhooks.get_pinned_delivery_client", return_value=mock_client
        ):
            await send_audio_bytes_developer_webhook("uid-1", 8000, bytearray(b'\x00' * 100))
            mock_client.post.assert_not_called()

    @pytest.mark.asyncio
    async def test_invalid_sample_rate_skips(self):
        mock_client = AsyncMock()

        with patch("utils.webhooks.get_pinned_delivery_client", return_value=mock_client):
            await send_audio_bytes_developer_webhook("uid-1", 12, bytearray(b'\x00' * 100))
            mock_client.post.assert_not_called()

    @pytest.mark.asyncio
    async def test_large_payload_is_sent_in_one_second_chunks(self):
        mock_response = MagicMock()
        mock_response.status_code = 200

        mock_client = AsyncMock()
        mock_client.post = AsyncMock(return_value=mock_response)

        sample_rate = 8000
        chunk_size = sample_rate * 2  # 1s of PCM16 mono
        payload = bytearray(b'\x11' * (chunk_size + 100))

        with patch("utils.webhooks.get_pinned_delivery_client", return_value=mock_client):
            await send_audio_bytes_developer_webhook("uid-1", sample_rate, payload)

        assert mock_client.post.call_count == 2
        first = mock_client.post.call_args_list[0].kwargs["content"]
        second = mock_client.post.call_args_list[1].kwargs["content"]
        assert len(first) == chunk_size
        assert len(second) == 100
        assert first + second == bytes(payload)

    @pytest.mark.asyncio
    async def test_per_uid_lock_serializes_overlapping_sends(self):
        release_first = asyncio.Event()
        first_started = asyncio.Event()
        call_order: list[str] = []

        async def slow_then_fast_post(url, **kwargs):
            call_order.append("enter")
            if not first_started.is_set():
                first_started.set()
                await release_first.wait()
            call_order.append("exit")
            response = MagicMock()
            response.status_code = 200
            return response

        mock_client = AsyncMock()
        mock_client.post = AsyncMock(side_effect=slow_then_fast_post)

        with patch("utils.webhooks.get_pinned_delivery_client", return_value=mock_client), patch(
            "utils.webhooks._get_dev_webhook_retry_delays", return_value=()
        ):
            first = asyncio.create_task(send_audio_bytes_developer_webhook("uid-lock", 8000, bytearray(b'\x01')))
            await first_started.wait()
            second = asyncio.create_task(send_audio_bytes_developer_webhook("uid-lock", 8000, bytearray(b'\x02')))
            await asyncio.sleep(0)
            assert call_order == ["enter"]
            release_first.set()
            await asyncio.gather(first, second)

        assert call_order == ["enter", "exit", "enter", "exit"]
        assert mock_client.post.call_count == 2


class TestConversationAndSummaryWebhooksStructural:
    """AST-based structural tests for conversation_created_webhook and day_summary_webhook.

    These were migrated from blocking requests to async httpx. Verify the migration
    is in place and uses httpx (not requests) without importing the module at the
    class level (to avoid heavy transitive deps).
    """

    @staticmethod
    def _read_webhooks_source() -> str:
        webhooks_path = os.path.join(os.path.dirname(__file__), '..', '..', 'utils', 'webhooks.py')
        with open(webhooks_path, encoding='utf-8') as f:
            return f.read()

    @staticmethod
    def _parse_webhooks_ast():
        webhooks_path = os.path.join(os.path.dirname(__file__), '..', '..', 'utils', 'webhooks.py')
        with open(webhooks_path, encoding='utf-8') as f:
            return ast.parse(f.read())

    def test_conversation_created_webhook_is_async(self):
        """conversation_created_webhook must be defined as an async function."""
        tree = self._parse_webhooks_ast()
        async_funcs = {node.name for node in ast.walk(tree) if isinstance(node, ast.AsyncFunctionDef)}
        assert (
            'conversation_created_webhook' in async_funcs
        ), "conversation_created_webhook must be async — it was migrated from blocking requests to httpx"

    def test_day_summary_webhook_is_async(self):
        """day_summary_webhook must be defined as an async function."""
        tree = self._parse_webhooks_ast()
        async_funcs = {node.name for node in ast.walk(tree) if isinstance(node, ast.AsyncFunctionDef)}
        assert (
            'day_summary_webhook' in async_funcs
        ), "day_summary_webhook must be async — it was migrated from blocking requests to httpx"

    def test_webhooks_does_not_import_requests(self):
        """utils/webhooks.py must not import the blocking requests library."""
        source = self._read_webhooks_source()
        # Allow 'requests' only as part of another name (e.g. 'allow_request')
        bare_import = re.search(r'^import requests\b', source, re.MULTILINE)
        from_import = re.search(r'^from requests\b', source, re.MULTILINE)
        assert (
            bare_import is None and from_import is None
        ), "utils/webhooks.py must not import the blocking 'requests' library — use httpx.AsyncClient"

    def test_webhooks_uses_httpx_client(self):
        """utils/webhooks.py must use the shared pinned-delivery httpx client."""
        source = self._read_webhooks_source()
        assert (
            'get_pinned_delivery_client' in source
        ), "webhooks.py must use get_pinned_delivery_client() (shared httpx.AsyncClient) for HTTP calls"

    def test_conversation_created_webhook_uses_await_post(self):
        """conversation_created_webhook must await an async HTTP post, not call requests.post."""
        source = self._read_webhooks_source()
        start = source.index('async def conversation_created_webhook')
        # End at next top-level async def
        next_def = source.find('\nasync def ', start + 1)
        if next_def == -1:
            next_def = len(source)
        func_body = source[start:next_def]

        assert 'await' in func_body, "conversation_created_webhook must use await for async HTTP call"
        assert '_post_dev_webhook(' in func_body, "conversation_created_webhook must use the async webhook helper"
        assert (
            'requests.post' not in func_body
        ), "conversation_created_webhook must not use blocking requests.post — use httpx.AsyncClient"

    def test_day_summary_webhook_uses_await_post(self):
        """day_summary_webhook must await an async HTTP post, not call requests.post."""
        source = self._read_webhooks_source()
        start = source.index('async def day_summary_webhook')
        next_def = source.find('\nasync def ', start + 1)
        if next_def == -1:
            next_def = len(source)
        func_body = source[start:next_def]

        assert 'await' in func_body, "day_summary_webhook must use await for async HTTP call"
        assert '_post_dev_webhook(' in func_body, "day_summary_webhook must use the async webhook helper"
        assert (
            'requests.post' not in func_body
        ), "day_summary_webhook must not use blocking requests.post — use httpx.AsyncClient"


class TestDaySummaryWebhookJsonField:
    """Verify the new ``summary_json`` field is sent alongside the legacy ``summary`` string.

    The wire format keeps ``summary`` as a Python ``repr`` string for backward
    compatibility (existing receivers depend on it). The new ``summary_json``
    field carries the exact same payload as a real JSON object so receivers can
    migrate off ``ast.literal_eval``-style parsing. These tests pin both
    behaviours to prevent silent regressions in either direction.
    """

    _SAMPLE_SUMMARY_JSON = {
        "id": "summary-abc",
        "date": "2024-01-15",
        "headline": "Productive day with three meetings",
        "overview": "You had a productive day focused on project planning.",
        "day_emoji": "💼",
        "stats": {"total_conversations": 3, "total_duration_minutes": 120, "action_items_count": 1},
        "highlights": [],
        "action_items": [],
        "unresolved_questions": [],
        "decisions_made": [],
        "knowledge_nuggets": [],
        "locations": [],
    }

    @pytest.mark.asyncio
    async def test_payload_includes_summary_json_as_dict_and_keeps_legacy_summary(self):
        """Both legacy ``summary`` (str) and new ``summary_json`` (dict) must travel together."""
        mock_response = MagicMock()
        mock_response.status_code = 200

        mock_client = AsyncMock()
        mock_client.post = AsyncMock(return_value=mock_response)

        legacy_summary_str = str(self._SAMPLE_SUMMARY_JSON)

        with patch("utils.webhooks.get_pinned_delivery_client", return_value=mock_client):
            await day_summary_webhook("uid-1", legacy_summary_str, self._SAMPLE_SUMMARY_JSON)

        mock_client.post.assert_called_once()
        payload = mock_client.post.call_args.kwargs["json"]

        assert isinstance(
            payload["summary_json"], dict
        ), f"summary_json must be a JSON object, got {type(payload['summary_json'])}: {payload['summary_json']!r}"
        assert payload["summary_json"]["headline"] == "Productive day with three meetings"

        assert isinstance(payload["summary"], str), "legacy summary must remain a string for backward compatibility"
        assert payload["summary"] == legacy_summary_str

        assert payload["uid"] == "uid-1"
        assert payload["created_at"].endswith("+00:00")

    @pytest.mark.asyncio
    async def test_summary_json_defaults_to_none_when_not_supplied(self):
        """Callers that haven't migrated yet still get a well-formed payload (summary_json: null)."""
        mock_response = MagicMock()
        mock_response.status_code = 200

        mock_client = AsyncMock()
        mock_client.post = AsyncMock(return_value=mock_response)

        with patch("utils.webhooks.get_pinned_delivery_client", return_value=mock_client):
            await day_summary_webhook("uid-1", "{'legacy': 'repr'}")

        payload = mock_client.post.call_args.kwargs["json"]
        assert payload["summary_json"] is None
        assert payload["summary"] == "{'legacy': 'repr'}"


class TestSendSummaryNotificationWiresSummaryJson:
    """Static guard that ``_send_summary_notification`` passes the dict as ``summary_json``.

    Avoids importing notifications.py (which pulls in Firestore / LLM / pytz) by
    grepping the source. Mirrors the existing static-wiring tests in
    test_async_http_infrastructure.py.
    """

    def test_notifications_passes_summary_data_as_summary_json(self):
        path = os.path.join(os.path.dirname(__file__), '..', '..', 'utils', 'other', 'notifications.py')
        with open(path, encoding='utf-8') as f:
            src = f.read()

        assert 'day_summary_webhook(uid, str(summary_data), summary_data)' in src, (
            "_send_summary_notification must pass summary_data (dict) as the summary_json arg of day_summary_webhook "
            "so receivers get a real JSON object alongside the legacy repr string."
        )


class TestCircuitBreakerIntegration:
    """Test circuit breaker integration in webhook functions."""

    @pytest.mark.asyncio
    async def test_transcript_webhook_skips_when_circuit_open(self):
        """realtime_transcript_webhook must skip HTTP call when circuit breaker is open."""
        mock_cb = MagicMock()
        mock_cb.allow_request.return_value = False

        mock_client = AsyncMock()

        with patch("utils.webhooks.get_webhook_circuit_breaker", return_value=mock_cb), patch(
            "utils.webhooks.get_pinned_delivery_client", return_value=mock_client
        ):
            await realtime_transcript_webhook("uid-1", [{"text": "hello"}])
            mock_client.post.assert_not_called()

    @pytest.mark.asyncio
    async def test_transcript_webhook_records_success_on_200(self):
        """realtime_transcript_webhook must call record_success on successful HTTP call."""
        mock_cb = MagicMock()
        mock_cb.allow_request.return_value = True

        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.json.return_value = {}

        mock_client = AsyncMock()
        mock_client.post = AsyncMock(return_value=mock_response)
        attempt = MagicMock()

        with patch("utils.webhooks.get_webhook_circuit_breaker", return_value=mock_cb), patch(
            "utils.webhooks.get_pinned_delivery_client", return_value=mock_client
        ), patch("utils.webhooks.ClientJourneyAttempt", return_value=attempt) as journey_factory:
            await realtime_transcript_webhook("uid-1", [{"text": "hello"}], client_kind='mobile_android')
            mock_cb.record_success.assert_called_once()
        journey_factory.assert_called_once_with('app_webhook_delivery', 'mobile_android')
        attempt.succeed.assert_called_once_with()
        attempt.fail.assert_not_called()

    @pytest.mark.asyncio
    async def test_transcript_webhook_records_failure_on_exception(self):
        """realtime_transcript_webhook must call record_failure on HTTP exception."""
        mock_cb = MagicMock()
        mock_cb.allow_request.return_value = True

        mock_client = AsyncMock()
        mock_client.post = AsyncMock(side_effect=Exception("connection refused"))
        attempt = MagicMock()

        with patch("utils.webhooks.get_webhook_circuit_breaker", return_value=mock_cb), patch(
            "utils.webhooks.get_pinned_delivery_client", return_value=mock_client
        ), patch("utils.webhooks._get_dev_webhook_retry_delays", return_value=()), patch(
            "utils.webhooks.ClientJourneyAttempt", return_value=attempt
        ):
            await realtime_transcript_webhook("uid-1", [{"text": "hello"}])
            mock_cb.record_failure.assert_called_once()
        attempt.fail.assert_called_once_with('provider_error')
        attempt.succeed.assert_not_called()

    @pytest.mark.asyncio
    async def test_audio_bytes_webhook_skips_when_circuit_open(self):
        """send_audio_bytes_developer_webhook must skip HTTP call when circuit breaker is open."""
        mock_cb = MagicMock()
        mock_cb.allow_request.return_value = False

        mock_client = AsyncMock()

        with patch("utils.webhooks.get_webhook_circuit_breaker", return_value=mock_cb), patch(
            "utils.webhooks.get_pinned_delivery_client", return_value=mock_client
        ):
            await send_audio_bytes_developer_webhook("uid-1", 8000, bytearray(b'\x00' * 100))
            mock_client.post.assert_not_called()


class TestConversationCreatedCircuitOpenDlq:
    """An open breaker must park memory_created deliveries in the DLQ, not drop them."""

    @staticmethod
    def _memory():
        memory = MagicMock()
        memory.is_locked = False
        memory.client_platform = None
        return memory

    @pytest.mark.asyncio
    async def test_circuit_open_enqueues_payload_to_dlq(self):
        mock_cb = MagicMock()
        mock_cb.allow_request.return_value = False
        mock_client = AsyncMock()
        payload = {"id": "conversation-1"}

        with patch("utils.webhooks.get_webhook_circuit_breaker", return_value=mock_cb), patch(
            "utils.webhooks.get_pinned_delivery_client", return_value=mock_client
        ), patch("utils.webhooks._build_conversation_webhook_payload_sync", return_value=payload):
            await webhooks_module.conversation_created_webhook("uid-1", self._memory())

        mock_client.post.assert_not_called()
        webhooks_module.enqueue_dev_webhook_dlq.assert_called_once()
        kwargs = webhooks_module.enqueue_dev_webhook_dlq.call_args.kwargs
        assert kwargs["webhook_name"] == "memory_created_webhook"
        assert kwargs["webhook_url"] == "https://example.com/webhook?uid=uid-1"
        assert kwargs["status_code"] == 0
        assert kwargs["error"] == "circuit_open"
        assert kwargs["uid"] == "uid-1"
        assert kwargs["payload"] == payload
        assert kwargs["idempotency_key"]
        mock_cb.record_failure.assert_not_called()

    @pytest.mark.asyncio
    async def test_circuit_open_privacy_block_skips_dlq(self):
        mock_cb = MagicMock()
        mock_cb.allow_request.return_value = False

        with patch("utils.webhooks.get_webhook_circuit_breaker", return_value=mock_cb), patch(
            "utils.webhooks._build_conversation_webhook_payload_sync", side_effect=RuntimeError("blocked")
        ), patch("utils.webhooks._is_privacy_blocked", return_value=True):
            await webhooks_module.conversation_created_webhook("uid-1", self._memory())

        webhooks_module.enqueue_dev_webhook_dlq.assert_not_called()

    @pytest.mark.asyncio
    async def test_circuit_open_refused_dispatch_permit_skips_dlq(self, monkeypatch):
        """A payload stored instead of sent must pass the same privacy dispatch check."""
        import types

        blocked = type('BatchPrivacyBlocked', (Exception,), {})
        permit = MagicMock()
        permit.at_dispatch_async = AsyncMock(side_effect=blocked('refused'))
        dispatch = MagicMock()
        dispatch.get.return_value = permit
        cert = types.ModuleType('database.batch_privacy_cert')
        cert._DISPATCH = dispatch
        cert.BatchPrivacyBlocked = blocked
        monkeypatch.setitem(sys.modules, 'database.batch_privacy_cert', cert)
        build = MagicMock(return_value={"id": "conversation-1"})
        mock_cb = MagicMock()
        mock_cb.allow_request.return_value = False

        with patch("utils.webhooks.get_webhook_circuit_breaker", return_value=mock_cb), patch(
            "utils.webhooks._build_conversation_webhook_payload_sync", build
        ):
            await webhooks_module.conversation_created_webhook("uid-1", self._memory())

        permit.at_dispatch_async.assert_awaited_once()
        build.assert_not_called()
        webhooks_module.enqueue_dev_webhook_dlq.assert_not_called()

    @pytest.mark.asyncio
    async def test_circuit_open_allowed_dispatch_permit_enqueues_and_releases_hold(self, monkeypatch):
        import types

        hold = MagicMock()
        permit = MagicMock()
        permit.at_dispatch_async = AsyncMock(return_value=hold)
        dispatch = MagicMock()
        dispatch.get.return_value = permit
        cert = types.ModuleType('database.batch_privacy_cert')
        cert._DISPATCH = dispatch
        cert.BatchPrivacyBlocked = type('BatchPrivacyBlocked', (Exception,), {})
        monkeypatch.setitem(sys.modules, 'database.batch_privacy_cert', cert)
        mock_cb = MagicMock()
        mock_cb.allow_request.return_value = False

        with patch("utils.webhooks.get_webhook_circuit_breaker", return_value=mock_cb), patch(
            "utils.webhooks._build_conversation_webhook_payload_sync", return_value={"id": "conversation-1"}
        ):
            await webhooks_module.conversation_created_webhook("uid-1", self._memory())

        hold.close.assert_called_once_with()
        webhooks_module.enqueue_dev_webhook_dlq.assert_called_once()

    @pytest.mark.asyncio
    async def test_circuit_open_payload_build_failure_does_not_raise(self):
        mock_cb = MagicMock()
        mock_cb.allow_request.return_value = False

        with patch("utils.webhooks.get_webhook_circuit_breaker", return_value=mock_cb), patch(
            "utils.webhooks._build_conversation_webhook_payload_sync", side_effect=RuntimeError("firestore down")
        ):
            await webhooks_module.conversation_created_webhook("uid-1", self._memory())

        webhooks_module.enqueue_dev_webhook_dlq.assert_not_called()


class TestWebhookFirstTimeSetup:
    """#11365: a stored setting with no endpoint must not toggle the webhook on."""

    def test_audio_bytes_delay_only_setting_stays_disabled(self):
        """'<url>,<seconds>' with the URL cleared has nowhere to deliver to."""
        with patch.object(webhooks_module, "get_user_webhook_db", return_value=",5"):
            assert webhooks_module.webhook_first_time_setup("uid-1", WebhookType.audio_bytes) is False
            webhooks_module.initialize_user_webhook_status_db.assert_called_once_with(
                "uid-1", WebhookType.audio_bytes, False
            )

    def test_configured_audio_bytes_setting_enables(self):
        with patch.object(webhooks_module, "get_user_webhook_db", return_value="https://example.com/audio,5"):
            assert webhooks_module.webhook_first_time_setup("uid-1", WebhookType.audio_bytes) is True
            webhooks_module.initialize_user_webhook_status_db.assert_called_once_with(
                "uid-1", WebhookType.audio_bytes, True
            )

    def test_blank_url_stays_disabled(self):
        with patch.object(webhooks_module, "get_user_webhook_db", return_value="   "):
            assert webhooks_module.webhook_first_time_setup("uid-1", WebhookType.memory_created) is False
            webhooks_module.initialize_user_webhook_status_db.assert_called_once_with(
                "uid-1", WebhookType.memory_created, False
            )


@pytest.mark.asyncio
@pytest.mark.parametrize('offline', [False, True])
async def test_webhook_denial_never_claims_half_open_probe(monkeypatch, offline):
    from database.conversation_markers import ConversationMarkersUnavailable

    monkeypatch.setattr(webhooks_module, 'run_blocking', AsyncMock(side_effect=[True, 'https://example.invalid']))
    breaker = MagicMock()
    journey = MagicMock()
    monkeypatch.setattr(webhooks_module, 'get_webhook_circuit_breaker', breaker)
    monkeypatch.setattr(webhooks_module, 'ClientJourneyAttempt', journey)
    gate = AsyncMock(return_value=False, side_effect=ConversationMarkersUnavailable if offline else None)
    if offline:
        with pytest.raises(ConversationMarkersUnavailable):
            await webhooks_module.realtime_transcript_webhook('owner', [], live_check=gate)
    else:
        await webhooks_module.realtime_transcript_webhook('owner', [], live_check=gate)
    breaker.assert_not_called()
    journey.assert_not_called()


@pytest.mark.asyncio
async def test_live_checks_survive_one_sink_cancellation(monkeypatch):
    from utils import executors
    from utils.conversations import outgoing

    started, finish = asyncio.Event(), asyncio.Event()

    async def wait_for_source(*args):
        started.set()
        await finish.wait()
        return True

    monkeypatch.setattr(executors, 'run_blocking', wait_for_source)
    allowed = outgoing.live_batch_check('owner', 'note', [])
    first = asyncio.create_task(allowed())
    await started.wait()
    second = asyncio.create_task(allowed())
    first.cancel()
    finish.set()
    with pytest.raises(asyncio.CancelledError):
        await first
    assert await second


@pytest.mark.asyncio
@pytest.mark.parametrize('kind', ['audio', 'transcript', 'button'])
@pytest.mark.parametrize('status', [400, 503])
async def test_live_webhooks_use_bounded_single_retry_and_skip_4xx(monkeypatch, kind, status):
    client, sleep = AsyncMock(), AsyncMock()
    client.post.return_value = MagicMock(status_code=status)
    monkeypatch.setattr(webhooks_module, 'get_pinned_delivery_client', lambda: client)
    monkeypatch.setattr(webhooks_module, 'get_webhook_circuit_breaker', lambda url: MagicMock())
    monkeypatch.setattr(webhooks_module, '_get_dev_webhook_retry_delays', lambda: (1, 5, 30))
    monkeypatch.setattr(asyncio, 'sleep', sleep)
    if kind == 'audio':
        await send_audio_bytes_developer_webhook('owner', 8000, bytearray(b'abc'))
    elif kind == 'transcript':
        await realtime_transcript_webhook('owner', [{'text': 'hello'}])
    else:
        await webhooks_module.button_event_webhook(
            'owner', button_event='single', device_id='device', event_id='event', timestamp='2026-10-03T00:00:00Z'
        )
    if status == 400:
        assert client.post.await_count == 1
        assert sleep.await_args_list == []
    elif kind == 'button':
        assert client.post.await_count == 4
        assert [c.args[0] for c in sleep.await_args_list] == [1, 5, 30]
    else:
        assert client.post.await_count == 2
        assert [c.args[0] for c in sleep.await_args_list] == [0.25]


@pytest.mark.asyncio
async def test_audio_webhook_retries_transient_chunk_and_continues_remaining_chunks(monkeypatch):
    client, sleep = AsyncMock(), AsyncMock()
    # Chunk 1 fails both attempts (503, 503); chunk 2 recovers on its single bounded retry (503, 200).
    client.post.side_effect = [
        MagicMock(status_code=503),
        MagicMock(status_code=503),
        MagicMock(status_code=503),
        MagicMock(status_code=200),
    ]
    breaker = MagicMock()
    breaker.allow_request.return_value = True
    monkeypatch.setattr(webhooks_module, 'get_pinned_delivery_client', lambda: client)
    monkeypatch.setattr(webhooks_module, 'get_webhook_circuit_breaker', lambda url: breaker)
    monkeypatch.setattr(webhooks_module, '_get_dev_webhook_retry_delays', lambda: (1, 5, 30))
    monkeypatch.setattr(asyncio, 'sleep', sleep)

    sample_rate = 8000
    chunk_size = sample_rate * 2
    payload = bytearray(b'\x11' * chunk_size + b'\x22' * 100)
    await send_audio_bytes_developer_webhook('owner', sample_rate, payload)

    assert client.post.await_count == 4
    assert [c.args[0] for c in sleep.await_args_list] == [0.25, 0.25]
    assert breaker.record_failure.call_count == 1
    assert breaker.record_success.call_count == 1
