"""Unit tests for the Go native Record 30-minute serving-effect verifier (SCA-7495)."""

import json

from scripts.check_go_native_record_serving import evaluate_serving_effect, main


def test_pass_requires_nonzero_completions_and_clean_custody():
    verdict = evaluate_serving_effect(
        {
            'window_minutes': 30,
            'go_completed': 12,
            'go_completed_partial': 0,
            'go_stalled': 0,
            'go_fence_lost': 0,
        }
    )
    assert verdict['decision'] == 'PASS'
    assert verdict['reasons'] == []
    assert verdict['completions'] == 12.0


def test_zero_completions_flip_is_immediately_caught():
    verdict = evaluate_serving_effect(
        {
            'window_minutes': 30,
            'go_completed': 0,
            'go_completed_partial': 0,
            'go_stalled': 0,
            'go_fence_lost': 0,
        }
    )
    assert verdict['decision'] == 'HOLD'
    assert 'zero_go_native_record_completions' in verdict['reasons']


def test_short_window_stalled_fence_lost_and_declared_gate_hold():
    verdict = evaluate_serving_effect(
        {
            'window_minutes': 15,
            'go_completed': 5,
            'go_completed_partial': 0,
            'go_stalled': 1,
            'go_fence_lost': 2,
            'require_declared_server_batch': True,
            'go_declared_server_batch_completed': 0,
        }
    )
    assert verdict['decision'] == 'HOLD'
    assert set(verdict['reasons']) == {
        'window_under_30m',
        'go_native_record_stalled',
        'go_native_record_fence_lost',
        'zero_declared_server_batch_completions',
    }


def test_cli_returns_nonzero_on_zero_completions(tmp_path, capsys):
    snap = tmp_path / 'snap.json'
    snap.write_text(
        json.dumps(
            {
                'window_minutes': 30,
                'go_completed': 0,
                'go_completed_partial': 0,
                'go_stalled': 0,
                'go_fence_lost': 0,
            }
        ),
        encoding='utf-8',
    )
    assert main([str(snap)]) == 1
    out = json.loads(capsys.readouterr().out)
    assert out['decision'] == 'HOLD'
    assert out['reasons'] == ['zero_go_native_record_completions']

    snap.write_text(
        json.dumps(
            {
                'window_minutes': 30,
                'go_completed': 3,
                'go_completed_partial': 1,
                'go_stalled': 0,
                'go_fence_lost': 0,
                'require_declared_server_batch': True,
                'go_declared_server_batch_completed': 2,
            }
        ),
        encoding='utf-8',
    )
    assert main([str(snap)]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out['decision'] == 'PASS'
    assert out['completions'] == 4.0
