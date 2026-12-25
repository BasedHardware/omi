"""OMI_V3_OUTLINE_INCREMENTAL_PERCENT: 0 sends and stores what main does; an admitted owner sends only the lines not yet read."""

import json
from datetime import timezone

import pytest

from tests.unit.test_conversations_v3_outline_compact_reuse import Evidence, P, group
from utils.conversations.v3 import outline, outline_incremental, outline_reuse, service

SWITCH = 'OMI_V3_OUTLINE_INCREMENTAL_PERCENT'


@pytest.fixture(autouse=True)
def _on(monkeypatch):
    monkeypatch.delenv('OMI_V3_OUTLINE_COMPACT_REUSE', raising=False)
    monkeypatch.setenv(SWITCH, '100')


def entry(first, title, sections=(), kind='conversation'):
    return {
        'first_line': first,
        'title': title,
        'line': f'{title} line',
        'kind': kind,
        'people': [],
        'emoji': 'x',
        'sections': [{'first_line': at, 'title': f's{at}'} for at in sections],
        'resumes_previous': False,
    }


ENTRIES = [entry(1, 'first', [1]), entry(20, 'second', [20, 35])]


def paid(count=40, entries=ENTRIES):
    return {'entries': entries, **outline_reuse.growth_fields(group(count), entries, P)}


def revise(stretch, index):
    stretch['lines'][index] = {**stretch['lines'][index], 'text': 'corrected words'}
    return stretch


def test_an_append_carries_every_paid_line():
    state = outline_incremental.carried('u', group(100), paid(), P)
    assert (state.read, state.start) == (40, 34)
    assert [e['title'] for e in state.entries] == ['first', 'second']


def test_a_revised_tail_resumes_at_the_last_unchanged_checkpoint():
    state = outline_incremental.carried('u', revise(group(100), 37), paid(), P)
    assert state.read == 32
    assert [s['first_line'] for s in state.entries[-1]['sections']] == [20]  # the section at line 35 is read again


@pytest.mark.parametrize('index', [0, 10, 17])
def test_an_early_revision_reads_the_whole_stretch(index):
    assert outline_incremental.carried('u', revise(group(100), index), paid(), P) is None


def test_nothing_is_carried_across_another_prompt_language_or_a_failed_or_older_row():
    assert outline_incremental.carried('u', group(100), paid(), 'other') is None
    assert outline_incremental.carried('u', {**group(100), outline.OUTLINE_LANGUAGE: 'de'}, paid(), P) is None
    failed = {**paid(), 'entries': [{**ENTRIES[0], '_outline_failed': True}]}
    assert outline_incremental.carried('u', group(100), failed, P) is None
    old = {k: v for k, v in paid().items() if k != outline_incremental.MARKS_FIELD}
    assert outline_incremental.carried('u', group(100), old, P) is None
    assert outline_incremental.carried('u', group(100), None, P) is None


def test_off_stores_and_carries_nothing(monkeypatch):
    row = paid()
    for name, value in ((SWITCH, '0'), ('OMI_V3_OUTLINE_COMPACT_REUSE', 'off')):
        with monkeypatch.context() as patch:
            patch.setenv(name, value)
            assert outline_incremental.carried('u', group(100), row, P) is None
            assert outline_incremental.MARKS_FIELD not in paid()


@pytest.mark.parametrize('value', ['', 'on', '-1', '101', 'nan'])
def test_a_value_that_is_not_a_percent_is_off(monkeypatch, value):
    row = paid()
    monkeypatch.setenv(SWITCH, value)
    assert outline_incremental.carried('u', group(100), row, P) is None
    assert outline_incremental.MARKS_FIELD not in paid()


def test_a_percent_selects_a_stable_share_of_owners(monkeypatch):
    row = paid()
    monkeypatch.setenv(SWITCH, '25')
    owners = [f'owner-{index}' for index in range(400)]
    first = [bool(outline_incremental.carried(uid, group(60), row, P)) for uid in owners]
    assert first == [bool(outline_incremental.carried(uid, group(60), row, P)) for uid in owners]
    assert 70 < sum(first) < 130


def test_a_growth_hit_keeps_the_paid_checkpoints():
    row = paid()
    hit = outline_reuse.reuse(group(50), None, row, P, 'lk', {})
    kept = outline_reuse.row_fields(group(50), hit['entries'], P, hit)
    assert kept[outline_incremental.MARKS_FIELD] == row[outline_incremental.MARKS_FIELD]
    assert outline_incremental.carried('u', group(100), {**hit, **kept}, P).read == 40


@pytest.mark.parametrize('cache_prefix', [False, True])
def test_the_request_holds_only_overlap_and_new_lines(cache_prefix):
    state = outline_incremental.carried('u', group(100), paid(), P)
    background = [('human', 'bg')]
    full = outline.messages(group(100), timezone.utc, cache_prefix=cache_prefix)
    sent = outline_incremental.messages(group(100), timezone.utc, state, background, cache_prefix=cache_prefix)
    transcript = next(text for _, text in sent if 'Transcript:' in text and text != sent[0][1])
    assert '[L35 ' in transcript and '[L100 ' in transcript and '[L34 ' not in transcript
    assert sent[-1] == ('human', 'bg')
    if cache_prefix:
        assert sent[0] == full[0]  # the provider's shared cached prefix stays byte-identical
    assert 'L41 onward are new' in sent[len(full) - 2][1]


def test_the_carried_state_does_not_grow_with_the_stretch():
    many = [entry(1 + i, 'subject', [1 + i]) for i in range(39)]
    many[-1]['sections'] = [{'first_line': 39, 'title': 'subject'}] * 50
    assert len(outline_incremental._state(many)) < 1200


def answer(*chapters):
    return json.dumps({'conversations': list(chapters)})


STATE = outline_incremental.Carried(ENTRIES, 40)


def test_merge_continues_the_open_conversation():
    first = {**entry(41, 'second, renamed', [30, 60, 95]), 'continues': True}
    merged = outline_incremental.merge(answer(first, entry(90, 'third', [90])), group(100), STATE)
    assert [(e['first_line'], e['title']) for e in merged] == [(1, 'first'), (20, 'second, renamed'), (90, 'third')]
    # A section the carried part already covers, and one past the next conversation, are left out.
    assert [s['first_line'] for s in merged[1]['sections']] == [20, 35, 60]


def test_merge_lets_a_new_conversation_start_inside_the_overlap():
    merged = outline_incremental.merge(answer(entry(35, 'third', [35])), group(100), STATE)
    assert [e['first_line'] for e in merged] == [1, 20, 35]
    assert [s['first_line'] for s in merged[1]['sections']] == [20]


@pytest.mark.parametrize(
    'chapters',
    [
        [],
        [entry(1, 'starts over')],
        [entry(20, 'repeats the open conversation')],
        [entry(101, 'past the end')],
        [{**entry(41, 'open'), 'continues': True}, entry(38, 'back inside')],
        [entry(60, 'b'), entry(50, 'a')],
        [{**entry(60, 'b'), 'kind': 'nonsense'}],
    ],
)
def test_merge_refuses_what_does_not_fit(chapters):
    with pytest.raises(ValueError):
        outline_incremental.merge(answer(*chapters), group(100), STATE)


async def run_pass(monkeypatch, stretch, cached, replies, attempts=None, report=None):
    sent = []

    async def inline(pool, fn, *args, **kwargs):
        return fn(*args, **kwargs)

    async def nothing(*args, **kwargs):
        return None

    async def leased(uid, key, token, pool, fn, *args):
        return fn(*args)

    async def utc(uid):
        return timezone.utc

    def model(uid, messages):
        sent.append(messages)
        return replies.pop(0)

    def attempt(uid, token, fingerprint, *args, **kwargs):
        (attempts if attempts is not None else []).append(fingerprint)
        return True

    monkeypatch.setattr(service, 'run_blocking', inline)
    monkeypatch.setattr(service, 'leased_work', leased)
    monkeypatch.setattr(service, '_renew_lease', nothing)
    monkeypatch.setattr(service.models, 'outline', model)
    monkeypatch.setattr(service.store, 'outline_attempt', attempt)
    monkeypatch.setattr(service.store, 'save_outline', lambda *a, **k: None)
    monkeypatch.setattr(service.capture_timezone, 'outline_timezone', utc)
    monkeypatch.setattr(service.owner_language, 'pin', nothing)
    monkeypatch.setattr(service.end_priority, 'before_model_call', nothing)
    monkeypatch.setattr(service.context, 'outline_sources', lambda uid, groups: ({}, [], []))
    outlines, cache = await service._outlines_by_lines(
        'u',
        'builder',
        't',
        [{**stretch, 'finished': True, 'manual_end': False}],
        cached,
        report if report is not None else {},
        policy_name='key',
        silence_seconds=300,
        silence_gap=outline.SILENCE,
        cohesion=False,
        custom_timing=False,
        on_open=False,
        unlocked_page=None,
        retry_failed_outlines=False,
        preserve_open_cache=False,
        evidence=Evidence(),
        flex_owner_deadline=None,
        clock=None,
        end_watch=None,
        derive=False,
    )
    return outlines[0], cache, sent


FULL = answer(entry(1, 'first', [1]), entry(20, 'second', [20]))


@pytest.mark.asyncio
async def test_a_grown_stretch_is_read_once_across_passes(monkeypatch):
    _, cache, sent = await run_pass(monkeypatch, group(40), [], [FULL])
    assert len(sent) == 1
    more = answer({**entry(41, 'second', [70]), 'continues': True})
    report = {}
    entries, cache, sent = await run_pass(monkeypatch, group(100), cache, [more], report=report)
    assert len(sent) == 1 and not any('[L20 ' in text for _, text in sent[0])
    assert [e['first_line'] for e in entries] == [1, 20]
    assert report['outline_incremental_continued'] == 1
    # The merged outline is the next baseline: a third pass starts after line 100.
    entries, _, sent = await run_pass(monkeypatch, group(220), cache, [answer(entry(150, 'third'))])
    assert [e['first_line'] for e in entries] == [1, 20, 150]
    assert not any('[L90 ' in text for _, text in sent[0])


@pytest.mark.asyncio
@pytest.mark.parametrize('bad', ['', 'not json', answer(entry(1, 'starts over')), '[]', '{"conversations": [7]}'])
async def test_an_answer_that_does_not_fit_costs_one_full_read(monkeypatch, bad):
    _, cache, _ = await run_pass(monkeypatch, group(40), [], [FULL])
    attempts, report = [], {}
    entries, cache, sent = await run_pass(monkeypatch, group(100), cache, [bad, FULL], attempts, report)
    assert len(sent) == 2 and any('[L1 ' in text for _, text in sent[1])
    assert [e['title'] for e in entries] == ['first', 'second']
    assert attempts[0] == attempts[1] + ':incremental'  # the full read keeps its own attempts
    assert report['outline_incremental_full_read'] == 1
    assert cache[-1]['c_lines'] == 100


@pytest.mark.asyncio
async def test_off_reads_the_whole_stretch_again(monkeypatch):
    monkeypatch.setenv(SWITCH, '0')
    _, cache, _ = await run_pass(monkeypatch, group(40), [], [FULL])
    assert outline_incremental.MARKS_FIELD not in cache[0]
    _, _, sent = await run_pass(monkeypatch, group(100), cache, [FULL])
    assert sent[0] == outline.messages(group(100), timezone.utc, cache_prefix=True) + sent[0][3:]
