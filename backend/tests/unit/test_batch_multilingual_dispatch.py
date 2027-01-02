"""Multilingual dispatch on the normal recovery path."""

from copy import deepcopy
from unittest.mock import Mock


from tests.unit.test_batch_pipeline_quarantine_recovery import (
    setup as setup,
    legacy_dependencies as legacy_dependencies,
    row,
)
from tests.unit.test_batch_pipeline_empty_disposition import wav, work, enable
from utils.batch_pipeline.recovery_recognizers import transcribe


def enabled(setup, monkeypatch, legacy_dependencies):
    monkeypatch.setenv('STT_CAP_OFFLINE_ENFORCEMENT', 'false')
    client, store, binding, artifacts, _, _ = setup
    legacy = enable(monkeypatch, legacy_dependencies, speech=True)
    monkeypatch.setenv('BATCH_PIPELINE_SPEECH_EMPTY_MULTILINGUAL_ENABLED', 'true')
    monkeypatch.setenv('MODULATE_API_KEY', 'synthetic-key')
    pre_recorded, *_ = legacy_dependencies
    alternate = Mock(return_value=([{'text': 'Synthetic.', 'timestamp': [1, 2], 'speaker': 'SPEAKER_00'}], 'vi'))
    monkeypatch.setattr(pre_recorded, 'modulate_prerecorded_from_bytes', alternate, raising=False)
    job = row(client)
    job.update(
        recovery_state='failed_held',
        recovery={'epoch': 1, 'token': 'a' * 32, 'privacy_generation': 0, 'started_at': 1, 'settled_at': 2},
    )
    artifacts.fetch_audio.return_value = wav()
    artifacts.load_result.return_value = {'words': [{'word': 'Synthetic.'}]}
    return client, store, binding, artifacts, legacy, alternate, deepcopy(job['recovery'])


def test_dark_flag_keeps_existing_provider(setup, monkeypatch, legacy_dependencies):
    client, _, binding, _, legacy, alternate, _ = enabled(setup, monkeypatch, legacy_dependencies)
    monkeypatch.delenv('BATCH_PIPELINE_SPEECH_EMPTY_MULTILINGUAL_ENABLED')
    transcribe(work(client), binding, wav())
    legacy.assert_called_once()
    alternate.assert_not_called()


def test_fresh_speech_uses_exactly_one_independent_provider(setup, monkeypatch, legacy_dependencies):
    client, _, binding, _, legacy, alternate, _ = enabled(setup, monkeypatch, legacy_dependencies)
    payload = transcribe(work(client), binding, wav(), multilingual=True)
    assert payload['language'] == 'vi' and payload['words']
    assert alternate.call_count == 1 and alternate.call_args.kwargs['attempts'] == 2
    legacy.assert_not_called()


def test_silence_never_calls_either_provider(setup, monkeypatch, legacy_dependencies):
    client, _, binding, _, legacy, alternate, _ = enabled(setup, monkeypatch, legacy_dependencies)
    _, vad, *_ = legacy_dependencies
    monkeypatch.setattr(vad, 'offline_pcm_speech_segments', lambda _: [])
    assert transcribe(work(client), binding, wav())['outcome'] == 'silence'
    legacy.assert_not_called()
    alternate.assert_not_called()
