"""Automatic calendar links name the specific event, never an ambient block or an unrelated remote call.

The fixture is 2026-12-13 (America/New_York): 27 cards were linked, 24 to "Fifth Avenue Holiday Open Streets"
(12:00-18:00) and 3 to a remote "Singularity: Biweekly Sync" (23:00-00:00); none to "Whitney Free Second Sunday"
(13:15-15:15), where the owner was 13:15-15:10. Card windows are the linked cards' real start/end minutes (seconds where they decide coverage).
"""

from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import ModuleType, SimpleNamespace

import pytest

from testing.import_isolation import AutoMockModule, load_module_fresh, stub_modules
from utils.conversations import calendar_specificity
from utils.conversations.meeting_context import select_overlapping_meeting

BACKEND_DIR = Path(__file__).resolve().parents[2]
EST = timezone(timedelta(hours=-5))


def at(hhmm, day=13):
    return datetime(2026, 12, day, *map(int, hhmm.split(':')), tzinfo=EST)


def google_event(event_id, summary, start, end, **extra):
    return {
        'id': event_id,
        'summary': summary,
        'start': {'dateTime': start.isoformat()},
        'end': {'dateTime': end.isoformat()},
        **extra,
    }


STREET = google_event('street', 'Fifth Avenue Holiday Open Streets', at('12:00'), at('18:00'))
WHITNEY = google_event('whitney', 'Whitney Free Second Sunday', at('13:15'), at('15:15'))
SYNC = google_event(
    'sync',
    'The Singularity: Biweekly Sync',
    at('23:00'),
    at('00:00', 14),
    hangoutLink='https://meet.google.com/abc-defg-hij',
    attendees=[
        {'email': 'owner@example.com', 'self': True},
        {'email': 'jess@example.com', 'displayName': 'Jess'},
        {'email': 'ali.h@example.com'},
        {'email': 'james@example.com', 'displayName': 'James'},
    ],
)
EVENTS = [STREET, WHITNEY, SYNC]

# (start, end, linked before, linked now) for every Dec 13 card that carried a calendar link.
DEC13 = [
    ('12:37', '12:49', 'street', None),
    ('12:56', '12:57', 'street', None),
    ('13:02', '13:06', 'street', None),
    ('13:07', '13:10', 'street', None),
    ('13:22', '13:26', 'street', 'whitney'),
    ('13:30', '13:42', 'street', 'whitney'),
    ('13:46', '14:12', 'street', 'whitney'),
    ('14:18', '14:19', 'street', 'whitney'),
    ('14:25', '14:28', 'street', 'whitney'),
    ('14:36', '14:48', 'street', 'whitney'),
    ('14:48', '14:54', 'street', 'whitney'),
    ('14:55', '14:58', 'street', 'whitney'),
    ('15:01', '15:10', 'street', 'whitney'),
    ('15:12:46', '15:17:26', 'street', None),  # 48% inside the visit's last minutes
    ('15:32', '15:37', 'street', None),
    ('15:50', '15:55', 'street', None),
    ('16:13', '16:15', 'street', None),
    ('16:29', '16:35', 'street', None),
    ('16:38', '17:04', 'street', None),
    ('17:07', '17:09', 'street', None),
    ('17:12', '17:14', 'street', None),
    ('17:19', '17:21', 'street', None),
    ('17:24', '17:31', 'street', None),
    ('17:35', '18:14', 'street', None),
    ('23:23', '23:24', 'sync', None),
    ('23:44', '23:47', 'sync', None),
    ('23:50', '23:52', 'sync', None),
]


@pytest.fixture(scope='module')
def cl():
    stubbed = [
        'database.users',
        'utils.retrieval.tools.calendar_tools',
        'utils.retrieval.tools.google_utils',
        'utils.executors',
        'utils.integration_telemetry',
        'utils.share_links',
    ]
    fakes: dict[str, ModuleType] = {name: AutoMockModule(name) for name in stubbed}
    with stub_modules(fakes):
        yield load_module_fresh(
            'utils.conversations.calendar_linking', str(BACKEND_DIR / 'utils/conversations/calendar_linking.py')
        )


@pytest.fixture(autouse=True)
def gate_on(monkeypatch):
    monkeypatch.delenv(calendar_specificity.SPECIFICITY_ENV, raising=False)


def card(text='so the food is here and the parachute landed', is_call=None, source='omi'):
    return SimpleNamespace(id='card', is_call=is_call, source=source, transcript_segments=[{'text': text}])


def rejected(source, reason):
    return calendar_specificity.REJECTED.labels(source=source, reason=reason)._value.get()


def linked(cl, start, end, conversation, events=EVENTS):
    event = cl.select_overlapping_calendar_event(events, start, end, conversation=conversation)
    return event['id'] if event else None


@pytest.mark.parametrize(('start', 'end', 'before', 'now'), DEC13)
def test_dec13_cards_link_to_the_museum_visit_or_to_nothing(cl, monkeypatch, start, end, before, now):
    end_day = 14 if end < start else 13
    window = (at(start), at(end, end_day))
    assert linked(cl, *window, card()) == now
    monkeypatch.setenv(calendar_specificity.SPECIFICITY_ENV, 'false')
    assert linked(cl, *window, card()) == before


def test_dec13_totals():
    assert len(DEC13) == 27
    assert sum(1 for *_, now in DEC13 if now == 'whitney') == 9
    assert sum(1 for *_, now in DEC13 if now is None) == 18


def test_an_ambient_block_is_counted_when_skipped(cl):
    before = rejected('google', 'ambient')
    assert linked(cl, at('16:38'), at('17:04'), card()) is None
    assert rejected('google', 'ambient') == before + 1


def test_a_card_covering_most_of_a_long_event_still_links(cl):
    workshop = google_event('workshop', 'Hardware bring-up workshop', at('09:00'), at('13:00'))
    assert linked(cl, at('09:10'), at('12:50'), card(), [workshop]) == 'workshop'
    assert linked(cl, at('10:00'), at('10:30'), card(), [workshop]) is None


def test_an_ordinary_meeting_still_links_a_short_card_inside_it(cl):
    standup = google_event('standup', 'Platform standup', at('10:00'), at('11:00'))
    assert linked(cl, at('10:20'), at('10:25'), card(), [standup]) == 'standup'


@pytest.mark.parametrize(
    ('conversation', 'expected'),
    [
        (card('Ali, can you share the margin chart?'), 'sync'),  # attendee name, from the email local part
        (card('the singularity numbers look better this week'), 'sync'),  # title word
        (card('James said the build is green'), 'sync'),
        (card(is_call=True), 'sync'),  # a card already known to be a call
        (card(source='desktop'), 'sync'),  # captured on the computer the call runs on
        (card(), None),  # house chatter during the call slot
        (card('quick sync about the weekly meeting'), None),  # generic title words identify nothing
    ],
)
def test_a_remote_call_links_only_a_card_that_shares_its_words_or_is_a_call(cl, conversation, expected):
    assert linked(cl, at('23:44'), at('23:47'), conversation) == expected


def test_without_a_conversation_selection_is_unchanged_for_the_discard_override(cl):
    # The override asks only whether some meeting overlaps; it keeps longest-overlap selection.
    assert cl.select_overlapping_calendar_event(EVENTS, at('13:30'), at('13:42')) is STREET
    assert cl.select_overlapping_calendar_event(EVENTS, at('23:44'), at('23:47'), require_accepted=True) is SYNC


def stored(event_id, title, start, end, **extra):
    return {
        'calendar_event_id': event_id,
        'title': title,
        'start_time': start,
        'end_time': end,
        'duration_minutes': int((end - start).total_seconds() // 60),
        'calendar_source': 'system_calendar',
        **extra,
    }


STORED = [
    stored('street', 'Fifth Avenue Holiday Open Streets', at('12:00'), at('18:00')),
    stored('whitney', 'Whitney Free Second Sunday', at('13:15'), at('15:15')),
    stored(
        'sync',
        'The Singularity: Biweekly Sync',
        at('23:00'),
        at('00:00', 14),
        meeting_link='https://meet.google.com/abc-defg-hij',
        participants=[{'name': 'Jess'}, {'name': 'Ali Hajimirza'}],
    ),
]


@pytest.mark.parametrize(
    ('start', 'end', 'conversation', 'expected'),
    [
        (at('13:30'), at('13:42'), card(), 'whitney'),
        (at('16:38'), at('17:04'), card(), None),
        (at('23:44'), at('23:47'), card(), None),
        (at('23:44'), at('23:47'), card('Ali is presenting the roadmap'), 'sync'),
    ],
)
def test_stored_meetings_follow_the_same_rules(start, end, conversation, expected):
    context = select_overlapping_meeting(STORED, started_at=start, finished_at=end, conversation=conversation)
    assert (context.calendar_event_id if context else None) == expected


def test_stored_meetings_switch_off_restores_longest_overlap(monkeypatch):
    monkeypatch.setenv(calendar_specificity.SPECIFICITY_ENV, 'off')
    context = select_overlapping_meeting(STORED, started_at=at('13:30'), finished_at=at('13:42'), conversation=card())
    assert context.calendar_event_id == 'street'
