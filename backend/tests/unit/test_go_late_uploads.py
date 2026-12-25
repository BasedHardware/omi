"""A recording Go stores more than 72 hours late: Home shows it, and nothing else happens to it.

``tests/fixtures/go_late_upload_rows.json`` holds the row Go must store. Go checks it in
``backend-go/internal/adapters/batchconv/session_late_test.go``.
"""

import asyncio
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from config import historical_tier
from utils import app_integrations, webhooks
from utils.conversations import historical_minimum, home_step
from utils.conversations.historical_projection import summary_on_open
from utils.conversations.processing_trigger import ProcessingTrigger
from utils.enrichment import admission, age_gate

CASES = json.loads((Path(__file__).parents[1] / 'fixtures/go_late_upload_rows.json').read_text())


def go_row(name, **changes):
    """The shared stamps with the fields every Go upload carries."""
    case = CASES[name]
    started = datetime.now(timezone.utc) - timedelta(seconds=case['age_seconds'])
    row = {
        'id': 'go',
        'sync_batch_session_id': 'go',
        'recording': False,
        'deleted': False,
        'discarded': False,
        'has_content': True,
        'created_at': started,
        'started_at': started,
        'finished_at': started + timedelta(seconds=case['speech_seconds']),
        'capture_time_trust': case['capture_time_trust'],
        'language': case['language'],
        'structured': {'title': 'Recording', 'overview': ''},
        'transcript_segments': [{'text': case['text'], 'start': 0.0, 'end': case['speech_seconds']}],
    }
    for field, value in case['row'].items():
        base, _, nested = field.partition('.')
        if nested:
            row[base][nested] = value
        else:
            row[field] = value
    return {**row, **changes}


@pytest.mark.parametrize('name', sorted(name for name, case in CASES.items() if case['home_step']))
def test_home_shows_late_speech_and_keeps_short_or_repeated_speech_hidden(name):
    assert home_step.classify(go_row(name)) == CASES[name]['home_step']


@pytest.mark.parametrize('name', sorted(CASES))
def test_the_mark_follows_pythons_age_rule(name):
    row = go_row(name)
    now = row['started_at'].timestamp() + CASES[name]['age_seconds']
    late = historical_tier.applies(row['started_at'], row['capture_time_trust'], now)
    assert (row['processing_tier'] == historical_tier.TIER) is late


AGES = json.loads((Path(__file__).parents[1] / 'fixtures/historical_age_cases.json').read_text())


@pytest.mark.parametrize('name', sorted(AGES))
def test_the_age_rule_answers_as_go_does(monkeypatch, name):
    """Go checks the same table in TestLateRuleAnswersAsPythonDoes."""
    monkeypatch.delenv('ENRICHMENT_MAX_AGE_HOURS', raising=False)
    case = AGES[name]
    start, now = (value and datetime.fromtimestamp(value, timezone.utc) for value in (case['start'], case['now']))
    assert historical_tier.applies(start, case['trust'], now) is case['historical']


def test_without_the_mark_home_hides_the_recording():
    """What was stored before: the stand-in title and a debt whose repair window had closed on arrival."""
    pending = datetime.now(timezone.utc).timestamp()
    row = go_row('at_72_hours', summary_first_pending_at=pending, summary_due_at=pending + 72 * 3600)
    row['created_at'] -= timedelta(seconds=60)
    assert home_step.classify(row) == home_step.NOISE


def test_the_mark_starts_no_notification_and_no_model_call(monkeypatch):
    row = go_row('late')
    conversation = SimpleNamespace(**row)
    refused = Mock(side_effect=AssertionError('a late recording was announced'))
    monkeypatch.setattr(webhooks, 'conversation_created_webhook', refused)
    monkeypatch.setattr(app_integrations, 'account_deletion_blocks_user_work', refused)
    monkeypatch.setattr(app_integrations, 'get_available_apps', refused)
    admission.run_created_webhook('synthetic-owner', conversation)
    assert asyncio.run(app_integrations.trigger_external_integrations('synthetic-owner', conversation)) == []
    refused.assert_not_called()

    # Every automatic trigger stores the row without a model. Only the owner's own action runs one.
    generating = {trigger for trigger in ProcessingTrigger if not historical_minimum.short_circuits(row, trigger)}
    assert generating == {
        ProcessingTrigger.HISTORICAL_OPEN,
        ProcessingTrigger.USER_REPROCESS,
        ProcessingTrigger.MERGE,
        ProcessingTrigger.BACKLOG_CHOICE,
    }
    assert summary_on_open(row)
    # Go's summary obligation for the row parks at the age gate, as it did before the mark.
    now = datetime.now(timezone.utc).timestamp()
    assert age_gate.expired({'first_pending_at': now}, row['created_at'], now=now)
