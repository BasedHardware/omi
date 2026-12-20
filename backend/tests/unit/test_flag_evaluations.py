"""omi_flag_evaluations_total counts every answer of the shared flag readers, and never breaks one."""

from unittest import mock

from prometheus_client import REGISTRY

from config import flag_evaluations, refactor_modes, refactor_switches
from utils import omi_flags


def _count(flag: str, outcome: str) -> float:
    return REGISTRY.get_sample_value('omi_flag_evaluations_total', {'flag': flag, 'outcome': outcome}) or 0.0


def test_refactor_mode_and_boolean_parsers_count_on_and_off():
    series = [
        (name, outcome)
        for name in ('EVAL_TEST_MODE', 'EVAL_TEST_ENABLED', 'EVAL_TEST_KILL')
        for outcome in ('on', 'off')
    ]
    before = {key: _count(*key) for key in series}
    assert refactor_modes.mode('EVAL_TEST_MODE', environ={'EVAL_TEST_MODE': 'serve'}) == 'serve'
    assert refactor_modes.mode('EVAL_TEST_MODE', environ={'EVAL_TEST_MODE': 'shadow'}) == 'shadow'
    assert refactor_modes.mode('EVAL_TEST_MODE', 'off', environ={}) == 'off'
    assert refactor_modes.default_off('EVAL_TEST_ENABLED', environ={}) is False
    assert refactor_modes.default_on('EVAL_TEST_KILL', environ={'EVAL_TEST_KILL': 'false'}) is False
    assert refactor_modes.default_on('EVAL_TEST_KILL', environ={'EVAL_TEST_KILL': 'bogus'}) is True
    assert {key: _count(*key) - before[key] for key in series} == {
        ('EVAL_TEST_MODE', 'on'): 1,
        ('EVAL_TEST_MODE', 'off'): 2,
        ('EVAL_TEST_ENABLED', 'on'): 0,
        ('EVAL_TEST_ENABLED', 'off'): 1,
        ('EVAL_TEST_KILL', 'on'): 1,
        ('EVAL_TEST_KILL', 'off'): 1,
    }


def test_refactor_switch_legacy_branch_counts_once():
    before = _count('EVAL_TEST_SWITCH_ENABLED', 'on')
    with mock.patch.object(refactor_switches, '_enabled', return_value=False):
        assert refactor_switches.default_off('EVAL_TEST_SWITCH_ENABLED', True, environ={}) is True
    assert _count('EVAL_TEST_SWITCH_ENABLED', 'on') == before + 1


def test_omi_flag_evaluate_counts_by_rule_key():
    rule = omi_flags.FlagRule.from_doc('eval_test_rule', {'active': True, 'rollout_percentage': 0})
    before = _count('eval_test_rule', 'off')
    assert omi_flags.evaluate(rule, 'uid-1').enabled is False
    assert _count('eval_test_rule', 'off') == before + 1


def test_record_is_a_no_op_without_a_counter_and_swallows_errors():
    with mock.patch.object(flag_evaluations, '_counter', None):
        flag_evaluations.record('EVAL_TEST_ENABLED', True)
    broken = mock.Mock()
    broken.labels.side_effect = RuntimeError('registry gone')
    with mock.patch.object(flag_evaluations, '_counter', broken):
        flag_evaluations.record('EVAL_TEST_ENABLED', True)


def test_serving_for_counts_once_and_composites_never_double_count():
    def counts() -> tuple[float, float]:
        return _count('EVAL_TEST_SERVE_MODE', 'on'), _count('EVAL_TEST_SERVE_MODE', 'off')

    on, off = counts()
    assert refactor_modes.serving_for('EVAL_TEST_SERVE_MODE', 'uid-1', environ={'EVAL_TEST_SERVE_MODE': 'serve'})
    assert counts() == (on + 1, off)
    assert not refactor_modes.serving_for('EVAL_TEST_SERVE_MODE', 'uid-1', environ={'EVAL_TEST_SERVE_MODE': 'off'})
    assert counts() == (on + 1, off + 1)
    # shadow_sampled consults the serving cohort and the mode, and only live serving counts as outcome="on".
    shadow_off = {'EVAL_TEST_SERVE_MODE': 'shadow', 'EVAL_TEST_SERVE_MODE_SHADOW_PERCENT': '0'}
    with mock.patch.dict('os.environ', shadow_off):
        assert refactor_modes.shadow_sampled('EVAL_TEST_SERVE_MODE', 'uid-1', 100) is False
    assert counts() == (on + 1, off + 2)
    shadow_on = {'EVAL_TEST_SERVE_MODE': 'shadow', 'EVAL_TEST_SERVE_MODE_SHADOW_PERCENT': '100'}
    with mock.patch.dict('os.environ', shadow_on):
        assert refactor_modes.shadow_sampled('EVAL_TEST_SERVE_MODE', 'uid-1', 100) is True
    assert counts() == (on + 1, off + 3)
    serve_on = {'EVAL_TEST_SERVE_MODE': 'serve'}
    with mock.patch.dict('os.environ', serve_on):
        assert refactor_modes.shadow_sampled('EVAL_TEST_SERVE_MODE', 'uid-1', 0) is True
    assert counts() == (on + 2, off + 3)
