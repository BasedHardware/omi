"""The scheduled recap takes the conversations no earlier recap covered, and records them."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

import utils.other.notifications as notif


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
    previous_date = (previous_end - timedelta(days=1)).strftime('%Y-%m-%d')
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

    def index(uid, *, start_date, end_date, date_field, **_k):
        reads.append((date_field, start_date, end_date))
        recent = previous_end + timedelta(hours=1)
        return [
            {'id': 'c1', 'status': 'completed', 'started_at': recent},
            {'id': 'c2', 'status': 'processing', 'started_at': recent},
            {'id': 'busy', 'status': 'completed', 'started_at': previous_end - timedelta(hours=1)},
        ]

    monkeypatch.setattr(notif.conversations_db, 'get_conversations', index)
    monkeypatch.setattr(notif.conversations_db, 'get_conversations_by_id', lambda uid, ids: [{'id': i} for i in ids])
    monkeypatch.setattr(notif.recap_window, 'app_cards', lambda _uid, rows: rows)
    monkeypatch.setattr(notif, 'deserialize_conversations', lambda rows: [_Convo(r['id'], previous_end) for r in rows])
    generated = []

    def generate(uid, conversations, date_str, start, end, **_k):
        generated.append({'ids': [c.id for c in conversations], 'start': start, 'end': end})
        return {'overview': 'o', 'headline': 'h', 'day_emoji': 'x', 'id': 'r1'}

    monkeypatch.setattr(notif, 'generate_comprehensive_daily_summary', generate)
    monkeypatch.setattr(notif, 'memories_learned_payload', lambda *a, **k: [])
    created = []
    monkeypatch.setattr(
        notif.daily_summaries_db, 'create_daily_summary_if_absent', lambda uid, p: created.append(p) or ('r1', True, p)
    )
    monkeypatch.setattr(notif.daily_summaries_db, 'mark_daily_summary_delivery_completed', lambda *_a: None)
    monkeypatch.setattr(notif, 'send_notification_detailed', lambda *a, **k: (["tok1"], [], []))

    async def webhook(*_a, **_k):
        return None

    monkeypatch.setattr(notif, 'day_summary_webhook', webhook)
    return SimpleNamespace(reads=reads, generated=generated, created=created, previous_end=previous_end)


def test_scheduled_recap_takes_uncovered_conversations_and_records_coverage(fakes):
    notif._send_summary_notification(('u1', [], 'America/New_York'))

    assert [r[0] for r in fakes.reads] == ['started_at']
    [run] = fakes.generated
    assert run['start'] == fakes.previous_end and run['end'] > run['start']
    assert sorted(run['ids']) == ['busy', 'c1']
    [stored] = fakes.created
    assert stored['coverage_basis'] == notif.recap_window.COVERAGE_BASIS
    assert stored['window_start'] == fakes.previous_end.isoformat()
    assert stored['window_end'] == run['end'].isoformat() == stored['covers_until']
    assert 'carry_conversation_ids' not in stored


def test_quietly_repaired_card_is_left_out_but_the_recap_push_and_webhook_still_go(fakes, monkeypatch):
    monkeypatch.setattr(
        notif.conversations_db,
        'get_conversations_by_id',
        lambda uid, ids: [{'id': i, 'v3_quiet_repair': i == 'busy'} for i in ids],
    )
    push, webhook = MagicMock(return_value=(["token"], [], [])), AsyncMock()
    monkeypatch.setattr(notif, 'send_notification_detailed', push)
    monkeypatch.setattr(notif, 'day_summary_webhook', webhook)

    notif._send_summary_notification(('u1', ['token'], 'America/New_York'))

    assert fakes.generated[0]['ids'] == ['c1']
    push.assert_called_once()
    webhook.assert_awaited_once()
