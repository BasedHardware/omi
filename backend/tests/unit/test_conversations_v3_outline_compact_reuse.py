"""OMI_V3_OUTLINE_COMPACT_REUSE: default on reuses paid outlines and sends the compact cached prefix; off restores
the previous outline prompt, cache request and cache lookup."""

from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock

import pytest

from config import llm_spend
from tests.unit.test_conversations_v3_claim_growth import strict  # noqa: F401
from utils.conversations.v3 import models, outline, outline_reuse, service

T0 = datetime(2026, 12, 6, 3, tzinfo=timezone.utc)
SWITCH = 'OMI_V3_OUTLINE_COMPACT_REUSE'


@pytest.fixture(autouse=True)
def _default(monkeypatch):
    monkeypatch.delenv(SWITCH, raising=False)


def lines(count, words=10, step=60):
    return [
        {
            'start': T0 + timedelta(seconds=step * i),
            'end': T0 + timedelta(seconds=step * i + 30),
            'text': ' '.join(['word'] * words),
            'speaker': 'S1',
            'conversation_id': 'r1',
            'segment': {'text': ' '.join(['word'] * words)},
        }
        for i in range(count)
    ]


def group(count, words=10):
    stretch = lines(count, words)
    return {
        'key': 'k1',
        'fingerprint': f'f{count}',
        'lines': stretch,
        'end': stretch[-1]['end'],
        'locked': False,
        'outline_ready': True,
    }


ENTRIES = [
    {'first_line': 1, 'title': 'a', 'line': '', 'kind': 'conversation', 'sections': [{'first_line': 1, 'title': 'a'}]},
    {'first_line': 6, 'title': 'b', 'line': '', 'kind': 'conversation', 'sections': [{'first_line': 6, 'title': 'b'}]},
]


P = 'prompt-key'


def paid_row(count=10, words=10, prompt=P):
    return {'entries': ENTRIES, **outline_reuse.growth_fields(group(count, words), ENTRIES, prompt)}


def prompt_of(stretch):
    """The prompt key ``_outlines_by_lines`` computes for the stretch (policy ``key``, nothing before it)."""
    return outline_reuse.prompt_key([])


@pytest.mark.parametrize('value,enabled', [(None, True), ('on', True), ('off', False), ('false', False), ('0', False)])
def test_switch_defaults_on_and_off_disables(monkeypatch, value, enabled):
    if value is not None:
        monkeypatch.setenv(SWITCH, value)
    assert llm_spend.v3_outline_compact_reuse_enabled() is enabled


def test_growth_reuse_reanchors_entries_by_start_time():
    reused = outline_reuse.growth_reuse(group(15), paid_row(10), P)
    assert [entry['first_line'] for entry in reused] == [1, 6]
    assert [entry['sections'][0]['first_line'] for entry in reused] == [1, 6]


@pytest.mark.parametrize(
    'count,words,expected',
    [
        (19, 10, True),
        (20, 10, False),  # lines doubled
        (12, 20, False),  # words doubled
    ],
)
def test_growth_reuse_stops_at_twice_the_paid_stretch(count, words, expected):
    assert (outline_reuse.growth_reuse(group(count, words), paid_row(10), P) is not None) is expected


def test_growth_reuse_caps_new_words():
    row = paid_row(100, 10)  # 1000 words paid
    assert outline_reuse.growth_reuse(group(159, 10), row, P) is not None  # 590 new words
    assert outline_reuse.growth_reuse(group(161, 10), row, P) is None  # 610 new words


def test_growth_reuse_refuses_a_changed_output_language():
    row = paid_row(10)
    assert outline_reuse.growth_reuse({**group(12), outline.OUTLINE_LANGUAGE: 'de'}, row, P) is None
    assert outline_reuse.growth_reuse(group(12), row, P) is not None


def test_growth_reuse_refuses_failed_or_unanchored_rows():
    row = paid_row(10)
    assert (
        outline_reuse.growth_reuse(group(12), {**row, 'entries': [{**ENTRIES[0], '_outline_failed': True}]}, P) is None
    )
    assert outline_reuse.growth_reuse(group(12), {**row, 'c_anchors': []}, P) is None
    assert outline_reuse.growth_reuse(group(12), None, P) is None


def test_growth_fields_keep_the_paid_baseline():
    grown = outline_reuse.growth_fields(group(15), ENTRIES, 'new-prompt', paid_row(10))
    assert (grown['c_lines'], grown['c_key'], grown['c_prompt']) == (10, 'k1', P)
    assert outline_reuse.growth_fields(group(15), ENTRIES, P)['c_lines'] == 15


def test_growth_reuse_refuses_revised_paid_lines():
    row = paid_row(10)
    revised = group(12)
    revised['lines'][3] = {**revised['lines'][3], 'text': 'word word corrected'}
    assert outline_reuse.growth_reuse(revised, row, P) is None
    assert outline_reuse.growth_reuse(group(12), row, P) is not None  # an append keeps the paid lines
    assert outline_reuse.growth_reuse(group(12), {**row, 'c_head': None}, P) is None  # a row stored before the digest


def test_growth_reuse_refuses_a_changed_prompt_or_preceding_conversation():
    assert outline_reuse.growth_reuse(group(12), paid_row(10), 'another-prompt-key') is None
    assert outline_reuse.growth_reuse(group(12), paid_row(10, prompt=None), P) is None  # a row stored before the stamp
    assert outline_reuse.prompt_key([]) != outline_reuse.prompt_key([('human', 'Preceding conversation: x')])


def test_a_prompt_deploy_changes_the_prompt_key(monkeypatch):
    before = outline_reuse.prompt_key([])
    monkeypatch.setattr(outline, 'SYSTEM_PROMPT', outline.SYSTEM_PROMPT + '\nNew cut rule')
    assert outline_reuse.prompt_key([]) != before
    monkeypatch.undo()
    monkeypatch.setattr(outline_reuse.context, 'CONTEXT_VERSION', 'next-context-version')
    assert outline_reuse.prompt_key([]) != before


class Owners:
    def __init__(self, rows):
        self.rows = rows

    def owner_of(self, line):
        for row in self.rows:
            if row['started_at'] <= line['start'] <= row['finished_at']:
                return row
        return None


def settled(cid, start, end, **extra):
    return {
        'id': cid,
        'started_at': start,
        'finished_at': end,
        'title_locked': True,
        'outline_kind': 'conversation',
        'structured': {'title': cid, 'overview': 'o', 'emoji': 'x'},
        'summary_covers_through': end,
        **extra,
    }


def test_settled_entries_rebuild_owned_cards_and_refuse_unsettled():
    stretch = group(10)
    first = settled('a', T0, T0 + timedelta(seconds=270))
    second = settled('b', T0 + timedelta(seconds=300), T0 + timedelta(hours=1))
    entries = outline_reuse.settled_entries(stretch, Owners([first, second]))
    assert [(e['first_line'], e['title']) for e in entries] == [(1, 'a'), (6, 'b')]
    assert outline_reuse.settled_entries(stretch, Owners([first, {**second, 'summary_covers_through': None}])) is None
    assert outline_reuse.settled_entries(stretch, Owners([first, {**second, 'title_locked': False}])) is None
    assert outline_reuse.settled_entries(stretch, Owners([first, {**second, 'deleted': True}])) is None
    assert outline_reuse.settled_entries(stretch, None) is None


def test_settled_hit_is_never_a_growth_baseline():
    stretch = group(10)
    owners = Owners(
        [
            settled('a', T0, T0 + timedelta(seconds=270)),
            settled('b', T0 + timedelta(seconds=300), T0 + timedelta(hours=1)),
        ]
    )
    hit = outline_reuse.reuse(stretch, owners, paid_row(), P, 'lk', {})
    assert hit['settled'] and not any(field in hit for field in outline_reuse.GROWTH_FIELDS)
    assert outline_reuse.row_fields(stretch, hit['entries'], P, hit) == {}
    # its row stores no c_key, so the next growth finds no paid row to re-anchor the copied card titles onto
    assert outline_reuse.paid_rows([{'entries': hit['entries'], 'lines_key': 'lk'}]) == {}


def test_transcript_breakpoint_splits_on_a_line_end():
    text = 'Transcript:\n' + '\n'.join('x' * 99 for _ in range(60))
    message = models._transcript_breakpoint(('human', text))
    head, tail = message['content']
    assert head['text'] + tail['text'] == text
    assert head['text'].endswith('\n') and len(head['text']) <= models.TRANSCRIPT_BREAKPOINT_CHARS
    assert 'prompt_cache_breakpoint' in head and 'prompt_cache_breakpoint' not in tail
    assert models._transcript_breakpoint(('human', 'short')) == ('human', 'short')


def outline_messages(prefix, text='Transcript:\n' + '\n'.join('z' * 99 for _ in range(60))):
    return [('system', prefix), ('system', 'rules'), ('human', text), ('human', 'bg')]


def test_default_outline_request_uses_compact_prefix_and_marks_the_transcript():
    assert outline.messages(group(3), timezone.utc, cache_prefix=True)[0] == (
        'system',
        outline.OUTLINE_CACHE_PREFIX_COMPACT,
    )
    request, options = models._outline_cache_request('u', outline_messages(outline.OUTLINE_CACHE_PREFIX_COMPACT))
    assert request[0]['content'][0]['text'] == outline.OUTLINE_CACHE_PREFIX_COMPACT
    assert request[2]['content'][0]['prompt_cache_breakpoint'] == {'mode': 'explicit'}
    assert request[3] == ('human', 'bg')
    assert options['extra_body']['prompt_cache_key']


def test_off_restores_the_previous_outline_prompt_and_request(monkeypatch):
    monkeypatch.setenv(SWITCH, 'off')
    assert outline.messages(group(3), timezone.utc, cache_prefix=True)[0] == ('system', outline.OUTLINE_CACHE_PREFIX)
    messages = outline_messages(outline.OUTLINE_CACHE_PREFIX)
    request, options = models._outline_cache_request('u', messages)
    assert request[1:] == messages[1:]  # the transcript is sent unmarked
    assert request[0]['content'][0]['text'] == outline.OUTLINE_CACHE_PREFIX
    assert options['extra_body']['prompt_cache_key']
    assert models._outline_cache_request('u', outline_messages(outline.OUTLINE_CACHE_PREFIX_COMPACT))[1] == {}


def test_compact_prefix_is_shorter_but_cacheable():
    compact = outline.OUTLINE_CACHE_PREFIX_COMPACT
    assert len(compact) < len(outline.OUTLINE_CACHE_PREFIX)
    # 1,052 o200k tokens when written; the provider's explicit-cache floor is 1,024 (~4.9 characters per token here).
    assert len(compact) >= 5000
    for rule in ('"first_line"', '"kind"', '"media"', '"background"', '"voice_work"', '"resumes_previous"'):
        assert rule in compact


class Evidence:
    def visited(self, paid):
        pass

    def labels(self, *a):
        return {}


async def by_lines(monkeypatch, cached, stretch, derived, ownership=None, *, token='t', custom_timing=False):
    async def derive(uid, key, token, group, messages, fingerprint, report, **kw):
        derived.append(kw.get('save_extra')(ENTRIES) if kw.get('save_extra') else None)
        return ENTRIES, {}

    async def renew(*a):
        return None

    async def no_tz(uid):
        return timezone.utc

    async def pin(uid, groups):
        return None

    if derived is not None:
        monkeypatch.setattr(service, '_derive_outline', derive)
    monkeypatch.setattr(service, '_renew_lease', renew)
    monkeypatch.setattr(service.capture_timezone, 'outline_timezone', no_tz)
    monkeypatch.setattr(service.owner_language, 'pin', pin)
    monkeypatch.setattr(service.pass_budget, 'admit_expensive_work', lambda *a: None)
    monkeypatch.setattr(service.context, 'outline_sources', lambda uid, groups: {})
    monkeypatch.setattr(service.context, 'outline_block', lambda *a: 'background')
    report = {}
    outlines, cache = await service._outlines_by_lines(
        'u',
        'builder',
        token,
        [stretch],
        cached,
        report,
        policy_name='key',
        silence_seconds=300,
        silence_gap=outline.SILENCE,
        cohesion=False,
        custom_timing=custom_timing,
        on_open=True,
        unlocked_page=None,
        retry_failed_outlines=False,
        preserve_open_cache=False,
        evidence=Evidence(),
        flex_owner_deadline=None,
        clock=None,
        end_watch=None,
        derive=True,
        ownership=ownership,
    )
    return outlines, cache, report


@pytest.mark.asyncio
@pytest.mark.parametrize('has_paid', [False, True])
async def test_repeated_settled_passes_keep_only_the_paid_baseline(monkeypatch, has_paid):
    derived = []
    owners = Owners([settled('finished', T0, group(10)['end'])])
    paid = {'fingerprint': 'old', 'lines_key': 'old', **paid_row(8, prompt=prompt_of(group(8)))}
    original = [paid] if has_paid else []
    cache = original.copy()
    for _ in range(2):
        outlines, cache, report = await by_lines(monkeypatch, cache, group(10), derived, owners)
        assert report['outline_growth_reused_settled'] == 1
        assert outlines[0][0]['title'] == 'finished'
        assert cache == original
    assert not derived

    outlines, cache, report = await by_lines(monkeypatch, cache, group(12), derived, owners)
    assert outlines[0][0]['title'] == 'a'
    # The new speech starts a card after the finished one, so the paid baseline is not stretched over it.
    assert len(derived) == 1
    assert cache[0]['c_lines'] == 12


@pytest.mark.asyncio
async def test_a_grown_stretch_reuses_its_paid_outline_by_default(monkeypatch):
    derived = []
    cached = [{'fingerprint': 'old', 'lines_key': 'old', **paid_row(10, prompt=prompt_of(group(10)))}]
    outlines, cache, report = await by_lines(monkeypatch, cached, group(15), derived)
    assert derived == [] and report['outline_growth_reused_growth'] == 1
    assert [entry['first_line'] for entry in outlines[0]] == [1, 6]
    assert cache[0]['c_lines'] == 10  # the reused row keeps the paid baseline


@pytest.mark.asyncio
async def test_off_pays_for_the_grown_stretch(monkeypatch):
    monkeypatch.setenv(SWITCH, 'off')
    derived = []
    cached = [{'fingerprint': 'old', 'lines_key': 'old', **paid_row(10, prompt=prompt_of(group(10)))}]
    outlines, cache, report = await by_lines(monkeypatch, cached, group(15), derived)
    assert len(derived) == 1 and 'outline_growth_reused_growth' not in report
    assert set(derived[0]) == {'lines_key'}  # the saved row still carries its lines key
    assert 'c_lines' not in cache[0]


@pytest.mark.asyncio
async def test_a_paid_outline_saves_its_lines_key_and_growth_baseline(monkeypatch):
    derived = []
    outlines, cache, report = await by_lines(monkeypatch, [], group(5), derived)
    assert derived[0]['lines_key'] == cache[0]['lines_key']
    assert (derived[0]['c_key'], derived[0]['c_lines'], derived[0]['c_prompt']) == ('k1', 5, prompt_of(group(5)))


@pytest.mark.asyncio
@pytest.mark.parametrize('guard', [True, False])
async def test_finish_rechecks_growth_cached_while_open(monkeypatch, guard):
    monkeypatch.setenv('CONVERSATIONS_V3_OUTLINE_TAIL_BLEED_GUARD', 'on' if guard else 'off')
    derived = []
    paid = [{'fingerprint': 'old', 'lines_key': 'old', **paid_row(10, prompt=prompt_of(group(10)))}]
    _, grown, _ = await by_lines(monkeypatch, paid, group(15), derived)
    assert not derived and grown[0]['c_lines'] == 10
    finished = dict(group(15), locked=True, finished=True)
    _, fresh, _ = await by_lines(monkeypatch, grown, finished, derived)
    assert fresh[0]['c_lines'] == (15 if guard else 10)
    await by_lines(monkeypatch, fresh, finished, derived)
    assert len(derived) == int(guard)


@pytest.mark.asyncio
@pytest.mark.parametrize('failure', ['bad json', ''], ids=['malformed', 'stream_timeout'])
@pytest.mark.parametrize('custom_timing', [False, True])
async def test_failed_finish_refresh_keeps_paid_outline_and_bounds_calls(strict, monkeypatch, failure, custom_timing):
    monkeypatch.setenv('CONVERSATIONS_V3_OUTLINE_TAIL_BLEED_GUARD', 'on')
    strict.rows[('users', 'u', 'conversations', 'r1')] = {'id': 'r1'}
    provider = AsyncMock(side_effect=[failure, failure])
    monkeypatch.setattr(service, 'leased_work', provider)
    paid = [{'fingerprint': 'old', 'lines_key': 'old', **paid_row(10, prompt=prompt_of(group(10)))}]
    _, grown, _ = await by_lines(monkeypatch, paid, group(15), None, custom_timing=custom_timing)
    assert grown[-1]['c_lines'] == 10
    assert ('preview_key' in grown[-1]) is custom_timing
    finished = dict(group(15), finished=True, locked=not custom_timing)
    cache = grown
    for expected_calls in (1, 2, 2, 2, 2):
        token = service.leases.acquire('u', 'builder')
        outlines, cache, _ = await by_lines(
            monkeypatch, cache, finished, None, token=token, custom_timing=custom_timing
        )
        service.leases.release('u', 'builder', token)
        assert outlines == [ENTRIES]
        assert cache == grown
        assert provider.await_count == expected_calls
