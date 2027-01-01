"""The outline writes titles and lines in the stretch's resolved output language (#27805).

The language authority is the shared one (``utils.llm.output_language``): the owner's explicit preference,
else the capture language when the speech agrees with it. A specific non-English language is named in the
volatile instructions; every other stretch keeps its messages byte for byte."""

from datetime import datetime, timedelta, timezone

import pytest

from database import conversations_v3 as store
from tests.unit.test_conversations_v3_review import builder, source  # noqa: F401  (fixture)
from utils.conversations.v3 import context, outline, owner_language, service
from utils.llm.output_language import NON_LANGUAGE_CODES
from utils.user_language import ACCEPTED_BASE_LANGUAGES, LANGUAGE_NAME_TO_BASE, PRIMARY_LANGUAGE_OPTIONS

AT = datetime(2026, 12, 9, tzinfo=timezone.utc)
SPEECH = {
    'af': 'Vandag bespreek ons die plan vir volgende week en wat teen Vrydag gedoen moet word.',
    'en': 'Today we are going over the plan for next week and what has to be done by Friday.',
    'ko': '오늘은 다음 주 계획과 금요일까지 해야 할 일에 대해 이야기하겠습니다 여러분 잘 들어주세요.',
    'ja': '今日は来週の計画と金曜日までにやらなければならないことについて話します。',
    'ru': 'Сегодня мы обсуждаем план на следующую неделю и что нужно сделать до пятницы.',
    'pt': 'Hoje vamos falar sobre o plano para a próxima semana e o que precisa ser feito até sexta-feira.',
}


def segment(start, speech='en'):
    return {'id': str(start), 'start': start, 'end': start + 1, 'text': SPEECH[speech]}


def recording(rid, segments, **fields):
    return {'id': rid, 'started_at': AT, 'transcript_segments': segments, **fields}


def stretch(*recordings, preference=''):
    groups = outline.stretches(list(recordings), AT + timedelta(hours=1))
    assert len(groups) == 1
    outline.pin_language(groups[0], preference)
    return groups[0]


@pytest.mark.parametrize('language', [None, '', 'en', 'en-US', 'multi', 'klingon', 7])
@pytest.mark.parametrize('preference', ['', 'en', 'en-GB', 'multi', 'auto'])
@pytest.mark.parametrize('cache_prefix', [False, True])
def test_english_and_unknown_stretches_keep_their_messages(language, preference, cache_prefix):
    fields = {} if language is None else {'language': language}
    group = stretch(recording('r', [segment(0), segment(5)], **fields), preference=preference)
    baseline = outline.stretches([recording('r', [segment(0), segment(5)])], AT + timedelta(hours=1))[0]
    assert outline.OUTLINE_LANGUAGE not in group
    got = outline.messages(group, timezone.utc, cohesion=True, cache_prefix=cache_prefix)
    assert got == outline.messages(baseline, timezone.utc, cohesion=True, cache_prefix=cache_prefix)
    assert all('language code' not in text for _, text in got)
    assert context.cache_key(group, got) == context.cache_key(baseline, got)


@pytest.mark.parametrize(
    'language,name', [('ko', 'Korean'), ('ja', 'Japanese'), ('ru', 'Russian'), ('pt-BR', 'Portuguese')]
)
@pytest.mark.parametrize('by', ['preference', 'capture'])
def test_a_non_english_stretch_names_its_language_in_both_layouts(language, name, by):
    code = language.split('-')[0]
    segments = [segment(0, code), segment(5, code)]
    if by == 'preference':  # the owner's language wins even when the row carries none
        group = stretch(recording('r', segments), preference=language)
    else:  # no preference: the row's language, confirmed by the speech
        group = stretch(recording('r', segments, language=language))
    baseline = outline.stretches([recording('r', segments)], AT + timedelta(hours=1))[0]
    assert group[outline.OUTLINE_LANGUAGE] == code
    rule = outline.language_rule(code)
    assert name in rule and f'language code {code}' in rule

    plain = outline.messages(group, timezone.utc)
    plain_baseline = outline.messages(baseline, timezone.utc)
    assert plain[0] == ('system', plain_baseline[0][1] + '\n' + rule) and plain[1:] == plain_baseline[1:]

    cached = outline.messages(group, timezone.utc, cache_prefix=True)
    cached_baseline = outline.messages(baseline, timezone.utc, cache_prefix=True)
    assert cached[0] == ('system', outline.outline_cache_prefix())  # the shared provider prefix is untouched
    assert cached[1] == ('system', cached_baseline[1][1] + '\n' + rule) and cached[2:] == cached_baseline[2:]


def test_the_preference_wins_over_the_capture_language():
    korean_rows = recording('r', [segment(0, 'ko'), segment(5, 'ko')], language='ko')
    assert outline.OUTLINE_LANGUAGE not in stretch(korean_rows, preference='en')
    assert stretch(korean_rows, preference='ru')[outline.OUTLINE_LANGUAGE] == 'ru'
    assert stretch(korean_rows, preference='multi')[outline.OUTLINE_LANGUAGE] == 'ko'  # a sentinel is no preference


def test_a_capture_tag_the_speech_contradicts_is_not_pinned():
    english_speech = recording('r', [segment(0, 'en'), segment(5, 'en')], language='ko')
    assert outline.OUTLINE_LANGUAGE not in stretch(english_speech)


def test_the_shared_kill_switch_restores_the_unpinned_prompt(monkeypatch):
    monkeypatch.setenv('EPISODE_OUTPUT_LANGUAGE_PIN', 'off')
    group = stretch(recording('r', [segment(0, 'ko'), segment(5, 'ko')], language='ko'), preference='ko')
    assert outline.OUTLINE_LANGUAGE not in group


def test_a_repinned_stretch_drops_a_language_that_no_longer_resolves():
    group = stretch(recording('r', [segment(0, 'ko')], language='ko'), preference='ko')
    outline.pin_language(group, 'en')
    assert outline.OUTLINE_LANGUAGE not in group


def test_the_language_never_enters_the_fingerprint_or_the_stretch_key():
    korean = stretch(recording('r', [segment(0, 'ko'), segment(5, 'ko')], language='ko'), preference='ko')
    baseline = stretch(recording('r', [segment(0, 'ko'), segment(5, 'ko')]))
    assert korean['fingerprint'] == baseline['fingerprint'] and korean['key'] == baseline['key']


def test_the_capture_language_follows_the_majority_of_the_lines():
    def capture(*recordings):
        return outline.stretches(list(recordings), AT + timedelta(hours=1))[0].get(outline.CAPTURE_LANGUAGE)

    assert (
        capture(
            recording('a', [segment(0), segment(5), segment(10)], language='ko'),
            recording('b', [segment(20)], language='en'),
        )
        == 'ko'
    )
    assert capture(recording('a', [segment(0)], language='ko'), recording('b', [segment(20)], language='ja')) is None
    assert (
        capture(
            recording('a', [segment(0)], language='ko'),
            recording('b', [segment(20), segment(25), segment(30)], language='en'),
        )
        is None
    )


def test_detection_reads_a_bounded_sample_of_the_longest_lines(monkeypatch):
    seen = []

    def resolve(capture, segments, *, preference=''):
        seen.append(segments)
        return capture

    monkeypatch.setattr(outline, 'capture_output_language', resolve)
    long_line = {'id': 'long', 'start': 752, 'end': 753, 'text': SPEECH['ko'] * 3}
    lines = [{'id': str(i), 'start': i * 5, 'end': i * 5 + 1, 'text': '네'} for i in range(300)] + [long_line]
    group = outline.stretches([recording('r', lines, language='ko')], AT + timedelta(hours=2))[0]
    outline.pin_language(group)
    assert len(seen[-1]) == outline.LANGUAGE_SAMPLE_LINES and seen[-1][0]['text'] == long_line['text']
    outline.pin_language(group, 'ko')  # a preference needs no detection
    assert seen[-1] is None


def test_every_named_language_is_a_plain_name():
    assert outline.LANGUAGE_NAMES['zh'] == 'Chinese' and 'multi' not in outline.LANGUAGE_NAMES
    assert all(name and '(' not in name for name in outline.LANGUAGE_NAMES.values())


def test_outline_language_names_cover_every_accepted_language():
    accepted = ACCEPTED_BASE_LANGUAGES.union(LANGUAGE_NAME_TO_BASE.values()) - NON_LANGUAGE_CODES
    for code in accepted:
        assert outline._language_base(code) == code and outline.LANGUAGE_NAMES[code]


@pytest.mark.parametrize('by', ['preference', 'capture'])
def test_an_accepted_language_outside_the_picker_adds_the_outline_rule(by):
    assert 'af' not in dict(PRIMARY_LANGUAGE_OPTIONS)
    segments = [segment(0, 'af'), segment(5, 'af')]
    group = (
        stretch(recording('r', segments), preference='af-ZA')
        if by == 'preference'
        else stretch(recording('r', segments, language='af-ZA'))
    )
    system = outline.messages(group, timezone.utc)[0][1]
    assert 'Afrikaans (language code af)' in system


@pytest.mark.asyncio
@pytest.mark.parametrize('preference,pinned', [('ko', True), ('', False)])
async def test_the_builder_pass_pins_the_owners_language_into_the_model_call(builder, monkeypatch, preference, pinned):
    _, prompts = builder
    monkeypatch.setattr(owner_language, 'cached_language_preference', lambda uid: preference)
    monkeypatch.setattr(store, 'load', lambda uid, **kw: ({'r': source()}, {}, []))
    await service.reconcile('u')
    assert prompts
    system = '\n'.join(text for role, text in prompts[-1] if role == 'system')
    assert (outline.language_rule('ko') in system) is pinned


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'unsettled',
    [None, 'title_locked', 'overview', 'summary_coverage', 'outline_kind', 'owner_extent', 'stored_outline'],
)
async def test_language_fingerprint_miss_reuses_outline_only_for_settled_rows(builder, monkeypatch, unsettled):
    committed, prompts = builder
    raw = source()
    monkeypatch.setenv('OMI_V3_OUTLINE_POLICY', 'off')  # the unpinned rekey lives only on the kill-switch path
    monkeypatch.setattr(owner_language, 'cached_language_preference', lambda uid: 'en')
    monkeypatch.setattr(store, 'load', lambda uid, **kw: ({'r': raw}, {}, []))
    assert await service.reconcile('u') == 'committed'
    [prior], [cached] = committed[-1][4:6]
    prior.update(status='completed', title_locked=True, summary_covers_through=prior['finished_at'])
    stored = {
        'title': 'Saved title',
        'emoji': '📌',
        'overview': 'The plan and Friday deadline are recorded.',
        'sections': [{'heading': 'Deadline', 'body_markdown': 'Friday.'}],
        'participants': [{'name': 'Sam', 'source': 'transcript'}],
    }
    prior['structured'] = dict(stored)
    if unsettled == 'title_locked':
        prior['title_locked'] = False
    elif unsettled == 'overview':
        prior['structured']['overview'] = ''
    elif unsettled == 'summary_coverage':
        prior.pop('summary_covers_through')
    elif unsettled == 'outline_kind':
        prior.pop('outline_kind')
    elif unsettled == 'owner_extent':
        prior['finished_at'] -= timedelta(seconds=1)
    prompts.clear()

    def model(uid, prompt):
        prompts.append(prompt)
        return (
            '{"conversations":[{"first_line":1,"title":"Vrydagplan","emoji":"📅","line":"Die plan is vir Vrydag.",'
            '"kind":"conversation","sections":[{"first_line":1,"title":"Sperdatum"}],"people":["Sam"]}]}'
        )

    monkeypatch.setattr(owner_language, 'cached_language_preference', lambda uid: 'af')
    monkeypatch.setattr(service.models, 'outline', model)
    cached_rows = [] if unsettled == 'stored_outline' else [cached]
    monkeypatch.setattr(store, 'load', lambda uid, **kw: ({'r': raw}, {prior['id']: prior}, cached_rows))
    assert await service.reconcile('u') == 'committed'
    [row], [rekeyed] = committed[-1][4:6]
    assert row['id'] == prior['id']
    assert rekeyed['fingerprint'] != cached['fingerprint']
    if unsettled is None:
        assert not prompts
        assert rekeyed['entries'] == cached['entries']
        assert row['structured'] == stored
        cached_rows[:] = [rekeyed]
        assert await service.reconcile('u') == 'committed'
        assert not prompts
        gap = timedelta(minutes=20)
        later = source('later', started_at=raw['started_at'] + gap, finished_at=raw['finished_at'] + gap)
        monkeypatch.setattr(
            store, 'load', lambda uid, **kw: ({'r': raw, 'later': later}, {prior['id']: prior}, [cached])
        )
        assert await service.reconcile('u') == 'committed'
        assert len(prompts) == 1
        assert prompts[0][-1] == ('human', 'Preceding conversation: A plan\nYou made a plan.')
    else:
        assert len(prompts) == 1 and rekeyed['entries'] != cached['entries']
        # The cache prefix (default on) carries the language rule in the second system message.
        assert 'Afrikaans (language code af)' in '\n'.join(text for _, text in prompts[0])
    if unsettled == 'overview':
        assert row['structured']['overview'] == 'Die plan is vir Vrydag.'
    if unsettled == 'summary_coverage':
        assert row['structured'] == {
            'title': 'Saved title',
            'emoji': '📌',
            'overview': stored['overview'],
            'sections': [{'heading': 'Sperdatum', 'body_markdown': ''}],
            'participants': [{'name': 'Sam', 'source': 'transcript'}],
        }


def test_the_preference_is_read_once_per_process_window(monkeypatch):
    import database.cache
    from database.cache_manager import InMemoryCacheManager

    reads = []

    def read(uid):
        reads.append(uid)
        return 'ko'

    cache = InMemoryCacheManager()
    monkeypatch.setattr(owner_language, 'language_preference', read)
    monkeypatch.setattr(database.cache, 'get_memory_cache', lambda: cache)
    assert [owner_language.cached_language_preference('owner') for _ in range(3)] == ['ko'] * 3
    assert reads == ['owner']


def test_without_a_process_cache_the_preference_is_read_directly(monkeypatch):
    import database.cache

    def unavailable():
        raise ConnectionError('no cache')

    monkeypatch.setattr(owner_language, 'language_preference', lambda uid: 'ja')
    monkeypatch.setattr(database.cache, 'get_memory_cache', unavailable)
    assert owner_language.cached_language_preference('owner') == 'ja'
