"""The retention pushes' rule payloads: what they read, what they refuse, and the rule as a switch."""

from __future__ import annotations

import json
import logging
from typing import Any, Dict, Optional

import pytest

import utils.other.retention_push_config as config
import utils.other.retention_push_rule as push_rule
import utils.other.wear_sequence_preview as preview
from utils.omi_flags import FlagRule, Snapshot

SILENT, FIRST_WEEK, SKIP_DAY, SUMMARY = (
    config.SILENT_DEVICE_KEY,
    config.FIRST_WEEK_KEY,
    config.SKIP_DAY_KEY,
    config.SUMMARY_READY_KEY,
)
PUSH_KEYS = (SILENT, FIRST_WEEK, SKIP_DAY, SUMMARY)


def _read(key: str, **payload: Any) -> Any:
    return config.READERS[key][0](json.dumps(payload))


# ------------------------------------------------------------------ the built-in values


def test_the_built_in_values_are_what_each_push_sent_before_its_payload():
    silent = config.read_silent_device(None)
    assert silent == config.BUILT_IN_SILENT_DEVICE and silent.source == config.BUILT_IN
    assert silent.text(1) == ("Omi hasn't heard anything for a day", 'Tap to check it.')
    assert silent.text(3) == ("Omi hasn't heard anything for 3 days", 'Tap to check it.')
    assert (silent.route, silent.send_hour_local, silent.daily_cap) == ('/settings/device', 10, 300)
    assert (silent.silent_after_hours, silent.silent_until_hours) == (24, 72)

    for read in (config.read_first_week, config.read_skip_day):
        silence = read(None)
        assert silence.source == config.BUILT_IN
        assert silence.text() == ('Omi heard nothing yesterday', "Put it on today. Tap to check it's connected.")
        assert (silence.route, silence.daily_cap) == ('/settings/device', 2000)

    summary = config.read_summary_ready(None)
    assert summary == config.BUILT_IN_SUMMARY_READY and summary.source == config.BUILT_IN
    assert summary.text() == ('Your summary is ready', 'Tap to read it.', True)
    assert summary.navigate_to('c1') == '/conversation/c1'
    assert (summary.send_from_hour, summary.send_until_hour, summary.daily_cap) == (8, 22, 1000)


@pytest.mark.parametrize('key', PUSH_KEYS)
@pytest.mark.parametrize('payload', [None, '', '{}'])
def test_no_payload_is_the_built_in_values(key: str, payload: Optional[str]):
    read, _write = config.READERS[key]
    assert read(payload) == read(None) and read(payload).source == config.BUILT_IN


@pytest.mark.parametrize('key', PUSH_KEYS)
def test_the_built_in_values_written_out_read_back_the_same(key: str):
    read, write = config.READERS[key]
    built_in = read(None)
    explicit = read(json.dumps(write(built_in)))
    assert explicit.source == config.PAYLOAD
    assert write(explicit) == write(built_in)
    assert config.fingerprint_of(key, explicit) == config.fingerprint_of(key, built_in)
    reading = config.reading(key, json.dumps(write(built_in)))
    assert reading is not None and reading['source'] == config.PAYLOAD
    assert reading['fingerprint'] == config.fingerprint_of(key, built_in) and reading['values'] == write(built_in)


def test_a_field_the_payload_leaves_out_keeps_its_built_in_value():
    silent = _read(SILENT, daily_cap=50)
    assert silent.source == config.PAYLOAD and silent.daily_cap == 50
    assert silent.text(1) == config.BUILT_IN_SILENT_DEVICE.text(1) and silent.send_hour_local == 10
    summary = _read(SUMMARY, title='Your recap is in')
    assert summary.text() == ('Your recap is in', 'Tap to read it.', True) and summary.daily_cap == 1000


# ------------------------------------------------------------------ what a payload can say


def test_a_payload_sets_the_silent_device_push():
    plan = _read(
        SILENT,
        title_one_day='A day without Omi',
        title_days='{days} days without Omi',
        body='Open the device page.',
        route='/settings',
        send_hour_local=9,
        daily_cap=120,
        silent_after_hours=48,
        silent_until_hours=96,
    )
    assert plan.text(1) == ('A day without Omi', 'Open the device page.')
    assert plan.text(4) == ('4 days without Omi', 'Open the device page.')
    assert (plan.route, plan.send_hour_local, plan.daily_cap) == ('/settings', 9, 120)
    assert (plan.silent_after_hours, plan.silent_until_hours) == (48, 96)


def test_a_payload_sets_the_summary_ready_push():
    plan = _read(
        SUMMARY,
        title='Recap ready',
        body='Open it.',
        body_from_summary=False,
        route='/conversations',
        send_hours_local=[9, 20],
        daily_cap=5,
    )
    assert plan.text() == ('Recap ready', 'Open it.', False)
    assert plan.navigate_to('c1') == '/conversations'
    assert (plan.send_from_hour, plan.send_until_hour, plan.daily_cap) == (9, 20, 5)


@pytest.mark.parametrize('key', [FIRST_WEEK, SKIP_DAY])
def test_a_payload_sets_a_silence_push(key: str):
    plan = _read(key, title='Quiet day', body='Wear it today.', route='/conversations', daily_cap=0)
    assert plan.text() == ('Quiet day', 'Wear it today.')
    assert (plan.route, plan.daily_cap) == ('/conversations', 0)


@pytest.mark.parametrize('language', ['es', 'es-MX', 'ES_mx', ' es '])
def test_an_account_reads_its_language_when_the_payload_has_it(language: str):
    silent = _read(
        SILENT, text={'es': {'title_one_day': 'Un día', 'title_days': '{days} días', 'body': 'Toca para revisarlo.'}}
    )
    assert silent.text(1, language) == ('Un día', 'Toca para revisarlo.')
    assert silent.text(5, language) == ('5 días', 'Toca para revisarlo.')
    silence = _read(SKIP_DAY, text={'es': {'title': 'Nada ayer', 'body': 'Póntelo hoy.'}})
    assert silence.text(language) == ('Nada ayer', 'Póntelo hoy.')
    summary = _read(SUMMARY, text={'es': {'title': 'Tu resumen está listo', 'body': 'Toca para leerlo.'}})
    # Its body is as written: the English counts are never put in another language's push.
    assert summary.text(language) == ('Tu resumen está listo', 'Toca para leerlo.', False)


@pytest.mark.parametrize('language', [None, '', 'fr', 'en', 7, ['es']])
def test_any_other_language_reads_the_default_text(language: Any):
    silent = _read(
        SILENT, text={'es': {'title_one_day': 'Un día', 'title_days': '{days} días', 'body': 'Toca para revisarlo.'}}
    )
    assert silent.text(1, language) == config.BUILT_IN_SILENT_DEVICE.text(1)
    summary = _read(SUMMARY, text={'es': {'title': 'Tu resumen está listo', 'body': 'Toca para leerlo.'}})
    assert summary.text(language) == ('Your summary is ready', 'Tap to read it.', True)


# ------------------------------------------------------------------ what is refused, whole

_LONG_TITLE, _LONG_BODY = 'x' * 51, 'x' * 151
_REFUSED = [
    (SILENT, '[]', 'payload'),
    (SILENT, 'not json', 'payload'),
    (SILENT, '{"cadence": 1}', 'payload'),
    (SILENT, json.dumps({'title_one_day': ''}), 'title_one_day'),
    (SILENT, json.dumps({'title_one_day': _LONG_TITLE}), 'title_one_day'),
    (SILENT, json.dumps({'title_one_day': ' A day'}), 'title_one_day'),
    (SILENT, json.dumps({'title_one_day': 'A\nday'}), 'title_one_day'),
    (SILENT, json.dumps({'title_days': 'Days without Omi'}), 'title_days'),
    (SILENT, json.dumps({'title_days': '{days} {days}'}), 'title_days'),
    (SILENT, json.dumps({'title_days': '{days} for {name}'}), 'title_days'),
    (SILENT, json.dumps({'body': _LONG_BODY}), 'body'),
    (SILENT, json.dumps({'body': 5}), 'body'),
    (SILENT, json.dumps({'route': '/conversation/{id}'}), 'route'),
    (SILENT, json.dumps({'route': 'https://example.com'}), 'route'),
    (SILENT, json.dumps({'send_hour_local': 7}), 'send_hour_local'),
    (SILENT, json.dumps({'send_hour_local': 22}), 'send_hour_local'),
    (SILENT, json.dumps({'send_hour_local': '10'}), 'send_hour_local'),
    (SILENT, json.dumps({'send_hour_local': True}), 'send_hour_local'),
    (SILENT, json.dumps({'daily_cap': -1}), 'daily_cap'),
    (SILENT, json.dumps({'daily_cap': config.MAX_SILENT_DEVICE_CAP + 1}), 'daily_cap'),
    (SILENT, json.dumps({'daily_cap': 10.5}), 'daily_cap'),
    (SILENT, json.dumps({'silent_after_hours': 23}), 'silent_after_hours'),
    (SILENT, json.dumps({'silent_after_hours': 169}), 'silent_after_hours'),
    # One send hour a day: a window under a day wide could miss an account for good.
    (SILENT, json.dumps({'silent_until_hours': 47}), 'silent_until_hours'),
    # One push per 7 days: a window wider than that could earn one silence two pushes.
    (SILENT, json.dumps({'silent_until_hours': 24 + 169}), 'silent_until_hours'),
    (SILENT, json.dumps({'silent_after_hours': 60}), 'silent_until_hours'),
    (SILENT, json.dumps({'text': {}}), 'text'),
    (SILENT, json.dumps({'text': {'ES': {'title_one_day': 'a', 'title_days': '{days}', 'body': 'b'}}}), 'text'),
    (SILENT, json.dumps({'text': {'es': {'title_one_day': 'a', 'body': 'b'}}}), 'text.es'),
    (SILENT, json.dumps({'text': {'es': {'title_one_day': 'a', 'title_days': 'no days', 'body': 'b'}}}), 'text.es'),
    (SILENT, json.dumps({'text': {'es': {'title_one_day': 'a', 'title_days': '{days}', 'body': 'b', 'x': 1}}}), 'text'),
    (FIRST_WEEK, json.dumps({'send_hour_local': 9}), 'payload'),
    (FIRST_WEEK, json.dumps({'title': _LONG_TITLE}), 'title'),
    (FIRST_WEEK, json.dumps({'route': '/conversation/{id}'}), 'route'),
    (FIRST_WEEK, json.dumps({'daily_cap': config.MAX_DAILY_CAP + 1}), 'daily_cap'),
    (FIRST_WEEK, json.dumps({'text': {'es': {'title': 'a'}}}), 'text.es'),
    (SKIP_DAY, json.dumps({'body': ''}), 'body'),
    (SKIP_DAY, json.dumps({'route': '/pay'}), 'route'),
    (SKIP_DAY, json.dumps({'rollout': 50}), 'payload'),
    (SUMMARY, json.dumps({'title': None}), 'title'),
    (SUMMARY, json.dumps({'body': _LONG_BODY}), 'body'),
    (SUMMARY, json.dumps({'body_from_summary': 'yes'}), 'body_from_summary'),
    (SUMMARY, json.dumps({'route': '/conversation/abc'}), 'route'),
    (SUMMARY, json.dumps({'send_hours_local': 9}), 'send_hours_local'),
    (SUMMARY, json.dumps({'send_hours_local': [9]}), 'send_hours_local'),
    (SUMMARY, json.dumps({'send_hours_local': [7, 22]}), 'send_hours_local[0]'),
    (SUMMARY, json.dumps({'send_hours_local': [9, 23]}), 'send_hours_local[1]'),
    (SUMMARY, json.dumps({'send_hours_local': [12, 12]}), 'send_hours_local[1]'),
    (SUMMARY, json.dumps({'daily_cap': config.MAX_DAILY_CAP + 1}), 'daily_cap'),
    (SUMMARY, json.dumps({'text': {'spanish': {'title': 'a', 'body': 'b'}}}), 'text'),
    (SUMMARY, json.dumps({'title': 'Good', 'daily_cap': 'many'}), 'daily_cap'),
]


@pytest.mark.parametrize('key, payload, field', _REFUSED)
def test_a_payload_that_does_not_read_is_refused_whole(key: str, payload: str, field: str):
    with pytest.raises(config.PayloadError) as refused:
        config.READERS[key][0](payload)
    assert str(refused.value).split(':')[0].startswith(field)
    with pytest.raises(config.PayloadError):
        config.reading(key, payload)


def test_reading_knows_the_wear_sequences_too_and_no_other_rule():
    assert config.reading('wear-reactivation-v1', None)['source'] == config.BUILT_IN
    assert config.reading('wear-trial-morning-v1', None)['source'] == config.BUILT_IN
    assert config.reading('some-other-flag', '{"anything": 1}') is None


# ------------------------------------------------------------------ the rule as the switch


@pytest.fixture
def rules(monkeypatch: pytest.MonkeyPatch) -> Dict[str, FlagRule]:
    written: Dict[str, FlagRule] = {}
    monkeypatch.setattr(push_rule.omi_flags, 'snapshot', lambda: Snapshot(rules=dict(written)))
    return written


def _rule(key: str, active: bool = True, variant: Optional[str] = None, payload: Optional[str] = None) -> FlagRule:
    return FlagRule(key, active=active, rollout_percentage=0.0, variant=variant, payload=payload)


@pytest.mark.parametrize('env_mode', ['off', 'dry_run', 'on'])
def test_with_no_rule_the_env_var_decides(rules: Dict[str, FlagRule], env_mode: str):
    assert push_rule.mode(SILENT, env_mode) == env_mode


@pytest.mark.parametrize(
    'active, variant, env_mode, expected',
    [
        (True, None, 'on', 'on'),
        (True, 'on', 'on', 'on'),
        (True, None, 'dry_run', 'dry_run'),
        (True, 'dry_run', 'on', 'dry_run'),
        (True, 'dry_run', 'dry_run', 'dry_run'),
        (False, None, 'on', 'off'),
        (False, 'dry_run', 'on', 'off'),
        (False, None, 'dry_run', 'off'),
        # The env var is the hard switch: off there is off whatever the rule says.
        (True, None, 'off', 'off'),
        (True, 'dry_run', 'off', 'off'),
    ],
)
def test_the_rule_is_the_normal_switch_and_the_env_var_the_hard_one(
    rules: Dict[str, FlagRule], active: bool, variant: Optional[str], env_mode: str, expected: str
):
    rules[SUMMARY] = _rule(SUMMARY, active=active, variant=variant)
    assert push_rule.mode(SUMMARY, env_mode) == expected


def test_the_switch_the_cli_names_is_the_one_the_pass_takes():
    assert config.switch(SILENT, False, None) == 'off'
    assert config.switch(SUMMARY, True, 'dry_run') == 'dry_run'
    assert config.switch(SILENT, True, None) == 'as the env var says'
    # The first-week and skip-day rules enroll accounts; neither is its push's switch.
    assert config.switch(FIRST_WEEK, False, None) is None and config.switch(SKIP_DAY, True, None) is None


def test_a_pass_runs_on_the_payload_of_its_rule(rules: Dict[str, FlagRule], monkeypatch: pytest.MonkeyPatch):
    fallbacks: list = []
    monkeypatch.setattr(push_rule, 'record_fallback', lambda **fields: fallbacks.append(fields))
    assert push_rule.plan(SILENT, 'silent_device_push', logging.getLogger('test')) == config.BUILT_IN_SILENT_DEVICE
    rules[SILENT] = _rule(SILENT, payload=json.dumps({'daily_cap': 40, 'send_hour_local': 11}))
    plan = push_rule.plan(SILENT, 'silent_device_push', logging.getLogger('test'))
    assert (plan.source, plan.daily_cap, plan.send_hour_local) == (config.PAYLOAD, 40, 11)
    assert push_rule.config_line(SILENT, plan) == f'source=payload fingerprint={config.fingerprint_of(SILENT, plan)}'
    assert fallbacks == []


def test_a_refused_payload_leaves_the_built_in_values_and_counts_a_fallback(
    rules: Dict[str, FlagRule], monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
):
    fallbacks: list = []
    monkeypatch.setattr(push_rule, 'record_fallback', lambda **fields: fallbacks.append(fields))
    # One good field and one bad: nothing of the payload is used.
    rules[SUMMARY] = _rule(SUMMARY, payload=json.dumps({'title': 'Recap ready', 'daily_cap': 'many'}))
    log = logging.getLogger('summary_ready_test')
    with caplog.at_level(logging.ERROR):
        plan = push_rule.plan(SUMMARY, 'summary_ready_push', log)
    assert plan == config.BUILT_IN_SUMMARY_READY
    assert 'summary_ready_push payload_refused field=daily_cap' in caplog.text
    assert len(fallbacks) == 1
    assert {name: fallbacks[0][name] for name in ('component', 'from_mode', 'to_mode', 'reason', 'outcome')} == {
        'component': 'feature_flags',
        'from_mode': 'summary_ready_push_payload',
        'to_mode': 'summary_ready_push_built_in',
        'reason': 'other',
        'outcome': 'degraded',
    }
    # Every pass says it again; a read with no logger (a worker asking for the cap) does not.
    push_rule.plan(SUMMARY, 'summary_ready_push', log)
    assert push_rule.plan(SUMMARY, 'summary_ready_push') == config.BUILT_IN_SUMMARY_READY
    assert len(fallbacks) == 2


# ------------------------------------------------------------------ the operator's look


def test_the_same_values_written_out_change_nothing_for_the_next_pass():
    for key in PUSH_KEYS:
        read, write = config.READERS[key]
        found = preview.push_changes(key, None, json.dumps(write(read(None))), 12)
        assert found['changes'] == {} and found['same_push_as_now'] is True
        assert found['taken_today_utc'] == 12 and found['room_now'] == found['room_proposed']


def test_the_operator_sees_each_value_that_would_change_and_the_room_left():
    found = preview.push_changes(SILENT, None, json.dumps({'daily_cap': 100, 'send_hour_local': 9}), 250)
    assert found['changes'] == {
        'daily_cap': {'now': 300, 'proposed': 100},
        'send_hour_local': {'now': 10, 'proposed': 9},
    }
    assert found['same_push_as_now'] is False
    assert (found['room_now'], found['room_proposed']) == (50, 0)
    # A rule whose stored payload a pass refuses runs on the built-in values: that is "now".
    found = preview.push_changes(SUMMARY, '{"daily_cap": "many"}', json.dumps({'title': 'Recap ready'}), None)
    assert found['changes'] == {'title': {'now': 'Your summary is ready', 'proposed': 'Recap ready'}}
    assert 'room_now' not in found


def test_next_pass_reads_no_store_without_redis(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv('REDIS_DB_HOST', raising=False)
    found = preview.next_pass(SKIP_DAY, None, json.dumps({'daily_cap': 10}), object(), 1797984000)
    assert found == {'changes': {'daily_cap': {'now': 2000, 'proposed': 10}}, 'same_push_as_now': False}
