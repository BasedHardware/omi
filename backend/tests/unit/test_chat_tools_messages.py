"""
Tests for chat tools message sending capability.

Covers the ExternalIntegration model chat_messages fields.
"""

import os

os.environ.setdefault(
    "ENCRYPTION_SECRET",
    "omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv",
)

from models.app import ExternalIntegration


class TestExternalIntegrationModel:
    """Test ExternalIntegration model with chat_messages fields."""

    def test_model_accepts_all_chat_messages_fields(self):
        """ExternalIntegration model accepts all chat_messages configuration fields."""
        ext = ExternalIntegration(
            chat_messages_enabled=True,
            chat_messages_target='main',
            chat_messages_notify=True,
        )

        assert ext.chat_messages_enabled is True
        assert ext.chat_messages_target == 'main'
        assert ext.chat_messages_notify is True

    def test_model_defaults(self):
        """ExternalIntegration model has correct defaults for chat_messages fields."""
        ext = ExternalIntegration()

        assert ext.chat_messages_enabled is False
        assert ext.chat_messages_target == 'app'
        assert ext.chat_messages_notify is False

    def test_target_validation_main(self):
        """Target value 'main' is valid."""
        ext = ExternalIntegration(chat_messages_target='main')
        assert ext.chat_messages_target == 'main'

    def test_target_validation_app(self):
        """Target value 'app' is valid."""
        ext = ExternalIntegration(chat_messages_target='app')
        assert ext.chat_messages_target == 'app'
