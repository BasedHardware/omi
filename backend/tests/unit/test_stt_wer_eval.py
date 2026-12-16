"""Hermetic checks for backend/evals/stt_wer: normalisation, WER/CER/MER, pooling, the swap gate and the spend cap.

Synthetic text only, no audio, no network: engines are injected fakes.
"""

import json
import os

import pytest

from evals.stt_wer import compare, run, score


def test_normalisation_and_tokens():
    assert score.normalize('Ｈｅｌｌｏ,  World!  ') == 'hello world'
    assert score.tokens('今天 天气', 'cer') == ['今', '天', '天', '气']
    assert score.tokens('我们 meeting at 三点', 'mer') == ['我', '们', 'meeting', 'at', '三', '点']
    assert score.tokens("It's 4:30.", 'wer') == ['it', 's', '4', '30']
    with pytest.raises(ValueError):
        score.tokens('x', 'bleu')


def test_error_rates():
    assert score.error_rate('the cat sat on the mat', 'the cat sat on a mat') == pytest.approx(1 / 6)
    assert score.error_rate('a b c', 'a x b c') == pytest.approx(1 / 3)  # one insertion
    assert score.error_rate('a b c', 'a c') == pytest.approx(1 / 3)  # one deletion
    assert score.error_rate('a b', '') == 1.0
    assert score.error_rate('', 'anything') is None
    assert score.edit_distance(list('kitten'), list('sitting')) == 3


def test_metric_per_set():
    assert score.metric_for({'set': 'fleurs-zh'}) == 'cer'
    assert score.metric_for({'set': 'fleurs-ko'}) == 'cer'
    assert score.metric_for({'set': 'ascend-zh-en'}) == 'mer'
    assert score.metric_for({'set': 'fleurs-en'}) == 'wer'
    assert score.metric_for({'set': 'fleurs-en', 'metric': 'cer'}) == 'cer'


BLOCKS = [
    {'block': 'en-00', 'set': 'fleurs-en', 'reference': 'one two three four', 'seconds': 1800},
    {'block': 'en-01', 'set': 'fleurs-en', 'reference': 'five six', 'seconds': 1800},
    {'block': 'zh-00', 'set': 'fleurs-zh', 'reference': '今天天气很好', 'seconds': 1800},
]


def test_score_pools_per_set_counts_failures_and_holds_no_text():
    rows = [
        {'block': 'en-00', 'engine': 'soniox', 'text': 'one two three four'},
        {'block': 'en-01', 'engine': 'soniox', 'text': 'five seven'},
        {'block': 'zh-00', 'engine': 'soniox', 'text': '今天天气很好'},
        {'block': 'en-00', 'engine': 'parakeet', 'text': 'one two tree'},
        {'block': 'en-01', 'engine': 'parakeet', 'error': 'RuntimeError'},
        {'block': 'zh-00', 'engine': 'parakeet', 'text': ''},
        {'block': 'not-a-block', 'engine': 'parakeet', 'text': 'ignored'},
    ]
    result = score.score(BLOCKS, rows)
    soniox, parakeet = result['sets']['fleurs-en']['soniox'], result['sets']['fleurs-en']['parakeet']
    assert (soniox['errors'], soniox['ref_tokens'], soniox['rate'], soniox['blocks']) == (1, 6, round(1 / 6, 4), 2)
    assert (parakeet['errors'], parakeet['ref_tokens'], parakeet['failed']) == (2, 4, 1)
    assert result['sets']['fleurs-zh']['parakeet']['rate'] == 1.0
    assert result['sets']['fleurs-zh']['soniox']['metric'] == 'cer'
    flat = json.dumps(result)
    assert 'one two' not in flat and '今天' not in flat
    assert '| fleurs-en | WER |' in score.table(result)


def test_compare_gates_a_swap():
    rows = [
        {'block': 'en-00', 'engine': 'soniox', 'text': 'one two three four'},
        {'block': 'en-01', 'engine': 'soniox', 'text': 'five six'},
        {'block': 'en-00', 'engine': 'parakeet', 'text': 'one two three four'},
        {'block': 'en-01', 'engine': 'parakeet', 'text': 'five sex'},
    ]
    scores = score.score(BLOCKS, rows)
    worse = compare.compare(scores, scores, 'soniox', 'parakeet')
    assert worse['regressed'] and worse['sets']['fleurs-en']['regressions'] == ['wer']
    assert not compare.compare(scores, scores, 'soniox', 'parakeet', tolerance=0.2)['regressed']
    assert not compare.compare(scores, scores, 'parakeet', 'soniox')['regressed']
    with pytest.raises(ValueError):
        compare.compare(scores, scores, 'soniox', 'whisper')


def test_compare_cli_exit_codes(tmp_path):
    rows = [
        {'block': 'en-00', 'engine': 'soniox', 'text': 'one two three four'},
        {'block': 'en-00', 'engine': 'parakeet', 'error': 'Timeout'},
    ]
    path = tmp_path / 'scores.json'
    path.write_text(json.dumps(score.score(BLOCKS, rows)))
    assert compare.main([str(path), '--base', 'soniox', '--candidate', 'soniox']) == 0
    # Every parakeet block in the set failed: no rate, but more failures than the base is a regression.
    assert compare.main([str(path), '--base', 'soniox', '--candidate', 'parakeet']) == 1
    assert compare.main([str(path), '--base', 'soniox', '--candidate', 'whisper']) == 2  # no set scored by both
    rows[1] = {'block': 'en-00', 'engine': 'parakeet', 'text': 'one two'}
    path.write_text(json.dumps(score.score(BLOCKS, rows)))
    assert compare.main([str(path), '--base', 'soniox', '--candidate', 'parakeet', '--json']) == 1


def test_transcribe_blocks_resumes_and_stops_at_the_budget(tmp_path):
    calls = []

    def engine(block):
        calls.append(block['block'])
        if block['block'] == 'en-01':
            raise RuntimeError('vendor down')
        return 'text', 'en'

    out = tmp_path / 'hyp.jsonl'
    # $0.12 per hour, half-hour blocks: $0.06 each; a $0.13 cap admits two and refuses the third before sending it.
    summary = run.transcribe_blocks(BLOCKS, 'soniox', engine, out, rate_usd_per_hour=0.12, budget_usd=0.13, workers=1)
    assert summary == {
        'engine': 'soniox',
        'ran': 2,
        'errors': 1,
        'refused_over_budget': 1,
        'spent_usd_rate_card': 0.12,
        'budget_usd': 0.13,
    }
    assert calls == ['en-00', 'en-01'] and oct(os.stat(out).st_mode & 0o777) == '0o600'
    rows = score.load_jsonl(out)
    assert [row.get('error') for row in rows] == [None, 'RuntimeError']
    # A rerun skips what is done and counts its spend against the same cap.
    again = run.transcribe_blocks(BLOCKS, 'soniox', engine, out, rate_usd_per_hour=0.12, budget_usd=0.15, workers=1)
    assert again['ran'] == 0 and again['refused_over_budget'] == 1 and calls == ['en-00', 'en-01']
    free = run.transcribe_blocks(
        BLOCKS, 'parakeet', lambda b: ('x', None), tmp_path / 'p.jsonl', rate_usd_per_hour=0.0, budget_usd=0.0
    )
    assert free['ran'] == 3 and free['spent_usd_rate_card'] == 0.0


def test_rates_and_keys(tmp_path):
    assert run.usd_per_hour('soniox') == pytest.approx(0.12)
    assert run.usd_per_hour('velma') == pytest.approx(0.06)
    assert run.usd_per_hour('parakeet') == 0.0
    key = tmp_path / 'key'
    key.write_text('# vendor\nSONIOX_API_KEY="abc"\n')
    key.chmod(0o644)
    with pytest.raises(SystemExit):
        run.read_key(key)
    key.chmod(0o600)
    assert run.read_key(key) == 'abc'


def test_run_cli_refuses_a_vendor_without_a_key(tmp_path, monkeypatch):
    monkeypatch.delenv('SONIOX_API_KEY', raising=False)
    blocks = tmp_path / 'blocks.json'
    blocks.write_text(json.dumps(BLOCKS))
    argv = ['--blocks', str(blocks), '--engine', 'soniox', '--out', str(tmp_path / 'o.jsonl')]
    assert run.main(argv) == 2
