from types import SimpleNamespace
from unittest.mock import Mock

import httpx
import numpy as np
import pytest

from diarizer import cohere2_pod as pod
from diarizer.cohere2_vllm import CohereVLLMWords, ENDPOINT, timed_words
from diarizer.cohere2_vllm_server import VERSION, install_alignment
from utils.batch_pipeline.word_validation import BatchValidationError


def row(word, start=0, end=0.2):
    return dict(word=word, start=start, end=end)


@pytest.mark.parametrize(
    'text, rows',
    [
        ('東京', [row('東')]),
        ('東京', [row('東京')]),
        ('東京', [row('東'), row('京', 0.1, 0.4)]),
        ('日本', [row('日', 0.5, 0.6), row('本')]),
        ('東', [row('東', 0, 0)]),
        ('東', [row('東', 0, float('nan'))]),
        ('東', [row('東', 0, 1.1)]),
        ('', []),
        ('hi', []),
    ],
)
def test_refuse_partial_coarse_or_invalid_alignment(text, rows):
    with pytest.raises(BatchValidationError):
        timed_words(dict(text=text, words=rows), 1)


def test_loopback_only(monkeypatch):
    for url in ['https://example.org', ENDPOINT + '@example.org', '', 'http://localhost:8000']:
        monkeypatch.setenv('BATCH_PIPELINE_COHERE2_VLLM_URL', url)
        with pytest.raises(ValueError, match='loopback'):
            CohereVLLMWords()
    monkeypatch.setenv('BATCH_PIPELINE_COHERE2_VLLM_URL', ENDPOINT)
    monkeypatch.setenv('BATCH_PIPELINE_COHERE2_CONCURRENCY', '8')
    with pytest.raises(ValueError, match='concurrency'):
        CohereVLLMWords()


def test_http_protocol_and_isolation(monkeypatch):
    monkeypatch.setenv('BATCH_PIPELINE_COHERE2_VLLM_URL', ENDPOINT)
    client = Mock()
    constructor = Mock(return_value=client)
    monkeypatch.setattr(httpx, 'Client', constructor)
    provider = CohereVLLMWords()
    constructor.assert_called_once_with(trust_env=False, follow_redirects=False, timeout=180)
    samples = np.zeros(16000, np.float32)
    assert provider.transcribe_batch([]) == []
    with pytest.raises(RuntimeError):
        provider.transcribe_batch([samples], before_launch=Mock(side_effect=RuntimeError))
    client.post.assert_not_called()

    def reply(url, data, files):
        assert url == ENDPOINT and data['timestamp_granularities[]'] == 'word'
        assert data['model'] == 'cohere' and data['response_format'] == 'verbose_json'
        wav = files['file'][1]
        assert wav.startswith(b'RIFF')
        if not wav[-1]:
            raise httpx.ReadTimeout('private')
        return Mock(json=lambda: dict(text='東京', words=[row(' 東'), row('京', 0.2, 0.3)]))

    client.post.side_effect = reply
    bad, good = provider.transcribe_batch([samples, samples + 0.25])
    assert isinstance(bad, BatchValidationError) and 'private' not in str(bad)
    assert good == [{'word': '東', 'timestamp': [0, 0.2]}, {'word': '京', 'timestamp': [0.2, 0.3]}]


def test_version_and_alignment_contract():
    class Aligner:
        def __call__(self, text, scores, language):
            return text, scores, language

    module = SimpleNamespace(CohereASRWordAligner=Aligner)
    with pytest.raises(RuntimeError):
        install_alignment(module, 'different')
    with pytest.raises(RuntimeError):
        install_alignment(SimpleNamespace(), VERSION)
    with pytest.raises(RuntimeError):
        install_alignment(SimpleNamespace(CohereASRWordAligner=type('Bad', (), {'__call__': lambda self: 1})), VERSION)
    install_alignment(module, VERSION)
    assert module.CohereASRWordAligner()('東京。 Hello 한국어', 7, 'ja') == ('東 京。 Hello 한국어', 7, 'en')


def test_unhealthy_server_stops_pumps_first(monkeypatch):
    started = []
    stopped = []

    def start(args, **kwargs):
        started.append(args[-1])
        return Mock(poll=lambda: None, terminate=lambda: stopped.append(args[-1]))

    monkeypatch.setattr(pod.signal, 'signal', Mock())
    monkeypatch.setattr(pod.time, 'sleep', Mock())
    monkeypatch.setattr(pod.subprocess, 'Popen', start)
    monkeypatch.setattr(pod, 'server_ready', Mock(side_effect=[False, True, False, False, False]))
    with pytest.raises(RuntimeError, match='unhealthy'):
        pod.main()
    assert started == ['diarizer.cohere2_vllm_server', 'diarizer.batch_pipeline_runtime']
    assert stopped == started[::-1]
