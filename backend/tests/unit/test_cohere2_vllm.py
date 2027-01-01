import logging
from types import SimpleNamespace
from unittest.mock import Mock

import httpx
import numpy as np
import pytest

from diarizer import cohere2_pod as pod
from diarizer.cohere2_vllm import CohereVLLMWords, ENDPOINT, timed_words
from diarizer.cohere2_vllm_server import VERSION, install_alignment
from utils.batch_pipeline.cohere_text import alignment_text, segment_text
from utils.batch_pipeline.word_validation import BatchValidationError


def row(word, start=0, end=0.2):
    return dict(word=word, start=start, end=end)


@pytest.mark.parametrize(
    'text, rows, expected_check',
    [
        ('東京', [row('東')], 'transcript_mismatch'),
        ('東京', [row('東京')], 'coarse_token'),
        ('東京', [row('東'), row('京', 0.1, 0.4)], 'overlap'),
        ('日本', [row('日', 0.5, 0.6), row('本')], 'validate_words'),
        ('東', [row('東', 0, 0)], 'nonpositive_duration'),
        ('東', [row('東', 0, float('nan'))], 'validate_words'),
        ('東', [row('東', 0, 1.1)], 'validate_words'),
        ('', [], 'empty_asr'),
        ('hi', [], 'empty_asr'),
        (None, [], 'response_shape'),
    ],
)
def test_refuse_partial_coarse_or_invalid_alignment(text, rows, expected_check, caplog):
    with caplog.at_level(logging.WARNING, logger='diarizer.cohere2_vllm'):
        with pytest.raises(BatchValidationError):
            timed_words(dict(text=text, words=rows), 1)
    assert any(f'check={expected_check}' in rec.getMessage() for rec in caplog.records)
    for rec in caplog.records:
        msg = rec.getMessage()
        assert '東京' not in msg and '日本' not in msg and 'hi' not in msg


def test_fleurs_ja_00_punctuation_alignment_and_timed_words_regression():
    """Regression for SCA-11838 live probe failure on fleurs-ja-00.wav.

    Cohere 2B decodes Japanese middle dots (・) and ASCII parentheses around kanji
    (バジャン(聖火)を). Previously alignment_text split ・, ( and ) into standalone
    punctuation-only tokens that CTC dropped, and timed_words rejected the whole
    window via raw string equality.
    """
    sample = (
        '多くの場合、海外のギャップイヤーコースに入学することで、企画後に実際に大学に進学しやすくなります。'
        '興味をそそられる村を30分ほど散策するのは価値があります。'
        '日本には約7,000の島々があり、その最大は本州列島で、世界で7番目に大きい島とされています。'
        '全国から集まった有名な歌手たちが、シュリー・シャムの足元にバジャン(聖火)を捧げました。'
        'イスラエルは、この協定が結ばれれば、10年間にわたる教国での駐留継続を要求するとしていますが、'
        'その一方でパレスチナ自治政府が同意している駐在期間は5年間のみです。'
    )
    tokens = alignment_text(sample).split()
    # Katakana middle dot and parentheses stay bound to spoken characters, never standalone.
    assert 'ー・' in tokens and '(聖' in tokens and '火)' in tokens
    assert '・' not in tokens and '(' not in tokens and ')' not in tokens
    assert 'シュリー・シャムの足元に' in segment_text(' '.join(tokens))

    # 1. Punctuation-bound tokens from updated alignment_text pass timed_words.
    bound_rows = [row(tok, i * 0.2, i * 0.2 + 0.16) for i, tok in enumerate(tokens)]
    result = timed_words({'text': sample, 'words': bound_rows}, 60.0)
    assert len(result) == len(tokens)

    # 2. Even if CTC drops standalone punctuation tokens (exact live failure shape),
    # NFKC alphanumeric parity still accepts valid aligned words without losing speech.
    stripped_tokens = [tok.replace('・', '').replace('(', '').replace(')', '') for tok in tokens]
    dropped_rows = [row(tok, i * 0.2, i * 0.2 + 0.16) for i, tok in enumerate(stripped_tokens)]
    result_dropped = timed_words({'text': sample, 'words': dropped_rows}, 60.0)
    assert len(result_dropped) == len(stripped_tokens)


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
    assert started == ['diarizer.cohere2_vllm_server', '--pumps']
    assert stopped == started[::-1]
