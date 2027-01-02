"""Regression test: an empty daily-summary overview must not produce an empty push body.

utils.other.notifications._send_summary_notification built the notification body with
str(summary_data.get('overview', 'Tap to see your daily summary')). get's default only applies to
an ABSENT key. DailySummaryPayload.overview defaults to "", so a thin day yields a present-but-empty
overview -> get returns "" -> the fallback string is dead code -> an empty daily-summary push. The
body now falls back to the default text when overview is empty.

The day under test carries a conversation with a real overview so the pre-LLM summary-content
gate (flip-review F-12) lets generation through: this file pins the *delivery* fallback for a
generator that returned an empty overview, not the titles-only decline.
"""

from types import SimpleNamespace

import pytest

import utils.other.notifications as notif


@pytest.fixture(autouse=True)
def _stubbed_recap_inputs(monkeypatch):
    # Input selection is covered by test_recap_window; these cases stub the conversation read.
    def inputs(uid, date_str, start, now):
        read = notif.conversations_db.get_conversations
        return start, read(uid, start_date=start, end_date=now, date_field='started_at')

    monkeypatch.setattr(notif.recap_window, 'uncovered_inputs', inputs)


class _FakeConvo:
    transcript_segments = [object()]
    discarded = False
    apps_results: list = []

    def __init__(self) -> None:
        self.structured = SimpleNamespace(overview='You had 3 conversations today.')


def _drive(monkeypatch, overview):
    sent = []
    monkeypatch.setattr(notif, 'try_acquire_daily_summary_lock', lambda *a, **k: True)
    monkeypatch.setattr(notif.daily_summaries_db, 'get_daily_summary_by_date', lambda *a, **k: None)
    monkeypatch.setattr(notif.daily_summaries_db, 'mark_daily_summary_delivery_completed', lambda *a, **k: None)
    monkeypatch.setattr(notif.conversations_db, 'get_conversations', lambda *a, **k: [{'is_locked': False, 'id': 'c1'}])
    monkeypatch.setattr(notif, 'deserialize_conversations', lambda items: [_FakeConvo() for _ in items])
    monkeypatch.setattr(
        notif,
        'generate_comprehensive_daily_summary',
        lambda *a, **k: {'overview': overview, 'headline': 'H', 'day_emoji': 'X'},
    )
    monkeypatch.setattr(
        notif.daily_summaries_db, 'create_daily_summary_if_absent', lambda uid, data: ('sid', True, data)
    )
    monkeypatch.setattr(notif.postprocess_executor, 'submit', lambda *a, **k: None)
    monkeypatch.setattr(notif, 'day_summary_webhook', lambda *a, **k: None)
    # The scheduled send now selects the day's learned memories for the review
    # card. Without a stub this reaches the real MemoryService and issues a live
    # Firestore query from a unit test, which hangs under api_core's retry.
    monkeypatch.setattr(notif, 'memories_learned_payload', lambda *a, **k: [])
    # Scheduled delivery now uses the result-bearing send API so it can retain
    # recipients when no device accepted the push.
    monkeypatch.setattr(notif, 'send_notification_detailed', lambda *a, **k: sent.append(a) or (["tok1"], [], []))

    notif._send_summary_notification(('u1', ['tok1']))
    assert sent, 'send_notification_detailed was not called'
    return sent[0][2]  # summary_body is the 3rd positional arg


def test_empty_overview_uses_fallback_body(monkeypatch):
    body = _drive(monkeypatch, '')
    assert body == 'Tap to see your daily summary'


def test_nonempty_overview_is_used(monkeypatch):
    body = _drive(monkeypatch, 'You had 3 conversations today.')
    assert body == 'You had 3 conversations today.'
