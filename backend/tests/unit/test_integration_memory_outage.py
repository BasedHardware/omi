"""An app that sends text for memory extraction must hear that nobody read it."""

from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException

import routers.integration as integration
import utils.conversations.memories as integration_memories
from models.integrations import ExternalIntegrationCreateMemory
from models.memory_contracts import MemoryExtractionError


def test_an_app_is_told_to_resend_text_nobody_read(monkeypatch):
    def extract(*_args, strict=False, **_kwargs):
        if strict:
            raise MemoryExtractionError('external_text_memory_extractor')
        return []  # what the extractor answers for an outage unless asked to be strict

    monkeypatch.setattr(integration_memories, 'extract_memories_from_text', extract)
    monkeypatch.setattr(integration, 'verify_api_key', lambda *_a: True)
    monkeypatch.setattr(integration, 'check_rate_limit_inline', lambda *_a: None)
    monkeypatch.setattr(integration.apps_db, 'get_app_by_id_db', lambda _id: {'id': 'app'})
    monkeypatch.setattr(integration.redis_db, 'get_enabled_apps', lambda _uid: ['app'])
    monkeypatch.setattr(integration.apps_utils, 'app_can_create_memories', lambda _app: True)
    monkeypatch.setattr(integration, 'record_product_event', MagicMock())
    monkeypatch.setattr(integration_memories.users_db, 'get_user_language_preference', lambda _uid: 'en')

    with pytest.raises(HTTPException) as error:
        integration.create_memories_via_integration(
            None, 'app', ExternalIntegrationCreateMemory(text='I moved to Lisbon'), 'user-1', 'Bearer key'
        )
    assert error.value.status_code == 503
    integration.record_product_event.assert_not_called()
