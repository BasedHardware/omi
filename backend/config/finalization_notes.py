"""Admission policy for durable, managed one-shot notes."""

import os

NOTES_AGENT_ENABLED = 'CONVERSATION_NOTES_AGENT_ENABLED'


def notes_agent_enabled() -> bool:
    return os.getenv(NOTES_AGENT_ENABLED, 'true').strip().lower() not in {'false', 'off', '0', 'no'}


def admit_v2_notes() -> bool:
    # Agent eligibility depends on evidence assembled after the job is created.
    # Only pin jobs created while agentic notes are disabled.
    return not notes_agent_enabled() and os.getenv('LISTEN_FINALIZATION_NOTES_V2_ADMISSION', '').strip().lower() == 'on'
