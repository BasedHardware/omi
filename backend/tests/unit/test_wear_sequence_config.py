"""The wear sequences' rule payloads: what reads, what is refused, and that an edit never
sends a person a step or lesson they already had."""

from __future__ import annotations

import json
import random
from typing import Any, Dict, List, Optional, Tuple

import pytest

import utils.other.wear_sequence_config as config
import utils.other.wear_sequence_preview as preview
from database.wear_reactivation_state import Owner

REACTIVATION, LESSONS = 'wear-reactivation-v1', 'wear-trial-morning-v1'


def _entry(entry_id: str, title: str = 'A title', route: str = '/conversations', **more: Any) -> Dict[str, Any]:
    return {'id': entry_id, 'title': title, 'body': 'One sentence of body.', 'route': route, **more}


# ------------------------------------------------------------------ defaults


@pytest.mark.parametrize('payload', [None, '', '{}'])
def test_no_payload_is_the_built_in_values(payload: Optional[str]) -> None:
    assert config.read_reactivation(payload) == config.BUILT_IN_REACTIVATION
    assert config.read_lessons(payload) == config.BUILT_IN_LESSONS
    assert config.BUILT_IN_REACTIVATION.source == config.BUILT_IN_LESSONS.source == config.BUILT_IN


def test_the_built_in_values_are_what_shipped() -> None:
    plan = config.BUILT_IN_REACTIVATION
    assert (plan.daily_cap, plan.entry_silent_hours, plan.repeat_every_days) == (3000, 72, 14)
    assert (plan.send_from_hour, plan.send_until_hour) == (10, 14)
    assert [(step.id, step.wait_hours) for step in plan.steps] == [
        ('whats_new', None),
        ('omi_for_mac', 96),
        ('connect_ai', 168),
    ]
    assert len(plan.rotation) == 9
    lessons = config.BUILT_IN_LESSONS
    assert (lessons.send_hour_local, lessons.window_days, len(lessons.lessons), len(lessons.tips)) == (10, 31, 8, 7)


def test_a_field_the_payload_leaves_out_keeps_its_built_in_value() -> None:
    plan = config.read_reactivation('{"daily_cap": 10000}')
    assert plan == config.ReactivationPlan(
        **{**config.BUILT_IN_REACTIVATION.__dict__, 'source': 'payload', 'daily_cap': 10000}
    )
    plan = config.read_reactivation('{"repeat_every_days": 30, "entry_silent_hours": 48}')
    assert (plan.repeat_every_days, plan.entry_silent_hours) == (30, 48)
    assert (plan.steps, plan.rotation, plan.daily_cap) == (
        config.BUILT_IN_REACTIVATION.steps,
        config.BUILT_IN_REACTIVATION.rotation,
        3000,
    )
    lessons = config.read_lessons('{"send_hour_local": 9}')
    assert lessons.send_hour_local == 9 and lessons.lessons == config.BUILT_IN_LESSONS.lessons
    assert lessons.source == config.PAYLOAD


@pytest.mark.parametrize('key', [REACTIVATION, LESSONS])
def test_the_values_written_out_read_back_the_same(key: str) -> None:
    built_in = config.reading(key, None)
    assert built_in is not None and built_in['source'] == config.BUILT_IN
    written = config.reading(key, json.dumps(built_in['values']))
    assert written is not None
    # The same values and so the same fingerprint; only where they came from differs.
    assert written == {**built_in, 'source': config.PAYLOAD}
    assert len(built_in['fingerprint']) == 12
    read, _write = config.READERS[key]
    assert {**read(json.dumps(built_in['values'])).__dict__, 'source': config.BUILT_IN} == read(None).__dict__


def test_another_rule_has_no_reading() -> None:
    assert config.reading('summary-ready-push', '{"anything": 1}') is None


# ------------------------------------------------------------------ parsing


def test_a_payload_reads_every_field() -> None:
    text = {'es': {'title': 'Hola', 'body': 'Ponte Omi hoy.'}, 'ja': {'title': 'Konnichiwa', 'body': 'Omi.'}}
    plan = config.read_reactivation(
        json.dumps(
            {
                'daily_cap': 999999,
                'entry_silent_hours': 48,
                'send_hours_local': [9, 12],
                'repeat_every_days': 7,
                'steps': [
                    _entry('first', text=text),
                    _entry('second', route='/chat', after_hours=36),
                    _entry('third', route='/settings/device', after_days=3),
                ],
                'rotation': [_entry('again')],
            }
        )
    )
    assert plan.source == config.PAYLOAD and plan.daily_cap == config.MAX_DAILY_CAP == 30000
    assert (plan.entry_silent_hours, plan.send_from_hour, plan.send_until_hour, plan.repeat_every_days) == (
        48,
        9,
        12,
        7,
    )
    assert [(step.id, step.route, step.wait_hours) for step in plan.steps] == [
        ('first', '/conversations', None),
        ('second', '/chat', 36),
        ('third', '/settings/device', 72),
    ]
    assert [entry.id for entry in plan.rotation] == ['again']
    first = plan.steps[0]
    assert (
        first.text('es')
        == first.text('ES')
        == first.text('es-MX')
        == first.text('es_419')
        == ('Hola', 'Ponte Omi hoy.')
    )
    assert first.text('ja') == ('Konnichiwa', 'Omi.')
    for other in ('en', 'fr', '', None, 7, 'e'):
        assert first.text(other) == ('A title', 'One sentence of body.')
    assert plan.steps[1].text('es') == ('A title', 'One sentence of body.')
    written = config.reactivation_payload(plan)
    assert written['steps'][1]['after_hours'] == 36 and written['steps'][2]['after_days'] == 3
    assert config.read_reactivation(json.dumps(written)) == plan

    lessons = config.read_lessons(
        json.dumps({'send_hour_local': 8, 'window_days': 60, 'lessons': [_entry('one', text=text)], 'tips': []})
    )
    assert (lessons.send_hour_local, lessons.window_days, lessons.tips) == (8, 60, ())
    assert lessons.lessons[0].text('es') == ('Hola', 'Ponte Omi hoy.')
    assert config.read_lessons(json.dumps(config.lessons_payload(lessons))) == lessons


_REFUSED_REACTIVATION: List[Tuple[Any, str]] = [
    ('{', 'payload'),
    ('"text"', 'payload'),
    ('[1]', 'payload'),
    ({'cadence_days': 3}, 'payload'),
    ({'daily_cap': '100'}, 'daily_cap'),
    ({'daily_cap': 1.5}, 'daily_cap'),
    ({'daily_cap': True}, 'daily_cap'),
    ({'daily_cap': -1}, 'daily_cap'),
    ({'entry_silent_hours': 23}, 'entry_silent_hours'),
    ({'entry_silent_hours': 90 * 24 + 1}, 'entry_silent_hours'),
    ({'repeat_every_days': 0}, 'repeat_every_days'),
    ({'repeat_every_days': 91}, 'repeat_every_days'),
    ({'send_hours_local': 10}, 'send_hours_local'),
    ({'send_hours_local': [10]}, 'send_hours_local'),
    # Never in the quiet hours, and at least one whole hour.
    ({'send_hours_local': [7, 12]}, 'send_hours_local[0]'),
    ({'send_hours_local': [10, 23]}, 'send_hours_local[1]'),
    ({'send_hours_local': [12, 12]}, 'send_hours_local[1]'),
    ({'send_hours_local': [14, 10]}, 'send_hours_local[1]'),
    ({'steps': []}, 'steps'),
    ({'steps': {}}, 'steps'),
    ({'steps': [_entry(f's{n}', **({'after_days': 1} if n else {})) for n in range(13)]}, 'steps'),
    ({'steps': ['whats_new']}, 'steps[0]'),
    ({'steps': [{'id': 'a', 'title': 'T', 'body': 'B'}]}, 'steps[0]'),
    ({'steps': [_entry('a', colour='red')]}, 'steps[0]'),
    ({'steps': [_entry('Not An Id')]}, 'steps[0].id'),
    ({'steps': [_entry('a' * 41)]}, 'steps[0].id'),
    ({'steps': [_entry(7)]}, 'steps[0].id'),
    ({'steps': [_entry('a', route='/billing')]}, 'steps[0].route'),
    ({'steps': [_entry('a', route='https://example.com')]}, 'steps[0].route'),
    ({'steps': [_entry('a', title='')]}, 'steps[0].title'),
    ({'steps': [_entry('a', title=' padded ')]}, 'steps[0].title'),
    ({'steps': [_entry('a', title='x' * 51)]}, 'steps[0].title'),
    ({'steps': [_entry('a', title='two\nlines')]}, 'steps[0].title'),
    ({'steps': [{**_entry('a'), 'body': 'x' * 151}]}, 'steps[0].body'),
    ({'steps': [{**_entry('a'), 'body': None}]}, 'steps[0].body'),
    # The first step is timed by the silence; each later one says its own wait, once.
    ({'steps': [_entry('a', after_days=1)]}, 'steps[0].after_days'),
    ({'steps': [_entry('a'), _entry('b')]}, 'steps[1]'),
    ({'steps': [_entry('a'), _entry('b', after_days=1, after_hours=24)]}, 'steps[1]'),
    # Never two steps within a day, never further apart than 90 days.
    ({'steps': [_entry('a'), _entry('b', after_hours=23)]}, 'steps[1].after_hours'),
    ({'steps': [_entry('a'), _entry('b', after_hours=0)]}, 'steps[1].after_hours'),
    ({'steps': [_entry('a'), _entry('b', after_days=91)]}, 'steps[1].after_days'),
    ({'steps': [_entry('a'), _entry('b', after_days='4')]}, 'steps[1].after_days'),
    ({'steps': [_entry('a'), _entry('a', after_days=4)]}, 'steps'),
    ({'rotation': [_entry('a'), _entry('a')]}, 'rotation'),
    ({'rotation': [_entry('a', after_days=14)]}, 'rotation[0]'),
    ({'rotation': [_entry(f'r{n}') for n in range(25)]}, 'rotation'),
    ({'steps': [_entry('a', text={})]}, 'steps[0].text'),
    ({'steps': [_entry('a', text=['es'])]}, 'steps[0].text'),
    ({'steps': [_entry('a', text={'Spanish': {'title': 'T', 'body': 'B'}})]}, 'steps[0].text'),
    ({'steps': [_entry('a', text={'es': {'title': 'T'}})]}, 'steps[0].text.es'),
    ({'steps': [_entry('a', text={'es': {'title': 'T', 'body': 'B', 'route': '/chat'}})]}, 'steps[0].text.es'),
    ({'steps': [_entry('a', text={'es': {'title': 'T', 'body': 'x' * 151}})]}, 'steps[0].text.es.body'),
]


@pytest.mark.parametrize('payload, field', _REFUSED_REACTIVATION)
def test_a_reactivation_payload_with_one_wrong_thing_is_refused(payload: Any, field: str) -> None:
    raw = payload if isinstance(payload, str) else json.dumps(payload)
    with pytest.raises(config.PayloadError) as refused:
        config.read_reactivation(raw)
    assert str(refused.value).split(':')[0] == field
    with pytest.raises(config.PayloadError):
        config.reading(REACTIVATION, raw)
    # One wrong field refuses a payload whose other fields are right.
    if isinstance(payload, dict):
        with pytest.raises(config.PayloadError):
            config.read_reactivation(json.dumps({'daily_cap': 20000, 'repeat_every_days': 7, **payload}))


@pytest.mark.parametrize(
    'payload, field',
    [
        ({'daily_cap': 100}, 'payload'),
        ({'send_hour_local': 7}, 'send_hour_local'),
        ({'send_hour_local': 22}, 'send_hour_local'),
        ({'send_hour_local': [10, 14]}, 'send_hour_local'),
        ({'window_days': 0}, 'window_days'),
        ({'window_days': 61}, 'window_days'),
        ({'lessons': []}, 'lessons'),
        ({'lessons': [_entry(f'l{n}') for n in range(32)]}, 'lessons'),
        ({'lessons': [_entry('a', after_days=1)]}, 'lessons[0]'),
        ({'lessons': [_entry('a'), _entry('a')]}, 'lessons'),
        ({'lessons': [_entry('a', route='/paywall')]}, 'lessons[0].route'),
        ({'tips': [_entry('t', title='x' * 51)]}, 'tips[0].title'),
        ({'tips': 'none'}, 'tips'),
    ],
)
def test_a_lessons_payload_with_one_wrong_thing_is_refused(payload: Dict[str, Any], field: str) -> None:
    with pytest.raises(config.PayloadError) as refused:
        config.read_lessons(json.dumps(payload))
    assert str(refused.value).split(':')[0] == field


def test_a_refusal_names_the_field_and_never_its_text() -> None:
    secret = 'Words that must not reach a log'
    for payload in (
        {'steps': [_entry('a', title=secret + ' ' * 60)]},
        {'steps': [_entry('a', route=secret)]},
        {'steps': [_entry(secret)]},
        {'steps': [_entry('a', text={secret: {'title': 'T', 'body': 'B'}})]},
        {secret: 1},
    ):
        with pytest.raises(config.PayloadError) as refused:
            config.read_reactivation(json.dumps(payload))
        assert secret not in str(refused.value) or payload == {secret: 1}
    # An unknown field is named: it is a field name the operator typed, not copy.
    assert 'unknown field' in str(refused.value)


# ------------------------------------------------------------------ no step twice


def _random_plan(rng: random.Random, ids: List[str]) -> config.ReactivationPlan:
    steps = rng.sample(ids, rng.randint(1, len(ids)))
    rotation = rng.sample(ids, rng.randint(0, 4))
    return config.read_reactivation(
        json.dumps(
            {
                'steps': [_entry(i, **({'after_days': rng.randint(1, 20)} if n else {})) for n, i in enumerate(steps)],
                'rotation': [_entry(i) for i in rotation],
            }
        )
    )


def test_no_edit_of_the_list_sends_a_numbered_step_twice() -> None:
    rng = random.Random(20261221)
    ids = [f'step_{n}' for n in range(8)]
    for _owner in range(300):
        had: Tuple[str, ...] = ()
        round_so_far: Tuple[str, ...] = ()
        numbered: List[str] = []
        plan = _random_plan(rng, ids)
        for _step in range(30):
            if rng.random() < 0.4:
                plan = _random_plan(rng, ids)
            pick = plan.pick(had, round_so_far)
            if pick is None:
                # Every numbered step was had and the rule lists no rotation.
                assert not plan.rotation and all(step.id in had for step in plan.steps)
                continue
            if pick.numbered:
                assert pick.message.id not in numbered
                numbered.append(pick.message.id)
            else:
                # The rotation only starts once every numbered step on the list was had.
                assert all(step.id in had for step in plan.steps)
            had, round_so_far = pick.had, pick.round
        assert len(set(numbered)) == len(numbered) and tuple(numbered) == had


def test_the_rotation_sends_each_entry_once_a_round_and_never_twice_running() -> None:
    plan = config.read_reactivation(json.dumps({'steps': [_entry('s')], 'rotation': [_entry(i) for i in 'abc']}))
    had, round_so_far, sent = ('s',), (), []
    for _ in range(9):
        pick = plan.pick(had, round_so_far)
        assert pick is not None and not pick.numbered
        sent.append(pick.message.id)
        had, round_so_far = pick.had, pick.round
    assert sent == list('abcabcabc')
    # A round that ended on the entry now first starts with the next one.
    turned = config.read_reactivation(json.dumps({'steps': [_entry('s')], 'rotation': [_entry(i) for i in 'cab']}))
    pick = turned.pick(('s',), ('a', 'b', 'c'))
    assert pick is not None and pick.message.id == 'a' and pick.round == ('a',)
    alone = config.read_reactivation(json.dumps({'steps': [_entry('s')], 'rotation': [_entry('c')]}))
    pick = alone.pick(('s',), ('c',))
    assert pick is not None and pick.message.id == 'c'
    # The wait before a rotation entry, and before a first step met late, is the repeat interval.
    assert alone.wait_hours(pick) == 14 * 24
    assert config.read_reactivation('{"rotation": []}').pick(('whats_new', 'omi_for_mac', 'connect_ai'), ()) is None


def test_an_owner_without_stored_ids_had_the_built_in_steps_in_order() -> None:
    assert config.place(None, (), 0) == ((), ())
    assert config.place(None, (), 2) == (('whats_new', 'omi_for_mac'), ())
    assert config.place(None, (), 5) == (('whats_new', 'omi_for_mac', 'connect_ai'), ('meeting', 'daily_recap'))
    assert config.place(('a',), ('b',), 9) == (('a',), ('b',))
    assert config.place((), (), 0) == ((), ())


def test_no_edit_of_the_lessons_sends_a_lesson_twice() -> None:
    rng = random.Random(20261222)
    ids = [f'lesson_{n}' for n in range(8)]
    for _member in range(300):
        had: set[str] = set()
        for day in range(1, 20):
            order = rng.sample(ids, rng.randint(1, len(ids)))
            plan = config.read_lessons(
                json.dumps({'lessons': [_entry(i) for i in order], 'tips': [_entry('tip_a'), _entry('tip_b')]})
            )
            message = plan.pick(day, had)
            assert message is not None
            if message.id.startswith('lesson_'):
                assert message.id not in had
            had.add(message.id)
    plan = config.BUILT_IN_LESSONS
    assert plan.pick(0, ()) is None
    assert [plan.pick(day, ()).id for day in (1, 8, 9, 15, 16)] == ['wear_all_day', 'search', 'tip_1', 'tip_7', 'tip_1']
    assert config.read_lessons('{"tips": []}').pick(9, ()) is None


# ------------------------------------------------------------------ the operator's counts


def _owner(step: int, next_in_hours: float, had: Optional[Tuple[str, ...]] = None, last_hours_ago: float = 0) -> Owner:
    now = 1_800_000_000
    return Owner(
        last_end=None,
        next_at=now + int(next_in_hours * 3600),
        lapse=now - 30 * 86400,
        step=step,
        last_step_at=now - int(last_hours_ago * 3600) if step else None,
        time_zone='America/Los_Angeles',
        had=had,
    )


def test_the_counts_say_who_gets_which_step_next() -> None:
    now = 1_800_000_000
    owners = (
        [_owner(0, 2, ()) for _ in range(5)]
        + [_owner(1, 30, None, last_hours_ago=66) for _ in range(3)]
        + [_owner(1, 10, ('whats_new',), last_hours_ago=84) for _ in range(2)]
        + [_owner(3, 136, ('whats_new', 'omi_for_mac', 'connect_ai'), last_hours_ago=200)]
    )
    same = preview.reactivation_counts(config.BUILT_IN_REACTIVATION, config.BUILT_IN_REACTIVATION, owners, now)
    assert same['owners_waiting'] == 11 and same['owners_whose_next_step_changes'] == 0
    assert [(g['steps_taken'], g['next_step_now'], g['owners'], g['looked_at_within_24h']) for g in same['groups']] == [
        (0, 'whats_new', 5, 5),
        (1, 'omi_for_mac', 5, 2),
        (3, 'meeting', 1, 0),
    ]
    assert all(g['held_longer_by_proposed'] == 0 for g in same['groups'])
    proposed = config.read_reactivation(
        json.dumps(
            {
                'steps': [_entry('whats_new'), _entry('new_thing', after_days=6), _entry('omi_for_mac', after_days=4)],
                'rotation': [],
            }
        )
    )
    edited = preview.reactivation_counts(config.BUILT_IN_REACTIVATION, proposed, owners, now)
    assert edited['owners_whose_next_step_changes'] == 6
    assert [
        (g['steps_taken'], g['next_step_now'], g['next_step_proposed'], g['owners'], g['held_longer_by_proposed'])
        for g in edited['groups']
    ] == [
        (0, 'whats_new', 'whats_new', 5, 0),
        # Six days after their first step, not four: all five wait longer than their look time says.
        (1, 'omi_for_mac', 'new_thing', 5, 5),
        (3, 'meeting', 'new_thing', 1, 0),
    ]
    # Counts and step ids only.
    assert 'America' not in json.dumps(edited)


def test_the_counts_say_which_lesson_each_trial_day_gets() -> None:
    now = 1_800_000_000
    day = 86400
    members = {
        'a': [now - 3600, now + 7 * day],
        'b': [now - 2 * day - 60, now + 5 * day],
        'c': [now - 2 * day - 90, now + 5 * day],
        'over': [now - 9 * day, now - day],
        'not_yet': [now + day, now + 8 * day],
        'long': [now - 40 * day, now + 300 * day],
        'bad': 'row',
    }
    same = preview.lesson_counts(config.BUILT_IN_LESSONS, config.BUILT_IN_LESSONS, members, now)
    assert same['trials_on_roster'] == 4 and same['trials_whose_next_lesson_changes'] == 0
    assert [(g['trial_day'], g['lesson_now'], g['trials']) for g in same['groups']] == [
        (1, 'wear_all_day', 1),
        (3, 'tasks', 2),
        (41, 'nothing', 1),
    ]
    proposed = config.read_lessons(
        json.dumps({'send_hour_local': 9, 'window_days': 60, 'lessons': [_entry('tasks'), _entry('new_one')]})
    )
    edited = preview.lesson_counts(config.BUILT_IN_LESSONS, proposed, members, now)
    assert edited['send_hour_local'] == {'now': 10, 'proposed': 9}
    assert [(g['trial_day'], g['lesson_now'], g['lesson_proposed'], g['trials']) for g in edited['groups']] == [
        (1, 'wear_all_day', 'tasks', 1),
        # Day three is past the two lessons listed: a tip.
        (3, 'tasks', 'tip_1', 2),
        (41, 'nothing', 'tip_4', 1),
    ]
    assert edited['trials_whose_next_lesson_changes'] == 4


def test_counts_for_a_rule_that_is_no_sequence_and_without_redis(monkeypatch: pytest.MonkeyPatch) -> None:
    assert preview.next_pass('some-other-flag', None, None, object(), 0) is None
    monkeypatch.delenv('REDIS_DB_HOST', raising=False)
    without = preview.next_pass(REACTIVATION, '{"daily_cap": 10000}', None, object(), 0)
    assert without is not None and 'REDIS_DB_HOST' in without['unavailable']

    class _Roster:
        def collection(self, name: str) -> '_Roster':
            assert name == 'wear_experiments'
            return self

        def document(self, name: str) -> '_Roster':
            assert name == LESSONS
            return self

        def get(self, timeout: int, retry: Any = None) -> '_Roster':
            return self

        def to_dict(self) -> Dict[str, Any]:
            return {'as_of': 1, 'members': {'a': [10, 10 + 5 * 86400]}}

    # A live payload the pass refuses counts as the built-in values it runs on.
    counts = preview.next_pass(LESSONS, '{"broken": true}', '{"send_hour_local": 11}', _Roster(), 20)
    assert counts is not None and counts['trials_on_roster'] == 1
    assert counts['send_hour_local'] == {'now': 10, 'proposed': 11}
