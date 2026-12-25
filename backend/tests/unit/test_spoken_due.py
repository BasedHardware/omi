"""A spoken date reaches the saved task, in any language, worked out from the recording's own local time.

The model's part (naming the day and quoting the words) is supplied here; a paid run must still measure it.
"""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from langchain_core.runnables import RunnableLambda

from evals.memory_accuracy.adapter import transcript_segments
from evals.memory_accuracy.contracts import DAYS_DIR, load_day
from evals.memory_accuracy.notes_arm import TIMEZONE, started_at
from models.structured_extraction import ExtractedActionItem, StructuredExtraction
from models.task_due import TaskDue
from utils.conversations import action_item_extraction
from utils.conversations.spoken_due import DAY_ONLY, SpokenClock, was_said, normalized_words
from utils.llm import external_integrations
from utils.llm.action_item_normalization import normalize_action_item_due_dates
from utils.task_intelligence.conversation_capture import canonical_conversation_fields

LA = 'America/Los_Angeles'
# Wednesday evening in Los Angeles; already Thursday, December 31 in UTC.
WEDNESDAY = datetime(2026, 12, 30, 20, tzinfo=ZoneInfo(LA))
AFTER_MIDNIGHT = datetime(2026, 12, 31, 0, 30, tzinfo=ZoneInfo(LA))


def recording(text, at=WEDNESDAY, **overrides):
    values = dict(
        id='c1',
        started_at=at.astimezone(timezone.utc),
        finished_at=at.astimezone(timezone.utc) + timedelta(minutes=5),
        is_locked=False,
        transcript_segments=[SimpleNamespace(id='s1', start=0.0, end=9.0, text=text)],
    )
    return SimpleNamespace(**{**values, **overrides})


def saved(conversation, answers, *, tz=LA, now=None, monkeypatch=None):
    """Model answers through the real schema, the date rules and the write payload."""
    now = now or conversation.finished_at + timedelta(minutes=2)
    items = [item.to_action_item() for item in StructuredExtraction(action_items=answers).action_items]
    text = ' '.join(row.text for row in conversation.transcript_segments)
    normalize_action_item_due_dates(items, clock=SpokenClock.of(conversation, tz, text), now=now)
    conversation.structured = SimpleNamespace(action_items=items)
    return action_item_extraction.action_items_for_write('u1', conversation, now, canonical_conversation_fields)


@pytest.fixture(autouse=True)
def _no_profile_read(monkeypatch):
    monkeypatch.setattr(action_item_extraction, 'get_user_full_name', lambda uid: 'Riley Chen')
    monkeypatch.setattr('utils.conversations.media_consumers.is_excluded', lambda *a, **k: False)


def task(due_at=None, due_words=None, **fields):
    return {
        'description': 'Pay the rent',
        'due_at': due_at,
        'due_words': due_words,
        'source_segment_ids': ['s1'],
    } | fields


def local(row, zone=LA):
    return row['due_at'].astimezone(ZoneInfo(zone)).strftime('%Y-%m-%d %H:%M')


# One line per language: Friday, next week, end of the month, in two hours, tomorrow.
SPOKEN = {
    'en': ('Friday', 'next week', 'the end of the month', 'in two hours', 'tomorrow'),
    'es': ('el viernes', 'la próxima semana', 'a fin de mes', 'en dos horas', 'mañana'),
    'fr': ('vendredi', 'la semaine prochaine', 'à la fin du mois', 'dans deux heures', 'demain'),
    'de': ('am Freitag', 'nächste Woche', 'Ende des Monats', 'in zwei Stunden', 'morgen'),
    'pt': ('sexta-feira', 'na semana que vem', 'no fim do mês', 'daqui a duas horas', 'amanhã'),
    'ru': ('в пятницу', 'на следующей неделе', 'в конце месяца', 'через два часа', 'завтра'),
    'tr': ('Cuma günü', 'gelecek hafta', 'ay sonunda', 'İki saat içinde', 'yarın'),
    'vi': ('thứ Sáu', 'tuần sau', 'cuối tháng', 'hai tiếng nữa', 'ngày mai'),
    'ar': ('يوم الجمعة', 'الأسبوع القادم', 'نهاية الشهر', 'بعد ساعتين', 'غدا'),
    'hi': ('शुक्रवार को', 'अगले हफ्ते', 'महीने के अंत में', 'दो घंटे में', 'कल'),
    'ja': ('金曜日', '来週', '月末', '二時間後', '明日'),
    'zh': ('星期五', '下周', '月底', '两个小时后', '明天'),
    'ko': ('금요일', '다음 주', '월말', '두 시간 후', '내일'),
    'th': ('วันศุกร์', 'สัปดาห์หน้า', 'สิ้นเดือน', 'อีกสองชั่วโมง', 'พรุ่งนี้'),
}
UNSPACED = {'ja', 'zh', 'th'}
PHRASES = [
    ('friday', WEDNESDAY, '2027-01-01 09:00'),
    ('next week', WEDNESDAY, '2027-01-04 09:00'),
    ('end of month', WEDNESDAY, '2026-12-31 09:00'),
    ('in 2 hours', WEDNESDAY, '2026-12-30 22:00'),
    ('tomorrow', AFTER_MIDNIGHT, '2026-12-31 09:00'),
]


@pytest.mark.parametrize('language', SPOKEN)
@pytest.mark.parametrize('index', range(len(PHRASES)), ids=[token for token, _, _ in PHRASES])
def test_every_phrase_in_every_language_reaches_the_saved_row(language, index):
    token, at, expected = PHRASES[index]
    words = SPOKEN[language][index]
    gap = '' if language in UNSPACED else ' '
    # The quote may differ from the transcript in case only, and Korean and Arabic attach particles to it.
    attached = {'ko': '까지', 'ar': ''}.get(language, '')
    conversation = recording(f'xx{gap}{words.upper()}{attached}{gap}yy.', at)
    (row,) = saved(conversation, [task(token, words)])
    assert local(row) == expected
    assert row['due']['expression'] == words and row['due']['instant'] == row['due_at']


@pytest.mark.parametrize(
    'token, at, expected',
    [
        ('today', WEDNESDAY, '2026-12-30 18:00'),  # 09:00 is over, so 18:00
        ('today', AFTER_MIDNIGHT, '2026-12-31 09:00'),
        ('tomorrow', WEDNESDAY, '2026-12-31 09:00'),  # not January 1, as UTC would say
        ('wednesday', WEDNESDAY, '2027-01-06 09:00'),  # never the same day
        ('next wednesday', WEDNESDAY, '2027-01-06 09:00'),
        ('thursday', AFTER_MIDNIGHT, '2026-12-31 09:00'),  # the night still belongs to Wednesday
        ('next week friday', WEDNESDAY, '2027-01-08 09:00'),
        ('end of week', WEDNESDAY, '2027-01-01 09:00'),
        ('end of week', datetime(2027, 1, 2, 12, tzinfo=ZoneInfo(LA)), '2027-01-08 09:00'),  # Saturday
        ('next week', datetime(2027, 1, 3, 12, tzinfo=ZoneInfo(LA)), '2027-01-04 09:00'),  # Sunday
        ('next month', WEDNESDAY, '2027-01-01 09:00'),
        ('in 3 days', WEDNESDAY, '2027-01-02 09:00'),
        ('in 2 weeks', WEDNESDAY, '2027-01-13 09:00'),
        ('in 2 months', WEDNESDAY, '2027-02-28 09:00'),
        ('in 90 minutes', WEDNESDAY, '2026-12-30 21:30'),
        ('friday 15:00', WEDNESDAY, '2027-01-01 15:00'),
        ('Friday at 9:05', WEDNESDAY, '2027-01-01 09:05'),
        ('2027-01-15', WEDNESDAY, '2027-01-15 09:00'),
        ('2027-01-15T14:00:00', WEDNESDAY, '2027-01-15 14:00'),
        ('2027-01-15T14:00:00Z', WEDNESDAY, '2027-01-15 06:00'),
        ('2027-03-14', WEDNESDAY, '2027-03-14 09:00'),  # clocks change that night; still 09:00 on the wall
    ],
)
def test_one_rule_per_phrase(token, at, expected):
    (row,) = saved(recording('pay it by then', at), [task(token, 'by then')])
    assert local(row) == expected


def test_the_day_is_the_speakers_and_the_hour_is_the_persons():
    """Said on a trip to Tokyo on Friday morning; the person lives in Los Angeles, where it is still Thursday."""
    at = datetime(2027, 1, 8, 8, tzinfo=ZoneInfo('Asia/Tokyo'))
    conversation = recording('pay it tomorrow, or tomorrow at three', at, capture_timezone='Asia/Tokyo')
    day, hour = saved(conversation, [task('tomorrow', 'tomorrow'), task('tomorrow 15:00', 'tomorrow at three')])
    assert local(day) == '2027-01-09 09:00'
    assert local(hour, 'Asia/Tokyo') == '2027-01-09 15:00'


def test_a_recording_past_midnight_counts_from_when_the_words_were_said():
    rows = [
        SimpleNamespace(id='s1', start=0.0, end=9.0, text='call her tomorrow'),
        SimpleNamespace(id='s2', start=37 * 3600.0, end=37 * 3600.0 + 9, text='pay him tomorrow'),
    ]
    conversation = recording('', transcript_segments=rows, finished_at=WEDNESDAY + timedelta(hours=38))
    first, second = saved(
        conversation,
        [
            task('tomorrow', 'tomorrow', source_segment_ids=['s1']),
            task('tomorrow', 'tomorrow', source_segment_ids=['s2']),
        ],
    )
    # The notes are written after December 31 is over, so the first keeps its day and arms no reminder.
    assert first['due_at'] is None and first['due']['date'] == '2026-12-31'
    assert local(second) == '2027-01-02 09:00'


# ------------------------------------------------------------------------------------- never a burst of reminders


@pytest.mark.parametrize('late', [timedelta(days=4), timedelta(days=30), timedelta(days=400)])
def test_an_old_recording_processed_late_keeps_the_day_and_arms_no_reminder(late):
    conversation = recording('pay it on Friday, or at the end of next month')
    answers = [task('friday', 'Friday'), task('2027-01-31', 'the end of next month')]
    rows = saved(conversation, answers, now=conversation.finished_at + late)
    assert [row['due_at'] for row in rows] == [None, None]
    assert [row['due_confidence'] for row in rows] == [None, None]
    assert [row['due']['date'] for row in rows] == ['2027-01-01', '2027-01-31']


def test_a_retry_after_the_day_is_over_arms_no_reminder():
    """The notes were written in time; the save failed and was retried two days later."""
    conversation = recording('pay it tomorrow')
    saved(conversation, [task('tomorrow', 'tomorrow')])
    now = conversation.finished_at + timedelta(days=2)
    (row,) = action_item_extraction.action_items_for_write('u1', conversation, now, canonical_conversation_fields)
    assert row['due_at'] is None and row['due']['date'] == '2026-12-31'


def test_a_retry_the_same_day_moves_to_the_evening():
    conversation = recording('pay it tomorrow')
    assert local(saved(conversation, [task('tomorrow', 'tomorrow')])[0]) == '2026-12-31 09:00'
    now = datetime(2026, 12, 31, 11, tzinfo=ZoneInfo(LA))
    (row,) = action_item_extraction.action_items_for_write('u1', conversation, now, canonical_conversation_fields)
    assert local(row) == '2026-12-31 18:00' and row['due']['reason'] == DAY_ONLY


@pytest.mark.parametrize(
    'conversation_fields, tz', [({'capture_time_trust': 'untrusted'}, LA), ({}, None), ({}, 'Mars/X')]
)
def test_without_a_trusted_clock_or_zone_the_words_are_kept_and_no_date_is_guessed(conversation_fields, tz):
    (row,) = saved(recording('pay it on Friday', **conversation_fields), [task('friday', 'Friday')], tz=tz)
    assert row['due_at'] is None
    assert row['due']['kind'] == 'unresolved' and row['due']['expression'] == 'Friday'


# ------------------------------------------------------------------------------------------------- bad answers


@pytest.mark.parametrize(
    'due_at, due_words',
    [
        ('friday', None),  # no evidence
        ('friday', ''),
        ('friday', '...'),
        ('friday', 'on Monday'),  # never said
        ('friday', 'rida'),  # a piece of a word
        ('2027-01-01T09:00:00', None),  # the old answer: a calculated date with no words
        (None, 'Friday'),
        ('', 'Friday'),
        (1798790400, 'Friday'),
        ({'day': 'friday'}, 'Friday'),
        ('friday', ['Friday']),
        ('someday', 'Friday'),
        ('2026-02-30', 'Friday'),
        ('friday 25:00', 'Friday'),
        ('friday 15:00+99:00', 'Friday'),
        ('0000-00-00', 'Friday'),
        ('in 999999 days', 'Friday'),
        ('friday\n2027-01-01', 'Friday'),
    ],
)
def test_a_bad_date_costs_the_date_and_never_the_task(due_at, due_words):
    (row,) = saved(recording('pay it on Friday'), [task(due_at, due_words)])
    assert row['description'] == 'Pay the rent'
    assert row['due_at'] is None and (row.get('due') or {}).get('instant') is None


@pytest.mark.parametrize(
    'words, transcript, said',
    [
        ('завтра', 'послезавтра', False),  # "tomorrow" is inside "the day after tomorrow"
        ('mai', 'demain', False),
        ('SEXTA feira', 'na sexta-feira.', True),
        ('明日', 'では、明日までに', True),
        ('五', '星期五', False),  # one character is no evidence
        ('두시간 후', '두 시간 후에', True),
        ('Yarın', 'YARIN', True),
    ],
)
def test_the_quote_must_be_in_the_transcript(words, transcript, said):
    assert was_said(words, normalized_words(transcript)) is said


def test_one_broken_item_never_costs_the_others():
    rows = saved(recording('pay it on Friday'), [{'owner_name': 'x'}, task('friday', 'Friday'), 'nonsense'])
    assert [local(row) for row in rows] == ['2027-01-01 09:00']


# --------------------------------------------------------------------- perfect answers on the labeled conversations


def test_perfect_answers_keep_every_task_and_every_spoken_day_of_the_labeled_conversations():
    tasks = days = 0
    for path in sorted(DAYS_DIR.glob('day_*.json')):
        day = load_day(path)
        for labeled in day.conversations:
            rows = transcript_segments(day, labeled)
            said = {row.id: row.text for row in rows}
            start = started_at(labeled)
            conversation = recording(
                '', transcript_segments=rows, started_at=start, finished_at=start + timedelta(seconds=rows[-1].end)
            )
            gold = labeled.gold.action_items
            answers = [
                task(
                    item.due.isoformat() if item.due else None,
                    said[item.evidence[0]] if item.due else None,
                    description=item.task,
                    source_segment_ids=item.evidence,
                )
                for item in gold
            ]
            written = saved(conversation, answers, tz=TIMEZONE)
            assert [row['description'] for row in written] == [item.task for item in gold]
            for row, item in zip(written, gold):
                stored = row['due_at'].astimezone(ZoneInfo(TIMEZONE)).date() if row['due_at'] else None
                assert stored == item.due
                tasks, days = tasks + 1, days + (item.due is not None)
    assert tasks > 40 and days > 30


def test_the_answer_survives_a_model_dump_round_trip_before_it_is_resolved():
    item = ExtractedActionItem(**task('friday', 'Friday')).to_action_item()
    copy = type(item).model_validate(item.model_dump(mode='json'))
    expected = TaskDue(kind='unresolved', expression='Friday', reason='said:friday')
    assert copy.due.model_dump() == item.due.model_dump() == expected.model_dump()
    assert item.due_at is None


@pytest.mark.parametrize('route', ['message', 'note'])
def test_a_typed_message_or_note_keeps_its_date(monkeypatch, route):
    structured = StructuredExtraction(title='Rent', action_items=[task('in 3 days', 'in three days')])
    model = SimpleNamespace(with_structured_output=lambda schema: SimpleNamespace(invoke=lambda prompt: structured))
    monkeypatch.setattr(
        external_integrations, 'get_llm', lambda *a: RunnableLambda(lambda _: '{}') if route == 'message' else model
    )
    monkeypatch.setattr(external_integrations, 'parser', _Parser(structured))
    now = datetime.now(timezone.utc)
    if route == 'message':
        result = external_integrations.get_message_structure('pay it in three days', now, 'en', LA)
    else:
        result = external_integrations.summarize_experience_text('pay it in three days', tz=LA)
    due = result.action_items[0].due_at.astimezone(ZoneInfo(LA))
    assert due.hour == 9 and timedelta(days=1) < due - now < timedelta(days=4)


class _Parser(RunnableLambda):
    def __init__(self, value):
        super().__init__(lambda _: value)

    def get_format_instructions(self):
        return ''
