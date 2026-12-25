"""The scheduled recap covers everything since the previous recap (RECAP_WINDOW_MODE default)."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

import utils.other.notifications as notif

RUN_NOW = datetime(2026, 12, 3, 22, 0, tzinfo=timezone.utc)


def _previous_end() -> datetime:
    # Keep the previous recap strictly within the 7-day since_last cap regardless of wall-clock date.
    return (datetime.now(timezone.utc) - timedelta(hours=24)).replace(microsecond=0)


class _Convo:
    transcript_segments = [object()]
    discarded = False
    apps_results: list = []

    def __init__(self, cid, created_at):
        self.id = cid
        self.created_at = created_at
        self.structured = SimpleNamespace(title='Bench', category='other', overview='Worked on the bench.')


@pytest.fixture
def fakes(monkeypatch):
    previous_end = _previous_end()
    previous_end_iso = previous_end.isoformat()
    previous_date = previous_end.strftime('%Y-%m-%d')
    monkeypatch.delenv('RECAP_WINDOW_MODE', raising=False)
    monkeypatch.setattr(notif.daily_summaries_db, 'set_daily_summary_generation_status', MagicMock())
    monkeypatch.setattr(notif, 'try_acquire_daily_summary_lock', lambda *_a, **_k: True)
    monkeypatch.setattr(notif, 'release_daily_summary_lock', lambda *_a: None)
    monkeypatch.setattr(notif.daily_summaries_db, 'get_daily_summary_by_date', lambda *_a: None)
    monkeypatch.setattr(
        notif.daily_summaries_db,
        'get_daily_summaries',
        lambda *_a, **_k: [{'date': previous_date, 'window_end': previous_end_iso, 'carry_conversation_ids': ['busy']}],
    )
    reads = []

    def get_conversations(uid, *, start_date, end_date, date_field, limit=100, offset=0, cursor_page=None):
        reads.append((date_field, start_date, end_date))
        return [{'id': 'c1', 'status': 'completed'}, {'id': 'c2', 'status': 'processing'}]

    monkeypatch.setattr(notif.conversations_db, 'get_conversations', get_conversations)
    monkeypatch.setattr(
        notif.conversations_db,
        'get_conversations_by_id',
        lambda uid, ids: [{'id': i, 'status': 'completed'} for i in ids],
    )
    monkeypatch.setattr(notif, 'deserialize_conversations', lambda rows: [_Convo(r['id'], previous_end) for r in rows])
    generated = []

    def generate(uid, conversations, date_str, start, end, **_k):
        generated.append({'ids': [c.id for c in conversations], 'start': start, 'end': end})
        return {'overview': 'o', 'headline': 'h', 'day_emoji': 'x', 'id': 'r1'}

    monkeypatch.setattr(notif, 'generate_comprehensive_daily_summary', generate)
    monkeypatch.setattr(notif, 'memories_learned_payload', lambda *a, **k: [])
    created = []
    monkeypatch.setattr(notif.daily_summaries_db, 'create_daily_summary', lambda uid, p: created.append(p) or 'r1')
    monkeypatch.setattr(notif.daily_summaries_db, 'mark_daily_summary_delivery_completed', lambda *_a: None)
    monkeypatch.setattr(notif, 'send_notification_result', lambda *a, **k: 1)

    async def webhook(*_a, **_k):
        return None

    monkeypatch.setattr(notif, 'day_summary_webhook', webhook)
    return SimpleNamespace(reads=reads, generated=generated, created=created, previous_end=previous_end)


def test_scheduled_recap_reads_since_the_previous_recap(fakes, monkeypatch):
    backfill = MagicMock()
    monkeypatch.setattr(notif, '_backfill_recent_daily_summaries', backfill)

    notif._send_summary_notification(('u1', [], 'America/New_York'))

    start = fakes.previous_end
    assert [r[0] for r in fakes.reads] == ['started_at']
    assert all(r[1] == start for r in fakes.reads)
    [run] = fakes.generated
    assert run['start'] == start and run['end'] > start
    assert sorted(run['ids']) == ['busy', 'c1', 'c2']
    [stored] = fakes.created
    assert stored['window_start'] == start.isoformat()
    assert stored['window_end'] == run['end'].isoformat() == stored['covers_until']
    assert stored['carry_conversation_ids'] == ['c2']
    backfill.assert_not_called()


def test_kill_switch_restores_the_calendar_day(fakes, monkeypatch):
    monkeypatch.setenv('RECAP_WINDOW_MODE', 'calendar_day')
    monkeypatch.setattr(notif, '_backfill_recent_daily_summaries', MagicMock())

    notif._send_summary_notification(('u1', ['token'], 'UTC', RUN_NOW))

    assert [r[0] for r in fakes.reads] == ['started_at']
    assert 'window_start' not in fakes.created[0]


@pytest.mark.parametrize('calendar', [True, False])
def test_quiet_card_and_carry_excluded_but_recap_push_and_webhook_still_sent(fakes, monkeypatch, calendar):
    from unittest.mock import AsyncMock

    if calendar:
        monkeypatch.setenv('RECAP_WINDOW_MODE', 'calendar_day')
    monkeypatch.setattr(notif, '_backfill_recent_daily_summaries', MagicMock())
    monkeypatch.setattr(
        notif.conversations_db,
        'get_conversations',
        lambda *a, **kw: [
            {'id': 'c1', 'status': 'completed'},
            {'id': 'c2', 'status': 'completed', 'v3_quiet_repair': True},
        ],
    )
    monkeypatch.setattr(
        notif.conversations_db,
        'get_conversations_by_id',
        lambda *a: [{'id': 'busy', 'status': 'completed', 'v3_quiet_repair': True}],
    )
    push, webhook = MagicMock(return_value=1), AsyncMock()
    monkeypatch.setattr(notif, 'send_notification_result', push)
    monkeypatch.setattr(notif, 'day_summary_webhook', webhook)
    notif._send_summary_notification(('u1', ['token'], 'UTC', RUN_NOW))
    assert fakes.generated[0]['ids'] == ['c1']
    push.assert_called_once()
    webhook.assert_awaited_once()
