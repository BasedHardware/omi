"""The speaker-ID regression gate on the committed public corpus, and the numbers-only quality receipt around it.

`quality_eval ci` runs the speaker bench end to end on five LibriSpeech dev-clean (CC BY 4.0) conversations from
committed cassettes: the product's whole-conversation pass (`run_final_pass` through the production `HttpDiarizer`
to the lab's speaker peer), with no models and no network. Its floors (`quality_eval.SPEAKER_FLOORS`) sit about one
word under the replayed result, so any change that moves speaker labeling on this corpus fails here.
"""

import json

from testing.pipeline_lab import quality_eval
from testing.pipeline_lab.speakers import bench

ALLOWED_TEXT = {'schema', 'created_at', 'git_head', 'corpus', 'dataset_sha256', 'floors', 'failures'}


def _strings(value, key=None):
    """Every string in the receipt that is not a key, a floor, a failure or an identifier."""
    if isinstance(value, dict):
        for k, v in value.items():
            if k not in ALLOWED_TEXT:
                yield from _strings(v, k)
    elif isinstance(value, list):
        for item in value:
            yield from _strings(item, key)
    elif isinstance(value, str):
        yield key, value


def test_ci_receipt_holds_the_public_libri_floors_and_carries_numbers_only(tmp_path, monkeypatch):
    for name in ('HOSTED_DIARIZATION_API_URL', 'HOSTED_SPEAKER_EMBEDDING_API_URL'):
        monkeypatch.delenv(name, raising=False)
    out = tmp_path / 'receipt.json'
    assert quality_eval.main(['ci', '--out', str(out)]) == 0
    receipt = json.loads(out.read_text())
    assert receipt['schema'] == quality_eval.SCHEMA and receipt['passed'] is True

    speakers = receipt['checks']['speakers_public_libri']
    assert speakers['passed'] and speakers['failures'] == [] and speakers['cassette_misses'] == 0, speakers
    assert speakers['metrics']['conversations'] == 5 and speakers['metrics']['words'] == 386
    assert receipt['checks']['memory_accuracy']['passed'], receipt['checks']['memory_accuracy']
    assert receipt['checks']['stt_wer']['passed'], receipt['checks']['stt_wer']
    assert list(_strings(receipt)) == []


def test_floors_fail_one_word_of_regression():
    measured = {
        'attribution': 0.9896,
        'owner_precision': 0.989,
        'owner_recall': 1.0,
        'named_accuracy': 0.9935,
        'wrong_name_rate': 0.0052,
        'named_coverage': 0.7927,
        'mean_abs_speaker_count_error': 0.0,
    }
    report = {'arms': {'base': {'pooled': measured}}}
    assert bench.check_gates(report, list(quality_eval.SPEAKER_FLOORS)) == []
    # Two more misattributed words of 386, one more wrong name, or one conversation's speaker count off by one.
    for metric, value in (
        ('attribution', 380 / 386),
        ('wrong_name_rate', 4 / 386),
        ('mean_abs_speaker_count_error', 0.2),
    ):
        report = {'arms': {'base': {'pooled': {**measured, metric: value}}}}
        assert bench.check_gates(report, list(quality_eval.SPEAKER_FLOORS)), metric
    missing = {'arms': {'base': {'pooled': {}}}}
    assert len(bench.check_gates(missing, list(quality_eval.SPEAKER_FLOORS))) == len(quality_eval.SPEAKER_FLOORS)
